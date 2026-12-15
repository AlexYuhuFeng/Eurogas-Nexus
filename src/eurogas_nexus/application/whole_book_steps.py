"""The steps the best whole-book plan asks of the desk (WB-9).

A step is a difference between the plan and what the book already holds or has scheduled: a
hub trade, capacity or storage to book, a take, a storage move, a terminal's send-out or a
held route's flow to nominate differently. A trade or a booking the book already holds is
part of the book, so it is never a step.

The steps *to take now* are those of the gas days that already have a schedule (today and
tomorrow). Each says what leaving it out would cost: the same book planned once more with
that step undone (a trade or booking not made, a nomination left as scheduled) and
everything else free to move. It also names the limit of its own it stands at, where it
stands at one. Nothing here trades, books or nominates (AGENTS.md rule 8).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date, timedelta
from typing import Any

from eurogas_nexus.application.whole_book_limits import binding
from eurogas_nexus.optimization.whole_book import (
    CAPACITY,
    BudgetSpent,
    Hold,
    NotSolved,
    Plan,
    Result,
    floor_owed,
    hold_costs,
)

#: The gas days whose steps are to take now: the ones the run reads a schedule for.
NOW_DAYS = 2
#: The steps costed one by one (each is one more solve); the rest are listed uncosted.
MAX_COSTED = 20

_MOVED = 0.5  # MWh: a planned quantity this close to the scheduled one is the same
_ORDER = {
    "book_capacity": 0,
    "book_storage": 1,
    "buy": 2,
    "sell": 3,
    "flow": 4,
    "take": 5,
    "withdraw": 6,
    "inject": 7,
    "send_out": 8,
}
#: The figures that make a step's gas days in a row one step.
_SAME = ("mwh", "scheduled_mwh", "minimum_mwh", "maximum_mwh", "capped_by", "price_basis")
#: A commitment is one step only at one price; a nomination's price may float by gas day.
_PRICED = frozenset({"buy", "sell", "book_capacity"})
_FIELDS = (
    "kind",
    "where",
    "label",
    "day",
    "last_day",
    "mwh",
    "scheduled_mwh",
    "minimum_mwh",
    "maximum_mwh",
    "price_per_mwh",
    "price_basis",
    "amount",
    "capped_by",
    "by",
)


def _cap(restrictions: Iterable[Any], target: str, target_id: str, day: date):
    """The lowest cap in force on a target that gas day, and its name."""

    found: tuple[float, str] | None = None
    for item in restrictions:
        if (
            item.target == target
            and item.target_id == target_id
            and item.first_day <= day <= item.last_day
            and (found is None or item.maximum_mwh < found[0])
        ):
            found = (float(item.maximum_mwh), item.label or item.restriction_id)
    return found


def _limit(
    mwh: float,
    most: float,
    cap: tuple[float, str] | None,
    code: str,
    left: tuple[float, float] | None = None,
):
    """What a quantity stands at: an outage's cap, or its own limit named ``code``.

    ``left`` is the least and the most the hours left in the gas day allow (a bound of the
    run's): a quantity at either stands at ``hours_left``.
    """

    if left is not None:
        top = min(most, cap[0]) if cap is not None else most
        if left[1] < top and mwh >= left[1] - _MOVED:
            return {"code": "hours_left", "mwh": round(left[1], 3)}
        if left[0] > _MOVED and mwh <= left[0] + _MOVED:
            return {"code": "hours_left", "mwh": round(left[0], 3)}
    if cap is not None and cap[0] < most:
        if mwh >= cap[0] - _MOVED:
            return {"code": "outage", "mwh": round(cap[0], 3), "label": cap[1]}
        return None
    if mwh >= most - _MOVED:
        return {"code": code, "mwh": round(most, 3)}
    return None


def _row(kind: str, where: str, label: str, day: date, mwh: float, **more: Any) -> dict[str, Any]:
    return {
        "kind": kind,
        "where": where,
        "label": label or where,
        "day": day.isoformat(),
        "mwh": round(mwh, 3),
        "scheduled_mwh": None,
        "minimum_mwh": None,
        "maximum_mwh": None,
        "price_per_mwh": None,
        "price_basis": None,
        "amount": None,
        "capped_by": None,
        "by": None,
    } | more


def _by_day(composed: Any, plan: Plan, days: Iterable[date], flows: bool) -> list[dict[str, Any]]:
    from eurogas_nexus.application.whole_book_run import (
        _moved,
        _sent_off_schedule,
        _store_rows,
        send_out_rows,
        take_changes,
    )

    book = composed.book
    wanted = set(days)
    texts = {day.isoformat() for day in wanted}
    levers = set(plan.needs)
    markets = {(item.node, item.day): item for item in book.markets}
    links: dict[date, list] = {}
    for link in book.links:
        links.setdefault(link.day, []).append(link)
    stores = {item.store_id: item for item in book.stores}
    # What the hours left in a gas day allow, per target: the least and the most.
    clock = {
        (item.target, item.target_id, item.day): (
            float(item.minimum_mwh),
            float("inf") if item.maximum_mwh is None else float(item.maximum_mwh),
        )
        for item in getattr(book, "bounds", ())
    }
    at_terminals = {str(link) for item in composed.terminals for link in item["links"]}
    scheduled = {
        (f"route:{item['route']}", str(item["day"])): float(item["mwh"])
        for item in composed.replaced
    }
    unread = set(getattr(composed, "depth_not_held", ()) or ())
    stated = set(getattr(composed, "depth_stated", ()) or ())
    uncharged = set(composed.flow_charge_not_held)
    # Per hub and gas day, the side of its trades the mandates leave no more room for.
    limits = tuple(getattr(book, "limits", ()) or ())
    full = binding(limits, plan.days) if limits else {}
    room = {
        (item.node, side): most
        for item in limits
        for side, most in (("buy", item.most_bought_mwh), ("sell", item.most_sold_mwh))
        if most is not None
    }
    rows: list[dict[str, Any]] = []
    for day in plan.days:
        if day.day not in wanted:
            continue
        text = day.day.isoformat()
        for kind, trades in (("buy", day.buys), ("sell", day.sells)):
            for node, mwh in trades:
                market = markets[(node, day.day)]
                price = market.ask if kind == "buy" else market.bid
                most = market.max_buy_mwh if kind == "buy" else market.max_sell_mwh
                rows.append(
                    _row(
                        kind,
                        node,
                        market.label,
                        day.day,
                        mwh,
                        price_per_mwh=price,
                        price_basis=composed.market_basis.get(f"{node}:{text}"),
                        amount=round(mwh * price * (-1 if kind == "buy" else 1), 2),
                        capped_by=_limit(
                            mwh,
                            most,
                            None,
                            "book_volume"
                            if f"{node}:{text}" in unread
                            else "tradable_depth"
                            if f"{node}:{text}:{'ask' if kind == 'buy' else 'bid'}" in stated
                            else "depth",
                        )
                        or (
                            {"code": "mandate", "mwh": round(room[(node, kind)], 3)}
                            if full.get((node, day.day)) == kind
                            else None
                        ),
                    )
                )
        moved = dict(day.flows)
        for link in links.get(day.day, ()):
            mwh = float(moved.get(link.link_id, 0.0))
            cap = _cap(book.restrictions, "link", link.link_id, day.day)
            if link.level == "capacity":
                if mwh > _MOVED:
                    rows.append(
                        _row(
                            "book_capacity",
                            link.link_id,
                            link.label,
                            day.day,
                            mwh,
                            price_per_mwh=link.cost_per_mwh,
                            amount=round(-mwh * link.cost_per_mwh, 2),
                            capped_by=_limit(
                                mwh,
                                link.capacity_mwh,
                                cap,
                                "book_volume"
                                if link.link_id.startswith("capacity:")
                                else "offered",
                                clock.get(("link", link.link_id, day.day)),
                            ),
                        )
                    )
                continue
            # A terminal's own send-out is told as the terminal's, below.
            if not flows or link.link_id in at_terminals:
                continue
            was = scheduled.get((link.link_id, text), 0.0)
            if abs(mwh - was) > _MOVED:
                # With no flow charge held for the route none is counted: no price is shown
                # for it rather than a charge of nothing (AGENTS rule 19).
                charged = link.link_id not in uncharged
                rows.append(
                    _row(
                        "flow",
                        link.link_id,
                        link.label,
                        day.day,
                        mwh,
                        scheduled_mwh=round(was, 3),
                        price_per_mwh=link.cost_per_mwh if charged else None,
                        amount=round(-(mwh - was) * link.cost_per_mwh, 2) if charged else None,
                        capped_by=_limit(
                            mwh,
                            link.capacity_mwh,
                            cap,
                            "held",
                            clock.get(("link", link.link_id, day.day)),
                        ),
                    )
                )
        for store_id, kept in day.stock:
            store = stores[store_id]
            if store.level == "capacity" and kept > _MOVED:
                rows.append(
                    _row(
                        "book_storage",
                        store_id,
                        store.label,
                        day.day,
                        kept,
                        price_per_mwh=store.holding_cost_per_mwh,
                        amount=round(-kept * store.holding_cost_per_mwh, 2),
                        capped_by=_limit(kept, store.limit(day.day), None, "offered"),
                    )
                )
    # Per contract whose takes stand at the share it obliges the firm to lift: that share.
    owed: dict[str, tuple[Any, float]] = {}
    for floor in book.floors:
        asked, most = floor_owed(book, floor)
        lifted = sum(
            mwh
            for day in plan.days
            if floor.first_day <= day.day <= floor.last_day
            for inflow, mwh in day.takes
            if inflow == floor.inflow_id
        )
        if most > _MOVED and lifted <= min(asked, most) + _MOVED:
            owed[floor.inflow_id] = (floor, min(asked, most))
    changes = take_changes(book.inflows, plan.days)
    # The contracts with a take below its schedule: there the share stops the dips, and a
    # take above its schedule is not the share's doing.
    dipped = {take["inflow"] for take in changes if take["mwh"] < take["scheduled_mwh"]}
    for take in changes:
        if take["day"] not in texts:
            continue
        day = date.fromisoformat(take["day"])
        cap = _cap(book.restrictions, "inflow", take["inflow"], day)
        capped = _limit(take["mwh"], take["maximum_mwh"], cap, "contract_most")
        if capped is None and take["mwh"] <= take["minimum_mwh"] + _MOVED:
            capped = {"code": "contract_least", "mwh": round(take["minimum_mwh"], 3)}
        floor, share = owed.get(take["inflow"], (None, 0.0))
        if (
            capped is None
            and floor is not None
            and floor.first_day <= day <= floor.last_day
            and (take["mwh"] < take["scheduled_mwh"] or take["inflow"] not in dipped)
        ):
            # A take that dips as far as the share lets it, or one the share lifts.
            capped = {"code": "obligation", "mwh": round(share, 3)}
        rows.append(
            _row(
                "take",
                take["inflow"],
                take["label"],
                day,
                take["mwh"],
                scheduled_mwh=take["scheduled_mwh"],
                minimum_mwh=take["minimum_mwh"],
                maximum_mwh=take["maximum_mwh"],
                price_per_mwh=take["price_per_mwh"],
                amount=take["amount"],
                capped_by=capped,
            )
        )
    for move in _store_rows(composed, plan):
        if move["day"] not in texts or not _moved(move):
            continue
        store = stores[move["store"]]
        for kind, side, most in (
            ("withdraw", "withdrawal", store.withdrawal_limit_mwh),
            ("inject", "injection", store.injection_limit_mwh),
        ):
            mwh, was = move[f"{side}_mwh"], move[f"scheduled_{side}_mwh"]
            if abs(mwh - was) <= _MOVED:
                continue
            fee = float(getattr(store, f"{side}_cost_per_mwh"))
            rows.append(
                _row(
                    kind,
                    move["store"],
                    move["label"],
                    date.fromisoformat(move["day"]),
                    mwh,
                    scheduled_mwh=round(was, 3),
                    price_per_mwh=fee,
                    amount=round(-(mwh - was) * fee, 2),
                    capped_by=_limit(
                        mwh,
                        most,
                        None,
                        "rate",
                        clock.get((side, move["store"], date.fromisoformat(move["day"]))),
                    ),
                )
            )
    terminals = {str(item["node"]): item for item in composed.terminals}
    for sent in send_out_rows(composed.terminals, plan.days):
        if sent["day"] not in texts or not _sent_off_schedule(sent):
            continue
        day = date.fromisoformat(sent["day"])
        own = set(map(str, terminals[sent["terminal"]]["links"]))
        most, least, cut, late = 0.0, 0.0, None, False
        for link in links.get(day, ()):
            if link.link_id not in own or (link.level == "capacity" and CAPACITY not in levers):
                continue
            cap = _cap(book.restrictions, "link", link.link_id, day)
            top = min(link.capacity_mwh, cap[0]) if cap is not None else link.capacity_mwh
            if cap is not None and cap[0] < link.capacity_mwh:
                cut = cap[1]
            left = clock.get(("link", link.link_id, day))
            if left is not None:
                least += min(left[0], top)
                if left[1] < top:
                    top, late = left[1], True
            most += top
        capped = None
        if sent["mwh"] >= most - _MOVED:
            capped = (
                {"code": "hours_left", "mwh": round(most, 3)}
                if late
                else {"code": "outage", "mwh": round(most, 3), "label": cut}
                if cut
                else {"code": "right", "mwh": round(most, 3)}
            )
        elif least > _MOVED and sent["mwh"] <= least + _MOVED:
            capped = {"code": "hours_left", "mwh": round(least, 3)}
        rows.append(
            _row(
                "send_out",
                sent["terminal"],
                sent["label"],
                day,
                sent["mwh"],
                scheduled_mwh=sent["scheduled_mwh"],
                capped_by=capped,
            )
        )
    # The cut-off each step is handed in by, where one is still ahead: a nomination by the
    # next at its hub, a hub trade by the gas day's last; a booking has none read.
    cutoffs = getattr(composed, "cutoffs", None) or {}
    at = (
        {item.inflow_id: item.node for item in book.inflows}
        | {item.link_id: item.source for item in book.links}
        | {item.store_id: item.node for item in book.stores}
    )
    for row in rows:
        if row["kind"].startswith("book"):
            continue
        traded = row["kind"] in ("buy", "sell")
        node = row["where"] if traded or row["kind"] == "send_out" else at.get(row["where"])
        found = cutoffs.get(f"{node}:{row['day']}")
        if found:
            # Today's nominations are counted from the next re-nomination cycle.
            row["by"] = found["last"] if traded else found.get("cycle") or found["next"]
    return rows


def _merged(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Rows by gas day as steps over gas days in a row.

    Storage on offer is one step over the days it holds gas (``mwh`` the most held); any
    other thing is one step while its figures stay the same. ``amount`` adds up; a price is
    kept only where it is one price over the step's days; ``by`` is the earliest cut-off of
    the step's days.
    """

    steps: list[dict[str, Any]] = []
    for row in sorted(rows, key=lambda item: (item["kind"], item["where"], item["day"])):
        last = steps[-1] if steps else None
        follows = (
            last is not None
            and (last["kind"], last["where"]) == (row["kind"], row["where"])
            and date.fromisoformat(row["day"])
            == date.fromisoformat(last["last_day"]) + timedelta(days=1)
        )
        if follows and row["kind"] == "book_storage":
            assert last is not None
            last["last_day"] = row["day"]
            last["amount"] = round(last["amount"] + row["amount"], 2)
            if row["mwh"] > last["mwh"]:
                last["mwh"], last["capped_by"] = row["mwh"], row["capped_by"]
            elif row["capped_by"] is None and row["mwh"] >= last["mwh"]:
                last["capped_by"] = None
            continue
        if (
            follows
            and last is not None
            and all(last[name] == row[name] for name in _SAME)
            and (row["kind"] not in _PRICED or last["price_per_mwh"] == row["price_per_mwh"])
        ):
            last["last_day"] = row["day"]
            # The step is handed in by the earliest cut-off of its gas days: tomorrow's
            # day-ahead nomination closes before today's last re-nomination.
            if row["by"] and (last["by"] is None or row["by"]["at_utc"] < last["by"]["at_utc"]):
                last["by"] = row["by"]
            if row["amount"] is not None:
                last["amount"] = round((last["amount"] or 0.0) + row["amount"], 2)
            if last["price_per_mwh"] != row["price_per_mwh"]:
                last["price_per_mwh"] = None
            continue
        steps.append({**row, "last_day": row["day"]})
    return sorted(
        steps, key=lambda item: (_ORDER.get(item["kind"], 99), item["day"], item["where"])
    )


def step_rows(
    composed: Any, plan: Plan, days: Iterable[date], *, flows: bool = True
) -> list[dict[str, Any]]:
    """What ``plan`` asks of the desk on ``days``, as steps over gas days in a row.

    Args:
        composed: The run's input (``whole_book_run.Composed``).
        plan: One of the run's plans.
        days: The gas days to tell (consecutive days of the run).
        flows: Whether a held route's flow that differs from its schedule is a step. Only
            gas days with a schedule have one to differ from.

    Returns:
        The steps, bookings first, then hub trades, then nominations. ``mwh`` is a day's
        quantity (for storage on offer the most held); ``scheduled_mwh`` what stands for a
        nomination and ``None`` for a new commitment; ``amount`` the step's money over its
        days against what stands (a cost negative); ``capped_by`` the limit of its own the
        step stands at (``code``, ``mwh`` and for an outage its ``label``), or ``None``;
        ``by`` the earliest cut-off the step's gas days are handed in by (``at_utc``,
        ``key``, ``name``, ``basis``, ``source``), or ``None`` where none is read or none is
        ahead.
    """

    return _merged(_by_day(composed, plan, days, flows))


def _days(row: Mapping[str, Any]) -> list[date]:
    first, last = date.fromisoformat(row["day"]), date.fromisoformat(row["last_day"])
    return [first + timedelta(days=offset) for offset in range((last - first).days + 1)]


def _holds(composed: Any, row: Mapping[str, Any]) -> tuple[Hold, ...] | None:
    """The step undone: what to hold so the book is planned without it. ``None`` when the
    step cannot be undone on its own (a terminal with more than one slot's send-out)."""

    kind, where = row["kind"], str(row["where"])
    was = float(row["scheduled_mwh"] or 0.0)
    days = _days(row)
    if kind in ("buy", "sell"):
        return tuple(Hold(kind, where, day, 0.0) for day in days)
    if kind == "book_capacity":
        return tuple(Hold("link", where, day, 0.0) for day in days)
    if kind == "book_storage":
        return tuple(Hold("stock", where, day, 0.0) for day in days)
    if kind == "flow":
        return tuple(Hold("link", where, day, was) for day in days)
    if kind == "take":
        return tuple(Hold("inflow", where, day, was) for day in days)
    if kind in ("inject", "withdraw"):
        target = "injection" if kind == "inject" else "withdrawal"
        return tuple(Hold(target, where, day, was) for day in days)
    if kind == "send_out":
        terminal = next(item for item in composed.terminals if str(item["node"]) == where)
        wanted = set(map(str, terminal["links"]))
        holds: list[Hold] = []
        for day in days:
            links = [
                link for link in composed.book.links if link.day == day and link.link_id in wanted
            ]
            own = [link for link in links if link.level != "capacity"]
            if len(own) != 1:
                return None
            holds.append(Hold("link", own[0].link_id, day, was))
            holds.extend(
                Hold("link", link.link_id, day, 0.0) for link in links if link.level == "capacity"
            )
        return tuple(holds)
    return None


def steps_now(composed: Any, result: Result, *, cost: bool = True) -> dict[str, Any]:
    """The best plan's steps to take now, each with its worth.

    The steps of the gas days that have a schedule, then (``ahead`` true) the capacity and
    storage the plan books for later gas days: a booking is made ahead of its gas day, a
    hub trade or a nomination for a later day is not.

    Args:
        composed: The run's input.
        result: The run's result.
        cost: Whether to cost the steps (one more solve each).

    Returns:
        ``days`` (the gas days that have a schedule), ``steps`` and ``later`` (the number of
        the plan's other steps on later gas days). On top of ``step_rows``' figures a step
        carries ``costed`` (false beyond the number costed one by one, or where it cannot be
        undone on its own), ``worth`` (what the plan loses with the step left out and
        everything else planned again; ``None`` when not costed or no plan holds without
        it), ``short_mwh`` (the firm gas that goes undelivered on top) and ``needed`` (no
        plan holds without it). Under a time budget (``optimization.whole_book.deadline``)
        a step whose cost was not worked out in time also carries ``not_in_time`` true.
    """

    best = result.best
    days = result.days[:NOW_DAYS]
    rows = [row | {"ahead": False} for row in step_rows(composed, best, days)]
    later = step_rows(composed, best, result.days[NOW_DAYS:], flows=False)
    rows += [row | {"ahead": True} for row in later if row["kind"].startswith("book")]
    undone: list[tuple[int, Sequence[Hold]]] = []
    for index, row in enumerate(rows):
        row |= {"costed": False, "worth": None, "short_mwh": 0.0, "needed": False}
        if cost and len(undone) < MAX_COSTED and (holds := _holds(composed, row)) is not None:
            undone.append((index, holds))
    late = False
    try:
        costs = hold_costs(composed.book, best.key, [holds for _index, holds in undone])
        # ``hold_costs`` gives fewer costs than sets only when the time budget ran out.
        late = len(costs) < len(undone)
    except BudgetSpent:
        costs, late = (), True
    except (ValueError, NotSolved):
        costs = ()
    # Under a time budget the steps not costed in time are said so, never left to read as
    # costing nothing.
    if late:
        for index, _undo in undone[len(costs):]:
            rows[index] |= {"not_in_time": True}
    for (index, _undo), found in zip(undone, costs, strict=False):
        row = rows[index]
        if not found.possible:
            row |= {"costed": True, "needed": True}
        elif found.cost is not None:
            row |= {
                "costed": True,
                "worth": round(found.cost, 2),
                "short_mwh": round(found.short_mwh or 0.0, 3),
            }
    return {
        "days": [day.isoformat() for day in days],
        "steps": rows,
        "later": sum(1 for row in later if not row["kind"].startswith("book")),
    }


def marked(now: Mapping[str, Any], before: Mapping[str, Any] | None) -> dict[str, Any]:
    """``now`` with each step's ``status`` against the plan it replaces, and what that plan
    asked for that this one no longer does.

    ``new``: that plan had no such step on any of the step's gas days; ``changed``: it had
    one for another quantity; ``same`` otherwise. ``None`` when there is no plan before.
    ``gone`` lists the earlier plan's steps, for gas days still ahead, that no step of this
    plan stands in for: a trade or booking no longer wanted, a nomination back at its
    schedule.
    """

    def met(row: Mapping[str, Any], others: Iterable[Mapping[str, Any]]) -> list:
        return [
            item
            for item in others
            if (item.get("kind"), item.get("where")) == (row.get("kind"), row.get("where"))
            and str(item.get("day")) <= str(row.get("last_day"))
            and str(item.get("last_day")) >= str(row.get("day"))
        ]

    earlier = list((before or {}).get("steps") or [])
    current = list(now.get("steps") or [])
    steps = []
    for row in current:
        status = None
        if before is not None:
            found = met(row, earlier)
            if not found:
                status = "new"
            elif any(abs(float(item.get("mwh") or 0.0) - row["mwh"]) <= _MOVED for item in found):
                status = "same"
            else:
                status = "changed"
        steps.append({**row, "status": status})
    first = str((now.get("days") or [""])[0])
    gone = [
        {name: item.get(name) for name in (*_FIELDS, "ahead")}
        for item in earlier
        if str(item.get("last_day")) >= first and not met(item, current)
    ]
    return {**now, "steps": steps, "gone": gone}


__all__ = ["MAX_COSTED", "NOW_DAYS", "marked", "step_rows", "steps_now"]
