"""Append-only persistence for the other registered ECMWF Open Data fields: 10u, 10v, swh, mwd, mwp.

The 2 m temperature path (``ecmwf_forecasts.append_ecmwf_forecast``) is untouched: its
request fingerprint, record schema and row identities are unchanged. This module is its
sibling for the scalar fields ``decode_scalar`` returns, in their native units (m/s, m,
degrees true, s). Rows go to the same ``forecast_observations`` table, under their own series,
so no table or migration is added (AGENTS.md rule 5).

Two rules the 2 m path does not need:

* A cell the provider marks missing (the wave fields over land) gets **no row at all**: nothing
  in ``forecast_observations`` can be read as a value for it. The fact is recorded in the
  provenance of the same terminal's 10u row for that run and step (``wave_cells``: parameter,
  state ``land``, the cell), so a reader can tell "the nearest cell is land" from "not captured
  yet". Capture stores 10u first for that reason.
* The grid cell the value came from (its latitude, longitude and distance from the requested
  point) is recorded on every row: the wave grid is the coarser one, and a point is only as good
  as its cell.

Licence: ECMWF Open Data is CC-BY-4.0 (``docs/legal/DATA_SOURCE_TERMS.md``); every row carries the
attribution (``ECMWF_ATTRIBUTION``) in its provenance, and a value derived from it states so.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from eurogas_nexus.db.models.research import (
    CanonicalEntityRecord,
    ForecastObservationRecord,
    SeriesDefinitionRecord,
    SourceEntityMappingRecord,
)
from eurogas_nexus.db.repositories.ecmwf_forecasts import (
    MODEL_PROVIDER,
    SOURCE_SYSTEM,
    EcmwfForecastConflict,
    EcmwfForecastPointBinding,
    EcmwfForecastSeriesError,
    EcmwfForecastValidationError,
    _ensure_sqlite_begin,
    _explicit_utc,
    _load_canonical_entities,
    _load_existing_by_id,
    _load_point_mappings,
    _load_series,
    _select_active_point_mapping,
    _sha256_json,
)
from eurogas_nexus.ingestion.ecmwf_grib import EcmwfDecodedScalarField
from eurogas_nexus.ingestion.ecmwf_open_data import (
    ECMWF_ATTRIBUTION,
    MIN_RUN_DATE,
    EcmwfField,
    EcmwfFieldSpec,
    resolve_field_spec,
)

RECORD_SCHEMA = "ecmwf-open-data-scalar-observation/v1"
METHOD_VERSION = "ecmwf-scalar-nearest-grid/v1"
QUALITY_FORECAST = "FORECAST"
WIND_ANCHOR = "10u"
WAVE_FIELDS = frozenset({"swh", "mwd", "mwp"})
ENTITY_TYPE = "LNG_APPROACH_POINT"

#: The scalar fields persisted here, with the unit each is stored in (GRIB units are not
#: portable: ``m s**-1`` is stored as ``m/s``). ``2t`` is deliberately absent: it has its own path.
STORED_UNITS: Mapping[str, str] = {
    "10u": "m/s",
    "10v": "m/s",
    "swh": "m",
    "mwd": "degree",
    "mwp": "s",
}
_GRIB_UNITS = {"10u": "m s**-1", "10v": "m s**-1", "swh": "m", "mwd": "Degree true", "mwp": "s"}
_SERIES_ID_PREFIX = "egn-sea"
_ENTITY_PREFIX = "lng-approach"
_MAPPING_PREFIX = "map-sea"


def point_id_for(terminal_key: str) -> str:
    """The request point id of a terminal's approach point (at most 64 characters)."""

    return f"sea-{terminal_key}"[:64]


def entity_id_for(terminal_key: str) -> str:
    return f"{_ENTITY_PREFIX}:{terminal_key}"


def series_id_for(terminal_key: str, short_name: str) -> str:
    return f"{_SERIES_ID_PREFIX}:{terminal_key}:{short_name}"


