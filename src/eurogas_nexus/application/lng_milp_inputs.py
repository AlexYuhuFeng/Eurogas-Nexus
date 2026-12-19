"""What the product holds for the Cargo board's MILP panel: terminals and their inputs (AGENTS.md
rules 17 and 19).

The MILP (``POST /api/lng/milp/optimize``) takes, per receiving terminal, the hub price, the
regas tariff, the tank capacity, the starting tank and the send-out cap. The panel used to
carry those as typed constants. This module reads them from where the product holds them and
says, per value, where from and how far to trust it:

``hub_price_eur_mwh``
    The valuation snapshot's price for the hub and the arrival month (``reader.price``:
    licensed quote, settlement or the firm's mark, entitlement checked). A mid or a settlement is
    ``indicative`` (not executable), a firm mark or an executable side ``held``. A demonstration
    price is never offered as a market price (rule 17): missing, with the reason. A hub quoted in
    another currency is converted with the snapshot's own FX; no FX held, no figure.

``regas_tariff_eur_mwh``
    The tariff register's ``price_terminal``: the firm's terms, else the reviewed public tariff
    (both ``held``), else a candidate (``indicative``), else missing with the register's reason
    (an operator whose reuse terms the firm has not recorded is never read: rule 18). The
    register prices a cargo; the figure here is that charge over the cargo's MWh, so a fixed
    per-cargo charge is spread over the cargo the panel asks about.

``tank_capacity_mwh``, ``initial_tank_mwh``
    GIE ALSI's declared total maximum inventory (DTMI) and inventory, newest gas day, TWh to MWh,
    only from a row published under the terminal's own facility (the map's "site" rule): a
    country aggregate is never a terminal's tank.

``max_sendout_mwh_per_day``
    ENTSOG's newest firm technical entry capacity at the terminal's LNG entry point, in energy as
    published (the map's rule, ``application/map_assets``). ALSI's actual send-out is not a
    capacity and is never used as one; ALSI's declared send-out capacity (DTRS) is not stored.

The terminal-to-ALSI link is the product's existing one: the terminal's ENTSOG entry point
(``terminal_point_ids`` below, over the entry-tariff mapping of
``lng_cargo_economics``), that point's EIC in the reference network, and the
reviewed GIE-facility-to-point alias table (``reference_data/outage_asset_aliases.json``). No id is
guessed from a name. Whatever cannot be read is ``missing`` with a sentence; the panel then asks
the trader to type it, and the optimize result states which inputs were typed.

Pure of the clock: ``now`` is passed in.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

HELD = "held"
INDICATIVE = "indicative"
MISSING = "missing"

#: The cargo the regas tariff is spread over when the caller names none: the panel's default.
DEFAULT_CARGO_MWH = 1_000_000.0
#: The arrival month defaults to the month that contains ``as_of`` plus this many days.
ARRIVAL_LEAD_DAYS = 14
#: The MILP horizon the arrival days are read for when the caller names none (the panel's default).
DEFAULT_HORIZON_DAYS = 30

#: The inputs a terminal's panel row takes, named as the optimize request names them.
INPUT_FIELDS = (
    "hub_price_eur_mwh",
    "regas_tariff_eur_mwh",
    "tank_capacity_mwh",
    "initial_tank_mwh",
    "max_sendout_mwh_per_day",
    "berth_turnaround_days",
    "available_arrival_days",
)
_UNITS = {
    "hub_price_eur_mwh": "EUR/MWh",
    "regas_tariff_eur_mwh": "EUR/MWh",
    "tank_capacity_mwh": "MWh",
    "initial_tank_mwh": "MWh",
    "max_sendout_mwh_per_day": "MWh/d",
    "berth_turnaround_days": "days",
    "available_arrival_days": "gas-day offsets",
}

_TARIFF_REASONS = {
    "needs_firm_terms": (
        "The operator publishes its tariff under terms that need the firm's written permission, "
        "none is recorded, and no firm terms for this terminal are held."
    ),
    "no_tariff_in_force": (
        "No firm terms and no register tariff are held for this terminal for the arrival month."
    ),
    "conflicting_tariffs_in_force": (
        "The register holds two different tariffs for this terminal starting the same day, so "
        "none is priced."
    ),
    "cargo_class_not_offered": (
        "The register's tariff for this terminal does not offer a slot for a cargo of this size."
    ),
}

Entitled = Callable[[list[dict[str, Any]]], list[dict[str, Any]]]


def held_field(
    value: float,
    unit: str,
    source: str,
    as_of: str | None,
    *,
    indicative: bool = False,
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One input the product holds: its value, where from, as of when, and how far to trust it."""

    return {
        "value": value,
        "unit": unit,
        "basis": INDICATIVE if indicative else HELD,
        "source": source,
        "as_of": as_of,
        "reason": None,
        "detail": detail or {},
    }


