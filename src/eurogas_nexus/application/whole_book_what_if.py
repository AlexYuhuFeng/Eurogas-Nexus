"""A what-if on the whole book (WB-10).

The desk asks what a change it names would do to the whole book: a line of the book goes (a
cargo, a supply contract, a delivery), arrives later, or a route, a terminal's send-out or a
supply is out for some gas days; or a cargo that is not in the book is added
(``whole_book_add_cargo``: a cargo assigned late, to berth tomorrow, priced at a hub index).
It may also say what the plan is allowed to use: only some
hubs to trade at, only some books' lines, no new hub trade, no new capacity, every take left
as nominated.

The book is read as the live run reads it, the limits make the book the trader allows, the
changes are applied to that, and both are planned by the same engine
(``optimization/whole_book``). The answer is what the change costs once the book is planned
again at its best, and the steps to take now that answer it: each marked against the plan
without the change, each with what leaving it out would cost. With limits and no change, the
answer is what the limits cost against the plan without them.

Nothing is stored, told, traded, booked or nominated (AGENTS.md rule 8), and no model is
called: the same input gives the same answer.
"""

from __future__ import annotations

import os
import threading
import time as _time
from collections import OrderedDict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from eurogas_nexus.application.whole_book_run import (
    Composed,
    _aware,
    compose,
    given_document,
)
from eurogas_nexus.optimization.whole_book import (
    Book,
    Plan,
    Restriction,
    Result,
    deadline,
    optimise,
    result_dict,
)

WHAT_IF_BUDGET_ENV = "EUROGAS_NEXUS_WHOLE_BOOK_WHAT_IF_BUDGET_SECONDS"
WHAT_IF_BUDGET_DEFAULT_SECONDS = 60.0


def what_if_budget() -> float:
    """The time one what-if may spend solving, every plan of it together
    (``EUROGAS_NEXUS_WHOLE_BOOK_WHAT_IF_BUDGET_SECONDS``, 5 to 600, default 60)."""

    from eurogas_nexus.application.whole_book_live import _setting

    raw = os.environ.get(WHAT_IF_BUDGET_ENV)
    return _setting(raw, WHAT_IF_BUDGET_DEFAULT_SECONDS, low=5, high=600)


#: What a change may be.
CHANGE_KINDS = ("cancel", "delay", "outage", "add_cargo")
#: What the plan may be told to leave alone.
FIXED = ("trades", "capacity", "takes")
#: The changes one question may hold.
MAX_CHANGES = 12

_SIDES = {"in": "inflow", "out": "outflow", "link": "link"}
_REFERENCE = "what-if"


def _clock() -> datetime:
    return datetime.now(UTC)


#: Books planned lately in this process and their plans (``_planned``).
_PLANNED: OrderedDict[Book, Result] = OrderedDict()
_PLANNED_MOST = 8
_PLANNED_GUARD = threading.Lock()


def _planned(book: Book) -> Result:
    """``optimise(book)``, kept for the books planned lately in this process.

    The engine is a function of the book alone, so a book equal to one planned before (field
    by field: the cache is keyed by the book itself, never by a digest) has that plan. A
    trader's successive what-ifs on an unchanged book plan the book without the change once;
    a book any input changed is another key. Only a caller who composed the same whole book
    is answered from it, with what planning it would give that caller.
    """

    try:
        hash(book)
    except TypeError:
        return optimise(book)
    with _PLANNED_GUARD:
        found = _PLANNED.get(book)
        if found is not None:
            _PLANNED.move_to_end(book)
            return found
    result = optimise(book)
    with _PLANNED_GUARD:
        _PLANNED[book] = result
        while len(_PLANNED) > _PLANNED_MOST:
            _PLANNED.popitem(last=False)
    return result


class WhatIfError(ValueError):
    """The question cannot be asked of this book as put."""


# ----------------------------------------------------------------------------- what can be asked


def _span(items: Sequence[Any]) -> tuple[str, str]:
    days = sorted(item.day for item in items)
    return days[0].isoformat(), days[-1].isoformat()


