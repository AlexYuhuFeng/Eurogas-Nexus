"""The live whole-book re-plan on real PostgreSQL: two drainers at once give one plan.

Review of 15 Dec 2026: two processes drain the outbox (the scheduler and the
market-events worker), so two whole-book batches could run at once, each reading the newest
runs and overwriting the newest refresh row in place with no lock. The re-plan now holds a
session-level advisory lock (``whole_book_live.single_flight``) for its whole length, and the
refresh row is taken over by compare-and-set (``whole_book_run._take_over``).

The book and its solver are stubs: what is under test is the locking and the writes on the
database that runs them. The solve is slowed so that, without the flight, both drainers would
solve at once.

Skipped unless an explicit PostgreSQL URL is configured (``EUROGAS_NEXUS_TEST_POSTGRES_URL`` or
``RUNTIME_STORE_DATABASE_URL``).
"""

from __future__ import annotations

import os
import threading
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

import eurogas_nexus.db.models  # noqa: F401  (registers every table)
from eurogas_nexus.application import market_events as outbox
from eurogas_nexus.application import whole_book_live as live
from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    MarketEventDeliveryRecord,
    MarketEventRecord,
    NotificationOutboxRecord,
    OptimizationRunRecord,
)
from eurogas_nexus.db.repositories.optimization import persist_optimization_run
from eurogas_nexus.domain.market_events import MarketEvent
from tests.support.whole_book_patch import replace_in_run

_POSTGRES_URL = os.environ.get("EUROGAS_NEXUS_TEST_POSTGRES_URL") or os.environ.get(
    "RUNTIME_STORE_DATABASE_URL", ""
)
pytestmark = pytest.mark.skipif(
    not _POSTGRES_URL.startswith("postgresql"),
    reason="Explicit PostgreSQL test URL required; the test uses a disposable schema.",
)

NOW = datetime(2026, 12, 15, 10, 42, tzinfo=UTC)
DRAINERS = 2


@pytest.fixture()
def engine():
    from eurogas_nexus.db.session import get_engine

    url = make_url(_POSTGRES_URL)
    engine = get_engine(url.render_as_string(hide_password=False), statement_timeout=None)
    schema = f"wbreplan_{uuid4().hex}"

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
        Base.metadata.create_all(
            connection,
            tables=[
                MarketEventRecord.__table__,
                MarketEventDeliveryRecord.__table__,
                OptimizationRunRecord.__table__,
                NotificationOutboxRecord.__table__,
            ],
        )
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


def _publish(factory, count: int) -> None:
    with factory() as session:
        for index in range(count):
            outbox.publish(
                session,
                MarketEvent(
                    source_id="src-replan-pg",
                    event_type="price.updated",
                    subject_key=f"hub:TTF:2027-{index:04d}",
                    ingested_at_utc=NOW,
                    market_time_utc=NOW - timedelta(hours=1),
                    published_at_utc=NOW - timedelta(minutes=1),
                    payload={"settlement": str(index)},
                ),
            )
        session.commit()


def test_two_drainers_at_once_plan_once_and_every_delivery_is_processed_once(
    engine, monkeypatch
) -> None:
    factory = sessionmaker(engine)
    composed = SimpleNamespace(empty=False)
    solves: list[str] = []
    replace_in_run(monkeypatch, "compose", lambda session, **kw: composed)

    def slow_solve(composed, **kw):
        solves.append(threading.current_thread().name)
        time.sleep(1.0)  # without the flight the second drainer solves meanwhile
        return SimpleNamespace(composed=composed)

    def store(session, solved, *, trigger, now, price_only=False):
        persist_optimization_run(
            session, run_id=f"wb-{uuid4().hex[:24]}",
            optimization_type=whole_book.OPTIMIZATION_TYPE, decision_context="RUNTIME_DECISION",
            status="COMPLETED", input_snapshot={"trigger": trigger}, output_snapshot={},
            source_refs=[], warnings=[], created_at_utc=now,
        )
        return {"status": "recorded", "notified": False}

    replace_in_run(monkeypatch, "solve", slow_solve)
    replace_in_run(monkeypatch, "store", store)
    _publish(factory, 30)

    start = threading.Barrier(DRAINERS)
    results: dict[str, list] = {}
    errors: list[BaseException] = []

    def drainer(name: str) -> None:
        try:
            start.wait(10)
            results[name] = live.drain(factory, now_utc=NOW)
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [threading.Thread(target=drainer, args=(f"d{i}",), name=f"d{i}")
               for i in range(DRAINERS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert not any(thread.is_alive() for thread in threads), "a drainer is stuck (deadlock)"
    assert not errors, errors

    assert len(solves) == 1
    statuses = sorted(
        "busy" if summaries and summaries[0].get("status") == "busy" else "planned"
        for summaries in results.values()
    )
    assert statuses == ["busy", "planned"]
    with factory() as session:
        runs = session.query(OptimizationRunRecord).all()
        deliveries = (
            session.query(MarketEventDeliveryRecord)
            .filter(MarketEventDeliveryRecord.consumer == whole_book.CONSUMER_NAME)
            .all()
        )
        assert len(runs) == 1
        assert len(deliveries) == 30
        assert {(row.status, row.attempts) for row in deliveries} == {("processed", 1)}


def test_two_writers_that_read_the_same_refresh_row_lose_no_update(engine) -> None:
    factory = sessionmaker(engine)
    with factory() as session:
        persist_optimization_run(
            session, run_id="wb-refresh", optimization_type=whole_book.OPTIMIZATION_TYPE,
            decision_context="RUNTIME_DECISION", status="COMPLETED",
            input_snapshot={"trigger": "before"}, output_snapshot={"refresh": True, "n": 0},
            source_refs=[], warnings=[], created_at_utc=NOW,
        )
        session.commit()
    first, second = factory(), factory()
    try:
        rows = [s.get(OptimizationRunRecord, "wb-refresh") for s in (first, second)]
        assert whole_book._take_over(
            first, rows[0], {"trigger": "first"}, {"refresh": True, "n": 1}, [], [],
            NOW + timedelta(seconds=1),
        )
        outcome: list[bool] = []

        def late_writer() -> None:
            # Blocks on the first writer's row lock until it commits, then finds the row moved.
            outcome.append(
                whole_book._take_over(
                    second, rows[1], {"trigger": "second"}, {"refresh": True, "n": 2}, [], [],
                    NOW + timedelta(seconds=2),
                )
            )
            second.commit()

        thread = threading.Thread(target=late_writer)
        thread.start()
        time.sleep(0.5)
        first.commit()
        thread.join(30)
        assert not thread.is_alive(), "the second writer is stuck (deadlock)"
        assert outcome == [False]
    finally:
        first.close()
        second.close()
    with factory() as session:
        kept = session.get(OptimizationRunRecord, "wb-refresh")
        assert kept.output_snapshot["n"] == 1 and kept.input_snapshot["trigger"] == "first"
