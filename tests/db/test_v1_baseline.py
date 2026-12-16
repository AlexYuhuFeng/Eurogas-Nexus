"""The v1.0 baseline creates exactly what ``Base.metadata`` declares, and it is the only root.

Before general availability revisions 0001..0114 were squashed into ``0001_v1_0_baseline``
(owner, 2026-12-16). Its PostgreSQL parity is checked against a migrated database in
``tests/integration/test_schema_matches_models_postgres.py``; here SQLite, without a server:
the baseline's DDL equals ``create_all``'s, table by table and index by index.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

import eurogas_nexus.db.models  # noqa: F401 - registers every model
from alembic import command
from eurogas_nexus.application.database_upgrade import alembic_config
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.migration_rules import BASELINE_REVISION

VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"


def _objects(path: Path) -> dict[tuple[str, str], object]:
    """Every table (its column and constraint lines, in any order) and index of a database."""

    rows = sqlite3.connect(path).execute(
        "SELECT type, name, sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' AND name != 'alembic_version'"
    )
    objects: dict[tuple[str, str], object] = {}
    for kind, name, sql in rows:
        if kind == "table":
            body = sql[sql.index("(") + 1 : sql.rindex(")")]
            objects[(kind, name)] = sorted(part.strip() for part in re.split(r",\s*\n", body))
        else:
            objects[(kind, name)] = " ".join((sql or "").split())
    return objects


def test_the_baseline_is_the_only_revision() -> None:
    revisions = sorted(path.stem for path in VERSIONS.glob("*.py"))
    assert revisions[0] == BASELINE_REVISION
    assert 'down_revision = None' in (VERSIONS / f"{BASELINE_REVISION}.py").read_text("utf-8")


def test_the_baseline_on_sqlite_is_exactly_create_all(tmp_path) -> None:
    migrated, created = tmp_path / "migrated.sqlite", tmp_path / "created.sqlite"
    command.upgrade(alembic_config(f"sqlite:///{migrated.as_posix()}"), "head")
    engine = create_engine(f"sqlite:///{created.as_posix()}")
    Base.metadata.create_all(engine)
    engine.dispose()

    baseline, models = _objects(migrated), _objects(created)
    assert sorted(set(models) - set(baseline)) == [], "the models declare, the baseline lacks"
    assert sorted(set(baseline) - set(models)) == [], "the baseline creates, the models lack"
    differ = sorted(key for key in models if models[key] != baseline[key])
    assert differ == [], differ


def test_the_downgrade_drops_an_empty_store_and_refuses_one_that_holds_rows(tmp_path) -> None:
    url = f"sqlite:///{(tmp_path / 'store.sqlite').as_posix()}"
    config = alembic_config(url)
    command.upgrade(config, "head")
    engine = create_engine(url)
    table = Base.metadata.tables["glossary_terms"]
    samples = {bool: True, datetime: datetime.now(UTC), list: [], dict: {}, int: 1, float: 1.0}
    row = {
        column.name: samples.get(column.type.python_type, "invented sample")
        for column in table.columns
        if not column.nullable and column.server_default is None
    }
    with engine.begin() as connection:
        connection.execute(table.insert().values(**row))
    with pytest.raises(RuntimeError, match="glossary_terms"):
        command.downgrade(config, "base")
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM glossary_terms"))
    command.downgrade(config, "base")
    with engine.connect() as connection:
        left = connection.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name != 'alembic_version'"
        ).scalars().all()
    engine.dispose()
    assert left == []
