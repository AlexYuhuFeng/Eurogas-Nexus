"""The live whole-book re-plan on the seeded desk (``application/whole_book_live``).

Planning out of the delivery claim stores exactly the plan the in-transaction run stores (its
digest and every figure, the notification too); a time budget that runs out after the best
plan keeps that plan and marks what was not worked out; one that runs out before it keeps the
last good plan and a failed row.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from eurogas_nexus.application import market_event_capture as capture
from eurogas_nexus.application import market_events as outbox
from eurogas_nexus.application import whole_book_live as live
from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.application.whole_book_view import plan_view
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import NotificationOutboxRecord, OptimizationRunRecord
from eurogas_nexus.optimization import whole_book as engine_module

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
#: What differs between two runs of the same book by design: when it took and which
#: snapshot row holds its prices.
_VOLATILE = {"timing", "snapshot_id"}


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_whole_book_live", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _desk(path: Path):
    url = f"sqlite+pysqlite:///{path.as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        _seed_module().seed(session, NOW, history_days=5)
        session.commit()
    return engine


@pytest.fixture()
def desk(tmp_path, monkeypatch):
    engine = _desk(tmp_path / "desk.sqlite")
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", str(engine.url))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    # The seeded prices are simulated: the firm's worker reads them only with demo marks on.
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "1")
    return engine


def _clean(value):
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items() if key not in _VOLATILE}
    if isinstance(value, list):
        return [_clean(item) for item in value]
    return value


def _kept(engine) -> dict:
    with Session(engine) as session:
        runs = (
            session.query(OptimizationRunRecord)
            .filter(OptimizationRunRecord.optimization_type == whole_book.OPTIMIZATION_TYPE)
            .order_by(OptimizationRunRecord.created_at_utc)
            .all()
        )
        told = (
            session.query(NotificationOutboxRecord)
            .filter(NotificationOutboxRecord.dedupe_key.like("whole_book:%"))
            .all()
        )
        return {
            "runs": [
                (row.status, _clean(row.input_snapshot), _clean(row.output_snapshot),
                 row.warnings)
                for row in runs
            ],
            "told": sorted((item.dedupe_key, item.title, item.body) for item in told),
        }


def test_the_live_drain_stores_exactly_the_plan_the_in_transaction_run_stores(
    desk, tmp_path
) -> None:
    other = _desk(tmp_path / "other.sqlite")
    with Session(other) as session:
        capture.capture(session, now_utc=NOW)
        session.commit()
        before = outbox.process(session, whole_book.CONSUMER_NAME, now_utc=NOW, limit=5000)
        session.commit()
    with Session(desk) as session:
        capture.capture(session, now_utc=NOW)
        session.commit()
    summaries = live.drain(sessionmaker(desk), now_utc=NOW)

    assert [item["processed"] for item in summaries] == [before["processed"]]
    assert summaries[0]["result"]["status"] == before["result"]["status"] == "recorded"
    assert summaries[0]["result"]["digest"] == before["result"]["digest"]
    live_kept, kept = _kept(desk), _kept(other)
    assert len(live_kept["runs"]) == 1 and len(live_kept["told"]) == 1
    assert live_kept == kept
    with Session(desk) as session:
        view = plan_view(session)["plan"]
    assert view["stale_since_utc"] is None and view["last_attempt_status"] == "completed"
    assert "not_computed_in_time" not in view


def _out_of_time_after(calls: int, monkeypatch) -> None:
    """The budget runs out once the run's ``calls``-th whole-book plan is solved."""

    clock = [0.0]
    solved = [0]
    original = whole_book.optimise

    def timed(book):
        result = original(book)
        solved[0] += 1
        if solved[0] == calls:
            clock[0] += 1e6
        return result

    monkeypatch.setattr(engine_module, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(whole_book, "optimise", timed)


def test_what_the_budget_leaves_unworked_after_the_best_plan_is_marked_not_nothing(
    desk, monkeypatch
) -> None:
    with Session(desk) as session:
        full = whole_book.rerun(session, trigger="manual", now=NOW)
        assert full["status"] == "recorded"
        stored = whole_book.latest(session).output_snapshot
        session.rollback()
    costed = [row for row in stored["now"]["steps"] if row["costed"]]
    assert costed, "the seeded desk has steps the run costs one by one"

    _out_of_time_after(1, monkeypatch)
    with Session(desk) as session:
        late = whole_book.rerun(session, trigger="manual", now=NOW, budget=120.0)
        session.commit()
        out = whole_book.latest(session).output_snapshot
        view = plan_view(session)["plan"]

    assert late["status"] == "recorded"
    # The best plan, its levels and what each outage costs are the plan solved in time.
    assert _clean(out["plans"]) == _clean(stored["plans"])
    assert out["restrictions"] == stored["restrictions"]
    assert out["not_computed_in_time"]["steps"] == len(costed)
    unworked = [row for row in out["now"]["steps"] if row.get("not_in_time")]
    assert len(unworked) == len(costed)
    assert all(row["worth"] is None and not row["costed"] for row in unworked)
    assert view["not_computed_in_time"] == out["not_computed_in_time"]
    assert sum(1 for row in view["now"]["steps"] if row.get("not_in_time")) == len(costed)
    with Session(desk) as session:
        told = (
            session.query(NotificationOutboxRecord)
            .filter(NotificationOutboxRecord.dedupe_key.like("whole_book:%"))
            .one()
        )
    assert f"Not worked out in time: the worth of {len(costed)} steps." in told.body


def test_a_best_plan_not_solved_within_the_budget_is_a_failed_run(desk, monkeypatch) -> None:
    import time
    from types import SimpleNamespace

    slept = [0.0]
    monkeypatch.setattr(
        whole_book,
        "_time",
        SimpleNamespace(perf_counter=lambda: time.perf_counter() + slept[0]),
    )
    original = whole_book.compose

    def slow_read(session, **kw):
        composed = original(session, **kw)
        slept[0] += 121.0  # the read took the whole budget
        return composed

    monkeypatch.setattr(whole_book, "compose", slow_read)
    with Session(desk) as session:
        outcome = whole_book.rerun(session, trigger="manual", now=NOW, budget=120.0)
        session.commit()
        assert outcome["status"] == "failed" and outcome["stage"] == "budget"
        assert outcome["reason"] == "BudgetSpent: the plan was not solved within 120 s"
        assert whole_book.latest(session) is None
        empty = plan_view(session)["empty"]
    assert empty["code"] == "no_plan" and empty["last_attempt_status"] == "failed"

