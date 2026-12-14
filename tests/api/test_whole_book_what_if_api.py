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


CARGO = {
    "kind": "add_cargo",
    "at": "Rotterdam terminal",
    "volume_m3": 9000,
    "arrival_day": "2026-11-18",
    "send_out_mwh_per_day": 20000,
    "price_terms": {
        "schema": "price-terms/v1",
        "basis": "index",
        "unit": "EUR/MWh",
        "index": {"index": "TTF", "product": "pricing_month", "averaging": "pricing_month"},
        "premium": -0.1,
        "pricing_month": "2027-01",
    },
    "book": "demo-nl-ttf",
}


def test_a_cargo_not_in_the_book_is_added_over_the_wire(tmp_path, monkeypatch):
    client, who, engine = _client(tmp_path, monkeypatch)

    body = client.post(PATH, json={}, headers=who["trader"])
    assert body.status_code == 200, body.text
    offered = body.json()["data"]["choices"]["cargo"]
    assert "Rotterdam terminal" in {row["label"] for row in offered["terminals"]}
    assert offered["arrival_day"] == "2026-11-18" and offered["max_cargoes"] == 3

    asked = {"changes": [CARGO, {"kind": "cancel", "target": HALDOR}]}
    body = client.post(PATH, json=asked, headers=who["trader"])
    assert body.status_code == 200, body.text
    found = body.json()["data"]["what_if"]
    with Session(engine) as session:
        own = asking.what_if(session, now=NOW, changes=asked["changes"])["what_if"]
        kept = session.query(OptimizationRunRecord).count()
    assert {k: v for k, v in found.items() if k != "timing"} == {
        k: v for k, v in own.items() if k != "timing"
    }
    assert kept == 0
    added, cancelled = found["asked"]["changes"]
    assert (added["kind"], cancelled["kind"]) == ("add_cargo", "cancel")
    # The server converts the volume and says how: 9,000 m3 at the desk's 6.5 MWh a m3.
    assert added["size"]["energy_mwh"] == 58500.0 and added["size"]["mwh_per_m3"] == 6.5
    assert added["priced"] is True and added["price"]["input_class"] == "simulated"
    assert added["planned"] and found["plan"]["simulated"] is True
    # A viewer may ask; an administrator has no book access.
    assert client.post(PATH, json=asked, headers=who["viewer"]).status_code == 200
    assert client.post(PATH, json=asked, headers=who["admin"]).status_code == 403


def test_an_added_cargo_that_does_not_fit_is_refused_with_the_reason(tmp_path, monkeypatch):
    client, who, _engine = _client(tmp_path, monkeypatch)

    def refused(change, code="what_if_not_possible"):
        body = client.post(PATH, json={"changes": [change]}, headers=who["trader"])
        assert body.status_code == 422, body.text
        detail = body.json()["detail"]
        if code:
            assert detail["code"] == code, detail
        return detail

    said = refused(CARGO | {"at": "Atlantis terminal"})
    assert "no terminal or hub called 'Atlantis terminal'" in said["message"]
    said = refused(CARGO | {"arrival_day": "2027-01-15"})
    assert "outside the plan's gas days" in said["message"]
    said = refused(CARGO | {"send_out_last_day": "2026-11-19"})
    assert "higher send-out rate" in said["message"]
    # What the request's own shape rules out never reaches the book.
    refused(CARGO | {"energy_mwh": 1000}, code=None)
    refused({k: v for k, v in CARGO.items() if k != "volume_m3"}, code=None)
    refused(CARGO | {"volume_m3": 10_000_000}, code=None)
    refused(CARGO | {"colour": "blue"}, code=None)
    refused(CARGO | {"mwh_per_m3": 12}, code=None)
    refused(
        CARGO | {"price_terms": {"basis": "fixed", "unit": "USD/bbl", "fixed_price": 70}}, code=None
    )
    body = client.post(PATH, json={"changes": [CARGO] * 4}, headers=who["trader"])
    assert body.status_code == 422, body.text


