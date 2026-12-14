"""Simulated quotes state a liquid hub's tradable depth, apart from the clip at the touch.

"Simulated prices should provide what a real trading methodology or exchange provides" (owner,
2026-12-14). A screen shows one clip at the best price with far more behind it and through the
gas day. Each simulated quote keeps the clip as its quantity (the size at the touch, ``L1``)
and states the tradable depth of its hub and product tier over the gas day from one table
(``demo_market.DEPTH_GWH_D``) in its metadata (``feed.TRADABLE_DEPTH_KEYS``). The whole-book
planner plans a hub trade up to a stated depth where a quote holds one; a quote without it is
read exactly as before (the size at the touch), which licensed feeds that state no depth keep.
"""

from __future__ import annotations

import importlib.util
import random
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import eurogas_nexus.db.models  # noqa: F401  (registers every table)
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import LngCargoRecord, MarketQuoteRecord, RegasSlotRecord
from eurogas_nexus.domain.market.feed import TRADABLE_DEPTH_KEYS

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)
KEYS = tuple(TRADABLE_DEPTH_KEYS.values())


def _module(name: str, file: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "demo" / file)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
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


def _strip_depth(session) -> None:
    """Every stored quote as it was before quotes could state a depth."""

    for row in session.query(MarketQuoteRecord).all():
        meta = dict(row.metadata_json or {})
        if any(key in meta for key in KEYS):
            row.metadata_json = {key: value for key, value in meta.items() if key not in KEYS}
    session.commit()


def test_the_table_is_deep_at_ttf_and_nbp_and_thin_far_out_and_at_small_hubs():
    market = _module("demo_market", "demo_market.py")
    assert market.DEPTH_GWH_D == {
        "TTF": (150.0, 120.0, 30.0), "NBP": (120.0, 100.0, 25.0), "THE": (60.0, 45.0, 12.0),
        "PEG": (40.0, 30.0, 8.0), "ZTP": (40.0, 30.0, 8.0), "PSV": (40.0, 30.0, 8.0),
        "PVB": (15.0, 10.0, 3.0), "CEGH": (15.0, 10.0, 3.0), "ETF": (10.0, 8.0, 2.0),
    }
    for hub in ("TTF", "NBP"):
        assert market.tradable_depth_of(hub, "DA") >= 100_000
        assert market.tradable_depth_of(hub, "M+1") >= 100_000
    for hub, (prompt, front, far) in market.DEPTH_GWH_D.items():
        assert prompt >= front > far, hub
        assert market.tradable_depth_of(hub, "WE") == prompt * 1_000
        assert market.tradable_depth_of(hub, "Q+1") == front * 1_000
        assert market.tradable_depth_of(hub, "Cal+2") == far * 1_000
        # The clip at the touch is a different, smaller figure than the day's depth.
        assert market.clip_of(hub) < market.tradable_depth_of(hub, "DA"), hub


def test_every_simulated_quote_states_its_depth_and_keeps_its_clip(engine):
    market = _module("demo_market", "demo_market.py")
    with Session(engine) as session:
        quotes = session.query(MarketQuoteRecord).filter(
            MarketQuoteRecord.simulated.is_(True)).all()
    assert quotes
    for row in quotes:
        meta = row.metadata_json or {}
        code = meta.get("rolling_code")
        depth = market.tradable_depth_of(row.hub, code)
        assert meta["bid_depth_mwh"] == meta["ask_depth_mwh"] == depth, (row.hub, code)
        # The quote's quantity is the clip a screen shows at the best price, not the depth.
        assert row.bid_quantity_mwh == row.ask_quantity_mwh == market.clip_of(row.hub)
        assert row.bid_quantity_mwh != depth


def test_the_live_feed_states_the_same_depth_and_shows_the_clip():
    from eurogas_nexus.application.market_ticks import quote_row

    feed = _module("exchange_feed", "exchange_feed.py")
    market = _module("demo_market", "demo_market.py")
    for hub, product in (("TTF", "DA"), ("NBP", "DA"), ("THE", "M+1"), ("PVB", "WE"),
                         ("TTF", "Cal+1"), ("ETF", "BOM"), ("PEG", "S+1")):
        book = feed.Book(hub, product, 40.0, 40.0, 0.005 if hub != "NBP" else 0.01, 0.05,
                         prior_settlement=40.0)
        tick = book.quote(random.Random(1), NOW, 1)
        row = quote_row("DEMO_Sim", True, tick, NOW)
        depth = market.tradable_depth_of(hub, product)
        assert row["metadata_json"]["bid_depth_mwh"] == depth
        assert row["metadata_json"]["ask_depth_mwh"] == depth
        # The size at the touch stays the screen order's clip (5-50 MW; NBP 25-150k th/d),
        # labelled top of book; it is not the depth.
        assert row["metadata_json"]["price_level"] == "L1"
        assert book.bid_qty <= (50 if hub != "NBP" else 150_000)
        assert row["bid_quantity_mwh"] < depth and row["ask_quantity_mwh"] < depth


