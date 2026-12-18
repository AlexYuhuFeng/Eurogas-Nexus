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
from tests.support.whole_book_patch import replace_in_run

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
        replace_in_run(monkeypatch, "compose", lambda session, **kw: composed)
        replace_in_run(monkeypatch, "solve", self.solve)
        replace_in_run(monkeypatch, "store", self.store)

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

    replace_in_run(monkeypatch, "store", broken)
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


# --------------------------------------------------------------------------- no silent failure


def _failed_rows(factory):
    from eurogas_nexus.db.models import OptimizationRunRecord

    with factory() as session:
        rows = (
            session.query(OptimizationRunRecord)
            .filter(OptimizationRunRecord.status == live.FAILED_STATUS)
            .order_by(OptimizationRunRecord.created_at_utc)
            .all()
        )
        session.expunge_all()
    return rows


def _told(factory, prefix: str) -> list:
    from eurogas_nexus.db.models import NotificationOutboxRecord

    with factory() as session:
        rows = (
            session.query(NotificationOutboxRecord)
            .filter(NotificationOutboxRecord.dedupe_key.like(f"{prefix}%"))
            .all()
        )
        session.expunge_all()
    return rows


def _not_solved(book: Book, monkeypatch, message: str = "whole-book run not solved: TimeLimit"):
    from eurogas_quant.optimization.whole_book import NotSolved

    def refuse(composed, **kw):
        book.solves += 1
        raise NotSolved(message)

    replace_in_run(monkeypatch, "solve", refuse)
    replace_in_run(monkeypatch, "inputs_digest", lambda composed: "inputs-1")


def test_a_re_plan_the_solver_refuses_is_kept_as_a_failed_row_and_the_batch_is_done(
    factory, monkeypatch
) -> None:
    book = Book(monkeypatch)
    _not_solved(book, monkeypatch)
    _publish(factory, 2)
    summaries = live.drain(factory, now_utc=NOW, clock=lambda: NOW)
    assert summaries[0]["processed"] == 2
    assert summaries[0]["result"]["status"] == "failed"
    rows = _failed_rows(factory)
    assert len(rows) == 1
    row = rows[0]
    assert row.optimization_type == whole_book.OPTIMIZATION_TYPE
    assert row.output_snapshot["reason"] == "NotSolved: whole-book run not solved: TimeLimit"
    assert row.output_snapshot["stage"] == "solve" and row.output_snapshot["count"] == 1
    assert row.input_snapshot["inputs_digest"] == "inputs-1"
    assert row.input_snapshot["events_through_seq"] is not None
    assert row.input_snapshot["trigger"].startswith("price.updated hub:TTF:")
    # A failed row is never the plan in force.
    with factory() as session:
        assert whole_book.latest(session) is None


def test_the_same_failure_on_the_same_inputs_is_counted_in_place_not_a_row_per_tick(
    factory, monkeypatch
) -> None:
    book = Book(monkeypatch)
    _not_solved(book, monkeypatch)
    for minute in range(4):
        at = NOW + timedelta(minutes=minute)
        _publish(factory, 1, start=minute, at=at)
        live.drain(factory, now_utc=at, clock=lambda at=at: at)
    rows = _failed_rows(factory)
    assert len(rows) == 1
    assert rows[0].output_snapshot["count"] == 4
    assert rows[0].output_snapshot["last_at_utc"] == (NOW + timedelta(minutes=3)).isoformat()
    # Other inputs are another row; another reason too.
    replace_in_run(monkeypatch, "inputs_digest", lambda composed: "inputs-2")
    _publish(factory, 1, start=10, at=NOW + timedelta(minutes=5))
    live.drain(factory, now_utc=NOW + timedelta(minutes=5))
    assert len(_failed_rows(factory)) == 2


