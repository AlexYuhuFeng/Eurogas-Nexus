"""One run over the whole book: every supply, delivery, route and store, by gas day.

The single-purpose engines each answer one question (a route, a capacity product, a contract's
take, a cargo). This run puts the book's physical gas in one network per gas day, so a changed
constraint is answered for the whole book at once:

- **inflows**: gas the book receives at a node (a supply contract, a pipeline supply, a
  cargo's send-out, a purchase, a scheduled storage withdrawal). ``minimum_mwh`` is gas that
  arrives whatever is decided;
- **outflows**: gas the book delivers (an obligation, a sale, a scheduled storage
  injection). The firm part not delivered
  costs its penalty, or, when no penalty is recorded, is served before anything else and
  reported as a shortfall with no money put on it (unknown is not zero);
- **markets**: a hub the desk can buy and sell at, each side to a stated limit, with what
  trading a MWh there costs in fees;
- **cash-out**: what the system operator settles an imbalance at. Where its prices are given,
  gas that arrives and has no better use is left long and paid the long price, and firm gas
  with no recorded penalty that the book has no cheaper way to cover is still delivered and
  paid for at the short price. Neither is ever better than the hub's own quote, so the hub is
  traded first; no gas the book may leave is taken, and no gas it need not sell is sold, to
  be settled at cash-out; and each is reported as an imbalance with its price, never as a
  step. Gas left long is gas the book had to take, on a gas day it stands at that hub on its
  way from where it was forced on the book (directly, out of a cargo's tank, over a route);
  gas kept in storage on a gas day it could have been left long is the book's to keep and is
  not left long later;
- **unplaced**: gas the book has to take and has nowhere to put at a level, at any price, is
  left at its node with no value (unknown is not zero). Placing gas comes before any price,
  so what is left unplaced is the least the level cannot place, and no gas is taken to be
  left there;
- **links**: transport between two nodes, on capacity the book holds or on capacity it
  would have to book;
- **stores**: storage the book holds, carrying gas from one gas day to the next;
- **restrictions**: a changed constraint (an outage) as a cap on one inflow, outflow or link
  for its days. One constraint may have several parts (other days at another cap, other
  targets): the parts share its id. The run applies every restriction and states what each
  constraint costs;
- **bounds**: what the clock still lets a link's flow or a store's injection or withdrawal be
  on a gas day that is partly gone: no less than what has already flowed, no more than that
  and what the hours left can carry;
- **limits**: the most the desk may still buy net, and still sell net, at a hub over a run of
  gas days (the room its mandates leave in a delivery month). Every plan stays inside them;
- **floors**: the least a contract's takes add up to over a run of gas days (the share of its
  quantity the contract obliges the book to lift), so a take may dip on one gas day and be
  made up on another. Where a move is worth the same on several gas days the later ones
  move: the nearer take is the first that can no longer be taken back;
- **worth**: what money settled for a gas day is worth against money settled for the first,
  where a later gas day is paid later (the cost of money over the wait). Every price of that
  gas day counts at that worth, so gas bought for one payment date and sold for a later one
  has to earn the wait. What the waits come to is stated as the plan's ``financing``;
- **minimum gain**: what using a right the book could keep for later has to earn first, per
  MWh (``minimum_gain_per_mwh`` on a store and on a take with a schedule). A MWh put into a
  store, taken out of it, or both within the gas days counts it once, and so does a MWh a
  take leaves its schedule by, or one moved from one gas day to another under a floor. What
  it comes to over the flexibility a plan uses is that plan's ``minimum_gain``, taken off its
  value, so a plan uses such a right only where it earns more than the figure.

The result is never one answer (Decision 36): it is the complete plan at each level of new
commitment, ranked. ``held`` uses only what the book already holds; ``trade`` adds hub
trades; ``book`` adds new capacity; ``trade_and_book`` adds both. Every lighter level's plan
is open to a heavier one, so a heavier level is never ranked below a lighter level it
contains: it keeps the lighter plan where its own ranks lower. A level that changes nothing
against a lighter one is left out. Every new commitment is an action a person takes;
nothing here trades, books or nominates (AGENTS rule 8).

Money is in one currency, stated on the result; the caller converts before the run. Gas days
are solved one by one, or as one time-expanded network when a store, a limit or a floor
links them, as a linear programme in HiGHS (Decision 42); without HiGHS the bounded
circulation kernel solves the same network, to its size limit. The run is deterministic.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, timedelta
from time import monotonic as _monotonic
from typing import Any

from .circulation import MAX_ARCS, MAX_NODES, Arc, solve_circulation
from .circulation import VERSION as _KERNEL
from .whole_book_arcs import _ArcBuilder
from .whole_book_solution import (
    _ACTION_ORDER as _ACTION_ORDER,
)
from .whole_book_solution import (
    _STORE_BOUNDS as _STORE_BOUNDS,
)
from .whole_book_solution import (
    _actions as _actions,
)
from .whole_book_solution import (
    _cash_out_planned as _cash_out_planned,
)
from .whole_book_solution import (
    _cash_out_prices as _cash_out_prices,
)
from .whole_book_solution import (
    _constraints as _constraints,
)
from .whole_book_solution import (
    _forced as _forced,
)
from .whole_book_solution import (
    _hub as _hub,
)
from .whole_book_solution import (
    _imbalances as _imbalances,
)
from .whole_book_solution import (
    _inflow_arc as _inflow_arc,
)
from .whole_book_solution import (
    _link_arc as _link_arc,
)
from .whole_book_solution import (
    _must_serve_price as _must_serve_price,
)
from .whole_book_solution import (
    _ordered as _ordered,
)
from .whole_book_solution import (
    _outflow_arc as _outflow_arc,
)
from .whole_book_solution import (
    _past as _past,
)
from .whole_book_solution import (
    _runs as _runs,
)
from .whole_book_solution import (
    _shortfalls as _shortfalls,
)
from .whole_book_solution import (
    _span as _span,
)
from .whole_book_solution import (
    _state as _state,
)
from .whole_book_solution import (
    _storage_actions as _storage_actions,
)
from .whole_book_solution import (
    _unplaced as _unplaced,
)
from .whole_book_solution import (
    _validate as _validate,
)
from .whole_book_solution import (
    result_dict as result_dict,
)
from .whole_book_types import (
    _ABOVE as _ABOVE,
)
from .whole_book_types import (
    _CASH_OUT_STEP as _CASH_OUT_STEP,
)
from .whole_book_types import (
    _COMMITMENT_BIAS as _COMMITMENT_BIAS,
)
from .whole_book_types import (
    _LOST as _LOST,
)
from .whole_book_types import (
    _NEARER_FIRST as _NEARER_FIRST,
)
from .whole_book_types import (
    _QUANTITY as _QUANTITY,
)
from .whole_book_types import (
    _SAME_VALUE as _SAME_VALUE,
)
from .whole_book_types import (
    _SCHEDULE_BIAS as _SCHEDULE_BIAS,
)
from .whole_book_types import (
    BOUND_TARGETS as BOUND_TARGETS,
)
from .whole_book_types import (
    CAPACITY as CAPACITY,
)
from .whole_book_types import (
    HOLD_TARGETS as HOLD_TARGETS,
)
from .whole_book_types import (
    INFLOW_KINDS as INFLOW_KINDS,
)
from .whole_book_types import (
    LEVELS as LEVELS,
)
from .whole_book_types import (
    LP_SOLVER as LP_SOLVER,
)
from .whole_book_types import (
    MARKET as MARKET,
)
from .whole_book_types import (
    MAX_COSTED_RESTRICTIONS as MAX_COSTED_RESTRICTIONS,
)
from .whole_book_types import (
    MAX_LP_ARCS as MAX_LP_ARCS,
)
from .whole_book_types import (
    MODEL as MODEL,
)
from .whole_book_types import (
    OUTFLOW_KINDS as OUTFLOW_KINDS,
)
from .whole_book_types import (
    RESTRICTION_TARGETS as RESTRICTION_TARGETS,
)
from .whole_book_types import (
    Action as Action,
)
from .whole_book_types import (
    Book as Book,
)
from .whole_book_types import (
    Bound as Bound,
)
from .whole_book_types import (
    CashOut as CashOut,
)
from .whole_book_types import (
    DayPlan as DayPlan,
)
from .whole_book_types import (
    Hold as Hold,
)
from .whole_book_types import (
    HoldCost as HoldCost,
)
from .whole_book_types import (
    Imbalance as Imbalance,
)
from .whole_book_types import (
    Inflow as Inflow,
)
from .whole_book_types import (
    Level as Level,
)
from .whole_book_types import (
    Link as Link,
)
from .whole_book_types import (
    Market as Market,
)
from .whole_book_types import (
    MarketTranche as MarketTranche,
)
from .whole_book_types import (
    Money as Money,
)
from .whole_book_types import (
    Outflow as Outflow,
)
from .whole_book_types import (
    Plan as Plan,
)
from .whole_book_types import (
    Restriction as Restriction,
)
from .whole_book_types import (
    RestrictionCost as RestrictionCost,
)
from .whole_book_types import (
    Result as Result,
)
from .whole_book_types import (
    Shortfall as Shortfall,
)
from .whole_book_types import (
    Store as Store,
)
from .whole_book_types import (
    TakeFloor as TakeFloor,
)
from .whole_book_types import (
    TradeLimit as TradeLimit,
)
from .whole_book_types import (
    Unplaced as Unplaced,
)
from .whole_book_types import (
    Worth as Worth,
)
from .whole_book_types import (
    _money as _money,
)
from .whole_book_types import (
    _quantity as _quantity,
)
from .whole_book_types import (
    _take_gain as _take_gain,
)
from .whole_book_types import (
    floor_owed as floor_owed,
)

TIME_LIMIT_SECONDS = 10.0


#: The instant (``time.monotonic``) by which every solve of the caller's run must end, when the
#: caller set one (:func:`deadline`): each linear programme then runs for at most what is left
#: of it, never more than :data:`TIME_LIMIT_SECONDS`.
_DEADLINE: ContextVar[float | None] = ContextVar("whole_book_deadline", default=None)


def optimise(book: Book) -> Result:
    """Plan the whole book at every level of new commitment and rank the plans.

    Args:
        book: The inflows, outflows, markets, links, stores and restrictions of the horizon.

    Returns:
        The plans, best first (least firm gas short with no recorded penalty, then the
        highest value, then the fewest new commitments), and each restriction's cost.

    Raises:
        ValueError: An input is invalid, the network is larger than the solver takes, or a
            store's own bounds cannot be met.
        NotSolved: The solver ran out of time or stopped without a plan.
    """

    _validate(book)
    run = _Run(book)
    candidates: list[tuple[str, frozenset[str], _Outcome]] = []
    for key, levers in LEVELS:
        if MARKET in levers and not run.has_markets:
            continue
        if CAPACITY in levers and not run.has_bookable:
            continue
        own = run.outcome(levers, skip=None)
        # A level contains every lighter one: its plan is open to it. Where the level's own
        # plan ranks below a lighter level's (the short cash-out price is planned above the
        # dearest bid that gas day, so a heavier level may cover firm gas dearer than the
        # cash-out a lighter one settles), the level keeps the lighter plan, and is then
        # left out as changing nothing.
        for _key, lighter, other in candidates:
            if lighter < levers and _better(other, own):
                own = other
        candidates.append((key, levers, own))
    kept: list[tuple[str, frozenset[str], _Outcome]] = []
    for key, levers, outcome in candidates:
        # A level that changes nothing against a lighter one adds a commitment for nothing.
        if any(lighter < levers and _same(outcome, other) for _key, lighter, other in kept):
            continue
        kept.append((key, levers, outcome))
    ordered = sorted(
        kept,
        key=lambda item: (
            round(item[2].unpenalised_short_mwh, 6),
            -item[2].money.value,
            len(item[1]),
            item[0],
        ),
    )
    best_value = ordered[0][2].money.value
    plans = tuple(
        Plan(
            key=key,
            needs=tuple(sorted(levers)),
            rank=index + 1,
            value=outcome.money.value,
            value_vs_best=_money(outcome.money.value - best_value),
            money=outcome.money,
            actions=outcome.actions,
            shortfalls=outcome.shortfalls,
            unplaced=outcome.unplaced,
            days=outcome.days,
            short_mwh=_quantity(outcome.short_mwh),
            unpenalised_short_mwh=_quantity(outcome.unpenalised_short_mwh),
            unplaced_mwh=_quantity(outcome.unplaced_mwh),
            imbalances=outcome.imbalances,
            imbalance_long_mwh=_quantity(outcome.imbalance_long_mwh),
            imbalance_short_mwh=_quantity(outcome.imbalance_short_mwh),
        )
        for index, (key, levers, outcome) in enumerate(ordered)
    )
    best_levers = ordered[0][1]
    best = ordered[0][2]
    costs = []
    for index, restriction in enumerate(_constraints(book.restrictions)):
        if index >= MAX_COSTED_RESTRICTIONS:
            costs.append(
                RestrictionCost(
                    restriction.restriction_id, restriction.label, restriction.kind, False
                )
            )
            continue
        if not run._restriction_can_bind(restriction, best, best_levers):
            costs.append(
                RestrictionCost(
                    restriction.restriction_id,
                    restriction.label,
                    restriction.kind,
                    True,
                    cost=0.0,
                    short_mwh=0.0,
                )
            )
            continue
        without = run.outcome(best_levers, skip=restriction.restriction_id)
        costs.append(
            RestrictionCost(
                restriction.restriction_id,
                restriction.label,
                restriction.kind,
                True,
                cost=_money(without.money.value - best.money.value),
                short_mwh=_quantity(best.short_mwh - without.short_mwh),
            )
        )
    return Result(
        model=MODEL,
        currency=book.currency,
        days=book.days,
        plans=plans,
        restrictions=tuple(costs),
        not_priced=run.not_priced,
        warnings=run.warnings,
        solver=run.solver,
        solves=run.solves,
    )


def hold_costs(book: Book, key: str, holds: Sequence[Sequence[Hold]]) -> tuple[HoldCost, ...]:
    """What each set of held quantities costs the plan of level ``key``.

    The level is planned as ``optimise`` plans it, then once more per set with the set's
    quantities held and everything else free.

    Args:
        book: The book ``optimise`` planned.
        key: The plan's level (a ``Plan.key``).
        holds: The sets, each costed on its own.

    Returns:
        One ``HoldCost`` per set, in order; under a :func:`deadline` that runs out, one per
        set costed in time (the rest are not computed).

    Raises:
        ValueError: An input is invalid, ``key`` names no level or a hold names no target.
        NotSolved: The level itself could not be solved.
    """

    _validate(book)
    levers = dict(LEVELS).get(key)
    if levers is None:
        raise ValueError(f"no plan level {key!r}")
    for group in holds:
        for hold in group:
            if hold.target not in HOLD_TARGETS:
                raise ValueError(f"a hold's target must be one of {sorted(HOLD_TARGETS)}")
            if not math.isfinite(hold.mwh) or hold.mwh < 0:
                raise ValueError("a held quantity must be a finite number, zero or more")
    run = _Run(book)
    base = run.outcome(levers, skip=None)
    costs = []
    for group in holds:
        try:
            held = run.outcome(levers, skip=None, holds=tuple(group))
        except ValueError:
            costs.append(HoldCost(False))
            continue
        except BudgetSpent:
            # The caller's time is spent: the sets not costed yet are left out of the answer
            # (fewer costs than sets), never given as costing nothing.
            break
        except NotSolved:
            costs.append(HoldCost(True))
            continue
        costs.append(
            HoldCost(
                True,
                cost=max(_money(base.money.value - held.money.value), 0.0),
                short_mwh=_quantity(max(held.short_mwh - base.short_mwh, 0.0)),
                unpenalised_short_mwh=_quantity(
                    max(held.unpenalised_short_mwh - base.unpenalised_short_mwh, 0.0)
                ),
            )
        )
    return tuple(costs)


def nodal_shadow_prices(
    book: Book, *, key: str | None = None
) -> dict[tuple[date, str], float]:
    """Gauge-invariant marginal value (per MWh, in ``book.currency``) at each ``(day, node)``.

    Extracted directly from HiGHS LP mass-balance duals relative to the circulation ``source``
    node, undone for financing discount factors (``Worth``) so prices are in nominal gas-day
    currency/MWh. Requires the HiGHS solver.
    """

    _validate(book)
    if key is None:
        result = optimise(book)
        key = result.best.key
    levers = dict(LEVELS).get(key)
    if levers is None:
        raise ValueError(f"no plan level {key!r}")
    run = _Run(book)
    shadows: dict[tuple[date, str], float] = {}
    for days in run.groups:
        arcs = run._arcs(days, levers, None)
        labels = run._labels(arcs, days)
        ratchets = run._ratchets(days, levers)
        highspy = _highs()
        if highspy is None:
            raise ValueError("nodal shadow prices need the HiGHS solver")
        sorted_arcs = sorted(arcs, key=lambda arc: arc.arc_id)
        if not sorted_arcs:
            continue
        lost = {
            arc.arc_id: run.losses[arc.arc_id]
            for arc in sorted_arcs
            if arc.arc_id in run.losses
        }
        warm = _WarmLp(sorted_arcs, lost, labels, highspy, ratchets=ratchets)
        warm.solve(sorted_arcs, labels, update_bounds=False)
        duals = warm.last_row_dual
        source_row = warm.rows.get(("source", None))
        source_dual = duals[source_row] if source_row is not None else 0.0
        for (node_name, kind), row_idx in warm.rows.items():
            if not node_name.startswith("hub:"):
                continue
            # With cash-out labels, "chosen" gas is the marginal tradable gas at the hub.
            if labels is not None and kind != _CHOSEN:
                continue
            if labels is None and kind is not None:
                continue
            _tag, day_text, hub = node_name.split(":", 2)
            day = date.fromisoformat(day_text)
            factor = run.worth.get(day, 1.0) or 1.0
            shadows[(day, hub)] = round((duals[row_idx] - source_dual) / factor, 6)
    return shadows


@dataclass(frozen=True, slots=True)
class _Outcome:
    money: Money
    actions: tuple[Action, ...]
    shortfalls: tuple[Shortfall, ...]
    unplaced: tuple[Unplaced, ...]
    days: tuple[DayPlan, ...]
    short_mwh: float
    unpenalised_short_mwh: float
    unplaced_mwh: float
    imbalances: tuple[Imbalance, ...] = ()
    imbalance_long_mwh: float = 0.0
    imbalance_short_mwh: float = 0.0


def _better(a: _Outcome, b: _Outcome) -> bool:
    """Whether plan ``a`` ranks above plan ``b``: less firm gas short with no recorded
    penalty, or as much and a value higher by more than ``_SAME_VALUE``."""

    if abs(a.unpenalised_short_mwh - b.unpenalised_short_mwh) >= _QUANTITY:
        return a.unpenalised_short_mwh < b.unpenalised_short_mwh
    return a.money.value > b.money.value + _SAME_VALUE


def _same(a: _Outcome, b: _Outcome) -> bool:
    return (
        abs(a.money.value - b.money.value) < _SAME_VALUE
        and abs(a.unpenalised_short_mwh - b.unpenalised_short_mwh) < _QUANTITY
    )


class _Run(_ArcBuilder):
    """The book as arcs, solved per group of gas days and per level, each solve kept once."""

    def __init__(self, book: Book) -> None:
        self.book = book
        self.has_markets = any(
            m.total_buy_mwh > 0 or m.total_sell_mwh > 0 for m in book.markets
        )
        self.has_bookable = any(
            link.level == "capacity" and link.capacity_mwh > 0 for link in book.links
        ) or any(store.level == "capacity" and store.maximum_mwh > 0 for store in book.stores)
        # A store carries gas between gas days, and a limit on hub trades or a floor under a
        # contract's takes counts them over several, so every day is one network; without any
        # each gas day stands alone and is solved alone.
        self.groups: tuple[tuple[date, ...], ...] = (
            (book.days,)
            if book.stores or book.limits or book.floors
            else tuple((day,) for day in book.days)
        )
        # Per inflow and gas day, the floor its take counts toward (its place in the book).
        self.floor_at: dict[tuple[str, date], int] = {
            (item.inflow_id, day): index
            for index, item in enumerate(book.floors)
            for day in book.days
            if item.first_day <= day <= item.last_day
        }
        # Per gas day and node, the limit its hub trades count against (its place in the book).
        self.limit_at: dict[tuple[date, str], int] = {
            (day, item.node): index
            for index, item in enumerate(book.limits)
            for day in book.days
            if item.first_day <= day <= item.last_day
        }
        # Per floor whose takes carry a minimum gain, that figure: a MWh one gas day gives up
        # and another takes counts it once. Not where a take under the floor has no schedule
        # and is still a choice: there each scheduled take counts its own moves in full.
        self.floor_gain: dict[int, float] = {}
        for index, floor in enumerate(book.floors):
            under = [
                item
                for item in book.inflows
                if item.inflow_id == floor.inflow_id
                and floor.first_day <= item.day <= floor.last_day
            ]
            gain = max((_take_gain(item) for item in under), default=0.0)
            loose = any(
                item.priced
                and item.scheduled_mwh is None
                and item.maximum_mwh > item.minimum_mwh + _QUANTITY
                for item in under
            )
            if gain > 0 and not loose:
                self.floor_gain[index] = gain
        self.must_serve = _must_serve_price(book)
        # What leaving a MWh unplaced is weighed at: above anything placing it can cost, so
        # gas is left unplaced only where the level has nowhere to put it, and below serving
        # a firm delivery with no recorded penalty, which still comes first.
        self.unplaced_price = self.must_serve / 2.0
        # Per gas day, what its money is worth against the first gas day's.
        self.worth: dict[date, float] = {item.day: item.factor for item in book.worth}
        # Per gas day and node, what a long and a short imbalance settle at, and what the
        # run plans them at.
        self.cash_out = _cash_out_prices(book)
        self.cash_planned = _cash_out_planned(book, self.cash_out)
        # The share of an injection or of gas leaving the stock that is lost on the way.
        self.losses: dict[str, float] = {}
        for store in book.stores:
            for day in book.days:
                for arc_id in (
                    f"inject:{day}:{store.store_id}",
                    f"withdraw:{day}:{store.store_id}",
                ):
                    kept = (
                        store.injection_efficiency
                        if arc_id.startswith("inject")
                        else store.withdrawal_efficiency
                    )
                    if kept < 1.0:
                        self.losses[arc_id] = self.losses[arc_id + _ABOVE] = 1.0 - kept
        # Per target and gas day, the floor and the ceiling the clock leaves it.
        self.bounds: dict[tuple[str, str, date], tuple[float, float]] = {
            (item.target, item.target_id, item.day): (
                item.minimum_mwh,
                math.inf if item.maximum_mwh is None else item.maximum_mwh,
            )
            for item in book.bounds
        }
        self.solver = ""
        self.solves = 0
        self._solved: dict[
            tuple[int, frozenset[str], str | None, frozenset[Hold]], dict[str, float]
        ] = {}
        self._warm_lps: dict[tuple[int, tuple], _WarmLp] = {}
        self.not_priced = tuple(
            sorted(
                {
                    f"inflow {item.label or item.inflow_id}"
                    for item in book.inflows
                    if not item.priced
                }
                | {
                    f"outflow {item.label or item.outflow_id}"
                    for item in book.outflows
                    if not item.priced
                }
                | {
                    f"closing stock {item.label or item.store_id}"
                    for item in book.stores
                    if item.closing_value_per_mwh is None
                }
            )
        )
        warnings = []
        if any(
            item.firm_mwh > 0
            and item.shortfall_cost_per_mwh is None
            and self.cash_out.get((item.day, item.node), (None, None))[1] is None
            for item in book.outflows
        ):
            warnings.append("PENALTY_NOT_RECORDED")
        if len(_constraints(book.restrictions)) > MAX_COSTED_RESTRICTIONS:
            warnings.append("RESTRICTIONS_NOT_ALL_COSTED")
        self.warnings = tuple(warnings)

    # ------------------------------------------------------------------------------ limits

    def _cap(self, target: str, target_id: str, day: date, skip: str | None) -> float:
        cap = math.inf
        for item in self.book.restrictions:
            if (
                item.restriction_id != skip
                and item.target == target
                and item.target_id == target_id
                and item.first_day <= day <= item.last_day
            ):
                cap = min(cap, item.maximum_mwh)
        return cap

    def _take(self, item: Inflow, skip: str | None) -> tuple[float, float, float]:
        """An inflow's least take that gas day, the take it is held at (its schedule inside
        what the gas day can still carry; its least where it has none) and its most."""

        upper = min(item.maximum_mwh, self._cap("inflow", item.inflow_id, item.day, skip))
        lower = min(item.minimum_mwh if item.priced else item.maximum_mwh, upper)
        if item.priced and item.scheduled_mwh is not None:
            return lower, min(max(item.scheduled_mwh, lower), upper), upper
        return lower, lower, upper

    def _flowed(self, store: Store, target: str, day: date) -> float:
        """What has already gone into (``injection``) or come out of (``withdrawal``) a store
        that gas day, at the hub: no choice any more."""

        floor, most = self.bounds.get((target, store.store_id, day), (0.0, math.inf))
        limit = store.injection_limit_mwh if target == "injection" else store.withdrawal_limit_mwh
        return max(min(floor, most, limit), 0.0)

    def _stock_kept(self, store: Store, days: Sequence[date]) -> float:
        """The stock a store ends the gas days with where no choice moves it: what it opened
        with and what has already flowed, inside what it may end with."""

        stock = store.opening_mwh + sum(
            self._flowed(store, "injection", day) * store.injection_efficiency
            - self._flowed(store, "withdrawal", day) / store.withdrawal_efficiency
            for day in days
        )
        return min(max(stock, store.closing_minimum_mwh), store.maximum_mwh)

    def _touches(self, restriction_id: str | None, days: tuple[date, ...]) -> bool:
        if restriction_id is None:
            return False
        return any(
            item.restriction_id == restriction_id
            and item.first_day <= days[-1]
            and item.last_day >= days[0]
            for item in self.book.restrictions
        )

    def _restriction_can_bind(
        self, restriction: Restriction, outcome: _Outcome, levers: frozenset[str]
    ) -> bool:
        """Conservative LP slack check: False only if relaxing ``restriction`` cannot change it."""

        tol = 1e-4
        rid = restriction.restriction_id
        if restriction.target == "link":
            flows = {
                (dp.day, link_id): qty
                for dp in outcome.days
                for link_id, qty in dp.flows
            }
            for item in self.book.links:
                if item.link_id != restriction.target_id:
                    continue
                if not (restriction.first_day <= item.day <= restriction.last_day):
                    continue
                if item.level == "capacity" and CAPACITY not in levers:
                    continue
                cap_with = min(item.capacity_mwh, self._cap("link", item.link_id, item.day, None))
                cap_without = min(item.capacity_mwh, self._cap("link", item.link_id, item.day, rid))
                if cap_with >= cap_without - _QUANTITY:
                    continue
                floor = self.bounds.get(("link", item.link_id, item.day), (0.0, math.inf))[0]
                if floor >= cap_with - tol:
                    return True
                if flows.get((item.day, item.link_id), 0.0) >= cap_with - tol:
                    return True
            return False

        if restriction.target == "outflow":
            deliveries = {
                (dp.day, outflow_id): qty
                for dp in outcome.days
                for outflow_id, qty in dp.deliveries
            }
            for item in self.book.outflows:
                if item.outflow_id != restriction.target_id:
                    continue
                if not (restriction.first_day <= item.day <= restriction.last_day):
                    continue
                cap_with = min(
                    item.maximum_mwh, self._cap("outflow", item.outflow_id, item.day, None)
                )
                cap_without = min(
                    item.maximum_mwh, self._cap("outflow", item.outflow_id, item.day, rid)
                )
                if cap_with >= cap_without - _QUANTITY:
                    continue
                if item.firm_mwh > cap_with + _QUANTITY:
                    return True
                if deliveries.get((item.day, item.outflow_id), 0.0) >= cap_with - tol:
                    return True
            return False

        if restriction.target == "inflow":
            takes = {
                (dp.day, inflow_id): qty
                for dp in outcome.days
                for inflow_id, qty in dp.takes
            }
            for item in self.book.inflows:
                if item.inflow_id != restriction.target_id:
                    continue
                if not (restriction.first_day <= item.day <= restriction.last_day):
                    continue
                cap_with = min(
                    item.maximum_mwh, self._cap("inflow", item.inflow_id, item.day, None)
                )
                cap_without = min(
                    item.maximum_mwh, self._cap("inflow", item.inflow_id, item.day, rid)
                )
                if cap_with >= cap_without - _QUANTITY:
                    continue
                under = self.floor_at.get((item.inflow_id, item.day))
                if under is not None and self.book.floors[under].outage_relieves:
                    return True
                if not item.priced:
                    return True
                if item.minimum_mwh >= cap_with - tol:
                    return True
                if item.scheduled_mwh is not None and item.scheduled_mwh >= cap_with - tol:
                    return True
                if takes.get((item.day, item.inflow_id), 0.0) >= cap_with - tol:
                    return True
            return False

        return True

    # ------------------------------------------------------------------------------- solve

    def _ratchets(
        self, days: tuple[date, ...], levers: frozenset[str]
    ) -> tuple[tuple[str, str, date, float, float, float], ...]:
        """Piecewise-linear ratchet inequalities ``move * scale - slope * held <= intercept``."""

        rows: list[tuple[str, str, date, float, float, float]] = []
        for store in self.book.stores:
            if store.level == "capacity" and CAPACITY not in levers:
                continue
            segs = store.ratchet_segments
            if len(segs) < 2:
                continue
            for seg_idx in range(len(segs) - 1):
                a, b = segs[seg_idx], segs[seg_idx + 1]
                span = b.inventory_mwh - a.inventory_mwh
                slope_u = (b.max_injection_mwh - a.max_injection_mwh) / span
                intercept_u = a.max_injection_mwh - slope_u * a.inventory_mwh
                slope_w = (b.max_withdrawal_mwh - a.max_withdrawal_mwh) / span
                intercept_w = a.max_withdrawal_mwh - slope_w * a.inventory_mwh
                for day in days:
                    if store.injection_limit_mwh > 0:
                        rows.append(("inject", store.store_id, day, slope_u, intercept_u, 1.0))
                    if store.withdrawal_limit_mwh > 0:
                        rows.append(
                            (
                                "withdraw",
                                store.store_id,
                                day,
                                slope_w,
                                intercept_w,
                                store.withdrawal_efficiency,
                            )
                        )
        return tuple(rows)

    def _flows(
        self,
        index: int,
        levers: frozenset[str],
        skip: str | None,
        holds: tuple[Hold, ...] = (),
    ) -> dict[str, float]:
        days = self.groups[index]
        # A restriction or a hold outside these gas days cannot change them: reuse the solve.
        within = frozenset(hold for hold in holds if days[0] <= hold.day <= days[-1])
        key = (index, levers, skip if self._touches(skip, days) else None, within)
        if key not in self._solved:
            arcs = self._arcs(days, levers, key[2], within)
            flows, self.solver = _solve(
                arcs,
                self.losses,
                self._labels(arcs, days),
                ratchets=self._ratchets(days, levers),
                warm_cache=self._warm_lps,
                warm_group=index,
            )
            self.solves += 1
            self._solved[key] = flows
        return self._solved[key]

    def _labels(self, arcs: list[Arc], days: tuple[date, ...]) -> _Labels | None:
        """Which gas each arc may carry, where gas may be left long at cash-out.

        Gas is told apart by why the book has it: ``forced`` gas arrives whatever is decided
        (an inflow's least take, what a floor's takes must add up to, a store's opening
        stock) and has not yet stood at a hub on a gas day with a long price; ``cashable`` is
        forced gas standing at such a hub that gas day, or moved on from it over a route the
        same gas day; ``chosen`` is everything else (gas bought, taken above the least, or
        kept). Every arc carries the three together inside its own bounds; only cashable gas
        may be left long. Forced gas keeps its kind through a store at a node with no long
        price that gas day (a cargo's tank at its terminal, where gas waits for send-out),
        and is left long where it is sent out; gas kept in a store on a gas day its node
        could have left it long, or carried there after standing where it could, is chosen:
        the book does not keep gas to leave it long on a better gas day. ``None`` where no
        long price is given: the labels then change nothing and the network is solved as one.
        """

        if not any(arc.arc_id.startswith("cashlong:") for arc in arcs):
            return None
        priced = {
            _hub(day, node)
            for (day, node), (long_price, _short) in self.cash_out.items()
            if long_price is not None
        }
        # Per store's gas-day node, whether its node has a long price that gas day.
        kept_where_priced = {
            f"before:{store.store_id}:{index}": _hub(day, store.node) in priced
            for store in self.book.stores
            for index, day in enumerate(days)
        }
        return _Labels(priced, kept_where_priced, _forced(arcs))

    def _held(self, arcs: list[Arc], holds: Iterable[Hold]) -> list[Arc]:
        """``arcs`` with each held quantity fixed (inside what its arc can carry)."""

        efficiency = {store.store_id: store.withdrawal_efficiency for store in self.book.stores}
        wanted: dict[str, float] = {}
        # Quantities that may run over two arcs: up to a schedule or a floor, then above it.
        split: dict[str, float] = {}
        # What has already flowed: a hold never sets a quantity below its floor.
        least: dict[str, float] = {}
        for hold in holds:
            floor = self.bounds.get((hold.target, hold.target_id, hold.day), (0.0, 0.0))[0]
            if hold.target in ("buy", "sell"):
                wanted[f"{hold.target}:{hold.day}:{hold.target_id}"] = hold.mwh
            elif hold.target == "link":
                split[f"link:{hold.day}:{hold.target_id}"] = hold.mwh
                least[f"link:{hold.day}:{hold.target_id}"] = floor
            elif hold.target == "injection":
                split[f"inject:{hold.day}:{hold.target_id}"] = hold.mwh
                least[f"inject:{hold.day}:{hold.target_id}"] = floor
            elif hold.target == "withdrawal":
                # The arc carries what leaves the stock.
                kept = efficiency.get(hold.target_id, 1.0)
                split[f"withdraw:{hold.day}:{hold.target_id}"] = hold.mwh / kept
                least[f"withdraw:{hold.day}:{hold.target_id}"] = floor / kept
            elif hold.target == "stock":
                wanted[f"stock:{hold.day}:{hold.target_id}"] = hold.mwh
            elif hold.target == "inflow":
                split[f"in:{hold.day}:{hold.target_id}"] = hold.mwh
        by_id = {arc.arc_id: arc for arc in arcs}
        # Multi-tranche market holds: distribute held quantity across best-priced tranches.
        for hold in holds:
            if hold.target not in ("buy", "sell"):
                continue
            prefix = f"{hold.target}:{hold.day}:{hold.target_id}#t"
            tranches = sorted(
                (arc for arc in arcs if arc.arc_id.startswith(prefix)),
                key=lambda a: int(a.arc_id.rsplit("#t", 1)[1]),
            )
            if not tranches:
                continue
            wanted.pop(f"{hold.target}:{hold.day}:{hold.target_id}", None)
            rem = hold.mwh
            for tr_arc in tranches:
                take = min(max(rem, 0.0), tr_arc.upper)
                wanted[tr_arc.arc_id] = take
                rem -= take
        for arc_id, mwh in split.items():
            base, above = by_id.get(arc_id), by_id.get(arc_id + _ABOVE)
            if base is None:
                continue
            most = base.upper + (above.upper if above is not None else 0.0)
            take = min(max(mwh, base.lower, least.get(arc_id, 0.0)), most)
            wanted[arc_id] = min(take, base.upper)
            if above is not None:
                wanted[arc_id + _ABOVE] = take - min(take, base.upper)
        fixed = []
        for arc in arcs:
            if arc.arc_id in wanted:
                value = min(max(wanted[arc.arc_id], arc.lower), arc.upper)
                arc = Arc(arc.arc_id, arc.source, arc.target, value, value, arc.cost)
            fixed.append(arc)
        return fixed

    def _bounded(
        self, arc: Arc, target: str, target_id: str, day: date, scale: float = 1.0
    ) -> list[Arc]:
        """``arc`` inside the bound the clock leaves its target that gas day.

        The floor is the arc itself, worth more than anything else the gas could do (a firm
        delivery included: the gas has moved), so it is carried first; what may flow above
        it is a second arc at the arc's own cost.
        ``scale`` turns the bound's MWh at the hub into the arc's (a withdrawal's arc carries
        what leaves the stock).
        """

        found = self.bounds.get((target, target_id, day))
        if found is None:
            return [arc]
        upper = min(arc.upper, found[1] * scale)
        if upper <= _QUANTITY:
            return []
        floor = min(found[0] * scale, upper)
        if floor <= _QUANTITY:
            return [Arc(arc.arc_id, arc.source, arc.target, arc.lower, upper, arc.cost)]
        reward = 2.0 * self.must_serve
        arcs = [Arc(arc.arc_id, arc.source, arc.target, 0.0, floor, arc.cost - reward)]
        if upper - floor > _QUANTITY:
            arcs.append(
                Arc(arc.arc_id + _ABOVE, arc.source, arc.target, 0.0, upper - floor, arc.cost)
            )
        return arcs

    # ----------------------------------------------------------------------------- outcome

    def outcome(
        self, levers: frozenset[str], *, skip: str | None, holds: tuple[Hold, ...] = ()
    ) -> _Outcome:
        book = self.book
        flows: dict[str, float] = {}
        for index in range(len(self.groups)):
            flows.update(self._flows(index, levers, skip, holds))

        def flow(arc_id: str) -> float:
            value = flows.get(arc_id, 0.0)
            return value if value > _QUANTITY else 0.0

        # The share of a gas day's money the wait for its payment takes, and what the waits
        # come to over the plan: money received later counts for, money paid later against.
        late = {day: 1.0 - factor for day, factor in self.worth.items()}
        financing = 0.0
        # What the minimum gain comes to on the flexibility used, and per floor what its gas
        # days take together above (below) what they are held at.
        gain_used = 0.0
        off_floor: dict[int, float] = {}
        plans = {day: _DayLists() for day in book.days}
        delivered = supply = transport = capacity = 0.0
        bought = sold = fees = storage = closing = penalties = 0.0
        short_total = short_unpenalised = 0.0
        short_rows: list[tuple[str, str, date, float, float | None]] = []
        action_rows: list[tuple[str, str, str, date, float, float]] = []
        for item in sorted(book.inflows, key=lambda x: (x.day, x.inflow_id)):
            taken = flow(_inflow_arc(item)) + flow(_inflow_arc(item) + _ABOVE)
            if taken:
                plans[item.day].takes.append((item.inflow_id, _quantity(taken)))
                if item.priced:
                    supply += taken * item.cost_per_mwh
                    financing -= taken * item.cost_per_mwh * late.get(item.day, 0.0)
            under = self.floor_at.get((item.inflow_id, item.day))
            shared = under in self.floor_gain
            if shared or _take_gain(item):
                off = taken - self._take(item, skip)[1]
                if shared:
                    off_floor[under] = off_floor.get(under, 0.0) + off
                if abs(off) > _QUANTITY:
                    gain_used += abs(off) * _take_gain(item) / (2.0 if shared else 1.0)
        for under, off in sorted(off_floor.items()):
            if abs(off) > _QUANTITY:
                gain_used += abs(off) * self.floor_gain[under] / 2.0
        for item in sorted(book.outflows, key=lambda x: (x.day, x.outflow_id)):
            cap = self._cap("outflow", item.outflow_id, item.day, skip)
            firm = min(item.firm_mwh, item.maximum_mwh, cap)
            served_firm = flow(_outflow_arc(item, "firm"))
            served = served_firm + flow(_outflow_arc(item, "flex"))
            if served:
                plans[item.day].deliveries.append((item.outflow_id, _quantity(served)))
                if item.priced:
                    delivered += served * item.value_per_mwh
                    financing += served * item.value_per_mwh * late.get(item.day, 0.0)
            # A restriction on the outflow itself lowers what is owed that day: what is
            # short is measured against what can be taken, not the contract's full quantity.
            short = firm - served_firm
            if short > _QUANTITY:
                short_total += short
                if item.shortfall_cost_per_mwh is None:
                    short_unpenalised += short
                else:
                    penalties += short * item.shortfall_cost_per_mwh
                    financing -= short * item.shortfall_cost_per_mwh * late.get(item.day, 0.0)
                short_rows.append(
                    (
                        item.outflow_id,
                        item.label or item.outflow_id,
                        item.day,
                        short,
                        item.shortfall_cost_per_mwh,
                    )
                )
        for item in sorted(book.markets, key=lambda x: (x.day, x.node)):
            if item.ask_tranches:
                buy = 0.0
                buy_money = 0.0
                for t_idx, tr in enumerate(item.ask_tranches):
                    q = flow(f"buy:{item.day}:{item.node}#t{t_idx}")
                    if q:
                        buy += q
                        buy_money += q * tr.price
                buy_price = buy_money / buy if buy > 0.0 else item.ask
            else:
                buy = flow(f"buy:{item.day}:{item.node}")
                buy_money = buy * item.ask
                buy_price = item.ask
            if item.bid_tranches:
                sell = 0.0
                sell_money = 0.0
                for t_idx, tr in enumerate(item.bid_tranches):
                    q = flow(f"sell:{item.day}:{item.node}#t{t_idx}")
                    if q:
                        sell += q
                        sell_money += q * tr.price
                sell_price = sell_money / sell if sell > 0.0 else item.bid
            else:
                sell = flow(f"sell:{item.day}:{item.node}")
                sell_money = sell * item.bid
                sell_price = item.bid
            label = item.label or item.node
            financing += (
                (sell_money - sell * item.fee_per_mwh) - (buy_money + buy * item.fee_per_mwh)
            ) * late.get(item.day, 0.0)
            if buy:
                plans[item.day].buys.append((item.node, _quantity(buy)))
                bought += buy_money
                fees += buy * item.fee_per_mwh
                action_rows.append(("buy", item.node, label, item.day, buy, buy_price))
            if sell:
                plans[item.day].sells.append((item.node, _quantity(sell)))
                sold += sell_money
                fees += sell * item.fee_per_mwh
                action_rows.append(("sell", item.node, label, item.day, sell, sell_price))
        for item in sorted(book.links, key=lambda x: (x.day, x.link_id)):
            moved = flow(_link_arc(item)) + flow(_link_arc(item) + _ABOVE)
            if not moved:
                continue
            plans[item.day].flows.append((item.link_id, _quantity(moved)))
            financing -= moved * item.cost_per_mwh * late.get(item.day, 0.0)
            if item.level == "capacity":
                capacity += moved * item.cost_per_mwh
                action_rows.append(
                    (
                        "book_capacity",
                        item.link_id,
                        item.label or item.link_id,
                        item.day,
                        moved,
                        item.cost_per_mwh,
                    )
                )
            else:
                transport += moved * item.cost_per_mwh
        held_rows: list[tuple[str, str, date, float, float]] = []
        for store in sorted(book.stores, key=lambda x: x.store_id):
            if store.level == "capacity" and CAPACITY not in levers:
                continue
            through = 0.0
            for day in book.days:
                injected = flow(f"inject:{day}:{store.store_id}") + flow(
                    f"inject:{day}:{store.store_id}{_ABOVE}"
                )
                withdrawn = (
                    flow(f"withdraw:{day}:{store.store_id}")
                    + flow(f"withdraw:{day}:{store.store_id}{_ABOVE}")
                ) * store.withdrawal_efficiency
                if injected:
                    plans[day].injections.append((store.store_id, _quantity(injected)))
                if withdrawn:
                    plans[day].withdrawals.append((store.store_id, _quantity(withdrawn)))
                through += max(injected - self._flowed(store, "injection", day), 0.0)
                through += max(withdrawn - self._flowed(store, "withdrawal", day), 0.0)
                kept = flow(f"stock:{day}:{store.store_id}")
                plans[day].stock.append((store.store_id, _quantity(kept)))
                moved = (
                    injected * store.injection_cost_per_mwh
                    + withdrawn * store.withdrawal_cost_per_mwh
                    + kept * store.holding_cost_per_mwh
                )
                financing -= moved * late.get(day, 0.0)
                if store.level == "capacity":
                    capacity += moved
                    if kept:
                        held_rows.append(
                            (
                                store.store_id,
                                store.label or store.store_id,
                                day,
                                kept,
                                store.holding_cost_per_mwh,
                            )
                        )
                else:
                    storage += moved
            closed = flows.get(f"close:{store.store_id}", 0.0) + flows.get(
                f"close:{store.store_id}{_ABOVE}", 0.0
            )
            if store.minimum_gain_per_mwh:
                through += abs(closed - self._stock_kept(store, book.days))
                if through > _QUANTITY:
                    gain_used += through * store.minimum_gain_per_mwh / 2.0
            if store.closing_value_per_mwh is not None:
                ending = closed * store.closing_value_per_mwh
                closing += ending
                financing += ending * late.get(book.days[-1] + timedelta(days=1), 0.0)
        unplaced_rows: list[tuple[str, date, float]] = []
        unplaced_total = 0.0
        for arc_id, value in sorted(flows.items()):
            if arc_id.startswith("unplaced:") and value > _QUANTITY:
                _tag, day_text, node = arc_id.split(":", 2)
                day = date.fromisoformat(day_text)
                plans[day].unplaced.append((node, _quantity(value)))
                unplaced_rows.append((node, day, value))
                unplaced_total += value
        imbalance_rows: list[tuple[str, str, date, float, float]] = []
        received = paid = long_total = short_cashed = 0.0
        for (day, node), (long_price, short_price) in sorted(self.cash_out.items()):
            left = flow(f"cashlong:{day}:{node}") if long_price is not None else 0.0
            owed = flow(f"cashshort:{day}:{node}") if short_price is not None else 0.0
            if left:
                plans[day].imbalance.append((node, _quantity(left)))
                imbalance_rows.append((node, "long", day, left, long_price))
                received += left * long_price
                financing += left * long_price * late.get(day, 0.0)
                long_total += left
            if owed:
                plans[day].imbalance.append((node, -_quantity(owed)))
                imbalance_rows.append((node, "short", day, owed, short_price))
                paid += owed * short_price
                financing -= owed * short_price * late.get(day, 0.0)
                short_cashed += owed
        money = Money(
            delivered=_money(delivered),
            sold_at_hubs=_money(sold),
            closing_stock=_money(closing),
            supply=_money(supply),
            transport=_money(transport),
            new_capacity=_money(capacity),
            bought_at_hubs=_money(bought),
            trade_fees=_money(fees),
            storage=_money(storage),
            penalties=_money(penalties),
            cash_out_received=_money(received),
            cash_out_paid=_money(paid),
            financing=_money(financing),
            minimum_gain=_money(gain_used),
        )
        return _Outcome(
            money=money,
            actions=_ordered((*_actions(action_rows), *_storage_actions(held_rows))),
            shortfalls=_shortfalls(short_rows),
            unplaced=_unplaced(unplaced_rows),
            days=tuple(plans[day].freeze(day) for day in book.days),
            short_mwh=short_total,
            unpenalised_short_mwh=short_unpenalised,
            unplaced_mwh=unplaced_total,
            imbalances=_imbalances(imbalance_rows),
            imbalance_long_mwh=long_total,
            imbalance_short_mwh=short_cashed,
        )


@dataclass(slots=True)
class _DayLists:
    takes: list = field(default_factory=list)
    deliveries: list = field(default_factory=list)
    flows: list = field(default_factory=list)
    buys: list = field(default_factory=list)
    sells: list = field(default_factory=list)
    injections: list = field(default_factory=list)
    withdrawals: list = field(default_factory=list)
    stock: list = field(default_factory=list)
    unplaced: list = field(default_factory=list)
    imbalance: list = field(default_factory=list)

    def freeze(self, day: date) -> DayPlan:
        return DayPlan(
            day,
            tuple(self.takes),
            tuple(self.deliveries),
            tuple(self.flows),
            tuple(self.buys),
            tuple(self.sells),
            tuple(self.injections),
            tuple(self.withdrawals),
            tuple(self.stock),
            tuple(self.unplaced),
            tuple(self.imbalance),
        )


class NotSolved(RuntimeError):
    """The solver did not return a plan (out of time, or it stopped): there is no result,
    which is not the same as there being no plan."""


class BudgetSpent(NotSolved):
    """The caller's time for the whole run (:func:`deadline`) was spent before this solve
    ended: not computed in time, which is not the same as no answer."""


@contextmanager
def deadline(seconds: float | None, *, start: float | None = None) -> Iterator[float | None]:
    """Every solve in the block ends by ``start + seconds`` (``time.monotonic``; ``start``
    defaults to now), or raises :class:`BudgetSpent`. ``None``: no overall limit, each
    linear programme keeps :data:`TIME_LIMIT_SECONDS`. A solve that ends in time is the
    same solve: only the solver's time limit is lowered. Yields the deadline instant."""

    at = None if seconds is None else (_monotonic() if start is None else start) + seconds
    token = _DEADLINE.set(at)
    try:
        yield at
    finally:
        _DEADLINE.reset(token)


def time_left() -> float | None:
    """Seconds left of the caller's :func:`deadline` (``None``: none set)."""

    at = _DEADLINE.get()
    return None if at is None else at - _monotonic()


def _time_limit() -> float:
    """The time one linear programme may run: what is left of the deadline, at most the
    per-programme limit. Raises :class:`BudgetSpent` when nothing is left."""

    left = time_left()
    if left is None:
        return TIME_LIMIT_SECONDS
    if left <= 0:
        raise BudgetSpent("the time budget was spent before this solve")
    return min(TIME_LIMIT_SECONDS, left)


def _highs() -> Any | None:
    try:
        import highspy
    except ImportError:  # pragma: no cover - HiGHS is a core dependency
        return None
    return highspy


#: The kinds of gas the labels tell apart (``_Run._labels``).
_CHOSEN, _FORCED, _CASHABLE = "chosen", "forced", "cashable"


@dataclass(frozen=True, slots=True)
class _Labels:
    """Which gas each arc may carry (``_Run._labels``): ``priced`` hub nodes have a long
    price that gas day; ``kept`` maps a store's gas-day node to whether its node has one;
    ``forced`` is the forced gas on each arc out of the source."""

    priced: frozenset[str] | set[str]
    kept: Mapping[str, bool]
    forced: Mapping[str, float]

    @staticmethod
    def pooled(node: str) -> bool:
        # The source, the sink and a limit's account are money, not gas at a place.
        return node in ("source", "sink") or node.startswith("account:")

    def arriving(self, kind: str, node: str) -> str | None:
        """What gas of ``kind`` is once it reaches ``node``."""

        if self.pooled(node):
            return None
        if node in self.kept:
            # Kept in a store: forced gas stays forced only where its node could not have
            # left it long that gas day; gas that could have been is now gas kept by choice.
            return _FORCED if kind == _FORCED and not self.kept[node] else _CHOSEN
        if node in self.priced and kind != _CHOSEN:
            return _CASHABLE
        return kind

    def columns(self, arc: Arc) -> list[tuple[str | None, str | None, float]]:
        """Per kind of gas the arc may carry: what it is where it leaves, where it arrives,
        and the most of it."""

        if self.pooled(arc.source):
            if self.pooled(arc.target):
                return [(None, None, arc.upper)]
            kinds = [(_CHOSEN, arc.upper)]
            forced = self.forced.get(arc.arc_id, 0.0) if arc.source == "source" else 0.0
            if forced > 0:
                kinds.append((_FORCED, forced))
            return [(None, self.arriving(kind, arc.target), most) for kind, most in kinds]
        if arc.arc_id.startswith("cashlong:"):
            leaving: tuple[str, ...] = (_CASHABLE,)
        elif arc.source in self.priced:
            leaving = (_CHOSEN, _CASHABLE)
        else:
            leaving = (_CHOSEN, _FORCED, _CASHABLE)
        return [(kind, self.arriving(kind, arc.target), arc.upper) for kind in leaving]


class _WarmLp:
    """Persistent HiGHS LP instance reusing simplex basis across bound/cost mutations."""

    __slots__ = (
        "model",
        "highspy",
        "owner",
        "all_cols",
        "together_arcs",
        "together_rows",
        "unplaced",
        "lossy",
        "lost_by_col",
        "unplaced_row",
        "rows",
        "last_row_dual",
    )

    def __init__(
        self,
        arcs: list[Arc],
        lost: Mapping[str, float],
        labels: _Labels | None,
        highspy: Any,
        *,
        ratchets: Sequence[tuple[str, str, date, float, float, float]] = (),
    ) -> None:
        from eurogas_nexus.core.numeric_threads import highs_threads

        model, owner, rows, together_pairs = _build_model(arcs, lost, labels, highspy)
        model.setOptionValue("threads", highs_threads())
        self.model = model
        self.highspy = highspy
        self.owner = owner
        self.all_cols = list(range(len(owner)))
        self.together_arcs = [arc_pos for arc_pos, _row_idx in together_pairs]
        self.together_rows = [row_idx for _arc_pos, row_idx in together_pairs]
        self.unplaced = [
            col for col, pos in enumerate(owner) if arcs[pos].arc_id.startswith("unplaced:")
        ]
        self.lossy = [col for col, pos in enumerate(owner) if arcs[pos].arc_id in lost]
        self.lost_by_col = [lost[arcs[owner[col]].arc_id] for col in self.lossy]
        self.rows = rows
        self.last_row_dual: list[float] = []
        next_row = len(rows)
        if ratchets:
            cols_by_arc: dict[str, list[int]] = {}
            for col, pos in enumerate(owner):
                cols_by_arc.setdefault(arcs[pos].arc_id, []).append(col)
            for direction, store_id, day, slope, intercept, scale in ratchets:
                base_id = f"{direction}:{day}:{store_id}"
                move_cols = cols_by_arc.get(base_id, []) + cols_by_arc.get(base_id + _ABOVE, [])
                held_cols = cols_by_arc.get(f"held:{day}:{store_id}", [])
                if not move_cols or not held_cols:
                    continue
                r_cols = move_cols + held_cols
                r_vals = [scale] * len(move_cols) + [-slope] * len(held_cols)
                model.addRow(-highspy.kHighsInf, intercept, len(r_cols), r_cols, r_vals)
                next_row += 1
        self.unplaced_row: int | None = None
        if self.unplaced:
            self.unplaced_row = next_row
            model.addRow(
                -highspy.kHighsInf,
                highspy.kHighsInf,
                len(self.unplaced),
                self.unplaced,
                [1.0] * len(self.unplaced),
            )

    def solve(
        self,
        arcs: list[Arc],
        labels: _Labels | None,
        *,
        update_bounds: bool,
    ) -> dict[str, float]:
        model = self.model
        highspy = self.highspy
        if update_bounds:
            costs: list[float] = []
            lowers: list[float] = []
            uppers: list[float] = []
            for arc in arcs:
                if labels is None:
                    costs.append(arc.cost)
                    lowers.append(arc.lower)
                    uppers.append(arc.upper)
                else:
                    cols = [
                        most
                        for _leaving, _arriving, most in labels.columns(arc)
                        if most > 0 or arc.upper <= 0
                    ]
                    multi = len(cols) > 1
                    for most in cols:
                        costs.append(arc.cost)
                        if not multi:
                            lowers.append(arc.lower)
                            uppers.append(arc.upper)
                        else:
                            lowers.append(0.0)
                            uppers.append(min(most, arc.upper))
            model.changeColsCost(len(self.all_cols), self.all_cols, costs)
            model.changeColsBounds(len(self.all_cols), self.all_cols, lowers, uppers)
            if self.together_rows:
                tog_lowers = [arcs[pos].lower for pos in self.together_arcs]
                tog_uppers = [arcs[pos].upper for pos in self.together_arcs]
                model.changeRowsBounds(
                    len(self.together_rows), self.together_rows, tog_lowers, tog_uppers
                )
            if self.unplaced_row is not None:
                model.changeRowBounds(self.unplaced_row, -highspy.kHighsInf, highspy.kHighsInf)

        if self.unplaced and self.lossy:
            weight = max(arcs[self.owner[col]].cost for col in self.unplaced)
            model.changeColsCost(
                len(self.lossy),
                self.lossy,
                [
                    arcs[self.owner[col]].cost + _LOST * weight * share
                    for col, share in zip(self.lossy, self.lost_by_col, strict=True)
                ],
            )
        try:
            _run_model(model, highspy)
            if self.unplaced and self.unplaced_row is not None:
                # Placing gas comes first: the least this level must leave unplaced is found with
                # unplaced gas weighed above any price, then the plan is solved again for its value
                # with no more left unplaced than that, each MWh of it weighed as a new commitment.
                solution = model.getSolution().col_value
                least = sum(solution[col] for col in self.unplaced)
                if self.lossy:
                    model.changeColsCost(
                        len(self.lossy),
                        self.lossy,
                        [arcs[self.owner[col]].cost for col in self.lossy],
                    )
                model.changeColsCost(
                    len(self.unplaced),
                    self.unplaced,
                    [_COMMITMENT_BIAS] * len(self.unplaced),
                )
                model.changeRowBounds(
                    self.unplaced_row,
                    -highspy.kHighsInf,
                    least + 1e-7 + 1e-9 * least,
                )
                _run_model(model, highspy)
        except Exception:
            model.clearSolver()
            raise

        sol = model.getSolution()
        solution = sol.col_value
        self.last_row_dual = [float(v) for v in sol.row_dual]
        flows = {arc.arc_id: 0.0 for arc in arcs}
        for col, pos in enumerate(self.owner):
            flows[arcs[pos].arc_id] += float(solution[col])
        return flows


def _structure_key(
    arcs: list[Arc],
    lost: Mapping[str, float],
    labels: _Labels | None,
    ratchets: Sequence[tuple[str, str, date, float, float, float]] = (),
) -> tuple:
    """Canonical LP matrix topology key for safe basis reuse across bound/cost mutations."""

    if labels is None:
        arc_sig = tuple(
            (arc.arc_id, arc.source, arc.target, lost.get(arc.arc_id, 0.0)) for arc in arcs
        )
    else:
        arc_sig = tuple(
            (
                arc.arc_id,
                arc.source,
                arc.target,
                lost.get(arc.arc_id, 0.0),
                tuple(
                    (leaving, arriving)
                    for leaving, arriving, most in labels.columns(arc)
                    if most > 0 or arc.upper <= 0
                ),
            )
            for arc in arcs
        )
    return (arc_sig, tuple(ratchets)) if ratchets else arc_sig


def _solve(
    arcs: list[Arc],
    losses: Mapping[str, float] | None = None,
    labels: _Labels | None = None,
    *,
    ratchets: Sequence[tuple[str, str, date, float, float, float]] = (),
    warm_cache: dict[tuple[int, tuple], _WarmLp] | None = None,
    warm_group: int = 0,
) -> tuple[dict[str, float], str]:
    """The cheapest flow over ``arcs`` that keeps every node in balance, and the solver.

    ``losses`` names, per arc id, the share of its flow that does not reach the arc's target
    (a store's injection or withdrawal loss): that share leaves the network. ``labels``
    splits each arc's flow by the kind of gas it carries, each kind in balance at every
    node, the kinds together inside the arc's bounds.
    """

    arcs = sorted(arcs, key=lambda arc: arc.arc_id)
    if not arcs:
        return {}, LP_SOLVER
    lost = {arc.arc_id: losses[arc.arc_id] for arc in arcs if losses and arc.arc_id in losses}
    highspy = _highs()
    if highspy is None:
        if lost:
            raise ValueError("a store that loses gas on the way needs the HiGHS solver")
        if labels is not None:
            raise ValueError("gas left long at cash-out needs the HiGHS solver")
        if ratchets:
            raise ValueError("a store with ratchet curves needs the HiGHS solver")
        nodes = {node for arc in arcs for node in (arc.source, arc.target)}
        if len(arcs) > MAX_ARCS or len(nodes) > MAX_NODES:
            raise ValueError(
                f"whole-book network has {len(arcs)} arcs and {len(nodes)} nodes; without "
                f"HiGHS the solver takes at most {MAX_ARCS} arcs and {MAX_NODES} nodes"
            )
        solved = solve_circulation(arcs)
        if solved["status"] != "optimal":
            raise ValueError(_STORE_BOUNDS)
        return solved["flows"], _KERNEL
    if len(arcs) > MAX_LP_ARCS:
        raise ValueError(
            f"whole-book network has {len(arcs)} arcs; the solver takes at most {MAX_LP_ARCS}"
        )

    if warm_cache is not None:
        cache_key = (warm_group, _structure_key(arcs, lost, labels, ratchets))
        warm = warm_cache.get(cache_key)
        if warm is None:
            warm = _WarmLp(arcs, lost, labels, highspy, ratchets=ratchets)
            warm_cache[cache_key] = warm
            return warm.solve(arcs, labels, update_bounds=False), LP_SOLVER
        return warm.solve(arcs, labels, update_bounds=True), LP_SOLVER

    warm = _WarmLp(arcs, lost, labels, highspy, ratchets=ratchets)
    return warm.solve(arcs, labels, update_bounds=False), LP_SOLVER


def _build_model(
    arcs: list[Arc], lost: Mapping[str, float], labels: _Labels | None, highspy: Any
) -> tuple[Any, list[int], dict[tuple[str, str | None], int], list[tuple[int, int]]]:
    """``arcs`` as a HiGHS linear programme, with column owners, row map and together rows."""

    rows: dict[tuple[str, str | None], int] = {}
    row_lower: list[float] = []
    row_upper: list[float] = []

    def row(key: tuple[str, str | None], low: float = 0.0, high: float = 0.0) -> int:
        if key not in rows:
            rows[key] = len(rows)
            row_lower.append(low)
            row_upper.append(high)
        return rows[key]

    starts, indices, values = [], [], []
    costs, lowers, uppers = [], [], []
    owner: list[int] = []
    together_pairs: list[tuple[int, int]] = []
    for position, arc in enumerate(arcs):
        columns = (
            [(None, None, arc.upper)]
            if labels is None
            else [
                (leaving, arriving, most)
                for leaving, arriving, most in labels.columns(arc)
                if most > 0 or arc.upper <= 0
            ]
        )
        together = row(("\0arc", arc.arc_id), arc.lower, arc.upper) if len(columns) > 1 else None
        if together is not None:
            together_pairs.append((position, together))
        share = lost.get(arc.arc_id, 0.0)
        for leaving, arriving, most in columns:
            starts.append(len(indices))
            owner.append(position)
            costs.append(arc.cost)
            if together is None:
                lowers.append(arc.lower)
                uppers.append(arc.upper)
            else:
                lowers.append(0.0)
                uppers.append(min(most, arc.upper))
            indices.extend((row((arc.source, leaving)), row((arc.target, arriving))))
            values.extend((-1.0, 1.0 - share))
            if share:
                # What is lost leaves the network, so the whole stays in balance.
                indices.append(row(("sink", None)))
                values.append(share)
            if together is not None:
                indices.append(together)
                values.append(1.0)
    model = highspy.Highs()
    model.setOptionValue("output_flag", False)
    model.setOptionValue("time_limit", _time_limit())
    # The biases that order plans of the same value are far below a price step; the
    # solver's own tolerance has to be below them for the order to hold gas day by gas day.
    model.setOptionValue("dual_feasibility_tolerance", 1e-9)
    model.addRows(len(rows), row_lower, row_upper, 0, [], [], [])
    model.addCols(len(costs), costs, lowers, uppers, len(indices), starts, indices, values)
    return model, owner, rows, together_pairs


def _model(
    arcs: list[Arc], lost: Mapping[str, float], labels: _Labels | None, highspy: Any
) -> tuple[Any, list[int]]:
    """``arcs`` as a HiGHS linear programme, and per column the arc it belongs to."""

    model, owner, _rows, _together = _build_model(arcs, lost, labels, highspy)
    return model, owner


def _run_model(model: Any, highspy: Any) -> None:
    model.setOptionValue("time_limit", _time_limit())
    model.run()
    status = model.getModelStatus()
    if status in (
        highspy.HighsModelStatus.kInfeasible,
        highspy.HighsModelStatus.kUnboundedOrInfeasible,
    ):
        raise ValueError(_STORE_BOUNDS)
    if status != highspy.HighsModelStatus.kOptimal:
        left = time_left()
        if left is not None and left <= 0:
            raise BudgetSpent(
                f"the time budget ran out in a solve ({status.name.removeprefix('k')})"
            )
        raise NotSolved(f"whole-book run not solved: {status.name.removeprefix('k')}")
