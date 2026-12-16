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
from typing import Any, Literal

from .circulation import MAX_ARCS, MAX_NODES, Arc, solve_circulation
from .circulation import VERSION as _KERNEL
from .storage import StorageRatchetSegment

MODEL = "whole-book/1"
#: New commitments a plan may need, lightest first.
MARKET, CAPACITY = "market", "capacity"
#: The plan levels, in the order they are tried: what each adds to what the book holds.
LEVELS: tuple[tuple[str, frozenset[str]], ...] = (
    ("held", frozenset()),
    ("trade", frozenset({MARKET})),
    ("book", frozenset({CAPACITY})),
    ("trade_and_book", frozenset({MARKET, CAPACITY})),
)
#: A cash-out price given as good as the hub's quote or better is planned this much worse
#: than the quote (money per MWh): being out of balance never beats trading at the hub.
_CASH_OUT_STEP = 0.01
INFLOW_KINDS = frozenset({"contract", "pipeline", "lng", "purchase", "storage"})
OUTFLOW_KINDS = frozenset({"obligation", "sale", "storage"})
RESTRICTION_TARGETS = frozenset({"inflow", "outflow", "link"})
BOUND_TARGETS = frozenset({"link", "injection", "withdrawal"})
HOLD_TARGETS = frozenset({"buy", "sell", "inflow", "link", "injection", "withdrawal", "stock"})
#: A new commitment has to pay: it is not taken to break even (money per MWh, never reported).
_COMMITMENT_BIAS = 1e-6
#: A take moved off its schedule has to pay too, by less than a new commitment does.
_SCHEDULE_BIAS = _COMMITMENT_BIAS / 2
#: How much more a move off the schedule has to pay on the nearest gas day than on the last,
#: under a floor (a share of the schedule bias; the whole stays below a new commitment's).
_NEARER_FIRST = 0.8
#: While the least gas left unplaced is found, what a MWh lost in a store weighs against
#: one left unplaced: a little more, so gas is never lost to keep it from being unplaced.
_LOST = 1.001
#: Two plans whose value differs by less than this are the same plan for ranking.
_SAME_VALUE = 0.005
_QUANTITY = 1e-6
#: The arc that carries a quantity above its floor (a bound's) or above its schedule (a take's).
_ABOVE = "+"
#: How many restrictions are costed one by one; the rest are named as not costed.
MAX_COSTED_RESTRICTIONS = 8
#: The largest network one linear programme takes, and how long it may run.
MAX_LP_ARCS = 200_000
TIME_LIMIT_SECONDS = 10.0
LP_SOLVER = "highs-lp"
#: The instant (``time.monotonic``) by which every solve of the caller's run must end, when the
#: caller set one (:func:`deadline`): each linear programme then runs for at most what is left
#: of it, never more than :data:`TIME_LIMIT_SECONDS`.
_DEADLINE: ContextVar[float | None] = ContextVar("whole_book_deadline", default=None)

Level = Literal["held", "capacity"]


@dataclass(frozen=True, slots=True)
class Inflow:
    """Gas the book receives at ``node`` on ``day``.

    ``minimum_mwh`` arrives whatever is decided (a take-or-pay floor, a cargo's send-out, a
    purchase); the rest up to ``maximum_mwh`` is the book's choice. An inflow whose cost is
    not known (``priced`` false) is taken as scheduled, in full, and left out of the money.
    ``scheduled_mwh`` is the take nominated now, where the take is a choice (a contract's
    swing): a different take has to pay, so a plan that gains nothing leaves it there.
    ``minimum_gain_per_mwh`` is what a MWh off that schedule has to earn first (it counts for
    nothing on a take with no schedule); under a floor a MWh one gas day gives up and another
    takes counts it once, and every take under the floor carries the same figure.
    """

    inflow_id: str
    kind: str
    node: str
    day: date
    maximum_mwh: float
    minimum_mwh: float = 0.0
    cost_per_mwh: float = 0.0
    priced: bool = True
    label: str = ""
    book_id: str = ""
    scheduled_mwh: float | None = None
    minimum_gain_per_mwh: float = 0.0


@dataclass(frozen=True, slots=True)
class Outflow:
    """Gas the book delivers at ``node`` on ``day``.

    ``firm_mwh`` must be delivered: each MWh short costs ``shortfall_cost_per_mwh``, or, when
    that is ``None`` (no penalty recorded), is served ahead of every other use and reported
    with no amount. The rest up to ``maximum_mwh`` is delivered when it pays. An outflow
    whose price is not known (``priced`` false) delivers its firm part only, with no revenue.
    """

    outflow_id: str
    kind: str
    node: str
    day: date
    maximum_mwh: float
    firm_mwh: float = 0.0
    value_per_mwh: float = 0.0
    shortfall_cost_per_mwh: float | None = None
    priced: bool = True
    label: str = ""
    book_id: str = ""


@dataclass(frozen=True, slots=True)
class MarketTranche:
    """One price/volume level on a hub orderbook ladder (for multi-tranche slippage)."""

    price: float
    volume_mwh: float


@dataclass(frozen=True, slots=True)
class Market:
    """A hub the desk can trade at on ``day``: sell at ``bid``, buy at ``ask``, each side to
    its limit (zero closes that side).

    ``fee_per_mwh`` is what trading one MWh costs on either side (exchange, clearing and
    broker fees): a purchase costs the ask plus the fee, a sale brings the bid less the fee.
    Optional ``bid_tranches`` (descending price) and ``ask_tranches`` (ascending price) model
    piecewise-linear orderbook depth slippage when L2 ladder depth is recorded; when omitted,
    the single flat ``bid``/``ask`` up to ``max_sell_mwh``/``max_buy_mwh`` applies.
    """

    node: str
    day: date
    bid: float
    ask: float
    max_buy_mwh: float
    max_sell_mwh: float
    label: str = ""
    fee_per_mwh: float = 0.0
    bid_tranches: tuple[MarketTranche, ...] = ()
    ask_tranches: tuple[MarketTranche, ...] = ()

    @property
    def buy_cost(self) -> float:
        """What one MWh bought at top-of-book costs: the ask and the fee to trade."""

        top = self.ask_tranches[0].price if self.ask_tranches else self.ask
        return top + self.fee_per_mwh

    @property
    def sell_value(self) -> float:
        """What one MWh sold at top-of-book brings: the bid less the fee to trade."""

        top = self.bid_tranches[0].price if self.bid_tranches else self.bid
        return top - self.fee_per_mwh

    @property
    def total_buy_mwh(self) -> float:
        if self.ask_tranches:
            return sum(tr.volume_mwh for tr in self.ask_tranches)
        return self.max_buy_mwh

    @property
    def total_sell_mwh(self) -> float:
        if self.bid_tranches:
            return sum(tr.volume_mwh for tr in self.bid_tranches)
        return self.max_sell_mwh

    @property
    def worst_buy_cost(self) -> float:
        worst = self.ask_tranches[-1].price if self.ask_tranches else self.ask
        return worst + self.fee_per_mwh

    @property
    def worst_sell_value(self) -> float:
        worst = self.bid_tranches[-1].price if self.bid_tranches else self.bid
        return worst - self.fee_per_mwh


@dataclass(frozen=True, slots=True)
class CashOut:
    """What the system operator settles an imbalance at ``node`` on ``day`` at, per MWh.

    Gas left long is paid ``long_price``; firm gas the book is short of is delivered all the
    same and the book pays ``short_price``. ``None`` leaves that side as it is without a
    cash-out: gas left long is not valued, and a firm delivery with no recorded penalty is
    served ahead of everything else. Where the hub is quoted that gas day, an imbalance is
    planned worse than the quote after its fee to trade (long under the bid, short over the
    ask).
    """

    node: str
    day: date
    long_price: float | None = None
    short_price: float | None = None
    label: str = ""


