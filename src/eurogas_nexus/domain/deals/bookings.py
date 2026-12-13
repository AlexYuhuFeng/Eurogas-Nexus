"""The ETRM's bookings against the desk's provisional trades: one to one, only what differs.

The ETRM is the record of every trade (D44). Nexus keeps a provisional copy of the
desk's trades so it can work during the day; when the ETRM's bookings are read, each booking
replaces its trade. A trade and a booking are the same trade when, in this order:

1. the trade is the ETRM's booking taken by a person earlier (``taken``: the trade's version
   came from that booking);
2. the booking's external reference carries the trade's Nexus id (``nexus_id``: the deal key,
   ``ICE:9100001``);
3. else the booking's venue reference is the trade's venue trade id (``venue_reference``), and
   the venue too where the booking names one.

Each trade and each booking pairs at most once. There is no pairing by terms: a booking that
carries neither reference is booked in the ETRM only, and the trade it might be stays
provisional, both listed, so nobody has to trust a guess.

Only what does not match is an **open difference**, of three kinds:

- ``field_differs``: a pair whose economic fields differ (status, book, side, hub, delivery
  period, volume in MWh, price per MWh, counterparty); the ETRM's values win once a person
  takes the booking;
- ``not_booked``: a live trade the ETRM has not booked; it stays provisional;
- ``etrm_only``: a live booking with no trade here; taking it adds the trade as the ETRM has it.

A pair with no differing field is not listed and needs no note. Volumes are compared in MWh
over the period and prices per MWh in the trade's currency, in exact decimals, within the end
of day check's tolerances (rounding of a converted unit is not a difference).

ETRM 预订记录与临时交易一一匹配：仅列出不一致项（字段不同、ETRM 未预订、仅 ETRM 有），以 ETRM 为准。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from eurogas_nexus.domain.deals.eod import PRICE_TOLERANCE_PER_MWH, VOLUME_TOLERANCE_MWH

KINDS = ("field_differs", "not_booked", "etrm_only")
#: The fields compared for a pair, in the order a difference lists them.
COMPARED = ("status", "book", "side", "hub", "period", "volume", "price", "counterparty")
#: How a pair was found.
MATCHED_BY = ("taken", "nexus_id", "venue_reference")


@dataclass(frozen=True)
class TradeSide:
    """One current trade (a captured deal's current version) as the comparison reads it."""

    deal_key: str
    venue: str
    venue_trade_id: str
    status: str  # live | cancelled
    origin: str  # file | manual | etrm
    trader: str
    counterparty: str
    cleared: bool
    hub: str
    product: str
    side: str
    first_day: date
    last_day: date
    total_mwh: Decimal
    price_per_mwh: Decimal
    currency: str
    book_id: str | None
    trade_date: date
    #: The ETRM booking the trade was taken from or last matched (its deal number).
    etrm_booking_id: str | None = None


@dataclass(frozen=True)
class BookingSide:
    """One ETRM booking as stored from ``etrm.bookings.v1``."""

    booking_id: str
    status: str  # booked | cancelled
    external_reference: str
    venue: str
    venue_reference: str
    trader: str
    counterparty: str
    hub: str
    product: str
    side: str
    first_day: date
    last_day: date
    total_mwh: Decimal
    price_per_mwh: Decimal
    currency: str
    book_id: str | None
    trade_date: date


@dataclass
class Matching:
    """Which trade is which booking: deal key -> booking, and how each pair was found."""

    pairs: dict[str, BookingSide] = field(default_factory=dict)
    matched_by: dict[str, str] = field(default_factory=dict)


def _fold(text: str | None) -> str:
    return (text or "").strip().casefold()


def match(trades: list[TradeSide], bookings: list[BookingSide]) -> Matching:
    """Pair trades and bookings one to one (``taken``, then ``nexus_id``, then the venue's)."""

    out = Matching()
    used: set[str] = set()
    by_key = {_fold(trade.deal_key): trade for trade in trades}
    ordered = sorted(bookings, key=lambda item: item.booking_id)

    def pair(trade: TradeSide, booking: BookingSide, how: str) -> None:
        used.add(booking.booking_id)
        out.pairs[trade.deal_key] = booking
        out.matched_by[trade.deal_key] = how

    by_booking = {booking.booking_id: booking for booking in ordered}
    for trade in sorted(trades, key=lambda item: item.deal_key):
        if trade.origin != "etrm" or not trade.etrm_booking_id:
            continue
        booking = by_booking.get(trade.etrm_booking_id)
        if booking is not None and booking.booking_id not in used:
            pair(trade, booking, "taken")
    for booking in ordered:
        if booking.booking_id in used or not booking.external_reference:
            continue
        trade = by_key.get(_fold(booking.external_reference))
        if trade is not None and trade.deal_key not in out.pairs:
            pair(trade, booking, "nexus_id")
    by_venue_id: dict[str, list[TradeSide]] = {}
    for trade in sorted(trades, key=lambda item: item.deal_key):
        by_venue_id.setdefault(_fold(trade.venue_trade_id), []).append(trade)
    for booking in ordered:
        if booking.booking_id in used or not booking.venue_reference:
            continue
        candidates = [
            trade for trade in by_venue_id.get(_fold(booking.venue_reference), [])
            if trade.deal_key not in out.pairs
            and (not booking.venue or _fold(booking.venue) == _fold(trade.venue))
        ]
        if not candidates:
            continue
        # The same venue id in two venues without the booking naming one: the trade in the
        # booking's book first, then the lowest key, so the answer is stable.
        candidates.sort(key=lambda trade: (trade.book_id != booking.book_id, trade.deal_key))
        pair(candidates[0], booking, "venue_reference")
    return out


def _txt(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return "0" if text == "-0" else text


def difference_id(kind: str, deal_key: str | None, booking_id: str | None) -> str:
    text = f"booking|{kind}|{deal_key or ''}|{booking_id or ''}"
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _counterparty_differs(trade: TradeSide, booking: BookingSide) -> bool:
    theirs = _fold(booking.counterparty)
    ours = _fold(trade.counterparty or ("" if not trade.cleared else trade.venue))
    if not theirs or not ours:
        return bool(theirs) != bool(ours) and not trade.cleared
    return not (theirs == ours or theirs in ours or ours in theirs)


def differing_fields(trade: TradeSide, booking: BookingSide) -> list[dict[str, Any]]:
    """Each compared field whose two values differ: the field, ours, the ETRM's."""

    out: list[dict[str, Any]] = []

    def add(name: str, ours: Any, etrm: Any, unit: str | None = None) -> None:
        out.append({"field": name, "ours": ours, "etrm": etrm, "unit": unit})

    booked_status = "cancelled" if booking.status == "cancelled" else "live"
    if trade.status != booked_status:
        add("status", trade.status, booked_status)
    if (trade.book_id or "") != (booking.book_id or ""):
        add("book", trade.book_id, booking.book_id)
    if trade.side != booking.side:
        add("side", trade.side, booking.side)
    if trade.hub != booking.hub:
        add("hub", trade.hub, booking.hub)
    if (trade.first_day, trade.last_day) != (booking.first_day, booking.last_day):
        add("period", f"{trade.first_day.isoformat()}..{trade.last_day.isoformat()}",
            f"{booking.first_day.isoformat()}..{booking.last_day.isoformat()}")
    if abs(trade.total_mwh - booking.total_mwh) > VOLUME_TOLERANCE_MWH:
        add("volume", _txt(trade.total_mwh), _txt(booking.total_mwh), "MWh")
    if (trade.currency != booking.currency
            or abs(trade.price_per_mwh - booking.price_per_mwh) > PRICE_TOLERANCE_PER_MWH):
        add("price", _txt(trade.price_per_mwh), _txt(booking.price_per_mwh),
            f"{booking.currency}/MWh" if trade.currency == booking.currency
            else f"{trade.currency}/MWh | {booking.currency}/MWh")
    if _counterparty_differs(trade, booking):
        add("counterparty", trade.counterparty or trade.venue, booking.counterparty)
    return out


def trade_view(trade: TradeSide) -> dict[str, Any]:
    return {
        "deal_key": trade.deal_key, "venue": trade.venue, "venue_trade_id": trade.venue_trade_id,
        "status": trade.status, "trader": trade.trader,
        "counterparty": trade.counterparty or None, "cleared": trade.cleared, "hub": trade.hub,
        "product": trade.product, "side": trade.side,
        "delivery_start": trade.first_day.isoformat(), "delivery_end": trade.last_day.isoformat(),
        "total_mwh": _txt(trade.total_mwh), "price_per_mwh": _txt(trade.price_per_mwh),
        "currency": trade.currency, "book_id": trade.book_id,
        "trade_date": trade.trade_date.isoformat(),
    }  # fmt: skip


def booking_view(booking: BookingSide) -> dict[str, Any]:
    return {
        "booking_id": booking.booking_id, "status": booking.status,
        "external_reference": booking.external_reference or None,
        "venue": booking.venue or None, "venue_reference": booking.venue_reference or None,
        "trader": booking.trader or None, "counterparty": booking.counterparty or None,
        "hub": booking.hub, "product": booking.product, "side": booking.side,
        "delivery_start": booking.first_day.isoformat(),
        "delivery_end": booking.last_day.isoformat(), "total_mwh": _txt(booking.total_mwh),
        "price_per_mwh": _txt(booking.price_per_mwh), "currency": booking.currency,
        "book_id": booking.book_id, "trade_date": booking.trade_date.isoformat(),
    }  # fmt: skip


@dataclass
class Comparison:
    matching: Matching
    differences: list[dict[str, Any]] = field(default_factory=list)
    #: Pairs with no differing field (booked as captured).
    agreed: int = 0

    def counts(self) -> dict[str, int]:
        out = dict.fromkeys(KINDS, 0)
        for item in self.differences:
            out[item["kind"]] += 1
        return out


def compare(trades: list[TradeSide], bookings: list[BookingSide]) -> Comparison:
    """Match (``match``) and list the open differences, nothing else."""

    matching = match(trades, bookings)
    result = Comparison(matching=matching)
    paired = {booking.booking_id for booking in matching.pairs.values()}
    for trade in trades:
        booking = matching.pairs.get(trade.deal_key)
        if booking is None:
            if trade.status == "cancelled":
                continue  # cancelled here and never booked: as it should be
            result.differences.append({
                "id": difference_id("not_booked", trade.deal_key, None),
                "kind": "not_booked", "deal_key": trade.deal_key, "etrm_booking_id": None,
                "hub": trade.hub, "product": trade.product, "book_id": trade.book_id,
                "matched_by": None, "fields": [], "trade": trade_view(trade), "booking": None,
                "can_take": False,
            })
            continue
        fields = differing_fields(trade, booking)
        if not fields:
            result.agreed += 1
            continue
        result.differences.append({
            "id": difference_id("field_differs", trade.deal_key, booking.booking_id),
            "kind": "field_differs", "deal_key": trade.deal_key,
            "etrm_booking_id": booking.booking_id, "hub": trade.hub, "product": trade.product,
            "book_id": trade.book_id, "matched_by": matching.matched_by[trade.deal_key],
            "fields": fields, "trade": trade_view(trade), "booking": booking_view(booking),
            "can_take": True,
        })
    for booking in bookings:
        if booking.booking_id in paired or booking.status == "cancelled":
            continue
        result.differences.append({
            "id": difference_id("etrm_only", None, booking.booking_id),
            "kind": "etrm_only", "deal_key": None, "etrm_booking_id": booking.booking_id,
            "hub": booking.hub, "product": booking.product, "book_id": booking.book_id,
            "matched_by": None, "fields": [], "trade": None, "booking": booking_view(booking),
            "can_take": True,
        })
    result.differences.sort(key=lambda item: (
        KINDS.index(item["kind"]), item["hub"] or "",
        item["deal_key"] or item["etrm_booking_id"] or ""))
    return result
