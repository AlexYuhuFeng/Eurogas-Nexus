"""Migration 0106 on SQLite: the methodology versions table, both ways, matching the model."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"


def test_chain_up_down_and_model_match():
    from eurogas_nexus.db.models import BenchmarkMethodologyRecord

    spec = importlib.util.spec_from_file_location(
        "tests.migration_0106", VERSIONS / "0106_benchmark_methodology.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.down_revision == "0105_beach_delivery"
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    with engine.begin() as connection:
        module.op = Operations(MigrationContext.configure(connection=connection))
        module.upgrade()
        columns = {c["name"] for c in inspect(connection).get_columns(
            "benchmark_methodology_versions")}
        assert columns == set(BenchmarkMethodologyRecord.__table__.columns.keys())
        connection.execute(text(
            "INSERT INTO benchmark_methodology_versions (row_id, series, version, body_json, "
            "effective_from, recorded_by, recorded_at_utc) VALUES ('r1', 'NBP_DA', 2, '{}', "
            "'2026-10-01', 'trader', '2026-10-01 06:00:00')"
        ))
        refusal = module._refusal(connection)
        assert refusal is not None and "1 in benchmark_methodology_versions" in refusal
        connection.execute(text("DELETE FROM benchmark_methodology_versions"))
        module.downgrade()
        assert inspect(connection).get_table_names() == []
