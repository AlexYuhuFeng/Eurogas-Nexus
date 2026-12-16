"""Wave 11B tests: microstructure, LNG quality/laytime, EFET credit/hedging, bulkhead & alerts."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from eurogas_nexus.application.quant_bulkhead import (
    BulkheadFullError,
    QuantBulkheadExecutor,
)
from eurogas_nexus.domain.lng.quality_and_laytime import (
    compute_laytime_demurrage,
    evaluate_lng_quality_adjustment,
)
from eurogas_nexus.domain.market.tso_microstructure import (
    NC_TAR_MULTIPLIER_BOUNDS,
    PRISMA_RBP_AUCTION_SCHEDULE,
    TSO_RENOMINATION_RULES,
    compute_renomination_envelope,
    price_short_term_capacity,
)
from eurogas_nexus.domain.monitoring.alert_grouping import (
    AlertCandidate,
    AlertPolicy,
    group_and_suppress_alerts,
)
from eurogas_nexus.domain.risk.capital_and_credit import (
    CounterpartyCreditLimit,
    CounterpartyExposure,
    compute_efet_netted_credit,
    select_optimal_hedge_venue,
)

# ---------------------------------------------------------------------------
# 1. TSO Physical Microstructure
# ---------------------------------------------------------------------------


def test_prisma_schedule_and_nc_tar_short_term_capacity_pricing() -> None:
    assert set(PRISMA_RBP_AUCTION_SCHEDULE) == {
        "ANNUAL",
        "QUARTERLY",
        "MONTHLY",
        "DAILY",
        "WITHIN_DAY",
    }
    assert NC_TAR_MULTIPLIER_BOUNDS["QUARTERLY"] == (1.1, 1.5)
    assert NC_TAR_MULTIPLIER_BOUNDS["MONTHLY"] == (1.25, 1.5)
    assert NC_TAR_MULTIPLIER_BOUNDS["DAILY"] == (1.5, 3.0)
    assert NC_TAR_MULTIPLIER_BOUNDS["WITHIN_DAY"] == (1.5, 3.0)

    # Published multiplier with seasonal factor & interruptible discount.
    q = price_short_term_capacity(
        0.50,
        "MONTHLY",
        seasonal_factor=1.20,
        short_term_multiplier=1.40,
        interruptible_discount_pct=10.0,
    )
    assert q.product_kind == "MONTHLY"
    assert q.multiplier_source == "operator_published"
    assert q.is_indicative is False
    assert q.human_review_required is False
    assert q.warnings == ()
    assert q.effective_reserve_eur_mwh == pytest.approx(0.50 * 1.40 * 1.20 * 0.90)
    assert q.min_bound_reserve_eur_mwh == pytest.approx(0.50 * 1.25 * 1.20 * 0.90)
    assert q.max_bound_reserve_eur_mwh == pytest.approx(0.50 * 1.50 * 1.20 * 0.90)

    # Omitted short-term multiplier never silently masquerades as published:
    # flags indicative + human_review_required + warning + legal min/max band.
    ind = price_short_term_capacity(1.00, "DAILY")
    assert ind.is_indicative is True
    assert ind.human_review_required is True
    assert ind.multiplier_source == "nc_tar_bound_midpoint"
    assert ind.short_term_multiplier == pytest.approx(2.25)
    assert ind.min_bound_reserve_eur_mwh == pytest.approx(1.50)
    assert ind.max_bound_reserve_eur_mwh == pytest.approx(3.00)
    assert len(ind.warnings) == 1

    # Out-of-bounds NC TAR multipliers and missing/negative annual tariffs are rejected.
    with pytest.raises(ValueError, match="ACER NC TAR bounds"):
        price_short_term_capacity(1.00, "MONTHLY", short_term_multiplier=1.80)
    with pytest.raises(ValueError, match="ACER NC TAR bounds"):
        price_short_term_capacity(1.00, "DAILY", short_term_multiplier=1.20)
    with pytest.raises(ValueError, match="finite"):
        price_short_term_capacity(None, "QUARTERLY")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="non-negative"):
        price_short_term_capacity(-0.2, "QUARTERLY")
    with pytest.raises(ValueError, match="Unsupported capacity product_kind"):
        price_short_term_capacity(1.0, "WEEKEND")


def test_tso_renomination_clock_and_envelope_bounds() -> None:
    assert set(TSO_RENOMINATION_RULES) == {
        "GTS",
        "THE",
        "FLUXYS",
        "GRTGAZ",
        "NATIONAL_GAS",
    }
    for rule in TSO_RENOMINATION_RULES.values():
        assert rule.lead_time_hours == 2
        assert rule.full_hour_alignment is True

    gas_day_start = datetime(2026, 12, 16, 5, 0, tzinfo=UTC)

    # Exact top-of-hour 05:00 -> gate 05:00 -> editable from 07:00 -> 22 editable hours.
    env_exact = compute_renomination_envelope(
        "GTS",
        now_utc=datetime(2026, 12, 16, 5, 0, tzinfo=UTC),
        gas_day_start_utc=gas_day_start,
        gas_day_hours=24,
        scheduled_daily_mwh=2400.0,  # 100 MWh/h
        capacity_daily_mwh=4800.0,  # 200 MWh/h
    )
    assert env_exact.locked_hours == 2
    assert env_exact.remaining_editable_hours == 22
    assert env_exact.window_open is True
    assert env_exact.locked_mwh == pytest.approx(200.0)
    assert env_exact.min_daily_mwh == pytest.approx(200.0)
    assert env_exact.max_daily_mwh == pytest.approx(200.0 + 22 * 200.0)
    assert env_exact.max_turn_down_mwh == pytest.approx(2200.0)
    assert env_exact.max_turn_up_mwh == pytest.approx(2200.0)

    # 15 minutes past the hour (05:15) misses 05:00 gate -> gate 06:00 -> editable from 08:00 (21h).
    env_mid = compute_renomination_envelope(
        "THE",
        now_utc=datetime(2026, 12, 16, 5, 15, tzinfo=UTC),
        gas_day_start_utc=gas_day_start,
        gas_day_hours=24,
        scheduled_daily_mwh=2400.0,
        capacity_daily_mwh=4800.0,
    )
    assert env_mid.gate_hour_utc == datetime(2026, 12, 16, 6, 0, tzinfo=UTC)
    assert env_mid.first_editable_hour_utc == datetime(2026, 12, 16, 8, 0, tzinfo=UTC)
    assert env_mid.remaining_editable_hours == 21
    assert env_mid.min_daily_mwh == pytest.approx(300.0)
    assert env_mid.max_daily_mwh == pytest.approx(300.0 + 21 * 200.0)

    # Window closed (<= 2h before gas day end at 05:00 D+1).
    env_closed = compute_renomination_envelope(
        "NATIONAL_GAS",
        now_utc=datetime(2026, 12, 17, 3, 0, tzinfo=UTC),
        gas_day_start_utc=gas_day_start,
        gas_day_hours=24,
        scheduled_daily_mwh=2400.0,
        capacity_daily_mwh=4800.0,
    )
    assert env_closed.remaining_editable_hours == 0
    assert env_closed.window_open is False
    assert env_closed.min_daily_mwh == pytest.approx(2400.0)
    assert env_closed.max_daily_mwh == pytest.approx(2400.0)

    # DST 23-hour gas day support.
    env_dst = compute_renomination_envelope(
        "FLUXYS",
        now_utc=datetime(2026, 3, 29, 2, 0, tzinfo=UTC),
        gas_day_start_utc=datetime(2026, 3, 29, 5, 0, tzinfo=UTC),
        gas_day_hours=23,
        scheduled_daily_mwh=2300.0,
        capacity_daily_mwh=4600.0,
    )
    assert env_dst.remaining_editable_hours == 23
    assert env_dst.min_daily_mwh == pytest.approx(0.0)
    assert env_dst.max_daily_mwh == pytest.approx(4600.0)

    with pytest.raises(ValueError, match="Unknown TSO"):
        compute_renomination_envelope(
            "UNKNOWN_TSO",
            now_utc=gas_day_start,
            gas_day_start_utc=gas_day_start,
            scheduled_daily_mwh=100.0,
            capacity_daily_mwh=200.0,
        )
    with pytest.raises(ValueError, match="exceeds capacity"):
        compute_renomination_envelope(
            "GRTGAZ",
            now_utc=gas_day_start,
            gas_day_start_utc=gas_day_start,
            scheduled_daily_mwh=5000.0,
            capacity_daily_mwh=4800.0,
        )


# ---------------------------------------------------------------------------
# 2. LNG Quality & Laytime Demurrage
# ---------------------------------------------------------------------------


def test_lng_quality_wobbe_compliance_and_remediation_fees() -> None:
    in_spec = evaluate_lng_quality_adjustment(
        51.2,
        49.0,
        52.5,
        1_000_000.0,
        ballasting_fee_eur_mwh=0.18,
        blending_fee_eur_mwh=0.25,
    )
    assert in_spec.status == "IN_SPEC"
    assert in_spec.in_spec is True
    assert in_spec.deviation_mj_m3 == pytest.approx(0.0)
    assert in_spec.total_adjustment_cost_eur == pytest.approx(0.0)

    rich = evaluate_lng_quality_adjustment(
        53.8,
        49.0,
        52.5,
        1_000_000.0,
        ballasting_fee_eur_mwh=0.18,
        blending_fee_eur_mwh=0.25,
    )
    assert rich.status == "RICH_NEEDS_BALLASTING"
    assert rich.in_spec is False
    assert rich.deviation_mj_m3 == pytest.approx(1.3)
    assert rich.remediation_action == "nitrogen_ballasting"
    assert rich.total_adjustment_cost_eur == pytest.approx(180_000.0)

    lean = evaluate_lng_quality_adjustment(
        48.1,
        49.0,
        52.5,
        800_000.0,
        ballasting_fee_eur_mwh=0.18,
        blending_fee_eur_mwh=0.25,
    )
    assert lean.status == "LEAN_NEEDS_ENRICHMENT"
    assert lean.in_spec is False
    assert lean.deviation_mj_m3 == pytest.approx(0.9)
    assert lean.remediation_action == "enrichment_blending"
    assert lean.total_adjustment_cost_eur == pytest.approx(200_000.0)

    with pytest.raises(ValueError, match="terminal_max_wobbe"):
        evaluate_lng_quality_adjustment(50.0, 53.0, 51.0, 100_000.0)


def test_lng_nor_laycan_demurrage_and_despatch_clock() -> None:
    laycan_start = datetime(2026, 12, 10, 6, 0, tzinfo=UTC)
    laycan_end = datetime(2026, 12, 12, 6, 0, tzinfo=UTC)

    # EARLY arrival: NOR 12h before laycan; early_arrival_counts_from_laycan=True ->
    # billable laytime starts at laycan_start (48h billable vs 36h allowed = 12h demurrage).
    early_dem = compute_laytime_demurrage(
        laycan_start_utc=laycan_start,
        laycan_end_utc=laycan_end,
        nor_tendered_utc=laycan_start - timedelta(hours=12),
        discharge_completed_utc=laycan_start + timedelta(hours=48),
        allowed_laytime_hours=36.0,
        demurrage_rate_eur_per_day=96_000.0,
        despatch_rate_eur_per_day=48_000.0,
        early_arrival_counts_from_laycan=True,
    )
    assert early_dem.arrival_status == "EARLY"
    assert early_dem.waiting_before_laycan_hours == pytest.approx(12.0)
    assert early_dem.billable_laytime_hours == pytest.approx(48.0)
    assert early_dem.demurrage_hours == pytest.approx(12.0)
    assert early_dem.demurrage_eur == pytest.approx(48_000.0)
    assert early_dem.despatch_eur == pytest.approx(0.0)
    assert early_dem.net_cost_eur == pytest.approx(48_000.0)

    # Same timestamps with early_arrival_counts_from_laycan=False -> 60h billable = 24h demurrage.
    early_from_nor = compute_laytime_demurrage(
        laycan_start_utc=laycan_start,
        laycan_end_utc=laycan_end,
        nor_tendered_utc=laycan_start - timedelta(hours=12),
        discharge_completed_utc=laycan_start + timedelta(hours=48),
        allowed_laytime_hours=36.0,
        demurrage_rate_eur_per_day=96_000.0,
        early_arrival_counts_from_laycan=False,
    )
    assert early_from_nor.billable_laytime_hours == pytest.approx(60.0)
    assert early_from_nor.demurrage_eur == pytest.approx(96_000.0)

    # IN_LAYCAN fast discharge -> earns despatch (negative net_cost_eur).
    in_laycan_desp = compute_laytime_demurrage(
        laycan_start_utc=laycan_start,
        laycan_end_utc=laycan_end,
        nor_tendered_utc=laycan_start + timedelta(hours=4),
        discharge_completed_utc=laycan_start + timedelta(hours=28),
        allowed_laytime_hours=36.0,
        demurrage_rate_eur_per_day=96_000.0,
        despatch_rate_eur_per_day=48_000.0,
    )
    assert in_laycan_desp.arrival_status == "IN_LAYCAN"
    assert in_laycan_desp.billable_laytime_hours == pytest.approx(24.0)
    assert in_laycan_desp.despatch_hours == pytest.approx(12.0)
    assert in_laycan_desp.despatch_eur == pytest.approx(24_000.0)
    assert in_laycan_desp.net_cost_eur == pytest.approx(-24_000.0)

    # LATE arrival.
    late = compute_laytime_demurrage(
        laycan_start_utc=laycan_start,
        laycan_end_utc=laycan_end,
        nor_tendered_utc=laycan_end + timedelta(hours=6),
        discharge_completed_utc=laycan_end + timedelta(hours=42),
        allowed_laytime_hours=36.0,
        demurrage_rate_eur_per_day=96_000.0,
    )
    assert late.arrival_status == "LATE"
    assert late.demurrage_eur == pytest.approx(0.0)
    assert late.despatch_eur == pytest.approx(0.0)

    with pytest.raises(ValueError, match="discharge_completed_utc"):
        compute_laytime_demurrage(
            laycan_start_utc=laycan_start,
            laycan_end_utc=laycan_end,
            nor_tendered_utc=laycan_start + timedelta(hours=10),
            discharge_completed_utc=laycan_start + timedelta(hours=5),
            allowed_laytime_hours=36.0,
            demurrage_rate_eur_per_day=96_000.0,
        )


# ---------------------------------------------------------------------------
# 3. EFET Credit Netting & Liquidity-Constrained Hedge Venue Selector
# ---------------------------------------------------------------------------


def test_efet_netted_credit_vs_gross_and_cross_netting_set_isolation() -> None:
    exposures = [
        # Synthetic Counterparty Alpha: EFET netting enabled across NS-GAS, separate NS-PWR.
        CounterpartyExposure("Synthetic-Alpha", "NS-GAS", 1_200_000.0, "T1"),
        CounterpartyExposure("Synthetic-Alpha", "NS-GAS", -500_000.0, "T2"),
        CounterpartyExposure("Synthetic-Alpha", "NS-PWR", -400_000.0, "T3"),
        # Synthetic Counterparty Beta: EFET netting disabled -> gross positive only.
        CounterpartyExposure("Synthetic-Beta", "NS-GAS", 1_200_000.0, "T4"),
        CounterpartyExposure("Synthetic-Beta", "NS-GAS", -500_000.0, "T5"),
        # Synthetic Counterparty Gamma: no configured limit -> fail closed breach.
        CounterpartyExposure("Synthetic-Gamma", "NS-GAS", 50_000.0, "T6"),
    ]
    limits = [
        CounterpartyCreditLimit(
            "Synthetic-Alpha",
            credit_limit_eur=1_000_000.0,
            efet_netting_enabled=True,
            collateral_held_eur=100_000.0,
        ),
        CounterpartyCreditLimit(
            "Synthetic-Beta",
            credit_limit_eur=1_000_000.0,
            efet_netting_enabled=False,
        ),
    ]

    summary = compute_efet_netted_credit(exposures, limits)

    alpha = summary.by_counterparty["Synthetic-Alpha"]
    # NS-GAS nets to 700k; NS-PWR (-400k) floors at 0 and does NOT cross-net against NS-GAS!
    assert alpha.gross_positive_exposure_eur == pytest.approx(1_200_000.0)
    assert alpha.netted_exposure_eur == pytest.approx(700_000.0)
    assert alpha.netting_benefit_eur == pytest.approx(500_000.0)
    assert alpha.effective_exposure_eur == pytest.approx(600_000.0)  # minus 100k collateral
    assert alpha.utilization_pct == pytest.approx(60.0)
    assert alpha.headroom_eur == pytest.approx(400_000.0)
    assert alpha.breached is False
    assert alpha.status == "OK"

    beta = summary.by_counterparty["Synthetic-Beta"]
    assert beta.netted_exposure_eur == pytest.approx(1_200_000.0)
    assert beta.netting_benefit_eur == pytest.approx(0.0)
    assert beta.breached is True
    assert beta.status == "BREACH"

    gamma = summary.by_counterparty["Synthetic-Gamma"]
    assert gamma.credit_limit_eur == pytest.approx(0.0)
    assert gamma.breached is True
    assert set(summary.breached_counterparties) == {"Synthetic-Beta", "Synthetic-Gamma"}


def test_select_optimal_hedge_venue_cleared_otc_split_and_shortfall() -> None:
    # 1. Cleared cheaper and cash sufficient -> CLEARED.
    cleared = select_optimal_hedge_venue(
        hedge_mwh=100_000.0,
        mark_price=35.0,
        cleared_spread_eur_mwh=0.05,
        otc_spread_eur_mwh=0.20,
        cleared_im_rate_pct=12.0,
        stress_price_shock_pct=20.0,
        available_cash_liquidity_eur=5_000_000.0,
        available_otc_credit_eur=2_000_000.0,
        funding_rate_pct=4.5,
        horizon_days=90,
    )
    assert cleared.recommended_venue == "CLEARED"
    assert cleared.feasible is True
    assert cleared.cleared_mwh == pytest.approx(100_000.0)
    assert cleared.otc_mwh == pytest.approx(0.0)
    assert cleared.human_review_required is True

    # 2. Cash constrained -> optimal SPLIT between cleared and bilateral OTC.
    # Cleared cash per MWh = 35 * (0.12 + 0.20) = 11.20 EUR/MWh.
    # With 560,000 EUR cash -> max 50,000 MWh cleared, remaining 50,000 MWh via OTC (credit = 350k).
    split = select_optimal_hedge_venue(
        hedge_mwh=100_000.0,
        mark_price=35.0,
        cleared_spread_eur_mwh=0.05,
        otc_spread_eur_mwh=0.20,
        cleared_im_rate_pct=12.0,
        stress_price_shock_pct=20.0,
        available_cash_liquidity_eur=560_000.0,
        available_otc_credit_eur=500_000.0,
        funding_rate_pct=4.5,
        horizon_days=90,
    )
    assert split.recommended_venue == "SPLIT"
    assert split.feasible is True
    assert split.cleared_mwh == pytest.approx(50_000.0)
    assert split.otc_mwh == pytest.approx(50_000.0)
    assert split.cleared_cash_required_eur == pytest.approx(560_000.0)
    assert split.otc_credit_used_eur == pytest.approx(350_000.0)
    assert split.human_review_required is True

    # 3. OTC cheaper all-in (high IM funding rate + tight OTC spread) -> BILATERAL_OTC.
    otc = select_optimal_hedge_venue(
        hedge_mwh=50_000.0,
        mark_price=40.0,
        cleared_spread_eur_mwh=0.10,
        otc_spread_eur_mwh=0.08,
        cleared_im_rate_pct=15.0,
        stress_price_shock_pct=20.0,
        available_cash_liquidity_eur=5_000_000.0,
        available_otc_credit_eur=2_000_000.0,
        funding_rate_pct=6.0,
        horizon_days=180,
    )
    assert otc.recommended_venue == "BILATERAL_OTC"
    assert otc.otc_mwh == pytest.approx(50_000.0)
    assert otc.cleared_mwh == pytest.approx(0.0)

    # 4. Both cash and credit exhausted -> CONSTRAINED_PARTIAL with exact shortfall.
    partial = select_optimal_hedge_venue(
        hedge_mwh=100_000.0,
        mark_price=35.0,
        cleared_spread_eur_mwh=0.05,
        otc_spread_eur_mwh=0.20,
        cleared_im_rate_pct=12.0,
        stress_price_shock_pct=20.0,
        available_cash_liquidity_eur=112_000.0,  # 10,000 MWh cleared
        available_otc_credit_eur=70_000.0,  # 10,000 MWh OTC
        funding_rate_pct=4.5,
        horizon_days=90,
    )
    assert partial.recommended_venue == "CONSTRAINED_PARTIAL"
    assert partial.feasible is False
    assert partial.cleared_mwh == pytest.approx(10_000.0)
    assert partial.otc_mwh == pytest.approx(10_000.0)
    assert partial.unhedged_shortfall_mwh == pytest.approx(80_000.0)


# ---------------------------------------------------------------------------
# 4. SRE Quant Bulkhead Executor
# ---------------------------------------------------------------------------


def test_quant_bulkhead_admission_control_stats_timeout_and_shutdown() -> None:
    started = threading.Barrier(2, timeout=5.0)
    release = threading.Event()

    def _blocking_job(tag: str) -> str:
        started.wait()
        release.wait(timeout=5.0)
        return f"done:{tag}"

    with QuantBulkheadExecutor(max_workers=2, max_queued=1) as bulkhead:
        f1 = bulkhead.submit("lsmc-1", _blocking_job, "1")
        f2 = bulkhead.submit("lsmc-2", _blocking_job, "2")

        # Wait until both workers are actively running.
        deadline = time.monotonic() + 3.0
        while bulkhead.stats().active < 2 and time.monotonic() < deadline:
            time.sleep(0.005)
        assert bulkhead.stats().active == 2

        # 3rd job fills the single queue slot cleanly.
        f3 = bulkhead.submit("milp-3", lambda: "queued-ok")
        assert bulkhead.stats().queued == 1

        # 4th job exceeds max_workers + max_queued -> fails fast with BulkheadFullError.
        with pytest.raises(BulkheadFullError, match="Quant bulkhead full"):
            bulkhead.submit("var-4", lambda: "never")
        assert bulkhead.stats().rejected == 1

        # Release workers and collect all 3 results.
        release.set()
        assert f1.result(timeout=5.0) == "done:1"
        assert f2.result(timeout=5.0) == "done:2"
        assert f3.result(timeout=5.0) == "queued-ok"

        # Synchronous run helper & failure accounting.
        assert bulkhead.run("fast-job", lambda x: x * 2, 21, timeout_seconds=2.0) == 42
        with pytest.raises(ZeroDivisionError):
            bulkhead.run("bad-job", lambda: 1 / 0, timeout_seconds=2.0)

        # Timeout guard.
        slow_release = threading.Event()
        with pytest.raises(TimeoutError):
            bulkhead.run(
                "slow-job",
                lambda: slow_release.wait(timeout=2.0),
                timeout_seconds=0.05,
            )
        slow_release.set()

        snap = bulkhead.stats()
        assert snap.completed >= 4
        assert snap.failed == 1
        assert snap.rejected == 1
        assert snap.p95_ms >= 0.0

    # After context-manager shutdown, new submissions are rejected.
    with pytest.raises(RuntimeError, match="shut down"):
        bulkhead.submit("after-shutdown", lambda: 1)


# ---------------------------------------------------------------------------
# 5. Alert Grouping & Cooldown Hysteresis
# ---------------------------------------------------------------------------


def test_alert_grouping_materiality_deadband_and_cooldown_hysteresis() -> None:
    t0 = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)
    policy = AlertPolicy(
        min_abs_pnl_eur=5_000.0,
        min_volume_mwh=500.0,
        cooldown_seconds=1800.0,
    )

    candidates = [
        # 3 cascading alerts sharing one root cause -> collapse to 1 notice.
        AlertCandidate("a1", "pipe:bacton_trip", "NBP", -6_000.0, 400.0, t0, "NBP short"),
        AlertCandidate(
            "a2",
            "pipe:bacton_trip",
            "ZTP",
            -3_500.0,
            300.0,
            t0 + timedelta(seconds=5),
            "ZTP basis widening",
        ),
        AlertCandidate(
            "a3",
            "pipe:bacton_trip",
            "TTF",
            -2_500.0,
            200.0,
            t0 + timedelta(seconds=10),
            "TTF knock-on",
        ),
        # Sub-threshold noise (both PnL and volume below dead-band) -> suppressed.
        AlertCandidate("n1", "tick_jitter:peg", "PEG", 400.0, 40.0, t0, "Minor tick jitter"),
        AlertCandidate("n2", "tick_jitter:peg", "PEG", -250.0, 30.0, t0, "Minor tick jitter 2"),
        # Volume-material alert (low PnL but volume >= 500 MWh) -> emitted.
        AlertCandidate("v1", "nom:the_mismatch", "THE", 0.0, 750.0, t0, "THE schedule gap"),
    ]

    res1 = group_and_suppress_alerts(candidates, policy)
    assert res1.total_candidates == 6
    assert res1.emitted_notice_count == 2
    assert res1.suppressed_count == 2
    assert all(s.reason == "below_materiality_threshold" for s in res1.suppressed)

    # Notices are sorted by impact descending (pipe:bacton_trip first).
    top = res1.notices[0]
    assert top.root_cause_key == "pipe:bacton_trip"
    assert top.alert_count == 3
    assert top.hubs == ("NBP", "TTF", "ZTP")
    assert top.total_pnl_impact_eur == pytest.approx(-12_000.0)
    assert top.total_volume_mwh == pytest.approx(900.0)

    second = res1.notices[1]
    assert second.root_cause_key == "nom:the_mismatch"
    assert second.total_volume_mwh == pytest.approx(750.0)

    # Re-fire same root cause 10 minutes later (within 30m cooldown) -> suppressed.
    res2 = group_and_suppress_alerts(
        [
            AlertCandidate(
                "a4",
                "pipe:bacton_trip",
                "NBP",
                -15_000.0,
                1_000.0,
                t0 + timedelta(minutes=10),
                "Still tripped",
            )
        ],
        policy,
        prior_emitted_by_root_cause=res1.updated_last_emitted_by_root_cause,
    )
    assert res2.emitted_notice_count == 0
    assert res2.suppressed_count == 1
    assert res2.suppressed[0].reason == "cooldown_active"

    # Re-fire 35 minutes later (past 30m cooldown) -> emits fresh notice & advances watermark.
    t_after = t0 + timedelta(minutes=35)
    res3 = group_and_suppress_alerts(
        [
            AlertCandidate(
                "a5",
                "pipe:bacton_trip",
                "NBP",
                -18_000.0,
                1_200.0,
                t_after,
                "Extended outage",
            )
        ],
        policy,
        prior_emitted_by_root_cause=res2.updated_last_emitted_by_root_cause,
    )
    assert res3.emitted_notice_count == 1
    assert res3.notices[0].alert_ids == ("a5",)
    assert res3.updated_last_emitted_by_root_cause["pipe:bacton_trip"] == t_after
