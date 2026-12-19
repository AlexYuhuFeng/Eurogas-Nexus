"""The MILP's ``available_arrival_days`` and ``berth_turnaround_days`` from what the terminal
itself publishes (AGENTS.md rules 17, 18, 19; owner direction 2026-12-19).

Arrival days are the horizon's gas days minus

* the days a REMIT notice of the terminal says it cannot take a ship (``lng_terminal_notices``),
  each closed day naming the message (id, publisher, published time, event window), and
* the days the ECMWF forecast puts wind or waves over a limit **the terminal itself states** in
  its recorded marine rules (``lng_terminal_marine_rules``). With no stated limit the forecast
  is shown as information and closes nothing; the product sets no limit of its own.

A tidal or daylight berthing window needs tide or daylight times the product does not hold (no
tide tables are fetched): the day stays open and carries the label "subject to the terminal's
tidal window" (or "daylight window"). A day past the forecast stays open and is labelled not
forecast. The berth turnaround is the reviewed slot length rounded up to whole days.

Both inputs carry the shape of the other MILP inputs (``lng_milp_inputs.held_field``): ``held``
when the terminal's rules are reviewed (or, with no rules, from the REMIT notices alone),
``indicative`` while the rules await their second person, ``missing`` with the reason when
nothing the terminal states can be read.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Any

from eurogas_nexus.application.lng_milp_inputs import held_field, missing_field
from eurogas_nexus.application.lng_sea_conditions import (
    MODIFICATION_NOTICE,
    _gas_day_windows,
    forecast_days,
    terminal_position,
)
from eurogas_nexus.application.lng_terminal_marine_rules import (
    KEPT_BY_HAND,
    rules_in_force,
    rules_payload,
)
from eurogas_nexus.application.lng_terminal_notices import notices
from eurogas_nexus.domain.route_cost.terminal_tariff_register import REVIEWED
from eurogas_nexus.ingestion.ecmwf_open_data import ECMWF_ATTRIBUTION

ARRIVAL_UNIT = "gas-day offsets"
TURNAROUND_UNIT = "days"
_WINDOW_LABELS = {
    "tidal": "subject to the terminal's tidal window",
    "daylight": "subject to the terminal's daylight-only window",
}


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else _aware(moment).astimezone(UTC).isoformat()


def _rules_source(rules: Any) -> str:
    return f"terminal rules, {rules.document_title} ({KEPT_BY_HAND})"


def _day(
    offset: int,
    label: str,
    forecast: dict[str, Any] | None,
    umm: list[dict[str, Any]],
    window: str | None,
) -> dict[str, Any]:
    reasons: list[str] = []
    closed_by: list[str] = []
    for item in umm:
        closed_by.append("remit_umm")
        reasons.append(
            f"REMIT {item['message_id']} v{item['version']} ({item['publisher']}, published "
            f"{item['published_at_utc']}): {item['basis']}"
        )
    if forecast is not None and forecast["closed"]:
        closed_by.append("forecast_over_terminal_limit")
        reasons.append(str(forecast["reason"]))
    return {
        "day": offset,
        "gas_day": label,
        "closed": bool(closed_by),
        "closed_by": closed_by,
        "reason": "; ".join(reasons) if reasons else None,
        "umm": umm,
        "forecast": forecast,
        "window": None if closed_by else window,
    }


def arrival_days_field(
    session: Any, terminal_id: str, *, as_of: datetime, horizon_days: int
) -> dict[str, Any]:
    """The sixth MILP input: the gas-day offsets open for berthing, with what closed the rest."""

    rules = rules_in_force(session, terminal_id, as_of=as_of)
    limits = (
        {"wind_kn": rules.wind_limit_kn, "wave_hs_m": rules.wave_limit_hs_m} if rules else {}
    )
    stated = {name: value for name, value in limits.items() if value is not None}
    forecast = forecast_days(
        session, terminal_id, as_of=as_of, horizon_days=horizon_days, limits=limits
    )
    found = notices(session, terminal_id, as_of=as_of, horizon_days=horizon_days)
    window = _WINDOW_LABELS.get(rules.window_kind) if rules else None
    windows = _gas_day_windows(as_of, horizon_days)
    forecast_by_day = {d["day"]: d for d in forecast["days"]} if forecast else {}
    days = [
        _day(offset, label, forecast_by_day.get(offset), found["closures"].get(offset, []), window)
        for offset, (label, _, _) in enumerate(windows)
    ]
    position = terminal_position(session, terminal_id)
    detail: dict[str, Any] = {
        "horizon_days": horizon_days,
        "rules": rules_payload(rules, today=as_of.date()) if rules else None,
        "stated_limits": stated,
        "days": days,
        "closed_days": [d["day"] for d in days if d["closed"]],
        "notices_not_closing": found["not_closing"],
        "window_note": window,
        "forecast_information_only": bool(forecast) and not stated,
        "position": position,
    }
    if forecast is not None:
        detail["attribution"] = ECMWF_ATTRIBUTION
        detail["modification_notice"] = MODIFICATION_NOTICE
        detail["not_forecast_days"] = [
            d["day"] for d in forecast["days"] if d["status"] == "not_forecast"
        ]
    judges = bool(stated) and forecast is not None
    if not (judges or found["identified"]):
        field = missing_field(
            ARRIVAL_UNIT,
            "Nothing the terminal itself publishes can close a day for it: it states no wind or "
            "wave limit in recorded rules (or no forecast is stored), and no REMIT notices can "
            "be matched to it. Every day is taken as open"
            + (
                "; the ECMWF forecast, shown for information, closes nothing."
                if forecast
                else "."
            ),
        )
        field["detail"] = detail
        return field
    sources: list[str] = []
    stamps: list[datetime] = []
    if rules is not None:
        sources.append(_rules_source(rules))
        stamps.append(_aware(rules.recorded_at_utc))
    if found["identified"]:
        sources.append("REMIT UMMs")
    if forecast is not None:
        sources.append(f"{ECMWF_ATTRIBUTION}, forecast at the approach")
        stamps.extend(datetime.fromisoformat(run) for run in forecast["runs"])
    reviewed = rules is None or rules.review_status == REVIEWED
    field = held_field(
        0.0,
        ARRIVAL_UNIT,
        "; ".join(sources),
        _iso(max(stamps)) if stamps else _iso(as_of),
        indicative=not reviewed,
        detail=detail,
    )
    field["value"] = [d["day"] for d in days if not d["closed"]]
    return field


def berth_turnaround_field(session: Any, terminal_id: str, *, as_of: datetime) -> dict[str, Any]:
    """The reviewed slot length, rounded up to whole days: the days a call holds the berth."""

    rules = rules_in_force(session, terminal_id, as_of=as_of)
    if rules is None or rules.slot_days is None:
        return missing_field(
            TURNAROUND_UNIT,
            "No slot length is recorded for this terminal's berth: enter it from the terminal's "
            "access code (kept by hand), or type the turnaround days. The MILP's own default is "
            "used where nothing is sent.",
        )
    days = max(1, math.ceil(rules.slot_days))
    return held_field(
        float(days),
        TURNAROUND_UNIT,
        _rules_source(rules),
        _iso(rules.recorded_at_utc),
        indicative=rules.review_status != REVIEWED,
        detail={
            "slot_days": rules.slot_days,
            "tides_per_slot": rules.tides_per_slot,
            "rounded_up_to_days": days,
            "rules": rules_payload(rules, today=as_of.date()),
        },
    )
