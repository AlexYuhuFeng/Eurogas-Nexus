"""Wave 12 tests: CI sharding, QuantBulkhead API wiring, WholeBookCache parity & PG LISTEN."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from eurogas_nexus.application import whole_book_run
from eurogas_nexus.application.quant_bulkhead import (
    BulkheadFullError,
    default_quant_bulkhead,
    reset_default_quant_bulkhead,
)
from eurogas_nexus.application.whole_book_cache import (
    WholeBookSolveCache,
    default_whole_book_cache,
    reset_default_whole_book_cache,
    solve_cached,
)
from eurogas_nexus.db.pg_notify import (
    LIVE_WAKE_CHANNEL,
    drain_pg_notifications,
    listen_pg_channel,
)
from eurogas_nexus.optimization.whole_book import Book, Inflow, Outflow
from scripts.ci.select_test_shard import main as select_shard_main
from scripts.ci.select_test_shard import select_shard_files
from tests.support.whole_book_patch import replace_in_run


def test_select_test_shard_partitions_tests_unit_completely_and_balanced() -> None:
    unit_dir = Path("tests/unit")
    s0 = select_shard_files(unit_dir, shard_index=0, shard_count=2)
    s1 = select_shard_files(unit_dir, shard_index=1, shard_count=2)
    all_files = sorted(p.as_posix() for p in unit_dir.rglob("test_*.py") if p.is_file())

    assert len(s0) > 100 and len(s1) > 100
    assert abs(len(s0) - len(s1)) <= 1
    assert set(s0).isdisjoint(set(s1))
    assert sorted(s0 + s1) == all_files

    with pytest.raises(ValueError, match="shard_count"):
        select_shard_files(unit_dir, shard_index=0, shard_count=0)
    with pytest.raises(ValueError, match="shard_index"):
        select_shard_files(unit_dir, shard_index=2, shard_count=2)


def test_select_test_shard_cli_prints_exact_paths(tmp_path: Path, capsys) -> None:
    for name in ("test_a.py", "test_b.py", "test_c.py", "helper.py"):
        (tmp_path / name).write_text("# test\n", encoding="utf-8")

    code = select_shard_main(
        ["--root", str(tmp_path), "--shard-index", "0", "--shard-count", "2"]
    )
    assert code == 0
    lines = [line.strip() for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert [Path(p).name for p in lines] == ["test_a.py", "test_c.py"]


def test_default_quant_bulkhead_singleton_and_reset() -> None:
    reset_default_quant_bulkhead(wait=True)
    bh1 = default_quant_bulkhead(max_workers=2, max_queued=4)
    bh2 = default_quant_bulkhead(max_workers=2, max_queued=4)
    assert bh1 is bh2
    assert bh1.run("smoke", lambda x: x * 3, 7) == 21
    assert bh1.stats().completed == 1
    reset_default_quant_bulkhead(wait=True)
    bh3 = default_quant_bulkhead(max_workers=2, max_queued=4)
    assert bh3 is not bh1
    reset_default_quant_bulkhead(wait=True)


def test_quant_routes_map_bulkhead_full_to_http_503(monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from eurogas_nexus.api.app import create_app

    class _FullBulkhead:
        def run(self, job_name, fn, *args, **kwargs):
            raise BulkheadFullError(f"full: {job_name}")

    monkeypatch.setattr(
        "eurogas_nexus.application.quant_bulkhead.default_quant_bulkhead",
        lambda: _FullBulkhead(),
    )
    monkeypatch.setenv("EUROGAS_NEXUS_PUBLIC_API_TOKEN", "wave12-test-token")

    client = TestClient(create_app())
    headers = {"Authorization": "Bearer wave12-test-token"}

    resp = client.post(
        "/api/portfolio/margin-stress",
        headers=headers,
        json={
            "reporting_currency": "EUR",
            "positions": [
                {
                    "ccp": "ICE_CLEAR_EUROPE",
                    "hub": "TTF",
                    "tenor": "2026-12",
                    "net_mwh": -10000,
                    "mark_price": 35.0,
                }
            ],
            "posted_collateral": 50000,
            "available_liquidity": 200000,
        },
    )
    assert resp.status_code == 503
    assert resp.headers.get("retry-after") == "2"
    detail = resp.json().get("detail") or {}
    assert detail.get("code") == "quant_bulkhead_full"

    resp_pnl = client.post(
        "/api/portfolio/pnl-explain",
        headers=headers,
        json={
            "reporting_currency": "EUR",
            "prior_positions": [
                {"hub": "TTF", "tenor": "2026-12", "net_mwh": 1000, "currency": "EUR"}
            ],
            "prior_prices": {"TTF:2026-12": 34.0},
            "today_prices": {"TTF:2026-12": 35.0},
        },
    )
    assert resp_pnl.status_code == 503
    assert resp_pnl.headers.get("retry-after") == "2"


def test_solve_cached_matches_canonical_solve_signature_and_rebinds_composed(monkeypatch) -> None:
    @dataclass
    class _FakeSolved:
        composed: object
        result: object
        late: dict

    d1 = date(2026, 11, 1)
    book = Book(
        days=(d1,),
        currency="EUR",
        inflows=(Inflow("s1", "contract", "TTF", d1, 0.0, 100.0, 25.0),),
        outflows=(Outflow("o1", "sale", "TTF", d1, 100.0, 0.0, 35.0),),
    )
    c1 = whole_book_run.Composed(book=book, today=d1)
    c2 = whole_book_run.Composed(book=book, today=d1)

    seen_kwargs: list[dict] = []

    def canonical_solve(composed, *, read_ms=0.0, started=None, budget=None):
        seen_kwargs.append({"read_ms": read_ms, "started": started, "budget": budget})
        return _FakeSolved(composed=composed, result=SimpleNamespace(ok=True), late={})

    replace_in_run(monkeypatch, "solve", canonical_solve)
    reset_default_whole_book_cache()
    cache = default_whole_book_cache(max_entries=4)

    import time

    now_pc = time.perf_counter()
    first = solve_cached(c1, cache=cache, read_ms=12.5, started=now_pc, budget=30.0)
    second = solve_cached(c2, cache=cache, read_ms=8.0, started=now_pc, budget=30.0)

    assert len(seen_kwargs) == 1
    assert seen_kwargs[0] == {"read_ms": 12.5, "started": now_pc, "budget": 30.0}
    assert first.composed is c1
    assert second.composed is c2  # Rebound to fresh Composed, never holding stale session
    assert second.result is first.result
    assert cache.stats().hits == 1

    # An already-spent budget must bypass cache so BudgetSpent is never masked.
    spent = solve_cached(c2, cache=cache, read_ms=121_000.0, started=now_pc - 121.0, budget=30.0)
    assert spent is not None
    assert len(seen_kwargs) == 2
    reset_default_whole_book_cache()


def test_pg_notify_drain_and_listen_lifecycle() -> None:
    # SQLite engine cleanly returns False without opening a raw PG listener.
    sqlite_engine = SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))
    assert listen_pg_channel(sqlite_engine, LIVE_WAKE_CHANNEL, lambda *_: None) is False

    # Invalid channel name fails closed before touching engine.
    with pytest.raises(ValueError, match="Invalid PostgreSQL NOTIFY channel"):
        listen_pg_channel(sqlite_engine, "bad; DROP TABLE x", lambda *_: None)

    # Simulated PostgreSQL driver connection drains notifications and stops cleanly.
    cursor = MagicMock()
    cursor.fetchall.return_value = [(1,)]
    driver_conn = SimpleNamespace(
        autocommit=False,
        notifications=deque([(42, LIVE_WAKE_CHANNEL, '{"topic":"quotes"}')]),
        cursor=lambda: cursor,
    )
    raw_conn = MagicMock()
    raw_conn.driver_connection = driver_conn
    pg_engine = SimpleNamespace(
        dialect=SimpleNamespace(name="postgresql"),
        raw_connection=lambda: raw_conn,
    )

    received: list[tuple[str, str]] = []
    calls = 0

    def should_continue() -> bool:
        nonlocal calls
        calls += 1
        return calls == 1

    ran = listen_pg_channel(
        pg_engine,
        LIVE_WAKE_CHANNEL,
        lambda ch, payload: received.append((ch, payload)),
        should_continue=should_continue,
        poll_timeout_seconds=0.01,
    )
    assert ran is True
    assert driver_conn.autocommit is True
    assert received == [(LIVE_WAKE_CHANNEL, '{"topic":"quotes"}')]
    raw_conn.close.assert_called_once()

    # Empty notification queue after drain returns [].
    assert drain_pg_notifications(driver_conn, timeout_seconds=0.01) == []


def test_upsert_market_quotes_triggers_pg_notify_helper(monkeypatch) -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from eurogas_nexus.db.base import Base
    from eurogas_nexus.db.models import MarketQuoteRecord  # noqa: F401
    from eurogas_nexus.db.repositories.market_intelligence import upsert_market_quotes

    notified: list[str] = []
    monkeypatch.setattr(
        "eurogas_nexus.db.pg_notify.notify_live_topic",
        lambda session, topic, **kw: notified.append(topic) or False,
    )

    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        t0 = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
        count = upsert_market_quotes(
            session,
            [
                {
                    "quote_id": "q-w12-1",
                    "source_system": "Trayport",
                    "source_record_id": "rec-w12-1",
                    "venue": "ICE",
                    "instrument_id": "ICE-TTF-Dec-26",
                    "hub": "TTF",
                    "product": "Dec-26",
                    "delivery_start_utc": datetime(2026, 12, 1, 5, 0, tzinfo=UTC),
                    "delivery_end_utc": datetime(2027, 1, 1, 5, 0, tzinfo=UTC),
                    "bid_price": 35.1,
                    "ask_price": 35.3,
                    "last_price": 35.2,
                    "currency": "EUR",
                    "unit": "MWh",
                    "observed_at_utc": t0,
                    "received_at_utc": t0,
                    "source_reference": "feed:Trayport",
                    "freshness": "streaming",
                    "quality_score": 1.0,
                    "simulated": False,
                }
            ],
        )
        assert count == 1
        assert notified == ["quotes"]
    engine.dispose()


def test_whole_book_cache_replaces_not_mutates() -> None:
    cache = WholeBookSolveCache(max_entries=2)
    assert cache.stats().max_entries == 2
