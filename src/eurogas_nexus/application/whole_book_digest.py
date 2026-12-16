"""Whole-book plan rows, deterministic digests, and trader notification text.

Extracted from :mod:`eurogas_nexus.application.whole_book_run` so plan-row aggregation,
change-detection digests, and trader-facing notification formatting live in a cohesive,
pure module with zero circular dependencies.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from eurogas_nexus.application.whole_book_economics import (
    _MOVED,
    CURRENCY,
    PRICE_BASES,
    _digest,
    _span,
)
from eurogas_nexus.optimization.whole_book import Plan, Result

if TYPE_CHECKING:
    from eurogas_nexus.application.whole_book_run import Composed


def _part(item: Any, name: str) -> Any:
    return item[name] if isinstance(item, Mapping) else getattr(item, name)


def storage_moves(
    labels: Mapping[str, str], scheduled: Iterable[Mapping[str, Any]], days: Iterable[Any]
) -> list[dict[str, Any]]:
    """A plan's storage moves by store and gas day, beside what was scheduled.

    Args:
        labels: Each planned store's name, by store id.
        scheduled: The scheduled moves the run replaced (``Composed.storage_scheduled``).
        days: The plan's day plans (as the engine returns them or as stored).

    Returns:
        One row per store and gas day with a planned or a scheduled move.
    """

    was = {(str(item["store"]), str(item["day"])): item for item in scheduled}
    rows: list[dict[str, Any]] = []
    for day in days:
        text = str(_part(day, "day"))
        injected = {str(k): float(v) for k, v in _part(day, "injections")}
        withdrawn = {str(k): float(v) for k, v in _part(day, "withdrawals")}
        stock = {str(k): float(v) for k, v in _part(day, "stock")}
        for store in sorted(labels):
            before = was.get((store, text)) or {}
            row = {
                "store": store,
                "label": labels[store] or store,
                "day": text,
                "injection_mwh": round(injected.get(store, 0.0), 3),
                "withdrawal_mwh": round(withdrawn.get(store, 0.0), 3),
                "stock_mwh": round(stock.get(store, 0.0), 3),
                "scheduled_injection_mwh": float(before.get("injection_mwh") or 0.0),
                "scheduled_withdrawal_mwh": float(before.get("withdrawal_mwh") or 0.0),
            }
            if any(
                row[name] > 0
                for name in (
                    "injection_mwh",
                    "withdrawal_mwh",
                    "scheduled_injection_mwh",
                    "scheduled_withdrawal_mwh",
                )
            ):
                rows.append(row)
    return rows


def send_out_rows(
    terminals: Iterable[Mapping[str, Any]], days: Iterable[Any]
) -> list[dict[str, Any]]:
    """A plan's send-out by LNG terminal and gas day, beside what the cargo plan has.

    Args:
        terminals: The terminals the run plans (``Composed.terminals``).
        days: The plan's day plans (as the engine returns them or as stored).

    Returns:
        One row per terminal and gas day with a planned or a scheduled send-out: ``mwh``
        through the slots' own right and any extra send-out booked, and ``stock_mwh``, what
        the terminal holds for the book at the end of the gas day.
    """

    terminals = list(terminals)
    rows: list[dict[str, Any]] = []
    for day in days:
        text = str(_part(day, "day"))
        flows = {str(k): float(v) for k, v in _part(day, "flows")}
        stock = {str(k): float(v) for k, v in _part(day, "stock")}
        for item in terminals:
            sent = sum(flows.get(str(link), 0.0) for link in item.get("links") or [])
            was = float((item.get("scheduled") or {}).get(text) or 0.0)
            if sent <= 0 and was <= 0:
                continue
            rows.append(
                {
                    "terminal": str(item["node"]),
                    "label": str(item.get("label") or item["node"]),
                    "day": text,
                    "mwh": round(sent, 3),
                    "scheduled_mwh": round(was, 3),
                    "stock_mwh": round(
                        sum(stock.get(str(store), 0.0) for store in item.get("stores") or []), 3
                    ),
                }
            )
    return rows


def _sent_off_schedule(row: Mapping[str, Any]) -> bool:
    return abs(float(row["mwh"]) - float(row["scheduled_mwh"])) > _MOVED


def over_days(
    rows: Iterable[Mapping[str, Any]],
    *,
    of: tuple[str, ...],
    same: tuple[str, ...],
    summed: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """Rows by gas day as rows by span of gas days.

    Rows of one thing (its ``of`` fields) on consecutive gas days whose ``same`` figures agree
    become one row from ``day`` to ``last_day``. ``summed`` figures add up over the span; any
    other figure is the last day's.
    """

    def thing(row: Mapping[str, Any]) -> tuple[str, ...]:
        return tuple(str(row[name]) for name in of)

    def agree(a: Any, b: Any) -> bool:
        if isinstance(a, int | float) and isinstance(b, int | float):
            return abs(a - b) <= 0.0005
        return a == b

    spans: list[dict[str, Any]] = []
    for row in sorted(rows, key=lambda item: (thing(item), str(item["day"]))):
        last = spans[-1] if spans else None
        if (
            last is not None
            and thing(last) == thing(row)
            and date.fromisoformat(str(row["day"]))
            == date.fromisoformat(last["last_day"]) + timedelta(days=1)
            and all(agree(last[name], row[name]) for name in same)
        ):
            joined = {**row, "day": last["day"], "last_day": str(row["day"])}
            for name in summed:
                joined[name] = round(float(last[name]) + float(row[name]), 2)
            spans[-1] = joined
        else:
            spans.append({**row, "last_day": str(row["day"])})
    return sorted(spans, key=lambda item: (item["day"], thing(item)))


#: The figures of a moved take, and of a store's moves, that make gas days in a row one step
#: (a take's price last: a sentence that does not state it joins days at different prices).
TAKE_SAME = ("mwh", "scheduled_mwh", "minimum_mwh", "maximum_mwh", "price_per_mwh")
_STORE_SAME = (
    "injection_mwh",
    "withdrawal_mwh",
    "scheduled_injection_mwh",
    "scheduled_withdrawal_mwh",
)


def take_changes(inflows: Iterable[Any], days: Iterable[Any]) -> list[dict[str, Any]]:
    """A plan's takes that differ from what is scheduled, where the take is a choice.

    Args:
        inflows: The run's inflows (as the engine takes them or as stored).
        days: The plan's day plans (as the engine returns them or as stored).

    Returns:
        One row per contract and gas day whose planned take is not the scheduled one.
        ``amount`` is what the difference costs (negative) or saves at the contract's price.
    """

    def part(item: Any, name: str) -> Any:
        return item.get(name) if isinstance(item, Mapping) else getattr(item, name)

    taken = {
        (str(_part(day, "day")), str(key)): float(mwh)
        for day in days
        for key, mwh in _part(day, "takes")
    }
    rows: list[dict[str, Any]] = []
    for item in inflows:
        scheduled = part(item, "scheduled_mwh")
        if scheduled is None:
            continue
        day, inflow = str(part(item, "day")), str(part(item, "inflow_id"))
        mwh = round(taken.get((day, inflow), 0.0), 3)
        if abs(mwh - float(scheduled)) <= _MOVED:
            continue
        price = float(part(item, "cost_per_mwh") or 0.0)
        rows.append(
            {
                "inflow": inflow,
                "label": str(part(item, "label") or inflow),
                "day": day,
                "mwh": mwh,
                "scheduled_mwh": float(scheduled),
                "minimum_mwh": float(part(item, "minimum_mwh") or 0.0),
                "maximum_mwh": float(part(item, "maximum_mwh") or 0.0),
                "price_per_mwh": price,
                "amount": round(-(mwh - float(scheduled)) * price, 2),
            }
        )
    return sorted(rows, key=lambda row: (row["day"], row["inflow"]))


def _moved(row: Mapping[str, Any]) -> bool:
    """Whether a storage row's plan differs from its schedule."""

    return (
        abs(row["injection_mwh"] - row["scheduled_injection_mwh"]) > _MOVED
        or abs(row["withdrawal_mwh"] - row["scheduled_withdrawal_mwh"]) > _MOVED
    )


