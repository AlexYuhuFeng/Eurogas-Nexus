"""The ETRM's bookings: read once, matched one to one with the provisional trades (ADR 44).

The ETRM is the sole record of the desk's trades. Its bookings come in through one input, the
import contract ``etrm.bookings.v1`` (a file dropped on Close the business day, or the
operator's ``scripts/ops/import_contract_file.py``), and every booking is stored in
``etrm_bookings``, not just the file's name. After each read, and after every capture of a
trade, the trades of the days concerned are matched with the bookings
(``domain/deals/bookings``): a matched trade is **booked** (with the ETRM's deal number and
when it was booked), every other trade stays **provisional**.

Only what does not match is an open difference: a field that differs, a trade the ETRM has not
booked, a booking with no trade here. A person takes the ETRM's booking for a difference
(``take_booking``): the trade gets a new version with the ETRM's values (the earlier version is
kept), or, for a booking with no trade, the trade is added as the ETRM has it. Nexus never
changes the ETRM (AGENTS.md rule 8).

ETRM 预订记录：通过 etrm.bookings.v1 一次读取并逐条保存；
与临时交易一一匹配，只列出不一致项；以 ETRM 为准。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from eurogas_nexus.application.deal_capture import (
    DealCaptureError,
    actor_of,
    current_deals,
    day_status,
    dec,
    price_per_mwh,
)

CONTRACT_ID = "etrm.bookings.v1"
#: The system name a bookings file is read under when none is given (one ETRM per firm).
DEFAULT_SYSTEM = "ETRM"


# ----------------------------------------------------------------------------- reading


def booking_side(record):
    from eurogas_nexus.domain.deals.bookings import BookingSide
    from eurogas_nexus.domain.deals.parse import price_factor

    return BookingSide(
        booking_id=record.booking_id, status=record.status,
        external_reference=record.external_reference or "", venue=record.venue or "",
        venue_reference=record.venue_reference or "", trader=record.trader or "",
        counterparty=record.counterparty or "", hub=record.hub, product=record.product,
        side=record.side, first_day=record.delivery_start, last_day=record.delivery_end,
        total_mwh=Decimal(record.total_mwh),
        price_per_mwh=Decimal(record.price) * price_factor(record.price_unit,
                                                           f"{record.price_currency}/MWh"),
        currency=record.price_currency, book_id=record.book_id, trade_date=record.trade_date,
    )  # fmt: skip


def trade_side(record):
    from eurogas_nexus.domain.deals.bookings import TradeSide

    return TradeSide(
        deal_key=record.deal_key, venue=record.venue, venue_trade_id=record.venue_trade_id,
        status=record.status, origin=record.origin, trader=record.trader,
        counterparty=record.counterparty or "", cleared=record.cleared, hub=record.hub,
        product=record.product, side=record.side, first_day=record.delivery_start,
        last_day=record.delivery_end, total_mwh=Decimal(record.total_mwh),
        price_per_mwh=price_per_mwh(record), currency=record.price_currency,
        book_id=record.book_id, trade_date=record.trade_date,
        etrm_booking_id=record.etrm_booking_id,
    )  # fmt: skip


@dataclass
class DayComparison:
    day: date
    comparison: Any
    #: deal key -> current version, for every trade compared (the day's and those a booking
    #: of the day refers to).
    trades: dict[str, Any] = field(default_factory=dict)
    #: booking id -> stored booking, likewise.
    bookings: dict[str, Any] = field(default_factory=dict)

    def concerns_day(self, item: dict[str, Any]) -> bool:
        trade = self.trades.get(item.get("deal_key") or "")
        booking = self.bookings.get(item.get("etrm_booking_id") or "")
        return ((trade is not None and trade.trade_date == self.day)
                or (booking is not None and booking.trade_date == self.day))

    @property
    def differences(self) -> list[dict[str, Any]]:
        return [item for item in self.comparison.differences if self.concerns_day(item)]


def compare_day(session, day: date) -> DayComparison:
    """The day's trades and bookings, with those either side refers to on another day."""

    from sqlalchemy import func, or_

    from eurogas_nexus.db.models import CapturedDealRecord, EtrmBookingRecord
    from eurogas_nexus.domain.deals.bookings import compare

    trades = {record.deal_key: record for record in current_deals(session, day=day)}
    bookings = {
        record.booking_id: record
        for record in session.query(EtrmBookingRecord)
        .filter(EtrmBookingRecord.trade_date == day).all()
    }
    # A booking of the day that names a trade of another day, and the other way round.
    keys = {(record.external_reference or "").strip().upper() for record in bookings.values()}
    venue_ids = {(record.venue_reference or "").strip() for record in bookings.values()}
    keys.discard("")
    venue_ids.discard("")
    if keys or venue_ids:
        conditions = []
        if keys:
            conditions.append(func.upper(CapturedDealRecord.deal_key).in_(sorted(keys)))
        if venue_ids:
            conditions.append(CapturedDealRecord.venue_trade_id.in_(sorted(venue_ids)))
        for record in session.query(CapturedDealRecord).filter(
                CapturedDealRecord.superseded_at_utc.is_(None), or_(*conditions)):
            trades.setdefault(record.deal_key, record)
    if trades:
        day_trades = [record for record in trades.values() if record.trade_date == day]
        conditions = []
        deal_keys = sorted({record.deal_key.upper() for record in day_trades})
        trade_ids = sorted({record.venue_trade_id for record in day_trades})
        taken = sorted({record.etrm_booking_id for record in day_trades
                        if record.etrm_booking_id})
        if deal_keys:
            conditions.append(func.upper(EtrmBookingRecord.external_reference).in_(deal_keys))
        if trade_ids:
            conditions.append(EtrmBookingRecord.venue_reference.in_(trade_ids))
        if taken:
            conditions.append(EtrmBookingRecord.booking_id.in_(taken))
        if conditions:
            for record in session.query(EtrmBookingRecord).filter(or_(*conditions)):
                bookings.setdefault(record.booking_id, record)
    comparison = compare([trade_side(record) for record in trades.values()],
                         [booking_side(record) for record in bookings.values()])
    return DayComparison(day=day, comparison=comparison, trades=trades, bookings=bookings)


