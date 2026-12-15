"""Wave 5 tests: Fundamentals -> Whole-Book -> Margin Stress loop & Intraday Balancing."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from eurogas_nexus.domain.fundamentals.itp_reconciliation import (
    GasQualityClass,
    ReconciledEdgeDay,
    ReconciliationStrategy,
    SupplyOriginCorridor,
)
from eurogas_nexus.domain.market.intraday_balancing import (
    HourlyProfilePoint,
    IntradayBalancingRule,
    assess_intraday_balancing,
)
from eurogas_nexus.domain.research.nonlinear_demand import (
    NonlinearDemandObservation,
    fit_nonlinear_demand_model,
)
from eurogas_nexus.domain.risk.fundamental_stress import (
    WeatherStressInput,
    run_itp_supply_stress,
    run_weather_demand_stress,
)
from eurogas_nexus.domain.risk.margin_stress import ClearedPosition
from eurogas_nexus.optimization.whole_book import (
    Book,
    Inflow,
    Link,
    Market,
    Outflow,
)


def _fit_synthetic_demand_model():
    """Fit a deterministic nonlinear demand model with strong cold + Dunkelflaute sensitivity."""

    start = date(2026, 1, 1)
    obs: list[NonlinearDemandObservation] = []
    for i in range(90):
        d = start + timedelta(days=i)
        temp = -6.0 + (i % 26) * 1.1
        wind = 2.0 + (i % 7) * 4.5
        load = 55.0 + (i % 5) * 2.0
        solar = 3.0 + (i % 4) * 1.5
        hdd = max(0.0, 18.0 - temp)
        cold_extra = max(0.0, 5.0 - temp) * 1.6
        freeze_extra = max(0.0, 0.0 - temp) * 2.5
        residual_gw = max(0.0, load - wind - solar)
        demand_mwh = 400_000.0 + 18_000.0 * hdd + 10_000.0 * cold_extra + 14_000.0 * freeze_extra
        demand_mwh += 3_500.0 * residual_gw
        obs.append(
            NonlinearDemandObservation(
                gas_day=d,
                demand_mwh=demand_mwh,
                temperature_c=temp,
                power_load_gw=load,
                wind_gw=wind,
                solar_gw=solar,
                is_holiday=False,
            )
        )
    return fit_nonlinear_demand_model(obs, min_train_rows=30)


def _two_hub_book() -> Book:
    d1 = date(2026, 11, 10)
    d2 = date(2026, 11, 11)
    days = (d1, d2)
    return Book(
        days=days,
        currency="EUR",
        markets=(
            Market(
                node="TTF",
                day=d1,
                bid=34.0,
                ask=35.0,
                max_buy_mwh=250_000.0,
                max_sell_mwh=250_000.0,
            ),
            Market(
                node="TTF",
                day=d2,
                bid=34.5,
                ask=35.5,
                max_buy_mwh=250_000.0,
                max_sell_mwh=250_000.0,
            ),
        ),
        inflows=(
            Inflow(
                inflow_id="norway_supply",
                kind="contract",
                node="NORWAY_ENTRY",
                day=d1,
                minimum_mwh=0.0,
                maximum_mwh=120_000.0,
                cost_per_mwh=26.0,
            ),
            Inflow(
                inflow_id="norway_supply",
                kind="contract",
                node="NORWAY_ENTRY",
                day=d2,
                minimum_mwh=0.0,
                maximum_mwh=120_000.0,
                cost_per_mwh=26.0,
            ),
        ),
        outflows=(
            Outflow(
                outflow_id="ttf_firm_demand",
                kind="obligation",
                node="TTF",
                day=d1,
                maximum_mwh=100_000.0,
                firm_mwh=100_000.0,
                value_per_mwh=42.0,
            ),
            Outflow(
                outflow_id="ttf_firm_demand",
                kind="obligation",
                node="TTF",
                day=d2,
                maximum_mwh=100_000.0,
                firm_mwh=100_000.0,
                value_per_mwh=42.0,
            ),
        ),
        links=(
            Link(
                link_id="norway_to_ttf",
                source="NORWAY_ENTRY",
                target="TTF",
                day=d1,
                capacity_mwh=120_000.0,
                cost_per_mwh=1.0,
            ),
            Link(
                link_id="norway_to_ttf",
                source="NORWAY_ENTRY",
                target="TTF",
                day=d2,
                capacity_mwh=120_000.0,
                cost_per_mwh=1.0,
            ),
        ),
    )


def test_weather_demand_stress_propagates_to_whole_book_and_margin() -> None:
    model = _fit_synthetic_demand_model()
    book = _two_hub_book()
    d1, d2 = book.days

    weather_days = (
        WeatherStressInput(
            gas_day=d1,
            baseline_temperature_c=9.0,
            stressed_temperature_c=-4.0,
            baseline_power_load_gw=55.0,
            stressed_power_load_gw=68.0,
            baseline_wind_gw=24.0,
            stressed_wind_gw=2.0,
            baseline_solar_gw=5.0,
            stressed_solar_gw=1.0,
        ),
        WeatherStressInput(
            gas_day=d2,
            baseline_temperature_c=8.0,
            stressed_temperature_c=-6.0,
            baseline_power_load_gw=56.0,
            stressed_power_load_gw=70.0,
            baseline_wind_gw=22.0,
            stressed_wind_gw=1.5,
            baseline_solar_gw=5.0,
            stressed_solar_gw=1.0,
        ),
    )
    cleared = (
        ClearedPosition(
            ccp="ICE_ENDEX",
            hub="TTF",
            tenor="2026-12",
            net_mwh=-120_000.0,  # short futures loses VM on price spike
            mark_price=35.0,
            daily_vol_pct=0.05,
        ),
    )

    res = run_weather_demand_stress(
        book,
        model,
        weather_days,
        hub="TTF",
        desk_load_share=0.10,
        price_shock_pct=0.25,
        im_multiplier=1.40,
        cleared_positions=cleared,
        posted_collateral=250_000.0,
        available_liquidity=2_000_000.0,
    )

    assert res.driver == "weather_demand_shock"
    assert res.human_review_required is True
    assert len(res.physical_volume_shock_by_day) == 2
    assert all(vol > 5_000.0 for _d, vol in res.physical_volume_shock_by_day)
    # Adding unpriced firm obligation + higher hub ask prices worsens whole-book value.
    assert res.whole_book_pnl_impact < 0.0
    assert res.margin_stress is not None
    assert len(res.margin_stress.scenarios) == 1
    assert res.margin_stress.scenarios[0].net_cash_call > 0.0

    payload = res.as_dict()
    assert payload["driver"] == "weather_demand_shock"
    assert payload["margin_stress"] is not None
    assert payload["human_review_required"] is True


def test_weather_demand_stress_validates_inputs() -> None:
    model = _fit_synthetic_demand_model()
    book = _two_hub_book()
    w = (
        WeatherStressInput(
            gas_day=book.days[0],
            baseline_temperature_c=10.0,
            stressed_temperature_c=0.0,
        ),
    )

    with pytest.raises(ValueError, match="desk_load_share"):
        run_weather_demand_stress(book, model, w, hub="TTF", desk_load_share=0.0)
    with pytest.raises(ValueError, match="price_shock_pct"):
        run_weather_demand_stress(book, model, w, hub="TTF", price_shock_pct=-1.0)
    with pytest.raises(ValueError, match="weather_days"):
        run_weather_demand_stress(book, model, (), hub="TTF")


def test_itp_supply_stress_applies_conservative_min_channel_cap() -> None:
    book = _two_hub_book()
    d1 = book.days[0]

    reconciled = (
        ReconciledEdgeDay(
            gas_day=d1,
            edge_id="no_emden_dornum",
            display_name="Norway -> Emden/Dornum",
            gas_quality=GasQualityClass.H_GAS,
            corridor=SupplyOriginCorridor.NORWAY,
            strategy=ReconciliationStrategy.MEAN,
            reconciled_gwh_d=80.0,  # 80,000 MWh/d mean
            reporting_channels=2,
            expected_channels=2,
            channel_values=(("GASSCO", 100.0), ("GTS", 60.0)),  # 60,000 MWh/d min
            bilateral_discrepancy_pct=40.0,
            discrepancy_alert=True,
        ),
    )
    cleared = (
        ClearedPosition(
            ccp="ICE_ENDEX",
            hub="TTF",
            tenor="2026-12",
            net_mwh=-80_000.0,
            mark_price=35.0,
        ),
    )

    conservative = run_itp_supply_stress(
        book,
        reconciled,
        edge_to_link_id={"no_emden_dornum": "norway_to_ttf"},
        hub="TTF",
        use_min_channel_on_discrepancy=True,
        price_shock_pct=0.15,
        cleared_positions=cleared,
        posted_collateral=100_000.0,
        available_liquidity=1_000_000.0,
    )
    mean_only = run_itp_supply_stress(
        book,
        reconciled,
        edge_to_link_id={"no_emden_dornum": "norway_to_ttf"},
        hub="TTF",
        use_min_channel_on_discrepancy=False,
        price_shock_pct=0.15,
    )

    assert conservative.driver == "itp_supply_curtailment"
    # Nominal link cap 120,000 MWh/d -> min channel 60,000 MWh/d => 60,000 MWh cut.
    assert conservative.physical_volume_shock_by_day == ((d1, pytest.approx(60_000.0)),)
    # Mean channel 80,000 MWh/d => 40,000 MWh cut.
    assert mean_only.physical_volume_shock_by_day == ((d1, pytest.approx(40_000.0)),)
    # Tighter curtailment costs more (replacing 27 EUR/MWh flow with higher TTF ask).
    assert conservative.whole_book_pnl_impact < mean_only.whole_book_pnl_impact < 0.0
    assert conservative.margin_stress is not None
    assert conservative.margin_stress.scenarios[0].net_cash_call > 0.0


def test_intraday_balancing_the_wdo_hourly_breach_and_flex_fee() -> None:
    # Daily entry == daily exit == 24,000 MWh (EOD balanced), but morning exit exceeds entry,
    # creating a midday cumulative short of -3,000 MWh vs 7.5% band (1,800 MWh).
    profile = [
        HourlyProfilePoint(hour_index=h, entry_mwh=750.0, exit_mwh=1_250.0) for h in range(12)
    ] + [
        HourlyProfilePoint(hour_index=h, entry_mwh=1_250.0, exit_mwh=750.0) for h in range(12, 24)
    ]
    rule = IntradayBalancingRule(
        regime="THE",
        hourly_tolerance_pct=0.075,
        within_day_charge_per_mwh=0.65,
        eod_long_cashout_price=30.0,
        eod_short_cashout_price=40.0,
    )
    res = assess_intraday_balancing(profile, rule)
    assert res.status == "BREACH"
    assert res.tolerance_band_mwh == pytest.approx(1_800.0)
    assert res.eod_imbalance_mwh == pytest.approx(0.0)
    assert res.estimated_eod_cashout_amount == pytest.approx(0.0)
    assert res.peak_abs_cumulative_imbalance_mwh == pytest.approx(6_000.0)
    assert res.breach_hours > 0
    assert res.estimated_within_day_charges == pytest.approx(res.total_hourly_breach_mwh * 0.65)
    assert res.human_review_required is True
    assert len(res.as_dict()["hourly_trajectory"]) == 24


def test_intraday_balancing_ttf_gts_sbs_aggravation_vs_helping() -> None:
    # Small cumulative short (-500 MWh) well inside a 2,400 MWh tolerance band.
    short_profile = [
        HourlyProfilePoint(hour_index=h, entry_mwh=950.0, exit_mwh=1_000.0) for h in range(10)
    ] + [
        HourlyProfilePoint(hour_index=h, entry_mwh=1_000.0, exit_mwh=1_000.0) for h in range(10, 24)
    ]
    aggravating_rule = IntradayBalancingRule(
        regime="TTF",
        hourly_tolerance_pct=0.10,
        within_day_charge_per_mwh=1.20,
        gts_sbs_zone="orange",
        gts_system_short=True,
    )
    helping_rule = IntradayBalancingRule(
        regime="TTF",
        hourly_tolerance_pct=0.10,
        within_day_charge_per_mwh=1.20,
        gts_sbs_zone="orange",
        gts_system_short=False,  # system is long, shipper is short -> helping!
    )
    calm_rule = IntradayBalancingRule(
        regime="TTF",
        hourly_tolerance_pct=0.10,
        gts_sbs_zone="dark_green",
        gts_system_short=True,
    )

    agg = assess_intraday_balancing(short_profile, aggravating_rule)
    hlp = assess_intraday_balancing(short_profile, helping_rule)
    clm = assess_intraday_balancing(short_profile, calm_rule)

    assert agg.status == "BREACH"
    assert agg.breach_hours == 24
    assert agg.estimated_within_day_charges > 0.0
    assert hlp.status == "OK"
    assert hlp.breach_hours == 0
    assert clm.status == "OK"


def test_intraday_balancing_nbp_watch_and_eod_cashout_and_dst() -> None:
    # 25-hour autumn DST transition day with EOD short of -850 MWh vs 1,000 MWh band (85% -> WATCH).
    profile = [
        HourlyProfilePoint(hour_index=h, entry_mwh=400.0, exit_mwh=434.0) for h in range(25)
    ]
    rule = IntradayBalancingRule(
        regime="NBP",
        hourly_tolerance_pct=0.05,
        hourly_tolerance_floor_mwh=1_000.0,
        eod_short_cashout_price=42.5,
        eod_long_cashout_price=31.0,
    )
    res = assess_intraday_balancing(profile, rule)
    assert res.status == "WATCH"
    assert res.breach_hours == 0
    assert res.eod_imbalance_mwh == pytest.approx(-850.0)
    assert res.estimated_eod_cashout_amount == pytest.approx(-850.0 * 42.5)


def test_intraday_balancing_validation_errors() -> None:
    with pytest.raises(ValueError, match="hour_index"):
        HourlyProfilePoint(hour_index=25, entry_mwh=10.0, exit_mwh=10.0)
    with pytest.raises(ValueError, match="entry_mwh"):
        HourlyProfilePoint(hour_index=0, entry_mwh=-1.0, exit_mwh=10.0)
    with pytest.raises(ValueError, match="hourly_tolerance_pct"):
        IntradayBalancingRule(regime="THE", hourly_tolerance_pct=1.5)
    with pytest.raises(ValueError, match="hourly_profile"):
        assess_intraday_balancing((), IntradayBalancingRule(regime="THE"))