def choices(composed: Composed) -> dict[str, Any]:
    """What a what-if can name in this book: its lines, its routes, its hubs and books."""

    book = composed.book
    lines: list[dict[str, Any]] = []
    for side, flows, name in (
        ("in", book.inflows, "inflow_id"),
        ("out", book.outflows, "outflow_id"),
    ):
        grouped: dict[str, list[Any]] = {}
        for item in flows:
            grouped.setdefault(str(getattr(item, name)), []).append(item)
        for key, items in grouped.items():
            first, last = _span(items)
            lines.append(
                {
                    "target": f"{side}:{key}",
                    "side": side,
                    "kind": items[0].kind,
                    "label": items[0].label or key,
                    "at": items[0].node,
                    "book": items[0].book_id,
                    "first_day": first,
                    "last_day": last,
                    "mwh": round(sum(item.maximum_mwh for item in items), 3),
                }
            )
    routes: list[dict[str, Any]] = []
    linked: dict[str, list[Any]] = {}
    for link in book.links:
        linked.setdefault(link.link_id, []).append(link)
    for key, items in linked.items():
        first, last = _span(items)
        routes.append(
            {
                "target": f"link:{key}",
                "label": items[0].label or key,
                "from": items[0].source,
                "to": items[0].target,
                "level": items[0].level,
                "first_day": first,
                "last_day": last,
                "mwh_per_day": round(max(item.capacity_mwh for item in items), 3),
            }
        )
    return {
        "days": [day.isoformat() for day in book.days],
        "lines": sorted(lines, key=lambda row: (row["side"], row["label"], row["target"])),
        "routes": sorted(routes, key=lambda row: (row["level"] != "held", row["label"])),
        "hubs": sorted({market.node for market in book.markets}),
        "books": sorted({item.book_id for item in (*book.inflows, *book.outflows) if item.book_id}),
        "fixed": list(FIXED),
    }


# ------------------------------------------------------------------------------- the book asked


def _tidy(composed: Composed, book: Book) -> Composed:
    """``composed`` with ``book``, less what no longer stands for anything in it.

    A terminal with no cargo to come and nothing in its tank is no longer planned: its
    send-out, its tank and what it has on offer leave with it. A restriction on a line or a
    link that is gone goes too.
    """

    arriving = {item.node for item in book.inflows}
    stores = {store.store_id: store for store in book.stores}
    links = {link.link_id for link in book.links}
    gone_links: set[str] = set()
    gone_stores: set[str] = set()
    terminals: list[dict[str, Any]] = []
    for item in composed.terminals:
        own_links = [str(key) for key in item.get("links") or []]
        own_stores = [str(key) for key in item.get("stores") or []]
        held = any(stores[key].opening_mwh > 0 for key in own_stores if key in stores)
        if str(item["node"]) in arriving or held:
            terminals.append(
                {
                    **item,
                    "links": [key for key in own_links if key in links],
                    "stores": [key for key in own_stores if key in stores],
                }
            )
            continue
        gone_links.update(own_links)
        gone_stores.update(own_stores)
    kept_links = tuple(link for link in book.links if link.link_id not in gone_links)
    kept_stores = {store.store_id for store in book.stores} - gone_stores
    known = {
        "inflow": {item.inflow_id for item in book.inflows},
        "outflow": {item.outflow_id for item in book.outflows},
        "link": {link.link_id for link in kept_links},
    }
    return replace(
        composed,
        book=replace(
            book,
            links=kept_links,
            stores=tuple(store for store in book.stores if store.store_id in kept_stores),
            restrictions=tuple(
                item for item in book.restrictions if item.target_id in known[item.target]
            ),
            bounds=tuple(
                item
                for item in book.bounds
                if item.target_id in (known["link"] if item.target == "link" else kept_stores)
            ),
        ),
        terminals=terminals,
    )


