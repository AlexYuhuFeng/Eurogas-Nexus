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
