"""Wave 11 (Tier 2) quantitative accuracy and institutional model tests.

Covers:
1. Full-Curve FHS-VaR + CVaR (ES 97.5%) + 3-Factor Curve PCA + Joint FX Correlation
   and integration with ``position_ladder.ladder_report``.
2. Storage Extrinsic Valuation: 2-factor forward curve simulation, Rolling Intrinsic
   (HiGHS LP), and Least-Squares Monte Carlo (LSMC) with ratchet curves.
3. HiGHS MILP LNG Multi-Cargo Optimizer: boil-off mass conservation, berth turnaround
   exclusivity, speed/ETA modes, and exact Switching Price verification.
4. Nonlinear Weather-Demand Model: piecewise-linear heating splines (18C/5C/0C) +
   wind/solar residual power load outperforming linear HDD out-of-sample.
"""

from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

from eurogas_nexus.domain.portfolio.position_ladder import (
    PositionLeg,
    ladder_report,
)
from eurogas_quant.lng.milp_optimizer import (
    LngCargoInput,
    LngTerminalInput,
    build_speed_voyage_options,
    optimize_lng_fleet_milp,
)
from eurogas_quant.optimization.storage import (
    StorageFacility,
    StoragePeriod,
    StorageRatchetSegment,
)
from eurogas_quant.optimization.storage_extrinsic import (
    TwoFactorCurveParams,
    simulate_two_factor_forward_curves,
    value_storage_extrinsic,
)
from eurogas_quant.research.nonlinear_demand import (
    NonlinearDemandObservation,
    fit_nonlinear_demand_model,
    predict_nonlinear_demand,
)
from eurogas_quant.risk.curve_var import (
    CurveExposure,
    compute_full_curve_var,
)


def _business_days(start: date, count: int) -> list[date]:
    days: list[date] = []
    cur = start
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur)
        cur += timedelta(days=1)
    return days


# --------------------------------------------------------------------------- 2A: Full-Curve FHS-VaR


def test_full_curve_fhs_var_values_summer_winter_calendar_spread_and_pca() -> None:
    rng = np.random.default_rng(123)
    days = _business_days(date(2025, 1, 2), 270)
    n = len(days)

    # Correlated level + slope + curvature shocks across 4 TTF delivery months.
    level = rng.normal(0.0, 1.1, size=n - 1)
    slope = rng.normal(0.0, 0.45, size=n - 1)
    curv = rng.normal(0.0, 0.2, size=n - 1)

    months = ("2026-07", "2026-08", "2026-12", "2027-01")
    loadings_slope = (-1.0, -0.5, 0.6, 1.0)
    loadings_curv = (0.5, -0.5, -0.5, 0.5)

    tenor_closes: dict[tuple[str, str], dict[date, float]] = {}
    for m_idx, month in enumerate(months):
        prices = [35.0 + 2.0 * m_idx]
        for t in range(n - 1):
            dp = level[t] + loadings_slope[m_idx] * slope[t] + loadings_curv[m_idx] * curv[t]
            prices.append(max(5.0, prices[-1] + float(dp)))
        tenor_closes[("TTF", month)] = dict(zip(days, prices, strict=True))

    # Hub-flat Summer-Winter calendar spread: short July/Aug, long Dec/Jan.
    legs = [
        PositionLeg("financial", "TTF", date(2026, 7, 1), date(2026, 8, 31), -1000.0, 34.0),
        PositionLeg("financial", "TTF", date(2026, 12, 1), date(2027, 1, 31), 1000.0, 41.0),
    ]

    # Legacy single-series path still refuses offsetting months (backward compatibility).
    legacy = ladder_report(
        legs,
        horizon_start=date(2026, 7, 1),
        horizon_end=date(2027, 1, 31),
        daily_closes_by_hub={"TTF": tenor_closes[("TTF", "2026-07")]},
    )
    assert legacy.var_95_1d is None
    assert "TTF" in legacy.offsetting_hubs

    # Full-curve tenor history computes FHS-VaR, VaR 99%, CVaR 97.5%, and 3-factor PCA.
    full = ladder_report(
        legs,
        horizon_start=date(2026, 7, 1),
        horizon_end=date(2027, 1, 31),
        daily_closes_by_hub_tenor=tenor_closes,
        reporting_currency="EUR",
    )
    assert full.var_method == "fhs_full_curve_ewma"
    assert full.var_observations >= 250
    assert full.var_95_1d is not None and full.var_95_1d > 0.0
    assert full.var_99_1d is not None and full.var_99_1d >= full.var_95_1d
    assert full.cvar_975_1d is not None and full.cvar_975_1d >= full.var_95_1d
    assert len(full.pca_factors) == 3
    assert [f["factor"] for f in full.pca_factors] == [
        "PC1_SHIFT",
        "PC2_SLOPE",
        "PC3_CURVATURE",
    ]
    # Because the book is long Winter / short Summer, slope (PC2) dominates shift (PC1)!
    assert abs(full.pca_factors[1]["portfolio_pnl_per_1sigma"]) > abs(
        full.pca_factors[0]["portfolio_pnl_per_1sigma"]
    )
    # Exact Euler Component ES sum == portfolio CVaR 97.5%.
    assert sum(full.component_cvar_975_by_hub.values()) == pytest.approx(
        full.cvar_975_1d, rel=1e-4
    )


