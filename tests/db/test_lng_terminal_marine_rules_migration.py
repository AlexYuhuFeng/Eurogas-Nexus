"""Revision 0002 adds the marine-rules table and nothing else, and its downgrade protects rows.

SQLite, no server: the table the migration creates is the one the model declares (the baseline
test compares the whole schema with ``create_all``); here the revision's own behaviour.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import create_engine, text

from alembic import command
from eurogas_nexus.application.database_upgrade import alembic_config

REVISION = "0002_lng_terminal_marine_rules"


def _tables(url: str) -> set[str]:
    engine = create_engine(url)
    with engine.connect() as connection:
        names = set(
            connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).scalars()
        )
    engine.dispose()
    return names


def test_the_revision_adds_only_its_table_and_the_downgrade_removes_it(tmp_path) -> None:
    url = f"sqlite:///{(tmp_path / 'm.sqlite').as_posix()}"
    config = alembic_config(url)
    command.upgrade(config, "0001_v1_0_baseline")
    before = _tables(url)
    assert "lng_terminal_marine_rules" not in before
    command.upgrade(config, REVISION)
    assert _tables(url) - before == {"lng_terminal_marine_rules"}
    command.downgrade(config, "0001_v1_0_baseline")
    assert _tables(url) == before


def test_the_downgrade_refuses_while_the_table_holds_a_reviewed_record(tmp_path) -> None:
    url = f"sqlite:///{(tmp_path / 'm.sqlite').as_posix()}"
    config = alembic_config(url)
    command.upgrade(config, REVISION)
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO lng_terminal_marine_rules (rule_id, terminal_id, window_kind, "
                "document_title, document_url, note, review_due_on, review_status, recorded_by, "
                "recorded_at_utc) VALUES ('r1', 'invented', 'none_stated', 'invented', "
                "'https://example.invalid/', '', :due, 'CANDIDATE', 'a', :now)"
            ),
            {"due": date(2027, 1, 1), "now": datetime(2026, 12, 1, tzinfo=UTC)},
        )
    with pytest.raises(RuntimeError, match="lng_terminal_marine_rules holds rows"):
        command.downgrade(config, "0001_v1_0_baseline")
    with engine.connect() as connection:
        rows = connection.exec_driver_sql("SELECT count(*) FROM lng_terminal_marine_rules")
        assert rows.scalar() == 1
        stamp = connection.exec_driver_sql("SELECT version_num FROM alembic_version")
        assert stamp.scalar() == REVISION
    engine.dispose()


def test_the_check_constraints_refuse_an_unknown_window_or_review_state(tmp_path) -> None:
    from sqlalchemy.exc import IntegrityError

    url = f"sqlite:///{(tmp_path / 'm.sqlite').as_posix()}"
    command.upgrade(alembic_config(url), REVISION)
    engine = create_engine(url)
    insert = (
        "INSERT INTO lng_terminal_marine_rules (rule_id, terminal_id, window_kind, "
        "document_title, document_url, note, review_due_on, review_status, recorded_by, "
        "recorded_at_utc) VALUES ('r', 't', :window, 'd', 'https://example.invalid/', '', "
        ":due, :status, 'a', :now)"
    )
    base = {"due": date(2027, 1, 1), "now": datetime(2026, 12, 1, tzinfo=UTC)}
    for window, status in (("whenever", "CANDIDATE"), ("tidal", "APPROVED")):
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text(insert), {**base, "window": window, "status": status})
    engine.dispose()
