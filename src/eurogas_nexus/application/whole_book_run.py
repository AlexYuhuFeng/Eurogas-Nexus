"""The whole book re-planned when a constraint changes (WB-1).

Reads what the firm holds over the two weeks of gas days ahead (``HORIZON_DAYS``) into one
run of ``optimization/whole_book.py`` and keeps the result. Today and tomorrow are the gas
days the desk nominates and can trade as single days (``SCHEDULED_DAYS``); a later gas day
has no schedule yet, so it is planned from the contracts, cargoes and deliveries recorded for
it, at the price of the shortest product quoted that delivers it (the weekend, else the
balance of month, else the month) where it has none of its own, and what holds on several gas
days is said once for the span:

* every line of the gas days (``application/gas_day``: contracts, trades, cargo send-out,
  scheduled offtake and storage moves, every book) as gas in or gas out at its hub, at the
  quantity the line states. A contract's outage cap is not applied to the line: the line
  enters at its contract quantity and the outage is a restriction on it, so the run states
  what the outage costs;
* firm deliveries and pipeline supplies recorded for a book (``lng_delivery_obligations``,
  ``pipeline_supplies``, with their curtailed days), unless a contract line already carries
  them;
* a market at each hub of the book on each gas day: the bid and the ask of the valuation
  snapshot (the gas day's price, else the weekend's or balance of month's that delivers it,
  else the month's, said so), tradable to the depth the quote states for the gas day
  (``feed.TRADABLE_DEPTH_KEYS``; said so, and a simulated quote's named as the demo
  market's), else to the size it shows at the best price, else to the book's own volume that
  day (an assumption, named). A purchase and a
  sale also count the fee to trade held in the approved assumption set (``trading.fee``:
  exchange, clearing and broker fees per MWh); a hub with none held is traded at its quote
  and named;
* what money costs over the wait for a payment: what a gas day settles is taken as paid on
  the 20th of the month after it, so where the plan's gas days, or the stock it leaves at the
  end, fall in two delivery months the later month's money counts for less, by the
  organisation's approved financing rate (``financing.rate``) over the days between the two
  payment dates. Gas bought for one month and kept for the next has to earn that wait. With
  no rate approved the money counts in full and the plan says so; a plan inside one delivery
  month is not touched;
* what a right the desk could keep for later has to earn before the plan uses it: held
  storage, a contract's swing and its take-or-pay room are used only where a MWh earns more
  than the organisation's approved minimum gain (``flexibility.minimum_gain``), counted
  once on a MWh that goes into storage and comes out again or moves from one gas day to
  another under a contract. What it comes to is counted against the plan, so every figure a
  step shows is what is left after it. With none approved nothing is counted and the plan
  says so;
* routes on capacity the firm holds (``route_candidates`` with booked capacity) at what
  flowing costs a holder, and daily capacity that would have to be booked between the book's
  hubs at the public tariff (``application/route_tariff_cost``);
* storage the firm holds (``storage_facility_masters``) with its recorded stock level
  (``storage_inventory_observations``): the run sets its injections and withdrawals itself,
  within the facility's limits, fees and losses. A facility with no stock level recorded is
  named and not planned. Stock left at the end is valued at the hub's price for the first gas
  day after the plan; with no such price the plan leaves at least today's stock in it;
* a tender contract's daily swing (``upstream-tender`` terms: least and most a day): the
  take is the run's choice between the two and stays where it is scheduled unless moving it
  pays. Today's take stays as scheduled under day-ahead nomination, and moves only for the
  hours still to come otherwise;
* the share of its quantity a tender obliges the firm to lift over its period
  (``offtake_obligation_pct``): held over the plan's gas days together, so a take may dip on
  one gas day and be made up on another. What the period's earlier gas days lifted less or
  more than the share comes from the delivery record (``contract_daily_deliveries``) and is
  spread evenly over the rest of the period; where that record is not whole the share is
  counted from the plan's first gas day, and said. An outage the contract excuses relieves
  the share. No shortfall charge is recorded, so none is priced: the share is kept as far as
  the gas days can carry it;
* the hours left in today's gas day: a held route's flow, a terminal's send-out and a hub
  storage's moves keep the part of their schedule that has flowed (a schedule is taken as
  flat over the gas day) and move for the hours a re-nomination handed in now still
  changes; capacity and send-out on offer today are planned for those hours only;
* outages (REMIT) at a contract's source, at a pipeline supply and at a point of a route,
  each as a restriction;
* the traders' mandates (``trader_mandates``, kept by risk in the system of record): a hub
  trade is planned on a gas day only where a mandate in force allows physical gas there, and
  what a plan buys and sells at a hub over a delivery month stays inside the room the
  mandates' monthly size leaves (``application/whole_book_limits``). A hub where a book under
  no mandate has lines is not held, and the book is named; with no mandate on record nothing
  is held, and the plan says so. A mandate's hedge band is not a limit of the plan;
* a contract's recorded terms for ending it early (``ending_*`` in its typed terms: notice in
  days, a lump sum, an amount per MWh not taken): the book is planned once more without the
  contract from the gas day its notice runs out, and what that is worth is kept beside the
  best plan (``endings``): that plan against the best one, the rest of the term after the
  plan's last gas day at the hub's month prices, less the fee. It is never a step of a plan:
  ending a contract cannot be taken back and rests on prices beyond the plan. A contract
  with no such terms recorded, or with no end date to value to, is named and not valued;
* a cargo at an LNG terminal whose slot has its terms recorded (``lng_slot_terms``: gas days
  of send-out and the storage right): the cargo lands in the slot's tank on the gas day the
  cargo plan berths it, and when it is sent out is the run's choice, within the slot's daily
  send-out right and its storage right day by day. Extra send-out and extra storage on offer
  at the terminal (``lng_capacity_offers``) can be booked, at their price, in the plans that
  book capacity. An outage at the terminal caps its send-out. Gas the terminal cannot house
  or send out is left with no place there, and said so. A slot with no terms recorded is
  named and its send-out stays as the cargo plan has it;
* what a cargo still to berth costs, where a cargo contract (a Confirmation Notice) names
  it: the contract's price by its own formula on the energy it is paid on (unloaded for a DES
  cargo, loaded for an FOB cargo) and the terminal's regas charge for the cargo, per MWh the
  cargo sends out. It is the same whenever the gas is sent out and changes no choice; it is
  there so that a what-if on the cargo counts the cost saved beside the gas lost. The
  contract's own daily line is the same gas as the cargo's send-out and is left out. A cargo
  no contract names, a price that cannot be read and a cargo that has berthed are named and
  not costed.

A scheduled import and export that pair up on a held route are the plan the run replaces: they
are left out of the fixed lines and the run sets the route's flow itself. So are the scheduled
injections and withdrawals at a hub where exactly one planned facility stands.

Money is in EUR. A line whose price is not known in EUR (an index price, a prompt trade, a
scheduled offtake) is taken as scheduled and named, never priced (AGENTS rule 19).

The outbox consumer ``whole_book`` re-runs the book once per batch of changed inputs: an
outage, a contract, a cargo, capacity, a tariff, an assumption, a price, or the book's own
lines (``book.changed``, published by the event capture when any line of the horizon
differs, so a captured or cancelled deal, an import or a re-nomination is a trigger too). A
run row is kept (``optimization_runs``, type ``whole_book``) when the best plan or the
constraints in force changed; the trader is told then, once per plan, and not again within
:data:`COOLDOWN` when only prices moved. No model is called anywhere on this path.

What the trader is told leads with the steps to take now (``application/whole_book_steps``):
the best plan's differences from what the book holds or has scheduled on the gas days that
have a schedule, each with what leaving it out would cost and the limit it stands at, then
what the plan books ahead. Against the plan last told, only the new and the changed steps are
listed, the others are counted and the steps that plan asked for and this one does not are
named. The steps of later gas days are counted: they are in the plan kept with the run.

Nothing is traded, booked or nominated (AGENTS rule 8): every step of a plan is a person's.
"""

from __future__ import annotations

import hashlib
import json
import time as _time
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from typing import Any
from uuid import uuid4

from eurogas_nexus.optimization.whole_book import (
    Book,
    Bound,
    BudgetSpent,
    CashOut,
    Inflow,
    Link,
    Market,
    NotSolved,
    Outflow,
    Plan,
    Restriction,
    Result,
    Store,
    TakeFloor,
    Worth,
    deadline,
    floor_owed,
    optimise,
    result_dict,
)

CONSUMER_NAME = "whole_book"
OPTIMIZATION_TYPE = "whole_book"
CURRENCY = "EUR"
#: The gas days one run plans, today's first: the two weeks ahead, the window the desk already
#: reads outages over. A cargo that slips or an outage notified for next week changes the plan
#: the moment it is known.
HORIZON_DAYS = 14
#: Today's gas day and tomorrow's have a schedule and a price of their own (within-day,
#: day-ahead). Later gas days have neither yet: they are planned from what is recorded for
#: them, at the weekend's, the balance of month's or the month's price where no price of their
#: own is held, and the run says so.
SCHEDULED_DAYS = 2
#: A plan that changed only because prices moved is not told again within this.
COOLDOWN = timedelta(minutes=30)

PRICE_EVENTS = frozenset({"price.updated", "fx.updated"})
ACCEPTED = PRICE_EVENTS | frozenset(
    {
        "outage.published",
        "contract.changed",
        "cargo.changed",
        "book.changed",
        "capacity.changed",
        "tariff.changed",
        "assumption.changed",
    }
)

BOOK_EVENT_SOURCE = "desk-book"
BOOK_EVENT_SUBJECT = "book:gas-days"

_IN, _OUT = "in", "out"
#: Schedule lines that are a flow over a route, not gas entering or leaving the book.
_ROUTE_KINDS = {"import": _IN, "export": _OUT}
_INFLOW_KIND = {
    "supply": "contract",
    "upstream": "contract",
    "purchase": "purchase",
    "storage_withdrawal": "storage",
    "import": "pipeline",
}
_OUTFLOW_KIND = {
    "sale": "sale",
    "storage_injection": "storage",
    "customer_offtake": "obligation",
    "export": "obligation",
}
_PAIRED = 1.0  # MWh: an import and an export this close are one scheduled route flow
#: Schedule lines that are a move in or out of storage: the store's side of the move.
_STORE_MOVES = {"storage_injection": "injection_mwh", "storage_withdrawal": "withdrawal_mwh"}
#: The currency the storage register states its fees in (its columns are named so).
_STORE_FEE_CURRENCY = "GBP"
#: The approved assumption that holds what trading one MWh at a hub costs in fees.
TRADE_FEE_KEY = "trading.fee"
#: The approved assumption that holds what money costs the organisation, in % a year.
FINANCING_KEY = "financing.rate"
#: The firm's approved carbon price (EUR a tonne of CO2).
CARBON_KEY = "carbon.eua_price"
#: The approved assumption that holds what using a right the book could keep for later
#: (held storage, a contract's swing, take-or-pay room) has to earn first, per MWh.
MINIMUM_GAIN_KEY = "flexibility.minimum_gain"
_GJ_PER_MWH = 3.6
_MOVED = 0.5  # MWh: a planned quantity this close to the scheduled one is the same
#: Contracts valued as ended in one run (each is one more plan of the book).
MAX_ENDINGS = 6
#: Terminal offers the run can book; the other kinds stay with the cargo's own options.
_TERMINAL_OFFERS = ("send_out", "storage")


def _aware(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _digest(document: Any) -> str:
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:24]


# ------------------------------------------------------------------------------ the book read


@dataclass(frozen=True, slots=True)
class Endable:
    """A contract the firm may end early, and what that is worth outside the plan's days.

    ``after_plan`` is what ending is worth after the plan's last gas day: the rest of the
    term at the hub's month prices against the contract's price, positive when the contract
    costs more than the hub pays. ``drop`` names the book's lines that go with it:
    ``(side, flow id, gas day)``.
    """

    contract_id: str
    label: str
    first_day: date
    last_day: date
    notice_days: int
    mwh: float
    fee: float
    after_plan: float
    drop: tuple[tuple[str, str, date], ...] = ()


@dataclass
class Composed:
    """One run's input and what was said about it."""

    book: Book
    today: date
    #: Book ids with a line in the run (who may read the stored run).
    books: tuple[str, ...] = ()
    #: What the run assumed where the store holds no figure.
    assumptions: list[str] = field(default_factory=list)
    #: What the book holds that this run does not plan, and why.
    left_out: list[str] = field(default_factory=list)
    #: Scheduled route flows the run sets itself: ``{"route", "day", "mwh"}``.
    replaced: list[dict[str, Any]] = field(default_factory=list)
    #: Per restriction id: where the constraint was read.
    restriction_sources: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: Per market ``hub:day``: the price basis (``gas day`` or ``month``).
    market_basis: dict[str, str] = field(default_factory=dict)
    #: Markets (``hub:day``) whose quote holds no depth: the trade there is planned up to
    #: the book's own volume.
    depth_not_held: tuple[str, ...] = ()
    #: Sides of markets (``hub:day:bid``, ``hub:day:ask``) traded up to the depth the quote
    #: states for the gas day (``feed.TRADABLE_DEPTH_KEYS``) rather than its size at the touch.
    depth_stated: tuple[str, ...] = ()
    #: Held routes (link ids) with no flow charge held for every point.
    flow_charge_not_held: tuple[str, ...] = ()
    #: Scheduled storage moves the run sets itself:
    #: ``{"store", "label", "day", "injection_mwh", "withdrawal_mwh"}``.
    storage_scheduled: list[dict[str, Any]] = field(default_factory=list)
    #: Contracts with recorded terms for ending them early that could be valued.
    endable: tuple[Endable, ...] = ()
    #: LNG terminals the run plans: ``{"node", "label", "hub", "slots", "links", "stores",
    #: "scheduled"}`` (the send-out the cargo plan has, MWh by gas day).
    terminals: list[dict[str, Any]] = field(default_factory=list)
    #: The organisation's access list as the plan used it: ``{"limited", "not_recorded"}``,
    #: the kinds (hub, tso, terminal) the plan is limited by and those with no row held.
    access: dict[str, list[str]] = field(default_factory=dict)
    #: Per node and gas day (``node:day``) of the gas days that have a schedule, the
    #: cut-offs still ahead at the node's hub: ``{"next", "last"}``, each ``{"at_utc", "key",
    #: "name", "basis", "source"}`` as Gas days shows it. A gas day with none ahead has no
    #: entry.
    cutoffs: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: Paper hedges over the plan's gas days (a cash-settled swap, a hedge recorded against a
    #: cargo): ``{"reference", "kind", "label", "hub", "first_day", "last_day", "mwh_per_day",
    #: "book_id"}``. A booked hub trade delivers gas and is a line of the plan instead.
    paper: list[dict[str, Any]] = field(default_factory=list)
    #: Lines priced at a hub index not published yet: ``{"side", "flow", "day", "hub",
    #: "weight"}`` (``side`` ``in`` or ``out``).
    indexed: list[dict[str, Any]] = field(default_factory=list)
    #: Per hub, what an imbalance is settled at over the day's price: ``{"hub", "basis"
    #: ("published" or "assumption"), "source", "currency", "short_premium",
    #: "long_discount"}`` in the hub's own currency per MWh.
    cash_out: list[dict[str, Any]] = field(default_factory=list)
    #: Per hub the plan trades at with a fee held, the fee to trade counted: ``{"hub",
    #: "source", "currency", "fee"}`` in the fee's own currency per MWh.
    trade_fees: list[dict[str, Any]] = field(default_factory=list)
    #: Where the plan's money falls on more than one payment date and a financing rate is
    #: approved, what the later money counts for: ``{"rate_pct", "source", "first_paid_on",
    #: "later": [{"paid_on", "days_later", "worth", "gas_days" (first and last, or none),
    #: "closing_stock"}]}``.
    financing: dict[str, Any] = field(default_factory=dict)
    #: Where the book holds storage or a take that is a choice and a minimum gain above zero
    #: is approved, what using them has to earn first: ``{"per_mwh" (in the plan's
    #: currency), "value", "currency" (as approved), "source"}``.
    minimum_gain: dict[str, Any] = field(default_factory=dict)
    reader: Any = None

    @property
    def empty(self) -> bool:
        return not self.book.inflows and not self.book.outflows and not self.terminals


def _span(first: date, last: date) -> str:
    if first == last:
        return f"{first:%d %b}"
    return f"{first:%d %b} to {last:%d %b}"


def _day_spans(days: Iterable[date]) -> str:
    """Gas days in words: ``18 Nov``, ``18 Nov to 30 Nov``, ``17 Nov, 19 Nov to 21 Nov``."""

    spans: list[list[date]] = []
    for day in sorted(set(days)):
        if spans and day == spans[-1][1] + timedelta(days=1):
            spans[-1][1] = day
        else:
            spans.append([day, day])
    return ", ".join(_span(first, last) for first, last in spans)


class _Notes:
    """Sentences said once each, in the order first said.

    A sentence that holds on several gas days is said once, for the days it holds on.
    """

    def __init__(self) -> None:
        self._seen: dict[str, list[date] | None] = {}

    def add(self, text: str) -> None:
        self._seen.setdefault(text, None)

    def on(self, text: str, day: date) -> None:
        """Say ``text`` for one gas day; ``{days}`` in it becomes every day it was said on."""

        days = self._seen.setdefault(text, [])
        if days is not None and day not in days:
            days.append(day)

    def items(self) -> list[str]:
        return [
            text if days is None else text.replace("{days}", _day_spans(days))
            for text, days in self._seen.items()
        ]


def _lines(view, days: Iterable[date]):
    """Every desk line of the horizon: ``(day, line)``, another owner's gas left out."""

    for day in days:
        for hub in sorted(view.balances.get(day, {})):
            for line in view.balances[day][hub].lines:
                if line.owner or line.mwh <= 0:
                    continue
                yield day, line


def _leg_prices(inputs) -> dict[str, list]:
    legs: dict[str, list] = defaultdict(list)
    for leg in inputs.legs:
        if leg.from_cargo or not leg.reference:
            continue
        trade = leg.kind == "financial" or leg.source in {"trade", "capture"}
        legs[f"{'trade' if trade else 'contract'}:{leg.reference}"].append(leg)
    return legs


#: What priced a hub's gas day in a plan (``price_basis`` of a step), narrowest first: its
#: own quote, the weekend strip, the balance of month, the calendar month (``_Money``).
PRICE_BASES = ("gas day", "weekend", "balance of month", "month")


def _wider(*bases: str) -> str:
    """The widest product among the bases of one figure (its bid and its ask)."""

    return max(bases, key=lambda basis: PRICE_BASES.index(basis) if basis in PRICE_BASES else 0)


def _no_own_price(bases: set[str], month_in_delivery: bool) -> str:
    """The assumption a plan states for gas days priced from a wider product than their own."""

    if bases == {"month"}:
        said = "A gas day with no price of its own is planned at the month's price."
    else:
        names = {"weekend": "the weekend", "balance of month": "the balance of the month",
                 "month": "the month"}
        said = (
            "A gas day with no price of its own is planned at the price of the shortest "
            "product quoted that delivers it ("
            + ", else ".join(names[item] for item in PRICE_BASES if item in bases)
            + "), one price for each of its gas days."
        )
    if month_in_delivery:
        said += " A month already in delivery no longer trades: its price is its last close."
    return said


def _stated_depth_said(simulated: set[bool]) -> str:
    """The assumption a plan states where a quote's stated tradable depth caps a hub trade."""

    said = (
        "Where a quote states what can be traded over the gas day at about its price, a hub "
        "trade is planned up to that depth at the quoted price, not only the size shown at "
        "the best price"
    )
    if simulated == {True}:
        return said + "; the simulated quotes' depth is the demo market's stated depth by hub "\
            "and product, not a venue's."
    if True in simulated:
        return said + "; a simulated quote's depth is the demo market's stated depth by hub "\
            "and product, not a venue's."
    return said + "."