def test_a_caller_who_does_not_see_every_book_cannot_add_a_cargo(tmp_path, monkeypatch):
    client, who, _engine = _client(tmp_path, monkeypatch, scopes=("BOOKS:BOOK:demo-nl-ttf",))

    body = client.post(PATH, json={"changes": [CARGO]}, headers=who["one_book"])
    assert body.status_code == 200, body.text
    assert body.json()["data"] == {
        "what_if": None,
        "choices": None,
        "empty": {"code": "not_in_scope"},
    }


def test_the_cargo_choices_carry_a_stable_id_and_the_accepted_price_terms(tmp_path, monkeypatch):
    client, who, _engine = _client(tmp_path, monkeypatch)

    body = client.post(PATH, json={}, headers=who["trader"])
    assert body.status_code == 200, body.text
    offered = body.json()["data"]["choices"]["cargo"]
    assert set(offered) == {
        "terminals", "hubs", "books", "days", "arrival_day", "price", "price_terms",
        "lng_mwh_per_m3", "max_cargoes", "max_window_days",
    }
    for row in offered["terminals"]:
        assert set(row) == {
            "id", "terminal", "label", "hub", "send_out_mwh_per_day", "rate_source",
            "gas_in_kind_pct",
        }
        # The id is never empty and is one ``at`` takes (``terminal`` is the same value).
        assert row["id"] and row["id"] == row["terminal"]
    rotterdam = next(row for row in offered["terminals"] if row["label"] == "Rotterdam terminal")
    assert (rotterdam["id"], rotterdam["hub"]) == ("demo-gate", "TTF")
    # Asked at by its id, the cargo berths at that terminal (not at its hub).
    asked = {"changes": [CARGO | {"at": rotterdam["id"]}]}
    found = client.post(PATH, json=asked, headers=who["trader"]).json()["data"]["what_if"]
    assert found["asked"]["changes"][0]["terminal"] == "demo-gate"
    accepted = offered["price_terms"]
    assert accepted["schema"] == "price-terms/v1" and accepted["refused"] == ["formula"]
    fixed, index = accepted["accepted"]
    assert fixed == {"basis": "fixed", "units": ["EUR/MWh", "GBP/MWh", "GBp/th", "USD/MMBtu"]}
    assert index["basis"] == "index" and "TTF" in index["indexes"]
    assert index["products"] == ["day_ahead", "month_ahead", "pricing_month"]
    assert "pricing_month" in index["averagings"] and index["pricing_month"] is True
    assert offered["price"]["indexes"] == index["indexes"]


def test_a_rate_on_record_that_cannot_send_the_cargo_out_is_not_defaulted(tmp_path, monkeypatch):
    client, who, _engine = _client(tmp_path, monkeypatch)
    offered = client.post(PATH, json={}, headers=who["trader"]).json()["data"]["choices"]["cargo"]
    held = next(r for r in offered["terminals"] if r["label"] == "Rotterdam terminal")
    assert held["send_out_mwh_per_day"] > 0
    # A cargo of the largest size at the rate on record: not sent out in a window a plan holds.
    big = {k: v for k, v in CARGO.items() if k not in {"volume_m3", "send_out_mwh_per_day"}}
    asked = {"changes": [big | {"energy_mwh": 1_900_000}]}
    body = client.post(PATH, json=asked, headers=who["trader"])
    assert body.status_code == 422, body.text
    message = body.json()["detail"]["message"]
    assert "rate on record" in message and "state the send-out rate" in message
    # Stating the rate is what the desk is asked for; then the cargo is asked as stated.
    stated = {"changes": [big | {"energy_mwh": 1_900_000, "send_out_mwh_per_day": 400_000}]}
    assert client.post(PATH, json=stated, headers=who["trader"]).status_code == 200
    # A cargo the rate on record does send out in the plan is still defaulted, as before.
    small = {"changes": [big | {"energy_mwh": 3 * held["send_out_mwh_per_day"]}]}
    assert client.post(PATH, json=small, headers=who["trader"]).status_code == 200
