"""A fresh demo seed writes a price history with no level step and no multi-day gap.

The price-history chart reads ``GET /api/market/observations?product=<hub> <label>`` one row
per gas day. After a re-seed every hub's month-ahead, every prompt product and every contract
the board lists (months, quarters, seasons, years) has a close on each day from its first to
today's, moving day on day by no more than the simulated market moves, and the board's quote
today follows on from the last close.
"""

from __future__ import annotations

import importlib.util
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import eurogas_nexus.db.models  # noqa: F401  (registers every table)
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import MarketObservationRecord, MarketQuoteRecord

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "seed_demo_desk.py"
NOW = datetime(2026, 12, 14, 9, tzinfo=UTC)
#: Largest day-on-day move of a close (the simulated prompt moves up to about 7.5 %).
MAX_DAILY_MOVE = 0.10


def _aware(value):
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def test_every_board_product_has_a_daily_history_without_a_step(monkeypatch):
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    spec = importlib.util.spec_from_file_location("seed_demo_desk", SCRIPT)
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        seed.seed(session, NOW, history_days=40)
        session.commit()
        history: dict[str, dict] = defaultdict(dict)
        for row in session.query(MarketObservationRecord).filter(
                MarketObservationRecord.source_system == seed.SOURCE,
                MarketObservationRecord.source_reference.in_(
                    ("demo:history", "demo:market", "demo:curve"))):
            history[row.product][_aware(row.observed_at_utc).date()] = row.price
        board = [row for row in session.query(MarketQuoteRecord).filter(
            MarketQuoteRecord.source_system == seed.SOURCE,
            MarketQuoteRecord.source_reference == "demo:market")]

    assert board
    products = {f"{hub} month-ahead" for hub, _currency in seed.DEMO_PRICE_HUBS}
    listed = {}
    for quote in board:
        meta = quote.metadata_json or {}
        name = f"{quote.hub} {meta['product_label']}"
        products.add(name)
        listed[name] = (quote.bid_price + quote.ask_price) / 2
    for product in sorted(products):
        days = sorted(history.get(product, {}))
        assert len(days) >= 10, product  # a listed contract keeps at least two weeks
        allowed = 2 if product.endswith(" BOM") else 1  # no BOM on a month's last day
        gaps = [(b - a).days for a, b in zip(days, days[1:], strict=False)]
        assert max(gaps) <= allowed, (product, gaps)
        prices = [history[product][day] for day in days]
        moves = [abs(b / a - 1) for a, b in zip(prices, prices[1:], strict=False)]
        assert max(moves) <= MAX_DAILY_MOVE, (product, max(moves))
        if product in listed and product.split(" ", 1)[1] not in ("WD", "DA"):
            # Today's board follows on from the last close (no level step to the quote). The
            # running prompt is quoted on the day's own path and may sit further from it.
            assert abs(listed[product] / prices[-1] - 1) <= MAX_DAILY_MOVE, product


def test_a_demo_that_stays_up_writes_each_days_close_once_the_day_has_ended(monkeypatch):
    """The hourly roll-forward (start_public_demo's demo-events round) writes the close of
    every day that has ended, once, at the level the history runs at, labelled simulated; a
    day still running has none yet (its prices are the board's and the feed's)."""

    from datetime import timedelta

    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    spec = importlib.util.spec_from_file_location("seed_demo_desk", SCRIPT)
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    started = datetime(2026, 12, 12, 0, 13, tzinfo=UTC)

    def closes(session, product):
        return {_aware(row.observed_at_utc).date(): row for row in session.query(
            MarketObservationRecord).filter(MarketObservationRecord.product == product,
                                            MarketObservationRecord.source_system == seed.SOURCE)
            if row.source_reference in ("demo:history", "demo:market")}

    with Session(engine) as session:
        seed.seed(session, started, history_days=10)
        session.commit()
        for hours in range(1, 52, 7):  # rounds through the next two days
            seed.roll_forward(session, started + timedelta(hours=hours))
            session.commit()
        now = started + timedelta(hours=50)
        again = seed.roll_forward(session, now)
        session.commit()
        assert again["month_ahead_rows"] == 0 and again.get("market_close_rows", 0) == 0
        for product in ("TTF month-ahead", "TTF DA", "NBP month-ahead", "PVB Jan-27"):
            held = closes(session, product)
            days = sorted(held)
            assert days[-1] == now.date() - timedelta(days=1), product  # yesterday's close
            assert now.date() not in held  # today's gas day has not closed
            assert all((b - a).days == 1 for a, b in zip(days, days[1:], strict=False)), product
            prices = [held[day].price for day in days]
            assert max(abs(b / a - 1) for a, b in zip(prices, prices[1:], strict=False)) <= (
                MAX_DAILY_MOVE), product
            assert all((held[day].metadata_json or {}).get("simulated") for day in days)