def _booked_at(booking) -> datetime:
    return booking.booked_at_utc or booking.first_read_at_utc


def refresh_booking_states(session, days, *, now: datetime | None = None) -> int:
    """Set each trade of ``days`` booked or provisional from the stored bookings.

    Returns how many trades changed state. Run after every read of the ETRM's bookings and
    after every capture of a trade, so the state shown is the state of what is stored.
    """

    changed = 0
    for day in sorted(set(days)):
        result = compare_day(session, day)
        pairs = result.comparison.matching.pairs
        for key, record in result.trades.items():
            if record.trade_date != day:
                continue
            booking = pairs.get(key)
            if booking is None:
                wanted = ("provisional", None, None)
            else:
                stored = result.bookings[booking.booking_id]
                wanted = ("booked", stored.booking_id, _booked_at(stored))
            held = (record.booking_state, record.etrm_booking_id, record.booked_at_utc)
            if held[0] != wanted[0] or held[1] != wanted[1] or (
                    wanted[2] is not None and _aware(held[2]) != _aware(wanted[2])):
                record.booking_state, record.etrm_booking_id, record.booked_at_utc = wanted
                changed += 1
    if changed:
        session.flush()
    return changed


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def last_read(session, day: date) -> dict[str, Any] | None:
    """When the ETRM's bookings of the day were last read, from which file, and how many."""

    from eurogas_nexus.db.models import EtrmBookingRecord

    rows = session.query(EtrmBookingRecord).filter(EtrmBookingRecord.trade_date == day).all()
    if not rows:
        return None
    latest = max(rows, key=lambda row: (_aware(row.last_read_at_utc), row.booking_key))
    return {
        "file_name": latest.file_name,
        "read_at_utc": _aware(latest.last_read_at_utc).isoformat(),
        "bookings": sum(1 for row in rows if row.status == "booked"),
        "cancelled": sum(1 for row in rows if row.status == "cancelled"),
    }


