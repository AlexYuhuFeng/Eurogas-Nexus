"""Sea conditions at an LNG terminal's approach, as the MILP's arrival-day availability (AGENTS.md
rules 17, 18, 19).

The Cargo board's MILP takes, per receiving terminal, the day offsets on which a ship can be
taken (``available_arrival_days``). This module reads the stored ECMWF Open Data forecast at the
terminal's approach point (10 m wind, significant wave height; ``ecmwf_scalar_forecasts``) and
says, per gas day of the horizon, whether the terminal is closed for berthing and why.

What is read, and how far it can be trusted:

* **Position.** The terminal's ENTSOG LNG entry point in the reference network (the position
  ENTSOG's map gives it: a display approximation, never surveyed). The forecast cell is the
  nearest cell of the 0.25 degree grid (about 28 km), recorded per value. If the wave model has
  no value there (the provider marks the cell missing: land) the day is judged on wind alone and
  says so; no sea point is chosen silently.
* **Forecast.** Per gas day, the newest stored run with a wind value in that day. Steps are
  3-hourly (6-hourly past 144 h); a day is closed when *any* step in it exceeds a limit. A day no
  stored run reaches is ``not_forecast``: it stays open and is labelled so, never "calm".
* **Limits.** The firm's own berthing limits for the terminal when it holds them (recorded with a
  source on the terminal's approach entity), else the default planning limits below, labelled an
  assumption, never presented as the terminal's rule.

Pure of the clock: ``as_of`` is passed in.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from eurogas_nexus.application.lng_milp_inputs import (
    held_field,
    missing_field,
)
from eurogas_nexus.db.repositories.ecmwf_scalar_forecasts import (
    ENTITY_TYPE,
    QUALITY_FORECAST,
    entity_id_for,
    point_id_for,
    series_id_for,
)
from eurogas_nexus.ingestion.ecmwf_open_data import ECMWF_ATTRIBUTION

FIELD_NAME = "available_arrival_days"
UNIT = "gas-day offsets"

#: m/s to knots (1 kn = 1852 m / 3600 s).
KNOTS_PER_MS = 3600.0 / 1852.0

#: Default berthing limits, used only when the firm holds none for the terminal. A planning
#: assumption of this product, set conservatively against the practice LNG terminals commonly
#: publish and apply (tug-assisted berthing is suspended in the low-to-mid 20s of knots of wind
#: and in waves of about two metres of significant height). It is not any terminal's rule and not
#: a published standard: the terminal's own limits replace it.
DEFAULT_WIND_LIMIT_KN = 25.0
DEFAULT_WAVE_LIMIT_M = 2.0
DEFAULT_LIMITS_BASIS = (
    "Assumed default limits: berthing closed above 25 kn of 10 m wind or 2.0 m of significant "
    "wave height. A conservative planning assumption in line with typical LNG berthing practice; "
    "it is not this terminal's own rule. Replace it with the terminal's operating limits."
)
MODIFICATION_NOTICE = (
    "Wind in knots, daily maxima and the open/closed judgement are derived by Eurogas Nexus from "
    "ECMWF forecast values; ECMWF does not endorse them."
)

#: Runs newer than this many days before ``as_of`` are considered; older ones add nothing a
#: newer run does not say better.
RUN_LOOKBACK_DAYS = 4
_PARAMS = ("10u", "10v", "swh")


def terminal_key(terminal_id: str) -> str:
    """The key a terminal's approach point is stored under: the id before a ``:product``
    suffix (two FSRU slots at one site share one point)."""

    return terminal_id.split(":")[0]


def terminal_position(session: Any, terminal_id: str) -> dict[str, Any] | None:
    """Where the terminal is, from its ENTSOG LNG entry point in the reference network.

    ``None`` when no entry point is recorded for the terminal or none has a position: nothing
    is guessed from the name. Several points (Mukran, Fos): the first by id, and which one is
    recorded.
    """

    from eurogas_nexus.application.lng_milp_inputs import _reference_nodes, terminal_point_ids

    nodes = sorted(
        _reference_nodes(session, terminal_point_ids(terminal_key(terminal_id))),
        key=lambda node: str(node.id),
    )
    for node in nodes:
        if node.lat is None or node.lon is None:
            continue
        quality = str((node.metadata_json or {}).get("coordinate_quality") or "map approximation")
        return {
            "latitude": float(node.lat),
            "longitude": float(node.lon),
            "source": f"ENTSOG reference network, {node.name} ({node.id}), {quality}",
            "node_id": str(node.id),
        }
    return None


def capture_points(session: Any) -> list[dict[str, Any]]:
    """Every choosable terminal that has a position, once per approach point: what the capture
    requests."""

    from eurogas_nexus.application.lng_cargo_economics import terminal_choices

    seen: dict[str, dict[str, Any]] = {}
    for choice in terminal_choices(session):
        key = terminal_key(choice["terminal_id"])
        if key in seen:
            continue
        position = terminal_position(session, key)
        if position is not None:
            seen[key] = {"terminal_key": key, "name": choice["name"], **position}
    return list(seen.values())


def berthing_limits(session: Any, key: str) -> dict[str, Any]:
    """The limits in force for a terminal: the firm's own, or the default assumption.

    The firm's limits are ``metadata_json["berthing_limits"]`` of the terminal's approach entity:
    ``{wind_kn, wave_hs_m, source, as_of, entered_by}``. Without a stated ``source`` and two
    positive numbers they are not used: a limit presented as the terminal's rule needs its source.
    """

    from eurogas_nexus.db.models.research import CanonicalEntityRecord

    entity = session.get(CanonicalEntityRecord, entity_id_for(key))
    held = ((entity.metadata_json if entity is not None else None) or {}).get("berthing_limits")
    if isinstance(held, dict):
        wind, wave = held.get("wind_kn"), held.get("wave_hs_m")
        source = str(held.get("source") or "").strip()
        if (
            source
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (wind, wave))
            and wind > 0
            and wave > 0
        ):
            return {
                "basis": "firm",
                "wind_kn": float(wind),
                "wave_hs_m": float(wave),
                "source": source,
                "as_of": held.get("as_of"),
                "entered_by": held.get("entered_by"),
                "basis_text": "The firm's own berthing limits for this terminal.",
            }
    return {
        "basis": "default_assumption",
        "wind_kn": DEFAULT_WIND_LIMIT_KN,
        "wave_hs_m": DEFAULT_WAVE_LIMIT_M,
        "source": None,
        "as_of": None,
        "entered_by": None,
        "basis_text": DEFAULT_LIMITS_BASIS,
    }


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _stored_steps(session: Any, key: str, as_of: datetime) -> dict[datetime, dict[datetime, dict]]:
    """``{run issue time: {valid time: {param: (value, quality, row)}}}`` known at ``as_of``."""

    from sqlalchemy import select

    from eurogas_nexus.db.models.research import ForecastObservationRecord as Row

    series = {series_id_for(key, name): name for name in _PARAMS}
    rows = session.scalars(
        select(Row).where(
            Row.series_id.in_(tuple(series)),
            Row.available_at_utc <= as_of,
            Row.forecast_issued_at <= as_of,
            Row.forecast_issued_at >= as_of - timedelta(days=RUN_LOOKBACK_DAYS),
        )
    )
    runs: dict[datetime, dict[datetime, dict]] = defaultdict(lambda: defaultdict(dict))
    for row in rows:
        step = runs[_utc(row.forecast_issued_at)][_utc(row.forecast_valid_start)]
        step[series[row.series_id]] = (row.value, row.quality_state, row)
    return runs


def _wind_kn(entry: dict) -> float | None:
    u, v = entry.get("10u"), entry.get("10v")
    if not u or not v or u[1] != QUALITY_FORECAST or v[1] != QUALITY_FORECAST:
        return None
    return math.hypot(u[0], v[0]) * KNOTS_PER_MS


def _gas_day_windows(as_of: datetime, horizon_days: int) -> list[tuple[str, datetime, datetime]]:
    from eurogas_quant.market.gas_day import gas_day_label, gas_day_start_for_date

    first = datetime.fromisoformat(gas_day_label(as_of)).date()
    return [
        (
            (first + timedelta(days=d)).isoformat(),
            gas_day_start_for_date(first + timedelta(days=d)),
            gas_day_start_for_date(first + timedelta(days=d + 1)),
        )
        for d in range(horizon_days)
    ]


def _day(
    offset: int,
    label: str,
    start: datetime,
    end: datetime,
    runs: dict[datetime, dict[datetime, dict]],
    as_of: datetime,
    limits: dict[str, Any],
) -> dict[str, Any]:
    """One gas day: judged on the newest stored run with a wind value in it."""

    base = {"day": offset, "gas_day": label}
    for issued in sorted(runs, reverse=True):
        winds = {
            valid: speed
            for valid, entry in runs[issued].items()
            if max(start, as_of) <= valid < end and (speed := _wind_kn(entry)) is not None
        }
        if not winds:
            continue
        steps = {valid: runs[issued][valid] for valid in winds}
        wind = max(winds.values())
        waves = [
            entry["swh"][0]
            for entry in steps.values()
            if "swh" in entry and entry["swh"][1] == QUALITY_FORECAST
        ]
        wave_missing = any(
            (entry["10u"][2].provenance or {}).get("wave_cells", {}).get("swh", {}).get("state")
            == "land"
            for entry in steps.values()
        )
        wave = max(waves) if waves else None
        reasons: list[str] = []
        if wind > limits["wind_kn"]:
            reasons.append(f"wind {wind:.0f} kn above the {limits['wind_kn']:.0f} kn limit")
        if wave is not None and wave > limits["wave_hs_m"]:
            reasons.append(f"waves {wave:.1f} m above the {limits['wave_hs_m']:.1f} m limit")
        if wave is not None:
            wave_state = "assessed"
        elif wave_missing:
            wave_state = "land_cell"
        else:
            wave_state = "not_stored"
        any_step = next(iter(steps.values()))
        cell = any_step["10u"][2].provenance.get("grid_cell", {})
        run_hours = sorted(
            round((valid - issued).total_seconds() / 3600) for valid in steps
        )
        return {
            **base,
            "status": "closed" if reasons else "open",
            "closed": bool(reasons),
            "wind_max_kn": round(wind, 1),
            "wave_max_m": None if wave is None else round(wave, 2),
            "wave_state": wave_state,
            "reason": "; ".join(reasons) if reasons else None,
            "run_issued_at_utc": issued.isoformat(),
            "steps_h": [run_hours[0], run_hours[-1]],
            "steps_used": len(steps),
            "grid_cell": {
                "latitude": cell.get("latitude"),
                "longitude": cell.get("longitude"),
                "distance_km": cell.get("distance_km"),
            },
        }
    return {
        **base,
        "status": "not_forecast",
        "closed": False,
        "wind_max_kn": None,
        "wave_max_m": None,
        "wave_state": None,
        "reason": "No stored forecast reaches this day: open, not assessed.",
        "run_issued_at_utc": None,
        "steps_h": None,
        "steps_used": 0,
        "grid_cell": None,
    }


def arrival_days(
    session: Any, terminal_id: str, *, as_of: datetime, horizon_days: int
) -> dict[str, Any] | None:
    """Per gas day of the horizon: closed for berthing or not, with the numbers behind it.
    ``None`` when no stored forecast is held for the terminal's approach point at ``as_of``."""

    as_of = _utc(as_of)
    key = terminal_key(terminal_id)
    runs = _stored_steps(session, key, as_of)
    if not runs:
        return None
    limits = berthing_limits(session, key)
    days = [
        _day(offset, label, start, end, runs, as_of, limits)
        for offset, (label, start, end) in enumerate(_gas_day_windows(as_of, horizon_days))
    ]
    return {"limits": limits, "days": days, "runs": sorted(r.isoformat() for r in runs)}


