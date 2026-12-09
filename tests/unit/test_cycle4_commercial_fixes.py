"""Regression tests for commercial-grade audit, concurrency, and ML dataset fixes."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application.dataops_runtime import (
    IngestionAttemptResult,
    execute_claimed_runs,
    scan_scheduler,
)
from eurogas_nexus.application.decision_pack import load_decision_pack
from eurogas_nexus.application.surveillance import surveillance_alerts
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    CapturedDealRecord,
    DecisionCaseRecord,
    MonitoringAlertRecord,
    RemitUmmRecord,
    ValuationSnapshotRecord,
)
from eurogas_nexus.db.repositories.identity import (
    authenticate_identity_bearer,
    create_identity_api_key,
    create_identity_principal,
)
from eurogas_nexus.db.repositories.monitoring import list_monitoring_alerts
from eurogas_nexus.domain.research.datasets import DatasetEvidenceRecord, _compute_target_value
from eurogas_nexus.domain.research.targets import TargetDefinition
from eurogas_nexus.domain.research.temporal import ObservationKind, TemporalIntegrityState


def _sqlite_engine():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    return engine


def test_list_monitoring_alerts_ranks_critical_before_newer_warnings() -> None:
    engine = _sqlite_engine()
    base = datetime(2026, 12, 7, 10, 0, tzinfo=UTC)
    with Session(engine) as session:
        session.add(
            MonitoringAlertRecord(
                alert_id="alert-crit-1",
                fingerprint="fp-crit-1",
                category="credit",
                alert_type="credit_breach",
                severity="critical",
                status="open",
                title_en="Credit breach",
                title_zh_cn="授信超限",
                message_en="Counterparty exceeded 100%",
                message_zh_cn="交易对手超出100%",
                entity_type="counterparty",
                entity_id="cp-1",
                event_time_utc=base - timedelta(hours=4),
                detected_at_utc=base - timedelta(hours=4),
                updated_at_utc=base - timedelta(hours=4),
                evidence_snapshot={},
                source_refs=[],
                warnings=[],
                occurrence_count=1,
                simulated=False,
                human_review_required=True,
                llm_provider_id="none",
                llm_status="not_requested",
            )
        )
        for idx in range(105):
            ts = base + timedelta(seconds=idx)
            session.add(
                MonitoringAlertRecord(
                    alert_id=f"alert-warn-{idx}",
                    fingerprint=f"fp-warn-{idx}",
                    category="market",
                    alert_type="spread_move",
                    severity="warning",
                    status="open",
                    title_en=f"Warning {idx}",
                    title_zh_cn=f"预警 {idx}",
                    message_en="Warning",
                    message_zh_cn="预警",
                    entity_type="hub",
                    entity_id="TTF",
                    event_time_utc=ts,
                    detected_at_utc=ts,
                    updated_at_utc=ts,
                    evidence_snapshot={},
                    source_refs=[],
                    warnings=[],
                    occurrence_count=1,
                    simulated=False,
                    human_review_required=True,
                    llm_provider_id="none",
                    llm_status="not_requested",
                )
            )
        session.commit()
        page = list_monitoring_alerts(session, limit=100)
    assert len(page) == 100
    assert page[0]["alert_id"] == "alert-crit-1"
    assert page[0]["severity"] == "critical"


def test_decision_pack_resolves_valuation_snapshots_and_rejects_unknown() -> None:
    engine = _sqlite_engine()
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    with Session(engine) as session:
        session.add(
            ValuationSnapshotRecord(
                snapshot_id="val-snap-001",
                as_of_utc=now,
                purpose="opportunity",
                created_by="demo.trader",
                created_at_utc=now,
                demo_desk=True,
                simulated=False,
                quality_class="OBSERVED",
                fx_method="spot",
                tariff_documents=[],
                input_count=1,
                inputs_sha256="a" * 64,
            )
        )
        session.add(
            DecisionCaseRecord(
                case_id="case-val-1",
                objective="Review TTF/NBP opportunity",
                status="OPEN",
                created_by="demo.trader",
                created_at_utc=now,
                updated_at_utc=now,
                hub_id="TTF",
                evidence_json=[
                    {
                        "kind": "PORTFOLIO_SNAPSHOT",
                        "ref": "opp-1",
                        "label": "Opportunity valuation",
                        "snapshot_id": "val-snap-001",
                    },
                    {
                        "kind": "MARKET_CONTEXT",
                        "ref": "missing-1",
                        "label": "Missing snapshot",
                        "snapshot_id": "snap-does-not-exist",
                    },
                ],
            )
        )
        session.commit()
        pack = load_decision_pack(session, "case-val-1")
    assert pack is not None
    by_ref = {item["ref"]: item["snapshot_resolvable"] for item in pack["evidence"]}
    assert by_ref["opp-1"] is True
    assert by_ref["missing-1"] is False


def test_execute_claimed_runs_commit_per_step_keeps_session_idle_during_runner() -> None:
    engine = _sqlite_engine()
    t0 = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    t1 = t0 + timedelta(days=2)
    tx_states: list[bool] = []
    with Session(engine) as session:
        scan_scheduler(session, limit=2, now_utc=t0)
        session.commit()
        scan_scheduler(session, limit=2, now_utc=t1)
        session.commit()

        def fake_runner(payload, attempt):
            tx_states.append(session.in_transaction())
            return IngestionAttemptResult(succeeded=True, rows_received=1, rows_accepted=1)

        out = execute_claimed_runs(
            session,
            runner=fake_runner,
            now_utc=t1,
            limit=2,
            commit_per_step=True,
        )
        session.commit()
    assert out["claimed_count"] >= 1
    assert tx_states and all(in_tx is False for in_tx in tx_states)


def test_target_spread_requires_matched_timestamps_and_respects_upper_bound() -> None:
    origin = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)
    target = TargetDefinition(
        target_id="NBP_TTF_SPREAD_D1",
        name="NBP-TTF D+1 Spread",
        description="Day-ahead NBP minus TTF spread",
        target_type="spread",
        entity_type="hub_pair",
        entity_id="NBP-TTF",
        metric="NBP_TTF_SPREAD_D1",
        forecast_origin_semantics="gas_day_open",
        horizon="1d",
        target_window="1d",
        unit="EUR/MWh",
        aggregation="mean",
        label_calculation="nbp - ttf",
    )

    def _rec(series_id: str, obs_at: datetime, val: float, avail_at: datetime | None = None):
        return DatasetEvidenceRecord(
            record_id=f"{series_id}:{obs_at.isoformat()}",
            series_id=series_id,
            observed_at=obs_at,
            available_at=avail_at or obs_at,
            value=val,
            unit="EUR/MWh",
            source_reference=f"{series_id}:{obs_at.isoformat()}",
            observation_kind=ObservationKind.ACTUAL,
            temporal_integrity=TemporalIntegrityState.TEMPORAL_VERIFIED,
        )

    # Day+1 has only NBP (no TTF); Day+2 has both NBP and TTF -> must pair Day+2, not Day+1/Day+2
    d1 = origin + timedelta(days=1)
    d2 = origin + timedelta(days=2)
    records = [
        _rec("market.price.NBP.DAY_AHEAD", d1, 50.0),
        _rec("market.price.NBP.DAY_AHEAD", d2, 46.0),
        _rec("market.price.TTF.DAY_AHEAD", d2, 40.0),
    ]
    val, refs, simulated = _compute_target_value(target, records, origin)
    assert val == 6.0
    assert simulated is False
    assert len(refs) == 2

    # Price observed 30 days later must not be grabbed as a D+1 target
    far_future = origin + timedelta(days=30)
    far_records = [
        _rec("market.price.NBP.DAY_AHEAD", far_future, 55.0),
        _rec("market.price.TTF.DAY_AHEAD", far_future, 45.0),
    ]
    far_val, _, _ = _compute_target_value(target, far_records, origin)
    assert far_val is None


def test_surveillance_includes_captured_deals_and_handles_empty_window() -> None:
    engine = _sqlite_engine()
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    pub = now - timedelta(hours=1)
    with Session(engine) as session:
        session.add(
            RemitUmmRecord(
                record_id="umm-cap-1",
                message_id="UMM-CAP-1",
                version=1,
                published_at_utc=pub,
                event_status="Active",
                unavailability_type="Unplanned",
                event_start_utc=pub - timedelta(hours=2),
                event_stop_utc=pub + timedelta(hours=12),
                asset_name="Bacton",
                asset_eic="",
                asset_type="production",
                balancing_zone="GB",
                direction="",
                unit="GWh/d",
                technical_capacity=100,
                available_capacity=0,
                unavailable_capacity=100,
                unavailable_mcm_d=None,
                unavailable_gwh_d=100,
                reason="",
                market_participant="Other Operator",
                remarks="",
                source_system="REMIT",
                source_reference="GIE_IIP:terms-published:t",
                ingested_at_utc=pub,
            )
        )
        session.add(
            CapturedDealRecord(
                version_id="ver-cap-1",
                deal_key="ICE:9991",
                version=1,
                status="live",
                venue="ICE",
                venue_trade_id="9991",
                leg_id="",
                trade_date=date(2026, 12, 7),
                trade_time_utc=pub - timedelta(minutes=25),
                trader="demo.trader",
                counterparty="Broker A",
                cleared=True,
                hub="NBP",
                product="DA",
                delivery_start=date(2026, 12, 8),
                delivery_end=date(2026, 12, 8),
                side="BUY",
                volume=Decimal("100"),
                volume_unit="MWh",
                total_mwh=Decimal("100"),
                price=Decimal("42.0"),
                price_currency="EUR",
                price_unit="EUR/MWh",
                physical=True,
                instrument="forward",
                origin="manual",
                entered_by="demo.trader",
                recorded_at_utc=pub - timedelta(minutes=25),
                content_digest="b" * 64,
            )
        )
        session.commit()
        found = surveillance_alerts(session, since=now - timedelta(days=1), until=now, own=set())
        empty = surveillance_alerts(
            session, since=now - timedelta(days=10), until=now - timedelta(days=9), own=set()
        )
    assert any(a.activity_type == "captured_deal" and a.activity_id == "ICE:9991" for a in found)
    assert empty == []


def test_identity_api_key_last_used_is_debounced_within_60s() -> None:
    engine = _sqlite_engine()
    t0 = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    with Session(engine) as session:
        principal = create_identity_principal(
            session,
            name="quant.bot",
            display_name="Quant Bot",
            role="ANALYST",
            principal_type="SERVICE",
            data_scopes=["BOOKS:*"],
        )
        _, bearer = create_identity_api_key(
            session,
            principal_id=principal.principal_id,
            display_name="bot-key",
        )
        session.commit()

        session.info.pop("_identity_dirty", None)
        authenticate_identity_bearer(session, bearer, now_utc=t0)
        assert session.info.pop("_identity_dirty", False) is True
        session.commit()

        authenticate_identity_bearer(session, bearer, now_utc=t0 + timedelta(seconds=10))
        assert session.info.pop("_identity_dirty", False) is False

        authenticate_identity_bearer(session, bearer, now_utc=t0 + timedelta(seconds=61))
        assert session.info.pop("_identity_dirty", False) is True