def plan_digest(
    result: Result,
    inflows: Iterable[Any] = (),
    ended: Iterable[Mapping[str, Any]] = (),
    hedges: Iterable[Mapping[str, Any]] = (),
    *,
    without: date | None = None,
) -> str:
    """What the best plan asks of a person and what holds it back (no price, no value).

    ``inflows`` are the run's own: a take the plan moves off its schedule is part of what it
    asks. ``ended`` are the run's ``endings``: a contract whose ending starts or stops paying
    is news for the desk, whatever the amount. ``hedges`` are the run's hedge rows: a paper
    hedge that starts or stops standing with no gas behind it is news the same way.

    ``without`` leaves that gas day's takes, storage moves, trades and bookings out: what the
    rest of the plan asks, however much of that day the clock still lets it move. What the
    plan leaves short or to cash-out that day stays in.
    """

    from eurogas_nexus.application.whole_book_hedges import over_hedged

    def span(first: date, last: date) -> list[str] | None:
        """A row's gas days less ``without``; ``None`` when that leaves none."""

        if without is not None and first == without:
            first += timedelta(days=1)
        if without is not None and last == without:
            last -= timedelta(days=1)
        return None if last < first else [first.isoformat(), last.isoformat()]

    left_out = None if without is None else without.isoformat()
    best = result.best
    takes = [
        [row["day"], row["inflow"], round(row["mwh"], 0)]
        for row in take_changes(inflows, best.days)
        if row["day"] != left_out
    ]
    paying = sorted(str(row["contract"]) for row in ended if row.get("pays"))
    over = over_hedged(hedges)
    return _digest(
        ({"takes": takes} if takes else {})
        | ({"endings": paying} if paying else {})
        | ({"hedges": over} if over else {})
        | (
            {
                "cash_out": [
                    [
                        item.node,
                        item.side,
                        item.first_day.isoformat(),
                        item.last_day.isoformat(),
                        round(item.mwh_per_day, 1),
                    ]
                    for item in best.imbalances
                ]
            }
            if best.imbalances
            else {}
        )
        | {
            "plan": best.key,
            "storage": [
                [day.day.isoformat(), store, round(mwh, 0), side]
                for day in best.days
                if day.day != without
                for side, moves in (("in", day.injections), ("out", day.withdrawals))
                for store, mwh in moves
            ],
            "actions": [
                [a.kind, a.where, *days, round(a.mwh_per_day, 1)]
                for a in best.actions
                if (days := span(a.first_day, a.last_day)) is not None
            ],
            "short": [
                [
                    s.outflow_id,
                    s.first_day.isoformat(),
                    s.last_day.isoformat(),
                    round(s.mwh_per_day, 1),
                ]
                for s in best.shortfalls
            ],
            "restrictions": sorted(item.restriction_id for item in result.restrictions),
        }
    )


