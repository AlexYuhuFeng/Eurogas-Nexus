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
    StorageInventoryObservationRecord,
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


STORE = "storage:demo-storage-cegh"


def _schedule_line(session, suffix: str, direction: str, kind: str, label: str, mwh: float):
    session.add(
        GasDayScheduleLineRecord(
            line_id=f"test-{suffix}",
            gas_day=TODAY,
            hub="CEGH",
            book_id="demo-nl-ttf",
            direction=direction,
            kind=kind,
            label=label,
            quantity_mwh=mwh,
            source_system="test",
            source_reference="test",
            simulated=True,
            updated_at_utc=NOW,
        )
    )
    session.commit()


def test_held_storage_with_a_stock_level_is_a_choice_of_the_run(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)

    (store,) = composed.book.stores
    assert (store.store_id, store.node, store.label) == (STORE, "CEGH", "CEGH storage")
    assert (store.opening_mwh, store.minimum_mwh, store.maximum_mwh) == (62000.0, 0.0, 100000.0)
    assert (store.injection_limit_mwh, store.withdrawal_limit_mwh) == (1000.0, 1200.0)
    assert (store.injection_efficiency, store.withdrawal_efficiency) == (0.995, 0.995)
    # The register states its fees in GBP: the run plans them in EUR at the gas day's rate.
    assert store.injection_cost_per_mwh == pytest.approx(0.40 * 1.1723, rel=1e-3)
    # Stock left at the end is worth the hub's price for the first gas day after the plan.
    after = [m for m in composed.book.markets if m.node == "CEGH"]
    assert len(after) == 2 and store.closing_value_per_mwh > max(m.bid for m in after)
    assert store.closing_minimum_mwh == 0.0
    assert (
        "CEGH storage: stock left at the end of the plan is valued at the CEGH month price "
        "for 19 Nov, the middle of bid and ask."
    ) in composed.assumptions
    # The stock is worth more than CEGH pays on either gas day: every plan leaves it alone.
    for plan in result.plans:
        assert all(day.stock == ((STORE, 62000.0),) for day in plan.days)
        assert all(not day.withdrawals and not day.injections for day in plan.days)
    # The schedule's injection at TTF is at a hub with no held facility: a fixed line.
    assert any(
        text.startswith("NL storage: a scheduled storage move at TTF") for text in composed.left_out
    )
    assert composed.storage_scheduled == []


def test_a_delivery_at_the_storage_hub_is_met_from_stock_or_bought(engine) -> None:
    from eurogas_nexus.application import whole_book_view

    with Session(engine) as session:
        _schedule_line(session, "cegh-offtake", "out", "customer_offtake", "Vienna offtake", 800.0)
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
        kept = whole_book.rerun(session, trigger="book.changed book:gas-days", now=NOW)
        session.commit()
        (told,) = _told(session)
        view = whole_book_view.plan_view(session, now=NOW)["plan"]

    plans = {plan.key: plan for plan in result.plans}
    # With nothing new, the delivery is met from the stock: 800 MWh at the hub takes
    # 800 / 0.995 out of it, and costs the fee and the stock's worth.
    held = plans["held"]
    assert held.days[0].withdrawals == ((STORE, 800.0),)
    assert held.days[0].stock == ((STORE, pytest.approx(62000 - 800 / 0.995, abs=1e-3)),)
    assert not any(item.label == "Vienna offtake" for item in held.shortfalls)
    assert held.money.storage == pytest.approx(800 * 0.40 * 1.1723, rel=1e-3)
    # Buying at CEGH is cheaper than drawing stock worth the month's price: the best plan
    # buys and leaves the stock where it was.
    best = result.best
    assert best.key == "trade" and best.days[0].withdrawals == ()
    assert ("buy", "CEGH", 800.0) in [(a.kind, a.where, a.mwh_per_day) for a in best.actions]
    assert kept["status"] == "recorded" and "Buy 800 MWh at CEGH, 17 Nov" in told.body
    # The screen's read lists the withdrawal as a step of the plan that takes it.
    options = {item["key"]: item for item in view["plans"]}
    assert options["trade"]["storage"] == []
    (move,) = options["held"]["storage"]
    assert (move["kind"], move["label"], move["day"]) == ("withdraw", "CEGH storage", "2026-11-17")
    assert (move["mwh"], move["scheduled_mwh"]) == (800.0, 0.0)
    assert move["fee_per_mwh"] == pytest.approx(0.469, abs=1e-3)
    assert move["amount"] == pytest.approx(-800 * 0.469, abs=0.5)