@dataclass(frozen=True, slots=True)
class Link:
    """Transport from ``source`` to ``target`` on ``day``.

    ``level`` says what moving gas over it takes: ``held`` capacity is the book's already
    (``cost_per_mwh`` is what flowing costs a holder); ``capacity`` has to be booked first
    (``cost_per_mwh`` then includes the booking).
    """

    link_id: str
    source: str
    target: str
    day: date
    capacity_mwh: float
    cost_per_mwh: float = 0.0
    level: Level = "held"
    label: str = ""


@dataclass(frozen=True, slots=True)
class Store:
    """Storage the book holds at ``node`` over the whole horizon.

    Injection and withdrawal are measured at the hub, as nominated: of each MWh injected
    ``injection_efficiency`` reaches the stock, and a MWh withdrawn takes
    ``1 / withdrawal_efficiency`` out of it. The limits and the costs are per MWh at the hub.
    ``closing_value_per_mwh`` is what a MWh left at the end of the horizon is worth; ``None``
    leaves the closing stock out of the money (it is still reported).

    ``stock_limits`` names the gas days at whose end the store may hold less than
    ``maximum_mwh`` (a storage right that declines, or one that covers some gas days only).
    ``holding_cost_per_mwh`` is charged on what is held at the end of each gas day. A store of
    level ``capacity`` is storage on offer: it is part of a plan only at a level that books
    capacity, starts and ends empty, and what it holds is a ``book_storage`` action.
    ``minimum_gain_per_mwh`` is what a MWh through the store has to earn first: one put in and
    kept, one taken out of the stock the gas days opened with, or one put in and taken out
    again within them counts it once. Gas that has already flowed (a bound's least) counts
    nothing.
    """

    store_id: str
    node: str
    opening_mwh: float
    maximum_mwh: float
    injection_limit_mwh: float
    withdrawal_limit_mwh: float
    minimum_mwh: float = 0.0
    injection_cost_per_mwh: float = 0.0
    withdrawal_cost_per_mwh: float = 0.0
    closing_minimum_mwh: float = 0.0
    closing_value_per_mwh: float | None = None
    label: str = ""
    injection_efficiency: float = 1.0
    withdrawal_efficiency: float = 1.0
    stock_limits: tuple[tuple[date, float], ...] = ()
    holding_cost_per_mwh: float = 0.0
    level: Level = "held"
    minimum_gain_per_mwh: float = 0.0
    ratchet_segments: tuple[StorageRatchetSegment, ...] = ()

    def limit(self, day: date) -> float:
        """The most the store may hold at the end of ``day``."""

        for named, most in self.stock_limits:
            if named == day:
                return min(most, self.maximum_mwh)
        return self.maximum_mwh


@dataclass(frozen=True, slots=True)
class Bound:
    """What a quantity can still be on ``day``: at least ``minimum_mwh``, the gas that has
    already flowed, and at most ``maximum_mwh`` (``None``: whatever its target carries).

    ``target`` is a ``link``'s flow or a store's ``injection`` or ``withdrawal`` (at the hub,
    as nominated). The floor is gas that moved whatever is decided now: a plan carries it
    before anything else is weighed, a firm delivery included, wherever the book has the
    gas or can get it, and no plan fails for it (a book with no gas for it at any price
    shows the flow below it).
    """

    target: str
    target_id: str
    day: date
    minimum_mwh: float = 0.0
    maximum_mwh: float | None = None


@dataclass(frozen=True, slots=True)
class TradeLimit:
    """The room for hub trades at ``node`` from ``first_day`` to ``last_day`` inclusive.

    Over those gas days what a plan buys there less what it sells is at most
    ``most_bought_mwh``, and what it sells less what it buys at most ``most_sold_mwh``
    (``None``: that side is not held). A side at zero still lets a plan trade both ways,
    as long as the two net off within the limit's days.
    """

    node: str
    first_day: date
    last_day: date
    most_bought_mwh: float | None = None
    most_sold_mwh: float | None = None
    label: str = ""


@dataclass(frozen=True, slots=True)
class TakeFloor:
    """The least the takes of inflow ``inflow_id`` add up to from ``first_day`` to ``last_day``.

    ``per_day_mwh`` for each of those gas days the inflow is in the book, and ``carried_mwh``
    on top: what the gas days before the book left to make up (negative where they ran
    ahead). How the total is spread over the gas days is the book's choice, within each gas
    day's own least and most. With ``outage_relieves`` (force majeure) a gas day whose take a
    restriction caps below its share owes only what the cap leaves, and no other gas day has
    to make that up. Where the gas days cannot carry the total (a take that is no longer a
    choice) the floor is what they can carry: it never leaves a plan unsolved. A floor whose
    inflow is on no gas day of its span holds nothing.
    """

    inflow_id: str
    first_day: date
    last_day: date
    per_day_mwh: float
    carried_mwh: float = 0.0
    outage_relieves: bool = False
    label: str = ""


@dataclass(frozen=True, slots=True)
class Worth:
    """What money settled for a gas day is worth against money settled for the first.

    A gas day paid later than the first is worth less by what money costs over the wait
    (``factor`` below 1; above 1 where waiting pays). ``day`` is a gas day of the book, or
    the day after the last: the gas day stock left at the end is valued for. A gas day with
    no entry counts in full.
    """

    day: date
    factor: float


@dataclass(frozen=True, slots=True)
class Restriction:
    """A changed constraint: ``target_id`` (an inflow, outflow or link) can carry at most
    ``maximum_mwh`` a day from ``first_day`` to ``last_day`` inclusive.

    Parts of one constraint (an outage that caps a route on some days and a supply on
    others) carry the same ``restriction_id`` and are costed together.
    """

    restriction_id: str
    target: str
    target_id: str
    first_day: date
    last_day: date
    maximum_mwh: float
    kind: str = "outage"
    label: str = ""
    reference: str = ""


@dataclass(frozen=True, slots=True)
class Book:
    """Everything one run reads. ``days`` are consecutive gas days, in order."""

    currency: str
    days: tuple[date, ...]
    inflows: tuple[Inflow, ...] = ()
    outflows: tuple[Outflow, ...] = ()
    markets: tuple[Market, ...] = ()
    links: tuple[Link, ...] = ()
    stores: tuple[Store, ...] = ()
    restrictions: tuple[Restriction, ...] = ()
    cash_out: tuple[CashOut, ...] = ()
    bounds: tuple[Bound, ...] = ()
    limits: tuple[TradeLimit, ...] = ()
    floors: tuple[TakeFloor, ...] = ()
    worth: tuple[Worth, ...] = ()


def floor_owed(book: Book, floor: TakeFloor) -> tuple[float, float]:
    """What ``floor`` asks of the takes in ``book`` with every restriction in force, and the
    most its gas days can carry: a plan holds the smaller of the two. ``(0, 0)`` where its
    inflow is on none of them."""

    owed, most, found = floor.carried_mwh, 0.0, False
    for item in book.inflows:
        if item.inflow_id != floor.inflow_id or not floor.first_day <= item.day <= floor.last_day:
            continue
        found = True
        cap = min(
            (
                part.maximum_mwh
                for part in book.restrictions
                if part.target == "inflow"
                and part.target_id == item.inflow_id
                and part.first_day <= item.day <= part.last_day
            ),
            default=math.inf,
        )
        owed += min(floor.per_day_mwh, cap) if floor.outage_relieves else floor.per_day_mwh
        most += min(item.maximum_mwh, cap)
    return (max(owed, 0.0), most) if found else (0.0, 0.0)


# --------------------------------------------------------------------------------- the result


@dataclass(frozen=True, slots=True)
class Action:
    """One new commitment a plan needs, over consecutive gas days at one daily quantity.

    ``kind`` is ``buy`` or ``sell`` (at hub ``where``), ``book_capacity`` (on link ``where``)
    or ``book_storage`` (in the offered store ``where``). ``amount`` is the money over the
    days: a receipt positive, a cost negative. For ``book_storage`` ``mwh_per_day`` is the
    most held at the end of any of the gas days, ``price_per_mwh`` the price per MWh held over
    one gas day, and ``amount`` what the stock held each day comes to.
    """

    kind: str
    where: str
    label: str
    first_day: date
    last_day: date
    mwh_per_day: float
    price_per_mwh: float
    amount: float


