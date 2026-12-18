"""Gas the whole-book plan leaves out of balance is settled at cash-out (WB-14).

Gas the book must take and cannot place, and firm gas with no recorded penalty that it cannot
cover, is left to the system operator's cash-out. The run prices it as Gas days does: the
operator's published cash-out where held, else the approved assumption set, over the hub's
price of the gas day. An imbalance is told with its price beside the plan; it is never a step.
"""

from __future__ import annotations

import importlib.util
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import gas_day, whole_book_view
from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.application import whole_book_what_if as asking
from eurogas_nexus.application.whole_book_hedges import hedge_rows
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import NotificationOutboxRecord
from eurogas_quant.optimization.whole_book import optimise

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)
DAYS = tuple(TODAY + timedelta(days=offset) for offset in range(14))
#: The simulated desk's TTF bid and ask for today's gas day, and its approved TTF premiums.
TTF_MIDDLE = (38.095 + 38.175) / 2
TTF_SHORT_PREMIUM, TTF_LONG_DISCOUNT = 1.8, 1.4
#: Today's firm gas at TTF that no line covers: 50 MWh more than the route to NBP takes away
#: when it flows nothing, and the 7 of 24 hours of its 400 MWh schedule that have already
#: flowed by the time a re-nomination handed in at 09:42 UTC takes effect.
SHORT = round(50.0 + 400.0 * 7 / 24, 3)


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_cash_out", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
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


def _told(session) -> list[NotificationOutboxRecord]:
    return (
        session.query(NotificationOutboxRecord)
        .filter(NotificationOutboxRecord.dedupe_key.like("whole_book:%"))
        .order_by(NotificationOutboxRecord.created_at_utc)
        .all()
    )


def _no_trade_at(monkeypatch, hub: str) -> None:
    """Nothing to buy or sell at ``hub``: its price stands, its depth is none."""

    quote = whole_book._Money.quote

    def closed(self, at, day, side):
        price, depth, basis = quote(self, at, day, side)
        return (price, 0.0 if at == hub else depth, basis)

    monkeypatch.setattr(whole_book._Money, "quote", closed)


def test_the_run_prices_an_imbalance_as_gas_days_does(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)

    # The basis per hub with a line of the book: the approved set of the hub's own books.
    assert composed.cash_out == [
        {
            "hub": "NBP",
            "basis": "assumption",
            "source": "UK NBP balancing v1",
            "currency": "GBP",
            "short_premium": 1.5,
            "long_discount": 1.2,
        },
        {
            "hub": "TTF",
            "basis": "assumption",
            "source": "NL TTF balancing v1",
            "currency": "EUR",
            "short_premium": TTF_SHORT_PREMIUM,
            "long_discount": TTF_LONG_DISCOUNT,
        },
    ]
    assert whole_book.given_document(composed)["cash_out"] == composed.cash_out
    # A price for every gas day of the plan at both hubs, around the middle of bid and ask.
    prices = {(item.node, item.day): item for item in composed.book.cash_out}
    assert set(prices) == {(hub, day) for hub in ("NBP", "TTF") for day in DAYS}
    ttf = prices[("TTF", TODAY)]
    assert ttf.long_price == pytest.approx(TTF_MIDDLE - TTF_LONG_DISCOUNT, abs=1e-6)
    assert ttf.short_price == pytest.approx(TTF_MIDDLE + TTF_SHORT_PREMIUM, abs=1e-6)
    # NBP's premiums are in sterling: they are counted in the plan's euros at the day's rate.
    nbp = prices[("NBP", TODAY)]
    market = next(m for m in composed.book.markets if (m.node, m.day) == ("NBP", TODAY))
    assert (nbp.short_price - nbp.long_price) / (1.5 + 1.2) == pytest.approx(1.1723, rel=1e-3)
    assert nbp.long_price < market.bid < market.ask < nbp.short_price
    assert any("left to cash-out" in text for text in composed.assumptions)
    # No line of the book sits at CEGH: nothing is said about a premium it does not need.
    assert not any("cash-out" in text for text in composed.left_out)


def test_the_published_cash_out_comes_before_the_assumption_set(engine, monkeypatch) -> None:
    def published(_session, hub, day):
        assert day == TODAY
        found = {
            "TTF": {"short_premium": 2.5, "long_discount": 2.0, "currency": "EUR"},
            # A publication in another currency than the hub's is not read as its premium.
            "NBP": {"short_premium": 9.0, "long_discount": 9.0, "currency": "EUR"},
        }.get(hub)
        return found and found | {"gas_day": "2026-11-16", "source_system": "TSO balancing"}

    monkeypatch.setattr(gas_day, "_published_cash_out", published)
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)

    basis = {item["hub"]: item for item in composed.cash_out}
    assert (basis["TTF"]["basis"], basis["TTF"]["source"]) == (
        "published",
        "TSO balancing, gas day 2026-11-16",
    )
    assert (basis["NBP"]["basis"], basis["NBP"]["short_premium"]) == ("assumption", 1.5)
    ttf = next(i for i in composed.book.cash_out if (i.node, i.day) == ("TTF", TODAY))
    assert (ttf.long_price, ttf.short_price) == (
        pytest.approx(TTF_MIDDLE - 2.0, abs=1e-6),
        pytest.approx(TTF_MIDDLE + 2.5, abs=1e-6),
    )


