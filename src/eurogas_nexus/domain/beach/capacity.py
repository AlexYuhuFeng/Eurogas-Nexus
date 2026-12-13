"""Entry capacity a gas day needs against what is held, stage by stage.

For each gas day of a beach contract:

- **Expected flow** ``E``: the seller's latest nomination for the day where one is held, else
  the daily contract quantity (the basis is stated).
- **Need of a stage** ``i``: ``E x target_i`` (targets are cumulative shares of ``E``).
- **Held by a stage**: capacity booked for the day under that stage. Held by the stages up to
  ``i`` is the running sum; capacity booked for no stage counts from the first.
- **Shortfall of a stage**: ``max(0, need_i - held up to i)``.
- **Window**: each stage's booking window opens and closes a number of days before the first
  day of the capacity product's period that holds the gas day (the gas year from 1 October,
  the quarter, the month or the gas day itself), at a local time in the entry point system's
  zone: UK time for GB, CET/CEST (by date) on the continent. Both are given in local time
  with the zone and in UTC.
- **Next deadline**: the earliest window still to close of a stage that is short.
- **Overrun**: flow above all capacity held, ``max(0, E - held)``, at the contract's overrun
  charge: a stated rate, or (GB) a multiple of the highest price recorded for the day's
  capacity (UNC TPD Section B 2.12: the overrun quantity is the shipper's allocated input
  above the entry capacity it holds, charged at the multiplier, 3 at entry since UNC 0716,
  times the highest price paid). Planning reads it on the expected flow ("if nothing more is
  booked"); the pass-back reads it on the allocation (``settled``).

Worked example (``tests/domain/test_beach_capacity.py``): E = 1,500,000 kWh/d; stages 70 %
(annual) and 101 % (daily); 1,050,000 kWh/d booked annual. Stage 1 needs 1,050,000 and holds
1,050,000: no shortfall. Stage 2 needs 1,515,000 and holds 1,050,000: short 465,000 kWh/d.
Overrun if nothing more is booked: 450,000 kWh/d over x 0.2 p/kWh/d = 900.00 GBP.

入口容量需求与持有对比：逐阶段计算需求、已订、缺口、下一预订截止时间（含时区）及超额费用。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from eurogas_nexus.domain.beach.quantities import charge, from_mwh, to_mwh
from eurogas_nexus.domain.beach.terms import BeachSupplyTerms, CapacityStage

ZERO = Decimal(0)


@dataclass(frozen=True)
class Holding:
    """Capacity booked for one gas day (one booking), as recorded."""

    booking_id: str
    stage_key: str | None
    quantity: Decimal
    unit: str
    product: str | None = None
    price: Decimal | None = None
    price_unit: str | None = None
    confirmed: bool = False
    simulated: bool = False


@dataclass(frozen=True)
class ExpectedFlow:
    """The flow a gas day is planned for, in the contract's unit, and how it is known."""

    value: Decimal
    unit: str
    basis: str  # "nomination" | "contract_quantity"
    source: str


@dataclass
class StageRow:
    key: str
    label: str
    product: str
    booked_by: str
    target_pct: Decimal
    need: Decimal
    held: Decimal
    held_to_here: Decimal
    shortfall: Decimal
    window: dict[str, Any]
    status: str
    bookings: list[str] = field(default_factory=list)

    def as_dict(self, unit: str) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "product": self.product,
            "booked_by": self.booked_by,
            "target_pct": str(self.target_pct),
            "need": _q(self.need),
            "held": _q(self.held),
            "held_to_here": _q(self.held_to_here),
            "shortfall": _q(self.shortfall),
            "unit": unit,
            "window": self.window,
            "status": self.status,
            "bookings": list(self.bookings),
        }


def _q(value: Decimal) -> str:
    if not value:
        return "0"
    text = format(value.quantize(Decimal("0.001")).normalize(), "f")
    return "0" if text == "-0" else text


