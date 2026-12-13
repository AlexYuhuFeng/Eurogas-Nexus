"""The one-to-one rule between provisional trades and the ETRM's bookings (D44)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

from eurogas_nexus.domain.deals.bookings import BookingSide, TradeSide, compare, match

DAY = date(2026, 11, 26)


def _trade(key="ICE:1", **changes) -> TradeSide:
    venue, trade_id = key.split(":", 1)
    base = TradeSide(
        deal_key=key, venue=venue, venue_trade_id=trade_id, status="live", origin="file",
        trader="trader.a", counterparty="", cleared=True, hub="TTF", product="Dec-26",
        side="buy", first_day=date(2026, 12, 1), last_day=date(2026, 12, 31),
        total_mwh=Decimal("3720"), price_per_mwh=Decimal("31.25"), currency="EUR",
        book_id="desk-a", trade_date=DAY,
    )
    return replace(base, **changes)


def _booking(booking_id="E-1", **changes) -> BookingSide:
    base = BookingSide(
        booking_id=booking_id, status="booked", external_reference="", venue="",
        venue_reference="", trader="trader.a", counterparty="ICE Endex", hub="TTF",
        product="Dec-26", side="buy", first_day=date(2026, 12, 1), last_day=date(2026, 12, 31),
        total_mwh=Decimal("3720"), price_per_mwh=Decimal("31.25"), currency="EUR",
        book_id="desk-a", trade_date=DAY,
    )
    return replace(base, **changes)


def test_the_nexus_id_comes_before_the_venue_reference_and_each_side_pairs_once():
    trades = [_trade("ICE:1"), _trade("EEX:1")]
    bookings = [
        _booking("E-2", venue_reference="1"),
        _booking("E-1", external_reference="eex:1"),  # case does not matter
    ]
    result = match(trades, bookings)
    assert result.pairs["EEX:1"].booking_id == "E-1"
    assert result.matched_by["EEX:1"] == "nexus_id"
    # The venue's reference 1 fits both trades; EEX:1 is taken, so ICE:1.
    assert result.pairs["ICE:1"].booking_id == "E-2"
    assert result.matched_by["ICE:1"] == "venue_reference"


def test_a_venue_named_on_the_booking_must_be_the_trades():
    result = match([_trade("ICE:1")], [_booking("E-1", venue="EEX", venue_reference="1")])
    assert result.pairs == {}


def test_no_pairing_by_terms_a_booking_without_a_reference_is_the_etrm_only():
    comparison = compare([_trade("ICE:1")], [_booking("E-1")])
    assert sorted(d["kind"] for d in comparison.differences) == ["etrm_only", "not_booked"]


def test_only_what_differs_is_listed_within_the_tolerances():
    agreed = compare([_trade("ICE:1")],
                     [_booking("E-1", external_reference="ICE:1",
                               total_mwh=Decimal("3720.004"),
                               price_per_mwh=Decimal("31.2504"))])
    assert agreed.differences == [] and agreed.agreed == 1
    differs = compare([_trade("ICE:1")],
                      [_booking("E-1", external_reference="ICE:1", price_per_mwh=Decimal("31.3"),
                                side="sell")])
    [item] = differs.differences
    assert item["kind"] == "field_differs"
    assert [f["field"] for f in item["fields"]] == ["side", "price"]
    assert item["fields"][1] == {"field": "price", "ours": "31.25", "etrm": "31.3",
                                 "unit": "EUR/MWh"}


def test_cancellations_cancelled_on_both_sides_agree_and_one_sided_ones_differ():
    cancelled = _trade("ICE:1", status="cancelled")
    assert compare([cancelled], []).differences == []  # never booked, cancelled here
    assert compare([], [_booking("E-1", status="cancelled")]).differences == []
    both = compare([cancelled], [_booking("E-1", external_reference="ICE:1",
                                          status="cancelled")])
    assert both.differences == []
    one = compare([_trade("ICE:1")], [_booking("E-1", external_reference="ICE:1",
                                               status="cancelled")])
    assert one.differences[0]["fields"][0] == {"field": "status", "ours": "live",
                                               "etrm": "cancelled", "unit": None}


def test_a_trade_taken_from_a_booking_stays_paired_with_it():
    taken = _trade("ETRM:E-9", origin="etrm", etrm_booking_id="E-9")
    result = match([taken], [_booking("E-9")])
    assert result.matched_by == {"ETRM:E-9": "taken"}
    # Only a version that came from the ETRM is held to the booking it was taken from.
    other = _trade("ICE:1", etrm_booking_id="E-9")
    assert match([other], [_booking("E-9")]).pairs == {}