def test_ewma_fhs_var_reacts_to_volatility_regime_and_captures_fx_correlation() -> None:
    rng = np.random.default_rng(77)
    days = _business_days(date(2025, 1, 2), 270)
    n = len(days)

    # First 230 days quiet (sigma=0.4), last 40 days crisis spike (sigma=2.0).
    shocks_ttf = np.concatenate(
        [rng.normal(0.0, 0.4, size=230), rng.normal(0.0, 2.0, size=n - 1 - 230)]
    )
    shocks_nbp = 0.8 * shocks_ttf + rng.normal(0.0, 0.25, size=n - 1)
    # Strong positive correlation between NBP gas moves and GBP/EUR FX moves.
    shocks_fx_pos = 0.015 * shocks_nbp + rng.normal(0.0, 0.002, size=n - 1)
    shocks_fx_neg = -0.015 * shocks_nbp + rng.normal(0.0, 0.002, size=n - 1)

    ttf_p = 40.0 + np.concatenate([[0.0], np.cumsum(shocks_ttf)])
    nbp_p = 35.0 + np.concatenate([[0.0], np.cumsum(shocks_nbp)])
    fx_pos = 1.17 + np.concatenate([[0.0], np.cumsum(shocks_fx_pos)])
    fx_neg = 1.17 + np.concatenate([[0.0], np.cumsum(shocks_fx_neg)])

    closes = {
        ("TTF", "2026-11"): dict(zip(days, ttf_p.tolist(), strict=True)),
        ("NBP", "2026-11"): dict(zip(days, nbp_p.tolist(), strict=True)),
    }
    exposures = [
        CurveExposure("TTF", "2026-11", 50_000.0, "EUR"),
        CurveExposure("NBP", "2026-11", 50_000.0, "GBP"),
    ]

    fhs = compute_full_curve_var(
        exposures,
        closes,
        fx_by_hub={"TTF": 1.0, "NBP": 1.17},
        reporting_currency="EUR",
        ewma_lambda=0.94,
    )
    hs = compute_full_curve_var(
        exposures,
        closes,
        fx_by_hub={"TTF": 1.0, "NBP": 1.17},
        reporting_currency="EUR",
        ewma_lambda=None,
    )
    assert fhs.var_95_1d is not None and hs.var_95_1d is not None
    # EWMA FHS-VaR must exceed unweighted HS-VaR during a live volatility regime spike.
    assert fhs.var_95_1d > hs.var_95_1d * 1.4

    # Joint FX correlation: positively correlated GBP/EUR amplifies GBP-long EUR VaR.
    fx_pos_res = compute_full_curve_var(
        exposures,
        closes,
        daily_fx_by_currency={"GBP": dict(zip(days, fx_pos.tolist(), strict=True))},
        reporting_currency="EUR",
        ewma_lambda=None,
    )
    fx_neg_res = compute_full_curve_var(
        exposures,
        closes,
        daily_fx_by_currency={"GBP": dict(zip(days, fx_neg.tolist(), strict=True))},
        reporting_currency="EUR",
        ewma_lambda=None,
    )
    assert fx_pos_res.fx_correlation_included is True
    assert fx_pos_res.cvar_975_1d is not None and fx_neg_res.cvar_975_1d is not None
    assert fx_pos_res.cvar_975_1d > fx_neg_res.cvar_975_1d * 1.15
    assert sum(v for _, v in fx_pos_res.component_cvar_975_by_hub) == pytest.approx(
        fx_pos_res.cvar_975_1d, rel=1e-4
    )