def test_a_scheduled_move_at_the_facility_hub_is_the_plan_the_run_replaces(engine) -> None:
    with Session(engine) as session:
        _schedule_line(
            session, "cegh-withdrawal", "in", "storage_withdrawal", "CEGH withdrawal", 500.0
        )
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
        kept = whole_book.rerun(session, trigger="book.changed book:gas-days", now=NOW)
        session.commit()
        (told,) = _told(session)
        run = whole_book.latest(session)

    assert composed.storage_scheduled == [
        {
            "store": STORE,
            "label": "CEGH storage",
            "day": "2026-11-17",
            "injection_mwh": 0.0,
            "withdrawal_mwh": 500.0,
        }
    ]
    # The scheduled withdrawal is not gas that arrives whatever is decided: the run sets the
    # facility's moves itself, and with nowhere better for the gas it draws none.
    assert not any("cegh-withdrawal" in item.inflow_id for item in composed.book.inflows)
    assert result.best.days[0].withdrawals == ()
    assert "demo-nl-ttf" in composed.books
    assert kept["status"] == "recorded" and run.output_snapshot["idle"] is False
    assert "- No withdrawal from CEGH storage, 17 Nov (500 MWh scheduled)" in told.body
    assert run.input_snapshot["storage_scheduled"] == composed.storage_scheduled


def test_storage_with_no_stock_level_is_named_and_not_planned(engine) -> None:
    with Session(engine) as session:
        session.query(StorageInventoryObservationRecord).delete()
        session.commit()
        composed = whole_book.compose(session, now=NOW)

    assert composed.book.stores == ()
    assert "CEGH storage: held, but no stock level is recorded; not planned" in composed.left_out
    assert not any(item.node == "CEGH" for item in composed.book.markets)


def test_with_no_price_after_the_plan_the_stock_is_kept(engine, monkeypatch) -> None:
    quote = whole_book._Money.quote
    after = TODAY + timedelta(days=2)

    def no_price_after(self, hub, day, side):
        return (None, None, "gas day") if day == after else quote(self, hub, day, side)

    monkeypatch.setattr(whole_book._Money, "quote", no_price_after)
    with Session(engine) as session:
        _schedule_line(session, "cegh-offtake", "out", "customer_offtake", "Vienna offtake", 800.0)
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)

    (store,) = composed.book.stores
    assert (store.closing_value_per_mwh, store.closing_minimum_mwh) == (None, 62000.0)
    assert (
        "CEGH storage: no CEGH price is held for 19 Nov, so the plan leaves at least today's "
        "stock in it."
    ) in composed.assumptions
    # With nothing new the delivery cannot be met from a stock that has to be left as it is.
    held = next(plan for plan in result.plans if plan.key == "held")
    assert [
        (item.label, item.mwh_per_day) for item in held.shortfalls if "Vienna" in item.label
    ] == [("Vienna offtake", 800.0)]
    assert "closing stock CEGH storage" in result.not_priced


TENDER = "contract:demo-tender-skarv"


def _tender_in_force(session, **changes) -> None:
    """The seeded tender (17,000 th/d, swing 13,600 to 20,400, lift at least 90%, NBP
    day-ahead less 0.4 p/th, entry cost 0.15 GBP/MWh) with its period begun."""

    from eurogas_nexus.db.models import UpstreamResourceContractRecord
    from eurogas_nexus.domain.contracts import kinds

    row = session.get(UpstreamResourceContractRecord, "demo-tender-skarv")
    terms = kinds.parse_terms(
        "UPSTREAM_TENDER", {**row.kind_terms, "period_start": "2026-11-01", **changes}
    )
    base = kinds.derive_base_fields("UPSTREAM_TENDER", terms)
    row.kind_terms = kinds.canonical_terms(terms)
    row.gas_year = base["gas_year"]
    row.contract_price_gbp_mwh = base["contract_price_gbp_mwh"]
    session.commit()


def _takes(composed) -> dict[date, tuple]:
    return {
        item.day: (item.minimum_mwh, item.scheduled_mwh, item.maximum_mwh, item.priced)
        for item in composed.book.inflows
        if item.inflow_id == TENDER
    }