def bookings_digest(result: DayComparison) -> str:
    """A digest of the day's bookings as compared (what a close saw)."""

    text = "|".join(sorted(f"{row.booking_key}:{row.content_digest}"
                           for row in result.bookings.values() if row.trade_date == result.day))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def open_differences(session, day: date) -> dict[str, Any]:
    """The day's ETRM read and its open differences (only what does not match)."""

    from eurogas_nexus.domain.deals.bookings import KINDS

    result = compare_day(session, day)
    differences = result.differences
    day_trades = [record for record in result.trades.values() if record.trade_date == day]
    pairs = result.comparison.matching.pairs
    counts = dict.fromkeys(KINDS, 0)
    for item in differences:
        counts[item["kind"]] += 1
    return {
        "business_date": day.isoformat(),
        "read": last_read(session, day),
        "differences": differences,
        "counts": counts,
        "trades": len(day_trades),
        "booked": sum(1 for record in day_trades if record.deal_key in pairs),
        "provisional": sum(1 for record in day_trades
                           if record.deal_key not in pairs and record.status == "live"),
        "status": day_status(session, day),
    }


# ----------------------------------------------------------------------------- writing


def import_bookings(session, caller, content: bytes, *, file_name: str,
                    now: datetime | None = None) -> dict[str, Any]:
    """Read the ETRM's bookings export through ``etrm.bookings.v1`` and store every booking.

    Rows in books the caller does not hold are not read (listed as refused with the reason);
    the others are stored. The trades of the days the file covers are matched again. Audited
    (the contract's import event and the desk's own).
    """

    from eurogas_nexus.application.import_contracts import (
        SKIP_ROWS,
        ImportContractError,
        run_import,
    )
    from eurogas_nexus.db.repositories.audit import record_audit_event
    from eurogas_nexus.domain.deals.parse import decode

    now = now or datetime.now(UTC)
    if not content.strip():
        raise DealCaptureError("file_empty", "the file is empty")
    text = decode(content)
    try:
        report = run_import(CONTRACT_ID, text, system=DEFAULT_SYSTEM, file_name=file_name,
                            session=session, on_error=SKIP_ROWS, commit=True, now=now)
    except ImportContractError as exc:
        raise DealCaptureError(exc.code, exc.message) from exc
    data = report.as_dict()
    days = sorted(set(report.days))
    actor = actor_of(caller)
    record_audit_event(
        session, event_type="desk.deal_capture", principal=actor, action="deals.etrm_bookings",
        resource=f"etrm-bookings:{report.file_sha256[:16]}", outcome="recorded", now_utc=now,
        detail=(f"{file_name[:120]}: rows={report.rows} stored={report.accepted} "
                f"refused={len(report.refused)} created={report.created} "
                f"updated={report.updated} unchanged={report.unchanged} "
                f"cancelled={report.removed}; days {', '.join(d.isoformat() for d in days)}"),
    )
    return {
        "file_name": file_name,
        "import": data,
        "days": [d.isoformat() for d in days],
    }


def _booking_values(booking, *, trader: str) -> dict[str, str]:
    """A stored booking as manual-entry values (the one row shape every deal goes through)."""

    return {
        "trade_date": booking.trade_date.isoformat(),
        "trade_time": (_aware(booking.trade_time_utc).strftime("%Y-%m-%dT%H:%M:%S")
                       if booking.trade_time_utc else ""),
        "trader": trader, "counterparty": booking.counterparty or "", "hub": booking.hub,
        "product": booking.product, "delivery_start": booking.delivery_start.isoformat(),
        "delivery_end": booking.delivery_end.isoformat(), "side": booking.side,
        "volume": dec(booking.volume) or "", "volume_unit": booking.volume_unit,
        "price": dec(booking.price) or "", "price_unit": booking.price_unit,
        "status": "cancelled" if booking.status == "cancelled" else "live",
        "book": booking.book_id or "",
    }  # fmt: skip


