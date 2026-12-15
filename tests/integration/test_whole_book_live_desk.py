"""The live whole-book re-plan on the seeded desk (``application/whole_book_live``).

Planning out of the delivery claim stores exactly the plan the in-transaction run stores (its
digest and every figure, the notification too).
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