class _Money:
    """Prices and FX of one run, read from the valuation snapshot."""

    def __init__(self, reader) -> None:
        from eurogas_nexus.domain.valuation.periods import DeliveryPeriod

        self._reader = reader
        self._period = DeliveryPeriod
        self._rates: dict[tuple[str, date], float | None] = {}
        #: Per ``(hub, gas day, side)`` whose depth is the quote's stated tradable depth for the
        #: gas day (``feed.TRADABLE_DEPTH_KEYS``), not the size at the touch: whether the quote
        #: stating it is simulated.
        self.stated_depth: dict[tuple[str, date, str], bool] = {}

    def rate(self, currency: str, day: date) -> float | None:
        """EUR per one unit of ``currency`` for the gas day, or ``None`` when not held."""

        currency = (currency or "").upper()
        if currency == CURRENCY:
            return 1.0
        key = (currency, day)
        if key not in self._rates:
            item = self._reader.fx(currency, CURRENCY, self._period.gas_day(day))
            self._rates[key] = None if item.value is None else float(item.value)
        return self._rates[key]

    def _priced(self, hub: str, day: date, side: str):
        """``(input, basis)``: the price of the most specific product held that delivers the
        gas day, as a desk trades it (owner, 2026-12-13).

        The gas day's own quote (within-day, day-ahead, a gas-day quote); else the narrowest
        strip that delivers it, the weekend before the balance of month, at the strip's one
        price; else the calendar month's price (for a month already in delivery, its last
        close). ``basis`` is one of :data:`PRICE_BASES`.
        """

        item = self._reader.price(hub, self._period.gas_day(day), side)
        if item.value is not None:
            return item, "gas day"
        item = self._reader.strip_price(hub, day, side)
        if item.value is not None:
            return item, str((item.detail or {}).get("strip") or "month")
        return self._reader.price(hub, self._period.month(day.year, day.month), side), "month"

    def quote(self, hub: str, day: date, side: str) -> tuple[float | None, float | None, str]:
        """``(EUR per MWh, depth in MWh, basis)`` of one side at a hub for a gas day.

        The depth is the tradable depth the quote states for a gas day where it holds one
        (``feed.TRADABLE_DEPTH_KEYS``, noted in :attr:`stated_depth`), else its stated quantity
        a gas day; a strip's or a month's as a gas day's (every intake stores a quote's quantity
        per gas day).
        """

        item, basis = self._priced(hub, day, side)
        if item.value is None or not item.currency:
            return None, None, basis
        rate = self.rate(item.currency, day)
        if rate is None:
            return None, None, basis
        depth = (item.detail or {}).get("depth_mwh")
        held = float(depth) if isinstance(depth, int | float) and depth > 0 else None
        if held is not None and (item.detail or {}).get("depth_basis") == "stated tradable depth":
            self.stated_depth[(hub, day, side)] = item.input_class == "simulated"
        return float(item.value) * rate, held, basis

    def carbon(self) -> tuple[float, str] | None:
        """EUR per tonne of CO2 and where it was read, or ``None`` when none is approved.

        The firm's approved carbon price. The price book the snapshot reads holds energy
        prices only, so an EU allowance settlement the firm holds is not read here, and no
        standard figure ever stands in for it.
        """

        approved = self._reader.assumption(CARBON_KEY)
        if not approved.held or approved.value is None:
            return None
        detail = approved.detail or {}
        name, version = detail.get("set_name"), detail.get("version")
        said = "the approved carbon price" + (f" ({name} v{version})" if name and version else "")
        return float(approved.value), said

    def day_mid(self, hub: str, day: date) -> tuple[float, str, str] | None:
        """The middle of a hub's bid and ask for a gas day: ``(per MWh, currency, basis)``.

        The gas day's own bid and ask where both are held, else the narrowest strip's that
        delivers it (weekend, balance of month), else the month's (as the plan trades that
        day); ``None`` when none is held.
        """

        readers = (
            lambda side: self._reader.price(hub, self._period.gas_day(day), side),
            lambda side: self._reader.strip_price(hub, day, side),
            lambda side: self._reader.price(hub, self._period.month(day.year, day.month), side),
        )
        for read, basis in zip(readers, ("gas day", None, "month"), strict=True):
            sides = [read(side) for side in ("bid", "ask")]
            if any(item.value is None or not item.currency for item in sides):
                continue
            if sides[0].currency != sides[1].currency:
                continue
            if basis is None:
                kinds = {(item.detail or {}).get("strip") for item in sides}
                windows = {
                    ((item.detail or {}).get("window_start"), (item.detail or {}).get("window_end"))
                    for item in sides
                }
                if len(windows) != 1:
                    continue  # bid and ask of two strips: no one middle
                basis = str(kinds.pop())
            mid = (float(sides[0].value) + float(sides[1].value)) / 2
            return mid, str(sides[0].currency), basis
        return None

    def line_price(self, legs: list, hub: str, day: date) -> tuple[float | None, str]:
        """A contract's or trade's price in EUR per MWh on the day, or why there is none."""

        from eurogas_nexus.domain.ontology.markets import quote_currency

        leg = next((item for item in legs if item.first_gas_day <= day <= item.last_gas_day), None)
        if leg is None:
            return None, "no price recorded"
        if leg.index_hub:
            return None, f"priced at the {leg.index_hub} index"
        if leg.price_native is not None and leg.price_currency:
            amount, currency = float(leg.price_native), leg.price_currency
        elif leg.price is not None:
            amount, currency = float(leg.price), quote_currency(leg.hub or hub)
        else:
            return None, "no price recorded"
        rate = self.rate(currency, day)
        if rate is None:
            return None, f"no {currency}/{CURRENCY} rate held"
        return amount * rate, ""


class _TradeFees:
    """What trading one MWh at a hub costs in fees (exchange, clearing, broker), per gas day.

    Read from the approved assumption set in force on the gas day (``trading.fee``): the set
    of the hub's own books first, the book with most gas there first, then the organisation's.
    A hub with no fee held is traded at its quote and named; a fee is never estimated.
    """

    def __init__(self, session, money: _Money, hub_books: Mapping[str, Mapping[str, float]]):
        self._session, self._money = session, money
        self._books = {
            hub: sorted(found, key=lambda book: (-found[book], book))
            for hub, found in hub_books.items()
        }
        #: Approved versions per book, shared with the cash-out read of the same run.
        self.memo: dict = {}
        self._found: dict[tuple[str, date], tuple[float, dict[str, Any] | None, str]] = {}
        #: Per hub the plan trades at, the first fee counted: ``{"hub", "source",
        #: "currency", "fee"}`` in the fee's own currency per MWh.
        self.said: list[dict[str, Any]] = []
        self._not_held: dict[str, list[date]] = defaultdict(list)
        self._no_rate: dict[tuple[str, str], list[date]] = defaultdict(list)

    def _read(self, hub: str, day: date) -> tuple[float, dict[str, Any] | None, str]:
        from eurogas_nexus.db.repositories.commercial_assumptions import (
            approved_versions,
            in_force_version,
        )
        from eurogas_nexus.domain.ontology.markets import quote_currency

        for book in [*self._books.get(hub, ()), None]:
            key = ("versions", book)
            try:
                if key not in self.memo:
                    self.memo[key] = approved_versions(self._session, book_id=book)
                resolved = in_force_version(self.memo[key], day)
            except Exception:  # noqa: BLE001 - no assumption store: not estimated
                return 0.0, None, "not held"
            if resolved is None:
                continue
            version = resolved[1]
            value = version.value(TRADE_FEE_KEY)
            if value is None:
                continue
            currency = (value.currency or quote_currency(hub)).upper()
            basis = {
                "hub": hub,
                "source": f"{version.name} v{version.version}",
                "currency": currency,
                "fee": float(value.value),
            }
            rate = self._money.rate(currency, day)
            if rate is None:
                return 0.0, basis, "no rate"
            return float(value.value) * rate, basis, ""
        return 0.0, None, "not held"

    def at(self, hub: str, day: date) -> float:
        """The fee in EUR per MWh at the hub for the gas day; 0 where none can be counted."""

        if (hub, day) not in self._found:
            self._found[(hub, day)] = self._read(hub, day)
        return self._found[(hub, day)][0]

    def traded(self, hub: str, day: date) -> float:
        """The fee for a gas day the plan may trade the hub on; what is missing is noted."""

        fee = self.at(hub, day)
        _fee, basis, missing = self._found[(hub, day)]
        if missing == "not held":
            self._not_held[hub].append(day)
        elif missing:
            self._no_rate[(hub, basis["currency"])].append(day)
        elif not any(item["hub"] == hub for item in self.said):
            self.said.append(basis)
        return fee

    def say(self, assumptions: _Notes, left_out: _Notes) -> None:
        """Name the fees counted and the hubs traded with none, hubs alike said together."""

        counted: dict[tuple[str, float, str], list[str]] = defaultdict(list)
        for item in self.said:
            counted[(item["currency"], item["fee"], item["source"])].append(item["hub"])
        if counted:
            parts = "; ".join(
                f"{currency} {fee:g} a MWh at {_names(sorted(hubs))} ({source})"
                for (currency, fee, source), hubs in counted.items()
            )
            assumptions.add(
                "A hub trade counts the fee to trade, on what is bought and on what is sold, "
                f"from the approved assumption set: {parts}."
            )
        missing: dict[tuple[date, ...], list[str]] = defaultdict(list)
        for hub, days in sorted(self._not_held.items()):
            missing[tuple(days)].append(hub)
        for days, hubs in missing.items():
            left_out.add(
                f"No fee to trade is held for {_names(hubs)} on {_day_spans(days)}; trades "
                "there are counted at the quote."
            )
        for (hub, currency), days in sorted(self._no_rate.items()):
            left_out.add(
                f"{hub}: its fee to trade is recorded in {currency} and no "
                f"{currency}/{CURRENCY} rate is held for {_day_spans(days)}; trades there are "
                "counted at the quote."
            )


class _Financing:
    """What money paid for a later gas day is worth against money paid for the first.

    What a gas day settles is taken as paid on the 20th of the month after it (the payment
    date the valuation discounts to), so the plan's money falls on one payment date per
    delivery month, and the stock left at the end on the payment date of the gas day after
    the last. Money paid later counts for less by the organisation's financing rate over the
    days between the two dates (simple interest, actual days over 365), read from the
    approved assumption set (``financing.rate``). With no rate approved nothing is counted
    and the plan says so: a benchmark is never put in its place.
    """

    def __init__(self, reader, days: Sequence[date], *, stock: bool) -> None:
        from eurogas_nexus.domain.portfolio.mtm_valuation import payment_date

        def paid(day: date) -> date:
            return payment_date(f"{day:%Y-%m}")

        self._first = paid(days[0])
        after = days[-1] + timedelta(days=1)
        # Per later payment date: the gas days paid then, and whether the stock left is.
        self._later: dict[date, list[date]] = defaultdict(list)
        for day in days:
            if paid(day) > self._first:
                self._later[paid(day)].append(day)
        self._ending = paid(after) if stock and paid(after) > self._first else None
        if self._ending is not None:
            self._later.setdefault(self._ending, [])
        #: What the engine counts each later gas day's money at; empty where nothing waits.
        self.worth: tuple[Worth, ...] = ()
        self.said: dict[str, Any] = {}
        self._missing = False
        if not self._later:
            return
        try:
            rate = reader.assumption(FINANCING_KEY)
        except Exception:  # noqa: BLE001 - no assumption store: not estimated
            rate = None
        if rate is None or not rate.held or rate.value is None:
            self._missing = True
            return
        pct = float(rate.value)
        if pct == 0.0:
            return
        worth: list[Worth] = []
        later: list[dict[str, Any]] = []
        for on, found in sorted(self._later.items()):
            waited = (on - self._first).days
            factor = round(1.0 / (1.0 + pct / 100.0 * waited / 365.0), 10)
            worth.extend(Worth(day, factor) for day in found)
            if on == self._ending:
                worth.append(Worth(after, factor))
            later.append(
                {
                    "paid_on": on.isoformat(),
                    "days_later": waited,
                    "worth": factor,
                    "gas_days": [found[0].isoformat(), found[-1].isoformat()] if found else [],
                    "closing_stock": on == self._ending,
                }
            )
        self.worth = tuple(sorted(worth, key=lambda item: item.day))
        self.said = {
            "rate_pct": pct,
            "source": f"{rate.detail.get('set_name', '')} v{rate.detail.get('version', '')}",
            "first_paid_on": self._first.isoformat(),
            "later": later,
        }

    def _what(self, on: date) -> str:
        found = self._later[on]
        parts = ([_day_spans(found)] if found else []) + (
            ["the stock left at the end"] if on == self._ending else []
        )
        return (
            f"{' and '.join(parts)}, paid on {on:%d %b}, {(on - self._first).days} days after "
            f"{self._first:%d %b}"
        )

    def say(self, assumptions: _Notes, left_out: _Notes) -> None:
        """Say what the later money counts for, or that no rate is approved to count it."""

        if self._missing:
            left_out.add(
                "No financing rate is approved, so money paid later counts in full: "
                + "; ".join(self._what(on) for on in sorted(self._later))
                + "."
            )
        elif self.said:
            parts = "; ".join(
                f"{(1.0 - item['worth']) * 100:.2f}% less for "
                f"{self._what(date.fromisoformat(item['paid_on']))}"
                for item in self.said["later"]
            )
            assumptions.add(
                "Money paid later counts for less, at the financing rate of "
                f"{self.said['rate_pct']:g}% a year ({self.said['source']}): {parts}. A gas "
                "day is taken as paid on the 20th of the month after it."
            )


def _minimum_gain(
    reader,
    money: _Money,
    first: date,
    inflows: Sequence[Inflow],
    stores: Sequence[Store],
    tanks: bool,
    assumptions: _Notes,
    left_out: _Notes,
) -> tuple[list[Inflow], list[Store], dict[str, Any]]:
    """The takes and the held stores with the minimum gain their use has to earn first.

    Held storage, a contract's swing and its take-or-pay room are rights the desk could also
    keep for a later, better moment; the plan holds no view of that later worth. The desk
    states it as one figure per MWh, the organisation's approved minimum gain
    (``flexibility.minimum_gain``): the plan moves a take off its schedule, or gas into or
    out of held storage, only where that earns more, and counts the figure against the plan
    for each MWh so used. With none approved nothing is counted, and the plan says so: a
    standard figure is never put in its place. Storage on offer and a cargo's send-out from
    the terminal's tank are not held to it (WB-24).
    """

    def swings(item: Inflow) -> bool:
        return (
            item.priced
            and item.scheduled_mwh is not None
            and item.maximum_mwh - item.minimum_mwh > _MOVED
        )

    takes = any(swings(item) for item in inflows)
    held = any(store.level == "held" for store in stores)
    if not takes and not held:
        return list(inflows), list(stores), {}
    rights = " and ".join(
        part
        for part in (
            "held storage" if held else "",
            "a contract's swing and take-or-pay room" if takes else "",
        )
        if part
    )
    try:
        approved = reader.assumption(MINIMUM_GAIN_KEY)
    except Exception:  # noqa: BLE001 - no assumption store: not estimated
        approved = None
    if approved is None or not approved.held or approved.value is None:
        left_out.add(
            f"No minimum gain is approved, so the plan uses {rights} wherever that earns "
            "anything at all."
        )
        return list(inflows), list(stores), {}
    value = float(approved.value)
    currency = (approved.currency or CURRENCY).upper()
    rate = money.rate(currency, first)
    if rate is None:
        left_out.add(
            f"The minimum gain is approved in {currency} and no {currency}/{CURRENCY} rate "
            f"is held, so none is counted: the plan uses {rights} wherever that earns "
            "anything at all."
        )
        return list(inflows), list(stores), {}
    per_mwh = round(value * rate, 6)
    if per_mwh <= 0:
        return list(inflows), list(stores), {}
    detail = approved.detail or {}
    source = f"{detail.get('set_name', '')} v{detail.get('version', '')}".strip()
    once = ", or ".join(
        part
        for part in (
            "a MWh put into storage and taken out again" if held else "",
            "a MWh a take gives up on one gas day and makes up on another" if takes else "",
        )
        if part
    )
    assumptions.add(
        f"The plan uses {rights} only where a MWh earns more than the approved minimum gain "
        f"of {value:g} {currency} a MWh ({source}); {once}{',' if held and takes else ''} "
        "counts it once. The plan's value, "
        "and what a step is worth, are what is left after it."
        + (" A cargo's send-out from the terminal's tank is not held to it." if tanks else "")
    )
    return (
        [
            replace(item, minimum_gain_per_mwh=per_mwh) if item.scheduled_mwh is not None else item
            for item in inflows
        ],
        [
            replace(store, minimum_gain_per_mwh=per_mwh) if store.level == "held" else store
            for store in stores
        ],
        {"per_mwh": per_mwh, "value": value, "currency": currency, "source": source},
    )


