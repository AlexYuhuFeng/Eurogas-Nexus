"""What a terminal itself notifies as unavailable: REMIT UMMs that close its arrival days
(AGENTS.md rules 17, 19).

A REMIT unavailability message (UMM) names its asset and event window. Gas UMMs carry no field
that says "berthing" or "unloading": they give the asset type (``lng``), planned or unplanned,
the available and unavailable capacity, a reason and remarks. So a message closes a terminal's
arrival days only when it **says the terminal cannot take a ship**:

* the terminal's whole capacity is unavailable (available capacity zero, or unavailable
  capacity at least the technical capacity), or
* its reason or remarks name berths, jetties, unloading or vessels.

A partial capacity reduction (send-out, one tank) closes nothing; it is listed as a notice that
did not close, so the desk can read it. Only the latest version of a message published by
``as_of`` counts, never an inactive or dismissed one, never a demonstration (simulated) one. An
open-ended event (no stop stated) runs to the end of the horizon and says so.

The terminal's messages are found as the map finds them: the asset's EIC is the terminal's
entry point EIC or a GIE facility EIC of it, or a reviewed outage alias ties the message's asset
to such a facility (``reference_data/outage_asset_aliases.json``). No name is matched by
similarity.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from eurogas_nexus.application.lng_sea_conditions import _gas_day_windows, terminal_key

_BERTH_TEXT = re.compile(r"\b(berth\w*|jett(?:y|ies)|unload\w*|vessels?|ships?)\b", re.IGNORECASE)
_TOTAL_SHARE = 0.999


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def closing_basis(row: Any) -> str | None:
    """Why this message says the terminal cannot take a ship, or ``None`` when it does not."""

    if str(row.unavailability_type or "") not in ("planned", "unplanned"):
        return None
    available, unavailable, technical = (
        row.available_capacity,
        row.unavailable_capacity,
        row.technical_capacity,
    )
    if available is not None and available <= 0:
        return "the message states no capacity available at the terminal"
    if technical and unavailable is not None and unavailable >= technical * _TOTAL_SHARE:
        return "the message states the terminal's whole capacity unavailable"
    if _BERTH_TEXT.search(f"{row.reason or ''} {row.remarks or ''}"):
        return "the message's reason or remarks name berths, jetties, unloading or vessels"
    return None


def _terminal_codes(session: Any, terminal_id: str) -> set[str]:
    from eurogas_nexus.application.lng_milp_inputs import _site_codes, terminal_point_ids

    points = terminal_point_ids(terminal_key(terminal_id))
    return {code.upper() for code in _site_codes(session, points)}


def _is_the_terminals(row: Any, codes: set[str]) -> bool:
    from eurogas_nexus.reference_data.outage_aliases import shipped_aliases

    if str(row.asset_eic or "").strip().upper() in codes:
        return True
    entry = shipped_aliases().facility_for(eic=row.asset_eic, name=row.asset_name)
    return bool(entry and str(entry.get("gie_facility_eic") or "").upper() in codes)


def _latest_known(session: Any, as_of: datetime) -> list[Any]:
    from eurogas_nexus.db.models import RemitUmmRecord as Umm

    latest: dict[str, Any] = {}
    for row in session.query(Umm).filter(Umm.asset_type == "lng").all():
        if _aware(row.published_at_utc) > as_of or _aware(row.ingested_at_utc) > as_of:
            continue
        held = latest.get(row.message_id)
        if held is None or int(row.version) > int(held.version):
            latest[row.message_id] = row
    return [latest[key] for key in sorted(latest)]


def notices(
    session: Any, terminal_id: str, *, as_of: datetime, horizon_days: int
) -> dict[str, Any]:
    """The terminal's REMIT notices over the horizon: ``closures`` by day offset (each naming
    the message) and ``not_closing`` (notices read, with why they close nothing)."""

    from eurogas_nexus.domain.ontology.provenance import is_simulated

    as_of = _aware(as_of) or datetime.now(UTC)
    codes = _terminal_codes(session, terminal_id)
    known = _latest_known(session, as_of)
    windows = _gas_day_windows(as_of, horizon_days)
    horizon_end = windows[-1][2] if windows else as_of + timedelta(days=horizon_days)
    closures: dict[int, list[dict[str, Any]]] = {}
    not_closing: list[dict[str, Any]] = []
    # "Identified" means the terminal's messages can be told apart in a feed that holds LNG
    # messages at all: no feed read, or no way to match the terminal, says nothing about it.
    if not codes or not known:
        return {"closures": closures, "not_closing": not_closing, "identified": False}
    for row in known:
        if str(row.event_status or "active") != "active" or is_simulated(row.source_system):
            continue
        if not _is_the_terminals(row, codes):
            continue
        start, stop = _aware(row.event_start_utc), _aware(row.event_stop_utc)
        if start >= horizon_end or (stop is not None and stop <= windows[0][1]):
            continue
        item = {
            "message_id": row.message_id,
            "version": int(row.version),
            "publisher": row.market_participant,
            "published_at_utc": _aware(row.published_at_utc).isoformat(),
            "event_start_utc": start.isoformat(),
            "event_stop_utc": stop.isoformat() if stop else None,
            "open_ended": stop is None,
            "unavailability_type": row.unavailability_type,
            "source_reference": row.source_reference,
        }
        basis = closing_basis(row)
        if basis is None:
            not_closing.append(
                {**item, "reason": "a partial or unspecified reduction does not say the terminal "
                 "cannot take a ship"}
            )
            continue
        item["basis"] = basis
        for offset, (_, day_start, day_end) in enumerate(windows):
            if start < day_end and (stop is None or stop > day_start):
                closures.setdefault(offset, []).append(item)
    return {"closures": closures, "not_closing": not_closing, "identified": True}