def limited(
    composed: Composed,
    *,
    hubs: Iterable[str] | None = None,
    books: Iterable[str] | None = None,
    fixed: Iterable[str] = (),
) -> Composed:
    """The book the trader allows the plan to use.

    Args:
        composed: The book as read.
        hubs: The only hubs to trade at; ``None`` for every hub.
        books: The only books whose lines are planned (a line with no book stays); ``None``
            for every book.
        fixed: What is left alone: ``trades`` (no new hub trade), ``capacity`` (no new
            capacity or storage booked), ``takes`` (every take as nominated).

    Raises:
        WhatIfError: A hub, a book or a fixed kind the book does not hold.
    """

    book = composed.book
    fixed = set(fixed)
    if unknown := fixed - set(FIXED):
        raise WhatIfError(f"nothing called {', '.join(sorted(unknown))} can be left alone")
    if books is not None:
        wanted = set(books)
        held = {item.book_id for item in (*book.inflows, *book.outflows) if item.book_id}
        if unknown := wanted - held:
            raise WhatIfError(f"no line of {', '.join(sorted(unknown))} in the plan's gas days")
        book = replace(
            book,
            inflows=tuple(i for i in book.inflows if not i.book_id or i.book_id in wanted),
            outflows=tuple(o for o in book.outflows if not o.book_id or o.book_id in wanted),
        )
    open_hubs: set[str] | None = None
    if hubs is not None:
        open_hubs = set(hubs)
        if unknown := open_hubs - {market.node for market in book.markets}:
            raise WhatIfError(f"no market at {', '.join(sorted(unknown))} in the plan")
    if "trades" in fixed:
        open_hubs = set()
    if open_hubs is not None:
        book = replace(
            book,
            markets=tuple(
                market
                if market.node in open_hubs
                else replace(market, max_buy_mwh=0.0, max_sell_mwh=0.0)
                for market in book.markets
            ),
        )
    if "capacity" in fixed:
        book = replace(
            book,
            links=tuple(link for link in book.links if link.level != "capacity"),
            stores=tuple(store for store in book.stores if store.level != "capacity"),
        )
    if "takes" in fixed:
        inflows = []
        for item in book.inflows:
            if item.scheduled_mwh is not None:
                held_at = min(max(item.scheduled_mwh, item.minimum_mwh), item.maximum_mwh)
                item = replace(item, minimum_mwh=held_at, maximum_mwh=held_at, scheduled_mwh=None)
            inflows.append(item)
        book = replace(book, inflows=tuple(inflows))
    return _tidy(composed, book)


def _target(text: str) -> tuple[str, str]:
    side, _, key = str(text or "").partition(":")
    if side not in _SIDES or not key:
        raise WhatIfError(f"{text!r} names no line or route (in:, out: or link: and its id)")
    return side, key


def _day(value: Any, days: Sequence[date], what: str) -> date:
    try:
        day = value if isinstance(value, date) else date.fromisoformat(str(value))
    except ValueError as exc:
        raise WhatIfError(f"{what} is not a date") from exc
    if not days[0] <= day <= days[-1]:
        raise WhatIfError(f"{what} {day.isoformat()} is outside the plan's gas days")
    return day


def _found(book: Book, side: str, key: str) -> list[Any]:
    if side == "in":
        found = [item for item in book.inflows if item.inflow_id == key]
    elif side == "out":
        found = [item for item in book.outflows if item.outflow_id == key]
    else:
        found = [item for item in book.links if item.link_id == key]
    if not found:
        raise WhatIfError(f"{side}:{key} is not in the plan's gas days")
    return found


def _most(item: Any) -> float:
    return float(item.capacity_mwh if hasattr(item, "capacity_mwh") else item.maximum_mwh)


def _band(item: Any, bound: Any | None) -> tuple[float, float]:
    """What has flowed on a route whatever is assumed now, and the most its gas day could
    still carry (``bound``: what the clock leaves of that gas day, if it is today's)."""

    most = _most(item)
    if bound is None:
        return 0.0, most
    if bound.maximum_mwh is not None:
        most = min(most, bound.maximum_mwh)
    return min(bound.minimum_mwh, most), most


