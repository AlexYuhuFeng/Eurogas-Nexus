"""A session bound to a Connection (not an Engine) reads its database URL from the engine.

PostgreSQL tests wrap the session in an outer transaction, binding it to a ``Connection``,
which has no ``url``. The price book's cache key read ``session.get_bind().url`` and failed
there (``AttributeError: 'Connection' object has no attribute 'url'``, CI on PR 178) once the
demo book froze decision prices through the valuation snapshot on PostgreSQL. These run on
SQLite with the PostgreSQL branch forced, so the case cannot come back unseen.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import eurogas_nexus.db.models  # noqa: F401  (registers every table)
from eurogas_nexus.application import price_resolver
from eurogas_nexus.db import session as db_session
from eurogas_nexus.db.base import Base

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "seed_demo_desk.py"
NOW = datetime(2026, 11, 27, 9, tzinfo=UTC)


@pytest.fixture
def connection_session(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'c.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection)
    yield engine, session
    session.close()
    outer.rollback()
    connection.close()
    engine.dispose()


@pytest.fixture
def as_postgresql(monkeypatch):
    """Take the PostgreSQL branch (the price book's cache) on a SQLite store."""

    monkeypatch.setattr(db_session, "session_dialect", lambda _session: "postgresql")
    price_resolver.clear_price_book_cache()
    yield
    price_resolver.clear_price_book_cache()


def test_the_url_of_a_session_bound_to_a_connection_is_its_engines(connection_session):
    engine, session = connection_session
    assert session.get_bind() is not engine  # bound to the connection
    assert db_session.session_database_url(session) == str(engine.url)
    with Session(engine) as plain:
        assert db_session.session_database_url(plain) == str(engine.url)


def test_the_price_book_cache_takes_a_session_bound_to_a_connection(
        connection_session, as_postgresql):
    _engine, session = connection_session
    book = price_resolver.open_price_book(session, now=NOW)
    assert book is not None


def test_the_demo_book_freezes_its_decisions_in_a_session_bound_to_a_connection(
        connection_session, as_postgresql, monkeypatch):
    from eurogas_nexus.db.models.decision import DecisionCaseRecord

    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    spec = importlib.util.spec_from_file_location("seed_demo_desk", SCRIPT)
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    _engine, session = connection_session
    seed.seed(session, NOW, history_days=5)
    session.flush()
    seed.roll_demo_book(session, NOW)
    decided = session.query(DecisionCaseRecord).filter(
        DecisionCaseRecord.case_id.like("case-demo-bk-%"),
        DecisionCaseRecord.status == "DECIDED").all()
    assert decided and all(case.snapshot_id for case in decided)
