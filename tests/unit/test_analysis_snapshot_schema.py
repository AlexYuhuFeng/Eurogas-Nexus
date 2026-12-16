"""Analysis Snapshot descriptor table: the schema accepts and reads back a descriptor row."""

from __future__ import annotations

from sqlalchemy import create_engine

EXPECTED_COLUMNS = {
    "snapshot_id",
    "schema_version",
    "as_of_utc",
    "gas_day",
    "gas_day_calendar",
    "time_basis",
    "created_at_utc",
    "created_by",
    "active_context_json",
    "market_data_versions_json",
    "network_capacity_version_json",
    "portfolio_version_json",
    "contract_resource_versions_json",
    "tariff_fx_json",
    "weather_demand_assumptions_json",
    "manual_assumptions_json",
    "model_calculation_versions_json",
    "entitlement_context_json",
    "field_availability_json",
    "source_refs",
    "warnings",
    "content_hash",
    "research_only",
    "human_review_required",
}


def test_upgraded_schema_accepts_a_descriptor_row() -> None:
    from datetime import UTC, datetime

    from sqlalchemy.orm import Session

    from eurogas_nexus.db.base import Base
    from eurogas_nexus.db.models import AnalysisSnapshotRecord
    from eurogas_nexus.db.repositories.data_platform import get_analysis_snapshot

    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            session.add(
                AnalysisSnapshotRecord(
                    snapshot_id="asnap-test",
                    schema_version="analysis-snapshot.v1",
                    as_of_utc=datetime(2026, 1, 2, 10, 0, tzinfo=UTC),
                    gas_day="2026-01-02",
                    gas_day_calendar="EU-CAM-UTC-2025",
                    time_basis="gas_day",
                    created_at_utc=datetime(2026, 1, 2, 10, 1, tzinfo=UTC),
                    created_by="migration-test",
                    weather_demand_assumptions_json=None,
                    field_availability_json=[
                        {
                            "field": "weather_demand_assumptions",
                            "state": "unavailable",
                            "detail": "no producer",
                            "unavailable_reason": "WEATHER_SOURCE_NOT_CONFIGURED",
                        }
                    ],
                    content_hash="0" * 64,
                )
            )
            session.commit()

            payload = get_analysis_snapshot(session, "asnap-test")
        assert payload is not None
        assert payload["weather_demand_assumptions"] is None
        assert payload["field_availability"][0]["unavailable_reason"] == (
            "WEATHER_SOURCE_NOT_CONFIGURED"
        )
        assert payload["research_only"] is True
        assert payload["human_review_required"] is True
    finally:
        engine.dispose()


def test_the_descriptor_table_has_exactly_the_expected_columns() -> None:
    from eurogas_nexus.db.models import AnalysisSnapshotRecord

    assert set(AnalysisSnapshotRecord.__table__.c.keys()) == EXPECTED_COLUMNS
