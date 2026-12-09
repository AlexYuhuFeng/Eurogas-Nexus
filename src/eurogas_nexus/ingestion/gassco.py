"""Gassco (Norwegian Continental Shelf) free public real-time flows & UMM outage connector.

Norway (via Gassco) is the single largest pipeline gas supplier to Northwest Europe
(landing at Dornum, Emden, Zeebrugge, Dunkerque, Easington and St Fergus).
Parses Gassco's public JSON real-time flow feeds and REMIT UMM outage announcements,
converting standard cubic meters (MSm3/d) to canonical MWh/d via configurable GCV
(default 11.15 kWh/Sm3 = 11,150 MWh per MSm3, Gassco standard rich-gas calorific value).

Pure domain/ingestion parsing: deterministic, unit-disciplined, zero secret leakage.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

#: Standard Norwegian North Sea gas gross calorific value (MWh per MSm3).
GASSCO_DEFAULT_MWH_PER_MSM3 = 11_150.0

GASSCO_PUBLIC_FLOWS_URL = "https://umm.gassco.no/api/v1/flows/realtime"
GASSCO_PUBLIC_UMM_URL = "https://umm.gassco.no/api/v1/messages"

#: Canonical European receiving terminals for Norwegian Continental Shelf pipeline gas.
GASSCO_TERMINAL_HUBS: dict[str, str] = {
    "DORNUM": "THE",
    "EMDEN": "THE",
    "ZEEBRUGGE": "ZTP",
    "DUNKERQUE": "PEG",
    "EASINGTON": "NBP",
    "ST FERGUS": "NBP",
    "ST_FERGUS": "NBP",
    "NYHAMNA": "NCS",
    "KOLSNES": "NCS",
    "KARSTO": "NCS",
}


class GasscoParseError(ValueError):
    """Raised when a Gassco public payload is malformed or unreadable."""


@dataclass(frozen=True, slots=True)
class GasscoFlowPoint:
    """One normalized Norwegian landing terminal flow observation."""

    terminal: str
    hub: str
    observed_at_utc: datetime
    flow_msm3_d: float
    flow_mwh_d: float
    source_reference: str

    def observation_id(self) -> str:
        raw = f"GASSCO:{self.terminal}:{self.observed_at_utc.isoformat()}"
        return "gassco-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


@dataclass(frozen=True, slots=True)
class GasscoUmmEvent:
    """One normalized Gassco REMIT UMM outage/unavailability notice."""

    message_id: str
    asset_name: str
    event_start_utc: datetime
    event_end_utc: datetime | None
    unavailable_msm3_d: float
    unavailable_mwh_d: float
    event_type: str  # "PLANNED" | "UNPLANNED"
    status: str  # "ACTIVE" | "DISMISSED" | "INACTIVE"
    source_reference: str


def _parse_ts(raw: Any) -> datetime:
    text = str(raw or "").strip()
    if not text:
        raise GasscoParseError("Missing timestamp in Gassco payload")
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def parse_gassco_flows(
    payload: bytes | str,
    *,
    source_reference: str = "gassco:realtime",
    mwh_per_msm3: float = GASSCO_DEFAULT_MWH_PER_MSM3,
) -> list[GasscoFlowPoint]:
    """Parse Gassco real-time terminal flow JSON payload into normalized MWh/d observations."""

    try:
        data = json.loads(payload.decode("utf-8") if isinstance(payload, bytes) else payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GasscoParseError(f"Invalid Gassco JSON: {exc}") from exc

    rows = data.get("data", data) if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise GasscoParseError("Expected list of flow points in Gassco payload")

    out: list[GasscoFlowPoint] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        term = str(
            item.get("terminal") or item.get("pointName") or item.get("name") or ""
        ).strip()
        if not term:
            continue
        raw_val = item.get("flowMsm3d", item.get("value", item.get("rate")))
        if raw_val is None:
            continue
        msm3 = float(raw_val)
        ts = _parse_ts(item.get("timestamp") or item.get("observedAt") or item.get("updatedAt"))
        hub = GASSCO_TERMINAL_HUBS.get(term.upper(), "NWE")
        out.append(
            GasscoFlowPoint(
                terminal=term,
                hub=hub,
                observed_at_utc=ts,
                flow_msm3_d=msm3,
                flow_mwh_d=round(msm3 * mwh_per_msm3, 3),
                source_reference=source_reference,
            )
        )
    return out


def parse_gassco_umms(
    payload: bytes | str,
    *,
    source_reference: str = "gassco:umm",
    mwh_per_msm3: float = GASSCO_DEFAULT_MWH_PER_MSM3,
) -> list[GasscoUmmEvent]:
    """Parse Gassco REMIT UMM JSON announcements into normalized outage events."""

    try:
        data = json.loads(payload.decode("utf-8") if isinstance(payload, bytes) else payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GasscoParseError(f"Invalid Gassco UMM JSON: {exc}") from exc

    rows = data.get("messages", data.get("data", data)) if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise GasscoParseError("Expected list of UMM messages in Gassco payload")

    out: list[GasscoUmmEvent] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        msg_id = str(item.get("messageId") or item.get("id") or "").strip()
        asset = str(item.get("assetName") or item.get("facility") or "").strip()
        if not msg_id or not asset:
            continue
        start = _parse_ts(item.get("eventStart") or item.get("start"))
        end_raw = item.get("eventStop") or item.get("end")
        end = _parse_ts(end_raw) if end_raw else None
        unavail_msm3 = float(item.get("unavailableCapacityMsm3d", item.get("unavailable", 0.0)))
        ev_type = str(item.get("eventType") or "UNPLANNED").strip().upper()
        status = str(item.get("status") or "ACTIVE").strip().upper()
        out.append(
            GasscoUmmEvent(
                message_id=msg_id,
                asset_name=asset,
                event_start_utc=start,
                event_end_utc=end,
                unavailable_msm3_d=unavail_msm3,
                unavailable_mwh_d=round(unavail_msm3 * mwh_per_msm3, 3),
                event_type=ev_type,
                status=status,
                source_reference=source_reference,
            )
        )
    return out
