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
* **Triggers coalesce.** The mark that something arrived is the outbox itself: the pending
  ``whole_book`` deliveries. The holder claims *every* delivery due, plans once for the lot,
  then claims again: what arrived during the solve is planned once more, reading the state
  as it then is, and the holder stops after :data:`ROUNDS` re-plans. N price batches during
  a solve cost one extra re-plan, not N; what arrives during the last round waits for the
  next drain.
* **Nothing is solved inside the delivery claim.** One re-plan is three transactions:

  1. *claim* (short): take the due deliveries (``FOR UPDATE SKIP LOCKED`` on PostgreSQL),
     lease them (``available_at_utc`` moved :func:`lease_seconds` ahead, one attempt
     counted), link the batch's outages, name the trigger; commit. The row locks go here.
  2. *read*: compose the book in a session of its own, closed before the solve; then solve
     with no transaction open.
  3. *store*: decide and keep the run and the notification (``whole_book_run.store``, with
     its notification dedup) and mark the leased deliveries processed, in one transaction.

  Failure windows. A crash (or a lost connection) after 1 and before 3 commits leaves the
  deliveries pending with their lease: when it runs out they are due again and the next
  drain re-plans from the state then, so a plan is late, never silently missing; a delivery
  claimed :data:`~eurogas_nexus.application.market_events.MAX_ATTEMPTS` times without ever
  finishing is ``dead`` and named in the outbox status. A failure inside 3 rolls back the
  run row and the processed marks together, and the deliveries are put back with the
  outbox's backoff. The lease is longer than a re-plan may take, so the holder is never
  overtaken while it plans; the flight holds the others off anyway. A delivery superseded by
  a newer revision of its event while leased stays superseded (the newer one is planned).
"""

from __future__ import annotations

import threading
import time as _time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from eurogas_nexus.application.whole_book_run import CONSUMER_NAME

#: The advisory lock's name (``scheduler_lease.advisory_key`` makes the key from it).
FLIGHT_LOCK_NAME = f"whole-book-replan:{CONSUMER_NAME}"
#: Re-plans one holder runs before it hands the flight back: the one for what was due, and
#: one more for what arrived during it.
ROUNDS = 2
#: Deliveries one claim takes at most (every one is planned in the same re-plan).
CLAIM_LIMIT = 5000
#: How long a claim's lease lasts: longer than a re-plan may take.
LEASE_SECONDS = 600.0
_CHUNK = 500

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


# ------------------------------------------------------------------------------- the drain


def _wall() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


@dataclass(frozen=True)
class Claim:
    """The deliveries one re-plan answers, as plain data (no session holds them)."""

    seqs: tuple[int, ...]
    trigger: str
    price_only: bool
    through_seq: int
    dead: int = 0


def lease_seconds() -> float:
    """How long a claim is leased for."""

    return LEASE_SECONDS


def claim(session_factory, *, now: datetime) -> Claim | None:
    """Lease every due delivery of the consumer and name the batch; commits. ``None`` when
    nothing is due."""

    from eurogas_nexus.application import market_events
    from eurogas_nexus.application import whole_book_run as whole_book

    with session_factory() as session:
        rows = market_events._due(session, CONSUMER_NAME, now, CLAIM_LIMIT)
        if not rows:
            return None
        lease_until = now + timedelta(seconds=lease_seconds())
        taken, dead = [], 0
        for delivery, event in rows:
            if (delivery.attempts or 0) >= market_events.MAX_ATTEMPTS:
                # Claimed that often and never finished: a re-plan that dies every time.
                delivery.status = market_events.DEAD
                delivery.last_error = "claimed for a re-plan that never finished"
                dead += 1
                continue
            delivery.attempts = (delivery.attempts or 0) + 1
            delivery.status = market_events.PENDING
            delivery.available_at_utc = lease_until
            taken.append(event)
        if not taken:
            session.commit()
            return Claim((), "", False, 0, dead)
        trigger, price_only = whole_book.prepare(session, taken, now=now)
        found = Claim(
            tuple(sorted(event.seq for event in taken)),
            trigger,
            price_only,
            max(event.seq for event in taken),
            dead,
        )
        session.commit()
    return found


def _settle(
    session,
    seqs: tuple[int, ...],
    *,
    finished: datetime,
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> dict[str, int]:
    """Mark the leased deliveries processed (``result``) or put them back for a retry with the
    outbox's backoff (``error``). A delivery superseded meanwhile is left as it is."""

    from eurogas_nexus.application import market_events
    from eurogas_nexus.db.models import MarketEventDeliveryRecord

    counts = {"processed": 0, "failed": 0, "dead": 0}
    notified = bool((result or {}).pop("notified", False)) if result is not None else False
    for start in range(0, len(seqs), _CHUNK):
        rows = (
            session.query(MarketEventDeliveryRecord)
            .filter(MarketEventDeliveryRecord.consumer == CONSUMER_NAME)
            .filter(MarketEventDeliveryRecord.event_seq.in_(seqs[start : start + _CHUNK]))
            .filter(MarketEventDeliveryRecord.status.in_(market_events._DUE))
            .all()
        )
        for delivery in rows:
            if error is None:
                delivery.status = market_events.PROCESSED
                delivery.processed_at_utc = finished
                delivery.notified_at_utc = finished if notified else None
                delivery.last_error = None
                delivery.result_json = result
                counts["processed"] += 1
            elif (delivery.attempts or 0) >= market_events.MAX_ATTEMPTS:
                delivery.status = market_events.DEAD
                delivery.last_error = error
                counts["dead"] += 1
            else:
                delivery.status = market_events.FAILED
                delivery.last_error = error
                delivery.available_at_utc = finished + market_events.backoff(
                    delivery.attempts or 1
                )
                counts["failed"] += 1
    session.flush()
    return counts