def changed(
    composed: Composed, changes: Sequence[Mapping[str, Any]]
) -> tuple[Composed, list[dict[str, Any]]]:
    """The book with the changes asked, and each change as it was applied.

    ``cancel``: the line goes from ``from_day`` (the plan's first gas day when not given).
    ``delay``: every gas day of the line moves ``days`` later; what moves past the plan's
    last gas day leaves the plan. ``outage``: the line or link carries at most
    ``available_pct`` of what it could, from ``first_day`` to ``last_day``. A route keeps
    what has already flowed on it today: there the outage is for the hours left. An added
    cargo (``whole_book_add_cargo.AddedCargo``, read by ``what_if`` with the book) brings its
    gas in, and at a terminal its own tank and send-out.

    Raises:
        WhatIfError: A change names nothing in the book, or its figures do not fit.
    """

    from eurogas_nexus.application.whole_book_add_cargo import KIND as ADD
    from eurogas_nexus.application.whole_book_add_cargo import AddedCargo

    if len(changes) > MAX_CHANGES:
        raise WhatIfError(f"at most {MAX_CHANGES} changes in one question")
    book = composed.book
    days = book.days
    sources = dict(composed.restriction_sources)
    applied: list[dict[str, Any]] = []
    added: list[AddedCargo] = []
    for index, change in enumerate(changes):
        if isinstance(change, AddedCargo):
            book = _add(book, composed, change)
            added.append(change)
            applied.append(dict(change.told))
            continue
        kind = str(change.get("kind") or "")
        if kind == ADD:
            raise WhatIfError("an added cargo is read with the book: ask it through what_if")
        side, key = _target(str(change.get("target") or ""))
        found = _found(book, side, key)
        label = found[0].label or key
        told: dict[str, Any] = {"kind": kind, "target": f"{side}:{key}", "label": label}
        if side != "link":
            # A line whose price is not held is not in the plan's money: what the change is
            # worth then counts the gas, not what the line costs or pays.
            told["priced"] = all(item.priced for item in found)
        if kind in ("cancel", "delay") and side == "link":
            raise WhatIfError(f"a route cannot be given a {kind}: ask for an outage on it")
        if kind == "cancel":
            first = _day(change.get("from_day") or days[0], days, "from_day")
            gone = [item for item in found if item.day >= first]
            if not gone:
                raise WhatIfError(f"{label} has no gas day from {first.isoformat()} on")
            restrictions = []
            for item in book.restrictions:
                if (item.target, item.target_id) == (_SIDES[side], key):
                    if item.first_day >= first:
                        continue
                    if item.last_day >= first:
                        item = replace(item, last_day=first - timedelta(days=1))
                restrictions.append(item)
            if side == "in":
                book = replace(
                    book,
                    inflows=tuple(
                        i for i in book.inflows if not (i.inflow_id == key and i.day >= first)
                    ),
                )
            else:
                book = replace(
                    book,
                    outflows=tuple(
                        o for o in book.outflows if not (o.outflow_id == key and o.day >= first)
                    ),
                )
            book = replace(book, restrictions=tuple(restrictions))
            told |= {
                "first_day": min(item.day for item in gone).isoformat(),
                "last_day": max(item.day for item in gone).isoformat(),
                "mwh": round(sum(_most(item) for item in gone), 3),
            }
            # Where the terms for ending the contract early are recorded, what ending it
            # oneself costs: said beside the answer, never taken off it.
            ending = next(
                (
                    item
                    for item in composed.endable
                    if any((at, flow) == (side, key) for at, flow, _day in item.drop)
                ),
                None,
            )
            if ending is not None:
                told["ending"] = {
                    "fee": round(ending.fee, 2),
                    "notice_days": ending.notice_days,
                    "first_day": ending.first_day.isoformat(),
                }
        elif kind == "delay":
            try:
                later = int(change.get("days"))
            except (TypeError, ValueError) as exc:
                raise WhatIfError("a delay needs its number of gas days") from exc
            if not 1 <= later < len(days):
                raise WhatIfError(f"a delay is 1 to {len(days) - 1} gas days")
            moved = [replace(item, day=item.day + timedelta(days=later)) for item in found]
            inside = [item for item in moved if item.day <= days[-1]]
            others = book.inflows if side == "in" else book.outflows
            name = "inflow_id" if side == "in" else "outflow_id"
            kept = tuple(item for item in others if getattr(item, name) != key)
            merged = tuple(
                sorted((*kept, *inside), key=lambda item: (item.day, getattr(item, name)))
            )
            book = replace(book, inflows=merged) if side == "in" else replace(book, outflows=merged)
            told |= {
                "days": later,
                "mwh": round(sum(_most(item) for item in moved), 3),
                "after_plan_mwh": round(
                    sum(_most(item) for item in moved if item.day > days[-1]), 3
                ),
            }
        elif kind == "outage":
            first = _day(change.get("first_day") or days[0], days, "first_day")
            last = _day(change.get("last_day") or first, days, "last_day")
            if last < first:
                raise WhatIfError("an outage ends on or after the gas day it starts")
            try:
                share = float(change.get("available_pct") or 0.0)
            except (TypeError, ValueError) as exc:
                raise WhatIfError("available_pct is not a number") from exc
            if not 0.0 <= share <= 100.0:
                raise WhatIfError("available_pct is from 0 to 100")
            hit = [item for item in found if first <= item.day <= last]
            if not hit:
                raise WhatIfError(
                    f"{label} has nothing from {first.isoformat()} to {last.isoformat()}"
                )
            identity = f"{_REFERENCE}:{index + 1}"
            clock = {
                item.day: item
                for item in book.bounds
                if side == "link" and (item.target, item.target_id) == ("link", key)
            }
            bands = [(item, *_band(item, clock.get(item.day))) for item in hit]
            book = replace(
                book,
                restrictions=(
                    *book.restrictions,
                    *(
                        Restriction(
                            identity,
                            _SIDES[side],
                            key,
                            item.day,
                            item.day,
                            round(low + (most - low) * share / 100.0, 3),
                            label=f"{label}, assumed",
                            reference=_REFERENCE,
                        )
                        for item, low, most in bands
                    ),
                ),
            )
            sources[identity] = {"source": _REFERENCE, "asset": label}
            told |= {
                "first_day": first.isoformat(),
                "last_day": last.isoformat(),
                "available_pct": share,
                "mwh": round(
                    sum(most - low for _item, low, most in bands) * (1.0 - share / 100.0), 3
                ),
            }
        else:
            raise WhatIfError(f"a change is one of {', '.join(CHANGE_KINDS)}")
        applied.append(told)
    if added:
        composed = replace(
            composed,
            terminals=[
                *composed.terminals,
                *(item.terminal for item in added if item.terminal is not None),
            ],
            cutoffs=_cutoffs(composed.cutoffs, added),
            assumptions=[
                *composed.assumptions,
                *(text for item in added for text in item.assumptions),
            ],
            left_out=[*composed.left_out, *(text for item in added for text in item.left_out)],
        )
    return _tidy(replace(composed, restriction_sources=sources), book), applied


