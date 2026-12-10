"""The whole book re-planned when a constraint changes (WB-1), on the seeded desk.

The run reads every line of today's and tomorrow's gas day, the outages on them, the hubs'
bids and asks and the routes the firm holds or could book, plans them as one network and
keeps the ranked plans. The outbox consumer re-runs it once per batch of changed inputs; a
changed line of the book is an input like an outage is.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import market_event_capture as capture
from eurogas_nexus.application import market_events as outbox
from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    GasDayScheduleLineRecord,
    MarketEventRecord,
    NotificationOutboxRecord,
    OptimizationRunRecord,
    RemitUmmRecord,
    ValuationSnapshotRecord,
)
from eurogas_nexus.optimization.whole_book import optimise

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_whole_book", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def engine(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'desk.sqlite').as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    # The seeded prices are simulated: the firm's worker reads them only with demo marks on.
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "1")
    with Session(engine) as session:
        _seed_module().seed(session, NOW, history_days=5)
        session.commit()
    return engine


def _runs(session) -> list[OptimizationRunRecord]:
    return (
        session.query(OptimizationRunRecord)
        .filter(OptimizationRunRecord.optimization_type == whole_book.OPTIMIZATION_TYPE)
        .order_by(OptimizationRunRecord.created_at_utc)
        .all()
    )


def _told(session) -> list[NotificationOutboxRecord]:
    return (
        session.query(NotificationOutboxRecord)
        .filter(NotificationOutboxRecord.dedupe_key.like("whole_book:%"))
        .order_by(NotificationOutboxRecord.created_at_utc)
        .all()
    )


def _deliver(session, now=NOW, kinds=capture.KINDS) -> dict:
    capture.capture(session, now_utc=now, kinds=kinds)
    session.commit()
    summary = outbox.process(session, whole_book.CONSUMER_NAME, now_utc=now, limit=5000)
    session.commit()
    return summary


def test_the_stored_book_is_read_into_one_network(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
        book = composed.book

    assert book.currency == "EUR"
    assert book.days == (TODAY, TODAY + timedelta(days=1))
    assert composed.books == ("demo-nl-ttf", "demo-uk-nbp")
    today_in = {item.inflow_id: item for item in book.inflows if item.day == TODAY}
    today_out = {item.outflow_id: item for item in book.outflows if item.day == TODAY}
    # A contract under an outage enters at its contract quantity; the outage is a restriction.
    haldor = today_in["contract:demo-haldor-24"]
    assert (haldor.node, haldor.maximum_mwh, haldor.minimum_mwh) == ("NBP", 2400.0, 2400.0)
    assert haldor.priced and haldor.cost_per_mwh == pytest.approx(29.5 * 1.1723, rel=1e-3)
    caps = {
        (item.restriction_id, item.target_id, item.first_day): item.maximum_mwh
        for item in book.restrictions
    }
    assert caps[("outage:demo-umm-1", "contract:demo-haldor-24", TODAY)] == pytest.approx(617.143)
    assert caps[("outage:demo-umm-2", "contract:demo-kestrel-18", TODAY)] == pytest.approx(1395.0)
    assert composed.restriction_sources["outage:demo-umm-1"]["asset"].startswith("Haldor field")
    # A cargo's send-out and a scheduled offtake have no price: taken as scheduled, named.
    assert not today_in["lng:demo-ops-slot-20261117"].priced
    offtake = today_out["schedule:demo-gd-20261117-uk-offtake"]
    assert (offtake.firm_mwh, offtake.priced, offtake.shortfall_cost_per_mwh) == (
        1420.0,
        False,
        None,
    )
    assert any("Teesside industrial offtake: not priced" in text for text in composed.left_out)
    # The scheduled flow on the held route is the plan the run replaces, not a fixed line.
    assert not any("bbl" in key for key in (*today_in, *today_out))
    assert {
        "route": "demo-route-ttf-nbp-bbl",
        "label": "TTF -> BBL -> NBP",
        "day": "2026-11-17",
        "mwh": 400.0,
    } in composed.replaced
    held = [item for item in book.links if item.level == "held" and item.day == TODAY]
    assert [(item.source, item.target, item.capacity_mwh) for item in held] == [
        ("TTF", "NBP", 660.0)
    ]
    assert composed.flow_charge_not_held == ("route:demo-route-ttf-nbp-bbl",)
    bookable = {
        (item.source, item.target): item.cost_per_mwh
        for item in book.links
        if item.level == "capacity" and item.day == TODAY
    }
    assert bookable == {("NBP", "TTF"): pytest.approx(2.7), ("TTF", "NBP"): pytest.approx(2.82)}
    # Each hub is a market at the snapshot's bid and ask, to the depth the quote holds.
    ttf = next(item for item in book.markets if item.node == "TTF" and item.day == TODAY)
    assert (ttf.bid, ttf.ask, ttf.max_buy_mwh) == (38.095, 38.175, 24000.0)
    nbp = next(item for item in book.markets if item.node == "NBP" and item.day == TODAY)
    assert nbp.bid == pytest.approx(33.54 * 1.1723, rel=1e-3) and nbp.bid < nbp.ask


def test_the_plan_covers_the_short_hubs_and_costs_each_outage(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
        title, body = whole_book.message(composed, result, simulated=True)

    assert [plan.key for plan in result.plans] == ["trade", "held"]
    best, nothing_new = result.plans
    assert best.short_mwh == 0 and best.unplaced_mwh == 0
    # Doing nothing new leaves firm gas short today (no penalty recorded, so no amount).
    assert nothing_new.unpenalised_short_mwh == pytest.approx(452.857, abs=0.01)
    bought = [a for a in best.actions if a.kind == "buy" and a.first_day == TODAY]
    assert [(a.where, a.price_per_mwh) for a in bought] == [("TTF", 38.175)]
    costs = {item.restriction_id: item for item in result.restrictions}
    assert set(costs) == {"outage:demo-umm-1", "outage:demo-umm-2"}
    assert all(item.costed and item.cost > 0 for item in costs.values())
    assert costs["outage:demo-umm-1"].cost > costs["outage:demo-umm-2"].cost
    assert "PENALTY_NOT_RECORDED" in result.warnings

    assert title == "Whole book re-planned: Haldor field, Norwegian shelf, Kestrel export line"
    lines = body.splitlines()
    assert lines[0] == "Gas days 17 Nov to 18 Nov. Best plan: hub trades."
    assert "- Buy 710 MWh at TTF, 17 Nov, at 38.175: EUR -27,104" in lines
    assert any(
        line.startswith("Flow on TTF -> BBL -> NBP: 660 MWh on 17 Nov")
        and "no flow charge is held for it" in line
        for line in lines
    )
    assert any(
        line.startswith("Haldor field, Norwegian shelf costs the book EUR -") for line in lines
    )
    assert any(line.startswith("Other complete options: nothing new (") for line in lines)
    assert lines[-2:] == ["Some inputs are simulated.", "Nothing was traded or booked."]


def test_a_changed_input_runs_the_book_once_and_the_trader_is_told_once(engine) -> None:
    with Session(engine) as session:
        first = _deliver(session)
        runs, told = _runs(session), _told(session)
        snapshot = session.get(ValuationSnapshotRecord, runs[0].input_snapshot["snapshot_id"])
        events = (
            session.query(MarketEventRecord)
            .filter(MarketEventRecord.event_type == "book.changed")
            .count()
        )

        # One batch of many events (prices, outages, contracts, the book) is one run.
        assert first["claimed"] > 100 and first["processed"] == first["claimed"]
        assert first["result"]["status"] == "recorded"
        assert first["result"]["change"] == "constraint"
        assert events == 1 and len(runs) == 1 and len(told) == 1
        run = runs[0]
        assert run.decision_context == "RUNTIME_DECISION" and run.human_review_required
        assert run.input_snapshot["trigger"].startswith("outage.published outage:demo-umm-")
        assert run.input_snapshot["books"] == ["demo-nl-ttf", "demo-uk-nbp"]
        assert len(run.input_snapshot["book"]["inflows"]) == 11
        assert run.output_snapshot["plans"][0]["key"] == "trade"
        assert run.output_snapshot["restriction_ids"] == ["outage:demo-umm-1", "outage:demo-umm-2"]
        assert run.output_snapshot["simulated"] is True
        assert snapshot is not None and snapshot.purpose == "whole_book"
        assert run.source_refs[0] == snapshot.snapshot_id
        assert told[0].category == "alert" and told[0].severity == "warning"
        assert told[0].body.endswith("For: Trader. If not acted on: Risk Manager.")

        # The same state again: nothing is published, nothing runs, nobody is told.
        again = _deliver(session, now=NOW + timedelta(minutes=1))
        assert again["claimed"] == 0
        unchanged = whole_book.rerun(session, trigger="manual", now=NOW + timedelta(minutes=2))
        assert unchanged["status"] == "unchanged"
        assert len(_runs(session)) == 1 and len(_told(session)) == 1


def test_a_changed_line_of_the_book_is_a_trigger_like_an_outage(engine) -> None:
    with Session(engine) as session:
        _deliver(session)
        before = _runs(session)[0].output_snapshot["plans"][0]

        # The customer takes more today: no contract, cargo or outage changed.
        line = session.get(GasDayScheduleLineRecord, "demo-gd-20261117-uk-offtake")
        line.quantity_mwh = 2000.0
        session.commit()
        later = NOW + timedelta(minutes=3)
        summary = _deliver(session, now=later, kinds=("book",))
        runs, told = _runs(session), _told(session)

        assert summary["claimed"] == 1
        assert summary["result"]["status"] == "recorded"
        assert (summary["result"]["change"], summary["result"]["decision"]) == ("plan", "notified")
        assert len(runs) == 2 and len(told) == 2
        assert runs[1].input_snapshot["trigger"] == "book.changed book:gas-days"
        after = runs[1].output_snapshot["plans"][0]

        def bought_today(plan) -> float:
            return sum(
                a["mwh_per_day"]
                for a in plan["actions"]
                if a["kind"] == "buy" and a["first_day"] == "2026-11-17"
            )

        sold_before = sum(
            a["mwh_per_day"]
            for a in before["actions"]
            if a["kind"] == "sell" and a["first_day"] == "2026-11-17"
        )
        sold_after = sum(
            a["mwh_per_day"]
            for a in after["actions"]
            if a["kind"] == "sell" and a["first_day"] == "2026-11-17"
        )
        # 580 MWh more to deliver at NBP: less sold there, or more bought.
        assert (bought_today(after) - sold_after) - (bought_today(before) - sold_before) == (
            pytest.approx(580.0, abs=0.01)
        )


def test_an_outage_that_ends_changes_the_constraints_and_is_told(engine) -> None:
    with Session(engine) as session:
        _deliver(session)
        row = session.query(RemitUmmRecord).filter(RemitUmmRecord.message_id == "demo-umm-2").one()
        ended = RemitUmmRecord(
            **{
                column.name: getattr(row, column.name)
                for column in row.__table__.columns
                if column.name
                not in {
                    "record_id",
                    "version",
                    "event_stop_utc",
                    "published_at_utc",
                    "ingested_at_utc",
                }
            },
            record_id="demo-umm-2-v2",
            version=row.version + 1,
            event_stop_utc=NOW - timedelta(days=2),
            published_at_utc=NOW + timedelta(minutes=4),
            ingested_at_utc=NOW + timedelta(minutes=4),
        )
        session.add(ended)
        session.commit()
        summary = _deliver(session, now=NOW + timedelta(minutes=5), kinds=("outages", "book"))
        runs = _runs(session)

        assert summary["result"]["status"] == "recorded"
        assert (summary["result"]["change"], summary["result"]["decision"]) == (
            "constraint",
            "notified",
        )
        assert runs[-1].output_snapshot["restriction_ids"] == ["outage:demo-umm-1"]
        kestrel = next(
            item
            for item in runs[-1].input_snapshot["book"]["inflows"]
            if item["inflow_id"] == "contract:demo-kestrel-18" and item["day"] == "2026-11-17"
        )
        assert kestrel["maximum_mwh"] == 1800.0
        assert len(_told(session)) == 2


def test_a_plan_that_moved_on_prices_alone_waits_out_the_cooldown(engine) -> None:
    with Session(engine) as session:
        first = whole_book.rerun(session, trigger="first", now=NOW)
        session.commit()
        assert first["decision"] == "notified"

        line = session.get(GasDayScheduleLineRecord, "demo-gd-20261117-uk-offtake")
        line.quantity_mwh = 1500.0
        session.commit()
        soon = whole_book.rerun(
            session,
            trigger="price.updated hub:TTF:DA",
            now=NOW + timedelta(minutes=5),
            price_only=True,
        )
        session.commit()
        assert (soon["status"], soon["decision"], soon["notified"]) == (
            "recorded",
            "cooldown",
            False,
        )
        assert len(_told(session)) == 1

        # Still inside the cooldown: the kept plan is not written or told again.
        waiting = whole_book.rerun(
            session,
            trigger="price.updated hub:TTF:DA",
            now=NOW + timedelta(minutes=10),
            price_only=True,
        )
        assert waiting["status"] == "unchanged" and len(_runs(session)) == 2

        # After it, the plan that was never told is told once.
        later = whole_book.rerun(
            session,
            trigger="price.updated hub:TTF:DA",
            now=NOW + whole_book.COOLDOWN + timedelta(minutes=1),
            price_only=True,
        )
        session.commit()
        assert (later["status"], later["decision"], later["notified"]) == (
            "recorded",
            "notified",
            True,
        )
        assert len(_told(session)) == 2
        done = whole_book.rerun(
            session,
            trigger="price.updated hub:TTF:DA",
            now=NOW + whole_book.COOLDOWN + timedelta(minutes=2),
            price_only=True,
        )
        assert done["status"] == "unchanged"


def test_a_firm_delivery_and_a_pipeline_supply_of_a_book_enter_the_run(engine) -> None:
    with Session(engine) as session:
        _seed_module().seed_lng_disruption_case(session, NOW)
        session.commit()
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)

    supply = next(item for item in composed.book.inflows if item.inflow_id == "supply:demo-d1-pipe")
    assert (supply.kind, supply.node, supply.maximum_mwh, supply.priced) == (
        "pipeline",
        "ZTP",
        30000.0,
        False,
    )
    assert "demo-lng-nwe" in composed.books
    assert "North Sea pipeline (ZTP): no cost recorded; taken as scheduled" in composed.left_out
    # ZTP has gas in and nothing out: the best plan sells to the quote's depth there and
    # books capacity to sell the rest at TTF.
    best = result.best
    assert best.key == "trade_and_book" and best.unplaced_mwh == 0
    booked = [a for a in best.actions if a.kind == "book_capacity"]
    assert [(a.where, a.mwh_per_day) for a in booked] == [("capacity:ZTP>TTF", 18000.0)]
    assert {plan.key for plan in result.plans} == {"trade_and_book", "trade", "book", "held"}


def test_an_empty_book_keeps_nothing(tmp_path, monkeypatch) -> None:
    url = f"sqlite+pysqlite:///{(tmp_path / 'empty.sqlite').as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with Session(engine) as session:
        assert whole_book.rerun(session, trigger="first", now=NOW) == {"status": "empty"}
        assert _runs(session) == []


def test_a_whole_book_run_is_read_only_by_a_caller_who_sees_every_book(monkeypatch) -> None:
    from eurogas_nexus.api.routes.public import optimization as routes
    from eurogas_nexus.security import portfolio_scope

    run = SimpleNamespace(
        optimization_type="whole_book", input_snapshot={"books": ["demo-nl-ttf", "demo-uk-nbp"]}
    )
    other = SimpleNamespace(optimization_type="route", input_snapshot={})
    for visible, expected in (
        (None, True),
        ({"demo-nl-ttf", "demo-uk-nbp", "x"}, True),
        ({"demo-nl-ttf"}, False),
        (set(), False),
    ):
        monkeypatch.setattr(portfolio_scope, "visible_book_ids", lambda session, v=visible: v)
        assert routes._whole_book_run_visible(None, run) is expected
        assert routes._whole_book_run_visible(None, other) is True