def arrival_days_field(
    session: Any, terminal_id: str, *, as_of: datetime, horizon_days: int
) -> dict[str, Any]:
    """The sixth MILP input: the day offsets open for berthing, same shape as the other five."""

    position = terminal_position(session, terminal_id)
    if position is None:
        return missing_field(
            UNIT,
            "No position is held for this terminal (no ENTSOG LNG entry point with a map "
            "position), so no sea forecast can be read for it. Every day is taken as open.",
        )
    result = arrival_days(session, terminal_id, as_of=as_of, horizon_days=horizon_days)
    if result is None:
        return missing_field(
            UNIT,
            "No ECMWF wind forecast is stored for this terminal's approach point as of the "
            "evaluation time. Every day is taken as open.",
        )
    days, limits = result["days"], result["limits"]
    forecast = [d for d in days if d["status"] != "not_forecast"]
    newest = max(d["run_issued_at_utc"] for d in forecast) if forecast else None
    open_days = [d["day"] for d in days if not d["closed"]]
    closed = [d for d in days if d["closed"]]
    field = held_field(
        0.0,
        UNIT,
        f"{ECMWF_ATTRIBUTION}; IFS forecast at the terminal's approach; "
        + ("firm's berthing limits" if limits["basis"] == "firm" else "assumed default limits"),
        newest,
        indicative=limits["basis"] != "firm",
        detail={
            "horizon_days": horizon_days,
            "limits": {
                "wind_kn": limits["wind_kn"],
                "wave_hs_m": limits["wave_hs_m"],
                "basis": limits["basis"],
                "basis_text": limits["basis_text"],
                "source": limits["source"],
                "as_of": limits["as_of"],
            },
            "position": {
                "latitude": position["latitude"],
                "longitude": position["longitude"],
                "source": position["source"],
                "point_id": point_id_for(terminal_key(terminal_id)),
            },
            "days": days,
            "closed_days": [d["day"] for d in closed],
            "not_forecast_days": [d["day"] for d in days if d["status"] == "not_forecast"],
            "attribution": ECMWF_ATTRIBUTION,
            "modification_notice": MODIFICATION_NOTICE,
        },
    )
    field["value"] = open_days
    return field


__all__ = [
    "DEFAULT_LIMITS_BASIS",
    "DEFAULT_WAVE_LIMIT_M",
    "DEFAULT_WIND_LIMIT_KN",
    "ENTITY_TYPE",
    "FIELD_NAME",
    "KNOTS_PER_MS",
    "UNIT",
    "arrival_days",
    "arrival_days_field",
    "berthing_limits",
    "capture_points",
    "terminal_key",
    "terminal_position",
]
