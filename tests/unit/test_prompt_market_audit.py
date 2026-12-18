"""Prompt-market performance compares a booked trade with the quotes in one unit.

The prompt quotes are stored per MWh in the quote currency (NBP in GBP/MWh). A booked NBP trade
carried in its screen unit (p/th) must be converted before its P&L and benchmarks are taken, and
a trade in another currency must not be compared at all. Invented values.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from eurogas_nexus.application import prompt_market as module
from eurogas_quant.market.gas_day import gas_day_start_for_date

NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
THERMS_PER_MWH = 34.12141633127942


def _quote(bid: float, ask: float, observed: datetime) -> SimpleNamespace:
    return SimpleNamespace(
        bid_price=bid, ask_price=ask, bid_quantity_mwh=240.0, ask_quantity_mwh=240.0,
        last_price=None, last_quantity_mwh=None, vwap=None, volume_mwh=None, trade_count=None,
        session_high=None, session_low=None, settlement_price=None, prior_settlement_price=None,
        observed_at_utc=observed, source_system="Trayport", simulated=False, currency="GBP",
        delivery_start_utc=gas_day_start_for_date(NOW.date()),
    )


class _NoTrades:
    def query(self, *_args, **_kwargs):
        return self

    def filter(self, *_args, **_kwargs):
        return self

    def order_by(self, *_args, **_kwargs):
        return self

    def first(self):
        return None


@pytest.fixture
def market(monkeypatch):
    quotes = [_quote(30.0, 30.2, datetime(2026, 12, 3, 9, 0, tzinfo=UTC))]

    def fake_quotes(_session, _principal, _hub, product, _start, _now):
        return quotes if product == "within-day" else []

    orders: list[SimpleNamespace] = []
    monkeypatch.setattr(module, "_quotes", fake_quotes)
    monkeypatch.setattr(
        "eurogas_nexus.application.projections.portfolio_reads.screen_orders",
        lambda _session, principal_id=None: orders,
    )
    monkeypatch.setattr(
        "eurogas_nexus.application.caller.caller_of",
        lambda _who: SimpleNamespace(principal=SimpleNamespace(principal_id="desk")),
    )
    return orders


def _order(price: float, currency: str, unit: str) -> SimpleNamespace:
    start = gas_day_start_for_date(NOW.date())
    return SimpleNamespace(
        hub="NBP", status="FILLED", observed_at_utc=datetime(2026, 12, 3, 9, 30, tzinfo=UTC),
        delivery_start_utc=start, side="BUY", filled_quantity_mwh=100.0, price=price,
        currency=currency, unit=unit, external_order_id="T-1", source_system="Trayport",
    )


def test_a_pence_per_therm_trade_is_marked_in_gbp_per_mwh(market) -> None:
    # 10.0 p/th = 0.1 GBP/th = 3.412141633 GBP/MWh; mid 30.1 GBP/MWh.
    market.append(_order(10.0, "GBP", "p/th"))
    result = module.prompt_market(_NoTrades(), object(), "NBP", now=NOW)
    trade = result["performance"]["trades"][0]

    per_mwh = 10.0 / 100.0 * THERMS_PER_MWH
    assert trade["pnl"] == round((30.1 - per_mwh) * 100.0, 2)
    assert trade["vs_decision_mid"] == round(30.1 - per_mwh, 4)


def test_a_per_mwh_trade_is_marked_as_it_stands(market) -> None:
    market.append(_order(29.9, "GBP", "GBP/MWh"))
    result = module.prompt_market(_NoTrades(), object(), "NBP", now=NOW)

    assert result["performance"]["trades"][0]["pnl"] == round((30.1 - 29.9) * 100.0, 2)


def test_a_trade_in_another_currency_is_not_marked(market) -> None:
    market.append(_order(35.0, "EUR", "EUR/MWh"))
    result = module.prompt_market(_NoTrades(), object(), "NBP", now=NOW)
    trade = result["performance"]["trades"][0]

    assert trade["pnl"] is None
    assert trade["vs_decision_mid"] is None
    assert result["performance"]["day_pnl"] == 0.0
    assert any("T-1" in text and "not marked" in text for text in result["warnings"])


def test_a_marked_demo_trade_is_simulated_by_the_shared_rule(market) -> None:
    # The marked row used to test the "_Sim" suffix by hand, so a demo-source trade (marked
    # like any other) read as real while its unmarked twin said simulated.
    order = _order(29.9, "GBP", "GBP/MWh")
    order.source_system = "demo"
    market.append(order)
    result = module.prompt_market(_NoTrades(), object(), "NBP", now=NOW)
    trade = result["performance"]["trades"][0]

    assert trade["pnl"] is not None
    assert trade["simulated"] is True
    assert result["performance"]["simulated"] is True
