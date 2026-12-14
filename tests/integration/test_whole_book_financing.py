"""The whole-book plan counts what money costs over the wait for a payment (WB-22).

What a gas day settles is taken as paid on the 20th of the month after it. Where the plan's
gas days, or the stock it leaves at the end, fall in two delivery months, the later month's
money counts for less by the organisation's approved financing rate (``financing.rate``) over
the days between the two payment dates, so gas bought for one month and kept for the next has
to earn the wait. With no rate approved the money counts in full and the plan says so; a
plan inside one delivery month is not touched.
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
from eurogas_nexus.optimization.whole_book import Worth, optimise
from tests.integration.whole_book_pricing import month_priced  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
#: The plan's gas days run to the month's last day: only the stock left at the end is for the
#: next month.
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
#: The plan's gas days run over the month end.
OVER = datetime(2026, 11, 24, 9, 42, tzinfo=UTC)
#: The plan's gas days and the day after them are all in one month.
INSIDE = datetime(2026, 11, 10, 9, 42, tzinfo=UTC)
#: 31 days between 20 December and 20 January at 5% a year, simple interest over 365 days.
FACTOR = 0.9957713818
CAVERN = "storage:demo-storage-cegh"
NO_RATE = "No financing rate is approved, so money paid later counts in full: "


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_financing", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _desk(tmp_path, monkeypatch, now: datetime):
    url = f"sqlite+pysqlite:///{(tmp_path / 'desk.sqlite').as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "1")
    with Session(engine) as session:
        _seed_module().seed(session, now, history_days=5)
        session.commit()
    return engine


@pytest.fixture()
def engine(tmp_path, monkeypatch):
    return _desk(tmp_path, monkeypatch, NOW)


def _approve_rate(session, pct: str, *, now: datetime = NOW, version: int = 1) -> None:
    """The organisation's set, approved after the seeded one, with a financing rate."""

    held = [AssumptionValue(key="financing.rate", value=Decimal(pct), unit="%/yr", currency=None)]
    if session.get(AssumptionSetRecord, "test-house") is None:
        session.add(
            AssumptionSetRecord(
                set_id="test-house",
                name="House",
                book_id=None,
                description="Test values.",
                created_by="test",
                created_at_utc=now,
            )
        )
        session.flush()
    version_id = f"test-house-v{version}"
    session.add(
        AssumptionSetVersionRecord(
            version_id=version_id,
            set_id="test-house",
            version=version,
            effective_from=date(2026, 1, 1),
            effective_to=None,
            review_state="approved",
            note="Test values.",
            values_sha256=values_digest(held),
            created_by="test",
            created_at_utc=now,
            approved_by="test.risk",
            approved_at_utc=now + timedelta(minutes=version),
        )
    )
    session.flush()
    session.add(
        AssumptionValueRecord(
            version_id=version_id,
            key="financing.rate",
            value=Decimal(pct),
            unit="%/yr",
            currency=None,
            range_low=None,
            range_high=None,
            note="",
        )
    )
    session.commit()


def _left(plan) -> float:
    """What the plan leaves in the cavern at the end of its last gas day."""

    return dict(plan.days[-1].stock)[CAVERN]


def test_with_no_rate_approved_the_money_counts_in_full_and_the_plan_says_so(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)

    assert composed.book.worth == ()
    assert composed.financing == {}
    assert "financing" not in whole_book.given_document(composed)
    assert (
        NO_RATE + "the stock left at the end, paid on 20 Jan, 31 days after 20 Dec."
    ) in composed.left_out
    assert not any("financing rate" in text for text in composed.assumptions)
    assert optimise(composed.book).best.money.financing == 0.0


def test_stock_left_for_the_next_month_counts_for_less_at_the_approved_rate(engine) -> None:
    with Session(engine) as session:
        before = optimise(whole_book.compose(session, now=NOW).book).best
        _approve_rate(session, "5")
        composed = whole_book.compose(session, now=NOW)
    after = optimise(composed.book).best

    # The gas days are all November's, paid on 20 December; the stock left at the end is
    # valued for 1 December, paid on 20 January.
    assert composed.book.worth == (Worth(date(2026, 12, 1), FACTOR),)
    assert composed.financing == {
        "rate_pct": 5.0,
        "source": "House v1",
        "first_paid_on": "2026-12-20",
        "later": [
            {
                "paid_on": "2027-01-20",
                "days_later": 31,
                "worth": FACTOR,
                "gas_days": [],
                "closing_stock": True,
            }
        ],
    }
    assert whole_book.given_document(composed)["financing"] == composed.financing
    assert (
        "Money paid later counts for less, at the financing rate of 5% a year (House v1): "
        "0.42% less for the stock left at the end, paid on 20 Jan, 31 days after 20 Dec. A "
        "gas day is taken as paid on the 20th of the month after it."
    ) in composed.assumptions
    assert not any("financing rate" in text for text in composed.left_out)
    # At 5% a year filling the cavern for December still pays: the same plan, every part of
    # its money as it is invoiced, and the wait as its own part.
    assert _left(after) == _left(before) > 62000.0
    assert after.money.closing_stock == before.money.closing_stock
    assert after.money.financing == pytest.approx(
        after.money.closing_stock * (1 - FACTOR), abs=0.01
    )
    assert after.value == pytest.approx(before.value - after.money.financing, abs=0.01)


