"""Reads repeated inside one composed read are read once, and never across book scopes."""

from __future__ import annotations

from contextvars import copy_context

from eurogas_nexus.db.read_once import once, reading_once, reads_once
from eurogas_nexus.security.portfolio_scope import firm_wide_scope, set_request_scope


def _as(scopes: list[str], who: str, read):
    """``read()`` in a request whose caller is ``who`` with ``scopes``."""

    def run():
        set_request_scope(scopes, who)
        return read()

    return copy_context().run(run)


def _counter():
    calls: list[int] = []

    def compute() -> int:
        calls.append(1)
        return len(calls)

    return calls, compute


def test_outside_a_block_every_call_reads() -> None:
    calls, compute = _counter()
    assert not reading_once()
    assert [once(object(), "x", (), compute) for _ in range(3)] == [1, 2, 3]
    assert len(calls) == 3


def test_inside_a_block_a_read_is_made_once_per_session_and_key() -> None:
    calls, compute = _counter()
    session, other = object(), object()
    with reads_once():
        assert reading_once()
        assert once(session, "x", ("a",), compute) == 1
        assert once(session, "x", ("a",), compute) == 1
        assert once(session, "x", ("b",), compute) == 2
        assert once(other, "x", ("a",), compute) == 3
        with reads_once():  # an inner block keeps the outer one's reads
            assert once(session, "x", ("a",), compute) == 1
    assert not reading_once()
    assert once(session, "x", ("a",), compute) == 4


def test_a_read_under_one_book_scope_never_answers_another() -> None:
    calls, compute = _counter()
    session = object()

    def read():
        return once(session, "x", (), compute)

    def firm_wide():
        with firm_wide_scope():
            return read()

    with reads_once():
        assert _as(["BOOKS:BOOK:A"], "trader.a", read) == 1
        assert _as(["BOOKS:BOOK:B"], "trader.b", read) == 2
        assert _as(["BOOKS:BOOK:A"], "trader.c", read) == 3  # the same books, another caller
        assert _as(["BOOKS:BOOK:A"], "trader.a", firm_wide) == 4
        assert _as(["BOOKS:BOOK:A"], "trader.a", read) == 1
    assert len(calls) == 4