# --------------------------------------------------------------------------- 2B: Storage Extrinsic


def test_two_factor_curve_simulation_is_martingale() -> None:
    f0 = [30.0, 31.0, 33.0, 38.0, 42.0, 40.0]
    params = TwoFactorCurveParams(short_vol=0.5, long_vol=0.2, mean_reversion=3.0, correlation=0.4)
    curves = simulate_two_factor_forward_curves(f0, params, n_paths=1024, seed=7)
    # Antithetic risk-neutral expectation matches initial forward curve within ~1%.
    for step in range(len(f0)):
        mean_curve = np.mean(curves[:, step, step:], axis=0)
        expected = np.asarray(f0[step:])
        assert np.allclose(mean_curve, expected, rtol=0.015)


def test_storage_extrinsic_zero_vol_matches_intrinsic_and_positive_vol_adds_extrinsic() -> None:
    facility = StorageFacility(
        initial_inventory_mwh=0.0,
        minimum_inventory_mwh=0.0,
        maximum_inventory_mwh=100_000.0,
        maximum_injection_mwh=35_000.0,
        maximum_withdrawal_mwh=45_000.0,
        injection_efficiency=0.98,
        withdrawal_efficiency=0.99,
        injection_cost_gbp_mwh=0.35,
        withdrawal_cost_gbp_mwh=0.35,
        ratchet_segments=(
            StorageRatchetSegment(0.0, 35_000.0, 20_000.0),
            StorageRatchetSegment(50_000.0, 30_000.0, 45_000.0),
            StorageRatchetSegment(100_000.0, 15_000.0, 45_000.0),
        ),
    )
    # Classic 12-month European Summer-Winter curve (Apr -> Mar).
    prices = [28.0, 27.0, 26.5, 27.5, 29.0, 31.0, 35.0, 39.0, 42.0, 43.0, 40.0, 34.0]
    periods = [StoragePeriod(f"M{i + 1:02d}", p) for i, p in enumerate(prices)]

    zero_vol = value_storage_extrinsic(
        facility,
        periods,
        curve_params=TwoFactorCurveParams(short_vol=0.0, long_vol=0.0),
        lsmc_paths=32,
        rolling_intrinsic_paths=4,
        inventory_grid_points=11,
    )
    assert zero_vol.rolling_intrinsic_value_gbp == pytest.approx(
        zero_vol.intrinsic_value_gbp, rel=1e-5
    )
    assert zero_vol.extrinsic_rolling_intrinsic_gbp == pytest.approx(0.0, abs=1e-3)

    live_vol = value_storage_extrinsic(
        facility,
        periods,
        curve_params=TwoFactorCurveParams(short_vol=0.65, long_vol=0.25, mean_reversion=4.0),
        lsmc_paths=256,
        rolling_intrinsic_paths=32,
        inventory_grid_points=15,
        seed=42,
    )
    assert live_vol.intrinsic_value_gbp > 0.0
    assert live_vol.rolling_intrinsic_value_gbp > live_vol.intrinsic_value_gbp
    assert live_vol.extrinsic_value_gbp > 0.0
    assert live_vol.total_value_gbp > live_vol.intrinsic_value_gbp
    assert live_vol.path_value_p90_gbp >= live_vol.path_value_p50_gbp >= live_vol.path_value_p10_gbp
    assert len(live_vol.delta_hedge_mwh) == 12


# --------------------------------------------------------------------------- 2C: HiGHS MILP LNG


