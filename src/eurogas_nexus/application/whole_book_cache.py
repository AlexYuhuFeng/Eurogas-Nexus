"""Thread-safe bounded LRU solve cache keyed by ``whole_book_run.inputs_digest``.

Enables live desk re-plan paths and repeated analytical queries to skip redundant HiGHS
LP solves when an identical :class:`Composed` snapshot is submitted, while never caching
partial (time-budget-truncated) solves.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock
from typing import TYPE_CHECKING

from eurogas_nexus.application import process_metrics
from eurogas_nexus.core import tracing

if TYPE_CHECKING:
    from eurogas_nexus.application.whole_book_run import Composed, Solved


@dataclass(frozen=True, slots=True)
class CacheStats:
    """Point-in-time counters for :class:`WholeBookSolveCache`."""

    hits: int
    misses: int
    skipped_partial: int
    size: int
    max_entries: int


class WholeBookSolveCache:
    """Bounded LRU cache mapping ``inputs_digest(composed)`` -> complete ``Solved``."""

    def __init__(self, *, max_entries: int = 32) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be at least 1")
        self._max_entries = max_entries
        self._entries: OrderedDict[str, Solved] = OrderedDict()
        self._lock = Lock()
        self._hits = 0
        self._misses = 0
        self._skipped_partial = 0

    def get(self, key: str) -> Solved | None:
        with self._lock:
            value = self._entries.get(key)
            if value is None:
                self._misses += 1
            else:
                self._entries.move_to_end(key)
                self._hits += 1
        process_metrics.observe_whole_book_cache("miss" if value is None else "hit")
        return value

    def put(self, key: str, solved: Solved) -> bool:
        """Store a complete solve; partial (``solved.late``) results are never cached."""

        if solved.late:
            with self._lock:
                self._skipped_partial += 1
            process_metrics.observe_whole_book_cache("skipped_partial")
            return False
        with self._lock:
            self._entries[key] = solved
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
        process_metrics.observe_whole_book_cache("stored")
        return True

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._hits = 0
            self._misses = 0
            self._skipped_partial = 0

    def stats(self) -> CacheStats:
        with self._lock:
            return CacheStats(
                hits=self._hits,
                misses=self._misses,
                skipped_partial=self._skipped_partial,
                size=len(self._entries),
                max_entries=self._max_entries,
            )


def solve_cached(
    composed: Composed,
    *,
    cache: WholeBookSolveCache,
    read_ms: float = 0.0,
    started: float | None = None,
    budget: float | None = None,
    budget_seconds: float | None = None,
    start: float | None = None,
) -> Solved:
    """Solve ``composed`` with deterministic LRU reuse keyed on ``inputs_digest``.

    Accepts both ``whole_book_run.solve``'s canonical ``(read_ms, started, budget)`` parameters
    and the legacy ``(budget_seconds, start)`` aliases. On a cache hit, returns a shallow copy
    bound to the caller's ``composed`` so no stale database session is ever reused across runs.
    """

    import dataclasses
    import inspect

    from eurogas_nexus.application import whole_book_run

    effective_budget = budget if budget is not None else budget_seconds
    effective_start = started if started is not None else start
    budget_spent = (
        effective_budget is not None
        and effective_start is not None
        and (whole_book_run._time.perf_counter() - effective_start) >= effective_budget
    )

    key = whole_book_run.inputs_digest(composed)
    with tracing.start_span(
        "quant.whole_book.solve_cached",
        {"quant.budget_spent": budget_spent},
    ) as span:
        hit = None if budget_spent else cache.get(key)
        if hit is not None:
            if span is not None and hasattr(span, "set_attribute"):
                span.set_attribute("quant.cache_hit", True)
            if dataclasses.is_dataclass(hit) and hasattr(hit, "composed"):
                return dataclasses.replace(hit, composed=composed)
            return hit

        if span is not None and hasattr(span, "set_attribute"):
            span.set_attribute("quant.cache_hit", False)
        solve_fn = whole_book_run.solve
        params = inspect.signature(solve_fn).parameters
        kwargs: dict[str, object] = {}
        if "read_ms" in params:
            kwargs["read_ms"] = read_ms
        if "budget" in params:
            kwargs["budget"] = effective_budget
        elif "budget_seconds" in params:
            kwargs["budget_seconds"] = effective_budget
        if "started" in params:
            kwargs["started"] = effective_start
        elif "start" in params:
            kwargs["start"] = effective_start

        solved = solve_fn(composed, **kwargs)
        cache.put(key, solved)
        return solved


_DEFAULT_CACHE_LOCK = Lock()
_DEFAULT_CACHE: WholeBookSolveCache | None = None
_DEFAULT_CACHE_PID: int | None = None


def default_whole_book_cache(*, max_entries: int = 32) -> WholeBookSolveCache:
    """Return the process-wide fork-safe LRU cache for complete whole-book solves."""

    import os

    global _DEFAULT_CACHE, _DEFAULT_CACHE_PID
    pid = os.getpid()
    with _DEFAULT_CACHE_LOCK:
        if _DEFAULT_CACHE is None or _DEFAULT_CACHE_PID != pid:
            _DEFAULT_CACHE = WholeBookSolveCache(max_entries=max_entries)
            _DEFAULT_CACHE_PID = pid
        return _DEFAULT_CACHE


def reset_default_whole_book_cache() -> None:
    """Clear and reset the process-wide whole-book solve cache (for tests)."""

    global _DEFAULT_CACHE, _DEFAULT_CACHE_PID
    with _DEFAULT_CACHE_LOCK:
        if _DEFAULT_CACHE is not None:
            _DEFAULT_CACHE.clear()
        _DEFAULT_CACHE = None
        _DEFAULT_CACHE_PID = None


__all__ = [
    "CacheStats",
    "WholeBookSolveCache",
    "default_whole_book_cache",
    "reset_default_whole_book_cache",
    "solve_cached",
]