def take_booking(session, caller, *, day: date, difference_id: str,
                 now: datetime | None = None) -> dict[str, Any]:
    """Take the ETRM's booking for one open difference: the ETRM wins. Audited.

    ``field_differs``: the trade gets a new version with the booking's values (its venue, id
    and trader stay; the earlier version is kept). ``etrm_only``: the trade is added as the
    ETRM booked it. ``not_booked`` has nothing to take (the trade stays provisional).
    """

    from eurogas_nexus.application.deal_capture import (
        MANUAL_FORMAT,
        _record_fields,
        _require_book,
        store_deal,
    )
    from eurogas_nexus.db.repositories.audit import record_audit_event
    from eurogas_nexus.domain.deals.parse import RowError, canonical_deal, hand_entry_row

    now = now or datetime.now(UTC)
    actor = actor_of(caller)
    result = compare_day(session, day)
    item = next((d for d in result.differences if d["id"] == difference_id), None)
    if item is None:
        raise DealCaptureError("difference_not_open",
                               "no such open difference on this day (taken already, or the "
                               "bookings changed); read the open differences again",
                               status=404)
    if item["kind"] == "not_booked":
        raise DealCaptureError("nothing_to_take",
                               "the ETRM has not booked this trade; it stays provisional until "
                               "the ETRM's bookings show it", status=409)
    booking = result.bookings[item["etrm_booking_id"]]
    _require_book(session, booking.book_id)
    if item["kind"] == "field_differs":
        current = result.trades[item["deal_key"]]
        values = _record_fields(current)
        values.update(_booking_values(booking, trader=current.trader))
        # The trade's own identity and when it was struck stay as captured.
        values["trade_date"] = current.trade_date.isoformat()
        values["trade_time"] = (current.trade_time_utc.isoformat()
                                if current.trade_time_utc else "")
        if not booking.counterparty:
            values["counterparty"] = current.counterparty or ""
    else:
        venue, trade_id = ((booking.venue, booking.venue_reference)
                           if booking.venue and booking.venue_reference
                           else (DEFAULT_SYSTEM, booking.booking_id))
        values = _booking_values(booking, trader=booking.trader or DEFAULT_SYSTEM)
        values.update({"venue": venue, "venue_trade_id": trade_id,
                       "cleared": "no" if booking.counterparty else "yes"})
    row = hand_entry_row(MANUAL_FORMAT, {k: v for k, v in values.items() if v != ""})
    try:
        deal = canonical_deal(row, file_name=None, default_trader=DEFAULT_SYSTEM,
                              book_id=booking.book_id, origin="etrm")
    except RowError as exc:
        raise DealCaptureError(exc.code, str(exc), field=exc.field, value=exc.value) from exc
    reason = f"the ETRM's booking {booking.booking_id} taken by {actor}"
    outcome = store_deal(session, deal, entered_by=actor, now=now, reason=reason)
    if outcome == "held_elsewhere":
        raise DealCaptureError("held_elsewhere", "this trade id is already captured in another "
                               "book", status=409)
    from eurogas_nexus.db.models import CapturedDealRecord

    stored = (
        session.query(CapturedDealRecord)
        .filter(CapturedDealRecord.deal_key == deal.deal_key,
                CapturedDealRecord.superseded_at_utc.is_(None))
        .one()
    )
    stored.booking_state = "booked"
    stored.etrm_booking_id = booking.booking_id
    stored.booked_at_utc = _booked_at(booking)
    session.flush()
    refresh_booking_states(session, {day, stored.trade_date}, now=now)
    taken = ", ".join(f"{f['field']} {f['ours']} -> {f['etrm']}" for f in item["fields"])
    record_audit_event(
        session, event_type="desk.deal_capture", principal=actor,
        action="deals.etrm_booking.take", resource=f"deal:{deal.deal_key}", outcome=outcome,
        now_utc=now,
        detail=(f"{item['kind']}: ETRM booking {booking.booking_id}"
                + (f"; {taken}" if taken else "; added as booked"))[:500],
    )
    return {"difference_id": difference_id, "kind": item["kind"], "deal_key": deal.deal_key,
            "etrm_booking_id": booking.booking_id, "outcome": outcome, "taken_by": actor,
            "taken_at_utc": now.isoformat()}


__all__ = [
    "CONTRACT_ID",
    "compare_day",
    "import_bookings",
    "last_read",
    "open_differences",
    "refresh_booking_states",
    "take_booking",
]