class _CargoCosts:
    """What a cargo still to berth costs, per MWh it sends out.

    The price of the cargo contract that names it (a Confirmation Notice, by its own formula),
    on the energy the price is paid on: what is unloaded for a DES cargo (the send-out and the
    terminal's gas in kind), what was loaded for an FOB cargo (boil-off as well). To it comes
    the terminal's regas charge for the cargo, where the firm's terms or a reviewed tariff
    hold one, and the CO2 cost a floating terminal passes on for the fuel it burns, where its
    price sheet publishes the factor and the firm has approved a carbon price. A cargo with no
    contract naming it, a price that cannot be read or a berth
    before the plan's first gas day is not costed and is named; nothing is estimated.
    """

    def __init__(self, session, caller, money: _Money, contracts, days, today, moment) -> None:
        from eurogas_nexus.domain.contracts import kinds

        self._session, self._caller, self._money = session, caller, money
        self._days, self._today, self._moment = days, today, moment
        #: Cargo id -> the cargo contract that names it.
        self.contracts: dict[str, Any] = {}
        for row in contracts:
            if row.contract_kind != kinds.LNG_CARGO:
                continue
            cargo_id = (row.kind_terms or {}).get("lng_cargo_id")
            if cargo_id:
                self.contracts.setdefault(str(cargo_id), row)
        self._found: dict[str, tuple[float | None, str]] = {}
        self._plans: dict[str, Any] = {}
        self._costed: list[str] = []
        self._estimated: list[tuple[str, date]] = []
        self._missing: dict[str, list[str]] = defaultdict(list)

    def plan(self, cargo_id: str):
        """The cargo's send-out plan and the slot it uses; ``None`` when it cannot be read."""

        from eurogas_nexus.application.lng_in_transit import CargoPlanError, send_out_plan

        if cargo_id not in self._plans:
            try:
                self._plans[cargo_id] = send_out_plan(self._session, cargo_id, now=self._moment)
            except CargoPlanError:
                self._plans[cargo_id] = None
        return self._plans[cargo_id]

    def sends_out(self, cargo_id: str) -> bool:
        """Whether the cargo's send-out is planned at a slot: its gas is then that send-out."""

        found = self.plan(cargo_id)
        return found is not None and found[1] is not None and bool(found[0].send_out)

    def _terminal(self, terminal: str):
        """The terminal the firm's terms or the tariff register hold under the name, or None."""

        from eurogas_nexus.application.lng_cargo_economics import known_terminals
        from eurogas_nexus.application.lng_in_transit import _normal

        wanted = _normal(terminal)
        return next(
            (
                item
                for item in known_terminals(self._session)
                if wanted in {_normal(item.name), _normal(item.terminal_id)}
            ),
            None,
        )

    def _regas(self, found, berth: date, unloaded: float) -> tuple[float | None, str]:
        """The terminal's regas charge for the cargo in EUR, or why none is counted."""

        from eurogas_nexus.application.lng_terminal_tariff_register import price_terminal

        if found is None:
            return None, "no regas charge is held for the terminal"
        charge = price_terminal(
            self._session, found.terminal_id, arrival_month=f"{berth:%Y-%m}", cargo_mwh=unloaded
        )
        if charge.charge is None or charge.indicative:
            return None, "no regas charge is held for the terminal"
        rate = self._money.rate(str(charge.currency), berth)
        if rate is None:
            return None, f"no {charge.currency}/{CURRENCY} rate is held for its regas charge"
        return float(charge.charge) * rate, ""

    def _carbon(self, found, berth: date, in_kind: float) -> tuple[float | None, str]:
        """The CO2 cost a floating terminal passes on for the cargo: ``(EUR, how or why not)``.

        A terminal that regasifies on a ship (an FSRU) burns part of the cargo as fuel and
        passes the cost of that fuel's CO2 on to the cargo's owner. Where the terminal's
        price sheet publishes the factor, the fuel is taken as the gas the terminal keeps in
        kind (as the cargo study takes it) and priced at the firm's approved carbon price.
        ``(None, "")`` for a terminal that publishes no such charge.
        """

        from eurogas_nexus.application.lng_in_transit import _normal
        from eurogas_nexus.domain.lng import published_tariffs

        if found is None or found.demo:
            return None, ""
        names = {_normal(found.name), _normal(found.terminal_id)}
        published = next(
            (
                item
                for item in published_tariffs.published_terminals()
                if item.known_as(found.terminal_id) or _normal(item.name) in names
            ),
            None,
        )
        uses = published_tariffs.select(published, "fsru_co2", berth, "any") if published else []
        if not uses:
            return None, ""
        passed = "the CO2 cost of the fuel the floating terminal burns, which it passes on"
        if in_kind <= 0:
            return None, f"no gas in kind is held for the terminal to size {passed}"
        tonnes = in_kind * _GJ_PER_MWH * float(uses[0].charge.value)
        price = self._money.carbon()
        if price is None:
            return None, f"no carbon price is approved for {passed} ({tonnes:,.0f} t)"
        sheet = uses[0].charge.period_label or "price sheet"
        return tonnes * price[0], (
            f"{tonnes:,.0f} t at {CURRENCY} {price[0]:,.2f} a tonne, {price[1]}; the factor is "
            f"the terminal's {sheet}" + (", carried forward" if uses[0].carried_forward else "")
        )

    def _read(self, cargo_id: str, terminal: str, label: str) -> tuple[float | None, str]:
        from eurogas_nexus.domain.contracts import kinds

        contract = self.contracts.get(cargo_id)
        if contract is None:
            return None, "no purchase contract names the cargo"
        found = self.plan(cargo_id)
        if found is None or not found[0].send_out or found[0].delivered_mwh <= 0:
            return None, "the cargo plan cannot be read"
        plan = found[0]
        berth = min(date.fromisoformat(day) for day, _mwh in plan.send_out)
        if berth < self._days[0]:
            return None, "the cargo has berthed and its cost is owed whatever the plan does"
        name = str(contract.contract_name or contract.contract_id)
        price, said = _formula_price(
            self._session, self._caller, self._money, contract, berth, self._today
        )
        if price is None:
            return None, f"the price of {name} cannot be read ({said})"
        if "not published" in said:
            self._estimated.append((said, berth))
        terms = kinds.terms_of(contract.contract_kind, contract.kind_terms)
        fob = getattr(terms, "delivery_term", "DES") == "FOB"
        unloaded = plan.delivered_mwh + plan.gas_in_kind_mwh
        paid = unloaded + (plan.boil_off_mwh if fob else 0.0)
        found_terminal = self._terminal(terminal)
        regas, why = self._regas(found_terminal, berth, unloaded)
        carbon, how = self._carbon(found_terminal, berth, plan.gas_in_kind_mwh)
        cost = (price * paid + (regas or 0.0) + (carbon or 0.0)) / plan.delivered_mwh
        counted = [f"the price of {name} on the {paid:,.0f} MWh {'loaded' if fob else 'unloaded'}"]
        gaps = []
        if regas is not None:
            counted.append(f"the terminal's regas charge of {CURRENCY} {regas:,.0f}")
        else:
            gaps.append(why)
        if carbon is not None:
            counted.append(
                f"{CURRENCY} {carbon:,.0f} for the CO2 of the fuel the floating terminal burns, "
                f"which it passes on ({how})"
            )
        elif how:
            gaps.append(how)
        self._costed.append(
            f"{label}: the cargo's cost is in the plan's money at {CURRENCY} {cost:,.2f} a MWh "
            f"sent out: {', '.join(counted[:-1])}{' and ' if counted[1:] else ''}{counted[-1]}"
            + "".join(f"; {gap}, so none is counted" for gap in gaps)
            + ("; the voyage's own costs are not counted." if fob else ".")
        )
        return cost, ""

    def cost(self, cargo_id: str, terminal: str, label: str) -> float | None:
        """EUR per MWh sent out, or ``None`` where the cargo is not costed (and named)."""

        if cargo_id not in self._found:
            self._found[cargo_id] = self._read(cargo_id, terminal, label)
            if self._found[cargo_id][0] is None:
                self._missing[self._found[cargo_id][1]].append(label)
        return self._found[cargo_id][0]

    def say(self, assumptions: _Notes, left_out: _Notes) -> None:
        """Name the cargoes costed and the ones that are not, cargoes alike said together."""

        for sentence in self._costed:
            assumptions.add(sentence)
        for sentence, day in self._estimated:
            assumptions.on(sentence, day)
        for why, labels in self._missing.items():
            left_out.add(
                f"{_names(sorted(set(labels)))}: {why}; the cargo's own cost is not in the "
                "plan's money, so a what-if on it counts the gas only."
            )


def _outage_cut(row: Mapping[str, Any], day: date) -> float:
    """The share of an asset an outage takes off for one gas day (0 when none)."""

    from eurogas_nexus.domain.market.gas_day import gas_day_start_for_date

    technical, unavailable = row.get("technical_capacity"), row.get("unavailable_capacity")
    if not technical or unavailable is None:
        return 0.0
    start_of_day = gas_day_start_for_date(day)
    end_of_day = gas_day_start_for_date(day + timedelta(days=1))

    def moment(value, default):
        if value is None:
            return default
        if not isinstance(value, datetime):
            value = datetime.fromisoformat(str(value))
        return value if value.tzinfo else value.replace(tzinfo=UTC)

    start = moment(row.get("start_utc"), start_of_day)
    end = moment(row.get("end_utc"), end_of_day)
    overlap = (min(end, end_of_day) - max(start, start_of_day)).total_seconds()
    if overlap <= 0:
        return 0.0
    share = min(max(float(unavailable) / float(technical), 0.0), 1.0)
    return share * overlap / (end_of_day - start_of_day).total_seconds()


def _point_index() -> dict[str, tuple[str, str]]:
    """Reference network points by key: ``(EIC, name key)``.

    The shipped bundle is read once per version of the file (its path, size and change
    time), not on every run.
    """

    from eurogas_nexus.reference_data.network_bundle import bundle_path

    path = bundle_path()
    stat = path.stat()
    return dict(_point_index_of(str(path), stat.st_mtime_ns, stat.st_size))


@lru_cache(maxsize=2)
def _point_index_of(path: str, _changed_ns: int, _size: int) -> dict[str, tuple[str, str]]:
    from eurogas_nexus.reference_data.network_bundle import load_bundle
    from eurogas_nexus.reference_data.outage_aliases import name_key

    return {
        str(node["point_key"]): (str(node.get("eic") or ""), name_key(node.get("name")))
        for node in load_bundle(path).get("nodes", [])
        if node.get("point_key")
    }


def _booked_routes(
    session, days: list[date], moment: datetime, left_out: _Notes
) -> list[dict[str, Any]]:
    """Capacity between two neighbouring market areas that the imported bookings cover.

    A crossing is held on a gas day for the least its legs are booked for (``capacity_bookings``,
    TAR-2): the exit from the first market area, the pipeline's own capacity where there is
    one, and the entry to the second. Firm bookings only. A crossing with a leg that is not
    booked is not held, and is named when a booking states its operator. The rows have the
    shape of ``opportunity_reads.held_capacity`` with the capacity of each gas day beside.
    """

    from eurogas_nexus.application.capacity_costs import bookings_as_of, per_day_mwh
    from eurogas_nexus.application.route_tariff_cost import LegBooking
    from eurogas_nexus.domain.tariffs import precedence
    from eurogas_nexus.reference_data.network_adjacency import shipped_market_area_graph

    firm: list[tuple[LegBooking, Any]] = []
    for record in bookings_as_of(session, as_of=moment, kinds=("entry", "exit")):
        if record.last_gas_day < days[0] or record.first_gas_day > days[-1]:
            continue
        quantity = per_day_mwh(record)
        if quantity is None or quantity <= 0:
            continue
        name = record.facility_name or record.facility_id
        if str(record.firmness or "").upper() != "FIRM":
            left_out.add(f"{name}: the capacity booked is not firm; not planned as held")
            continue
        firm.append(
            (
                LegBooking(
                    point_key=record.facility_id,
                    direction=str(record.direction or record.kind).upper(),
                    operator=record.operator,
                    held=precedence.Held(
                        booking_id=record.booking_id,
                        first=record.first_gas_day,
                        last=record.last_gas_day,
                        quantity=quantity,
                        unit_cost=None,
                        currency=None,
                    ),
                ),
                record,
            )
        )
    if not firm:
        return []
    graph = shipped_market_area_graph()
    booked_points = {booking.point_key for booking, _record in firm}
    pairs: set[tuple[str, str]] = set()
    for point in booked_points:
        near = set(graph.point_hubs.get(point, {}))
        far = set(near)
        for ends in graph.pipelines.values():
            if point in ends:
                other = ends[1] if ends[0] == point else ends[0]
                far |= set(graph.point_hubs.get(other, {}))
        pairs |= {(a, b) for a in near | far for b in near | far if a != b}
    routes: list[dict[str, Any]] = []
    for a, b in sorted(pairs):
        for crossing in graph.crossings(a, b):
            if not booked_points & set(crossing.points):
                continue
            specs = graph.legs(crossing)
            covering = [
                [(booking, record) for booking, record in firm if booking.applies_to(spec)]
                for spec in specs
            ]
            by_day: dict[date, float] = {}
            for day in days:
                least = min(
                    sum(booking.held.quantity for booking, _r in found if booking.held.covers(day))
                    for found in covering
                )
                if least > 0:
                    by_day[day] = round(least, 3)
            from_hub, to_hub = graph.hub_names[a], graph.hub_names[b]
            name = f"{from_hub} to {to_hub} booked at {specs[-1].point_name}"
            if not by_day:
                named = any(record.operator for found in covering for _b, record in found)
                bare = [spec for spec, found in zip(specs, covering, strict=True) if not found]
                if named and bare and len(bare) < len(specs):
                    missing = ", ".join(
                        f"{spec.direction.lower()} at {spec.point_name} ({spec.tso})"
                        for spec in bare
                    )
                    left_out.add(
                        f"{name}: capacity is booked on part of the crossing only "
                        f"(not booked: {missing}); not planned as held"
                    )
                continue
            records = [record for found in covering for _b, record in found]
            routes.append(
                {
                    "route_id": f"booked-{from_hub}-{to_hub}-{crossing.via}",
                    "route_name": name,
                    "from_hub": from_hub,
                    "to_hub": to_hub,
                    "via_points": list(crossing.points),
                    "capacity_mwh_per_day": max(by_day.values()),
                    "capacity_by_day": by_day,
                    "legs": tuple(specs),
                    "book_ids": sorted({r.book_id for r in records if r.book_id}),
                    "book_id": None,
                    "contract_id": None,
                }
            )
    return routes


def _same_crossing(route: Mapping[str, Any], booked: Mapping[str, Any]) -> bool:
    """Whether a route record names points of the crossing the bookings cover."""

    via = set(route["via_points"])
    return bool(
        via
        and route["from_hub"] == booked["from_hub"]
        and route["to_hub"] == booked["to_hub"]
        and via <= set(booked["via_points"])
    )


def _route_outages(
    link_id: str,
    capacity: Mapping[date, float],
    points: Iterable[tuple[str, str]],
    outages: Iterable[Mapping[str, Any]],
    sources: dict[str, dict[str, Any]],
) -> list[Restriction]:
    """An outage at a point of the route (its EIC, or its exact name) caps the route."""

    from eurogas_nexus.reference_data.outage_aliases import name_key

    eics = {eic for eic, _name in points if eic}
    names = {name for _eic, name in points if name}
    found: list[Restriction] = []
    for row in outages:
        if not (
            str(row.get("facility_id") or "") in eics
            or name_key(str(row.get("facility_name") or "")) in names
        ):
            continue
        for day, held in sorted(capacity.items()):
            cut = _outage_cut(row, day)
            if cut <= 0 or held <= 0:
                continue
            restriction_id = f"outage:{row.get('event_id')}"
            found.append(
                Restriction(
                    restriction_id=restriction_id,
                    target="link",
                    target_id=link_id,
                    first_day=day,
                    last_day=day,
                    maximum_mwh=round(held * (1.0 - cut), 3),
                    kind="outage",
                    label=str(row.get("facility_name") or ""),
                    reference=str(row.get("source_reference") or ""),
                )
            )
            sources.setdefault(restriction_id, _outage_source(row))
    return found


def _outage_source(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "source": str(row.get("source_system") or "REMIT"),
        "message_id": str(row.get("event_id")),
        "version": row.get("version"),
        "asset": str(row.get("facility_name") or ""),
        "reference": str(row.get("source_reference") or ""),
    }


def _held_stores(
    session,
    money: _Money,
    days: list[date],
    moment: datetime,
    today: date,
    assumptions: _Notes,
    left_out: _Notes,
) -> list[Store]:
    """Storage the firm holds with a stock level recorded, as the run plans it.

    A facility the run cannot plan from what is held (no stock level, a level outside its
    limits, a fee with no rate to convert it) is named in ``left_out`` and not filled in.
    """

    from eurogas_nexus.db.models import StorageFacilityMasterRecord
    from eurogas_nexus.db.repositories.storage_nomination import latest_storage_inventory
    from eurogas_nexus.domain.market.gas_day import gas_day_label

    stores: list[Store] = []
    after = days[-1] + timedelta(days=1)
    for row in (
        session.query(StorageFacilityMasterRecord)
        .filter(StorageFacilityMasterRecord.active.is_(True))
        .order_by(StorageFacilityMasterRecord.facility_id)
    ):
        if _aware(row.valid_from_utc) > moment:
            continue
        if row.valid_to_utc is not None and _aware(row.valid_to_utc) < moment:
            continue
        name = row.name or row.facility_id
        hub = str(row.market_hub or "").upper()
        level = latest_storage_inventory(session, row.facility_id, asof_utc=moment)
        if not hub or level is None:
            left_out.add(f"{name}: held, but no stock level is recorded; not planned")
            continue
        low, high = float(row.minimum_inventory_mwh), float(row.maximum_inventory_mwh)
        stock = float(level.inventory_mwh)
        if not low <= stock <= high:
            left_out.add(
                f"{name}: the recorded stock level is outside the facility's limits; not planned"
            )
            continue
        kept_in, kept_out = float(row.injection_efficiency), float(row.withdrawal_efficiency)
        if not (0.0 < kept_in <= 1.0 and 0.0 < kept_out <= 1.0):
            left_out.add(f"{name}: its recorded efficiency is not usable; not planned")
            continue
        fees = (float(row.injection_cost_gbp_mwh), float(row.withdrawal_cost_gbp_mwh))
        rate = money.rate(_STORE_FEE_CURRENCY, days[0])
        if rate is None and any(fees):
            left_out.add(
                f"{name}: its fees are recorded in {_STORE_FEE_CURRENCY} and no "
                f"{_STORE_FEE_CURRENCY}/{CURRENCY} rate is held; not planned"
            )
            continue
        recorded = date.fromisoformat(gas_day_label(_aware(level.period_start_utc)))
        if recorded < today:
            assumptions.add(
                f"{name}: the stock level is the one recorded for {recorded:%d %b}; "
                "moves since then are not counted."
            )
        bid, _depth, bid_basis = money.quote(hub, after, "bid")
        ask, _depth, ask_basis = money.quote(hub, after, "ask")
        if bid is None or ask is None:
            closing_value, closing_minimum = None, stock
            assumptions.add(
                f"{name}: no {hub} price is held for {after:%d %b}, so the plan leaves at "
                "least today's stock in it."
            )
        else:
            closing_value, closing_minimum = round((bid + ask) / 2, 6), low
            basis = _wider(bid_basis, ask_basis)
            assumptions.add(
                f"{name}: stock left at the end of the plan is valued at the {hub} {basis} "
                f"price for {after:%d %b}, the middle of bid and ask."
            )
        stores.append(
            Store(
                store_id=f"storage:{row.facility_id}",
                node=hub,
                opening_mwh=stock,
                maximum_mwh=high,
                injection_limit_mwh=float(row.maximum_injection_mwh),
                withdrawal_limit_mwh=float(row.maximum_withdrawal_mwh),
                minimum_mwh=low,
                injection_cost_per_mwh=round(fees[0] * (rate or 0.0), 6),
                withdrawal_cost_per_mwh=round(fees[1] * (rate or 0.0), 6),
                closing_minimum_mwh=closing_minimum,
                closing_value_per_mwh=closing_value,
                label=name,
                injection_efficiency=kept_in,
                withdrawal_efficiency=kept_out,
            )
        )
    return stores


@dataclass(slots=True)
class _Terminals:
    """The LNG terminals of one run: what stands at them and the lines they replace."""

    inflows: list[Inflow] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)
    stores: list[Store] = field(default_factory=list)
    restrictions: list[Restriction] = field(default_factory=list)
    #: The gas-day lines (``lng:<slot>``) the run plans itself.
    planned: set[str] = field(default_factory=set)
    books: set[str] = field(default_factory=set)
    #: Per hub, the books with a slot at a terminal there.
    hub_books: dict[str, set[str]] = field(default_factory=dict)
    records: list[dict[str, Any]] = field(default_factory=list)
    #: Per cargo inflow of the run, the cargo it is.
    cargo_flows: dict[str, str] = field(default_factory=dict)
    #: Per send-out link of a slot, the send-out the cargo plan has (MWh by gas day).
    sent: dict[str, dict[date, float]] = field(default_factory=dict)

    @property
    def nodes(self) -> set[str]:
        return {str(item["node"]) for item in self.records}


