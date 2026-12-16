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
                return None
            self._entries.move_to_end(key)
            self._hits += 1
            return value

    def put(self, key: str, solved: Solved) -> bool:
        """Store a complete solve; partial (``solved.late``) results are never cached."""

        if solved.late:
            with self._lock:
                self._skipped_partial += 1
            return False
        with self._lock:
            self._entries[key] = solved
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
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
    budget_seconds: float | None = None,
    start: float | None = None,
) -> Solved:
    """Solve ``composed`` with deterministic LRU reuse keyed on ``inputs_digest``."""

    from eurogas_nexus.application.whole_book_run import inputs_digest, solve

    key = inputs_digest(composed)
    hit = cache.get(key)
    if hit is not None:
        return hit
    solved = solve(composed, budget_seconds=budget_seconds, start=start)
    cache.put(key, solved)
    return solved
