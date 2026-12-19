"""The gated upgrade command: never migrates on start in production; plans what can be undone."""

from __future__ import annotations

import pytest

from eurogas_nexus.application import database_upgrade
from scripts.ops import upgrade_database


@pytest.mark.parametrize(
    ("environ", "expected"),
    [
        ({}, True),
        ({"EUROGAS_NEXUS_ENV": "development"}, True),
        ({"EUROGAS_NEXUS_ENV": "development", "EUROGAS_NEXUS_AUTO_MIGRATE": "0"}, False),
        ({"EUROGAS_NEXUS_ENV": "release"}, False),
        ({"EUROGAS_NEXUS_ENV": "trial"}, False),
        # Asked for in release: still refused (the upgrade there is the gated step).
        ({"EUROGAS_NEXUS_ENV": "release", "EUROGAS_NEXUS_AUTO_MIGRATE": "1"}, False),
    ],
)
def test_auto_migrate_is_never_on_in_production(environ, expected) -> None:
    assert database_upgrade.auto_migrate_enabled(environ) is expected


@pytest.fixture()
def empty_sqlite(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'empty.sqlite').as_posix()}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    return url


def test_release_start_refuses_an_old_schema_and_says_what_to_run(
    empty_sqlite, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("EUROGAS_NEXUS_ENV", "release")
    monkeypatch.setenv("EUROGAS_NEXUS_AUTO_MIGRATE", "1")
    assert upgrade_database.main(["on-start"]) == 1
    out = capsys.readouterr().out
    assert "ignored in trial and release" in out
    assert "upgrade_database.py upgrade --operator" in out
    # Every pending revision with whether it can be undone, in run order.
    assert "  0001_v1_0_baseline" in out
    assert "  0002_lng_terminal_marine_rules" in out
    assert "can be undone: yes, unless data recorded since would be lost" in out


def test_plan_changes_nothing_and_exits_zero(empty_sqlite, capsys) -> None:
    assert upgrade_database.main(["plan"]) == 0
    # Every revision of the chain is pending on an empty store: the baseline and 0002.
    assert "pending revisions : 2," in capsys.readouterr().out


def test_upgrade_needs_confirmation_in_a_script(empty_sqlite, monkeypatch, capsys) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert upgrade_database.main(["upgrade", "--operator", "Ops"]) == 2
    assert "pass --yes" in capsys.readouterr().out


def test_operator_is_required(empty_sqlite) -> None:
    with pytest.raises(SystemExit):
        upgrade_database.main(["upgrade", "--yes"])


def test_timeouts_are_validated_not_interpolated() -> None:
    from eurogas_nexus.db.migration_rules import migration_timeouts

    assert migration_timeouts({}) == ("10s", "1h")
    assert migration_timeouts({"lock_timeout": "500ms", "statement_timeout": "2h"}) == (
        "500ms",
        "2h",
    )
    with pytest.raises(ValueError):
        migration_timeouts({"lock_timeout": "1s'; DROP TABLE x; --"})


def test_plan_json_lists_each_revision_with_its_declaration(empty_sqlite, capsys) -> None:
    import json

    assert upgrade_database.main(["plan", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert payload["empty_store"] is True and payload["up_to_date"] is False
    by_revision = {item["revision"]: item["reversibility"] for item in payload["pending"]}
    # The baseline's downgrade refuses while any table holds a row (audit EN-02).
    assert by_revision == {
        "0001_v1_0_baseline": "conditional",
        "0002_lng_terminal_marine_rules": "conditional",
    }


def test_revisions_to_undo_walks_down_from_the_current_revision(empty_sqlite) -> None:
    config = database_upgrade.alembic_config(empty_sqlite)
    undo = database_upgrade.revisions_to_undo(config, "0001_v1_0_baseline", "base")
    assert [item.revision for item in undo] == ["0001_v1_0_baseline"]
    assert database_upgrade.revisions_to_undo(config, "0001_v1_0_baseline",
                                               "0001_v1_0_baseline") == []


def test_a_database_at_the_squashed_head_is_told_to_move_its_stamp(empty_sqlite) -> None:
    from sqlalchemy import create_engine, text

    engine = create_engine(empty_sqlite)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32))"))
        connection.execute(
            text("INSERT INTO alembic_version VALUES ('0114_quote_ordering_and_brin')")
        )
    config = database_upgrade.alembic_config(empty_sqlite)
    with pytest.raises(RuntimeError, match="alembic stamp 0001_v1_0_baseline"):
        database_upgrade.build_plan(engine, config)
    with engine.begin() as connection:
        connection.execute(text("UPDATE alembic_version SET version_num = '0040_old'"))
    with pytest.raises(RuntimeError, match="first reach 0114_quote_ordering_and_brin"):
        database_upgrade.build_plan(engine, config)
    engine.dispose()


def test_downgrade_needs_confirmation_in_a_script(empty_sqlite, monkeypatch, capsys) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert upgrade_database.main(["downgrade", "--to", "base",
                                  "--operator", "Ops"]) == 2
    assert "pass --yes" in capsys.readouterr().out