def _terminals(
    session,
    merged: Mapping[tuple[date, str, str, str], Mapping[str, Any]],
    money: _Money,
    days: list[date],
    moment: datetime,
    outages: Iterable[Mapping[str, Any]],
    sources: dict[str, dict[str, Any]],
    assumptions: _Notes,
    left_out: _Notes,
    access: Any = None,
    fees: _TradeFees | None = None,
    cargoes: _CargoCosts | None = None,
) -> _Terminals:
    """Cargoes at LNG terminals as the run plans them: a tank, a send-out right, offers.

    A slot is planned when it holds a cargo with a plan and its terms are recorded. Slots at
    one terminal share the terminal: their rights add up. What is missing is named in
    ``left_out`` and the slot's send-out stays the gas-day line it was.
    """

    from eurogas_nexus.application.lng_in_transit import CargoPlanError, send_out_plan
    from eurogas_nexus.db.models import LngCapacityOfferRecord, LngSlotTermsRecord
    from eurogas_nexus.db.models.lng_positions import RegasSlotRecord
    from eurogas_nexus.domain.lng.disruption import DisruptionError, SlotTerms
    from eurogas_nexus.domain.market.gas_day import gas_day_label
    from eurogas_nexus.reference_data.outage_aliases import name_key

    out = _Terminals()
    lines: dict[str, dict[str, Any]] = {}
    for (day, ref, hub, direction), entry in merged.items():
        if direction == _IN and ref.startswith("lng:") and entry["line"].basis == "cargo_plan":
            found = lines.setdefault(ref, {"hub": hub, "by_day": {}})
            found["by_day"][day] = found["by_day"].get(day, 0.0) + float(entry["mwh"])
    if not lines:
        return out
    after = days[-1] + timedelta(days=1)
    untermed: list[str] = []
    by_node: dict[str, dict[str, Any]] = {}
    for ref in sorted(lines):
        slot = session.get(RegasSlotRecord, ref.split(":", 1)[1])
        if slot is None or not slot.cargo_id or not slot.send_out_gwh_d:
            continue
        name, hub = str(slot.terminal_name), str(lines[ref]["hub"])
        held = session.get(LngSlotTermsRecord, slot.slot_id)
        if held is None:
            untermed.append(name)
            continue
        try:
            plan, at_slot = send_out_plan(session, slot.cargo_id, now=moment)
            terms = SlotTerms(
                slot.slot_id,
                name,
                hub,
                date.fromisoformat(gas_day_label(_aware(slot.window_start_utc))),
                int(held.slot_days),
                float(slot.send_out_gwh_d) * 1000.0,
                float(held.storage_mwh),
                profile=str(held.storage_profile),
            )
        except (CargoPlanError, DisruptionError):
            left_out.add(
                f"{name}: its cargo plan or slot terms cannot be read; its send-out is taken "
                "as scheduled"
            )
            continue
        by_day: dict[date, float] = defaultdict(float)
        for label, mwh in plan.send_out:
            by_day[date.fromisoformat(label)] += float(mwh)
        if at_slot != slot.slot_id or not by_day:
            continue
        berth, energy = min(by_day), round(sum(by_day.values()), 3)
        node = name if name.upper() != hub.upper() else f"{name} terminal"
        record = by_node.setdefault(
            node,
            {
                "node": node,
                "label": name,
                "hub": hub,
                "slots": [],
                "links": [],
                "stores": [],
                "scheduled": defaultdict(float),
                "books": set(),
            },
        )
        if record["hub"] != hub:
            left_out.add(f"{name}: its slots name two hubs; its send-out is taken as scheduled")
            continue
        opening = 0.0
        if berth < days[0]:
            opening = round(sum(mwh for day, mwh in by_day.items() if day >= days[0]), 3)
            assumptions.add(
                f"{name}: the tank is taken to hold what the cargo plan has still to send out; "
                "no stock level at the terminal is read."
            )
        else:
            cost = None if cargoes is None else cargoes.cost(slot.cargo_id, name, f"{name} cargo")
            out.inflows.append(
                Inflow(
                    inflow_id=f"cargo:{slot.cargo_id}",
                    kind="lng",
                    node=node,
                    day=berth,
                    maximum_mwh=energy,
                    minimum_mwh=energy,
                    cost_per_mwh=round(cost, 6) if cost is not None else 0.0,
                    priced=cost is not None,
                    label=f"{name} cargo",
                    book_id=slot.book_id or "",
                )
            )
            out.cargo_flows[f"cargo:{slot.cargo_id}"] = slot.cargo_id
        # The slot's storage right at the end of each gas day; on the plan's last gas day no
        # more than its send-out right can still send out afterwards.
        last_k = (days[-1] - terms.start).days
        still = terms.send_out_mwh_per_day * max(0, terms.days - 1 - last_k)
        limits = []
        for day in days:
            most = terms.storage_cap_end((day - terms.start).days)
            limits.append((day, round(min(most, still) if day == days[-1] else most, 3)))
        if still > 0:
            assumptions.add(
                f"{name}: what the tank holds at the end of the plan is held to what the "
                "slot's send-out right can still send out after it."
            )
        bid, _depth, basis = money.quote(hub, after, "bid")
        # Gas left in the tank is sold later: it would pay the fee to trade then, as today.
        fee = fees.at(hub, after) if fees is not None and bid is not None else 0.0
        if bid is None:
            assumptions.add(
                f"{name}: no {hub} price is held for {after:%d %b}, so gas left in the tank "
                "at the end of the plan is not valued."
            )
        elif still > 0:
            assumptions.add(
                f"{name}: gas left in the tank at the end of the plan is valued at the {hub} "
                f"{basis} bid for {after:%d %b}"
                f"{', less the fee to trade' if fee else ''}."
            )
        most_moved = max(energy, opening)
        tank = f"tank:{slot.slot_id}"
        out.stores.append(
            Store(
                store_id=tank,
                node=node,
                opening_mwh=opening,
                maximum_mwh=max(terms.storage_mwh, opening),
                injection_limit_mwh=most_moved,
                withdrawal_limit_mwh=most_moved,
                closing_value_per_mwh=None if bid is None else round(bid - fee, 6),
                label=f"{name} tank",
                stock_limits=tuple(limits),
            )
        )
        link_id = f"sendout:{slot.slot_id}"
        rights = {
            day: terms.right((day - terms.start).days)
            for day in days
            if terms.right((day - terms.start).days) > 0
        }
        for day, right in rights.items():
            out.links.append(
                Link(
                    link_id=link_id,
                    source=node,
                    target=hub,
                    day=day,
                    capacity_mwh=round(right, 3),
                    label=f"{name} send-out",
                )
            )
        if rights:
            record["links"].append(link_id)
            out.restrictions.extend(
                _route_outages(link_id, rights, [("", name_key(name))], outages, sources)
            )
        record["slots"].append(slot.slot_id)
        record["stores"].append(tank)
        if slot.book_id:
            record["books"].add(slot.book_id)
        for day, mwh in lines[ref]["by_day"].items():
            record["scheduled"][day] += mwh
        out.sent[link_id] = dict(lines[ref]["by_day"])
        out.planned.add(ref)
    if untermed:
        names = sorted(set(untermed))
        left_out.add(
            f"No slot terms (gas days of send-out and the storage right) are recorded for "
            f"{_names(names)}; {'its' if len(names) == 1 else 'their'} send-out is taken as "
            "the cargo plan has it."
        )
    if not out.planned:
        return out
    # ---- what the terminal has on offer
    wanted = {name_key(record["label"]): record for record in by_node.values()}
    offered_storage = False
    for offer in session.query(LngCapacityOfferRecord).order_by(LngCapacityOfferRecord.offer_id):
        record = wanted.get(name_key(offer.terminal_name))
        if record is None or not record["slots"]:
            continue
        if offer.book_id is not None and offer.book_id not in record["books"]:
            continue
        if offer.last_gas_day < days[0] or offer.first_gas_day > days[-1]:
            continue
        if offer.valid_until_utc is not None and _aware(offer.valid_until_utc) < moment:
            continue
        name, node, hub = record["label"], record["node"], record["hub"]
        covered = [day for day in days if offer.first_gas_day <= day <= offer.last_gas_day]
        if access is not None and offer.kind in _TERMINAL_OFFERS:
            # What a terminal offers is taken only where the organisation is its user.
            for day in covered:
                state = access.state("terminal", name, day)
                if state != "in_force":
                    left_out.on(
                        f"{name}: {access.said(state)} on {{days}}; what the terminal has "
                        "on offer is not planned",
                        day,
                    )
            covered = [day for day in covered if access.open("terminal", name, day)]
            if not covered:
                continue
        if offer.kind not in _TERMINAL_OFFERS:
            if offer.kind in ("borrow", "interruptible"):
                left_out.add(
                    f"{name}: gas to borrow in the tank and interruptible capacity on offer "
                    "are not planned here; they stay with the cargo's own options"
                )
            continue
        offer_id = f"offer:{offer.offer_id}"
        if offer.kind == "send_out":
            per_day = float(offer.max_mwh_per_day or 0.0)
            if per_day <= 0:
                left_out.add(f"{name}: extra send-out on offer states no daily quantity")
                continue
            for day in covered:
                out.links.append(
                    Link(
                        link_id=offer_id,
                        source=node,
                        target=hub,
                        day=day,
                        capacity_mwh=per_day,
                        cost_per_mwh=round(float(offer.price_eur_mwh), 6),
                        level="capacity",
                        label=f"{name} extra send-out",
                    )
                )
            record["links"].append(offer_id)
            out.restrictions.extend(
                _route_outages(
                    offer_id,
                    dict.fromkeys(covered, per_day),
                    [("", name_key(name))],
                    outages,
                    sources,
                )
            )
            continue
        most = float(offer.max_mwh or 0.0)
        if most <= 0:
            left_out.add(f"{name}: extra storage on offer states no quantity")
            continue
        # Held only on the gas days the offer covers, and empty again by the plan's last.
        closed = [day for day in days if day not in covered or day == days[-1]]
        out.stores.append(
            Store(
                store_id=offer_id,
                node=node,
                opening_mwh=0.0,
                maximum_mwh=most,
                injection_limit_mwh=most,
                withdrawal_limit_mwh=most,
                closing_value_per_mwh=0.0,
                label=f"{name} extra storage",
                stock_limits=tuple((day, 0.0) for day in closed),
                holding_cost_per_mwh=round(float(offer.price_eur_mwh), 6),
                level="capacity",
            )
        )
        record["stores"].append(offer_id)
        offered_storage = True
    if offered_storage:
        assumptions.add(
            "Storage on offer at a terminal is planned to be empty again by the plan's last "
            "gas day."
        )
    for record in by_node.values():
        if not record["slots"]:
            continue
        out.hub_books.setdefault(str(record["hub"]), set()).update(record["books"])
        out.books |= record.pop("books")
        record["scheduled"] = {
            day.isoformat(): round(mwh, 3) for day, mwh in sorted(record["scheduled"].items())
        }
        out.records.append(record)
    return out


@dataclass(frozen=True, slots=True)
class _Swing:
    """A contract's take as a choice on one gas day."""

    least: float
    most: float
    #: What was assumed to say so (``{days}`` stands for the gas days it holds on).
    said: tuple[str, ...]
    #: What lifting one MWh costs on top of the price: ``(amount, currency)``.
    lifting: tuple[float, str] | None


#: A re-nomination joins the cycle that starts at the next full hour, and the flow changes two
#: hours after the cycle starts (Regulation (EU) 312/2014, Article 15(2) and (3)): the default
#: where the system operator allows nothing earlier, taken as an assumption and said so.
RENOMINATION_LEAD = timedelta(hours=2)


class _Clock:
    """The time left to change each gas day, from the cut-offs Gas days shows.

    A hub's cut-offs are the windows the firm declares for its market area, else the network
    code's defaults (``gas_day.cutoffs_for``): the day-ahead nomination deadline first, the
    last re-nomination last. A contract's take and a hub trade are not planned past the
    cut-off that closes them, and each step to take now carries the cut-off it is handed in
    by.
    """

    def __init__(self, session, moment: datetime) -> None:
        from eurogas_nexus.application.gas_day import nomination_windows

        self._session, self._moment = session, moment
        self._windows = nomination_windows(session, moment) or []
        self._cutoffs: dict[tuple[str, date], list[dict[str, Any]]] = {}

    def cutoffs(self, hub: str, day: date) -> list[dict[str, Any]]:
        """The gas day's cut-offs at the hub in time order, the end of the gas day left out."""

        from eurogas_nexus.application.gas_day import cutoffs_for
        from eurogas_nexus.domain.market.hub_cutoffs import DEFAULT_BASIS, nomination_deadline

        key = (hub.upper(), day)
        if key not in self._cutoffs:
            found = cutoffs_for(self._session, hub, day, self._moment, windows=self._windows)
            cuts = [cut for cut in found if cut["key"] != "gas_day_end"]
            if not any(cut["key"] == "nomination" for cut in cuts):
                # Declared windows are the re-nominations inside the gas day: the day-ahead
                # nomination ahead of them is the network code's, an assumption.
                first = nomination_deadline(day)
                cuts.insert(
                    0,
                    {
                        "key": "nomination",
                        "name": None,
                        "at_utc": first.isoformat(),
                        "basis": "assumption",
                        "source": DEFAULT_BASIS,
                        "passed": first <= self._moment,
                    },
                )
            self._cutoffs[key] = cuts
        return self._cutoffs[key]

    def ahead(self, hub: str, day: date) -> dict[str, Any] | None:
        """The gas day's cut-offs still ahead, as a step carries them: ``next`` (a
        nomination is handed in by it) and ``last`` (a trade for the day is done by it)."""

        found = [
            {name: cut.get(name) for name in ("at_utc", "key", "name", "basis", "source")}
            for cut in self.cutoffs(hub, day)
            if not cut["passed"]
        ]
        return {"next": found[0], "last": found[-1]} if found else None

    def closed(self, hub: str, day: date) -> bool:
        """Whether nothing can be handed in for the gas day any more."""

        return all(cut["passed"] for cut in self.cutoffs(hub, day))

    def nominated(self, hub: str, day: date) -> bool:
        """Whether the gas day's first cut-off, the day-ahead nomination, has passed."""

        cuts = self.cutoffs(hub, day)
        return bool(cuts) and bool(cuts[0]["passed"])

    def cycle(self) -> datetime:
        """The start of the next re-nomination cycle: the next full hour."""

        hour = self._moment.replace(minute=0, second=0, microsecond=0)
        return hour if hour == self._moment else hour + timedelta(hours=1)

    def share(self, hub: str, day: date) -> float:
        """The share of the gas day a re-nomination handed in now still moves: from two hours
        after the start of the next hour to the end of the gas day, none once the last
        cut-off has passed."""

        from eurogas_nexus.domain.market.gas_day import gas_day_start_for_date

        if self.closed(hub, day):
            return 0.0
        start, end = gas_day_start_for_date(day), gas_day_start_for_date(day + timedelta(days=1))
        moves = max(self.cycle() + RENOMINATION_LEAD, start)
        return min(max((end - moves) / (end - start), 0.0), 1.0)


def _hours_left(
    clock: _Clock,
    today: date,
    links: Iterable[Link],
    stores: Iterable[Store],
    flowing: Mapping[str, float],
    moving: Mapping[str, Mapping[str, Any]],
    at_hub: Mapping[str, str],
) -> list[Bound]:
    """What the clock leaves of today's gas day for each route, send-out and storage move.

    A schedule is taken as flat over the gas day. The part of it before a re-nomination
    handed in now takes effect has flowed whatever is decided, so it is the least the day
    can be; the most is that and the capacity (a store's daily rate) for the hours after.
    Capacity and storage on offer have no schedule: they are offered for those hours only.

    Args:
        clock: The run's clock.
        today: The gas day that is partly gone.
        links: The run's routes and send-out (held and on offer).
        stores: The storage facilities the desk nominates (a terminal's tank is not one).
        flowing: Per held link, its scheduled flow today.
        moving: Per store, its scheduled ``injection_mwh`` and ``withdrawal_mwh`` today.
        at_hub: Per node, the hub whose cut-offs stand for it.
    """

    def band(scheduled: float, most: float, share: float) -> tuple[float, float]:
        flowed = scheduled * (1.0 - share)
        return round(flowed, 3), round(flowed + most * share, 3)

    bounds: list[Bound] = []
    for link in links:
        if link.day != today:
            continue
        share = min(
            clock.share(at_hub.get(node, node), today) for node in (link.source, link.target)
        )
        scheduled = flowing.get(link.link_id, 0.0) if link.level == "held" else 0.0
        bounds.append(
            Bound("link", link.link_id, today, *band(scheduled, link.capacity_mwh, share))
        )
    for store in stores:
        share = clock.share(at_hub.get(store.node, store.node), today)
        scheduled = moving.get(store.store_id) or {}
        for target, most in (
            ("injection", store.injection_limit_mwh),
            ("withdrawal", store.withdrawal_limit_mwh),
        ):
            was = float(scheduled.get(f"{target}_mwh") or 0.0)
            bounds.append(Bound(target, store.store_id, today, *band(was, most, share)))
    return bounds


def _swing(
    contract: Any,
    scheduled: float,
    day: date,
    today: date,
    assumptions: _Notes,
    clock: _Clock,
    hub: str,
) -> _Swing | None:
    """The least and the most the firm may take under ``contract`` on ``day``.

    ``None`` when the take is not a choice: the contract states no daily swing (only a tender
    does; a supply agreement's tolerances are operational, an LNG contract's are per cargo or
    per year), the day is outside its period, or the day's nomination is closed: a take
    nominated the day before once that day's nomination deadline at ``hub`` has passed, any
    take once the day's last re-nomination has.
    """

    from eurogas_nexus.domain.contracts import kinds

    if contract is None:
        return None
    terms = kinds.terms_of(contract.contract_kind, contract.kind_terms)
    if not isinstance(terms, kinds.UpstreamTenderTerms):
        return None
    if not terms.period_start <= day <= terms.period_end:
        return None
    low, high = terms.min_mwh(), terms.max_mwh()
    if high - low <= _MOVED:
        return None
    name = str(contract.contract_name or contract.contract_id)
    if day == today and terms.nomination == "day_ahead":
        assumptions.add(f"{name}: nominated the day before, so today's take stays as scheduled.")
        return None
    if terms.nomination == "day_ahead" and clock.nominated(hub, day):
        assumptions.add(
            f"{name}: nominated the day before, and the deadline for {day:%d %b} has passed, "
            "so that day's take stays as scheduled."
        )
        return None
    if day == today and clock.closed(hub, day):
        assumptions.add(
            f"{name}: the last re-nomination for today has passed, so today's take stays as "
            "scheduled."
        )
        return None
    said: list[str] = []
    if day == today:
        left = clock.share(hub, day)
        low = scheduled - max(scheduled - low, 0.0) * left
        high = scheduled + max(high - scheduled, 0.0) * left
        said.append(
            f"{name}: today's take can move only for the hours a re-nomination handed in now "
            "still changes, from two hours after the start of the next hour (the network "
            "code's lead time, taken as an assumption)."
        )
    low, high = round(low, 3), round(high, 3)
    if high - low <= _MOVED:
        return None
    said.append(
        f"{name}: the take is planned between {low:,.0f} and {high:,.0f} MWh a day ({{days}}), "
        "its swing."
    )
    lifting = None
    if terms.entry_cost_per_mwh:
        lifting = (float(terms.entry_cost_per_mwh), kinds.price_per_mwh(0.0, terms.price_unit)[1])
        said.append(
            f"{name}: its entry cost of {lifting[0]:g} {lifting[1]} per MWh is counted in what "
            "a take costs."
        )
    return _Swing(low, high, tuple(said), lifting)


def _lifted_before(session, contract_id: str, first: date, before: date) -> float | None:
    """What a contract delivered from ``first`` to the gas day before ``before``: allocated
    where the allocation is in, nominated where it is not. ``None`` unless every one of those
    gas days has a quantity on record (an unknown take is never taken as the daily quantity)."""

    from sqlalchemy import func

    from eurogas_nexus.db.models import ContractDeliveryRecord as Delivered

    quantity = func.coalesce(Delivered.allocated_mwh, Delivered.nominated_mwh)
    days, total = (
        session.query(func.count(quantity), func.sum(quantity))
        .filter(Delivered.contract_id == contract_id)
        .filter(Delivered.gas_day >= first)
        .filter(Delivered.gas_day < before)
        .one()
    )
    return float(total or 0.0) if int(days or 0) == (before - first).days else None


def obliged_share(contract: Any) -> tuple[Any, float] | None:
    """A tender's terms and the MWh a gas day owes of the share the contract obliges the firm
    to lift over its period; ``None`` where it states none above its daily least."""

    from eurogas_nexus.domain.contracts import kinds

    if contract is None:
        return None
    terms = kinds.terms_of(contract.contract_kind, contract.kind_terms)
    if not isinstance(terms, kinds.UpstreamTenderTerms) or not terms.offtake_obligation_pct:
        return None
    share = round(terms.dcq_mwh() * terms.offtake_obligation_pct / 100, 3)
    return (terms, share) if share > terms.min_mwh() + _MOVED else None