def test_failed_rows_stay_bounded_while_the_inputs_move_every_tick(factory, monkeypatch) -> None:
    book = Book(monkeypatch)
    _not_solved(book, monkeypatch)
    ticks = live.MAX_OPEN_FAILURES + 5
    for minute in range(ticks):
        at = NOW + timedelta(minutes=minute)
        replace_in_run(monkeypatch, "inputs_digest", lambda composed, m=minute: f"in-{m}")
        _publish(factory, 1, start=minute, at=at)
        live.drain(factory, now_utc=at, clock=lambda at=at: at)
    rows = _failed_rows(factory)
    assert len(rows) == live.MAX_OPEN_FAILURES
    assert sum(row.output_snapshot["count"] for row in rows) == ticks


def test_an_exception_reading_the_book_is_kept_with_its_class_only_and_retried(
    factory, monkeypatch
) -> None:
    Book(monkeypatch)

    def broken(session, **kw):
        raise RuntimeError("password=secret in a connection string")

    replace_in_run(monkeypatch, "compose", broken)
    _publish(factory, 2)
    summaries = live.drain(factory, now_utc=NOW, clock=lambda: NOW)
    assert summaries[0]["failed"] == 2
    row = _failed_rows(factory)[0]
    assert row.output_snapshot["reason"] == "RuntimeError"
    assert row.output_snapshot["stage"] == "read"
    assert row.input_snapshot["inputs_digest"] is None
    assert "secret" not in str(row.output_snapshot) + str(summaries)


def test_a_good_re_plan_closes_the_failures_and_the_read_says_when_it_was_stale(
    factory, monkeypatch
) -> None:
    from eurogas_nexus.application.whole_book_view import plan_view
    from eurogas_nexus.db.repositories.optimization import persist_optimization_run

    with factory() as session:
        persist_optimization_run(
            session, run_id="wb-good", optimization_type=whole_book.OPTIMIZATION_TYPE,
            decision_context="RUNTIME_DECISION", status="COMPLETED",
            input_snapshot={"books": []}, output_snapshot={"plans": []}, source_refs=[],
            warnings=[], created_at_utc=NOW - timedelta(minutes=15),
        )
        session.commit()
    book = Book(monkeypatch)
    _not_solved(book, monkeypatch, "whole-book run not solved: Infeasible")
    _publish(factory, 1)
    live.drain(factory, now_utc=NOW, clock=lambda: NOW)
    _publish(factory, 1, start=5, at=NOW + timedelta(minutes=2))
    live.drain(factory, now_utc=NOW + timedelta(minutes=2))
    with factory() as session:
        view = plan_view(session, now=NOW + timedelta(minutes=3))["plan"]
    assert view["run_id"] == "wb-good"
    assert view["planned_at_utc"] == (NOW - timedelta(minutes=15)).isoformat()
    assert view["stale_since_utc"] == NOW.isoformat()
    assert view["last_attempt_at_utc"] == (NOW + timedelta(minutes=2)).isoformat()
    assert view["last_attempt_status"] == "failed"
    assert view["last_attempt_reason"] == "NotSolved: whole-book run not solved: Infeasible"
    assert view["failed_attempts"] == 2

    replace_in_run(monkeypatch, "solve", book.solve)
    _publish(factory, 1, start=9, at=NOW + timedelta(minutes=4))
    live.drain(factory, now_utc=NOW + timedelta(minutes=4))
    with factory() as session:
        view = plan_view(session, now=NOW + timedelta(minutes=5))["plan"]
    assert view["stale_since_utc"] is None and view["last_attempt_status"] == "completed"
    assert view["last_attempt_at_utc"] == (NOW + timedelta(minutes=4)).isoformat()
    assert view["last_attempt_reason"] is None
    assert _failed_rows(factory)[0].output_snapshot["resolved_at_utc"] is not None


def test_a_book_that_never_planned_says_why_in_the_empty_read(factory, monkeypatch) -> None:
    from eurogas_nexus.application.whole_book_view import plan_view

    book = Book(monkeypatch)
    _not_solved(book, monkeypatch)
    _publish(factory, 1)
    live.drain(factory, now_utc=NOW)
    with factory() as session:
        empty = plan_view(session)["empty"]
    assert empty["code"] == "no_plan" and empty["last_attempt_status"] == "failed"
    assert empty["stale_since_utc"] == NOW.isoformat()