@dataclass(frozen=True, slots=True)
class Shortfall:
    """Firm gas not delivered, over consecutive gas days at one daily quantity. ``amount`` is
    the penalty over the days (negative), or ``None`` when no penalty is recorded."""

    outflow_id: str
    label: str
    first_day: date
    last_day: date
    mwh_per_day: float
    penalty_per_mwh: float | None
    amount: float | None


@dataclass(frozen=True, slots=True)
class Unplaced:
    """Gas the book has to take and has nowhere to go at this level, at any price: left long
    at ``node``, not valued. Gas the book may leave long at a cash-out price is left long
    there instead (an ``Imbalance``); unplaced gas stands where no long price is given that
    gas day, or is gas the book kept in storage where it could have been left long."""

    node: str
    first_day: date
    last_day: date
    mwh_per_day: float


@dataclass(frozen=True, slots=True)
class Imbalance:
    """Gas left to the system operator's cash-out at ``node``, over consecutive gas days at
    one daily quantity and price. ``side`` is ``long`` (gas the book could not place, paid
    ``price_per_mwh``) or ``short`` (firm gas the book could not cover, bought at
    ``price_per_mwh``). ``amount`` is the money over the days: a receipt positive, a cost
    negative."""

    node: str
    side: str
    first_day: date
    last_day: date
    mwh_per_day: float
    price_per_mwh: float
    amount: float


@dataclass(frozen=True, slots=True)
class DayPlan:
    """What flows on one gas day: ``(id, MWh)`` pairs; zero quantities are left out."""

    day: date
    takes: tuple[tuple[str, float], ...] = ()
    deliveries: tuple[tuple[str, float], ...] = ()
    flows: tuple[tuple[str, float], ...] = ()
    buys: tuple[tuple[str, float], ...] = ()
    sells: tuple[tuple[str, float], ...] = ()
    injections: tuple[tuple[str, float], ...] = ()
    withdrawals: tuple[tuple[str, float], ...] = ()
    stock: tuple[tuple[str, float], ...] = ()
    unplaced: tuple[tuple[str, float], ...] = ()
    #: ``(node, MWh)`` left to cash-out: long positive, short negative.
    imbalance: tuple[tuple[str, float], ...] = ()


@dataclass(frozen=True, slots=True)
class Money:
    """A plan's money by part (every figure positive as named; ``value`` is the net)."""

    delivered: float = 0.0
    sold_at_hubs: float = 0.0
    closing_stock: float = 0.0
    supply: float = 0.0
    transport: float = 0.0
    new_capacity: float = 0.0
    bought_at_hubs: float = 0.0
    #: Fees to trade at the hubs, on what the plan buys and sells there.
    trade_fees: float = 0.0
    storage: float = 0.0
    penalties: float = 0.0
    #: What the system operator pays for gas left long, and charges for firm gas short.
    cash_out_received: float = 0.0
    cash_out_paid: float = 0.0
    #: What the money above is worth less for the part of it paid later than the first gas
    #: day's (negative where the later payments are mostly the book's own).
    financing: float = 0.0
    #: The minimum gain on the flexibility the plan uses (storage, takes off their schedule):
    #: no payment, the figure those uses have to earn before they count for the plan.
    minimum_gain: float = 0.0

    @property
    def value(self) -> float:
        return _money(
            self.delivered
            + self.sold_at_hubs
            + self.closing_stock
            + self.cash_out_received
            - self.supply
            - self.transport
            - self.new_capacity
            - self.bought_at_hubs
            - self.trade_fees
            - self.storage
            - self.penalties
            - self.cash_out_paid
            - self.financing
            - self.minimum_gain
        )


@dataclass(frozen=True, slots=True)
class Plan:
    """The complete plan at one level of new commitment.

    ``unpenalised_short_mwh`` is firm gas not delivered that has no recorded penalty: it is
    not in ``value``, so a plan with less of it ranks first whatever the money says.
    """

    key: str
    needs: tuple[str, ...]
    rank: int
    value: float
    value_vs_best: float
    money: Money
    actions: tuple[Action, ...]
    shortfalls: tuple[Shortfall, ...]
    unplaced: tuple[Unplaced, ...]
    days: tuple[DayPlan, ...]
    short_mwh: float
    unpenalised_short_mwh: float
    unplaced_mwh: float
    #: What the plan leaves to cash-out, and the MWh of it on each side over the gas days.
    imbalances: tuple[Imbalance, ...] = ()
    imbalance_long_mwh: float = 0.0
    imbalance_short_mwh: float = 0.0


@dataclass(frozen=True, slots=True)
class RestrictionCost:
    """What one restriction (every part of it) costs the best plan: its value with every
    other restriction in force less its value with this one too. ``costed`` false: beyond the
    number costed one by one. ``short_mwh`` is the firm gas the restriction leaves undelivered
    in the best plan."""

    restriction_id: str
    label: str
    kind: str
    costed: bool
    cost: float | None = None
    short_mwh: float | None = None


@dataclass(frozen=True, slots=True)
class Result:
    """The ranked plans (best first) and what each restriction costs."""

    model: str
    currency: str
    days: tuple[date, ...]
    plans: tuple[Plan, ...]
    restrictions: tuple[RestrictionCost, ...] = ()
    not_priced: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    solver: str = ""
    solves: int = 0
    human_review_required: bool = True

    @property
    def best(self) -> Plan:
        return self.plans[0]


@dataclass(frozen=True, slots=True)
class Hold:
    """One quantity held at ``mwh`` on ``day`` while the rest of the book is planned again.

    ``target`` is a hub's ``buy`` or ``sell`` (``target_id`` the hub), an ``inflow``'s take,
    a ``link``'s flow, a store's ``injection`` or ``withdrawal`` (at the hub, as nominated)
    or the ``stock`` it holds at the end of the gas day. A figure the target cannot carry
    that day is held at the nearest one it can; a target the level does not use is left out.
    """

    target: str
    target_id: str
    day: date
    mwh: float


@dataclass(frozen=True, slots=True)
class HoldCost:
    """What holding a set of quantities costs the plan of one level.

    ``cost`` is the plan's value less its value with them held (never negative), and
    ``short_mwh`` the firm gas left undelivered on top. ``possible`` false: no plan exists
    with them held. ``cost`` ``None`` with ``possible`` true: the solver gave no answer.
    """

    possible: bool
    cost: float | None = None
    short_mwh: float | None = None
    unpenalised_short_mwh: float | None = None


# ------------------------------------------------------------------------------------ the run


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


def _take_gain(item: Inflow) -> float:
    """What a MWh off the take's schedule has to earn first; nothing without a schedule."""

    return item.minimum_gain_per_mwh if item.priced and item.scheduled_mwh is not None else 0.0


