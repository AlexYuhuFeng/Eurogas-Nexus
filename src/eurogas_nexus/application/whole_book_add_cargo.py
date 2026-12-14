"""A cargo that is not in the book, added to a whole-book what-if (WB-10).

The desk is assigned a cargo late (it berths tomorrow, priced at a hub index less a
discount) and has to arrange the book around it now. The what-if adds it as a real cargo
enters the live run (``whole_book_run._terminals``): what the cargo plan
(``domain/lng/in_transit.build_plan``) delivers lands in a tank of its own at the terminal on
its berth gas day, and when it is sent out into the terminal's hub is the plan's choice within
the send-out rate, day by day, until the last gas day of its window. A cargo named at a hub
rather than a terminal is delivered there at its rate from the berth gas day, as the cargo plan
schedules it.

What the cargo costs, where a price is given, is the price by the same formula a cargo
contract holds (``price_terms.PriceTerms``, as ``LngCargoTerms`` carries it, read by
``whole_book_run.terms_price`` as a contract's price is read) on the energy unloaded (a DES
cargo: what is sent out and the terminal's gas in kind), with the terminal's regas charge and
the CO2 a floating terminal passes on where they are held, per MWh sent out. With no price the
cargo's own cost is not in the plan's money, and the answer says so.

Nothing is stored, traded, booked or nominated (AGENTS.md rule 8).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, get_args

from eurogas_nexus.optimization.whole_book import Inflow, Link, Store

#: The change kind that adds a cargo.
KIND = "add_cargo"
#: The most cargoes one question may add.
MAX_CARGOES = 3
#: The longest a cargo may still sail before it berths, and its send-out window, in days.
MAX_SAILING_DAYS = 60
MAX_WINDOW_DAYS = 60
#: The price units a cargo's price may be in (``LngCargoTerms.price_unit``).
PRICE_UNITS = ("EUR/MWh", "GBP/MWh", "GBp/th", "USD/MMBtu")
#: The indexes and products a hub-indexed price may name.
PRICE_PRODUCTS = ("day_ahead", "month_ahead", "pricing_month")
_MOVED = 0.5  # MWh


@dataclass(frozen=True)
class AddedCargo:
    """One added cargo as the book takes it, and what the answer says about it."""

    index: int
    book_id: str
    hub: str
    told: dict[str, Any]
    inflows: tuple[Inflow, ...]
    links: tuple[Link, ...] = ()
    stores: tuple[Store, ...] = ()
    #: The terminal record the run keeps for a terminal it plans (``Composed.terminals``).
    terminal: dict[str, Any] | None = None
    #: Per gas day, the most the cargo's send-out adds at its hub (a market whose depth is
    #: not held trades to the book's own volume, which the cargo is now part of).
    volume: dict[date, float] = field(default_factory=dict)
    assumptions: tuple[str, ...] = ()
    left_out: tuple[str, ...] = ()


def _indexes() -> tuple[str, ...]:
    """The hubs a cargo's price may be indexed to: the registry's European gas hubs that a
    price formula reads (``price_terms.INDEX_NAMES``)."""

    from eurogas_nexus.domain.contracts.price_terms import INDEX_NAMES
    from eurogas_nexus.domain.ontology.markets import european_gas_hubs

    return tuple(code for code in european_gas_hubs() if code in INDEX_NAMES)


def _error(message: str) -> Exception:
    from eurogas_nexus.application.whole_book_what_if import WhatIfError

    return WhatIfError(message)


def _nodes(composed) -> set[str]:
    book = composed.book
    return (
        {market.node for market in book.markets}
        | {item.node for item in (*book.inflows, *book.outflows)}
        | {end for link in book.links for end in (link.source, link.target)}
    )


def _held_rate(session, name: str, terminal_id: str) -> tuple[float, str] | None:
    """The send-out rate on record for the terminal (MWh a gas day): its latest regas slot's,
    else a terminal capacity contract's; ``None`` when none is held."""

    from eurogas_nexus.application.lng_in_transit import _normal
    from eurogas_nexus.db.models.lng_positions import RegasSlotRecord
    from eurogas_nexus.db.models.route_cost import UpstreamResourceContractRecord
    from eurogas_nexus.domain.contracts import kinds

    names = {_normal(name), _normal(terminal_id)}
    slots = (
        session.query(RegasSlotRecord)
        .filter(RegasSlotRecord.send_out_gwh_d.is_not(None))
        .order_by(RegasSlotRecord.window_start_utc.desc(), RegasSlotRecord.slot_id)
        .all()
    )
    for slot in slots:
        if _normal(slot.terminal_name) in names and float(slot.send_out_gwh_d or 0.0) > 0:
            return float(slot.send_out_gwh_d) * 1000.0, f"slot {slot.slot_id}"
    rows = (
        session.query(UpstreamResourceContractRecord)
        .filter(
            UpstreamResourceContractRecord.contract_kind == kinds.LNG_TERMINAL_CAPACITY,
            UpstreamResourceContractRecord.retired_at_utc.is_(None),
        )
        .order_by(UpstreamResourceContractRecord.contract_id)
        .all()
    )
    for row in rows:
        try:
            terms = kinds.terms_of(row.contract_kind, row.kind_terms)
        except ValueError:
            continue
        if terms is not None and _normal(terms.terminal_name) in names:
            return float(terms.send_out_mwh_per_day), f"capacity contract {row.contract_id}"
    return None


