"""Arrival days and berth turnaround from what the terminal itself publishes (rules 17-20).

REMIT notices and the terminal's recorded marine rules close days; the ECMWF forecast closes a
day only against a limit the terminal states. Every terminal, EIC, publisher, message and figure
is invented. Day 0 is the gas day 2026-12-18 (05:00 UTC to 05:00 UTC next day).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import lng_terminal_availability as availability
from eurogas_nexus.application import lng_terminal_marine_rules as rules
from eurogas_nexus.application import lng_terminal_notices as notices
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import ReferenceNode, RemitUmmRecord
from eurogas_nexus.reference_data.outage_aliases import OutageAliases
from tests.support.ecmwf_sea import seed_terminals, store_run

AS_OF = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
RECEIPT = datetime(2026, 12, 18, 8, 0, tzinfo=UTC)
GATE = "gate-terminal"
EIC = "21ZSYNTHETIC0001"  # invented
FACILITY = "21ZSYNTHETICFAC1"  # invented
MS = 0.5144  # one knot in m/s, near enough for a 30 kn test step


@pytest.fixture
def session(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'avail.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(
            ReferenceNode(
                id="entsog-lng-00027", name="Gate entry (synthetic)", node_type="lng",
                country="NL", lat=51.894, lon=3.8548, source_system="ENTSOG",
                source_record_id="LNG-00027", data_quality="published",
                metadata_json={"point_eic_code": EIC},
            )
        )
        db.flush()
        yield db


def _umm(db, message_id="UMM-1", version=1, **over):
    values = {
        "record_id": f"{message_id}:{version}", "message_id": message_id, "version": version,
        "published_at_utc": AS_OF - timedelta(days=1), "event_status": "active",
        "unavailability_type": "planned", "event_start_utc": datetime(2026, 12, 20, 5, tzinfo=UTC),
        "event_stop_utc": datetime(2026, 12, 22, 5, tzinfo=UTC), "asset_name": "Gate (invented)",
        "asset_eic": EIC, "asset_type": "lng", "balancing_zone": "XX", "direction": "entry",
        "unit": "GWh/d", "technical_capacity": 100.0, "available_capacity": 0.0,
        "unavailable_capacity": 100.0, "unavailable_mcm_d": None, "unavailable_gwh_d": None,
        "reason": "Maintenance", "market_participant": "Invented Terminal Co",
        "remarks": "", "source_system": "REMIT", "source_reference": "invented-platform",
        "ingested_at_utc": AS_OF - timedelta(hours=20),
    }
    values.update(over)
    db.add(RemitUmmRecord(**values))
    db.flush()


def _rules(db, reviewed=True, **over):
    body = {
        "window_kind": "none_stated", "slot_days": 1.2, "wind_limit_kn": 25.0,
        "wave_limit_hs_m": 2.0, "document_title": "Invented access code (synthetic)",
        "document_url": "https://example.invalid/code.pdf", "review_due_on": date(2027, 6, 1),
        "note": "invented",
    }
    body.update(over)
    rule_id = rules.record_rules(
        db, GATE, body, actor="enterer", now_utc=AS_OF - timedelta(days=20)
    )["rule_id"]
    if reviewed:
        rules.review_rules(db, rule_id, reviewer="reviewer", now_utc=AS_OF - timedelta(days=19))
    return rule_id


def _forecast(db, storm_step=60):
    seed_terminals(db, {GATE: (51.894, 3.8548)})
    store_run(
        db, run_date=date(2026, 12, 18), cycle=0, steps=[*range(0, 145, 3), *range(150, 241, 6)],
        wind=lambda _k, step: (32 * MS if step == storm_step else 6.0, 0.0),
        wave=lambda _k, _s: 0.8, receipt=RECEIPT, points={GATE: (51.894, 3.8548)},
    )


def _field(db, horizon=14):
    return availability.arrival_days_field(db, GATE, as_of=AS_OF, horizon_days=horizon)


def _days(field):
    return {d["day"]: d for d in field["detail"]["days"]}


# --- REMIT notices ---------------------------------------------------------------------------


def test_a_notice_that_the_terminal_has_no_capacity_closes_its_days_and_names_the_message(
    session,
) -> None:
    _umm(session)
    field = _field(session)
    days = _days(field)
    assert [d for d in days if days[d]["closed"]] == [2, 3]  # 12-20 05:00 .. 12-22 05:00
    umm = days[2]["umm"][0]
    assert (umm["message_id"], umm["version"], umm["publisher"]) == (
        "UMM-1", 1, "Invented Terminal Co",
    )
    assert umm["published_at_utc"] == "2026-12-17T09:00:00+00:00"
    assert (umm["event_start_utc"], umm["event_stop_utc"]) == (
        "2026-12-20T05:00:00+00:00", "2026-12-22T05:00:00+00:00",
    )
    assert "REMIT UMM-1 v1 (Invented Terminal Co" in days[2]["reason"]
    assert field["value"] == [d for d in range(14) if d not in (2, 3)]
    assert field["basis"] == "held" and "REMIT UMMs" in field["source"]


def test_a_partial_reduction_closes_nothing_but_is_listed(session) -> None:
    _umm(session, available_capacity=60.0, unavailable_capacity=40.0)
    field = _field(session)
    assert field["detail"]["closed_days"] == []
    assert [n["message_id"] for n in field["detail"]["notices_not_closing"]] == ["UMM-1"]


def test_text_that_names_a_berth_or_jetty_closes_a_partly_reduced_terminal(session) -> None:
    _umm(session, available_capacity=60.0, unavailable_capacity=40.0,
         remarks="Jetty 2 out of service")
    assert _field(session)["detail"]["closed_days"] == [2, 3]
    _umm(session, message_id="UMM-2", available_capacity=60.0, unavailable_capacity=40.0,
         remarks="a shipper nominated less")  # "shipper" is not a ship
    assert notices.closing_basis(RemitUmmRecord(
        unavailability_type="planned", available_capacity=60.0, unavailable_capacity=40.0,
        technical_capacity=100.0, reason="x", remarks="a shipper nominated less")) is None


def test_only_the_latest_live_published_real_notice_counts(session) -> None:
    _umm(session, "A", 1)
    _umm(session, "A", 2, event_status="dismissed")  # the newest version withdrew it
    _umm(session, "B", 1, event_status="inactive")
    _umm(session, "C", 1, source_system="DEMO")  # a demonstration message
    _umm(session, "D", 1, published_at_utc=AS_OF + timedelta(hours=1))  # not known at as_of
    _umm(session, "E", 1, ingested_at_utc=AS_OF + timedelta(hours=1))  # not received at as_of
    _umm(session, "F", 1, unavailability_type="")  # unspecified type
    _umm(session, "G", 1, asset_type="storage")
    _umm(session, "H", 1, asset_eic="21ZOTHEREIC00001", asset_name="Somewhere else")
    assert _field(session)["detail"]["closed_days"] == []


def test_an_open_ended_notice_runs_to_the_end_of_the_horizon_and_says_so(session) -> None:
    _umm(session, event_stop_utc=None, unavailability_type="unplanned")
    days = _days(_field(session, horizon=6))
    assert [d for d in days if days[d]["closed"]] == [2, 3, 4, 5]
    assert days[5]["umm"][0]["open_ended"] is True and days[5]["umm"][0]["event_stop_utc"] is None


def test_a_reviewed_alias_ties_a_message_to_the_terminals_facility(session, monkeypatch) -> None:
    table = {
        "version": "test",
        "entries": [
            {"match": {"asset_eic": "53ZINVENTED00001"}, "gie_facility_eic": FACILITY,
             "evidence": "invented", "reviewed": "2026-12-01"},
            {"match": {"gie_facility_eic": FACILITY}, "reference_point_key": "LNG-00027",
             "evidence": "invented", "reviewed": "2026-12-01"},
        ],
    }
    monkeypatch.setattr(
        "eurogas_nexus.reference_data.outage_aliases.shipped_aliases",
        lambda: OutageAliases(table),
    )
    monkeypatch.setattr(
        "eurogas_nexus.application.lng_terminal_notices._terminal_codes",
        lambda _s, _t: {EIC, FACILITY},
    )
    _umm(session, asset_eic="53ZINVENTED00001", asset_name="Invented unit")
    assert _field(session)["detail"]["closed_days"] == [2, 3]


# --- the forecast against the terminal's own limits -------------------------------------------


def test_the_forecast_closes_a_day_only_against_the_terminals_own_stated_limit(session) -> None:
    _forecast(session)  # a 32 kn step on day 2
    _rules(session, wind_limit_kn=25.0)
    field = _field(session)
    days = _days(field)
    assert field["detail"]["closed_days"] == [2]
    assert "wind 32 kn above the terminal's 25 kn limit" in days[2]["reason"]
    assert days[2]["closed_by"] == ["forecast_over_terminal_limit"]
    assert field["basis"] == "held" and "kept by hand" in field["source"]
    assert field["detail"]["rules"]["review_status"] == "REVIEWED"
    assert field["detail"]["stated_limits"] == {"wind_kn": 25.0, "wave_hs_m": 2.0}
    assert field["detail"]["attribution"] == "ECMWF Open Data (CC BY 4.0)"
    assert "derived by Eurogas Nexus" in field["detail"]["modification_notice"]
    assert "ECMWF Open Data (CC BY 4.0)" in field["source"]


def test_a_higher_stated_limit_leaves_the_day_open(session) -> None:
    _forecast(session)
    _rules(session, wind_limit_kn=40.0)
    assert _field(session)["detail"]["closed_days"] == []


def test_with_no_stated_limit_the_forecast_is_information_and_closes_nothing(session) -> None:
    _forecast(session)
    _rules(session, wind_limit_kn=None, wave_limit_hs_m=None)
    field = _field(session)
    assert field["basis"] == "missing" and field["value"] is None  # nothing the terminal states
    assert field["detail"]["forecast_information_only"] is True
    assert not field["detail"]["closed_days"]
    assert _days(field)[2]["forecast"]["wind_max_kn"] == pytest.approx(32.0, abs=0.2)
    assert "closes nothing" in field["reason"]


def test_no_rules_no_notice_is_missing_with_the_reason_and_closes_nothing(session) -> None:
    field = _field(session)
    assert field["basis"] == "missing" and field["value"] is None
    assert "Nothing the terminal itself publishes" in field["reason"]
    assert field["detail"]["closed_days"] == []


def test_unreviewed_rules_are_indicative(session) -> None:
    _forecast(session)
    _rules(session, reviewed=False)
    field = _field(session)
    assert field["basis"] == "indicative" and field["detail"]["closed_days"] == [2]
    assert field["detail"]["rules"]["review_status"] == "CANDIDATE"


def test_a_tidal_or_daylight_window_leaves_open_days_labelled(session) -> None:
    _forecast(session)
    _rules(session, window_kind="tidal", tidal_hours_around_high_water=2.0)
    days = _days(_field(session))
    assert days[1]["window"] == "subject to the terminal's tidal window"
    assert days[2]["closed"] is True and days[2]["window"] is None  # closed: no label
    assert days[11]["closed"] is False and days[11]["window"]  # open beyond the forecast too


def test_days_beyond_the_forecast_stay_open_and_are_labelled(session) -> None:
    _forecast(session)
    _rules(session)
    field = _field(session, horizon=14)
    assert field["detail"]["not_forecast_days"] == [10, 11, 12, 13]
    assert {10, 11, 12, 13} <= set(field["value"])


# --- berth turnaround -------------------------------------------------------------------------


def test_berth_turnaround_is_the_reviewed_slot_length_rounded_up(session) -> None:
    _rules(session, slot_days=1.2, tides_per_slot=3)
    field = availability.berth_turnaround_field(session, GATE, as_of=AS_OF)
    assert field["value"] == 2.0 and field["basis"] == "held" and field["unit"] == "days"
    assert field["detail"]["slot_days"] == 1.2 and field["detail"]["tides_per_slot"] == 3
    assert "kept by hand" in field["source"]


def test_berth_turnaround_unreviewed_is_indicative_and_unrecorded_is_missing(session) -> None:
    missing = availability.berth_turnaround_field(session, GATE, as_of=AS_OF)
    assert missing["basis"] == "missing" and missing["value"] is None and missing["reason"]
    _rules(session, reviewed=False, slot_days=2.0)
    field = availability.berth_turnaround_field(session, GATE, as_of=AS_OF)
    assert field["basis"] == "indicative" and field["value"] == 2.0
    only_limits = rules.record_rules(
        session, "other-invented", {"window_kind": "none_stated", "wind_limit_kn": 20.0,
        "document_title": "x", "document_url": "https://example.invalid/x",
        "review_due_on": date(2027, 6, 1)}, actor="a", now_utc=AS_OF - timedelta(days=1),
    )
    assert only_limits["slot_days"] is None
    assert availability.berth_turnaround_field(
        session, "other-invented", as_of=AS_OF)["basis"] == "missing"