def test_the_feed_and_the_seeded_board_state_the_same_depth(engine):
    feed = _module("exchange_feed", "exchange_feed.py")
    with Session(engine) as session:
        board = session.query(MarketQuoteRecord).filter(
            MarketQuoteRecord.source_reference == "demo:market").all()
    seen = set()
    for row in board:
        code = (row.metadata_json or {}).get("rolling_code")
        if code in {*feed.PROMPT_PRODUCTS, *feed.CURVE_PRODUCTS}:
            seen.add((row.hub, code))
            assert row.metadata_json["bid_depth_mwh"] == feed.tradable_depth(row.hub, code)
    assert len({code for _hub, code in seen}) >= 20 and len({hub for hub, _ in seen}) >= 9


def test_a_tick_without_a_stated_depth_is_stored_as_before():
    from eurogas_nexus.application.market_ticks import quote_row
    from eurogas_nexus.domain.market.feed import FeedError

    tick = {"hub": "TTF", "product": "DA", "exchange_time": NOW.isoformat(), "sequence": 1,
            "bid": 40.0, "ask": 40.05, "bid_qty": 10, "ask_qty": 20}
    row = quote_row("DEMO_Sim", True, tick, NOW)
    assert not set(KEYS) & set(row["metadata_json"])
    stated = quote_row("DEMO_Sim", True, {**tick, "bid_depth_mwh": 150_000}, NOW)
    assert stated["metadata_json"]["bid_depth_mwh"] == 150_000.0
    assert "ask_depth_mwh" not in stated["metadata_json"]
    assert {k: v for k, v in stated.items() if k != "metadata_json"} == {
        k: v for k, v in row.items() if k != "metadata_json"}
    with pytest.raises(FeedError, match="out of range"):
        quote_row("DEMO_Sim", True, {**tick, "ask_depth_mwh": -1}, NOW)


def test_a_quote_without_a_stated_depth_is_read_exactly_as_before(engine):
    """Fallback: with every stated depth taken away, the seeded desk plans to the figures
    main gave before quotes could state one (whole_book_run at 3784abff), to the cent."""

    from eurogas_nexus.application import whole_book_add_cargo as adding
    from eurogas_nexus.application import whole_book_run as whole_book
    from eurogas_nexus.application import whole_book_what_if as asking
    from eurogas_nexus.optimization.whole_book import optimise

    with Session(engine) as session:
        _strip_depth(session)
        composed = whole_book.compose(session, now=NOW)
        best = optimise(composed.book).best
        cargo = [{"kind": "add_cargo", "at": "TTF", "energy_mwh": 901810,
                  "send_out_mwh_per_day": 100000}]
        after, _told = asking.changed(
            composed, adding.resolved(session, composed, cargo, now=NOW))
        added = optimise(after.book).best

    ttf = next(item for item in composed.book.markets if item.node == "TTF" and item.day == TODAY)
    assert (ttf.max_buy_mwh, ttf.max_sell_mwh) == (24000.0, 24000.0)  # the clip, as before
    assert composed.depth_stated == ()
    assert not [text for text in composed.assumptions if "states what can be traded" in text]
    assert round(best.value, 2) == 3308230.84
    assert round(added.value, 2) == 36793925.05
    assert round(added.imbalance_long_mwh) == 697312


def test_a_stated_depth_is_read_and_said(engine):
    from eurogas_nexus.application import whole_book_run as whole_book

    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
    ttf = next(item for item in composed.book.markets if item.node == "TTF" and item.day == TODAY)
    assert (ttf.max_buy_mwh, ttf.max_sell_mwh) == (150000.0, 150000.0)
    assert f"TTF:{TODAY.isoformat()}:bid" in composed.depth_stated
    said = [text for text in composed.assumptions if "states what can be traded" in text]
    assert said and "the demo market's stated depth" in said[0]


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
        stated = optimise(whole_book.compose(session, now=NOW).book).best
        _strip_depth(session)
        clip = optimise(whole_book.compose(session, now=NOW).book).best

    def placed(best):
        sold = sum(mwh for day in best.days for key, mwh in day.sells if "TTF" in key)
        long_left = sum(mwh for day in best.days for hub, mwh in day.imbalance
                        if hub == "TTF" and mwh > 0)
        return sold, long_left

    sold, long_left = placed(stated)
    assert sold >= 800_000, (sold, long_left)
    assert long_left <= 0.2 * sold
    # To the clip at the touch alone, most of it went to cash-out.
    clip_sold, clip_left = placed(clip)
    assert clip_left > clip_sold, (clip_sold, clip_left)