class _Run:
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

    def _arcs(
        self,
        days: tuple[date, ...],
        levers: frozenset[str],
        skip: str | None,
        holds: frozenset[Hold] = frozenset(),
    ) -> list[Arc]:
        book = self.book
        wanted = set(days)
        arcs: list[Arc] = []
        hubs: set[tuple[date, str]] = set()
        # Firm gas with no recorded penalty, per gas day and node: the most a short
        # imbalance there can stand for.
        uncovered: dict[tuple[date, str], float] = {}
        # Per floor, what the gas days its inflow is on owe, the most they can carry and
        # what they are held at.
        floored: dict[int, tuple[float, float, float]] = {}
        for item in book.inflows:
            if item.day not in wanted:
                continue
            cap = self._cap("inflow", item.inflow_id, item.day, skip)
            price = item.cost_per_mwh * self.worth.get(item.day, 1.0)
            lower, held, upper = self._take(item, skip)
            hubs.add((item.day, item.node))
            # A take under a floor comes through the floor's own node, which counts it.
            under = self.floor_at.get((item.inflow_id, item.day))
            origin = "source" if under is None else f"take:{under}"
            if under is not None:
                floor = book.floors[under]
                share = min(floor.per_day_mwh, cap) if floor.outage_relieves else floor.per_day_mwh
                owed_under, most_under, held_under = floored.get(under, (0.0, 0.0, 0.0))
                floored[under] = (owed_under + share, most_under + upper, held_under + held)
            if item.priced and item.scheduled_mwh is not None:
                # The take up to the schedule, then the take above it: moving off the
                # schedule either way has to pay, and to earn the minimum gain first. Under
                # a floor that counts a move to another gas day once, half of it counts
                # here and half on what the gas days take together.
                gain = _take_gain(item) / (2.0 if under in self.floor_gain else 1.0)
                bias = _SCHEDULE_BIAS + gain
                if under is not None:
                    # Under a floor a move is worth the same on gas days priced alike: the
                    # nearer one, the first that can no longer be taken back, moves last.
                    ahead = len(book.days) - 1 - book.days.index(item.day)
                    bias += _SCHEDULE_BIAS * _NEARER_FIRST * ahead / max(len(book.days) - 1, 1)
                arcs.append(
                    Arc(
                        _inflow_arc(item),
                        origin,
                        _hub(item.day, item.node),
                        lower,
                        held,
                        price - bias,
                    )
                )
                if upper - held > _QUANTITY:
                    arcs.append(
                        Arc(
                            _inflow_arc(item) + _ABOVE,
                            origin,
                            _hub(item.day, item.node),
                            0.0,
                            upper - held,
                            price + bias,
                        )
                    )
                continue
            arcs.append(
                Arc(
                    _inflow_arc(item),
                    origin,
                    _hub(item.day, item.node),
                    lower,
                    upper,
                    price if item.priced else 0.0,
                )
            )
        for under, (owed_under, most_under, held_under) in sorted(floored.items()):
            # What the gas days in the book owe and what earlier ones left, no more than the
            # days can carry.
            owed = min(max(0.0, book.floors[under].carried_mwh + owed_under), most_under)
            half = self.floor_gain.get(under, 0.0) / 2.0
            if not half:
                arcs.append(Arc(f"floor:{under}", "source", f"take:{under}", owed, most_under, 0.0))
                continue
            # Taking less than the gas days are held at together, or more, has to earn the
            # other half of the minimum gain: a take moved to another gas day changes
            # nothing here.
            held_under = min(held_under, most_under)
            arcs.append(
                Arc(
                    f"floor:{under}",
                    "source",
                    f"take:{under}",
                    min(owed, held_under),
                    held_under,
                    -half,
                )
            )
            if most_under - held_under > _QUANTITY:
                arcs.append(
                    Arc(
                        f"floor:{under}{_ABOVE}",
                        "source",
                        f"take:{under}",
                        max(owed - held_under, 0.0),
                        most_under - held_under,
                        half,
                    )
                )
        for item in book.outflows:
            if item.day not in wanted:
                continue
            cap = self._cap("outflow", item.outflow_id, item.day, skip)
            upper = min(item.maximum_mwh, cap)
            firm = min(item.firm_mwh, upper)
            at = self.worth.get(item.day, 1.0)
            value = item.value_per_mwh * at if item.priced else 0.0
            penalty = (
                self.must_serve
                if item.shortfall_cost_per_mwh is None
                else item.shortfall_cost_per_mwh * at
            )
            hubs.add((item.day, item.node))
            if firm > 0 and item.shortfall_cost_per_mwh is None:
                key = (item.day, item.node)
                uncovered[key] = uncovered.get(key, 0.0) + firm
            if firm > 0:
                arcs.append(
                    Arc(
                        _outflow_arc(item, "firm"),
                        _hub(item.day, item.node),
                        "sink",
                        0.0,
                        firm,
                        -(value + penalty),
                    )
                )
            if item.priced and upper - firm > 0:
                arcs.append(
                    Arc(
                        _outflow_arc(item, "flex"),
                        _hub(item.day, item.node),
                        "sink",
                        0.0,
                        upper - firm,
                        -value,
                    )
                )
        if MARKET in levers:
            # Trades held to a limit pass through its account: what is bought leaves it and
            # what is sold enters it, so only the net of the two draws on the limit's room.
            open_to: dict[int, list[float]] = {}
            for item in book.markets:
                if item.day not in wanted:
                    continue
                hubs.add((item.day, item.node))
                at = self.worth.get(item.day, 1.0)
                held_to = self.limit_at.get((item.day, item.node))
                account = "source" if held_to is None else f"account:{held_to}"
                if item.ask_tranches:
                    for t_idx, tr in enumerate(item.ask_tranches):
                        if tr.volume_mwh > 0:
                            arcs.append(
                                Arc(
                                    f"buy:{item.day}:{item.node}#t{t_idx}",
                                    account,
                                    _hub(item.day, item.node),
                                    0.0,
                                    tr.volume_mwh,
                                    (tr.price + item.fee_per_mwh) * at + _COMMITMENT_BIAS,
                                )
                            )
                elif item.max_buy_mwh > 0:
                    arcs.append(
                        Arc(
                            f"buy:{item.day}:{item.node}",
                            account,
                            _hub(item.day, item.node),
                            0.0,
                            item.max_buy_mwh,
                            item.buy_cost * at + _COMMITMENT_BIAS,
                        )
                    )
                if item.bid_tranches:
                    for t_idx, tr in enumerate(item.bid_tranches):
                        if tr.volume_mwh > 0:
                            arcs.append(
                                Arc(
                                    f"sell:{item.day}:{item.node}#t{t_idx}",
                                    _hub(item.day, item.node),
                                    "sink" if held_to is None else account,
                                    0.0,
                                    tr.volume_mwh,
                                    -(tr.price - item.fee_per_mwh) * at + _COMMITMENT_BIAS,
                                )
                            )
                elif item.max_sell_mwh > 0:
                    arcs.append(
                        Arc(
                            f"sell:{item.day}:{item.node}",
                            _hub(item.day, item.node),
                            "sink" if held_to is None else account,
                            0.0,
                            item.max_sell_mwh,
                            -item.sell_value * at + _COMMITMENT_BIAS,
                        )
                    )
                if held_to is not None:
                    sides = open_to.setdefault(held_to, [0.0, 0.0])
                    sides[0] += item.total_buy_mwh
                    sides[1] += item.total_sell_mwh
            for held_to, (buys, sells) in sorted(open_to.items()):
                limit = book.limits[held_to]
                bought = buys if limit.most_bought_mwh is None else limit.most_bought_mwh
                sold = sells if limit.most_sold_mwh is None else limit.most_sold_mwh
                if min(bought, buys) > _QUANTITY:
                    arcs.append(
                        Arc(
                            f"room:buy:{held_to}",
                            "source",
                            f"account:{held_to}",
                            0.0,
                            min(bought, buys),
                            0.0,
                        )
                    )
                if min(sold, sells) > _QUANTITY:
                    arcs.append(
                        Arc(
                            f"room:sell:{held_to}",
                            f"account:{held_to}",
                            "sink",
                            0.0,
                            min(sold, sells),
                            0.0,
                        )
                    )
        for item in book.links:
            if item.day not in wanted or (item.level == "capacity" and CAPACITY not in levers):
                continue
            upper = min(item.capacity_mwh, self._cap("link", item.link_id, item.day, skip))
            if upper <= 0:
                continue
            hubs.add((item.day, item.source))
            hubs.add((item.day, item.target))
            arcs.extend(
                self._bounded(
                    Arc(
                        _link_arc(item),
                        _hub(item.day, item.source),
                        _hub(item.day, item.target),
                        0.0,
                        upper,
                        item.cost_per_mwh * self.worth.get(item.day, 1.0)
                        + (_COMMITMENT_BIAS if item.level == "capacity" else 0.0),
                    ),
                    "link",
                    item.link_id,
                    item.day,
                )
            )
        for store in book.stores:
            if store.level == "capacity" and CAPACITY not in levers:
                continue
            arcs.append(
                Arc(
                    f"open:{store.store_id}",
                    "source",
                    _state(store, 0),
                    store.opening_mwh,
                    store.opening_mwh,
                    0.0,
                )
            )
            # Half the minimum gain counts on each MWh put in or taken out at the hub, half
            # on what the closing stock differs by from the stock kept: so a MWh through the
            # store counts it once, kept in, taken out, or both.
            half = store.minimum_gain_per_mwh / 2.0
            for index, day in enumerate(days):
                before = f"before:{store.store_id}:{index}"
                at = self.worth.get(day, 1.0)
                hubs.add((day, store.node))
                arcs.append(
                    Arc(
                        f"held:{day}:{store.store_id}",
                        _state(store, index),
                        before,
                        0.0,
                        store.maximum_mwh,
                        0.0,
                    )
                )
                if store.injection_limit_mwh > 0:
                    arcs.extend(
                        self._bounded(
                            Arc(
                                f"inject:{day}:{store.store_id}",
                                _hub(day, store.node),
                                before,
                                0.0,
                                store.injection_limit_mwh,
                                store.injection_cost_per_mwh * at + _COMMITMENT_BIAS + half,
                            ),
                            "injection",
                            store.store_id,
                            day,
                        )
                    )
                if store.withdrawal_limit_mwh > 0:
                    # The arc carries what leaves the stock; the limit and the cost are
                    # stated per MWh arriving at the hub.
                    kept = store.withdrawal_efficiency
                    arcs.extend(
                        self._bounded(
                            Arc(
                                f"withdraw:{day}:{store.store_id}",
                                before,
                                _hub(day, store.node),
                                0.0,
                                store.withdrawal_limit_mwh / kept,
                                (store.withdrawal_cost_per_mwh * at + _COMMITMENT_BIAS + half)
                                * kept,
                            ),
                            "withdrawal",
                            store.store_id,
                            day,
                            1.0 / kept,
                        )
                    )
                arcs.append(
                    Arc(
                        f"stock:{day}:{store.store_id}",
                        before,
                        _state(store, index + 1),
                        store.minimum_mwh,
                        store.limit(day),
                        store.holding_cost_per_mwh * at,
                    )
                )
            ending = -(store.closing_value_per_mwh or 0.0) * self.worth.get(
                days[-1] + timedelta(days=1), 1.0
            )
            if not half:
                arcs.append(
                    Arc(
                        f"close:{store.store_id}",
                        _state(store, len(days)),
                        "sink",
                        store.closing_minimum_mwh,
                        store.maximum_mwh,
                        ending,
                    )
                )
                continue
            kept_stock = self._stock_kept(store, days)
            arcs.append(
                Arc(
                    f"close:{store.store_id}",
                    _state(store, len(days)),
                    "sink",
                    store.closing_minimum_mwh,
                    kept_stock,
                    ending - half,
                )
            )
            if store.maximum_mwh - kept_stock > _QUANTITY:
                arcs.append(
                    Arc(
                        f"close:{store.store_id}{_ABOVE}",
                        _state(store, len(days)),
                        "sink",
                        0.0,
                        store.maximum_mwh - kept_stock,
                        ending + half,
                    )
                )
        if holds:
            arcs = self._held(arcs, holds)
        # Gas that arrives whatever is decided: every least take (a floor's included), the
        # stock the stores open with, and what a hold fixes.
        forced = sum(_forced(arcs).values())
        for (day, node), room in sorted(uncovered.items()):
            short_price = self.cash_out.get((day, node), (None, None))[1]
            if short_price is not None and room > _QUANTITY:
                # Firm gas the book does not cover is delivered all the same: the system
                # operator supplies it at the short cash-out price, dearer than the hub.
                arcs.append(
                    Arc(
                        f"cashshort:{day}:{node}",
                        "source",
                        _hub(day, node),
                        0.0,
                        room,
                        self.cash_planned[(day, node)][1] * self.worth.get(day, 1.0)
                        + _COMMITMENT_BIAS / 2,
                    )
                )
        if forced > _QUANTITY:
            # Gas that arrives whatever is decided can be left to cash-out where a long
            # price is given: on the gas day it stands at that hub, on its way from where it
            # was forced on the book (directly, out of a cargo's tank, over a route). Which
            # gas that is, the solve tracks (``_labels``): no gas the book chose to take, and
            # none it chose to keep in storage past a gas day it could have been left long.
            for day, node in sorted(hubs):
                long_price = self.cash_out.get((day, node), (None, None))[0]
                if long_price is not None:
                    arcs.append(
                        Arc(
                            f"cashlong:{day}:{node}",
                            _hub(day, node),
                            "sink",
                            0.0,
                            forced,
                            -self.cash_planned[(day, node)][0] * self.worth.get(day, 1.0)
                            + _COMMITMENT_BIAS / 2,
                        )
                    )
            # Gas that arrives whatever is decided always has somewhere to go: left long,
            # at no value, only where the level has no way at all to place it. Placing gas
            # comes before any price (unknown is not zero), so gas left unplaced is the
            # least the level cannot place, and no gas is taken to be left there.
            for day, node in sorted(hubs):
                arcs.append(
                    Arc(
                        f"unplaced:{day}:{node}",
                        _hub(day, node),
                        "sink",
                        0.0,
                        forced,
                        self.unplaced_price,
                    )
                )
        total = sum(arc.upper for arc in arcs if arc.source == "source")
        if total > 0:
            arcs.append(Arc("return", "sink", "source", 0.0, total, 0.0))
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


