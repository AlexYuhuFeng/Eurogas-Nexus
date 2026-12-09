"""Unit & integration tests for Tier 1 + Tier 2 + Tier 3 performance optimizations."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from eurogas_nexus.api.routes.public.streaming import (
    StreamGuard,
    _fetch_new_quotes,
    _LiveStream,
    _RowStream,
    warning_event,
)
from eurogas_nexus.api.stream_hub import StreamHub
from eurogas_nexus.application.market_bars import clear_cagg_detection_cache, hourly_quote_bars
from eurogas_nexus.application.position_inputs import (
    _BOOK_SNAPSHOT_CACHE,
    invalidate_book_snapshot_cache,
)
from eurogas_nexus.application.warm_views import (
    COMPUTE_ONLY_PATHS,
    FRESH,
    Generations,
    ViewSpec,
    WarmViews,
)
from eurogas_nexus.core.shared_cache import MemoryCache
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.copy_bulk import copy_rows
from eurogas_nexus.db.models import MarketQuoteRecord
from eurogas_nexus.db.repositories.licensed_use import record_licensed_use, usage_by_family
from eurogas_nexus.security.identity import AuthenticatedPrincipal


class _SharedMemoryCache(MemoryCache):
    """Test double behaving like Valkey (``shared = True``) in memory."""

    name = "valkey"
    shared = True


def _principal(pid: str, *scopes: str) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        principal_id=pid,
        name=pid,
        principal_type="USER",
        role="TRADER",
        status="ACTIVE",
        data_scopes=tuple(scopes),
        roles=("TRADER",),
        email=f"{pid}@example.com",
        identity_source="LOCAL",
        auth_method="session",
    )


def test_ticks_path_is_excluded_from_warm_view_invalidation() -> None:
    assert "/api/market/ticks" in COMPUTE_ONLY_PATHS


def test_valkey_compressed_shared_payload_avoids_recompute_on_sibling_worker() -> None:
    backend = _SharedMemoryCache()
    clock_t = [1000.0]
    wall = lambda: datetime(2026, 12, 9, 12, 0, tzinfo=UTC)  # noqa: E731
    spec = ViewSpec("shared.board", max_age_seconds=120, shared_by_scope=True)

    worker_a = WarmViews(
        watermark=lambda: 42,
        clock=lambda: clock_t[0],
        wall_clock=wall,
        generations=Generations(lambda: backend),
        watermark_poll_seconds=0,
    )
    worker_b = WarmViews(
        watermark=lambda: 42,
        clock=lambda: clock_t[0],
        wall_clock=wall,
        generations=Generations(lambda: backend),
        watermark_poll_seconds=0,
    )

    calls = {"a": 0, "b": 0}

    def compute_a():
        calls["a"] += 1
        return {"data": {"hubs": ["TTF", "NBP"], "v": 1}, "meta": {"warnings": []}}

    def compute_b():
        calls["b"] += 1
        return {"data": {"hubs": ["TTF", "NBP"], "v": 2}, "meta": {"warnings": []}}

    res_a = worker_a.serve(spec, "scope:desk", ("k1",), compute_a)
    assert calls["a"] == 1
    assert res_a["meta"]["view"]["state"] == FRESH

    # Sibling worker B has an empty local cache -> loads compressed payload from Valkey!
    res_b = worker_b.serve(spec, "scope:desk", ("k1",), compute_b)
    assert calls["b"] == 0
    assert res_b["data"] == {"hubs": ["TTF", "NBP"], "v": 1}
    assert res_b["meta"]["view"]["state"] == FRESH


def test_licensed_use_batch_increment_counts_in_one_upsert(tmp_path) -> None:
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'use.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    with Session(engine) as session:
        record_licensed_use(
            session,
            principal_id="u-trader",
            families={"EEX", "ICE"},
            surface="/api/desk/today",
            now_utc=now,
            increment=17,
        )
        record_licensed_use(
            session,
            principal_id="u-trader",
            families={"EEX"},
            surface="/api/desk/today",
            now_utc=now,
            increment=3,
        )
        session.commit()
        summary = usage_by_family(session, since=now.date())
    assert summary["EEX"]["reads"] == 20
    assert summary["ICE"]["reads"] == 17


def test_copy_bulk_pg8000_stream_copy_and_sqlite_fallback(tmp_path) -> None:
    captured: dict[str, object] = {}

    class _FakeCursor:
        def execute(self, sql, stream=None):
            captured["sql"] = sql
            captured["data"] = stream.read().decode("utf-8")

        def close(self):
            captured["closed"] = True

    fake_session = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(driver="pg8000")),
        connection=lambda: SimpleNamespace(
            connection=SimpleNamespace(cursor=lambda: _FakeCursor())
        ),
    )
    n = copy_rows(fake_session, "demo_tbl", ["a", "b"], [(1, "TTF"), (2, None)])
    assert n == 2
    assert "COPY demo_tbl (a, b) FROM STDIN WITH (FORMAT csv, NULL '')" == captured["sql"]
    assert "1,TTF" in str(captured["data"])
    assert captured["closed"] is True

    # SQLite fallback inserts cleanly.
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'bulk.sqlite').as_posix()}")
    with Session(engine) as session:
        session.execute(text("CREATE TABLE demo_tbl (a INTEGER, b TEXT)"))
        assert copy_rows(session, "demo_tbl", ["a", "b"], [(1, "TTF"), (2, "NBP")]) == 2
        count = session.execute(text("SELECT count(*) FROM demo_tbl")).scalar()
    assert count == 2


def test_event_driven_quote_push_delivers_sub_25ms_with_entitlement(tmp_path) -> None:
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'bus.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    base_ts = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

    async def drive() -> tuple[float, list[str], list[str], bool]:
        hub = StreamHub(
            interval=lambda: 10.0,  # long poll interval proves push bypassed DB polling!
            session_factory=lambda: (lambda: Session(engine)),
            warning=warning_event,
            autostart=False,
        )
        eex_state = _RowStream(
            "quotes",
            _fetch_new_quotes,
            "observed_at_utc",
            "quote_id",
            (base_ts, ""),
            StreamGuard("quotes", _principal("p-eex", "EEX")),
            (),
        )
        other_state = _RowStream(
            "quotes",
            _fetch_new_quotes,
            "observed_at_utc",
            "quote_id",
            (base_ts, ""),
            StreamGuard("quotes", _principal("p-other", "ICE_OCM")),
            (),
        )
        live_state = _LiveStream(
            ("prices",),
            base_ts,
            False,
            StreamGuard("live", _principal("p-live", "EEX")),
            None,
        )
        sub_eex = hub.subscribe(eex_state)
        sub_other = hub.subscribe(other_state)
        sub_live = hub.subscribe(live_state)

        quote_row = {
            "quote_id": "q-fast-1",
            "source_system": "EEX",
            "hub": "TTF",
            "product": "month-ahead",
            "bid_price": 38.4,
            "ask_price": 38.5,
            "last_price": 38.45,
            "currency": "EUR",
            "observed_at_utc": base_ts + timedelta(seconds=2),
        }
        # Warm lazy entitlement imports once so the timed assertion measures push fanout itself.
        from eurogas_nexus.application.projections.market_reads import filter_entitled_rows

        assert filter_entitled_rows(_principal("warm", "EEX"), [{"source_system": "EEX"}])
        t0 = time.perf_counter()
        delivered = hub.publish_quotes([quote_row], broadcast=False)
        assert delivered == 2  # sub_eex + sub_live (sub_other filtered out!)
        chunks_eex, _ = await asyncio.wait_for(sub_eex.queue.get(), timeout=1.0)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        chunks_live, _ = await asyncio.wait_for(sub_live.queue.get(), timeout=1.0)
        other_empty = sub_other.queue.empty()
        # Cursor advanced: pushing the exact same row again delivers 0 duplicates.
        assert hub.publish_quotes([quote_row], broadcast=False) == 0
        hub.unsubscribe(sub_eex)
        hub.unsubscribe(sub_other)
        hub.unsubscribe(sub_live)
        return elapsed_ms, chunks_eex, chunks_live, other_empty

    elapsed_ms, chunks_eex, chunks_live, other_empty = asyncio.run(drive())
    assert elapsed_ms < 25.0, f"push latency {elapsed_ms:.2f} ms exceeded 25 ms budget"
    assert any("q-fast-1" in c for c in chunks_eex)
    assert any('"topic": "prices"' in c and '"q-fast-1"' in c for c in chunks_live)
    assert other_empty is True


def test_hourly_quote_bars_sql_fallback_and_entitlement(tmp_path) -> None:
    clear_cagg_detection_cache()
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'bars.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    now = (datetime.now(UTC) - timedelta(hours=1)).replace(minute=10, second=0, microsecond=0)
    with Session(engine) as session:
        session.add_all(
            [
                MarketQuoteRecord(
                    quote_id="b1",
                    source_system="EEX",
                    source_record_id="r1",
                    venue="EEX",
                    instrument_id="EEX-TTF-MA",
                    hub="TTF",
                    product="month-ahead",
                    delivery_start_utc=now,
                    delivery_end_utc=now + timedelta(days=30),
                    bid_price=38.0,
                    ask_price=38.2,
                    last_price=38.1,
                    currency="EUR",
                    unit="MWh",
                    observed_at_utc=now,
                    received_at_utc=now,
                    source_reference="feed:EEX",
                    freshness="streaming",
                    quality_score=1.0,
                    simulated=False,
                ),
                MarketQuoteRecord(
                    quote_id="b2",
                    source_system="EEX",
                    source_record_id="r2",
                    venue="EEX",
                    instrument_id="EEX-TTF-MA",
                    hub="TTF",
                    product="month-ahead",
                    delivery_start_utc=now,
                    delivery_end_utc=now + timedelta(days=30),
                    bid_price=38.8,
                    ask_price=39.0,
                    last_price=38.9,
                    currency="EUR",
                    unit="MWh",
                    observed_at_utc=now + timedelta(minutes=15),
                    received_at_utc=now + timedelta(minutes=15),
                    source_reference="feed:EEX",
                    freshness="streaming",
                    quality_score=1.0,
                    simulated=False,
                ),
            ]
        )
        session.commit()
        bars, backend = hourly_quote_bars(
            session, _principal("p-eex", "EEX"), hub="TTF", from_utc=now - timedelta(hours=2)
        )
        denied, _ = hourly_quote_bars(
            session, _principal("p-none", "ICE_OCM"), hub="TTF", from_utc=now - timedelta(hours=2)
        )
    assert backend == "sql_fallback"
    assert len(bars) == 1
    assert bars[0]["low_price"] == 38.1
    assert bars[0]["high_price"] == 38.9
    assert bars[0]["avg_price"] == 38.5
    assert bars[0]["tick_count"] == 2
    assert denied == []


def test_note_deals_invalidates_materialized_book_snapshot_cache() -> None:
    _BOOK_SNAPSHOT_CACHE[("pg", "u1", (), "2026-12-09", "2026-12-09")] = (
        time.monotonic(),
        (),
    )
    wv = WarmViews(watermark=lambda: 1, watermark_poll_seconds=0)
    wv.note_deals()
    assert len(_BOOK_SNAPSHOT_CACHE) == 0
    invalidate_book_snapshot_cache()
