"""One gas day of beach gas at the contract price, in native units, with every input's source.

**Quantity.** The best figure held for the day, in this order: the allocation (metered),
what the scheduling agent confirmed, the seller's latest nomination, the daily contract
quantity. The basis is stated.

**Price.** A fixed price as written; a benchmark price is the benchmark for the gas day (a
day-ahead read per gas day) or for the delivery month (a monthly read), plus the premium or
less the discount, in the contract's unit. A benchmark not held makes the price and the cost
"not available: benchmark for <day> not entered", never zero.

**Cost.** ``quantity x price``, through MWh with the unit authority's factors, in the price's
currency (``domain/beach/quantities.money``). 10,000 th at 70.50 p/th = 7,050.00 GBP.

Every input is listed with its source, whether it was typed by hand, its as-of and whether it
is simulated; ``hand_entered`` names the inputs typed by hand.

海滩气日成本：按合同价（固定或基准加升贴水）以原生单位计算，列出每项输入的来源与是否手工录入。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from eurogas_nexus.domain.beach.quantities import (
    BeachUnitError,
    money,
    price_in_mwh,
    same_currency_sum,
    to_mwh,
)
from eurogas_nexus.domain.beach.terms import BeachSupplyTerms

#: Quantity bases, best first.
QUANTITY_ORDER = ("allocation", "confirmed", "nomination", "contract_quantity")


@dataclass(frozen=True)
class Input:
    """One input to a calculation, with where it came from."""

    name: str
    value: Decimal
    unit: str
    source: str
    hand_entered: bool = False
    as_of: str | None = None
    simulated: bool = False
    licensed: bool = False
    ref: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "value": _s(self.value),
            "unit": self.unit,
            "source": self.source,
            "hand_entered": self.hand_entered,
            "as_of": self.as_of,
            "simulated": self.simulated,
            "licensed": self.licensed,
            "ref": self.ref,
        }


def _s(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text


def benchmark_period(terms: BeachSupplyTerms, day: date) -> tuple[str, str]:
    """The benchmark period a gas day is priced on: ("gas_day", "2026-12-04") or ("month", …)."""

    index = terms.price_terms.index
    if index is not None and index.averaging == "delivery_day":
        return "gas_day", day.isoformat()
    return "month", f"{day:%Y-%m}"


def pick_quantity(
    terms: BeachSupplyTerms,
    day: date,
    held: dict[str, Input | None],
) -> Input:
    """The best quantity for the day (allocation, confirmed, nomination, contract quantity)."""

    for basis in QUANTITY_ORDER[:-1]:
        found = held.get(basis)
        if found is not None:
            return found
    return Input(
        name="contract_quantity", value=terms.dcq, unit=terms.quantity_unit,
        source="contract terms", as_of=None,
    )


def contract_price(
    terms: BeachSupplyTerms, day: date, benchmark: Input | None,
    benchmark_missing: str | None = None,
) -> dict[str, Any]:
    """The contract price for gas day ``day`` in the contract's unit, or why it is missing.

    ``benchmark_missing`` says why no benchmark is held when the caller knows (a public
    series whose month is not over in the held prices, say).
    """

    price = terms.price_terms
    unit = price.unit
    if price.basis == "fixed":
        fixed = Decimal(str(price.fixed_price))
        return {
            "available": True,
            "value": fixed,
            "unit": unit,
            "words": price.words(),
            "inputs": [Input(name="fixed_price", value=fixed, unit=unit,
                             source="contract terms")],
        }
    period_kind, period = benchmark_period(terms, day)
    premium = Decimal(str(price.premium))
    premium_input = Input(name="premium", value=premium, unit=unit, source="contract terms")
    if benchmark is None:
        label = day.isoformat() if period_kind == "gas_day" else period
        return {
            "available": False,
            "value": None,
            "unit": unit,
            "words": price.words(),
            "reason": benchmark_missing
            or f"not available: benchmark for {label} not entered",
            "inputs": [premium_input],
        }
    try:
        value = same_currency_sum((benchmark.value, benchmark.unit), (premium, unit), unit)
    except BeachUnitError as exc:
        return {
            "available": False, "value": None, "unit": unit, "words": price.words(),
            "reason": f"not available: {exc}", "inputs": [benchmark, premium_input],
        }
    return {
        "available": True,
        "value": value,
        "unit": unit,
        "words": price.words(),
        "benchmark": benchmark.value if benchmark.unit == unit else value - premium,
        "premium": premium,
        "inputs": [benchmark, premium_input],
    }


def daily_cost(
    terms: BeachSupplyTerms,
    day: date,
    *,
    quantities: dict[str, Input | None],
    benchmark: Input | None,
    hours: Decimal = Decimal(24),
    benchmark_missing: str | None = None,
) -> dict[str, Any]:
    """The cost of one gas day's beach gas (see the module doc)."""

    quantity = pick_quantity(terms, day, quantities)
    mwh = to_mwh(quantity.value, quantity.unit, hours)
    price = contract_price(terms, day, benchmark, benchmark_missing)
    inputs = [quantity, *price["inputs"]]
    out: dict[str, Any] = {
        "gas_day": day.isoformat(),
        "quantity": {
            "value": _s(quantity.value),
            "unit": quantity.unit,
            "mwh": _s(mwh.quantize(Decimal("0.001"))),
            "basis": quantity.name,
            "source": quantity.source,
        },
        "price": {
            "value": None if price["value"] is None else _s(price["value"]),
            "unit": price["unit"],
            "words": price["words"],
        },
        "inputs": [item.as_dict() for item in inputs],
        "hand_entered": sorted({item.name for item in inputs if item.hand_entered}),
        "simulated": any(item.simulated for item in inputs),
    }
    if not price["available"]:
        out["price"]["reason"] = price["reason"]
        out["cost"] = {"value": None, "reason": price["reason"]}
        out["available"] = False
        out["_cost"] = None
        out["_mwh"] = mwh
        return out
    per_mwh, currency, factor_words = price_in_mwh(price["value"], price["unit"])
    amount, currency = money(mwh, price["value"], price["unit"])
    out["price"]["per_mwh"] = _s(per_mwh.quantize(Decimal("0.0001")))
    out["price"]["currency"] = currency
    if factor_words:
        out["price"]["factor"] = factor_words
    out["cost"] = {"value": str(amount), "currency": currency}
    out["available"] = True
    out["_cost"] = amount
    out["_mwh"] = mwh
    out["_price_per_mwh"] = per_mwh
    return out


