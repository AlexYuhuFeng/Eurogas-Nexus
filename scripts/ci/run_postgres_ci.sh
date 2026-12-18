#!/usr/bin/env bash
# PostgreSQL CI: apply migrations, verify the required-table contract, and
# smoke-test DB-backed API reads against a real PostgreSQL instance.
# Requires RUNTIME_STORE_DATABASE_URL pointing at a reachable PostgreSQL.
set -euo pipefail

alembic upgrade head

python - <<'PY'
import os

from sqlalchemy import create_engine

from eurogas_nexus.db.registry import list_missing_required_tables

url = os.environ["RUNTIME_STORE_DATABASE_URL"]
engine = create_engine(url)

missing = list_missing_required_tables(engine)
if missing:
    raise SystemExit(f"missing required tables after upgrade: {sorted(missing)}")
print("postgres schema ok: all required tables present")

from fastapi.testclient import TestClient  # noqa: E402

from apps.api.main import app  # noqa: E402

# Owner decision D1: every profile identifies its callers, so this smoke presents the deployment
# token - the documented SDK/CLI caller - exactly as the SDK and the CLI do. Without one it would
# measure a fail-closed 503 instead of the read it exists to check.
token = os.environ.get("EUROGAS_NEXUS_PUBLIC_API_TOKEN", "").strip()
if not token:
    raise SystemExit(
        "EUROGAS_NEXUS_PUBLIC_API_TOKEN must be configured: the API identifies its callers in "
        "every profile now, so an uncredentialed smoke asserts nothing about the database."
    )

client = TestClient(app, headers={"X-Eurogas-Api-Key": token})
response = client.get("/api/route-cost/tso-tariffs")
assert response.status_code == 200, response.text
meta = response.json()["meta"]
assert meta["source_references"] == ["runtime-postgresql"], meta
print("db-backed api smoke ok: tso-tariffs served from runtime-postgresql")

# The refusal the posture guarantees, asserted where a real deployment would see it: no credential,
# no read.
anonymous = TestClient(app)
refused = anonymous.get("/api/route-cost/tso-tariffs")
assert refused.status_code in {401, 403, 503}, refused.status_code
print("db-backed api smoke ok: an uncredentialed caller is refused")

# Aggregating reads that group by gas day in SQL: PostgreSQL rejects what SQLite accepts.
for path in ("/api/market/nwe-balance?days=3", "/api/market/gas-for-power?zone=DE_LU&days=3"):
    aggregated = client.get(path)
    assert aggregated.status_code == 200, (path, aggregated.text)
print("db-backed api smoke ok: balance and gas-for-power aggregate on PostgreSQL")
PY

# SQLite fixtures do not prove PostgreSQL behaviour. The two schema modules below own
# native PostgreSQL upgrade/downgrade cases that are optional elsewhere, so bind the
# runtime database to this pytest command and run them here instead of letting them skip.
EUROGAS_NEXUS_ACK_INTEGRATION_TEST=1 \
EUROGAS_NEXUS_CONTRACT_REVISION_INTEGRATION_TEST=1 \
EUROGAS_NEXUS_PAYMENT_TERMS_INTEGRATION_TEST=1 \
EUROGAS_NEXUS_TEST_POSTGRES_URL="$RUNTIME_STORE_DATABASE_URL" \
EUROGAS_NEXUS_SCRATCH_PG_URL="$RUNTIME_STORE_DATABASE_URL" \
python -m pytest -q \
  tests/integration/test_postgres_backed_smoke.py \
  tests/integration/test_background_jobs_postgres.py \
  tests/integration/test_functional_runs_postgres.py \
  tests/integration/test_monitoring_acknowledgement_postgres.py \
  tests/integration/test_research_entitlement_postgres.py \
  tests/integration/test_contract_revision_capture_postgres.py \
  tests/integration/test_contract_payment_terms_acceptance_postgres.py \
  tests/db/test_demand_rest_schema.py \
  tests/db/test_entsog_native_rate_schema.py \
  tests/integration/test_entsog_bounded_persistence_postgres.py \
  tests/integration/test_eex_ngp_receipt_postgres.py \
  tests/integration/test_demand_target_reads_postgres.py \
  tests/integration/test_demand_target_reads_no_autoflush_postgres.py \
  tests/integration/test_weather_demand_runtime_postgres.py \
  tests/integration/test_weather_demand_operator_postgres.py \
  tests/integration/test_weather_demand_prediction_runtime_postgres.py \
  tests/integration/test_weather_archive_persistence_postgres.py \
  tests/integration/test_schema_matches_models_postgres.py \
  tests/integration/test_gas_day_record_concurrency_postgres.py \
  tests/integration/test_regas_case_concurrency_postgres.py \
  tests/integration/test_demo_seed_postgres.py \
  tests/integration/test_demo_seed_clear_postgres.py \
  tests/integration/test_demo_housekeeping_postgres.py \
  tests/integration/test_database_upgrade_postgres.py \
  tests/integration/test_upgrade_with_roles_postgres.py \
  tests/integration/test_scheduler_lease_postgres.py \
  tests/integration/test_whole_book_replan_postgres.py \
  tests/integration/test_db_timeouts_postgres.py \
  tests/integration/test_capacity_power_revisions_postgres.py \
  tests/integration/test_change_feed_postgres.py \
  tests/integration/test_curve_close_rows.py \
  tests/integration/test_daily_closes_entitlement_pushdown.py \
  tests/integration/test_dataops_postgres_backed.py \
  tests/integration/test_enterprise_identity_postgres.py \
  tests/integration/test_gas_day_reconciliation_postgres.py \
  tests/integration/test_gie_revision_safe_persistence_postgres.py \
  tests/integration/test_identity_freshness_postgres.py \
  tests/integration/test_lng_cargo_change_postgres.py \
  tests/integration/test_lng_disruption_postgres.py \
  tests/integration/test_maker_checker_postgres.py \
  tests/integration/test_market_event_outbox_postgres.py \
  tests/integration/test_market_normalized_entitlement_postgres.py \
  tests/integration/test_market_reports_postgres.py \
  tests/integration/test_national_gas_supply_revisions_postgres.py \
  tests/integration/test_news_postgres.py \
  tests/integration/test_outage_identity_postgres.py \
  tests/integration/test_public_ingestion_upsert_postgres.py \
  tests/integration/test_tariff_book_postgres.py \
  tests/integration/test_timescale_optional_postgres.py \
  tests/unit/test_postgres_native_schema_pipeline.py \
  tests/unit/test_retention_policy.py