def test_a_hub_with_no_premium_held_is_said_and_left_unpriced(engine, monkeypatch) -> None:
    held = gas_day.cash_out_assumption

    def none_for_ttf(session, books, hub, day, memo=None):
        return None if hub == "TTF" else held(session, books, hub, day, memo=memo)

    monkeypatch.setattr(gas_day, "cash_out_assumption", none_for_ttf)
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)

    assert {item.node for item in composed.book.cash_out} == {"NBP"}
    assert (
        "TTF: no cash-out premium held for 17 Nov to 30 Nov; gas left long there is not valued "
        "and firm gas is served ahead of everything else"
    ) in composed.left_out
    # As before cash-out was priced at TTF: doing nothing new leaves firm gas short there
    # with no amount on it, and the gas no line takes there long and unvalued. Gas with a
    # price for being short is given up first: the route to NBP is held back for the hours
    # left, and NBP's own firm gas is left to cash-out instead.
    nothing_new = next(plan for plan in result.plans if plan.key == "held")
    assert nothing_new.unpenalised_short_mwh == pytest.approx(SHORT, abs=0.01)
    assert {item.label for item in nothing_new.shortfalls} == {"Groningen city-gate offtake"}
    assert {item.node for item in nothing_new.unplaced} == {"TTF"}
    assert {item.node for item in nothing_new.imbalances} == {"NBP"}
    assert "PENALTY_NOT_RECORDED" in result.warnings


def test_an_imbalance_the_best_plan_leaves_is_told_with_its_price(engine, monkeypatch) -> None:
    _no_trade_at(monkeypatch, "TTF")
    with Session(engine) as session:
        first = whole_book.rerun(session, trigger="book.changed book:gas-days", now=NOW)
        session.commit()
        again = whole_book.rerun(session, trigger="book.changed book:gas-days", now=NOW)
        session.commit()
        (told,) = _told(session)
        run = whole_book.latest(session)
        view = whole_book_view.plan_view(session, now=NOW)["plan"]

    assert (first["status"], again["status"]) == ("recorded", "unchanged")
    stored = run.output_snapshot
    best = stored["plans"][0]
    # With nothing to trade at TTF, 167 MWh of today's firm gas there is covered by no line or
    # route: it is delivered and settled at TTF's price of the day plus the premium.
    short = [row for row in best["imbalances"] if row["side"] == "short"]
    assert [(row["node"], row["first_day"], row["last_day"]) for row in short] == [
        ("TTF", "2026-11-17", "2026-11-17")
    ]
    assert short[0]["mwh_per_day"] == pytest.approx(SHORT, abs=1e-3)
    assert short[0]["price_per_mwh"] == pytest.approx(TTF_MIDDLE + TTF_SHORT_PREMIUM, abs=1e-6)
    assert short[0]["amount"] == pytest.approx(-SHORT * (TTF_MIDDLE + TTF_SHORT_PREMIUM), abs=0.01)
    assert best["money"]["cash_out_paid"] == pytest.approx(-short[0]["amount"], abs=0.01)
    # Gas that must be taken at TTF on later days and has no route out is paid the long price.
    long_rows = [row for row in best["imbalances"] if row["side"] == "long"]
    assert long_rows and {row["node"] for row in long_rows} == {"TTF"}
    assert best["money"]["cash_out_received"] == pytest.approx(
        sum(row["amount"] for row in long_rows), abs=0.05
    )
    assert best["unplaced_mwh"] == 0 and best["unpenalised_short_mwh"] == 0
    assert "PENALTY_NOT_RECORDED" not in stored["warnings"]

    # The trader is told each imbalance once, with its price and what it comes to.
    lines = told.body.splitlines()
    assert "Left to cash-out at TTF: short 167 MWh, 17 Nov, at 39.935 (EUR -6,656)." in lines
    assert any(line.startswith("Left to cash-out at TTF: long ") for line in lines)
    assert not any(line.startswith(("Left long at", "Still short")) for line in lines)
    assert not any(line.startswith("- ") and "cash-out" in line for line in lines)
    # A firm delivery the book does not cover is a physical matter for the desk.
    assert told.severity == "warning"

    # The screen reads the same rows, nearest gas day first, and the total beside each option.
    option = view["plans"][0]
    assert [row["first_day"] for row in option["imbalances"]] == sorted(
        row["first_day"] for row in option["imbalances"]
    )
    assert option["imbalances"][0] == {
        "node": "TTF",
        "side": "short",
        "first_day": "2026-11-17",
        "last_day": "2026-11-17",
        "mwh_per_day": pytest.approx(SHORT, abs=1e-3),
        "price_per_mwh": pytest.approx(39.935, abs=1e-6),
        "amount": pytest.approx(-SHORT * 39.935, abs=0.01),
    }
    assert option["imbalance_mwh"] == pytest.approx(
        best["imbalance_long_mwh"] + best["imbalance_short_mwh"], abs=1e-3
    )
    # The totals by side are the run's own figures, passed on as stored: the screen states
    # them without adding the rows up.
    assert option["cash_out"] == {
        "long_mwh": best["imbalance_long_mwh"],
        "short_mwh": best["imbalance_short_mwh"],
        "received": best["money"]["cash_out_received"],
        "paid": best["money"]["cash_out_paid"],
    }
    assert option["cash_out"]["received"] == pytest.approx(
        sum(row["amount"] for row in option["imbalances"] if row["side"] == "long"), abs=0.05
    )
    # No step of the plan is an imbalance: it is what is left when the steps are taken.
    assert not any("cash" in row["kind"] for row in view["now"]["steps"])


