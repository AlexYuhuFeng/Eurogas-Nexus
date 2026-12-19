"""A terminal's own marine rules: kept by hand, four-eyes reviewed, dated reminder (rules 17-20).

Every terminal, document, URL and figure below is invented; no real terminal's values are
held in the repository (rule 20, and the operators' reuse terms).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import lng_terminal_marine_rules as rules
from eurogas_nexus.application.lng_terminal_tariff_register import TariffRegisterError
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models.observation import AuditEventRecord

NOW = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
TERMINAL = "invented-terminal"


def _body(**over):
    body = {
        "window_kind": "tidal",
        "slot_days": 1.5,
        "tides_per_slot": 3,
        "tidal_hours_around_high_water": 2.0,
        "wind_limit_kn": 30.0,
        "wave_limit_hs_m": 2.5,
        "visibility_limit_m": 1000.0,
        "document_title": "Invented access code (synthetic)",
        "document_url": "https://example.invalid/access-code.pdf",
        "document_issued_on": date(2026, 6, 1),
        "effective_from": date(2026, 7, 1),
        "note": "invented for the test",
        "review_due_on": date(2027, 6, 1),
    }
    body.update(over)
    return body


@pytest.fixture
def session(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'rules.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        yield db


def test_an_entry_is_kept_by_hand_with_its_document_and_starts_unreviewed(session) -> None:
    payload = rules.record_rules(session, TERMINAL, _body(), actor="entered-by", now_utc=NOW)
    assert payload["review_status"] == "CANDIDATE" and payload["entry"] == "kept by hand"
    assert payload["recorded_by"] == "entered-by" and payload["reviewed_by"] is None
    assert payload["document_title"].startswith("Invented") and payload["review_overdue"] is False
    assert (payload["slot_days"], payload["window_kind"]) == (1.5, "tidal")
    audit = session.query(AuditEventRecord).filter_by(action="lng_marine_rules.record").one()
    assert audit.principal == "entered-by" and TERMINAL in audit.detail


def test_a_second_person_reviews_never_the_one_who_entered(session) -> None:
    rule_id = rules.record_rules(session, TERMINAL, _body(), actor="a", now_utc=NOW)["rule_id"]
    with pytest.raises(TariffRegisterError) as refused:
        rules.review_rules(session, rule_id, reviewer="a", now_utc=NOW)
    assert refused.value.code == "four_eyes" and refused.value.status_code == 403
    reviewed = rules.review_rules(session, rule_id, reviewer="b", now_utc=NOW)
    assert reviewed["review_status"] == "REVIEWED" and reviewed["reviewed_by"] == "b"
    assert session.query(AuditEventRecord).filter_by(action="lng_marine_rules.review").count() == 1
    with pytest.raises(TariffRegisterError) as missing:
        rules.review_rules(session, "nope", reviewer="b", now_utc=NOW)
    assert missing.value.status_code == 404


@pytest.mark.parametrize(
    "over",
    [
        {"window_kind": "whenever"},
        {"wind_limit_kn": 400.0},
        {"wave_limit_hs_m": 0.0},
        {"slot_days": "two"},
        {"tides_per_slot": 2.5},
        {"window_kind": "daylight"},  # tidal hours belong to a tidal window only
        {"document_url": "ftp://x"},
        {"document_title": " "},
        {"review_due_on": date(2026, 12, 18)},  # a reminder must lie ahead
        {"review_due_on": date(2029, 1, 1)},  # and not years away
        {"review_due_on": None},
    ],
)
def test_a_value_a_document_cannot_state_is_refused(session, over) -> None:
    with pytest.raises(TariffRegisterError) as refused:
        rules.record_rules(session, TERMINAL, _body(**over), actor="a", now_utc=NOW)
    assert refused.value.status_code == 422
    assert session.query(AuditEventRecord).count() == 0


def test_a_terminal_may_state_no_limit_at_all(session) -> None:
    payload = rules.record_rules(
        session, TERMINAL,
        _body(wind_limit_kn=None, wave_limit_hs_m=None, visibility_limit_m=None,
              window_kind="none_stated", tidal_hours_around_high_water=None),
        actor="a", now_utc=NOW,
    )
    assert payload["wind_limit_kn"] is None and payload["window_kind"] == "none_stated"


def _enter(session, actor, at, **over):
    return rules.record_rules(session, TERMINAL, _body(**over), actor=actor, now_utc=at)["rule_id"]


def test_the_reviewed_entry_in_force_is_read_else_the_newest_candidate(session) -> None:
    first = _enter(session, "a", NOW - timedelta(days=30), wind_limit_kn=30.0)
    rules.review_rules(session, first, reviewer="b", now_utc=NOW - timedelta(days=29))
    candidate = _enter(session, "a", NOW - timedelta(days=2), wind_limit_kn=28.0)
    read = rules.rules_in_force(session, TERMINAL, as_of=NOW)
    assert read.rule_id == first and read.wind_limit_kn == 30.0  # reviewed beats newer candidate
    rules.review_rules(session, candidate, reviewer="b", now_utc=NOW - timedelta(days=1))
    assert rules.rules_in_force(session, TERMINAL, as_of=NOW).rule_id == candidate
    # What was not recorded yet at as_of is not known then.
    assert rules.rules_in_force(session, TERMINAL, as_of=NOW - timedelta(days=10)).rule_id == first
    assert rules.rules_in_force(session, TERMINAL, as_of=NOW - timedelta(days=60)) is None


def test_an_entry_not_yet_effective_is_not_read_and_a_candidate_is_when_nothing_else(
    session,
) -> None:
    _enter(session, "a", NOW - timedelta(days=5), effective_from=date(2027, 1, 1))
    assert rules.rules_in_force(session, TERMINAL, as_of=NOW) is None
    only = _enter(session, "a", NOW - timedelta(days=5), effective_from=date(2026, 12, 1))
    assert rules.rules_in_force(session, TERMINAL, as_of=NOW).rule_id == only


def test_a_rule_under_the_site_applies_to_its_products_and_an_overdue_review_is_flagged(
    session,
) -> None:
    rule_id = _enter(session, "a", NOW - timedelta(days=5))
    assert rules.rules_in_force(session, f"{TERMINAL}:slot-2", as_of=NOW).rule_id == rule_id
    row = rules.rules_in_force(session, TERMINAL, as_of=NOW)
    assert rules.rules_payload(row, today=date(2027, 7, 1))["review_overdue"] is True
    assert rules.rules_payload(row, today=date(2027, 5, 1))["review_overdue"] is False


def test_the_register_view_lists_every_version_newest_first_with_the_reminder(session) -> None:
    _enter(session, "a", NOW - timedelta(days=3))
    _enter(session, "a", NOW - timedelta(days=1))
    view = rules.register_view(session, now_utc=NOW)
    assert len(view["rules"]) == 2
    assert view["rules"][0]["recorded_at_utc"] > view["rules"][1]["recorded_at_utc"]
    assert "never fetches" in view["note"] and "review-due" in view["note"]