def missing_field(unit: str, reason: str) -> dict[str, Any]:
    """One input the product does not hold, with the reason; the trader types it."""

    return {
        "value": None,
        "unit": unit,
        "basis": MISSING,
        "source": None,
        "as_of": None,
        "reason": reason,
        "detail": {},
    }


def default_arrival_month(as_of: datetime) -> str:
    moment = as_of + timedelta(days=ARRIVAL_LEAD_DAYS)
    return f"{moment.year:04d}-{moment.month:02d}"


def _iso(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    aware = moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)
    return aware.isoformat()


# --- hub price ---------------------------------------------------------------------------------


def hub_price_field(reader: Any, hub: str, arrival_month: str) -> dict[str, Any]:
    """The hub's price for the arrival month in EUR/MWh, as the valuation snapshot reads it."""

    from eurogas_nexus.domain.valuation.periods import DeliveryPeriod
    from eurogas_quant.valuation.quality import InputClass

    unit = _UNITS["hub_price_eur_mwh"]
    if not hub:
        return missing_field(unit, "The terminal's hub is not known, so no hub price is read.")
    period = DeliveryPeriod.month(int(arrival_month[:4]), int(arrival_month[5:7]))
    price = reader.price(hub, period)
    if not price.held or price.value is None:
        return missing_field(
            unit, f"No {hub} price is held for {arrival_month} that this caller may read."
        )
    if price.input_class is InputClass.SIMULATED:
        return missing_field(
            unit,
            f"Only a demonstration price is held for {hub}; it is not a market price and is "
            "not offered.",
        )
    value = Decimal(price.value)
    source = f"{price.label or hub} ({price.source_family or 'held'})"
    as_of = _iso(price.as_of_utc)
    currency = price.currency or "EUR"
    detail: dict[str, Any] = {
        "input_class": price.input_class.value,
        "native_value": price.detail.get("native_value"),
        "native_unit": price.detail.get("native_unit"),
        "reference": price.source_ref,
    }
    if currency != "EUR":
        rate = reader.fx(currency, "EUR", period)
        if not rate.held or rate.value is None:
            return missing_field(
                unit,
                f"The {hub} price is held in {currency}/MWh and no {currency}/EUR rate is held, "
                "so there is no EUR figure.",
            )
        value = value * Decimal(rate.value)
        detail["fx"] = f"{currency}/EUR {rate.value} ({rate.label or rate.source_ref})"
        source = f"{source}; {detail['fx']}"
    indicative = price.input_class not in (InputClass.SOURCED, InputClass.FIRM_MARK)
    return held_field(
        round(float(value), 4), unit, source, as_of, indicative=indicative, detail=detail
    )


# --- regas tariff ------------------------------------------------------------------------------


