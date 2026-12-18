"""Cohesive composition stages extracted from ``whole_book_run._compose``.

Each stage is a deterministic, side-effect-explicit transformation of the
gas-day view, book contracts, LNG deliveries, pipeline supplies, hub markets,
and route capacity tariffs into the canonical ``Book`` inputs consumed by
``whole_book_run.solve``.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any

from eurogas_quant.optimization.whole_book import Inflow, Link, Market, Outflow, Restriction


def merge_and_pair_gas_day_lines(
    view: Any,
    days: Sequence[date],
    held_routes: Sequence[Mapping[str, Any]],
    cargoes: Any,
    assumptions: Any,
    replaced: list[dict[str, Any]],
) -> tuple[
    dict[tuple[date, str, str, str], dict[str, Any]],
    set[tuple[date, str, str, str]],
    dict[str, dict[str, float]],
]:
    """Merge gas-day lines, drop paired route/cargo lines, and tally per-hub fee books."""

    from eurogas_nexus.application import whole_book_run as _run

    merged: dict[tuple[date, str, str, str], dict[str, Any]] = {}
    for day, line in _run._lines(view, days):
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
    by_day_hub_dir_kind: dict[
        tuple[date, str, str, str], list[tuple[date, str, str, str]]
    ] = {}
    by_ref: dict[str, list[tuple[date, str, str, str]]] = {}
    for key, entry in merged.items():
        by_day_hub_dir_kind.setdefault(
            (key[0], key[2], key[3], entry["line"].kind), []
        ).append(key)
        by_ref.setdefault(key[1], []).append(key)

    dropped: set[tuple[date, str, str, str]] = set()
    for route in held_routes:
        from_hub = route["from_hub"]
        to_hub = route["to_hub"]
        for day in days:
            exports = [
                key
                for key in by_day_hub_dir_kind.get((day, from_hub, _run._OUT, "export"), ())
                if key not in dropped
            ]
            imports = [
                key
                for key in by_day_hub_dir_kind.get((day, to_hub, _run._IN, "import"), ())
                if key not in dropped
            ]
            sent = sum(merged[key]["mwh"] for key in exports)
            received = sum(merged[key]["mwh"] for key in imports)
            if exports and imports and abs(sent - received) <= _run._PAIRED:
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
    for cargo_id, contract in sorted(cargoes.contracts.items()):
        own = [
            key
            for key in by_ref.get(f"contract:{contract.contract_id}", ())
            if key not in dropped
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
    return merged, dropped, fee_books


def compose_book_lines(
    session: Any,
    caller: Any,
    *,
    merged: Mapping[tuple[date, str, str, str], Mapping[str, Any]],
    dropped: set[tuple[date, str, str, str]],
    terminals: Any,
    store_at: Mapping[str, Any],
    scheduled: dict[tuple[str, date], dict[str, Any]],
    contracts: Mapping[str, Any],
    legs: Mapping[str, Any],
    money: Any,
    clock: Any,
    cargoes: Any,
    today: date,
    books: set[str],
    books_at: dict[str, set[str]],
    hub_books: dict[str, dict[str, float]],
    inflows: list[Inflow],
    outflows: list[Outflow],
    restrictions: list[Restriction],
    sources: dict[str, dict[str, Any]],
    indexed: list[dict[str, Any]],
    assumptions: Any,
    left_out: Any,
) -> tuple[
    set[str],
    dict[str, list[tuple[str, str, date, float, bool]]],
    dict[str, Any],
]:
    """Translate merged gas-day lines into book inflows, outflows, storage schedules, and swings."""

    from eurogas_nexus.application import whole_book_run as _run
    from eurogas_nexus.application.whole_book_hedges import floating_indexes
    from eurogas_nexus.db.models.lng_positions import RegasSlotRecord

    used: set[tuple[str, date]] = set()
    slots: dict[str, Any] = {}
    contract_refs: set[str] = set()
    contract_flows: dict[str, list[tuple[str, str, date, float, bool]]] = defaultdict(list)
    swung: dict[str, Any] = {}
    lines_in: dict[tuple[str, date], int] = defaultdict(int)
    for key in merged:
        if key[3] == _run._IN and key not in dropped:
            lines_in[(key[1], key[0])] += 1

    for (day, ref, hub, direction), entry in sorted(
        merged.items(), key=lambda item: (item[0][0], item[0][1], item[0][2], item[0][3])
    ):
        if (day, ref, hub, direction) in dropped:
            continue
        if direction == _run._IN and ref in terminals.planned:
            continue
        line = entry["line"]
        if line.kind in _run._STORE_MOVES:
            store = store_at.get(hub)
            if store is not None:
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
                side = _run._STORE_MOVES[line.kind]
                move[side] = round(move[side] + entry["mwh"], 3)
                continue
            left_out.add(
                f"{line.label or ref}: a scheduled storage move at {hub}, where no "
                "planned storage facility stands alone; kept as scheduled"
            )
        if line.kind in _run._ROUTE_KINDS:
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
        if price is None and direction == _run._IN and ref.startswith("lng:"):
            slot_id = ref.split(":", 1)[1]
            if slot_id not in slots:
                slots[slot_id] = session.get(RegasSlotRecord, slot_id)
            slot = slots[slot_id]
            cargo_id = slot.cargo_id if slot is not None else None
            if cargo_id:
                price = cargoes.cost(cargo_id, str(slot.terminal_name), line.label or ref)
        quantity = round(entry["mwh"] + entry["taken"], 3)
        expected = round(entry["mwh"], 3)
        swing = None
        if direction == _run._IN and ref.startswith("contract:") and lines_in[(ref, day)] == 1:
            contract = contracts.get(ref.split(":", 1)[1])
            swing = _run._swing(contract, expected, day, today, assumptions, clock, line.hub)
            if swing is not None:
                cost, said = price, ""
                if cost is None:
                    cost, said = _run._formula_price(session, caller, money, contract, day, today)
                if cost is not None and swing.lifting is not None:
                    rate = money.rate(swing.lifting[1], day)
                    cost, said = (
                        (None, f"no {swing.lifting[1]}/{_run.CURRENCY} rate held")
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
            side = "in" if direction == _run._IN else "out"
            contract_flows[ref].append((side, identity, day, quantity, price is not None))
            priced_by = contracts.get(ref.split(":", 1)[1])
            if priced_by is not None:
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
        if direction == _run._IN:
            least, most = (swing.least, swing.most) if swing else (quantity, quantity)
            inflows.append(
                Inflow(
                    inflow_id=identity,
                    kind=(
                        "lng"
                        if ref.startswith("lng:")
                        else _run._INFLOW_KIND.get(line.kind, "contract")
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
                    kind=_run._OUTFLOW_KIND.get(line.kind, "obligation"),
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
    return contract_refs, contract_flows, swung


def compose_deliveries_and_supplies(
    session: Any,
    *,
    days: Sequence[date],
    contract_refs: set[str],
    books: set[str],
    books_at: dict[str, set[str]],
    inflows: list[Inflow],
    outflows: list[Outflow],
    restrictions: list[Restriction],
    sources: dict[str, dict[str, Any]],
    left_out: Any,
) -> None:
    """Append firm LNG delivery obligations and pipeline supplies recorded for a book."""

    from eurogas_nexus.application.pipeline_outages import effective, links
    from eurogas_nexus.db.models import LngDeliveryObligationRecord, PipelineSupplyRecord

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


def compose_hub_markets(
    session: Any,
    *,
    hubs: Sequence[str],
    days: Sequence[date],
    today: date,
    access: Any,
    mandates: Any,
    clock: Any,
    money: Any,
    fees: Any,
    volume: Mapping[date, float],
    stores: Sequence[Any],
    books_at: Mapping[str, set[str]],
    assumptions: Any,
    left_out: Any,
) -> tuple[
    list[Market],
    dict[str, str],
    list[str],
    list[str],
    dict[str, float],
    list[Any],
]:
    """Assemble tradeable hub markets, depth provenance notes, and trader-mandate limits."""

    from eurogas_nexus.application import whole_book_run as _run
    from eurogas_nexus.application.whole_book_limits import book_names

    markets: list[Market] = []
    basis: dict[str, str] = {}
    no_depth: list[str] = []
    stated_depth: list[str] = []
    stated_simulated: set[bool] = set()
    wider: set[str] = set()
    month_in_delivery = False
    first_ask: dict[str, float] = {}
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
            widest = basis[f"{hub}:{day.isoformat()}"] = _run._wider(bid_basis, ask_basis)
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
        assumptions.add(_run._no_own_price(wider, month_in_delivery))
    if stated_depth:
        assumptions.add(_run._stated_depth_said(stated_simulated))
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
    return markets, basis, no_depth, stated_depth, first_ask, limits


def compose_route_links(
    session: Any,
    *,
    hubs: Sequence[str],
    days: Sequence[date],
    moment: datetime,
    held_routes: Sequence[Mapping[str, Any]],
    money: Any,
    first_ask: Mapping[str, float],
    volume: Mapping[date, float],
    access: Any,
    outages: Any,
    sources: dict[str, dict[str, Any]],
    restrictions: list[Restriction],
    uncharged: list[str],
    assumptions: Any,
    left_out: Any,
) -> list[Link]:
    """Assemble held-capacity links, offered daily capacity links, and route outage restrictions."""

    from eurogas_nexus.application import whole_book_run as _run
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
    from eurogas_nexus.domain.market.fx_forward import Delivery
    from eurogas_nexus.reference_data.outage_aliases import name_key

    route_links: list[Link] = []
    if not hubs:
        return route_links

    rows: dict[str, list] = {}

    def rows_for(product: str) -> list[Any]:
        if product not in rows:
            rows[product] = tariff_rows(session, product=product)
        return rows[product]

    bookings, orders = load_route_capacity(as_of=moment)
    delivery = Delivery(first=days[0], last=days[0], kind="day_ahead", label="DA")
    gbp = money.rate("GBP", days[0])
    fx = {"GBP": gbp} if gbp else None
    points = _run._point_index()
    costs: dict[tuple[str, str], Any] = {}

    def cost(source: str, target: str) -> Any:
        if (source, target) not in costs:
            try:
                costs[(source, target)] = marginal_route_cost(
                    source,
                    target,
                    delivery,
                    rows_for,
                    fx=fx,
                    reporting_currency=_run.CURRENCY,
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
            reporting_currency=_run.CURRENCY,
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
            _run._route_outages(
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
                or chosen.currency != _run.CURRENCY
            ):
                left_out.add(
                    f"{source} to {target}: no complete tariff route in {_run.CURRENCY}; "
                    "new capacity not offered"
                )
                continue
            link_id = f"capacity:{source}>{target}"
            label = f"{source} to {target} daily capacity"
            offered: dict[date, float] = {}
            for day in days:
                if volume[day] <= 0:
                    continue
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
                _run._route_outages(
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
    return route_links


def compose_volume_hubs_and_cutoffs(
    *,
    days: Sequence[date],
    today: date,
    inflows: list[Inflow],
    outflows: Sequence[Outflow],
    stores: list[Any],
    scheduled: dict[tuple[str, date], dict[str, Any]],
    terminals: Any,
    held_routes: Sequence[Mapping[str, Any]],
    clock: Any,
    cargoes: Any,
    indexed: list[dict[str, Any]],
    assumptions: Any,
    left_out: Any,
) -> tuple[
    dict[date, float],
    list[Any],
    dict[tuple[str, date], dict[str, Any]],
    list[str],
    dict[str, str],
    dict[str, Any],
]:
    """Compute per-day book volume, active hubs, nomination cutoffs, and terminal inflows."""

    from eurogas_nexus.application.whole_book_hedges import floating_indexes
    from eurogas_nexus.application.whole_book_steps import NOW_DAYS

    volume: dict[date, float] = {}
    for day in days:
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
    return volume, stores, scheduled, hubs, at_hub, cutoffs


def record_post_market_assumptions(
    *,
    days: Sequence[date],
    inflows: Sequence[Inflow],
    outflows: Sequence[Outflow],
    markets: Sequence[Market],
    terminals: Any,
    access: Any,
    mandates: Any,
    paper: Sequence[Mapping[str, Any]],
    bounds: Sequence[Any],
    books: set[str],
    assumptions: Any,
) -> list[str]:
    """Record unscheduled-horizon, access-list, hedge-band, and intraday-bound notes."""

    from eurogas_nexus.application import whole_book_run as _run

    ahead = set(days[_run.SCHEDULED_DAYS :])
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
    if paper and markets and mandates.banded:
        assumptions.add(
            "A mandate's hedge band is not held against the plan: the plan deals no paper, "
            "and the band is judged on the open positions, in Portfolio > Limits."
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
    return list(not_recorded)


__all__ = [
    "compose_book_lines",
    "compose_deliveries_and_supplies",
    "compose_hub_markets",
    "compose_route_links",
    "compose_volume_hubs_and_cutoffs",
    "merge_and_pair_gas_day_lines",
    "record_post_market_assumptions",
]
