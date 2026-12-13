"""The whole-book plan counts what trading at a hub costs in fees (WB-15).

The fee to trade one MWh (exchange, clearing, broker) is read from the approved assumption
set in force on the gas day (``trading.fee``): the set of the hub's own books first, then the
organisation's. A purchase costs the ask plus the fee and a sale brings the bid less the fee,
so a trade that does not pay its fees is not planned. A hub with no fee held is traded at its
quote and the plan says so; a fee is never estimated.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    AssumptionSetRecord,
    AssumptionSetVersionRecord,
    AssumptionValueRecord,
)
from eurogas_nexus.domain.valuation.assumptions import AssumptionValue, values_digest
from eurogas_nexus.optimization.whole_book import optimise

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)
DAYS = tuple(TODAY + timedelta(days=offset) for offset in range(14))
HUBS = ("CEGH", "NBP", "TTF")
ZEE = "Zeebrugge terminal"


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_trade_fees", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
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


def _approve(
    session,
    set_id: str,
    name: str,
    book: str | None,
    values: dict[str, tuple[str, str]],
    *,
    version: int = 1,
) -> None:
    """An approved version of an assumption set: ``{key: (value, currency)}``."""

    held = [
        AssumptionValue(key=key, value=Decimal(value), unit=f"{currency}/MWh", currency=currency)
        for key, (value, currency) in values.items()
    ]
    if session.get(AssumptionSetRecord, set_id) is None:
        session.add(
            AssumptionSetRecord(
                set_id=set_id,
                name=name,
                book_id=book,
                description="Test values.",
                created_by="test",
                created_at_utc=NOW,
            )
        )
        session.flush()
    version_id = f"{set_id}-v{version}"
    session.add(
        AssumptionSetVersionRecord(
            version_id=version_id,
            set_id=set_id,
            version=version,
            effective_from=date(2026, 1, 1),
            effective_to=None,
            review_state="approved",
            note="Test values.",
            values_sha256=values_digest(held),
            created_by="test",
            created_at_utc=NOW,
            approved_by="test.risk",
            approved_at_utc=NOW + timedelta(minutes=version),
        )
    )
    session.flush()
    for item in held:
        session.add(
            AssumptionValueRecord(
                version_id=version_id,
                key=item.key,
                value=item.value,
                unit=item.unit,
                currency=item.currency,
                range_low=None,
                range_high=None,
                note="",
            )
        )
    session.commit()


def _house_fee(session, fee: str = "0.05") -> None:
    """The organisation's own set: one fee to trade for every hub with none of its own."""

    _approve(session, "test-house", "House trading", None, {"trading.fee": (fee, "EUR")})


def _traded_mwh(plan) -> float:
    return sum(mwh for day in plan.days for _hub, mwh in (*day.buys, *day.sells))


def test_a_hub_with_no_fee_held_is_traded_at_its_quote_and_the_plan_says_so(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)

    assert {m.node for m in composed.book.markets} == set(HUBS)
    assert all(m.fee_per_mwh == 0.0 for m in composed.book.markets)
    assert composed.trade_fees == []
    assert "trade_fees" not in whole_book.given_document(composed)
    assert (
        "No fee to trade is held for CEGH, NBP, TTF on 17 Nov to 30 Nov; trades there are "
        "counted at the quote."
    ) in composed.left_out
    assert not any("fee to trade" in text for text in composed.assumptions)
    assert optimise(composed.book).best.money.trade_fees == 0.0


