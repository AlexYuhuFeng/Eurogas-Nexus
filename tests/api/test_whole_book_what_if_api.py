"""``POST /api/desk/whole-book/what-if`` (WB-10): a what-if on the whole book, over the wire.

The seeded desk at a pinned moment: the route answers what the application module answers,
keeps nothing, and refuses what does not fit the book.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.application import whole_book_what_if as asking
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import NotificationOutboxRecord, OptimizationRunRecord
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)

PUBLIC_TOKEN = "test-public-api-token"
DEMO = Path(__file__).resolve().parents[2] / "scripts" / "demo"
PATH = "/api/desk/whole-book/what-if"
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
HALDOR = "in:contract:demo-haldor-24"
BBL = "link:route:demo-route-ttf-nbp-bbl"


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_what_if_api", DEMO / "seed_demo_desk.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _client(tmp_path, monkeypatch, *, seeded: bool = True, scopes=("*",)):
    url = f"sqlite+pysqlite:///{(tmp_path / 'what_if.sqlite').as_posix()}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    # The route reads the book as of now: the desk is seeded at one moment and read at it.
    monkeypatch.setattr(asking, "_clock", lambda: NOW)
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    who = {}
    with Session(engine) as session:
        if seeded:
            _seed_module().seed(session, NOW, history_days=2)
            session.commit()
        for name, role, seen in (
            ("trader", "SCHEDULER", ["*"]),
            ("viewer", "VIEWER", ["*"]),
            ("admin", "ADMIN", ["*"]),
            ("one_book", "SCHEDULER", list(scopes)),
        ):
            row = create_identity_principal(
                session, name=f"wi.{name}", display_name=name, role=role, data_scopes=seen
            )
            _key, bearer = create_identity_api_key(
                session, row.principal_id, display_name="t", scopes=["*"]
            )
            who[name] = {"X-Eurogas-Api-Key": PUBLIC_TOKEN, "X-Eurogas-Identity": bearer}
        session.commit()
    return TestClient(create_app()), who, engine


def test_the_answer_is_the_modules_own_and_nothing_is_kept(tmp_path, monkeypatch):
    client, who, engine = _client(tmp_path, monkeypatch)

    # With nothing asked: what can be asked.
    body = client.post(PATH, json={}, headers=who["trader"])
    assert body.status_code == 200, body.text
    data = body.json()["data"]
    assert data["what_if"] is None and data["empty"] is None
    assert HALDOR in {row["target"] for row in data["choices"]["lines"]}
    assert BBL in {row["target"] for row in data["choices"]["routes"]}
    assert data["choices"]["fixed"] == ["trades", "capacity", "takes"]

    asked = {
        "changes": [
            {"kind": "cancel", "target": HALDOR, "from_day": "2026-11-19"},
            {
                "kind": "outage",
                "target": BBL,
                "first_day": "2026-11-17",
                "last_day": "2026-11-18",
                "available_pct": 25,
            },
        ],
        "limits": {"hubs": ["NBP", "TTF"], "fixed": ["capacity"]},
    }
    body = client.post(PATH, json=asked, headers=who["trader"])
    assert body.status_code == 200, body.text
    envelope = body.json()
    found = envelope["data"]["what_if"]
    with Session(engine) as session:
        own = asking.what_if(session, now=NOW, changes=asked["changes"], limits=asked["limits"])[
            "what_if"
        ]
        kept = (
            session.query(OptimizationRunRecord).count(),
            session.query(NotificationOutboxRecord).count(),
        )
    assert {k: v for k, v in found.items() if k != "timing"} == {
        k: v for k, v in own.items() if k != "timing"
    }
    assert kept == (0, 0)
    assert found["as_of_utc"] == NOW.isoformat() and found["plan"]["simulated"] is True
    assert [item["kind"] for item in found["asked"]["changes"]] == ["cancel", "outage"]
    assert found["asked"]["changes"][0]["first_day"] == "2026-11-19"
    assert found["asked"]["limits"] == {
        "hubs": ["NBP", "TTF"],
        "books": None,
        "fixed": ["capacity"],
    }
    assert found["impact"]["amount"] < 0 and found["limits_cost"]["amount"] <= 0
    assert envelope["data"]["choices"] == data["choices"]
    assert envelope["meta"]["warnings"][0] == (
        "A what-if: nothing is stored, traded, booked or nominated."
    )
    assert envelope["meta"]["source_references"] == ["runtime-postgresql:desk-whole-book-what-if"]

    # A viewer asks too (portfolio.read); an administrator has no book access.
    assert client.post(PATH, json=asked, headers=who["viewer"]).status_code == 200
    assert client.post(PATH, json=asked, headers=who["admin"]).status_code == 403
    wrong = {"X-Eurogas-Api-Key": "not-the-key"}
    assert client.post(PATH, json=asked, headers=wrong).status_code == 403


def test_what_does_not_fit_the_book_is_refused_with_the_reason(tmp_path, monkeypatch):
    client, who, _engine = _client(tmp_path, monkeypatch)

    def refused(asked):
        body = client.post(PATH, json=asked, headers=who["trader"])
        assert body.status_code == 422, body.text
        return body.json()

    said = refused({"changes": [{"kind": "cancel", "target": "in:contract:nobody"}]})
    assert said["detail"] == {
        "code": "what_if_not_possible",
        "message": "in:contract:nobody is not in the plan's gas days",
    }
    said = refused({"changes": [{"kind": "delay", "target": HALDOR}]})
    assert said["detail"]["code"] == "what_if_not_possible"
    said = refused({"limits": {"hubs": ["JKM"]}})
    assert said["detail"]["code"] == "what_if_not_possible"
    assert "JKM" in said["detail"]["message"]
    # What the request's own shape rules out never reaches the book.
    refused({"changes": [{"kind": "sell", "target": HALDOR}]})
    refused({"changes": [{"kind": "cancel", "target": HALDOR}] * 13})
    refused({"changes": [{"kind": "outage", "target": HALDOR, "available_pct": 120}]})
    refused({"limits": {"fixed": ["storage"]}})
    refused({"changes": [{"kind": "cancel", "target": HALDOR, "price": 1}]})


def test_a_caller_who_does_not_see_every_book_is_told_nothing(tmp_path, monkeypatch):
    client, who, _engine = _client(tmp_path, monkeypatch, scopes=("BOOKS:BOOK:demo-nl-ttf",))

    for asked in ({}, {"changes": [{"kind": "cancel", "target": HALDOR}]}):
        body = client.post(PATH, json=asked, headers=who["one_book"])
        assert body.status_code == 200, body.text
        assert body.json()["data"] == {
            "what_if": None,
            "choices": None,
            "empty": {"code": "not_in_scope"},
        }


def test_an_empty_book_has_nothing_to_ask_about(tmp_path, monkeypatch):
    client, who, _engine = _client(tmp_path, monkeypatch, seeded=False)

    body = client.post(PATH, json={}, headers=who["trader"])
    assert body.status_code == 200, body.text
    assert body.json()["data"] == {"what_if": None, "choices": None, "empty": {"code": "no_book"}}
