"""The migrated PostgreSQL schema is at least as wide as the models say.

SQLite ignores VARCHAR lengths, so a model whose column grew without a migration passes
every SQLite test and fails in production (an ENTSOG run's status did exactly that). This
compares the models with a database migrated to head and fails on any string column that
the database holds narrower than the model, on missing tables and on missing columns.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import String, create_engine, inspect

_POSTGRES_URL = os.environ.get("EUROGAS_NEXUS_TEST_POSTGRES_URL") or os.environ.get(
    "RUNTIME_STORE_DATABASE_URL", ""
)
pytestmark = pytest.mark.skipif(
    not _POSTGRES_URL.startswith("postgresql"),
    reason="Needs a PostgreSQL database migrated to head.",
)


def test_every_model_column_fits_the_migrated_schema():
    import eurogas_nexus.db.models  # noqa: F401 - registers every model
    from eurogas_nexus.db.base import Base

    inspector = inspect(create_engine(_POSTGRES_URL))
    tables = set(inspector.get_table_names())
    problems = []
    for table in Base.metadata.sorted_tables:
        if table.name not in tables:
            problems.append(f"{table.name}: table missing")
            continue
        columns = {column["name"]: column for column in inspector.get_columns(table.name)}
        for column in table.columns:
            stored = columns.get(column.name)
            if stored is None:
                problems.append(f"{table.name}.{column.name}: column missing")
                continue
            wanted = getattr(column.type, "length", None)
            held = getattr(stored["type"], "length", None)
            if isinstance(column.type, String) and wanted and held and held < wanted:
                problems.append(f"{table.name}.{column.name}: VARCHAR({held}) < model {wanted}")
    assert not problems, "\n".join(problems)


def test_the_migrated_schema_is_exactly_the_models():
    """Since the v1.0 baseline a migrated database and ``Base.metadata`` agree in full: tables,
    columns and their types, indexes (BRIN and partial included), unique and foreign keys, and
    server defaults. A model change without its migration, or the reverse, fails here."""

    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    import eurogas_nexus.db.models  # noqa: F401 - registers every model
    from eurogas_nexus.db.base import Base

    engine = create_engine(_POSTGRES_URL)
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        diff = compare_metadata(context, Base.metadata)
        inspector = inspect(connection)
        defaults = []
        for table in Base.metadata.sorted_tables:
            stored = {c["name"]: c.get("default") for c in inspector.get_columns(table.name)}
            for column in table.columns:
                declared = column.server_default is not None
                held = bool(stored.get(column.name)) and "nextval(" not in stored[column.name]
                if declared != held:
                    defaults.append(f"{table.name}.{column.name}: model {declared}, db {held}")
        triggers = set(
            connection.exec_driver_sql(
                "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal"
            ).scalars()
        )
    engine.dispose()
    assert diff == [], "\n".join(repr(item)[:200] for item in diff)
    assert defaults == [], "\n".join(defaults)
    assert {"audit_events_append_only", "audit_chain_append_only"} <= triggers
