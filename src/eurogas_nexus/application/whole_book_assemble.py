"""Assembling the book a whole-book run plans: compose, and the book as a dictionary,
a given document and a book event (see ``whole_book_run``)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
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
    Outflow,
    Restriction,
    Store,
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