def test_a_tender_take_moves_within_its_swing_when_that_pays(engine) -> None:
    from eurogas_nexus.application import whole_book_view
    from eurogas_nexus.security.portfolio_scope import firm_wide_scope

    with Session(engine) as session:
        _tender_in_force(session)
        composed = whole_book.compose(session, now=NOW)
        kept = whole_book.rerun(session, trigger="contract.changed", now=NOW)
        session.commit()
        run = whole_book.latest(session)
        with firm_wide_scope():
            view = whole_book_view.plan_view(session, now=NOW)["plan"]
        body = _told(session)[-1].body

    tomorrow = TODAY + timedelta(days=1)
    # 17,000 th/d is 498.221 MWh/d. Day-ahead nomination: today's take is closed; tomorrow's
    # is a choice from 90% of the daily quantity (the share the firm has to lift) to the most
    # the swing allows.
    assert _takes(composed) == {
        TODAY: (498.221, None, 498.221, False),
        tomorrow: (448.399, 498.221, 597.865, True),
    }
    said = "\n".join(composed.assumptions)
    assert "Skarv West tender: nominated the day before, so today's take stays" in said
    assert "Skarv West tender: the take for 18 Nov is planned between 448 and 598 MWh" in said
    assert "taken no lower than 90% of its daily quantity" in said
    assert "its price follows the NBP day-ahead index, not published yet for 18 Nov" in said
    assert "its entry cost of 0.15 GBP per MWh is counted" in said
    assert not any("daily flexibility" in text for text in composed.left_out)
    # What one more MWh costs: the middle of NBP's bid and ask, less the discount, plus entry.
    line = next(i for i in composed.book.inflows if i.inflow_id == TENDER and i.day == tomorrow)
    nbp = next(m for m in composed.book.markets if m.node == "NBP" and m.day == tomorrow)
    assert nbp.bid < line.cost_per_mwh < nbp.ask
    assert line.cost_per_mwh == pytest.approx((nbp.bid + nbp.ask) / 2 + 0.0158, abs=0.002)
    # It costs more than NBP pays: the best plan takes the least it may and sells less.
    assert kept["status"] == "recorded" and kept["notified"]
    out = run.output_snapshot
    best = next(plan for plan in out["plans"] if plan["rank"] == 1)
    assert dict(best["days"][1]["takes"])[TENDER] == 448.399
    assert out["takes_worth"]["amount"] == pytest.approx(
        (498.221 - 448.399) * (line.cost_per_mwh - nbp.bid), abs=0.02
    )
    assert out["idle"] is False
    assert (
        "- Take 448 MWh under Skarv West tender, 18 Nov "
        "(498 MWh scheduled; its swing allows 448 to 598)\n"
        "  Against leaving every take as scheduled: EUR +3."
    ) in body
    assert view["takes_worth"] == out["takes_worth"]
    (row,) = view["plans"][0]["takes"]
    assert (row["inflow"], row["label"], row["day"]) == (TENDER, "Skarv West tender", "2026-11-18")
    assert (row["mwh"], row["scheduled_mwh"]) == (448.399, 498.221)
    assert (row["minimum_mwh"], row["maximum_mwh"]) == (448.399, 597.865)
    assert row["amount"] == pytest.approx(49.822 * line.cost_per_mwh, abs=0.01)


def test_a_fixed_price_tender_below_the_hub_is_taken_to_its_most(engine) -> None:
    with Session(engine) as session:
        _tender_in_force(
            session,
            price_type="fixed",
            fixed_price=80.0,
            index=None,
            offtake_obligation_pct=None,
            entry_cost_per_mwh=None,
        )
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)

    tomorrow = TODAY + timedelta(days=1)
    # 80 p/th is about EUR 32 per MWh, well below NBP: every extra MWh is sold at the hub.
    assert _takes(composed)[tomorrow] == (398.577, 498.221, 597.865, True)
    line = next(i for i in composed.book.inflows if i.inflow_id == TENDER and i.day == tomorrow)
    assert line.cost_per_mwh == pytest.approx(32.0, abs=0.5)
    assert dict(result.best.days[1].takes)[TENDER] == 597.865
    held = next(plan for plan in result.plans if plan.key == "held")
    # With no hub trade the extra gas has nowhere to go: the take is not raised.
    assert dict(held.days[1].takes)[TENDER] <= 498.221
    assert whole_book._takes_worth(composed, result)["amount"] > 600
    # A moved take is part of what the plan asks of the desk: it is in the plan's digest.
    assert whole_book.plan_digest(result) != whole_book.plan_digest(result, composed.book.inflows)


def test_a_within_day_tender_moves_today_only_for_the_hours_left(engine) -> None:
    with Session(engine) as session:
        _tender_in_force(session, nomination="within_day", offtake_obligation_pct=None)
        composed = whole_book.compose(session, now=NOW)

    # 09:42 UTC on a gas day from 05:00 UTC: 19.3 of its 24 hours are still to come.
    left = (24 - 4.7) / 24
    least, scheduled, most, priced = _takes(composed)[TODAY]
    assert (scheduled, priced) == (498.221, True)
    assert least == pytest.approx(498.221 - (498.221 - 398.577) * left, abs=0.002)
    assert most == pytest.approx(498.221 + (597.865 - 498.221) * left, abs=0.002)
    assert _takes(composed)[TODAY + timedelta(days=1)][:3] == (398.577, 498.221, 597.865)
    assert any(
        text.startswith("Skarv West tender: today's take can move only for the hours")
        for text in composed.assumptions
    )


def test_a_swing_whose_price_cannot_be_read_stays_as_scheduled(engine) -> None:
    with Session(engine) as session:
        # An index the store holds no price of for the gas day.
        _tender_in_force(session, index="PVB day-ahead")
        composed = whole_book.compose(session, now=NOW)

    tomorrow = TODAY + timedelta(days=1)
    assert _takes(composed)[tomorrow] == (498.221, None, 498.221, False)
    assert any(
        text.startswith("Skarv West tender: its swing is not planned (")
        for text in composed.left_out
    )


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