def _add(book: Book, composed: Composed, cargo: Any) -> Book:
    """``book`` with an added cargo: its gas in, its tank and send-out at its terminal. A
    market whose depth is not held trades to the book's own volume, the cargo's now too."""

    unread = set(composed.depth_not_held or ())
    markets = tuple(
        replace(
            market,
            max_buy_mwh=round(market.max_buy_mwh + cargo.volume.get(market.day, 0.0), 3),
            max_sell_mwh=round(market.max_sell_mwh + cargo.volume.get(market.day, 0.0), 3),
        )
        if market.node == cargo.hub
        and f"{market.node}:{market.day.isoformat()}" in unread
        and cargo.volume.get(market.day)
        and (market.max_buy_mwh > 0 or market.max_sell_mwh > 0)
        else market
        for market in book.markets
    )
    return replace(
        book,
        inflows=(*book.inflows, *cargo.inflows),
        links=(*book.links, *cargo.links),
        stores=(*book.stores, *cargo.stores),
        markets=markets,
    )


def _cutoffs(cutoffs: Mapping[str, Any], added: Sequence[Any]) -> dict[str, Any]:
    """The hub's cut-offs stand for an added terminal's send-out, as for a real one."""

    out = dict(cutoffs)
    for cargo in added:
        if cargo.terminal is None:
            continue
        node, hub = str(cargo.terminal["node"]), cargo.hub
        for key, found in cutoffs.items():
            at, _, day = key.rpartition(":")
            if at == hub:
                out[f"{node}:{day}"] = found
    return out


