"""The book a whole-book run composes: constants, the composed book, cargo costs,
routes and outages, stores, terminals and priced terms (see ``whole_book_run``)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from typing import Any

from eurogas_nexus.application.whole_book_digest import (
    _CAPPED as _CAPPED,
)
from eurogas_nexus.application.whole_book_digest import (
    _PLAN_NAMES as _PLAN_NAMES,
)
from eurogas_nexus.application.whole_book_digest import (
    _STORE_SAME as _STORE_SAME,
)
from eurogas_nexus.application.whole_book_digest import (
    TAKE_SAME as TAKE_SAME,
)
from eurogas_nexus.application.whole_book_digest import (
    _basis_said as _basis_said,
)
from eurogas_nexus.application.whole_book_digest import (
    _cashed_mwh as _cashed_mwh,
)
from eurogas_nexus.application.whole_book_digest import (
    _eur as _eur,
)
from eurogas_nexus.application.whole_book_digest import (
    _held_plan as _held_plan,
)
from eurogas_nexus.application.whole_book_digest import (
    _idle as _idle,
)
from eurogas_nexus.application.whole_book_digest import (
    _left_out as _left_out,
)
from eurogas_nexus.application.whole_book_digest import (
    _moved as _moved,
)
from eurogas_nexus.application.whole_book_digest import (
    _part as _part,
)
from eurogas_nexus.application.whole_book_digest import (
    _quantity as _quantity,
)
from eurogas_nexus.application.whole_book_digest import (
    _sent_off_schedule as _sent_off_schedule,
)
from eurogas_nexus.application.whole_book_digest import (
    _step_line as _step_line,
)
from eurogas_nexus.application.whole_book_digest import (
    _store_rows as _store_rows,
)
from eurogas_nexus.application.whole_book_digest import (
    _today_moves as _today_moves,
)
from eurogas_nexus.application.whole_book_digest import (
    message as message,
)
from eurogas_nexus.application.whole_book_digest import (
    over_days as over_days,
)
from eurogas_nexus.application.whole_book_digest import (
    plan_digest as plan_digest,
)
from eurogas_nexus.application.whole_book_digest import (
    send_out_rows as send_out_rows,
)
from eurogas_nexus.application.whole_book_digest import (
    storage_moves as storage_moves,
)
from eurogas_nexus.application.whole_book_digest import (
    take_changes as take_changes,
)
from eurogas_nexus.application.whole_book_economics import (
    _GJ_PER_MWH as _GJ_PER_MWH,
)
from eurogas_nexus.application.whole_book_economics import (
    _MOVED as _MOVED,
)
from eurogas_nexus.application.whole_book_economics import (
    CARBON_KEY as CARBON_KEY,
)
from eurogas_nexus.application.whole_book_economics import (
    CURRENCY as CURRENCY,
)
from eurogas_nexus.application.whole_book_economics import (
    FINANCING_KEY as FINANCING_KEY,
)
from eurogas_nexus.application.whole_book_economics import (
    MINIMUM_GAIN_KEY as MINIMUM_GAIN_KEY,
)
from eurogas_nexus.application.whole_book_economics import (
    PRICE_BASES as PRICE_BASES,
)
from eurogas_nexus.application.whole_book_economics import (
    TRADE_FEE_KEY as TRADE_FEE_KEY,
)
from eurogas_nexus.application.whole_book_economics import (
    _day_spans as _day_spans,
)
from eurogas_nexus.application.whole_book_economics import (
    _digest as _digest,
)
from eurogas_nexus.application.whole_book_economics import (
    _Financing as _Financing,
)
from eurogas_nexus.application.whole_book_economics import (
    _leg_prices as _leg_prices,
)
from eurogas_nexus.application.whole_book_economics import (
    _lines as _lines,
)
from eurogas_nexus.application.whole_book_economics import (
    _minimum_gain as _minimum_gain,
)
from eurogas_nexus.application.whole_book_economics import (
    _Money as _Money,
)
from eurogas_nexus.application.whole_book_economics import (
    _names as _names,
)
from eurogas_nexus.application.whole_book_economics import (
    _no_own_price as _no_own_price,
)
from eurogas_nexus.application.whole_book_economics import (
    _Notes as _Notes,
)
from eurogas_nexus.application.whole_book_economics import (
    _span as _span,
)
from eurogas_nexus.application.whole_book_economics import (
    _stated_depth_said as _stated_depth_said,
)
from eurogas_nexus.application.whole_book_economics import (
    _TradeFees as _TradeFees,
)
from eurogas_nexus.application.whole_book_economics import (
    _wider as _wider,
)
from eurogas_nexus.optimization.whole_book import (
    Book,
    Inflow,
    Link,
    Restriction,
    Store,
)

CONSUMER_NAME = "whole_book"


OPTIMIZATION_TYPE = "whole_book"


#: The gas days one run plans, today's first: the two weeks ahead, the window the desk already
#: reads outages over. A cargo that slips or an outage notified for next week changes the plan
#: the moment it is known.
HORIZON_DAYS = 14


#: Today's gas day and tomorrow's have a schedule and a price of their own (within-day,
#: day-ahead). Later gas days have neither yet: they are planned from what is recorded for
#: it, at the weekend's, the balance of month's or the month's price where no price of their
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


#: Contracts valued as ended in one run (each is one more plan of the book).
MAX_ENDINGS = 6


#: Terminal offers the run can book; the other kinds stay with the cargo's own options.
_TERMINAL_OFFERS = ("send_out", "storage")


def _aware(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    return value if value.tzinfo else value.replace(tzinfo=UTC)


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
