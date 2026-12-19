"""The gated upgrade on PostgreSQL: backup gate, plan, timeouts, audit, non-blocking index.

Runs when ``EUROGAS_NEXUS_TEST_POSTGRES_URL`` is set (the PostgreSQL CI job). Each test uses
its own scratch database, created and dropped here. Scenarios that need a pending revision
after the v1.0 baseline run against a copy of ``alembic/`` with three synthetic revisions on
top of it (``synthetic_chain``): a reversible ALTER of ``job_records``, a no-op and an
irreversible one.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from tests.support.synthetic_migrations import REAL_HEAD as BASELINE
from tests.support.synthetic_migrations import synthetic_chain as synthetic_chain  # noqa: F401

_POSTGRES_URL = os.environ.get("EUROGAS_NEXUS_TEST_POSTGRES_URL", "")

pytestmark = pytest.mark.skipif(
    not _POSTGRES_URL.startswith("postgresql"),
    reason="needs EUROGAS_NEXUS_TEST_POSTGRES_URL (the PostgreSQL CI job)",
)


@pytest.fixture()
def scratch_url(monkeypatch):
    name = f"p1c_upgrade_{uuid.uuid4().hex[:10]}"
    admin = create_engine(_POSTGRES_URL, isolation_level="AUTOCOMMIT", future=True)
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    url = make_url(_POSTGRES_URL).set(database=name).render_as_string(hide_password=False)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    yield url
    with admin.connect() as connection:
        # FORCE ends the remaining sessions atomically (a terminated backend that is still
        # exiting would otherwise make the drop fail under load).
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


def _upgrade(url: str, **kwargs) -> tuple[int, list[str]]:
    from eurogas_nexus.application.database_upgrade import run_upgrade

    lines: list[str] = []
    code = run_upgrade(url, emit=lines.append, **kwargs)
    return code, lines


def _audit(url: str) -> list[tuple[str, str, str]]:
    engine = create_engine(url, future=True)
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT principal, action, outcome FROM audit_events "
                "WHERE source_system = 'database-upgrade' ORDER BY event_ts_utc, event_id"
            )
        ).all()
    engine.dispose()
    return [tuple(row) for row in rows]


def _alembic(url: str, target: str, direction: str = "downgrade") -> None:
    from alembic import command
    from eurogas_nexus.application.database_upgrade import alembic_config

    getattr(command, direction)(alembic_config(url), target)




def test_fresh_store_needs_no_backup_and_is_audited(scratch_url) -> None:
    from eurogas_nexus.release.constants import DB_SCHEMA_REVISION

    code, lines = _upgrade(scratch_url, operator="Ops Tester")
    assert code == 0, lines
    assert any("empty store" in line for line in lines)
    assert any(
        "can be undone: yes, unless data recorded since would be lost" in line for line in lines
    )
    assert lines[-1].startswith(f"upgraded to {DB_SCHEMA_REVISION}")
    # The audit table did not exist before the run, so only the outcome is recorded.
    assert _audit(scratch_url) == [("Ops Tester", "database.upgrade", "succeeded")]
    code, lines = _upgrade(scratch_url, operator="Ops Tester")
    assert code == 0 and any("up to date" in line for line in lines)


def test_pending_upgrade_refuses_without_a_recent_backup(scratch_url, synthetic_chain) -> None:
    from eurogas_nexus.application.database_upgrade import record_backup

    _alembic(scratch_url, "0003_t_noop", direction="upgrade")
    code, lines = _upgrade(scratch_url, operator="Ops Tester")
    assert code == 2
    assert any(line.startswith("REFUSED: no backup recorded") for line in lines)
    assert any("0004_t_irreversible" in line for line in lines)
    assert any("no: going back means restoring the backup" in line for line in lines)

    engine = create_engine(scratch_url, future=True)
    with Session(engine) as session:
        record_backup(
            session,
            operator="Backup Bot",
            reference="old-dump",
            kind="pg_dump",
            now_utc=datetime.now(UTC) - timedelta(hours=30),
        )
        session.commit()
    assert _upgrade(scratch_url, operator="Ops Tester")[0] == 2  # 30 h old: too old
    with Session(engine) as session:
        record_backup(session, operator="Backup Bot", reference="fresh-dump", kind="pg_dump")
        session.commit()
    engine.dispose()
    code, lines = _upgrade(scratch_url, operator="Ops Tester")
    assert code == 0, lines
    assert any("backup fresh-dump (pg_dump)" in line for line in lines)
    assert _audit(scratch_url)[-2:] == [
        ("Ops Tester", "database.upgrade", "started"),
        ("Ops Tester", "database.upgrade", "succeeded"),
    ]


def test_override_is_recorded(scratch_url, synthetic_chain) -> None:
    _alembic(scratch_url, BASELINE, direction="upgrade")
    code, lines = _upgrade(
        scratch_url, operator="Ops Tester", override_reason="storage snapshot taken by DBA"
    )
    assert code == 0, lines
    engine = create_engine(scratch_url, future=True)
    with engine.connect() as connection:
        detail = connection.execute(
            text(
                "SELECT detail FROM audit_events WHERE action = 'database.upgrade' "
                "AND outcome = 'succeeded' ORDER BY event_ts_utc DESC LIMIT 1"
            )
        ).scalar()
    engine.dispose()
    assert "overridden: storage snapshot taken by DBA" in detail


def test_lock_timeout_fails_the_upgrade_instead_of_queueing(scratch_url, synthetic_chain) -> None:
    """A reader holding a lock: the ALTER gives up after lock_timeout, nothing is half-done."""

    _alembic(scratch_url, BASELINE, direction="upgrade")
    holder = create_engine(scratch_url, future=True)
    connection = holder.connect()
    transaction = connection.begin()
    connection.execute(text("LOCK TABLE job_records IN ACCESS SHARE MODE"))
    started = datetime.now(UTC)
    try:
        code, lines = _upgrade(
            scratch_url, operator="Ops Tester", override_reason="test", lock_timeout="1s"
        )
    finally:
        transaction.rollback()
        connection.close()
        holder.dispose()
    assert code == 1, lines
    assert (datetime.now(UTC) - started).total_seconds() < 60
    assert any("lock_timeout" in line for line in lines)
    assert _audit(scratch_url)[-1] == ("Ops Tester", "database.upgrade", "failed")
    from eurogas_nexus.application.database_upgrade import alembic_config, build_plan

    engine = create_engine(scratch_url, future=True)
    plan = build_plan(engine, alembic_config(scratch_url))
    engine.dispose()
    assert plan.current == BASELINE  # rolled back as a whole


def test_create_index_nonblocking_builds_a_valid_index_concurrently(scratch_url) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    from eurogas_nexus.db.migration_rules import create_index_nonblocking

    engine = create_engine(scratch_url, future=True)
    with engine.connect() as connection:
        connection.execute(text("CREATE TABLE big_rows (id int, hub text)"))
        connection.commit()
        # As env.py runs a migration: inside the migration transaction, which a concurrent
        # build cannot run in; the helper steps out of it (autocommit block) and back.
        context = MigrationContext.configure(connection)
        with context.begin_transaction(), Operations.context(context):
            create_index_nonblocking("ix_big_rows_hub", "big_rows", ["hub"])
            create_index_nonblocking("ix_big_rows_hub", "big_rows", ["hub"])  # idempotent
        valid = connection.execute(
            text(
                "SELECT i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE c.relname = 'ix_big_rows_hub'"
            )
        ).scalar()
    engine.dispose()
    assert valid is True


def _downgrade(url: str, target: str, **kwargs) -> tuple[int, list[str]]:
    from eurogas_nexus.application.database_upgrade import run_downgrade

    lines: list[str] = []
    code = run_downgrade(url, target=target, emit=lines.append, **kwargs)
    return code, lines


def test_downgrade_undoes_reversible_revisions_and_is_audited(
    scratch_url, synthetic_chain
) -> None:
    """`nexus undo-update` path: back to the previous version's revision, backup-gated."""

    from eurogas_nexus.application.database_upgrade import record_backup

    _alembic(scratch_url, "0003_t_noop", direction="upgrade")
    code, lines = _downgrade(scratch_url, BASELINE, operator="Undo")
    assert code == 2 and any("REFUSED: no backup recorded" in line for line in lines)

    engine = create_engine(scratch_url, future=True)
    with Session(engine) as session:
        record_backup(session, operator="Backup Bot", reference="pre-update", kind="pg_dump")
        session.commit()
    code, lines = _downgrade(scratch_url, BASELINE, operator="Undo")
    assert code == 0, lines
    assert any("0002_t_reversible" in line for line in lines)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar() == (
            BASELINE
        )
        columns = connection.execute(
            text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'job_records'"
            )
        ).scalars()
        assert "scratch_note" not in set(columns)
    engine.dispose()
    assert _audit(scratch_url)[-2:] == [
        ("Undo", "database.upgrade", "started"),
        ("Undo", "database.upgrade", "succeeded"),
    ]


