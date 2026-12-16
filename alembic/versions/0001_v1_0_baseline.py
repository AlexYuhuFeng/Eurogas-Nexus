"""v1.0 baseline: the whole schema in one revision.

Before general availability the 114 revisions ``0001_m2_baseline`` to
``0114_quote_ordering_and_brin`` were squashed into this one (owner, 2026-12-16; no customer
database existed). It creates what those revisions left on PostgreSQL 16, which
``Base.metadata`` now declares in full, so a new database is the same whether it is built here
or by ``create_all`` (SQLite included).

A development database already at ``0114_quote_ordering_and_brin`` holds this schema: mark it
with ``alembic stamp 0001_v1_0_baseline`` (``docs/operations/DATABASE_UPGRADE.md``).

PostgreSQL only, as before: the append-only guard on ``audit_events`` and ``audit_chain``
(``eurogas_audit_guard``), ``market_events.writer_txid`` defaulting to the writing transaction,
and the optional TimescaleDB conversion (``EUROGAS_NEXUS_TIMESCALE``, off by default).

The downgrade drops every table: it refuses while any of them holds a row.

Generated from ``Base.metadata`` by Alembic's autogenerate renderer; edit the models, not this
file, and add a new revision for a change.
"""

import sqlalchemy as sa

from alembic import context, op

revision = "0001_v1_0_baseline"
down_revision = None
branch_labels = None
depends_on = None
# Reversibility, printed by the gated upgrade (scripts/ops/upgrade_database.py).
reversibility = "conditional"
reversibility_note = (
    "The downgrade drops every table; it refuses while any of them holds a row, so going "
    "back from a database in use means restoring a backup."
)