def _take_floors(
    session,
    swung: Mapping[str, Any],
    inflows: Sequence[Inflow],
    restrictions: Sequence[Restriction],
    assumptions: _Notes,
) -> list[TakeFloor]:
    """The share of its quantity a contract obliges the firm to lift, held over the plan's gas
    days together and not day by day (WB-20).

    ``swung`` is each inflow whose take is a choice on some gas day, with its contract. Each
    gas day of the contract's period owes the share of the daily quantity. What the gas days
    of the period before the plan lifted less, or more, than that comes from the delivery
    record (``contract_daily_deliveries``) and is spread evenly over the rest of the period:
    the plan's gas days carry their part of it. So the plan keeps the firm on a straight line
    to what the period obliges; leaving more for later, or catching up sooner, would be a bet
    on prices the plan does not hold.
    """

    floors: list[TakeFloor] = []
    for identity, contract in sorted(swung.items()):
        found = obliged_share(contract)
        if found is None:
            continue
        terms, share = found
        days = sorted(
            item.day
            for item in inflows
            if item.inflow_id == identity and terms.period_start <= item.day <= terms.period_end
        )
        if not days:
            continue
        name = str(contract.contract_name or contract.contract_id)
        first, last = days[0], days[-1]
        behind, carried = 0.0, 0.0
        if first > terms.period_start:
            lifted = _lifted_before(session, str(contract.contract_id), terms.period_start, first)
            if lifted is None:
                assumptions.add(
                    f"{name}: its takes before {first:%d %b} are not all on record, so the share "
                    "the contract obliges the firm to lift is counted from that gas day."
                )
            else:
                behind = share * (first - terms.period_start).days - lifted
                left = (terms.period_end - first).days + 1
                carried = behind * ((last - first).days + 1) / left
        floor = TakeFloor(
            identity,
            first,
            last,
            share,
            round(carried, 3),
            outage_relieves=bool(terms.field_outage_force_majeure),
            label=name,
        )
        floors.append(floor)
        whole = Book(
            CURRENCY, tuple(days), inflows=tuple(inflows), restrictions=tuple(restrictions)
        )
        asked, most = floor_owed(whole, floor)
        ran = ""
        if abs(behind) > _MOVED:
            ran = (
                f" Its takes before {first:%d %b} ran {abs(behind):,.0f} MWh "
                f"{'behind' if behind > 0 else 'ahead of'} that share"
            )
            if last < terms.period_end:
                ran += (
                    f", {'made up' if behind > 0 else 'used'} evenly over the rest of its "
                    f"period: {abs(carried):,.0f} MWh in these gas days"
                )
            ran += "."
        assumptions.add(
            f"{name}: its takes from {first:%d %b} to {last:%d %b} add up to at least "
            f"{min(asked, most):,.0f} MWh, which keeps the firm at the "
            f"{terms.offtake_obligation_pct:g}% of its daily quantity the contract obliges it "
            f"to lift over its period.{ran}"
        )
        if asked - most > _MOVED:
            assumptions.add(
                f"{name}: its most to {last:%d %b} leaves {asked - most:,.0f} MWh of that share "
                + (
                    "to make up later in its period."
                    if last < terms.period_end
                    else "not lifted by the end of its period."
                )
            )
    return floors


def _formula_price(
    session, caller, money: _Money, contract: Any, day: date, today: date
) -> tuple[float | None, str]:
    """A contract's price for one gas day by its own formula, in EUR per MWh, and what to say
    about it: how it was read, or why there is none.

    A day-ahead index of the delivery day is not published when the take is chosen: it is
    read as the middle of that hub's bid and ask for the gas day (the month's, where the gas
    day has none of its own), in the same snapshot the plan trades at. Every other index is
    read as the contract pricing reads it (``application/contract_pricing``): its published
    closes over the formula's window. In the sentence returned with a price, ``{days}`` stands
    for the gas days it holds on.
    """

    import json

    from eurogas_nexus.domain.contracts import kinds

    name = str(contract.contract_name or contract.contract_id)
    terms = kinds.terms_of(contract.contract_kind, contract.kind_terms)
    try:
        notes = json.loads(contract.notes or "{}")
    except ValueError:
        notes = {}
    formula, why = kinds.price_terms_for(
        contract.contract_kind,
        terms,
        contract_price=contract.contract_price_gbp_mwh,
        currency=contract.contract_price_currency,
        index_basis=notes.get("index_basis") if isinstance(notes, dict) else None,
    )
    if formula is None:
        return None, str(why or "no price recorded")
    price, said, _result = terms_price(session, caller, money, formula, name, day, today)
    return price, said


def _index_lookup(session, caller, today: date):
    """The contract pricing's index reader for ``caller`` on ``today``: inside one composed
    read (``db/read_once``) one reader for every formula, so the forward curve it builds for
    a month not published yet is built once."""

    from eurogas_nexus.application.contract_pricing import IndexLookup
    from eurogas_nexus.db.read_once import once

    try:
        hash(caller)
    except TypeError:
        return IndexLookup(session, caller, today=today)
    return once(
        session, "index_lookup", (caller, today), lambda: IndexLookup(session, caller, today=today)
    )


def terms_price(
    session, caller, money: _Money, formula: Any, name: str, day: date, today: date
) -> tuple[float | None, str, Any]:
    """A price formula (``price-terms/v1``) for one gas day, in EUR per MWh, read as a
    contract's is (``_formula_price``), what to say about it, and the formula's evaluation
    (``price_terms.PriceResult``: its words, inputs and their class)."""

    from eurogas_nexus.domain.contracts import kinds
    from eurogas_nexus.domain.contracts.price_terms import IndexPoint, evaluate

    published = _index_lookup(session, caller, today)
    estimated: list[tuple[str, str]] = []

    def lookup(index, first: date, last: date):
        hub = index.index.upper()
        if index.product == "day_ahead" and index.averaging == "delivery_day" and first == last:
            mid = money.day_mid(hub, first)
            if mid is None:
                return None
            estimated.append((hub, mid[2]))
            return IndexPoint(
                value=mid[0],
                unit=f"{mid[1]}/MWh",
                input_class="indicative",
                source_ref=f"valuation snapshot: {hub} bid and ask for the {mid[2]}",
                as_of=today.isoformat(),
            )
        return published(index, first, last)

    result = evaluate(formula, day, day, lookup)
    if result.value is None:
        return None, "; ".join(result.missing) or "no price recorded", result
    amount, currency = kinds.price_per_mwh(float(result.value), result.unit)
    rate = money.rate(currency, day)
    if rate is None:
        return None, f"no {currency}/{CURRENCY} rate held", result
    if estimated:
        hub, basis = estimated[0]
        said = (
            f"{name}: its price follows the {hub} day-ahead index, not published yet for "
            f"{{days}}; planned at the middle of {hub}'s bid and ask for the {basis}, with the "
            "contract's premium or discount."
        )
    else:
        said = f"{name}: priced by its formula for {{days}} ({result.words})."
    return amount * rate, said, result


def _names(names: list[str], limit: int = 6) -> str:
    shown = ", ".join(names[:limit])
    return shown if len(names) <= limit else f"{shown} and {len(names) - limit} more"


def _endable(
    session,
    caller,
    money: _Money,
    contracts: Mapping[str, Any],
    legs: Mapping[str, list],
    flows: Mapping[str, list[tuple[str, str, date, float, bool]]],
    days: list[date],
    today: date,
    assumptions: _Notes,
    left_out: _Notes,
) -> tuple[Endable, ...]:
    """The contracts of the book the firm may end early, each with what is known outside
    the plan: the first gas day without it, its fee, and what the rest of its term is worth
    after the plan's last gas day.

    ``flows`` are a contract's lines in the run: ``(side, flow id, gas day, MWh, priced)``.
    A contract with no terms for ending it recorded, with no end date, with a line or a
    month that has no price, or with no rate for its fee is named and not valued (AGENTS.md
    rule 19).
    """

    from calendar import monthrange

    from eurogas_nexus.domain.contracts import kinds

    found: list[Endable] = []
    unrecorded: list[str] = []
    for contract_id in sorted(contracts):
        contract = contracts[contract_id]
        ref = f"contract:{contract_id}"
        own, lines = legs.get(ref) or [], flows.get(ref) or []
        if not own and not lines:
            continue
        name = str(contract.contract_name or contract_id)
        terms = kinds.terms_of(contract.contract_kind, contract.kind_terms)
        ending = kinds.ending_of(terms, currency=contract.contract_price_currency)
        if ending is None:
            unrecorded.append(name)
            continue
        if any(leg.open_ended for leg in own):
            # Its price leg stops where the plan does, not where the contract does.
            left_out.add(
                f"{name}: ending it is not valued (it runs with no end date recorded, so "
                "the rest of its term has no value to compare)."
            )
            continue
        # Today's gas is nominated: the first gas day without the contract is tomorrow's at
        # the earliest.
        first = today + timedelta(days=max(ending.notice_days, 1))
        last = max([leg.last_gas_day for leg in own] + [line[2] for line in lines])
        if first > last:
            left_out.add(
                f"{name}: its term is over before a notice given today would run out; "
                "ending it is not valued."
            )
            continue
        inside = [line for line in lines if line[2] >= first]
        why = "its price is not read" if any(not line[4] for line in inside) else ""
        mwh = sum(line[3] for line in inside)
        after = 0.0
        lifting = getattr(terms, "entry_cost_per_mwh", None) or 0.0
        cursor = max(first, days[-1] + timedelta(days=1))
        while not why and cursor <= last:
            month_end = cursor.replace(day=monthrange(cursor.year, cursor.month)[1])
            leg = next(
                (item for item in own if item.first_gas_day <= cursor <= item.last_gas_day),
                None,
            )
            if leg is None:
                cursor = month_end + timedelta(days=1)
                continue
            # One month's price at a time, and no further than this leg runs.
            until = min(month_end, last, leg.last_gas_day)
            count = (until - cursor).days + 1
            bought = leg.mwh_per_day > 0
            price, reason = money.line_price(own, leg.hub, cursor)
            if price is None:
                price, reason = _formula_price(session, caller, money, contract, cursor, today)
            if price is not None and lifting and bought:
                rate = money.rate(kinds.price_per_mwh(0.0, terms.price_unit)[1], cursor)
                price = None if rate is None else price + float(lifting) * rate
                reason = "no rate held for its entry cost"
            mid = money.day_mid(leg.hub, cursor)
            rate = None if mid is None else money.rate(mid[1], cursor)
            if price is None:
                why = f"{reason} for {cursor:%b %Y}"
            elif mid is None or rate is None:
                why = f"no {leg.hub} price held for {cursor:%b %Y}"
            else:
                # Kept, a bought MWh is worth the hub's price less the contract's; a sold
                # one the contract's less the hub's. Ending gives that up.
                kept = (mid[0] * rate - price) * (1 if bought else -1)
                after -= kept * abs(leg.mwh_per_day) * count
                mwh += abs(leg.mwh_per_day) * count
            cursor = until + timedelta(days=1)
        rate = money.rate(ending.currency, today)
        if not why and rate is None:
            why = f"no {ending.currency}/{CURRENCY} rate held for its fee"
        if why:
            left_out.add(f"{name}: ending it is not valued ({why}).")
            continue
        found.append(
            Endable(
                contract_id=contract_id,
                label=name,
                first_day=first,
                last_day=last,
                notice_days=ending.notice_days,
                mwh=round(mwh, 3),
                fee=round((ending.fee + ending.fee_per_mwh * mwh) * rate, 2),
                after_plan=round(after, 2),
                drop=tuple((line[0], line[1], line[2]) for line in inside),
            )
        )
    if unrecorded:
        left_out.add(
            f"No terms for ending it early are recorded for {_names(unrecorded)}; "
            "ending a contract without them is not valued."
        )
    if len(found) > MAX_ENDINGS:
        left_out.add(
            f"Ending is valued for {MAX_ENDINGS} contracts a run; not valued this run: "
            f"{_names([item.label for item in found[MAX_ENDINGS:]])}."
        )
        found = found[:MAX_ENDINGS]
    if found:
        assumptions.add(
            "Ending a contract is valued beside the plan, never as a step of it: the plan "
            "without the contract from the gas day its notice runs out, what the rest of its "
            "term is worth after the plan's last gas day at the hub's month prices (at its "
            "full daily quantity, not discounted), less its recorded fee."
        )
    return tuple(found)


def _cash_out(
    session,
    money: _Money,
    hubs: Iterable[str],
    days: list[date],
    today: date,
    hub_books: Mapping[str, Mapping[str, float]],
    assumptions: _Notes,
    left_out: _Notes,
    memo: dict | None = None,
) -> tuple[list[CashOut], list[dict[str, Any]]]:
    """What an imbalance at each hub settles at, per gas day, as Gas days reads it.

    The system operator's newest published cash-out as of today where it is held, else the
    approved assumption set in force on the gas day (``gas_day.cash_out_assumption``): a
    premium a short position pays over the day's price and a discount a long one takes. The
    day's price is the middle of the hub's bid and ask, as the plan trades that day.
    """

    from eurogas_nexus.application.gas_day import _published_cash_out, cash_out_assumption
    from eurogas_nexus.domain.ontology.markets import quote_currency

    rows: list[CashOut] = []
    said: list[dict[str, Any]] = []
    memo = {} if memo is None else memo
    for hub in hubs:
        currency = quote_currency(hub)
        books = sorted(hub_books.get(hub, {}), key=lambda book: -hub_books[hub][book])
        published = _published_cash_out(session, hub, today)
        if published and published.get("currency") != currency:
            published = None
        first: dict[str, Any] | None = None
        for day in days:
            if published:
                found = {
                    "hub": hub,
                    "basis": "published",
                    "source": f"{published['source_system']}, gas day {published['gas_day']}",
                    "currency": currency,
                    "short_premium": float(published["short_premium"]),
                    "long_discount": float(published["long_discount"]),
                }
            else:
                held = cash_out_assumption(session, books, hub, day, memo=memo)
                if not held or "set" not in held:
                    if not books:
                        # No line of the book sits at this hub: nothing of it is settled there.
                        continue
                    left_out.on(
                        f"{hub}: no cash-out premium held for {{days}}; gas left long there "
                        "is not valued and firm gas is served ahead of everything else",
                        day,
                    )
                    continue
                found = {
                    "hub": hub,
                    "basis": "assumption",
                    "source": f"{held['set']} v{held['version']}",
                    "currency": currency,
                    "short_premium": held["short_premium"],
                    "long_discount": held["long_discount"],
                }
            bid, _bid_depth, _bid_basis = money.quote(hub, day, "bid")
            ask, _ask_depth, _ask_basis = money.quote(hub, day, "ask")
            rate = money.rate(currency, day)
            if bid is None or ask is None or rate is None:
                left_out.on(
                    f"{hub}: no price held for {{days}} to settle an imbalance at; gas left "
                    "long there is not valued",
                    day,
                )
                continue
            middle = (bid + ask) / 2
            short = found["short_premium"]
            long_ = found["long_discount"]
            rows.append(
                CashOut(
                    node=hub,
                    day=day,
                    long_price=(
                        None if long_ is None else round(max(middle - long_ * rate, 0.0), 6)
                    ),
                    short_price=None if short is None else round(middle + short * rate, 6),
                    label=hub,
                )
            )
            first = first or found
        if first is not None:
            said.append(first)
    if rows:
        assumptions.add(
            "Gas the plan cannot place or cover at a hub is left to cash-out, at the gas day's "
            "price less the discount when long and plus the premium when short: the system "
            "operator's newest published prices where held, else the approved assumption set."
        )
    return rows, said


def compose(
    session,
    *,
    now: datetime,
    demo_desk: bool | None = None,
    horizon_days: int = HORIZON_DAYS,
) -> Composed:
    """Read the firm's whole book over the horizon into one run's input."""

    from eurogas_nexus.db.read_once import reads_once

    # One read that writes nothing: what every cargo's plan reads again (terminal terms,
    # assumption versions, cargo contracts) is read once (``db/read_once``).
    with reads_once():
        return _compose(session, now=now, demo_desk=demo_desk, horizon_days=horizon_days)


