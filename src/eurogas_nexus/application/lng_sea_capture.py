"""Capture the wind and wave forecast at every LNG terminal's approach point (rules 5, 18, 19).

One run of the ECMWF IFS open data (00z or 12z reach ten days; 06z and 18z reach 90 hours) is
read field by field for the five stored parameters (10u, 10v, swh, mwd, mwp) at the position of
every terminal the product can place, decoded in native units and appended through
``ecmwf_scalar_forecasts`` (idempotent: re-running a run adds only what is new). The 2 m
temperature capture (``scripts/ops/ingest_ecmwf_forecasts.py``) is unchanged.

A field the provider has not published yet, or that fails to decode, is reported and skipped:
the days it would have covered stay "not forecast" until a later run captures them, never
calm. The caller owns the transaction.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from eurogas_nexus.application.lng_sea_conditions import capture_points
from eurogas_nexus.db.repositories.ecmwf_scalar_forecasts import (
    STORED_UNITS,
    append_ecmwf_scalar_forecast,
    binding_for,
    ensure_sea_approach_identities,
    point_id_for,
)
from eurogas_nexus.ingestion.ecmwf_grib import EcmwfGribError
from eurogas_nexus.ingestion.ecmwf_open_data import (
    EcmwfLocation,
    EcmwfOpenDataError,
    EcmwfOpenDataRequest,
)

#: Hours after issue by which a run is normally fully published.
PUBLICATION_LAG_HOURS = 9


def steps_for_cycle(cycle_hour: int) -> tuple[int, ...]:
    """The forecast steps captured: 3-hourly to 144 h then 6-hourly to 240 h from 00z/12z; the
    shorter 06z/18z runs end at 90 h."""

    if cycle_hour in (0, 12):
        return (*range(0, 145, 3), *range(150, 241, 6))
    return tuple(range(0, 91, 3))


def candidate_runs(now: datetime, count: int = 4) -> list[tuple[date, int]]:
    """The newest runs likely published by ``now``, newest first."""

    latest = (now - timedelta(hours=PUBLICATION_LAG_HOURS)).astimezone(UTC)
    latest = latest.replace(hour=latest.hour - latest.hour % 6, minute=0, second=0, microsecond=0)
    return [
        ((issued := latest - timedelta(hours=6 * n)).date(), issued.hour) for n in range(count)
    ]


def capture_sea_run(
    session: Any,
    *,
    client: Any,
    decoder: Any,
    run_date: date,
    cycle_hour: int,
    now: datetime,
    steps: tuple[int, ...] | None = None,
) -> dict[str, Any]:
    """Capture one run for every placeable terminal; returns the accounting and the problems."""

    points = capture_points(session)
    report: dict[str, Any] = {
        "run_date": run_date.isoformat(),
        "cycle_hour": cycle_hour,
        "terminals": len(points),
        "fields_stored": 0,
        "rows_inserted": 0,
        "rows_duplicate": 0,
        "land_cells": {},
        "failed": [],
    }
    if not points:
        return report
    for point in points:
        ensure_sea_approach_identities(
            session,
            terminal_key=point["terminal_key"],
            display_name=point["name"],
            latitude=point["latitude"],
            longitude=point["longitude"],
            position_source=point["source"],
            now=now,
        )
    locations = tuple(
        EcmwfLocation(point_id_for(p["terminal_key"]), p["latitude"], p["longitude"])
        for p in points
    )
    for step in steps if steps is not None else steps_for_cycle(cycle_hour):
        for parameter in STORED_UNITS:
            request = EcmwfOpenDataRequest(
                run_date=run_date,
                cycle_hour=cycle_hour,
                step_hours=step,
                locations=locations,
                parameter=parameter,
            )
            try:
                field = client.retrieve(request)
                decoded = decoder.decode_scalar(field)
                with session.begin_nested():
                    summary = append_ecmwf_scalar_forecast(
                        session,
                        bindings=[binding_for(p["terminal_key"], parameter) for p in points],
                        transport=field,
                        decoded=decoded,
                        ingested_at_utc=max(now, field.run.receipt_completed_at_utc),
                    )
            except (EcmwfOpenDataError, EcmwfGribError) as exc:
                report["failed"].append(
                    {"parameter": parameter, "step_hours": step, "error": type(exc).__name__}
                )
                if not report["fields_stored"] and len(report["failed"]) >= 2:
                    report["not_published"] = True  # the run is not out yet: try an older one
                    return report
                continue
            report["fields_stored"] += 1
            report["rows_inserted"] += summary.inserted
            report["rows_duplicate"] += summary.duplicates
            for point_id in summary.missing_points:
                report["land_cells"].setdefault(parameter, set()).add(point_id)
    report["land_cells"] = {k: sorted(v) for k, v in report["land_cells"].items()}
    return report
