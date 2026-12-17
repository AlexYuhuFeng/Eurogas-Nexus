"""Read-only /api/physical routes."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request

from eurogas_nexus.api.dependencies.row_entitlement import (
    filter_rows,
    require_derived_access,
)
from eurogas_nexus.application.physical_native_rates import (
    NativeRateProjectionError,
    project_native_rate_row,
    row_volume_admissible,
)

router = APIRouter(tags=["physical"])

QuantityBasis = Literal["volume", "native"]

LEGACY_ENTSOG_EXCLUDED_WARNING = (
    "Legacy ENTSOG rows with an unverified assumed volume are excluded; their "
    "absence does not mean the source reported no flow or zero volume."
)
LEGACY_ENTSOG_NOT_NATIVE_WARNING = (
    "Legacy ENTSOG rows stored before native units carry no native rate and are not listed "
    "in native mode; their absence is not a zero value. Re-ingest the window from ENTSOG to "
    "store native rows beside them."
)
NATIVE_ENERGY_WITHHELD_WARNING = (
    "ENTSOG rows that publish energy (kWh/d) and no volume are not listed in volume "
    "mode; their absence is not a zero value. Read them with quantity_basis=native, where "
    "each row names its reporting operator (operator_key): both operators at an "
    "interconnection publish the point, each from its own side, so do not add them."
)
_NATIVE_RATE_INVALID_CODE = "native_rate_invalid"
_NATIVE_QUERY_OVERFLOW_CODE = "native_query_overflow"
_NATIVE_WINDOW_INVALID_CODE = "native_window_invalid"
_MAX_POINT_ID_LENGTH = 128


@router.get("/api/physical/flows")
def list_flows(
    request: Request,
    quantity_basis: QuantityBasis = Query("volume"),
    limit: int = Query(200, ge=1, le=2000),
    point_id: str | None = Query(None, min_length=1, max_length=_MAX_POINT_ID_LENGTH),
    from_utc: str | None = Query(
        None,
        description=(
            "Optional aware ISO-8601 instant; native period overlap lower bound. "
            "Must be supplied with to_utc and requires quantity_basis=native."
        ),
    ),
    to_utc: str | None = Query(
        None,
        description=(
            "Optional aware ISO-8601 instant; native period overlap upper bound. "
            "Must be supplied with from_utc and requires quantity_basis=native."
        ),
    ),
) -> dict:
    """List physical flow observations from the runtime DB.

    返回物理流量观测列表；默认只返回可证明的体积值，原生模式只返回严格校验的
    ENTSOG 原生速率。DB 未配置时降级为空数据并告警（fail-closed）。

    Args:
        request: Incoming FastAPI request (identity/entitlement wiring).
        quantity_basis: ``volume`` for admitted legacy/non-ENTSOG volumes, or
            ``native`` for strict ENTSOG native-rate projections.
        limit: Maximum authorized native rows to return (1..2000); volume mode
            returns all admitted rows.
        point_id: Optional exact point filter.
        from_utc: Optional aware ISO-8601 instant, normalized to UTC. Native
            rows overlap the request window when their period ends after it.
        to_utc: Optional aware ISO-8601 instant, normalized to UTC. Native
            rows overlap the request window when their period starts before it.

    Returns:
        Enveloped flow rows, or an empty enveloped response with a warning.

    Raises:
        HTTPException: 400 ``native_query_overflow`` when a native query exceeds
            the requested limit, 403 on denied derived access, 422
            ``native_window_invalid`` for a malformed or non-native period
            window, 503 ``runtime_db_unavailable`` on DB read failure, or 503
            ``native_rate_invalid`` on an invalid stored native payload.
    """

    require_derived_access(
        request,
        ("ENTSOG",),
        resource="physical_flow_observations",
    )

    window_from, window_to = _native_window(
        quantity_basis=quantity_basis,
        from_utc=from_utc,
        to_utc=to_utc,
    )
    loaded = _load_flow_observations(
        request=request,
        quantity_basis=quantity_basis,
        limit=limit,
        point_id=point_id,
        from_utc=window_from,
        to_utc=window_to,
    )
    if loaded is not None:
        flows, warnings = loaded
        if quantity_basis == "native" and len(flows) > limit:
            raise _native_query_overflow()
        return _env(flows, source="runtime-postgresql", warnings=warnings)

    return _env(
        [],
        source="runtime-db-not-configured",
        warnings=["Runtime DB is not configured; ENTSOG flow observations are unavailable."],
    )


@router.get("/api/physical/capacity")
def list_capacity(
    request: Request,
    quantity_basis: QuantityBasis = Query("volume"),
    limit: int = Query(200, ge=1, le=2000),
    point_id: str | None = Query(None, min_length=1, max_length=_MAX_POINT_ID_LENGTH),
    from_utc: str | None = Query(
        None,
        description=(
            "Optional aware ISO-8601 instant; native period overlap lower bound. "
            "Must be supplied with to_utc and requires quantity_basis=native."
        ),
    ),
    to_utc: str | None = Query(
        None,
        description=(
            "Optional aware ISO-8601 instant; native period overlap upper bound. "
            "Must be supplied with from_utc and requires quantity_basis=native."
        ),
    ),
) -> dict:
    """List capacity observations from the runtime DB.

    返回容量观测列表；默认只返回可证明的体积值，原生模式只返回严格校验的
    ENTSOG 原生速率。DB 未配置时降级为空数据并告警（fail-closed）。

    Args:
        request: Incoming FastAPI request (identity/entitlement wiring).
        quantity_basis: ``volume`` for admitted legacy/non-ENTSOG volumes, or
            ``native`` for strict ENTSOG native-rate projections.
        limit: Maximum authorized native rows to return (1..2000); volume mode
            returns all admitted rows.
        point_id: Optional exact point filter.
        from_utc: Optional aware ISO-8601 instant, normalized to UTC. Native
            rows overlap the request window when their period ends after it.
        to_utc: Optional aware ISO-8601 instant, normalized to UTC. Native
            rows overlap the request window when their period starts before it.

    Returns:
        Enveloped capacity rows, or an empty enveloped response with a warning.

    Raises:
        HTTPException: 400 ``native_query_overflow`` when a native query exceeds
            the requested limit, 403 on denied derived access, 422
            ``native_window_invalid`` for a malformed or non-native period
            window, 503 ``runtime_db_unavailable`` on DB read failure, or 503
            ``native_rate_invalid`` on an invalid stored native payload.
    """

    require_derived_access(
        request,
        ("ENTSOG",),
        resource="physical_capacity_observations",
    )

    window_from, window_to = _native_window(
        quantity_basis=quantity_basis,
        from_utc=from_utc,
        to_utc=to_utc,
    )
    loaded = _load_capacity_observations(
        request=request,
        quantity_basis=quantity_basis,
        limit=limit,
        point_id=point_id,
        from_utc=window_from,
        to_utc=window_to,
    )
    if loaded is not None:
        capacity, warnings = loaded
        if quantity_basis == "native" and len(capacity) > limit:
            raise _native_query_overflow()
        return _env(capacity, source="runtime-postgresql", warnings=warnings)

    return _env(
        [],
        source="runtime-db-not-configured",
        warnings=["Runtime DB is not configured; ENTSOG capacity observations are unavailable."],
    )


@router.get("/api/physical/outages")
def list_outages(
    request: Request,
    horizon_days: int = Query(90, ge=1, le=366),
    asset_type: str | None = Query(None, max_length=16),
    grouped: bool = Query(False),
    ended_days: int = Query(0, ge=0, le=30),
) -> dict:
    """Live and upcoming gas facility outages from imported REMIT UMMs, soonest first.

    来自 REMIT 紧急市场消息（UMM）的当前及未来气田、储气、LNG 与管输停运事件。

    The latest version of each message is used and dismissed events are dropped. Capacity
    stays in the message's unit; ``capacity_impact_mcm_d`` is filled only for volume units.
    ``grouped=true`` returns one row per event (``remit_umm.outage_events``: messages naming
    the same asset, period and size collapse, with ``messages``, ``operators`` and
    ``message_count``); ``ended_days`` also returns events ended within that many days
    (status ``ended``).
    """

    from eurogas_nexus.application.remit_outages import load_outage_rows

    if not _db_is_configured():
        return _env(
            [],
            source="runtime-db-not-configured",
            warnings=["Runtime DB is not configured; REMIT outage messages are unavailable."],
        )
    sqlalchemy_error = _sqlalchemy_error_type()
    now = datetime.now(UTC)
    try:
        from eurogas_nexus.db.session import get_session_factory

        with get_session_factory()() as session:
            rows = load_outage_rows(
                session,
                now=now,
                horizon_days=horizon_days,
                asset_type=asset_type,
                # A thin convenience over the one "ended" rule (``ended_since``), which the
                # reports also use for outages that ended within a report period.
                ended_since=now - timedelta(days=ended_days) if ended_days else None,
            )
    except sqlalchemy_error as exc:
        raise _db_unavailable(exc) from exc

    from eurogas_nexus.domain.observations.remit_umm import outage_unit_summary

    rows = filter_rows(request, rows)
    if grouped:
        from eurogas_nexus.domain.observations.remit_umm import outage_events

        rows = outage_events(rows)
    summary = outage_unit_summary(rows)
    warnings = (
        []
        if rows
        else [
            "No live or upcoming REMIT outages stored; import UMMs with "
            "scripts/ops/import_remit_umm.py."
        ]
    )
    if summary["unconverted_count"]:
        units = ", ".join(f"{u} {n}" for u, n in summary["unconverted_units"].items())
        warnings.append(
            f"{summary['unconverted_count']} of {summary['outage_count']} outages have no "
            f"daily figure and are not in daily totals (units: {units}); see daily_basis."
        )
    envelope = _env(rows, source="runtime-postgresql:remit_umm_messages", warnings=warnings)
    envelope["meta"]["unit_summary"] = summary
    return envelope


@router.get("/api/physical/exit-nominations")
def list_exit_nominations(
    request: Request,
    gas_day: date | None = Query(None),
) -> dict:
    """Gassco's aggregated exit nominations per exit point for a gas day, largest first.

    Gassco 发布的挪威大陆架各出口点当日汇总提名量（默认最新气日）。

    The latest published figure per exit point (default: the newest gas day held), in the
    published unit (MSm3), with the figure it replaced the same day (``previous_nomination``,
    ``change``) and the previous gas day's last figure (``previous_day_nomination``,
    ``day_on_day``). Gassco's own total is the last row (``is_total``); it is not re-added
    here. These are shippers' nominations at the Norwegian side, not the measured flow at
    the landing point (``/api/physical/flows``): do not add the two.
    """

    from eurogas_nexus.application.gassco_nominations import load_exit_nominations

    if not _db_is_configured():
        return _env(
            [],
            source="runtime-db-not-configured",
            warnings=["Runtime DB is not configured; Gassco exit nominations are unavailable."],
        )
    sqlalchemy_error = _sqlalchemy_error_type()
    try:
        from eurogas_nexus.db.session import get_session_factory

        with get_session_factory()() as session:
            rows = load_exit_nominations(session, gas_day=gas_day)
    except sqlalchemy_error as exc:
        raise _db_unavailable(exc) from exc
    rows = filter_rows(request, rows)
    warnings = (
        []
        if rows
        else [
            "No Gassco exit nominations stored for that gas day; the scheduler collects them "
            "with scripts/ops/ingest_gassco_nominations.py."
        ]
    )
    return _env(rows, source="runtime-postgresql:gassco_exit_nominations", warnings=warnings)


def _db_flow_observations(
    *,
    quantity_basis: QuantityBasis = "volume",
    limit: int = 200,
    point_id: str | None = None,
    from_utc: datetime | None = None,
    to_utc: datetime | None = None,
) -> list[dict] | None:
    """Legacy-compatible helper returning admitted rows without response metadata."""

    loaded = _load_flow_observations(
        quantity_basis=quantity_basis,
        limit=limit,
        point_id=point_id,
        from_utc=from_utc,
        to_utc=to_utc,
    )
    if loaded is None:
        return None
    rows, _warnings = loaded
    return rows


def _db_capacity_observations(
    *,
    quantity_basis: QuantityBasis = "volume",
    limit: int = 200,
    point_id: str | None = None,
    from_utc: datetime | None = None,
    to_utc: datetime | None = None,
) -> list[dict] | None:
    """Legacy-compatible helper returning admitted rows without response metadata."""

    loaded = _load_capacity_observations(
        quantity_basis=quantity_basis,
        limit=limit,
        point_id=point_id,
        from_utc=from_utc,
        to_utc=to_utc,
    )
    if loaded is None:
        return None
    rows, _warnings = loaded
    return rows


def _filter_raw_rows(raw_rows, *, request: Request | None):
    if request is None:
        return raw_rows
    wrapped = [
        {"source_system": getattr(row, "source_system", None), "record": row} for row in raw_rows
    ]
    return [entry["record"] for entry in filter_rows(request, wrapped)]


def _native_window(
    *,
    quantity_basis: QuantityBasis,
    from_utc: str | datetime | None,
    to_utc: str | datetime | None,
) -> tuple[datetime | None, datetime | None]:
    """Validate an optional native window before any database read."""

    if from_utc is None and to_utc is None:
        return None, None
    if quantity_basis != "native":
        raise _native_window_invalid()
    if from_utc is None or to_utc is None:
        raise _native_window_invalid()

    window_from = _parse_native_window_instant(from_utc)
    window_to = _parse_native_window_instant(to_utc)
    if window_from is None or window_to is None or window_to <= window_from:
        raise _native_window_invalid()
    return window_from, window_to


def _parse_native_window_instant(value: str | datetime) -> datetime | None:
    """Parse one explicit aware instant and normalize it to UTC."""

    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            return None
        try:
            return value.astimezone(UTC)
        except (OverflowError, ValueError):
            return None

    text = value.strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = f"{text[:-1]}+00:00"

    try:
        parsed = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    try:
        return parsed.astimezone(UTC)
    except (OverflowError, ValueError):
        return None


def _apply_native_window(query, model, *, from_utc, to_utc):
    """Apply the half-open period-overlap predicates before ordering/limiting."""

    if from_utc is None or to_utc is None:
        return query
    return query.filter(
        model.period_start_utc < to_utc,
        model.period_end_utc > from_utc,
    )


def _load_flow_observations(
    *,
    quantity_basis: QuantityBasis = "volume",
    limit: int = 200,
    point_id: str | None = None,
    from_utc: datetime | None = None,
    to_utc: datetime | None = None,
    request: Request | None = None,
) -> tuple[list[dict], list[str]] | None:
    if not _db_is_configured():
        return None

    sqlalchemy_error = _sqlalchemy_error_type()
    try:
        from sqlalchemy import func, or_

        from eurogas_nexus.application.identity_resolution import identity_clause
        from eurogas_nexus.db.models import FlowObservationRecord
        from eurogas_nexus.db.session import get_session_factory

        with get_session_factory()() as session:
            query = session.query(FlowObservationRecord).filter(
                identity_clause(session, FlowObservationRecord)
            )
            if point_id:
                query = query.filter(FlowObservationRecord.point_id == point_id)
            query = _apply_native_window(
                query,
                FlowObservationRecord,
                from_utc=from_utc,
                to_utc=to_utc,
            )
            if quantity_basis == "native":
                query = query.filter(
                    func.upper(func.trim(FlowObservationRecord.source_system)) == "ENTSOG",
                    or_(
                        FlowObservationRecord.normalizer_version.is_not(None),
                        FlowObservationRecord.native_rate_json.is_not(None),
                    ),
                )
                query = query.order_by(
                    FlowObservationRecord.observed_at_utc.desc(),
                    FlowObservationRecord.observation_id.asc(),
                )
                raw_rows = query.limit(limit + 1).all()
                legacy = _legacy_entsog_in_scope(
                    session, FlowObservationRecord, point_id, from_utc, to_utc
                )
            else:
                legacy = False
                # Only a row with a stored volume can be listed in volume mode
                # (``row_volume_admissible``). Reading every row to drop the energy-only
                # ENTSOG rows in Python loaded and validated the whole table (36k rows, 7 s
                # on the demo, 2026-11-16) to answer an empty list; the rows without a
                # volume are now only asked whether they exist, for the warnings below.
                withheld = query.filter(FlowObservationRecord.flow_mcm_d.is_(None))
                entsog = func.lower(func.trim(FlowObservationRecord.source_system)) == "entsog"
                withheld_legacy = session.query(
                    withheld.filter(
                        entsog,
                        FlowObservationRecord.normalizer_version.is_(None),
                        FlowObservationRecord.native_rate_json.is_(None),
                    ).exists()
                ).scalar()
                withheld_energy = session.query(
                    withheld.filter(FlowObservationRecord.normalizer_version.is_not(None)).exists()
                ).scalar()
                query = query.filter(FlowObservationRecord.flow_mcm_d.is_not(None)).order_by(
                    FlowObservationRecord.point_name.asc(),
                    FlowObservationRecord.direction.asc(),
                    FlowObservationRecord.observed_at_utc.desc(),
                    FlowObservationRecord.observation_id.asc(),
                )
                raw_rows = query.all()
    except sqlalchemy_error as exc:
        raise _db_unavailable(exc) from exc

    rows, warnings = _project_rows(
        _filter_raw_rows(raw_rows, request=request),
        quantity_basis=quantity_basis,
        volume_field="flow_mcm_d",
    )
    if quantity_basis != "native":
        if withheld_legacy and LEGACY_ENTSOG_EXCLUDED_WARNING not in warnings:
            warnings.insert(0, LEGACY_ENTSOG_EXCLUDED_WARNING)
        if withheld_energy and NATIVE_ENERGY_WITHHELD_WARNING not in warnings:
            warnings.append(NATIVE_ENERGY_WITHHELD_WARNING)
    if legacy:
        warnings.append(LEGACY_ENTSOG_NOT_NATIVE_WARNING)
    return rows, warnings


def _legacy_entsog_in_scope(session, model, point_id, from_utc, to_utc) -> bool:
    """Whether legacy ENTSOG rows (no native rate) exist where a native read looked.

    A native read filters them out in SQL, so without this an upgraded store whose history
    predates native units answers an empty list with no word of why.
    """

    from sqlalchemy import func

    from eurogas_nexus.application.identity_resolution import identity_clause

    query = session.query(model.observation_id).filter(
        identity_clause(session, model),
        func.upper(func.trim(model.source_system)) == "ENTSOG",
        model.normalizer_version.is_(None),
        model.native_rate_json.is_(None),
    )
    if point_id:
        query = query.filter(model.point_id == point_id)
    query = _apply_native_window(query, model, from_utc=from_utc, to_utc=to_utc)
    return query.limit(1).first() is not None


def _load_capacity_observations(
    *,
    quantity_basis: QuantityBasis = "volume",
    limit: int = 200,
    point_id: str | None = None,
    from_utc: datetime | None = None,
    to_utc: datetime | None = None,
    request: Request | None = None,
) -> tuple[list[dict], list[str]] | None:
    """Capacity resolved to one value per point, direction, type and instant.

    ENTSOG re-splits its validity ranges between reads, so stored ranges overlap; every row
    returned is the latest-received range over the part of its published period where it
    holds, from one operator per point (``capacity_resolution.CAPACITY_RESOLUTION_RULE``).
    ``period_start_utc``/``period_end_utc`` are that part. A window selects the results
    that overlap it; they are not cut to it.
    """

    if not _db_is_configured():
        return None

    sqlalchemy_error = _sqlalchemy_error_type()
    from eurogas_nexus.application.capacity_resolution import (
        overlap_extent,
        resolve_capacity,
    )

    try:
        from sqlalchemy import func, or_

        from eurogas_nexus.application.identity_resolution import identity_clause
        from eurogas_nexus.db.models import CapacityObservationRecord
        from eurogas_nexus.db.session import get_session_factory

        def scope(session, low, high):
            query = session.query(CapacityObservationRecord).filter(
                identity_clause(session, CapacityObservationRecord)
            )
            if point_id:
                query = query.filter(CapacityObservationRecord.point_id == point_id)
            query = _apply_native_window(
                query, CapacityObservationRecord, from_utc=low, to_utc=high
            )
            if quantity_basis == "native":
                query = query.filter(
                    func.upper(func.trim(CapacityObservationRecord.source_system)) == "ENTSOG",
                    or_(
                        CapacityObservationRecord.normalizer_version.is_not(None),
                        CapacityObservationRecord.native_rate_json.is_not(None),
                    ),
                )
            return query

        def load(session, low, high):
            return scope(session, low, high).all()

        with get_session_factory()() as session:
            if quantity_basis != "native":
                # Volume mode lists only rows with a stored volume. When none exists in scope
                # the answer is provably empty, whatever the range resolution would decide,
                # so the whole table is not loaded to learn that (ENTSOG publishes energy:
                # 2.3 s on 11k energy-only rows, 2026-11-17). The warnings say why.
                in_scope = scope(session, from_utc, to_utc)
                volume = CapacityObservationRecord.capacity_mcm_d
                if not session.query(in_scope.filter(volume.is_not(None)).exists()).scalar():
                    withheld = in_scope.filter(volume.is_(None))
                    entsog = (
                        func.lower(func.trim(CapacityObservationRecord.source_system))
                        == "entsog"
                    )
                    warnings: list[str] = []
                    if session.query(
                        withheld.filter(
                            entsog,
                            CapacityObservationRecord.normalizer_version.is_(None),
                            CapacityObservationRecord.native_rate_json.is_(None),
                        ).exists()
                    ).scalar():
                        warnings.append(LEGACY_ENTSOG_EXCLUDED_WARNING)
                    if session.query(
                        withheld.filter(
                            CapacityObservationRecord.normalizer_version.is_not(None)
                        ).exists()
                    ).scalar():
                        warnings.append(NATIVE_ENERGY_WITHHELD_WARNING)
                    return [], warnings
            raw_rows = load(session, from_utc, to_utc)
            extent = overlap_extent(raw_rows) if from_utc is not None else None
            if extent is not None and (extent[0] < from_utc or extent[1] > to_utc):
                # Ranges that reach outside the window are resolved against every range
                # they overlap, so a later range outside the window still bounds them.
                raw_rows = load(session, *extent)
            legacy = quantity_basis == "native" and _legacy_entsog_in_scope(
                session, CapacityObservationRecord, point_id, from_utc, to_utc
            )
    except sqlalchemy_error as exc:
        raise _db_unavailable(exc) from exc

    visible = _filter_raw_rows(raw_rows, request=request)
    # A legacy ENTSOG range is never served (its volume is an assumed conversion), so it
    # must not take part in resolution either: received later, it would cut or hide the
    # period of a native row for the same series and leave a gap where a value exists.
    resolvable = [row for row in visible if not _is_legacy_entsog(row)]
    resolved = resolve_capacity(resolvable, from_utc=from_utc, to_utc=to_utc)
    if quantity_basis == "native":
        resolved.sort(
            key=lambda item: (
                -(_received_ts(item)),
                str(item.observation_id),
                item.start,
            )
        )
        resolved = resolved[: limit + 1]
    else:
        resolved.sort(
            key=lambda item: (
                str(item.point_name or ""),
                str(item.direction or ""),
                str(item.capacity_type or ""),
                -(_received_ts(item)),
                str(item.observation_id),
                item.start,
            )
        )
    rows, warnings = _project_rows(
        resolved, quantity_basis=quantity_basis, volume_field="capacity_mcm_d"
    )
    if quantity_basis != "native":
        # Withheld-row warnings describe everything stored, not only the resolved values.
        _all_rows, warnings = _project_rows(
            visible, quantity_basis=quantity_basis, volume_field="capacity_mcm_d"
        )
    elif legacy:
        warnings.append(LEGACY_ENTSOG_NOT_NATIVE_WARNING)
    return rows, warnings


def _received_ts(item) -> float:
    from eurogas_nexus.db.repositories.observation_revisions import value_received_at

    moment = value_received_at(item)
    return moment.timestamp() if moment is not None else 0.0


def _project_rows(
    raw_rows,
    *,
    quantity_basis: QuantityBasis,
    volume_field: str,
) -> tuple[list[dict], list[str]]:
    rows: list[dict] = []
    legacy_entsog_withheld = False
    native_energy_withheld = False

    for row in raw_rows:
        if quantity_basis == "native":
            try:
                rows.append(project_native_rate_row(row, volume_field=volume_field))
            except NativeRateProjectionError as exc:
                raise _native_rate_unavailable() from exc
            continue

        try:
            admissible = row_volume_admissible(row, volume_field=volume_field)
        except NativeRateProjectionError as exc:
            raise _native_rate_unavailable() from exc
        if admissible:
            rows.append(_flow_row(row) if volume_field == "flow_mcm_d" else _capacity_row(row))
        elif _is_legacy_entsog(row):
            legacy_entsog_withheld = True
        elif getattr(row, "normalizer_version", None) is not None:
            # A validated native row that publishes energy: it has no volume to list here.
            native_energy_withheld = True

    warnings = [LEGACY_ENTSOG_EXCLUDED_WARNING] if legacy_entsog_withheld else []
    if native_energy_withheld:
        warnings.append(NATIVE_ENERGY_WITHHELD_WARNING)
    return rows, warnings


def _is_legacy_entsog(row) -> bool:
    source = getattr(row, "source_system", None)
    return (
        isinstance(source, str)
        and source.strip().casefold() == "entsog"
        and getattr(row, "normalizer_version", None) is None
        and getattr(row, "native_rate_json", None) is None
    )


def _flow_row(row) -> dict:
    return {
        "observation_id": row.observation_id,
        "point_id": row.point_id,
        "point_name": row.point_name,
        "direction": row.direction,
        "flow_mcm_d": row.flow_mcm_d,
        "period_start_utc": row.period_start_utc.isoformat(),
        "period_end_utc": row.period_end_utc.isoformat(),
        "observed_at_utc": row.observed_at_utc.isoformat(),
        "source_system": row.source_system,
        "source_reference": row.source_reference,
        "freshness": row.freshness,
        "research_only": row.research_only,
    }


def _capacity_row(row) -> dict:
    return {
        "observation_id": row.observation_id,
        "point_id": row.point_id,
        "point_name": row.point_name,
        "direction": row.direction,
        "capacity_type": row.capacity_type,
        "capacity_mcm_d": row.capacity_mcm_d,
        "original_value": row.original_value,
        "original_unit": row.original_unit,
        "period_start_utc": row.period_start_utc.isoformat(),
        "period_end_utc": row.period_end_utc.isoformat(),
        "observed_at_utc": row.observed_at_utc.isoformat(),
        "source_system": row.source_system,
        "source_reference": row.source_reference,
        "freshness": row.freshness,
        "research_only": row.research_only,
    }


def _db_is_configured() -> bool:
    from eurogas_nexus.db.session import resolve_database_url

    return resolve_database_url() is not None


def _sqlalchemy_error_type() -> type[Exception]:
    from sqlalchemy.exc import SQLAlchemyError

    return SQLAlchemyError


def _db_unavailable(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={
            "code": "runtime_db_unavailable",
            "message": "Runtime database is configured but unavailable for physical flow reads.",
            "error_class": exc.__class__.__name__,
        },
    )


def _native_rate_unavailable() -> HTTPException:
    """Typed refusal with a fixed code and no stored value or exception text."""

    return HTTPException(
        status_code=503,
        detail={
            "code": _NATIVE_RATE_INVALID_CODE,
            "message": "Stored native rate data failed strict validation and was not returned.",
        },
    )


def _native_query_overflow() -> HTTPException:
    return HTTPException(
        status_code=400,
        detail={
            "code": _NATIVE_QUERY_OVERFLOW_CODE,
            "message": "Native quantity query exceeds the requested limit; narrow the query.",
        },
    )


def _native_window_invalid() -> HTTPException:
    """Typed, sanitized refusal that never echoes a caller-supplied window."""

    return HTTPException(
        status_code=422,
        detail={
            "code": _NATIVE_WINDOW_INVALID_CODE,
            "message": (
                "from_utc and to_utc must be supplied together as explicit "
                "UTC-offset ISO-8601 instants, with to_utc later than from_utc, "
                "and only with quantity_basis=native."
            ),
        },
    )


def _env(data: object, *, source: str, warnings: list[str] | None = None) -> dict:
    return {
        "data": data,
        "meta": {
            "research_only": True,
            "human_review_required": True,
            "source_references": [source],
            "warnings": warnings or [],
        },
    }