def accepted_price_terms() -> dict[str, Any]:
    """The price terms an added cargo takes (``price-terms/v1``), as a list of accepted forms:
    what ``_price_terms`` accepts, said once for a form to offer."""

    from eurogas_nexus.domain.contracts.price_terms import Averaging

    return {
        "schema": "price-terms/v1",
        "accepted": [
            {"basis": "fixed", "units": list(PRICE_UNITS)},
            {
                "basis": "index",
                "units": list(PRICE_UNITS),
                "indexes": list(_indexes()),
                "products": list(PRICE_PRODUCTS),
                "averagings": list(get_args(Averaging)),
                "premium": True,
                "pricing_month": True,
            },
        ],
        "refused": ["formula"],
    }


def choices(session, composed) -> dict[str, Any]:
    """What a cargo can be added with: the terminals whose hub the plan holds (with the
    send-out rate on record), the hubs, the books, the gas days and the price terms taken."""

    from eurogas_nexus.application.lng_cargo_economics import known_terminals
    from eurogas_nexus.domain.market.units import DESK_ASSUMED_LNG_MWH_PER_M3

    nodes = _nodes(composed)
    terminals = []
    for item in known_terminals(session):
        if item.hub not in nodes:
            continue
        held = _held_rate(session, item.name, item.terminal_id)
        terminals.append(
            {
                # ``id`` is the stable id ``at`` takes (``terminal`` is the same value, kept for
                # readers of the first release of this payload).
                "id": item.terminal_id,
                "terminal": item.terminal_id,
                "label": item.name,
                "hub": item.hub,
                "send_out_mwh_per_day": None if held is None else round(held[0], 3),
                "rate_source": None if held is None else held[1],
                "gas_in_kind_pct": item.gas_in_kind_pct,
            }
        )
    days = composed.book.days
    return {
        "terminals": sorted(terminals, key=lambda row: (row["label"], row["terminal"])),
        "hubs": sorted({market.node for market in composed.book.markets}),
        "books": sorted(
            {
                item.book_id
                for item in (*composed.book.inflows, *composed.book.outflows)
                if item.book_id
            }
        ),
        "days": [day.isoformat() for day in days],
        "arrival_day": days[1].isoformat() if len(days) > 1 else days[0].isoformat(),
        "price": {
            "bases": ["fixed", "index"],
            "indexes": list(_indexes()),
            "products": list(PRICE_PRODUCTS),
            "units": list(PRICE_UNITS),
        },
        "price_terms": accepted_price_terms(),
        "lng_mwh_per_m3": float(DESK_ASSUMED_LNG_MWH_PER_M3),
        "max_cargoes": MAX_CARGOES,
        "max_window_days": MAX_WINDOW_DAYS,
    }


def _date(value: Any, what: str) -> date:
    try:
        return value if isinstance(value, date) else date.fromisoformat(str(value))
    except ValueError as exc:
        raise _error(f"{what} is not a date") from exc


def _number(
    change: Mapping[str, Any], name: str, low: float, high: float, *, zero: bool = False
) -> float | None:
    """A figure of the change, above ``low`` (or at it, with ``zero``) and at most ``high``."""

    value = change.get(name)
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise _error(f"{name} is not a number") from exc
    if not (low <= number if zero else low < number) or number > high:
        floor = "at least" if zero else "above"
        raise _error(f"{name} is {floor} {low:g} and at most {high:,.0f}")
    return number


