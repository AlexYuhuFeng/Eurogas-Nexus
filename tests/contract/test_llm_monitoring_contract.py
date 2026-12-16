"""Contract checks for the visible LLM monitoring increment."""

from pathlib import Path

from eurogas_nexus.db.registry import list_required_tables

ROOT = Path(__file__).resolve().parents[2]


def test_monitoring_migration_and_registry_are_aligned() -> None:
    migration = (
        ROOT / "alembic" / "versions" / "0001_v1_0_baseline.py"
    ).read_text(encoding="utf-8")
    assert '"monitoring_alerts"' in migration
    assert "monitoring_alerts" in list_required_tables()


def test_web_and_runtime_surface_monitoring_without_client_db_access() -> None:
    topbar = (ROOT / "clients" / "web" / "src" / "components" / "AlertCenter.tsx").read_text(
        encoding="utf-8"
    )
    client = (ROOT / "clients" / "web" / "src" / "api" / "client.ts").read_text(
        encoding="utf-8"
    )
    compose = (ROOT / "deploy" / "runtime" / "compose.yaml").read_text(
        encoding="utf-8"
    )

    assert "/monitoring/alerts" in client
    # The alert surface still offers the live AI interaction, now as the canonical `ask`
    # action (Architecture V2 Wave 7 convergence) rather than a provider-branded button,
    # and it still runs it through the API client: no database access in the Web client.
    assert 't("experience.ai.ask")' in topbar
    assert "onAnalyze" in topbar
    assert "monitoring-worker:" in compose
    assert "RUNTIME_STORE_DATABASE_URL" not in topbar
    assert "sqlalchemy" not in topbar.lower()