@dataclass(frozen=True)
class EcmwfScalarInsertSummary:
    """Deterministic accounting: ``missing_points`` are cells the provider marks missing."""

    parameter: str
    rows_seen: int
    inserted: int
    duplicates: int
    missing_points: tuple[str, ...]
    forecast_observation_ids: tuple[str, ...]


def ensure_sea_approach_identities(
    session: Session,
    *,
    terminal_key: str,
    display_name: str,
    latitude: float,
    longitude: float,
    position_source: str,
    now: datetime,
) -> EcmwfForecastPointBinding:
    """Create (once) the canonical entity, point mapping and one series per stored field for a
    terminal's approach point, and return the binding of its first series.

    Idempotent: an existing entity, mapping or series is left exactly as it is (the firm's
    own ``metadata_json`` on the entity, such as berthing limits, is never overwritten).
    ``position_source`` says where the coordinates came from; it is recorded, not judged.
    """

    entity_id = entity_id_for(terminal_key)
    if session.get(CanonicalEntityRecord, entity_id) is None:
        session.add(
            CanonicalEntityRecord(
                canonical_entity_id=entity_id,
                entity_type=ENTITY_TYPE,
                canonical_code=terminal_key,
                display_name=f"{display_name} (approach)"[:128],
                description="Forecast point near the LNG terminal's berth approach.",
                metadata_json={
                    "position": {
                        "latitude": latitude,
                        "longitude": longitude,
                        "source": position_source,
                    }
                },
            )
        )
        session.flush()
    point_id = point_id_for(terminal_key)
    mapping_id = f"{_MAPPING_PREFIX}:{terminal_key}"[:128]
    if session.get(SourceEntityMappingRecord, mapping_id) is None:
        session.add(
            SourceEntityMappingRecord(
                mapping_id=mapping_id,
                canonical_entity_id=entity_id,
                source_id=SOURCE_SYSTEM,
                source_entity_type="POINT",
                source_identifier=point_id,
                valid_from_utc=datetime(MIN_RUN_DATE.year, MIN_RUN_DATE.month, MIN_RUN_DATE.day,
                                        tzinfo=UTC),
                mapping_status="ACTIVE",
                confidence="CONFIRMED",
                evidence=f"Terminal approach point; position from {position_source}"[:512],
            )
        )
    for short_name, unit in STORED_UNITS.items():
        series_id = series_id_for(terminal_key, short_name)
        if session.get(SeriesDefinitionRecord, series_id) is None:
            spec = resolve_field_spec(short_name)
            session.add(
                SeriesDefinitionRecord(
                    series_id=series_id,
                    name=f"{spec.name} at {display_name} approach"[:160],
                    metric_type=f"ECMWF_{short_name.upper()}",
                    entity_type=ENTITY_TYPE,
                    entity_id=entity_id,
                    source_class="OPEN_DATA",
                    native_frequency="3h",
                    native_unit=unit,
                    temporal_type="instantaneous",
                    availability_semantics="local_receipt",
                )
            )
    session.flush()
    return EcmwfForecastPointBinding(
        point_id=point_id,
        series_id=series_id_for(terminal_key, "10u"),
        entity_id=entity_id,
    )


def binding_for(terminal_key: str, short_name: str) -> EcmwfForecastPointBinding:
    """The binding of one stored field of a terminal's approach point."""

    return EcmwfForecastPointBinding(
        point_id=point_id_for(terminal_key),
        series_id=series_id_for(terminal_key, short_name),
        entity_id=entity_id_for(terminal_key),
    )