def regas_tariff_field(
    session: Any, reader: Any, terminal_id: str, arrival_month: str, cargo_mwh: float
) -> dict[str, Any]:
    """The register's regas charge for a cargo of ``cargo_mwh``, per MWh, in EUR."""

    from eurogas_nexus.application.lng_terminal_tariff_register import price_terminal
    from eurogas_nexus.db.models import LngTerminalTermsRecord
    from eurogas_nexus.domain.valuation.periods import DeliveryPeriod

    unit = _UNITS["regas_tariff_eur_mwh"]
    charge = price_terminal(session, terminal_id, arrival_month=arrival_month, cargo_mwh=cargo_mwh)
    if charge.charge is None or charge.currency is None:
        reason = _TARIFF_REASONS.get(
            charge.reason or "", "The tariff register holds no regas charge for this terminal."
        )
        return missing_field(unit, reason)
    value = Decimal(str(charge.charge)) / Decimal(str(cargo_mwh))
    detail: dict[str, Any] = {
        "cargo_mwh": cargo_mwh,
        "charge_per_cargo": charge.charge,
        "currency": charge.currency,
        "excludes": list(charge.excludes),
        "rule": "regas charge for a cargo of this size divided by its MWh",
    }
    if charge.currency != "EUR":
        period = DeliveryPeriod.month(int(arrival_month[:4]), int(arrival_month[5:7]))
        rate = reader.fx(charge.currency, "EUR", period)
        if not rate.held or rate.value is None:
            return missing_field(
                unit,
                f"The tariff is held in {charge.currency} and no {charge.currency}/EUR rate is "
                "held, so there is no EUR figure.",
            )
        value = value * Decimal(rate.value)
        detail["fx"] = f"{charge.currency}/EUR {rate.value} ({rate.label or rate.source_ref})"
    as_of = None
    if charge.basis == "firm_terms":
        row = session.get(LngTerminalTermsRecord, terminal_id)
        source = f"firm terms: {row.name if row else terminal_id}"
        as_of = _iso(row.updated_at_utc) if row is not None else None
    else:
        starts = [item.valid_from for item in charge.charges if item.valid_from]
        as_of = max(starts) if starts else None
        status = "reviewed" if charge.basis == "reviewed_public" else "candidate, not yet reviewed"
        urls = sorted({item.source_url for item in charge.charges if item.source_url})
        source = f"terminal tariff register ({status})" + (f": {urls[0]}" if urls else "")
        detail["tariff_ids"] = list(charge.tariff_ids)
    return held_field(
        round(float(value), 4),
        unit,
        source,
        as_of,
        indicative=charge.indicative,
        detail=detail,
    )


# --- GIE ALSI and ENTSOG -----------------------------------------------------------------------


def terminal_point_ids(terminal_id: str) -> tuple[str, ...]:
    """The ENTSOG LNG entry points a terminal enters the grid through (empty when none is
    recorded): by its id, the id before a ``:product`` suffix, or an alias of the published
    terminal it is known as. The mapping the entry tariff is read with."""

    from eurogas_nexus.application.lng_cargo_economics import _LNG_TSO_POINT_IDS
    from eurogas_nexus.domain.lng.published_tariffs import published_terminals

    for key in (terminal_id, terminal_id.split(":")[0]):
        if key in _LNG_TSO_POINT_IDS:
            return _LNG_TSO_POINT_IDS[key]
    for published in published_terminals():
        if published.known_as(terminal_id.split(":")[0]):
            for alias in (published.terminal_id, *published.aliases):
                if alias in _LNG_TSO_POINT_IDS:
                    return _LNG_TSO_POINT_IDS[alias]
    return ()


def _reference_nodes(session: Any, point_ids: Iterable[str]) -> list[Any]:
    from eurogas_nexus.db.models import ReferenceNode
    from eurogas_nexus.db.models.reference_network import REFERENCE_RETIRED_QUALITY

    wanted = {pid.upper() for pid in point_ids}
    found = []
    for node in session.query(ReferenceNode).filter(ReferenceNode.node_type == "lng").all():
        if node.data_quality == REFERENCE_RETIRED_QUALITY:
            continue
        keys = {str(node.source_record_id or "").upper(), str(node.id).upper()}
        keys |= {key.removeprefix("ENTSOG-") for key in keys}
        if keys & wanted:
            found.append(node)
    return found


def _site_codes(session: Any, point_ids: tuple[str, ...]) -> list[str]:
    """GIE facility codes a terminal's ALSI rows may be published under: its entry point's own
    EIC in the reference network, and the reviewed GIE-facility aliases of that point."""

    from eurogas_nexus.application.map_assets import _eic_of
    from eurogas_nexus.reference_data.outage_aliases import shipped_aliases

    codes: list[str] = []
    for node in _reference_nodes(session, point_ids):
        eic = _eic_of(node)
        if eic and eic not in codes:
            codes.append(eic)
    wanted = {pid.upper() for pid in point_ids}
    for eic, entry in shipped_aliases().point_for_facility.items():
        if str(entry.get("reference_point_key") or "").upper() in wanted and eic not in codes:
            codes.append(eic)
    return codes


