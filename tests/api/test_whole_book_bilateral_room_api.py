"""``GET /api/desk/whole-book/bilateral-room`` (WB-21): who a hub sale could be dealt with
bilaterally, over the wire.

The seeded desk at a pinned day: the route answers what the application module answers, only
to a caller who may read both the book and the limits, and writes nothing.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.application import whole_book_credit as credit
from eurogas_nexus.application.caller import firm_caller
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import CreditLineRecord
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)

PUBLIC_TOKEN = "test-public-api-token"
DEMO = Path(__file__).resolve().parents[2] / "scripts" / "demo"
PATH = "/api/desk/whole-book/bilateral-room"
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_bilateral_room_api", DEMO / "seed_demo_desk.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _client(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'room.sqlite').as_posix()}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    # The desk is seeded at one moment and its lines are measured as of that day.
    monkeypatch.setattr(credit, "clock", lambda: NOW)
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    who = {}
    with Session(engine) as session:
        _seed_module().seed(session, NOW, history_days=2)
        session.commit()
        # Platform administration alone is not granted commercial data.
        for name, role in (("risk", "REVIEWER"), ("viewer", "VIEWER"), ("admin", "ADMIN")):
            row = create_identity_principal(
                session, name=f"br.{name}", display_name=name, role=role, data_scopes=["*"]
            )
            _key, bearer = create_identity_api_key(
                session, row.principal_id, display_name="t", scopes=["*"]
            )
            who[name] = {"X-Eurogas-Api-Key": PUBLIC_TOKEN, "X-Eurogas-Identity": bearer}
        session.commit()
    return TestClient(create_app()), who, engine


def test_the_answer_is_the_modules_own_and_nothing_is_written(tmp_path, monkeypatch):
    client, who, engine = _client(tmp_path, monkeypatch)
    with Session(engine) as session:
        before = [
            (row.counterparty_id, row.limit_amount, row.updated_at_utc)
            for row in session.query(CreditLineRecord).order_by(CreditLineRecord.counterparty_id)
        ]

    body = client.get(PATH, params={"amount": 15000, "currency": "EUR"}, headers=who["risk"])

    assert body.status_code == 200, body.text
    data = body.json()["data"]
    assert data == credit.bilateral_room(firm_caller(), NOW.date(), amount=15000.0, currency="EUR")
    assert [row["counterparty_id"] for row in data["counterparties"]]
    assert all(row["room_after"] is not None for row in data["counterparties"])
    with Session(engine) as session:
        after = [
            (row.counterparty_id, row.limit_amount, row.updated_at_utc)
            for row in session.query(CreditLineRecord).order_by(CreditLineRecord.counterparty_id)
        ]
    assert after == before


def test_only_a_caller_who_reads_the_book_and_the_limits_is_answered(tmp_path, monkeypatch):
    client, who, _engine = _client(tmp_path, monkeypatch)
    asked = {"amount": 15000, "currency": "EUR"}

    assert client.get(PATH, params=asked, headers=who["risk"]).status_code == 200
    refused = client.get(PATH, params=asked, headers=who["viewer"])
    assert refused.status_code == 403
    assert refused.json()["detail"]["permission"] == "risk.limits.read"
    assert client.get(PATH, params=asked, headers=who["admin"]).status_code == 403


@pytest.mark.parametrize(
    "asked",
    (
        {"currency": "EUR"},
        {"amount": 15000},
        {"amount": 0, "currency": "EUR"},
        {"amount": -5, "currency": "EUR"},
        {"amount": 15000, "currency": "eur"},
        {"amount": 15000, "currency": "EURO"},
        {"amount": "nan", "currency": "EUR"},
    ),
)
def test_a_sale_that_is_not_a_worth_in_a_currency_is_refused(tmp_path, monkeypatch, asked):
    client, who, _engine = _client(tmp_path, monkeypatch)

    assert client.get(PATH, params=asked, headers=who["risk"]).status_code == 422
