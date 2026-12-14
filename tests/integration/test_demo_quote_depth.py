"""Simulated quotes state a liquid hub's tradable depth (owner, 2026-12-13).

"The simulation should provide what a real exchange provides." The demo's quotes stated a few
hundred MWh a gas day, so the whole-book plan, which caps a hub trade at the quote's stated
quantity, sold 240-1,200 MWh a day at TTF and left about 3.7 TWh to imbalance cash-out. Each
simulated quote now states the tradable depth of its hub and product tier from one table
(``demo_market.DEPTH_GWH_D``); the planner is unchanged.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import eurogas_nexus.db.models  # noqa: F401  (registers every table)
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import LngCargoRecord, MarketQuoteRecord, RegasSlotRecord

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)


def _module(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "demo" / file)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(name, module)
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
        _module("seed_demo_desk", "seed_demo_desk.py").seed(session, NOW, history_days=5)
        session.commit()
    return engine


def test_the_table_is_deep_at_ttf_and_nbp_and_thin_far_out_and_at_small_hubs():
    market = _module("demo_market", "demo_market.py")
    for hub in ("TTF", "NBP"):
        assert market.depth_of(hub, "DA") >= 100_000 and market.depth_of(hub, "M+1") >= 100_000
    for hub in ("THE", "PEG", "ZTP", "PSV"):
        assert 25_000 <= market.depth_of(hub, "DA") < market.depth_of("NBP", "DA")
    for hub in ("PVB", "CEGH", "ETF"):
        assert market.depth_of(hub, "DA") < market.depth_of("PSV", "DA")
    for hub, (prompt, front, far) in market.DEPTH_GWH_D.items():
        assert prompt >= front > far, hub
        assert market.depth_of(hub, "Cal+2") == far * 1_000


def test_every_simulated_quote_states_its_depth_from_the_table(engine):
    market = _module("demo_market", "demo_market.py")
    with Session(engine) as session:
        quotes = session.query(MarketQuoteRecord).filter(
            MarketQuoteRecord.simulated.is_(True)).all()
    assert quotes
    for row in quotes:
        code = (row.metadata_json or {}).get("rolling_code")
        expected = market.depth_of(row.hub, code)
        assert row.bid_quantity_mwh == row.ask_quantity_mwh == expected, (row.hub, code)


def test_the_live_feed_states_the_same_depth_through_the_tick_intake():
    from eurogas_nexus.application.market_ticks import quote_row

    feed = _module("exchange_feed", "exchange_feed.py")
    market = _module("demo_market", "demo_market.py")
    import random

    for hub, product in (("TTF", "DA"), ("NBP", "DA"), ("THE", "M+1"), ("PVB", "WE"),
                         ("TTF", "Cal+1")):
        book = feed.Book(hub, product, 40.0, 40.0, 0.005 if hub != "NBP" else 0.01, 0.05,
                         prior_settlement=40.0)
        tick = book.quote(random.Random(1), NOW, 1)
        row = quote_row("DEMO_Sim", True, tick, NOW)
        # Stored per gas day: the depth over the gas day's hours (23 or 25 on a clock change).
        assert row["bid_quantity_mwh"] == pytest.approx(market.depth_of(hub, product), rel=0.05)
        # A print still takes part of a screen order, not the whole day's depth.
        assert book.bid_qty <= (50 if hub != "NBP" else 150_000)


def test_a_cargo_of_a_terawatt_hour_at_ttf_is_placed_by_hub_sales_not_cash_out(engine):
    from eurogas_nexus.application import whole_book_run as whole_book
    from eurogas_nexus.db.models import TraderMandateRecord, TradingBookRecord
    from eurogas_nexus.domain.market.gas_day import gas_day_start_for_date
    from eurogas_nexus.optimization.whole_book import optimise

    first = TODAY + timedelta(days=1)
    with Session(engine) as session:
        # A book of its own with a mandate that lets it sell the cargo at TTF.
        session.add(TradingBookRecord(
            book_id="demo-lng-test", name="LNG test", legal_entity="NWG-NL", region="europe",
            business="LNG", base_currency="EUR", active=True, updated_by="test",
            updated_at_utc=NOW))
        session.add(TraderMandateRecord(
            mandate_id="DEMO-LNG-TEST", trader="demo.lng.trader", display_name="LNG trader",
            book_ids=["demo-lng-test"], hubs=["TTF"], max_net_mwh_per_month=5_000_000,
            max_tenor_months=6, physical_allowed=True, financial_allowed=True,
            valid_until=date(2027, 9, 30), updated_by="test", updated_at_utc=NOW))
        session.add(LngCargoRecord(
            cargo_id="test-cargo-1twh", vessel_name="Test carrier", status="laden",
            load_port="Load port", departed_at_utc=NOW - timedelta(days=10),
            destination_terminal="Rotterdam terminal", destination_country="NL",
            eta_utc=gas_day_start_for_date(first) + timedelta(hours=1), energy_gwh=1_000.0,
            book_id="demo-lng-test", source_system="TEST", source_reference="test",
            updated_at_utc=NOW))
        session.add(RegasSlotRecord(
            slot_id="test-slot-1twh", terminal_name="Rotterdam terminal",
            window_start_utc=gas_day_start_for_date(first),
            window_end_utc=gas_day_start_for_date(first + timedelta(days=10)),
            send_out_gwh_d=100.0, energy_gwh=1_000.0, cargo_id="test-cargo-1twh",
            book_id="demo-lng-test", source_system="TEST", source_reference="test",
            updated_at_utc=NOW))
        session.commit()
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)

    best = result.best
    sold = sum(mwh for day in best.days for key, mwh in day.sells if "TTF" in key)
    long_left = sum(mwh for day in best.days for hub, mwh in day.imbalance
                    if hub == "TTF" and mwh > 0)
    assert sold >= 800_000, (sold, long_left)
    assert long_left <= 0.2 * sold
