"""Wave 11A tests: roll/FX checks, ETRM triage, REMIT II evidence pack & Quant SDK facade.

Sample trades and counterparties in this test suite use invented names only
(``AGENTS.md`` Rule 20).
"""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, date, datetime

import pytest

import eurogas_nexus.quant_sdk as quant_sdk
from eurogas_nexus.application.decision_evidence_pack import (
    DECISION_EVIDENCE_PACK_SCHEMA,
    build_decision_evidence_pack,
    verify_decision_evidence_pack,
)
from eurogas_nexus.domain.contracts.pillar_boundary import (
    MarketValuationSnapshotV1,
    QuantPlanBundleV1,
    classify_module_pillar,
)
from eurogas_nexus.domain.deals.reconciliation_triage import (
    EtrmBookingView,
    ProvisionalTradeView,
    triage_etrm_reconciliation,
)
from eurogas_nexus.domain.market.roll_and_fx_checks import (
    GJ_PER_MWH,
    MMBTU_PER_MWH,
    THERMS_PER_MWH,
    CurveRollProduct,
    convert_gas_price,
    european_gas_payment_date,
    validate_curve_roll_calendar,
)

# ---------------------------------------------------------------------------
# 1. Calorific / FX Conversion & Curve Roll Calendar Validation
# ---------------------------------------------------------------------------


def test_convert_gas_price_standard_units_and_delivery_matched_fx() -> None:
    """Conversions across GBp/th, USD/MMBtu, EUR/GJ, and EUR/MWh with aligned 20th-of-M+1 FX."""

    # NBP 85.0 GBp/th -> EUR/MWh for Dec 2026 delivery (payment date = 20 Jan 2027).
    nbp_res = convert_gas_price(
        85.0,
        "GBp/th",
        "EUR/MWh",
        fx_rate=1.18,
        fx_payment_date=date(2027, 1, 20),
        delivery_month="2026-12",
    )
    expected_nbp_eur_mwh = 85.0 * 0.01 * THERMS_PER_MWH * 1.18
    assert nbp_res.converted_price == pytest.approx(expected_nbp_eur_mwh, rel=1e-9)
    assert nbp_res.expected_payment_date == date(2027, 1, 20)
    assert nbp_res.fx_date_aligned is True
    assert nbp_res.warnings == ()

    # JKM / HH 10.50 USD/MMBtu -> EUR/MWh for Mar 2027 delivery (payment date = 20 Apr 2027).
    lng_res = convert_gas_price(
        10.50,
        "USD/MMBtu",
        "EUR/MWh",
        fx_rate=0.92,
        fx_payment_date=date(2027, 4, 20),
        delivery_month=date(2027, 3, 1),
    )
    assert lng_res.converted_price == pytest.approx(10.50 * MMBTU_PER_MWH * 0.92, rel=1e-9)
    assert lng_res.fx_date_aligned is True
    assert lng_res.warnings == ()

    # GJ -> MWh with GCV/NCV calorific adjustment ratio.
    gj_res = convert_gas_price(
        10.0,
        "EUR/GJ",
        "EUR/MWh",
        fx_rate=1.0,
        fx_payment_date="2027-02-20",
        delivery_month="2027-01",
        gcv_ncv_ratio=1.109,
    )
    assert gj_res.converted_price == pytest.approx(10.0 * GJ_PER_MWH * 1.109, rel=1e-9)
    assert gj_res.fx_date_aligned is True
    assert gj_res.as_dict()["delivery_month"] == "2027-01"


def test_convert_gas_price_flags_spot_or_misaligned_fx_payment_date() -> None:
    """Using spot FX instead of 20th-of-M+1 forward FX emits an explicit warning and flag."""

    res = convert_gas_price(
        85.0,
        "GBp/th",
        "EUR/MWh",
        fx_rate=1.18,
        fx_payment_date=date(2026, 12, 18),  # Spot T+2 instead of 2027-01-20!
        delivery_month="2026-12",
    )
    assert res.expected_payment_date == date(2027, 1, 20)
    assert res.fx_date_aligned is False
    assert len(res.warnings) == 1
    assert "20th-of-M+1" in res.warnings[0]
    assert "2027-01-20" in res.warnings[0]


