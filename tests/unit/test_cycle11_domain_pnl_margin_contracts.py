"""Wave 2A (Cycle 11): holidays, NBP DST, P&L explain, IM/VM margin, 9 contracts, swing."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from eurogas_nexus.api.app import create_app
from eurogas_nexus.domain.contracts import kinds
from eurogas_nexus.domain.contracts.swing import SwingContractSpec, optimize_swing_nominations
from eurogas_nexus.domain.lng.voyage import boil_off_mmbtu
from eurogas_nexus.domain.market.holidays import (
    easter_sunday,
    eu_exchange_holidays,
    is_working_day,
    uk_bank_holidays,
)
from eurogas_nexus.domain.market.products import (
    contract_energy_mwh,
    nbp_contract_energy_mwh,
    resolve_product,
)
from eurogas_nexus.domain.portfolio.pnl_explain import (
    NewTradeLeg,
    PhysicalImbalanceLeg,
    PositionSnapshotLeg,
    compute_pnl_explain,
)
from eurogas_nexus.domain.risk.margin_stress import ClearedPosition, compute_margin_stress


def test_uk_and_eu_exchange_holidays_and_extended_weekend() -> None:
    assert easter_sunday(2026) == date(2026, 4, 5)
    uk_2026 = uk_bank_holidays(2026)
    eu_2026 = eu_exchange_holidays(2026)
    assert date(2026, 4, 3) in uk_2026  # Good Friday
    assert date(2026, 4, 6) in uk_2026  # Easter Monday
    assert date(2026, 5, 4) in uk_2026  # Early May Bank Holiday
    assert date(2026, 5, 1) in eu_2026  # EU Labour Day
    assert not is_working_day(date(2026, 4, 3), "NBP")

    # Thursday before Easter 2026 -> 4-day extended weekend (Fri Apr 3 .. Mon Apr 6).
    we_easter = resolve_product("WE", date(2026, 4, 2), market="NBP", extend_weekend_holidays=True)
    assert we_easter.first_gas_day == date(2026, 4, 3)
    assert we_easter.last_gas_day == date(2026, 4, 6)
    assert we_easter.gas_days == 4

    # DA on Thursday before Good Friday skips Fri/Sat/Sun/Mon -> Tuesday Apr 7.
    da_easter = resolve_product("DA", date(2026, 4, 2), market="NBP")
    assert da_easter.first_gas_day == date(2026, 4, 7)


def test_nbp_fixed_1000_therms_per_gas_day_invariant_to_dst() -> None:
    # EU gas day runs 06:00 -> 06:00 CET/CEST, so the 23h spring DST gas day is Saturday
    # 2026-03-28 (05:00 UTC -> 04:00 UTC) and 25h autumn DST gas day is Saturday 2026-10-24.
    spring = resolve_product("WD", date(2026, 3, 28))
    autumn = resolve_product("WD", date(2026, 10, 24))
    assert spring.hours == 23.0
    assert autumn.hours == 25.0

    # Continental TTF 1 MW varies with DST hours (23 MWh vs 25 MWh).
    assert contract_energy_mwh("TTF", 1.0, spring, unit="MW") == 23.0
    assert contract_energy_mwh("TTF", 1.0, autumn, unit="MW") == 25.0

    # ICE Endex NBP 1 lot is fixed 1,000 therms/gas-day regardless of DST!
    e_spring = contract_energy_mwh("NBP", 1.0, spring, unit="lots")
    e_autumn = contract_energy_mwh("NBP", 1.0, autumn, unit="lots")
    assert e_spring == pytest.approx(e_autumn, rel=1e-12)
    assert e_spring == pytest.approx(nbp_contract_energy_mwh(1.0, 1), rel=1e-12)


def test_daily_pnl_explain_reconciles_identically_and_exposes_api() -> None:
    breakdown = compute_pnl_explain(
        prior_positions=[
            PositionSnapshotLeg(hub="TTF", tenor="2027-01", net_mwh=10_000, currency="EUR"),
            PositionSnapshotLeg(hub="TTF", tenor="2027-04", net_mwh=-10_000, currency="EUR"),
            PositionSnapshotLeg(hub="NBP", tenor="2027-01", net_mwh=5_000, currency="GBP"),
        ],
        prior_prices={("TTF", "2027-01"): 35.0, ("TTF", "2027-04"): 30.0, ("NBP", "2027-01"): 28.0},
        today_prices={("TTF", "2027-01"): 37.0, ("TTF", "2027-04"): 31.0, ("NBP", "2027-01"): 29.0},
        prior_fx={"EUR": 1.0, "GBP": 1.16},
        today_fx={"EUR": 1.0, "GBP": 1.18},
        reporting_currency="EUR",
        new_trades=[
            NewTradeLeg(
                hub="TTF", tenor="2027-01", signed_mwh=2_000, trade_price=36.5, currency="EUR"
            )
        ],
        imbalances=[
            PhysicalImbalanceLeg(
                hub="TTF",
                imbalance_mwh=-500,
                cashout_price=39.0,
                reference_price=37.0,
                currency="EUR",
            )
        ],
    )
    # Parallel shift on TTF is +1.5 (net 0 MWh => 0); slope is +0.5/-0.5 => +10,000 EUR.
    assert breakdown.curve_slope_twist_pnl == pytest.approx(10_000.0, abs=1e-6)
    assert breakdown.new_trades_pnl == pytest.approx(1_000.0, abs=1e-6)
    assert breakdown.physical_imbalance_pnl == pytest.approx(-1_000.0, abs=1e-6)
    assert breakdown.fx_revaluation_pnl > 0.0
    assert breakdown.fx_cross_term_pnl > 0.0
    assert breakdown.unexplained_residual_pnl == pytest.approx(0.0, abs=1e-6)

    client = TestClient(create_app())
    resp = client.post(
        "/api/portfolio/pnl-explain",
        json={
            "reporting_currency": "EUR",
            "prior_positions": [
                {"hub": "TTF", "tenor": "2027-01", "net_mwh": 1000, "currency": "EUR"}
            ],
            "prior_prices": {"TTF:2027-01": 35.0},
            "today_prices": {"TTF:2027-01": 36.0},
            "prior_fx": {"EUR": 1.0},
            "today_fx": {"EUR": 1.0},
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["curve_parallel_shift_pnl"] == 1000.0


def test_margin_stress_im_vm_and_api() -> None:
    report = compute_margin_stress(
        positions=[
            ClearedPosition(
                ccp="ICE_CLEAR_EUROPE", hub="TTF", tenor="2027-01", net_mwh=-50_000, mark_price=40.0
            ),
            ClearedPosition(
                ccp="ICE_CLEAR_EUROPE", hub="TTF", tenor="2027-04", net_mwh=20_000, mark_price=35.0
            ),
        ],
        posted_collateral=200_000.0,
        available_liquidity=1_000_000.0,
    )
    assert report.baseline_im > 0.0
    # Short net 30,000 MWh loses heavily under 2022 +150% spike -> BREACH!
    assert report.worst_case_scenario == "crisis_2022_spike_up_150pct"
    assert report.overall_status == "BREACH"
    assert report.worst_case_net_call > 1_000_000.0

    client = TestClient(create_app())
    resp = client.post(
        "/api/portfolio/margin-stress",
        json={
            "reporting_currency": "EUR",
            "positions": [
                {
                    "ccp": "ECC",
                    "hub": "THE",
                    "tenor": "2027-01",
                    "net_mwh": 1000,
                    "mark_price": 35.0,
                }
            ],
            "posted_collateral": 10000.0,
            "available_liquidity": 500000.0,
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["overall_status"] == "ADEQUATE"


def test_all_five_unlocked_physical_asset_contract_kinds() -> None:
    storage = kinds.parse_terms(
        kinds.STORAGE_CAPACITY,
        {
            "operator_name": "TAQA",
            "facility_name": "Bergermeer",
            "hub": "TTF",
            "period_start": "2026-04-01",
            "period_end": "2027-03-31",
            "working_gas_volume_mwh": 500_000,
            "max_injection_mwh_per_day": 5_000,
            "max_withdrawal_mwh_per_day": 8_000,
            "fixed_capacity_fee": 2.5,
            "price_unit": "EUR/MWh",
        },
    )
    assert (
        kinds.derive_base_fields(kinds.STORAGE_CAPACITY, storage)["resource_type"]
        == "STORAGE_CAPACITY"
    )

    transport = kinds.parse_terms(
        kinds.TRANSPORT_CAPACITY,
        {
            "tso_name": "GTS",
            "point_name": "Bunde",
            "cam_product": "QUARTERLY",
            "period_start": "2026-10-01",
            "period_end": "2026-12-31",
            "booked_capacity": 10_000,
            "tariff_rate": 0.45,
            "commodity_levy": 0.05,
        },
    )
    assert kinds.derive_base_fields(kinds.TRANSPORT_CAPACITY, transport)[
        "contract_price_gbp_mwh"
    ] == pytest.approx(0.5)

    terminal = kinds.parse_terms(
        kinds.LNG_TERMINAL_CAPACITY,
        {
            "operator_name": "Gate",
            "terminal_name": "Gate Terminal",
            "terminal_hub": "TTF",
            "period_start": "2026-01-01",
            "period_end": "2026-12-31",
            "annual_slots": 6,
            "send_out_mwh_per_day": 40_000,
            "regas_tariff": 0.85,
        },
    )
    assert kinds.position_hub_text(kinds.LNG_TERMINAL_CAPACITY, terminal, "Gate") == "TTF"

    spa = kinds.parse_terms(
        kinds.LNG_TERM_SPA,
        {
            "seller_name": "QatarEnergy",
            "delivery_term": "DES",
            "discharge_terminal": "Zeebrugge",
            "terminal_hub": "ZTP",
            "period_start": "2026-01-01",
            "period_end": "2030-12-31",
            "acq_mmbtu_per_year": 36_000_000,
            "cargoes_per_year": 10,
        },
    )
    assert kinds.derive_base_fields(kinds.LNG_TERM_SPA, spa)["delivery_quantity_mwh_per_day"] > 0

    swap = kinds.parse_terms(
        kinds.HUB_TRADE,
        {
            "counterparty_name": "Shell",
            "side": "BUY",
            "hub": "TTF",
            "period_start": "2027-01-01",
            "period_end": "2027-01-31",
            "quantity": 1000,
            "price_type": "spread_swap",
            "second_leg_hub": "NBP",
            "differential": 0.75,
        },
    )
    assert "NBP" in kinds.derive_base_fields(kinds.HUB_TRADE, swap)["allowed_exit_points"]


def test_swing_take_or_pay_optimizer_and_compound_boil_off() -> None:
    spec = SwingContractSpec(
        dcq_mwh=100.0,
        min_dcq_mwh=60.0,
        max_dcq_mwh=140.0,
        min_acq_mwh=350.0,
        max_acq_mwh=480.0,
        top_penalty_pct=100.0,
        carry_forward_mwh=20.0,
        makeup_bank_mwh=30.0,
    )
    res = optimize_swing_nominations(spec, [25.0, 45.0, 50.0, 28.0], contract_prices=35.0)
    assert res.effective_top_floor_mwh == 330.0
    assert res.swing_optionality_value > 0.0
    assert res.optimal_total_value > res.flat_dcq_value
    # Must nominate max on high-price days (45, 50) and min on low-price day (25).
    assert res.daily_nominations_mwh[1] == 140.0
    assert res.daily_nominations_mwh[2] == 140.0

    # Compound boil-off is slightly lower than linear approximation.
    lin = boil_off_mmbtu(Decimal("3600000"), Decimal("0.15"), Decimal("14"), compound=False)
    comp = boil_off_mmbtu(Decimal("3600000"), Decimal("0.15"), Decimal("14"), compound=True)
    assert Decimal(0) < comp < lin