def _today_moves(steps: Mapping[str, Any], today: date) -> dict[str, float]:
    """How far each of today's steps moves its quantity off what stands (a new trade or
    booking: from nothing), by kind and place."""

    return {
        f"{row['kind']}:{row['where']}": round(
            abs(float(row["mwh"]) - float(row.get("scheduled_mwh") or 0.0)), 3
        )
        for row in steps.get("steps") or []
        if row["day"] == today.isoformat()
    }


def _store_rows(composed: Composed, plan: Plan) -> list[dict[str, Any]]:
    # A terminal's tank is not a store the desk nominates: its send-out is told instead.
    at_terminals = {str(store) for item in composed.terminals for store in item["stores"]}
    labels = {
        item.store_id: item.label or item.store_id
        for item in composed.book.stores
        if item.store_id not in at_terminals
    }
    return storage_moves(labels, composed.storage_scheduled, plan.days)


def _idle(composed: Composed, result: Result) -> bool:
    best = result.best
    if best.actions or best.shortfalls or best.unplaced or result.restrictions:
        return False
    if best.imbalances:
        return False
    # A storage move or a take that differs from the schedule is a step for the desk too.
    if take_changes(composed.book.inflows, best.days):
        return False
    if any(_sent_off_schedule(row) for row in send_out_rows(composed.terminals, best.days)):
        return False
    return not any(_moved(row) for row in _store_rows(composed, best))


def _cashed_mwh(plan: Plan) -> float:
    return plan.imbalance_long_mwh + plan.imbalance_short_mwh


def _held_plan(result: Result) -> Plan | None:
    return next((plan for plan in result.plans if plan.key == "held"), None)


_PLAN_NAMES = {
    "held": "nothing new",
    "trade": "hub trades",
    "book": "new capacity",
    "trade_and_book": "hub trades and new capacity",
}


def _eur(amount: float) -> str:
    return f"{CURRENCY} {amount:+,.0f}"


def _quantity(mwh_per_day: float, first: date, last: date) -> str:
    return f"{mwh_per_day:,.0f} {'MWh' if first == last else 'MWh/d'}"


