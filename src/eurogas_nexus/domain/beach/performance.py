"""How benchmark-priced beach gas did: against the benchmark alone and against what was paid.

Gas bought at a benchmark plus a premium is read against two references, always together, per
gas day and for the period:

- **vs benchmark**: ``(mark - benchmark) x quantity``: what the gas made over the index alone;
- **vs benchmark + premium**: ``(mark - (benchmark + premium)) x quantity``: what it made over
  the price the contract charges.

The mark is the book's P&L read (the position ladder's one price per hub and month, the same
mark the deals P&L uses), per MWh in the hub's currency; the quantity is the day's best figure
(allocation, confirmed, nomination, contract quantity). The two always differ by
``premium x quantity``.

A day without its benchmark reads "not available: benchmark for <day> not entered" for both,
never zero; the period is then not available either, and names the days missing. A
fixed-price contract has no benchmark: only the contract-price read is given.

Worked example (``tests/domain/test_beach_performance.py``): 293.071 MWh, mark 25.0000
GBP/MWh, benchmark 23.8850 GBP/MWh (70 p/th), premium 0.1706 GBP/MWh (0.5 p/th): vs benchmark
(25 - 23.885) x 293.071 = 326.77 GBP; vs benchmark + premium (25 - 23.885 - 0.1706) x
293.071 = 276.78 GBP.

基准价加升水采购气的表现：同时对比"仅基准"与"基准加升水"，按日与按期间；缺基准时显示不可用。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from eurogas_nexus.domain.beach.quantities import CENT


@dataclass(frozen=True)
class PerformanceDay:
    """One gas day's inputs, per MWh in the hub's currency."""

    gas_day: str
    mwh: Decimal
    mark: Decimal | None
    mark_source: str
    mark_simulated: bool
    benchmark: Decimal | None
    premium: Decimal | None
    fixed_price: Decimal | None = None
    currency: str = "GBP"
    quantity_basis: str = "contract_quantity"


def _na(reason: str) -> dict[str, Any]:
    return {"value": None, "reason": reason}


def day_result(item: PerformanceDay) -> dict[str, Any]:
    """Both reads for one gas day (see the module doc)."""

    base = {
        "gas_day": item.gas_day,
        "mwh": str(item.mwh.quantize(Decimal("0.001"))),
        "quantity_basis": item.quantity_basis,
        "currency": item.currency,
        "mark": None if item.mark is None else str(item.mark),
        "mark_source": item.mark_source,
        "simulated": item.mark_simulated,
    }
    # A missing benchmark is said first: it is the desk's to enter.
    if item.fixed_price is None and item.benchmark is None:
        reason = f"not available: benchmark for {item.gas_day} not entered"
        return {**base, "benchmark": None, "vs_benchmark": _na(reason),
                "vs_contract_price": _na(reason), "_vs_benchmark": None, "_vs_contract": None}
    if item.mark is None:
        reason = f"not available: no mark for {item.gas_day[:7]}"
        return {**base, "vs_benchmark": _na(reason), "vs_contract_price": _na(reason),
                "_vs_benchmark": None, "_vs_contract": None}
    if item.fixed_price is not None:
        value = ((item.mark - item.fixed_price) * item.mwh).quantize(CENT)
        return {
            **base,
            "contract_price": str(item.fixed_price),
            "vs_benchmark": _na("not applicable: a fixed price has no benchmark"),
            "vs_contract_price": {"value": str(value), "currency": item.currency},
            "_vs_benchmark": None,
            "_vs_contract": value,
        }
    premium = item.premium or Decimal(0)
    over_benchmark = ((item.mark - item.benchmark) * item.mwh).quantize(CENT)
    over_contract = ((item.mark - item.benchmark - premium) * item.mwh).quantize(CENT)
    return {
        **base,
        "benchmark": str(item.benchmark),
        "premium": str(premium),
        "contract_price": str(item.benchmark + premium),
        "vs_benchmark": {"value": str(over_benchmark), "currency": item.currency},
        "vs_contract_price": {"value": str(over_contract), "currency": item.currency},
        "_vs_benchmark": over_benchmark,
        "_vs_contract": over_contract,
    }


def period_result(items: Iterable[PerformanceDay]) -> dict[str, Any]:
    """Every day's reads and the period's, the period only when every day is available."""

    days = [day_result(item) for item in items]
    fixed = any(item.get("contract_price") and item.get("benchmark") is None
                and item["vs_benchmark"].get("reason", "").startswith("not applicable")
                for item in days)
    missing_benchmark = [day["gas_day"] for day in days
                         if (day["vs_benchmark"].get("reason") or "").startswith(
                             "not available: benchmark")]
    missing_mark = [day["gas_day"] for day in days
                    if (day["vs_benchmark"].get("reason") or "").startswith(
                        "not available: no mark")]
    currency = days[0]["currency"] if days else None

    def total(key: str, label: str) -> dict[str, Any]:
        if not days:
            return _na("not available: no gas day in the period")
        if label == "benchmark" and fixed:
            return _na("not applicable: a fixed price has no benchmark")
        if missing_benchmark:
            more = len(missing_benchmark) - 1
            extra = f" (and {more} more day{'s' if more != 1 else ''})" if more else ""
            return _na(f"not available: benchmark for {missing_benchmark[0]} not entered{extra}")
        if missing_mark:
            return _na(f"not available: no mark for {missing_mark[0][:7]}")
        value = sum((day[key] for day in days), Decimal(0))
        return {"value": str(value.quantize(CENT)), "currency": currency}

    return {
        "days": [{k: v for k, v in day.items() if not k.startswith("_")} for day in days],
        "period": {
            "vs_benchmark": total("_vs_benchmark", "benchmark"),
            "vs_contract_price": total("_vs_contract", "contract"),
            "currency": currency,
            "missing_benchmark_days": missing_benchmark,
            "simulated": any(day["simulated"] for day in days),
        },
        "method": (
            "Gas at the book's mark (one price per hub and month, as the P&L read) less the "
            "reference, times the day's quantity: once against the benchmark alone and once "
            "against the benchmark plus the premium. Both are shown together."
        ),
    }


__all__ = ["PerformanceDay", "day_result", "period_result"]