def test_convert_gas_price_validation_and_payment_date_rollover() -> None:
    """Year rollover on European payment date and invalid numeric/unit inputs fail cleanly."""

    assert european_gas_payment_date("2026-12") == date(2027, 1, 20)
    assert european_gas_payment_date("2027-01") == date(2027, 2, 20)

    with pytest.raises(ValueError, match="fx_rate"):
        convert_gas_price(
            30.0,
            "EUR/MWh",
            "USD/MMBtu",
            fx_rate=0.0,
            fx_payment_date=date(2027, 2, 20),
            delivery_month="2027-01",
        )
    with pytest.raises(ValueError, match="Unsupported gas price unit"):
        convert_gas_price(
            30.0,
            "CHF/kWh",
            "EUR/MWh",
            fx_rate=1.0,
            fx_payment_date=date(2027, 2, 20),
            delivery_month="2027-01",
        )


def test_validate_curve_roll_calendar_roll_hours_expiry_and_extended_weekends() -> None:
    """Checks Continental 06:00 vs UK 05:00 roll, expired contracts, and 3/4-day holiday WEs."""

    # Good Friday 2027-03-26 + Sat 27 + Sun 28 + Easter Monday 2027-03-29 = 4-day WE block.
    easter_holidays = (date(2027, 3, 26), date(2027, 3, 29))

    # Clean aligned curve (TTF 06:00, NBP 05:00, properly extended 4-day Easter WE, live M+1).
    clean_report = validate_curve_roll_calendar(
        trade_date=date(2027, 3, 25),
        products=[
            CurveRollProduct("DA", "TTF", date(2027, 3, 26), date(2027, 3, 26), 6),
            CurveRollProduct("WE", "TTF", date(2027, 3, 26), date(2027, 3, 29), 6),
            CurveRollProduct("WE", "NBP", date(2027, 3, 26), date(2027, 3, 29), 5),
            CurveRollProduct("2027-04", "TTF", date(2027, 4, 1), date(2027, 4, 30), 6),
        ],
        holidays=easter_holidays,
    )
    assert clean_report.is_valid is True
    assert clean_report.findings == ()
    assert len(clean_report.extended_weekends) == 2
    assert all(w["expected_days"] == 4 and w["aligned"] for w in clean_report.extended_weekends)

    # Broken curve: UK roll hour wrong (6 vs 5), Continental roll hour wrong (5 vs 6),
    # expired DA, expired front month, and naive 2-day WE ignoring Easter bank holidays.
    broken_report = validate_curve_roll_calendar(
        trade_date=date(2027, 3, 25),
        products=[
            CurveRollProduct("DA", "NBP", date(2027, 3, 25), date(2027, 3, 25), 6),
            CurveRollProduct("2027-03", "TTF", date(2027, 3, 1), date(2027, 3, 31), 5),
            CurveRollProduct("WE", "TTF", date(2027, 3, 27), date(2027, 3, 28), 6),
            CurveRollProduct("2027-02", "TTF", date(2027, 2, 1), date(2027, 2, 28), 6),
        ],
        holidays=easter_holidays,
    )
    assert broken_report.is_valid is False
    codes = {f.code for f in broken_report.findings}
    assert "GAS_DAY_ROLL_MISMATCH" in codes
    assert "EXPIRED_PROMPT_CONTRACT" in codes
    assert "EXPIRED_MONTH_CONTRACT" in codes
    assert "EXTENDED_WEEKEND_MISALIGNED" in codes
    assert "EXPIRED_CONTRACT" in codes
    assert broken_report.as_dict()["is_valid"] is False

    # 3-day bank-holiday Monday weekend (Early May Bank Holiday 2027-05-03).
    may_report = validate_curve_roll_calendar(
        trade_date=date(2027, 4, 30),
        products=[
            {
                "product_code": "WE",
                "hub": "NBP",
                "delivery_start": "2027-05-01",
                "delivery_end": "2027-05-03",
                "gas_day_start_hour_local": 5,
            }
        ],
        holidays=(date(2027, 5, 3),),
    )
    assert may_report.is_valid is True
    assert may_report.extended_weekends[0]["expected_days"] == 3


