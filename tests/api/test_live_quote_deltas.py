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


def test_a_batch_larger_than_the_event_says_how_many_there_were() -> None:
    stream = _LiveStream(("prices",), NOW, False, None, None)
    count = streaming.LIVE_QUOTES_PER_EVENT + 7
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