def _hours(day: date, since: datetime) -> float:
    """The hours of gas day ``day`` from ``since`` (all of them when it starts later)."""

    from eurogas_nexus.domain.market.gas_day import gas_day_start_for_date

    start, end = gas_day_start_for_date(day), gas_day_start_for_date(day + timedelta(days=1))
    return max(0.0, (end - max(start, since)).total_seconds() / 3600.0)


def _price_terms(value: Any):
    from pydantic import ValidationError

    from eurogas_nexus.domain.contracts.price_terms import PriceTerms

    try:
        terms = value if isinstance(value, PriceTerms) else PriceTerms.model_validate(value)
    except ValidationError as exc:
        first = exc.errors()[0]
        raise _error(f"price_terms: {first.get('msg')}") from exc
    if terms.unit not in PRICE_UNITS:
        raise _error(f"price_terms: a cargo is priced in {', '.join(PRICE_UNITS)}")
    if terms.basis == "formula":
        raise _error("price_terms: a cargo here is priced fixed or at a hub index")
    if terms.basis == "index" and terms.index.index.upper() not in _indexes():
        raise _error(f"price_terms: the index is one of {', '.join(_indexes())}")
    return terms


def resolve(
    session, composed, change: Mapping[str, Any], index: int, *, now: datetime
) -> AddedCargo:
    """The added cargo ``change`` asks for, as the book would take it.

    ``change`` holds ``at`` (a terminal's id or name, or a hub), ``energy_mwh`` or
    ``volume_m3`` (with ``mwh_per_m3``, else the desk's factor), ``arrival_day`` (tomorrow
    when not given), ``send_out_mwh_per_day`` (the rate on record when not given),
    ``send_out_last_day`` (the cargo plan's last gas day of send-out when not given),
    ``sailing_days`` (days still at sea: the size is then what was loaded, and boil-off is
    taken off), ``price_terms`` (``price-terms/v1``) and ``book``.

    Raises:
        WhatIfError: The cargo does not fit the book.
    """

    from eurogas_nexus.application.caller import firm_caller
    from eurogas_nexus.application.lng_cargo_economics import known_terminals
    from eurogas_nexus.application.lng_in_transit import _boil_off, _normal
    from eurogas_nexus.application.whole_book_run import (
        CURRENCY,
        _CargoCosts,
        _Money,
        terms_price,
    )
    from eurogas_nexus.domain.lng.in_transit import (
        CargoInTransit,
        InTransitError,
        SlotWindow,
        build_plan,
    )
    from eurogas_nexus.domain.market.gas_day import gas_day_start_for_date
    from eurogas_nexus.domain.market.units import (
        DESK_ASSUMED_LNG_MWH_PER_M3,
        UnitConversionError,
        lng_m3_to_mwh,
    )
    from eurogas_nexus.security.portfolio_scope import firm_wide_scope

    book = composed.book
    days = book.days
    nodes = _nodes(composed)
    assumptions: list[str] = []
    left_out: list[str] = []

    # ---- where it berths
    at = str(change.get("at") or "").strip()
    if not at:
        raise _error("an added cargo names the terminal or the hub it is delivered at")
    wanted = _normal(at)
    terminal = next(
        (
            item
            for item in known_terminals(session)
            if wanted in {_normal(item.name), _normal(item.terminal_id)}
        ),
        None,
    )
    if terminal is not None:
        name, hub = str(terminal.name), str(terminal.hub)
        in_kind_pct = float(terminal.gas_in_kind_pct or 0.0)
    elif at.upper() in nodes and any(market.node == at.upper() for market in book.markets):
        name, hub, in_kind_pct = at.upper(), at.upper(), 0.0
    else:
        raise _error(f"no terminal or hub called {at!r}: name one the choices offer")
    if hub not in nodes:
        raise _error(
            f"{name} sends out into {hub}, where the plan holds no market or line: the "
            "cargo's gas would have nowhere to go"
        )
    label = f"{name} added cargo" + (f" {index}" if index > 1 else "")

    # ---- its size
    energy = _number(change, "energy_mwh", 0.0, 2_000_000.0)
    volume = _number(change, "volume_m3", 0.0, 300_000.0)
    if (energy is None) == (volume is None):
        raise _error("an added cargo states its energy_mwh or its volume_m3, one of them")
    size: dict[str, Any] = {"given": "energy" if volume is None else "volume"}
    if volume is not None:
        factor = change.get("mwh_per_m3")
        stated = factor is not None
        try:
            used = Decimal(str(factor)) if stated else DESK_ASSUMED_LNG_MWH_PER_M3
            energy = float(lng_m3_to_mwh(Decimal(str(volume)), used))
        except (UnitConversionError, ArithmeticError) as exc:
            raise _error(f"mwh_per_m3: {exc}") from exc
        size |= {"volume_m3": volume, "mwh_per_m3": float(used), "factor_given": stated}
        assumptions.append(
            f"{label}: {volume:,.0f} m3 of LNG taken as {energy:,.0f} MWh at {float(used):g} "
            "MWh a m3 of liquid"
            + (
                " (as given)."
                if stated
                else " (the desk's assumed factor, gross calorific value: LNG of usual "
                "European import quality holds 6.1 to 6.9 MWh a m3; give the cargo's own "
                "figure to replace it)."
            )
        )
    assert energy is not None
    size["energy_mwh"] = round(energy, 3)

    # ---- when it berths and how fast it is sent out
    arrival = _date(change.get("arrival_day") or days[min(1, len(days) - 1)], "arrival_day")
    if not days[0] <= arrival <= days[-1]:
        raise _error(f"arrival_day {arrival.isoformat()} is outside the plan's gas days")
    rate = _number(change, "send_out_mwh_per_day", 0.0, 1_000_000.0)
    rate_source = "given"
    defaulted = False
    if rate is None:
        held = None if terminal is None else _held_rate(session, name, terminal.terminal_id)
        if held is None:
            raise _error(f"no send-out rate is held for {name}: give send_out_mwh_per_day")
        rate, rate_source = held
        defaulted = True
        assumptions.append(f"{label}: sent out at up to {rate:,.0f} MWh a gas day, {held[1]}.")
    sailing = _number(change, "sailing_days", 0.0, float(MAX_SAILING_DAYS), zero=True) or 0.0
    book_id = str(change.get("book") or "")
    if book_id:
        held_books = {item.book_id for item in (*book.inflows, *book.outflows) if item.book_id}
        if book_id not in held_books:
            raise _error(f"no line of {book_id} in the plan's gas days")

    moment = now
    berth = max(gas_day_start_for_date(arrival), moment)
    if sailing > 0:
        boil_rate, boil_source = _boil_off(session, book_id or None, composed.today)
    else:
        boil_rate, boil_source = 0.0, ""
    try:
        cargo = CargoInTransit(
            cargo_id=f"added-{index}",
            loaded_mwh=energy,
            loaded_at_utc=berth - timedelta(days=sailing),
            eta_utc=berth,
            boil_off_pct_per_day=boil_rate,
            slot=SlotWindow(
                slot_id=f"added-{index}",
                terminal=name,
                hub=hub,
                window_start_utc=berth,
                window_end_utc=berth + timedelta(days=1),
                send_out_mwh_per_day=rate,
                gas_in_kind_pct=in_kind_pct,
            ),
        )
        plan = build_plan(cargo, now=moment)
    except InTransitError as exc:
        raise _error(f"{label}: {exc}") from exc
    delivered = float(plan.delivered_mwh)
    scheduled = [(date.fromisoformat(day), float(mwh)) for day, mwh in plan.send_out]
    if sailing > 0:
        assumptions.append(
            f"{label}: {energy:,.0f} MWh taken as loaded {sailing:g} days before berth; "
            f"{plan.boil_off_mwh:,.0f} MWh boils off at {boil_rate:g} % a day ({boil_source})."
        )
    else:
        assumptions.append(f"{label}: {energy:,.0f} MWh taken as aboard when the ship berths.")
    if plan.gas_in_kind_mwh > 0:
        assumptions.append(
            f"{label}: the terminal keeps {in_kind_pct:g} % in kind "
            f"({plan.gas_in_kind_mwh:,.0f} MWh); {delivered:,.0f} MWh is sent out."
        )

    # ---- the send-out window
    last = scheduled[-1][0] if scheduled else arrival
    if defaulted and change.get("send_out_last_day") is None:
        # The rate on record is a default, not the desk's word: when it would make the window
        # longer than a cargo is sent out over, or run past the plan, the desk states the rate.
        why = None
        if len(scheduled) > MAX_WINDOW_DAYS:
            why = (
                f"{len(scheduled)} gas days, more than the {MAX_WINDOW_DAYS} a send-out "
                "window may be"
            )
        elif last > days[-1]:
            why = f"until {last.isoformat()}, past the plan's last gas day {days[-1].isoformat()}"
        if why:
            raise _error(
                f"{name}'s rate on record ({rate:,.0f} MWh a gas day, {rate_source}) would take "
                f"{delivered:,.0f} MWh {why}: state the send-out rate "
                "(send_out_mwh_per_day) or the last gas day"
            )
    if change.get("send_out_last_day") is not None:
        last = _date(change.get("send_out_last_day"), "send_out_last_day")
    if last < arrival:
        raise _error("send_out_last_day is on or after arrival_day")
    if (last - arrival).days >= MAX_WINDOW_DAYS:
        raise _error(
            f"a send-out window is at most {MAX_WINDOW_DAYS} gas days"
            + (
                ""
                if change.get("send_out_last_day") is not None
                else f"; at {rate:,.0f} MWh a gas day the cargo takes {len(scheduled)}"
            )
        )
    window = [arrival + timedelta(days=k) for k in range((last - arrival).days + 1)]
    right = {day: rate * _hours(day, berth) / 24.0 for day in window}
    if sum(right.values()) < delivered - _MOVED:
        raise _error(
            f"at {rate:,.0f} MWh a gas day from {arrival.isoformat()} to {last.isoformat()}, "
            f"{name} sends out at most {sum(right.values()):,.0f} MWh of the cargo's "
            f"{delivered:,.0f} MWh: give a higher send-out rate or a later last day"
        )

    # ---- what it costs
    money = _Money(composed.reader)
    unloaded = delivered + float(plan.gas_in_kind_mwh)
    cost: float | None = None
    price: dict[str, Any] | None = None
    raw = change.get("price_terms")
    if raw is None:
        left_out.append(
            f"{label}: no purchase price given: the cargo's own cost is not in the plan's "
            "money, so the answer counts what its gas brings only."
        )
    else:
        formula = _price_terms(raw)
        with firm_wide_scope():
            caller = firm_caller(session=session)
            per_mwh, said, result = terms_price(
                session, caller, money, formula, label, arrival, composed.today
            )
            costs = _CargoCosts(session, caller, money, [], days, composed.today, moment)
            found = costs._terminal(name) if terminal is not None else None
            regas, why = (
                costs._regas(found, arrival, unloaded) if terminal is not None else (None, "")
            )
            carbon, how = (
                costs._carbon(found, arrival, plan.gas_in_kind_mwh)
                if terminal is not None
                else (None, "")
            )
        words = formula.words() + (
            f", pricing month {formula.pricing_month}"
            if formula.pricing_month and formula.basis != "fixed"
            else ""
        )
        price = {
            "words": words,
            "terms": formula.model_dump(mode="json", by_alias=True),
            "input_class": getattr(result, "input_class", None),
            "inputs": list(getattr(result, "inputs", None) or []),
            "per_mwh": None if per_mwh is None else round(per_mwh, 4),
            "currency": CURRENCY,
        }
        if per_mwh is None:
            left_out.append(
                f"{label}: its price cannot be read ({said}): the cargo's own cost is not in "
                "the plan's money, so the answer counts what its gas brings only."
            )
        else:
            total = per_mwh * unloaded + (regas or 0.0) + (carbon or 0.0)
            cost = total / delivered if delivered > 0 else 0.0
            counted = [f"{words} on the {unloaded:,.0f} MWh unloaded"]
            if regas is not None:
                counted.append(f"the terminal's regas charge of {CURRENCY} {regas:,.0f}")
            elif why:
                left_out.append(f"{label}: {why}, so none is counted.")
            if carbon is not None:
                counted.append(f"{CURRENCY} {carbon:,.0f} for the CO2 the terminal passes on")
            elif how:
                left_out.append(f"{label}: {how}, so none is counted.")
            read = "; ".join(
                f"{item['index']} read from {item['source_ref']}"
                + (", simulated" if item.get("input_class") == "simulated" else "")
                for item in price["inputs"]
            )
            assumptions.append(
                f"{label}: its cost is in the plan's money at {CURRENCY} {cost:,.2f} a MWh "
                f"sent out: {', '.join(counted)}"
                + (f" ({read})" if read else "")
                + ". A DES cargo: the voyage's own costs are not counted."
            )
            if "not published" in said:
                assumptions.append(said.replace("{days}", f"{arrival:%d %b}"))
            price |= {
                "cost_per_mwh": round(cost, 4),
                "cost": round(total, 2),
                "regas": None if regas is None else round(regas, 2),
                "carbon": None if carbon is None else round(carbon, 2),
            }
    priced = cost is not None
    inflow_id = f"added:{index}"

    # ---- as the book takes it
    inside = [day for day in window if day <= days[-1]]
    told_schedule = [{"day": day.isoformat(), "mwh": round(mwh, 3)} for day, mwh in scheduled]
    terminal_record: dict[str, Any] | None = None
    links: tuple[Link, ...] = ()
    stores: tuple[Store, ...] = ()
    volume_added: dict[date, float] = {}
    if terminal is not None:
        node = f"{name}, added cargo {index}"
        link_id, tank = f"sendout:{inflow_id}", f"tank:{inflow_id}"
        inflows: tuple[Inflow, ...] = (
            Inflow(
                inflow_id=inflow_id,
                kind="lng",
                node=node,
                day=arrival,
                maximum_mwh=round(delivered, 3),
                minimum_mwh=round(delivered, 3),
                cost_per_mwh=round(cost, 6) if cost is not None else 0.0,
                priced=priced,
                label=label,
                book_id=book_id,
            ),
        )
        links = tuple(
            Link(
                link_id=link_id,
                source=node,
                target=hub,
                day=day,
                capacity_mwh=round(right[day], 3),
                label=f"{label} send-out",
            )
            for day in inside
            if right[day] > 0
        )
        volume_added = {item.day: item.capacity_mwh for item in links}
        still = sum(mwh for day, mwh in right.items() if day > days[-1])
        limits = []
        for day in days:
            if day > last:
                limits.append((day, 0.0))
            elif day == days[-1]:
                limits.append((day, round(min(delivered, still), 3)))
        closing = None
        if still > 0:
            after = days[-1] + timedelta(days=1)
            bid, _depth, basis = money.quote(hub, after, "bid")
            fee = next(
                (
                    market.fee_per_mwh
                    for market in book.markets
                    if market.node == hub and market.day == days[-1]
                ),
                0.0,
            )
            if bid is None:
                assumptions.append(
                    f"{label}: no {hub} price is held for {after:%d %b}, so gas left in its "
                    "tank at the end of the plan is not valued."
                )
            else:
                closing = round(bid - fee, 6)
                assumptions.append(
                    f"{label}: gas left in its tank at the end of the plan is valued at the "
                    f"{hub} {basis} bid for {after:%d %b}"
                    + (", less the fee to trade." if fee else ".")
                )
        stores = (
            Store(
                store_id=tank,
                node=node,
                opening_mwh=0.0,
                maximum_mwh=round(delivered, 3),
                injection_limit_mwh=round(delivered, 3),
                withdrawal_limit_mwh=round(delivered, 3),
                closing_value_per_mwh=closing,
                label=f"{label} tank",
                stock_limits=tuple(limits),
            ),
        )
        terminal_record = {
            "node": node,
            "label": label,
            "hub": hub,
            "slots": [],
            "links": [link_id] if links else [],
            "stores": [tank],
            "scheduled": {
                day.isoformat(): round(mwh, 3) for day, mwh in scheduled if day <= days[-1]
            },
        }
        assumptions.append(
            f"{label}: it lands in a tank of its own at {name} on {arrival:%d %b} and is sent "
            f"out into {hub} as the plan chooses, at up to {rate:,.0f} MWh a gas day, by "
            f"{last:%d %b}; it shares no slot, tank or offer with the terminal's other cargoes."
        )
        left_out.append(
            f"{label}: an outage at the terminal is not applied to its send-out, and the "
            "terminal's operator times are not read."
        )
        told_ids = {"inflow": inflow_id, "send_out": link_id, "tank": tank}
    else:
        inflows = tuple(
            Inflow(
                inflow_id=inflow_id,
                kind="lng",
                node=hub,
                day=day,
                maximum_mwh=round(mwh, 3),
                minimum_mwh=round(mwh, 3),
                cost_per_mwh=round(cost, 6) if cost is not None else 0.0,
                priced=priced,
                label=label,
                book_id=book_id,
            )
            for day, mwh in scheduled
            if day <= days[-1] and mwh > 0
        )
        volume_added = {item.day: item.maximum_mwh for item in inflows}
        assumptions.append(
            f"{label}: delivered at {hub} from {arrival:%d %b} at {rate:,.0f} MWh a gas day, "
            "as the cargo plan schedules it; no terminal, tank or regas charge is planned."
        )
        told_ids = {"inflow": inflow_id, "send_out": None, "tank": None}
    after_plan = sum(mwh for day, mwh in scheduled if day > days[-1])
    if terminal is None and after_plan > _MOVED:
        left_out.append(
            f"{label}: {after_plan:,.0f} MWh is delivered after the plan's last gas day and "
            "is not planned."
        )
    told = {
        "kind": KIND,
        "target": f"in:{inflow_id}",
        "label": label,
        "priced": priced,
        "at": at,
        "terminal": None if terminal is None else terminal.terminal_id,
        "hub": hub,
        "book": book_id or None,
        "arrival_day": arrival.isoformat(),
        "send_out_last_day": last.isoformat(),
        # The gas days its send-out spans inside the plan, as another change's are said.
        "first_day": arrival.isoformat(),
        "last_day": min(last, days[-1]).isoformat(),
        "send_out_mwh_per_day": round(rate, 3),
        "rate_source": rate_source,
        "size": size,
        "sailing_days": sailing,
        "boil_off_mwh": round(float(plan.boil_off_mwh), 3),
        "boil_off_pct_per_day": boil_rate,
        "gas_in_kind_mwh": round(float(plan.gas_in_kind_mwh), 3),
        "gas_in_kind_pct": in_kind_pct,
        "delivered_mwh": round(delivered, 3),
        "scheduled": told_schedule,
        "mwh": round(sum(item.maximum_mwh for item in inflows), 3),
        "price": price,
        "ids": told_ids,
    }
    return AddedCargo(
        index=index,
        book_id=book_id,
        hub=hub,
        told=told,
        inflows=inflows,
        links=links,
        stores=stores,
        terminal=terminal_record,
        volume=volume_added,
        assumptions=tuple(assumptions),
        left_out=tuple(left_out),
    )