_GUARD_FUNCTION = """
CREATE OR REPLACE FUNCTION eurogas_audit_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'audit rows are append-only (%.%)', TG_TABLE_SCHEMA, TG_TABLE_NAME
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF TG_OP = 'DELETE' AND coalesce(current_setting('eurogas.audit_prune', true), '')
            <> 'approved' THEN
        RAISE EXCEPTION 'audit rows are deleted only by an approved prune'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""
_APPEND_ONLY_TABLES = ("audit_events", "audit_chain")
_WRITER_TXID_DEFAULT = "(pg_current_xact_id()::text)::bigint"

#: Every table this revision creates, in creation order.
_TABLES = (
    "agent_runs",
    "ai_call_records",
    "analysis_runs",
    "analysis_snapshots",
    "assumption_sets",
    "audit_chain",
    "audit_chain_anchors",
    "audit_events",
    "beach_benchmark_values",
    "beach_daily_quantities",
    "benchmark_methodology_versions",
    "canonical_entities",
    "capacity_bookings",
    "capacity_notices",
    "capacity_observations",
    "capacity_profiles",
    "captured_deals",
    "change_requests",
    "company_tso_access",
    "contract_daily_deliveries",
    "contract_documents",
    "contract_terms",
    "cost_observations",
    "credit_lines",
    "daily_packs",
    "data_operations_heartbeat",
    "dataset_snapshots",
    "dataset_specs",
    "deal_day_closes",
    "deal_import_files",
    "deal_import_problems",
    "deal_position_kinds",
    "decision_cases",
    "entitlement_decisions",
    "erp_references",
    "etrm_bookings",
    "feature_definitions",
    "firm_marks",
    "flow_observations",
    "forecast_observations",
    "freight_route",
    "fx_observations",
    "gas_day_delegations",
    "gas_day_nomination_events",
    "gas_day_schedule_lines",
    "gassco_exit_nominations",
    "generated_reports",
    "glossary_terms",
    "hedge_approvals",
    "identity_groups",
    "identity_principals",
    "ingestion_runs",
    "installation_setup",
    "interest_rate_observations",
    "intraday_opportunities",
    "licensed_data_use",
    "live_market_marks",
    "lng_berth_calls",
    "lng_capacity_offers",
    "lng_cargo_hedges",
    "lng_cargoes",
    "lng_delivery_obligations",
    "lng_disruption_decisions",
    "lng_disruption_runs",
    "lng_observations",
    "lng_slot_terms",
    "lng_terminal_berth_rules",
    "lng_terminal_operator_terms",
    "lng_terminal_tariff",
    "lng_terminal_terms",
    "lng_voyage_terms",
    "market_data_licences",
    "market_events",
    "market_observations",
    "market_quotes",
    "market_reports",
    "market_trades",
    "monitoring_alert_reader_state",
    "monitoring_alerts",
    "national_gas_actual_demand",
    "news_items",
    "news_source_polls",
    "nomination_window_masters",
    "notification_channels",
    "notification_deliveries",
    "notification_outbox",
    "observation_revisions",
    "observation_temporal_metadata",
    "oidc_authorization_states",
    "opportunities",
    "opportunity_evaluations",
    "opportunity_pending_inputs",
    "opportunity_settings",
    "opportunity_user_states",
    "optimization_runs",
    "option_settlements",
    "organisation_settings",
    "pipeline_outage_links",
    "pipeline_supplies",
    "portfolio_pnl_snapshots",
    "power_observations",
    "principal_preferences",
    "privileged_changes",
    "provider_certifications",
    "provider_credentials",
    "publisher_consent_states",
    "raw_payload_archives",
    "raw_payload_contents",
    "reference_facilities",
    "reference_market_hubs",
    "reference_nodes",
    "regas_auction_cases",
    "regas_auction_snapshots",
    "regas_slots",
    "remit_umm_messages",
    "resampling_policies",
    "retention_archives",
    "retention_policies",
    "retention_runs",
    "review_decisions",
    "route_candidates",
    "screen_order_observations",
    "series_definitions",
    "source_runtime_states",
    "storage_facility_masters",
    "storage_observations",
    "support_reports",
    "target_definitions",
    "tariff_versions",
    "trader_mandates",
    "trading_books",
    "tso_tariff_entry",
    "tso_tariff_publications",
    "tso_tariffs",
    "upstream_resource_contracts",
    "valuation_snapshots",
    "watched_publications",
    "agent_challenge_reports",
    "agent_research_budgets",
    "agent_research_findings",
    "agent_research_plans",
    "agent_review_packs",
    "agent_tool_invocations",
    "assumption_set_versions",
    "dataset_artifacts",
    "dataset_build_issues",
    "dataset_snapshot_dependencies",
    "decision_case_records",
    "identity_api_keys",
    "identity_external_ids",
    "identity_group_members",
    "identity_local_credentials",
    "identity_mfa",
    "ingestion_run_issues",
    "job_records",
    "market_event_deliveries",
    "node_facility_mappings",
    "opportunity_checks",
    "opportunity_dependencies",
    "opportunity_legs",
    "opportunity_versions",
    "reference_edges",
    "reference_tso_access_points",
    "source_entity_mappings",
    "storage_inventory_observations",
    "topology_market_mappings",
    "upstream_contract_revisions",
    "user_sessions",
    "valuation_snapshot_inputs",
    "assumption_values",
    "functional_runs",
    "functional_dependencies",
    "functional_models",
)


def upgrade() -> None:
    op.create_table(
        "agent_runs",
        sa.Column("agent_run_id", sa.String(length=128), nullable=False),
        sa.Column("principal_id", sa.String(length=64), nullable=False),
        sa.Column("agent_profile", sa.String(length=32), nullable=False),
        sa.Column("model_provider", sa.String(length=32), nullable=False),
        sa.Column("model_id", sa.String(length=64), nullable=False),
        sa.Column("user_objective", sa.Text(), nullable=False),
        sa.Column("research_plan_id", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("current_stage", sa.String(length=32), nullable=False),
        sa.Column("artifacts_created", sa.JSON(), nullable=False),
        sa.Column("evidence_dependencies", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("blockers", sa.JSON(), nullable=False),
        sa.Column("token_cost_metadata", sa.JSON(), nullable=False),
        sa.Column("final_output_reference", sa.String(length=256), nullable=True),
        sa.Column("correlation_request_id", sa.String(length=64), nullable=True),
        sa.Column("agent_runtime_version", sa.String(length=32), nullable=False),
        sa.Column("started_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("agent_run_id"),
    )
    op.create_index(
        "ix_agent_runs_principal_created",
        "agent_runs",
        ["principal_id", "created_at_utc"],
        unique=False,
    )
    op.create_index("ix_agent_runs_status", "agent_runs", ["status"], unique=False)
    op.create_table(
        "ai_call_records",
        sa.Column("record_id", sa.String(length=64), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("feature", sa.String(length=64), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=160), server_default="", nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=True),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("cache", sa.String(length=8), server_default="off", nullable=False),
        sa.Column("fallback", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cost", sa.Numeric(precision=14, scale=6), nullable=True),
        sa.Column("cost_currency", sa.String(length=3), nullable=True),
        sa.Column("latency_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column("principal_id", sa.String(length=64), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column("prompt_version", sa.String(length=64), nullable=True),
        sa.Column("audio_seconds", sa.Numeric(precision=7, scale=2), nullable=True),
        sa.Column("audio_bytes", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("record_id"),
    )
    op.create_index(
        "ix_ai_call_records_created_feature",
        "ai_call_records",
        ["created_at_utc", "feature"],
        unique=False,
    )
    op.create_table(
        "analysis_runs",
        sa.Column("analysis_id", sa.String(length=128), nullable=False),
        sa.Column("task", sa.String(length=64), nullable=False),
        sa.Column("provider_id", sa.String(length=64), nullable=False),
        sa.Column("provider_status", sa.String(length=64), nullable=False),
        sa.Column("prompt_snapshot", sa.JSON(), nullable=False),
        sa.Column("input_snapshot", sa.JSON(), nullable=False),
        sa.Column("output_snapshot", sa.JSON(), nullable=False),
        sa.Column("source_refs", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("research_only", sa.Boolean(), nullable=False),
        sa.Column("human_review_required", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("analysis_id"),
    )
    op.create_table(
        "analysis_snapshots",
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("schema_version", sa.String(length=32), nullable=False),
        sa.Column("as_of_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("gas_day", sa.String(length=10), nullable=False),
        sa.Column("gas_day_calendar", sa.String(length=32), nullable=False),
        sa.Column("time_basis", sa.String(length=32), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("active_context_json", sa.JSON(), nullable=True),
        sa.Column("market_data_versions_json", sa.JSON(), nullable=True),
        sa.Column("network_capacity_version_json", sa.JSON(), nullable=True),
        sa.Column("portfolio_version_json", sa.JSON(), nullable=True),
        sa.Column("contract_resource_versions_json", sa.JSON(), nullable=True),
        sa.Column("tariff_fx_json", sa.JSON(), nullable=True),
        sa.Column("weather_demand_assumptions_json", sa.JSON(), nullable=True),
        sa.Column("manual_assumptions_json", sa.JSON(), nullable=True),
        sa.Column("model_calculation_versions_json", sa.JSON(), nullable=True),
        sa.Column("entitlement_context_json", sa.JSON(), nullable=True),
        sa.Column("field_availability_json", sa.JSON(), nullable=True),
        sa.Column("source_refs", sa.JSON(), nullable=True),
        sa.Column("warnings", sa.JSON(), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("research_only", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "human_review_required", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.PrimaryKeyConstraint("snapshot_id"),
    )
    op.create_index(
        "ix_analysis_snapshots_created_at", "analysis_snapshots", ["created_at_utc"], unique=False
    )
    op.create_index(
        "ix_analysis_snapshots_created_by", "analysis_snapshots", ["created_by"], unique=False
    )
    op.create_index(
        "ix_analysis_snapshots_gas_day", "analysis_snapshots", ["gas_day"], unique=False
    )
    op.create_table(
        "assumption_sets",
        sa.Column("set_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("description", sa.String(length=400), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("set_id"),
        sa.UniqueConstraint("name", "book_id", name="uq_assumption_sets_name_book"),
    )
    op.create_table(
        "audit_chain",
        sa.Column("chain_seq", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("prev_hash", sa.String(length=64), nullable=False),
        sa.Column("row_hash", sa.String(length=64), nullable=False),
        sa.Column("sealed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("chain_seq"),
        sa.UniqueConstraint("event_id"),
    )
    op.create_table(
        "audit_chain_anchors",
        sa.Column("anchor_id", sa.String(length=40), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("chain_seq", sa.BigInteger(), nullable=False),
        sa.Column("row_hash", sa.String(length=64), nullable=False),
        sa.Column("signature", sa.String(length=80), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("detail", sa.String(length=500), server_default="", nullable=False),
        sa.PrimaryKeyConstraint("anchor_id"),
    )
    op.create_table(
        "audit_events",
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("principal", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("resource", sa.String(length=128), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("detail", sa.Text(), nullable=False),
        sa.Column("event_ts_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("human_review_required", sa.Boolean(), nullable=False),
        sa.Column("permission", sa.String(length=64), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column("client_type", sa.String(length=32), nullable=True),
        sa.Column("before_summary", sa.JSON(), nullable=True),
        sa.Column("after_summary", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("event_id"),
    )
    op.create_index(
        "ix_audit_events_actor_action", "audit_events", ["principal", "action"], unique=False
    )
    op.create_index("ix_audit_events_event_ts_utc", "audit_events", ["event_ts_utc"], unique=False)
    op.create_index("ix_audit_events_event_type", "audit_events", ["event_type"], unique=False)
    op.create_index(
        "ix_audit_events_ts_id", "audit_events", ["event_ts_utc", "event_id"], unique=False
    )
    op.create_table(
        "beach_benchmark_values",
        sa.Column("value_id", sa.String(length=40), nullable=False),
        sa.Column("series", sa.String(length=32), nullable=False),
        sa.Column("period_kind", sa.String(length=8), nullable=False),
        sa.Column("period", sa.String(length=10), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("value", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("unit", sa.String(length=16), nullable=False),
        sa.Column("licence", sa.String(length=8), nullable=False),
        sa.Column("origin", sa.String(length=8), nullable=False),
        sa.Column("entered_by", sa.String(length=128), nullable=False),
        sa.Column("entered_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_file", sa.String(length=256), nullable=True),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("simulated", sa.Boolean(), server_default="false", nullable=False),
        sa.CheckConstraint(
            "licence IN ('licensed', 'public')", name="ck_beach_benchmark_values_licence"
        ),
        sa.CheckConstraint("origin IN ('hand', 'import')", name="ck_beach_benchmark_values_origin"),
        sa.CheckConstraint(
            "period_kind IN ('gas_day', 'month')", name="ck_beach_benchmark_values_period_kind"
        ),
        sa.PrimaryKeyConstraint("value_id"),
        sa.UniqueConstraint(
            "series", "period", "revision", name="uq_beach_benchmark_values_revision"
        ),
    )
    op.create_index(
        "ix_beach_benchmark_values_period",
        "beach_benchmark_values",
        ["series", "period"],
        unique=False,
    )
    op.create_table(
        "beach_daily_quantities",
        sa.Column("quantity_id", sa.String(length=40), nullable=False),
        sa.Column("contract_id", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("gas_day", sa.Date(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("quantity_unit", sa.String(length=8), nullable=False),
        sa.Column("quantity_mwh", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("received_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("origin", sa.String(length=8), nullable=False),
        sa.Column("recorded_by", sa.String(length=128), nullable=False),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_reference", sa.String(length=256), nullable=True),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("simulated", sa.Boolean(), server_default="false", nullable=False),
        sa.CheckConstraint(
            "kind IN ('nomination', 'allocation')", name="ck_beach_daily_quantities_kind"
        ),
        sa.CheckConstraint("origin IN ('hand', 'import')", name="ck_beach_daily_quantities_origin"),
        sa.PrimaryKeyConstraint("quantity_id"),
        sa.UniqueConstraint(
            "contract_id", "gas_day", "kind", "revision", name="uq_beach_daily_quantities_revision"
        ),
    )
    op.create_index(
        "ix_beach_daily_quantities_day",
        "beach_daily_quantities",
        ["contract_id", "gas_day", "kind"],
        unique=False,
    )
    op.create_table(
        "benchmark_methodology_versions",
        sa.Column("row_id", sa.String(length=40), nullable=False),
        sa.Column("series", sa.String(length=32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("body_json", sa.JSON(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("recorded_by", sa.String(length=128), nullable=False),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("change_id", sa.String(length=40), nullable=True),
        sa.Column("approved_by", sa.String(length=128), nullable=True),
        sa.Column("notice_sha256", sa.String(length=64), nullable=True),
        sa.Column("model_drafted", sa.Boolean(), server_default="false", nullable=False),
        sa.PrimaryKeyConstraint("row_id"),
        sa.UniqueConstraint("series", "version", name="uq_benchmark_methodology_version"),
    )
    op.create_index(
        "ix_benchmark_methodology_series",
        "benchmark_methodology_versions",
        ["series"],
        unique=False,
    )
    op.create_table(
        "canonical_entities",
        sa.Column("canonical_entity_id", sa.String(length=128), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("canonical_code", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.String(length=512), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("canonical_entity_id"),
        sa.UniqueConstraint(
            "entity_type", "canonical_code", name="uq_canonical_entities_type_code"
        ),
    )
    op.create_table(
        "capacity_bookings",
        sa.Column("booking_id", sa.String(length=96), nullable=False),
        sa.Column("source_system", sa.String(length=32), nullable=False),
        sa.Column("external_id", sa.String(length=64), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("facility_kind", sa.String(length=16), nullable=False),
        sa.Column("facility_id", sa.String(length=128), nullable=False),
        sa.Column("facility_name", sa.String(length=256), nullable=True),
        sa.Column("operator", sa.String(length=128), nullable=True),
        sa.Column("direction", sa.String(length=8), nullable=True),
        sa.Column("product", sa.String(length=32), nullable=True),
        sa.Column("firmness", sa.String(length=16), nullable=False),
        sa.Column("acquired_via", sa.String(length=16), nullable=False),
        sa.Column("first_gas_day", sa.Date(), nullable=False),
        sa.Column("last_gas_day", sa.Date(), nullable=False),
        sa.Column("quantity", sa.Float(), nullable=False),
        sa.Column("quantity_unit", sa.String(length=16), nullable=False),
        sa.Column("quantity_basis", sa.String(length=12), nullable=False),
        sa.Column("price", sa.Float(), nullable=True),
        sa.Column("price_unit", sa.String(length=32), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=True),
        sa.Column("counterparty", sa.String(length=128), nullable=True),
        sa.Column("source_reference", sa.String(length=256), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("released_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("contract_id", sa.String(length=128), nullable=True),
        sa.Column("stage_key", sa.String(length=32), nullable=True),
        sa.Column("booked_by", sa.String(length=128), nullable=True),
        sa.Column("booked_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recorded_by", sa.String(length=128), nullable=True),
        sa.Column("confirmed_by", sa.String(length=128), nullable=True),
        sa.Column("confirmed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmation_reference", sa.String(length=128), nullable=True),
        sa.Column("simulated", sa.Boolean(), server_default="false", nullable=False),
        sa.CheckConstraint(
            "kind IN ('entry', 'exit', 'lng_slot', 'regas', 'send_out', 'storage')",
            name="ck_capacity_bookings_kind",
        ),
        sa.CheckConstraint(
            "quantity_basis IN ('per_day', 'pool')", name="ck_capacity_bookings_basis"
        ),
        sa.PrimaryKeyConstraint("booking_id"),
    )
    op.create_index("ix_capacity_bookings_book", "capacity_bookings", ["book_id"], unique=False)
    op.create_index(
        "ix_capacity_bookings_contract",
        "capacity_bookings",
        ["contract_id", "stage_key"],
        unique=False,
    )
    op.create_index(
        "ix_capacity_bookings_facility", "capacity_bookings", ["facility_id", "kind"], unique=False
    )
    op.create_table(
        "capacity_notices",
        sa.Column("notice_key", sa.String(length=160), nullable=False),
        sa.Column("publisher_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("basis", sa.String(length=16), nullable=False),
        sa.Column("facility_kind", sa.String(length=16), nullable=True),
        sa.Column("facility_id", sa.String(length=128), nullable=True),
        sa.Column("facility_name", sa.String(length=256), nullable=True),
        sa.Column("product", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("opens_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closes_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("offers_from", sa.Date(), nullable=True),
        sa.Column("offers_to", sa.Date(), nullable=True),
        sa.Column("quantity", sa.Float(), nullable=True),
        sa.Column("quantity_unit", sa.String(length=32), nullable=True),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("source_url", sa.String(length=500), nullable=False),
        sa.Column("published_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retrieved_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("first_recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("changed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "basis IN ('rule_derived', 'published')", name="ck_capacity_notices_basis"
        ),
        sa.CheckConstraint(
            "kind IN ('auction', 'lng_slot', 'secondary_capacity')", name="ck_capacity_notices_kind"
        ),
        sa.PrimaryKeyConstraint("notice_key"),
    )
    op.create_index("ix_capacity_notices_opens", "capacity_notices", ["opens_at_utc"], unique=False)
    op.create_index(
        "ix_capacity_notices_publisher", "capacity_notices", ["publisher_id", "kind"], unique=False
    )
    op.create_table(
        "capacity_observations",
        sa.Column("observation_id", sa.String(length=96), nullable=False),
        sa.Column("point_id", sa.String(length=64), nullable=False),
        sa.Column("point_name", sa.String(length=128), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("capacity_type", sa.String(length=32), nullable=False),
        sa.Column("capacity_mcm_d", sa.Float(), nullable=True),
        sa.Column("original_value", sa.Float(), nullable=True),
        sa.Column("original_unit", sa.String(length=32), nullable=True),
        sa.Column("period_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revised_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_reference", sa.String(length=128), nullable=False),
        sa.Column("source_record_id", sa.String(length=128), nullable=True),
        sa.Column("freshness", sa.String(length=16), nullable=False),
        sa.Column("research_only", sa.Boolean(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("normalizer_version", sa.String(length=64), nullable=True),
        sa.Column("native_rate_json", sa.JSON(none_as_null=True), nullable=True),
        sa.CheckConstraint(
            "(normalizer_version IS NULL AND native_rate_json IS NULL AND capacity_mcm_d IS NOT NULL) OR (normalizer_version IS NOT NULL AND native_rate_json IS NOT NULL AND normalizer_version = 'entsog-native-units-v1')",
            name="ck_capacity_observations_native_rate_evidence",
        ),
        sa.PrimaryKeyConstraint("observation_id"),
    )
    op.create_index(
        "ix_capacity_observations_point_period",
        "capacity_observations",
        ["point_id", "period_start_utc"],
        unique=False,
    )
    op.create_index(
        "ix_capacity_observations_source_observed",
        "capacity_observations",
        ["source_system", sa.literal_column("observed_at_utc DESC")],
        unique=False,
    )
    op.create_index(
        "ix_capacity_observations_type_period",
        "capacity_observations",
        ["capacity_type", "period_start_utc"],
        unique=False,
    )
    op.create_table(
        "capacity_profiles",
        sa.Column("capacity_profile_id", sa.String(length=128), nullable=False),
        sa.Column("contract_id", sa.String(length=128), nullable=False),
        sa.Column("point_name", sa.String(length=256), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("capacity_mwh_per_day", sa.Float(), nullable=False),
        sa.Column("firmness", sa.String(length=32), nullable=False),
        sa.Column("capacity_product", sa.String(length=32), nullable=True),
        sa.Column("capacity_scope", sa.String(length=32), nullable=True),
        sa.Column("valid_from_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_to_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_reference", sa.String(length=256), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("capacity_profile_id"),
    )
    op.create_table(
        "captured_deals",
        sa.Column("version_id", sa.String(length=32), nullable=False),
        sa.Column("deal_key", sa.String(length=200), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("venue", sa.String(length=32), nullable=False),
        sa.Column("venue_trade_id", sa.String(length=128), nullable=False),
        sa.Column("leg_id", sa.String(length=16), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("trade_time_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("trader", sa.String(length=128), nullable=False),
        sa.Column("counterparty", sa.String(length=160), nullable=False),
        sa.Column("cleared", sa.Boolean(), nullable=False),
        sa.Column("hub", sa.String(length=16), nullable=False),
        sa.Column("product", sa.String(length=32), nullable=False),
        sa.Column("delivery_start", sa.Date(), nullable=False),
        sa.Column("delivery_end", sa.Date(), nullable=False),
        sa.Column("side", sa.String(length=4), nullable=False),
        sa.Column("volume", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("volume_unit", sa.String(length=16), nullable=False),
        sa.Column("total_mwh", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("price", sa.Numeric(precision=28, scale=10), nullable=False),
        sa.Column("price_currency", sa.String(length=3), nullable=False),
        sa.Column("price_unit", sa.String(length=16), nullable=False),
        sa.Column("physical", sa.Boolean(), nullable=False),
        sa.Column("instrument", sa.String(length=16), nullable=False),
        sa.Column("fees", sa.Numeric(precision=28, scale=10), nullable=True),
        sa.Column("fee_currency", sa.String(length=3), nullable=True),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("origin", sa.String(length=8), nullable=False),
        sa.Column("file_id", sa.String(length=32), nullable=True),
        sa.Column("file_name", sa.String(length=256), nullable=True),
        sa.Column("line", sa.Integer(), nullable=True),
        sa.Column("entered_by_hand", sa.JSON(), nullable=True),
        sa.Column("entered_by", sa.String(length=128), nullable=False),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("superseded_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("change_reason", sa.String(length=200), nullable=True),
        sa.Column("content_digest", sa.String(length=64), nullable=False),
        sa.Column(
            "booking_state", sa.String(length=16), server_default="provisional", nullable=False
        ),
        sa.Column("etrm_booking_id", sa.String(length=64), nullable=True),
        sa.Column("booked_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("call_reference", sa.String(length=200), nullable=True),
        sa.Column("ticket_id", sa.String(length=32), nullable=True),
        sa.Column("ticket_made_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ticket_made_by", sa.String(length=128), nullable=True),
        sa.Column("ticket_file_name", sa.String(length=256), nullable=True),
        sa.Column("tickets_made", sa.Integer(), server_default="0", nullable=False),
        sa.Column("decision_kind", sa.String(length=16), nullable=True),
        sa.Column("decision_ref", sa.String(length=128), nullable=True),
        sa.Column("decision_linked_by", sa.String(length=128), nullable=True),
        sa.Column("decision_linked_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("kept_beside", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("version_id"),
        sa.UniqueConstraint("deal_key", "version", name="uq_captured_deals_version"),
    )
    op.create_index(
        "ix_captured_deals_day", "captured_deals", ["trade_date", "superseded_at_utc"], unique=False
    )
    op.create_index("ix_captured_deals_key", "captured_deals", ["deal_key"], unique=False)
    op.create_table(
        "change_requests",
        sa.Column("change_id", sa.String(length=40), nullable=False),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("resource", sa.String(length=160), nullable=False),
        sa.Column("target_key", sa.String(length=160), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("before_json", sa.JSON(), nullable=True),
        sa.Column("after_json", sa.JSON(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("proposed_by", sa.String(length=128), nullable=False),
        sa.Column("proposed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by", sa.String(length=128), nullable=True),
        sa.Column("decided_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint("change_id"),
    )
    op.create_index(
        "ix_change_requests_resource", "change_requests", ["resource", "state"], unique=False
    )
    op.create_index(
        "ix_change_requests_state", "change_requests", ["state", "proposed_at_utc"], unique=False
    )
    op.create_table(
        "company_tso_access",
        sa.Column("access_id", sa.String(length=128), nullable=False),
        sa.Column("tso", sa.String(length=128), nullable=False),
        sa.Column("market_area", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("valid_from_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_to_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_reference", sa.String(length=256), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("access_id"),
    )
    op.create_index(
        "ix_company_tso_access_lookup",
        "company_tso_access",
        ["tso", "status", "valid_from_utc"],
        unique=False,
    )
    op.create_table(
        "contract_daily_deliveries",
        sa.Column("contract_id", sa.String(length=128), nullable=False),
        sa.Column("gas_day", sa.Date(), nullable=False),
        sa.Column("nominated_mwh", sa.Float(), nullable=True),
        sa.Column("allocated_mwh", sa.Float(), nullable=True),
        sa.Column("tso", sa.String(length=64), nullable=True),
        sa.Column("point", sa.String(length=160), nullable=True),
        sa.Column("source_system", sa.String(length=32), nullable=False),
        sa.Column("source_reference", sa.String(length=160), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("contract_id", "gas_day"),
    )
    op.create_table(
        "contract_documents",
        sa.Column("document_id", sa.String(length=40), nullable=False),
        sa.Column("contract_id", sa.String(length=128), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("file_name", sa.String(length=128), nullable=False),
        sa.Column("pages", sa.Integer(), nullable=False),
        sa.Column("text_pages", sa.Integer(), nullable=False),
        sa.Column("ocr_pages", sa.Integer(), nullable=False),
        sa.Column("signature_fields", sa.Integer(), nullable=False),
        sa.Column("read_by", sa.String(length=128), nullable=False),
        sa.Column("read_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("document_id"),
    )
    op.create_index(
        "ix_contract_documents_contract", "contract_documents", ["contract_id"], unique=False
    )
    op.create_table(
        "contract_terms",
        sa.Column("term_row_id", sa.String(length=40), nullable=False),
        sa.Column("contract_id", sa.String(length=128), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("term_key", sa.String(length=48), nullable=False),
        sa.Column("term_type", sa.String(length=32), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("params_json", sa.JSON(), nullable=False),
        sa.Column("origin", sa.String(length=12), nullable=False),
        sa.Column("document_id", sa.String(length=40), nullable=True),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("evidence", sa.String(length=2000), nullable=True),
        sa.Column("note", sa.String(length=300), nullable=True),
        sa.Column("recorded_by", sa.String(length=128), nullable=False),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.CheckConstraint(
            "origin IN ('document', 'hand', 'model')", name="ck_contract_terms_origin"
        ),
        sa.CheckConstraint(
            "status IN ('proposed', 'confirmed', 'rejected', 'removed')",
            name="ck_contract_terms_status",
        ),
        sa.PrimaryKeyConstraint("term_row_id"),
        sa.UniqueConstraint(
            "contract_id", "term_key", "revision", name="uq_contract_terms_revision"
        ),
    )
    op.create_index("ix_contract_terms_contract", "contract_terms", ["contract_id"], unique=False)
    op.create_table(
        "cost_observations",
        sa.Column("observation_id", sa.String(length=128), nullable=False),
        sa.Column("scope_type", sa.String(length=32), nullable=False),
        sa.Column("scope_id", sa.String(length=128), nullable=False),
        sa.Column("observation_type", sa.String(length=32), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=True),
        sa.Column("capacity_product", sa.String(length=32), nullable=True),
        sa.Column("firmness", sa.String(length=32), nullable=True),
        sa.Column("gas_year", sa.String(length=16), nullable=True),
        sa.Column("effective_from_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_to_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_reference", sa.String(length=256), nullable=False),
        sa.Column("document_id", sa.String(length=128), nullable=True),
        sa.Column("entitlement_scope", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("manual_review_required", sa.Boolean(), nullable=False),
        sa.Column("superseded_by", sa.String(length=128), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("observation_id"),
    )
    op.create_index(
        "ix_cost_observations_scope_window",
        "cost_observations",
        ["scope_type", "scope_id", "effective_from_utc"],
        unique=False,
    )
    op.create_table(
        "credit_lines",
        sa.Column("counterparty_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("aliases", sa.JSON(), nullable=True),
        sa.Column("legal_entity", sa.String(length=64), nullable=True),
        sa.Column("limit_amount", sa.Float(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("collateral_amount", sa.Float(), server_default="0", nullable=False),
        sa.Column("guarantee_amount", sa.Numeric(precision=28, scale=10), nullable=True),
        sa.Column("guarantee_expiry", sa.Date(), nullable=True),
        sa.Column("rating", sa.String(length=16), nullable=True),
        sa.Column("contract_ids", sa.JSON(), nullable=True),
        sa.Column("receivable_days", sa.Integer(), server_default="50", nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_id", sa.String(length=40), nullable=True),
        sa.PrimaryKeyConstraint("counterparty_id"),
    )
    op.create_table(
        "daily_packs",
        sa.Column("pack_id", sa.String(length=32), nullable=False),
        sa.Column("notification_id", sa.String(length=64), nullable=True),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("language", sa.String(length=8), nullable=False),
        sa.Column("trigger", sa.String(length=16), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("scope_note", sa.String(length=500), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("pdf", sa.LargeBinary(), nullable=False),
        sa.Column("xlsx", sa.LargeBinary(), nullable=False),
        sa.Column("sent_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("pack_id"),
    )
    op.create_index(
        op.f("ix_daily_packs_notification_id"), "daily_packs", ["notification_id"], unique=False
    )
    op.create_table(
        "data_operations_heartbeat",
        sa.Column("heartbeat_id", sa.String(length=64), nullable=False),
        sa.Column("last_heartbeat_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_scan_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sources_scheduled", sa.Integer(), nullable=False),
        sa.Column("sources_healthy", sa.Integer(), nullable=False),
        sa.Column("sources_late", sa.Integer(), nullable=False),
        sa.Column("sources_stale", sa.Integer(), nullable=False),
        sa.Column("sources_failed", sa.Integer(), nullable=False),
        sa.Column("certification_gaps", sa.Integer(), nullable=False),
        sa.Column("entitlement_failures", sa.Integer(), nullable=False),
        sa.Column("backlog_depth", sa.Integer(), nullable=False),
        sa.Column("oldest_overdue_seconds", sa.Float(), nullable=True),
        sa.Column("due_count", sa.Integer(), nullable=False),
        sa.Column("claimed_count", sa.Integer(), nullable=False),
        sa.Column("run_count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("heartbeat_id"),
    )
    op.create_table(
        "dataset_snapshots",
        sa.Column("dataset_snapshot_id", sa.String(length=128), nullable=False),
        sa.Column("dataset_spec_id", sa.String(length=128), nullable=False),
        sa.Column("spec_hash", sa.String(length=64), nullable=False),
        sa.Column("ontology_version", sa.String(length=32), nullable=False),
        sa.Column("source_cutoff_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("column_count", sa.Integer(), nullable=False),
        sa.Column("coverage", sa.Float(), nullable=False),
        sa.Column("temporal_integrity", sa.String(length=32), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("entitlement_envelope", sa.JSON(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("artifact_ref", sa.String(length=512), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.PrimaryKeyConstraint("dataset_snapshot_id"),
    )
    op.create_index(
        "ix_dataset_snapshots_spec", "dataset_snapshots", ["dataset_spec_id"], unique=False
    )
    op.create_table(
        "dataset_specs",
        sa.Column("dataset_spec_id", sa.String(length=128), nullable=False),
        sa.Column("definition_json", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("dataset_spec_id"),
    )
    op.create_table(
        "deal_day_closes",
        sa.Column("close_id", sa.String(length=32), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("closed_by", sa.String(length=128), nullable=False),
        sa.Column("closed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("etrm_file_name", sa.String(length=256), nullable=False),
        sa.Column("etrm_sha256", sa.String(length=64), nullable=False),
        sa.Column("differences", sa.JSON(), nullable=False),
        sa.Column("figures", sa.JSON(), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("superseded_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("close_id"),
    )
    op.create_index(
        "ix_deal_day_closes_day", "deal_day_closes", ["business_date", "book_id"], unique=False
    )
    op.create_table(
        "deal_import_files",
        sa.Column("file_id", sa.String(length=32), nullable=False),
        sa.Column("file_name", sa.String(length=256), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("format_name", sa.String(length=64), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("origin", sa.String(length=16), nullable=False),
        sa.Column("received_by", sa.String(length=128), nullable=False),
        sa.Column("received_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rows_total", sa.Integer(), nullable=False),
        sa.Column("rows_new", sa.Integer(), nullable=False),
        sa.Column("rows_amended", sa.Integer(), nullable=False),
        sa.Column("rows_cancelled", sa.Integer(), nullable=False),
        sa.Column("rows_duplicate", sa.Integer(), nullable=False),
        sa.Column("rows_unreadable", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("file_id"),
    )
    op.create_table(
        "deal_import_problems",
        sa.Column("problem_id", sa.String(length=32), nullable=False),
        sa.Column("file_id", sa.String(length=32), nullable=False),
        sa.Column("file_name", sa.String(length=256), nullable=False),
        sa.Column("line", sa.Integer(), nullable=False),
        sa.Column("reason_code", sa.String(length=48), nullable=False),
        sa.Column("message", sa.String(length=500), nullable=False),
        sa.Column("field_name", sa.String(length=48), nullable=True),
        sa.Column("raw_value", sa.String(length=200), nullable=True),
        sa.Column("raw_row", sa.String(length=2000), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", sa.String(length=128), nullable=True),
        sa.PrimaryKeyConstraint("problem_id"),
    )
    op.create_index(
        "ix_deal_import_problems_day", "deal_import_problems", ["business_date"], unique=False
    )
    op.create_index(
        op.f("ix_deal_import_problems_file_id"), "deal_import_problems", ["file_id"], unique=False
    )
    op.create_table(
        "deal_position_kinds",
        sa.Column("choice_id", sa.String(length=32), nullable=False),
        sa.Column("deal_key", sa.String(length=200), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("note", sa.String(length=300), nullable=True),
        sa.Column("entered_by", sa.String(length=128), nullable=False),
        sa.Column("entered_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("superseded_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("choice_id"),
    )
    op.create_index(
        "ix_deal_position_kinds_key",
        "deal_position_kinds",
        ["deal_key", "superseded_at_utc"],
        unique=False,
    )
    op.create_table(
        "decision_cases",
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("objective", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("gas_day", sa.String(length=16), server_default="", nullable=False),
        sa.Column("delivery_product", sa.String(length=32), server_default="", nullable=False),
        sa.Column("hub_id", sa.String(length=16), server_default="", nullable=False),
        sa.Column("portfolio_ref", sa.String(length=128), server_default="", nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), server_default="", nullable=False),
        sa.Column("decision_due_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("assumptions_json", sa.JSON(), nullable=False),
        sa.Column("alternatives_json", sa.JSON(), nullable=False),
        sa.Column("evidence_json", sa.JSON(), nullable=False),
        sa.Column("ai_findings_json", sa.JSON(), nullable=False),
        sa.Column("warnings_json", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("case_id"),
    )
    op.create_index("ix_decision_cases_created_by", "decision_cases", ["created_by"], unique=False)
    op.create_index("ix_decision_cases_gas_day", "decision_cases", ["gas_day"], unique=False)
    op.create_index("ix_decision_cases_status", "decision_cases", ["status"], unique=False)
    op.create_index(
        "ix_decision_cases_updated_at", "decision_cases", ["updated_at_utc"], unique=False
    )
    op.create_table(
        "entitlement_decisions",
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_dataset", sa.String(length=128), nullable=False),
        sa.Column("granted", sa.Boolean(), nullable=False),
        sa.Column("scope", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("evaluated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("human_review_required", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("decision_id"),
    )
    op.create_table(
        "erp_references",
        sa.Column("reference_id", sa.String(length=200), nullable=False),
        sa.Column("system", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("external_id", sa.String(length=96), nullable=False),
        sa.Column("counterparty_id", sa.String(length=64), nullable=True),
        sa.Column("counterparty_external_id", sa.String(length=96), nullable=True),
        sa.Column("trade_ref", sa.String(length=128), nullable=True),
        sa.Column("fields", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("source_reference", sa.String(length=256), nullable=False),
        sa.Column("first_imported_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_changed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("reference_id"),
    )
    op.create_index(
        "ix_erp_references_counterparty", "erp_references", ["counterparty_id"], unique=False
    )
    op.create_index(
        "ix_erp_references_system_kind", "erp_references", ["system", "kind"], unique=False
    )
    op.create_table(
        "etrm_bookings",
        sa.Column("booking_key", sa.String(length=96), nullable=False),
        sa.Column("system", sa.String(length=16), nullable=False),
        sa.Column("booking_id", sa.String(length=64), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("trade_time_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("trader", sa.String(length=128), server_default="", nullable=False),
        sa.Column("counterparty", sa.String(length=160), server_default="", nullable=False),
        sa.Column("venue", sa.String(length=32), server_default="", nullable=False),
        sa.Column("venue_reference", sa.String(length=128), nullable=True),
        sa.Column("external_reference", sa.String(length=200), nullable=True),
        sa.Column("hub", sa.String(length=16), nullable=False),
        sa.Column("product", sa.String(length=32), nullable=False),
        sa.Column("delivery_start", sa.Date(), nullable=False),
        sa.Column("delivery_end", sa.Date(), nullable=False),
        sa.Column("side", sa.String(length=4), nullable=False),
        sa.Column("volume", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("volume_unit", sa.String(length=16), nullable=False),
        sa.Column("total_mwh", sa.Numeric(precision=20, scale=6), nullable=False),
        sa.Column("price", sa.Numeric(precision=28, scale=10), nullable=False),
        sa.Column("price_unit", sa.String(length=16), nullable=False),
        sa.Column("price_currency", sa.String(length=3), nullable=False),
        sa.Column("booked_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content_digest", sa.String(length=64), nullable=False),
        sa.Column("file_name", sa.String(length=256), nullable=False),
        sa.Column("first_read_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("changed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_read_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("booking_key"),
    )
    op.create_index("ix_etrm_bookings_day", "etrm_bookings", ["trade_date"], unique=False)
    op.create_index(
        "ix_etrm_bookings_external", "etrm_bookings", ["external_reference"], unique=False
    )
    op.create_index(
        "ix_etrm_bookings_venue_ref", "etrm_bookings", ["venue_reference"], unique=False
    )
    op.create_table(
        "feature_definitions",
        sa.Column("feature_id", sa.String(length=128), nullable=False),
        sa.Column("definition_json", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("feature_id"),
    )
    op.create_table(
        "firm_marks",
        sa.Column("mark_id", sa.String(length=64), nullable=False),
        sa.Column("hub", sa.String(length=16), nullable=False),
        sa.Column("period_label", sa.String(length=16), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("value", sa.Numeric(precision=28, scale=10), nullable=False),
        sa.Column("unit", sa.String(length=16), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("note", sa.String(length=200), nullable=False),
        sa.Column("entered_by", sa.String(length=64), nullable=False),
        sa.Column("entered_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("superseded_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("change_id", sa.String(length=40), nullable=True),
        sa.PrimaryKeyConstraint("mark_id"),
    )
    op.create_index(
        "ix_firm_marks_hub_period",
        "firm_marks",
        ["hub", "period_label", "entered_at_utc"],
        unique=False,
    )
    op.create_table(
        "flow_observations",
        sa.Column("observation_id", sa.String(length=64), nullable=False),
        sa.Column("point_id", sa.String(length=64), nullable=False),
        sa.Column("point_name", sa.String(length=128), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("kind", sa.String(length=32), server_default="actual", nullable=False),
        sa.Column("flow_mcm_d", sa.Float(), nullable=True),
        sa.Column("original_value", sa.Float(), nullable=True),
        sa.Column("original_unit", sa.String(length=32), nullable=True),
        sa.Column("period_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revised_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_reference", sa.String(length=128), nullable=False),
        sa.Column("source_record_id", sa.String(length=128), nullable=True),
        sa.Column("freshness", sa.String(length=16), nullable=False),
        sa.Column("research_only", sa.Boolean(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("normalizer_version", sa.String(length=64), nullable=True),
        sa.Column("native_rate_json", sa.JSON(none_as_null=True), nullable=True),
        sa.CheckConstraint(
            "(normalizer_version IS NULL AND native_rate_json IS NULL AND flow_mcm_d IS NOT NULL) OR (normalizer_version IS NOT NULL AND native_rate_json IS NOT NULL AND normalizer_version = 'entsog-native-units-v1')",
            name="ck_flow_observations_native_rate_evidence",
        ),
        sa.PrimaryKeyConstraint("observation_id"),
    )
    op.create_index(
        "ix_flow_obs_source_period",
        "flow_observations",
        ["source_system", "period_start_utc"],
        unique=False,
    )
    op.create_index(
        "ix_flow_observations_point_period",
        "flow_observations",
        ["point_id", "period_start_utc"],
        unique=False,
    )
    op.create_index(
        "ix_flow_observations_source_observed",
        "flow_observations",
        ["source_system", sa.literal_column("observed_at_utc DESC")],
        unique=False,
    )
    op.create_table(
        "forecast_observations",
        sa.Column("forecast_observation_id", sa.String(length=128), nullable=False),
        sa.Column("series_id", sa.String(length=160), nullable=False),
        sa.Column("entity_id", sa.String(length=128), nullable=False),
        sa.Column("forecast_issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("forecast_valid_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("forecast_valid_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("horizon", sa.String(length=32), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("model_provider", sa.String(length=64), nullable=True),
        sa.Column("available_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ingested_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("provenance", sa.JSON(), nullable=False),
        sa.Column("quality_state", sa.String(length=32), nullable=False),
        sa.PrimaryKeyConstraint("forecast_observation_id"),
    )
    op.create_index(
        "ix_forecast_observations_series_issued",
        "forecast_observations",
        ["series_id", "forecast_issued_at"],
        unique=False,
    )
    op.create_table(
        "freight_route",
        sa.Column("row_id", sa.String(length=64), nullable=False),
        sa.Column("route_id", sa.String(length=96), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("load_port", sa.String(length=96), nullable=False),
        sa.Column("discharge_port", sa.String(length=96), nullable=False),
        sa.Column("discharge_terminal_id", sa.String(length=64), nullable=True),
        sa.Column("routing", sa.String(length=16), nullable=False),
        sa.Column("distance_nm", sa.Float(), nullable=False),
        sa.Column("canal", sa.String(length=16), server_default="none", nullable=False),
        sa.Column("source", sa.String(length=256), nullable=False),
        sa.Column("recorded_by", sa.String(length=128), nullable=False),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_id", sa.String(length=40), nullable=True),
        sa.CheckConstraint(
            "routing IN ('direct', 'suez', 'panama', 'cape')", name="ck_freight_route_routing"
        ),
        sa.CheckConstraint("distance_nm > 0", name="ck_freight_route_distance"),
        sa.PrimaryKeyConstraint("row_id"),
        sa.UniqueConstraint("route_id", "version", name="uq_freight_route_version"),
    )
    op.create_index("ix_freight_route_route", "freight_route", ["route_id"], unique=False)
    op.create_table(
        "fx_observations",
        sa.Column("observation_id", sa.String(length=64), nullable=False),
        sa.Column("pair", sa.String(length=16), nullable=False),
        sa.Column("base_currency", sa.String(length=8), nullable=False),
        sa.Column("quote_currency", sa.String(length=8), nullable=False),
        sa.Column("rate", sa.Float(), nullable=False),
        sa.Column("rate_type", sa.String(length=32), nullable=False),
        sa.Column("value_date", sa.String(length=16), nullable=False),
        sa.Column("observed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_reference", sa.String(length=128), nullable=False),
        sa.Column("source_record_id", sa.String(length=128), nullable=True),
        sa.Column("freshness", sa.String(length=16), nullable=False),
        sa.Column("research_only", sa.Boolean(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("observation_id"),
    )
    op.create_index(
        "ix_fx_observations_pair_value_date",
        "fx_observations",
        ["pair", "value_date"],
        unique=False,
    )
    op.create_table(
        "gas_day_delegations",
        sa.Column("delegation_id", sa.String(length=64), nullable=False),
        sa.Column("gas_day_from", sa.Date(), nullable=False),
        sa.Column("gas_day_to", sa.Date(), nullable=False),
        sa.Column("until_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("book_id", sa.String(length=64), nullable=False),
        sa.Column("hub", sa.String(length=16), nullable=False),
        sa.Column("line_ref", sa.String(length=160), nullable=True),
        sa.Column("mwh_per_day", sa.Float(), nullable=True),
        sa.Column("trader", sa.String(length=128), nullable=False),
        sa.Column("mandate_id", sa.String(length=64), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("assigned_by", sa.String(length=128), nullable=False),
        sa.Column("assigned_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_by", sa.String(length=128), nullable=True),
        sa.Column("revoked_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("delegation_id"),
    )
    op.create_index(
        "ix_gas_day_delegations_span",
        "gas_day_delegations",
        ["gas_day_from", "gas_day_to"],
        unique=False,
    )
    op.create_table(
        "gas_day_nomination_events",
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("gas_day", sa.Date(), nullable=False),
        sa.Column("line_ref", sa.String(length=160), nullable=False),
        sa.Column("hub", sa.String(length=16), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("step", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("quantity_mwh", sa.Float(), nullable=True),
        sa.Column("agent", sa.String(length=128), nullable=True),
        sa.Column("origin", sa.String(length=16), nullable=False),
        sa.Column("recorded_by", sa.String(length=128), nullable=False),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("counterparty", sa.String(length=160), nullable=True),
        sa.Column("direction", sa.String(length=8), nullable=True),
        sa.Column("point", sa.String(length=160), nullable=True),
        sa.Column("shipper_code", sa.String(length=64), nullable=True),
        sa.Column("counterparty_shipper_code", sa.String(length=64), nullable=True),
        sa.Column("counterparty_quantity_mwh", sa.Float(), nullable=True),
        sa.Column("sent_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("event_id"),
    )
    op.create_index(
        "ix_gas_day_nomination_events_day_ref",
        "gas_day_nomination_events",
        ["gas_day", "line_ref"],
        unique=False,
    )
    op.create_table(
        "gas_day_schedule_lines",
        sa.Column("line_id", sa.String(length=128), nullable=False),
        sa.Column("gas_day", sa.Date(), nullable=False),
        sa.Column("hub", sa.String(length=16), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=160), nullable=False),
        sa.Column("point", sa.String(length=160), nullable=True),
        sa.Column("counterparty", sa.String(length=160), nullable=True),
        sa.Column("contract_id", sa.String(length=128), nullable=True),
        sa.Column("quantity_mwh", sa.Float(), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_reference", sa.String(length=256), nullable=False),
        sa.Column("simulated", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("line_id"),
    )
    op.create_index(
        "ix_gas_day_schedule_day_hub", "gas_day_schedule_lines", ["gas_day", "hub"], unique=False
    )
    op.create_table(
        "gassco_exit_nominations",
        sa.Column("record_id", sa.String(length=64), nullable=False),
        sa.Column("gas_day", sa.Date(), nullable=False),
        sa.Column("exit_point", sa.String(length=96), nullable=False),
        sa.Column("is_total", sa.Boolean(), nullable=False),
        sa.Column("nomination", sa.Float(), nullable=False),
        sa.Column("value_text", sa.String(length=32), nullable=False),
        sa.Column("unit", sa.String(length=16), nullable=False),
        sa.Column("published_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_system", sa.String(length=32), nullable=False),
        sa.Column("source_reference", sa.String(length=160), nullable=False),
        sa.Column("ingested_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("record_id"),
        sa.UniqueConstraint(
            "gas_day",
            "exit_point",
            "published_at_utc",
            name="uq_gassco_exit_nominations_point_publication",
        ),
    )
    op.create_index(
        "ix_gassco_exit_nominations_gas_day_point",
        "gassco_exit_nominations",
        ["gas_day", "exit_point"],
        unique=False,
    )
    op.create_table(
        "generated_reports",
        sa.Column("report_id", sa.String(length=128), nullable=False),
        sa.Column("report_type", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("duration_start_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_end_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("input_snapshot", sa.JSON(), nullable=False),
        sa.Column("sections", sa.JSON(), nullable=False),
        sa.Column("source_refs", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("research_only", sa.Boolean(), nullable=False),
        sa.Column("human_review_required", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("report_id"),
    )
    op.create_table(
        "glossary_terms",
        sa.Column("term_id", sa.String(length=128), nullable=False),
        sa.Column("term", sa.String(length=128), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("concept_id", sa.String(length=64), nullable=True),
        sa.Column("definition_en", sa.Text(), nullable=False),
        sa.Column("definition_zh_cn", sa.Text(), nullable=False),
        sa.Column("aliases", sa.JSON(), nullable=False),
        sa.Column("related_terms", sa.JSON(), nullable=False),
        sa.Column("source_refs", sa.JSON(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("term_id"),
        sa.UniqueConstraint("term"),
    )
    op.create_table(
        "hedge_approvals",
        sa.Column("contract_id", sa.String(length=128), nullable=False),
        sa.Column("min_hedge_ratio_pct", sa.Float(), nullable=True),
        sa.Column("max_hedge_ratio_pct", sa.Float(), nullable=True),
        sa.Column("approval_ref", sa.String(length=128), nullable=True),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("notes", sa.String(length=500), nullable=True),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_id", sa.String(length=40), nullable=True),
        sa.PrimaryKeyConstraint("contract_id"),
    )
    op.create_table(
        "identity_groups",
        sa.Column("group_id", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="ACTIVE", nullable=False),
        sa.PrimaryKeyConstraint("group_id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "identity_principals",
        sa.Column("principal_id", sa.String(length=80), nullable=False),
        sa.Column("principal_type", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("roles", sa.JSON(), nullable=True),
        sa.Column("email", sa.String(length=254), nullable=True),
        sa.Column("identity_source", sa.String(length=16), server_default="LOCAL", nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("data_scopes", sa.JSON(), nullable=False),
        sa.Column("job_functions", sa.JSON(), nullable=True),
        sa.Column("office", sa.String(length=16), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_login_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("principal_id"),
        sa.UniqueConstraint("name"),
    )
    op.create_index(
        "ix_identity_principals_role_status",
        "identity_principals",
        ["role", "status"],
        unique=False,
    )
    op.create_table(
        "ingestion_runs",
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("source_name", sa.String(length=128), nullable=False),
        sa.Column("source_id", sa.String(length=128), server_default="", nullable=False),
        sa.Column("dataset", sa.String(length=128), server_default="", nullable=False),
        sa.Column("trigger_type", sa.String(length=32), server_default="MANUAL", nullable=False),
        sa.Column("requested_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scheduled_for_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("started_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("window_start_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("window_end_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt_number", sa.Integer(), server_default="1", nullable=False),
        sa.Column("rows_received", sa.Integer(), server_default="0", nullable=False),
        sa.Column("rows_accepted", sa.Integer(), server_default="0", nullable=False),
        sa.Column("rows_rejected", sa.Integer(), server_default="0", nullable=False),
        sa.Column("rows_inserted", sa.Integer(), server_default="0", nullable=False),
        sa.Column("rows_updated", sa.Integer(), server_default="0", nullable=False),
        sa.Column("duplicate_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("quality_warning_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("quality_error_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error_category", sa.String(length=40), nullable=True),
        sa.Column("error_code", sa.String(length=96), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column("adapter_version", sa.String(length=64), nullable=True),
        sa.Column("retry_of_run_id", sa.String(length=64), nullable=True),
        sa.Column("fallback_used", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("lineage_refs", sa.JSON(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("run_id"),
    )
    op.create_index(
        "ix_ingestion_runs_source_started",
        "ingestion_runs",
        ["source_id", "started_at_utc"],
        unique=False,
    )
    op.create_index(
        "ix_ingestion_runs_status_scheduled",
        "ingestion_runs",
        ["status", "scheduled_for_utc"],
        unique=False,
    )
    op.create_index(
        "uq_ingestion_runs_scheduled_source",
        "ingestion_runs",
        ["source_id", "scheduled_for_utc"],
        unique=True,
        postgresql_where=sa.text("trigger_type = 'SCHEDULED'"),
    )
    op.create_table(
        "installation_setup",
        sa.Column("setup_id", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("current_step", sa.String(length=32), nullable=True),
        sa.Column("steps_visited", sa.JSON(), nullable=False),
        sa.Column("configured_by", sa.String(length=32), nullable=False),
        sa.Column("updated_by", sa.String(length=80), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('not_started', 'in_progress', 'completed', 'dismissed')",
            name="ck_installation_setup_status",
        ),
        sa.PrimaryKeyConstraint("setup_id"),
    )
    op.create_table(
        "interest_rate_observations",
        sa.Column("observation_id", sa.String(length=64), nullable=False),
        sa.Column("benchmark_id", sa.String(length=16), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("value_date", sa.Date(), nullable=False),
        sa.Column("rate_pct", sa.Float(), nullable=False),
        sa.Column("day_count", sa.String(length=16), nullable=False),
        sa.Column("source_system", sa.String(length=32), nullable=False),
        sa.Column("source_reference", sa.String(length=128), nullable=False),
        sa.Column("ingested_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("observation_id"),
        sa.UniqueConstraint("benchmark_id", "value_date", name="uq_interest_rate_benchmark_date"),
    )
    op.create_table(
        "intraday_opportunities",
        sa.Column("opportunity_id", sa.String(length=128), nullable=False),
        sa.Column("scan_id", sa.String(length=128), nullable=False),
        sa.Column("opportunity_type", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("buy_quote_id", sa.String(length=128), nullable=False),
        sa.Column("sell_quote_id", sa.String(length=128), nullable=False),
        sa.Column("route_id", sa.String(length=128), nullable=False),
        sa.Column("route_name", sa.String(length=256), nullable=False),
        sa.Column("buy_venue", sa.String(length=64), nullable=False),
        sa.Column("sell_venue", sa.String(length=64), nullable=False),
        sa.Column("buy_hub", sa.String(length=32), nullable=False),
        sa.Column("sell_hub", sa.String(length=32), nullable=False),
        sa.Column("product", sa.String(length=64), nullable=False),
        sa.Column("delivery_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivery_end_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("comparison_currency", sa.String(length=8), nullable=False),
        sa.Column("comparison_unit", sa.String(length=32), nullable=False),
        sa.Column("buy_ask", sa.Float(), nullable=False),
        sa.Column("sell_bid", sa.Float(), nullable=False),
        sa.Column("gross_spread", sa.Float(), nullable=False),
        sa.Column("route_cost", sa.Float(), nullable=True),
        sa.Column("trading_cost", sa.Float(), nullable=False),
        sa.Column("risk_buffer", sa.Float(), nullable=False),
        sa.Column("net_margin", sa.Float(), nullable=True),
        sa.Column("max_quantity_mwh", sa.Float(), nullable=True),
        sa.Column("indicative_net_value", sa.Float(), nullable=True),
        sa.Column("quote_age_seconds", sa.Float(), nullable=False),
        sa.Column("confidence_score", sa.Float(), nullable=False),
        sa.Column("cost_components", sa.JSON(), nullable=False),
        sa.Column("source_refs", sa.JSON(), nullable=False),
        sa.Column("assumptions", sa.JSON(), nullable=False),
        sa.Column("missing_inputs", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("detected_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("simulated", sa.Boolean(), nullable=False),
        sa.Column("human_review_required", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("opportunity_id"),
    )
    op.create_index(
        "ix_intraday_opportunities_route_product",
        "intraday_opportunities",
        ["route_id", "product", "detected_at_utc"],
        unique=False,
    )
    op.create_index(
        "ix_intraday_opportunities_status_time",
        "intraday_opportunities",
        ["status", "detected_at_utc"],
        unique=False,
    )
    op.create_table(
        "licensed_data_use",
        sa.Column("usage_day", sa.Date(), nullable=False),
        sa.Column("principal_id", sa.String(length=64), nullable=False),
        sa.Column("source_family", sa.String(length=32), nullable=False),
        sa.Column("surface", sa.String(length=160), nullable=False),
        sa.Column("reads", sa.Integer(), nullable=False),
        sa.Column("first_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint(
            "usage_day", "principal_id", "source_family", "surface", name="pk_licensed_data_use"
        ),
    )
    op.create_index(
        "ix_licensed_data_use_family_day",
        "licensed_data_use",
        ["source_family", "usage_day"],
        unique=False,
    )
    op.create_table(
        "live_market_marks",
        sa.Column("mark_id", sa.String(length=128), nullable=False),
        sa.Column("venue", sa.String(length=64), nullable=False),
        sa.Column("hub", sa.String(length=64), nullable=False),
        sa.Column("product", sa.String(length=64), nullable=False),
        sa.Column("bid_gbp_mwh", sa.Float(), nullable=True),
        sa.Column("ask_gbp_mwh", sa.Float(), nullable=True),
        sa.Column("last_gbp_mwh", sa.Float(), nullable=True),
        sa.Column("mark_time_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_system", sa.String(length=128), nullable=False),
        sa.Column("source_reference", sa.String(length=256), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("mark_id"),
    )
    op.create_table(
        "lng_berth_calls",
        sa.Column("call_id", sa.String(length=96), nullable=False),
        sa.Column("terminal_name", sa.String(length=128), nullable=False),
        sa.Column("label", sa.String(length=160), nullable=False),
        sa.Column("berth_gas_day", sa.Date(), nullable=False),
        sa.Column("berth_days", sa.Integer(), nullable=False),
        sa.Column("laytime_left_hours", sa.Float(), nullable=True),
        sa.Column("demurrage_rate_per_day", sa.Float(), nullable=True),
        sa.Column("demurrage_currency", sa.String(length=3), nullable=True),
        sa.Column("boil_off_mwh_per_day", sa.Float(), nullable=True),
        sa.Column("source_reference", sa.String(length=160), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("counterparty", sa.String(length=160), nullable=True),
        sa.Column("quote_amount", sa.Float(), nullable=True),
        sa.Column("quote_currency", sa.String(length=3), nullable=True),
        sa.Column("quote_reference", sa.String(length=160), nullable=True),
        sa.PrimaryKeyConstraint("call_id"),
    )
    op.create_index(
        "ix_lng_berth_calls_terminal",
        "lng_berth_calls",
        ["terminal_name", "berth_gas_day"],
        unique=False,
    )
    op.create_table(
        "lng_capacity_offers",
        sa.Column("offer_id", sa.String(length=96), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("terminal_name", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("first_gas_day", sa.Date(), nullable=False),
        sa.Column("last_gas_day", sa.Date(), nullable=False),
        sa.Column("price_eur_mwh", sa.Float(), nullable=False),
        sa.Column("max_mwh_per_day", sa.Float(), nullable=True),
        sa.Column("max_mwh", sa.Float(), nullable=True),
        sa.Column("storage_price_eur_mwh_day", sa.Float(), nullable=True),
        sa.Column("hub", sa.String(length=16), nullable=True),
        sa.Column("basis", sa.String(length=16), nullable=False),
        sa.Column("counterparty", sa.String(length=128), nullable=True),
        sa.Column("source_reference", sa.String(length=160), nullable=False),
        sa.Column("valid_until_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("offer_id"),
    )
    op.create_index(
        "ix_lng_capacity_offers_terminal",
        "lng_capacity_offers",
        ["terminal_name", "kind"],
        unique=False,
    )
    op.create_table(
        "lng_cargo_hedges",
        sa.Column("link_id", sa.String(length=64), nullable=False),
        sa.Column("cargo_id", sa.String(length=96), nullable=False),
        sa.Column("hub", sa.String(length=16), nullable=False),
        sa.Column("delivery_month", sa.String(length=7), nullable=False),
        sa.Column("mwh", sa.Numeric(precision=18, scale=3), nullable=False),
        sa.Column("reference", sa.String(length=160), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.Column("retired_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_by", sa.String(length=128), nullable=True),
        sa.PrimaryKeyConstraint("link_id"),
    )
    op.create_index(
        "ix_lng_cargo_hedges_cargo",
        "lng_cargo_hedges",
        ["cargo_id", "retired_at_utc"],
        unique=False,
    )
    op.create_table(
        "lng_cargoes",
        sa.Column("cargo_id", sa.String(length=96), nullable=False),
        sa.Column("vessel_name", sa.String(length=128), nullable=False),
        sa.Column("vessel_imo", sa.String(length=16), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("load_port", sa.String(length=128), nullable=False),
        sa.Column("load_country", sa.String(length=2), nullable=True),
        sa.Column("load_lat", sa.Float(), nullable=True),
        sa.Column("load_lon", sa.Float(), nullable=True),
        sa.Column("departed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("destination_terminal", sa.String(length=128), nullable=True),
        sa.Column("destination_country", sa.String(length=2), nullable=True),
        sa.Column("destination_lat", sa.Float(), nullable=True),
        sa.Column("destination_lon", sa.Float(), nullable=True),
        sa.Column("eta_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("position_lat", sa.Float(), nullable=True),
        sa.Column("position_lon", sa.Float(), nullable=True),
        sa.Column("position_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("track", sa.JSON(), nullable=True),
        sa.Column("volume_m3", sa.Float(), nullable=True),
        sa.Column("energy_gwh", sa.Float(), nullable=True),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("source_system", sa.String(length=32), nullable=False),
        sa.Column("source_reference", sa.String(length=160), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("eta_basis", sa.String(length=24), nullable=True),
        sa.Column("eta_confidence", sa.String(length=8), nullable=True),
        sa.Column("eta_source", sa.String(length=32), nullable=True),
        sa.Column("eta_recorded_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("cargo_id"),
    )
    op.create_index("ix_lng_cargoes_eta", "lng_cargoes", ["eta_utc"], unique=False)
    op.create_table(
        "lng_delivery_obligations",
        sa.Column("obligation_id", sa.String(length=96), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=False),
        sa.Column("counterparty", sa.String(length=128), nullable=False),
        sa.Column("contract_id", sa.String(length=96), nullable=True),
        sa.Column("point", sa.String(length=128), nullable=False),
        sa.Column("hub", sa.String(length=16), nullable=False),
        sa.Column("first_gas_day", sa.Date(), nullable=False),
        sa.Column("last_gas_day", sa.Date(), nullable=False),
        sa.Column("mwh_per_day", sa.Float(), nullable=False),
        sa.Column("firm", sa.Boolean(), nullable=False),
        sa.Column("penalty_eur_mwh", sa.Float(), nullable=True),
        sa.Column("penalty_terms", sa.String(length=256), nullable=True),
        sa.Column("source_reference", sa.String(length=160), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("obligation_id"),
    )
    op.create_index(
        "ix_lng_delivery_obligations_book", "lng_delivery_obligations", ["book_id"], unique=False
    )
    op.create_table(
        "lng_disruption_decisions",
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=False),
        sa.Column("cargo_id", sa.String(length=96), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("option_id", sa.String(length=32), nullable=False),
        sa.Column("option_key", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("recommended_option_id", sa.String(length=32), nullable=True),
        sa.Column("objectives", sa.JSON(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("decided_by", sa.String(length=128), nullable=False),
        sa.Column("decided_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recommended_set", sa.JSON(), nullable=True),
        sa.Column("consequences", sa.JSON(), nullable=True),
        sa.Column("fx", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("decision_id"),
    )
    op.create_index(
        "ix_lng_disruption_decisions_cargo",
        "lng_disruption_decisions",
        ["cargo_id", "decided_at_utc"],
        unique=False,
    )
    op.create_table(
        "lng_disruption_runs",
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=False),
        sa.Column("computed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("trigger", sa.String(length=160), nullable=False),
        sa.Column("digest", sa.String(length=40), nullable=False),
        sa.Column("disrupted", sa.JSON(), nullable=False),
        sa.Column("recommended_option_id", sa.String(length=32), nullable=True),
        sa.Column("recommended_key", sa.Text(), nullable=True),
        sa.Column("recommended_title", sa.Text(), nullable=True),
        sa.Column("recommended_pnl_eur", sa.Float(), nullable=True),
        sa.Column("frontier", sa.JSON(), nullable=False),
        sa.Column("options", sa.JSON(), nullable=False),
        sa.Column("change", sa.String(length=16), nullable=True),
        sa.Column("notified", sa.Boolean(), nullable=False),
        sa.Column("recommended_set", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("run_id"),
    )
    op.create_index(
        "ix_lng_disruption_runs_book",
        "lng_disruption_runs",
        ["book_id", "computed_at_utc"],
        unique=False,
    )
    op.create_table(
        "lng_observations",
        sa.Column("observation_id", sa.String(length=64), nullable=False),
        sa.Column("source_dataset", sa.String(length=16), nullable=False),
        sa.Column("terminal_id", sa.String(length=64), nullable=False),
        sa.Column("terminal_name", sa.String(length=128), nullable=False),
        sa.Column("country", sa.String(length=8), nullable=False),
        sa.Column("inventory_twh", sa.Float(), nullable=True),
        sa.Column("send_out_twh_d", sa.Float(), nullable=True),
        sa.Column("dtmi_twh", sa.Float(), nullable=True),
        sa.Column("period_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revised_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_reference", sa.String(length=128), nullable=False),
        sa.Column("source_record_id", sa.String(length=128), nullable=True),
        sa.Column("freshness", sa.String(length=16), nullable=False),
        sa.Column("research_only", sa.Boolean(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("observation_id"),
    )
    op.create_index(
        "ix_lng_observations_source_observed",
        "lng_observations",
        ["source_system", sa.literal_column("observed_at_utc DESC")],
        unique=False,
    )
    op.create_index(
        "ix_lng_observations_terminal_period",
        "lng_observations",
        ["terminal_id", "period_start_utc"],
        unique=False,
    )
    op.create_table(
        "lng_slot_terms",
        sa.Column("slot_id", sa.String(length=96), nullable=False),
        sa.Column("slot_days", sa.Integer(), nullable=False),
        sa.Column("storage_mwh", sa.Float(), nullable=False),
        sa.Column("storage_profile", sa.String(length=24), nullable=False),
        sa.Column("release_value_eur_mwh", sa.Float(), nullable=True),
        sa.Column("berth_days", sa.Integer(), nullable=True),
        sa.Column("source_reference", sa.String(length=160), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("slot_id"),
    )
    op.create_table(
        "lng_terminal_berth_rules",
        sa.Column("terminal_name", sa.String(length=128), nullable=False),
        sa.Column("arrival_window_days", sa.Integer(), nullable=False),
        sa.Column("late_laytime_from", sa.String(length=16), nullable=False),
        sa.Column("swap_needs_terminal_approval", sa.Boolean(), nullable=False),
        sa.Column("basis", sa.String(length=16), nullable=False),
        sa.Column("citation", sa.String(length=256), nullable=True),
        sa.Column("rule_text", sa.Text(), nullable=True),
        sa.Column("source_reference", sa.String(length=160), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("terminal_name"),
    )
    op.create_table(
        "lng_terminal_operator_terms",
        sa.Column("operator", sa.String(length=64), nullable=False),
        sa.Column("permission_state", sa.String(length=24), nullable=False),
        sa.Column("reference", sa.String(length=256), nullable=True),
        sa.Column("recorded_by", sa.String(length=128), nullable=True),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "permission_state IN ('needs_firm_terms', 'permitted')",
            name="ck_lng_terminal_operator_terms_state",
        ),
        sa.PrimaryKeyConstraint("operator"),
    )
    op.create_table(
        "lng_terminal_tariff",
        sa.Column("tariff_id", sa.String(length=64), nullable=False),
        sa.Column("terminal_id", sa.String(length=64), nullable=False),
        sa.Column("operator", sa.String(length=64), nullable=False),
        sa.Column("terminal_name", sa.String(length=128), nullable=False),
        sa.Column("country", sa.String(length=2), nullable=True),
        sa.Column("hub", sa.String(length=16), nullable=False),
        sa.Column("entry_point_key", sa.String(length=128), nullable=True),
        sa.Column("regime", sa.String(length=24), nullable=False),
        sa.Column("service", sa.String(length=32), nullable=False),
        sa.Column("product", sa.String(length=24), nullable=False),
        sa.Column("charge_basis", sa.String(length=32), nullable=False),
        sa.Column("amount", sa.Float(), nullable=True),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("by_cargo_class", sa.JSON(), nullable=True),
        sa.Column("indexation", sa.String(length=24), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("period_label", sa.String(length=64), nullable=True),
        sa.Column("slot_days", sa.Float(), nullable=True),
        sa.Column("sendout_days", sa.Float(), nullable=True),
        sa.Column("included_storage", sa.String(length=64), nullable=True),
        sa.Column("uioli_notice_days", sa.Integer(), nullable=True),
        sa.Column("uioli_rule", sa.String(length=256), nullable=True),
        sa.Column("secondary_market", sa.String(length=128), nullable=True),
        sa.Column("excludes", sa.JSON(), nullable=False),
        sa.Column("source_url", sa.String(length=500), nullable=False),
        sa.Column("source_sha256", sa.String(length=64), nullable=False),
        sa.Column("retrieved_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("document_title", sa.String(length=256), nullable=False),
        sa.Column("review_status", sa.String(length=16), nullable=False),
        sa.Column("recorded_by", sa.String(length=128), nullable=False),
        sa.Column("reviewed_by", sa.String(length=128), nullable=True),
        sa.Column("reviewed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "review_status IN ('CANDIDATE', 'REVIEWED')", name="ck_lng_terminal_tariff_review"
        ),
        sa.PrimaryKeyConstraint("tariff_id"),
    )
    op.create_index(
        "ix_lng_terminal_tariff_source", "lng_terminal_tariff", ["source_sha256"], unique=False
    )
    op.create_index(
        "ix_lng_terminal_tariff_terminal",
        "lng_terminal_tariff",
        ["terminal_id", "valid_from"],
        unique=False,
    )
    op.create_table(
        "lng_terminal_terms",
        sa.Column("terminal_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("country", sa.String(length=2), nullable=True),
        sa.Column("hub", sa.String(length=16), nullable=False),
        sa.Column("regas_tariff_per_mwh", sa.Float(), nullable=False),
        sa.Column("entry_tariff_per_mwh", sa.Float(), server_default="0", nullable=False),
        sa.Column("fuel_retention_pct", sa.Float(), server_default="0", nullable=False),
        sa.Column("port_costs_per_cargo", sa.Float(), server_default="0", nullable=False),
        sa.Column("other_per_mwh", sa.Float(), server_default="0", nullable=False),
        sa.Column("extra_sailing_days", sa.Float(), server_default="0", nullable=False),
        sa.Column("capacity_basis", sa.String(length=16), server_default="spot", nullable=False),
        sa.Column("variable_regas_per_mwh", sa.Float(), nullable=True),
        sa.Column("regime", sa.String(length=24), server_default="negotiated", nullable=False),
        sa.Column("fixed_per_cargo", sa.Float(), server_default="0", nullable=False),
        sa.Column("by_cargo_class", sa.JSON(), nullable=True),
        sa.Column("source_url", sa.String(length=500), nullable=True),
        sa.Column("source_sha256", sa.String(length=64), nullable=True),
        sa.Column("effective_from", sa.String(length=32), nullable=True),
        sa.Column("retrieved_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_note", sa.String(length=256), nullable=False),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_id", sa.String(length=40), nullable=True),
        sa.PrimaryKeyConstraint("terminal_id"),
    )
    op.create_table(
        "lng_voyage_terms",
        sa.Column("cargo_id", sa.String(length=96), nullable=False),
        sa.Column("charter_reference", sa.String(length=128), nullable=True),
        sa.Column("laytime_hours", sa.Float(), nullable=True),
        sa.Column("demurrage_eur_per_day", sa.Float(), nullable=True),
        sa.Column("demurrage_rate_per_day", sa.Float(), nullable=True),
        sa.Column("demurrage_currency", sa.String(length=3), nullable=True),
        sa.Column("demurrage_terms", sa.String(length=256), nullable=True),
        sa.Column("boil_off_pct_per_day", sa.Float(), nullable=True),
        sa.Column("diversion_allowed", sa.Boolean(), nullable=True),
        sa.Column("diversion_note", sa.String(length=256), nullable=True),
        sa.Column("source_reference", sa.String(length=160), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("cargo_id"),
    )
    op.create_table(
        "market_data_licences",
        sa.Column("licence_id", sa.String(length=64), nullable=False),
        sa.Column("vendor", sa.String(length=64), nullable=False),
        sa.Column("source_family", sa.String(length=32), nullable=False),
        sa.Column("licence_type", sa.String(length=16), nullable=False),
        sa.Column("licensed_use", sa.String(length=32), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),
        sa.Column("offices", sa.JSON(), nullable=True),
        sa.Column("seats", sa.Integer(), nullable=True),
        sa.Column("contract_reference", sa.String(length=128), server_default="", nullable=False),
        sa.Column("notes", sa.Text(), server_default="", nullable=False),
        sa.Column(
            "redistribution_allowed", sa.Boolean(), server_default=sa.text("false"), nullable=True
        ),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("licence_id"),
    )
    op.create_index(
        op.f("ix_market_data_licences_source_family"),
        "market_data_licences",
        ["source_family"],
        unique=False,
    )
    op.create_table(
        "market_events",
        sa.Column(
            "seq",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            autoincrement=True,
            nullable=False,
        ),
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("event_key", sa.String(length=40), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("supersedes_event_id", sa.String(length=64), nullable=True),
        sa.Column("content_hash", sa.String(length=40), nullable=False),
        sa.Column("source_id", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("subject_key", sa.String(length=160), nullable=False),
        sa.Column("input_class", sa.String(length=16), nullable=True),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("dependency_keys", sa.JSON(), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("market_time_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ingested_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column("writer_txid", sa.BigInteger(), server_default=sa.FetchedValue(), nullable=True),
        sa.PrimaryKeyConstraint("seq"),
        sa.UniqueConstraint("event_id"),
        sa.UniqueConstraint("event_key", "revision", name="uq_market_events_key_revision"),
    )
    op.create_index("ix_market_events_feed", "market_events", ["writer_txid", "seq"], unique=False)
    op.create_index(
        "ix_market_events_source", "market_events", ["source_id", "ingested_at_utc"], unique=False
    )
    op.create_index(
        "ix_market_events_subject",
        "market_events",
        ["subject_key", "ingested_at_utc"],
        unique=False,
    )
    op.create_table(
        "market_observations",
        sa.Column("observation_id", sa.String(length=64), nullable=False),
        sa.Column("market_venue", sa.String(length=32), nullable=False),
        sa.Column("product", sa.String(length=32), nullable=False),
        sa.Column("price", sa.Float(), nullable=False),
        sa.Column("unit", sa.String(length=16), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("period_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_reference", sa.String(length=128), nullable=False),
        sa.Column("source_record_id", sa.String(length=128), nullable=True),
        sa.Column("freshness", sa.String(length=16), nullable=False),
        sa.Column("quality_score", sa.Float(), nullable=False),
        sa.Column("research_only", sa.Boolean(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("observation_id"),
    )
    op.create_index(
        "ix_market_obs_source_unit_obs_at",
        "market_observations",
        ["source_system", "unit", "observed_at_utc"],
        unique=False,
    )
    op.create_index(
        "ix_market_observations_observed_venue_product",
        "market_observations",
        [sa.literal_column("observed_at_utc DESC"), "market_venue", "product"],
        unique=False,
    )
    op.create_index(
        "ix_market_observations_source_time",
        "market_observations",
        ["source_system", "observed_at_utc"],
        unique=False,
    )
    op.create_table(
        "market_quotes",
        sa.Column("quote_id", sa.String(length=128), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_record_id", sa.String(length=128), nullable=True),
        sa.Column("venue", sa.String(length=64), nullable=False),
        sa.Column("instrument_id", sa.String(length=128), nullable=False),
        sa.Column("hub", sa.String(length=32), nullable=False),
        sa.Column("product", sa.String(length=64), nullable=False),
        sa.Column("delivery_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivery_end_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("bid_price", sa.Float(), nullable=True),
        sa.Column("ask_price", sa.Float(), nullable=True),
        sa.Column("last_price", sa.Float(), nullable=True),
        sa.Column("bid_quantity_mwh", sa.Float(), nullable=True),
        sa.Column("ask_quantity_mwh", sa.Float(), nullable=True),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("observed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_reference", sa.String(length=256), nullable=False),
        sa.Column("freshness", sa.String(length=32), nullable=False),
        sa.Column("quality_score", sa.Float(), nullable=False),
        sa.Column("simulated", sa.Boolean(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("last_quantity_mwh", sa.Float(), nullable=True),
        sa.Column("session_open", sa.Float(), nullable=True),
        sa.Column("session_high", sa.Float(), nullable=True),
        sa.Column("session_low", sa.Float(), nullable=True),
        sa.Column("vwap", sa.Float(), nullable=True),
        sa.Column("volume_mwh", sa.Float(), nullable=True),
        sa.Column("trade_count", sa.Integer(), nullable=True),
        sa.Column("settlement_price", sa.Float(), nullable=True),
        sa.Column("prior_settlement_price", sa.Float(), nullable=True),
        sa.Column("open_interest_mwh", sa.Float(), nullable=True),
        sa.Column("venue_ts_ns", sa.BigInteger(), nullable=True),
        sa.Column("venue_sequence_num", sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint("quote_id"),
    )
    op.create_index(
        "ix_market_quotes_lookup",
        "market_quotes",
        ["hub", "product", "source_system", "observed_at_utc"],
        unique=False,
    )
    op.create_index(
        "ix_market_quotes_observed_at", "market_quotes", ["observed_at_utc"], unique=False
    )
    op.create_index(
        "ix_market_quotes_observed_brin",
        "market_quotes",
        ["observed_at_utc"],
        unique=False,
        postgresql_using="brin",
    )
    op.create_index(
        "ix_market_quotes_source_inst_obs",
        "market_quotes",
        ["source_system", "instrument_id", "delivery_start_utc", "observed_at_utc"],
        unique=False,
    )
    op.create_table(
        "market_reports",
        sa.Column("report_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("variant", sa.String(length=16), nullable=True),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("audience", sa.String(length=16), nullable=False),
        sa.Column("headline", sa.Text(), nullable=False),
        sa.Column("plan_json", sa.JSON(), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=True),
        sa.Column("period_end", sa.Date(), nullable=True),
        sa.Column("as_of_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("snapshot_json", sa.JSON(), nullable=False),
        sa.Column("snapshot_sha256", sa.String(length=64), nullable=False),
        sa.Column("html", sa.Text(), nullable=False),
        sa.Column("html_sha256", sa.String(length=64), nullable=False),
        sa.Column("template_version", sa.String(length=32), nullable=False),
        sa.Column("generated_by", sa.String(length=128), nullable=False),
        sa.Column("generated_by_type", sa.String(length=16), nullable=False),
        sa.Column("data_scopes", sa.JSON(), nullable=False),
        sa.Column("source_systems", sa.JSON(), nullable=False),
        sa.Column("licensed_families", sa.JSON(), nullable=False),
        sa.Column("book_ids", sa.JSON(), nullable=False),
        sa.Column("simulated", sa.Boolean(), nullable=False),
        sa.Column("model_use", sa.JSON(), nullable=False),
        sa.Column("trigger_json", sa.JSON(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "audience IN ('internal', 'shareable')", name="ck_market_reports_audience"
        ),
        sa.CheckConstraint(
            "kind IN ('daily', 'weekly', 'monthly', 'situation', 'ask')",
            name="ck_market_reports_kind",
        ),
        sa.PrimaryKeyConstraint("report_id"),
    )
    op.create_index(
        "ix_market_reports_generated_by",
        "market_reports",
        ["generated_by", "created_at_utc"],
        unique=False,
    )
    op.create_index(
        "ix_market_reports_kind_created", "market_reports", ["kind", "created_at_utc"], unique=False
    )
    op.create_table(
        "market_trades",
        sa.Column("trade_id", sa.String(length=128), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("venue", sa.String(length=64), nullable=False),
        sa.Column("instrument_id", sa.String(length=128), nullable=False),
        sa.Column("hub", sa.String(length=32), nullable=False),
        sa.Column("product", sa.String(length=64), nullable=False),
        sa.Column("delivery_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivery_end_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("price", sa.Float(), nullable=False),
        sa.Column("quantity_mwh", sa.Float(), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("trade_type", sa.String(length=16), nullable=False),
        sa.Column("aggressor", sa.String(length=8), nullable=True),
        sa.Column("broker", sa.String(length=64), nullable=True),
        sa.Column("traded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("simulated", sa.Boolean(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("trade_id"),
    )
    op.create_index(
        "ix_market_trades_lookup",
        "market_trades",
        ["hub", "product", "source_system", "traded_at_utc"],
        unique=False,
    )
    op.create_index("ix_market_trades_traded_at", "market_trades", ["traded_at_utc"], unique=False)
    op.create_table(
        "monitoring_alert_reader_state",
        sa.Column("principal_id", sa.String(length=64), nullable=False),
        sa.Column("alert_id", sa.String(length=128), nullable=False),
        sa.Column("read_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("read_event_time_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("read_severity", sa.String(length=16), nullable=True),
        sa.Column("dismissed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dismissed_event_time_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dismissed_severity", sa.String(length=16), nullable=True),
        sa.PrimaryKeyConstraint("principal_id", "alert_id"),
    )
    op.create_table(
        "monitoring_alerts",
        sa.Column("alert_id", sa.String(length=128), nullable=False),
        sa.Column("fingerprint", sa.String(length=256), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("alert_type", sa.String(length=96), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("title_en", sa.String(length=256), nullable=False),
        sa.Column("title_zh_cn", sa.String(length=256), nullable=False),
        sa.Column("message_en", sa.Text(), nullable=False),
        sa.Column("message_zh_cn", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("entity_id", sa.String(length=128), nullable=False),
        sa.Column("event_time_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("detected_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("acknowledged_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("occurrence_count", sa.Integer(), nullable=False),
        sa.Column("evidence_snapshot", sa.JSON(), nullable=False),
        sa.Column("source_refs", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("llm_provider_id", sa.String(length=64), nullable=False),
        sa.Column("llm_status", sa.String(length=64), nullable=False),
        sa.Column("llm_summary_en", sa.Text(), nullable=True),
        sa.Column("llm_summary_zh_cn", sa.Text(), nullable=True),
        sa.Column("llm_last_attempt_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("simulated", sa.Boolean(), nullable=False),
        sa.Column("human_review_required", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("alert_id"),
        sa.UniqueConstraint("fingerprint", name="uq_monitoring_alerts_fingerprint"),
    )
    op.create_index(
        "ix_monitoring_alerts_category_severity",
        "monitoring_alerts",
        ["category", "severity", "updated_at_utc"],
        unique=False,
    )
    op.create_index(
        "ix_monitoring_alerts_status_time",
        "monitoring_alerts",
        ["status", "detected_at_utc"],
        unique=False,
    )
    op.create_table(
        "national_gas_actual_demand",
        sa.Column("record_id", sa.String(length=64), nullable=False),
        sa.Column("source_publication_id", sa.String(length=64), nullable=False),
        sa.Column("provider_item_id", sa.String(length=32), nullable=False),
        sa.Column("series_key", sa.String(length=64), nullable=False),
        sa.Column("region", sa.String(length=16), nullable=False),
        sa.Column("term", sa.String(length=8), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("gas_day", sa.Date(), nullable=False),
        sa.Column("period_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("value_text", sa.Text(), nullable=False),
        sa.Column("unit", sa.String(length=16), nullable=False),
        sa.Column("received_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("available_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ingested_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("applicable_at_raw", sa.String(length=32), nullable=False),
        sa.Column("generated_at_raw", sa.String(length=32), nullable=False),
        sa.Column("applicable_at_naive", sa.DateTime(), nullable=False),
        sa.Column("generated_at_naive", sa.DateTime(), nullable=False),
        sa.Column("quality_indicator", sa.String(length=8), nullable=True),
        sa.Column("provisional_status", sa.String(length=40), nullable=False),
        sa.Column("is_provisional", sa.Boolean(), nullable=True),
        sa.Column("raw_sha256", sa.String(length=64), nullable=False),
        sa.Column("source_url", sa.String(length=512), nullable=False),
        sa.Column("hash_schema", sa.String(length=64), nullable=False),
        sa.Column("value_is_blank", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("source_format", sa.String(length=8), server_default="CSV", nullable=False),
        sa.Column("rest_provenance", sa.JSON(), nullable=True),
        sa.CheckConstraint("region = 'GB_NTS'", name="ck_ng_actual_demand_region"),
        sa.CheckConstraint(
            "source_format != 'REST' OR rest_provenance IS NOT NULL",
            name="ck_ng_actual_demand_rest_provenance",
        ),
        sa.CheckConstraint(
            "source_format IN ('CSV', 'REST')", name="ck_ng_actual_demand_source_format"
        ),
        sa.CheckConstraint("term IN ('D+1', 'D+6')", name="ck_ng_actual_demand_term"),
        sa.CheckConstraint("unit = 'mscm'", name="ck_ng_actual_demand_unit"),
        sa.CheckConstraint(
            "length(value_text) <= 64 AND ((value_is_blank AND length(value_text) = 0) OR (NOT value_is_blank AND length(value_text) > 0))",
            name="ck_ng_actual_demand_value_text",
        ),
        sa.CheckConstraint(
            "quality_indicator IS NULL OR (length(quality_indicator) > 0 AND length(quality_indicator) <= 8)",
            name="ck_ng_actual_demand_quality",
        ),
        sa.PrimaryKeyConstraint("record_id"),
        sa.UniqueConstraint("source_publication_id"),
    )
    op.create_index(
        "ix_national_gas_actual_demand_published_utc",
        "national_gas_actual_demand",
        ["published_at_utc"],
        unique=False,
    )
    op.create_index(
        "ix_national_gas_actual_demand_series_gas_day",
        "national_gas_actual_demand",
        ["series_key", "gas_day"],
        unique=False,
    )
    op.create_table(
        "news_items",
        sa.Column("item_id", sa.String(length=40), nullable=False),
        sa.Column("source_id", sa.String(length=48), nullable=False),
        sa.Column("source_ref", sa.String(length=400), nullable=False),
        sa.Column("url", sa.String(length=1000), nullable=True),
        sa.Column("publisher", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=400), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("language", sa.String(length=8), nullable=False),
        sa.Column("published_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retrieved_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("licence_note", sa.String(length=300), nullable=False),
        sa.Column("event_types", sa.JSON(), nullable=False),
        sa.Column("entities", sa.JSON(), nullable=False),
        sa.Column("hubs", sa.JSON(), nullable=False),
        sa.Column("countries", sa.JSON(), nullable=False),
        sa.Column("capacity_change", sa.Boolean(), nullable=False),
        sa.Column("linked_event_key", sa.String(length=160), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("first_seen_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("item_id"),
    )
    op.create_index("ix_news_items_linked_event", "news_items", ["linked_event_key"], unique=False)
    op.create_index("ix_news_items_published", "news_items", ["published_at_utc"], unique=False)
    op.create_index("ix_news_items_source", "news_items", ["source_id"], unique=False)
    op.create_table(
        "news_source_polls",
        sa.Column("source_id", sa.String(length=48), nullable=False),
        sa.Column("last_polled_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=24), nullable=False),
        sa.Column("last_detail", sa.String(length=500), nullable=False),
        sa.Column("feed_url", sa.String(length=1000), nullable=True),
        sa.Column("items_seen", sa.Integer(), nullable=False),
        sa.Column("items_new", sa.Integer(), nullable=False),
        sa.Column("items_changed", sa.Integer(), nullable=False),
        sa.Column("etag", sa.String(length=200), nullable=True),
        sa.Column("last_modified", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("source_id"),
    )
    op.create_table(
        "nomination_window_masters",
        sa.Column("window_id", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("country", sa.String(length=8), nullable=False),
        sa.Column("opens_at", sa.Time(), nullable=False),
        sa.Column("closes_at", sa.Time(), nullable=False),
        sa.Column("maximum_change_mwh", sa.Float(), nullable=True),
        sa.Column("maximum_change_pct", sa.Float(), nullable=True),
        sa.Column("valid_from_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_to_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_reference", sa.String(length=256), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("window_id"),
    )
    op.create_table(
        "notification_channels",
        sa.Column("channel_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("recipients", sa.Text(), nullable=True),
        sa.Column("categories", sa.JSON(), nullable=True),
        sa.Column("min_severity", sa.String(length=16), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("channel_id"),
    )
    op.create_table(
        "notification_deliveries",
        sa.Column("notification_id", sa.String(length=64), nullable=False),
        sa.Column("channel_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("detail", sa.String(length=500), nullable=True),
        sa.Column("attempted_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("notification_id", "channel_id"),
    )
    op.create_table(
        "notification_outbox",
        sa.Column("notification_id", sa.String(length=64), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("dedupe_key", sa.String(length=200), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("dispatched_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("notification_id"),
        sa.UniqueConstraint("dedupe_key", name="uq_notification_outbox_dedupe"),
    )
    op.create_table(
        "observation_revisions",
        sa.Column("revision_id", sa.String(length=64), nullable=False),
        sa.Column("observation_table", sa.String(length=64), nullable=False),
        sa.Column("observation_id", sa.String(length=128), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=False),
        sa.Column("changed_fields", sa.JSON(), nullable=False),
        sa.Column("prior_row_json", sa.JSON(), nullable=False),
        sa.Column("prior_received_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("superseded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("prior_source_reference", sa.String(length=128), nullable=False),
        sa.Column("superseding_source_reference", sa.String(length=128), nullable=False),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "observation_table IN ('flow_observations', 'capacity_observations', 'storage_observations', 'lng_observations', 'power_observations')",
            name="ck_observation_revisions_table",
        ),
        sa.CheckConstraint(
            "reason IN ('value_changed', 'period_closed', 'range_resplit')",
            name="ck_observation_revisions_reason",
        ),
        sa.PrimaryKeyConstraint("revision_id"),
    )
    op.create_index(
        "ix_observation_revisions_observation",
        "observation_revisions",
        ["observation_table", "observation_id", "superseded_at_utc"],
        unique=False,
    )
    op.create_index(
        "ix_observation_revisions_recorded",
        "observation_revisions",
        ["observation_table", "recorded_at_utc"],
        unique=False,
    )
    op.create_table(
        "observation_temporal_metadata",
        sa.Column("observation_id", sa.String(length=128), nullable=False),
        sa.Column("observation_table", sa.String(length=64), nullable=False),
        sa.Column("observed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("available_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ingested_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("temporal_integrity", sa.String(length=32), nullable=False),
        sa.Column("provenance", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("observation_id"),
    )
    op.create_index(
        "ix_observation_temporal_metadata_table",
        "observation_temporal_metadata",
        ["observation_table", "observation_id"],
        unique=False,
    )
    op.create_table(
        "oidc_authorization_states",
        sa.Column("state", sa.String(length=128), nullable=False),
        sa.Column("code_challenge", sa.String(length=128), nullable=False),
        sa.Column("code_challenge_method", sa.String(length=16), nullable=False),
        sa.Column("code_verifier_hash", sa.String(length=80), nullable=False),
        sa.Column("nonce", sa.String(length=80), nullable=False),
        sa.Column("redirect_uri", sa.String(length=512), nullable=False),
        sa.Column("flow_type", sa.String(length=16), nullable=False),
        sa.Column("client_type", sa.String(length=16), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("state"),
    )
    op.create_index(
        "ix_oidc_auth_states_expiry", "oidc_authorization_states", ["expires_at_utc"], unique=False
    )
    op.create_table(
        "opportunities",
        sa.Column("opportunity_id", sa.String(length=64), nullable=False),
        sa.Column("opp_key", sa.String(length=40), nullable=False),
        sa.Column("type", sa.String(length=24), nullable=False),
        sa.Column("lane", sa.String(length=16), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("assessed_state", sa.String(length=16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("version_basis", sa.Numeric(precision=28, scale=10), nullable=True),
        sa.Column("claim_key", sa.String(length=64), nullable=False),
        sa.Column("claim_fields", sa.JSON(), nullable=False),
        sa.Column("claim_text", sa.Text(), nullable=False),
        sa.Column("headline_value", sa.Numeric(precision=28, scale=10), nullable=False),
        sa.Column("headline_unit", sa.String(length=32), nullable=False),
        sa.Column("value_amount", sa.Numeric(precision=28, scale=10), nullable=True),
        sa.Column("value_currency", sa.String(length=8), nullable=True),
        sa.Column("reporting_value", sa.Numeric(precision=28, scale=10), nullable=True),
        sa.Column("reporting_currency", sa.String(length=8), nullable=True),
        sa.Column("volume_value", sa.Numeric(precision=28, scale=10), nullable=True),
        sa.Column("volume_unit", sa.String(length=16), nullable=True),
        sa.Column("period_label", sa.String(length=16), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("quality_class", sa.String(length=16), nullable=False),
        sa.Column("simulated", sa.Boolean(), nullable=False),
        sa.Column("book_ids", sa.JSON(), nullable=False),
        sa.Column("source_families", sa.JSON(), nullable=False),
        sa.Column("reasons", sa.JSON(), nullable=False),
        sa.Column("blocker_json", sa.JSON(), nullable=True),
        sa.Column("first_seen_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_evaluated_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_changed_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consecutive_seen", sa.Integer(), nullable=False),
        sa.Column("consecutive_missed", sa.Integer(), nullable=False),
        sa.Column("surfaced", sa.Boolean(), nullable=False),
        sa.Column("expires_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deadline_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_reason", sa.String(length=32), nullable=True),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("evaluation_id", sa.String(length=64), nullable=False),
        sa.Column("evaluator", sa.String(length=64), nullable=False),
        sa.Column("evaluator_version", sa.String(length=16), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=True),
        sa.Column("converted_by", sa.String(length=64), nullable=True),
        sa.Column("converted_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("opportunity_id"),
        sa.UniqueConstraint("opp_key"),
    )
    op.create_index("ix_opportunities_expires", "opportunities", ["expires_at_utc"], unique=False)
    op.create_index("ix_opportunities_state_lane", "opportunities", ["state", "lane"], unique=False)
    op.create_table(
        "opportunity_evaluations",
        sa.Column("evaluation_id", sa.String(length=64), nullable=False),
        sa.Column("trigger", sa.String(length=16), nullable=False),
        sa.Column("triggered_by", sa.String(length=64), nullable=False),
        sa.Column("as_of_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=True),
        sa.Column("demo_desk", sa.Boolean(), nullable=False),
        sa.Column("evaluators_json", sa.JSON(), nullable=False),
        sa.Column("counts_json", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("evaluation_id"),
    )
    op.create_index(
        "ix_opportunity_evaluations_started",
        "opportunity_evaluations",
        ["started_at_utc"],
        unique=False,
    )
    op.create_table(
        "opportunity_pending_inputs",
        sa.Column("input_class", sa.String(length=32), nullable=False),
        sa.Column("first_noted_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_noted_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("changes", sa.Integer(), server_default="1", nullable=False),
        sa.Column("last_reason", sa.String(length=128), nullable=False),
        sa.PrimaryKeyConstraint("input_class"),
    )
    op.create_table(
        "opportunity_settings",
        sa.Column("setting_key", sa.String(length=64), nullable=False),
        sa.Column("value_json", sa.JSON(), nullable=False),
        sa.Column("updated_by", sa.String(length=64), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("setting_key"),
    )
    op.create_table(
        "opportunity_user_states",
        sa.Column("principal_id", sa.String(length=64), nullable=False),
        sa.Column("opp_key", sa.String(length=40), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("reason_code", sa.String(length=32), nullable=True),
        sa.Column("note", sa.String(length=400), nullable=False),
        sa.Column("at_version", sa.Integer(), nullable=False),
        sa.Column("opportunity_type", sa.String(length=24), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("principal_id", "opp_key"),
    )
    op.create_index(
        "ix_opportunity_user_states_key", "opportunity_user_states", ["opp_key"], unique=False
    )
    op.create_table(
        "optimization_runs",
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("optimization_type", sa.String(length=32), nullable=False),
        sa.Column("decision_context", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("input_snapshot", sa.JSON(), nullable=False),
        sa.Column("output_snapshot", sa.JSON(), nullable=False),
        sa.Column("source_refs", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("research_only", sa.Boolean(), nullable=False),
        sa.Column("human_review_required", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("run_id"),
    )
    op.create_table(
        "option_settlements",
        sa.Column("settlement_id", sa.String(length=64), nullable=False),
        sa.Column("source_system", sa.String(length=32), nullable=False),
        sa.Column("venue", sa.String(length=32), nullable=False),
        sa.Column("hub", sa.String(length=8), nullable=False),
        sa.Column("contract", sa.String(length=24), nullable=False),
        sa.Column("product_kind", sa.String(length=16), nullable=False),
        sa.Column("delivery_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivery_end_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("expiry_date", sa.Date(), nullable=False),
        sa.Column("premium_style", sa.String(length=16), nullable=False),
        sa.Column("option_type", sa.String(length=1), nullable=False),
        sa.Column("strike", sa.Float(), nullable=False),
        sa.Column("settlement_price", sa.Float(), nullable=False),
        sa.Column("unit", sa.String(length=16), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("underlying_price", sa.Float(), nullable=True),
        sa.Column("underlying_basis", sa.String(length=24), nullable=True),
        sa.Column("implied_vol", sa.Float(), nullable=True),
        sa.Column("iv_basis", sa.String(length=16), nullable=True),
        sa.Column("iv_reason", sa.String(length=32), nullable=True),
        sa.Column("forward_delta", sa.Float(), nullable=True),
        sa.Column("open_interest", sa.Float(), nullable=True),
        sa.Column("volume", sa.Float(), nullable=True),
        sa.Column("simulated", sa.Boolean(), nullable=False),
        sa.Column("freshness", sa.String(length=24), nullable=False),
        sa.Column("observed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ingested_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_reference", sa.String(length=128), nullable=False),
        sa.Column("source_record_id", sa.String(length=128), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.CheckConstraint("option_type IN ('C', 'P')", name="ck_option_settlement_type"),
        sa.CheckConstraint(
            "premium_style IN ('futures_style', 'premium')", name="ck_option_settlement_style"
        ),
        sa.CheckConstraint("settlement_price >= 0", name="ck_option_settlement_price"),
        sa.CheckConstraint("strike > 0", name="ck_option_settlement_strike"),
        sa.PrimaryKeyConstraint("settlement_id"),
        sa.UniqueConstraint(
            "source_system",
            "hub",
            "contract",
            "trade_date",
            "strike",
            "option_type",
            name="uq_option_settlement_key",
        ),
    )
    op.create_index(
        "ix_option_settlements_hub_day", "option_settlements", ["hub", "trade_date"], unique=False
    )
    op.create_table(
        "organisation_settings",
        sa.Column("setting_key", sa.String(length=64), nullable=False),
        sa.Column("value_json", sa.JSON(), nullable=False),
        sa.Column("updated_by", sa.String(length=64), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("setting_key"),
    )
    op.create_table(
        "pipeline_outage_links",
        sa.Column("link_id", sa.String(length=64), nullable=False),
        sa.Column("supply_id", sa.String(length=96), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=False),
        sa.Column("message_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("event_status", sa.String(length=16), nullable=False),
        sa.Column("asset_name", sa.String(length=160), nullable=False),
        sa.Column("asset_eic", sa.String(length=32), nullable=False),
        sa.Column("matched_on", sa.String(length=24), nullable=False),
        sa.Column("dependency", sa.JSON(), nullable=False),
        sa.Column("why", sa.Text(), nullable=False),
        sa.Column("fraction", sa.Float(), nullable=True),
        sa.Column("curtailed", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("event_id", sa.String(length=64), nullable=True),
        sa.Column("first_linked_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("link_id"),
    )
    op.create_index(
        "ix_pipeline_outage_links_book", "pipeline_outage_links", ["book_id"], unique=False
    )
    op.create_index(
        "ux_pipeline_outage_links_supply_message",
        "pipeline_outage_links",
        ["supply_id", "message_id"],
        unique=True,
    )
    op.create_table(
        "pipeline_supplies",
        sa.Column("supply_id", sa.String(length=96), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("contract_id", sa.String(length=96), nullable=True),
        sa.Column("hub", sa.String(length=16), nullable=False),
        sa.Column("point", sa.String(length=128), nullable=False),
        sa.Column("first_gas_day", sa.Date(), nullable=False),
        sa.Column("last_gas_day", sa.Date(), nullable=False),
        sa.Column("mwh_per_day", sa.Float(), nullable=False),
        sa.Column("cost_eur_mwh", sa.Float(), nullable=True),
        sa.Column("curtailed", sa.JSON(), nullable=False),
        sa.Column("depends_on", sa.JSON(), nullable=True),
        sa.Column("outage_mode", sa.String(length=16), nullable=True),
        sa.Column("source_system", sa.String(length=32), nullable=False),
        sa.Column("source_reference", sa.String(length=160), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("supply_id"),
    )
    op.create_index("ix_pipeline_supplies_book", "pipeline_supplies", ["book_id"], unique=False)
    op.create_table(
        "portfolio_pnl_snapshots",
        sa.Column("pnl_snapshot_id", sa.String(length=128), nullable=False),
        sa.Column("portfolio_id", sa.String(length=128), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=True),
        sa.Column("strategy_id", sa.String(length=128), nullable=True),
        sa.Column("valuation_time_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("realized_pnl_gbp", sa.Float(), nullable=False),
        sa.Column("unrealized_pnl_gbp", sa.Float(), nullable=False),
        sa.Column("indicative_pnl_gbp", sa.Float(), nullable=False),
        sa.Column("cash_value_gbp", sa.Float(), nullable=False),
        sa.Column("market_value_gbp", sa.Float(), nullable=False),
        sa.Column("quantity_mwh", sa.Float(), nullable=False),
        sa.Column("valuation_basis", sa.String(length=64), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_reference", sa.String(length=256), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("research_only", sa.Boolean(), nullable=False),
        sa.Column("human_review_required", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("pnl_snapshot_id"),
    )
    op.create_index(
        "ix_portfolio_pnl_snapshots_portfolio_time",
        "portfolio_pnl_snapshots",
        ["portfolio_id", "valuation_time_utc"],
        unique=False,
    )
    op.create_table(
        "power_observations",
        sa.Column("observation_id", sa.String(length=96), nullable=False),
        sa.Column("zone", sa.String(length=32), nullable=False),
        sa.Column("metric", sa.String(length=48), nullable=False),
        sa.Column("process_type", sa.String(length=8), nullable=True),
        sa.Column("period_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("unit", sa.String(length=16), nullable=False),
        sa.Column("source_system", sa.String(length=32), nullable=False),
        sa.Column("source_reference", sa.String(length=160), nullable=False),
        sa.Column("published_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ingested_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revised_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("observation_id"),
    )
    op.create_index(
        "ix_power_observations_zone_metric_period",
        "power_observations",
        ["zone", "metric", sa.literal_column("period_start_utc DESC")],
        unique=False,
    )
    op.create_table(
        "principal_preferences",
        sa.Column("principal_id", sa.String(length=64), nullable=False),
        sa.Column("preferences_json", sa.JSON(), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("principal_id"),
    )
    op.create_table(
        "privileged_changes",
        sa.Column("change_id", sa.String(length=40), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("method", sa.String(length=8), nullable=False),
        sa.Column("path", sa.String(length=200), nullable=False),
        sa.Column("body_sha256", sa.String(length=64), nullable=False),
        sa.Column("body_json", sa.JSON(), nullable=True),
        sa.Column("summary", sa.String(length=300), server_default="", nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("requested_by", sa.String(length=80), nullable=False),
        sa.Column("requested_by_name", sa.String(length=80), nullable=False),
        sa.Column("requested_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by", sa.String(length=80), nullable=True),
        sa.Column("decided_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.String(length=500), nullable=True),
        sa.Column("applied_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("change_id"),
    )
    op.create_index(
        "ix_privileged_changes_state",
        "privileged_changes",
        ["state", "requested_at_utc"],
        unique=False,
    )
    op.create_table(
        "provider_certifications",
        sa.Column("certification_id", sa.String(length=64), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("dataset", sa.String(length=128), server_default="", nullable=False),
        sa.Column("environment", sa.String(length=32), server_default="deployment", nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column("checks", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("evaluated_by", sa.String(length=64), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("evaluated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("adapter_version", sa.String(length=64), nullable=True),
        sa.Column("credential_label", sa.String(length=128), nullable=True),
        sa.Column("entitlement_scope", sa.String(length=64), nullable=True),
        sa.Column("sample_period_start_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sample_period_end_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tests_performed", sa.JSON(), nullable=True),
        sa.Column("expires_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("evidence_ref", sa.String(length=256), nullable=True),
        sa.PrimaryKeyConstraint("certification_id"),
        sa.UniqueConstraint(
            "source_system", "dataset", "environment", name="uq_provider_certifications_scope"
        ),
    )
    op.create_table(
        "provider_credentials",
        sa.Column("provider_id", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("encrypted_payload", sa.Text(), nullable=False),
        sa.Column("redacted_preview", sa.String(length=32), nullable=False),
        sa.Column("credential_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_tested_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_test_status", sa.String(length=32), nullable=True),
        sa.Column("last_test_message", sa.Text(), nullable=True),
        sa.Column("research_only", sa.Boolean(), nullable=False),
        sa.Column("human_review_required", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("provider_id"),
    )
    op.create_table(
        "publisher_consent_states",
        sa.Column("publisher_id", sa.String(length=64), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("withdrawn_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawn_by", sa.String(length=128), nullable=True),
        sa.Column("reason", sa.String(length=500), server_default="", nullable=False),
        sa.Column("restored_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("restored_by", sa.String(length=128), nullable=True),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('withdrawn', 'in_force')", name="ck_publisher_consent_states_state"
        ),
        sa.PrimaryKeyConstraint("publisher_id"),
    )
    op.create_table(
        "raw_payload_archives",
        sa.Column("archive_id", sa.String(length=64), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("dataset", sa.String(length=64), nullable=False),
        sa.Column("source_reference", sa.String(length=256), nullable=False),
        sa.Column("payload_text", sa.Text(), nullable=True),
        sa.Column("payload_json", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("record_count", sa.Integer(), nullable=False),
        sa.Column("received_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("research_only", sa.Boolean(), nullable=False),
        sa.Column("human_review_required", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("archive_id"),
    )
    op.create_table(
        "raw_payload_contents",
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("compression", sa.String(length=16), nullable=False),
        sa.Column("payload_compressed", sa.LargeBinary(), nullable=True),
        sa.Column("stored_in", sa.String(length=16), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=True),
        sa.Column("first_received_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_received_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("offloaded_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("payload_sha256"),
    )
    op.create_index(
        "ix_raw_payload_contents_offload",
        "raw_payload_contents",
        ["stored_in", "last_received_at_utc"],
        unique=False,
    )
    op.create_table(
        "reference_facilities",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("facility_type", sa.String(length=32), nullable=False),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("lat", sa.Float(), nullable=False),
        sa.Column("lon", sa.Float(), nullable=False),
        sa.Column("capacity_boe_d", sa.Float(), nullable=True),
        sa.Column("source_system", sa.String(length=64), nullable=True),
        sa.Column("source_dataset", sa.String(length=128), nullable=True),
        sa.Column("source_reference", sa.String(length=256), nullable=True),
        sa.Column("source_record_id", sa.String(length=128), nullable=True),
        sa.Column("data_quality", sa.String(length=32), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_reference_facilities_source_record",
        "reference_facilities",
        ["source_system", "source_dataset", "source_record_id"],
        unique=False,
    )
    op.create_table(
        "reference_market_hubs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("hub_code", sa.String(length=16), nullable=False),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("market_area", sa.String(length=64), nullable=True),
        sa.Column("valid_from_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_to_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("superseded_by_hub_id", sa.String(length=64), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source_system", sa.String(length=64), nullable=True),
        sa.Column("source_dataset", sa.String(length=128), nullable=True),
        sa.Column("source_reference", sa.String(length=256), nullable=True),
        sa.Column("source_record_id", sa.String(length=128), nullable=True),
        sa.Column("data_quality", sa.String(length=32), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("hub_code"),
    )
    op.create_index(
        "ix_reference_hubs_source_record",
        "reference_market_hubs",
        ["source_system", "source_dataset", "source_record_id"],
        unique=False,
    )
    op.create_table(
        "reference_nodes",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("node_type", sa.String(length=32), nullable=False),
        sa.Column("country", sa.String(length=2), nullable=False),
        sa.Column("lat", sa.Float(), nullable=False),
        sa.Column("lon", sa.Float(), nullable=False),
        sa.Column("capacity_boe_d", sa.Float(), nullable=True),
        sa.Column("source_system", sa.String(length=64), nullable=True),
        sa.Column("source_dataset", sa.String(length=128), nullable=True),
        sa.Column("source_reference", sa.String(length=256), nullable=True),
        sa.Column("source_record_id", sa.String(length=128), nullable=True),
        sa.Column("data_quality", sa.String(length=32), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_reference_nodes_country_type", "reference_nodes", ["country", "node_type"], unique=False
    )
    op.create_index(
        "ix_reference_nodes_source_record",
        "reference_nodes",
        ["source_system", "source_dataset", "source_record_id"],
        unique=False,
    )
    op.create_table(
        "regas_auction_cases",
        sa.Column("case_id", sa.String(length=40), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("terminal_id", sa.String(length=128), nullable=False),
        sa.Column("terminal_name", sa.String(length=200), nullable=False),
        sa.Column("hub", sa.String(length=16), nullable=False),
        sa.Column("counterparty_id", sa.String(length=64), nullable=True),
        sa.Column("counterparty_name", sa.String(length=200), nullable=False),
        sa.Column("state", sa.String(length=8), nullable=False),
        sa.Column("auction_opens_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("auction_closes_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("offer_expires_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notice_key", sa.String(length=160), nullable=True),
        sa.Column("inputs", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_by", sa.String(length=128), nullable=True),
        sa.Column("closed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("close_note", sa.String(length=1000), nullable=True),
        sa.Column("position_seam", sa.JSON(), nullable=True),
        sa.CheckConstraint(
            "state IN ('open', 'won', 'lost', 'lapsed')", name="ck_regas_auction_cases_state"
        ),
        sa.PrimaryKeyConstraint("case_id"),
    )
    op.create_index(
        op.f("ix_regas_auction_cases_book_id"), "regas_auction_cases", ["book_id"], unique=False
    )
    op.create_index(
        "ix_regas_auction_cases_state",
        "regas_auction_cases",
        ["state", "auction_closes_at_utc"],
        unique=False,
    )
    op.create_table(
        "regas_auction_snapshots",
        sa.Column("snapshot_id", sa.String(length=40), nullable=False),
        sa.Column("case_id", sa.String(length=40), nullable=False),
        sa.Column("book_id", sa.String(length=64), nullable=False),
        sa.Column("case_version", sa.Integer(), nullable=False),
        sa.Column("saved_by", sa.String(length=128), nullable=False),
        sa.Column("saved_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("inputs", sa.JSON(), nullable=False),
        sa.Column("prices", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("valuation_snapshot_id", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("snapshot_id"),
    )
    op.create_index(
        op.f("ix_regas_auction_snapshots_book_id"),
        "regas_auction_snapshots",
        ["book_id"],
        unique=False,
    )
    op.create_index(
        "ix_regas_auction_snapshots_case",
        "regas_auction_snapshots",
        ["case_id", "saved_at_utc"],
        unique=False,
    )
    op.create_table(
        "regas_slots",
        sa.Column("slot_id", sa.String(length=96), nullable=False),
        sa.Column("terminal_name", sa.String(length=128), nullable=False),
        sa.Column("terminal_country", sa.String(length=2), nullable=True),
        sa.Column("terminal_lat", sa.Float(), nullable=True),
        sa.Column("terminal_lon", sa.Float(), nullable=True),
        sa.Column("window_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("send_out_gwh_d", sa.Float(), nullable=True),
        sa.Column("energy_gwh", sa.Float(), nullable=True),
        sa.Column("cargo_id", sa.String(length=96), nullable=True),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("source_system", sa.String(length=32), nullable=False),
        sa.Column("source_reference", sa.String(length=160), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("slot_id"),
    )
    op.create_index("ix_regas_slots_terminal", "regas_slots", ["terminal_name"], unique=False)
    op.create_table(
        "remit_umm_messages",
        sa.Column("record_id", sa.String(length=96), nullable=False),
        sa.Column("message_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("published_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_status", sa.String(length=16), nullable=False),
        sa.Column("unavailability_type", sa.String(length=16), nullable=False),
        sa.Column("event_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_stop_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("asset_name", sa.String(length=160), nullable=False),
        sa.Column("asset_eic", sa.String(length=32), nullable=False),
        sa.Column("asset_type", sa.String(length=16), nullable=False),
        sa.Column("balancing_zone", sa.String(length=64), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("unit", sa.String(length=16), nullable=False),
        sa.Column("technical_capacity", sa.Float(), nullable=True),
        sa.Column("available_capacity", sa.Float(), nullable=True),
        sa.Column("unavailable_capacity", sa.Float(), nullable=True),
        sa.Column("unavailable_mcm_d", sa.Float(), nullable=True),
        sa.Column("unavailable_gwh_d", sa.Float(), nullable=True),
        sa.Column("reason", sa.String(length=240), nullable=False),
        sa.Column("market_participant", sa.String(length=160), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=False),
        sa.Column("source_system", sa.String(length=32), nullable=False),
        sa.Column("source_reference", sa.String(length=160), nullable=False),
        sa.Column("ingested_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("record_id"),
    )
    op.create_index(
        "ix_remit_umm_messages_event_stop", "remit_umm_messages", ["event_stop_utc"], unique=False
    )
    op.create_index(
        "ix_remit_umm_messages_message_version",
        "remit_umm_messages",
        ["message_id", "version"],
        unique=False,
    )
    op.create_table(
        "resampling_policies",
        sa.Column("policy_id", sa.String(length=128), nullable=False),
        sa.Column("definition_json", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("policy_id"),
    )
    op.create_table(
        "retention_archives",
        sa.Column("archive_id", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("data_class", sa.String(length=64), nullable=False),
        sa.Column("table_name", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("range_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("range_end_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("object_store", sa.String(length=256), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=False),
        sa.Column("manifest_key", sa.String(length=512), nullable=False),
        sa.Column("row_count", sa.BigInteger(), nullable=False),
        sa.Column("rows_removed", sa.BigInteger(), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verified_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("restored_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("archive_id"),
        sa.UniqueConstraint("object_key", name="uq_retention_archive_object"),
    )
    op.create_index(
        "ix_retention_archives_class_range",
        "retention_archives",
        ["data_class", "range_start_utc"],
        unique=False,
    )
    op.create_table(
        "retention_policies",
        sa.Column("data_class", sa.String(length=64), nullable=False),
        sa.Column("hot_days", sa.Integer(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("hot_days IS NULL OR hot_days >= 0", name="ck_retention_hot_days"),
        sa.PrimaryKeyConstraint("data_class"),
    )
    op.create_table(
        "retention_runs",
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("principal", sa.String(length=128), nullable=False),
        sa.Column("started_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("summary_json", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("run_id"),
    )
    op.create_index("ix_retention_runs_started", "retention_runs", ["started_at_utc"], unique=False)
    op.create_table(
        "review_decisions",
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("entity_id", sa.String(length=128), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=False),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("decision_id"),
    )
    op.create_table(
        "route_candidates",
        sa.Column("route_id", sa.String(length=128), nullable=False),
        sa.Column("route_name", sa.String(length=256), nullable=False),
        sa.Column("start_point_name", sa.String(length=256), nullable=False),
        sa.Column("target_point_name", sa.String(length=256), nullable=False),
        sa.Column("business_model", sa.String(length=64), nullable=False),
        sa.Column("route_legs", sa.JSON(), nullable=False),
        sa.Column("required_entry_point_name", sa.String(length=256), nullable=True),
        sa.Column("required_exit_point_name", sa.String(length=256), nullable=True),
        sa.Column("required_tso_access", sa.JSON(), nullable=False),
        sa.Column("source_systems", sa.JSON(), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("route_id"),
    )
    op.create_table(
        "screen_order_observations",
        sa.Column("order_observation_id", sa.String(length=128), nullable=False),
        sa.Column("provider_id", sa.String(length=64), nullable=False),
        sa.Column("venue", sa.String(length=64), nullable=False),
        sa.Column("account_label", sa.String(length=128), nullable=False),
        sa.Column("external_order_id", sa.String(length=128), nullable=False),
        sa.Column("side", sa.String(length=16), nullable=False),
        sa.Column("order_type", sa.String(length=32), nullable=False),
        sa.Column("hub", sa.String(length=32), nullable=False),
        sa.Column("product", sa.String(length=64), nullable=False),
        sa.Column("contract_code", sa.String(length=128), nullable=False),
        sa.Column("delivery_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivery_end_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("price", sa.Float(), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("unit", sa.String(length=16), nullable=False),
        sa.Column("quantity_mwh", sa.Float(), nullable=False),
        sa.Column("filled_quantity_mwh", sa.Float(), nullable=False),
        sa.Column("remaining_quantity_mwh", sa.Float(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("observed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_reference", sa.String(length=256), nullable=False),
        sa.Column("linked_strategy_id", sa.String(length=128), nullable=True),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("linked_resource_id", sa.String(length=128), nullable=True),
        sa.Column("research_only", sa.Boolean(), nullable=False),
        sa.Column("human_review_required", sa.Boolean(), nullable=False),
        sa.Column("exchange_reference", sa.String(length=128), nullable=True),
        sa.PrimaryKeyConstraint("order_observation_id"),
    )
    op.create_index(
        "ix_screen_order_observations_observed_at",
        "screen_order_observations",
        ["observed_at_utc"],
        unique=False,
    )
    op.create_index(
        "ix_screen_order_observations_venue_hub_product",
        "screen_order_observations",
        ["venue", "hub", "product"],
        unique=False,
    )
    op.create_table(
        "series_definitions",
        sa.Column("series_id", sa.String(length=160), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("metric_type", sa.String(length=64), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("entity_id", sa.String(length=128), nullable=False),
        sa.Column("product_id", sa.String(length=64), nullable=True),
        sa.Column("direction", sa.String(length=16), nullable=True),
        sa.Column("source_class", sa.String(length=64), nullable=False),
        sa.Column("native_frequency", sa.String(length=32), nullable=False),
        sa.Column("native_unit", sa.String(length=32), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=True),
        sa.Column("temporal_type", sa.String(length=32), nullable=False),
        sa.Column("availability_semantics", sa.String(length=64), nullable=False),
        sa.Column("schema_version", sa.String(length=32), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("series_id"),
    )
    op.create_table(
        "source_runtime_states",
        sa.Column("source_id", sa.String(length=128), nullable=False),
        sa.Column("provider", sa.String(length=128), nullable=False),
        sa.Column("dataset", sa.String(length=128), nullable=False),
        sa.Column("source_class", sa.String(length=32), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("circuit_state", sa.String(length=32), nullable=False),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False),
        sa.Column("consecutive_successes", sa.Integer(), nullable=False),
        sa.Column("last_attempt_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_failure_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_category", sa.String(length=40), nullable=True),
        sa.Column("last_error_code", sa.String(length=96), nullable=True),
        sa.Column("last_error_message", sa.Text(), nullable=True),
        sa.Column("activated_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_run_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recovery_probe_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("freshness_state", sa.String(length=32), nullable=False),
        sa.Column("source_age_seconds", sa.Float(), nullable=True),
        sa.Column("ingestion_lag_seconds", sa.Float(), nullable=True),
        sa.Column("pipeline_lag_seconds", sa.Float(), nullable=True),
        sa.Column("last_quality_result", sa.String(length=32), nullable=False),
        sa.Column("quality_warning_count", sa.Integer(), nullable=False),
        sa.Column("quality_error_count", sa.Integer(), nullable=False),
        sa.Column("last_quality_issue_count", sa.Integer(), nullable=False),
        sa.Column("entitlement_state", sa.String(length=32), nullable=False),
        sa.Column("certification_state", sa.String(length=32), nullable=False),
        sa.Column("adapter_version", sa.String(length=64), nullable=False),
        sa.Column("schedule_json", sa.JSON(), nullable=False),
        sa.Column("freshness_policy_json", sa.JSON(), nullable=False),
        sa.Column("retry_policy_json", sa.JSON(), nullable=False),
        sa.Column("rate_limit_policy_json", sa.JSON(), nullable=False),
        sa.Column("circuit_policy_json", sa.JSON(), nullable=False),
        sa.Column("calendar", sa.String(length=32), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("research_only", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("source_id"),
    )
    op.create_index(
        "ix_source_runtime_circuit",
        "source_runtime_states",
        ["circuit_state", "recovery_probe_at_utc"],
        unique=False,
    )
    op.create_index(
        "ix_source_runtime_enabled_next",
        "source_runtime_states",
        ["enabled", "next_run_at_utc"],
        unique=False,
    )
    op.create_index(
        "ix_source_runtime_freshness",
        "source_runtime_states",
        ["freshness_state", "updated_at_utc"],
        unique=False,
    )
    op.create_table(
        "storage_facility_masters",
        sa.Column("facility_id", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("market_hub", sa.String(length=64), nullable=False),
        sa.Column("country", sa.String(length=8), nullable=False),
        sa.Column("minimum_inventory_mwh", sa.Float(), nullable=False),
        sa.Column("maximum_inventory_mwh", sa.Float(), nullable=False),
        sa.Column("maximum_injection_mwh", sa.Float(), nullable=False),
        sa.Column("maximum_withdrawal_mwh", sa.Float(), nullable=False),
        sa.Column("injection_efficiency", sa.Float(), nullable=False),
        sa.Column("withdrawal_efficiency", sa.Float(), nullable=False),
        sa.Column("injection_cost_gbp_mwh", sa.Float(), nullable=False),
        sa.Column("withdrawal_cost_gbp_mwh", sa.Float(), nullable=False),
        sa.Column("terminal_inventory_mwh", sa.Float(), nullable=True),
        sa.Column("valid_from_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_to_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_reference", sa.String(length=256), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("facility_id"),
    )
    op.create_table(
        "storage_observations",
        sa.Column("observation_id", sa.String(length=64), nullable=False),
        sa.Column("source_dataset", sa.String(length=16), nullable=False),
        sa.Column("facility_id", sa.String(length=64), nullable=False),
        sa.Column("facility_name", sa.String(length=128), nullable=False),
        sa.Column("country", sa.String(length=8), nullable=False),
        sa.Column("inventory_twh", sa.Float(), nullable=True),
        sa.Column("working_capacity_twh", sa.Float(), nullable=True),
        sa.Column("fill_pct", sa.Float(), nullable=True),
        sa.Column("injection_twh_d", sa.Float(), nullable=True),
        sa.Column("withdrawal_twh_d", sa.Float(), nullable=True),
        sa.Column("period_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revised_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_reference", sa.String(length=128), nullable=False),
        sa.Column("source_record_id", sa.String(length=128), nullable=True),
        sa.Column("freshness", sa.String(length=16), nullable=False),
        sa.Column("research_only", sa.Boolean(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("observation_id"),
    )
    op.create_index(
        "ix_storage_obs_country_period",
        "storage_observations",
        ["country", "period_start_utc"],
        unique=False,
    )
    op.create_index(
        "ix_storage_observations_facility_period",
        "storage_observations",
        ["facility_id", "period_start_utc"],
        unique=False,
    )
    op.create_index(
        "ix_storage_observations_source_observed",
        "storage_observations",
        ["source_system", sa.literal_column("observed_at_utc DESC")],
        unique=False,
    )
    op.create_table(
        "support_reports",
        sa.Column("report_id", sa.String(length=64), nullable=False),
        sa.Column("reporter", sa.String(length=128), nullable=False),
        sa.Column("reporter_role", sa.String(length=32), nullable=False),
        sa.Column("severity", sa.String(length=4), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("summary", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("page", sa.String(length=200), nullable=True),
        sa.Column("client_context", sa.JSON(), nullable=True),
        sa.Column("server_context", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("assignee", sa.String(length=128), nullable=True),
        sa.Column("resolution", sa.Text(), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("report_id"),
    )
    op.create_table(
        "target_definitions",
        sa.Column("target_id", sa.String(length=128), nullable=False),
        sa.Column("definition_json", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("target_id"),
    )
    op.create_table(
        "tariff_versions",
        sa.Column("version_id", sa.String(length=64), nullable=False),
        sa.Column("tariff_key", sa.String(length=200), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("change_kind", sa.String(length=16), nullable=False),
        sa.Column("status_change", sa.String(length=32), nullable=True),
        sa.Column("publisher_id", sa.String(length=64), nullable=False),
        sa.Column("facility_kind", sa.String(length=16), nullable=False),
        sa.Column("facility_id", sa.String(length=128), nullable=False),
        sa.Column("facility_name", sa.String(length=256), nullable=False),
        sa.Column("operator", sa.String(length=128), nullable=False),
        sa.Column("country", sa.String(length=8), nullable=True),
        sa.Column("market_area", sa.String(length=64), nullable=True),
        sa.Column("direction", sa.String(length=16), nullable=True),
        sa.Column("product", sa.String(length=32), nullable=False),
        sa.Column("duration", sa.String(length=16), nullable=True),
        sa.Column("firmness", sa.String(length=16), nullable=True),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("by_class", sa.JSON(), nullable=True),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("period_from", sa.Date(), nullable=False),
        sa.Column("period_to", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("status_basis", sa.String(length=32), nullable=False),
        sa.Column("published_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retrieved_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_url", sa.String(length=500), nullable=False),
        sa.Column("source_ref", sa.String(length=256), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("superseded_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("event_id", sa.String(length=64), nullable=True),
        sa.Column("tariff_year", sa.String(length=40), nullable=True),
        sa.CheckConstraint(
            "change_kind IN ('first', 'revised', 'status_change', 'withdrawn')",
            name="ck_tariff_versions_change_kind",
        ),
        sa.CheckConstraint("status IN ('INDICATIVE', 'FINAL')", name="ck_tariff_versions_status"),
        sa.PrimaryKeyConstraint("version_id"),
        sa.UniqueConstraint("tariff_key", "version", name="uq_tariff_versions_key_version"),
    )
    op.create_index(
        "ix_tariff_versions_current",
        "tariff_versions",
        ["superseded_at_utc", "publisher_id"],
        unique=False,
    )
    op.create_index(
        "ix_tariff_versions_facility",
        "tariff_versions",
        ["facility_id", "period_from"],
        unique=False,
    )
    op.create_index(
        "ix_tariff_versions_recorded", "tariff_versions", ["recorded_at_utc"], unique=False
    )
    op.create_table(
        "trader_mandates",
        sa.Column("mandate_id", sa.String(length=64), nullable=False),
        sa.Column("trader", sa.String(length=128), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=False),
        sa.Column("book_ids", sa.JSON(), nullable=True),
        sa.Column("hubs", sa.JSON(), nullable=True),
        sa.Column("max_net_mwh_per_month", sa.Float(), nullable=True),
        sa.Column("max_tenor_months", sa.Integer(), nullable=True),
        sa.Column("physical_allowed", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "financial_allowed", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column("min_hedge_ratio_pct", sa.Float(), nullable=True),
        sa.Column("max_hedge_ratio_pct", sa.Float(), nullable=True),
        sa.Column("instruments", sa.JSON(), nullable=True),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("change_id", sa.String(length=40), nullable=True),
        sa.PrimaryKeyConstraint("mandate_id"),
    )
    op.create_table(
        "trading_books",
        sa.Column("book_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("legal_entity", sa.String(length=64), nullable=False),
        sa.Column("region", sa.String(length=32), nullable=False),
        sa.Column("business", sa.String(length=128), nullable=False),
        sa.Column("base_currency", sa.String(length=8), nullable=False),
        sa.Column("commodities", sa.JSON(), nullable=True),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("book_id"),
    )
    op.create_table(
        "tso_tariff_entry",
        sa.Column("entry_id", sa.String(length=64), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("operator_key", sa.String(length=32), nullable=True),
        sa.Column("tso", sa.String(length=128), nullable=False),
        sa.Column("point_id", sa.String(length=128), nullable=False),
        sa.Column("point_name", sa.String(length=256), nullable=False),
        sa.Column("country", sa.String(length=8), nullable=False),
        sa.Column("market_area", sa.String(length=64), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("capacity_product", sa.String(length=32), nullable=False),
        sa.Column("firmness", sa.String(length=32), nullable=False),
        sa.Column("tariff_value", sa.Float(), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=False),
        sa.Column("gas_year", sa.String(length=16), nullable=False),
        sa.Column("published_status", sa.String(length=16), nullable=False),
        sa.Column("source_url", sa.String(length=500), nullable=False),
        sa.Column("published_on", sa.Date(), nullable=False),
        sa.Column("source_location", sa.String(length=256), nullable=False),
        sa.Column("note", sa.String(length=1000), nullable=True),
        sa.Column("recorded_by", sa.String(length=128), nullable=False),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed_by", sa.String(length=128), nullable=True),
        sa.Column("reviewed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_by", sa.String(length=128), nullable=True),
        sa.Column("closed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_reason", sa.String(length=256), nullable=True),
        sa.CheckConstraint("direction IN ('ENTRY', 'EXIT')", name="ck_tso_tariff_entry_direction"),
        sa.CheckConstraint(
            "published_status IN ('FINAL', 'INDICATIVE')", name="ck_tso_tariff_entry_status"
        ),
        sa.CheckConstraint(
            "state IN ('CANDIDATE', 'REVIEWED', 'RETIRED', 'WITHDRAWN')",
            name="ck_tso_tariff_entry_state",
        ),
        sa.PrimaryKeyConstraint("entry_id"),
    )
    op.create_index(
        "ix_tso_tariff_entry_leg",
        "tso_tariff_entry",
        ["point_id", "direction", "capacity_product"],
        unique=False,
    )
    op.create_table(
        "tso_tariff_publications",
        sa.Column("publication_id", sa.String(length=64), nullable=False),
        sa.Column("tso", sa.String(length=128), nullable=False),
        sa.Column("country", sa.String(length=8), nullable=True),
        sa.Column("gas_year", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("url", sa.String(length=500), nullable=True),
        sa.Column("published_on", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column("last_checked_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("changed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.String(length=128), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("updated_by", sa.String(length=128), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("publication_id"),
    )
    op.create_table(
        "tso_tariffs",
        sa.Column("tariff_id", sa.String(length=128), nullable=False),
        sa.Column("document_id", sa.String(length=128), nullable=False),
        sa.Column("country", sa.String(length=8), nullable=False),
        sa.Column("tso", sa.String(length=128), nullable=False),
        sa.Column("market_area", sa.String(length=64), nullable=False),
        sa.Column("gas_year", sa.String(length=16), nullable=False),
        sa.Column("point_id", sa.String(length=128), nullable=False),
        sa.Column("source_point_name", sa.String(length=256), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("capacity_product", sa.String(length=32), nullable=False),
        sa.Column("firmness", sa.String(length=32), nullable=False),
        sa.Column("tariff_value", sa.Float(), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tariff_status", sa.String(length=32), nullable=False),
        sa.Column("source_table", sa.String(length=256), nullable=False),
        sa.Column("source_page", sa.Integer(), nullable=True),
        sa.Column("source_refs", sa.JSON(), nullable=False),
        sa.Column("manual_review_required", sa.Boolean(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("tariff_id"),
    )
    op.create_index(
        "ix_tso_tariffs_point_dir_prod",
        "tso_tariffs",
        ["point_id", "direction", "capacity_product", "firmness"],
        unique=False,
    )
    op.create_index(
        "ix_tso_tariffs_prod_firm_eff",
        "tso_tariffs",
        ["capacity_product", "firmness", "effective_from"],
        unique=False,
    )
    op.create_table(
        "upstream_resource_contracts",
        sa.Column("contract_id", sa.String(length=128), nullable=False),
        sa.Column("contract_name", sa.String(length=256), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("delivery_point_name", sa.String(length=256), nullable=False),
        sa.Column("gas_year", sa.String(length=16), nullable=False),
        sa.Column("delivery_quantity_mwh_per_day", sa.Float(), nullable=False),
        sa.Column("contract_price_gbp_mwh", sa.Float(), nullable=False),
        sa.Column(
            "contract_price_currency", sa.String(length=3), server_default="GBP", nullable=False
        ),
        sa.Column("settlement_frequency", sa.String(length=32), nullable=False),
        sa.Column("upstream_payment_lag_days", sa.Integer(), nullable=False),
        sa.Column("screen_sale_cash_lag_days", sa.Integer(), nullable=False),
        sa.Column("delivery_tolerance_pct", sa.Float(), nullable=False),
        sa.Column("nomination_tolerance_pct", sa.Float(), nullable=False),
        sa.Column("tolerance_risk_allowance_gbp_mwh", sa.Float(), nullable=True),
        sa.Column("annual_financing_rate_pct", sa.Float(), nullable=False),
        sa.Column("owned_entry_capacity_mwh_per_day", sa.Float(), nullable=True),
        sa.Column("owned_exit_capacity_mwh_per_day", sa.Float(), nullable=True),
        sa.Column("allowed_exit_points", sa.JSON(), nullable=False),
        sa.Column("eligible_sale_modes", sa.JSON(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("book_id", sa.String(length=64), nullable=True),
        sa.Column("payment_terms_json", sa.Text(), nullable=True),
        sa.Column("financing_tranches", sa.JSON(), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retired_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_by", sa.String(length=128), nullable=True),
        sa.Column("retire_reason", sa.String(length=500), nullable=True),
        sa.Column(
            "contract_kind", sa.String(length=32), server_default="SUPPLY_GSA", nullable=False
        ),
        sa.Column("contract_kind_reviewed", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("kind_terms", sa.JSON(), nullable=True),
        sa.Column("unmodelled_terms", sa.Text(), nullable=True),
        sa.Column("nomination_agent", sa.String(length=128), nullable=True),
        sa.Column("master_contract_id", sa.String(length=128), nullable=True),
        sa.ForeignKeyConstraint(
            ["master_contract_id"],
            ["upstream_resource_contracts.contract_id"],
            name="fk_upstream_contract_master",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("contract_id"),
    )
    op.create_index(
        op.f("ix_upstream_resource_contracts_master_contract_id"),
        "upstream_resource_contracts",
        ["master_contract_id"],
        unique=False,
    )
    op.create_table(
        "valuation_snapshots",
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("as_of_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("purpose", sa.String(length=32), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("demo_desk", sa.Boolean(), nullable=False),
        sa.Column("simulated", sa.Boolean(), nullable=False),
        sa.Column("quality_class", sa.String(length=16), nullable=False),
        sa.Column("fx_method", sa.String(length=16), nullable=False),
        sa.Column("assumption_version_id", sa.String(length=64), nullable=True),
        sa.Column("curve_as_of_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fx_as_of_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rates_as_of_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("book_as_of_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tariff_documents", sa.JSON(), nullable=False),
        sa.Column("input_count", sa.Integer(), nullable=False),
        sa.Column("inputs_sha256", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("snapshot_id"),
    )
    op.create_table(
        "watched_publications",
        sa.Column("publication_id", sa.String(length=64), nullable=False),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("detail", sa.String(length=500), nullable=False),
        sa.Column("last_checked_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_fetched_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_changed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("document_url", sa.String(length=1000), nullable=True),
        sa.Column("content_sha256", sa.String(length=64), nullable=True),
        sa.Column("pending_sha256", sa.String(length=64), nullable=True),
        sa.Column("pending_url", sa.String(length=1000), nullable=True),
        sa.Column("pending_since_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("record", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("record_fetched_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("previous_record", sa.JSON(none_as_null=True), nullable=True),
        sa.Column("previous_fetched_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_by", sa.String(length=128), nullable=True),
        sa.Column("confirmed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("etag", sa.String(length=200), nullable=True),
        sa.Column("last_modified", sa.String(length=64), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_check_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('current', 'needs_confirmation', 'unreachable', 'never_fetched', 'hand_maintained', 'link_only', 'consent_withdrawn', 'not_implemented', 'site_refuses')",
            name="ck_watched_publications_state",
        ),
        sa.PrimaryKeyConstraint("publication_id"),
    )
    op.create_table(
        "agent_challenge_reports",
        sa.Column("challenge_report_id", sa.String(length=128), nullable=False),
        sa.Column("agent_run_id", sa.String(length=128), nullable=True),
        sa.Column("strategy_version_id", sa.String(length=128), nullable=True),
        sa.Column("backtest_run_id", sa.String(length=128), nullable=True),
        sa.Column("items", sa.JSON(), nullable=False),
        sa.Column("overall_result", sa.String(length=32), nullable=False),
        sa.Column("recommended_follow_up", sa.Text(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_run_id"],
            ["agent_runs.agent_run_id"],
        ),
        sa.PrimaryKeyConstraint("challenge_report_id"),
    )
    op.create_index(
        "ix_agent_challenge_reports_version",
        "agent_challenge_reports",
        ["strategy_version_id"],
        unique=False,
    )
    op.create_table(
        "agent_research_budgets",
        sa.Column("budget_id", sa.String(length=128), nullable=False),
        sa.Column("agent_run_id", sa.String(length=128), nullable=True),
        sa.Column("max_hypotheses", sa.Integer(), nullable=False),
        sa.Column("max_parameter_variants", sa.Integer(), nullable=False),
        sa.Column("max_backtest_runs", sa.Integer(), nullable=False),
        sa.Column("max_llm_calls", sa.Integer(), nullable=False),
        sa.Column("time_budget_seconds", sa.Integer(), nullable=False),
        sa.Column("token_budget", sa.Integer(), nullable=False),
        sa.Column("hypotheses_used", sa.Integer(), nullable=False),
        sa.Column("parameter_variants_used", sa.Integer(), nullable=False),
        sa.Column("backtest_runs_used", sa.Integer(), nullable=False),
        sa.Column("llm_calls_used", sa.Integer(), nullable=False),
        sa.Column("tokens_used", sa.Integer(), nullable=False),
        sa.Column("selection_criterion", sa.String(length=128), nullable=False),
        sa.Column("final_holdout_period", sa.JSON(), nullable=False),
        sa.Column("final_holdout_inspections", sa.Integer(), nullable=False),
        sa.Column("max_final_holdout_inspections", sa.Integer(), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_run_id"],
            ["agent_runs.agent_run_id"],
        ),
        sa.PrimaryKeyConstraint("budget_id"),
    )
    op.create_table(
        "agent_research_findings",
        sa.Column("finding_id", sa.String(length=128), nullable=False),
        sa.Column("research_plan_id", sa.String(length=128), nullable=True),
        sa.Column("agent_run_id", sa.String(length=128), nullable=True),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("statistic", sa.String(length=64), nullable=False),
        sa.Column("value", sa.String(length=128), nullable=True),
        sa.Column("unit", sa.String(length=32), nullable=True),
        sa.Column("sample", sa.String(length=64), nullable=False),
        sa.Column("period", sa.String(length=64), nullable=False),
        sa.Column("methodology", sa.Text(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("limitations", sa.JSON(), nullable=False),
        sa.Column("quality_state", sa.String(length=32), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_run_id"],
            ["agent_runs.agent_run_id"],
        ),
        sa.PrimaryKeyConstraint("finding_id"),
    )
    op.create_index(
        "ix_agent_research_findings_plan",
        "agent_research_findings",
        ["research_plan_id"],
        unique=False,
    )
    op.create_table(
        "agent_research_plans",
        sa.Column("research_plan_id", sa.String(length=128), nullable=False),
        sa.Column("agent_run_id", sa.String(length=128), nullable=True),
        sa.Column("objective", sa.Text(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("market_scope", sa.JSON(), nullable=False),
        sa.Column("entities", sa.JSON(), nullable=False),
        sa.Column("product", sa.String(length=32), nullable=False),
        sa.Column("horizon", sa.String(length=16), nullable=False),
        sa.Column("hypotheses_to_test", sa.JSON(), nullable=False),
        sa.Column("required_evidence", sa.JSON(), nullable=False),
        sa.Column("analyses", sa.JSON(), nullable=False),
        sa.Column("data_quality_requirements", sa.JSON(), nullable=False),
        sa.Column("statistical_requirements", sa.JSON(), nullable=False),
        sa.Column("strategy_generation_allowed", sa.Boolean(), nullable=False),
        sa.Column("stopping_conditions", sa.JSON(), nullable=False),
        sa.Column("validation_issues", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_run_id"],
            ["agent_runs.agent_run_id"],
        ),
        sa.PrimaryKeyConstraint("research_plan_id"),
    )
    op.create_table(
        "agent_review_packs",
        sa.Column("review_pack_id", sa.String(length=128), nullable=False),
        sa.Column("agent_run_id", sa.String(length=128), nullable=True),
        sa.Column("objective", sa.Text(), nullable=False),
        sa.Column("research_plan", sa.JSON(), nullable=False),
        sa.Column("key_findings", sa.JSON(), nullable=False),
        sa.Column("strategy_specification", sa.JSON(), nullable=True),
        sa.Column("backtest", sa.JSON(), nullable=True),
        sa.Column("robustness", sa.JSON(), nullable=False),
        sa.Column("challenge_report", sa.JSON(), nullable=True),
        sa.Column("data_provenance", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("known_limitations", sa.JSON(), nullable=False),
        sa.Column("alternative_hypotheses", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_run_id"],
            ["agent_runs.agent_run_id"],
        ),
        sa.PrimaryKeyConstraint("review_pack_id"),
    )
    op.create_index(
        "ix_agent_review_packs_run", "agent_review_packs", ["agent_run_id"], unique=False
    )
    op.create_table(
        "agent_tool_invocations",
        sa.Column("invocation_id", sa.String(length=128), nullable=False),
        sa.Column("agent_run_id", sa.String(length=128), nullable=True),
        sa.Column("capability_id", sa.String(length=128), nullable=False),
        sa.Column("capability_version", sa.String(length=32), nullable=False),
        sa.Column("principal_id", sa.String(length=64), nullable=False),
        sa.Column("started_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("input_summary", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("output_reference", sa.String(length=256), nullable=True),
        sa.Column("output_hash", sa.String(length=64), nullable=True),
        sa.Column("evidence_refs", sa.JSON(), nullable=False),
        sa.Column("warnings", sa.JSON(), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("duration_ms", sa.Float(), nullable=True),
        sa.Column("entitlement_state", sa.String(length=32), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_run_id"],
            ["agent_runs.agent_run_id"],
        ),
        sa.PrimaryKeyConstraint("invocation_id"),
    )
    op.create_index(
        "ix_agent_tool_invocations_capability",
        "agent_tool_invocations",
        ["capability_id"],
        unique=False,
    )
    op.create_index(
        "ix_agent_tool_invocations_run", "agent_tool_invocations", ["agent_run_id"], unique=False
    )
    op.create_table(
        "assumption_set_versions",
        sa.Column("version_id", sa.String(length=64), nullable=False),
        sa.Column("set_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("review_state", sa.String(length=16), nullable=False),
        sa.Column("note", sa.String(length=400), nullable=False),
        sa.Column("values_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_by", sa.String(length=64), nullable=True),
        sa.Column("approved_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["set_id"], ["assumption_sets.set_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("version_id"),
        sa.UniqueConstraint("set_id", "version", name="uq_assumption_set_versions_set_version"),
    )
    op.create_table(
        "dataset_artifacts",
        sa.Column("artifact_id", sa.String(length=128), nullable=False),
        sa.Column("dataset_snapshot_id", sa.String(length=128), nullable=False),
        sa.Column("format", sa.String(length=16), nullable=False),
        sa.Column("artifact_path", sa.String(length=512), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["dataset_snapshot_id"],
            ["dataset_snapshots.dataset_snapshot_id"],
        ),
        sa.PrimaryKeyConstraint("artifact_id"),
    )
    op.create_index(
        "ix_dataset_artifacts_snapshot", "dataset_artifacts", ["dataset_snapshot_id"], unique=False
    )
    op.create_table(
        "dataset_build_issues",
        sa.Column("issue_id", sa.String(length=128), nullable=False),
        sa.Column("dataset_snapshot_id", sa.String(length=128), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("detail", sa.String(length=512), nullable=False),
        sa.ForeignKeyConstraint(
            ["dataset_snapshot_id"],
            ["dataset_snapshots.dataset_snapshot_id"],
        ),
        sa.PrimaryKeyConstraint("issue_id"),
    )
    op.create_index(
        "ix_dataset_build_issues_snapshot",
        "dataset_build_issues",
        ["dataset_snapshot_id"],
        unique=False,
    )
    op.create_table(
        "dataset_snapshot_dependencies",
        sa.Column("dependency_id", sa.String(length=128), nullable=False),
        sa.Column("dataset_snapshot_id", sa.String(length=128), nullable=False),
        sa.Column("dependency_type", sa.String(length=64), nullable=False),
        sa.Column("dependency_id_ref", sa.String(length=160), nullable=False),
        sa.Column("version_ref", sa.String(length=160), nullable=False),
        sa.ForeignKeyConstraint(
            ["dataset_snapshot_id"],
            ["dataset_snapshots.dataset_snapshot_id"],
        ),
        sa.PrimaryKeyConstraint("dependency_id"),
    )
    op.create_index(
        "ix_dataset_snapshot_deps_snapshot",
        "dataset_snapshot_dependencies",
        ["dataset_snapshot_id"],
        unique=False,
    )
    op.create_table(
        "decision_case_records",
        sa.Column("record_id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("evidence_refs_json", sa.JSON(), nullable=False),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["decision_cases.case_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("record_id"),
    )
    op.create_index(
        "ix_decision_case_records_case_id", "decision_case_records", ["case_id"], unique=False
    )
    op.create_index(
        "ix_decision_case_records_recorded_at",
        "decision_case_records",
        ["recorded_at_utc"],
        unique=False,
    )
    op.create_table(
        "identity_api_keys",
        sa.Column("key_id", sa.String(length=32), nullable=False),
        sa.Column("principal_id", sa.String(length=64), nullable=False),
        sa.Column("key_hash", sa.String(length=80), nullable=False),
        sa.Column("key_prefix", sa.String(length=16), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("expires_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_bootstrap", sa.Boolean(), nullable=False),
        sa.Column("scopes", sa.JSON(), nullable=True),
        sa.Column("created_by", sa.String(length=80), nullable=True),
        sa.ForeignKeyConstraint(
            ["principal_id"],
            ["identity_principals.principal_id"],
        ),
        sa.PrimaryKeyConstraint("key_id"),
    )
    op.create_index(
        "ix_identity_api_keys_principal",
        "identity_api_keys",
        ["principal_id", "revoked_at_utc"],
        unique=False,
    )
    op.create_table(
        "identity_external_ids",
        sa.Column("identity_id", sa.String(length=80), nullable=False),
        sa.Column("principal_id", sa.String(length=64), nullable=False),
        sa.Column("issuer", sa.String(length=256), nullable=False),
        sa.Column("subject", sa.String(length=256), nullable=False),
        sa.Column("provider_id", sa.String(length=80), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=True),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["principal_id"],
            ["identity_principals.principal_id"],
        ),
        sa.PrimaryKeyConstraint("identity_id"),
        sa.UniqueConstraint("issuer", "subject", name="uq_identity_external_ids_issuer_subject"),
    )
    op.create_index(
        "ix_identity_external_ids_email", "identity_external_ids", ["email"], unique=False
    )
    op.create_index(
        "ix_identity_external_ids_principal",
        "identity_external_ids",
        ["principal_id"],
        unique=False,
    )
    op.create_table(
        "identity_group_members",
        sa.Column("group_id", sa.String(length=80), nullable=False),
        sa.Column("principal_id", sa.String(length=80), nullable=False),
        sa.ForeignKeyConstraint(["group_id"], ["identity_groups.group_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["principal_id"], ["identity_principals.principal_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("group_id", "principal_id"),
    )
    op.create_table(
        "identity_local_credentials",
        sa.Column("principal_id", sa.String(length=64), nullable=False),
        sa.Column("kdf", sa.String(length=16), nullable=False),
        sa.Column("kdf_params", sa.JSON(), nullable=False),
        sa.Column("salt_b64", sa.String(length=64), nullable=False),
        sa.Column("password_hash_b64", sa.String(length=128), nullable=False),
        sa.Column("must_change_password", sa.Boolean(), nullable=False),
        sa.Column("temporary_expires_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("password_set_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("failed_attempts", sa.Integer(), nullable=False),
        sa.Column("locked_until_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_failed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("change_token_hash", sa.String(length=64), nullable=True),
        sa.Column("change_token_expires_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=80), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["principal_id"],
            ["identity_principals.principal_id"],
        ),
        sa.PrimaryKeyConstraint("principal_id"),
    )
    op.create_table(
        "identity_mfa",
        sa.Column("principal_id", sa.String(length=80), nullable=False),
        sa.Column("secret_encrypted", sa.String(length=400), nullable=False),
        sa.Column("confirmed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_step", sa.BigInteger(), nullable=True),
        sa.Column("recovery_code_hashes", sa.JSON(), nullable=True),
        sa.Column("challenge_hash", sa.String(length=64), nullable=True),
        sa.Column("challenge_expires_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("challenge_client_type", sa.String(length=32), nullable=True),
        sa.Column("failed_attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["principal_id"],
            ["identity_principals.principal_id"],
        ),
        sa.PrimaryKeyConstraint("principal_id"),
    )
    op.create_table(
        "ingestion_run_issues",
        sa.Column("issue_id", sa.String(length=64), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("quality_code", sa.String(length=48), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("field", sa.String(length=128), nullable=False),
        sa.Column("observation_reference", sa.String(length=256), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("rule_version", sa.String(length=48), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["ingestion_runs.run_id"],
        ),
        sa.PrimaryKeyConstraint("issue_id"),
    )
    op.create_index(
        "ix_ingestion_run_issues_run",
        "ingestion_run_issues",
        ["run_id", "created_at_utc"],
        unique=False,
    )
    op.create_table(
        "job_records",
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("job_version", sa.String(length=16), server_default="job/v1", nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("principal", sa.String(length=64), nullable=False),
        sa.Column("owner_principal_id", sa.String(length=80), nullable=True),
        sa.Column("scope_refs_json", sa.JSON(), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), server_default="", nullable=False),
        sa.Column("input_hash", sa.String(length=128), server_default="", nullable=False),
        sa.Column("progress", sa.Float(), server_default="0", nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("output_refs_json", sa.JSON(), nullable=False),
        sa.Column("error_code", sa.String(length=64), server_default="", nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("retryable", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("cancellable", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column("provenance_json", sa.JSON(), nullable=False),
        sa.Column("progress_step", sa.Integer(), nullable=True),
        sa.Column("progress_total", sa.Integer(), nullable=True),
        sa.Column("progress_label", sa.String(length=64), nullable=True),
        sa.Column("runner_id", sa.String(length=128), nullable=True),
        sa.Column("heartbeat_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["owner_principal_id"],
            ["identity_principals.principal_id"],
            name="fk_job_owner_identity",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("job_id"),
    )
    op.create_index("ix_job_records_created_at", "job_records", ["created_at_utc"], unique=False)
    op.create_index("ix_job_records_kind", "job_records", ["kind"], unique=False)
    op.create_index(
        op.f("ix_job_records_owner_principal_id"),
        "job_records",
        ["owner_principal_id"],
        unique=False,
    )
    op.create_index("ix_job_records_principal", "job_records", ["principal"], unique=False)
    op.create_index("ix_job_records_status", "job_records", ["status"], unique=False)
    op.create_table(
        "market_event_deliveries",
        sa.Column("consumer", sa.String(length=64), nullable=False),
        sa.Column(
            "event_seq", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=False
        ),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("available_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notified_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=300), nullable=True),
        sa.Column("result_json", sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(["event_seq"], ["market_events.seq"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("consumer", "event_seq"),
    )
    op.create_index(
        "ix_market_event_deliveries_due",
        "market_event_deliveries",
        ["consumer", "status", "available_at_utc"],
        unique=False,
    )
    op.create_table(
        "node_facility_mappings",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("node_id", sa.String(length=64), nullable=False),
        sa.Column("facility_id", sa.String(length=64), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("eligibility", sa.String(length=32), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["facility_id"],
            ["reference_facilities.id"],
        ),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["reference_nodes.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "opportunity_checks",
        sa.Column("opportunity_id", sa.String(length=64), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("result", sa.String(length=16), nullable=False),
        sa.Column("figure", sa.Text(), nullable=False),
        sa.Column("reference", sa.String(length=200), nullable=False),
        sa.ForeignKeyConstraint(
            ["opportunity_id"], ["opportunities.opportunity_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("opportunity_id", "seq"),
    )
    op.create_table(
        "opportunity_dependencies",
        sa.Column("opportunity_id", sa.String(length=64), nullable=False),
        sa.Column("input_key", sa.String(length=160), nullable=False),
        sa.ForeignKeyConstraint(
            ["opportunity_id"], ["opportunities.opportunity_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("opportunity_id", "input_key"),
    )
    op.create_index(
        "ix_opportunity_dependencies_input_key",
        "opportunity_dependencies",
        ["input_key"],
        unique=False,
    )
    op.create_table(
        "opportunity_legs",
        sa.Column("opportunity_id", sa.String(length=64), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("label_key", sa.String(length=64), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("quantity_value", sa.Numeric(precision=28, scale=10), nullable=True),
        sa.Column("quantity_unit", sa.String(length=32), nullable=True),
        sa.Column("rate_value", sa.Numeric(precision=28, scale=10), nullable=True),
        sa.Column("rate_unit", sa.String(length=32), nullable=True),
        sa.Column("fx_value", sa.Numeric(precision=28, scale=10), nullable=True),
        sa.Column("fx_unit", sa.String(length=32), nullable=True),
        sa.Column("contribution_value", sa.Numeric(precision=28, scale=10), nullable=True),
        sa.Column("subtotal_value", sa.Numeric(precision=28, scale=10), nullable=True),
        sa.Column("unit", sa.String(length=32), nullable=True),
        sa.Column("input_class", sa.String(length=16), nullable=True),
        sa.Column("source_family", sa.String(length=64), nullable=True),
        sa.Column("source_ref", sa.String(length=200), nullable=False),
        sa.Column("as_of_utc", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["opportunity_id"], ["opportunities.opportunity_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("opportunity_id", "seq"),
    )
    op.create_table(
        "opportunity_versions",
        sa.Column("opportunity_id", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["opportunity_id"], ["opportunities.opportunity_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("opportunity_id", "version"),
    )
    op.create_table(
        "reference_edges",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("from_node_id", sa.String(length=64), nullable=False),
        sa.Column("to_node_id", sa.String(length=64), nullable=False),
        sa.Column("edge_type", sa.String(length=32), nullable=False),
        sa.Column("length_km", sa.Float(), nullable=True),
        sa.Column("source_system", sa.String(length=64), nullable=True),
        sa.Column("source_dataset", sa.String(length=128), nullable=True),
        sa.Column("source_reference", sa.String(length=256), nullable=True),
        sa.Column("source_record_id", sa.String(length=128), nullable=True),
        sa.Column("data_quality", sa.String(length=32), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["from_node_id"],
            ["reference_nodes.id"],
        ),
        sa.ForeignKeyConstraint(
            ["to_node_id"],
            ["reference_nodes.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "reference_tso_access_points",
        sa.Column("access_id", sa.String(length=128), nullable=False),
        sa.Column("point_id", sa.String(length=64), nullable=True),
        sa.Column("point_key", sa.String(length=64), nullable=False),
        sa.Column("point_name", sa.String(length=256), nullable=False),
        sa.Column("country", sa.String(length=8), nullable=False),
        sa.Column("operator_key", sa.String(length=64), nullable=False),
        sa.Column("operator_name", sa.String(length=256), nullable=False),
        sa.Column("tso_eic_code", sa.String(length=32), nullable=True),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("adjacent_country", sa.String(length=8), nullable=True),
        sa.Column("adjacent_operator_key", sa.String(length=64), nullable=True),
        sa.Column("connected_operators", sa.Text(), nullable=True),
        sa.Column("booking_platform", sa.String(length=128), nullable=True),
        sa.Column("booking_platform_url", sa.Text(), nullable=True),
        sa.Column("annual_contracts_available", sa.Boolean(), nullable=False),
        sa.Column("monthly_contracts_available", sa.Boolean(), nullable=False),
        sa.Column("daily_contracts_available", sa.Boolean(), nullable=False),
        sa.Column("day_ahead_contracts_available", sa.Boolean(), nullable=False),
        sa.Column("is_cam_relevant", sa.Boolean(), nullable=False),
        sa.Column("is_cmp_relevant", sa.Boolean(), nullable=False),
        sa.Column("last_update_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_dataset", sa.String(length=128), nullable=False),
        sa.Column("source_reference", sa.String(length=256), nullable=False),
        sa.Column("source_record_id", sa.String(length=128), nullable=False),
        sa.Column("data_quality", sa.String(length=32), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["point_id"],
            ["reference_nodes.id"],
        ),
        sa.PrimaryKeyConstraint("access_id"),
    )
    op.create_index(
        "ix_reference_tso_access_country_direction",
        "reference_tso_access_points",
        ["country", "direction"],
        unique=False,
    )
    op.create_index(
        "ix_reference_tso_access_operator_direction",
        "reference_tso_access_points",
        ["operator_key", "direction"],
        unique=False,
    )
    op.create_index(
        "ix_reference_tso_access_point_direction",
        "reference_tso_access_points",
        ["point_id", "direction"],
        unique=False,
    )
    op.create_table(
        "source_entity_mappings",
        sa.Column("mapping_id", sa.String(length=128), nullable=False),
        sa.Column("canonical_entity_id", sa.String(length=128), nullable=False),
        sa.Column("source_id", sa.String(length=64), nullable=False),
        sa.Column("source_entity_type", sa.String(length=64), nullable=False),
        sa.Column("source_identifier", sa.String(length=160), nullable=False),
        sa.Column("valid_from_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_to_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("mapping_status", sa.String(length=32), nullable=False),
        sa.Column("confidence", sa.String(length=32), nullable=False),
        sa.Column("evidence", sa.String(length=512), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["canonical_entity_id"],
            ["canonical_entities.canonical_entity_id"],
        ),
        sa.PrimaryKeyConstraint("mapping_id"),
        sa.UniqueConstraint(
            "source_id",
            "source_entity_type",
            "source_identifier",
            "valid_from_utc",
            name="uq_source_entity_mapping_active",
        ),
    )
    op.create_index(
        "ix_source_entity_mappings_canonical",
        "source_entity_mappings",
        ["canonical_entity_id"],
        unique=False,
    )
    op.create_table(
        "storage_inventory_observations",
        sa.Column("observation_id", sa.String(length=128), nullable=False),
        sa.Column("facility_id", sa.String(length=128), nullable=False),
        sa.Column("inventory_mwh", sa.Float(), nullable=False),
        sa.Column("observed_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_start_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_system", sa.String(length=64), nullable=False),
        sa.Column("source_reference", sa.String(length=256), nullable=False),
        sa.Column("research_only", sa.Boolean(), nullable=False),
        sa.Column("human_review_required", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["facility_id"],
            ["storage_facility_masters.facility_id"],
        ),
        sa.PrimaryKeyConstraint("observation_id"),
    )
    op.create_table(
        "topology_market_mappings",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("node_id", sa.String(length=64), nullable=False),
        sa.Column("market_hub_id", sa.String(length=64), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("eligibility", sa.String(length=32), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["market_hub_id"],
            ["reference_market_hubs.id"],
        ),
        sa.ForeignKeyConstraint(
            ["node_id"],
            ["reference_nodes.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "upstream_contract_revisions",
        sa.Column("contract_revision_id", sa.String(length=64), nullable=False),
        sa.Column("contract_id", sa.String(length=128), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("schema_version", sa.String(length=64), nullable=False),
        sa.Column("capture_origin", sa.String(length=32), nullable=False),
        sa.Column("snapshot_json", sa.Text(), nullable=False),
        sa.Column("display_metadata_json", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_by", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["contract_id"],
            ["upstream_resource_contracts.contract_id"],
            name="fk_upstream_contract_revision_contract",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("contract_revision_id"),
        sa.UniqueConstraint(
            "contract_id", "revision_number", name="uq_upstream_contract_revision_number"
        ),
    )
    op.create_index(
        "ix_upstream_contract_revisions_contract",
        "upstream_contract_revisions",
        ["contract_id"],
        unique=False,
    )
    op.create_table(
        "user_sessions",
        sa.Column("session_id", sa.String(length=80), nullable=False),
        sa.Column("principal_id", sa.String(length=64), nullable=False),
        sa.Column("session_token_hash", sa.String(length=80), nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("client_type", sa.String(length=32), nullable=False),
        sa.Column("client_label", sa.String(length=128), nullable=True),
        sa.ForeignKeyConstraint(
            ["principal_id"],
            ["identity_principals.principal_id"],
        ),
        sa.PrimaryKeyConstraint("session_id"),
    )
    op.create_index("ix_user_sessions_expiry", "user_sessions", ["expires_at_utc"], unique=False)
    op.create_index(
        "ix_user_sessions_principal",
        "user_sessions",
        ["principal_id", "revoked_at_utc"],
        unique=False,
    )
    op.create_index("uq_user_sessions_token", "user_sessions", ["session_token_hash"], unique=True)
    op.create_table(
        "valuation_snapshot_inputs",
        sa.Column("snapshot_id", sa.String(length=64), nullable=False),
        sa.Column("input_key", sa.String(length=160), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("input_class", sa.String(length=16), nullable=False),
        sa.Column("value_text", sa.String(length=48), nullable=True),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=True),
        sa.Column("as_of_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_family", sa.String(length=64), nullable=True),
        sa.Column("source_ref", sa.String(length=200), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("detail_json", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["snapshot_id"], ["valuation_snapshots.snapshot_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("snapshot_id", "input_key"),
    )
    op.create_table(
        "assumption_values",
        sa.Column("version_id", sa.String(length=64), nullable=False),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", sa.Numeric(precision=28, scale=10), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=True),
        sa.Column("range_low", sa.Numeric(precision=28, scale=10), nullable=True),
        sa.Column("range_high", sa.Numeric(precision=28, scale=10), nullable=True),
        sa.Column("note", sa.String(length=400), nullable=False),
        sa.ForeignKeyConstraint(
            ["version_id"], ["assumption_set_versions.version_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("version_id", "key"),
    )
    op.create_table(
        "functional_runs",
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("owner_id", sa.String(length=80), nullable=False),
        sa.Column("job_id", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("idempotency_key", sa.String(length=80), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("manifest", sa.JSON(), nullable=False),
        sa.Column("inputs", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("source_scopes", sa.JSON(), nullable=False),
        sa.Column("deadline_seconds", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["job_records.job_id"],
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["identity_principals.principal_id"],
        ),
        sa.PrimaryKeyConstraint("run_id"),
        sa.UniqueConstraint("job_id"),
        sa.UniqueConstraint("owner_id", "idempotency_key", name="uq_functional_owner_key"),
    )
    op.create_index(
        op.f("ix_functional_runs_owner_id"), "functional_runs", ["owner_id"], unique=False
    )
    op.create_table(
        "functional_dependencies",
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("reference", sa.String(length=256), nullable=False),
        sa.Column("version_hash", sa.String(length=128), nullable=False),
        sa.Column("latest_hash", sa.String(length=128), nullable=False),
        sa.Column("stale", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["functional_runs.run_id"],
        ),
        sa.PrimaryKeyConstraint("run_id", "reference"),
    )
    op.create_index(
        op.f("ix_functional_dependencies_reference"),
        "functional_dependencies",
        ["reference"],
        unique=False,
    )
    op.create_table(
        "functional_models",
        sa.Column("model_id", sa.String(length=64), nullable=False),
        sa.Column("owner_id", sa.String(length=80), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("target", sa.String(length=80), nullable=False),
        sa.Column("version_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("review", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["identity_principals.principal_id"],
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["functional_runs.run_id"],
        ),
        sa.PrimaryKeyConstraint("model_id"),
        sa.UniqueConstraint(
            "owner_id", "target", "version_hash", name="uq_functional_model_version"
        ),
    )
    op.create_index(
        op.f("ix_functional_models_owner_id"), "functional_models", ["owner_id"], unique=False
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute(_GUARD_FUNCTION)
        for table in _APPEND_ONLY_TABLES:
            op.execute(
                f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                "FOR EACH ROW EXECUTE FUNCTION eurogas_audit_guard()"
            )
        op.execute(
            f"ALTER TABLE market_events ALTER COLUMN writer_txid SET DEFAULT {_WRITER_TXID_DEFAULT}"
        )
    _timescale()


def _timescale() -> None:
    """Convert the time-series tables to hypertables when the operator asked for it."""

    from eurogas_nexus.db.timescale import apply, mode_from_env

    mode = mode_from_env()
    if mode == "off":
        return
    try:
        offline = context.is_offline_mode()
    except Exception:  # noqa: BLE001 - outside an Alembic run (tests drive op directly)
        offline = False
    if offline:
        # Offline SQL cannot read the catalogue the decision rests on.
        return
    apply(op.get_bind(), mode=mode)


def downgrade() -> None:
    migration = op.get_context()
    if migration.as_sql:
        # Offline there is no database to count rows in: the guard runs when the downgrade is
        # applied to a live database.
        migration.impl.static_output(
            "-- 0001_v1_0_baseline: the downgrade refuses on a live database while any table "
            "holds a row; this offline script cannot check that."
        )
    else:
        refusal = _refusal(op.get_bind())
        if refusal:
            raise RuntimeError(refusal)
    if op.get_bind().dialect.name == "postgresql":
        for table in _APPEND_ONLY_TABLES:
            op.execute(f"DROP TRIGGER IF EXISTS {table}_append_only ON {table}")
        op.execute("DROP FUNCTION IF EXISTS eurogas_audit_guard()")
    op.drop_index(op.f("ix_functional_models_owner_id"), table_name="functional_models")
    op.drop_table("functional_models")
    op.drop_index(
        op.f("ix_functional_dependencies_reference"), table_name="functional_dependencies"
    )
    op.drop_table("functional_dependencies")
    op.drop_index(op.f("ix_functional_runs_owner_id"), table_name="functional_runs")
    op.drop_table("functional_runs")
    op.drop_table("assumption_values")
    op.drop_table("valuation_snapshot_inputs")
    op.drop_index("uq_user_sessions_token", table_name="user_sessions")
    op.drop_index("ix_user_sessions_principal", table_name="user_sessions")
    op.drop_index("ix_user_sessions_expiry", table_name="user_sessions")
    op.drop_table("user_sessions")
    op.drop_index(
        "ix_upstream_contract_revisions_contract", table_name="upstream_contract_revisions"
    )
    op.drop_table("upstream_contract_revisions")
    op.drop_table("topology_market_mappings")
    op.drop_table("storage_inventory_observations")
    op.drop_index("ix_source_entity_mappings_canonical", table_name="source_entity_mappings")
    op.drop_table("source_entity_mappings")
    op.drop_index(
        "ix_reference_tso_access_point_direction", table_name="reference_tso_access_points"
    )
    op.drop_index(
        "ix_reference_tso_access_operator_direction", table_name="reference_tso_access_points"
    )
    op.drop_index(
        "ix_reference_tso_access_country_direction", table_name="reference_tso_access_points"
    )
    op.drop_table("reference_tso_access_points")
    op.drop_table("reference_edges")
    op.drop_table("opportunity_versions")
    op.drop_table("opportunity_legs")
    op.drop_index("ix_opportunity_dependencies_input_key", table_name="opportunity_dependencies")
    op.drop_table("opportunity_dependencies")
    op.drop_table("opportunity_checks")
    op.drop_table("node_facility_mappings")
    op.drop_index("ix_market_event_deliveries_due", table_name="market_event_deliveries")
    op.drop_table("market_event_deliveries")
    op.drop_index("ix_job_records_status", table_name="job_records")
    op.drop_index("ix_job_records_principal", table_name="job_records")
    op.drop_index(op.f("ix_job_records_owner_principal_id"), table_name="job_records")
    op.drop_index("ix_job_records_kind", table_name="job_records")
    op.drop_index("ix_job_records_created_at", table_name="job_records")
    op.drop_table("job_records")
    op.drop_index("ix_ingestion_run_issues_run", table_name="ingestion_run_issues")
    op.drop_table("ingestion_run_issues")
    op.drop_table("identity_mfa")
    op.drop_table("identity_local_credentials")
    op.drop_table("identity_group_members")
    op.drop_index("ix_identity_external_ids_principal", table_name="identity_external_ids")
    op.drop_index("ix_identity_external_ids_email", table_name="identity_external_ids")
    op.drop_table("identity_external_ids")
    op.drop_index("ix_identity_api_keys_principal", table_name="identity_api_keys")
    op.drop_table("identity_api_keys")
    op.drop_index("ix_decision_case_records_recorded_at", table_name="decision_case_records")
    op.drop_index("ix_decision_case_records_case_id", table_name="decision_case_records")
    op.drop_table("decision_case_records")
    op.drop_index("ix_dataset_snapshot_deps_snapshot", table_name="dataset_snapshot_dependencies")
    op.drop_table("dataset_snapshot_dependencies")
    op.drop_index("ix_dataset_build_issues_snapshot", table_name="dataset_build_issues")
    op.drop_table("dataset_build_issues")
    op.drop_index("ix_dataset_artifacts_snapshot", table_name="dataset_artifacts")
    op.drop_table("dataset_artifacts")
    op.drop_table("assumption_set_versions")
    op.drop_index("ix_agent_tool_invocations_run", table_name="agent_tool_invocations")
    op.drop_index("ix_agent_tool_invocations_capability", table_name="agent_tool_invocations")
    op.drop_table("agent_tool_invocations")
    op.drop_index("ix_agent_review_packs_run", table_name="agent_review_packs")
    op.drop_table("agent_review_packs")
    op.drop_table("agent_research_plans")
    op.drop_index("ix_agent_research_findings_plan", table_name="agent_research_findings")
    op.drop_table("agent_research_findings")
    op.drop_table("agent_research_budgets")
    op.drop_index("ix_agent_challenge_reports_version", table_name="agent_challenge_reports")
    op.drop_table("agent_challenge_reports")
    op.drop_table("watched_publications")
    op.drop_table("valuation_snapshots")
    op.drop_index(
        op.f("ix_upstream_resource_contracts_master_contract_id"),
        table_name="upstream_resource_contracts",
    )
    op.drop_table("upstream_resource_contracts")
    op.drop_index("ix_tso_tariffs_prod_firm_eff", table_name="tso_tariffs")
    op.drop_index("ix_tso_tariffs_point_dir_prod", table_name="tso_tariffs")
    op.drop_table("tso_tariffs")
    op.drop_table("tso_tariff_publications")
    op.drop_index("ix_tso_tariff_entry_leg", table_name="tso_tariff_entry")
    op.drop_table("tso_tariff_entry")
    op.drop_table("trading_books")
    op.drop_table("trader_mandates")
    op.drop_index("ix_tariff_versions_recorded", table_name="tariff_versions")
    op.drop_index("ix_tariff_versions_facility", table_name="tariff_versions")
    op.drop_index("ix_tariff_versions_current", table_name="tariff_versions")
    op.drop_table("tariff_versions")
    op.drop_table("target_definitions")
    op.drop_table("support_reports")
    op.drop_index("ix_storage_observations_source_observed", table_name="storage_observations")
    op.drop_index("ix_storage_observations_facility_period", table_name="storage_observations")
    op.drop_index("ix_storage_obs_country_period", table_name="storage_observations")
    op.drop_table("storage_observations")
    op.drop_table("storage_facility_masters")
    op.drop_index("ix_source_runtime_freshness", table_name="source_runtime_states")
    op.drop_index("ix_source_runtime_enabled_next", table_name="source_runtime_states")
    op.drop_index("ix_source_runtime_circuit", table_name="source_runtime_states")
    op.drop_table("source_runtime_states")
    op.drop_table("series_definitions")
    op.drop_index(
        "ix_screen_order_observations_venue_hub_product", table_name="screen_order_observations"
    )
    op.drop_index(
        "ix_screen_order_observations_observed_at", table_name="screen_order_observations"
    )
    op.drop_table("screen_order_observations")
    op.drop_table("route_candidates")
    op.drop_table("review_decisions")
    op.drop_index("ix_retention_runs_started", table_name="retention_runs")
    op.drop_table("retention_runs")
    op.drop_table("retention_policies")
    op.drop_index("ix_retention_archives_class_range", table_name="retention_archives")
    op.drop_table("retention_archives")
    op.drop_table("resampling_policies")
    op.drop_index("ix_remit_umm_messages_message_version", table_name="remit_umm_messages")
    op.drop_index("ix_remit_umm_messages_event_stop", table_name="remit_umm_messages")
    op.drop_table("remit_umm_messages")
    op.drop_index("ix_regas_slots_terminal", table_name="regas_slots")
    op.drop_table("regas_slots")
    op.drop_index("ix_regas_auction_snapshots_case", table_name="regas_auction_snapshots")
    op.drop_index(op.f("ix_regas_auction_snapshots_book_id"), table_name="regas_auction_snapshots")
    op.drop_table("regas_auction_snapshots")
    op.drop_index("ix_regas_auction_cases_state", table_name="regas_auction_cases")
    op.drop_index(op.f("ix_regas_auction_cases_book_id"), table_name="regas_auction_cases")
    op.drop_table("regas_auction_cases")
    op.drop_index("ix_reference_nodes_source_record", table_name="reference_nodes")
    op.drop_index("ix_reference_nodes_country_type", table_name="reference_nodes")
    op.drop_table("reference_nodes")
    op.drop_index("ix_reference_hubs_source_record", table_name="reference_market_hubs")
    op.drop_table("reference_market_hubs")
    op.drop_index("ix_reference_facilities_source_record", table_name="reference_facilities")
    op.drop_table("reference_facilities")
    op.drop_index("ix_raw_payload_contents_offload", table_name="raw_payload_contents")
    op.drop_table("raw_payload_contents")
    op.drop_table("raw_payload_archives")
    op.drop_table("publisher_consent_states")
    op.drop_table("provider_credentials")
    op.drop_table("provider_certifications")
    op.drop_index("ix_privileged_changes_state", table_name="privileged_changes")
    op.drop_table("privileged_changes")
    op.drop_table("principal_preferences")
    op.drop_index("ix_power_observations_zone_metric_period", table_name="power_observations")
    op.drop_table("power_observations")
    op.drop_index("ix_portfolio_pnl_snapshots_portfolio_time", table_name="portfolio_pnl_snapshots")
    op.drop_table("portfolio_pnl_snapshots")
    op.drop_index("ix_pipeline_supplies_book", table_name="pipeline_supplies")
    op.drop_table("pipeline_supplies")
    op.drop_index("ux_pipeline_outage_links_supply_message", table_name="pipeline_outage_links")
    op.drop_index("ix_pipeline_outage_links_book", table_name="pipeline_outage_links")
    op.drop_table("pipeline_outage_links")
    op.drop_table("organisation_settings")
    op.drop_index("ix_option_settlements_hub_day", table_name="option_settlements")
    op.drop_table("option_settlements")
    op.drop_table("optimization_runs")
    op.drop_index("ix_opportunity_user_states_key", table_name="opportunity_user_states")
    op.drop_table("opportunity_user_states")
    op.drop_table("opportunity_settings")
    op.drop_table("opportunity_pending_inputs")
    op.drop_index("ix_opportunity_evaluations_started", table_name="opportunity_evaluations")
    op.drop_table("opportunity_evaluations")
    op.drop_index("ix_opportunities_state_lane", table_name="opportunities")
    op.drop_index("ix_opportunities_expires", table_name="opportunities")
    op.drop_table("opportunities")
    op.drop_index("ix_oidc_auth_states_expiry", table_name="oidc_authorization_states")
    op.drop_table("oidc_authorization_states")
    op.drop_index(
        "ix_observation_temporal_metadata_table", table_name="observation_temporal_metadata"
    )
    op.drop_table("observation_temporal_metadata")
    op.drop_index("ix_observation_revisions_recorded", table_name="observation_revisions")
    op.drop_index("ix_observation_revisions_observation", table_name="observation_revisions")
    op.drop_table("observation_revisions")
    op.drop_table("notification_outbox")
    op.drop_table("notification_deliveries")
    op.drop_table("notification_channels")
    op.drop_table("nomination_window_masters")
    op.drop_table("news_source_polls")
    op.drop_index("ix_news_items_source", table_name="news_items")
    op.drop_index("ix_news_items_published", table_name="news_items")
    op.drop_index("ix_news_items_linked_event", table_name="news_items")
    op.drop_table("news_items")
    op.drop_index(
        "ix_national_gas_actual_demand_series_gas_day", table_name="national_gas_actual_demand"
    )
    op.drop_index(
        "ix_national_gas_actual_demand_published_utc", table_name="national_gas_actual_demand"
    )
    op.drop_table("national_gas_actual_demand")
    op.drop_index("ix_monitoring_alerts_status_time", table_name="monitoring_alerts")
    op.drop_index("ix_monitoring_alerts_category_severity", table_name="monitoring_alerts")
    op.drop_table("monitoring_alerts")
    op.drop_table("monitoring_alert_reader_state")
    op.drop_index("ix_market_trades_traded_at", table_name="market_trades")
    op.drop_index("ix_market_trades_lookup", table_name="market_trades")
    op.drop_table("market_trades")
    op.drop_index("ix_market_reports_kind_created", table_name="market_reports")
    op.drop_index("ix_market_reports_generated_by", table_name="market_reports")
    op.drop_table("market_reports")
    op.drop_index("ix_market_quotes_source_inst_obs", table_name="market_quotes")
    op.drop_index(
        "ix_market_quotes_observed_brin", table_name="market_quotes", postgresql_using="brin"
    )
    op.drop_index("ix_market_quotes_observed_at", table_name="market_quotes")
    op.drop_index("ix_market_quotes_lookup", table_name="market_quotes")
    op.drop_table("market_quotes")
    op.drop_index("ix_market_observations_source_time", table_name="market_observations")
    op.drop_index("ix_market_observations_observed_venue_product", table_name="market_observations")
    op.drop_index("ix_market_obs_source_unit_obs_at", table_name="market_observations")
    op.drop_table("market_observations")
    op.drop_index("ix_market_events_subject", table_name="market_events")
    op.drop_index("ix_market_events_source", table_name="market_events")
    op.drop_index("ix_market_events_feed", table_name="market_events")
    op.drop_table("market_events")
    op.drop_index(op.f("ix_market_data_licences_source_family"), table_name="market_data_licences")
    op.drop_table("market_data_licences")
    op.drop_table("lng_voyage_terms")
    op.drop_table("lng_terminal_terms")
    op.drop_index("ix_lng_terminal_tariff_terminal", table_name="lng_terminal_tariff")
    op.drop_index("ix_lng_terminal_tariff_source", table_name="lng_terminal_tariff")
    op.drop_table("lng_terminal_tariff")
    op.drop_table("lng_terminal_operator_terms")
    op.drop_table("lng_terminal_berth_rules")
    op.drop_table("lng_slot_terms")
    op.drop_index("ix_lng_observations_terminal_period", table_name="lng_observations")
    op.drop_index("ix_lng_observations_source_observed", table_name="lng_observations")
    op.drop_table("lng_observations")
    op.drop_index("ix_lng_disruption_runs_book", table_name="lng_disruption_runs")
    op.drop_table("lng_disruption_runs")
    op.drop_index("ix_lng_disruption_decisions_cargo", table_name="lng_disruption_decisions")
    op.drop_table("lng_disruption_decisions")
    op.drop_index("ix_lng_delivery_obligations_book", table_name="lng_delivery_obligations")
    op.drop_table("lng_delivery_obligations")
    op.drop_index("ix_lng_cargoes_eta", table_name="lng_cargoes")
    op.drop_table("lng_cargoes")
    op.drop_index("ix_lng_cargo_hedges_cargo", table_name="lng_cargo_hedges")
    op.drop_table("lng_cargo_hedges")
    op.drop_index("ix_lng_capacity_offers_terminal", table_name="lng_capacity_offers")
    op.drop_table("lng_capacity_offers")
    op.drop_index("ix_lng_berth_calls_terminal", table_name="lng_berth_calls")
    op.drop_table("lng_berth_calls")
    op.drop_table("live_market_marks")
    op.drop_index("ix_licensed_data_use_family_day", table_name="licensed_data_use")
    op.drop_table("licensed_data_use")
    op.drop_index("ix_intraday_opportunities_status_time", table_name="intraday_opportunities")
    op.drop_index("ix_intraday_opportunities_route_product", table_name="intraday_opportunities")
    op.drop_table("intraday_opportunities")
    op.drop_table("interest_rate_observations")
    op.drop_table("installation_setup")
    op.drop_index(
        "uq_ingestion_runs_scheduled_source",
        table_name="ingestion_runs",
        postgresql_where=sa.text("trigger_type = 'SCHEDULED'"),
    )
    op.drop_index("ix_ingestion_runs_status_scheduled", table_name="ingestion_runs")
    op.drop_index("ix_ingestion_runs_source_started", table_name="ingestion_runs")
    op.drop_table("ingestion_runs")
    op.drop_index("ix_identity_principals_role_status", table_name="identity_principals")
    op.drop_table("identity_principals")
    op.drop_table("identity_groups")
    op.drop_table("hedge_approvals")
    op.drop_table("glossary_terms")
    op.drop_table("generated_reports")
    op.drop_index("ix_gassco_exit_nominations_gas_day_point", table_name="gassco_exit_nominations")
    op.drop_table("gassco_exit_nominations")
    op.drop_index("ix_gas_day_schedule_day_hub", table_name="gas_day_schedule_lines")
    op.drop_table("gas_day_schedule_lines")
    op.drop_index("ix_gas_day_nomination_events_day_ref", table_name="gas_day_nomination_events")
    op.drop_table("gas_day_nomination_events")
    op.drop_index("ix_gas_day_delegations_span", table_name="gas_day_delegations")
    op.drop_table("gas_day_delegations")
    op.drop_index("ix_fx_observations_pair_value_date", table_name="fx_observations")
    op.drop_table("fx_observations")
    op.drop_index("ix_freight_route_route", table_name="freight_route")
    op.drop_table("freight_route")
    op.drop_index("ix_forecast_observations_series_issued", table_name="forecast_observations")
    op.drop_table("forecast_observations")
    op.drop_index("ix_flow_observations_source_observed", table_name="flow_observations")
    op.drop_index("ix_flow_observations_point_period", table_name="flow_observations")
    op.drop_index("ix_flow_obs_source_period", table_name="flow_observations")
    op.drop_table("flow_observations")
    op.drop_index("ix_firm_marks_hub_period", table_name="firm_marks")
    op.drop_table("firm_marks")
    op.drop_table("feature_definitions")
    op.drop_index("ix_etrm_bookings_venue_ref", table_name="etrm_bookings")
    op.drop_index("ix_etrm_bookings_external", table_name="etrm_bookings")
    op.drop_index("ix_etrm_bookings_day", table_name="etrm_bookings")
    op.drop_table("etrm_bookings")
    op.drop_index("ix_erp_references_system_kind", table_name="erp_references")
    op.drop_index("ix_erp_references_counterparty", table_name="erp_references")
    op.drop_table("erp_references")
    op.drop_table("entitlement_decisions")
    op.drop_index("ix_decision_cases_updated_at", table_name="decision_cases")
    op.drop_index("ix_decision_cases_status", table_name="decision_cases")
    op.drop_index("ix_decision_cases_gas_day", table_name="decision_cases")
    op.drop_index("ix_decision_cases_created_by", table_name="decision_cases")
    op.drop_table("decision_cases")
    op.drop_index("ix_deal_position_kinds_key", table_name="deal_position_kinds")
    op.drop_table("deal_position_kinds")
    op.drop_index(op.f("ix_deal_import_problems_file_id"), table_name="deal_import_problems")
    op.drop_index("ix_deal_import_problems_day", table_name="deal_import_problems")
    op.drop_table("deal_import_problems")
    op.drop_table("deal_import_files")
    op.drop_index("ix_deal_day_closes_day", table_name="deal_day_closes")
    op.drop_table("deal_day_closes")
    op.drop_table("dataset_specs")
    op.drop_index("ix_dataset_snapshots_spec", table_name="dataset_snapshots")
    op.drop_table("dataset_snapshots")
    op.drop_table("data_operations_heartbeat")
    op.drop_index(op.f("ix_daily_packs_notification_id"), table_name="daily_packs")
    op.drop_table("daily_packs")
    op.drop_table("credit_lines")
    op.drop_index("ix_cost_observations_scope_window", table_name="cost_observations")
    op.drop_table("cost_observations")
    op.drop_index("ix_contract_terms_contract", table_name="contract_terms")
    op.drop_table("contract_terms")
    op.drop_index("ix_contract_documents_contract", table_name="contract_documents")
    op.drop_table("contract_documents")
    op.drop_table("contract_daily_deliveries")
    op.drop_index("ix_company_tso_access_lookup", table_name="company_tso_access")
    op.drop_table("company_tso_access")
    op.drop_index("ix_change_requests_state", table_name="change_requests")
    op.drop_index("ix_change_requests_resource", table_name="change_requests")
    op.drop_table("change_requests")
    op.drop_index("ix_captured_deals_key", table_name="captured_deals")
    op.drop_index("ix_captured_deals_day", table_name="captured_deals")
    op.drop_table("captured_deals")
    op.drop_table("capacity_profiles")
    op.drop_index("ix_capacity_observations_type_period", table_name="capacity_observations")
    op.drop_index("ix_capacity_observations_source_observed", table_name="capacity_observations")
    op.drop_index("ix_capacity_observations_point_period", table_name="capacity_observations")
    op.drop_table("capacity_observations")
    op.drop_index("ix_capacity_notices_publisher", table_name="capacity_notices")
    op.drop_index("ix_capacity_notices_opens", table_name="capacity_notices")
    op.drop_table("capacity_notices")
    op.drop_index("ix_capacity_bookings_facility", table_name="capacity_bookings")
    op.drop_index("ix_capacity_bookings_contract", table_name="capacity_bookings")
    op.drop_index("ix_capacity_bookings_book", table_name="capacity_bookings")
    op.drop_table("capacity_bookings")
    op.drop_table("canonical_entities")
    op.drop_index("ix_benchmark_methodology_series", table_name="benchmark_methodology_versions")
    op.drop_table("benchmark_methodology_versions")
    op.drop_index("ix_beach_daily_quantities_day", table_name="beach_daily_quantities")
    op.drop_table("beach_daily_quantities")
    op.drop_index("ix_beach_benchmark_values_period", table_name="beach_benchmark_values")
    op.drop_table("beach_benchmark_values")
    op.drop_index("ix_audit_events_ts_id", table_name="audit_events")
    op.drop_index("ix_audit_events_event_type", table_name="audit_events")
    op.drop_index("ix_audit_events_event_ts_utc", table_name="audit_events")
    op.drop_index("ix_audit_events_actor_action", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_table("audit_chain_anchors")
    op.drop_table("audit_chain")
    op.drop_table("assumption_sets")
    op.drop_index("ix_analysis_snapshots_gas_day", table_name="analysis_snapshots")
    op.drop_index("ix_analysis_snapshots_created_by", table_name="analysis_snapshots")
    op.drop_index("ix_analysis_snapshots_created_at", table_name="analysis_snapshots")
    op.drop_table("analysis_snapshots")
    op.drop_table("analysis_runs")
    op.drop_index("ix_ai_call_records_created_feature", table_name="ai_call_records")
    op.drop_table("ai_call_records")
    op.drop_index("ix_agent_runs_status", table_name="agent_runs")
    op.drop_index("ix_agent_runs_principal_created", table_name="agent_runs")
    op.drop_table("agent_runs")


def _refusal(bind: sa.engine.Connection) -> str | None:
    """Why the downgrade must not run on this database, or None."""

    held = sorted(
        table
        for table in _TABLES
        if bind.execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first() is not None
    )
    if not held:
        return None
    return (
        "The v1.0 baseline downgrade drops every table, and these hold rows: "
        + ", ".join(held)
        + ". Restore the pre-upgrade backup instead."
    )