# ---------------------------------------------------------------------------
# 2. ETRM vs Nexus Provisional Trade Reconciliation Triage (Rule 8 / D44)
# ---------------------------------------------------------------------------


def _sample_prov(ref: str, **overrides: object) -> ProvisionalTradeView:
    defaults: dict[str, object] = {
        "external_reference": ref,
        "side": "buy",
        "hub": "TTF",
        "delivery_start": date(2027, 1, 1),
        "delivery_end": date(2027, 1, 31),
        "quantity_mwh": 24000.0,
        "price": 34.50,
        "currency": "EUR",
        "counterparty": "Sample Counterparty Alpha",
    }
    defaults.update(overrides)
    return ProvisionalTradeView(**defaults)  # type: ignore[arg-type]


def _sample_etrm(ref: str, **overrides: object) -> EtrmBookingView:
    defaults: dict[str, object] = {
        "external_reference": ref,
        "side": "buy",
        "hub": "TTF",
        "delivery_start": date(2027, 1, 1),
        "delivery_end": date(2027, 1, 31),
        "quantity_mwh": 24000.0,
        "price": 34.50,
        "currency": "EUR",
        "counterparty": "Sample Counterparty Alpha",
    }
    defaults.update(overrides)
    return EtrmBookingView(**defaults)  # type: ignore[arg-type]


def test_triage_etrm_reconciliation_covers_all_break_categories() -> None:
    """Classifies MATCHED and every break type with exact deltas and Rule 8 guidance."""

    provisional = [
        _sample_prov("REF-01-MATCH", quantity_mwh=24000.2, price=34.502),
        _sample_prov("REF-02-QTY", quantity_mwh=24000.0),
        _sample_prov("REF-03-PRICE", price=34.50),
        _sample_prov("REF-04-SIDE", side="buy"),
        _sample_prov("REF-05-HUB-DATES", hub="TTF", delivery_end=date(2027, 1, 31)),
        _sample_prov("REF-06-CPTY", counterparty="Sample Counterparty Alpha"),
        _sample_prov("REF-07-ONLY-NEXUS"),
    ]
    etrm_bookings = [
        _sample_etrm("REF-01-MATCH", quantity_mwh=24000.0, price=34.500),
        _sample_etrm("REF-02-QTY", quantity_mwh=25200.0),
        _sample_etrm("REF-03-PRICE", price=34.65),
        _sample_etrm("REF-04-SIDE", side="sell"),
        _sample_etrm("REF-05-HUB-DATES", hub="THE", delivery_end=date(2027, 1, 30)),
        _sample_etrm("REF-06-CPTY", counterparty="Sample Counterparty Beta"),
        _sample_etrm("REF-08-ONLY-ETRM"),
    ]

    report = triage_etrm_reconciliation(provisional, etrm_bookings)
    assert report.human_review_required is True
    assert report.authoritative_source == "ETRM"
    assert report.matched_count == 1
    assert report.break_count == 7

    by_ref = {item.external_reference: item for item in report.items}
    assert by_ref["REF-01-MATCH"].category == "MATCHED"
    assert by_ref["REF-01-MATCH"].severity == "INFO"

    assert by_ref["REF-02-QTY"].category == "QTY_MISMATCH"
    assert by_ref["REF-02-QTY"].severity == "CRITICAL"
    assert by_ref["REF-02-QTY"].qty_delta_mwh == pytest.approx(1200.0)

    assert by_ref["REF-03-PRICE"].category == "PRICE_MISMATCH"
    assert by_ref["REF-03-PRICE"].severity == "WARN"
    assert by_ref["REF-03-PRICE"].price_delta == pytest.approx(0.15)
    assert by_ref["REF-03-PRICE"].notional_delta == pytest.approx(24000.0 * 0.15)

    assert by_ref["REF-04-SIDE"].category == "SIDE_MISMATCH"
    assert by_ref["REF-04-SIDE"].severity == "CRITICAL"

    assert by_ref["REF-05-HUB-DATES"].category == "HUB_OR_DATES_MISMATCH"
    assert by_ref["REF-05-HUB-DATES"].severity == "CRITICAL"

    assert by_ref["REF-06-CPTY"].category == "COUNTERPARTY_MISMATCH"
    assert by_ref["REF-06-CPTY"].severity == "WARN"

    assert by_ref["REF-07-ONLY-NEXUS"].category == "MISSING_IN_ETRM"
    assert by_ref["REF-07-ONLY-NEXUS"].severity == "CRITICAL"

    assert by_ref["REF-08-ONLY-ETRM"].category == "MISSING_IN_NEXUS"
    assert by_ref["REF-08-ONLY-ETRM"].severity == "WARN"

    # Rule 8 / D44: every item requires human review and states ETRM authority.
    for item in report.items:
        assert item.human_review_required is True
        assert "ETRM" in item.advisory_resolution

    serialized = report.as_dict()
    assert serialized["human_review_required"] is True
    assert serialized["counts_by_category"]["MATCHED"] == 1
    assert serialized["counts_by_severity"]["CRITICAL"] == 4