def resolved(
    session, composed, changes: Sequence[Mapping[str, Any]], *, now: datetime
) -> list[Any]:
    """``changes`` with every added cargo read as the book would take it.

    Raises:
        WhatIfError: More cargoes than one question may add, or one that does not fit.
    """

    count = sum(1 for change in changes if str(change.get("kind") or "") == KIND)
    if count > MAX_CARGOES:
        raise _error(f"at most {MAX_CARGOES} added cargoes in one question")
    out: list[Any] = []
    index = 0
    for change in changes:
        if str(change.get("kind") or "") == KIND:
            index += 1
            out.append(resolve(session, composed, change, index, now=now))
        else:
            out.append(change)
    return out


def planned(told: Mapping[str, Any], plan: Any) -> list[dict[str, Any]]:
    """Where the best plan sends the added cargo's gas, by gas day: its send-out into the hub
    and what its tank holds at the end of the gas day."""

    ids = told.get("ids") or {}
    rows = []
    for day in plan.days:
        flows = dict(day.flows)
        stock = dict(day.stock)
        takes = dict(day.takes)
        if ids.get("send_out"):
            sent = float(flows.get(ids["send_out"], 0.0))
            held = float(stock.get(ids["tank"], 0.0))
        else:
            sent, held = float(takes.get(ids["inflow"], 0.0)), 0.0
        if sent > _MOVED or held > _MOVED:
            rows.append(
                {
                    "day": day.day.isoformat(),
                    "send_out_mwh": round(sent, 3),
                    "tank_mwh": round(held, 3),
                }
            )
    return rows


__all__ = [
    "KIND",
    "MAX_CARGOES",
    "PRICE_PRODUCTS",
    "PRICE_UNITS",
    "AddedCargo",
    "choices",
    "planned",
    "resolve",
    "resolved",
]
