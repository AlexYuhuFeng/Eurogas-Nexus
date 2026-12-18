"""The whole book re-planned when a constraint changes (WB-1), on the seeded desk.

The run reads every line of the two weeks of gas days from today's, the outages on them, the
hubs' bids and asks and the routes the firm holds or could book, plans them as one network
and keeps the ranked plans. The outbox consumer re-runs it once per batch of changed inputs; a
changed line of the book is an input like an outage is.
"""

from __future__ import annotations

import importlib.util
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import market_event_capture as capture
from eurogas_nexus.application import market_events as outbox
from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.application import whole_book_steps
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
from eurogas_quant.optimization.whole_book import optimise
from tests.integration.whole_book_pricing import month_priced  # noqa: F401
from tests.support.whole_book_patch import replace_in_run

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)
DAYS = tuple(TODAY + timedelta(days=offset) for offset in range(14))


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
    assert book.days == DAYS and whole_book.HORIZON_DAYS == 14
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
    # 2026-12-14: the seeded quotes state TTF's prompt tradable depth (150 GWh/d), not the clip.
    ttf = next(item for item in book.markets if item.node == "TTF" and item.day == TODAY)
    assert (ttf.bid, ttf.ask, ttf.max_buy_mwh) == (38.095, 38.175, 150000.0)
    nbp = next(item for item in book.markets if item.node == "NBP" and item.day == TODAY)
    assert nbp.bid == pytest.approx(33.54 * 1.1723, rel=1e-3) and nbp.bid < nbp.ask