def product_period_start(product: str, day: date) -> date:
    """The first day of the capacity product's period that holds ``day``."""

    if product == "annual":
        return date(day.year if day.month >= 10 else day.year - 1, 10, 1)
    if product == "quarterly":
        return date(day.year, (day.month - 1) // 3 * 3 + 1, 1)
    if product == "monthly":
        return date(day.year, day.month, 1)
    return day


def stage_window(stage: CapacityStage, day: date, zone: str) -> dict[str, Any]:
    """When the stage may be booked for gas day ``day``: local (with zone) and UTC."""

    tz = ZoneInfo(zone)
    anchor = product_period_start(stage.product, day)
    window = stage.window
    opens = datetime.combine(anchor - timedelta(days=window.opens_days_before),
                             window.opens_at, tzinfo=tz)
    closes = datetime.combine(anchor - timedelta(days=window.closes_days_before),
                              window.closes_at, tzinfo=tz)
    return {
        "opens_local": opens.isoformat(),
        "closes_local": closes.isoformat(),
        "zone": zone,
        "zone_abbreviation": closes.tzname(),
        "opens_at_utc": opens.astimezone(UTC).isoformat(),
        "closes_at_utc": closes.astimezone(UTC).isoformat(),
        "period_start": anchor.isoformat(),
    }


def capacity_position(
    terms: BeachSupplyTerms,
    day: date,
    flow: ExpectedFlow,
    holdings: Iterable[Holding],
    *,
    now: datetime,
    hours: Decimal = Decimal(24),
    settled: bool = False,
) -> dict[str, Any]:
    """Need against held for one gas day, stage by stage (see the module doc).

    ``settled``: ``flow`` is the allocation, so the overrun is the day's charge, not a
    planning figure.
    """

    plan = terms.capacity
    unit = plan.capacity_unit
    expected_mwh = to_mwh(flow.value, flow.unit, hours)
    expected = from_mwh(expected_mwh, unit, hours)
    held_by_stage: dict[str | None, Decimal] = {}
    refs: dict[str | None, list[str]] = {}
    keys = [stage.key for stage in plan.stages]
    simulated = False
    holdings = list(holdings)
    for item in holdings:
        key = item.stage_key if item.stage_key in keys else None
        quantity = from_mwh(to_mwh(item.quantity, item.unit, hours), unit, hours)
        held_by_stage[key] = held_by_stage.get(key, ZERO) + quantity
        refs.setdefault(key, []).append(item.booking_id)
        simulated = simulated or item.simulated
    running = held_by_stage.get(None, ZERO)
    rows: list[StageRow] = []
    for index, stage in enumerate(plan.stages):
        own = held_by_stage.get(stage.key, ZERO)
        if index == 0:
            own += held_by_stage.get(None, ZERO)
            running = ZERO
        running += own
        need = expected * stage.target_pct / 100
        shortfall = max(ZERO, need - running)
        window = stage_window(stage, day, terms.zone)
        opens = datetime.fromisoformat(window["opens_at_utc"])
        closes = datetime.fromisoformat(window["closes_at_utc"])
        if shortfall == 0:
            status = "held"
        elif now < opens:
            status = "not_open_yet"
        elif now <= closes:
            status = "open"
        else:
            status = "closed_short"
        stage_refs = list(refs.get(stage.key, []))
        if index == 0:
            stage_refs = [*refs.get(None, []), *stage_refs]
        rows.append(StageRow(
            key=stage.key, label=stage.label, product=stage.product, booked_by=stage.booked_by,
            target_pct=stage.target_pct, need=need, held=own, held_to_here=running,
            shortfall=shortfall, window=window, status=status, bookings=stage_refs,
        ))
    held_total = running if rows else ZERO
    upcoming = [row for row in rows if row.shortfall > 0
                and datetime.fromisoformat(row.window["closes_at_utc"]) > now]
    upcoming.sort(key=lambda row: row.window["closes_at_utc"])
    next_deadline = None
    if upcoming:
        row = upcoming[0]
        next_deadline = {
            "stage": row.key,
            "label": row.label,
            "closes_local": row.window["closes_local"],
            "zone": row.window["zone"],
            "zone_abbreviation": row.window["zone_abbreviation"],
            "closes_at_utc": row.window["closes_at_utc"],
            "shortfall": _q(row.shortfall),
            "unit": unit,
        }
    over = max(ZERO, expected - held_total)
    overrun = _overrun(terms, over, unit, day, hours, holdings,
                       "allocated flow above the capacity held" if settled
                       else "if nothing more is booked")
    return {
        "gas_day": day.isoformat(),
        "unit": unit,
        "expected_flow": {
            "value": _q(expected),
            "unit": unit,
            "contract_value": _q(flow.value),
            "contract_unit": flow.unit,
            "mwh": _q(expected_mwh),
            "basis": flow.basis,
            "source": flow.source,
        },
        "held": _q(held_total),
        "need": _q(rows[-1].need) if rows else "0",
        "shortfall": _q(max((row.shortfall for row in rows), default=ZERO)),
        "stages": [row.as_dict(unit) for row in rows],
        "next_deadline": next_deadline,
        "overrun": overrun,
        "simulated": simulated,
        "_decimal": {
            "expected": expected,
            "held": held_total,
            "over": over,
            "shortfall": max((row.shortfall for row in rows), default=ZERO),
            "overrun_cost": overrun.get("_amount"),
        },
    }


def _overrun(terms: BeachSupplyTerms, over: Decimal, unit: str, day: date,
             hours: Decimal, holdings: list[Holding], words: str) -> dict[str, Any]:
    if over == 0:
        return {"quantity": "0", "unit": unit, "cost": "0.00", "basis": "no flow above the "
                "capacity held", "_amount": Decimal("0.00")}
    rate = terms.capacity.overrun
    if rate is None:
        return {"quantity": _q(over), "unit": unit, "cost": None,
                "basis": "not available: the contract states no overrun charge",
                "_amount": None}
    if rate.multiplier is not None:
        return _overrun_multiple(rate.multiplier, over, unit, day, hours, holdings, words)
    priced = charge(over, unit, rate.rate, rate.unit, on=day, hours=hours)
    if priced is None:  # pragma: no cover - the terms validate the unit
        return {"quantity": _q(over), "unit": unit, "cost": None,
                "basis": f"not available: overrun unit {rate.unit} not read", "_amount": None}
    amount, currency, words_priced = priced
    return {"quantity": _q(over), "unit": unit, "cost": str(amount), "currency": currency,
            "basis": f"{words}: {words_priced}", "_amount": amount}


def _overrun_multiple(multiplier: Decimal, over: Decimal, unit: str, day: date,
                      hours: Decimal, holdings: list[Holding], words: str) -> dict[str, Any]:
    """``multiplier`` x the overrun quantity at the highest day price among the bookings."""

    best: tuple[Decimal, str, str, str, Decimal] | None = None
    for item in holdings:
        if item.price is None or not item.price_unit:
            continue
        quantity = from_mwh(to_mwh(over, unit, hours), item.unit, hours)
        priced = charge(quantity, item.unit, item.price, item.price_unit, on=day, hours=hours)
        if priced is None:
            continue
        amount, currency, priced_words = priced
        if best is not None and currency != best[1]:
            continue
        if best is None or amount > best[0]:
            exact = charge(quantity * multiplier, item.unit, item.price, item.price_unit,
                           on=day, hours=hours)
            best = (amount, currency, priced_words, item.booking_id,
                    exact[0] if exact else (amount * multiplier).quantize(Decimal("0.01")))
    if best is None:
        return {"quantity": _q(over), "unit": unit, "cost": None,
                "basis": f"not available: no capacity price recorded for {day} to take "
                f"{multiplier} times", "_amount": None}
    _base, currency, priced_words, booking, amount = best
    return {
        "quantity": _q(over), "unit": unit, "cost": str(amount), "currency": currency,
        "multiplier": str(multiplier), "price_from": booking,
        "basis": (f"{words}: {multiplier} x ({priced_words}), the highest capacity price "
                  f"recorded for the day (booking {booking}); the TSO takes the highest price "
                  "any shipper paid, so its invoice can be higher"),
        "_amount": amount,
    }


def public(payload: dict[str, Any]) -> dict[str, Any]:
    """A position without its exact working values (``_decimal``, ``_amount``)."""

    out = {key: value for key, value in payload.items() if not key.startswith("_")}
    if isinstance(out.get("overrun"), dict):
        out["overrun"] = {k: v for k, v in out["overrun"].items() if not k.startswith("_")}
    return out


__all__ = [
    "ExpectedFlow",
    "Holding",
    "capacity_position",
    "product_period_start",
    "public",
    "stage_window",
]
