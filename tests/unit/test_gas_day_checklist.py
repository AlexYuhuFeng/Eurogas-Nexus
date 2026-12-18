"""The gas day checklist: statuses as recorded, mismatch, LNG steps, scope, writes, outbox."""

from __future__ import annotations

import importlib.util
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import eurogas_nexus.db.models  # noqa: F401
from eurogas_nexus.application.caller import Caller
from eurogas_nexus.application.gas_day import balance_band, state_within
from eurogas_nexus.application.gas_day_checklist import (
    ChecklistError,
    checklist,
    needs_me_items,
    queue_deadline_notifications,
    record_status,
)
from eurogas_nexus.db.base import Base
from eurogas_nexus.security.identity import AuthenticatedPrincipal

SEED = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "seed_demo_desk.py"
NOW = datetime(2026, 11, 19, 9, tzinfo=UTC)
TODAY, TOMORROW = date(2026, 11, 19), date(2026, 11, 20)


def _caller(name: str) -> Caller:
    return Caller(AuthenticatedPrincipal(
        principal_id=f"p-{name}", name=name, principal_type="USER", role="ANALYST",
        status="ACTIVE", data_scopes=("*",), roles=("ANALYST",),
    ))


@pytest.fixture
def desk(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{tmp_path / 'checklist.sqlite'}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    spec = importlib.util.spec_from_file_location("seed_demo_desk", SEED)
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    with Session(engine) as session:
        seed.seed(session, NOW, history_days=3)
        session.commit()
    return engine


def _items(engine, name, which="today", now=NOW):
    with Session(engine) as session:
        row = checklist(session, _caller(name), now=now)
    day = next(d for d in row["days"] if d["which"] == which)
    return row, {(item["ref"], item["step"]): item for item in day["items"]}


def test_the_balancing_band_reads_rounding_as_balanced():
    band = balance_band(None, 4_044, 4_000)
    assert band["basis"] == "default" and band["pct"] == 2.0 and band["mwh"] == 80.9
    assert state_within(44, band) == "balanced"
    assert state_within(-120, band) == "short"
    held = balance_band({"flat_band_pct": 0.5, "band_set": "Desk v2"}, 4_044, 4_000)
    assert held["basis"] == "assumption" and state_within(44, held) == "long"


def test_statuses_as_recorded_agent_and_mismatch(desk):
    _, items = _items(desk, "demo.trader")
    haldor = items[("contract:demo-haldor-24", "nomination")]
    assert haldor["status"]["status"] == "confirmed" and haldor["status"]["origin"] == "import"
    assert haldor["agent"] == "North Sea nominations agent"
    # One expected quantity (review round 2, T1): the line, what the field can deliver with
    # 52 of 70 out, not the 2,400 contract quantity, and its basis says so (round 3, R2).
    expected = 2_400 * (1 - 52 / 70)
    assert haldor["expected"]["mwh"] == pytest.approx(expected, abs=0.1)
    assert haldor["expected"]["basis"] == "contract_quantity_less_outage"
    # The demo's one deliberate mismatch: the agent nominated 12 % under what is expected,
    # not 12 % under the contract quantity (which read +242 % against the capped line).
    assert haldor["nominated"]["mwh"] == pytest.approx(expected * 0.88, abs=0.2)
    assert haldor["mismatch"]["over_tolerance"] is True
    assert haldor["mismatch"]["pct"] == pytest.approx(-12.0, abs=0.1)
    # Every other line the demo nominated today is within its tolerance (round 3, R2).
    others = [(ref, item["mismatch"]["pct"]) for (ref, step), item in items.items()
              if ref != "contract:demo-haldor-24" and item.get("mismatch")
              and item["mismatch"]["over_tolerance"]]
    assert others == []
    # The Kestrel UK leg is split with the TTF desk: the agent nominates the whole contract, so
    # its quantity is read against the whole line, not this trader's share.
    kestrel_uk = items[("contract:demo-kestrel-uk-6", "nomination")]
    assert kestrel_uk["expected_whole"]["mwh"] == pytest.approx(
        kestrel_uk["expected"]["mwh"] + 200, abs=0.1)
    assert abs(kestrel_uk["mismatch"]["pct"]) < 1
    brae = items[("contract:demo-brae-10", "nomination")]
    assert brae["status"] == {**brae["status"], "status": "sent", "origin": "delivery_record"}
    assert brae["mismatch"]["over_tolerance"] is False
    # The customer's offtake is the customer's to nominate: not on the firm's checklist.
    assert not any("offtake" in ref for ref, _ in items)
    # Only the books the mandate covers: the NL book's own contract is not here.
    assert ("contract:demo-kestrel-18", "nomination") not in items


def test_tomorrows_unsent_nomination_is_due_then_overdue(desk):
    _, items = _items(desk, "demo.trader", "tomorrow", now=TODAY_AT(11))
    brae = items[("contract:demo-brae-10", "nomination")]
    assert brae["status"]["status"] == "to_send" and brae["urgency"] == "due_soon"
    assert brae["deadline"]["at_utc"] == "2026-11-19T13:00:00+00:00"
    assert brae["deadline"]["basis"] == "assumption"
    _, items = _items(desk, "demo.trader", "tomorrow", now=TODAY_AT(14))
    assert items[("contract:demo-brae-10", "nomination")]["urgency"] == "overdue"


def TODAY_AT(hour: int) -> datetime:  # noqa: N802
    return datetime(2026, 11, 19, hour, tzinfo=UTC)


def test_lng_steps_of_the_send_out_day(desk):
    _, items = _items(desk, "demo.nl.trader", "tomorrow")
    steps = {step for ref, step in items if ref.startswith("lng:")}
    assert steps == {"lng_unloading", "lng_send_out", "lng_inventory"}
    send_out = items[("lng:demo-slot-gate-20261120", "lng_send_out")]
    assert send_out["expected"]["mwh"] == 480 and send_out["status"]["status"] == "to_send"
    # In the hub's own unit, with how it is known (the slot's rate: an assumption).
    assert send_out["expected"]["unit"] == "MWh/d" and send_out["expected"]["basis"] == "slot"
    inventory = items[("lng:demo-slot-gate-20261120", "lng_inventory")]
    assert inventory["status"]["status"] == "not_held"  # never invented


def test_an_nbp_send_out_is_expected_in_therms_a_day(desk):
    """Item 18: the send-out step at an NBP terminal is in th/d, never MWh/d."""

    from eurogas_nexus.db.models.lng_positions import RegasSlotRecord
    from eurogas_quant.market.gas_day import gas_day_start_for_date

    with Session(desk) as session:
        session.add(RegasSlotRecord(
            slot_id="slot-thames", terminal_name="Thames terminal", terminal_country="GB",
            terminal_lat=None, terminal_lon=None,
            window_start_utc=gas_day_start_for_date(TOMORROW),
            window_end_utc=gas_day_start_for_date(TOMORROW + timedelta(days=1)),
            send_out_gwh_d=1.0, energy_gwh=1.0, cargo_id=None, book_id="demo-uk-nbp",
            source_system="DEMO_Sim", source_reference="t", updated_at_utc=NOW))
        session.commit()
    _, items = _items(desk, "demo.trader", "tomorrow")
    send_out = items[("lng:slot-thames", "lng_send_out")]
    assert send_out["expected"]["unit"] == "th/d"
    assert send_out["expected"]["mwh"] == 1000.0
    assert send_out["expected"]["value"] == 34121  # 1,000 MWh at 29.3071 kWh a therm


def test_a_status_entered_by_hand_is_labelled_audited_and_scoped(desk):
    from eurogas_nexus.db.models import AuditEventRecord

    with Session(desk) as session:
        result = record_status(
            session, _caller("demo.trader"), gas_day=TOMORROW,
            line_ref="contract:demo-brae-10", step="nomination", status="sent",
            quantity_mwh=10_000, note="sent to the agent by phone", now=NOW)
        session.commit()
        assert result["origin"] == "manual"
        audit = session.query(AuditEventRecord).filter(
            AuditEventRecord.action == "gas_day.status.record").one()
        assert "contract:demo-brae-10" in audit.resource
        with pytest.raises(ChecklistError) as refused:
            record_status(session, _caller("demo.trader"), gas_day=TODAY,
                          line_ref="contract:demo-kestrel-18", step="nomination",
                          status="sent", quantity_mwh=None, note=None, now=NOW)
        assert refused.value.code == "line_not_in_scope"
        with pytest.raises(ChecklistError) as unknown:
            record_status(session, _caller("demo.trader"), gas_day=TODAY,
                          line_ref="contract:demo-brae-10", step="nominate",
                          status="sent", quantity_mwh=None, note=None, now=NOW)
        assert unknown.value.code == "unknown_step"
    _, items = _items(desk, "demo.trader", "tomorrow")
    brae = items[("contract:demo-brae-10", "nomination")]
    assert brae["status"]["origin"] == "manual" and brae["status"]["by"] == "demo.trader"
    # What the desk instructed is its own figure, never taken as the agent's nomination.
    assert brae["instructed"]["mwh"] == 10_000 and brae["nominated"] is None


def test_recording_the_same_status_again_stores_nothing_and_keeps_the_agents_quantity(desk):
    """Items 2 and 3: a doubled or retried record is one event; a status without a quantity
    (a confirmation) keeps the quantity recorded, so the mismatch it shows stays."""

    from eurogas_nexus.db.models import AuditEventRecord, GasDayNominationEventRecord

    def record(session, status, quantity, minutes=0):
        return record_status(session, _caller("demo.trader"), gas_day=TOMORROW,
                             line_ref="contract:demo-brae-10", step="nomination", status=status,
                             quantity_mwh=quantity, note=None,
                             now=NOW + timedelta(minutes=minutes))

    with Session(desk) as session:
        first = record(session, "sent", 900.0)
        again = record(session, "sent", 900.0, minutes=1)
        session.commit()
        assert first["unchanged"] is False and again["unchanged"] is True
        assert again["event_id"] == first["event_id"]
        confirmed = record(session, "confirmed", None, minutes=2)
        session.commit()
        assert confirmed["unchanged"] is False
        events = session.query(GasDayNominationEventRecord).filter(
            GasDayNominationEventRecord.line_ref == "contract:demo-brae-10",
            GasDayNominationEventRecord.gas_day == TOMORROW).all()
        assert sorted((e.status, e.quantity_mwh) for e in events) == [
            ("confirmed", 900.0), ("sent", 900.0)]
        assert session.query(AuditEventRecord).filter(
            AuditEventRecord.action == "gas_day.status.record").count() == 2
    _, items = _items(desk, "demo.trader", "tomorrow", now=NOW + timedelta(minutes=3))
    brae = items[("contract:demo-brae-10", "nomination")]
    assert brae["status"]["status"] == "confirmed" and brae["nominated"]["mwh"] == 900.0
    assert brae["mismatch"]["over_tolerance"] is True


def test_deadlines_feed_what_needs_me_and_the_outbox_once(desk):
    from eurogas_nexus.db.models import NotificationOutboxRecord

    with Session(desk) as session:
        row = checklist(session, _caller("demo.trader"), now=TODAY_AT(11))
    needs = needs_me_items(row)
    assert any(item["step"] == "nomination" and item["urgency"] == "due_soon" for item in needs)
    assert any(item["mismatch"] for item in needs)  # Haldor's 12 % under
    with Session(desk) as session:
        first = queue_deadline_notifications(session, now=TODAY_AT(11))
        again = queue_deadline_notifications(session, now=TODAY_AT(11) + timedelta(minutes=5))
        session.commit()
        assert first >= 1 and again == 0
        rows = session.query(NotificationOutboxRecord).all()
        titles = [row.title for row in rows]
        # Routed to scheduling (M7); an ``alert`` subscription still receives it.
        assert {row.category for row in rows} == {"nomination"}
        assert all(row.body.endswith("If not acted on: Trader.") for row in rows)
    assert any("Brae North" in title for title in titles)


def test_today_carries_the_checklist_as_row_seven(desk):
    from eurogas_nexus.application.desk_today import build_today

    with Session(desk) as session:
        today = build_today(session, _caller("demo.operations"), now=TODAY_AT(11),
                            balance_reader=lambda: None)
    keys = [row["key"] for row in today["rows"]]
    assert keys[5:] == ["gas_day", "checklist"]
    assert today["rows"][6]["populated"] is True
    assert any(item["kind"] == "nomination" for item in today["rows"][4]["items"])


def test_an_unsent_lng_send_out_is_due_at_the_nomination_cut_off_not_the_last_renomination(
        desk):
    # QA-T-08. Tomorrow's send-out is still to send; its deadline is the nomination cut-off
    # (D-1 13:00 UTC, the network-code default), passed or not, as for a contract's
    # nomination: due soon at 11:00, overdue at 14:00, never "36 h left" on the renomination.
    _, items = _items(desk, "demo.nl.trader", "tomorrow", now=TODAY_AT(11))
    send_out = items[("lng:demo-slot-gate-20261120", "lng_send_out")]
    assert send_out["status"]["status"] == "to_send"
    assert send_out["deadline"]["key"] == "nomination"
    assert send_out["deadline"]["at_utc"] == "2026-11-19T13:00:00+00:00"
    assert send_out["urgency"] == "due_soon"
    _, items = _items(desk, "demo.nl.trader", "tomorrow", now=TODAY_AT(14))
    send_out = items[("lng:demo-slot-gate-20261120", "lng_send_out")]
    assert send_out["deadline"]["at_utc"] == "2026-11-19T13:00:00+00:00"
    assert send_out["deadline"]["passed"] is True and send_out["urgency"] == "overdue"
    # Once recorded as sent, the next deadline is the last renomination still ahead.
    with Session(desk) as session:
        record_status(session, _caller("demo.nl.trader"), gas_day=TOMORROW,
                      line_ref=send_out["ref"], step="lng_send_out", status="sent",
                      quantity_mwh=480, note=None, now=TODAY_AT(14))
        session.commit()
    _, items = _items(desk, "demo.nl.trader", "tomorrow", now=TODAY_AT(14))
    send_out = items[("lng:demo-slot-gate-20261120", "lng_send_out")]
    assert send_out["deadline"]["key"] == "last_renomination"
    assert send_out["urgency"] == "open"


def test_a_nomination_row_names_the_outage_at_its_source(desk):
    _, items = _items(desk, "demo.trader")
    haldor = items[("contract:demo-haldor-24", "nomination")]
    assert [(item["source"], item["id"]) for item in haldor["outages"]] == [
        ("REMIT", "demo-umm-1")]
    assert items[("contract:demo-brae-10", "nomination")]["outages"] == []


def test_a_batch_records_each_line_once_with_its_own_audit_row(desk):
    """Review round 2, T3: the gas day is read once; a line already there is unchanged; a line
    outside the caller's books is reported, not lost, and does not stop the others."""

    from eurogas_nexus.application.gas_day_checklist import record_statuses
    from eurogas_nexus.db.models import AuditEventRecord

    lines = [
        {"gas_day": TOMORROW, "line_ref": "contract:demo-brae-10", "step": "nomination",
         "status": "sent", "quantity_mwh": 1000.0, "note": None},
        {"gas_day": TOMORROW, "line_ref": "contract:demo-kestrel-18", "step": "nomination",
         "status": "sent", "quantity_mwh": 1800.0, "note": None},
    ]
    with Session(desk) as session:
        first = record_statuses(session, _caller("demo.trader"), items=lines, now=NOW)
        again = record_statuses(session, _caller("demo.trader"), items=lines[:1],
                                now=NOW + timedelta(minutes=1))
        session.commit()
        assert (first["recorded"], first["refused"]) == (1, 1)
        assert first["lines"][1]["code"] == "line_not_in_scope"
        assert again["unchanged"] == 1 and again["recorded"] == 0
        assert session.query(AuditEventRecord).filter(
            AuditEventRecord.action == "gas_day.status.record").count() == 1


def test_a_recorded_renomination_becomes_the_one_expected_quantity(desk):
    """Review round 2, T1 and T16: the desk's re-nomination is what it now expects to flow:
    the line, the balance and the mismatch test all read it."""

    with Session(desk) as session:
        record_status(session, _caller("demo.trader"), gas_day=TOMORROW,
                      line_ref="contract:demo-brae-10", step="renomination",
                      status="renominated", quantity_mwh=800.0, note="field trip",
                      now=NOW)
        session.commit()
    _, items = _items(desk, "demo.trader", "tomorrow", now=NOW + timedelta(minutes=1))
    brae = items[("contract:demo-brae-10", "renomination")]
    assert brae["expected"]["mwh"] == 800.0 and brae["expected"]["basis"] == "renominated"
    assert brae["status"]["status"] == "renominated"
    assert brae["mismatch"] is None  # the agent has not answered yet


def test_the_server_refuses_what_the_review_step_refuses(desk):
    """Review round 3, R4: a confirmation of a line never recorded as instructed, a terminal
    step on a pipeline contract and a nomination on a customer's offtake are refused with a
    code; a line instructed first can then be confirmed."""

    def record(session, **given):
        body = {"gas_day": TOMORROW, "line_ref": "contract:demo-brae-10", "step": "nomination",
                "status": "confirmed", "quantity_mwh": None, "note": None, "now": NOW}
        body.update(given)
        return record_status(session, _caller("demo.trader"), **body)

    with Session(desk) as session:
        with pytest.raises(ChecklistError) as unsent:
            record(session)
        assert unsent.value.code == "not_instructed"
        with pytest.raises(ChecklistError) as terminal:
            record(session, step="lng_unloading", status="sent")
        assert terminal.value.code == "step_not_for_line"
        with pytest.raises(ChecklistError) as offtake:
            record(session, line_ref=f"schedule:demo-gd-{TOMORROW:%Y%m%d}-uk-offtake",
                   status="sent")
        assert offtake.value.code in {"step_not_for_line", "line_not_in_scope"}
        # Today's Brae North was nominated by the scheduling system: it may be confirmed.
        assert record(session, gas_day=TODAY)["unchanged"] is False
        # Tomorrow's, once recorded as sent, may be confirmed too.
        record(session, status="sent", quantity_mwh=1000.0)
        assert record(session, now=NOW + timedelta(minutes=1))["status"] == "confirmed"


def test_a_batch_reports_a_refused_confirmation_without_stopping_the_others(desk):
    from eurogas_nexus.application.gas_day_checklist import record_statuses

    lines = [
        {"gas_day": TOMORROW, "line_ref": "contract:demo-brae-10", "step": "nomination",
         "status": "confirmed", "quantity_mwh": None, "note": None},
        {"gas_day": TOMORROW, "line_ref": "contract:demo-haldor-24", "step": "nomination",
         "status": "sent", "quantity_mwh": 500.0, "note": None},
        {"gas_day": TOMORROW, "line_ref": "contract:demo-haldor-24", "step": "nomination",
         "status": "sent", "quantity_mwh": 500.0, "note": None},
    ]
    with Session(desk) as session:
        result = record_statuses(session, _caller("demo.trader"), items=lines, now=NOW)
    assert [line["outcome"] for line in result["lines"]] == ["refused", "recorded", "unchanged"]
    assert result["lines"][0]["code"] == "not_instructed"


def test_a_demo_seeded_after_midnight_still_shows_one_mismatch(tmp_path, monkeypatch):
    """Review round 4: seeded between midnight and 06:00 CET, the calendar day is the current
    gas day; the delivery history wrote a random nomination for it, so Haldor read +293 % and
    Kestrel +31 %. The history now ends the day before the current gas day."""

    night = datetime(2026, 11, 20, 0, 30, tzinfo=UTC)  # gas day 19 Nov
    url = f"sqlite+pysqlite:///{tmp_path / 'night.sqlite'}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    spec = importlib.util.spec_from_file_location("seed_demo_desk", SEED)
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    with Session(engine) as session:
        seed.seed(session, night, history_days=3)
        session.commit()
    _, items = _items(engine, "demo.trader", now=night + timedelta(minutes=5))
    over = sorted((ref, round(item["mismatch"]["pct"], 1)) for (ref, _step), item in items.items()
                  if item.get("mismatch") and item["mismatch"]["over_tolerance"])
    assert over == [("contract:demo-haldor-24", -12.0)]