def test_the_fee_is_read_from_the_approved_assumptions_and_counted(engine) -> None:
    with Session(engine) as session:
        before = optimise(whole_book.compose(session, now=NOW).book).best
        _house_fee(session)
        composed = whole_book.compose(session, now=NOW)
    after = optimise(composed.book).best

    assert {(m.node, m.day) for m in composed.book.markets} == {
        (hub, day) for hub in HUBS for day in DAYS
    }
    assert all(m.fee_per_mwh == 0.05 for m in composed.book.markets)
    assert composed.trade_fees == [
        {"hub": hub, "source": "House trading v1", "currency": "EUR", "fee": 0.05} for hub in HUBS
    ]
    assert whole_book.given_document(composed)["trade_fees"] == composed.trade_fees
    assert (
        "A hub trade counts the fee to trade, on what is bought and on what is sold, from the "
        "approved assumption set: EUR 0.05 a MWh at CEGH, NBP, TTF (House trading v1)."
    ) in composed.assumptions
    assert not any("fee to trade" in text for text in composed.left_out)
    # The fee is its own part of the plan's money, on every MWh bought and sold at a hub.
    assert after.money.trade_fees == pytest.approx(0.05 * _traded_mwh(after), abs=0.01)
    assert after.money.trade_fees > 0
    # The plan with the fee is worth less, and no less than the old plan after paying the fee.
    assert before.value - 0.05 * _traded_mwh(before) - 0.01 <= after.value < before.value
    # The steps still show the hub's own quote.
    market = next(m for m in composed.book.markets if (m.node, m.day) == ("TTF", TODAY))
    assert {a.price_per_mwh for a in after.actions if (a.where, a.first_day) == ("TTF", TODAY)} <= {
        market.bid,
        market.ask,
    }


def test_a_books_own_fee_comes_first_and_is_counted_in_the_plans_currency(engine) -> None:
    with Session(engine) as session:
        _house_fee(session)
        # The NBP book's own set, a version approved after the seeded one, with its fee in
        # sterling beside its cash-out premium and discount.
        _approve(
            session,
            _seed_module().DEMO_CASH_OUT[0][0],
            "UK NBP balancing",
            "demo-uk-nbp",
            {
                "balancing.short_premium": ("1.5", "GBP"),
                "balancing.long_discount": ("1.2", "GBP"),
                "trading.fee": ("0.02", "GBP"),
            },
            version=2,
        )
        composed = whole_book.compose(session, now=NOW)

    fees = {(m.node, m.day): m.fee_per_mwh for m in composed.book.markets}
    # No book has gas at CEGH: the organisation's fee. The NBP book's own fee is counted at
    # NBP, and at TTF too, where it has gas and the TTF book's own set holds no fee.
    assert fees[("CEGH", TODAY)] == 0.05
    assert fees[("NBP", TODAY)] / 0.02 == pytest.approx(1.1723, rel=1e-3)
    assert fees[("TTF", TODAY)] == fees[("NBP", TODAY)]
    assert composed.trade_fees == [
        {"hub": "CEGH", "source": "House trading v1", "currency": "EUR", "fee": 0.05},
        {"hub": "NBP", "source": "UK NBP balancing v2", "currency": "GBP", "fee": 0.02},
        {"hub": "TTF", "source": "UK NBP balancing v2", "currency": "GBP", "fee": 0.02},
    ]
    assert (
        "A hub trade counts the fee to trade, on what is bought and on what is sold, from the "
        "approved assumption set: EUR 0.05 a MWh at CEGH (House trading v1); GBP 0.02 a MWh "
        "at NBP, TTF (UK NBP balancing v2)."
    ) in composed.assumptions
    # The cash-out premium is still read from the same book's set.
    assert composed.cash_out[0]["source"] == "UK NBP balancing v2"


def test_gas_left_in_a_terminal_tank_is_valued_after_the_fee_to_sell_it(engine) -> None:
    with Session(engine) as session:
        _seed_module().seed_lng_disruption_case(session, NOW)
        session.commit()
        before = whole_book.compose(session, now=NOW)
        _house_fee(session)
        composed = whole_book.compose(session, now=NOW)

    def tank(found):
        return next(s for s in found.book.stores if s.store_id == "tank:demo-d1-zee")

    assert tank(composed).closing_value_per_mwh == pytest.approx(
        tank(before).closing_value_per_mwh - 0.05, abs=1e-6
    )
    assert any(
        text.startswith(f"{ZEE}: gas left in the tank") and text.endswith("less the fee to trade.")
        for text in composed.assumptions
    )
    assert not any("less the fee to trade" in text for text in before.assumptions)


def test_the_fee_counted_is_kept_with_the_stored_run(engine) -> None:
    with Session(engine) as session:
        _house_fee(session)
        whole_book.rerun(session, trigger="assumption.changed", now=NOW)
        session.commit()
        run = whole_book.latest(session)
        given, out = run.input_snapshot, run.output_snapshot

    assert [item["hub"] for item in given["trade_fees"]] == list(HUBS)
    assert given["book"]["markets"][0]["fee_per_mwh"] == 0.05
    assert out["plans"][0]["money"]["trade_fees"] > 0
