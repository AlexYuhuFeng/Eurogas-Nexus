"""What the seller bears under the contract, line by line, reconcilable to the daily records.

For each gas day of the period and each pass-back term of the contract:

- **entry_capacity**: the day's charge of every booking held for the contract (booked
  capacity x its price, a period price spread over the period's gas days), at cost or the
  share the contract states. A booking without a recorded price leaves the line incomplete.
- **overrun**: the day's overrun charge (flow above capacity held, at the contract's overrun
  rate), at cost or a share.
- **commodity_charge**: the day's flowed energy at the stated rate (``p/kWh``, ``GBP/MWh``).
- **imbalance**: the difference between what the seller delivered (allocation) and what the
  scheduling agent confirmed, priced two-sided as the network codes cash out (UNC TPD Section
  F 2.3.1; Regulation (EU) 312/2014 Art. 22): delivered less at the system buy price, more at
  the system sell price, each net of the day's reference price (the premium a short MWh costs,
  the discount a long one takes), at cost or a share. The TSO cashes out the shipper's whole
  portfolio, not one contract; this line is the seller's deviation priced as the contract
  passes it back. Only the gas day's own published prices settle a line; otherwise the
  approved assumption is used and the line says it is an estimate.
- **other**: a rate per gas day (``GBP/d``) or per unit of gas.

Each line carries the records it was computed from (booking ids, the allocation's and the
confirmation's references) and its working. The statement's total is the sum of its lines per
currency, so the lines always add to the total; a line that cannot be computed is listed
apart with its reason and is not in the total (never counted as zero).

成本转回对账单：按日、按条款逐行列出，并可追溯至每日记录；无法计算的行单列原因，不计入合计。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from eurogas_nexus.domain.beach.capacity import Holding
from eurogas_nexus.domain.beach.cost import Input
from eurogas_nexus.domain.beach.quantities import CENT, charge, per_day_currency, to_mwh
from eurogas_nexus.domain.beach.terms import BeachSupplyTerms, PassBack


@dataclass(frozen=True)
class CashOut:
    """One gas day's cash-out, two-sided, per MWh, with where it came from.

    ``short_premium``: the system buy price over the day's reference price (what a short MWh
    costs beyond its value at the reference); ``long_discount``: the reference over the system
    sell price. The full prices are kept where published so the line reconciles to the TSO's.
    """

    short_premium: Decimal | None
    long_discount: Decimal | None
    currency: str
    source: str
    short_price: Decimal | None = None
    long_price: Decimal | None = None
    reference: Decimal | None = None
    estimate: bool = False


@dataclass
class DayRecords:
    """Everything one gas day's pass-back is computed from."""

    gas_day: date
    holdings: Sequence[Holding] = ()
    flowed: Input | None = None
    confirmed: Input | None = None
    allocated: Input | None = None
    overrun_cost: Decimal | None = None
    overrun_currency: str | None = None
    overrun_working: str | None = None
    cash_out: CashOut | None = None
    hours: Decimal = Decimal(24)
    refs: dict[str, list[str]] = field(default_factory=dict)


def _share(term: PassBack) -> Decimal:
    return term.share_pct / 100


def _line(day: date, term: PassBack, base: Decimal, currency: str, working: str,
          refs: list[str]) -> dict[str, Any]:
    share = _share(term)
    amount = (base * share).quantize(CENT)
    share_words = "" if share == 1 else f" x {term.share_pct}%"
    return {
        "gas_day": day.isoformat(),
        "line": term.line,
        "label": term.label or term.line.replace("_", " "),
        "basis": term.basis,
        "amount": amount,
        "currency": currency,
        "working": f"{working}{share_words}",
        "refs": refs,
    }


def _missing(day: date, term: PassBack, reason: str) -> dict[str, Any]:
    return {"gas_day": day.isoformat(), "line": term.line,
            "label": term.label or term.line.replace("_", " "), "reason": reason}


