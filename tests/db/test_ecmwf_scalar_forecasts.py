"""Persistence of the ECMWF wind and wave fields (10u, 10v, swh, mwd, mwp) beside 2t.

Real SQLite tables; the GRIB bytes are a synthetic transport fixture (every value and terminal
is invented). The 2 m temperature path is untouched: its request fingerprint is pinned here.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models.research import ForecastObservationRecord
from eurogas_nexus.db.repositories.ecmwf_forecasts import (
    EcmwfForecastConflict,
    EcmwfForecastSeriesError,
    EcmwfForecastValidationError,
)
from eurogas_nexus.db.repositories.ecmwf_scalar_forecasts import (
    QUALITY_FORECAST,
    STORED_UNITS,
    append_ecmwf_scalar_forecast,
    binding_for,
    series_id_for,
)
from eurogas_nexus.ingestion.ecmwf_open_data import (
    ECMWF_ATTRIBUTION,
    EcmwfLocation,
    EcmwfOpenDataRequest,
)
from tests.support.ecmwf_sea import TERMINALS, scalar_field, seed_terminals

RUN = date(2026, 12, 18)
RECEIPT = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)


@pytest.fixture
def session(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'sea.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        seed_terminals(db)
        db.flush()
        yield db


def _append(db, parameter, values, *, step=6, points=TERMINALS):
    field, decoded = scalar_field(parameter, RUN, 0, step, points, values, receipt=RECEIPT)
    return append_ecmwf_scalar_forecast(
        db,
        bindings=[binding_for(k, parameter) for k in points],
        transport=field,
        decoded=decoded,
        ingested_at_utc=RECEIPT,
    ), field


def test_2t_request_fingerprint_is_unchanged() -> None:
    request = EcmwfOpenDataRequest(
        run_date=date(2026, 1, 2), cycle_hour=0, step_hours=6,
        locations=(EcmwfLocation("point-a", 51.5, -0.1),),
    )
    # Pinned: the 2t request hash must not move when other fields are added to the registry.
    assert request.fingerprint() == (
        "3226289c763f1f8a8b0dad56bd3380f9d609f76c99cb4863836b2e6c192799b5"
    )


def test_each_registered_field_is_stored_in_its_own_unit_and_series(session) -> None:
    expected = {"10u": 5.5, "10v": -3.25, "swh": 1.75, "mwd": 270.0, "mwp": 8.5}
    for parameter, value in expected.items():
        summary, _ = _append(session, parameter, lambda _k, _s, v=value: v)
        assert (summary.inserted, summary.duplicates, summary.missing_points) == (2, 0, ())
    for parameter, value in expected.items():
        row = session.scalars(
            select(ForecastObservationRecord).where(
                ForecastObservationRecord.series_id == series_id_for("gate-terminal", parameter)
            )
        ).one()
        assert (row.value, row.unit, row.quality_state) == (
            value, STORED_UNITS[parameter], QUALITY_FORECAST,
        )
        assert row.provenance["attribution"] == ECMWF_ATTRIBUTION
        assert row.provenance["licence"] == "CC-BY-4.0"
        assert row.provenance["param_id"] in (165, 166, 140229, 140230, 140232)
        cell = row.provenance["grid_cell"]
        assert set(cell) >= {"latitude", "longitude", "distance_km", "ni", "nj"}
        assert row.provenance["requested"] == list(TERMINALS["gate-terminal"])
        assert row.horizon == "6h"


def test_a_land_cell_has_no_row_and_is_recorded_on_the_wind_row(session) -> None:
    _append(session, "10u", lambda _k, _s: 4.0)
    summary, _ = _append(session, "swh", lambda k, _s: None if k == "zeebrugge" else 1.5)
    assert summary.missing_points == ("sea-zeebrugge",) and summary.inserted == 1
    assert session.scalars(
        select(ForecastObservationRecord).where(
            ForecastObservationRecord.series_id == series_id_for("zeebrugge", "swh")
        )
    ).all() == []  # nothing in the table can be read as a value for a land cell
    wind = session.scalars(
        select(ForecastObservationRecord).where(
            ForecastObservationRecord.series_id == series_id_for("zeebrugge", "10u")
        )
    ).one()
    cell = wind.provenance["wave_cells"]["swh"]
    assert cell["state"] == "land" and "land" in cell["reason"]
    assert set(cell) >= {"latitude", "longitude", "distance_km"}
    other = session.scalars(
        select(ForecastObservationRecord).where(
            ForecastObservationRecord.series_id == series_id_for("gate-terminal", "10u")
        )
    ).one()
    assert "wave_cells" not in other.provenance
    sea = session.scalars(
        select(ForecastObservationRecord).where(
            ForecastObservationRecord.series_id == series_id_for("gate-terminal", "swh")
        )
    ).one()
    assert (sea.quality_state, sea.value) == (QUALITY_FORECAST, 1.5)
    again, _ = _append(session, "swh", lambda k, _s: None if k == "zeebrugge" else 1.5)
    assert (again.inserted, again.duplicates) == (0, 1)


def test_the_research_forecast_listing_never_shows_a_land_cell(session) -> None:
    _append(session, "10u", lambda _k, _s: 4.0)
    _append(session, "swh", lambda k, _s: None if k == "zeebrugge" else 1.5)
    session.commit()
    from contextlib import contextmanager
    from unittest.mock import patch

    from eurogas_nexus.api.routes.public import research_data

    @contextmanager
    def same_session():
        yield session

    with patch.object(research_data, "_session", same_session):
        listed = research_data.list_external_forecasts(
            None, series_id=None, entity_id=None, model_provider=None, limit=500
        )["data"]
    swh = [i for i in listed if i["series_id"].endswith(":swh")]
    assert [i["series_id"] for i in swh] == [series_id_for("gate-terminal", "swh")]
    assert all(i["p50"] > 0 for i in listed)  # no sentinel or zero stands in for a land cell
    assert not any(
        "zeebrugge" in i["series_id"] and i["series_id"].endswith(":swh") for i in listed
    )


def test_sea_rows_never_enter_a_2t_read(session) -> None:
    from eurogas_nexus.db.repositories.ecmwf_forecast_reads import read_ecmwf_forecasts

    _append(session, "10u", lambda _k, _s: 4.0)
    _append(session, "swh", lambda _k, _s: 1.5)
    session.commit()
    valid = datetime(2026, 12, 19, 6, tzinfo=UTC)
    issued = datetime(2026, 12, 18, tzinfo=UTC)
    two_t = ForecastObservationRecord(
        forecast_observation_id="ecmwf-2t-row", series_id="series-2t", entity_id="entity-2t",
        forecast_issued_at=issued, forecast_valid_start=valid, forecast_valid_end=valid,
        horizon="30h", value=4.5, unit="degC", source_system="ECMWF_OPEN_DATA",
        model_provider="ECMWF", available_at_utc=RECEIPT, ingested_at_utc=RECEIPT,
        provenance={}, quality_state="FORECAST",
    )
    session.add(two_t)
    session.commit()
    ids = ["series-2t", *(series_id_for(k, p) for k in TERMINALS for p in STORED_UNITS)]
    entities = ["entity-2t", *(f"lng-approach:{k}" for k in TERMINALS)]
    # Even when a caller names the sea series and entities explicitly, the 2t read's degC filter
    # keeps every sea row out; with no sea rows present it returns exactly the same (nothing).
    rows = read_ecmwf_forecasts(
        session, ids, entities, datetime(2026, 12, 19, tzinfo=UTC),
        datetime(2026, 12, 17, tzinfo=UTC), datetime(2026, 12, 20, tzinfo=UTC), 100,
    )
    assert [r.forecast_observation_id for r in rows] == ["ecmwf-2t-row"]
    everything = session.scalars(select(ForecastObservationRecord)).all()
    sea_units = {r.unit for r in everything if r.forecast_observation_id != "ecmwf-2t-row"}
    assert sea_units == {"m/s", "m"}


def test_a_calm_zero_is_a_real_value_not_missing(session) -> None:
    summary, _ = _append(session, "swh", lambda _k, _s: 0.0)
    assert summary.missing_points == ()
    rows = session.scalars(select(ForecastObservationRecord)).all()
    assert {(r.value, r.quality_state) for r in rows} == {(0.0, QUALITY_FORECAST)}


def test_append_is_idempotent_and_a_changed_value_conflicts(session) -> None:
    _append(session, "10u", lambda _k, _s: 4.0)
    again, field = _append(session, "10u", lambda _k, _s: 4.0)
    assert (again.inserted, again.duplicates) == (0, 2)
    with pytest.raises(EcmwfForecastConflict):
        _append(session, "10u", lambda _k, _s: 4.5)
    assert len(session.scalars(select(ForecastObservationRecord)).all()) == 2


def test_2t_and_unknown_series_are_refused(session) -> None:
    field, decoded = scalar_field("10u", RUN, 0, 6, TERMINALS, lambda _k, _s: 1.0, receipt=RECEIPT)
    with pytest.raises(EcmwfForecastValidationError):
        append_ecmwf_scalar_forecast(
            session, bindings=[binding_for(k, "10u") for k in TERMINALS], transport=field,
            decoded=replace(decoded, parameter="2t"), ingested_at_utc=RECEIPT,
        )
    with pytest.raises(EcmwfForecastSeriesError):
        append_ecmwf_scalar_forecast(
            session, bindings=[binding_for(k, "10v") for k in TERMINALS], transport=field,
            decoded=decoded, ingested_at_utc=RECEIPT,
        )
    with pytest.raises(EcmwfForecastValidationError):
        append_ecmwf_scalar_forecast(
            session, bindings=[binding_for("gate-terminal", "10u")], transport=field,
            decoded=decoded, ingested_at_utc=RECEIPT,
        )
