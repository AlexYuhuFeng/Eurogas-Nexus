"""A contract's term bank: each term typed, and the calculations its confirmed terms set up.

A gas contract states its terms in its own words, and every contract is different. The term
bank keeps the terms one at a time, each a revision with where it came from (the signed or
scanned document and its page and words, a person's hand, or a model's proposal) and whether a
person has confirmed it. Only confirmed terms drive a calculation; a proposal waits beside the
term in force until a person confirms or rejects it.

Term types (:data:`TERM_TYPES`):

- **calculated**: the daily contract quantity, the delivery tolerance, take-or-pay, make-up and
  the payment terms. Each has typed parameters, checked strictly;
- **clauses**: governing law, force majeure, termination, assignment, confidentiality, a
  liability cap and any other clause, kept as the words of the contract. They drive nothing.

:func:`methodology` writes, from the confirmed terms, the calculations this contract sets up,
in words; :func:`ledger` runs them over the allocated quantities of each gas day: the daily
tolerance band, each take-or-pay period's quantity and shortfall, and the make-up balance. The
ledger is in energy (MWh) only; the price of a shortfall is the contract's price, which this
module does not read. Quantities come from the unit authority's factors through
``domain.beach.quantities``; there is no converter here.

合同条款库：逐条记录条款（类型化参数、来源页码与原文、人工确认状态）；仅已确认条款驱动计算。
由已确认条款生成本合同的计算方法说明，并按日分配量计算容差带、照付不议期间短缺与补提余额（仅能量）。
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from eurogas_nexus.domain.beach.quantities import gas_day_hours, to_mwh

STATUSES = ("proposed", "confirmed", "rejected", "removed")
ORIGINS = ("document", "hand", "model")
KEY_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,47}$"
MWH = Decimal("0.001")


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Quantity(_Params):
    """The daily contract quantity, in the unit the contract writes it in."""

    value: Annotated[Decimal, Field(gt=0, le=100_000_000)]
    unit: Literal["MWh/d", "th/d", "kWh/d", "kWh/h"]


class Tolerance(_Params):
    """How far a day's quantity may lie either side of the daily contract quantity."""

    pct: Annotated[Decimal, Field(ge=0, le=100)]


class TakeOrPay(_Params):
    """The share of the contract quantity the buyer pays for whether taken or not."""

    pct: Annotated[Decimal, Field(gt=0, le=100)]
    period: Literal["month", "gas_year", "contract_year", "contract"]


class MakeUp(_Params):
    """Gas paid for and not taken, which may be taken later."""

    within_years: int = Field(ge=0, le=10)
    #: Make-up gas counts once the later period's take-or-pay quantity, or its whole contract
    #: quantity, has been taken.
    recovered_above: Literal["take_or_pay_quantity", "contract_quantity"]


class Payment(_Params):
    """When an invoice is due."""

    days: int = Field(ge=0, le=180)
    basis: Literal["calendar", "business"]


class Clause(_Params):
    """A clause kept in the contract's words."""

    text: Annotated[str, Field(min_length=3, max_length=2000)]


@dataclass(frozen=True)
class TermType:
    key: str
    label: str
    label_zh: str
    params: type[_Params]
    calculated: bool


TERM_TYPES: dict[str, TermType] = {
    item.key: item for item in (
        TermType("daily_contract_quantity", "Daily contract quantity", "日合同量", Quantity, True),
        TermType("delivery_tolerance", "Delivery tolerance", "交付容差", Tolerance, True),
        TermType("take_or_pay", "Take-or-pay", "照付不议", TakeOrPay, True),
        TermType("make_up", "Make-up", "补提", MakeUp, True),
        TermType("payment", "Payment terms", "付款条款", Payment, True),
        TermType("governing_law", "Governing law", "适用法律", Clause, False),
        TermType("force_majeure", "Force majeure", "不可抗力", Clause, False),
        TermType("termination", "Termination", "终止", Clause, False),
        TermType("assignment", "Assignment", "转让", Clause, False),
        TermType("confidentiality", "Confidentiality", "保密", Clause, False),
        TermType("liability_cap", "Limitation of liability", "责任限制", Clause, False),
        TermType("other", "Other clause", "其他条款", Clause, False),
    )
}
#: Calculated terms are one per contract, under their own type as the key.
CALCULATED = frozenset(key for key, item in TERM_TYPES.items() if item.calculated)