def replan(
    session_factory,
    taken: Claim,
    *,
    now: datetime,
    clock: Callable[[], datetime] = _wall,
) -> dict[str, Any]:
    """Read, solve and store one re-plan for a claim (three transactions)."""

    from eurogas_nexus.application import whole_book_run as whole_book
    from eurogas_nexus.optimization.whole_book import NotSolved

    summary: dict[str, Any] = {
        "consumer": CONSUMER_NAME,
        "claimed": len(taken.seqs) + taken.dead,
        "processed": 0,
        "failed": 0,
        "dead": taken.dead,
        "result": None,
    }
    if not taken.seqs:
        return summary
    started = _time.perf_counter()
    solved = None
    outcome: dict[str, Any] | None = None
    error: str | None = None
    try:
        with session_factory() as session:
            composed = whole_book.compose(session, now=now)
            session.rollback()
        read_ms = (_time.perf_counter() - started) * 1000.0
        if composed.empty:
            outcome = {"status": "empty"}
        else:
            solved = whole_book.solve(composed, read_ms=read_ms, started=started)
    except (ValueError, NotSolved) as exc:
        outcome = {"status": "skipped", "reason": f"{type(exc).__name__}: {exc}"[:300]}
    except Exception as exc:  # noqa: BLE001 - retried with the outbox's backoff
        error = f"{type(exc).__name__}: re-plan failed before it was stored"[:300]
    try:
        with session_factory() as session:
            if solved is not None:
                outcome = whole_book.store(
                    session, solved, trigger=taken.trigger, now=now, price_only=taken.price_only
                )
            result = None
            if outcome is not None:
                result = outcome | {
                    "events": len(taken.seqs),
                    "notified": bool(outcome.get("notified")),
                }
            counts = _settle(
                session,
                taken.seqs,
                finished=max(_aware(clock()), now),
                result=None if result is None else dict(result),
                error=error,
            )
            session.commit()
    except Exception as exc:  # noqa: BLE001 - put the batch back; the lease covers the rest
        error = f"{type(exc).__name__}: re-plan could not be stored"[:300]
        result = None
        with session_factory() as session:
            counts = _settle(session, taken.seqs, finished=max(_aware(clock()), now), error=error)
            session.commit()
    summary.update(counts)
    summary["dead"] += taken.dead
    summary["result"] = result if error is None else {"error": error}
    return summary


def drain(
    session_factory,
    *,
    now_utc: datetime | None = None,
    rounds: int = ROUNDS,
    clock: Callable[[], datetime] = _wall,
) -> list[dict[str, Any]]:
    """Re-plan the whole book for what is due, out of the delivery claim, one at a time.

    Args:
        session_factory: Zero-argument callable returning a SQLAlchemy session.
        now_utc: The instant the first claim's deliveries must be due by (default now).
        rounds: Re-plans at most while the flight is held (the first, and one for what
            arrived during it).
        clock: The wall clock (tests fix it): later rounds and the processed times read it.

    Returns:
        One summary per re-plan, as ``market_events.process`` gives one per batch;
        ``[{"consumer", "status": "busy"}]`` when another re-plan holds the flight.
    """

    probe = session_factory()
    try:
        bind = probe.get_bind()
    finally:
        probe.close()
    summaries: list[dict[str, Any]] = []
    with single_flight(bind) as held:
        if not held:
            return [{"consumer": CONSUMER_NAME, "status": "busy"}]
        for index in range(rounds):
            now = _aware(now_utc) if index == 0 and now_utc is not None else _aware(clock())
            if now_utc is not None:
                now = max(now, _aware(now_utc))
            taken = claim(session_factory, now=now)
            if taken is None:
                break
            summaries.append(replan(session_factory, taken, now=now, clock=clock))
    return summaries


__all__ = [
    "CLAIM_LIMIT",
    "FLIGHT_LOCK_NAME",
    "LEASE_SECONDS",
    "ROUNDS",
    "Claim",
    "ReplanBusy",
    "claim",
    "drain",
    "lease_seconds",
    "replan",
    "single_flight",
]