def _compose(session, *, now: datetime, demo_desk: bool | None, horizon_days: int) -> Composed:
    from eurogas_nexus.application.caller import firm_caller
    from eurogas_nexus.application.gas_day import active_outages, gas_day_view
    from eurogas_nexus.application.market_access import PLANNED_KINDS, read_access
    from eurogas_nexus.application.opportunity_reads import held_capacity
    from eurogas_nexus.application.pipeline_outages import effective, links
    from eurogas_nexus.application.position_inputs import ladder_inputs
    from eurogas_nexus.application.route_tariff_cost import (
        COMMODITY_PRODUCT,
        FUEL_PRODUCT,
        RouteCost,
        RouteLeg,
        flow_charges,
        load_route_capacity,
        marginal_route_cost,
        tariff_rows,
    )
    from eurogas_nexus.application.valuation_snapshot import open_valuation_snapshot
    from eurogas_nexus.application.whole_book_hedges import floating_indexes, paper_hedges
    from eurogas_nexus.application.whole_book_limits import book_names, read_mandates
    from eurogas_nexus.db.models import LngDeliveryObligationRecord, PipelineSupplyRecord
    from eurogas_nexus.db.models.lng_positions import RegasSlotRecord
    from eurogas_nexus.domain.market.fx_forward import Delivery
    from eurogas_nexus.domain.market.gas_day import gas_day_label
    from eurogas_nexus.reference_data.outage_aliases import name_key
    from eurogas_nexus.security.portfolio_scope import firm_wide_scope

    moment = _aware(now)
    assumptions, left_out = _Notes(), _Notes()
    sources: dict[str, dict[str, Any]] = {}
    inflows: list[Inflow] = []
    outflows: list[Outflow] = []
    restrictions: list[Restriction] = []
    replaced: list[dict[str, Any]] = []
    books: set[str] = set()
    uncharged: list[str] = []
    indexed: list[dict[str, Any]] = []
    with firm_wide_scope():
        caller = firm_caller(session=session)
        today = date.fromisoformat(gas_day_label(moment))
        days = [today + timedelta(days=offset) for offset in range(horizon_days)]
        inputs = ladder_inputs(caller, today, today, days[-1], now=moment, prices=False)
        view = gas_day_view(session, caller, now=moment, inputs=inputs, days=days, all_books=True)
        # The run asks the prices of its own gas days and months of a long look-back: they
        # are read a delivery month at a time (the same prices).
        reader = open_valuation_snapshot(
            session, caller=caller, as_of_utc=moment, demo_desk=demo_desk, prices_by_month=True
        )
        money = _Money(reader)
        clock = _Clock(session, moment)
        legs = _leg_prices(inputs)
        outages = active_outages(session, caller, moment, days)
        # Where the organisation may act (WB-12). What it already holds is never asked.
        access = read_access(session)
        # What the traders' mandates still allow at each hub (WB-19).
        mandates = read_mandates(session, inputs, today)
        held_routes = held_capacity(session, [])
        # Imported bookings are the record of what is held: a route record over the same
        # crossing is the same capacity and is not counted beside them.
        booked_routes = _booked_routes(session, days, moment, left_out)
        for booked in booked_routes:
            books.update(booked["book_ids"])
            for route in held_routes:
                if _same_crossing(route, booked):
                    assumptions.add(
                        f"{route['route_name']}: the imported capacity bookings cover this "
                        "crossing; the plan takes them as the capacity held."
                    )
        held_routes = [
            route
            for route in held_routes
            if not any(_same_crossing(route, booked) for booked in booked_routes)
        ] + booked_routes
        stores = _held_stores(session, money, days, moment, today, assumptions, left_out)
        # A hub with exactly one planned facility: the scheduled moves there are its plan.
        store_at: dict[str, Store | None] = {}
        for store in stores:
            store_at[store.node] = None if store.node in store_at else store
        scheduled: dict[tuple[str, date], dict[str, Any]] = {}

        # ---- the gas days' lines: one fixed inflow or outflow per line and day
        merged: dict[tuple[date, str, str, str], dict[str, Any]] = {}
        for day, line in _lines(view, days):
            entry = merged.setdefault(
                (day, line.ref, line.hub, line.direction),
                {"line": line, "mwh": 0.0, "taken": 0.0, "worst": None},
            )
            entry["mwh"] += float(line.mwh)
            for item in line.adjustments:
                if item.kind == "outage" and item.mwh > 0:
                    entry["taken"] += float(item.mwh)
                    entry["worst"] = item
        # A scheduled import and export that pair up on a held route are that route's flow.
        dropped: set[tuple[date, str, str, str]] = set()
        for route in held_routes:
            for day in days:
                exports = [
                    key
                    for key, entry in merged.items()
                    if key[0] == day
                    and key[2] == route["from_hub"]
                    and key[3] == _OUT
                    and entry["line"].kind == "export"
                    and key not in dropped
                ]
                imports = [
                    key
                    for key, entry in merged.items()
                    if key[0] == day
                    and key[2] == route["to_hub"]
                    and key[3] == _IN
                    and entry["line"].kind == "import"
                    and key not in dropped
                ]
                sent = sum(merged[key]["mwh"] for key in exports)
                received = sum(merged[key]["mwh"] for key in imports)
                if exports and imports and abs(sent - received) <= _PAIRED:
                    dropped.update(exports)
                    dropped.update(imports)
                    replaced.append(
                        {
                            "route": route["route_id"],
                            "label": route["route_name"],
                            "day": day.isoformat(),
                            "mwh": round(sent, 3),
                        }
                    )
        # A cargo whose send-out is planned at a slot is that send-out: the daily line of the
        # cargo contract that names it is the same gas and is not counted beside it.
        cargoes = _CargoCosts(session, caller, money, inputs.contracts, days, today, moment)
        for cargo_id, contract in sorted(cargoes.contracts.items()):
            own = [
                key
                for key in merged
                if key[1] == f"contract:{contract.contract_id}" and key not in dropped
            ]
            if own and cargoes.sends_out(cargo_id):
                dropped.update(own)
                assumptions.add(
                    f"{contract.contract_name or contract.contract_id}: its gas is its cargo's "
                    "send-out; the contract's own daily line is not counted beside it."
                )
        # Per hub, the gas of each book there: whose fee to trade is read first.
        fee_books: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for key, entry in merged.items():
            if key not in dropped and entry["line"].book_id:
                fee_books[key[2]][entry["line"].book_id] += entry["mwh"]
        fees = _TradeFees(session, money, fee_books)
        # ---- cargoes at LNG terminals: the run sets their send-out itself
        terminals = _terminals(
            session,
            merged,
            money,
            days,
            moment,
            outages,
            sources,
            assumptions,
            left_out,
            access,
            fees,
            cargoes,
        )
        books |= terminals.books
        restrictions.extend(terminals.restrictions)
        used: set[tuple[str, date]] = set()
        #: The slots a cargo's send-out is read from, each read once.
        slots: dict[str, Any] = {}
        contract_refs: set[str] = set()
        # Per hub, the gas of each book there: whose cash-out assumptions are read first.
        hub_books: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        # Per hub, every book with a line, a slot, a delivery or a supply there: whose
        # mandates a trade at the hub is held to.
        books_at: dict[str, set[str]] = defaultdict(set)
        for hub, found in terminals.hub_books.items():
            books_at[hub] |= found
        contracts = {str(row.contract_id): row for row in inputs.contracts}
        # Per contract, its lines in the run: (side, flow id, gas day, MWh, priced).
        contract_flows: dict[str, list[tuple[str, str, date, float, bool]]] = defaultdict(list)
        # Each inflow whose take is a choice on some gas day, with its contract.
        swung: dict[str, Any] = {}
        # A contract with one line in on a gas day: that line is its whole take.
        lines_in: dict[tuple[str, date], int] = defaultdict(int)
        for key in merged:
            if key[3] == _IN and key not in dropped:
                lines_in[(key[1], key[0])] += 1
        for (day, ref, hub, direction), entry in sorted(
            merged.items(), key=lambda item: (item[0][0], item[0][1], item[0][2], item[0][3])
        ):
            if (day, ref, hub, direction) in dropped:
                continue
            if direction == _IN and ref in terminals.planned:
                continue
            line = entry["line"]
            if line.kind in _STORE_MOVES:
                store = store_at.get(hub)
                if store is not None:
                    # The run sets this facility's moves itself; the schedule is kept to
                    # show beside them.
                    if line.book_id:
                        books.add(line.book_id)
                        books_at[hub].add(line.book_id)
                    move = scheduled.setdefault(
                        (store.store_id, day),
                        {
                            "store": store.store_id,
                            "label": store.label,
                            "day": day.isoformat(),
                            "injection_mwh": 0.0,
                            "withdrawal_mwh": 0.0,
                        },
                    )
                    side = _STORE_MOVES[line.kind]
                    move[side] = round(move[side] + entry["mwh"], 3)
                    continue
                left_out.add(
                    f"{line.label or ref}: a scheduled storage move at {hub}, where no "
                    "planned storage facility stands alone; kept as scheduled"
                )
            if line.kind in _ROUTE_KINDS:
                left_out.add(
                    f"{line.label}: a scheduled {line.kind} with no matching flow on a held "
                    "route; kept as scheduled"
                )
            identity = ref if (ref, day) not in used else f"{ref}@{hub}:{direction}"
            used.add((identity, day))
            contract_refs.add(ref)
            if line.book_id:
                books.add(line.book_id)
                books_at[hub].add(line.book_id)
                hub_books[hub][line.book_id] += entry["mwh"]
            price, why = (
                money.line_price(legs[ref], hub, day)
                if ref in legs
                else (None, "no price recorded")
            )
            cargo_id = None
            if price is None and direction == _IN and ref.startswith("lng:"):
                # A cargo's send-out: what the cargo costs, where its contract says.
                slot_id = ref.split(":", 1)[1]
                if slot_id not in slots:
                    slots[slot_id] = session.get(RegasSlotRecord, slot_id)
                slot = slots[slot_id]
                cargo_id = slot.cargo_id if slot is not None else None
                if cargo_id:
                    price = cargoes.cost(cargo_id, str(slot.terminal_name), line.label or ref)
            quantity = round(entry["mwh"] + entry["taken"], 3)
            # What the desk expects to flow now (an outage already taken off).
            expected = round(entry["mwh"], 3)
            swing = None
            if direction == _IN and ref.startswith("contract:") and lines_in[(ref, day)] == 1:
                contract = contracts.get(ref.split(":", 1)[1])
                swing = _swing(contract, expected, day, today, assumptions, clock, line.hub)
                if swing is not None:
                    # A take that is a choice needs what one more MWh costs: the contract's
                    # price (by its formula where it floats) and what lifting it costs.
                    cost, said = price, ""
                    if cost is None:
                        cost, said = _formula_price(session, caller, money, contract, day, today)
                    if cost is not None and swing.lifting is not None:
                        rate = money.rate(swing.lifting[1], day)
                        cost, said = (
                            (None, f"no {swing.lifting[1]}/{CURRENCY} rate held")
                            if rate is None
                            else (cost + swing.lifting[0] * rate, said)
                        )
                    if cost is None:
                        left_out.add(f"{line.label or ref}: its swing is not planned ({said})")
                        swing = None
                    else:
                        price = cost
                        swung[identity] = contract
                        for sentence in (said, *swing.said):
                            if sentence:
                                assumptions.on(sentence, day)
            if price is None and not cargo_id:
                left_out.add(f"{line.label or ref}: not priced ({why}); taken as scheduled")
            if cargo_id and price is not None:
                for index_hub, weight in floating_indexes(cargoes.contracts[cargo_id], day, today):
                    indexed.append(
                        {
                            "side": "in",
                            "flow": identity,
                            "day": day.isoformat(),
                            "hub": index_hub,
                            "weight": weight,
                        }
                    )
            if ref.startswith("contract:"):
                side = "in" if direction == _IN else "out"
                contract_flows[ref].append((side, identity, day, quantity, price is not None))
                priced_by = contracts.get(ref.split(":", 1)[1])
                if priced_by is not None:
                    # Gas at an index not published yet moves with that hub's price.
                    for index_hub, weight in floating_indexes(priced_by, day, today):
                        indexed.append(
                            {
                                "side": side,
                                "flow": identity,
                                "day": day.isoformat(),
                                "hub": index_hub,
                                "weight": weight,
                            }
                        )
            if direction == _IN:
                least, most = (swing.least, swing.most) if swing else (quantity, quantity)
                inflows.append(
                    Inflow(
                        inflow_id=identity,
                        kind=(
                            "lng"
                            if ref.startswith("lng:")
                            else _INFLOW_KIND.get(line.kind, "contract")
                        ),
                        node=hub,
                        day=day,
                        maximum_mwh=max(most, least),
                        minimum_mwh=least,
                        cost_per_mwh=round(price, 6) if price is not None else 0.0,
                        priced=price is not None,
                        label=line.label or ref,
                        book_id=line.book_id or "",
                        scheduled_mwh=expected if swing else None,
                    )
                )
                worst = entry["worst"]
                if worst is not None and entry["taken"] > 0:
                    restriction_id = f"outage:{worst.ref}"
                    restrictions.append(
                        Restriction(
                            restriction_id=restriction_id,
                            target="inflow",
                            target_id=identity,
                            first_day=day,
                            last_day=day,
                            maximum_mwh=round(entry["mwh"], 3),
                            kind="outage",
                            label=worst.label,
                            reference=worst.source_reference or "",
                        )
                    )
                    sources.setdefault(
                        restriction_id,
                        {
                            "source": worst.source,
                            "message_id": worst.ref,
                            "version": worst.version,
                            "asset": worst.label,
                            "reference": worst.source_reference or "",
                        },
                    )
            else:
                outflows.append(
                    Outflow(
                        outflow_id=identity,
                        kind=_OUTFLOW_KIND.get(line.kind, "obligation"),
                        node=hub,
                        day=day,
                        maximum_mwh=quantity,
                        firm_mwh=quantity,
                        value_per_mwh=round(price, 6) if price is not None else 0.0,
                        priced=price is not None,
                        label=line.label or ref,
                        book_id=line.book_id or "",
                    )
                )

        # ---- contracts the firm may end early
        endable = _endable(
            session,
            caller,
            money,
            contracts,
            legs,
            contract_flows,
            days,
            today,
            assumptions,
            left_out,
        )

        # ---- firm deliveries and pipeline supplies recorded for a book
        for row in (
            session.query(LngDeliveryObligationRecord)
            .filter(
                LngDeliveryObligationRecord.first_gas_day <= days[-1],
                LngDeliveryObligationRecord.last_gas_day >= days[0],
            )
            .order_by(LngDeliveryObligationRecord.obligation_id)
        ):
            if row.contract_id and f"contract:{row.contract_id}" in contract_refs:
                continue
            if not row.hub or not row.mwh_per_day or row.mwh_per_day <= 0:
                continue
            books.add(row.book_id)
            books_at[str(row.hub)].add(row.book_id)
            label = f"Delivery to {row.counterparty}" if row.counterparty else row.obligation_id
            for day in days:
                if not row.first_gas_day <= day <= row.last_gas_day:
                    continue
                quantity = float(row.mwh_per_day)
                outflows.append(
                    Outflow(
                        outflow_id=f"obligation:{row.obligation_id}",
                        kind="obligation",
                        node=row.hub,
                        day=day,
                        maximum_mwh=quantity,
                        firm_mwh=quantity if row.firm else 0.0,
                        shortfall_cost_per_mwh=(
                            None if row.penalty_eur_mwh is None else float(row.penalty_eur_mwh)
                        ),
                        priced=False,
                        label=label,
                        book_id=row.book_id,
                    )
                )
            left_out.add(f"{label}: no price recorded for the delivery; its firm part is planned")
        supplies = [
            row
            for row in session.query(PipelineSupplyRecord)
            .filter(
                PipelineSupplyRecord.first_gas_day <= days[-1],
                PipelineSupplyRecord.last_gas_day >= days[0],
            )
            .order_by(PipelineSupplyRecord.supply_id)
            if not (row.contract_id and f"contract:{row.contract_id}" in contract_refs)
            and row.hub
            and row.mwh_per_day
            and row.mwh_per_day > 0
        ]
        held_links = links(session, [row.supply_id for row in supplies]) if supplies else {}
        for row in supplies:
            books.add(row.book_id)
            books_at[str(row.hub)].add(row.book_id)
            identity = f"supply:{row.supply_id}"
            state = effective(row, held_links.get(row.supply_id, []))
            curtailed = dict(state.curtailed)
            asset = next(
                (
                    str(item.get("asset_name"))
                    for item in row.depends_on or []
                    if isinstance(item, Mapping) and item.get("asset_name")
                ),
                row.label,
            )
            if row.cost_eur_mwh is None:
                left_out.add(f"{row.label}: no cost recorded; taken as scheduled")
            for day in days:
                if not row.first_gas_day <= day <= row.last_gas_day:
                    continue
                quantity = float(row.mwh_per_day)
                inflows.append(
                    Inflow(
                        inflow_id=identity,
                        kind="pipeline",
                        node=row.hub,
                        day=day,
                        maximum_mwh=quantity,
                        minimum_mwh=quantity,
                        cost_per_mwh=float(row.cost_eur_mwh or 0.0),
                        priced=row.cost_eur_mwh is not None,
                        label=row.label,
                        book_id=row.book_id,
                    )
                )
                cut = float(curtailed.get(day, 0.0))
                if cut <= 0:
                    continue
                said = state.by_day.get(day.isoformat(), "")
                message = said.split()[1] if said.startswith("REMIT ") else ""
                restriction_id = f"outage:{message}" if message else f"curtailment:{row.supply_id}"
                restrictions.append(
                    Restriction(
                        restriction_id=restriction_id,
                        target="inflow",
                        target_id=identity,
                        first_day=day,
                        last_day=day,
                        maximum_mwh=round(max(quantity - cut, 0.0), 3),
                        kind="outage" if message else "curtailment",
                        label=asset,
                        reference=said,
                    )
                )
                sources.setdefault(
                    restriction_id,
                    {
                        "source": "REMIT" if message else "entered by hand",
                        "message_id": message,
                        "asset": asset,
                        "reference": said,
                    },
                )

        # ---- what the book could trade and move
        volume: dict[date, float] = {}
        for day in days:
            # A cargo reaches its hub through the terminal's send-out, not all at once.
            received = sum(item.maximum_mwh for item in inflows if item.day == day) + sum(
                item.capacity_mwh for item in terminals.links if item.day == day
            )
            delivered = sum(item.maximum_mwh for item in outflows if item.day == day)
            stored = sum(
                max(item.injection_limit_mwh, item.withdrawal_limit_mwh) for item in stores
            )
            volume[day] = round(max(received, delivered) + stored, 3)
        lines_held = bool(inflows or outflows or terminals.records)
        if not lines_held:
            # Storage alone is not a book to re-plan: with no line, nothing is planned.
            stores, scheduled = [], {}
        hubs = (
            sorted(
                {item.node for item in inflows}
                | {str(item["hub"]) for item in terminals.records}
                | {item.node for item in outflows}
                | {item.node for item in stores}
                | {route[end] for route in held_routes for end in ("from_hub", "to_hub")}
            )
            if lines_held
            else []
        )
        from eurogas_nexus.application.whole_book_steps import NOW_DAYS

        # A terminal's send-out is nominated into its hub: the hub's cut-offs stand for it.
        at_hub = {hub: hub for hub in hubs} | {
            str(item["node"]): str(item["hub"]) for item in terminals.records
        }
        cutoffs = {
            f"{node}:{day.isoformat()}": found
            for node, hub in sorted(at_hub.items())
            for day in days[:NOW_DAYS]
            if (found := clock.ahead(hub, day)) is not None
        }
        for key, found in cutoffs.items():
            # What today can still move is counted from the next re-nomination cycle: where
            # the hub's cut-offs are the network code's, today's nominations carry that hour.
            if key.endswith(f":{today.isoformat()}") and found["next"]["basis"] == "assumption":
                cutoffs[key] = found | {
                    "cycle": found["next"] | {"at_utc": clock.cycle().isoformat(), "key": "cycle"}
                }
        if cutoffs:
            assumptions.add(
                "Each step carries its hub's nomination cut-off as Gas days shows it; storage "
                "and terminal operators' own times and capacity auction closing times are not "
                "read."
            )
        inflows.extend(terminals.inflows)
        for item in terminals.inflows:
            cargo_id = terminals.cargo_flows.get(item.inflow_id)
            if cargo_id and item.priced:
                # A cargo priced on a hub index not published yet moves with that hub.
                for index_hub, weight in floating_indexes(
                    cargoes.contracts[cargo_id], item.day, today
                ):
                    indexed.append(
                        {
                            "side": "in",
                            "flow": item.inflow_id,
                            "day": item.day.isoformat(),
                            "hub": index_hub,
                            "weight": weight,
                        }
                    )
        cargoes.say(assumptions, left_out)
        markets: list[Market] = []
        basis: dict[str, str] = {}
        no_depth: list[str] = []
        stated_depth: list[str] = []
        stated_simulated: set[bool] = set()
        wider: set[str] = set()
        month_in_delivery = False
        first_ask: dict[str, float] = {}
        # A hub where a book under no mandate has lines is not held to the others' mandates.
        unheld = {hub: found for hub in hubs if (found := mandates.unheld(books_at.get(hub, ())))}
        for hub in hubs:
            for day in days:
                state = access.state("hub", hub, day)
                if state != "in_force":
                    left_out.on(f"{hub}: {access.said(state)} on {{days}}; no trade planned", day)
                    continue
                if hub not in unheld and not mandates.allows(hub, day):
                    left_out.on(
                        f"{hub}: no trader's mandate in force allows a physical trade there "
                        "for {days}; no trade planned",
                        day,
                    )
                    continue
                if clock.closed(hub, day):
                    left_out.on(
                        f"{hub}: the last re-nomination for {{days}} has passed; no trade "
                        "planned, and what is open there goes to cash-out",
                        day,
                    )
                    continue
                bid, bid_depth, bid_basis = money.quote(hub, day, "bid")
                ask, ask_depth, ask_basis = money.quote(hub, day, "ask")
                if bid is None or ask is None:
                    left_out.on(f"{hub}: no bid and ask held for {{days}}; no trade planned", day)
                    continue
                if bid > ask:
                    left_out.on(f"{hub}: bid above ask on {{days}}; no trade planned", day)
                    continue
                for side, depth in (("bid", bid_depth), ("ask", ask_depth)):
                    if depth is not None and (hub, day, side) in money.stated_depth:
                        stated_depth.append(f"{hub}:{day.isoformat()}:{side}")
                        stated_simulated.add(money.stated_depth[(hub, day, side)])
                if bid_depth is None or ask_depth is None:
                    no_depth.append(f"{hub}:{day.isoformat()}")
                    assumptions.add(
                        "Where a quote holds no depth, a hub trade is planned up to the book's "
                        "own volume that gas day"
                        + (" and what its storage can move." if stores else ".")
                    )
                widest = basis[f"{hub}:{day.isoformat()}"] = _wider(bid_basis, ask_basis)
                if widest != "gas day":
                    wider.add(widest)
                    if widest == "month" and (day.year, day.month) == (today.year, today.month):
                        month_in_delivery = True
                first_ask.setdefault(hub, ask)
                markets.append(
                    Market(
                        node=hub,
                        day=day,
                        bid=round(bid, 6),
                        ask=round(ask, 6),
                        max_buy_mwh=ask_depth if ask_depth is not None else volume[day],
                        max_sell_mwh=bid_depth if bid_depth is not None else volume[day],
                        label=hub,
                        fee_per_mwh=round(fees.traded(hub, day), 6),
                    )
                )
        if wider:
            assumptions.add(_no_own_price(wider, month_in_delivery))
        if stated_depth:
            assumptions.add(_stated_depth_said(stated_simulated))
        fees.say(assumptions, left_out)
        limits = [
            limit
            for hub in hubs
            if hub not in unheld
            for limit in mandates.limits(hub, [item.day for item in markets if item.node == hub])
        ]
        if markets and not mandates.recorded:
            assumptions.add(
                "No trader's mandate is held: hub trades are not limited to what one allows."
            )
        elif markets:
            traded = {item.node for item in markets}
            for said in book_names(session, unheld, traded):
                assumptions.add(said)

        settled, cash_out_basis = _cash_out(
            session, money, hubs, days, today, hub_books, assumptions, left_out, fees.memo
        )

        route_links: list[Link] = []
        if hubs:
            rows: dict[str, list] = {}

            def rows_for(product: str):
                if product not in rows:
                    rows[product] = tariff_rows(session, product=product)
                return rows[product]

            bookings, orders = load_route_capacity(as_of=moment)
            delivery = Delivery(first=days[0], last=days[0], kind="day_ahead", label="DA")
            gbp = money.rate("GBP", days[0])
            fx = {"GBP": gbp} if gbp else None
            points = _point_index()
            costs: dict[tuple[str, str], Any] = {}

            def cost(source: str, target: str):
                if (source, target) not in costs:
                    try:
                        costs[(source, target)] = marginal_route_cost(
                            source,
                            target,
                            delivery,
                            rows_for,
                            fx=fx,
                            reporting_currency=CURRENCY,
                            bookings=bookings,
                            orders=orders,
                            gas_price=first_ask.get(source),
                        )
                    except (KeyError, ValueError):
                        costs[(source, target)] = None
                return costs[(source, target)]

            flow_rows: list = []

            def own_flow(route: Mapping[str, Any]) -> tuple[float, bool]:
                """A booked crossing's flow charges on its own points: (cost, all held)."""

                if not flow_rows:
                    flow_rows.extend([*rows_for(COMMODITY_PRODUCT), *rows_for(FUEL_PRODUCT)])
                crossing = RouteCost(
                    route["from_hub"],
                    route["to_hub"],
                    True,
                    legs=tuple(
                        RouteLeg(leg.point_key, leg.point_name, leg.tso, leg.direction, leg.role)
                        for leg in route["legs"]
                    ),
                )
                commodity, _pct, fuel, not_held = flow_charges(
                    crossing,
                    flow_rows,
                    days[0],
                    fx=fx,
                    reporting_currency=CURRENCY,
                    gas_price=first_ask.get(route["from_hub"]),
                )
                return (commodity or 0.0) + (fuel or 0.0), not not_held

            for route in held_routes:
                link_id = f"route:{route['route_id']}"
                if "legs" in route:
                    flow_cost, charged = own_flow(route)
                else:
                    found = cost(route["from_hub"], route["to_hub"])
                    flow_cost = float(found.holder) if found is not None else 0.0
                    charged = found is not None and not found.flow_not_held
                if not charged:
                    uncharged.append(link_id)
                    assumptions.add(
                        f"{route['route_name']}: no flow charge is held for every point; "
                        "flowing on the held capacity is planned at what is held."
                    )
                by_day = route.get("capacity_by_day") or dict.fromkeys(
                    days, float(route["capacity_mwh_per_day"])
                )
                for day in days:
                    if by_day.get(day, 0.0) <= 0:
                        continue
                    route_links.append(
                        Link(
                            link_id=link_id,
                            source=route["from_hub"],
                            target=route["to_hub"],
                            day=day,
                            capacity_mwh=by_day[day],
                            cost_per_mwh=round(flow_cost, 6),
                            level="held",
                            label=route["route_name"],
                        )
                    )
                restrictions.extend(
                    _route_outages(
                        link_id,
                        {day: mwh for day, mwh in by_day.items() if mwh > 0},
                        [points.get(key, ("", "")) for key in route["via_points"]],
                        outages,
                        sources,
                    )
                )
            for source in hubs:
                for target in hubs:
                    if source == target:
                        continue
                    found = cost(source, target)
                    chosen = None if found is None else found.choice.chosen
                    if (
                        found is None
                        or found.total is None
                        or chosen is None
                        or not chosen.complete
                        or chosen.currency != CURRENCY
                    ):
                        left_out.add(
                            f"{source} to {target}: no complete tariff route in {CURRENCY}; "
                            "new capacity not offered"
                        )
                        continue
                    link_id = f"capacity:{source}>{target}"
                    label = f"{source} to {target} daily capacity"
                    offered: dict[date, float] = {}
                    for day in days:
                        if volume[day] <= 0:
                            continue
                        # New capacity is booked only with operators the organisation is
                        # registered with: every leg's, the pipeline's own included.
                        shut = next(
                            (
                                (leg.tso, state)
                                for leg in chosen.legs
                                if leg.tso
                                and (
                                    state := access.state(
                                        "tso", [leg.tso, *leg.tso.split("/")], day
                                    )
                                )
                                != "in_force"
                            ),
                            None,
                        )
                        if shut is not None:
                            left_out.on(
                                f"{source} to {target}: new capacity not offered on {{days}} "
                                f"({shut[0]}: {access.said(shut[1])})",
                                day,
                            )
                            continue
                        offered[day] = volume[day]
                        route_links.append(
                            Link(
                                link_id=link_id,
                                source=source,
                                target=target,
                                day=day,
                                capacity_mwh=volume[day],
                                cost_per_mwh=round(float(found.total), 6),
                                level="capacity",
                                label=label,
                            )
                        )
                    restrictions.extend(
                        _route_outages(
                            link_id,
                            offered,
                            [("", name_key(leg.point_name)) for leg in chosen.legs],
                            outages,
                            sources,
                        )
                    )
            if any(item.level == "capacity" for item in route_links):
                assumptions.add(
                    "New daily capacity is priced at the public tariff of the first gas day and "
                    "offered up to the book's own volume that gas day; what the operator still "
                    "has on offer is not read."
                )
    ahead = set(days[SCHEDULED_DAYS:])
    if any(item.day in ahead for item in (*inflows, *outflows)):
        assumptions.add(
            f"Gas days from {min(ahead):%d %b} have no schedule yet: they are planned from the "
            "contracts, cargoes and deliveries recorded for them, and the hub trades planned "
            "there are the ones the desk has still to make."
        )
    not_recorded = access.not_recorded()
    if not_recorded and (inflows or outflows or terminals.records):
        said = [
            {"hub": "hubs", "tso": "TSOs", "terminal": "LNG terminals"}[kind]
            for kind in not_recorded
        ]
        listed = said[0] if len(said) == 1 else f"{', '.join(said[:-1])} and {said[-1]}"
        assumptions.add(
            f"No access list is held for {listed}: the plan is not limited there to where "
            "the organisation is registered."
        )
    with firm_wide_scope():
        paper = paper_hedges(session, inputs, days)
    if paper and markets and mandates.banded:
        assumptions.add(
            "A mandate's hedge band is not held against the plan: the plan deals no paper, "
            "and the band is judged on the open positions, in Portfolio > Limits."
        )
    with firm_wide_scope():
        bounds = _hours_left(
            clock,
            today,
            (*route_links, *terminals.links),
            stores,
            {
                f"route:{item['route']}": float(item["mwh"])
                for item in replaced
                if item["day"] == today.isoformat()
            }
            | {link: float(by_day.get(today, 0.0)) for link, by_day in terminals.sent.items()},
            {store: move for (store, day), move in scheduled.items() if day == today},
            at_hub,
        )
    if bounds:
        assumptions.add(
            "Today's route flows, send-out and storage moves keep the part of their schedule "
            "that has already flowed, a schedule taken as flat over the gas day, and move "
            "only for the hours a re-nomination handed in now still changes; capacity and "
            "send-out on offer for today are planned for those hours only."
        )
    books.update(item["book_id"] for item in paper if item["book_id"])
    if paper:
        assumptions.add(
            "Paper hedges (cash-settled swaps and hedges recorded against a cargo) are set "
            "against what the plan still trades at prices not fixed; a hub trade that "
            "delivers gas is a line of the plan."
        )
    with firm_wide_scope():
        floors = _take_floors(session, swung, inflows, restrictions, assumptions)
    # ---- money paid later counts for less (WB-22)
    financing = _Financing(
        reader,
        days,
        stock=any(
            store.closing_value_per_mwh is not None for store in (*stores, *terminals.stores)
        ),
    )
    financing.say(assumptions, left_out)
    # ---- a right kept for later is used only above the approved minimum gain (WB-24)
    inflows, stores, minimum_gain = _minimum_gain(
        reader, money, days[0], inflows, stores, bool(terminals.stores), assumptions, left_out
    )
    book = Book(
        currency=CURRENCY,
        days=tuple(days),
        inflows=tuple(inflows),
        outflows=tuple(outflows),
        markets=tuple(markets),
        links=(*route_links, *terminals.links),
        stores=(*stores, *terminals.stores),
        restrictions=tuple(restrictions),
        cash_out=tuple(settled),
        bounds=tuple(bounds),
        limits=tuple(limits),
        floors=tuple(floors),
        worth=financing.worth,
    )
    return Composed(
        book=book,
        today=today,
        books=tuple(sorted(books)),
        assumptions=assumptions.items(),
        left_out=left_out.items(),
        replaced=replaced,
        restriction_sources=sources,
        market_basis=basis,
        depth_not_held=tuple(no_depth),
        depth_stated=tuple(stated_depth),
        flow_charge_not_held=tuple(uncharged),
        storage_scheduled=[scheduled[key] for key in sorted(scheduled)],
        endable=endable,
        terminals=terminals.records,
        cutoffs=cutoffs,
        paper=paper,
        indexed=indexed,
        cash_out=cash_out_basis,
        trade_fees=fees.said,
        financing=financing.said,
        minimum_gain=minimum_gain,
        access={
            "limited": [kind for kind in PLANNED_KINDS if access.recorded(kind)],
            "not_recorded": not_recorded,
        },
        reader=reader,
    )