class TermError(ValueError):
    """A term that does not read: an unknown type, a key that does not fit, bad parameters."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def check_key(term_key: str, term_type: str) -> None:
    import re

    if term_type not in TERM_TYPES:
        raise TermError("unknown_term_type", f"{term_type!r} is not a term type; the types are "
                        + ", ".join(TERM_TYPES))
    if not re.match(KEY_PATTERN, term_key or ""):
        raise TermError("bad_term_key", "a term key is lower-case letters, digits, '-' and '_', "
                        "at most 48 characters")
    if term_type in CALCULATED and term_key != term_type:
        raise TermError("bad_term_key", f"a {term_type} term is kept under the key {term_type}: "
                        "a contract has one")
    if term_type not in CALCULATED and term_key in CALCULATED:
        raise TermError("bad_term_key", f"{term_key} is the key of a calculated term")


def validate(term_type: str, params: Any) -> dict[str, Any]:
    """The parameters as stored (strings for decimals), or :class:`TermError`."""

    item = TERM_TYPES.get(term_type)
    if item is None:
        raise TermError("unknown_term_type", f"{term_type!r} is not a term type")
    if not isinstance(params, dict):
        raise TermError("bad_term_params", "the parameters are an object")
    try:
        model = item.params.model_validate(params)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first.get("loc", ())) or term_type
        raise TermError("bad_term_params", f"{where}: {first['msg']}") from exc
    return model.model_dump(mode="json")


def parse(term_type: str, params: dict[str, Any]) -> _Params:
    return TERM_TYPES[term_type].params.model_validate(params)


# ------------------------------------------------------------------------------ revisions


@dataclass(frozen=True)
class Revision:
    term_key: str
    term_type: str
    revision: int
    status: str
    params: dict[str, Any]
    origin: str
    page: int | None = None
    evidence: str | None = None


@dataclass(frozen=True)
class TermState:
    """A term's revision in force (the latest confirmed one) and a proposal waiting on it."""

    term_key: str
    in_force: Revision | None
    pending: Revision | None
    removed: bool


def state(revisions: list[Revision]) -> TermState:
    """Walk one term's revisions in order: what is in force and what waits for a person."""

    ordered = sorted(revisions, key=lambda item: item.revision)
    in_force = pending = None
    removed = False
    for item in ordered:
        if item.status == "confirmed":
            in_force, pending, removed = item, None, False
        elif item.status == "proposed":
            pending = item
        elif item.status == "rejected":
            pending = None
        elif item.status == "removed":
            in_force, pending, removed = None, None, True
    return TermState(ordered[-1].term_key if ordered else "", in_force, pending, removed)


# ------------------------------------------------------------------------------ methodology


def _fmt(value: Decimal | str) -> str:
    number = Decimal(str(value))
    text = f"{number:,f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


_PERIOD_WORDS = {
    "month": "each calendar month",
    "gas_year": "each gas year (1 October to 30 September)",
    "contract_year": "each contract year (from the first day of the delivery period)",
    "contract": "the whole delivery period",
}