@pytest.mark.usefixtures("month_priced")
def test_a_dearer_rate_stops_gas_being_bought_to_keep_for_the_next_month(engine) -> None:
    with Session(engine) as session:
        _approve_rate(session, "5")
        cheap = optimise(whole_book.compose(session, now=NOW).book).best
        _approve_rate(session, "20", version=2)
        composed = whole_book.compose(session, now=NOW)
    dear = optimise(composed.book).best

    assert composed.financing["rate_pct"] == 20.0 and composed.financing["source"] == "House v2"
    # At 20% a year December's price no longer pays for a month's wait: the cavern is left
    # as it stands and less is bought at its hub.
    assert _left(cheap) > 62000.0
    assert _left(dear) == pytest.approx(62000.0)
    assert dear.money.bought_at_hubs < cheap.money.bought_at_hubs


def test_gas_days_over_a_month_end_count_the_later_months_money_for_less(
    tmp_path, monkeypatch
) -> None:
    engine = _desk(tmp_path, monkeypatch, OVER)
    with Session(engine) as session:
        bare = whole_book.compose(session, now=OVER)
        _approve_rate(session, "5", now=OVER)
        composed = whole_book.compose(session, now=OVER)

    assert (
        NO_RATE + "01 Dec to 07 Dec and the stock left at the end, paid on 20 Jan, 31 days "
        "after 20 Dec."
    ) in bare.left_out
    # December's seven gas days and the day after the last, each at the same worth.
    assert composed.book.worth == tuple(Worth(date(2026, 12, day), FACTOR) for day in range(1, 9))
    assert composed.financing["later"] == [
        {
            "paid_on": "2027-01-20",
            "days_later": 31,
            "worth": FACTOR,
            "gas_days": ["2026-12-01", "2026-12-07"],
            "closing_stock": True,
        }
    ]
    assert any(
        "0.42% less for 01 Dec to 07 Dec and the stock left at the end, paid on 20 Jan" in text
        for text in composed.assumptions
    )
    plan = optimise(composed.book).best
    # What December's gas days sell is paid a month after November's: the wait is a cost.
    assert plan.money.financing > 0
    assert plan.value == pytest.approx(
        optimise(bare.book).best.value - plan.money.financing, rel=1e-3
    )


def test_a_plan_inside_one_delivery_month_is_not_touched(tmp_path, monkeypatch) -> None:
    engine = _desk(tmp_path, monkeypatch, INSIDE)
    with Session(engine) as session:
        bare = whole_book.compose(session, now=INSIDE)
        _approve_rate(session, "5", now=INSIDE)
        composed = whole_book.compose(session, now=INSIDE)

    # Every gas day and the day after the last are November's: one payment date, nothing to
    # count and nothing to say, with a rate approved or without.
    for found in (bare, composed):
        assert found.book.worth == ()
        assert found.financing == {}
        assert not any("financing rate" in text for text in (*found.assumptions, *found.left_out))
    assert composed.book == bare.book


def test_a_rate_of_zero_counts_nothing_and_says_nothing(engine) -> None:
    with Session(engine) as session:
        _approve_rate(session, "0")
        composed = whole_book.compose(session, now=NOW)

    assert composed.book.worth == ()
    assert composed.financing == {}
    assert not any("financing rate" in text for text in (*composed.assumptions, *composed.left_out))


def test_what_financing_counted_is_kept_with_the_stored_run(engine) -> None:
    with Session(engine) as session:
        _approve_rate(session, "5")
        whole_book.rerun(session, trigger="assumption.changed", now=NOW)
        session.commit()
        run = whole_book.latest(session)
        given, out = run.input_snapshot, run.output_snapshot

    assert given["financing"]["rate_pct"] == 5.0
    assert given["book"]["worth"] == [{"day": "2026-12-01", "factor": FACTOR}]
    assert out["plans"][0]["money"]["financing"] > 0