def _newest_alsi(
    session: Any, codes: list[str], *, now: datetime, entitled: Entitled
) -> dict[str, Any] | None:
    """The newest entitled ALSI row published under one of ``codes`` (a site, not a country)."""

    from eurogas_nexus.application.identity_resolution import identity_clause
    from eurogas_nexus.application.map_assets import STOCK_LOOKBACK_DAYS
    from eurogas_nexus.db.models import LngObservationRecord

    if not codes:
        return None
    naive = session.get_bind().dialect.name == "sqlite"

    def bound(moment: datetime) -> datetime:
        return moment.replace(tzinfo=None) if naive else moment

    rows = (
        session.query(LngObservationRecord)
        .filter(identity_clause(session, LngObservationRecord))
        .filter(LngObservationRecord.terminal_id.in_(codes))
        .filter(
            LngObservationRecord.period_start_utc
            >= bound(now - timedelta(days=STOCK_LOOKBACK_DAYS))
        )
        .filter(LngObservationRecord.period_start_utc <= bound(now))
        .order_by(LngObservationRecord.period_start_utc.desc())
        .limit(50)
        .all()
    )
    candidates = [
        {
            "terminal_id": row.terminal_id,
            "gas_day": _iso(row.period_start_utc),
            "inventory_twh": row.inventory_twh,
            "dtmi_twh": row.dtmi_twh,
            "send_out_twh_d": row.send_out_twh_d,
            "source_system": row.source_system,
            "received_at_utc": _iso(row.observed_at_utc),
            "freshness": row.freshness,
            "research_only": row.research_only,
        }
        for row in rows
    ]
    allowed = entitled(candidates)
    return allowed[0] if allowed else None


def _newest_entry_capacity(
    session: Any, point_id: str, *, now: datetime, entitled: Entitled
) -> dict[str, Any] | None:
    """ENTSOG's newest firm technical entry capacity at one point, in published energy."""

    from eurogas_nexus.application.identity_resolution import identity_clause
    from eurogas_nexus.application.map_assets import (
        CAPACITY_LOOKBACK_DAYS,
        PLAUSIBLE_POINT_CAPACITY_GWH_D,
    )
    from eurogas_nexus.application.pipeline_supply import row_energy_gwh
    from eurogas_nexus.db.models import CapacityObservationRecord

    naive = session.get_bind().dialect.name == "sqlite"

    def bound(moment: datetime) -> datetime:
        return moment.replace(tzinfo=None) if naive else moment

    rows = (
        session.query(CapacityObservationRecord)
        .filter(identity_clause(session, CapacityObservationRecord))
        .filter(CapacityObservationRecord.capacity_type == "firm_technical")
        .filter(CapacityObservationRecord.direction == "entry")
        .filter(CapacityObservationRecord.point_id.in_([point_id, point_id.lower()]))
        .filter(
            CapacityObservationRecord.period_start_utc
            >= bound(now - timedelta(days=CAPACITY_LOOKBACK_DAYS))
        )
        .filter(CapacityObservationRecord.period_start_utc <= bound(now))
        .order_by(CapacityObservationRecord.period_start_utc.desc())
        .limit(200)
        .all()
    )
    candidates = []
    for row in rows:
        energy, from_volume = row_energy_gwh(row)
        per_day = str(row.original_unit or "").strip().lower().endswith("/d")
        if energy is None or from_volume or not per_day:
            continue  # energy as published, per gas day: a rate per hour is not converted here
        if energy > PLAUSIBLE_POINT_CAPACITY_GWH_D:
            continue  # a "no limit" placeholder, not a capacity
        candidates.append(
            {
                "point_id": point_id,
                "gwh_d": float(energy),
                "gas_day": _iso(row.period_start_utc),
                "source_system": row.source_system,
                "received_at_utc": _iso(row.observed_at_utc),
            }
        )
    allowed = entitled(candidates)
    return allowed[0] if allowed else None