# ----------------------------------------------------------------------------------- the answer


def _level(plan: Plan) -> dict[str, Any]:
    return {
        "key": plan.key,
        "value": round(plan.value, 2),
        "short_mwh": round(plan.short_mwh, 3),
        "unpenalised_short_mwh": round(plan.unpenalised_short_mwh, 3),
        "unplaced_mwh": round(plan.unplaced_mwh, 3),
        "imbalance_mwh": round(plan.imbalance_long_mwh + plan.imbalance_short_mwh, 3),
    }


def _against(now: Plan, before: Plan) -> dict[str, Any]:
    """What ``now`` is worth against ``before``: money (negative: a loss), the firm gas more
    left short, the gas more left with no place and the gas more left to cash-out."""

    return {
        "amount": round(now.value - before.value, 2),
        "short_mwh": round(now.short_mwh - before.short_mwh, 3),
        "unpenalised_short_mwh": round(now.unpenalised_short_mwh - before.unpenalised_short_mwh, 3),
        "unplaced_mwh": round(now.unplaced_mwh - before.unplaced_mwh, 3),
        "imbalance_mwh": round(
            now.imbalance_long_mwh
            + now.imbalance_short_mwh
            - before.imbalance_long_mwh
            - before.imbalance_short_mwh,
            3,
        ),
    }


def answer(
    composed: Composed,
    *,
    changes: Sequence[Mapping[str, Any]] = (),
    limits: Mapping[str, Any] | None = None,
    simulated: bool = False,
) -> dict[str, Any]:
    """The what-if's answer for a book already read.

    Returns:
        ``asked`` (the changes as applied and the limits), ``before`` and ``after`` (the best
        plan's figures without and with what was asked), ``impact`` (after against before),
        ``limits_cost`` (with changes and limits both: what the limits alone cost),
        ``plan`` (the plan with what was asked, as the desk reads a plan, its steps to take
        now marked against the plan before) and ``gone`` (steps the plan before asked for
        that this one does not).

    Raises:
        WhatIfError: The question does not fit the book.
        ValueError, NotSolved: A book could not be planned.
    """

    from eurogas_nexus.application.whole_book_add_cargo import AddedCargo, planned
    from eurogas_nexus.application.whole_book_hedges import hedge_rows
    from eurogas_nexus.application.whole_book_steps import marked, steps_now
    from eurogas_nexus.application.whole_book_view import plan_document

    limits = dict(limits or {})
    hubs, books = limits.get("hubs"), limits.get("books")
    fixed = list(limits.get("fixed") or [])
    bounded = hubs is not None or books is not None or bool(fixed)
    if not changes and not bounded:
        raise WhatIfError("a what-if needs a change or a limit")
    for cargo in changes:
        if isinstance(cargo, AddedCargo) and books is not None and cargo.book_id:
            if cargo.book_id not in set(books):
                raise WhatIfError(
                    f"{cargo.told['label']} sits in {cargo.book_id}, which the limits leave out"
                )
    allowed = limited(composed, hubs=hubs, books=books, fixed=fixed) if bounded else composed
    after, applied = changed(allowed, changes)
    if not after.book.inflows and not after.book.outflows:
        raise WhatIfError("nothing of the book is left to plan")
    # With a change, both sides keep the limits; with limits alone, they are the question.
    base = allowed if changes else composed
    # The whole answer within the what-if's own time budget (the live re-plan's helper): a
    # plan not solved in time is no answer (``NotSolved``), a step not costed in time is
    # marked so; an answer in time is the same answer.
    with deadline(what_if_budget()):
        open_result = _planned(composed.book) if bounded else None
        before = _planned(base.book) if changes or open_result is None else open_result
        result = _planned(after.book)
        steps = marked(steps_now(after, result), steps_now(base, before, cost=False))
    out = result_dict(result) | {
        "now": steps,
        # The paper hedges against the plan with what was asked: a cancelled cargo's hedge
        # has no gas behind it.
        "hedges": hedge_rows(after, result.best),
        "restriction_sources": after.restriction_sources,
        "simulated": simulated,
    }
    plan = plan_document(given_document(after), out)
    for name in ("trigger", "change", "idle", "takes_worth", "endings"):
        plan.pop(name, None)
    limits_cost = None
    if changes and open_result is not None:
        limits_cost = _against(before.best, open_result.best)
    for told in applied:
        if told.get("kind") == "add_cargo":
            # Where the best plan sends the added cargo's gas, by gas day.
            told["planned"] = planned(told, result.best)
    return {
        "asked": {
            "changes": applied,
            "limits": {
                "hubs": None if hubs is None else sorted(set(hubs)),
                "books": None if books is None else sorted(set(books)),
                "fixed": sorted(set(fixed)),
            },
        },
        "before": _level(before.best),
        "after": _level(result.best),
        "impact": _against(result.best, before.best),
        "limits_cost": limits_cost,
        "plan": plan,
        "gone": steps["gone"],
    }


