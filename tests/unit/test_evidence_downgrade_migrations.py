"""Migrations 0101 and 0102 on SQLite: a downgrade never deletes decision evidence or consents.

The regas auction cases and their snapshots are decision evidence, and a recorded consent
withdrawal is what keeps a withdrawn publisher from being fetched. Each downgrade refuses while
its table holds rows (going back is then a verified backup restore) and still drops an empty
table (audit EN-02).
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

from scripts.dev.declare_migration_reversibility import classify

VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"
NOW = datetime(2026, 12, 4, 9, tzinfo=UTC).isoformat()


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"tests.migration_{name}", VERSIONS / name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _upgraded(connection):
    modules = [
        _module("0100_watched_publications.py"),
        _module("0101_regas_auction_cases.py"),
        _module("0102_publisher_consents.py"),
    ]
    operations = Operations(MigrationContext.configure(connection=connection))
    for module in modules:
        module.op = operations
        module.upgrade()
    return modules


def _insert_case(connection) -> None:
    connection.execute(
        text(
            "INSERT INTO regas_auction_cases (case_id, book_id, title, terminal_id, "
            "terminal_name, hub, counterparty_name, state, auction_closes_at_utc, inputs, "
            "version, created_by, created_at_utc, updated_by, updated_at_utc) VALUES "
            "('rc-1', 'book-a', 'Case', 't-1', 'Terminal', 'TTF', 'Owner', 'open', :now, "
            "'{}', 1, 'trader', :now, 'trader', :now)"
        ),
        {"now": NOW},
    )


def _insert_consent(connection) -> None:
    connection.execute(
        text(
            "INSERT INTO publisher_consent_states (publisher_id, state, withdrawn_at_utc, "
            "withdrawn_by, reason, updated_at_utc) VALUES "
            "('pub-1', 'withdrawn', :now, 'admin', 'withdrawn in writing', :now)"
        ),
        {"now": NOW},
    )


def test_both_downgrades_are_declared_conditional() -> None:
    for name in ("0101_regas_auction_cases.py", "0102_publisher_consents.py"):
        module = _module(name)
        assert module.reversibility == "conditional"
        assert "verified backup" in module.reversibility_note
        assert classify((VERSIONS / name).read_text(encoding="utf-8")) == "conditional"


def test_empty_tables_still_downgrade() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    with engine.begin() as connection:
        _, regas, consents = _upgraded(connection)
        consents.downgrade()
        assert "publisher_consent_states" not in inspect(connection).get_table_names()
        regas.downgrade()
        names = inspect(connection).get_table_names()
        assert "regas_auction_cases" not in names and "regas_auction_snapshots" not in names


def test_recorded_consent_state_refuses_the_downgrade() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    with engine.begin() as connection:
        _, _, consents = _upgraded(connection)
        _insert_consent(connection)
        with pytest.raises(RuntimeError) as refused:
            consents.downgrade()
        message = str(refused.value)
        assert "0102_publisher_consents" in message and "1 publisher consent" in message
        assert "restore a verified backup" in message
        assert connection.execute(
            text("SELECT count(*) FROM publisher_consent_states")
        ).scalar() == 1


def test_recorded_regas_case_refuses_the_downgrade() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    with engine.begin() as connection:
        _, regas, consents = _upgraded(connection)
        _insert_case(connection)
        consents.downgrade()  # no consent state: this one may go
        with pytest.raises(RuntimeError) as refused:
            regas.downgrade()
        message = str(refused.value)
        assert "0101_regas_auction_cases" in message
        assert "1 in regas_auction_cases" in message
        assert "restore a verified backup" in message
        assert connection.execute(text("SELECT count(*) FROM regas_auction_cases")).scalar() == 1


def test_a_snapshot_alone_refuses_the_downgrade() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    with engine.begin() as connection:
        _, regas, consents = _upgraded(connection)
        connection.execute(
            text(
                "INSERT INTO regas_auction_snapshots (snapshot_id, case_id, book_id, "
                "case_version, saved_by, saved_at_utc, note, state, inputs, prices, result) "
                "VALUES ('rs-1', 'rc-gone', 'book-a', 1, 'trader', :now, '', 'open', '{}', "
                "'{}', '{}')"
            ),
            {"now": NOW},
        )
        consents.downgrade()
        with pytest.raises(RuntimeError) as refused:
            regas.downgrade()
        assert "1 in regas_auction_snapshots" in str(refused.value)
        assert "regas_auction_cases)" not in str(refused.value)


def test_a_publication_stopped_for_consent_or_refusal_refuses_the_downgrade() -> None:
    for state in ("consent_withdrawn", "site_refuses"):
        engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
        with engine.begin() as connection:
            _, _, consents = _upgraded(connection)
            connection.execute(
                text("INSERT INTO watched_publications (publication_id, state, detail) "
                     "VALUES ('pub-a', :state, '')"),
                {"state": state},
            )
            with pytest.raises(RuntimeError) as refused:
                consents.downgrade()
            assert "1 watched publication(s)" in str(refused.value), state
            assert "restore a verified backup" in str(refused.value)


def test_the_offline_script_says_the_guard_needs_a_live_database() -> None:
    import io

    buffer = io.StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "output_buffer": buffer})
    operations = Operations(context)
    for name in ("0102_publisher_consents.py", "0101_regas_auction_cases.py"):
        module = _module(name)
        module.op = operations
        module.downgrade()  # crashed on NoneType.scalar before
    script = buffer.getvalue()
    assert "-- 0102_publisher_consents: the downgrade refuses on a live database" in script
    assert "-- 0101_regas_auction_cases: the downgrade refuses on a live database" in script
    assert "DROP TABLE regas_auction_cases" in script