# ---------------------------------------------------------------------------------- solver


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


def _forced(arcs: Sequence[Arc]) -> dict[str, float]:
    """Per arc out of the source, the gas on it the book has to take whatever is decided.

    An arc's own least (an inflow's least take, a store's opening stock, a held quantity);
    into a floor's node, what its takes must add up to, or what each gas day's own least
    take asks of them where that is more.
    """

    forced = {
        arc.arc_id: arc.lower for arc in arcs if arc.source == "source" and arc.lower > _QUANTITY
    }
    into: dict[str, float] = {}
    out_of: dict[str, float] = {}
    for arc in arcs:
        if arc.source == "source" and arc.target.startswith("take:"):
            into[arc.target] = into.get(arc.target, 0.0) + arc.lower
        if arc.source.startswith("take:"):
            out_of[arc.source] = out_of.get(arc.source, 0.0) + arc.lower
    for node, least in sorted(out_of.items()):
        more = least - into.get(node, 0.0)
        for arc in sorted(arcs, key=lambda item: item.arc_id):
            if more <= _QUANTITY:
                break
            if arc.source == "source" and arc.target == node:
                added = min(arc.upper - forced.get(arc.arc_id, 0.0), more)
                if added > 0:
                    forced[arc.arc_id] = forced.get(arc.arc_id, 0.0) + added
                    more -= added
    return forced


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


_STORE_BOUNDS = (
    "a store's bounds cannot be met over the horizon (opening stock, limits and closing "
    "minimum do not fit together)"
)


# --------------------------------------------------------------------------------- helpers


def _hub(day: date, node: str) -> str:
    return f"hub:{day}:{node}"


def _state(store: Store, index: int) -> str:
    return f"state:{store.store_id}:{index}"


def _inflow_arc(item: Inflow) -> str:
    return f"in:{item.day}:{item.inflow_id}"


def _outflow_arc(item: Outflow, part: str) -> str:
    return f"out:{item.day}:{item.outflow_id}:{part}"


def _link_arc(item: Link) -> str:
    return f"link:{item.day}:{item.link_id}"


