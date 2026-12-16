"""SRE Quant Bulkhead Executor for isolating heavy compute jobs (Rule 5 compliant).

Uses Python stdlib ``concurrent.futures.ThreadPoolExecutor`` + ``threading.Lock``
with strict admission control (``max_workers + max_queued``) so heavy LSMC, MILP,
and VaR calculations cannot starve low-latency API/SSE traffic or exhaust memory.
Zero external queue/broker infrastructure required.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, TypeVar

from eurogas_nexus.application import process_metrics
from eurogas_nexus.core import tracing

T = TypeVar("T")


class BulkheadFullError(RuntimeError):
    """Raised immediately when the quant bulkhead's worker and queue slots are full."""


@dataclass(frozen=True)
class BulkheadStats:
    """Point-in-time health and latency snapshot of a ``QuantBulkheadExecutor``."""

    max_workers: int
    max_queued: int
    active: int
    queued: int
    completed: int
    failed: int
    rejected: int
    p95_ms: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "max_workers": self.max_workers,
            "max_queued": self.max_queued,
            "active": self.active,
            "queued": self.queued,
            "completed": self.completed,
            "failed": self.failed,
            "rejected": self.rejected,
            "p95_ms": self.p95_ms,
        }


def _percentile_ms(samples: list[float], pct: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    if len(ordered) == 1:
        return ordered[0]
    rank = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[rank]


class QuantBulkheadExecutor:
    """Bounded worker + queue bulkhead isolating heavy quant workloads from API traffic."""

    def __init__(
        self,
        max_workers: int = 2,
        max_queued: int = 8,
        *,
        thread_name_prefix: str = "quant-bulkhead",
        latency_window: int = 256,
    ) -> None:
        if isinstance(max_workers, bool) or max_workers < 1:
            raise ValueError(f"max_workers must be >= 1, got {max_workers}")
        if isinstance(max_queued, bool) or max_queued < 0:
            raise ValueError(f"max_queued must be >= 0, got {max_queued}")
        if isinstance(latency_window, bool) or latency_window < 1:
            raise ValueError(f"latency_window must be >= 1, got {latency_window}")

        self._max_workers = max_workers
        self._max_queued = max_queued
        self._capacity = max_workers + max_queued
        self._lock = threading.Lock()
        self._active = 0
        self._queued = 0
        self._completed = 0
        self._failed = 0
        self._rejected = 0
        self._durations_ms: deque[float] = deque(maxlen=latency_window)
        self._shutdown = False
        self._pool = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix=thread_name_prefix,
        )

    def submit(
        self,
        job_name: str,
        fn: Callable[..., T],
        *args: Any,
        **kwargs: Any,
    ) -> Future[T]:
        """Submit ``fn`` to the bounded quant pool or raise ``BulkheadFullError`` immediately."""

        if not isinstance(job_name, str) or not job_name.strip():
            raise ValueError("job_name must be a non-empty string")

        rejected = False
        active_snapshot = 0
        queued_snapshot = 0
        with self._lock:
            if self._shutdown:
                raise RuntimeError("QuantBulkheadExecutor has been shut down")
            if self._active + self._queued >= self._capacity:
                self._rejected += 1
                active_snapshot = self._active
                queued_snapshot = self._queued
                rejected = True
            else:
                self._queued += 1
                active_snapshot = self._active
                queued_snapshot = self._queued

                def _run_guarded() -> T:
                    with self._lock:
                        self._queued -= 1
                        self._active += 1
                        running_active = self._active
                        running_queued = self._queued
                    process_metrics.observe_quant_bulkhead_state(running_active, running_queued)
                    t0 = time.perf_counter()
                    succeeded = False
                    try:
                        with tracing.start_span(
                            "quant.bulkhead.run",
                            {"quant.job": job_name},
                        ):
                            result = fn(*args, **kwargs)
                        succeeded = True
                        return result
                    finally:
                        elapsed_s = time.perf_counter() - t0
                        elapsed_ms = elapsed_s * 1000.0
                        with self._lock:
                            self._active -= 1
                            self._durations_ms.append(elapsed_ms)
                            if succeeded:
                                self._completed += 1
                            else:
                                self._failed += 1
                            done_active = self._active
                            done_queued = self._queued
                        process_metrics.observe_quant_bulkhead_state(done_active, done_queued)
                        process_metrics.observe_quant_bulkhead_job(
                            job_name,
                            "completed" if succeeded else "failed",
                            elapsed_s,
                        )

                try:
                    future = self._pool.submit(_run_guarded)
                except Exception:
                    self._queued -= 1
                    raise

        if rejected:
            process_metrics.observe_quant_bulkhead_state(active_snapshot, queued_snapshot)
            process_metrics.observe_quant_bulkhead_job(job_name, "rejected")
            raise BulkheadFullError(
                f"Quant bulkhead full (active={active_snapshot}, queued={queued_snapshot}, "
                f"capacity={self._capacity}); rejected job {job_name!r}"
            )
        process_metrics.observe_quant_bulkhead_state(active_snapshot, queued_snapshot)
        return future

    def run(
        self,
        job_name: str,
        fn: Callable[..., T],
        *args: Any,
        timeout_seconds: float | None = None,
        **kwargs: Any,
    ) -> T:
        """Submit ``fn`` and block up to ``timeout_seconds`` for its result."""

        future = self.submit(job_name, fn, *args, **kwargs)
        try:
            return future.result(timeout=timeout_seconds)
        except TimeoutError:
            if future.cancel():
                with self._lock:
                    self._queued = max(0, self._queued - 1)
                    active_snapshot = self._active
                    queued_snapshot = self._queued
                process_metrics.observe_quant_bulkhead_state(active_snapshot, queued_snapshot)
            raise

    def stats(self) -> BulkheadStats:
        """Return a thread-safe snapshot of active, queued, completed, rejected, and p95 ms."""

        with self._lock:
            p95 = _percentile_ms(list(self._durations_ms), 95.0)
            return BulkheadStats(
                max_workers=self._max_workers,
                max_queued=self._max_queued,
                active=self._active,
                queued=self._queued,
                completed=self._completed,
                failed=self._failed,
                rejected=self._rejected,
                p95_ms=p95,
            )

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        """Stop accepting new jobs and shut down the underlying worker pool."""

        with self._lock:
            self._shutdown = True
        self._pool.shutdown(wait=wait, cancel_futures=cancel_futures)

    def __enter__(self) -> QuantBulkheadExecutor:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.shutdown(wait=True)