def _alsi_fields(
    session: Any, terminal_id: str, *, now: datetime, entitled: Entitled
) -> dict[str, dict[str, Any]]:
    tank_unit, start_unit, cap_unit = (
        _UNITS["tank_capacity_mwh"],
        _UNITS["initial_tank_mwh"],
        _UNITS["max_sendout_mwh_per_day"],
    )
    points = terminal_point_ids(terminal_id)
    unmapped = (
        "The product holds no link from this terminal to a GIE ALSI facility or an ENTSOG LNG "
        "entry point, so no ALSI figure is attributed to it."
    )
    if not points:
        return {
            "tank_capacity_mwh": missing_field(tank_unit, unmapped),
            "initial_tank_mwh": missing_field(start_unit, unmapped),
            "max_sendout_mwh_per_day": missing_field(cap_unit, unmapped),
        }
    out: dict[str, dict[str, Any]] = {}

    codes = _site_codes(session, points)
    alsi = _newest_alsi(session, codes, now=now, entitled=entitled)
    if alsi is None:
        no_site = (
            "GIE ALSI holds no row published under this terminal's own facility code in the last "
            "10 gas days (a country's aggregate is not this terminal's tank)."
        )
        out["tank_capacity_mwh"] = missing_field(tank_unit, no_site)
        out["initial_tank_mwh"] = missing_field(start_unit, no_site)
    else:
        source = f"GIE ALSI ({alsi['terminal_id']}, {alsi['source_system']})"
        detail = {
            "freshness": alsi["freshness"],
            "research_only": alsi["research_only"],
            "received_at_utc": alsi["received_at_utc"],
        }
        if alsi["dtmi_twh"]:
            out["tank_capacity_mwh"] = held_field(
                round(alsi["dtmi_twh"] * 1_000_000, 1),
                tank_unit,
                f"{source}: declared total maximum inventory",
                alsi["gas_day"],
                detail=detail,
            )
        else:
            out["tank_capacity_mwh"] = missing_field(
                tank_unit,
                "GIE ALSI publishes no declared maximum inventory (DTMI) in energy for it.",
            )
        if alsi["inventory_twh"] is not None:
            out["initial_tank_mwh"] = held_field(
                round(alsi["inventory_twh"] * 1_000_000, 1),
                start_unit,
                f"{source}: inventory",
                alsi["gas_day"],
                detail=detail,
            )
        else:
            out["initial_tank_mwh"] = missing_field(
                start_unit, "GIE ALSI publishes no inventory in energy for it."
            )

    if len(points) > 1:
        out["max_sendout_mwh_per_day"] = missing_field(
            cap_unit,
            f"The terminal enters the grid through several ENTSOG points ({', '.join(points)}) "
            "and the product states no split, so no single send-out cap is read.",
        )
        return out
    capacity = _newest_entry_capacity(session, points[0], now=now, entitled=entitled)
    if capacity is None:
        actual = (
            f" GIE ALSI's last send-out ({alsi['send_out_twh_d'] * 1000:.0f} GWh/d) is an actual "
            "flow, not a capacity, and is not used as one."
            if alsi is not None and alsi["send_out_twh_d"]
            else ""
        )
        out["max_sendout_mwh_per_day"] = missing_field(
            cap_unit,
            f"No ENTSOG firm technical entry capacity in energy is held for {points[0]} "
            "(last 40 gas days); GIE ALSI's declared send-out capacity is not stored." + actual,
        )
    else:
        out["max_sendout_mwh_per_day"] = held_field(
            round(capacity["gwh_d"] * 1000, 1),
            cap_unit,
            f"ENTSOG firm technical entry capacity at {capacity['point_id']} "
            f"({capacity['source_system']})",
            capacity["gas_day"],
            detail={"received_at_utc": capacity["received_at_utc"]},
        )
    return out


# --- the answer --------------------------------------------------------------------------------