def _money(value: float) -> float:
    rounded = round(value, 2)
    return 0.0 if rounded == 0 else rounded


def _quantity(value: float) -> float:
    rounded = round(value, 6)
    return 0.0 if rounded == 0 else rounded


def _must_serve_price(book: Book) -> float:
    """A price per MWh above anything serving a firm delivery can cost, so a firm delivery
    with no recorded penalty is served ahead of every other use of the gas."""

    dearest_gas = max(
        [0.0]
        + [abs(item.cost_per_mwh) for item in book.inflows]
        + [abs(item.ask) + item.fee_per_mwh for item in book.markets]
        + [abs(item.short_price or 0.0) for item in book.cash_out]
    )
    dearest_use = max(
        [0.0]
        + [
            abs(item.value_per_mwh) + abs(item.shortfall_cost_per_mwh or 0.0)
            for item in book.outflows
        ]
        + [abs(item.bid) + item.fee_per_mwh for item in book.markets]
        + [abs(item.long_price or 0.0) for item in book.cash_out]
        + [abs(item.closing_value_per_mwh or 0.0) for item in book.stores]
    )
    by_day: dict[date, float] = {}
    for item in book.links:
        by_day[item.day] = by_day.get(item.day, 0.0) + abs(item.cost_per_mwh)
    moving = max(by_day.values(), default=0.0) * max(len(book.days), 1)
    keeping = sum(
        store.injection_cost_per_mwh
        + store.withdrawal_cost_per_mwh
        + store.holding_cost_per_mwh * len(book.days)
        for store in book.stores
    )
    return 10.0 * (dearest_gas + dearest_use + moving + keeping) + 1.0


def _runs(
    rows: Iterable[tuple[tuple, date, float, tuple]],
) -> list[tuple[tuple, date, date, float, tuple]]:
    """Merge rows of one key into runs of consecutive gas days at one quantity and price."""

    out: list[tuple[tuple, date, date, float, tuple]] = []
    for key, day, quantity, extra in sorted(rows, key=lambda row: (row[0], row[1])):
        if out:
            last_key, first, last, last_quantity, last_extra = out[-1]
            if (
                last_key == key
                and last + timedelta(days=1) == day
                and abs(last_quantity - quantity) < _QUANTITY
                and last_extra == extra
            ):
                out[-1] = (key, first, day, last_quantity, extra)
                continue
        out.append((key, day, day, quantity, extra))
    return out


def _span(first: date, last: date) -> int:
    return (last - first).days + 1


def _actions(rows: Sequence[tuple[str, str, str, date, float, float]]) -> tuple[Action, ...]:
    merged = _runs(
        ((kind, where, label), day, quantity, (round(price, 9),))
        for kind, where, label, day, quantity, price in rows
    )
    actions = []
    for (kind, where, label), first, last, quantity, (price,) in merged:
        sign = 1.0 if kind == "sell" else -1.0
        actions.append(
            Action(
                kind=kind,
                where=where,
                label=label,
                first_day=first,
                last_day=last,
                mwh_per_day=_quantity(quantity),
                price_per_mwh=price,
                amount=_money(sign * quantity * price * _span(first, last)),
            )
        )
    return tuple(actions)


def _storage_actions(rows: Sequence[tuple[str, str, date, float, float]]) -> tuple[Action, ...]:
    """Offered storage a plan uses: one action per store and run of gas days it holds gas."""

    actions: list[Action] = []
    run: list[tuple[str, str, date, float, float]] = []

    def close() -> None:
        if not run:
            return
        store_id, label, first, _held, price = run[0]
        actions.append(
            Action(
                kind="book_storage",
                where=store_id,
                label=label,
                first_day=first,
                last_day=run[-1][2],
                mwh_per_day=_quantity(max(row[3] for row in run)),
                price_per_mwh=round(price, 9),
                amount=_money(-sum(row[3] * row[4] for row in run)),
            )
        )
        run.clear()

    for row in sorted(rows, key=lambda item: (item[0], item[2])):
        if run and (run[-1][0] != row[0] or run[-1][2] + timedelta(days=1) != row[2]):
            close()
        run.append(row)
    close()
    return tuple(actions)


_ACTION_ORDER = {"buy": 0, "sell": 1, "book_capacity": 2, "book_storage": 3}


def _ordered(actions: Iterable[Action]) -> tuple[Action, ...]:
    return tuple(sorted(actions, key=lambda a: (a.first_day, _ACTION_ORDER[a.kind], a.where)))


def _shortfalls(
    rows: Sequence[tuple[str, str, date, float, float | None]],
) -> tuple[Shortfall, ...]:
    merged = _runs(
        ((outflow_id, label), day, quantity, (penalty,))
        for outflow_id, label, day, quantity, penalty in rows
    )
    return tuple(
        Shortfall(
            outflow_id=outflow_id,
            label=label,
            first_day=first,
            last_day=last,
            mwh_per_day=_quantity(quantity),
            penalty_per_mwh=penalty,
            amount=None if penalty is None else _money(-quantity * penalty * _span(first, last)),
        )
        for (outflow_id, label), first, last, quantity, (penalty,) in merged
    )


def _imbalances(rows: Sequence[tuple[str, str, date, float, float]]) -> tuple[Imbalance, ...]:
    merged = _runs(
        ((node, side), day, quantity, (price,)) for node, side, day, quantity, price in rows
    )
    return tuple(
        Imbalance(
            node=node,
            side=side,
            first_day=first,
            last_day=last,
            mwh_per_day=_quantity(quantity),
            price_per_mwh=price,
            amount=_money((1 if side == "long" else -1) * quantity * price * _span(first, last)),
        )
        for (node, side), first, last, quantity, (price,) in merged
    )


def _cash_out_prices(book: Book) -> dict[tuple[date, str], tuple[float | None, float | None]]:
    """Per gas day and node, the long and the short cash-out price the run plans at: as
    given, and always worse than the hub's own quote after its fee that gas day, so the hub
    is traded first."""

    quoted = {(item.day, item.node): item for item in book.markets}
    prices: dict[tuple[date, str], tuple[float | None, float | None]] = {}
    for item in book.cash_out:
        long_price, short_price = item.long_price, item.short_price
        market = quoted.get((item.day, item.node))
        if market is not None:
            if long_price is not None and long_price >= market.worst_sell_value:
                long_price = max(market.worst_sell_value - _CASH_OUT_STEP, 0.0)
            if short_price is not None and short_price <= market.worst_buy_cost:
                short_price = market.worst_buy_cost + _CASH_OUT_STEP
        prices[(item.day, item.node)] = (long_price, short_price)
    return prices