def test_lng_milp_mass_conservation_berth_exclusivity_and_switching_price() -> None:
    cargoes = [
        LngCargoInput("CARGO-US-1", loaded_energy_mwh=1_000_000.0, daily_boil_off_rate=0.0012),
        LngCargoInput("CARGO-US-2", loaded_energy_mwh=950_000.0, daily_boil_off_rate=0.0012),
    ]
    terminals = [
        LngTerminalInput(
            terminal_id="GATE_NL",
            hub="TTF",
            hub_price_eur_mwh=38.0,
            regas_tariff_eur_mwh=1.20,
            tank_capacity_mwh=2_500_000.0,
            initial_tank_mwh=300_000.0,
            max_sendout_mwh_per_day=260_000.0,
            berth_turnaround_days=3,
        ),
        LngTerminalInput(
            terminal_id="GRAIN_UK",
            hub="NBP",
            hub_price_eur_mwh=37.1,
            regas_tariff_eur_mwh=1.10,
            tank_capacity_mwh=2_200_000.0,
            initial_tank_mwh=200_000.0,
            max_sendout_mwh_per_day=250_000.0,
            berth_turnaround_days=2,
        ),
        LngTerminalInput(
            terminal_id="FUTTSU_JP",
            hub="JKM",
            hub_price_eur_mwh=39.2,
            regas_tariff_eur_mwh=1.40,
            tank_capacity_mwh=3_000_000.0,
            initial_tank_mwh=400_000.0,
            max_sendout_mwh_per_day=300_000.0,
            berth_turnaround_days=2,
        ),
    ]

    voyage_options = (
        *build_speed_voyage_options("CARGO-US-1", "GATE_NL", distance_nm=4800),
        *build_speed_voyage_options("CARGO-US-1", "GRAIN_UK", distance_nm=4650),
        *build_speed_voyage_options(
            "CARGO-US-1", "FUTTSU_JP", distance_nm=9200, canal_and_port_eur=620_000.0
        ),
        *build_speed_voyage_options("CARGO-US-2", "GATE_NL", distance_nm=4850),
        *build_speed_voyage_options("CARGO-US-2", "GRAIN_UK", distance_nm=4700),
        *build_speed_voyage_options(
            "CARGO-US-2", "FUTTSU_JP", distance_nm=9250, canal_and_port_eur=620_000.0
        ),
    )

    res = optimize_lng_fleet_milp(cargoes, terminals, voyage_options, horizon_days=35)
    assert res.feasible is True
    assert len(res.assignments) == 2
    assert res.total_boil_off_lost_mwh > 0.0
    assert res.total_delivered_mwh + res.total_boil_off_lost_mwh == pytest.approx(
        res.total_loaded_mwh, rel=1e-9
    )

    # Exact mass balance on every terminal and every gas day: I_d - I_{d-1} + sendout - unload == 0.
    term_lookup = {t.terminal_id: t for t in terminals}
    for sched in res.terminal_schedules:
        prev_tank = term_lookup[sched.terminal_id].initial_tank_mwh
        for u, s, tank in zip(
            sched.daily_unload_mwh,
            sched.daily_sendout_mwh,
            sched.daily_ending_tank_mwh,
            strict=True,
        ):
            assert tank - prev_tank + s - u == pytest.approx(0.0, abs=1e-4)
            prev_tank = tank

    # Berth turnaround exclusivity if both cargoes land at the same terminal.
    by_term: dict[str, list[int]] = {}
    for asgn in res.assignments:
        by_term.setdefault(asgn.terminal_id, []).append(asgn.berth_day)
    for tid, bdays in by_term.items():
        bdays.sort()
        for a, b in zip(bdays, bdays[1:], strict=False):
            assert b - a >= term_lookup[tid].berth_turnaround_days

    # Verify exact Switching Price: single cargo switching to JKM when JKM crosses switching_price!
    single = optimize_lng_fleet_milp(
        [cargoes[0]],
        terminals,
        [o for o in voyage_options if o.cargo_id == "CARGO-US-1"],
        horizon_days=35,
    )
    assert single.feasible is True
    jkm_switch = next(sp for sp in single.switching_prices if sp.alternative_hub == "JKM")
    assert jkm_switch.distance_to_switch_eur_mwh > 0.0  # Europe beats JKM at base prices

    # Bump JKM slightly ABOVE switching price -> cargo must divert to JKM!
    terminals_jkm_high = [
        LngTerminalInput(
            terminal_id=t.terminal_id,
            hub=t.hub,
            hub_price_eur_mwh=(
                jkm_switch.switching_price_eur_mwh + 0.35
                if t.hub == "JKM"
                else t.hub_price_eur_mwh
            ),
            regas_tariff_eur_mwh=t.regas_tariff_eur_mwh,
            tank_capacity_mwh=t.tank_capacity_mwh,
            initial_tank_mwh=t.initial_tank_mwh,
            max_sendout_mwh_per_day=t.max_sendout_mwh_per_day,
            berth_turnaround_days=t.berth_turnaround_days,
        )
        for t in terminals
    ]
    diverted = optimize_lng_fleet_milp(
        [cargoes[0]],
        terminals_jkm_high,
        [o for o in voyage_options if o.cargo_id == "CARGO-US-1"],
        horizon_days=35,
    )
    assert diverted.feasible is True
    assert diverted.assignments[0].hub == "JKM"