def test_a_plan_stale_past_the_threshold_is_told_once_per_episode(factory, monkeypatch) -> None:
    monkeypatch.setenv(live.STALE_ALERT_ENV, "10")
    book = Book(monkeypatch)
    _not_solved(book, monkeypatch)
    for minute in (0, 5, 11, 12, 30):
        at = NOW + timedelta(minutes=minute)
        _publish(factory, 1, start=minute, at=at)
        live.drain(factory, now_utc=at, clock=lambda at=at: at)
        assert len(_told(factory, "whole_book_stale:")) == (0 if minute < 10 else 1)
    told = _told(factory, "whole_book_stale:")[0]
    assert told.severity == "warning"
    assert "since 09:42 UTC" in told.title
    assert "NotSolved" in told.body and "no plan is kept yet" in told.body.casefold()
    # Nothing new to plan: the check still runs on the idle drain, and still tells once.
    live.drain(factory, now_utc=NOW + timedelta(minutes=40))
    assert len(_told(factory, "whole_book_stale:")) == 1


def test_the_stale_alert_threshold_is_a_bounded_setting(monkeypatch) -> None:
    monkeypatch.delenv(live.STALE_ALERT_ENV, raising=False)
    assert live.stale_alert_after() == timedelta(minutes=15)
    monkeypatch.setenv(live.STALE_ALERT_ENV, "0")
    assert live.stale_alert_after() == timedelta(minutes=1)
    monkeypatch.setenv(live.STALE_ALERT_ENV, "not a number")
    assert live.stale_alert_after() == timedelta(minutes=15)


# ------------------------------------------------------------------------- the refresh row


def test_a_refresh_row_moved_since_it_was_read_is_not_written_over(factory) -> None:
    from eurogas_nexus.db.models import OptimizationRunRecord
    from eurogas_nexus.db.repositories.optimization import persist_optimization_run

    with factory() as session:
        persist_optimization_run(
            session, run_id="wb-refresh", optimization_type=whole_book.OPTIMIZATION_TYPE,
            decision_context="RUNTIME_DECISION", status="COMPLETED",
            input_snapshot={"trigger": "before"}, output_snapshot={"refresh": True, "n": 0},
            source_refs=[], warnings=[], created_at_utc=NOW,
        )
        session.commit()
    with factory() as reader, factory() as other:
        row = reader.get(OptimizationRunRecord, "wb-refresh")
        assert row.output_snapshot["n"] == 0
        # Another writer takes the row over after this one read it.
        moved = other.get(OptimizationRunRecord, "wb-refresh")
        assert whole_book._take_over(
            other, moved, {"trigger": "other"}, {"refresh": True, "n": 1}, [], [],
            NOW + timedelta(seconds=1),
        )
        other.commit()
        assert not whole_book._take_over(
            reader, row, {"trigger": "late"}, {"refresh": True, "n": 2}, [], [],
            NOW + timedelta(seconds=2),
        )
        reader.commit()
    with factory() as session:
        kept = session.get(OptimizationRunRecord, "wb-refresh")
        assert kept.output_snapshot["n"] == 1 and kept.input_snapshot["trigger"] == "other"



def test_the_re_plan_and_what_if_budgets_are_bounded_settings(monkeypatch) -> None:
    from eurogas_nexus.application import whole_book_what_if as what_if

    monkeypatch.delenv(live.REPLAN_BUDGET_ENV, raising=False)
    monkeypatch.delenv(what_if.WHAT_IF_BUDGET_ENV, raising=False)
    assert live.replan_budget() == 120.0 and what_if.what_if_budget() == 60.0
    assert live.lease_seconds() == 2 * 120.0 + 60.0
    monkeypatch.setenv(live.REPLAN_BUDGET_ENV, "1")
    monkeypatch.setenv(what_if.WHAT_IF_BUDGET_ENV, "100000")
    assert live.replan_budget() == 10.0 and what_if.what_if_budget() == 600.0
