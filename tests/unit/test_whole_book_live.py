"""The live whole-book re-plan (``application/whole_book_live``): single flight, out of the
delivery claim, triggers coalesced, failures recorded, a time budget. A stub stands in for the
book and its solver: what is under test is when a re-plan runs and what is kept, not what it
computes (``tests/integration/test_whole_book_live_desk.py`` runs the seeded desk)."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from eurogas_nexus.application import market_events as outbox
from eurogas_nexus.application import whole_book_live as live
from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import MarketEventDeliveryRecord
from eurogas_nexus.domain.market_events import MarketEvent

NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)


@pytest.fixture(scope="module")
def schema(tmp_path_factory):
    path = tmp_path_factory.mktemp("live") / "live.sqlite"
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture()
def sqlite_engine(schema):
    with schema.begin() as connection:
        for table in reversed(Base.metadata.sorted_tables):
            connection.execute(table.delete())
    return schema


@pytest.fixture()
def factory(sqlite_engine, monkeypatch):
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", str(sqlite_engine.url))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    return sessionmaker(sqlite_engine)


class Book:
    """The stub book: ``compose`` returns a non-empty book, ``solve`` counts and can act."""

    def __init__(self, monkeypatch) -> None:
        self.solves = 0
        self.stored: list[dict] = []
        self.during_solve = None
        composed = SimpleNamespace(empty=False)
        monkeypatch.setattr(whole_book, "compose", lambda session, **kw: composed)
        monkeypatch.setattr(whole_book, "solve", self.solve)
        monkeypatch.setattr(whole_book, "store", self.store)

    def solve(self, composed, **kw):
        self.solves += 1
        if self.during_solve is not None:
            self.during_solve(self.solves)
        return SimpleNamespace(composed=composed)

    def store(self, session, solved, *, trigger, now, price_only=False):
        self.stored.append({"trigger": trigger, "price_only": price_only, "now": now})
        return {"status": "recorded", "notified": False}


def _publish(factory, count: int, *, start: int = 0, at: datetime = NOW) -> None:
    with factory() as session:
        for index in range(start, start + count):
            outbox.publish(
                session,
                MarketEvent(
                    source_id="src-live-replan",
                    event_type="price.updated",
                    subject_key=f"hub:TTF:2027-{index:04d}",
                    ingested_at_utc=at,
                    market_time_utc=at - timedelta(hours=1),
                    published_at_utc=at - timedelta(minutes=1),
                    payload={"settlement": str(index)},
                ),
            )
        session.commit()


def _deliveries(factory) -> list[MarketEventDeliveryRecord]:
    with factory() as session:
        rows = (
            session.query(MarketEventDeliveryRecord)
            .filter(MarketEventDeliveryRecord.consumer == whole_book.CONSUMER_NAME)
            .order_by(MarketEventDeliveryRecord.event_seq)
            .all()
        )
        session.expunge_all()
    return rows


# ------------------------------------------------------------------------------ single flight


def test_one_re_plan_holds_the_flight_and_a_second_is_refused_at_once(sqlite_engine) -> None:
    with live.single_flight(sqlite_engine) as first:
        assert first is True
        with live.single_flight(sqlite_engine) as second:
            assert second is False
        seen: list[bool] = []

        def other_thread() -> None:
            with live.single_flight(sqlite_engine) as held:
                seen.append(held)

        thread = threading.Thread(target=other_thread)
        thread.start()
        thread.join(5)
        assert seen == [False]
    with live.single_flight(sqlite_engine) as again:
        assert again is True


def test_the_in_transaction_consumer_does_not_solve_while_the_flight_is_held(
    sqlite_engine,
) -> None:
    session = SimpleNamespace(get_bind=lambda: sqlite_engine)
    with live.single_flight(sqlite_engine), pytest.raises(live.ReplanBusy):
        whole_book.WholeBookConsumer().handle(session, [], now_utc=None)


def test_a_drain_that_finds_the_flight_held_leaves_every_delivery_pending(
    factory, sqlite_engine, monkeypatch
) -> None:
    book = Book(monkeypatch)
    _publish(factory, 3)
    with live.single_flight(sqlite_engine):
        assert live.drain(factory, now_utc=NOW) == [
            {"consumer": whole_book.CONSUMER_NAME, "status": "busy"}
        ]
    assert book.solves == 0
    assert {row.status for row in _deliveries(factory)} == {"pending"}
    assert {row.attempts for row in _deliveries(factory)} == {0}


# ------------------------------------------------------------------- out of the delivery claim


def test_the_claim_is_committed_before_the_solve_and_settled_with_the_store(
    factory, monkeypatch
) -> None:
    book = Book(monkeypatch)
    _publish(factory, 4)
    seen: list[list[tuple[str, int, datetime]]] = []
    # What another session reads while the book is solved: the claim is already committed.
    book.during_solve = lambda _n: seen.append(
        [(row.status, row.attempts, row.available_at_utc) for row in _deliveries(factory)]
    )
    summaries = live.drain(factory, now_utc=NOW, clock=lambda: NOW + timedelta(seconds=5))
    lease = (NOW + timedelta(seconds=live.lease_seconds())).replace(tzinfo=None)
    assert seen == [[("pending", 1, lease)] * 4]
    assert [item["processed"] for item in summaries] == [4]
    assert summaries[0]["result"]["status"] == "recorded"
    assert book.stored[0]["price_only"] is True
    assert book.stored[0]["trigger"].endswith("(+3 more)")
    assert {row.status for row in _deliveries(factory)} == {"processed"}


def test_a_crash_between_claim_and_store_is_planned_again_when_the_lease_runs_out(
    factory, monkeypatch
) -> None:
    book = Book(monkeypatch)
    _publish(factory, 2)

    class Crash(BaseException):
        """The process dies: nothing below the claim runs."""

    def crash(_n):
        raise Crash

    book.during_solve = crash
    with pytest.raises(Crash):
        live.drain(factory, now_utc=NOW)
    assert not book.stored
    assert {row.status for row in _deliveries(factory)} == {"pending"}
    # Before the lease runs out nothing is due: the holder may still be planning.
    book.during_solve = None
    assert live.drain(factory, now_utc=NOW + timedelta(minutes=1)) == []
    later = NOW + timedelta(seconds=live.lease_seconds() + 1)
    summaries = live.drain(factory, now_utc=later, clock=lambda: later)
    assert [item["processed"] for item in summaries] == [2]
    assert len(book.stored) == 1
    assert {(row.status, row.attempts) for row in _deliveries(factory)} == {("processed", 2)}


def test_a_store_that_fails_puts_the_batch_back_with_the_outbox_backoff(
    factory, monkeypatch
) -> None:
    Book(monkeypatch)

    def broken(session, solved, **kw):
        raise RuntimeError("the store went away")

    monkeypatch.setattr(whole_book, "store", broken)
    _publish(factory, 2)
    summaries = live.drain(factory, now_utc=NOW, clock=lambda: NOW)
    assert summaries[0]["failed"] == 2
    assert "could not be stored" in summaries[0]["result"]["error"]
    rows = _deliveries(factory)
    assert {row.status for row in rows} == {"failed"}
    assert {row.available_at_utc for row in rows} == {
        (NOW + outbox.backoff(1)).replace(tzinfo=None)
    }


def test_a_delivery_claimed_again_and_again_without_finishing_is_dead(
    factory, monkeypatch
) -> None:
    Book(monkeypatch)
    _publish(factory, 1)
    with factory() as session:
        session.query(MarketEventDeliveryRecord).update({"attempts": outbox.MAX_ATTEMPTS})
        session.commit()
    summaries = live.drain(factory, now_utc=NOW)
    assert summaries[0]["dead"] == 1
    assert [row.status for row in _deliveries(factory)] == ["dead"]


# ------------------------------------------------------------------------------- coalescing


def test_a_burst_during_a_solve_costs_one_more_re_plan_not_one_each(
    factory, monkeypatch
) -> None:
    book = Book(monkeypatch)
    _publish(factory, 3)
    clock = [NOW]

    def burst(solve_number: int) -> None:
        # Price batches arrive while the book is solved: 25 during the first solve, 7 more
        # during the second (they wait for the next drain).
        clock[0] += timedelta(seconds=30)
        count, start = (25, 100) if solve_number == 1 else (7, 200)
        _publish(factory, count, start=start, at=clock[0])

    book.during_solve = burst
    summaries = live.drain(factory, now_utc=NOW, clock=lambda: clock[0])
    assert book.solves == 2
    assert [item["processed"] for item in summaries] == [3, 25]
    pending = [row for row in _deliveries(factory) if row.status == "pending"]
    assert len(pending) == 7
    book.during_solve = None
    assert [item["processed"] for item in live.drain(factory, clock=lambda: clock[0])] == [7]
    assert book.solves == 3


def test_the_outbox_drains_the_re_plan_after_every_other_consumer(factory, monkeypatch) -> None:
    Book(monkeypatch)
    order: list[str] = []

    class Other:
        name = "zz-after-whole-book-by-name"

        def accepts(self, record) -> bool:
            return record.source_id == "src-live-replan"

        def handle(self, session, records, *, now_utc):
            order.append(self.name)
            return {}

    original = live.drain
    monkeypatch.setattr(
        live, "drain", lambda *a, **kw: order.append("whole_book") or original(*a, **kw)
    )
    outbox.register_consumer(Other())
    try:
        _publish(factory, 2)
        outbox.drain(factory, now_utc=NOW)
    finally:
        outbox.unregister_consumer(Other.name)
    assert order[-1] == "whole_book" and Other.name in order
