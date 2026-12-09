"""Wave 2A (Cycle 11) NumPy/HiGHS: log/multi-day/delta-gamma VaR, backtest & 2F storage."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from eurogas_nexus.domain.risk.curve_var import (
    CurveExposure,
    OptionGreekExposure,
    backtest_var_series,
    compute_full_curve_var,
)
from eurogas_nexus.optimization.storage import StorageFacility, StoragePeriod
from eurogas_nexus.optimization.storage_extrinsic import (
    TwoFactorCurveParams,
    calibrate_two_factor_from_iv_term_structure,
    compute_storage_extrinsic_greeks,
    value_storage_extrinsic,
)


def _synthetic_closes(n_days: int = 280) -> dict[tuple[str, str], dict[date, float]]:
    d0 = date(2025, 1, 2)
    series: dict[date, float] = {}
    p = 35.0
    for i in range(n_days):
        day = d0 + timedelta(days=i)
        if day.weekday() >= 5:
            continue
        p = max(10.0, p + ((i % 7) - 3) * 0.45)
        series[day] = p
    return {("TTF", "2027-01"): series}


def test_curve_var_log_mode_horizon_and_option_gamma() -> None:
    closes = _synthetic_closes(380)
    exp = [CurveExposure(hub="TTF", month="2027-01", mwh=10_000, currency="EUR")]
    r_add = compute_full_curve_var(exp, closes, reporting_currency="EUR", min_observations=200)
    r_log = compute_full_curve_var(
        exp, closes, reporting_currency="EUR", min_observations=200, return_mode="log"
    )
    r_10d = compute_full_curve_var(
        exp, closes, reporting_currency="EUR", min_observations=200, horizon_days=10
    )
    r_gamma = compute_full_curve_var(
        exp,
        closes,
        reporting_currency="EUR",
        min_observations=200,
        option_exposures=[
            OptionGreekExposure(
                hub="TTF",
                month="2027-01",
                delta_mwh=0.0,
                gamma_mwh_per_unit=5_000.0,
                currency="EUR",
            )
        ],
    )
    assert r_add.var_95_1d is not None and r_log.var_95_1d is not None
    assert r_10d.var_95_1d == pytest.approx(r_add.var_95_1d * (10.0**0.5), rel=1e-4)
    # Positive gamma reduces downside tail loss vs linear-only portfolio.
    assert r_gamma.var_95_1d is not None and r_gamma.var_95_1d < r_add.var_95_1d


def test_kupiec_and_christoffersen_var_backtest() -> None:
    pnl = [10.0] * 250
    var_f = [100.0] * 250
    # 2 isolated breaches in 250 days at 99% -> GREEN Basel zone & high p-values.
    pnl[40] = -150.0
    pnl[180] = -140.0
    ok = backtest_var_series(pnl, var_f, confidence=0.99)
    assert ok.exceptions == 2
    assert ok.basel_zone == "GREEN"
    assert ok.kupiec_p_value > 0.05

    # 15 consecutive clustered breaches -> RED zone & rejected independence/coverage.
    bad_pnl = [10.0] * 250
    for i in range(50, 65):
        bad_pnl[i] = -200.0
    bad = backtest_var_series(bad_pnl, var_f, confidence=0.99)
    assert bad.basel_zone == "RED"
    assert bad.christoffersen_p_value < 0.01
    assert bad.christoffersen_cc_p_value < 0.01


def test_storage_iv_calibration_bid_ask_and_extrinsic_greeks() -> None:
    # Steep gas vol term structure: prompt 65%, 6m 42%, 12m 32%, 24m 26%.
    params = calibrate_two_factor_from_iv_term_structure(
        [1.0 / 12.0, 0.5, 1.0, 2.0],
        [0.65, 0.42, 0.32, 0.26],
        correlation=0.45,
    )
    assert params.short_vol > params.long_vol
    assert params.mean_reversion > 0.1

    fac = StorageFacility(
        initial_inventory_mwh=500,
        minimum_inventory_mwh=0,
        maximum_inventory_mwh=1000,
        maximum_injection_mwh=250,
        maximum_withdrawal_mwh=250,
    )
    periods = [
        StoragePeriod(period_id="M1", market_price_gbp_mwh=30.0),
        StoragePeriod(period_id="M2", market_price_gbp_mwh=32.0),
        StoragePeriod(period_id="M3", market_price_gbp_mwh=42.0),
        StoragePeriod(period_id="M4", market_price_gbp_mwh=40.0),
    ]
    res_zero = value_storage_extrinsic(
        fac,
        periods,
        curve_params=TwoFactorCurveParams(short_vol=0.5, long_vol=0.2, mean_reversion=3.0),
        lsmc_paths=64,
        rolling_intrinsic_paths=16,
        rebalance_bid_ask_per_mwh=0.0,
    )
    res_cost = value_storage_extrinsic(
        fac,
        periods,
        curve_params=TwoFactorCurveParams(short_vol=0.5, long_vol=0.2, mean_reversion=3.0),
        lsmc_paths=64,
        rolling_intrinsic_paths=16,
        rebalance_bid_ask_per_mwh=1.5,
    )
    assert res_cost.rolling_intrinsic_value_gbp <= res_zero.rolling_intrinsic_value_gbp
    greeks = compute_storage_extrinsic_greeks(
        fac, periods, rolling_intrinsic_paths=8, bump_size=0.5
    )
    assert len(greeks) == 4
    assert all("extrinsic_delta_mwh" in g and "extrinsic_gamma_mwh_per_unit" in g for g in greeks)


def test_itp_reconcile_api_endpoint(monkeypatch) -> None:
    """POST /api/fundamentals/itp-reconcile reconciles bilateral flows and rejects empty edges."""
    from fastapi.testclient import TestClient

    from apps.api.main import create_app

    monkeypatch.setenv("EUROGAS_NEXUS_PUBLIC_API_TOKEN", "test-itp-reconcile-token-32-chars")
    client = TestClient(create_app())
    headers = {"X-Eurogas-Api-Key": "test-itp-reconcile-token-32-chars"}

    resp = client.post(
        "/api/fundamentals/itp-reconcile",
        headers=headers,
        json={
            "edges": [
                {
                    "edge_id": "vip-bbl",
                    "display_name": "VIP BBL",
                    "from_zone": "TTF",
                    "to_zone": "NBP",
                    "gas_quality": "H_GAS",
                    "corridor": "INTRA_EU",
                    "strategy": "mean",
                    "channels": [
                        {"point_key": "VIP-BBL", "operator_key": "GTS", "direction_key": "exit"},
                        {"point_key": "VIP-BBL", "operator_key": "BBL", "direction_key": "entry"},
                    ],
                }
            ],
            "records": [
                {
                    "point_key": "VIP-BBL",
                    "operator_key": "GTS",
                    "direction_key": "exit",
                    "gas_day": "2026-12-08",
                    "value_gwh_d": 120.5,
                },
                {
                    "point_key": "VIP-BBL",
                    "operator_key": "BBL",
                    "direction_key": "entry",
                    "gas_day": "2026-12-08",
                    "value_gwh_d": 119.5,
                },
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["count"] == 1
    assert data["rows"][0]["reconciled_gwh_d"] == 120.0
    assert data["rows"][0]["discrepancy_alert"] is False

    bad = client.post("/api/fundamentals/itp-reconcile", headers=headers, json={})
    assert bad.status_code == 422