def _cash_out_planned(
    book: Book, settled: Mapping[tuple[date, str], tuple[float | None, float | None]]
) -> dict[tuple[date, str], tuple[float, float]]:
    """Per gas day and node, the long and the short price the run weighs an imbalance at.

    The settled price, held below the cheapest gas the book may leave that gas day when long
    (a take above its minimum, a hub's ask) and above the dearest use it need not serve when
    short (a delivery above its firm part, a hub's bid): an imbalance is then never worth
    making, only worth leaving where every other way is worse. A gas day's prices move
    together, so between two hubs the plan leaves an imbalance where it settles better. The
    plan's money counts the settled price.
    """

    cheapest: dict[date, float] = {}
    dearest: dict[date, float] = {}
    for item in book.inflows:
        # An inflow or outflow with no price is taken or delivered as scheduled: no choice.
        if item.priced and item.maximum_mwh > item.minimum_mwh:
            cost = item.cost_per_mwh
            cheapest[item.day] = min(cheapest.get(item.day, cost), cost)
    for item in book.outflows:
        if item.priced and item.maximum_mwh > item.firm_mwh:
            value = item.value_per_mwh
            dearest[item.day] = max(dearest.get(item.day, value), value)
    for item in book.markets:
        if item.total_buy_mwh > 0:
            cheapest[item.day] = min(cheapest.get(item.day, item.buy_cost), item.buy_cost)
        if item.total_sell_mwh > 0:
            dearest[item.day] = max(dearest.get(item.day, item.sell_value), item.sell_value)
    planned: dict[tuple[date, str], tuple[float, float]] = {}
    # A price that has to move is moved to within half a step past the figure it must clear,
    # in the order the prices settle in, and no further: between two hubs the plan leaves an
    # imbalance where it settles better (2026-12-14: moved each to the same figure, two
    # hubs' shorts were planned alike and the plan could go short at the dearer one), and a
    # price that need not move is weighed against storage and routes as it settles.
    by_day: dict[date, dict[str, tuple[float | None, float | None]]] = {}
    for (day, node), prices in settled.items():
        by_day.setdefault(day, {})[node] = prices
    for day, nodes in by_day.items():
        longs = {node: lp for node, (lp, _sp) in nodes.items() if lp is not None}
        shorts = {node: sp for node, (_lp, sp) in nodes.items() if sp is not None}
        if day in cheapest:
            longs = {
                node: max(-price, 0.0)
                for node, price in _past(
                    {node: -price for node, price in longs.items()},
                    -(cheapest[day] - _CASH_OUT_STEP),
                ).items()
            }
        if day in dearest:
            shorts = _past(shorts, dearest[day] + _CASH_OUT_STEP)
        for node in nodes:
            planned[(day, node)] = (longs.get(node, 0.0), shorts.get(node, 0.0))
    return planned


def _past(prices: Mapping[str, float], least: float) -> dict[str, float]:
    """``prices`` with every one below ``least`` raised to within half a cash-out step past
    it, in their own order, and below any price that was at ``least`` or above already."""

    low = {node: price for node, price in prices.items() if price < least}
    if not low:
        return dict(prices)
    above = min((price for price in prices.values() if price >= least), default=math.inf)
    room = (min(above, least + _CASH_OUT_STEP) - least) / 2.0
    lowest = min(low.values())
    span = least - lowest
    out = dict(prices)
    for node, price in low.items():
        out[node] = least + room * (price - lowest) / span
    return out


def _unplaced(rows: Sequence[tuple[str, date, float]]) -> tuple[Unplaced, ...]:
    merged = _runs(((node,), day, quantity, ()) for node, day, quantity in rows)
    return tuple(
        Unplaced(node, first, last, _quantity(quantity))
        for (node,), first, last, quantity, _extra in merged
    )