def book_dict(book: Book) -> dict[str, Any]:
    """The run's input as plain JSON values."""

    def plain(value: Any) -> Any:
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, tuple | list):
            return [plain(item) for item in value]
        if hasattr(value, "__dataclass_fields__"):
            return {name: plain(getattr(value, name)) for name in value.__dataclass_fields__}
        return value

    return plain(book)


# ------------------------------------------------------------------- the book's own changes


def given_document(composed: Composed) -> dict[str, Any]:
    """What a run read, as plain JSON values: the part of a stored run's input that the plan
    the desk reads is built from."""

    return {
        "books": list(composed.books),
        "assumptions": list(composed.assumptions),
        "left_out": list(composed.left_out),
        "replaced": composed.replaced,
        "market_basis": composed.market_basis,
        "flow_charge_not_held": list(composed.flow_charge_not_held),
        "storage_scheduled": composed.storage_scheduled,
        "terminals": composed.terminals,
        "access": composed.access,
        "book": book_dict(composed.book),
    } | (
        ({"paper": composed.paper, "indexed": composed.indexed} if composed.paper else {})
        | ({"cash_out": composed.cash_out} if composed.cash_out else {})
        | ({"trade_fees": composed.trade_fees} if composed.trade_fees else {})
        | ({"financing": composed.financing} if composed.financing else {})
        | ({"minimum_gain": composed.minimum_gain} if composed.minimum_gain else {})
        | ({"cutoffs": composed.cutoffs} if composed.cutoffs else {})
    )


def book_event(session, *, now_utc: datetime):
    """The ``book.changed`` event of the firm's lines over the horizon.

    The payload is a digest of every line (day, reference, hub, direction, quantity), of the
    recorded deliveries and pipeline supplies, of the capacity booked at pipeline points and
    of the organisation's access list and of the paper hedges held: any writer that changes
    one (a captured or cancelled deal, an import, a schedule line, a re-nomination, a booking
    imported or released, an access started, suspended or ended, a swap captured, a hedge
    recorded against a cargo or retired) changes the digest, and the outbox publishes a
    revision. The cut-offs passed for today's and tomorrow's gas day are part of the digest
    too, so the clock closing a gas day re-plans the book like any other change. No quantity
    or price leaves the desk's own tables.

    ``None`` while the book has never held a line: an empty book is not news.
    """

    from eurogas_nexus.application.caller import firm_caller
    from eurogas_nexus.application.capacity_costs import bookings_as_of
    from eurogas_nexus.application.gas_day import gas_day_view
    from eurogas_nexus.application.market_access import read_access
    from eurogas_nexus.application.position_inputs import ladder_inputs
    from eurogas_nexus.application.whole_book_hedges import paper_hedges
    from eurogas_nexus.application.whole_book_limits import read_mandates
    from eurogas_nexus.db.models import (
        LngDeliveryObligationRecord,
        MarketEventRecord,
        PipelineSupplyRecord,
    )
    from eurogas_nexus.domain.market.gas_day import gas_day_label
    from eurogas_nexus.domain.market_events import MarketEvent
    from eurogas_nexus.security.portfolio_scope import firm_wide_scope

    moment = _aware(now_utc)
    with firm_wide_scope():
        caller = firm_caller(session=session)
        today = date.fromisoformat(gas_day_label(moment))
        days = [today + timedelta(days=offset) for offset in range(HORIZON_DAYS)]
        inputs = ladder_inputs(caller, today, today, days[-1], now=moment, prices=False)
        view = gas_day_view(session, caller, now=moment, inputs=inputs, days=days, all_books=True)
        lines = sorted(
            (
                day.isoformat(),
                line.ref,
                line.hub,
                line.direction,
                line.kind,
                round(float(line.mwh), 3),
                line.book_id or "",
            )
            for day, line in _lines(view, days)
        )
        deliveries = sorted(
            (
                row.obligation_id,
                row.hub,
                str(row.first_gas_day),
                str(row.last_gas_day),
                float(row.mwh_per_day or 0.0),
                bool(row.firm),
                row.penalty_eur_mwh,
            )
            for row in session.query(LngDeliveryObligationRecord).filter(
                LngDeliveryObligationRecord.first_gas_day <= days[-1],
                LngDeliveryObligationRecord.last_gas_day >= days[0],
            )
        )
        supplies = sorted(
            (
                row.supply_id,
                row.hub,
                str(row.first_gas_day),
                str(row.last_gas_day),
                float(row.mwh_per_day or 0.0),
                row.cost_eur_mwh,
                row.outage_mode,
                sorted(str(item) for item in (row.curtailed or [])),
            )
            for row in session.query(PipelineSupplyRecord).filter(
                PipelineSupplyRecord.first_gas_day <= days[-1],
                PipelineSupplyRecord.last_gas_day >= days[0],
            )
        )
        # Capacity booked at pipeline points is what the book may flow on: a booking
        # imported, changed or released is a change of the book like a changed line.
        capacity = sorted(
            (
                row.booking_id,
                row.facility_id,
                str(row.direction or row.kind),
                row.operator or "",
                str(row.first_gas_day),
                str(row.last_gas_day),
                float(row.quantity),
                row.quantity_unit,
                str(row.firmness or ""),
            )
            for row in bookings_as_of(session, as_of=moment, kinds=("entry", "exit"))
            if row.first_gas_day <= days[-1] and row.last_gas_day >= days[0]
        )
        # Where the organisation may act limits what the plan may do: a changed access list
        # is a change of the book too.
        access = read_access(session).digest_rows()
        # A paper hedge moves no gas, but the plan is set against it: a hedge captured,
        # recorded or retired is a change of the book too.
        paper = paper_hedges(session, inputs, days)
        # The mandates hold the plan's hub trades: one imported, changed or run out, or a
        # deal that moves what a delivery month already carries, is a change of the book too.
        mandates = read_mandates(session, inputs, today).digest_rows(days)
        # What a contract's earlier gas days lifted of the share it obliges the firm to lift
        # sets what the plan's gas days still owe: a delivery nominated, allocated or
        # corrected is a change of the book too.
        obliged = sorted(
            (
                str(row.contract_id),
                round(found[1], 3),
                _lifted_before(session, str(row.contract_id), found[0].period_start, today),
            )
            for row in inputs.contracts
            if (found := obliged_share(row)) is not None
            and found[0].period_start < today <= found[0].period_end
        )
        # A cut-off that passes closes what the plan may still ask for that gas day: the
        # cut-offs passed at the hubs the book has a line at are part of the digest, so the
        # capture after one passes re-plans the book.
        clock = _Clock(session, moment)
        passed = sorted(
            (hub, day.isoformat(), cut["key"], cut["at_utc"])
            for hub in sorted({row[2] for row in lines})
            for day in days[:2]
            for cut in clock.cutoffs(hub, day)
            if cut["passed"]
        )
    if not (lines or deliveries or supplies):
        known = (
            session.query(MarketEventRecord.event_id)
            .filter(
                MarketEventRecord.event_type == "book.changed",
                MarketEventRecord.subject_key == BOOK_EVENT_SUBJECT,
            )
            .first()
        )
        if known is None:
            return None
    return MarketEvent(
        source_id=BOOK_EVENT_SOURCE,
        event_type="book.changed",
        subject_key=BOOK_EVENT_SUBJECT,
        ingested_at_utc=moment,
        # The store's state at the capture instant is the fact (as for a contract's terms).
        published_at_utc=moment,
        payload={
            "first_gas_day": days[0].isoformat(),
            "gas_days": len(days),
            "lines": len(lines) + len(deliveries) + len(supplies),
            # A part with nothing in it leaves the digest as it was before that part
            # counted.
            "lines_digest": _digest(
                [
                    lines,
                    deliveries,
                    supplies,
                    *([capacity] if capacity or access else []),
                    *([access] if access else []),
                    *([{"paper": paper}] if paper else []),
                    *([{"mandates": mandates}] if mandates else []),
                    *([{"obliged": obliged}] if obliged else []),
                    *([{"passed": passed}] if passed else []),
                ]
            ),
        },
        identity=BOOK_EVENT_SUBJECT,
    )


# ------------------------------------------------------------------------- the run, kept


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


def _takes_worth(
    composed: Composed, result: Result, late: dict[str, Any] | None = None
) -> dict[str, float] | None:
    """What the best plan gains by moving takes off their schedule.

    The same book is planned once more with every take left as scheduled; ``amount`` is the
    best plan's value less that plan's, ``more_delivered_mwh`` the firm gas it delivers on
    top. ``None`` when the best plan moves no take, or that second plan cannot be solved;
    one not solved within the run's time budget is noted in ``late`` (``takes_worth``).
    """

    best = result.best
    if not take_changes(composed.book.inflows, best.days):
        return None
    inflows = []
    for item in composed.book.inflows:
        if item.scheduled_mwh is not None:
            held = min(max(item.scheduled_mwh, item.minimum_mwh), item.maximum_mwh)
            item = replace(item, minimum_mwh=held, maximum_mwh=held, scheduled_mwh=None)
        inflows.append(item)
    try:
        as_scheduled = optimise(replace(composed.book, inflows=tuple(inflows))).best
    except BudgetSpent:
        if late is not None:
            late["takes_worth"] = True
        return None
    except (ValueError, NotSolved):
        return None
    return {
        "amount": round(best.value - as_scheduled.value, 2),
        "more_delivered_mwh": round(max(as_scheduled.short_mwh - best.short_mwh, 0.0), 3),
    }


