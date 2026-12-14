"""``scripts/ops/profile_read.py``: one read, as one user, split into where its time goes.

The ops tool must answer a read the way the server does (the sign-in dependencies, the route,
serialisation, the conditional-read and compression middleware), report the parts, and never
write: its connections are read-only and the licensed-use meter's row is counted, not written.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime.now(UTC).replace(microsecond=0)


def _tool():
    spec = importlib.util.spec_from_file_location(
        "profile_read_under_test", ROOT / "scripts" / "ops" / "profile_read.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def store(tmp_path, monkeypatch):
    import eurogas_nexus.db.models  # noqa: F401  (registers every table)
    from eurogas_nexus.db.base import Base
    from eurogas_nexus.db.models import MarketQuoteRecord
    from eurogas_nexus.db.repositories.identity import create_identity_principal

    url = f"sqlite+pysqlite:///{(tmp_path / 'profile.sqlite').as_posix()}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        principal = create_identity_principal(
            session, name="desk.reader", display_name="Desk reader", role="ANALYST",
            data_scopes=["EEX"],
        )
        principal.roles = ["ANALYST"]
        for n in range(3):
            at = NOW - timedelta(minutes=n)
            session.add(MarketQuoteRecord(
                quote_id=f"q-{n}", source_system="EEX", source_record_id=None, venue="EEX",
                instrument_id="EEX-TTF-DA", hub="TTF", product="day-ahead",
                delivery_start_utc=NOW + timedelta(days=1),
                delivery_end_utc=NOW + timedelta(days=2),
                bid_price=30.0 + n, ask_price=31.0 + n, last_price=None, bid_quantity_mwh=None,
                ask_quantity_mwh=None, currency="EUR", unit="EUR/MWh", observed_at_utc=at,
                received_at_utc=at, source_reference="fixture", freshness="live",
                quality_score=1.0, simulated=False, metadata_json={},
            ))
        session.commit()
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    return engine


def _rows(engine, table: str) -> int:
    with engine.connect() as connection:
        return connection.execute(select(func.count()).select_from(text(table))).scalar_one()


def test_a_read_is_split_into_sql_python_serialisation_and_bytes(store, capsys):
    tool = _tool()
    usage_before = _rows(store, "licensed_data_use")
    code = tool.main([
        "--path", "/api/market/quotes?limit=50&latest_per_series=true",
        "--principal", "desk.reader", "--repeat", "2", "--profile", "--top", "5", "--json",
    ])
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["principal"] == "desk.reader"
    (result,) = report["results"]
    assert [run["status"] for run in result["runs"]] == [200, 200]
    run = result["runs"][-1]
    assert run["sql_statements"] > 0 and run["sql_statements_in_handler"] > 0
    assert run["response_bytes"] > 0 and run["etag"]
    for part in ("sql_seconds", "handler_python_seconds", "serialise_seconds", "etag_seconds",
                 "rest_seconds"):
        assert run[part] >= 0
    assert result["summary"]["ok_runs"] == 2
    assert result["top_statements"] and "market_quotes" in json.dumps(result["top_statements"])
    assert any("ncalls" in line for line in result["profile"])
    # Read the quotes of a licensed family: noted, not written.
    assert result["licensed_families_noted"] == ["EEX"]
    assert _rows(store, "licensed_data_use") == usage_before


def test_its_connections_are_read_only_and_the_hook_is_removed_after(store):
    tool = _tool()
    with tool.read_only_connections():
        engine = create_engine(str(store.url))
        with engine.connect() as connection, pytest.raises(OperationalError):
            connection.execute(text("DELETE FROM market_quotes"))
        engine.dispose()
    assert _rows(store, "market_quotes") == 3
    after = create_engine(str(store.url))
    with after.connect() as connection:
        connection.execute(text("SELECT 1"))  # a connection opened later is not read-only
        assert connection.execute(text("PRAGMA query_only")).scalar_one() == 0
    after.dispose()


@pytest.mark.parametrize(
    "path", ["/api/stream/live?topics=prices", "/api/auth/status", "/docs"]
)
def test_streams_session_reads_and_non_api_paths_are_refused(store, path, capsys):
    assert _tool().main(["--path", path, "--principal", "desk.reader"]) == 2
    assert "profile_read:" in capsys.readouterr().err


def test_an_unknown_principal_is_refused(store, capsys):
    assert _tool().main(["--path", "/api/sources", "--principal", "nobody"]) == 2
    assert "no principal" in capsys.readouterr().err