def append_ecmwf_scalar_forecast(
    session: Session,
    *,
    bindings: Sequence[EcmwfForecastPointBinding],
    transport: EcmwfField,
    decoded: EcmwfDecodedScalarField,
    ingested_at_utc: datetime,
) -> EcmwfScalarInsertSummary:
    """Append one decoded scalar field as one existing-series observation per bound point.

    As in the 2 m path every decoded point needs exactly one explicit binding, resolved through
    exactly one active ECMWF Open Data point mapping valid at the forecast instant, and nothing
    is inferred. The caller owns the outer transaction; a savepoint makes the batch atomic.
    """

    spec = _validate(transport, decoded)
    ingested = _explicit_utc(ingested_at_utc, "ingested_at_utc")
    receipt = _explicit_utc(transport.run.receipt_completed_at_utc, "receipt_completed_at_utc")
    if ingested < receipt:
        raise EcmwfForecastValidationError("ingested_at_utc must not precede the local receipt")
    by_point = _bindings_by_point(bindings, decoded)
    valid_at = _explicit_utc(decoded.metadata.validity_at_utc, "forecast validity")

    series_by_id = _load_series(session, [b.series_id for b in by_point.values()])
    entities = _load_canonical_entities(session, [b.entity_id for b in by_point.values()])
    mappings = _load_point_mappings(session, tuple(by_point))
    rows: list[ForecastObservationRecord] = []
    missing: list[str] = []
    missing_cells: list[tuple[Any, SeriesDefinitionRecord]] = []
    for point in decoded.points:
        binding = by_point[point.point_id]
        series = series_by_id.get(binding.series_id)
        if series is None or series.entity_id != binding.entity_id:
            raise EcmwfForecastSeriesError(
                f"series {binding.series_id!r} does not exist for entity {binding.entity_id!r}"
            )
        _validate_series(series, spec)
        if binding.entity_id not in entities:
            raise EcmwfForecastSeriesError(f"entity {binding.entity_id!r} does not exist")
        mapping = _select_active_point_mapping(
            mappings.get(point.point_id, ()), point_id=point.point_id, valid_at_utc=valid_at
        )
        if mapping.canonical_entity_id != binding.entity_id:
            raise EcmwfForecastSeriesError(
                f"identity mapping for {point.point_id} does not resolve to the bound entity"
            )
        if point.value is None:
            missing.append(point.point_id)
        elif not math.isfinite(point.value):
            raise EcmwfForecastValidationError("decoded value is not finite")
        if point.value is None:
            missing_cells.append((point, series))
            continue
        rows.append(
            _row(
                transport=transport,
                decoded=decoded,
                spec=spec,
                point=point,
                series=series,
                mapping=mapping,
                valid_at=valid_at,
                receipt=receipt,
                ingested=ingested,
            )
        )

    _ensure_sqlite_begin(session)
    pending: list[ForecastObservationRecord] = []
    duplicates = 0
    try:
        with session.begin_nested():
            existing = _load_existing_by_id(session, [r.forecast_observation_id for r in rows])
            for row in rows:
                old = existing.get(row.forecast_observation_id)
                if old is None:
                    pending.append(row)
                elif (float(old.value).hex(), old.quality_state) != (
                    float(row.value).hex(),
                    row.quality_state,
                ):
                    raise EcmwfForecastConflict(
                        "existing scalar observation id has different semantic content"
                    )
                else:
                    duplicates += 1
            if pending:
                session.add_all(pending)
                session.flush()
            for point, series in missing_cells:
                _record_missing_cell(session, decoded, transport, point, series, valid_at)
    except IntegrityError as exc:
        raise EcmwfForecastConflict("database refused a conflicting scalar observation") from exc
    return EcmwfScalarInsertSummary(
        parameter=decoded.parameter,
        rows_seen=len(rows),
        inserted=len(pending),
        duplicates=duplicates,
        missing_points=tuple(missing),
        forecast_observation_ids=tuple(r.forecast_observation_id for r in rows),
    )