_CAPPED = {
    "depth": "all the quote shows",
    "tradable_depth": "the depth the quote states as tradable that gas day",
    "book_volume": "the book's own volume that gas day",
    "offered": "all that is on offer",
    "held": "all the capacity held",
    "contract_most": "the contract's most",
    "contract_least": "the contract's least",
    "rate": "the facility's daily rate",
    "right": "all the slot's rights send out",
    "hours_left": "the hours left in the gas day",
    "mandate": "all the mandates allow that month",
    "obligation": "the share the contract obliges the firm to lift",
}


def _basis_said(basis: Any) -> str:
    """`` (month price)`` after a step's price planned from a wider product than its day."""

    return f" ({basis} price)" if basis in PRICE_BASES[1:] else ""


def _step_line(row: Mapping[str, Any]) -> str:
    """One step of a plan as a line of the notification."""

    kind, label = row["kind"], row["label"]
    first, last = date.fromisoformat(row["day"]), date.fromisoformat(row["last_day"])
    span = _span(first, last)
    mwh, was = float(row["mwh"]), float(row["scheduled_mwh"] or 0.0)
    if kind == "book_storage":
        return (
            f"- Book {label} for up to {mwh:,.0f} MWh, {span}, at "
            f"{row['price_per_mwh']:,.3f} per MWh and gas day: {_eur(row['amount'])}"
        )
    if kind in ("buy", "sell", "book_capacity"):
        verb = {"buy": "Buy", "sell": "Sell", "book_capacity": "Book"}[kind]
        return (
            f"- {verb} {_quantity(mwh, first, last)} "
            f"{'on' if kind == 'book_capacity' else 'at'} {label}, {span}, at "
            f"{row['price_per_mwh']:,.3f}"
            f"{_basis_said(row.get('price_basis'))}: "
            f"{_eur(row['amount'])}"
        )
    if kind == "take":
        return (
            f"- Take {_quantity(mwh, first, last)} under {label}, {span} "
            f"({_quantity(was, first, last)} scheduled; its swing allows "
            f"{row['minimum_mwh']:,.0f} to {row['maximum_mwh']:,.0f})"
        )
    if kind == "send_out":
        said = (
            f"{_quantity(was, first, last)} in the cargo plan"
            if was > 0
            else "none in the cargo plan"
        )
        start = f"Send out {_quantity(mwh, first, last)} at" if mwh > 0 else "No send-out at"
        return f"- {start} {label}, {span} ({said})"
    verb, none, link = {
        "withdraw": ("Withdraw", "No withdrawal", "from"),
        "inject": ("Inject", "No injection", "into"),
        "flow": ("Flow", "No flow", "on"),
    }[kind]
    said = f"{_quantity(was, first, last)} scheduled" if was > 0 else "none scheduled"
    start = f"{verb} {_quantity(mwh, first, last)}" if mwh > 0 else none
    return f"- {start} {link} {label}, {span} ({said})"


def _left_out(row: Mapping[str, Any]) -> str:
    """What follows a step to take now: the limit it stands at and what leaving it out costs."""

    said = ""
    capped = row.get("capped_by")
    if capped:
        limit = capped.get("label") if capped["code"] == "outage" else _CAPPED.get(capped["code"])
        if limit:
            said += f"; capped by {limit}"
    if row.get("needed"):
        return said + "; no plan holds without it"
    if not row.get("costed") or row.get("worth") is None:
        return said
    short = float(row.get("short_mwh") or 0.0)
    worse = f"the plan is {CURRENCY} {row['worth']:,.0f} worse" if row["worth"] >= 0.5 else ""
    gone = f"{short:,.0f} MWh of firm gas goes short" if short > _MOVED else ""
    if not worse and not gone:
        return said + "; left out, another way is worth the same"
    return said + "; left out, " + " and ".join(part for part in (worse, gone) if part)