def endings(
    composed: Composed, result: Result, late: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """What ending each contract that can be ended is worth against the best plan.

    The book is planned once more without the contract from the gas day its notice runs
    out. ``within_plan`` is that plan's value less the best plan's; ``after_plan`` what the
    rest of the term is worth ended, after the plan's last gas day; ``worth`` the two less
    the fee. ``pays`` only when the worth is positive and no more firm gas with no recorded
    penalty is left short. A contract whose plan cannot be solved is left out; one not
    solved within the run's time budget is named in ``late`` (``endings``: ``{"contract",
    "label"}``), so it reads as not worked out, never as not paying.
    """

    best = result.best
    rows: list[dict[str, Any]] = []
    for item in composed.endable:
        within, short = 0.0, 0.0
        if item.drop:
            gone = {
                side: {(flow, day) for at, flow, day in item.drop if at == side}
                for side in ("in", "out")
            }
            sides = {"inflow": "in", "outflow": "out"}
            ended_ids = {(side, flow) for side, flow, _day in item.drop}
            restrictions = []
            for restriction in composed.book.restrictions:
                side = sides.get(restriction.target)
                if side is not None and (side, restriction.target_id) in ended_ids:
                    if restriction.first_day >= item.first_day:
                        continue
                    if restriction.last_day >= item.first_day:
                        restriction = replace(
                            restriction, last_day=item.first_day - timedelta(days=1)
                        )
                restrictions.append(restriction)
            book = replace(
                composed.book,
                inflows=tuple(
                    flow
                    for flow in composed.book.inflows
                    if (flow.inflow_id, flow.day) not in gone["in"]
                ),
                outflows=tuple(
                    flow
                    for flow in composed.book.outflows
                    if (flow.outflow_id, flow.day) not in gone["out"]
                ),
                restrictions=tuple(restrictions),
            )
            try:
                ended = optimise(book).best
            except BudgetSpent:
                if late is not None:
                    late.setdefault("endings", []).append(
                        {"contract": item.contract_id, "label": item.label}
                    )
                continue
            except (ValueError, NotSolved):
                continue
            within = ended.value - best.value
            short = max(ended.unpenalised_short_mwh - best.unpenalised_short_mwh, 0.0)
        worth = within + item.after_plan - item.fee
        rows.append(
            {
                "contract": item.contract_id,
                "label": item.label,
                "first_day": item.first_day.isoformat(),
                "last_day": item.last_day.isoformat(),
                "notice_days": item.notice_days,
                "mwh": round(item.mwh, 3),
                "fee": round(item.fee, 2),
                "within_plan": round(within, 2),
                "after_plan": round(item.after_plan, 2),
                "worth": round(worth, 2),
                "short_mwh": round(short, 3),
                "pays": worth > _MOVED and short <= _MOVED,
            }
        )
    return sorted(rows, key=lambda row: (-row["worth"], row["contract"]))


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


def _clock_alone(composed: Composed, told: Any) -> bool:
    """Whether the hours gone are all that moved the plan off the one last told: the book as
    it stands now, planned for the hours today had left then, is that plan again.

    A changed line, price, outage or cut-off that moves the plan is told, however much less
    it asks of today.
    """

    core = (told.output_snapshot or {}).get("core_digest")
    stored = ((told.input_snapshot or {}).get("book") or {}).get("bounds")
    if core is None or stored is None:
        return False
    book = composed.book
    found = {
        "link": {item.link_id for item in book.links},
        "injection": {item.store_id for item in book.stores},
        "withdrawal": {item.store_id for item in book.stores},
    }
    try:
        then = tuple(
            Bound(
                str(item["target"]),
                str(item["target_id"]),
                date.fromisoformat(str(item["day"])),
                float(item["minimum_mwh"]),
                None if item.get("maximum_mwh") is None else float(item["maximum_mwh"]),
            )
            for item in stored
            if str(item["target_id"]) in found.get(str(item["target"]), ())
        )
        again = optimise(replace(book, bounds=then))
    except (KeyError, TypeError, ValueError, NotSolved):
        return False
    return plan_digest(again, book.inflows) == core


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


def _runs(session, limit: int = 20) -> list:
    """The newest stored plans (a failed re-plan's row is not a plan)."""

    from eurogas_nexus.db.models import OptimizationRunRecord

    return (
        session.query(OptimizationRunRecord)
        .filter(OptimizationRunRecord.optimization_type == OPTIMIZATION_TYPE)
        .filter(OptimizationRunRecord.status != "FAILED")
        .order_by(OptimizationRunRecord.created_at_utc.desc())
        .limit(limit)
        .all()
    )


def _take_over(session, row, given, out, source_refs, warnings, moment) -> bool:
    """Replace a refresh row's content with this run's, keeping its run id; False (nothing
    written) when the row changed since this run read it.

    A compare-and-set on the row's ``created_at_utc``, which every take-over moves: two
    writers that read the same refresh row cannot both write it, so neither update is lost
    (the second waits for the first's commit on PostgreSQL, then finds the row moved). Its
    own valuation snapshot (nothing else refers to it: the run was never told) goes with it,
    so a refresh does not leave a snapshot behind either.
    """

    from eurogas_nexus.db.models import (
        OptimizationRunRecord,
        ValuationSnapshotInputRecord,
        ValuationSnapshotRecord,
    )

    old = (row.input_snapshot or {}).get("snapshot_id")
    read_at = row.created_at_utc
    taken = (
        session.query(OptimizationRunRecord)
        .filter(OptimizationRunRecord.run_id == row.run_id)
        .filter(OptimizationRunRecord.created_at_utc == read_at)
        .update(
            {
                OptimizationRunRecord.input_snapshot: given,
                OptimizationRunRecord.output_snapshot: out,
                OptimizationRunRecord.source_refs: source_refs,
                OptimizationRunRecord.warnings: warnings,
                OptimizationRunRecord.created_at_utc: moment,
            },
            synchronize_session=False,
        )
    )
    session.expire(row)
    if not taken:
        return False
    session.flush()
    if old and old != given.get("snapshot_id"):
        session.query(ValuationSnapshotInputRecord).filter(
            ValuationSnapshotInputRecord.snapshot_id == old
        ).delete(synchronize_session=False)
        session.query(ValuationSnapshotRecord).filter(
            ValuationSnapshotRecord.snapshot_id == old
        ).delete(synchronize_session=False)
    return True


def _unmarked(now: Mapping[str, Any]) -> dict[str, Any]:
    """The steps of a run apart from how they compare with the run before."""

    return {
        "days": now.get("days"),
        "steps": [
            {key: value for key, value in row.items() if key != "status"}
            for row in now.get("steps") or []
        ],
    }


def latest(session) -> Any | None:
    """The newest stored whole-book run, or ``None``."""

    found = _runs(session, limit=1)
    return found[0] if found else None


def rerun(
    session,
    *,
    trigger: str,
    now: datetime,
    price_only: bool = False,
    demo_desk: bool | None = None,
    budget: float | None = None,
) -> dict[str, Any]:
    """Plan the whole book now; keep a run row and tell the trader when the plan changed.

    Reads, solves and stores in the caller's session (``whole_book_live.drain`` runs the same
    three parts in three transactions of their own). ``budget``: the seconds the re-plan may
    take in all (``solve``).
    """

    from eurogas_nexus.application import whole_book_live as live

    moment = _aware(now)
    started = _time.perf_counter()
    composed = None
    try:
        composed = compose(session, now=moment, demo_desk=demo_desk)
        read_ms = (_time.perf_counter() - started) * 1000.0
        if composed.empty:
            live.resolve_failures(session, now=moment)
            return {"status": "empty"}
        solved = solve(composed, read_ms=read_ms, started=started, budget=budget)
    except (ValueError, NotSolved) as exc:
        # Kept as a failed attempt; the plan in force stays the last good one.
        return live.failed(session, exc, composed=composed, trigger=trigger, now=moment)
    outcome = store(session, solved, trigger=trigger, now=moment, price_only=price_only)
    live.resolve_failures(session, now=moment)
    return outcome


def _with_late(body: str, late: Mapping[str, Any]) -> str:
    """A notification's body with what the time budget left unworked said before its close."""

    parts = []
    if late.get("steps"):
        parts.append(f"the worth of {late['steps']} steps")
    if late.get("endings"):
        parts.append(
            "ending " + ", ".join(str(item.get("label") or item.get("contract"))
                                  for item in late["endings"])
        )
    if late.get("takes_worth"):
        parts.append("what moving takes gains")
    if not parts:
        return body
    line = f"Not worked out in time: {'; '.join(parts)}."
    head, sep, close = body.rpartition("\n")
    return f"{head}\n{line}\n{close}" if sep else f"{line}\n{body}"


def inputs_digest(composed: Composed) -> str:
    """The identity of what a run read (its stored input, apart from when and why it ran)."""

    return _digest(given_document(composed))


@dataclass
class Solved:
    """One re-plan's figures, before anything is decided or stored (no session holds them)."""

    composed: Composed
    result: Result
    worth: dict[str, float] | None
    ended: list[dict[str, Any]]
    steps: dict[str, Any]
    hedges: list[dict[str, Any]]
    timing: dict[str, float]
    #: What was not worked out within the time budget: ``takes_worth`` (true), ``endings``
    #: (``[{"contract", "label"}]``), ``steps`` (how many steps' worth). Empty when all was.
    late: dict[str, Any] = field(default_factory=dict)


def solve(
    composed: Composed,
    *,
    read_ms: float = 0.0,
    started: float | None = None,
    budget: float | None = None,
) -> Solved:
    """Plan a composed book and everything kept beside the best plan. Reads nothing.

    ``budget`` is the time in seconds the whole re-plan may take, counted from ``started``
    (``time.perf_counter``; the read is in it): the best plan is solved first, then what is
    kept beside it (what moving takes gains, the contract endings, the steps' worth) in what
    is left. What was not worked out in time is named in ``Solved.late``; it is never given
    as nothing. ``None``: no overall limit (each solve keeps its own).

    Raises:
        ValueError, NotSolved: The book could not be planned (``BudgetSpent``: not within
            the budget).
    """

    from eurogas_nexus.application.whole_book_hedges import hedge_rows
    from eurogas_nexus.application.whole_book_steps import steps_now

    began = _time.perf_counter() if started is None else started
    left = None if budget is None else budget - (_time.perf_counter() - began)
    late: dict[str, Any] = {}
    with deadline(left):
        result = optimise(composed.book)
        worth = _takes_worth(composed, result, late)
        ended = endings(composed, result, late)
        steps = steps_now(composed, result)
        hedges = hedge_rows(composed, result.best)
    uncosted = sum(1 for row in steps.get("steps") or [] if row.get("not_in_time"))
    if uncosted:
        late["steps"] = uncosted
    solve_ms = (_time.perf_counter() - began) * 1000.0 - read_ms
    return Solved(
        composed,
        result,
        worth,
        ended,
        steps,
        hedges,
        {"read_ms": round(read_ms, 1), "solve_ms": round(solve_ms, 1)},
        late,
    )


def store(
    session, solved: Solved, *, trigger: str, now: datetime, price_only: bool = False
) -> dict[str, Any]:
    """Decide what a solved re-plan changes against the runs kept, keep it and tell the trader
    when the plan changed (commit is the caller's)."""

    from eurogas_nexus.application.alert_routing import addressed_line, route_for
    from eurogas_nexus.application.notifications import queue_notification
    from eurogas_nexus.application.valuation_snapshot import freeze_snapshot
    from eurogas_nexus.application.whole_book_hedges import hedge_digest
    from eurogas_nexus.application.whole_book_steps import marked
    from eurogas_nexus.db.repositories.optimization import persist_optimization_run

    moment = _aware(now)
    composed, result, worth = solved.composed, solved.result, solved.worth
    ended, steps, hedges, timing = solved.ended, solved.steps, solved.hedges, solved.timing
    late = solved.late
    digest = plan_digest(result, composed.book.inflows, ended, hedges)
    # What is open against the paper hedges, to the MWh: the plan the desk reads is kept
    # current on it, and the desk is told only when a hedge loses or regains its gas.
    hedged = hedge_digest(hedges) or None
    # The cut-off each step carries: the plan the desk reads is kept current on it too.
    due = [
        [row["kind"], row["where"], row["day"], row["by"]["at_utc"]]
        for row in steps["steps"]
        if row.get("by")
    ]
    timed = _digest(due) if due else None
    # The plan apart from today, and how far each of today's steps still moves: today is
    # partly gone, and a step that only shrinks as its hours pass is not news.
    rest = plan_digest(result, composed.book.inflows, ended, hedges, without=composed.today)
    moves = _today_moves(steps, composed.today)
    runs = _runs(session)
    last = runs[0] if runs else None
    last_out = (last.output_snapshot or {}) if last is not None else {}
    # An ending that pays, or a hedge with no gas behind it, is something for the desk to
    # decide, so the plan is not idle.
    idle = (
        _idle(composed, result)
        and not any(row["pays"] for row in ended)
        and not any(row["state"] == "over" for row in hedges)
    )
    # Everything the desk reads of the run, apart from how it differs from the run before:
    # a plan that asks the same of a person can still hold other quantities, lines or value.
    content = _digest(
        {
            "given": given_document(composed),
            "result": result_dict(result),
            "takes_worth": worth,
            "endings": ended,
            "hedges": hedges,
            "steps": _unmarked(steps),
            "idle": idle,
            "restrictions": composed.restriction_sources,
        }
    )
    current = last is not None and last_out.get("content_digest") == content
    kept = False
    if idle and (last is None or (last_out.get("idle") and last_out.get("hedge_digest") == hedged)):
        if current:
            return {"status": "as_planned", "timing": timing}
        kept = True
    same = last is not None and last_out.get("digest") == digest
    # A plan kept during the cooldown and never told is told once the cooldown is over.
    waiting = same and last_out.get("decision") == "cooldown"
    hedges_moved = same and (
        last_out.get("hedge_digest") != hedged or last_out.get("cutoff_digest") != timed
    )
    if same and not waiting and not hedges_moved and not kept:
        if current:
            return {"status": "unchanged", "digest": digest, "timing": timing}
        kept = True
    before = set(last_out.get("restriction_ids") or [])
    now_ids = {item.restriction_id for item in result.restrictions}
    change = "constraint" if last is None or before != now_ids else "plan"
    told = next((row for row in runs if (row.output_snapshot or {}).get("notified")), None)
    told_digest = None if told is None else (told.output_snapshot or {}).get("digest")
    decision = "notified"
    if told_digest == digest:
        decision = "duplicate"
    elif (
        (price_only or waiting)
        and change == "plan"
        and told is not None
        and moment - _aware(told.created_at_utc) < COOLDOWN
    ):
        decision = "cooldown"
    if hedges_moved and decision == "notified" and not waiting:
        # The same plan with another amount open against its hedges, or another cut-off on
        # a step, is kept, not told again.
        decision = "duplicate"
    told_out = {} if told is None else (told.output_snapshot or {})
    told_today = told_out.get("today") or {}
    if (
        decision == "notified"
        and told_out.get("rest_digest") == rest
        and told_today.get("day") == composed.today.isoformat()
        and all(
            mwh <= float((told_today.get("moves") or {}).get(step, 0.0)) + _MOVED
            for step, mwh in moves.items()
        )
        and _clock_alone(composed, told)
    ):
        # The plan last told, with no step of today's asking for more than it did then, and
        # nothing but the hours gone behind it. Kept for the desk to read, not told again.
        decision = "duplicate"
    if waiting and decision != "notified" and not hedges_moved and not kept:
        if current:
            return {"status": "unchanged", "digest": digest, "timing": timing}
        kept = True
    if kept:
        # The ask is the one the desk already has (or there is nothing to ask): the stored plan
        # is refreshed to this book and no one is told. A plan held for its cooldown stays so.
        change = (last_out.get("change") or "plan") if last is not None else "plan"
        decision = "cooldown" if waiting else "duplicate"
    # Between two told plans there is at most one refresh row: a refresh that follows another
    # (never told, written by this path) takes that row over, so the run id stays and the
    # table does not grow with every price tick.
    over = (
        last
        if kept and last is not None and last_out.get("refresh") and not last_out.get("notified")
        else None
    )
    base = (runs[1] if len(runs) > 1 else None) if over is not None else last
    base_now = ((base.output_snapshot or {}).get("now")) if base is not None else None
    manifest = freeze_snapshot(
        session, composed.reader, purpose=OPTIMIZATION_TYPE, created_by=CONSUMER_NAME
    )
    simulated = bool(getattr(manifest, "simulated", False))
    notified = False
    if decision == "notified":
        # The trader is told what is new or changed since the plan last told, not that plan
        # over again.
        told_now = None if told is None else (told.output_snapshot or {}).get("now")
        title, body = message(
            composed,
            result,
            simulated=simulated,
            takes_worth=worth,
            ended=ended,
            now=marked(steps, told_now),
            hedges=hedges,
        )
        if late:
            body = _with_late(body, late)
        physical = bool(
            result.restrictions
            or result.best.shortfalls
            or result.best.imbalance_short_mwh > _MOVED
        )
        route = route_for("physical" if physical else "opportunity")
        notified = queue_notification(
            session,
            category=route.notification_category,
            severity="warning" if physical else "info",
            title=title,
            body=body + "\n\n" + addressed_line(route),
            # Once per plan and the plan it replaces: two workers on one change tell it once.
            dedupe_key=f"whole_book:{digest}:{told_digest or 'first'}",
            now=moment,
        )
    run_id = over.run_id if over is not None else f"wb-{uuid4().hex[:24]}"
    warnings = list(result.warnings)
    input_snapshot = {
        "trigger": trigger[:160],
        "as_of_utc": moment.isoformat(),
        "snapshot_id": manifest.snapshot_id,
    } | given_document(composed)
    output_snapshot = (
        result_dict(result)
        | {
            "digest": digest,
            "content_digest": content,
            "change": change,
            "decision": decision,
            "notified": notified,
            "idle": idle,
            "takes_worth": worth,
            "endings": ended,
            "hedges": hedges,
            "hedge_digest": hedged,
            "cutoff_digest": timed,
            "rest_digest": rest,
            "core_digest": plan_digest(result, composed.book.inflows),
            "today": {"day": composed.today.isoformat(), "moves": moves},
            # The steps of the gas days that have a schedule, each against the plan before.
            "now": (
                base_now
                if kept and base_now and _unmarked(base_now) == _unmarked(steps)
                else marked(steps, base_now)
            ),
            "restriction_ids": sorted(now_ids),
            "restriction_sources": composed.restriction_sources,
            "simulated": simulated,
            "timing": timing,
        }
        | ({"refresh": True} if kept else {})
        # What the time budget left unworked (``Solved.late``): said, never read as nothing.
        | ({"not_computed_in_time": late} if late else {})
    )
    source_refs = [manifest.snapshot_id] + sorted(
        {
            str(item.get("reference"))
            for item in composed.restriction_sources.values()
            if item.get("reference")
        }
    )
    if over is not None and not _take_over(
        session, over, input_snapshot, output_snapshot, source_refs, warnings, moment
    ):
        # Another writer refreshed the row after this run read it: its content is kept and
        # this run's is a row of its own (the read picks the newest), never written over it.
        over, run_id = None, f"wb-{uuid4().hex[:24]}"
    if over is None:
        persist_optimization_run(
            session,
            run_id=run_id,
            optimization_type=OPTIMIZATION_TYPE,
            decision_context="RUNTIME_DECISION",
            status="COMPLETED",
            input_snapshot=input_snapshot,
            output_snapshot=output_snapshot,
            source_refs=source_refs,
            warnings=warnings,
            created_at_utc=moment,
        )
    return {
        "status": "refreshed" if kept else "recorded",
        "run_id": run_id,
        "change": change,
        "decision": decision,
        "notified": notified,
        "digest": digest,
        "best": result.best.key,
        "timing": timing,
    }


# --------------------------------------------------------------------------- the consumer


class WholeBookConsumer:
    """Re-plans the whole book once per batch of changed inputs."""

    name = CONSUMER_NAME

    def accepts(self, record) -> bool:
        return record.event_type in ACCEPTED

    def handle(self, session, records, *, now_utc: datetime) -> dict[str, Any]:
        """Re-plan in the caller's transaction (``market_events.process``: tests, the ops
        script's one-off ``drain``). The live drain plans out of the claim instead
        (``whole_book_live.drain``). Either way one re-plan runs at a time: with the flight
        held elsewhere this raises, and the outbox retries the batch after its backoff."""

        from eurogas_nexus.application.whole_book_live import ReplanBusy, single_flight

        with single_flight(session.get_bind()) as held:
            if not held:
                raise ReplanBusy("another whole-book re-plan is running")
            return self._handle(session, records, now_utc=now_utc)

    def _handle(self, session, records, *, now_utc: datetime) -> dict[str, Any]:
        from eurogas_nexus.application.whole_book_live import replan_budget

        trigger, price_only = prepare(session, records, now=now_utc)
        summary = rerun(
            session, trigger=trigger, now=now_utc, price_only=price_only, budget=replan_budget()
        )
        return summary | {"events": len(records), "notified": bool(summary.get("notified"))}

    def drain_detached(self, session_factory, **options: Any) -> list[dict[str, Any]]:
        """The live drain: claim, solve and store in transactions of their own."""

        from eurogas_nexus.application.whole_book_live import drain

        return drain(session_factory, **options)


def prepare(session, records: Sequence[Any], *, now: datetime) -> tuple[str, bool]:
    """Link a batch's outages and name it: ``(trigger, price_only)`` (in the caller's
    transaction, before the book is read)."""

    from eurogas_nexus.application.pipeline_outages import link_outages

    # Link each REMIT message to the pipeline supplies it touches before the book is read
    # (the same call the LNG consumer makes: a repeated or older version changes nothing).
    outages = {
        str((record.payload_json or {}).get("message_id")): record.event_id
        for record in records
        if record.event_type == "outage.published"
        and (record.payload_json or {}).get("message_id")
    }
    if outages:
        link_outages(session, message_ids=set(outages), event_ids=outages, now=now)
    first = min(records, key=lambda record: (record.priority, record.event_id))
    trigger = f"{first.event_type} {first.subject_key}"
    if len(records) > 1:
        trigger += f" (+{len(records) - 1} more)"
    return trigger, all(record.event_type in PRICE_EVENTS for record in records)


def register() -> WholeBookConsumer:
    """Subscribe the consumer to the outbox (idempotent)."""

    from eurogas_nexus.application import market_events

    try:
        return market_events.consumer(CONSUMER_NAME)  # type: ignore[return-value]
    except KeyError:
        return market_events.register_consumer(WholeBookConsumer())  # type: ignore[return-value]


__all__ = [
    "ACCEPTED",
    "CONSUMER_NAME",
    "COOLDOWN",
    "HORIZON_DAYS",
    "OPTIMIZATION_TYPE",
    "SCHEDULED_DAYS",
    "TAKE_SAME",
    "Composed",
    "Endable",
    "WholeBookConsumer",
    "book_dict",
    "book_event",
    "compose",
    "endings",
    "given_document",
    "latest",
    "message",
    "over_days",
    "plan_digest",
    "register",
    "rerun",
    "take_changes",
]
