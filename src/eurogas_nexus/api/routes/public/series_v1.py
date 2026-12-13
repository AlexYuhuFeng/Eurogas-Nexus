"""Unified strongly-typed time-series query API (``POST /api/v1/series/query``).

Provides a single strongly-typed OpenAPI contract for querying normalized market prices,
pipeline flows, storage inventories, LNG send-out, and power fundamentals with explicit
bi-temporal ``as_of_utc`` cutoffs and source-family entitlement filtering.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from eurogas_nexus.api.dependencies.row_entitlement import current_principal
from eurogas_nexus.application.projections.market_reads import filter_entitled_rows

router = APIRouter(tags=["series"])


class SeriesQueryRequest(BaseModel):
    """Typed request payload for ``POST /api/v1/series/query``."""

    model_config = ConfigDict(extra="forbid")

    dataset: Literal["market", "flows", "storage", "lng", "power"] = "market"
    entity: str | None = Field(
        default=None, max_length=128, description="Hub, point, zone, or facility filter"
    )
    from_utc: datetime | None = None
    to_utc: datetime | None = None
    as_of_utc: datetime | None = Field(
        default=None, description="Point-in-time cutoff (only observations available <= as_of_utc)"
    )
    limit: int = Field(default=500, ge=1, le=10_000)


class SeriesPointResponse(BaseModel):
    """One strongly-typed normalized time-series observation."""

    observation_id: str
    dataset: str
    entity: str
    period_start_utc: str
    observed_at_utc: str
    value: float
    unit: str
    source_system: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class SeriesQueryMeta(BaseModel):
    """Governance and provenance metadata for a typed time-series query response."""

    research_only: bool = True
    human_review_required: bool = True
    source_references: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class SeriesQueryData(BaseModel):
    """Typed time-series payload returned by ``POST /api/v1/series/query``."""

    dataset: str
    count: int
    as_of_utc: str | None = None
    points: list[SeriesPointResponse] = Field(default_factory=list)


class SeriesQueryResponse(BaseModel):
    """Envelope response model for ``POST /api/v1/series/query``."""

    data: SeriesQueryData
    meta: SeriesQueryMeta


def _iso(dt: datetime | None) -> str:
    if dt is None:
        return ""
    return (dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)).isoformat()


@router.post("/api/series/query", response_model=SeriesQueryResponse)
def post_series_query(body: SeriesQueryRequest, request: Request) -> SeriesQueryResponse:
    """Query canonical time-series observations with strict typing and entitlement filtering."""

    from eurogas_nexus.application.identity_resolution import identity_clause
    from eurogas_nexus.db.models import (
        FlowObservationRecord,
        LngObservationRecord,
        MarketObservationRecord,
        PowerObservationRecord,
        StorageObservationRecord,
    )
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url

    principal = current_principal(request)
    if resolve_database_url() is None:
        return SeriesQueryResponse(
            data=SeriesQueryData(
                dataset=body.dataset,
                count=0,
                as_of_utc=_iso(body.as_of_utc) or None,
                points=[],
            ),
            meta=SeriesQueryMeta(
                source_references=["series-v1"],
                warnings=["runtime_db_not_configured"],
            ),
        )

    model_map = {
        "market": (MarketObservationRecord, "product", "price"),
        "flows": (FlowObservationRecord, "point_code", "value"),
        "storage": (StorageObservationRecord, "country_or_facility", "gas_in_storage_twh"),
        "lng": (LngObservationRecord, "terminal_or_country", "send_out_gwh_d"),
        "power": (PowerObservationRecord, "bidding_zone", "value"),
    }
    model_cls, entity_col, value_col = model_map[body.dataset]

    try:
        with get_session_factory()() as session:
            q = session.query(model_cls).filter(identity_clause(session, model_cls))
            naive = session.get_bind().dialect.name == "sqlite"

            def _dt(val: datetime) -> datetime:
                utc = val.replace(tzinfo=UTC) if val.tzinfo is None else val.astimezone(UTC)
                return utc.replace(tzinfo=None) if naive else utc

            if body.from_utc is not None and hasattr(model_cls, "period_start_utc"):
                q = q.filter(model_cls.period_start_utc >= _dt(body.from_utc))
            if body.to_utc is not None and hasattr(model_cls, "period_start_utc"):
                q = q.filter(model_cls.period_start_utc <= _dt(body.to_utc))
            if body.as_of_utc is not None and hasattr(model_cls, "observed_at_utc"):
                q = q.filter(model_cls.observed_at_utc <= _dt(body.as_of_utc))
            if body.entity and hasattr(model_cls, entity_col):
                q = q.filter(getattr(model_cls, entity_col).ilike(f"%{body.entity.strip()}%"))
            order_col = getattr(model_cls, "period_start_utc", None) or model_cls.observed_at_utc
            raw_rows = q.order_by(order_col.desc()).limit(body.limit).all()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=503,
            detail={"error_code": "series_query_unavailable", "message": str(exc)[:200]},
        ) from exc

    dicts = []
    for r in raw_rows:
        val = getattr(r, value_col, None)
        if val is None:
            continue
        dicts.append(
            {
                "observation_id": str(getattr(r, "observation_id", "")),
                "dataset": body.dataset,
                "entity": str(getattr(r, entity_col, "") or ""),
                "period_start_utc": _iso(getattr(r, "period_start_utc", None)),
                "observed_at_utc": _iso(getattr(r, "observed_at_utc", None)),
                "value": float(val),
                "unit": str(getattr(r, "unit", "") or ""),
                "source_system": str(getattr(r, "source_system", "") or ""),
                "metadata": (
                    dict(getattr(r, "metadata_json", None) or {})
                    if isinstance(getattr(r, "metadata_json", None), dict)
                    else {}
                ),
            }
        )

    entitled = filter_entitled_rows(principal, dicts, source_key="source_system")
    points = [SeriesPointResponse(**row) for row in entitled]
    return SeriesQueryResponse(
        data=SeriesQueryData(
            dataset=body.dataset,
            count=len(points),
            as_of_utc=_iso(body.as_of_utc) or None,
            points=points,
        ),
        meta=SeriesQueryMeta(source_references=["series-v1"]),
    )