def message(
    composed: Composed,
    result: Result,
    *,
    simulated: bool,
    takes_worth: Mapping[str, float] | None = None,
    ended: Iterable[Mapping[str, Any]] = (),
    now: Mapping[str, Any] | None = None,
    hedges: Iterable[Mapping[str, Any]] = (),
) -> tuple[str, str]:
    """The notification's title and body, from the engine's figures alone.

    ``now`` is the run's ``steps_now``: the steps of the gas days that have a schedule, each
    with what leaving it out would cost. Without it those steps are told uncosted. Where its
    steps carry a ``status`` against the plan last told (``whole_book_steps.marked``), only
    the new and the changed ones are listed, the others are counted, and the steps that plan
    asked for and this one does not are named.
    """

    best = result.best
    days = result.days
    costed = [item for item in result.restrictions if item.costed]
    if result.restrictions:
        title = "Whole book re-planned: " + ", ".join(
            sorted({item.label or item.restriction_id for item in result.restrictions})[:2]
        )
    else:
        title = "Whole book re-planned"
    lines = [
        f"Gas days {_span(days[0], days[-1])}. Best plan: {_PLAN_NAMES.get(best.key, best.key)}."
    ]
    from eurogas_nexus.application.whole_book_steps import NOW_DAYS, steps_now

    # What to do now comes first, each step with what leaving it out would cost; then what
    # the plan books ahead. The other steps of later gas days are counted, not listed: they
    # are in the plan and nothing about them has to be done yet.
    if now is None:
        now = steps_now(composed, result, cost=False)
    soon = [row for row in now.get("steps") or [] if not row.get("ahead")]
    ahead = [row for row in now.get("steps") or [] if row.get("ahead")]
    later = int(now.get("later") or 0)
    first_days = _span(days[0], days[:NOW_DAYS][-1])
    uncharged = set(composed.flow_charge_not_held)

    def told(row: Mapping[str, Any]) -> str:
        said = _step_line(row)
        if row["kind"] == "flow" and row["where"] in uncharged:
            said = said[:-1] + "; no flow charge is held for it, so none is counted)"
        return said + _left_out(row)

    def listed(rows: list, most: int, what: str) -> list[str]:
        said = [told(row) for row in rows[:most]]
        if len(rows) > most:
            said.append(f"- and {len(rows) - most} more {what}")
        return said

    def count(number: int, one: str, many: str) -> str:
        return f"{number} {one if number == 1 else many}"

    # Against the plan last told, a step that stands as it was is counted, not said again.
    compared = any(row.get("status") for row in now.get("steps") or [])
    stands = [row for row in soon if row.get("status") == "same"]
    fresh = [row for row in soon if row.get("status") != "same"]
    booked = [row for row in ahead if row.get("status") == "same"]
    to_book = [row for row in ahead if row.get("status") != "same"]
    if fresh:
        since = ", new or changed since the last plan" if compared else ""
        lines.append(f"To do now, for {first_days}{since}:")
        lines.extend(listed(fresh, 12, "steps"))
        if stands:
            lines.append(
                f"As in the last plan: {count(len(stands), 'more step', 'more steps')} to do now."
            )
    elif stands:
        lines.append(
            f"To do now, for {first_days}: {count(len(stands), 'step', 'steps')}, "
            "as in the last plan."
        )
    elif ahead or later:
        lines.append(f"Nothing to do now for {first_days}.")
    gone = list(now.get("gone") or [])
    if gone:
        # Told so a step the desk has not taken yet is not taken on the strength of the
        # last notice.
        lines.append("No longer in the plan:")
        lines.extend(_step_line(row) for row in gone[:6])
        if len(gone) > 6:
            lines.append(f"- and {len(gone) - 6} more steps")
    if to_book:
        lines.append("To book ahead:")
        lines.extend(listed(to_book, 6, "bookings"))
    if booked:
        lines.append(
            f"To book ahead, as in the last plan: {count(len(booked), 'booking', 'bookings')}."
        )
    if later:
        lines.append(
            f"Later gas days: {later} more step{'' if later == 1 else 's'} in the plan "
            "(hub trades and nominations), none to act on yet."
        )
    if not soon and not ahead and not later:
        lines.append("- No new step: what the book holds covers it.")
    if takes_worth is not None and take_changes(composed.book.inflows, best.days):
        said = (
            "Takes moved off their schedule, against leaving every take as scheduled: "
            f"{_eur(takes_worth['amount'])}"
        )
        if takes_worth.get("more_delivered_mwh", 0.0) > _MOVED:
            said += f", {takes_worth['more_delivered_mwh']:,.0f} MWh more firm gas delivered"
        lines.append(said + ".")
    if composed.minimum_gain and best.money.minimum_gain >= 0.5:
        lines.append(
            "These figures are after the minimum gain of "
            f"{composed.minimum_gain['value']:g} {composed.minimum_gain['currency']} a MWh on "
            f"the storage and take room the plan uses: {CURRENCY} "
            f"{best.money.minimum_gain:,.0f}."
        )
    terminal_names = {str(item["node"]): str(item["label"]) for item in composed.terminals}
    held = _held_plan(result)
    if held is not None and held.key != best.key:
        gain = best.value - held.value
        less = held.short_mwh - best.short_mwh
        # Doing nothing new leaves gas with no buyer: that gas is worth nothing in it.
        unsold = held.unplaced_mwh - best.unplaced_mwh
        cashed = _cashed_mwh(held) - _cashed_mwh(best)
        said = f"Against doing nothing new: {_eur(gain)}"
        if less > 0.5:
            said += f", {less:,.0f} MWh more firm gas delivered"
        if unsold > 0.5:
            said += f", {unsold:,.0f} MWh less left long"
        if cashed > 0.5:
            said += f", {cashed:,.0f} MWh less left to cash-out"
        lines.append(said + ".")
    for item in best.shortfalls[:6]:
        amount = "no penalty recorded" if item.amount is None else _eur(item.amount)
        lines.append(
            f"Still short: {item.label or item.outflow_id}, "
            f"{_quantity(item.mwh_per_day, item.first_day, item.last_day)}, "
            f"{_span(item.first_day, item.last_day)} ({amount})."
        )
    for item in best.unplaced[:6]:
        if item.node in terminal_names:
            lines.append(
                f"No place at {terminal_names[item.node]} for "
                f"{_quantity(item.mwh_per_day, item.first_day, item.last_day)}, "
                f"{_span(item.first_day, item.last_day)}: more than the slot's storage and "
                "send-out rights take."
            )
            continue
        lines.append(
            f"Left long at {item.node}: "
            f"{_quantity(item.mwh_per_day, item.first_day, item.last_day)}, "
            f"{_span(item.first_day, item.last_day)}."
        )
    for item in best.imbalances[:6]:
        # No cheaper way was open: the system operator settles it, at the price told.
        lines.append(
            f"Left to cash-out at {item.node}: {item.side} "
            f"{_quantity(item.mwh_per_day, item.first_day, item.last_day)}, "
            f"{_span(item.first_day, item.last_day)}, at {item.price_per_mwh:,.3f} "
            f"({_eur(item.amount)})."
        )
    for item in costed[:6]:
        said = f"{item.label or item.restriction_id} costs the book {_eur(-(item.cost or 0.0))}"
        if item.short_mwh:
            said += f" and leaves {item.short_mwh:,.0f} MWh of firm gas short"
        lines.append(said + ".")
    others = [plan for plan in result.plans if plan.key != best.key]
    if others:
        lines.append(
            "Other complete options: "
            + "; ".join(
                f"{_PLAN_NAMES.get(plan.key, plan.key)} ({_eur(plan.value_vs_best)}"
                + (f", {plan.short_mwh:,.0f} MWh short" if plan.short_mwh else "")
                + (f", {plan.unplaced_mwh:,.0f} MWh left long" if plan.unplaced_mwh > 0.5 else "")
                + (
                    f", {_cashed_mwh(plan):,.0f} MWh left to cash-out"
                    if _cashed_mwh(plan) > 0.5
                    else ""
                )
                + ")"
                for plan in others
            )
            + "."
        )
    paying = [row for row in ended if row.get("pays")]
    for row in paying[:3]:
        first, last = date.fromisoformat(row["first_day"]), date.fromisoformat(row["last_day"])
        notice = int(row["notice_days"])
        lines.append(
            f"Ending {row['label']} from {first:%d %b} would add {_eur(row['worth'])} to this "
            f"plan after its fee of {CURRENCY} {row['fee']:,.0f} "
            f"({notice} day{'' if notice == 1 else 's'}' notice; {_eur(row['within_plan'])} "
            f"within the plan's gas days, {_eur(row['after_plan'])} after them to "
            f"{last:%d %b %Y})."
        )
    if paying:
        lines.append("Ending a contract is the firm's own decision and is not a step of this plan.")
    from eurogas_nexus.application.whole_book_hedges import hedge_lines

    lines.extend(hedge_lines(hedges))
    if result.not_priced:
        lines.append(
            f"{len(result.not_priced)} lines have no price in {CURRENCY} "
            "and are taken as scheduled."
        )
    if simulated:
        lines.append("Some inputs are simulated.")
    lines.append("Nothing was traded or booked.")
    return title, "\n".join(lines)
