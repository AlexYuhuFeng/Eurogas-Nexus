"""Synthetic stored sea forecasts for the tests of the sea-conditions reader and capture.

Typed transport and decoded scalar fields are built directly (the GRIB bytes are a fixture);
every value and terminal here is invented. The persistence under test is the real repository.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from eurogas_nexus.db.repositories.ecmwf_scalar_forecasts import (
    EcmwfScalarInsertSummary,
    append_ecmwf_scalar_forecast,
    binding_for,
    ensure_sea_approach_identities,
    point_id_for,
)
from eurogas_nexus.ingestion.ecmwf_grib import (
    EcmwfDecodedScalarField,
    EcmwfDecoderMetadata,
    EcmwfScalarPoint,
)
from eurogas_nexus.ingestion.ecmwf_open_data import (
    FIELD_SPECS,
    EcmwfAvailabilityBasis,
    EcmwfField,
    EcmwfFieldReference,
    EcmwfIndex,
    EcmwfIndexRow,
    EcmwfListingPage,
    EcmwfLocation,
    EcmwfOpenDataRequest,
    EcmwfParamIdBasis,
    EcmwfRun,
    EcmwfSource,
)

GRIB_UNITS = {"10u": "m s**-1", "10v": "m s**-1", "swh": "m", "mwd": "Degree true", "mwp": "s"}
TERMINALS = {"gate-terminal": (51.894, 3.8548), "zeebrugge": (51.33, 3.0646)}
#: A value function: ``(terminal_key, step_hours) -> value or None`` (None: the cell is land).
Values = Callable[[str, int], float | None]


def seed_terminals(session: Session, keys: Mapping[str, tuple[float, float]] = TERMINALS) -> None:
    for key, (lat, lon) in keys.items():
        ensure_sea_approach_identities(
            session, terminal_key=key, display_name=key, latitude=lat, longitude=lon,
            position_source="invented test position", now=datetime(2026, 12, 1, tzinfo=UTC),
        )


def scalar_field(
    parameter: str,
    run_date: date,
    cycle: int,
    step: int,
    points: Mapping[str, tuple[float, float]],
    values: Values,
    *,
    receipt: datetime,
) -> tuple[EcmwfField, EcmwfDecodedScalarField]:
    spec = FIELD_SPECS[parameter]
    locations = tuple(EcmwfLocation(point_id_for(k), lat, lon) for k, (lat, lon) in points.items())
    request = EcmwfOpenDataRequest(
        run_date=run_date, cycle_hour=cycle, step_hours=step, locations=locations,
        parameter=parameter,
    )
    grib = f"GRIB synthetic {parameter} {run_date} {cycle} {step}".encode()
    sha = hashlib.sha256(grib).hexdigest()
    row = EcmwfIndexRow(
        row_offset=0, row_sha256=hashlib.sha256(b"row").hexdigest(), row_json="{}",
        param_id=spec.param_id, short_name=parameter, name=spec.name, units=spec.grib_units,
        level_type="sfc", level=None, data_type="fc", stream=spec.stream, run_date=run_date,
        cycle_hour=cycle, step_hours=step, byte_offset=0, byte_length=len(grib),
        param_id_basis=EcmwfParamIdBasis.REVIEWED_SHORT_NAME,
    )
    index = EcmwfIndex(raw_sha256="b" * 64, raw_size_bytes=1, row_count=1, selected=row)
    reference = EcmwfFieldReference(
        source=EcmwfSource.ECMWF, origin="ECMWF official open data",
        asset_url=f"https://data.ecmwf.int/forecasts/{parameter}-{step}.grib2",
        request_sha256=request.fingerprint(), grib_sha256=sha, index_sha256=index.raw_sha256,
        index_row_offset=0, run_date=run_date, cycle_hour=cycle, step_hours=step,
        valid_at_utc=request.valid_at_utc,
    )
    run = EcmwfRun(
        request=request, request_sha256=request.fingerprint(), source=EcmwfSource.ECMWF,
        origin="ECMWF official open data", directory_url="https://data.ecmwf.int/forecasts/",
        asset_url=reference.asset_url, index_url=reference.asset_url + ".index",
        listing_pages=(EcmwfListingPage(url="https://data.ecmwf.int/forecasts/", sha256="c" * 64),),
        issued_at_utc=request.issued_at_utc, valid_at_utc=request.valid_at_utc,
        request_started_at_utc=receipt - timedelta(minutes=1), receipt_completed_at_utc=receipt,
        provider_last_modified_utc=None,
        availability_basis=EcmwfAvailabilityBasis.LOCAL_RECEIPT_ONLY,
    )
    field = EcmwfField(
        run=run, index=index, reference=reference, grib_bytes=grib, grib_sha256=sha,
        content_range=f"bytes 0-{len(grib) - 1}/{len(grib)}", asset_total_bytes=len(grib),
    )
    metadata = EcmwfDecoderMetadata(
        decoder_library="ecCodes", decoder_version="2.50.0", param_id=spec.param_id,
        units=spec.grib_units, step_type="instant", grid_type="regular_ll", grid_ni=1440,
        grid_nj=721, data_date=run_date, data_time_utc=request.issued_at_utc,
        validity_at_utc=request.valid_at_utc, forecast_step_hours=step,
        request_sha256=request.fingerprint(),
    )
    decoded = EcmwfDecodedScalarField(
        reference=reference, metadata=metadata, parameter=parameter, units=spec.grib_units,
        points=tuple(
            EcmwfScalarPoint(
                reference=reference, point_id=point_id_for(key), requested_latitude=lat,
                requested_longitude=lon, grid_latitude=round(lat * 4) / 4,
                grid_longitude=round(lon * 4) / 4, distance_km=7.5, value=values(key, step),
            )
            for key, (lat, lon) in points.items()
        ),
    )
    return field, decoded


def store_run(
    session: Session,
    *,
    run_date: date,
    cycle: int,
    steps: list[int],
    wind: Callable[[str, int], tuple[float, float]],
    wave: Values | None,
    receipt: datetime,
    points: Mapping[str, tuple[float, float]] = TERMINALS,
) -> list[EcmwfScalarInsertSummary]:
    """Store 10u, 10v and (when ``wave`` is given) swh for each step; returns the summaries."""

    out = []
    for step in steps:
        fields: dict[str, Values] = {
            "10u": lambda k, s: wind(k, s)[0],
            "10v": lambda k, s: wind(k, s)[1],
        }
        if wave is not None:
            fields["swh"] = wave
        for parameter, values in fields.items():
            field, decoded = scalar_field(
                parameter, run_date, cycle, step, points, values, receipt=receipt
            )
            out.append(
                append_ecmwf_scalar_forecast(
                    session,
                    bindings=[binding_for(k, parameter) for k in points],
                    transport=field,
                    decoded=decoded,
                    ingested_at_utc=receipt,
                )
            )
    return out


def set_firm_limits(session: Session, key: str, **limits: Any) -> None:
    from eurogas_nexus.db.models.research import CanonicalEntityRecord
    from eurogas_nexus.db.repositories.ecmwf_scalar_forecasts import entity_id_for

    entity = session.get(CanonicalEntityRecord, entity_id_for(key))
    entity.metadata_json = {**(entity.metadata_json or {}), "berthing_limits": limits}
    session.flush()
