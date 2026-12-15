"""Wave 9 tests: nanosecond ordering, FeedIntegrityGuard, PG Feed stitcher & bulk upsert."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from eurogas_nexus.application.market_ticks import quote_row
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models.market_intelligence import MarketQuoteRecord
from eurogas_nexus.db.repositories.market_intelligence import (
    _latest_quotes,
    upsert_market_quotes,
)
from eurogas_nexus.domain.market.feed_integrity import (
    FeedIntegrityGuard,
    StampedUpdate,
    TickOrderingKey,
    parse_nanosecond_timestamp,
    stitch_snapshot_and_stream,
)


def test_parse_nanosecond_timestamp_preserves_sub_microsecond_ordering() -> None:
    dt_a, ns_a = parse_nanosecond_timestamp("2026-11-10T09:14:22.123456100Z")
    dt_b, ns_b = parse_nanosecond_timestamp("2026-11-10T09:14:22.123456789Z")
    # Same microsecond datetime, distinct nanosecond epochs!
    assert dt_a == dt_b
    assert ns_b - ns_a == 689

    dt_roundtrip, ns_roundtrip = parse_nanosecond_timestamp(ns_b)
    assert dt_roundtrip == dt_b
    assert ns_roundtrip == ns_b

    key_a = TickOrderingKey.from_tick(observed_at_utc=dt_a, venue_ts_ns=ns_a, venue_sequence_num=10)
    key_b = TickOrderingKey.from_tick(observed_at_utc=dt_b, venue_ts_ns=ns_b, venue_sequence_num=11)
    assert key_a < key_b

    with pytest.raises(ValueError, match="out of range"):
        parse_nanosecond_timestamp(-1)


def test_feed_integrity_guard_gaps_crossed_books_and_staleness_circuit_breaker() -> None:
    guard = FeedIntegrityGuard(
        stale_after_seconds=30.0,
        halt_after_seconds=120.0,
        max_spread_pct=0.10,
    )
    t0 = datetime(2026, 11, 10, 9, 0, 0, tzinfo=UTC)

    # 1. Clean tick -> LIVE.
    v1 = guard.observe_tick(
        source_system="ICE_Endex",
        venue="ICE",
        channel="TTF-FM",
        observed_at_utc=t0,
        received_at_utc=t0,
        venue_sequence_num=100,
        bid=34.50,
        ask=34.60,
    )
    assert v1.accepted is True
    assert v1.channel_state == "LIVE"

    # 2. Crossed book rejected without advancing sequence watermark.
    v_cross = guard.observe_tick(
        source_system="ICE_Endex",
        venue="ICE",
        channel="TTF-FM",
        observed_at_utc=t0 + timedelta(seconds=1),
        received_at_utc=t0 + timedelta(seconds=1),
        venue_sequence_num=101,
        bid=35.00,
        ask=34.80,
    )
    assert v_cross.accepted is False
    assert "crossed_book" in v_cross.reasons

    # 3. Duplicate / out-of-order sequence rejected.
    v_dup = guard.observe_tick(
        source_system="ICE_Endex",
        venue="ICE",
        channel="TTF-FM",
        observed_at_utc=t0 + timedelta(seconds=2),
        received_at_utc=t0 + timedelta(seconds=2),
        venue_sequence_num=100,
        bid=34.55,
        ask=34.65,
    )
    assert v_dup.accepted is False
    assert v_dup.out_of_order is True
    assert "duplicate_sequence" in v_dup.reasons

    # 4. Sequence gap (100 -> 105, 4 messages missing) flips channel to DEGRADED.
    v_gap = guard.observe_tick(
        source_system="ICE_Endex",
        venue="ICE",
        channel="TTF-FM",
        observed_at_utc=t0 + timedelta(seconds=3),
        received_at_utc=t0 + timedelta(seconds=3),
        venue_sequence_num=105,
        bid=34.70,
        ask=34.80,
    )
    assert v_gap.accepted is True
    assert v_gap.sequence_gap == 4
    assert v_gap.channel_state == "DEGRADED"

    # 5. Snapshot recovery restores LIVE.
    guard.acknowledge_snapshot_recovery(
        source_system="ICE_Endex", venue="ICE", channel="TTF-FM", recovered_seq=105
    )
    assert (
        guard.channel_health(
            source_system="ICE_Endex",
            venue="ICE",
            channel="TTF-FM",
            now_utc=t0 + timedelta(seconds=10),
        ).state
        == "LIVE"
    )

    # 6. Staleness circuit-breaker: 45s -> STALE, 150s -> HALTED.
    assert (
        guard.channel_health(
            source_system="ICE_Endex",
            venue="ICE",
            channel="TTF-FM",
            now_utc=t0 + timedelta(seconds=48),
        ).state
        == "STALE"
    )
    h_halted = guard.channel_health(
        source_system="ICE_Endex",
        venue="ICE",
        channel="TTF-FM",
        now_utc=t0 + timedelta(seconds=150),
    )
    assert h_halted.state == "HALTED"
    assert h_halted.total_gaps == 1
    assert h_halted.total_gap_messages == 4
    assert h_halted.as_dict()["state"] == "HALTED"


def test_snapshot_stream_stitcher_reconciles_overlapping_updates_cleanly() -> None:
    # Snapshot taken at REPEATABLE READ watermark sequence 50.
    snapshot = [
        StampedUpdate("TTF:2026-12", epoch_ns=1_000, sequence_num=48, payload=34.10),
        StampedUpdate("THE:2026-12", epoch_ns=1_100, sequence_num=50, payload=35.00),
    ]
    # Concurrent live stream captured during snapshot query: seq 49 & 50 (already in snapshot),
    # seq 51 (newer TTF), seq 52 (newer TTF again), seq 54 (gap -> 53 missing!).
    stream = [
        StampedUpdate("TTF:2026-12", epoch_ns=1_050, sequence_num=49, payload=34.15),
        StampedUpdate("THE:2026-12", epoch_ns=1_100, sequence_num=50, payload=35.00),
        StampedUpdate("TTF:2026-12", epoch_ns=1_300, sequence_num=52, payload=34.45),
        StampedUpdate("TTF:2026-12", epoch_ns=1_200, sequence_num=51, payload=34.30),
        StampedUpdate("NBP:2026-12", epoch_ns=1_500, sequence_num=54, payload=36.20),
    ]

    stitched = stitch_snapshot_and_stream(snapshot, stream, snapshot_watermark_seq=50)
    assert stitched.dropped_stale_count == 2  # seq 49 & 50 skipped
    assert stitched.applied_stream_count == 3  # seq 51, 52, 54 applied in order
    assert stitched.sequence_gap_detected is True  # seq 53 missing between 52 and 54
    assert stitched.watermark_seq == 54
    assert stitched.state["TTF:2026-12"].payload == pytest.approx(34.45)
    assert stitched.state["THE:2026-12"].payload == pytest.approx(35.00)
    assert stitched.state["NBP:2026-12"].payload == pytest.approx(36.20)


def test_bulk_upsert_market_quotes_and_nanosecond_latest_tiebreak() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine)

    t0 = datetime(2026, 11, 10, 9, 14, 22, 123456, tzinfo=UTC)
    deliv_start = datetime(2026, 12, 1, 5, 0, tzinfo=UTC)
    deliv_end = datetime(2027, 1, 1, 5, 0, tzinfo=UTC)

    def _row(qid: str, bid: float, ns: int, seq: int) -> dict:
        return {
            "quote_id": qid,
            "source_system": "ICE_Endex",
            "source_record_id": f"rec-{qid}",
            "venue": "ICE",
            "instrument_id": "ICE-TTF-2026-12",
            "hub": "TTF",
            "product": "2026-12",
            "delivery_start_utc": deliv_start,
            "delivery_end_utc": deliv_end,
            "bid_price": bid,
            "ask_price": bid + 0.10,
            "currency": "EUR",
            "unit": "MWh",
            "observed_at_utc": t0,
            "received_at_utc": t0,
            "source_reference": "feed:ICE_Endex",
            "freshness": "streaming",
            "quality_score": 1.0,
            "simulated": False,
            "venue_ts_ns": ns,
            "venue_sequence_num": seq,
        }

    with SessionLocal() as session:
        # Batch with 50 distinct quotes + 1 intra-batch duplicate quote_id where higher seq wins.
        batch = [
            _row(f"q-{i:03d}", 34.0 + i * 0.01, 1_794_302_062_123_456_000 + i, i)
            for i in range(50)
        ]
        batch.append(_row("q-005", 39.99, 1_794_302_062_123_456_999, 999))
        written = upsert_market_quotes(session, batch)
        assert written == 51

        # Second bulk upsert updates q-010 cleanly via ON CONFLICT DO UPDATE.
        upsert_market_quotes(
            session, [_row("q-010", 41.25, 1_794_302_062_123_456_888, 888)]
        )
        session.commit()

        rows = session.query(MarketQuoteRecord).all()
        assert len(rows) == 50
        by_id = {r.quote_id: r for r in rows}
        assert by_id["q-005"].bid_price == pytest.approx(39.99)
        assert by_id["q-005"].venue_sequence_num == 999
        assert by_id["q-010"].bid_price == pytest.approx(41.25)

        # _latest_quotes picks q-005 (highest venue_ts_ns / venue_sequence_num) deterministically.
        winners = _latest_quotes(rows)
        assert len(winners) == 1
        assert winners[0].quote_id == "q-005"


def test_quote_row_preserves_9digit_nanosecond_timestamp_and_sequence() -> None:
    received = datetime(2026, 11, 10, 9, 15, 0, tzinfo=UTC)
    row = quote_row(
        "Trayport",
        False,
        {
            "hub": "TTF",
            "product": "Dec-26",
            "bid": 34.50,
            "ask": 34.60,
            "exchange_time": "2026-11-10T09:14:22.123456789Z",
            "sequence": 4201,
        },
        received,
    )
    assert row["venue_sequence_num"] == 4201
    assert row["venue_ts_ns"] is not None
    assert row["venue_ts_ns"] % 1_000 == 789
    assert row["observed_at_utc"].microsecond == 123456