# --------------------------------------------------------------------------- 2D: Nonlinear Demand


def test_nonlinear_weather_demand_beats_linear_hdd_on_cold_snap_and_dunkelflaute() -> None:
    rng = np.random.default_rng(2026)
    start = date(2025, 10, 1)
    obs: list[NonlinearDemandObservation] = []

    for i in range(180):
        day = start + timedelta(days=i)
        # Seasonal temp swing from 16C down to -7C cold snap.
        temp = 6.0 + 9.0 * np.cos(2.0 * np.pi * (i - 10) / 365.25) + float(rng.normal(0.0, 3.8))
        power_load = 58.0 + (0.0 if day.weekday() >= 5 else 8.0) + float(rng.normal(0.0, 2.0))
        wind = max(1.0, 18.0 + float(rng.normal(0.0, 10.0)))
        solar = max(0.0, 5.0 + float(rng.normal(0.0, 2.5)))
        residual = max(0.0, power_load - wind - solar)

        # True physical demand with steepening cold-snap/deep-freeze kinks + residual power load.
        true_demand = (
            120_000.0
            + 9_000.0 * max(0.0, 18.0 - temp)
            + 7_500.0 * max(0.0, 5.0 - temp)
            + 9_500.0 * max(0.0, 0.0 - temp)
            + 2_800.0 * residual
            - (14_000.0 if day.weekday() >= 5 else 0.0)
            + float(rng.normal(0.0, 2_500.0))
        )
        obs.append(
            NonlinearDemandObservation(
                gas_day=day,
                demand_mwh=max(10_000.0, true_demand),
                temperature_c=temp,
                power_load_gw=power_load,
                wind_gw=wind,
                solar_gw=solar,
            )
        )

    model = fit_nonlinear_demand_model(obs, ridge_alpha=0.5, min_train_rows=45)
    assert model.uses_residual_load is True
    assert model.oos_folds == 135
    # Nonlinear spline + residual-load model dramatically beats linear HDD baseline OOS!
    assert model.mae_improvement_pct > 40.0
    assert model.rmse_improvement_pct > 40.0
    assert model.oos_r2 > 0.95
    # Physical slopes strictly steepen into cold snap and deep freeze.
    assert model.deep_freeze_slope_mwh_per_c > model.cold_snap_slope_mwh_per_c
    assert model.cold_snap_slope_mwh_per_c > model.mild_heating_slope_mwh_per_c > 0.0
    assert model.residual_load_sensitivity_mwh_per_gw is not None
    assert model.residual_load_sensitivity_mwh_per_gw == pytest.approx(2_800.0, rel=0.12)

    pred = predict_nonlinear_demand(
        model,
        gas_day=date(2026, 1, 15),
        temperature_c=-5.0,
        power_load_gw=68.0,
        wind_gw=2.0,  # Dunkelflaute
        solar_gw=0.5,
    )
    assert pred.active_regime == "deep_freeze"
    assert pred.interval_low_p05_mwh < pred.predicted_demand_mwh < pred.interval_high_p95_mwh


def test_wave11_endpoints_registered_in_openapi() -> None:
    from apps.api.main import app

    paths = app.openapi()["paths"]
    assert "/api/optimization/storage-extrinsic" in paths
    assert "post" in paths["/api/optimization/storage-extrinsic"]
    assert "/api/lng/milp/optimize" in paths
    assert "post" in paths["/api/lng/milp/optimize"]