def terminal_inputs(
    session: Any,
    *,
    as_of: datetime,
    caller: Any,
    entitled: Entitled,
    arrival_month: str | None = None,
    cargo_mwh: float = DEFAULT_CARGO_MWH,
    horizon_days: int = DEFAULT_HORIZON_DAYS,
) -> dict[str, Any]:
    """The terminals the desk can choose, each with its seven MILP inputs and their provenance."""

    from eurogas_nexus.application.lng_cargo_economics import terminal_choices
    from eurogas_nexus.application.lng_terminal_availability import (
        arrival_days_field,
        berth_turnaround_field,
    )
    from eurogas_nexus.application.valuation_snapshot import open_valuation_snapshot

    month = arrival_month or default_arrival_month(as_of)
    reader = open_valuation_snapshot(session, caller=caller, as_of_utc=as_of)
    prices: dict[str, dict[str, Any]] = {}
    terminals = []
    for choice in terminal_choices(session):
        terminal_id = choice["terminal_id"]
        hub = str(choice.get("hub") or "")
        if hub not in prices:
            prices[hub] = hub_price_field(reader, hub, month)
        inputs = {
            "hub_price_eur_mwh": prices[hub],
            "regas_tariff_eur_mwh": regas_tariff_field(
                session, reader, terminal_id, month, cargo_mwh
            ),
            **_alsi_fields(session, terminal_id, now=as_of, entitled=entitled),
            "berth_turnaround_days": berth_turnaround_field(session, terminal_id, as_of=as_of),
            "available_arrival_days": arrival_days_field(
                session, terminal_id, as_of=as_of, horizon_days=horizon_days
            ),
        }
        terminals.append(
            {
                "terminal_id": terminal_id,
                "name": choice["name"],
                "hub": hub,
                "country": choice.get("country"),
                "inputs": {name: inputs[name] for name in INPUT_FIELDS},
            }
        )
    return {
        "as_of": _iso(as_of),
        "arrival_month": month,
        "cargo_mwh": cargo_mwh,
        "horizon_days": horizon_days,
        "terminals": terminals,
        "notes": [
            "Every value states where it came from; a value the product does not hold is "
            "missing with the reason, and is typed by hand. The optimize result lists the "
            "inputs that were typed.",
            "Tank figures are GIE ALSI (source: GIE); send-out cap is ENTSOG firm technical "
            "entry capacity; the regas tariff is the cargo's charge over its MWh.",
            "Arrival days and the berth turnaround come from what the terminal itself publishes: "
            "its REMIT unavailability notices and the marine rules the firm recorded from its "
            "access code (kept by hand, reviewed by a second person). The ECMWF forecast "
            "(ECMWF Open Data, CC BY 4.0; modified here) closes a day only against a limit the "
            "terminal states; tidal and daylight windows are not applied, and days beyond the "
            "forecast stay open and are marked not forecast.",
        ],
    }


def voyage_key(option: dict[str, Any]) -> str:
    """How a voyage option is named in a field path: ``cargo/terminal/speed mode``."""

    return f"{option['cargo_id']}/{option['terminal_id']}/{option.get('speed_mode', 'normal')}"


_MISSING = object()


def hand_entered_value(path: str, request: dict[str, Any]) -> Any:
    """The value a field path names in the request, or ``_MISSING`` when it names nothing:
    ``terminals[GATE].tank_capacity_mwh``, ``cargoes[C1].loaded_energy_mwh``,
    ``voyage_options[C1/GATE/normal].voyage_days``, or a top-level field (``horizon_days``)."""

    head, _, field = path.partition(".")
    collection, bracket, rest = head.partition("[")
    if not bracket:
        return request[head] if head in request and not field else _MISSING
    keyed = {
        "terminals": lambda t: str(t["terminal_id"]),
        "cargoes": lambda c: str(c["cargo_id"]),
        "voyage_options": voyage_key,
    }.get(collection)
    if keyed is None or not rest.endswith("]"):
        return _MISSING
    for item in request.get(collection, []):
        if keyed(item) == rest[:-1]:
            return item.get(field, _MISSING)
    return _MISSING


def invalid_hand_entered(paths: Iterable[str], request: dict[str, Any]) -> list[str]:
    """The paths that do not name a field of the request. A typo would silently leave an input
    unlabelled as typed, so a path naming nothing is refused."""

    return [path for path in paths if hand_entered_value(path, request) is _MISSING]
