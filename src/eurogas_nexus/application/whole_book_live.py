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
* **No silent failure.** A re-plan that fails (the book cannot be read, the solver gives no
  plan, the time budget runs out) keeps a row of its own in ``optimization_runs`` (type
  ``whole_book``, status ``FAILED``): the stage, the reason (bounded; an exception that is not
  the engine's own is named by its class alone), what it read (``inputs_digest``, the last
  event it answered) and when. The same failure on the same inputs is counted in place, and
  one failure episode keeps at most :data:`MAX_OPEN_FAILURES` rows however often prices
  move. The plan in force stays the last good one; its read carries since when re-planning
  has failed and the last attempt (:func:`attempt_state`), and the desk is alerted once per
  episode when that has lasted longer than :func:`stale_alert_after`. The next good re-plan
  closes the episode. A failure the solver gives answers its batch (planning the same book
  again gives the same answer; the next change re-plans); any other is retried with the
  outbox's backoff as well.
* **A wall-clock budget.** One live re-plan may take :func:`replan_budget` in all, the read
  included (``optimization.whole_book.deadline``: each linear programme runs for what is
  left, never more than its own limit). The best plan is solved first; what is kept beside
  it (what moving takes gains, the contract endings, the steps' worth) is worked out in what
  is left, and what was not is stored as ``not_computed_in_time`` and shown so, never as
  nothing. The plan is stored once, when that is done or the budget is spent: the digest the
  desk is told on holds the endings that pay, so storing the best plan alone first would
  tell the desk twice. A best plan not solved in time is a failed re-plan (stage
  ``budget``). The claim's lease (:func:`lease_seconds`) is twice the budget and a minute.
"""

from __future__ import annotations

import os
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
REPLAN_BUDGET_ENV = "EUROGAS_NEXUS_WHOLE_BOOK_REPLAN_BUDGET_SECONDS"
REPLAN_BUDGET_DEFAULT_SECONDS = 120.0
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


# ------------------------------------------------------------------------- failed attempts

#: The status of a re-plan that failed (a stored plan is ``COMPLETED``).
FAILED_STATUS = "FAILED"
#: Open failed rows one episode keeps at most: past this a failure with inputs not seen yet
#: updates the newest row with the same reason (the inputs move with every price tick).
MAX_OPEN_FAILURES = 20
_REASON_CHARS = 300
STALE_ALERT_ENV = "EUROGAS_NEXUS_WHOLE_BOOK_STALE_ALERT_MINUTES"
STALE_ALERT_DEFAULT_MINUTES = 15


def _setting(raw: str | None, default: float, *, low: float, high: float) -> float:
    """A numeric setting of the config contract as read, held within its bounds."""

    raw = (raw or "").strip()
    try:
        value = float(raw) if raw else float(default)
    except ValueError:
        value = float(default)
    return min(max(value, low), high)


def stale_alert_after() -> timedelta:
    """How long the plan may go without a good re-plan before the desk is alerted
    (``EUROGAS_NEXUS_WHOLE_BOOK_STALE_ALERT_MINUTES``, 1 to 1440, default 15)."""

    raw = os.environ.get(STALE_ALERT_ENV)
    return timedelta(minutes=_setting(raw, STALE_ALERT_DEFAULT_MINUTES, low=1, high=1440))


def failure_reason(exc: BaseException) -> str:
    """What a failure says, bounded and free of anything but the engine's own words.

    The solver's and the book's own refusals (``ValueError``, ``NotSolved``) are the
    product's messages and are kept; any other exception (a database error carries its SQL
    and parameters) is named by its class alone.
    """

    from eurogas_quant.optimization.whole_book import NotSolved

    if isinstance(exc, (ValueError, NotSolved)):
        return f"{type(exc).__name__}: {exc}"[:_REASON_CHARS]
    return f"{type(exc).__name__}"[:_REASON_CHARS]


def _failed_rows(session, limit: int = MAX_OPEN_FAILURES * 2) -> list:
    from eurogas_nexus.application.whole_book_run import OPTIMIZATION_TYPE
    from eurogas_nexus.db.models import OptimizationRunRecord

    return (
        session.query(OptimizationRunRecord)
        .filter(OptimizationRunRecord.optimization_type == OPTIMIZATION_TYPE)
        .filter(OptimizationRunRecord.status == FAILED_STATUS)
        .order_by(OptimizationRunRecord.created_at_utc.desc())
        .limit(limit)
        .all()
    )


def _open(row) -> bool:
    return not (row.output_snapshot or {}).get("resolved_at_utc")


def record_failure(
    session,
    *,
    stage: str,
    reason: str,
    inputs_digest: str | None,
    trigger: str,
    now: datetime,
    through_seq: int | None = None,
) -> dict[str, Any]:
    """Keep a failed re-plan (commit is the caller's): one row per distinct inputs and reason
    while the failures last, counted and timed in place when it repeats.

    The plan in force stays the last good one: a failed row is never read as a plan
    (``whole_book_run.latest``, ``whole_book_view.plan_view``).
    """

    from uuid import uuid4

    from eurogas_nexus.application.whole_book_run import OPTIMIZATION_TYPE
    from eurogas_nexus.db.repositories.optimization import persist_optimization_run

    moment = _aware(now)
    reason = reason[:_REASON_CHARS]
    open_rows = [row for row in _failed_rows(session) if _open(row)]
    same = next(
        (
            row
            for row in open_rows
            if (row.output_snapshot or {}).get("reason") == reason
            and (row.input_snapshot or {}).get("inputs_digest") == inputs_digest
        ),
        None,
    )
    if same is None and len(open_rows) >= MAX_OPEN_FAILURES:
        same = next(
            (row for row in open_rows if (row.output_snapshot or {}).get("reason") == reason),
            None,
        )
    if same is not None:
        out = dict(same.output_snapshot or {})
        given = dict(same.input_snapshot or {})
        if given.get("inputs_digest") != inputs_digest:
            out["inputs_seen"] = int(out.get("inputs_seen") or 1) + 1
            given["inputs_digest"] = inputs_digest
        given["trigger"] = trigger[:160]
        if through_seq is not None:
            given["events_through_seq"] = through_seq
        out["count"] = int(out.get("count") or 1) + 1
        out["last_at_utc"] = moment.isoformat()
        same.input_snapshot = given
        same.output_snapshot = out
        session.flush()
        return {"run_id": same.run_id, "count": out["count"], "new": False}
    run_id = f"wbf-{uuid4().hex[:24]}"
    persist_optimization_run(
        session,
        run_id=run_id,
        optimization_type=OPTIMIZATION_TYPE,
        decision_context="RUNTIME_DECISION",
        status=FAILED_STATUS,
        input_snapshot={
            "trigger": trigger[:160],
            "as_of_utc": moment.isoformat(),
            "inputs_digest": inputs_digest,
            "events_through_seq": through_seq,
        },
        output_snapshot={
            "failed": True,
            "stage": stage,
            "reason": reason,
            "count": 1,
            "inputs_seen": 1,
            "first_at_utc": moment.isoformat(),
            "last_at_utc": moment.isoformat(),
            "resolved_at_utc": None,
        },
        source_refs=[],
        warnings=[],
        created_at_utc=moment,
    )
    return {"run_id": run_id, "count": 1, "new": True}


def resolve_failures(session, *, now: datetime) -> int:
    """Close the open failed rows: a re-plan has succeeded (commit is the caller's)."""

    resolved = 0
    for row in _failed_rows(session):
        if _open(row):
            row.output_snapshot = dict(row.output_snapshot or {}) | {
                "resolved_at_utc": _aware(now).isoformat()
            }
            resolved += 1
    if resolved:
        session.flush()
    return resolved


def _instant(text: Any) -> datetime | None:
    if not text:
        return None
    try:
        return _aware(datetime.fromisoformat(str(text)))
    except ValueError:
        return None


def attempt_state(session, *, planned_at: datetime | None) -> dict[str, Any]:
    """The re-plan's last attempt beside the plan in force, for the plan's read.

    ``stale_since_utc``: when the first re-plan failed since the plan in force (``None``
    while re-plans succeed); ``last_attempt_at_utc``, ``last_attempt_status``
    (``completed`` or ``failed``) and ``last_attempt_reason`` (a failure's, bounded);
    ``failed_attempts``: how many re-plans failed since the plan in force.
    """

    rows = _failed_rows(session)
    open_rows = [row for row in rows if _open(row)]
    if open_rows:
        newest = max(
            open_rows,
            key=lambda row: _instant((row.output_snapshot or {}).get("last_at_utc"))
            or _aware(row.created_at_utc),
        )
        first = min(
            _instant((row.output_snapshot or {}).get("first_at_utc"))
            or _aware(row.created_at_utc)
            for row in open_rows
        )
        out = newest.output_snapshot or {}
        return {
            "stale_since_utc": first.isoformat(),
            "last_attempt_at_utc": out.get("last_at_utc"),
            "last_attempt_status": "failed",
            "last_attempt_reason": out.get("reason"),
            "failed_attempts": sum(int((row.output_snapshot or {}).get("count") or 1)
                                   for row in open_rows),
        }
    times = [planned_at] if planned_at is not None else []
    times += [
        found
        for row in rows
        if (found := _instant((row.output_snapshot or {}).get("resolved_at_utc"))) is not None
    ]
    last = max((_aware(item) for item in times), default=None)
    return {
        "stale_since_utc": None,
        "last_attempt_at_utc": None if last is None else last.isoformat(),
        "last_attempt_status": None if last is None else "completed",
        "last_attempt_reason": None,
        "failed_attempts": 0,
    }


def failed(
    session,
    exc: BaseException,
    *,
    composed: Any,
    trigger: str,
    now: datetime,
    through_seq: int | None = None,
) -> dict[str, Any]:
    """Keep a failed re-plan and alert when the plan has been stale too long (commit is the
    caller's); the outcome a consumer reports."""

    from eurogas_nexus.application.whole_book_run import inputs_digest
    from eurogas_quant.optimization.whole_book import BudgetSpent

    stage = "read" if composed is None else "solve"
    reason = failure_reason(exc)
    if isinstance(exc, BudgetSpent):
        # One reason for every run out of time, whichever solve it ran out in.
        stage = "budget"
        reason = f"BudgetSpent: the plan was not solved within {replan_budget():g} s"
    kept = record_failure(
        session,
        stage=stage,
        reason=reason,
        inputs_digest=None if composed is None else inputs_digest(composed),
        trigger=trigger,
        now=now,
        through_seq=through_seq,
    )
    alerted = alert_if_stale(session, now=now)
    return {
        "status": "failed",
        "stage": stage,
        "reason": reason,
        "run_id": kept["run_id"],
        "failures": kept["count"],
        "stale_alerted": alerted,
    }


def alert_if_stale(session, *, now: datetime) -> bool:
    """Tell the desk once when re-plans have failed for longer than :func:`stale_alert_after`
    (the notification outbox, deduplicated per failure episode); True when told."""

    from eurogas_nexus.application.alert_routing import addressed_line, route_for
    from eurogas_nexus.application.notifications import queue_notification
    from eurogas_nexus.application.whole_book_run import latest

    open_rows = [row for row in _failed_rows(session) if _open(row)]
    if not open_rows:
        return False
    moment = _aware(now)
    oldest = min(open_rows, key=lambda row: _aware(row.created_at_utc))
    state = attempt_state(session, planned_at=None)
    since = _instant(state["stale_since_utc"]) or _aware(oldest.created_at_utc)
    if moment - since < stale_alert_after():
        return False
    plan = latest(session)
    planned = (
        "no plan is kept yet"
        if plan is None
        else f"the plan shown is the last good one, of "
        f"{_aware(plan.created_at_utc):%d %b %H:%M} UTC"
    )
    route = route_for("physical")
    return queue_notification(
        session,
        category=route.notification_category,
        severity="warning",
        title=f"Whole-book plan not re-planned since {since:%H:%M} UTC",
        body=(
            f"Re-planning the whole book has failed since {since:%d %b %H:%M} UTC "
            f"({state['failed_attempts']} attempts, the last at "
            f"{(_instant(state['last_attempt_at_utc']) or moment):%H:%M} UTC): "
            f"{state['last_attempt_reason']}. {planned[0].upper()}{planned[1:]}.\n\n"
            + addressed_line(route)
        ),
        dedupe_key=f"whole_book_stale:{oldest.run_id}",
        now=moment,
    )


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


def replan_budget() -> float:
    """The wall-clock time one live re-plan may take, read and secondary passes included
    (``EUROGAS_NEXUS_WHOLE_BOOK_REPLAN_BUDGET_SECONDS``, 10 to 1800, default 120)."""

    raw = os.environ.get(REPLAN_BUDGET_ENV)
    return _setting(raw, REPLAN_BUDGET_DEFAULT_SECONDS, low=10, high=1800)


def lease_seconds() -> float:
    """How long a claim is leased for: twice the budget and a minute, so a re-plan that
    keeps to its budget is never taken over while it stores."""

    return 2 * replan_budget() + 60.0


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
    from eurogas_quant.optimization.whole_book import NotSolved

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
    solved = composed = None
    outcome: dict[str, Any] | None = None
    error: str | None = None
    failure: BaseException | None = None
    try:
        with session_factory() as session:
            composed = whole_book.compose(session, now=now)
            session.rollback()
        read_ms = (_time.perf_counter() - started) * 1000.0
        if not composed.empty:
            solved = whole_book.solve(
                composed, read_ms=read_ms, started=started, budget=replan_budget()
            )
    except (ValueError, NotSolved) as exc:
        # The book cannot be planned as it stands: planning it again gives the same answer,
        # so the batch is done; the failure is kept and the next change re-plans.
        failure = exc
    except Exception as exc:  # noqa: BLE001 - kept, and retried with the outbox's backoff
        failure = exc
        error = f"{failure_reason(exc)}: re-plan failed before it was stored"[:_REASON_CHARS]
    try:
        with session_factory() as session:
            if failure is not None:
                outcome = failed(
                    session,
                    failure,
                    composed=composed,
                    trigger=taken.trigger,
                    now=now,
                    through_seq=taken.through_seq,
                )
            else:
                outcome = (
                    {"status": "empty"}
                    if solved is None
                    else whole_book.store(
                        session,
                        solved,
                        trigger=taken.trigger,
                        now=now,
                        price_only=taken.price_only,
                    )
                )
                resolve_failures(session, now=now)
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
        error = f"{failure_reason(exc)}: re-plan could not be stored"[:_REASON_CHARS]
        result = None
        with session_factory() as session:
            counts = _settle(session, taken.seqs, finished=max(_aware(clock()), now), error=error)
            try:
                with session.begin_nested():
                    record_failure(
                        session,
                        stage="store",
                        reason=failure_reason(exc),
                        inputs_digest=None,
                        trigger=taken.trigger,
                        now=now,
                        through_seq=taken.through_seq,
                    )
            except Exception:  # noqa: BLE001 - the batch going back comes first
                pass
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
                if index == 0:
                    # Nothing to plan: still say so when the plan has gone stale too long.
                    with session_factory() as session:
                        if alert_if_stale(session, now=now):
                            session.commit()
                break
            summaries.append(replan(session_factory, taken, now=now, clock=clock))
    return summaries


__all__ = [
    "CLAIM_LIMIT",
    "FAILED_STATUS",
    "FLIGHT_LOCK_NAME",
    "REPLAN_BUDGET_ENV",
    "MAX_OPEN_FAILURES",
    "ROUNDS",
    "Claim",
    "ReplanBusy",
    "alert_if_stale",
    "attempt_state",
    "claim",
    "drain",
    "failed",
    "failure_reason",
    "lease_seconds",
    "record_failure",
    "replan_budget",
    "replan",
    "resolve_failures",
    "single_flight",
    "stale_alert_after",
]
