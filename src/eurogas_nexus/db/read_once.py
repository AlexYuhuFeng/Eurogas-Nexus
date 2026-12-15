"""Reference reads repeated inside one composed read, read once (what-if speed, 2026-12-15).

The whole-book compose builds a cargo plan for every cargo on a slot, and each plan read the
terminal terms, the approved assumption versions and the firm's cargo contracts again: about
nine statements a cargo, most of them the same rows. Inside :func:`reads_once` a read wrapped
in :func:`once` is computed once per session, book scope and caller and the answer reused;
outside the block every call computes, as before.

The block spans one read that writes nothing (``whole_book_run.compose``), so each call is
answered with the rows it would read itself. The key holds the book scope and the caller in
force (``security.portfolio_scope``), so a read made under one scope never answers another.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, TypeVar

from eurogas_nexus.security.portfolio_scope import current_principal_ids, current_scope

T = TypeVar("T")

_READS: ContextVar[dict[tuple[Any, ...], Any] | None] = ContextVar("read_once", default=None)


@contextmanager
def reads_once() -> Iterator[None]:
    """Within the block, reads wrapped in :func:`once` are computed once (kept by an outer
    block when one is open)."""

    if _READS.get() is not None:
        yield
        return
    token = _READS.set({})
    try:
        yield
    finally:
        _READS.reset(token)


def once(session: Any, name: str, key: tuple[Any, ...], compute: Callable[[], T]) -> T:
    """``compute()``, or inside :func:`reads_once` the answer it gave for the same session,
    read, key, book scope and caller."""

    store = _READS.get()
    if store is None:
        return compute()
    held = (id(session), name, key, current_scope(), current_principal_ids())
    if held not in store:
        # The session is kept with the answer so its id is never another session's.
        store[held] = (session, compute())
    return store[held][1]


def reading_once() -> bool:
    """Whether a :func:`reads_once` block is open (a reader may then read a table whole
    once instead of a row at a time)."""

    return _READS.get() is not None


__all__ = ["once", "reading_once", "reads_once"]
