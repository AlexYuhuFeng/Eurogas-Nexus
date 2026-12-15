"""The live whole-book re-plan: one at a time, out of the delivery claim, never silent.

``application/whole_book_run`` plans the book and decides what is kept and told. This module
is when and how the live re-plan runs:

* **Single flight.** One whole-book re-plan runs at a time across every process that drains
  the outbox (the scheduler, the ``market-events-worker``, the demo's market-events loop).
  On PostgreSQL the flight is a session-level advisory lock (``pg_try_advisory_lock``) on a
  connection held in autocommit for the re-plan (``scheduler_lease.AdvisoryLease``): no
  transaction stays open while the book is solved, and the lock goes with the connection if
  the process dies. In each process an in-process lock comes first, so two threads of one
  process do not open a second connection to find out. The plan is one plan of every book,
  so the key is the consumer's alone. A caller that finds the flight held does not wait and
  does not solve: what it would have planned is still pending in the outbox, and the holder
  (or the next drain) plans it.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from eurogas_nexus.application.whole_book_run import CONSUMER_NAME

#: The advisory lock's name (``scheduler_lease.advisory_key`` makes the key from it).
FLIGHT_LOCK_NAME = f"whole-book-replan:{CONSUMER_NAME}"

_LOCAL = threading.Lock()


class ReplanBusy(RuntimeError):
    """Another whole-book re-plan holds the flight."""


def _engine(bind: Any) -> Any:
    """The engine behind a session's bind (an engine, or a connection of one)."""

    return getattr(bind, "engine", bind)


@contextmanager
def single_flight(bind: Any) -> Iterator[bool]:
    """Hold the whole-book re-plan for the block; yields False (at once) when another holds it.

    Args:
        bind: A session's bind (``session.get_bind()``) or an engine.
    """

    if not _LOCAL.acquire(blocking=False):
        yield False
        return
    lease = None
    try:
        if _engine(bind).dialect.name == "postgresql":
            from eurogas_nexus.application.scheduler_lease import AdvisoryLease

            lease = AdvisoryLease(_engine(bind), FLIGHT_LOCK_NAME)
            if not lease.acquire():
                lease = None
                yield False
                return
        yield True
    finally:
        if lease is not None:
            lease.release()
        _LOCAL.release()


__all__ = ["FLIGHT_LOCK_NAME", "ReplanBusy", "single_flight"]