def _record_missing_cell(
    session: Session,
    decoded: EcmwfDecodedScalarField,
    transport: EcmwfField,
    point: Any,
    series: SeriesDefinitionRecord,
    valid_at: datetime,
) -> None:
    """Say on the terminal's 10u row for this run and step that its wave cell is land."""

    if decoded.parameter not in WAVE_FIELDS:
        raise EcmwfForecastValidationError(
            f"the provider marks a {decoded.parameter} cell missing, which a wind cell never is"
        )
    anchor = session.scalars(
        select(ForecastObservationRecord).where(
            ForecastObservationRecord.series_id == series_id_for_entity(series, WIND_ANCHOR),
            ForecastObservationRecord.forecast_issued_at
            == _explicit_utc(transport.run.issued_at_utc, "forecast_issued_at"),
            ForecastObservationRecord.forecast_valid_start == valid_at,
        )
    ).first()
    if anchor is None:
        return  # no wind row to carry it: the reader then says "not stored", never "land"
    provenance = dict(anchor.provenance or {})
    cells = dict(provenance.get("wave_cells") or {})
    cells[decoded.parameter] = {
        "state": "land",
        "reason": "the provider marks the nearest grid cell missing (land cell)",
        "latitude": point.grid_latitude,
        "longitude": point.grid_longitude,
        "distance_km": point.distance_km,
    }
    provenance["wave_cells"] = cells
    anchor.provenance = provenance
    session.flush()


def series_id_for_entity(series: SeriesDefinitionRecord, short_name: str) -> str:
    """The sibling series (same terminal, another field) of a stored series."""

    return series.series_id.rsplit(":", 1)[0] + ":" + short_name


def _validate(transport: EcmwfField, decoded: EcmwfDecodedScalarField) -> EcmwfFieldSpec:
    if not isinstance(transport, EcmwfField):
        raise EcmwfForecastValidationError("transport must be EcmwfField")
    if not isinstance(decoded, EcmwfDecodedScalarField):
        raise EcmwfForecastValidationError("decoded must be EcmwfDecodedScalarField")
    if decoded.parameter not in STORED_UNITS:
        raise EcmwfForecastValidationError(
            f"{decoded.parameter!r} is not stored here (2t has its own persistence path)"
        )
    spec = resolve_field_spec(decoded.parameter)
    request = transport.run.request
    if request.parameter != decoded.parameter:
        raise EcmwfForecastValidationError("request parameter does not match the decoded field")
    if decoded.reference != transport.reference:
        raise EcmwfForecastValidationError("decoded reference does not match the transport")
    actual = hashlib.sha256(transport.grib_bytes).hexdigest()
    if actual != transport.grib_sha256 or actual != transport.reference.grib_sha256:
        raise EcmwfForecastValidationError("GRIB bytes do not match the reference hash")
    if decoded.metadata.request_sha256 != request.fingerprint():
        raise EcmwfForecastValidationError("request hash does not match the typed request")
    if decoded.metadata.param_id != spec.param_id or decoded.units != _GRIB_UNITS[spec.short_name]:
        raise EcmwfForecastValidationError("decoded paramId or units are not the registry's")
    if decoded.metadata.validity_at_utc != request.valid_at_utc:
        raise EcmwfForecastValidationError("decoded validity does not match the request")
    if decoded.metadata.forecast_step_hours != request.step_hours:
        raise EcmwfForecastValidationError("decoded step does not match the request")
    if len(decoded.points) != len(request.locations):
        raise EcmwfForecastValidationError("decoded point count does not match the request")
    return spec


def _validate_series(series: SeriesDefinitionRecord, spec: EcmwfFieldSpec) -> None:
    if series.native_unit != STORED_UNITS[spec.short_name]:
        raise EcmwfForecastSeriesError(
            f"series {series.series_id!r} must be in {STORED_UNITS[spec.short_name]}"
        )
    if "instant" not in series.temporal_type.strip().lower():
        raise EcmwfForecastSeriesError("series temporal_type must be instantaneous")
    if series.metric_type != f"ECMWF_{spec.short_name.upper()}":
        raise EcmwfForecastSeriesError(f"series {series.series_id!r} is not an {spec.short_name}")


