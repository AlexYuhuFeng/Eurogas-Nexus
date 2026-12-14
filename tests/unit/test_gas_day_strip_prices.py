"""A gas day with no quote of its own is planned at the strip that delivers it (owner, 2026-12-13).

The whole-book planner prices a hub's gas day as a desk trades it: its own quote (within-day,
day-ahead), else the narrowest strip held that delivers it (the weekend, else the balance of
month), else the calendar month. Observed on the demo on 13 Dec: 15-26 Dec priced from the
expired December month's last close (~42) beside a balance-of-month quote at ~73.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from eurogas_nexus.application.price_resolver import PriceBook
from eurogas_nexus.application.valuation_snapshot import LiveSnapshotReader
from eurogas_nexus.application.whole_book_run import _Money, _no_own_price, _wider
from eurogas_nexus.domain.market.price_resolution import (
    LIVE_TICK,
    SETTLEMENT,
    PriceCandidate,
    containing_strips,
    strip_kind,
)
from eurogas_nexus.domain.valuation.quality import InputClass
from eurogas_nexus.domain.valuation.snapshot import FixtureReader, strip_price_key

NOW = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)  # a Sunday
TODAY = NOW.date()


def _tick(start, end, bid, ask, *, ref, simulated=False, observed=NOW - timedelta(minutes=5)):
    return PriceCandidate(
        hub="TTF", period_start=start, period_end=end, kind=LIVE_TICK, value=(bid + ask) / 2,
        unit="EUR/MWh", source_system="DEMO_Sim" if simulated else "Trayport",
        as_of_utc=observed, simulated=simulated, reference=ref, bid=bid, ask=ask,
        state="current", detail="venue",
    )


def _close(start, end, value, *, ref, observed):
    return PriceCandidate(
        hub="TTF", period_start=start, period_end=end, kind=SETTLEMENT, value=value,
        unit="EUR/MWh", source_system="EEX", as_of_utc=observed, reference=ref,
        detail="settlement",
    )


D = date  # brevity
#: Balance of month traded today (14-31 Dec) and yesterday (13-31 Dec).
BOM = _tick(D(2026, 12, 14), D(2027, 1, 1), 72.9, 73.1, ref="bom")
BOM_YESTERDAY = _tick(D(2026, 12, 13), D(2027, 1, 1), 70.9, 71.1, ref="bom-old",
                      observed=NOW - timedelta(days=1))
#: Next weekend (Sat 19, Sun 20 Dec).
WEEKEND = _tick(D(2026, 12, 19), D(2026, 12, 21), 71.4, 71.6, ref="we")
#: Day-ahead (Mon 14 Dec).
DAY_AHEAD = _tick(D(2026, 12, 14), D(2026, 12, 15), 73.9, 74.1, ref="da")
#: The December month expired at the end of November: its last close.
DECEMBER = _close(D(2026, 12, 1), D(2027, 1, 1), 42.0, ref="dec",
                  observed=datetime(2026, 11, 27, 17, 30, tzinfo=UTC))
#: January still trades.
JANUARY = _tick(D(2027, 1, 1), D(2027, 2, 1), 69.9, 70.1, ref="jan")


def _money(
    *candidates: PriceCandidate, demo_desk: bool = True
) -> tuple[_Money, LiveSnapshotReader]:
    session = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="sqlite")),
        get=lambda *_args: None,
    )
    reader = LiveSnapshotReader(
        session, caller=None, as_of_utc=NOW, demo_desk=demo_desk, fx_source=None,
        assumption=None,
    )
    reader._price_book = PriceBook(now=NOW, candidates=list(candidates),
                                   allow_simulated=demo_desk)
    return _Money(reader), reader


ALL = (BOM, BOM_YESTERDAY, WEEKEND, DAY_AHEAD, DECEMBER, JANUARY)


def test_a_gas_day_in_the_balance_of_month_with_no_quote_of_its_own_is_priced_from_it():
    money, _ = _money(*ALL)
    assert money.quote("TTF", D(2026, 12, 15), "bid") == (pytest.approx(72.9), None,
                                                           "balance of month")
    assert money.quote("TTF", D(2026, 12, 15), "ask")[::2] == (pytest.approx(73.1),
                                                               "balance of month")
    assert money.day_mid("TTF", D(2026, 12, 31)) == (pytest.approx(73.0), "EUR",
                                                     "balance of month")


def test_the_narrowest_balance_of_month_held_answers():
    # Yesterday's balance of month (13-31 Dec) also delivers the 15th: today's is narrower.
    money, _ = _money(BOM_YESTERDAY, BOM)
    assert money.quote("TTF", D(2026, 12, 15), "bid")[0] == pytest.approx(72.9)
    # Today's gas day is only in yesterday's.
    assert money.quote("TTF", TODAY, "bid")[::2] == (pytest.approx(70.9), "balance of month")


def test_a_weekend_gas_day_is_priced_from_the_weekend_before_the_balance_of_month():
    money, _ = _money(*ALL)
    for day in (D(2026, 12, 19), D(2026, 12, 20)):
        assert money.quote("TTF", day, "bid")[::2] == (pytest.approx(71.4), "weekend")
    assert money.quote("TTF", D(2026, 12, 21), "bid")[2] == "balance of month"


def test_a_gas_days_own_quote_beats_every_strip():
    money, _ = _money(*ALL)
    assert money.quote("TTF", D(2026, 12, 14), "bid")[::2] == (pytest.approx(73.9), "gas day")
    assert money.day_mid("TTF", D(2026, 12, 14)) == (pytest.approx(74.0), "EUR", "gas day")


def test_a_gas_day_of_a_later_month_is_priced_from_that_months_quote():
    money, _ = _money(*ALL)
    assert money.quote("TTF", D(2027, 1, 4), "ask")[::2] == (pytest.approx(70.1), "month")


def test_an_expired_months_last_close_does_not_outrank_a_balance_of_month_quote():
    money, _ = _money(DECEMBER, BOM)
    bid, _depth, basis = money.quote("TTF", D(2026, 12, 22), "bid")
    assert (bid, basis) == (pytest.approx(72.9), "balance of month")


def test_with_nothing_narrower_the_month_prices_the_day_as_before():
    money, _ = _money(DECEMBER, JANUARY)
    assert money.quote("TTF", D(2026, 12, 22), "bid") == (pytest.approx(42.0), None, "month")
    assert money.day_mid("TTF", D(2026, 12, 22)) == (pytest.approx(42.0), "EUR", "month")


def test_a_simulated_strip_is_read_as_simulated_and_a_real_one_wins_in_its_window():
    simulated = _tick(D(2026, 12, 14), D(2027, 1, 1), 80.0, 80.2, ref="bom-sim", simulated=True)
    money, reader = _money(simulated)
    assert money.quote("TTF", D(2026, 12, 15), "bid")[0] == pytest.approx(80.0)
    item = reader.strip_price("TTF", D(2026, 12, 15), "bid")
    assert item.input_class is InputClass.SIMULATED
    assert reader.manifest("x").simulated  # the plan's simulated flag follows
    assert item.detail["strip"] == "balance of month"
    assert (item.detail["window_start"], item.detail["window_end"]) == ("2026-12-14",
                                                                        "2027-01-01")
    # A real quote of the same window wins, as the resolver has it for every period.
    money, reader = _money(simulated, BOM)
    assert money.quote("TTF", D(2026, 12, 15), "bid")[0] == pytest.approx(72.9)
    # Not on a desk that reads no demo prices.
    money, _ = _money(simulated, DECEMBER, demo_desk=False)
    assert money.quote("TTF", D(2026, 12, 15), "bid")[::2] == (pytest.approx(42.0), "month")


def test_a_strips_depth_is_its_stated_quantity_a_gas_day(monkeypatch):
    money, reader = _money(BOM)
    reader.session.get = lambda _model, ref: SimpleNamespace(bid_quantity_mwh=2400.0,
                                                             ask_quantity_mwh=1200.0)
    assert money.quote("TTF", D(2026, 12, 15), "bid")[1] == 2400.0
    assert money.quote("TTF", D(2026, 12, 15), "ask")[1] == 1200.0


def test_a_replay_of_a_plan_read_before_strips_falls_back_to_the_month():
    reader = FixtureReader([], as_of_utc=NOW)
    money = _Money(reader)
    assert money.quote("TTF", D(2026, 12, 15), "bid") == (None, None, "month")
    assert strip_price_key("ttf", D(2026, 12, 15), "bid") == "price:TTF:2026-12-15~strip:bid"


def test_only_weekends_and_balances_of_month_are_strips():
    assert strip_kind(D(2026, 12, 19), D(2026, 12, 21)) == "weekend"
    assert strip_kind(D(2026, 12, 18), D(2026, 12, 22)) == "weekend"  # a holiday weekend
    assert strip_kind(D(2026, 12, 14), D(2027, 1, 1)) == "balance of month"
    # A balance of month that is the weekend (traded on Friday 29 Jan) is the weekend.
    assert strip_kind(D(2027, 1, 30), D(2027, 2, 1)) == "weekend"
    assert strip_kind(D(2026, 12, 1), D(2027, 1, 1)) is None  # the month
    assert strip_kind(D(2026, 12, 14), D(2026, 12, 15)) is None  # a gas day
    assert strip_kind(D(2026, 12, 14), D(2026, 12, 21)) is None  # no such product held
    assert strip_kind(D(2027, 1, 1), D(2027, 4, 1)) is None  # a quarter
    held = [BOM, BOM_YESTERDAY, WEEKEND, DECEMBER, JANUARY, DAY_AHEAD]
    assert containing_strips(held, hub="TTF", day=D(2026, 12, 19)) == [
        (D(2026, 12, 19), D(2026, 12, 21), "weekend"),
        (D(2026, 12, 14), D(2027, 1, 1), "balance of month"),
        (D(2026, 12, 13), D(2027, 1, 1), "balance of month"),
    ]
    assert containing_strips(held, hub="NBP", day=D(2026, 12, 19)) == []


def test_the_plan_names_the_product_that_priced_a_gas_day_with_none_of_its_own():
    assert _wider("gas day", "balance of month") == "balance of month"
    assert _wider("weekend", "month") == "month"
    assert _no_own_price({"month"}, False) == (
        "A gas day with no price of its own is planned at the month's price."
    )
    said = _no_own_price({"month", "weekend", "balance of month"}, True)
    assert said == (
        "A gas day with no price of its own is planned at the price of the shortest product "
        "quoted that delivers it (the weekend, else the balance of the month, else the month), "
        "one price for each of its gas days. A month already in delivery no longer trades: "
        "its price is its last close."
    )
