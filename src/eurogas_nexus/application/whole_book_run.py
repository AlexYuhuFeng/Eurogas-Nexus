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

import time as _time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any
from uuid import uuid4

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
    Bound,
    BudgetSpent,
    Inflow,
    NotSolved,
    Outflow,
    Restriction,
    Result,
    Store,
    deadline,
    optimise,
    result_dict,
)

from .whole_book_assets import (
    _IN as _IN,
)
from .whole_book_assets import (
    _INFLOW_KIND as _INFLOW_KIND,
)
from .whole_book_assets import (
    _OUT as _OUT,
)
from .whole_book_assets import (
    _OUTFLOW_KIND as _OUTFLOW_KIND,
)
from .whole_book_assets import (
    _PAIRED as _PAIRED,
)
from .whole_book_assets import (
    _ROUTE_KINDS as _ROUTE_KINDS,
)
from .whole_book_assets import (
    _STORE_FEE_CURRENCY as _STORE_FEE_CURRENCY,
)
from .whole_book_assets import (
    _STORE_MOVES as _STORE_MOVES,
)
from .whole_book_assets import (
    _TERMINAL_OFFERS as _TERMINAL_OFFERS,
)
from .whole_book_assets import (
    ACCEPTED as ACCEPTED,
)
from .whole_book_assets import (
    BOOK_EVENT_SOURCE as BOOK_EVENT_SOURCE,
)
from .whole_book_assets import (
    BOOK_EVENT_SUBJECT as BOOK_EVENT_SUBJECT,
)
from .whole_book_assets import (
    CONSUMER_NAME as CONSUMER_NAME,
)
from .whole_book_assets import (
    COOLDOWN as COOLDOWN,
)
from .whole_book_assets import (
    HORIZON_DAYS as HORIZON_DAYS,
)
from .whole_book_assets import (
    MAX_ENDINGS as MAX_ENDINGS,
)
from .whole_book_assets import (
    OPTIMIZATION_TYPE as OPTIMIZATION_TYPE,
)
from .whole_book_assets import (
    PRICE_EVENTS as PRICE_EVENTS,
)
from .whole_book_assets import (
    SCHEDULED_DAYS as SCHEDULED_DAYS,
)
from .whole_book_assets import (
    Composed as Composed,
)
from .whole_book_assets import (
    Endable as Endable,
)
from .whole_book_assets import (
    _aware as _aware,
)
from .whole_book_assets import (
    _booked_routes as _booked_routes,
)
from .whole_book_assets import (
    _CargoCosts as _CargoCosts,
)
from .whole_book_assets import (
    _formula_price as _formula_price,
)
from .whole_book_assets import (
    _held_stores as _held_stores,
)
from .whole_book_assets import (
    _index_lookup as _index_lookup,
)
from .whole_book_assets import (
    _outage_cut as _outage_cut,
)
from .whole_book_assets import (
    _outage_source as _outage_source,
)
from .whole_book_assets import (
    _point_index as _point_index,
)
from .whole_book_assets import (
    _point_index_of as _point_index_of,
)
from .whole_book_assets import (
    _route_outages as _route_outages,
)
from .whole_book_assets import (
    _same_crossing as _same_crossing,
)
from .whole_book_assets import (
    _Swing as _Swing,
)
from .whole_book_assets import (
    _Terminals as _Terminals,
)
from .whole_book_assets import (
    _terminals as _terminals,
)
from .whole_book_assets import (
    terms_price as terms_price,
)
from .whole_book_terms import (
    RENOMINATION_LEAD as RENOMINATION_LEAD,
)
from .whole_book_terms import (
    _cash_out as _cash_out,
)
from .whole_book_terms import (
    _Clock as _Clock,
)
from .whole_book_terms import (
    _endable as _endable,
)
from .whole_book_terms import (
    _hours_left as _hours_left,
)
from .whole_book_terms import (
    _lifted_before as _lifted_before,
)
from .whole_book_terms import (
    _swing as _swing,
)
from .whole_book_terms import (
    _take_floors as _take_floors,
)
from .whole_book_terms import (
    obliged_share as obliged_share,
)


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
    from eurogas_nexus.application.position_inputs import ladder_inputs
    from eurogas_nexus.application.valuation_snapshot import open_valuation_snapshot
    from eurogas_nexus.application.whole_book_compose import (
        compose_book_lines,
        compose_deliveries_and_supplies,
        compose_hub_markets,
        compose_route_links,
        compose_volume_hubs_and_cutoffs,
        merge_and_pair_gas_day_lines,
        record_post_market_assumptions,
    )
    from eurogas_nexus.application.whole_book_hedges import paper_hedges
    from eurogas_nexus.application.whole_book_limits import read_mandates
    from eurogas_nexus.domain.market.gas_day import gas_day_label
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

        cargoes = _CargoCosts(session, caller, money, inputs.contracts, days, today, moment)
        merged, dropped, fee_books = merge_and_pair_gas_day_lines(
            view, days, held_routes, cargoes, assumptions, replaced
        )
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
        hub_books: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        books_at: dict[str, set[str]] = defaultdict(set)
        for hub, found in terminals.hub_books.items():
            books_at[hub] |= found
        contracts = {str(row.contract_id): row for row in inputs.contracts}

        contract_refs, contract_flows, swung = compose_book_lines(
            session,
            caller,
            merged=merged,
            dropped=dropped,
            terminals=terminals,
            store_at=store_at,
            scheduled=scheduled,
            contracts=contracts,
            legs=legs,
            money=money,
            clock=clock,
            cargoes=cargoes,
            today=today,
            books=books,
            books_at=books_at,
            hub_books=hub_books,
            inflows=inflows,
            outflows=outflows,
            restrictions=restrictions,
            sources=sources,
            indexed=indexed,
            assumptions=assumptions,
            left_out=left_out,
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
        compose_deliveries_and_supplies(
            session,
            days=days,
            contract_refs=contract_refs,
            books=books,
            books_at=books_at,
            inflows=inflows,
            outflows=outflows,
            restrictions=restrictions,
            sources=sources,
            left_out=left_out,
        )

        # ---- what the book could trade and move
        volume, stores, scheduled, hubs, at_hub, cutoffs = compose_volume_hubs_and_cutoffs(
            days=days,
            today=today,
            inflows=inflows,
            outflows=outflows,
            stores=stores,
            scheduled=scheduled,
            terminals=terminals,
            held_routes=held_routes,
            clock=clock,
            cargoes=cargoes,
            indexed=indexed,
            assumptions=assumptions,
            left_out=left_out,
        )

        markets, basis, no_depth, stated_depth, first_ask, limits = compose_hub_markets(
            session,
            hubs=hubs,
            days=days,
            today=today,
            access=access,
            mandates=mandates,
            clock=clock,
            money=money,
            fees=fees,
            volume=volume,
            stores=stores,
            books_at=books_at,
            assumptions=assumptions,
            left_out=left_out,
        )

        settled, cash_out_basis = _cash_out(
            session, money, hubs, days, today, hub_books, assumptions, left_out, fees.memo
        )

        route_links = compose_route_links(
            session,
            hubs=hubs,
            days=days,
            moment=moment,
            held_routes=held_routes,
            money=money,
            first_ask=first_ask,
            volume=volume,
            access=access,
            outages=outages,
            sources=sources,
            restrictions=restrictions,
            uncharged=uncharged,
            assumptions=assumptions,
            left_out=left_out,
        )
    with firm_wide_scope():
        paper = paper_hedges(session, inputs, days)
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
    not_recorded = record_post_market_assumptions(
        days=days,
        inflows=inflows,
        outflows=outflows,
        markets=markets,
        terminals=terminals,
        access=access,
        mandates=mandates,
        paper=paper,
        bounds=bounds,
        books=books,
        assumptions=assumptions,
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
        if trigger != "manual" and budget is None:
            from eurogas_nexus.application.whole_book_cache import (
                default_whole_book_cache,
                solve_cached,
            )

            solved = solve_cached(
                composed,
                cache=default_whole_book_cache(),
                read_ms=read_ms,
                started=started,
                budget=budget,
            )
        else:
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
