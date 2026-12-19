"""Capturing a run for every placeable terminal, and reading back what it stored (invented data)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from eurogas_nexus.application import lng_sea_capture as capture
from eurogas_nexus.application import lng_sea_conditions as sea
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import LngTerminalTermsRecord, ReferenceNode
from eurogas_nexus.db.models.research import ForecastObservationRecord
from eurogas_nexus.ingestion.ecmwf_open_data import EcmwfAssetNotFoundError
from tests.support.ecmwf_sea import scalar_field

NOW = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
RUN = date(2026, 12, 18)


class FakeClient:
    """Serves a synthetic field per request; ``missing`` parameters are 'not published'."""

    def __init__(self, missing: frozenset[str] = frozenset()) -> None:
        self.decoded: dict[str, object] = {}
        self.missing = missing

    def retrieve(self, request):
        if request.parameter in self.missing:
            raise EcmwfAssetNotFoundError("not published yet")
        points = {loc.point_id.removeprefix("sea-"): (loc.latitude, loc.longitude)
                  for loc in request.locations}

        def value(key: str, _step: int) -> float | None:
            if request.parameter == "swh":
                return None if key == "gate-terminal" else 1.1  # the Gate point is a land cell
            return 4.0

        field, decoded = scalar_field(
            request.parameter, request.run_date, request.cycle_hour, request.step_hours, points,
            value, receipt=NOW,
        )
        self.decoded[field.grib_sha256] = decoded
        return field


class FakeDecoder:
    def __init__(self, client: FakeClient) -> None:
        self.client = client

    def decode_scalar(self, field):
        return self.client.decoded[field.grib_sha256]


@pytest.fixture
def session(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'cap.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(
            ReferenceNode(
                id="entsog-lng-00027", name="Gate (synthetic)", node_type="lng", country="NL",
                lat=51.894, lon=3.8548, source_system="ENTSOG", source_record_id="LNG-00027",
                data_quality="published",
            )
        )
        db.add(
            LngTerminalTermsRecord(
                terminal_id="gate-terminal", name="Gate (synthetic)", country="NL", hub="TTF",
                regas_tariff_per_mwh=0.95, source_note="invented", updated_by="desk",
                updated_at_utc=NOW,
            )
        )
        db.flush()
        yield db


def test_a_run_is_captured_for_every_placeable_terminal_and_read_back(session) -> None:
    client = FakeClient()
    report = capture.capture_sea_run(
        session, client=client, decoder=FakeDecoder(client), run_date=RUN, cycle_hour=0, now=NOW,
        steps=(12, 15, 18),
    )
    assert report["failed"] == [] and report["terminals"] >= 1
    assert report["fields_stored"] == 3 * 5  # 3 steps x 5 parameters
    assert report["land_cells"]["swh"] == ["sea-gate-terminal"]
    assert "10u" not in report["land_cells"]
    again = capture.capture_sea_run(
        session, client=client, decoder=FakeDecoder(client), run_date=RUN, cycle_hour=0, now=NOW,
        steps=(12, 15, 18),
    )
    assert again["rows_inserted"] == 0 and again["rows_duplicate"] == report["rows_inserted"]
    rows = session.scalars(select(ForecastObservationRecord)).all()
    assert {r.provenance["attribution"] for r in rows} == {"ECMWF Open Data (CC BY 4.0)"}
    field = sea.arrival_days_field(session, "gate-terminal", as_of=NOW, horizon_days=3)
    days = {d["day"]: d for d in field["detail"]["days"]}
    assert days[0]["wave_state"] == "land_cell" and days[0]["status"] == "open"
    assert days[0]["wind_max_kn"] == pytest.approx(4.0 * sea.KNOTS_PER_MS * 2**0.5, abs=0.1)


def test_a_run_not_yet_published_is_reported_not_stored(session) -> None:
    client = FakeClient(missing=frozenset({"10u", "10v", "swh", "mwd", "mwp"}))
    report = capture.capture_sea_run(
        session, client=client, decoder=FakeDecoder(client), run_date=RUN, cycle_hour=12, now=NOW,
        steps=(0, 3),
    )
    assert report["fields_stored"] == 0 and report["not_published"] is True
    assert session.scalars(select(ForecastObservationRecord)).all() == []
    field = sea.arrival_days_field(session, "gate-terminal", as_of=NOW, horizon_days=3)
    assert field["basis"] == "missing"


def test_steps_and_candidate_runs() -> None:
    assert capture.steps_for_cycle(0)[-1] == 240 and capture.steps_for_cycle(12)[:3] == (0, 3, 6)
    assert capture.steps_for_cycle(6)[-1] == 90
    runs = capture.candidate_runs(NOW)
    assert runs[0] == (date(2026, 12, 18), 0) and runs[1] == (date(2026, 12, 17), 18)