def _seed_module():
    spec = importlib.util.spec_from_file_location("seed_demo_desk", SCRIPT)
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    return seed


def test_a_suspend_of_three_days_is_caught_up_with_every_close_and_no_step(monkeypatch):
    """The sandbox suspended for 3 days 2 hours (processes frozen, then resumed): the next
    hourly roll writes the close of every day that ended during it, not just the last."""

    from datetime import timedelta

    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    seed = _seed_module()
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    started = datetime(2026, 12, 11, 0, 13, tzinfo=UTC)
    with Session(engine) as session:
        seed.seed(session, started, history_days=10)
        session.commit()
        seed.roll_forward(session, started + timedelta(hours=1))
        session.commit()
        resumed = started + timedelta(days=3, hours=2)
        seed.roll_forward(session, resumed)
        session.commit()
        again = seed.roll_forward(session, resumed)
        assert again["month_ahead_rows"] == 0 and again.get("market_close_rows", 0) == 0
        for product in ("TTF month-ahead", "NBP month-ahead", "TTF DA", "PVB Jan-27"):
            held = {_aware(row.observed_at_utc).date(): row.price
                    for row in session.query(MarketObservationRecord).filter(
                        MarketObservationRecord.product == product,
                        MarketObservationRecord.source_system == seed.SOURCE)
                    if row.source_reference in ("demo:history", "demo:market")}
            days = sorted(held)
            assert days[-1] == resumed.date() - timedelta(days=1), product
            assert all((b - a).days == 1 for a, b in zip(days, days[1:], strict=False)), product
            prices = [held[day] for day in days]
            assert max(abs(b / a - 1) for a, b in zip(prices, prices[1:], strict=False)) <= (
                MAX_DAILY_MOVE), product


def test_the_board_level_is_the_same_on_every_start_of_a_day(monkeypatch):
    """Live demo, 14 Dec 2026: every hub stepped by -2.9 % at a restart. The level factor
    against the real index is a function of the stored rows alone: two starts on the same
    stored rows price the whole board at the same level. (A roll-forward in between writes new
    closes and re-derives the factor from them, so the feed does not rely on the board for
    continuity: it resumes from its own last quotes, ``exchange_feed.load_resume``.)"""

    from datetime import timedelta

    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    seed = _seed_module()
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        seed.seed(session, NOW, history_days=15)
        session.add(MarketObservationRecord(
            observation_id="real-ttf-ma", market_venue="EEX", product="TTF month-ahead",
            price=71.58, unit="EUR/MWh", currency="EUR",
            period_start_utc=datetime(2027, 1, 1, tzinfo=UTC),
            period_end_utc=datetime(2027, 2, 1, tzinfo=UTC),
            observed_at_utc=NOW - timedelta(days=1), source_system="EEX",
            source_reference="eex:settlement", freshness="end_of_day", quality_score=1.0,
            research_only=False, metadata_json={"hub": "TTF", "tenor": "month-ahead"}))
        session.commit()

        def level():
            rows = seed.demo_board_now(session, NOW)
            return {(row["hub"], row["metadata_json"].get("rolling_code")):
                    row["metadata_json"].get("native_mid") for row in rows}

        first = level()
        assert first
        assert level() == first  # a second start of the same day
        again = seed._real_level_factor(session, NOW)
        assert again == seed._real_level_factor(session, NOW)
