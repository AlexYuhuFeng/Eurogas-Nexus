"""A two-week plan to the month's end is priced from the strips the desk trades (owner, 2026-12-13).

Observed on the demo on 13 Dec: the plan's gas days after tomorrow were priced from the
December month's last close, 30 EUR a MWh below the balance-of-month quote beside it. A gas
day with no quote of its own is now priced from the narrowest strip that delivers it.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.db.base import Base
from eurogas_nexus.domain.valuation.snapshot import InputKind, missing

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 18, 9, 42, tzinfo=UTC)  # a Friday: the plan runs to 31 Dec
TODAY = NOW.date()
DAYS = tuple(TODAY + timedelta(days=offset) for offset in range(14))


@pytest.fixture()
def engine(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'desk.sqlite').as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "1")
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_strips", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
    )
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    with Session(engine) as session:
        seed.seed(session, NOW, history_days=5)
        session.commit()
    return engine


def _mids(composed, hub: str) -> dict[date, float]:
    return {m.day: (m.bid + m.ask) / 2 for m in composed.book.markets if m.node == hub}


def test_a_plan_to_the_months_end_has_no_price_cliff_where_a_strip_is_quoted(engine):
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
    assert DAYS[-1] == date(2026, 12, 31)
    mids = _mids(composed, "TTF")
    assert sorted(mids) == list(DAYS)
    basis = {day: composed.market_basis[f"TTF:{day.isoformat()}"] for day in DAYS}
    # Today and Monday (Friday's day-ahead) have their own quotes; the weekend is priced from
    # the weekend strip; every other day of the month from the balance of month.
    assert basis[TODAY] == "gas day"
    assert {basis[date(2026, 12, 19)], basis[date(2026, 12, 20)]} == {"weekend"}
    assert {basis[day] for day in DAYS if day >= date(2026, 12, 22)} == {"balance of month"}
    assert "month" not in basis.values()
    # One strip, one price on each of its gas days.
    assert len({round(mids[day], 6) for day in DAYS if basis[day] == "balance of month"}) == 1
    # No cliff: next to each other, the gas days differ by what the prompt curve does.
    steps = [abs(mids[b] - mids[a]) for a, b in zip(DAYS, DAYS[1:], strict=False)]
    assert max(steps) < 3.0, steps
    said = [text for text in composed.assumptions if "no price of its own" in text]
    assert said == [
        "A gas day with no price of its own is planned at the price of the shortest product "
        "quoted that delivers it (the weekend, else the balance of the month), one price for "
        "each of its gas days."
    ]


def test_without_a_strip_the_days_are_planned_at_the_month_as_before(engine, monkeypatch):
    def no_strip(self, key, hub, day, side):
        return missing(key, InputKind.PRICE, f"{hub} strip for {day} {side}")

    monkeypatch.setattr(
        "eurogas_nexus.application.valuation_snapshot.LiveSnapshotReader._load_strip_price",
        no_strip,
    )
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
    basis = {day: composed.market_basis[f"TTF:{day.isoformat()}"] for day in DAYS}
    assert {basis[day] for day in DAYS if day >= date(2026, 12, 22)} == {"month"}
    assert (
        "A gas day with no price of its own is planned at the month's price. A month already "
        "in delivery no longer trades: its price is its last close." in composed.assumptions
    )