def methodology(confirmed: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The calculations the confirmed terms set up, each in words with the terms it uses.

    ``confirmed`` maps a calculated term's type to its stored parameters. A calculation whose
    terms are not all confirmed is listed with what it waits for.
    """

    out: list[dict[str, Any]] = []
    dcq = confirmed.get("daily_contract_quantity")
    dcq_words = (f"the daily contract quantity ({_fmt(dcq['value'])} {dcq['unit']})"
                 if dcq else "the daily contract quantity")

    def add(key: str, label: str, uses: list[str], words: str) -> None:
        waits = [name for name in uses if name not in confirmed]
        out.append({"calculation": key, "label": label, "uses": uses, "words": words,
                    "ready": not waits, "waits_for": waits})

    tolerance = confirmed.get("delivery_tolerance")
    if tolerance:
        add("tolerance_band", "Daily tolerance band", ["daily_contract_quantity",
                                                       "delivery_tolerance"],
            f"Each gas day the allocated quantity is compared with {dcq_words} plus or minus "
            f"{_fmt(tolerance['pct'])}%; a day outside the band is shown with how far outside.")
    top = confirmed.get("take_or_pay")
    if top:
        add("take_or_pay", "Take-or-pay", ["daily_contract_quantity", "take_or_pay"],
            f"For {_PERIOD_WORDS[top['period']]}, the contract quantity is the sum of "
            f"{dcq_words} over the period's delivery days, and the take-or-pay quantity is "
            f"{_fmt(top['pct'])}% of it. The shortfall is the take-or-pay quantity less the "
            "quantity allocated, when positive, and is formed only once the period is over "
            "and every day has an allocation. Quantities the seller did not make available and "
            "days of force majeure are not deducted here; the contract decides them.")
    make_up = confirmed.get("make_up")
    if make_up:
        above = ("its take-or-pay quantity" if make_up["recovered_above"]
                 == "take_or_pay_quantity" else "its whole contract quantity")
        add("make_up", "Make-up", ["daily_contract_quantity", "take_or_pay", "make_up"],
            "A shortfall paid for becomes make-up gas. In a later period, the quantity "
            f"allocated above {above} is taken as make-up, oldest first; make-up gas not "
            f"taken within {make_up['within_years']} year(s) of the end of the period it arose "
            "in lapses. It is counted period by period: gas taken in a period recovers make-up "
            "still alive at that period's end.")
    payment = confirmed.get("payment")
    if payment:
        add("payment", "Payment due", ["payment"],
            f"An invoice is due {payment['days']} {payment['basis']} day(s) after the "
            "invoice date.")
    return out


# --------------------------------------------------------------------------------- ledger


def _periods(kind: str, start: date, end: date) -> list[tuple[date, date]]:
    """The take-or-pay periods covering the delivery period [start, end], clipped to it."""

    if kind == "contract":
        return [(start, end)]
    out: list[tuple[date, date]] = []
    cursor = start
    while cursor <= end:
        if kind == "month":
            last = cursor.replace(day=calendar.monthrange(cursor.year, cursor.month)[1])
        elif kind == "gas_year":
            year = cursor.year if cursor.month >= 10 else cursor.year - 1
            last = date(year + 1, 9, 30)
        else:
            years = 0
            while _add_years(start, years + 1) <= cursor:
                years += 1
            last = _add_years(start, years + 1) - timedelta(days=1)
        last = min(last, end)
        out.append((cursor, last))
        cursor = last + timedelta(days=1)
    return out


def _add_years(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year + years)
    except ValueError:  # 29 February
        return day.replace(year=day.year + years, day=28)


def _days(first: date, last: date) -> list[date]:
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def ledger(confirmed: dict[str, dict[str, Any]], *, period_start: date, period_end: date,
           allocated_mwh: dict[date, Decimal], first: date, last: date,
           today: date) -> dict[str, Any]:
    """Run the confirmed calculated terms over the allocated quantities (MWh per gas day).

    ``first``..``last`` bounds the daily rows shown; take-or-pay periods and make-up run over
    every period of the delivery period that has started by ``today``.
    """

    dcq_params = confirmed.get("daily_contract_quantity")
    result: dict[str, Any] = {"unit": "MWh", "days": [], "periods": [], "make_up": None,
                              "missing": []}
    if dcq_params is None:
        result["missing"].append("daily_contract_quantity")
        return result
    dcq = parse("daily_contract_quantity", dcq_params)
    assert isinstance(dcq, Quantity)

    def dcq_mwh(day: date) -> Decimal:
        return to_mwh(dcq.value, dcq.unit, gas_day_hours(day))

    tolerance = confirmed.get("delivery_tolerance")
    pct = Decimal(str(tolerance["pct"])) / 100 if tolerance else None
    lo, hi = max(first, period_start), min(last, period_end)
    for day in _days(lo, hi) if lo <= hi else []:
        expected = dcq_mwh(day)
        taken = allocated_mwh.get(day)
        row: dict[str, Any] = {"gas_day": day.isoformat(),
                               "contract_quantity": str(expected.quantize(MWH)),
                               "allocated": None if taken is None else str(taken.quantize(MWH))}
        if pct is not None:
            low, high = expected * (1 - pct), expected * (1 + pct)
            row["band"] = [str(low.quantize(MWH)), str(high.quantize(MWH))]
            if taken is None:
                row["band_reading"] = "no allocation"
            elif taken > high:
                row["band_reading"] = f"above the band by {(taken - high).quantize(MWH)}"
            elif taken < low:
                row["band_reading"] = f"below the band by {(low - taken).quantize(MWH)}"
            else:
                row["band_reading"] = "within the band"
        result["days"].append(row)

    top_params = confirmed.get("take_or_pay")
    if top_params is None:
        result["missing"].append("take_or_pay")
        return result
    top = parse("take_or_pay", top_params)
    assert isinstance(top, TakeOrPay)
    share = top.pct / 100
    closed: list[dict[str, Any]] = []
    for start, end in _periods(top.period, period_start, period_end):
        if start > today:
            break
        days = _days(start, end)
        contract_qty = sum((dcq_mwh(day) for day in days), Decimal(0))
        floor = contract_qty * share
        held = [day for day in days if day in allocated_mwh and day <= today]
        taken = sum((allocated_mwh[day] for day in held), Decimal(0))
        over = end < today
        missing = [day for day in days if day not in allocated_mwh and day < today]
        entry: dict[str, Any] = {
            "first": start.isoformat(), "last": end.isoformat(),
            "contract_quantity": str(contract_qty.quantize(MWH)),
            "take_or_pay_quantity": str(floor.quantize(MWH)),
            "allocated": str(taken.quantize(MWH)),
            "status": "over" if over else "running",
            "shortfall": None, "days_without_allocation": len(missing),
        }
        if not over:
            entry["reading"] = (f"running: {max(floor - taken, Decimal(0)).quantize(MWH)} MWh "
                                "still to take to reach the take-or-pay quantity")
        elif missing:
            entry["reading"] = (f"not formed: {len(missing)} day(s) have no allocation "
                                f"(first {missing[0].isoformat()})")
        else:
            shortfall = max(floor - taken, Decimal(0))
            entry["shortfall"] = str(shortfall.quantize(MWH))
            entry["reading"] = ("no shortfall" if shortfall == 0 else
                                f"shortfall {shortfall.quantize(MWH)} MWh")
            closed.append({"entry": entry, "shortfall": shortfall, "floor": floor,
                           "contract": contract_qty, "taken": taken, "end": end})
        result["periods"].append(entry)

    make_up_params = confirmed.get("make_up")
    if make_up_params is None:
        result["missing"].append("make_up")
        return result
    make_up = parse("make_up", make_up_params)
    assert isinstance(make_up, MakeUp)
    banked: list[dict[str, Any]] = []  # oldest first: arose, lapses, left
    lapsed = Decimal(0)
    for item in closed:
        end = item["end"]
        for lot in banked:
            if lot["left"] > 0 and lot["lapses"] < end:
                lapsed += lot["left"]
                lot["left"] = Decimal(0)
        threshold = (item["floor"] if make_up.recovered_above == "take_or_pay_quantity"
                     else item["contract"])
        excess = max(item["taken"] - threshold, Decimal(0))
        recovered = Decimal(0)
        for lot in banked:
            if excess <= 0:
                break
            use = min(lot["left"], excess)
            lot["left"] -= use
            excess -= use
            recovered += use
        item["entry"]["make_up_taken"] = str(recovered.quantize(MWH))
        if item["shortfall"] > 0:
            banked.append({"arose": end, "lapses": _add_years(end, make_up.within_years),
                           "left": item["shortfall"]})
    for lot in banked:
        if lot["left"] > 0 and lot["lapses"] < today:
            lapsed += lot["left"]
            lot["left"] = Decimal(0)
    result["make_up"] = {
        "balance": str(sum((lot["left"] for lot in banked), Decimal(0)).quantize(MWH)),
        "lapsed": str(lapsed.quantize(MWH)),
        "lots": [{"arose_in_period_ending": lot["arose"].isoformat(),
                  "lapses_after": lot["lapses"].isoformat(),
                  "left": str(lot["left"].quantize(MWH))} for lot in banked],
    }
    return result


__all__ = [
    "CALCULATED", "Clause", "KEY_PATTERN", "MakeUp", "ORIGINS", "Payment", "Quantity",
    "Revision", "STATUSES", "TERM_TYPES", "TakeOrPay", "TermError", "TermState", "TermType",
    "Tolerance", "check_key", "ledger", "methodology", "parse", "state", "validate",
]