_DEFAULT_LOCK = threading.Lock()
_DEFAULT_BULKHEAD: QuantBulkheadExecutor | None = None
_DEFAULT_PID: int | None = None


def default_quant_bulkhead(
    *, max_workers: int = 4, max_queued: int = 16
) -> QuantBulkheadExecutor:
    """Return the process-wide fork-safe quant bulkhead protecting interactive API/SSE traffic."""

    import os

    global _DEFAULT_BULKHEAD, _DEFAULT_PID
    pid = os.getpid()
    with _DEFAULT_LOCK:
        if _DEFAULT_BULKHEAD is None or _DEFAULT_PID != pid or _DEFAULT_BULKHEAD._shutdown:
            _DEFAULT_BULKHEAD = QuantBulkheadExecutor(
                max_workers=max_workers,
                max_queued=max_queued,
                thread_name_prefix="quant-api-bulkhead",
            )
            _DEFAULT_PID = pid
        return _DEFAULT_BULKHEAD


def reset_default_quant_bulkhead(*, wait: bool = True) -> None:
    """Shut down and clear the process-wide quant bulkhead (intended for tests/shutdown)."""

    global _DEFAULT_BULKHEAD, _DEFAULT_PID
    with _DEFAULT_LOCK:
        existing = _DEFAULT_BULKHEAD
        _DEFAULT_BULKHEAD = None
        _DEFAULT_PID = None
    if existing is not None:
        existing.shutdown(wait=wait)


__all__ = [
    "BulkheadFullError",
    "BulkheadStats",
    "QuantBulkheadExecutor",
    "default_quant_bulkhead",
    "reset_default_quant_bulkhead",
]
