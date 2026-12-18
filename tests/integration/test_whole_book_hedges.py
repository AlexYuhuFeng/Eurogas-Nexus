"""The whole-book plan is set against the paper hedges the book holds (WB-13).

A hub trade that delivers gas is a line of the plan. Paper is not: a hedge recorded against a
cargo, a cash-settled swap. For each hub and month with paper, the plan says what it still
trades there at prices not fixed, what is hedged, and what is open or hedged with no gas
behind it. A hedge is never a step of the plan.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.application import whole_book_view
from eurogas_nexus.application import whole_book_what_if as asking
from eurogas_nexus.application.whole_book_hedges import (
    floating_indexes,
    hedge_lines,
    hedge_rows,
    over_hedged,
)
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    LngCargoHedgeRecord,
    NotificationOutboxRecord,
    OptimizationRunRecord,
)
from eurogas_nexus.domain.contracts import examples, kinds
from eurogas_nexus.security.portfolio_scope import firm_wide_scope
from eurogas_quant.optimization.whole_book import optimise
from tests.integration.whole_book_pricing import month_priced  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)
DAYS = tuple(TODAY + timedelta(days=offset) for offset in range(14))
#: The firm's own cargo on the simulated desk, discharging at Rotterdam.
NORTHWIND = "demo-ops-cargo-20261117"
TENDER = "contract:demo-tender-skarv"
#: The beach contract of the seeded desk: bought at the NBP index too.
BEACH = "contract:demo-beach-esker"


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_hedges", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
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
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "1")
    with Session(engine) as session:
        _seed_module().seed(session, NOW, history_days=5)
        session.commit()
    return engine


def _hedge(
    session,
    mwh: float,
    *,
    hub: str = "TTF",
    month: str = "2026-11",
    cargo: str = NORTHWIND,
    link: str = "hedge-1",
) -> None:
    """Record (or resize) a hedge against a cargo for one delivery month."""

    row = session.get(LngCargoHedgeRecord, link)
    if row is None:
        session.add(
            LngCargoHedgeRecord(
                link_id=link,
                cargo_id=cargo,
                hub=hub,
                delivery_month=month,
                mwh=mwh,
                reference=None,
                created_at_utc=NOW,
                created_by="test",
            )
        )
    else:
        row.mwh = mwh
    session.commit()


def _still_traded(plan, hub: str) -> float:
    """What a plan sells at a hub less what it buys there, over its gas days."""

    return sum(
        mwh * sign
        for day in plan.days
        for sign, trades in ((1.0, day.sells), (-1.0, day.buys))
        for where, mwh in trades
        if where == hub
    )


def _planned(session):
    composed = whole_book.compose(session, now=NOW)
    return composed, optimise(composed.book).best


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


def test_a_book_with_no_paper_has_nothing_to_say_about_hedges(engine) -> None:
    with Session(engine) as session:
        composed, best = _planned(session)

    # The desk's exchange and ETRM trades deliver gas: they are lines, not paper.
    assert composed.paper == []
    assert hedge_rows(composed, best) == []
    assert hedge_lines([]) == []
    assert not any("hedge" in text.lower() for text in (*composed.left_out, *composed.assumptions))
    assert "paper" not in whole_book.given_document(composed)


def test_a_cargo_hedge_larger_than_the_gas_has_no_gas_behind_the_rest(engine) -> None:
    with Session(engine) as session:
        # 60,000 MWh sold for November: 2,000 MWh a gas day, 28,000 over the plan's 14.
        _hedge(session, -60_000)
        composed, best = _planned(session)

    (paper,) = composed.paper
    assert paper == {
        "reference": f"cargo:{NORTHWIND}",
        "kind": "cargo_hedge",
        "label": "Hedge on Northwind",
        "hub": "TTF",
        "first_day": "2026-11-01",
        "last_day": "2026-11-30",
        "mwh_per_day": -2000.0,
        "book_id": "demo-nl-ttf",
    }
    assert "demo-nl-ttf" in composed.books
    sold = _still_traded(best, "TTF")
    assert 0 < sold < 28_000
    (row,) = hedge_rows(composed, best)
    assert (row["hub"], row["month"]) == ("TTF", "2026-11")
    assert (row["first_day"], row["last_day"]) == (DAYS[0].isoformat(), DAYS[-1].isoformat())
    assert row["traded_mwh"] == pytest.approx(sold, abs=0.01)
    assert row["indexed_mwh"] == 0.0
    assert row["hedged_mwh"] == -28_000.0
    assert row["open_mwh"] == pytest.approx(sold - 28_000, abs=0.01)
    assert row["state"] == "over"
    assert row["excess_mwh"] == pytest.approx(28_000 - sold, abs=0.01)
    assert row["hedges"] == [{"label": "Hedge on Northwind", "mwh": -28_000.0}]
    # Closing it is buying the rest back, at half the hub's bid-ask over those gas days.
    spreads = [(m.ask - m.bid) / 2 for m in composed.book.markets if m.node == "TTF"]
    assert row["close"]["side"] == "buy"
    assert row["close"]["mwh"] == pytest.approx(28_000 - sold, abs=0.01)
    assert row["close"]["cost"] == pytest.approx(
        (28_000 - sold) * sum(spreads) / len(spreads), abs=0.01
    )
    assert over_hedged([row]) == ["TTF:2026-11"]
    first, last = hedge_lines([row])
    assert first == (
        f"Paper hedges at TTF, 17 Nov to 30 Nov: {28_000 - sold:,.0f} MWh has no gas of this "
        "plan behind it; buying that much back brings the hedge in line."
    )
    assert last == "A hedge is the desk's own decision and is not a step of this plan."


def test_a_smaller_hedge_leaves_the_rest_open_and_an_equal_one_is_matched(engine) -> None:
    with Session(engine) as session:
        # 1,000 MWh a gas day: 14,000 of what the plan still sells at TTF is hedged.
        _hedge(session, -30_000)
        composed, best = _planned(session)
        sold = _still_traded(best, "TTF")
        (open_row,) = hedge_rows(composed, best)
        # A hedge of exactly what the plan still sells over its gas days.
        _hedge(session, -sold * 30 / 14)
        composed, best = _planned(session)
        (matched,) = hedge_rows(composed, best)

    assert open_row["state"] == "open" and open_row["excess_mwh"] == 0.0
    assert open_row["open_mwh"] == pytest.approx(sold - 14_000, abs=0.01)
    assert open_row["close"]["side"] == "sell"
    assert hedge_lines([open_row])[0] == (
        f"Paper hedges at TTF, 17 Nov to 30 Nov: {sold - 14_000:,.0f} MWh of this plan stays "
        "long at prices not fixed yet, beyond what is hedged."
    )
    assert matched["state"] == "matched" and matched["close"] is None
    assert abs(matched["open_mwh"]) < 0.5
    assert hedge_lines([matched]) == []
    assert over_hedged([open_row, matched]) == []


def test_a_hedge_on_the_same_side_as_the_gas_or_at_a_hub_with_none_is_all_excess(engine) -> None:
    with Session(engine) as session:
        # Bought paper at a hub where the plan sells: it adds to what is open.
        _hedge(session, 15_000)
        # Sold paper for December: no gas day of the plan is in it.
        _hedge(session, -31_000, month="2026-12", link="hedge-dec")
        composed, best = _planned(session)
        sold = _still_traded(best, "TTF")
        (row,) = hedge_rows(composed, best)

    assert [item["first_day"] for item in composed.paper] == ["2026-11-01"]
    assert row["hedged_mwh"] == 7_000.0
    assert row["state"] == "over" and row["excess_mwh"] == 7_000.0
    assert row["open_mwh"] == pytest.approx(sold + 7_000, abs=0.01)
    assert hedge_lines([row])[0].endswith(
        "7,000 MWh has no gas of this plan behind it; selling that much back brings the "
        "hedge in line."
    )


def _tender(today: date, **terms) -> SimpleNamespace:
    parsed = kinds.parse_terms("UPSTREAM_TENDER", {**examples.tender_terms(today), **terms})
    return SimpleNamespace(
        contract_kind="UPSTREAM_TENDER",
        kind_terms=kinds.canonical_terms(parsed),
        notes="{}",
        contract_price_gbp_mwh=None,
        contract_price_currency=None,
    )


def test_an_index_floats_until_the_window_it_is_read_over_has_closed() -> None:
    day_ahead = _tender(TODAY, index="NBP day-ahead")
    # Today's day-ahead price was published yesterday; a later gas day's is still to come.
    assert floating_indexes(day_ahead, TODAY, TODAY) == []
    assert floating_indexes(day_ahead, TODAY + timedelta(days=1), TODAY) == [("NBP", 1.0)]
    month_ahead = _tender(TODAY, index="TTF month-ahead")
    # November's month-ahead index closed in October; December's is still being read.
    assert floating_indexes(month_ahead, date(2026, 11, 25), TODAY) == []
    assert floating_indexes(month_ahead, date(2026, 12, 2), TODAY) == [("TTF", 1.0)]
    fixed = _tender(TODAY, price_type="fixed", index=None, fixed_price=62.0, differential=0.0)
    assert floating_indexes(fixed, TODAY + timedelta(days=1), TODAY) == []
    # A price off Henry Hub moves with no European hub.
    cargo = SimpleNamespace(
        contract_kind="LNG_CARGO",
        kind_terms=kinds.canonical_terms(
            kinds.parse_terms("LNG_CARGO", examples.cargo_terms(TODAY))
        ),
        notes="{}",
        contract_price_gbp_mwh=None,
        contract_price_currency=None,
    )
    assert floating_indexes(cargo, date(2027, 1, 12), TODAY) == []
    # A contract with no readable terms is taken as fixed.
    unknown = SimpleNamespace(
        contract_kind="UPSTREAM_TENDER",
        kind_terms={"schema": "nothing"},
        notes="not json",
        contract_price_gbp_mwh=None,
        contract_price_currency=None,
    )
    assert floating_indexes(unknown, TODAY, TODAY) == []


def test_gas_bought_at_an_index_not_published_is_not_open_at_that_hub(engine) -> None:
    from eurogas_nexus.db.models import UpstreamResourceContractRecord

    with Session(engine) as session:
        # The seeded tender (NBP day-ahead less a discount) with its period begun.
        row = session.get(UpstreamResourceContractRecord, "demo-tender-skarv")
        terms = kinds.parse_terms(
            "UPSTREAM_TENDER", {**row.kind_terms, "period_start": "2026-11-01"}
        )
        base = kinds.derive_base_fields("UPSTREAM_TENDER", terms)
        row.kind_terms = kinds.canonical_terms(terms)
        row.gas_year = base["gas_year"]
        row.contract_price_gbp_mwh = base["contract_price_gbp_mwh"]
        session.commit()
        _hedge(session, -30_000, hub="NBP")
        composed, best = _planned(session)
        (found,) = hedge_rows(composed, best)

    floats = {item["day"] for item in composed.indexed}
    assert {
        (item["side"], item["flow"], item["hub"], item["weight"]) for item in composed.indexed
    } == {("in", TENDER, "NBP", 1.0), ("in", BEACH, "NBP", 1.0)}
    # Every gas day after today: today's index is published.
    assert floats == {day.isoformat() for day in DAYS[1:]}
    taken = sum(
        mwh
        for day in best.days
        if day.day > TODAY
        for flow, mwh in day.takes
        if flow in (TENDER, BEACH)
    )
    assert taken > 0
    # The tender's gas and the beach gas are sold at NBP and paid at NBP's index: the two cancel.
    assert found["indexed_mwh"] == pytest.approx(-taken, abs=0.01)
    assert found["traded_mwh"] == pytest.approx(_still_traded(best, "NBP"), abs=0.01)
    assert found["exposure_mwh"] == pytest.approx(_still_traded(best, "NBP") - taken, abs=0.01)
    assert whole_book.given_document(composed)["indexed"] == composed.indexed


def test_the_plan_kept_shows_the_hedges_and_tells_only_a_hedge_that_lost_its_gas(engine) -> None:
    with Session(engine) as session:
        first = whole_book.rerun(session, trigger="first", now=NOW)
        session.commit()
        event_before = whole_book.book_event(session, now_utc=NOW).payload["lines_digest"]

        _hedge(session, -30_000)
        event_open = whole_book.book_event(session, now_utc=NOW).payload["lines_digest"]
        opened = whole_book.rerun(
            session, trigger="book.changed book:gas-days", now=NOW + timedelta(minutes=1)
        )
        session.commit()
        with firm_wide_scope():
            shown_open = whole_book_view.plan_view(session, now=NOW)["plan"]["hedges"]
        told_open = len(_told(session))

        # The same plan and the same hedge: nothing to keep.
        again = whole_book.rerun(session, trigger="manual", now=NOW + timedelta(minutes=2))
        _hedge(session, -32_100)
        resized = whole_book.rerun(
            session, trigger="book.changed book:gas-days", now=NOW + timedelta(minutes=3)
        )
        session.commit()
        with firm_wide_scope():
            shown_resized = whole_book_view.plan_view(session, now=NOW)["plan"]["hedges"]
        told_resized = len(_told(session))

        _hedge(session, -60_000)
        over = whole_book.rerun(
            session, trigger="book.changed book:gas-days", now=NOW + timedelta(minutes=4)
        )
        session.commit()
        with firm_wide_scope():
            shown_over = whole_book_view.plan_view(session, now=NOW)["plan"]["hedges"]
        notices = _told(session)
        runs = _runs(session)

    assert first["status"] == "recorded" and first["notified"] is True
    # A hedge recorded against a cargo is a change of the book.
    assert event_open != event_before
    # The plan is the same one: it is kept with its hedges and not told again.
    assert opened["status"] == "recorded" and opened["digest"] == first["digest"]
    assert (opened["decision"], opened["notified"]) == ("duplicate", False)
    assert told_open == 1
    assert [(row["state"], row["hedged_mwh"]) for row in shown_open] == [("open", -14_000.0)]
    assert again["status"] == "unchanged"
    assert (resized["decision"], resized["notified"]) == ("duplicate", False)
    assert told_resized == 1
    assert [(row["state"], row["hedged_mwh"]) for row in shown_resized] == [("open", -14_980.0)]
    # A hedge with no gas behind part of it is news: the plan's digest moves and it is told.
    assert over["status"] == "recorded" and over["digest"] != first["digest"]
    assert (over["decision"], over["notified"]) == ("notified", True)
    assert [row["state"] for row in shown_over] == ["over"]
    assert len(notices) == 2
    assert "has no gas of this plan behind it; buying that much back" in notices[-1].body
    assert "A hedge is the desk's own decision and is not a step of this plan." in notices[-1].body
    assert "Nothing was traded or booked." in notices[-1].body
    assert len(runs) == 4
    assert (
        runs[0].output_snapshot["hedges"] == [] and runs[0].output_snapshot["hedge_digest"] is None
    )
    assert runs[-1].input_snapshot["paper"][0]["label"] == "Hedge on Northwind"


@pytest.mark.usefixtures("month_priced")
def test_a_what_if_shows_the_hedge_a_cancelled_cargo_leaves_behind(engine) -> None:
    with Session(engine) as session:
        _seed_module().seed_lng_disruption_case(session, NOW)
        session.commit()
        composed = whole_book.compose(session, now=NOW)
        (terminal,) = composed.terminals
        hub = terminal["hub"]
        # Sold paper against the late cargo at the hub its terminal feeds: 60,000 MWh a gas
        # day for November, 840,000 over the plan's 14.
        _hedge(session, -1_800_000, hub=hub, cargo="demo-lng-a", link="hedge-late")
        composed = whole_book.compose(session, now=NOW)
        with_cargo = hedge_rows(composed, optimise(composed.book).best)
        found = asking.answer(
            composed, changes=[{"kind": "cancel", "target": "in:cargo:demo-lng-a"}]
        )

    (before,) = [row for row in with_cargo if row["hub"] == hub]
    (after,) = [row for row in found["plan"]["hedges"] if row["hub"] == hub]
    assert before["hedged_mwh"] == after["hedged_mwh"] == -840_000.0
    # With the cargo the plan sells more at the hub than is hedged.
    assert before["state"] == "open" and before["exposure_mwh"] > 840_000
    # Without it the plan sells less there: part of the hedge has no gas behind it.
    assert after["state"] == "over"
    assert after["excess_mwh"] == pytest.approx(840_000 - after["exposure_mwh"], abs=0.01)
    assert after["close"]["side"] == "buy"
    assert after["hedges"][0]["label"].startswith("Hedge on ")
