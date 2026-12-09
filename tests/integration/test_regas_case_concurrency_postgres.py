"""Saving a regas auction case on real PostgreSQL: two saves from one version leave one winner.

Audit EN-09: two traders read version 1 and saved different titles at the same time; both got
200 and version 2 and the first trader's edit was lost. The version was checked in memory and
the row written without a guard. The case row is now locked (``SELECT ... FOR UPDATE``) before
the version and state checks, so the second save waits for the first to commit, reads version
2 and answers 409; one update is stored and audited.

The work after the check is slowed so that, without the lock, both saves would pass the check
before either wrote. Skipped unless an explicit PostgreSQL URL is configured
(``EUROGAS_NEXUS_TEST_POSTGRES_URL`` or ``RUNTIME_STORE_DATABASE_URL``).
"""

from __future__ import annotations

import os
import threading
import time
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

import eurogas_nexus.db.models  # noqa: F401  (registers every table)
from eurogas_nexus.application import regas_auction
from eurogas_nexus.application.caller import Caller
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    AuditEventRecord,
    RegasAuctionCaseRecord,
    TradingBookRecord,
)
from eurogas_nexus.security.identity import AuthenticatedPrincipal

_POSTGRES_URL = os.environ.get("EUROGAS_NEXUS_TEST_POSTGRES_URL") or os.environ.get(
    "RUNTIME_STORE_DATABASE_URL", ""
)
pytestmark = pytest.mark.skipif(
    not _POSTGRES_URL.startswith("postgresql"),
    reason="Explicit PostgreSQL test URL required; the test uses a disposable schema.",
)

NOW = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)


def _caller(name: str) -> Caller:
    return Caller(AuthenticatedPrincipal(
        principal_id=f"p-{name}", name=name, principal_type="USER", role="ANALYST",
        status="ACTIVE", data_scopes=("*",), roles=("ANALYST",)))


def _values(title: str) -> dict:
    return {
        "title": title,
        "terminal": {"terminal_id": "gate-terminal", "name": "Gate (Rotterdam)", "hub": "TTF"},
        "slot": {"first_day": "2027-01-10", "last_day": "2027-01-13", "quantity": "1000",
                 "unit": "GWh"},
        "auction": {"format": "rising_rounds", "opens_at": "2026-12-01T08:00:00Z",
                    "closes_at": "2026-12-02T16:00:00Z", "time_zone": "Europe/Amsterdam",
                    "quotation": "per_mwh", "level": "0.40"},
        "owner": {"counterparty_id": None, "name": "Cargo Owner One"},
        "offer": {"kind": "fixed", "price": "28.00", "price_unit": "EUR/MWh",
                  "tolerance_pct": "5", "expires_at": "2026-12-02T18:00:00Z"},
        "costs": {"regas_fee": {"value": "450000"}, "losses": {"value": "1"}},
        "prices": {"TTF": {"all": "30.60"}},
        "rate_pct": "2.5",
    }


@pytest.fixture()
def engine():
    from eurogas_nexus.db.session import get_engine

    url = make_url(_POSTGRES_URL)
    engine = get_engine(url.render_as_string(hide_password=False), statement_timeout=None)
    schema = f"regaslock_{uuid4().hex}"

    @event.listens_for(engine, "connect")
    def _search_path(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute(f'SET search_path TO "{schema}"')
        cursor.close()
        dbapi_connection.commit()

    with engine.connect() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        connection.commit()
    with engine.connect() as connection:
        Base.metadata.create_all(connection, tables=[
            RegasAuctionCaseRecord.__table__, TradingBookRecord.__table__,
            AuditEventRecord.__table__])
        connection.commit()
    try:
        yield engine
    finally:
        engine.dispose()
        cleanup = get_engine(url.render_as_string(hide_password=False), statement_timeout=None)
        with cleanup.connect() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            connection.commit()
        cleanup.dispose()


def test_two_saves_from_one_version_leave_one_winner_and_one_conflict(engine, monkeypatch):
    with Session(engine) as session:
        session.add(TradingBookRecord(
            book_id="desk-a", name="DESK-A", legal_entity="EGN-A", region="europe",
            business="gas", base_currency="EUR", commodities=["gas"], active=True,
            updated_by="test", updated_at_utc=NOW))
        session.flush()
        case = regas_auction.create_case(session, _caller("trader.a"), "desk-a",
                                         _values("Opened"), now=NOW)
        session.commit()
    case_id = case["case_id"]
    assert case["version"] == 1

    normalise = regas_auction.normalise

    def slow_normalise(*args, **kwargs):
        out = normalise(*args, **kwargs)
        time.sleep(0.5)  # without the lock, both saves pass the version check before a write
        return out

    monkeypatch.setattr(regas_auction, "normalise", slow_normalise)
    start = threading.Barrier(2)
    saved: list[str] = []
    conflicts: list[str] = []
    errors: list[BaseException] = []

    def save(name: str) -> None:
        try:
            with Session(engine) as session:
                start.wait()
                try:
                    result = regas_auction.update_case(
                        session, _caller(name), case_id, _values(f"Title by {name}"),
                        version=1, now=NOW)
                except regas_auction.RegasAuctionCaseError as exc:
                    assert exc.status == 409
                    conflicts.append(name)
                    session.rollback()
                    return
                session.commit()
                saved.append(result["title"])
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [threading.Thread(target=save, args=(name,)) for name in ("trader.a", "trader.b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert errors == []
    assert len(saved) == 1 and len(conflicts) == 1
    with Session(engine) as session:
        row = session.get(RegasAuctionCaseRecord, case_id)
        assert row.version == 2
        assert row.title == saved[0]
        assert session.query(AuditEventRecord).filter(
            AuditEventRecord.action == "regas_auction.update").count() == 1


def test_two_closes_at_once_record_one_outcome(engine):
    with Session(engine) as session:
        session.add(TradingBookRecord(
            book_id="desk-a", name="DESK-A", legal_entity="EGN-A", region="europe",
            business="gas", base_currency="EUR", commodities=["gas"], active=True,
            updated_by="test", updated_at_utc=NOW))
        session.flush()
        case_id = regas_auction.create_case(session, _caller("trader.a"), "desk-a",
                                            _values("Opened"), now=NOW)["case_id"]
        session.commit()
    start = threading.Barrier(2)
    outcomes: list[str] = []
    errors: list[BaseException] = []

    def close(outcome: str) -> None:
        try:
            with Session(engine) as session:
                # Both sessions hold the row before either closes it.
                session.get(RegasAuctionCaseRecord, case_id)
                start.wait()
                try:
                    regas_auction.close_case(session, _caller("trader.a"), case_id,
                                             outcome=outcome, note="ended", now=NOW)
                except regas_auction.RegasAuctionCaseError as exc:
                    assert exc.status == 409
                    session.rollback()
                    return
                time.sleep(0.3)
                session.commit()
                outcomes.append(outcome)
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [threading.Thread(target=close, args=(o,)) for o in ("lost", "lapsed")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert errors == [] and len(outcomes) == 1
    with Session(engine) as session:
        row = session.get(RegasAuctionCaseRecord, case_id)
        assert row.state == outcomes[0] and row.version == 2
        assert session.query(AuditEventRecord).filter(
            AuditEventRecord.action == "regas_auction.close").count() == 1