def day_lines(terms: BeachSupplyTerms, records: DayRecords
              ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The pass-back lines of one gas day, and the lines that could not be computed."""

    lines: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    day = records.gas_day
    for term in terms.pass_back:
        if term.line == "entry_capacity":
            total = Decimal(0)
            currency = None
            parts = []
            refs = []
            unread = []
            for item in records.holdings:
                if item.price is None or not item.price_unit:
                    unread.append(f"booking {item.booking_id} has no price recorded")
                    continue
                priced = charge(item.quantity, item.unit, item.price, item.price_unit,
                                on=day, hours=records.hours)
                if priced is None:
                    unread.append(f"booking {item.booking_id}: unit {item.price_unit} not read")
                    continue
                amount, ccy, words = priced
                if currency not in (None, ccy):
                    unread.append(f"booking {item.booking_id} is in {ccy}, not {currency}")
                    continue
                currency = ccy
                total += amount
                parts.append(f"{item.booking_id}: {words} = {amount}")
                refs.append(f"capacity_booking:{item.booking_id}")
            if unread:
                missing.append(_missing(day, term, "; ".join(unread)))
                continue
            if currency is None:
                missing.append(_missing(day, term, f"no entry capacity held for {day}"))
                continue
            lines.append(_line(day, term, total, currency, "; ".join(parts), refs))
        elif term.line == "overrun":
            if records.overrun_cost is None or records.overrun_currency is None:
                missing.append(_missing(day, term, records.overrun_working
                                        or "overrun charge not available"))
                continue
            lines.append(_line(day, term, records.overrun_cost, records.overrun_currency,
                               records.overrun_working or "overrun", records.refs.get(
                                   "overrun", [])))
        elif term.line == "imbalance":
            confirmed, allocated = records.confirmed, records.allocated
            if allocated is None:
                missing.append(_missing(day, term, f"not available: allocation for {day} "
                                        "not recorded"))
                continue
            if confirmed is None:
                missing.append(_missing(day, term, f"not available: the scheduling agent's "
                                        f"confirmation for {day} not recorded"))
                continue
            delta = (to_mwh(allocated.value, allocated.unit, records.hours)
                     - to_mwh(confirmed.value, confirmed.unit, records.hours))
            refs = [ref for ref in (allocated.ref, confirmed.ref) if ref]
            cash = records.cash_out
            if delta == 0:
                currency = cash.currency if cash else _currency_of(terms)
                lines.append(_line(day, term, Decimal(0), currency,
                                   "allocation equals the confirmed quantity", refs))
                continue
            if cash is None:
                missing.append(_missing(day, term, "not available: no cash-out price held"))
                continue
            rate = cash.short_premium if delta < 0 else cash.long_discount
            if rate is None:
                missing.append(_missing(day, term, "not available: no cash-out "
                                        f"{'premium' if delta < 0 else 'discount'} held"))
                continue
            side = "short (delivered less)" if delta < 0 else "long (delivered more)"
            price = cash.short_price if delta < 0 else cash.long_price
            leg = ("system buy price {p} less reference {r}" if delta < 0
                   else "reference {r} less system sell price {p}")
            legs = ("" if price is None or cash.reference is None
                    else f"{leg.format(p=price, r=cash.reference)}, ")
            working = (f"{abs(delta).quantize(Decimal('0.001'))} MWh {side} x {rate} "
                       f"{cash.currency}/MWh ({legs}{cash.source})")
            lines.append(_line(day, term, abs(delta) * rate, cash.currency, working, refs))
        else:  # commodity_charge, other: at a rate
            per_day = per_day_currency(term.rate_unit or "")
            if per_day:
                lines.append(_line(day, term, term.rate or Decimal(0), per_day,
                                   f"{term.rate} {term.rate_unit} for the gas day", []))
                continue
            flowed = records.flowed
            if flowed is None:
                missing.append(_missing(day, term, f"not available: no quantity for {day}"))
                continue
            priced = charge(flowed.value, flowed.unit, term.rate or Decimal(0),
                            term.rate_unit or "", on=day, hours=records.hours)
            if priced is None:  # pragma: no cover - the terms validate the unit
                missing.append(_missing(day, term, f"unit {term.rate_unit} not read"))
                continue
            amount, currency, words = priced
            lines.append(_line(day, term, amount, currency,
                               f"{words} ({flowed.name})", [flowed.ref] if flowed.ref else []))
    return lines, missing


def _currency_of(terms: BeachSupplyTerms) -> str:
    return terms.price_terms.currency


def statement(terms: BeachSupplyTerms, days: Iterable[DayRecords]) -> dict[str, Any]:
    """The pass-back statement for a period: lines, what is missing, totals per currency."""

    lines: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for records in days:
        got, lacking = day_lines(terms, records)
        lines.extend(got)
        missing.extend(lacking)
    totals: dict[str, Decimal] = {}
    for line in lines:
        totals[line["currency"]] = totals.get(line["currency"], Decimal(0)) + line["amount"]
    by_line: dict[str, dict[str, Decimal]] = {}
    for line in lines:
        bucket = by_line.setdefault(line["line"], {})
        bucket[line["currency"]] = bucket.get(line["currency"], Decimal(0)) + line["amount"]
    return {
        "lines": [{**line, "amount": str(line["amount"])} for line in lines],
        "incomplete": missing,
        "totals": [{"currency": ccy, "amount": str(amount)} for ccy, amount in
                   sorted(totals.items())],
        "by_line": {name: [{"currency": ccy, "amount": str(amount)}
                           for ccy, amount in sorted(values.items())]
                    for name, values in sorted(by_line.items())},
        "complete": not missing,
        "line_count": len(lines),
        "_totals": totals,
        "_amounts": [line["amount"] for line in lines],
    }


__all__ = ["CashOut", "DayRecords", "day_lines", "statement"]