def _bindings_by_point(
    bindings: Sequence[EcmwfForecastPointBinding], decoded: EcmwfDecodedScalarField
) -> dict[str, EcmwfForecastPointBinding]:
    by_point: dict[str, EcmwfForecastPointBinding] = {}
    for binding in bindings:
        if not isinstance(binding, EcmwfForecastPointBinding):
            raise EcmwfForecastValidationError("bindings must be EcmwfForecastPointBinding values")
        if binding.point_id in by_point:
            raise EcmwfForecastValidationError(f"duplicate binding for point {binding.point_id}")
        by_point[binding.point_id] = binding
    if set(by_point) != {p.point_id for p in decoded.points}:
        raise EcmwfForecastValidationError(
            "bindings must exactly match the decoded point ids, once each"
        )
    return by_point


def _row(
    *,
    transport: EcmwfField,
    decoded: EcmwfDecodedScalarField,
    spec: EcmwfFieldSpec,
    point: Any,
    series: SeriesDefinitionRecord,
    mapping: SourceEntityMappingRecord,
    valid_at: datetime,
    receipt: datetime,
    ingested: datetime,
) -> ForecastObservationRecord:
    run = transport.run
    request = run.request
    identity = {
        "schema": RECORD_SCHEMA,
        "series_id": series.series_id,
        "mapping_id": mapping.mapping_id,
        "grib_sha256": transport.grib_sha256,
        "run_date": request.run_date.isoformat(),
        "cycle_hour": request.cycle_hour,
        "step_hours": request.step_hours,
        "param_id": spec.param_id,
        "nearest": [point.grid_latitude, point.grid_longitude],
        "method": METHOD_VERSION,
    }
    issued = _explicit_utc(run.issued_at_utc, "forecast_issued_at")
    return ForecastObservationRecord(
        forecast_observation_id="ecmwf-sea-" + _sha256_json(identity),
        series_id=series.series_id,
        entity_id=series.entity_id,
        forecast_issued_at=issued,
        forecast_valid_start=valid_at,
        forecast_valid_end=valid_at,
        horizon=f"{request.step_hours}h",
        value=float(point.value),
        unit=STORED_UNITS[spec.short_name],
        source_system=SOURCE_SYSTEM,
        model_provider=MODEL_PROVIDER,
        available_at_utc=receipt,
        ingested_at_utc=ingested,
        quality_state=QUALITY_FORECAST,
        provenance={
            "schema": RECORD_SCHEMA,
            "method_version": METHOD_VERSION,
            "parameter": spec.short_name,
            "param_id": spec.param_id,
            "grib_units": decoded.units,
            "stream": spec.stream,
            "point_id": point.point_id,
            "requested": [point.requested_latitude, point.requested_longitude],
            "grid_cell": {
                "latitude": point.grid_latitude,
                "longitude": point.grid_longitude,
                "distance_km": point.distance_km,
                "grid_type": decoded.metadata.grid_type,
                "ni": decoded.metadata.grid_ni,
                "nj": decoded.metadata.grid_nj,
            },
            "run": {
                "run_date": request.run_date.isoformat(),
                "cycle_hour": request.cycle_hour,
                "step_hours": request.step_hours,
                "issued_at_utc": issued.isoformat(),
                "valid_at_utc": valid_at.isoformat(),
            },
            "transport": {
                "source": run.source.value,
                "asset_url": run.asset_url,
                "grib_sha256": transport.grib_sha256,
                "received_at_utc": receipt.isoformat(),
            },
            "decoder": {
                "library": decoded.metadata.decoder_library,
                "version": decoded.metadata.decoder_version,
            },
            "attribution": ECMWF_ATTRIBUTION,
            "licence": "CC-BY-4.0",
            "identity_mapping_id": mapping.mapping_id,
        },
    )


__all__ = [
    "ECMWF_ATTRIBUTION",
    "ENTITY_TYPE",
    "WAVE_FIELDS",
    "WIND_ANCHOR",
    "QUALITY_FORECAST",
    "STORED_UNITS",
    "EcmwfScalarInsertSummary",
    "append_ecmwf_scalar_forecast",
    "binding_for",
    "ensure_sea_approach_identities",
    "entity_id_for",
    "point_id_for",
    "series_id_for",
]
