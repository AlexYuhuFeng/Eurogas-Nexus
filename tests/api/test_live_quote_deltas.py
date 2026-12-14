"""The quote deltas a ``prices`` change event carries: enough to find the series' row.

A tick is a new ``quote_id``, so a client cannot match a delta to its board row by id: the delta
carries the whole series key (hub, product, delivery window, source), and says how many deltas
the batch held when the event carries fewer (``quotes_total``), so a client re-reads then.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from eurogas_nexus.api.routes.public import streaming
from eurogas_nexus.api.routes.public.streaming import _LiveStream

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)


def _row(n: int, at: datetime) -> dict:
    return {
        "quote_id": f"tick-x-{n}",
        "hub": "TTF",
        "product": "day-ahead",
        "bid_price": 30.0 + n,
        "ask_price": 31.0 + n,
        "last_price": None,
        "currency": "EUR",
        "source_system": "EEX",
        "observed_at_utc": at,
        "instrument_id": "EEX-TTF-DA",
        "delivery_start_utc": NOW + timedelta(days=1),
        "delivery_end_utc": NOW + timedelta(days=2),
    }


def _payload(chunk: str) -> dict:
    data = [line for line in chunk.splitlines() if line.startswith("data:")][0]
    return json.loads(data[len("data:"):])


def test_a_pushed_delta_carries_the_series_key() -> None:
    stream = _LiveStream(("prices",), NOW, False, None, None)
    (chunk,) = stream.push_quotes([_row(1, NOW + timedelta(seconds=1))])
    delta = _payload(chunk)["quotes"][0]
    assert delta["quote_id"] == "tick-x-1"
    assert (delta["hub"], delta["product"], delta["source_system"]) == ("TTF", "day-ahead", "EEX")
    assert delta["delivery_start_utc"].startswith("2026-12-10")
    assert delta["delivery_end_utc"].startswith("2026-12-11")
    assert delta["instrument_id"] == "EEX-TTF-DA"
    assert _payload(chunk)["quotes_total"] == 1


def test_a_batch_of_a_few_events_is_sent_whole_over_several_events() -> None:
    # A whole-curve requote (some 180 quotes) used to be cut at one event's 50 deltas, and the
    # cut made every open board re-read the whole market projection.
    stream = _LiveStream(("prices",), NOW, False, None, None)
    count = streaming.LIVE_QUOTES_PER_EVENT * 3 + 7
    rows = [_row(n, NOW + timedelta(seconds=1 + n)) for n in range(count)]
    chunks = stream.push_quotes(rows)
    bodies = [_payload(chunk) for chunk in chunks]
    assert len(bodies) == 4
    assert all(len(body["quotes"]) == body["quotes_total"] for body in bodies)
    assert all(len(body["quotes"]) <= streaming.LIVE_QUOTES_PER_EVENT for body in bodies)
    sent = [delta["quote_id"] for body in bodies for delta in body["quotes"]]
    assert sorted(sent) == sorted(row["quote_id"] for row in rows)


def test_a_batch_larger_than_the_events_carry_says_how_many_there_were() -> None:
    stream = _LiveStream(("prices",), NOW, False, None, None)
    count = streaming.LIVE_QUOTES_PER_EVENT * streaming.LIVE_QUOTE_EVENTS_PER_BATCH + 1
    rows = [_row(n, NOW + timedelta(seconds=1 + n)) for n in range(count)]
    (chunk,) = stream.push_quotes(rows)
    body = _payload(chunk)
    assert len(body["quotes"]) == streaming.LIVE_QUOTES_PER_EVENT
    assert body["quotes_total"] == count


def test_a_row_at_or_before_the_stream_cursor_is_not_pushed_again() -> None:
    stream = _LiveStream(("prices",), NOW, False, None, None)
    assert stream.push_quotes([_row(1, NOW)]) == []
    assert len(stream.push_quotes([_row(2, NOW + timedelta(seconds=5))])) == 1
    assert stream.push_quotes([_row(3, NOW + timedelta(seconds=5))]) == []


# --- quotes another process wrote: the poll's notice carries them ------------------------------


def _store(rows: list[dict], observations: int = 0):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import StaticPool

    import eurogas_nexus.db.models  # noqa: F401  (registers every table)
    from eurogas_nexus.db.base import Base
    from eurogas_nexus.db.models import MarketObservationRecord, MarketQuoteRecord

    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        for row in rows:
            session.add(MarketQuoteRecord(
                **row, source_record_id=None, venue="EEX", bid_quantity_mwh=None,
                ask_quantity_mwh=None, unit="EUR/MWh", received_at_utc=row["observed_at_utc"],
                source_reference="fixture", freshness="live", quality_score=1.0, simulated=False,
            ))
        for n in range(observations):
            at = NOW + timedelta(seconds=1 + n)
            session.add(MarketObservationRecord(
                observation_id=f"obs-{n}", market_venue="EEX", product="TTF Day-Ahead",
                price=30.0, unit="EUR/MWh", currency="EUR", period_start_utc=at,
                period_end_utc=at, observed_at_utc=at, source_system="EEX",
                source_reference="fixture", source_record_id=f"obs-{n}", freshness="live",
                quality_score=1.0, research_only=True, metadata_json={},
            ))
        session.commit()
    return engine


def _poll(engine, principal=None) -> list[dict]:
    from sqlalchemy.orm import Session

    from eurogas_nexus.api.routes.public.streaming import StreamGuard
    from eurogas_nexus.application.live_topics import Reads

    guard = None if principal is None else StreamGuard("live", principal)
    stream = _LiveStream(("prices",), NOW, False, guard, None)
    with Session(engine) as session:
        reads = Reads(session)
        stream.want(reads)
        chunks, _done = stream.poll(reads)
    return [
        _payload(chunk) for chunk in chunks if "event: change" in chunk
    ]


def test_a_polled_prices_notice_carries_the_quotes_another_process_wrote() -> None:
    rows = [_row(n, NOW + timedelta(seconds=1 + n)) for n in range(3)]
    (body,) = _poll(_store(rows))
    assert body["topic"] == "prices"
    assert body["quotes_total"] == len(body["quotes"]) == 3
    delta = next(item for item in body["quotes"] if item["quote_id"] == "tick-x-2")
    assert (delta["hub"], delta["product"], delta["bid_price"]) == ("TTF", "day-ahead", 32.0)
    assert delta["observed_at_utc"].endswith("+00:00")  # an instant, never a local time


def test_a_polled_notice_carries_only_the_quotes_the_reader_may_see() -> None:
    from eurogas_nexus.security.identity import AuthenticatedPrincipal

    def reader(*scopes: str) -> AuthenticatedPrincipal:
        return AuthenticatedPrincipal(
            principal_id="p-x", name="p-x", principal_type="USER", role="ANALYST",
            status="ACTIVE", data_scopes=scopes, roles=("ANALYST",), auth_method="session",
        )

    rows = [_row(1, NOW + timedelta(seconds=1)),
            {**_row(2, NOW + timedelta(seconds=2)), "source_system": "ICE_ENDEX"}]
    engine = _store(rows)
    (body,) = _poll(engine, reader("EEX"))
    assert [delta["source_system"] for delta in body["quotes"]] == ["EEX"]
    assert _poll(engine, reader("NONE")) == []


def test_a_polled_notice_stays_bare_when_something_else_moved_the_prices() -> None:
    # A market observation (a settlement, a published price) is not a quote delta: the board
    # re-reads, as before.
    rows = [_row(1, NOW + timedelta(seconds=1))]
    (body,) = _poll(_store(rows, observations=1))
    assert "quotes" not in body