def test_triage_etrm_reconciliation_rejects_duplicate_references() -> None:
    """Duplicate external_reference on either side fails closed rather than silently overwriting."""

    with pytest.raises(ValueError, match="Duplicate external_reference"):
        triage_etrm_reconciliation(
            [_sample_prov("REF-DUP"), _sample_prov("REF-DUP")],
            [_sample_etrm("REF-DUP")],
        )


# ---------------------------------------------------------------------------
# 3. REMIT II Tamper-Evident Decision Evidence Pack
# ---------------------------------------------------------------------------


def _sample_snapshot_and_bundle() -> tuple[MarketValuationSnapshotV1, QuantPlanBundleV1]:
    snapshot = MarketValuationSnapshotV1(
        snapshot_id="snap-2026-12-16-001",
        as_of_utc="2026-12-16T08:00:00Z",
        base_currency="EUR",
        curves={"TTF": {"2026-12-17": 35.20, "2027-01": 36.10}},
        fx_rates={"GBP/EUR": 1.185},
    )
    bundle = QuantPlanBundleV1(
        bundle_id="plan-2026-12-16-001",
        valuation_snapshot_id=snapshot.snapshot_id,
        valuation_snapshot_digest=snapshot.content_digest(),
        solver_engine="highs-milp-1.8",
        generated_at_utc="2026-12-16T08:00:03Z",
        decision_summary={"objective_eur": 88450.0, "feasible": True},
        actions=({"hub": "TTF", "side": "sell", "mwh_per_day": 10000.0},),
    )
    return snapshot, bundle


def test_decision_evidence_pack_seals_and_detects_any_tampering() -> None:
    """Valid evidence pack verifies True; mutating any field causes verification to fail."""

    snapshot, bundle = _sample_snapshot_and_bundle()
    pack = build_decision_evidence_pack(
        pack_id="evp-2026-12-16-001",
        plan_bundle=bundle,
        valuation_snapshot=snapshot,
        remit_outage_ids=["UMM-2026-002", "UMM-2026-001", "UMM-2026-002"],
        reviewed_by="desk.analyst.sample",
        created_at_utc=datetime(2026, 12, 16, 8, 5, 0, tzinfo=UTC),
        rationale="Reviewed storage withdrawal acceleration ahead of cold snap.",
    )
    assert pack.schema_version == DECISION_EVIDENCE_PACK_SCHEMA
    assert pack.remit_outage_ids == ("UMM-2026-001", "UMM-2026-002")
    assert pack.human_review_required is True
    assert len(pack.manifest_digest) == 64

    payload = pack.as_dict()
    assert verify_decision_evidence_pack(payload) is True

    # Tampering with any field must invalidate the manifest digest.
    tampered_cases = [
        {**payload, "reviewed_by": "other.user"},
        {**payload, "remit_outage_ids": ["UMM-2026-001"]},
        {**payload, "rationale": "Altered rationale after approval"},
        {**payload, "plan_bundle_digest": "0" * 64},
        {**payload, "valuation_snapshot_digest": "f" * 64},
        {**payload, "created_at_utc": "2026-12-16T08:05:01+00:00"},
        {**payload, "human_review_required": False},
        {k: v for k, v in payload.items() if k != "remit_outage_ids"},
    ]
    for tampered in tampered_cases:
        assert verify_decision_evidence_pack(tampered) is False


