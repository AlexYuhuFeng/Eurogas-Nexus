"""The live whole-book re-plan (``application/whole_book_live``): single flight, out of the
delivery claim, failures recorded, a time budget. A stub solver stands in for the book."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine

from eurogas_nexus.application import whole_book_live as live
from eurogas_nexus.application import whole_book_run as whole_book


@pytest.fixture()
def sqlite_engine(tmp_path):
    return create_engine(f"sqlite+pysqlite:///{(tmp_path / 'live.sqlite').as_posix()}")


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
