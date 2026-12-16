"""Required-table registry tied to Alembic migration revisions (import-safe)."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import MetaData, inspect
from sqlalchemy.engine import Engine

from eurogas_nexus.db.base import Base


@dataclass(frozen=True)
class RequiredTable:
    """A table that must exist after its associated migration is applied."""

    name: str
    introduced_in: str  # migration revision id


# Every required table is created by the v1.0 baseline; a later revision names itself.
REQUIRED_TABLES: tuple[RequiredTable, ...] = (
    RequiredTable(name="alembic_version", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="ingestion_runs", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="reference_nodes", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="reference_edges", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="reference_facilities", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="reference_market_hubs", introduced_in="0001_v1_0_baseline"),
    RequiredTable(
        name="reference_tso_access_points",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(name="node_facility_mappings", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="topology_market_mappings", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="market_observations", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="market_quotes", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="fx_observations", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="flow_observations", introduced_in="0001_v1_0_baseline"),
    RequiredTable(
        name="capacity_observations",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(name="audit_events", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="entitlement_decisions", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="storage_observations", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="lng_observations", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="provider_credentials", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="tso_tariffs", introduced_in="0001_v1_0_baseline"),
    RequiredTable(
        name="upstream_resource_contracts",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(name="capacity_profiles", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="route_candidates", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="live_market_marks", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="company_tso_access", introduced_in="0001_v1_0_baseline"),
    RequiredTable(
        name="intraday_opportunities",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="monitoring_alerts",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(name="glossary_terms", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="analysis_runs", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="generated_reports", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="review_decisions", introduced_in="0001_v1_0_baseline"),
    RequiredTable(
        name="provider_certifications",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="optimization_runs",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="raw_payload_archives",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="identity_principals",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="identity_api_keys",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="storage_facility_masters",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="storage_inventory_observations",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="nomination_window_masters",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="cost_observations",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="screen_order_observations",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="portfolio_pnl_snapshots",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="source_runtime_states",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="ingestion_run_issues",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="data_operations_heartbeat",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="identity_external_ids",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="user_sessions",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(
        name="oidc_authorization_states",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(name="canonical_entities", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="source_entity_mappings", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="series_definitions", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="feature_definitions", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="target_definitions", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="resampling_policies", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="dataset_specs", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="dataset_snapshots", introduced_in="0001_v1_0_baseline"),
    RequiredTable(
        name="dataset_snapshot_dependencies", introduced_in="0001_v1_0_baseline"
    ),
    RequiredTable(name="dataset_build_issues", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="dataset_artifacts", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="forecast_observations", introduced_in="0001_v1_0_baseline"),
    RequiredTable(
        name="observation_temporal_metadata", introduced_in="0001_v1_0_baseline"
    ),
    RequiredTable(name="agent_runs", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="agent_tool_invocations", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="agent_research_plans", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="agent_research_findings", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="agent_research_budgets", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="agent_challenge_reports", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="agent_review_packs", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="analysis_snapshots", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="decision_cases", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="decision_case_records", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="job_records", introduced_in="0001_v1_0_baseline"),
    RequiredTable(
        name="upstream_contract_revisions",
        introduced_in="0001_v1_0_baseline",
    ),
    RequiredTable(name="identity_groups", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="identity_group_members", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="functional_runs", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="functional_models", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="functional_dependencies", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="observation_revisions", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="raw_payload_contents", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="retention_policies", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="retention_archives", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="retention_runs", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="deal_import_files", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="deal_import_problems", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="captured_deals", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="deal_day_closes", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="daily_packs", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="deal_position_kinds", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="watched_publications", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="regas_auction_cases", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="regas_auction_snapshots", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="publisher_consent_states", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="beach_daily_quantities", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="beach_benchmark_values", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="benchmark_methodology_versions",
                  introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="contract_terms", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="contract_documents", introduced_in="0001_v1_0_baseline"),
    RequiredTable(name="etrm_bookings", introduced_in="0001_v1_0_baseline"),
)


def required_table_names() -> list[str]:
    """Return the ordered list of required table names."""
    return [t.name for t in REQUIRED_TABLES]


def list_required_tables() -> tuple[str, ...]:
    """Return DB table names required by the current runtime schema contract."""
    return tuple(t.name for t in REQUIRED_TABLES)


def get_metadata() -> MetaData:
    """Return SQLAlchemy metadata after importing model declarations."""

    import eurogas_nexus.db.models  # noqa: F401

    return Base.metadata


def list_missing_required_tables(engine: Engine, *, schema: str | None = None) -> tuple[str, ...]:
    """Inspect the connected database for missing required tables."""

    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names(schema=schema))
    return tuple(table for table in list_required_tables() if table not in existing_tables)