@pytest.mark.usefixtures("month_priced")
def test_the_plan_covers_the_short_hubs_and_costs_each_outage(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
        title, body = whole_book.message(composed, result, simulated=True)

    assert [plan.key for plan in result.plans] == ["trade", "held"]
    best, nothing_new = result.plans
    assert best.short_mwh == 0 and best.unplaced_mwh == 0
    # Doing nothing new leaves firm gas uncovered today. No penalty is recorded for it, so it
    # is delivered and settled at cash-out: TTF's price of the day plus the approved premium.
    assert nothing_new.unpenalised_short_mwh == 0
    (uncovered,) = [item for item in nothing_new.imbalances if item.side == "short"]
    assert (uncovered.node, uncovered.first_day, uncovered.last_day) == ("TTF", TODAY, TODAY)
    assert uncovered.mwh_per_day == pytest.approx(435.315, abs=0.01)
    assert uncovered.price_per_mwh == pytest.approx((38.095 + 38.175) / 2 + 1.8, abs=1e-6)
    # The gas no line takes is paid the price of the day less the approved discount.
    assert nothing_new.unplaced_mwh == 0 and nothing_new.imbalance_long_mwh > 60000
    assert best.imbalances == ()
    bought = [a for a in best.actions if a.kind == "buy" and a.first_day == TODAY]
    # TTF is bought to cover the short; CEGH is bought to fill the store (see the storage test).
    assert [(a.where, a.price_per_mwh) for a in bought] == [("CEGH", 40.985), ("TTF", 38.175)]
    costs = {item.restriction_id: item for item in result.restrictions}
    assert set(costs) == {"outage:demo-umm-1", "outage:demo-umm-2"}
    assert all(item.costed and item.cost > 0 for item in costs.values())
    assert costs["outage:demo-umm-1"].cost > costs["outage:demo-umm-2"].cost
    # Every firm delivery with no recorded penalty has a cash-out price: nothing is unknown.
    assert "PENALTY_NOT_RECORDED" not in result.warnings

    assert title == "Whole book re-planned: Haldor field, Norwegian shelf, Kestrel export line"
    lines = body.splitlines()
    assert lines[0] == "Gas days 17 Nov to 30 Nov. Best plan: hub trades."
    assert "- Buy 634 MWh at TTF, 17 Nov, at 38.175: EUR -24,209" in lines
    assert lines[1] == "To do now, for 17 Nov to 18 Nov:"
    # A held route flowed off its schedule is a nomination to change. Today's keeps the 7
    # hours of its schedule that have flowed and moves for the 17 a re-nomination still
    # changes; tomorrow's takes all the capacity held.
    assert (
        "- Flow 584 MWh on TTF -> BBL -> NBP, 17 Nov (400 MWh scheduled; "
        "no flow charge is held for it, so none is counted); "
        "capped by the hours left in the gas day"
    ) in lines
    assert (
        "- Flow 660 MWh on TTF -> BBL -> NBP, 18 Nov (400 MWh scheduled; "
        "no flow charge is held for it, so none is counted); capped by all the capacity held"
    ) in lines
    # The steps of later gas days are counted, not listed: nothing about them is to do yet.
    assert not any("Nov to 30 Nov" in line for line in lines[1:])
    assert (
        "Later gas days: 8 more steps in the plan (hub trades and nominations), none to act on yet."
    ) in lines
    # Doing nothing new leaves gas to cash-out on both sides: the comparison says how much.
    against = next(line for line in lines if line.startswith("Against doing nothing new: EUR +"))
    assert against.endswith(", 68,146 MWh less left to cash-out.")
    assert not any(line.startswith("Left to cash-out") for line in lines)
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
        inflows = run.input_snapshot["book"]["inflows"]
        assert {item["day"] for item in inflows} == {day.isoformat() for day in DAYS}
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


@pytest.mark.usefixtures("month_priced")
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
        # The second notice says what changed against the first, not the whole plan again:
        # the step that is new, how many stand, and the step the plan no longer asks for.
        lines = told[1].body.splitlines()
        assert lines[1:7] == [
            "To do now, for 17 Nov to 18 Nov, new or changed since the last plan:",
            # Left out, the 381 MWh is settled at cash-out: the premium over the hub's ask.
            "- Buy 381 MWh at NBP, 17 Nov, at 39.426: EUR -15,027; left out, the plan is "
            "EUR 650 worse",
            "As in the last plan: 9 more steps to do now.",
            "No longer in the plan:",
            "- Sell 199 MWh at NBP, 17 Nov, at 39.318: EUR +7,818",
            "Later gas days: 8 more steps in the plan (hub trades and nominations), none to "
            "act on yet.",
        ]
        kept = runs[1].output_snapshot["now"]
        assert [(row["kind"], row["where"]) for row in kept["steps"] if row["status"] == "new"] == [
            ("buy", "NBP")
        ]
        assert {row["status"] for row in kept["steps"]} == {"new", "same"}
        assert [(row["kind"], row["where"], row["mwh"]) for row in kept["gone"]] == [
            ("sell", "NBP", 198.852)
        ]
        # The first plan had none before it: nothing is marked and nothing is gone.
        first = runs[0].output_snapshot["now"]
        assert {row["status"] for row in first["steps"]} == {None} and first["gone"] == []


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


@pytest.mark.usefixtures("month_priced")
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
    # 2026-12-14: a spot flow of 68,000 more today and tomorrow puts ZTP above its stated depth.
    spot = [i for i in composed.book.inflows if i.inflow_id == "supply:demo-d1-pipe-prompt"]
    assert [(i.node, i.day, i.maximum_mwh) for i in spot] == [
        ("ZTP", TODAY, 68000.0), ("ZTP", DAYS[1], 68000.0)
    ]
    assert "North Sea pipeline (ZTP): no cost recorded; taken as scheduled" in composed.left_out
    # ZTP has gas in and nothing out: the best plan sells to the quote's depth there and
    # books capacity to sell the rest where it nets most, at PEG to its depth and then at TTF.
    # (PEG is a hub of the book because a cargo lands there later in the two weeks.)
    best = result.best
    assert best.key == "trade_and_book" and best.unplaced_mwh == 0
    booked = [a for a in best.actions if a.where.startswith("capacity:")]
    assert [(a.where, a.mwh_per_day, a.first_day, a.last_day) for a in booked] == [
        # 2026-12-14: ZTP and PEG to their stated depth (40 GWh/d each), the rest to TTF.
        ("capacity:ZTP>PEG", 40000.0, TODAY, DAYS[1]),
        ("capacity:ZTP>TTF", 18000.0, TODAY, DAYS[1]),
    ]
    assert {plan.key for plan in result.plans} == {"trade_and_book", "trade", "book", "held"}


STORE = "storage:demo-storage-cegh"
# At 09:42 UTC a re-nomination moves the flow from 12:00: 17 of the gas day's 24 hours. The
# store takes its daily rate for those hours today, and all of it on the 13 gas days after.
TODAY_FILL = round(1000.0 * 17 / 24, 3)
FILLED = 13 * 1000.0 + TODAY_FILL


def _schedule_line(
    session,
    suffix: str,
    direction: str,
    kind: str,
    label: str,
    mwh: float,
    *,
    day: date = TODAY,
    hub: str = "CEGH",
):
    session.add(
        GasDayScheduleLineRecord(
            line_id=f"test-{suffix}",
            gas_day=day,
            hub=hub,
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
    # Stock left at the end is worth the hub's price for the first gas day after the plan:
    # here December's, above what CEGH asks on any gas day of the plan.
    cegh = [m for m in composed.book.markets if m.node == "CEGH"]
    assert len(cegh) == 14 and store.closing_value_per_mwh > max(m.ask for m in cegh)
    assert store.closing_minimum_mwh == 0.0
    assert (
        "CEGH storage: stock left at the end of the plan is valued at the CEGH month price "
        "for 01 Dec, the middle of bid and ask."
    ) in composed.assumptions
    plans = {plan.key: plan for plan in result.plans}
    # With nothing new the stock is worth more than CEGH pays: it is left alone.
    assert all(day.stock == ((STORE, 62000.0),) for day in plans["held"].days)
    assert all(not day.withdrawals and not day.injections for day in plans["held"].days)
    # December's price pays for the fee and the gas lost on the way in: the plan that trades
    # buys at CEGH and injects all the facility takes, every gas day. Today that is its
    # daily rate for the 17 hours a re-nomination handed in now still changes.
    best = result.best
    assert best.key == "trade"
    assert best.days[0].injections == ((STORE, TODAY_FILL),) and not best.days[0].withdrawals
    assert all(
        day.injections == ((STORE, 1000.0),) and not day.withdrawals for day in best.days[1:]
    )
    assert best.days[-1].stock == ((STORE, pytest.approx(62000 + FILLED * 0.995, abs=1e-3)),)
    # The schedule's injection at TTF is at a hub with no held facility: a fixed line.
    assert any(
        text.startswith("NL storage: a scheduled storage move at TTF") for text in composed.left_out
    )
    assert composed.storage_scheduled == []


def test_a_delivery_at_the_storage_hub_is_met_from_stock_or_bought(engine, monkeypatch) -> None:
    from eurogas_nexus.application import whole_book_view

    with Session(engine) as session:
        _schedule_line(session, "cegh-offtake", "out", "customer_offtake", "Vienna offtake", 800.0)
        settled = optimise(whole_book.compose(session, now=NOW).book)
        # From here the book is read with no cash-out price held for any hub.
        replace_in_run(monkeypatch, "_cash_out", lambda *_args: ([], []))
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
        kept = whole_book.rerun(session, trigger="book.changed book:gas-days", now=NOW)
        session.commit()
        (told,) = _told(session)
        view = whole_book_view.plan_view(session, now=NOW)["plan"]

    # With a cash-out price and nothing new, the delivery is left to cash-out: CEGH's price
    # of the day plus the approved premium is less than drawing stock worth December's price.
    nothing_new = next(plan for plan in settled.plans if plan.key == "held")
    left = [item for item in nothing_new.imbalances if item.node == "CEGH"]
    assert [(item.side, item.first_day, item.mwh_per_day) for item in left] == [
        ("short", TODAY, 800.0)
    ]
    assert left[0].price_per_mwh == pytest.approx((40.755 + 40.985) / 2 + 1.8, abs=1e-6)
    assert nothing_new.days[0].withdrawals == ()
    assert settled.best.key == "trade" and settled.best.imbalances == ()

    plans = {plan.key: plan for plan in result.plans}
    # With no cash-out price and nothing new, the delivery is met from the stock: 800 MWh at
    # the hub takes 800 / 0.995 out of it, and costs the fee and the stock's worth.
    held = plans["held"]
    assert held.days[0].withdrawals == ((STORE, 800.0),)
    assert held.days[0].stock == ((STORE, pytest.approx(62000 - 800 / 0.995, abs=1e-3)),)
    assert not any(item.label == "Vienna offtake" for item in held.shortfalls)
    assert held.money.storage == pytest.approx(800 * 0.40 * 1.1723, rel=1e-3)
    # Buying at CEGH is cheaper than drawing stock worth December's price: the best plan
    # buys the delivery (and what it injects in the hours left today) and draws nothing.
    best = result.best
    assert best.key == "trade" and best.days[0].withdrawals == ()
    assert ("buy", "CEGH", 800.0 + TODAY_FILL) in [
        (a.kind, a.where, a.mwh_per_day) for a in best.actions
    ]
    assert kept["status"] == "recorded" and "Buy 1,508 MWh at CEGH, 17 Nov" in told.body
    assert (
        "- Inject 708 MWh into CEGH storage, 17 Nov (none scheduled); capped by "
        "the hours left in the gas day"
    ) in told.body
    assert (
        "- Inject 1,000 MWh into CEGH storage, 18 Nov (none scheduled); capped by "
        "the facility's daily rate"
    ) in told.body
    # The screen's read lists a store's move once for the gas days it is the same on.
    options = {item["key"]: item for item in view["plans"]}
    today, fill = options["trade"]["storage"]
    assert (today["kind"], today["day"], today["last_day"]) == (
        "inject",
        "2026-11-17",
        "2026-11-17",
    )
    assert (today["mwh"], today["scheduled_mwh"]) == (TODAY_FILL, 0.0)
    assert (fill["kind"], fill["day"], fill["last_day"]) == ("inject", "2026-11-18", "2026-11-30")
    assert (fill["mwh"], fill["scheduled_mwh"]) == (1000.0, 0.0)
    assert fill["amount"] == pytest.approx(-13 * 1000 * 0.469, abs=7)
    assert fill["stock_mwh"] == pytest.approx(62000 + FILLED * 0.995, abs=1e-3)
    # The withdrawal is a step of the plan that takes it.
    (move,) = options["held"]["storage"]
    assert (move["kind"], move["label"], move["day"]) == ("withdraw", "CEGH storage", "2026-11-17")
    assert move["last_day"] == "2026-11-17"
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
    # facility's moves itself, and with nowhere better for the gas it draws no more than
    # the 7 hours of the schedule that have already flowed.
    assert not any("cegh-withdrawal" in item.inflow_id for item in composed.book.inflows)
    assert result.best.days[0].withdrawals == ((STORE, round(500.0 * 7 / 24, 3)),)
    assert "demo-nl-ttf" in composed.books
    assert kept["status"] == "recorded" and run.output_snapshot["idle"] is False
    assert (
        "- Withdraw 146 MWh from CEGH storage, 17 Nov (500 MWh scheduled); capped by the "
        "hours left in the gas day"
    ) in told.body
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
    after = TODAY + timedelta(days=whole_book.HORIZON_DAYS)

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
        "CEGH storage: no CEGH price is held for 01 Dec, so the plan leaves at least today's "
        "stock in it."
    ) in composed.assumptions
    # With nothing new the delivery cannot be met from a stock that has to be left as it is:
    # it is left to cash-out at CEGH.
    held = next(plan for plan in result.plans if plan.key == "held")
    assert not any("Vienna" in item.label for item in held.shortfalls)
    assert [
        (item.side, item.first_day, item.mwh_per_day)
        for item in held.imbalances
        if item.node == "CEGH"
    ] == [("short", TODAY, 800.0)]
    assert "closing stock CEGH storage" in result.not_priced


def _sold(plan: dict, hub: str, day: date) -> float:
    """MWh a stored plan sells at a hub on one gas day."""

    return sum(
        a["mwh_per_day"]
        for a in plan["actions"]
        if a["kind"] == "sell"
        and a["where"] == hub
        and a["first_day"] <= day.isoformat() <= a["last_day"]
    )


def test_an_outage_notified_for_next_week_changes_the_plan_when_it_is_published(engine) -> None:
    next_week = (DAYS[7], DAYS[8])
    with Session(engine) as session:
        _deliver(session)
        before = _runs(session)[0].output_snapshot["plans"][0]
        row = session.query(RemitUmmRecord).filter(RemitUmmRecord.message_id == "demo-umm-2").one()
        session.add(
            RemitUmmRecord(
                **{
                    column.name: getattr(row, column.name)
                    for column in row.__table__.columns
                    if column.name
                    not in {
                        "record_id",
                        "message_id",
                        "event_start_utc",
                        "event_stop_utc",
                        "published_at_utc",
                        "ingested_at_utc",
                    }
                },
                record_id="demo-umm-3:1",
                message_id="demo-umm-3",
                # The Kestrel line again, for the two gas days from 24 Nov 05:00 UTC.
                event_start_utc=datetime(2026, 11, 24, 5, tzinfo=UTC),
                event_stop_utc=datetime(2026, 11, 26, 5, tzinfo=UTC),
                published_at_utc=NOW + timedelta(minutes=4),
                ingested_at_utc=NOW + timedelta(minutes=4),
            )
        )
        session.commit()
        summary = _deliver(session, now=NOW + timedelta(minutes=5), kinds=("outages", "book"))
        run = _runs(session)[-1]

    assert summary["result"]["status"] == "recorded"
    assert (summary["result"]["change"], summary["result"]["decision"]) == (
        "constraint",
        "notified",
    )
    out = run.output_snapshot
    assert out["restriction_ids"] == ["outage:demo-umm-1", "outage:demo-umm-2", "outage:demo-umm-3"]
    caps = {
        (item["target_id"], item["first_day"]): item["maximum_mwh"]
        for item in run.input_snapshot["book"]["restrictions"]
        if item["restriction_id"] == "outage:demo-umm-3"
    }
    assert caps == {
        ("contract:demo-kestrel-18", "2026-11-24"): 1395.0,
        ("contract:demo-kestrel-18", "2026-11-25"): 1395.0,
        ("contract:demo-kestrel-uk-6", "2026-11-24"): 465.0,
        ("contract:demo-kestrel-uk-6", "2026-11-25"): 465.0,
    }
    # 540 MWh a day less arrives at TTF on those two gas days: the plan sells that much less.
    after = out["plans"][0]
    for day in next_week:
        assert _sold(before, "TTF", day) - _sold(after, "TTF", day) == pytest.approx(540.0)
    assert _sold(before, "TTF", DAYS[6]) == _sold(after, "TTF", DAYS[6])
    cost = next(i for i in out["restrictions"] if i["restriction_id"] == "outage:demo-umm-3")
    assert cost["costed"] and cost["cost"] > 0


def test_a_line_that_changes_after_tomorrow_is_a_trigger_too(engine) -> None:
    day = DAYS[6]
    with Session(engine) as session:
        _deliver(session)
        before = _runs(session)[0].output_snapshot["plans"][0]
        # A customer is to take 500 MWh at NBP six gas days from now.
        _schedule_line(
            session,
            "nbp-later",
            "out",
            "customer_offtake",
            "Later offtake",
            500.0,
            day=day,
            hub="NBP",
        )
        summary = _deliver(session, now=NOW + timedelta(minutes=3), kinds=("book",))
        runs = _runs(session)

    assert summary["claimed"] == 1 and summary["result"]["status"] == "recorded"
    assert (summary["result"]["change"], summary["result"]["decision"]) == ("plan", "notified")
    after = runs[1].output_snapshot["plans"][0]
    assert _sold(before, "NBP", day) - _sold(after, "NBP", day) == pytest.approx(500.0)
    assert _sold(before, "NBP", DAYS[5]) == _sold(after, "NBP", DAYS[5])


def test_what_holds_on_several_gas_days_is_said_once(engine, monkeypatch) -> None:
    quote = whole_book._Money.quote
    gone = set(DAYS[3:6])

    def no_ttf_price(self, hub, day, side):
        if hub == "TTF" and day in gone:
            return None, None, "gas day"
        return quote(self, hub, day, side)

    monkeypatch.setattr(whole_book._Money, "quote", no_ttf_price)
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)

    assert not any(m.node == "TTF" and m.day in gone for m in composed.book.markets)
    assert "TTF: no bid and ask held for 20 Nov to 22 Nov; no trade planned" in composed.left_out
    # The gas days after tomorrow have no schedule: the run says what it plans them from.
    assert any(
        text.startswith("Gas days from 19 Nov have no schedule yet")
        for text in composed.assumptions
    )
    # A later gas day is priced from the strip the seeded desk quotes that delivers it.
    assert (
        "A gas day with no price of its own is planned at the price of the shortest product "
        "quoted that delivers it (the weekend, else the balance of the month), one price for "
        "each of its gas days."
    ) in composed.assumptions
    assert composed.market_basis["NBP:2026-11-18"] == "gas day"
    assert composed.market_basis["NBP:2026-11-19"] == "balance of month"
    assert composed.market_basis["NBP:2026-11-21"] == "weekend"


@pytest.mark.usefixtures("month_priced")
def test_the_steps_to_take_now_are_costed_and_kept_with_the_run(engine) -> None:
    with Session(engine) as session:
        _deliver(session)
        (run,) = _runs(session)
        composed = whole_book.compose(session, now=NOW)
    result = optimise(composed.book)
    best = result.best
    now = run.output_snapshot["now"]

    assert now["days"] == ["2026-11-17", "2026-11-18"] and now["later"] == 8
    steps = {(row["kind"], row["where"], row["day"]): row for row in now["steps"]}
    assert list(steps) == [
        ("buy", "CEGH", "2026-11-17"),
        ("buy", "TTF", "2026-11-17"),
        ("buy", "CEGH", "2026-11-18"),
        ("buy", "TTF", "2026-11-18"),
        ("sell", "NBP", "2026-11-17"),
        ("sell", "NBP", "2026-11-18"),
        ("flow", "route:demo-route-ttf-nbp-bbl", "2026-11-17"),
        ("flow", "route:demo-route-ttf-nbp-bbl", "2026-11-18"),
        ("inject", STORE, "2026-11-17"),
        ("inject", STORE, "2026-11-18"),
    ]
    assert all(row["costed"] and not row["needed"] and not row["ahead"] for row in now["steps"])
    # No step of a later gas day is among them, and none is a booking to make ahead.
    assert all(row["last_day"] <= "2026-11-18" for row in now["steps"])

    # A hub trade is a step for all of its quantity: the book holds no trade at the hub.
    buy = steps[("buy", "CEGH", "2026-11-18")]
    assert (buy["mwh"], buy["scheduled_mwh"], buy["price_per_mwh"]) == (1000.0, None, 40.99)
    assert buy["amount"] == -40990.0 and buy["capped_by"] is None
    # What it is worth: the same book planned with nothing to buy at CEGH that gas day.
    day = date(2026, 11, 18)

    def without(hub: str, on: date):
        markets = tuple(
            replace(item, max_buy_mwh=0.0) if (item.node, item.day) == (hub, on) else item
            for item in composed.book.markets
        )
        plans = optimise(replace(composed.book, markets=markets)).plans
        return next(plan for plan in plans if plan.key == best.key)

    assert buy["worth"] == pytest.approx(best.value - without("CEGH", day).value, abs=0.01)
    assert buy["short_mwh"] == 0.0
    # Leaving out today's TTF purchase leaves firm gas uncovered: 50 MWh, and the 7 hours of
    # the route's scheduled 400 that have already flowed out of TTF. No penalty is recorded
    # for it, so it is settled at cash-out: the step is worth the premium over the hub's ask
    # on that gas, and no firm gas goes undelivered.
    cover = steps[("buy", "TTF", "2026-11-17")]
    alone = without("TTF", TODAY)
    uncovered = round(50.0 + 400.0 * 7 / 24, 3)
    assert (alone.imbalance_short_mwh, alone.unpenalised_short_mwh) == (uncovered, 0.0)
    assert cover["worth"] == pytest.approx(best.value - alone.value, abs=0.01)
    assert cover["worth"] > uncovered * 1.7 and cover["short_mwh"] == 0.0

    # A held route flowed off its schedule is a nomination to change: the step carries what
    # stands and the limit of its own it stands at. Today's keeps the 7 hours of its
    # schedule that have flowed and takes the capacity held for the 17 left.
    flow = steps[("flow", "route:demo-route-ttf-nbp-bbl", "2026-11-17")]
    moved = round(400.0 * 7 / 24 + 660.0 * 17 / 24, 3)
    assert (flow["last_day"], flow["mwh"], flow["scheduled_mwh"]) == ("2026-11-17", moved, 400.0)
    assert flow["capped_by"] == {"code": "hours_left", "mwh": moved} and flow["worth"] > 0
    # No flow charge is held for the route: the step shows no price, not a charge of nothing.
    assert flow["price_per_mwh"] is None and flow["amount"] is None
    ahead = steps[("flow", "route:demo-route-ttf-nbp-bbl", "2026-11-18")]
    assert (ahead["mwh"], ahead["scheduled_mwh"]) == (660.0, 400.0)
    assert ahead["capped_by"] == {"code": "held", "mwh": 660.0}
    fill = steps[("inject", STORE, "2026-11-17")]
    assert (fill["mwh"], fill["scheduled_mwh"]) == (TODAY_FILL, 0.0)
    assert fill["capped_by"] == {"code": "hours_left", "mwh": TODAY_FILL}
    full = steps[("inject", STORE, "2026-11-18")]
    assert (full["mwh"], full["scheduled_mwh"]) == (1000.0, 0.0)
    assert full["capped_by"] == {"code": "rate", "mwh": 1000.0}

    # Uncosted, the same steps are told without a worth and no solve is spent on them.
    plain = whole_book_steps.steps_now(composed, result, cost=False)
    assert [(r["kind"], r["where"], r["day"]) for r in plain["steps"]] == list(steps)
    assert all(not row["costed"] and row["worth"] is None for row in plain["steps"])


def test_only_the_first_steps_are_costed_one_by_one(engine, monkeypatch) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
    result = optimise(composed.book)

    monkeypatch.setattr(whole_book_steps, "MAX_COSTED", 3)
    now = whole_book_steps.steps_now(composed, result)
    assert [row["costed"] for row in now["steps"]] == [True] * 3 + [False] * 7
    assert all(row["worth"] is None for row in now["steps"][3:])
    _title, body = whole_book.message(composed, result, simulated=True, now=now)
    told = [line for line in body.splitlines() if line.startswith("- ")]
    assert all("left out" in line for line in told[:3])
    assert not any("left out" in line for line in told[3:])


def test_a_step_is_marked_against_the_plan_before() -> None:
    def step(kind: str, where: str, day: str, last: str, mwh: float) -> dict:
        return {"kind": kind, "where": where, "day": day, "last_day": last, "mwh": mwh}

    before = {
        "days": ["2026-11-16", "2026-11-17"],
        "steps": [
            step("buy", "TTF", "2026-11-17", "2026-11-17", 500.0),
            step("sell", "NBP", "2026-11-17", "2026-11-17", 200.0),
            step("inject", "cavern", "2026-11-16", "2026-11-17", 100.0),
            # Yesterday's step is past: it is not one the plan dropped.
            step("buy", "CEGH", "2026-11-16", "2026-11-16", 50.0),
            step("book_capacity", "capacity:TTF>NBP", "2026-11-20", "2026-11-21", 300.0),
        ],
    }
    now = {
        "days": ["2026-11-17", "2026-11-18"],
        "steps": [
            step("buy", "TTF", "2026-11-17", "2026-11-17", 500.4),
            step("inject", "cavern", "2026-11-17", "2026-11-18", 250.0),
            step("buy", "NBP", "2026-11-17", "2026-11-17", 80.0),
        ],
        "later": 2,
    }

    found = whole_book_steps.marked(now, before)
    assert [row["status"] for row in found["steps"]] == ["same", "changed", "new"]
    assert [(row["kind"], row["where"]) for row in found["gone"]] == [
        ("sell", "NBP"),
        ("book_capacity", "capacity:TTF>NBP"),
    ]
    assert found["later"] == 2 and found["days"] == now["days"]
    # With no plan before there is nothing to mark a step against.
    alone = whole_book_steps.marked(now, None)
    assert [row["status"] for row in alone["steps"]] == [None, None, None]
    assert alone["gone"] == []


def test_rows_by_gas_day_join_into_spans() -> None:
    rows = [
        {"store": "a", "day": "2026-11-17", "mwh": 5.0, "amount": -1.0, "stock": 10.0},
        {"store": "a", "day": "2026-11-18", "mwh": 5.0, "amount": -1.0, "stock": 15.0},
        {"store": "a", "day": "2026-11-20", "mwh": 5.0, "amount": -1.0, "stock": 20.0},
        {"store": "a", "day": "2026-11-21", "mwh": 7.0, "amount": -2.0, "stock": 27.0},
        {"store": "b", "day": "2026-11-18", "mwh": 5.0, "amount": -1.0, "stock": 1.0},
    ]
    spans = whole_book.over_days(rows, of=("store",), same=("mwh",), summed=("amount",))
    assert [
        (r["store"], r["day"], r["last_day"], r["mwh"], r["amount"], r["stock"]) for r in spans
    ] == [
        # Consecutive gas days with the same move: one row, its amount summed, the last stock.
        ("a", "2026-11-17", "2026-11-18", 5.0, -2.0, 15.0),
        ("b", "2026-11-18", "2026-11-18", 5.0, -1.0, 1.0),
        # A gap in the days, or another quantity, starts a new row.
        ("a", "2026-11-20", "2026-11-20", 5.0, -1.0, 20.0),
        ("a", "2026-11-21", "2026-11-21", 7.0, -2.0, 27.0),
    ]
    assert whole_book._day_spans([DAYS[2], DAYS[0], DAYS[3], DAYS[4]]) == "17 Nov, 19 Nov to 21 Nov"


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


@pytest.mark.usefixtures("month_priced")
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
    # is a choice inside the swing. The 90% of the daily quantity the firm has to lift is
    # held over the gas days together (WB-20), not as each day's least.
    assert _takes(composed) == {
        TODAY: (498.221, None, 498.221, False),
        **{day: (398.577, 498.221, 597.865, True) for day in DAYS[1:]},
    }
    (floor,) = composed.book.floors
    assert (floor.inflow_id, floor.per_day_mwh, floor.carried_mwh) == (TENDER, 448.399, 0.0)
    # What holds on several gas days is said once, for those days.
    said = composed.assumptions
    assert (
        "Skarv West tender: nominated the day before, so today's take stays as scheduled." in said
    )
    assert (
        "Skarv West tender: the take is planned between 399 and 598 MWh a day "
        "(18 Nov to 30 Nov), its swing."
    ) in said
    # The seeded tender has no delivery record, so the share is counted from today.
    assert (
        "Skarv West tender: its takes before 17 Nov are not all on record, so the share the "
        "contract obliges the firm to lift is counted from that gas day."
    ) in said
    assert (
        "Skarv West tender: its takes from 17 Nov to 30 Nov add up to at least 6,278 MWh, "
        "which keeps the firm at the 90% of its daily quantity the contract obliges it to "
        "lift over its period."
    ) in said
    assert (
        "Skarv West tender: its price follows the NBP day-ahead index, not published yet for "
        "18 Nov; planned at the middle of NBP's bid and ask for the gas day, with the "
        "contract's premium or discount."
    ) in said
    assert (
        "Skarv West tender: its price follows the NBP day-ahead index, not published yet for "
        "19 Nov to 30 Nov; planned at the middle of NBP's bid and ask for the month, with the "
        "contract's premium or discount."
    ) in said
    assert sum("its entry cost of 0.15 GBP per MWh is counted" in text for text in said) == 1
    assert not any("daily flexibility" in text for text in composed.left_out)
    # What one more MWh costs: the middle of NBP's bid and ask, less the discount, plus entry.
    lines = {i.day: i for i in composed.book.inflows if i.inflow_id == TENDER}
    hub = {m.day: m for m in composed.book.markets if m.node == "NBP"}
    line, nbp = lines[tomorrow], hub[tomorrow]
    assert nbp.bid < line.cost_per_mwh < nbp.ask
    assert line.cost_per_mwh == pytest.approx((nbp.bid + nbp.ask) / 2 + 0.0158, abs=0.002)
    # After tomorrow NBP is planned at the month's price, one figure for bid and ask.
    assert lines[DAYS[2]].cost_per_mwh == pytest.approx(hub[DAYS[2]].bid + 0.0158, abs=0.002)
    # It costs more than NBP pays, most of all tomorrow: the best plan takes the contract's
    # least tomorrow and on the last six gas days (gas days priced alike dip from the last one
    # back), which leaves the takes at the share the firm has to lift, and sells less.
    assert kept["status"] == "recorded" and kept["notified"]
    out = run.output_snapshot
    best = next(plan for plan in out["plans"] if plan["rank"] == 1)
    dipped = (DAYS[1], *DAYS[8:])
    assert [dict(day["takes"])[TENDER] for day in best["days"]] == [
        398.577 if day in dipped else 498.221 for day in DAYS
    ]
    assert sum(dict(day["takes"])[TENDER] for day in best["days"]) == pytest.approx(
        14 * 448.399, abs=0.01
    )
    assert out["takes_worth"]["amount"] == pytest.approx(
        sum((498.221 - 398.577) * (lines[day].cost_per_mwh - hub[day].bid) for day in dipped),
        abs=0.05,
    )
    assert out["idle"] is False
    # Tomorrow's take is to nominate now; the takes of later gas days are only counted. Left
    # out, a later gas day dips in its place, where a dip is worth less.
    assert (
        "- Take 399 MWh under Skarv West tender, 18 Nov (498 MWh scheduled; its swing allows "
        "399 to 598); capped by the contract's least; left out, the plan is EUR 4 worse"
    ) in body
    assert "Takes moved off their schedule, against leaving every take as scheduled: EUR +15." in (
        body
    )
    assert view["takes_worth"] == out["takes_worth"]
    # The screen's read lists the take once for the gas days it costs the same on.
    first, rest = view["plans"][0]["takes"]
    assert (first["inflow"], first["label"]) == (TENDER, "Skarv West tender")
    assert (first["day"], first["last_day"]) == ("2026-11-18", "2026-11-18")
    assert (rest["day"], rest["last_day"]) == ("2026-11-25", "2026-11-30")
    for row in (first, rest):
        assert (row["mwh"], row["scheduled_mwh"]) == (398.577, 498.221)
        assert (row["minimum_mwh"], row["maximum_mwh"]) == (398.577, 597.865)
    assert first["amount"] == pytest.approx(99.644 * line.cost_per_mwh, abs=0.01)
    assert rest["amount"] == pytest.approx(6 * 99.644 * lines[DAYS[2]].cost_per_mwh, abs=0.1)
    # A hub trade after tomorrow says it is planned at the month's price.
    basis = {(a["where"], a["first_day"]): a["price_basis"] for a in view["plans"][0]["actions"]}
    assert basis[("NBP", "2026-11-18")] == "gas day"
    assert "month" in {value for (hub_name, _day), value in basis.items() if hub_name == "NBP"}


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

    # A re-nomination handed in at 09:42 UTC joins the 10:00 cycle and moves the flow from
    # 12:00: 17 of the gas day's 24 hours (it ends at 05:00 UTC).
    left = 17 / 24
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


KESTREL = "demo-kestrel-18"


def _can_end(session, contract_id: str, price: float | None = None, **terms) -> None:
    """Record terms for ending a seeded supply agreement early (and, for a test, its price)."""

    from eurogas_nexus.db.models import UpstreamResourceContractRecord
    from eurogas_nexus.domain.contracts import kinds

    row = session.get(UpstreamResourceContractRecord, contract_id)
    parsed = kinds.parse_terms("SUPPLY_GSA", {"schema": "supply-gsa/v1", **terms})
    row.kind_terms = kinds.canonical_terms(parsed)
    if price is not None:
        row.contract_price_gbp_mwh = price
    session.commit()


def _month_starts(first: date, last: date) -> list[date]:
    days, cursor = [], first
    while cursor <= last:
        days.append(cursor)
        cursor = (cursor.replace(day=1) + timedelta(days=32)).replace(day=1)
    return days


def test_no_contract_is_valued_as_ended_without_recorded_terms(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
        kept = whole_book.rerun(session, trigger="first", now=NOW)
        stored = session.get(OptimizationRunRecord, kept["run_id"]).output_snapshot

    assert composed.endable == () and whole_book.endings(composed, result) == []
    assert (
        "No terms for ending it early are recorded for Esker beach, Brae North supply (St "
        "Fergus), Haldor supply (Easington), Kestrel supply (TTF), Kestrel UK leg (TTF, sold at "
        "NBP), Skarv West tender; ending a contract without them is not valued."
    ) in composed.left_out
    assert not any(text.startswith("Ending a contract is valued") for text in composed.assumptions)
    assert stored["endings"] == []
    # No terms, no ending: the plan asks the same of the desk as before.
    assert whole_book.plan_digest(result, composed.book.inflows) == kept["digest"]


def test_ending_a_contract_that_costs_more_than_the_hub_pays_is_told(engine) -> None:
    from eurogas_nexus.application import whole_book_view
    from eurogas_nexus.security.portfolio_scope import firm_wide_scope

    with Session(engine) as session:
        # 1,800 MWh/d from TTF to 30 Sep 2027, now at EUR 45 against a hub in the high 30s:
        # two days' notice, EUR 5,000 and EUR 0.50 per MWh not taken.
        _can_end(
            session,
            KESTREL,
            price=45.0,
            ending_notice_days=2,
            ending_fee=5000,
            ending_fee_per_mwh=0.5,
        )
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
        (row,) = whole_book.endings(composed, result)
        kept = whole_book.rerun(session, trigger="contract.changed contract:x", now=NOW)
        again = whole_book.rerun(session, trigger="price.updated hub:TTF", now=NOW)
        stored = session.get(OptimizationRunRecord, kept["run_id"]).output_snapshot
        (told,) = _told(session)
        with firm_wide_scope():
            shown = whole_book_view.plan_view(session, now=NOW)["plan"]

    (item,) = composed.endable
    first, last = TODAY + timedelta(days=2), date(2027, 9, 30)
    assert (item.first_day, item.last_day, item.notice_days) == (first, last, 2)
    # Its lines inside the plan from the day the notice runs out, and no other.
    assert sorted(item.drop) == [("in", f"contract:{KESTREL}", day) for day in DAYS if day >= first]
    days_left = (last - first).days + 1
    assert item.mwh == 1800.0 * days_left
    assert item.fee == 5000.0 + 0.5 * 1800.0 * days_left
    # After the plan's last gas day: each month at the hub's month price against EUR 45.
    money = whole_book._Money(composed.reader)
    expected = 0.0
    for start in _month_starts(DAYS[-1] + timedelta(days=1), last):
        month_end = (start.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        mid, currency, basis = money.day_mid("TTF", start)
        assert (currency, basis) == ("EUR", "month")
        expected += (45.0 - mid) * 1800.0 * ((min(month_end, last) - start).days + 1)
    assert item.after_plan == pytest.approx(expected, abs=0.01) and expected > 0

    # Within the plan: the book planned once more without those lines, against the best plan.
    without = replace(
        composed.book,
        inflows=tuple(
            flow
            for flow in composed.book.inflows
            if not (flow.inflow_id == f"contract:{KESTREL}" and flow.day >= first)
        ),
        restrictions=tuple(
            rule
            for rule in composed.book.restrictions
            if not (rule.target_id == f"contract:{KESTREL}" and rule.first_day >= first)
        ),
    )
    within = optimise(without).best.value - result.best.value
    assert row["within_plan"] == pytest.approx(within, abs=0.01) and within > 0
    assert row["worth"] == pytest.approx(within + item.after_plan - item.fee, abs=0.02)
    assert row["pays"] is True and row["short_mwh"] == 0.0
    assert (row["contract"], row["label"]) == (KESTREL, "Kestrel supply (TTF)")
    assert (row["first_day"], row["last_day"]) == (first.isoformat(), last.isoformat())

    # The run keeps it beside the plan and tells the trader once; it is no step of a plan.
    assert kept["status"] == "recorded" and kept["notified"] is True
    assert again["status"] == "unchanged"
    assert stored["endings"] == [row] and stored["idle"] is False
    assert all(
        step["kind"] in ("buy", "sell", "book_capacity")
        for plan in stored["plans"]
        for step in plan["actions"]
    )
    assert (
        f"Ending Kestrel supply (TTF) from 19 Nov would add EUR {row['worth']:+,.0f} to this "
        f"plan after its fee of EUR {row['fee']:,.0f} (2 days' notice; "
        f"EUR {row['within_plan']:+,.0f} within the plan's gas days, "
        f"EUR {row['after_plan']:+,.0f} after them to 30 Sep 2027)."
    ) in told.body
    assert "Ending a contract is the firm's own decision and is not a step of this plan." in (
        told.body
    )
    assert shown["endings"] == [row]
    assert any(text.startswith("Ending a contract is valued") for text in shown["assumptions"])
    assert not any(
        "No terms for ending" in text and "Kestrel supply (TTF)" in text
        for text in shown["left_out"]
    )


def test_an_ending_that_stops_paying_is_a_changed_plan(engine) -> None:
    with Session(engine) as session:
        _can_end(session, KESTREL, price=45.0, ending_notice_days=2, ending_fee=0)
        first = whole_book.rerun(session, trigger="first", now=NOW)
        # The fee is corrected to more than ending could ever earn.
        _can_end(session, KESTREL, ending_notice_days=2, ending_fee=50_000_000)
        later = NOW + whole_book.COOLDOWN + timedelta(minutes=1)
        second = whole_book.rerun(session, trigger="contract.changed contract:x", now=later)
        runs = _runs(session)
        bodies = [row.body for row in _told(session)]

    assert first["status"] == second["status"] == "recorded"
    assert first["digest"] != second["digest"]
    (row,) = runs[-1].output_snapshot["endings"]
    assert row["pays"] is False and row["worth"] < 0 and row["fee"] == 50_000_000.0
    assert "Ending Kestrel supply (TTF)" in bodies[0]
    assert all("Ending Kestrel supply (TTF)" not in body for body in bodies[1:])


def test_an_ending_that_does_not_pay_is_kept_and_not_told(engine) -> None:
    with Session(engine) as session:
        # At its recorded EUR 36.80 the supply is cheaper than the hub: keeping it pays.
        _can_end(session, KESTREL, ending_notice_days=2, ending_fee=0)
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
        rows = whole_book.endings(composed, result)
        kept = whole_book.rerun(session, trigger="first", now=NOW)
        (told,) = _told(session)

    (row,) = rows
    assert row["pays"] is False and row["fee"] == 0.0
    assert row["within_plan"] < 0 and row["after_plan"] < 0
    assert row["worth"] == pytest.approx(row["within_plan"] + row["after_plan"], abs=0.02)
    # It asks nothing of the desk: the plan is the same plan, and the message does not name it.
    assert kept["digest"] == whole_book.plan_digest(result, composed.book.inflows)
    assert "Ending" not in told.body


def test_a_notice_longer_than_the_plan_values_the_rest_of_the_term_only(engine) -> None:
    with Session(engine) as session:
        # Brae North: 1,000 MWh/d at GBP 30.20 to 30 Sep 2027, thirty days' notice, GBP 1,000.
        _can_end(session, "demo-brae-10", ending_notice_days=30, ending_fee=1000)
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
        (row,) = whole_book.endings(composed, result)

    (item,) = composed.endable
    first = TODAY + timedelta(days=30)
    assert item.first_day == first > DAYS[-1] and item.drop == ()
    assert item.mwh == 1000.0 * ((date(2027, 9, 30) - first).days + 1)
    # The fee is recorded in the contract's own currency and counted in EUR.
    rate = whole_book._Money(composed.reader).rate("GBP", TODAY)
    assert rate > 1 and item.fee == pytest.approx(1000.0 * rate, abs=0.01)
    assert row["within_plan"] == 0.0
    assert row["worth"] == pytest.approx(item.after_plan - item.fee, abs=0.01)


def test_ending_a_contract_under_an_outage_takes_the_outage_with_it(engine) -> None:
    ref = f"contract:{KESTREL}"
    with Session(engine) as session:
        # The export line Kestrel's gas comes down is cut today and tomorrow. With no notice
        # to give, the first gas day without the agreement is tomorrow's: today's is nominated.
        _can_end(session, KESTREL, ending_notice_days=0, ending_fee=0)
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
        (row,) = whole_book.endings(composed, result)

    (item,) = composed.endable
    assert (item.notice_days, item.first_day) == (0, TODAY + timedelta(days=1))
    cut_after = [
        rule
        for rule in composed.book.restrictions
        if rule.target_id == ref and rule.last_day >= item.first_day
    ]
    assert cut_after, "the outage holds past the day the notice runs out"
    # The same book with the lines gone and the outage left on them is not a book the engine
    # plans: the restriction goes with the line.
    without = replace(
        composed.book,
        inflows=tuple(
            flow
            for flow in composed.book.inflows
            if not (flow.inflow_id == ref and flow.day >= item.first_day)
        ),
        restrictions=tuple(
            rule
            for rule in composed.book.restrictions
            if not (rule.target_id == ref and rule.first_day >= item.first_day)
        ),
    )
    assert row["within_plan"] == pytest.approx(
        optimise(without).best.value - result.best.value, abs=0.01
    )


def test_what_cannot_be_valued_as_ended_is_named(engine, monkeypatch) -> None:
    with Session(engine) as session:
        # An agreement that runs with no end date ("2025+").
        _can_end(session, "demo-haldor-24", ending_notice_days=30, ending_fee=0)
        # A term that is over before the notice runs out.
        _can_end(session, "demo-brae-10", ending_notice_days=400, ending_fee=0)
        # A tender whose index the store holds no price of.
        _tender_in_force(session, index="PVB day-ahead", ending_notice_days=5, ending_fee=20000)
        # A month after the plan with no hub price held.
        _can_end(session, KESTREL, ending_notice_days=2, ending_fee=0)
        day_mid = whole_book._Money.day_mid

        def no_march(self, hub, day):
            return None if (day.year, day.month) == (2027, 3) else day_mid(self, hub, day)

        monkeypatch.setattr(whole_book._Money, "day_mid", no_march)
        composed = whole_book.compose(session, now=NOW)

    assert composed.endable == ()
    assert (
        "Haldor supply (Easington): ending it is not valued (it runs with no end date "
        "recorded, so the rest of its term has no value to compare)."
    ) in composed.left_out
    assert (
        "Brae North supply (St Fergus): its term is over before a notice given today would "
        "run out; ending it is not valued."
    ) in composed.left_out
    assert "Skarv West tender: ending it is not valued (its price is not read)." in (
        composed.left_out
    )
    assert (
        "Kestrel supply (TTF): ending it is not valued (no TTF price held for Mar 2027)."
    ) in composed.left_out


def test_a_tender_ended_early_is_valued_with_its_fee_in_its_own_currency(engine) -> None:
    with Session(engine) as session:
        _tender_in_force(session, ending_notice_days=5, ending_fee=20000, ending_fee_per_mwh=0.1)
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
        (row,) = whole_book.endings(composed, result)

    (item,) = composed.endable
    first, last = TODAY + timedelta(days=5), date(2027, 2, 28)
    assert (item.contract_id, item.first_day, item.last_day) == ("demo-tender-skarv", first, last)
    # 17,000 th/d is 498.221 MWh/d; the fee is written in pounds (the price is in p/th).
    mwh = 17000 * 0.0293071 * ((last - first).days + 1)
    assert item.mwh == pytest.approx(mwh, rel=1e-6)
    rate = whole_book._Money(composed.reader).rate("GBP", TODAY)
    assert item.fee == pytest.approx((20000 + 0.1 * mwh) * rate, abs=0.05)
    # Priced at the hub's own index less a little, it is worth about nothing either way: its
    # fee decides.
    assert abs(row["within_plan"] + row["after_plan"]) < 0.1 * row["fee"]
    assert row["pays"] is False and row["worth"] < 0


# ------------------------------------------------------------------ a cargo at a terminal

ZEE = "Zeebrugge terminal"
BERTH = date(2026, 11, 25)


def _late_cargo(session) -> None:
    """The seeded late cargo: it berths at Zeebrugge two gas days into its ten-day slot."""

    _seed_module().seed_lng_disruption_case(session, NOW)
    session.commit()


def _at_terminal(plan) -> list[tuple]:
    return [
        (a.kind, a.where, a.first_day, a.last_day, a.mwh_per_day, a.price_per_mwh, a.amount)
        for a in plan.actions
        if a.where.startswith("offer:")
    ]


def test_a_slot_with_no_terms_recorded_is_named_and_its_send_out_stays(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)

    assert composed.terminals == []
    assert (
        "No slot terms (gas days of send-out and the storage right) are recorded for Rotterdam "
        "terminal; its send-out is taken as the cargo plan has it."
    ) in composed.left_out
    lines = [i for i in composed.book.inflows if i.inflow_id == "lng:demo-ops-slot-20261117"]
    assert lines and all(i.node == "TTF" and i.minimum_mwh == i.maximum_mwh for i in lines)


@pytest.mark.usefixtures("month_priced")
def test_a_cargo_lands_in_its_slots_tank_and_when_it_is_sent_out_is_the_runs_choice(
    engine,
) -> None:
    with Session(engine) as session:
        _late_cargo(session)
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
    book = composed.book

    (terminal,) = composed.terminals
    assert (terminal["node"], terminal["hub"], terminal["slots"]) == (ZEE, "ZTP", ["demo-d1-zee"])
    assert terminal["links"] == ["sendout:demo-d1-zee", "offer:demo-d1-send"]
    assert terminal["stores"] == ["tank:demo-d1-zee", "offer:demo-d1-store"]
    # What the cargo plan sends out, to read the run's choice against.
    assert terminal["scheduled"]["2026-11-25"] == 75000.0
    assert terminal["scheduled"]["2026-11-26"] == 100000.0
    # The cargo is gas in at the terminal on the gas day it berths, whole; the cargo plan's
    # send-out is no longer a fixed line at the hub.
    (cargo,) = [i for i in book.inflows if i.node == ZEE]
    assert (cargo.inflow_id, cargo.day, cargo.priced) == ("cargo:demo-lng-a", BERTH, False)
    assert cargo.minimum_mwh == cargo.maximum_mwh == 974106.375
    assert not any(i.inflow_id == "lng:demo-d1-zee" for i in book.inflows)
    # The slot's own rights: 100 GWh of send-out on each of its gas days, and a storage right
    # that declines from the slot's first gas day (23 Nov). At the plan's end the tank holds no
    # more than the two slot days after it can send out.
    tank = next(item for item in book.stores if item.store_id == "tank:demo-d1-zee")
    assert (tank.node, tank.level, tank.opening_mwh) == (ZEE, "held", 0.0)
    assert tank.limit(date(2026, 11, 22)) == 1000000.0
    assert tank.limit(BERTH) == 700000.0 and tank.limit(date(2026, 11, 28)) == 400000.0
    assert tank.limit(DAYS[-1]) == 200000.0
    own = [item for item in book.links if item.link_id == "sendout:demo-d1-zee"]
    assert [item.day for item in own] == list(DAYS[6:])
    assert {(i.source, i.target, i.capacity_mwh, i.level) for i in own} == {
        (ZEE, "ZTP", 100000.0, "held")
    }
    # What the terminal offers on top, to book: send-out by the day and storage by the MWh
    # held over a gas day, empty again by the plan's last gas day.
    extra = [item for item in book.links if item.link_id == "offer:demo-d1-send"]
    assert {(i.capacity_mwh, i.cost_per_mwh, i.level) for i in extra} == {
        (50000.0, 0.15, "capacity")
    }
    more = next(item for item in book.stores if item.store_id == "offer:demo-d1-store")
    assert (more.level, more.maximum_mwh, more.holding_cost_per_mwh) == ("capacity", 300000.0, 0.02)
    assert more.limit(DAYS[5]) == 0.0 and more.limit(BERTH) == 300000.0
    assert more.limit(DAYS[-1]) == 0.0
    assert (
        "No slot terms (gas days of send-out and the storage right) are recorded for Huelva "
        "terminal, Rotterdam terminal; their send-out is taken as the cargo plan has it."
    ) in composed.left_out
    assert (
        f"{ZEE}: gas to borrow in the tank and interruptible capacity on offer are not planned "
        "here; they stay with the cargo's own options"
    ) in composed.left_out

    # The cargo is two gas days late: 974 GWh arrive when the storage right is down to 700 GWh
    # and the slot sends out 100 GWh a day. With hub trades alone 174 GWh has no place.
    alone = next(plan for plan in result.plans if plan.key == "trade")
    assert [(u.node, u.first_day, u.last_day, u.mwh_per_day) for u in alone.unplaced] == [
        # 2026-12-14: pipeline and spot flow 98,000 less ZTP's stated depth 40,000 (was 30-12k).
        ("ZTP", TODAY, DAYS[1], 58000.0),
        (ZEE, BERTH, BERTH, 174106.375),
    ]
    # The best plan books the extra send-out and, for what that still leaves over the right,
    # the extra storage, until the declining right is met on 28 Nov.
    best = result.best
    assert best.key == "trade_and_book" and best.unplaced_mwh == 0
    assert _at_terminal(best) == [
        ("book_capacity", "offer:demo-d1-send", BERTH, date(2026, 11, 27), 50000.0, 0.15, -22500.0),
        (
            "book_storage",
            "offer:demo-d1-store",
            BERTH,
            date(2026, 11, 27),
            124106.375,
            0.02,
            -4446.38,
        ),
        (
            "book_capacity",
            "offer:demo-d1-send",
            date(2026, 11, 28),
            date(2026, 11, 28),
            24106.375,
            0.15,
            -3615.96,
        ),
    ]
    sent = whole_book.over_days(
        whole_book.send_out_rows(composed.terminals, best.days),
        of=("terminal",),
        same=("mwh", "scheduled_mwh"),
    )
    assert [
        (row["day"], row["last_day"], row["mwh"], row["scheduled_mwh"], row["stock_mwh"])
        for row in sent
    ] == [
        ("2026-11-25", "2026-11-25", 150000.0, 75000.0, 824106.375),
        ("2026-11-26", "2026-11-27", 150000.0, 100000.0, 524106.375),
        ("2026-11-28", "2026-11-28", 124106.375, 100000.0, 400000.0),
        ("2026-11-29", "2026-11-30", 100000.0, 100000.0, 200000.0),
    ]


@pytest.mark.usefixtures("month_priced")
def test_a_cargo_plan_changed_at_its_terminal_is_told_and_read_back(engine) -> None:
    from eurogas_nexus.application import whole_book_view

    with Session(engine) as session:
        _late_cargo(session)
        summary = _deliver(session)
        run = _runs(session)[-1]
        (told,) = _told(session)
        view = whole_book_view.plan_view(session, now=NOW)

    assert summary["result"]["decision"] == "notified"
    assert [item["node"] for item in run.input_snapshot["terminals"]] == [ZEE]
    # What the terminal offers is booked ahead of its gas days, so it is told now; the
    # cargo's own send-out next week is a nomination for later and is only counted.
    ahead = told.body.split("To book ahead:\n")[1]
    for line in (
        f"- Book 50,000 MWh/d on {ZEE} extra send-out, 25 Nov to 27 Nov, at 0.150: EUR -22,500; "
        "capped by all that is on offer; left out, the plan is EUR ",
        f"- Book {ZEE} extra storage for up to 124,106 MWh, 25 Nov to 27 Nov, at 0.020 per MWh "
        "and gas day: EUR -4,446; left out, the plan is EUR ",
    ):
        assert line in ahead
    assert "Send out" not in told.body and f"on {ZEE}," not in told.body
    assert "Later gas days: 19 more steps in the plan" in told.body
    plans = {item["key"]: item for item in view["plan"]["plans"]}
    best = plans["trade_and_book"]
    assert best["rank"] == 1
    assert [
        (row["terminal"], row["day"], row["last_day"], row["mwh"], row["scheduled_mwh"])
        for row in best["send_out"]
    ] == [
        (ZEE, "2026-11-25", "2026-11-25", 150000.0, 75000.0),
        (ZEE, "2026-11-26", "2026-11-27", 150000.0, 100000.0),
        (ZEE, "2026-11-28", "2026-11-28", 124106.375, 100000.0),
        (ZEE, "2026-11-29", "2026-11-30", 100000.0, 100000.0),
    ]
    # Neither the tank nor the terminal's send-out is shown as a store or a route of the desk.
    assert not any(row["store"].startswith(("tank:", "offer:")) for row in best["storage"])
    assert not any(row["route"].startswith(("sendout:", "offer:")) for row in best["flows"])
    assert [step["where"] for step in best["actions"] if step["kind"] == "book_storage"] == [
        "offer:demo-d1-store"
    ]
    # Gas with no place at the terminal says where: it is not gas left long at a hub.
    left = [row for row in plans["trade"]["unplaced"] if row["terminal"]]
    assert [(row["terminal"], row["first_day"], row["mwh_per_day"]) for row in left] == [
        (ZEE, "2026-11-25", 174106.375)
    ]
    assert all(row["terminal"] is None for row in best["unplaced"])


def test_an_outage_at_the_terminal_caps_its_send_out_own_and_offered(engine) -> None:
    with Session(engine) as session:
        _late_cargo(session)
        row = session.query(RemitUmmRecord).filter(RemitUmmRecord.message_id == "demo-umm-2").one()
        session.add(
            RemitUmmRecord(
                **{
                    column.name: getattr(row, column.name)
                    for column in row.__table__.columns
                    if column.name
                    not in {
                        "record_id",
                        "message_id",
                        "asset_name",
                        "asset_eic",
                        "asset_type",
                        "balancing_zone",
                        "event_start_utc",
                        "event_stop_utc",
                        "technical_capacity",
                        "available_capacity",
                        "unavailable_capacity",
                        "unavailable_gwh_d",
                    }
                },
                record_id="demo-umm-9:1",
                message_id="demo-umm-9",
                asset_name=ZEE,
                asset_eic="DEMO-demo-umm-9",
                asset_type="lng",
                balancing_zone="ZTP",
                # Half the terminal's send-out, for the gas days of 26 and 27 Nov.
                event_start_utc=datetime(2026, 11, 26, 5, tzinfo=UTC),
                event_stop_utc=datetime(2026, 11, 28, 5, tzinfo=UTC),
                technical_capacity=300.0,
                available_capacity=150.0,
                unavailable_capacity=150.0,
                unavailable_gwh_d=150.0,
            )
        )
        session.commit()
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)

    caps = {
        (item.target_id, item.first_day): item.maximum_mwh
        for item in composed.book.restrictions
        if item.restriction_id == "outage:demo-umm-9"
    }
    assert caps == {
        ("sendout:demo-d1-zee", date(2026, 11, 26)): 50000.0,
        ("sendout:demo-d1-zee", date(2026, 11, 27)): 50000.0,
        ("offer:demo-d1-send", date(2026, 11, 26)): 25000.0,
        ("offer:demo-d1-send", date(2026, 11, 27)): 25000.0,
    }
    sent = {
        row["day"]: row["mwh"]
        for row in whole_book.send_out_rows(composed.terminals, result.best.days)
    }
    assert sent["2026-11-25"] == 150000.0
    assert sent["2026-11-26"] == sent["2026-11-27"] == 75000.0
    cost = next(i for i in result.restrictions if i.restriction_id == "outage:demo-umm-9")
    assert cost.label == ZEE and cost.costed and cost.cost > 0


def test_a_cargo_already_in_the_tank_is_what_its_plan_has_still_to_send_out(engine) -> None:
    later = NOW + timedelta(days=10)
    with Session(engine) as session:
        _late_cargo(session)
        composed = whole_book.compose(session, now=later)
        result = optimise(composed.book)

    # On 27 Nov the cargo berthed two gas days ago: no cargo arrives, the tank opens with what
    # the cargo plan has left of it.
    assert not any(item.node == ZEE for item in composed.book.inflows)
    tank = next(item for item in composed.book.stores if item.store_id == "tank:demo-d1-zee")
    assert tank.opening_mwh == 799106.375
    assert (
        f"{ZEE}: the tank is taken to hold what the cargo plan has still to send out; no stock "
        "level at the terminal is read."
    ) in composed.assumptions
    # That is more than the day's storage right (500 GWh) and send-out take: without new
    # capacity the rest has no place at the terminal on the first gas day.
    alone = next(plan for plan in result.plans if plan.key == "trade")
    first = date(2026, 11, 27)
    (over,) = [u for u in alone.unplaced if u.node == ZEE]
    assert (over.first_day, over.last_day) == (first, first) and over.mwh_per_day >= 199106.375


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


def test_the_stored_plan_follows_the_book_when_what_it_asks_is_unchanged(
    engine, monkeypatch
) -> None:
    from eurogas_nexus.application.whole_book_view import plan_view

    # An LNG cargo at a hub with no bid or ask held changes the open quantities and the lines
    # but not what the plan asks of a person: the ask is held fixed here, the book is moved.
    replace_in_run(monkeypatch, "plan_digest", lambda *args, **kwargs: "the-same-ask")
    with Session(engine) as session:
        _deliver(session)
        first = _runs(session)[-1]
        told = len(_told(session))

        # Another quantity on a later gas day, three times over.
        line = (
            session.query(GasDayScheduleLineRecord)
            .filter(GasDayScheduleLineRecord.gas_day >= TODAY)
            .order_by(GasDayScheduleLineRecord.gas_day.desc(), GasDayScheduleLineRecord.line_id)
            .first()
        )
        snapshots = session.query(ValuationSnapshotRecord).count()
        books, ids = [first.input_snapshot["book"]], []
        for step in range(1, 4):
            line.quantity_mwh = float(line.quantity_mwh) + 40.0
            session.commit()
            later = NOW + timedelta(minutes=5 * step)
            summary = whole_book.rerun(session, trigger="book.changed", now=later)
            session.commit()
            runs = _runs(session)
            assert summary["status"] == "refreshed" and summary["notified"] is False
            assert summary["digest"] == first.output_snapshot["digest"]
            # One told plan and at most one refresh row after it; no one is told again.
            assert len(runs) == 2 and len(_told(session)) == told
            kept = runs[-1]
            ids.append(kept.run_id)
            books.append(kept.input_snapshot["book"])
            # Its snapshot replaces the last refresh's; the told plan's stays.
            assert session.query(ValuationSnapshotRecord).count() == snapshots + 1
            assert kept.output_snapshot["decision"] == "duplicate"
            assert kept.output_snapshot["notified"] is False
            # What the desk reads is the newest: its inputs, its time.
            shown = plan_view(session, now=later)["plan"]
            assert shown["run_id"] == kept.run_id != first.run_id
            assert shown["planned_at_utc"] == later.isoformat()
        assert len(set(ids)) == 1 and len({str(item) for item in books}) == 4
        assert runs[0].run_id == first.run_id and runs[0].output_snapshot["notified"]
        assert {row["status"] for row in kept.output_snapshot["now"]["steps"]} <= {
            "new", "changed", "same"
        }

        # The same state again changes nothing.
        again = whole_book.rerun(session, trigger="manual", now=later + timedelta(minutes=1))
        assert again["status"] == "unchanged" and len(_runs(session)) == 2
