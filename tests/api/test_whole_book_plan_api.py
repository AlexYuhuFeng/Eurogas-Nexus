"""``GET /api/desk/whole-book`` (WB-2): the stored whole-book plan as the desk reads it.

The demo desk, planned once: the route returns the stored run's own figures, shaped for the
screen. Nothing is planned by the read.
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
from eurogas_nexus.application import whole_book_run, whole_book_view
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import OptimizationRunRecord
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)

PUBLIC_TOKEN = "test-public-api-token"
DEMO = Path(__file__).resolve().parents[2] / "scripts" / "demo"
PATH = "/api/desk/whole-book"


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_whole_book_api", DEMO / "seed_demo_desk.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _client(tmp_path, monkeypatch, *, seeded: bool = True):
    url = f"sqlite+pysqlite:///{(tmp_path / 'whole_book.sqlite').as_posix()}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    who = {}
    kept = None
    with Session(engine) as session:
        if seeded:
            # The first of this month: the two weeks the run plans stay inside one month, so
            # what the test reads does not depend on the day it runs.
            now = datetime.now(UTC).replace(day=1, hour=9, minute=42, second=0, microsecond=0)
            _seed_module().seed(session, now, history_days=2)
            session.commit()
            kept = whole_book_run.rerun(
                session, trigger="outage.published outage:demo-umm-1 (+3 more)", now=now
            )
        for name, role in (("trader", "SCHEDULER"), ("viewer", "VIEWER"), ("admin", "ADMIN")):
            row = create_identity_principal(
                session, name=f"wb.{name}", display_name=name, role=role, data_scopes=["*"]
            )
            _key, bearer = create_identity_api_key(
                session, row.principal_id, display_name="t", scopes=["*"]
            )
            who[name] = {"X-Eurogas-Api-Key": PUBLIC_TOKEN, "X-Eurogas-Identity": bearer}
        session.commit()
    return TestClient(create_app()), who, kept, engine


def test_the_plan_in_force_is_read_as_stored(tmp_path, monkeypatch):
    client, who, kept, engine = _client(tmp_path, monkeypatch)
    assert kept["status"] == "recorded"

    body = client.get(PATH, headers=who["trader"])
    assert body.status_code == 200, body.text
    data = body.json()["data"]
    assert data["empty"] is None
    plan = data["plan"]
    with Session(engine) as session:
        run = session.get(OptimizationRunRecord, kept["run_id"])
        stored = run.output_snapshot
    assert plan["run_id"] == kept["run_id"]
    assert plan["trigger"] == {
        "event_type": "outage.published",
        "subject": "outage:demo-umm-1",
        "more": 3,
    }
    assert plan["currency"] == "EUR" and len(plan["days"]) == 14
    assert plan["simulated"] is True and plan["age_seconds"] >= 0
    # Every figure is the stored run's own.
    assert [item["key"] for item in plan["plans"]] == [item["key"] for item in stored["plans"]]
    best, kept_best = plan["plans"][0], stored["plans"][0]
    assert best["rank"] == 1 and best["value"] == kept_best["value"]
    assert [
        {name: value for name, value in step.items() if name != "price_basis"}
        for step in best["actions"]
    ] == [
        {
            name: step[name]
            for name in (
                "kind",
                "where",
                "label",
                "first_day",
                "last_day",
                "mwh_per_day",
                "price_per_mwh",
                "amount",
            )
        }
        for step in kept_best["actions"]
    ]
    # A hub trade says the price it is planned at: the gas day's own for today and tomorrow.
    trades = [step for step in best["actions"] if step["kind"] in ("buy", "sell")]
    assert {step["price_basis"] for step in trades if step["first_day"] == plan["days"][0]} == {
        "gas day"
    }
    # After them, the strip that delivers the gas day (the seeded desk quotes the weekend and
    # the balance of month; it is the 1st, so the whole plan is in this month's balance).
    later = {step["price_basis"] for step in trades if step["first_day"] >= plan["days"][2]}
    assert "balance of month" in later and later <= {"weekend", "balance of month"}
    # The flow on the held route carries its name and that no flow charge is held for it; the
    # same flow on every gas day is one row. Today's is a row of its own: the hours gone
    # keep their share of the scheduled 400 MWh, the hours left take all the capacity held.
    today, flow = best["flows"]
    assert (flow["route"], flow["label"], flow["level"]) == (
        "route:demo-route-ttf-nbp-bbl",
        "TTF -> BBL -> NBP",
        "held",
    )
    assert flow["mwh"] == 660.0 and flow["flow_charge_held"] is False
    assert (flow["day"], flow["last_day"]) == (plan["days"][1], plan["days"][-1])
    assert (today["route"], today["day"], today["last_day"]) == (
        flow["route"],
        plan["days"][0],
        plan["days"][0],
    )
    assert 400.0 < today["mwh"] < 660.0
    outages = {item["restriction_id"]: item for item in plan["restrictions"]}
    assert set(outages) == {"outage:demo-umm-1", "outage:demo-umm-2"}
    haldor = outages["outage:demo-umm-1"]
    assert haldor["label"] == "Haldor field, Norwegian shelf" and haldor["source"] == "REMIT"
    assert haldor["costed"] and haldor["cost"] == stored["restrictions"][0]["cost"]
    assert plan["not_priced"] == len(stored["not_priced"]) > 0
    assert any("flow charge" in text for text in plan["assumptions"])
    # The seeded cargo's slot records no terms: its send-out stays as the cargo plan has it.
    assert any("No slot terms" in text for text in plan["left_out"])
    assert all(item["send_out"] == [] for item in plan["plans"])
    assert all(item["storage"] == [] for item in plan["plans"])
    # No contract of the seeded horizon states a swing: no take is moved.
    assert all(item["takes"] == [] for item in plan["plans"]) and plan["takes_worth"] is None
    # No contract of the seeded desk records terms for ending it early: none is valued.
    assert plan["endings"] == [] and any("No terms for ending" in t for t in plan["left_out"])
    # No paper hedge is recorded on this desk, so nothing is set against the plan.
    assert plan["hedges"] == []
    # A firm delivery with no recorded penalty is settled at cash-out, so none is unknown,
    # and the plan in force leaves nothing to cash-out.
    assert "PENALTY_NOT_RECORDED" not in body.json()["meta"]["warnings"]
    options = {item["key"]: item for item in plan["plans"]}
    assert options["trade"]["imbalances"] == []
    assert {(row["node"], row["side"]) for row in options["held"]["imbalances"]} == {
        ("NBP", "long"),
        ("TTF", "long"),
        ("TTF", "short"),
    }

    # The steps to take now are the stored run's: the gas days that have a schedule, each
    # step with what leaving it out costs and the limit of its own it stands at.
    now, kept_now = plan["now"], stored["now"]
    assert now["days"] == plan["days"][:2] and now["later"] == kept_now["later"] > 0
    assert len(now["steps"]) == len(kept_now["steps"]) > 0
    for step, kept_step in zip(now["steps"], kept_now["steps"], strict=True):
        assert step == {name: kept_step[name] for name in step}
        assert step["costed"] and step["status"] is None and not step["ahead"]
        assert step["last_day"] <= plan["days"][1]
    moved, flow = [step for step in now["steps"] if step["kind"] == "flow"]
    assert (flow["label"], flow["mwh"], flow["scheduled_mwh"]) == (
        "TTF -> BBL -> NBP",
        660.0,
        400.0,
    )
    assert flow["capped_by"] == {"code": "held", "mwh": 660.0} and flow["worth"] > 0
    # Tomorrow's flow is handed in by its day-ahead nomination, today.
    assert flow["by"]["key"] == "nomination"
    assert flow["by"]["at_utc"] == f"{moved['day']}T13:00:00+00:00"
    # Today's moves for the hours left, by the next hourly re-nomination.
    assert (moved["day"], moved["scheduled_mwh"]) == (plan["days"][0], 400.0)
    assert moved["capped_by"] == {"code": "hours_left", "mwh": moved["mwh"]}
    assert 400.0 < moved["mwh"] < 660.0 and moved["by"]["key"] == "cycle"
    assert set(now) == {"days", "steps", "later"}

    # A viewer reads it too (portfolio.read); an administrator has no book access.
    assert client.get(PATH, headers=who["viewer"]).status_code == 200
    assert client.get(PATH, headers=who["admin"]).status_code == 403

    # A run kept before its steps were reads without them: the screen shows the whole plan.
    with Session(engine) as session:
        run = session.get(OptimizationRunRecord, kept["run_id"])
        run.output_snapshot = {
            name: value for name, value in run.output_snapshot.items() if name != "now"
        }
        session.commit()
    older = client.get(PATH, headers=who["trader"]).json()["data"]["plan"]
    assert older["now"] is None and older["plans"] == plan["plans"]


def test_no_stored_run_says_so(tmp_path, monkeypatch):
    client, who, _kept, _engine = _client(tmp_path, monkeypatch, seeded=False)
    body = client.get(PATH, headers=who["trader"])
    assert body.status_code == 200, body.text
    assert body.json()["data"] == {"plan": None, "empty": {"code": "no_plan"}}


def test_a_caller_who_does_not_see_every_book_gets_no_plan(tmp_path, monkeypatch):
    from eurogas_nexus.security import portfolio_scope

    _client_, _who, kept, engine = _client(tmp_path, monkeypatch)
    with Session(engine) as session:
        monkeypatch.setattr(portfolio_scope, "visible_book_ids", lambda _s: {"demo-nl-ttf"})
        assert whole_book_view.plan_view(session) == {
            "plan": None,
            "empty": {"code": "not_in_scope"},
        }
        every = {"demo-nl-ttf", "demo-uk-nbp"}
        monkeypatch.setattr(portfolio_scope, "visible_book_ids", lambda _s: every)
        assert whole_book_view.plan_view(session)["plan"]["run_id"] == kept["run_id"]
