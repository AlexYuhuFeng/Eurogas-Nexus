"""The terminal marine-rules register API: entered by hand, reviewed by a second person, audited.

Every terminal, document and figure below is invented (AGENTS.md rule 20).
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.core.config import Settings
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models.observation import AuditEventRecord
from eurogas_nexus.db.repositories import identity as identity_repository
from eurogas_nexus.security import rate_limit as rate_limit_module

PUBLIC_TOKEN = "test-public-api-token"
BASE = "/api/lng/terminal-marine-rules"
DUE = (date.today() + timedelta(days=200)).isoformat()


def _body(**over):
    body = {
        "window_kind": "tidal",
        "tidal_hours_around_high_water": 2.0,
        "slot_days": 1.5,
        "tides_per_slot": 3,
        "wind_limit_kn": 30.0,
        "document_title": "Invented access code (synthetic)",
        "document_url": "https://example.invalid/code.pdf",
        "review_due_on": DUE,
    }
    body.update(over)
    return body


@pytest.fixture
def client(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'marine.sqlite').as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.setenv("EUROGAS_NEXUS_PUBLIC_API_TOKEN", PUBLIC_TOKEN)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    rate_limit_module._WINDOWS.clear()
    headers = {}
    with Session(engine) as db:
        for name, role in (("viewer", "VIEWER"), ("op1", "OPERATOR"), ("op2", "OPERATOR")):
            row = identity_repository.create_identity_principal(
                db, name=name, display_name=name, role=role, data_scopes=["*"]
            )
            _key, bearer = identity_repository.create_identity_api_key(db, row.principal_id)
            headers[name] = {"X-Eurogas-Api-Key": PUBLIC_TOKEN, "X-Eurogas-Identity": bearer}
        db.commit()
    return TestClient(create_app(Settings(api_profile="release"))), headers, engine


def test_an_operator_enters_a_terminals_rules_and_it_is_a_kept_by_hand_candidate(client):
    http, headers, engine = client
    response = http.put(f"{BASE}/invented-terminal", json=_body(), headers=headers["op1"])
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["review_status"] == "CANDIDATE" and data["entry"] == "kept by hand"
    assert data["recorded_by"] and data["reviewed_by"] is None
    assert data["document_title"].startswith("Invented")
    with Session(engine) as db:
        assert db.query(AuditEventRecord).filter_by(action="lng_marine_rules.record").count() == 1


def test_a_second_operator_reviews_and_the_enterer_cannot(client):
    http, headers, _ = client
    rule_id = http.put(
        f"{BASE}/invented-terminal", json=_body(), headers=headers["op1"]
    ).json()["data"]["rule_id"]
    own = http.post(f"{BASE}/{rule_id}/review", headers=headers["op1"])
    assert own.status_code == 403 and own.json()["detail"]["code"] == "four_eyes"
    reviewed = http.post(f"{BASE}/{rule_id}/review", headers=headers["op2"])
    assert reviewed.status_code == 200, reviewed.text
    data = reviewed.json()["data"]
    assert data["review_status"] == "REVIEWED" and data["reviewed_by"] != data["recorded_by"]
    assert http.post(f"{BASE}/nope/review", headers=headers["op2"]).status_code == 404


def test_the_register_lists_entries_with_the_reminder_and_needs_no_write_permission(client):
    http, headers, _ = client
    http.put(f"{BASE}/invented-terminal", json=_body(), headers=headers["op1"])
    listed = http.get(BASE, headers=headers["viewer"])
    assert listed.status_code == 200, listed.text
    data = listed.json()["data"]
    assert [r["terminal_id"] for r in data["rules"]] == ["invented-terminal"]
    assert data["rules"][0]["review_due_on"] == DUE
    assert "never fetches" in data["note"]


def test_a_viewer_cannot_write_and_a_bad_entry_is_refused(client):
    http, headers, _ = client
    assert http.put(f"{BASE}/t", json=_body(), headers=headers["viewer"]).status_code == 403
    rule_id = http.put(f"{BASE}/t", json=_body(), headers=headers["op1"]).json()["data"]["rule_id"]
    assert http.post(f"{BASE}/{rule_id}/review", headers=headers["viewer"]).status_code == 403
    assert http.put(f"{BASE}/t", json=_body(wind_limit_kn=500), headers=headers["op1"]
                    ).status_code == 422
    assert http.put(f"{BASE}/t", json=_body(window_kind="whenever"), headers=headers["op1"]
                    ).status_code == 422
    assert http.put(f"{BASE}/t", json=_body(review_due_on="2020-01-01"), headers=headers["op1"]
                    ).status_code == 422
    assert http.put(f"{BASE}/t", json=_body(extra="x"), headers=headers["op1"]).status_code == 422