def cargo_choices(
    session, *, now: datetime | None = None, demo_desk: bool | None = None
) -> dict[str, Any] | None:
    """What the caller's book offers a cargo to be added at (``choices.cargo``: its terminals and
    hubs), read the way ``what_if`` reads it; ``None`` when there is no book to add to or the
    caller does not see every book in it."""

    from eurogas_nexus.application import whole_book_add_cargo as adding
    from eurogas_nexus.security.portfolio_scope import visible_book_ids

    composed = compose(session, now=_aware(now or _clock()), demo_desk=demo_desk)
    if composed.empty:
        return None
    visible = visible_book_ids(session)
    if visible is not None and not set(composed.books) <= visible:
        return None
    return adding.choices(session, composed)


def what_if(
    session,
    *,
    changes: Sequence[Mapping[str, Any]] = (),
    limits: Mapping[str, Any] | None = None,
    now: datetime | None = None,
    demo_desk: bool | None = None,
) -> dict[str, Any]:
    """Read the whole book now and answer a what-if on it; with nothing asked, say what can be.

    Returns:
        ``what_if`` (``answer``'s result with ``as_of_utc`` and ``timing``; ``None`` when
        nothing was asked or there is nothing to answer), ``choices`` (what the book offers
        to ask about; under ``cargo``, what a cargo can be added with) and ``empty``
        (``no_book``: no line in the plan's gas days; ``not_in_scope``: the caller does not
        see every book in it).
    """

    from eurogas_nexus.application import whole_book_add_cargo as adding
    from eurogas_nexus.security.portfolio_scope import visible_book_ids

    moment = _aware(now or _clock())
    started = _time.perf_counter()
    composed = compose(session, now=moment, demo_desk=demo_desk)
    read_ms = (_time.perf_counter() - started) * 1000.0
    if composed.empty:
        return {"what_if": None, "choices": None, "empty": {"code": "no_book"}}
    visible = visible_book_ids(session)
    if visible is not None and not set(composed.books) <= visible:
        return {"what_if": None, "choices": None, "empty": {"code": "not_in_scope"}}
    offered = choices(composed) | {"cargo": adding.choices(session, composed)}
    limits = dict(limits or {})
    asked = (
        bool(changes)
        or any(limits.get(name) is not None for name in ("hubs", "books"))
        or bool(limits.get("fixed"))
    )
    if not asked:
        return {"what_if": None, "choices": offered, "empty": None}
    manifest = composed.reader.manifest(_REFERENCE) if composed.reader is not None else None
    # An added cargo is read as the book would take it: its terminal, its plan and its price.
    changes = adding.resolved(session, composed, changes, now=moment)
    found = answer(
        composed,
        changes=changes,
        limits=limits,
        simulated=bool(getattr(manifest, "simulated", False)),
    )
    solve_ms = (_time.perf_counter() - started) * 1000.0 - read_ms
    return {
        "what_if": found
        | {
            "as_of_utc": moment.isoformat(),
            "timing": {"read_ms": round(read_ms, 1), "solve_ms": round(solve_ms, 1)},
        },
        "choices": offered,
        "empty": None,
    }


__all__ = [
    "CHANGE_KINDS",
    "FIXED",
    "MAX_CHANGES",
    "WhatIfError",
    "answer",
    "changed",
    "choices",
    "limited",
    "what_if",
]