def _cents(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


def fx_exposure(days: list[dict[str, Any]], book_currency: str | None) -> dict[str, Any]:
    """What each gas day's cost leaves open in a currency other than the book's, day by day.

    The payable to the seller in the contract's currency, set against the book's base currency.
    An exposure read only: no hedge is suggested. A day without a cost (no price) is listed
    with its reason and counts in no total. A EUR contract on a GBP book: 185,625.00 EUR on
    one day is 185,625.00 EUR of exposure that day; the same contract on a EUR book, none.
    """

    rows: list[dict[str, Any]] = []
    totals: dict[str, Decimal] = {}
    for day in days:
        amount = day.get("_cost")
        if amount is None:
            rows.append({"gas_day": day["gas_day"], "amount": None,
                         "reason": day["cost"].get("reason")})
            continue
        currency = day["cost"]["currency"]
        exposed = book_currency is not None and currency != book_currency
        rows.append({"gas_day": day["gas_day"], "currency": currency, "amount": _cents(amount),
                     "exposed": exposed})
        if exposed:
            totals[currency] = totals.get(currency, Decimal(0)) + amount
    return {
        "book_currency": book_currency,
        "days": rows,
        "open": [{"currency": key, "amount": _cents(value)}
                 for key, value in sorted(totals.items())],
        "basis": ("the payable to the seller in the contract currency against the book's base "
                  "currency; an exposure read, no hedge is suggested"),
    }


def strip(payload: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in payload.items() if not key.startswith("_")}


__all__ = ["QUANTITY_ORDER", "Input", "benchmark_period", "contract_price", "daily_cost",
           "fx_exposure",
           "pick_quantity", "strip"]
