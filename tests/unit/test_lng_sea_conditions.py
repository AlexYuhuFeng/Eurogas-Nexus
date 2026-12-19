"""Sea conditions at a terminal's approach as the MILP's arrival days (rules 17, 18, 19).

Every value, terminal position and limit is invented. Day offsets are gas days from the one
containing ``as_of`` (2026-12-18 05:00 UTC to 05:00 UTC next day is day 0).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import lng_sea_conditions as sea
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import ReferenceNode
from eurogas_nexus.ingestion.ecmwf_open_data import ECMWF_ATTRIBUTION
from tests.support.ecmwf_sea import seed_terminals, set_firm_limits, store_run

AS_OF = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
RECEIPT = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
RUN = date(2026, 12, 18)
GATE = "gate-terminal"
ZEE = "zeebrugge"
STEPS = [*range(0, 145, 3), *range(150, 241, 6)]
MS = 1.0 / sea.KNOTS_PER_MS  # one knot in m/s


def _wind(storm_step: int | None = None, storm_kn: float = 32.0):
    def wind(_key: str, step: int) -> tuple[float, float]:
        if storm_step is not None and step == storm_step:
            return (storm_kn * MS, 0.0)
        return (6.0, 0.0)  # about 11.7 kn

    return wind


def _wave(storm_step: int | None = None, storm_m: float = 2.6):
    def wave(key: str, step: int) -> float | None:
        if key == ZEE:
            return None  # land cell
        return storm_m if step == storm_step else 0.8

    return wave


@pytest.fixture
def session(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'sea.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        for point, name, lat, lon in (
            ("LNG-00027", "Gate (synthetic)", 51.894, 3.8548),
            ("LNG-00017", "Zeebrugge (synthetic)", 51.33, 3.0646),
        ):
            db.add(
                ReferenceNode(
                    id=f"entsog-{point.lower()}", name=name, node_type="lng", country="NL",
                    lat=lat, lon=lon, source_system="ENTSOG", source_record_id=point,
                    data_quality="published",
                )
            )
        seed_terminals(db)
        db.flush()
        yield db


def _store(db, *, wind=None, wave=None, run=RUN, cycle=0, steps=STEPS, receipt=RECEIPT):
    store_run(
        db, run_date=run, cycle=cycle, steps=steps, wind=wind or _wind(60),
        wave=wave or _wave(90), receipt=receipt,
    )


def _days(field):
    return {d["day"]: d for d in field["detail"]["days"]}


def test_default_limits_close_the_windy_day_and_the_wavy_day_and_say_why(session) -> None:
    _store(session)  # a 32 kn step on day 2 (valid 12-20 12:00), 2.6 m on day 3 (12-21 18:00)
    field = sea.arrival_days_field(session, GATE, as_of=AS_OF, horizon_days=30)
    days = _days(field)
    assert days[2]["status"] == "closed" and days[2]["closed"] is True
    assert days[2]["wind_max_kn"] == pytest.approx(32.0, abs=0.1)
    assert "wind 32 kn above the 25 kn limit" in days[2]["reason"]
    assert days[3]["closed"] is True and days[3]["wave_max_m"] == 2.6
    assert "waves 2.6 m above the 2.0 m limit" in days[3]["reason"]
    assert days[1]["status"] == "open" and days[1]["reason"] is None
    assert days[1]["wind_max_kn"] == pytest.approx(11.7, abs=0.1)
    assert field["detail"]["closed_days"] == [2, 3]
    assert 2 not in field["value"] and 3 not in field["value"] and 1 in field["value"]
    # The step and the run behind each day are named.
    assert days[2]["run_issued_at_utc"] == "2026-12-18T00:00:00+00:00"
    assert days[2]["steps_h"][0] >= 0 and days[2]["steps_used"] > 0


def test_default_limits_are_a_labelled_assumption_not_the_terminals_rule(session) -> None:
    _store(session)
    field = sea.arrival_days_field(session, GATE, as_of=AS_OF, horizon_days=30)
    assert field["basis"] == "indicative"
    limits = field["detail"]["limits"]
    assert (limits["wind_kn"], limits["wave_hs_m"], limits["basis"]) == (
        25.0, 2.0, "default_assumption",
    )
    assert limits["source"] is None
    assert "not this terminal's own rule" in limits["basis_text"]
    assert field["reason"] is None  # reason is for a missing value only; the text is in detail
    assert "assumed default limits" in field["source"]


def test_the_firms_own_limits_replace_the_default_and_are_held(session) -> None:
    _store(session)
    set_firm_limits(
        session, GATE, wind_kn=35.0, wave_hs_m=3.0, source="Port notice (invented)",
        as_of="2026-11-01", entered_by="desk",
    )
    field = sea.arrival_days_field(session, GATE, as_of=AS_OF, horizon_days=30)
    assert field["basis"] == "held" and "firm's berthing limits" in field["source"]
    assert field["detail"]["limits"]["source"] == "Port notice (invented)"
    assert field["detail"]["closed_days"] == []  # 32 kn < 35 kn and 2.6 m < 3.0 m
    assert len(field["value"]) == 30


def test_firm_limits_without_a_source_are_not_used(session) -> None:
    _store(session)
    set_firm_limits(session, GATE, wind_kn=35.0, wave_hs_m=3.0, source="  ")
    field = sea.arrival_days_field(session, GATE, as_of=AS_OF, horizon_days=30)
    assert field["detail"]["limits"]["basis"] == "default_assumption"
    assert field["detail"]["closed_days"] == [2, 3]


def test_days_beyond_the_forecast_are_open_and_labelled_not_calm(session) -> None:
    _store(session)
    field = sea.arrival_days_field(session, GATE, as_of=AS_OF, horizon_days=14)
    days = _days(field)
    for offset in (11, 12, 13):
        day = days[offset]
        assert day["status"] == "not_forecast" and day["closed"] is False
        assert day["wind_max_kn"] is None and day["wave_max_m"] is None
        assert "not assessed" in day["reason"]
        assert offset in field["value"]
    assert field["detail"]["not_forecast_days"][-3:] == [11, 12, 13]
    assert days[5]["status"] == "open"  # inside the 240 h forecast


def test_a_land_wave_cell_is_said_and_the_day_is_judged_on_wind_alone(session) -> None:
    _store(session)
    field = sea.arrival_days_field(session, ZEE, as_of=AS_OF, horizon_days=30)
    days = _days(field)
    assert days[1]["wave_state"] == "land_cell" and days[1]["wave_max_m"] is None
    assert days[2]["closed"] is True  # wind still closes it
    assert days[3]["closed"] is False  # the 2.6 m wave is at another terminal's cell
    sea_field = sea.arrival_days_field(session, GATE, as_of=AS_OF, horizon_days=30)
    assert _days(sea_field)[1]["wave_state"] == "assessed"


def test_a_newer_partial_run_does_not_hide_what_an_older_run_says(session) -> None:
    _store(session)
    newer = datetime(2026, 12, 18, 21, 0, tzinfo=UTC)
    _store(
        session, wind=_wind(None), wave=_wave(None), cycle=12, steps=[0, 3, 6, 9, 12],
        receipt=newer,
    )
    field = sea.arrival_days_field(
        session, GATE, as_of=newer + timedelta(hours=1), horizon_days=30
    )
    days = _days(field)  # day offsets now count from 12-18 22:00 UTC, i.e. gas day 12-18 still
    assert days[2]["run_issued_at_utc"] == "2026-12-18T00:00:00+00:00"
    assert days[0]["run_issued_at_utc"] == "2026-12-18T12:00:00+00:00"
    assert days[2]["closed"] is True


def test_a_forecast_not_yet_received_at_as_of_is_not_read(session) -> None:
    _store(session)
    field = sea.arrival_days_field(
        session, GATE, as_of=RECEIPT - timedelta(minutes=1), horizon_days=30
    )
    assert field["basis"] == "missing" and field["value"] is None
    assert "No ECMWF wind forecast is stored" in field["reason"]


def test_a_terminal_without_a_position_is_missing_with_the_reason(session) -> None:
    _store(session)
    field = sea.arrival_days_field(session, "grain-lng", as_of=AS_OF, horizon_days=30)
    assert field["basis"] == "missing" and field["value"] is None
    assert "No position is held" in field["reason"]


def test_provenance_shape_and_attribution_travel_with_the_value(session) -> None:
    _store(session)
    field = sea.arrival_days_field(session, GATE, as_of=AS_OF, horizon_days=30)
    assert set(field) == {"value", "unit", "basis", "source", "as_of", "reason", "detail"}
    assert field["unit"] == "gas-day offsets"
    assert ECMWF_ATTRIBUTION in field["source"]
    assert field["detail"]["attribution"] == ECMWF_ATTRIBUTION == "ECMWF Open Data (CC BY 4.0)"
    assert "derived by Eurogas Nexus" in field["detail"]["modification_notice"]
    assert field["as_of"] == "2026-12-18T00:00:00+00:00"
    position = field["detail"]["position"]
    assert position["latitude"] == pytest.approx(51.894)
    assert "ENTSOG reference network" in position["source"]
    cell = _days(field)[1]["grid_cell"]
    assert set(cell) == {"latitude", "longitude", "distance_km"} and cell["distance_km"] == 7.5