def test_downgrade_refuses_to_cross_an_irreversible_revision(scratch_url, synthetic_chain) -> None:
    _alembic(scratch_url, "0004_t_irreversible", direction="upgrade")
    code, lines = _downgrade(scratch_url, BASELINE, operator="Undo", override_reason="test")
    assert code == 2
    refusal = next(line for line in lines if line.startswith("REFUSED"))
    assert "0004_t_irreversible" in refusal
    assert "restoring the pre-update backup" in refusal
    engine = create_engine(scratch_url, future=True)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar() == (
            "0004_t_irreversible"
        )
    engine.dispose()


def test_the_baseline_downgrade_refuses_while_any_table_holds_rows(scratch_url) -> None:
    """Audit EN-02: going below the baseline never deletes recorded evidence or consents."""

    from eurogas_nexus.application.database_upgrade import record_backup
    from eurogas_nexus.release.constants import DB_SCHEMA_REVISION

    assert _upgrade(scratch_url, operator="Ops Tester")[0] == 0
    engine = create_engine(scratch_url, future=True)
    now = datetime.now(UTC)
    with Session(engine) as session:
        record_backup(session, operator="Backup Bot", reference="pre-update", kind="pg_dump")
        session.execute(
            text(
                "INSERT INTO publisher_consent_states (publisher_id, state, withdrawn_at_utc, "
                "withdrawn_by, reason, updated_at_utc) VALUES "
                "('pub-1', 'withdrawn', :now, 'admin', 'withdrawn in writing', :now)"
            ),
            {"now": now},
        )
        session.commit()
    code, lines = _downgrade(scratch_url, "base", operator="Undo")
    assert code == 1, lines
    assert any("publisher_consent_states" in line for line in lines)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT version_num FROM alembic_version")).scalar() == (
            DB_SCHEMA_REVISION
        )
        assert connection.execute(
            text("SELECT count(*) FROM publisher_consent_states")
        ).scalar() == 1
    engine.dispose()