def test_a_new_imbalance_is_a_new_plan_to_tell(engine, monkeypatch) -> None:
    with Session(engine) as session:
        whole_book.rerun(session, trigger="book.changed book:gas-days", now=NOW)
        session.commit()
        composed = whole_book.compose(session, now=NOW)
        before = optimise(composed.book)
        _no_trade_at(monkeypatch, "TTF")
        after = optimise(whole_book.compose(session, now=NOW).book)
        kept = whole_book.rerun(session, trigger="book.changed book:gas-days", now=NOW)
        session.commit()
        told = _told(session)

    assert before.best.imbalances == () and after.best.imbalances
    assert whole_book.plan_digest(before) != whole_book.plan_digest(after)
    assert kept["status"] == "recorded" and len(told) == 2
    assert not whole_book._idle(composed, after)


def test_a_what_if_says_the_gas_it_leaves_to_cash_out(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
    found = asking.answer(composed, limits={"hubs": ["NBP"]})

    # Trading only at NBP leaves TTF's gas to routes and to cash-out, and costs the book.
    assert found["before"]["imbalance_mwh"] == 0
    assert found["after"]["imbalance_mwh"] > 20000
    assert found["impact"]["imbalance_mwh"] == found["after"]["imbalance_mwh"]
    assert found["impact"]["amount"] < 0
    assert (found["impact"]["short_mwh"], found["impact"]["unplaced_mwh"]) == (0.0, 0.0)
    best = found["plan"]["plans"][0]
    assert best["imbalance_mwh"] == found["after"]["imbalance_mwh"]
    assert {(row["node"], row["side"]) for row in best["imbalances"]} == {
        ("TTF", "long"),
        ("TTF", "short"),
    }
    assert all(row["amount"] > 0 for row in best["imbalances"] if row["side"] == "long")
    # The what-if's plan carries the same totals by side as a stored plan does.
    assert best["cash_out"]["long_mwh"] + best["cash_out"]["short_mwh"] == pytest.approx(
        best["imbalance_mwh"], abs=1e-3
    )
    assert best["cash_out"]["received"] > 0


def test_a_plan_with_nothing_left_to_cash_out_carries_no_totals() -> None:
    plan = {"key": "held", "rank": 1, "value": 10.0, "value_vs_best": 0.0, "days": []}
    view = whole_book_view.plan_document({}, {"plans": [plan]})
    assert view["plans"][0]["cash_out"] is None
    assert view["plans"][0]["imbalance_mwh"] == 0


def test_gas_left_to_cash_out_is_exposure_at_the_hub_like_a_trade(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
    # A swap sold at TTF over the plan's gas days, set against doing nothing new: the only
    # gas of that plan at TTF's price of the day is what it leaves to cash-out there.
    paper = {
        "hub": "TTF",
        "label": "TTF swap",
        "first_day": DAYS[0].isoformat(),
        "last_day": DAYS[-1].isoformat(),
        "mwh_per_day": -1000.0,
    }
    nothing_new = next(plan for plan in result.plans if plan.key == "held")
    (row,) = hedge_rows(replace(composed, paper=[paper], indexed=[]), nothing_new)
    settled = sum(mwh for day in nothing_new.days for hub, mwh in day.imbalance if hub == "TTF")
    assert settled > 0 and row["exposure_mwh"] == pytest.approx(settled, abs=0.01)
    assert row["hedged_mwh"] == pytest.approx(-14000.0, abs=0.01)