def test_decision_evidence_pack_enforces_reviewer_and_snapshot_binding() -> None:
    """Blank reviewer (Rule 8) or mismatched valuation snapshot digest raises ValueError."""

    snapshot, bundle = _sample_snapshot_and_bundle()

    with pytest.raises(ValueError, match="reviewed_by"):
        build_decision_evidence_pack(
            pack_id="evp-no-reviewer",
            plan_bundle=bundle,
            valuation_snapshot=snapshot,
            remit_outage_ids=(),
            reviewed_by="   ",
            created_at_utc=datetime(2026, 12, 16, 8, 5, 0, tzinfo=UTC),
        )

    other_snapshot = MarketValuationSnapshotV1(
        snapshot_id=snapshot.snapshot_id,
        as_of_utc=snapshot.as_of_utc,
        curves={"TTF": {"2026-12-17": 39.99}},  # Different prices -> different digest!
    )
    with pytest.raises(ValueError, match="valuation_snapshot_digest"):
        build_decision_evidence_pack(
            pack_id="evp-mismatch",
            plan_bundle=bundle,
            valuation_snapshot=other_snapshot,
            remit_outage_ids=(),
            reviewed_by="desk.analyst.sample",
            created_at_utc=datetime(2026, 12, 16, 8, 5, 0, tzinfo=UTC),
        )


# ---------------------------------------------------------------------------
# 4. Standalone Eurogas Quant SDK Facade & Import Isolation
# ---------------------------------------------------------------------------


def test_quant_sdk_reexports_all_core_entry_points_and_classifies_as_quant() -> None:
    """quant_sdk exposes key engines from all 17 pure Quant modules and classifies as QUANT."""

    required_symbols = (
        "optimise",
        "Book",
        "value_storage_extrinsic",
        "build_arbitrage_free_daily_curve",
        "optimize_lng_fleet_milp",
        "value_stochastic_diversion_option",
        "optimize_swing_contract",
        "couple_lng_milp_with_whole_book",
        "diff_whole_book_plans",
        "replay_whole_book_plan",
        "run_weather_demand_stress",
        "compute_full_curve_var",
        "compute_margin_stress",
        "compute_pnl_explain",
        "assess_intraday_balancing",
        "FeedIntegrityGuard",
        "MarketValuationSnapshotV1",
        "QuantPlanBundleV1",
        "convert_gas_price",
        "validate_curve_roll_calendar",
    )
    for name in required_symbols:
        assert hasattr(quant_sdk, name), f"quant_sdk missing expected export: {name}"
        assert name in quant_sdk.__all__, f"{name} missing from quant_sdk.__all__"

    assert classify_module_pillar("src/eurogas_nexus/quant_sdk.py") == "QUANT"
    assert (
        classify_module_pillar("src/eurogas_nexus/domain/market/roll_and_fx_checks.py")
        == "QUANT"
    )


def test_quant_sdk_import_isolation_in_clean_subprocess() -> None:
    """Importing eurogas_nexus.quant_sdk in a fresh interpreter loads zero DB/web frameworks."""

    script = (
        "import sys; "
        "import eurogas_nexus.quant_sdk as qs; "
        "assert hasattr(qs, 'optimise') and hasattr(qs, 'convert_gas_price'); "
        "banned = ('sqlalchemy', 'fastapi', 'starlette', "
        "'eurogas_nexus.db', 'eurogas_nexus.api'); "
        "loaded = [m for m in sys.modules "
        "if any(m == b or m.startswith(b + '.') for b in banned)]; "
        "assert loaded == [], f'Banned modules loaded: {loaded}'; "
        "print('ISOLATED_OK')"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "ISOLATED_OK"