def _validate(book: Book) -> None:
    if not book.currency or not book.currency.strip():
        raise ValueError("the run needs the currency its money is in")
    if not book.days:
        raise ValueError("the run needs at least one gas day")
    if any(b - a != timedelta(days=1) for a, b in zip(book.days, book.days[1:], strict=False)):
        raise ValueError("gas days must be consecutive and in order")
    days = set(book.days)

    def number(value: float, name: str, *, negative: bool = False) -> None:
        if not isinstance(value, int | float) or not math.isfinite(value):
            raise ValueError(f"{name} must be a finite number")
        if not negative and value < 0:
            raise ValueError(f"{name} cannot be negative")

    def unique(keys: list, name: str) -> None:
        if len(set(keys)) != len(keys):
            raise ValueError(f"duplicate {name}")

    def named(value: str, name: str) -> None:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} cannot be empty")

    for item in book.inflows:
        named(item.inflow_id, "inflow id")
        named(item.node, "node")
        if item.kind not in INFLOW_KINDS:
            raise ValueError(f"unknown inflow kind: {item.kind}")
        if item.day not in days:
            raise ValueError(f"inflow {item.inflow_id}: gas day outside the horizon")
        number(item.maximum_mwh, f"inflow {item.inflow_id} maximum")
        number(item.minimum_mwh, f"inflow {item.inflow_id} minimum")
        number(item.cost_per_mwh, f"inflow {item.inflow_id} cost", negative=True)
        if item.minimum_mwh > item.maximum_mwh:
            raise ValueError(f"inflow {item.inflow_id}: minimum above maximum")
        if item.scheduled_mwh is not None:
            number(item.scheduled_mwh, f"inflow {item.inflow_id} scheduled take")
        number(item.minimum_gain_per_mwh, f"inflow {item.inflow_id} minimum gain")
    unique([(item.inflow_id, item.day) for item in book.inflows], "inflow on one gas day")
    for item in book.outflows:
        named(item.outflow_id, "outflow id")
        named(item.node, "node")
        if item.kind not in OUTFLOW_KINDS:
            raise ValueError(f"unknown outflow kind: {item.kind}")
        if item.day not in days:
            raise ValueError(f"outflow {item.outflow_id}: gas day outside the horizon")
        number(item.maximum_mwh, f"outflow {item.outflow_id} maximum")
        number(item.firm_mwh, f"outflow {item.outflow_id} firm quantity")
        number(item.value_per_mwh, f"outflow {item.outflow_id} value", negative=True)
        if item.shortfall_cost_per_mwh is not None:
            number(item.shortfall_cost_per_mwh, f"outflow {item.outflow_id} penalty")
        if item.firm_mwh > item.maximum_mwh:
            raise ValueError(f"outflow {item.outflow_id}: firm quantity above maximum")
    unique([(item.outflow_id, item.day) for item in book.outflows], "outflow on one gas day")
    for item in book.markets:
        named(item.node, "node")
        if item.day not in days:
            raise ValueError(f"market {item.node}: gas day outside the horizon")
        number(item.bid, f"market {item.node} bid", negative=True)
        number(item.ask, f"market {item.node} ask", negative=True)
        number(item.max_buy_mwh, f"market {item.node} buy limit")
        number(item.max_sell_mwh, f"market {item.node} sell limit")
        number(item.fee_per_mwh, f"market {item.node} fee to trade")
        if item.bid > item.ask:
            raise ValueError(f"market {item.node}: bid above ask")
        prev_bid = math.inf
        for tr in item.bid_tranches:
            number(tr.price, f"market {item.node} bid tranche price", negative=True)
            number(tr.volume_mwh, f"market {item.node} bid tranche volume")
            if tr.price > prev_bid:
                raise ValueError(f"market {item.node}: bid_tranches must descend in price")
            prev_bid = tr.price
        prev_ask = -math.inf
        for tr in item.ask_tranches:
            number(tr.price, f"market {item.node} ask tranche price", negative=True)
            number(tr.volume_mwh, f"market {item.node} ask tranche volume")
            if tr.price < prev_ask:
                raise ValueError(f"market {item.node}: ask_tranches must ascend in price")
            prev_ask = tr.price
        top_bid = item.bid_tranches[0].price if item.bid_tranches else item.bid
        top_ask = item.ask_tranches[0].price if item.ask_tranches else item.ask
        if top_bid > top_ask:
            raise ValueError(f"market {item.node}: top bid tranche above top ask tranche")
    unique([(item.node, item.day) for item in book.markets], "market on one gas day")
    for item in book.cash_out:
        named(item.node, "node")
        if item.day not in days:
            raise ValueError(f"cash-out {item.node}: gas day outside the horizon")
        if item.long_price is not None:
            number(item.long_price, f"cash-out {item.node} long price")
        if item.short_price is not None:
            number(item.short_price, f"cash-out {item.node} short price")
        if (
            item.long_price is not None
            and item.short_price is not None
            and item.long_price > item.short_price
        ):
            raise ValueError(f"cash-out {item.node}: long price above short price")
    unique([(item.node, item.day) for item in book.cash_out], "cash-out on one gas day")
    for item in book.links:
        named(item.link_id, "link id")
        named(item.source, "node")
        named(item.target, "node")
        if item.level not in ("held", "capacity"):
            raise ValueError(f"unknown link level: {item.level}")
        if item.source == item.target:
            raise ValueError(f"link {item.link_id}: source and target are the same node")
        if item.day not in days:
            raise ValueError(f"link {item.link_id}: gas day outside the horizon")
        number(item.capacity_mwh, f"link {item.link_id} capacity")
        number(item.cost_per_mwh, f"link {item.link_id} cost")
    unique([(item.link_id, item.day) for item in book.links], "link on one gas day")
    for store in book.stores:
        named(store.store_id, "store id")
        named(store.node, "node")
        for value, name in (
            (store.opening_mwh, "opening stock"),
            (store.maximum_mwh, "maximum"),
            (store.minimum_mwh, "minimum"),
            (store.injection_limit_mwh, "injection limit"),
            (store.withdrawal_limit_mwh, "withdrawal limit"),
            (store.injection_cost_per_mwh, "injection cost"),
            (store.withdrawal_cost_per_mwh, "withdrawal cost"),
            (store.closing_minimum_mwh, "closing minimum"),
        ):
            number(value, f"store {store.store_id} {name}")
        for value, name in (
            (store.injection_efficiency, "injection efficiency"),
            (store.withdrawal_efficiency, "withdrawal efficiency"),
        ):
            if not (math.isfinite(value) and 0.0 < value <= 1.0):
                raise ValueError(f"store {store.store_id} {name} must be above 0 and at most 1")
        if store.closing_value_per_mwh is not None:
            number(
                store.closing_value_per_mwh, f"store {store.store_id} closing value", negative=True
            )
        if not store.minimum_mwh <= store.opening_mwh <= store.maximum_mwh:
            raise ValueError(f"store {store.store_id}: opening stock outside its bounds")
        if not store.minimum_mwh <= store.closing_minimum_mwh <= store.maximum_mwh:
            raise ValueError(f"store {store.store_id}: closing minimum outside its bounds")
        number(store.holding_cost_per_mwh, f"store {store.store_id} holding cost")
        number(store.minimum_gain_per_mwh, f"store {store.store_id} minimum gain")
        if store.level not in ("held", "capacity"):
            raise ValueError(f"unknown store level: {store.level}")
        unique([day for day, _most in store.stock_limits], f"store {store.store_id} limit day")
        for day, most in store.stock_limits:
            if day not in days:
                raise ValueError(f"store {store.store_id}: limit outside the horizon")
            number(most, f"store {store.store_id} limit")
            if most < store.minimum_mwh:
                raise ValueError(f"store {store.store_id}: a day's limit is below its minimum")
        if store.limit(book.days[-1]) < store.closing_minimum_mwh:
            raise ValueError(f"store {store.store_id}: closing minimum above the last limit")
        if store.level == "capacity" and (
            store.opening_mwh > 0 or store.minimum_mwh > 0 or store.closing_minimum_mwh > 0
        ):
            raise ValueError(f"store {store.store_id}: storage on offer starts and ends empty")
        if store.ratchet_segments:
            if len(store.ratchet_segments) < 2:
                raise ValueError(
                    f"store {store.store_id}: ratchet_segments needs at least two breakpoints"
                )
            prev_inv = -math.inf
            for seg in store.ratchet_segments:
                number(seg.inventory_mwh, f"store {store.store_id} ratchet inventory")
                number(seg.max_injection_mwh, f"store {store.store_id} ratchet max injection")
                number(seg.max_withdrawal_mwh, f"store {store.store_id} ratchet max withdrawal")
                if seg.inventory_mwh <= prev_inv:
                    raise ValueError(
                        f"store {store.store_id}: ratchet_segments inventory must strictly ascend"
                    )
                prev_inv = seg.inventory_mwh
    unique([store.store_id for store in book.stores], "store")
    known = {
        "inflow": {item.inflow_id for item in book.inflows},
        "outflow": {item.outflow_id for item in book.outflows},
        "link": {item.link_id for item in book.links},
    }
    stores = {store.store_id for store in book.stores}
    for item in book.bounds:
        if item.target not in BOUND_TARGETS:
            raise ValueError(f"unknown bound target: {item.target}")
        if item.target_id not in (known["link"] if item.target == "link" else stores):
            raise ValueError(f"bound: no {item.target} {item.target_id}")
        if item.day not in days:
            raise ValueError(f"bound {item.target_id}: gas day outside the horizon")
        number(item.minimum_mwh, f"bound {item.target_id} minimum")
        if item.maximum_mwh is not None:
            number(item.maximum_mwh, f"bound {item.target_id} maximum")
            if item.minimum_mwh > item.maximum_mwh:
                raise ValueError(f"bound {item.target_id}: minimum above maximum")
    unique(
        [(item.target, item.target_id, item.day) for item in book.bounds],
        "bound on one gas day",
    )
    for item in book.limits:
        named(item.node, "node")
        if item.last_day < item.first_day:
            raise ValueError(f"limit at {item.node}: ends before it starts")
        for most, side in ((item.most_bought_mwh, "bought"), (item.most_sold_mwh, "sold")):
            if most is not None:
                number(most, f"limit at {item.node} most {side}")
    unique(
        [
            (item.node, day)
            for item in book.limits
            for day in days
            if item.first_day <= day <= item.last_day
        ],
        "limit at a node on one gas day",
    )
    for item in book.floors:
        named(item.inflow_id, "floor inflow")
        if item.last_day < item.first_day:
            raise ValueError(f"floor under {item.inflow_id}: ends before it starts")
        number(item.per_day_mwh, f"floor under {item.inflow_id} per day")
        number(item.carried_mwh, f"floor under {item.inflow_id} carried", negative=True)
        gains = {
            _take_gain(take)
            for take in book.inflows
            if take.inflow_id == item.inflow_id
            and item.first_day <= take.day <= item.last_day
            and take.priced
            and take.scheduled_mwh is not None
        }
        if len(gains) > 1:
            raise ValueError(f"floor under {item.inflow_id}: its takes carry one minimum gain")
    unique(
        [
            (item.inflow_id, day)
            for item in book.floors
            for day in days
            if item.first_day <= day <= item.last_day
        ],
        "floor under an inflow on one gas day",
    )
    for item in book.worth:
        if item.day not in days and item.day != book.days[-1] + timedelta(days=1):
            raise ValueError(f"worth: {item.day} is no gas day of the run, nor the day after")
        number(item.factor, f"worth of {item.day}")
        if item.factor <= 0:
            raise ValueError(f"worth of {item.day} must be above zero")
    unique([item.day for item in book.worth], "worth of one gas day")
    for item in book.restrictions:
        named(item.restriction_id, "restriction id")
        if item.target not in RESTRICTION_TARGETS:
            raise ValueError(f"unknown restriction target: {item.target}")
        if item.target_id not in known[item.target]:
            raise ValueError(
                f"restriction {item.restriction_id}: no {item.target} {item.target_id}"
            )
        if item.last_day < item.first_day:
            raise ValueError(f"restriction {item.restriction_id}: ends before it starts")
        number(item.maximum_mwh, f"restriction {item.restriction_id} maximum")
    unique(
        [
            (item.restriction_id, item.target, item.target_id, item.first_day)
            for item in book.restrictions
        ],
        "restriction part",
    )


def _constraints(restrictions: Sequence[Restriction]) -> list[Restriction]:
    """One part of each constraint, by id: the part that names it (label, kind)."""

    first: dict[str, Restriction] = {}
    for item in sorted(
        restrictions,
        key=lambda item: (item.restriction_id, item.first_day, item.target, item.target_id),
    ):
        first.setdefault(item.restriction_id, item)
    return list(first.values())


def result_dict(result: Result) -> dict[str, Any]:
    """The result as plain JSON values (dates as ISO text), for storing and for the API."""

    def plain(value: Any) -> Any:
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, tuple | list):
            return [plain(item) for item in value]
        if hasattr(value, "__dataclass_fields__"):
            data = {name: plain(getattr(value, name)) for name in value.__dataclass_fields__}
            if isinstance(value, Money):
                data["value"] = value.value
            return data
        return value

    return plain(result)
