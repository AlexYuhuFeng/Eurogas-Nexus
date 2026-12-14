"""The newest-quote-per-series read: same rows as the anti-join it replaced, one ranking pass.

On the demo (PostgreSQL, 65,000 quotes in the window, ~420 series) the ``NOT EXISTS``
anti-join probed the lookup index once per row and took 7 s; the board's read and the market
projection timed out behind it. The read now ranks the window once (``row_number()`` over the
series key). These tests keep the old shape as a private reference and prove the new one
returns exactly its rows (ties, sources, delivery windows, filters, window bounds, keyset
pages), and guard the shape itself: the compiled PostgreSQL statement ranks, it does not
anti-join, and a window of tens of thousands of rows reads in bounded time.
"""

from __future__ import annotations

import random
import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import and_, create_engine, exists, or_
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session, aliased

from eurogas_nexus.core.keyset_paging import keyset_query, page_request
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import MarketQuoteRecord
from eurogas_nexus.db.repositories.market_intelligence import (
    QUOTE_SERIES_KEY,
    _latest_per_series_query,
    list_market_quotes,
)

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
HUBS = ("TTF", "NBP", "THE", "PEG")
PRODUCTS = ("day-ahead", "within-day", "month-ahead")
SOURCES = ("EEX_Sim", "ICE_Sim")


def _reference_anti_join(session: Session, filters: list, *, page, since_utc):
    """The shape this read had before (kept here only, as the semantics to match)."""

    def bound(moment: datetime) -> datetime:
        return moment.replace(tzinfo=None)

    newer = aliased(MarketQuoteRecord)
    current = MarketQuoteRecord

    def in_window(column) -> list:
        clauses = []
        if since_utc is not None:
            clauses.append(column >= bound(since_utc))
        if page is not None and page.anchor is not None:
            clauses.append(column <= bound(page.anchor))
        if page is not None and page.from_utc is not None:
            clauses.append(column >= bound(page.from_utc))
        return clauses

    same_series = and_(*(getattr(newer, name) == getattr(current, name)
                         for name in QUOTE_SERIES_KEY))
    supersedes = or_(
        newer.observed_at_utc > current.observed_at_utc,
        and_(newer.observed_at_utc == current.observed_at_utc,
             newer.quote_id > current.quote_id),
    )
    has_newer = exists().where(same_series, supersedes, *in_window(newer.observed_at_utc))
    return session.query(current).filter(*filters, *in_window(current.observed_at_utc), ~has_newer)


def _quote(quote_id: str, *, hub: str, product: str, source: str, start: datetime,
           seen: datetime) -> MarketQuoteRecord:
    return MarketQuoteRecord(
        quote_id=quote_id, source_system=source, venue="test",
        instrument_id=f"{source}-{hub}-{product}", hub=hub, product=product,
        delivery_start_utc=start, delivery_end_utc=start + timedelta(days=1),
        bid_price=40.0, ask_price=40.1, last_price=40.05, currency="EUR", unit="MWh",
        observed_at_utc=seen, received_at_utc=seen, source_reference="test",
        freshness="simulated", quality_score=0.0, simulated=True,
    )


def _generated(count: int, *, seed: int = 7) -> list[MarketQuoteRecord]:
    """Quotes over many series, two delivery windows each, with deliberate time ties."""

    rng = random.Random(seed)
    days = (NOW.replace(hour=5, minute=0), NOW.replace(hour=5, minute=0) + timedelta(days=1))
    rows = []
    for index in range(count):
        # Whole minutes over ten days: many rows of one series share an instant (a tie the
        # quote id decides), and some series' newest row falls outside a 7-day window.
        seen = NOW - timedelta(minutes=rng.randrange(0, 10 * 24 * 60, 60))
        rows.append(_quote(
            f"q-{rng.randrange(10**6):06d}-{index:06d}",
            hub=rng.choice(HUBS), product=rng.choice(PRODUCTS), source=rng.choice(SOURCES),
            start=rng.choice(days), seen=seen,
        ))
    return rows


@pytest.fixture(scope="module")
def engine():
    engine = create_engine("sqlite+pysqlite://", future=True)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all(_generated(3_000))
        session.commit()
    return engine


def _ids(query) -> list[str]:
    return [row.quote_id for row in query.order_by(
        MarketQuoteRecord.observed_at_utc.desc(), MarketQuoteRecord.quote_id.desc()
    ).all()]


def _page(*, cursor=None, from_utc=None, to_utc=None, limit=17):
    return page_request(limit=limit, cursor=cursor, from_utc=from_utc, to_utc=to_utc,
                        filters={"latest_per_series": "1"})


WINDOWS = [
    pytest.param(None, None, id="no-window"),
    pytest.param(NOW - timedelta(days=7), None, id="lookback-7d"),
    pytest.param(NOW - timedelta(days=2), "anchor", id="lookback-2d-and-anchor"),
    pytest.param(None, "range", id="from-to-range"),
]


@pytest.mark.parametrize(("since", "bounds"), WINDOWS)
@pytest.mark.parametrize("filters", [
    pytest.param(lambda: [], id="all"),
    pytest.param(lambda: [MarketQuoteRecord.hub == "TTF"], id="hub"),
    pytest.param(lambda: [MarketQuoteRecord.source_system == "ICE_Sim",
                          MarketQuoteRecord.product == "day-ahead"], id="source-product"),
])
def test_the_ranking_keeps_exactly_the_rows_the_anti_join_kept(engine, since, bounds, filters):
    page = None
    if bounds == "anchor":
        page = _page(to_utc=(NOW - timedelta(hours=9)).isoformat())
    elif bounds == "range":
        page = _page(from_utc=(NOW - timedelta(days=4)).isoformat(),
                     to_utc=(NOW - timedelta(days=1)).isoformat())
    with Session(engine) as session:
        expected = _ids(_reference_anti_join(session, filters(), page=page, since_utc=since))
        got = _ids(_latest_per_series_query(session, filters(), page=page, since_utc=since))
    assert got == expected
    assert len(got) > 5
    # One row per series.
    with Session(engine) as session:
        rows = session.query(MarketQuoteRecord).filter(MarketQuoteRecord.quote_id.in_(got)).all()
    assert len({tuple(getattr(row, name) for name in QUOTE_SERIES_KEY) for row in rows}) == len(got)


def test_a_tie_on_the_instant_is_decided_by_the_greater_quote_id():
    engine = create_engine("sqlite+pysqlite://", future=True)
    Base.metadata.create_all(engine)
    start = NOW.replace(hour=5, minute=0)
    with Session(engine) as session:
        session.add_all([
            _quote(quote_id, hub="TTF", product="day-ahead", source="EEX_Sim", start=start,
                   seen=NOW - timedelta(minutes=1))
            for quote_id in ("b", "c", "a")
        ])
        session.commit()
        got = _ids(_latest_per_series_query(session, [], page=None, since_utc=None))
        expected = _ids(_reference_anti_join(session, [], page=None, since_utc=None))
    assert got == expected == ["c"]


def test_a_keyset_walk_returns_what_the_anti_join_walk_returned(engine):
    """Every page of a walk, with its cursor and the page-one floor, matches the old shape."""

    since = NOW - timedelta(days=7)

    def walk(build) -> list[list[str]]:
        pages, cursor = [], None
        with Session(engine) as session:
            while True:
                page = _page(cursor=cursor)
                found = keyset_query(
                    build(session, [], page=page, since_utc=since), page,
                    ts_column=MarketQuoteRecord.observed_at_utc,
                    id_column=MarketQuoteRecord.quote_id,
                ).all()
                more = len(found) > page.limit
                found = found[: page.limit]
                pages.append([row.quote_id for row in found])
                if not more:
                    return pages
                from eurogas_nexus.core.keyset_paging import continuation

                cursor = continuation(
                    page, returned=len(found), has_more=more,
                    last=(found[-1].observed_at_utc, str(found[-1].quote_id)),
                    first=found[0].observed_at_utc, since=since,
                )["cursor"]

    new, old = walk(_latest_per_series_query), walk(_reference_anti_join)
    assert new == old
    flat = [quote_id for page in new for quote_id in page]
    assert len(flat) == len(set(flat)) and len(new) > 2


def test_the_repository_read_pages_the_same_series_set(engine):
    with Session(engine) as session:
        unpaged = list_market_quotes(session, latest_per_series=True, limit=10_000,
                                     since_utc=NOW - timedelta(days=7))
        reference = _ids(_reference_anti_join(session, [], page=None,
                                              since_utc=NOW - timedelta(days=7)))
    assert sorted(row["quote_id"] for row in unpaged) == sorted(reference)


def test_the_postgresql_statement_ranks_once_and_does_not_anti_join():
    """The shape guard: one ``row_number()`` over the series key, no correlated ``NOT EXISTS``."""

    engine = create_engine("sqlite+pysqlite://", future=True)
    with Session(engine) as session:
        query = _latest_per_series_query(
            session, [MarketQuoteRecord.hub == "TTF"], page=_page(to_utc=NOW.isoformat()),
            since_utc=NOW - timedelta(days=7),
        )
        sql = str(query.statement.compile(dialect=postgresql.dialect())).upper()
    assert "NOT (EXISTS" not in sql and "NOT EXISTS" not in sql
    assert sql.count("ROW_NUMBER() OVER (PARTITION BY") == 1
    partition = sql.split("PARTITION BY", 1)[1].split("ORDER BY", 1)[0]
    for name in QUOTE_SERIES_KEY:
        assert f"MARKET_QUOTES.{name.upper()}" in partition
    assert "ORDER BY MARKET_QUOTES.OBSERVED_AT_UTC DESC, MARKET_QUOTES.QUOTE_ID DESC" in sql
    # The window and the filters are applied inside the ranking (before it, not after).
    inner = sql.split("JOIN (", 1)[1]
    assert "MARKET_QUOTES.HUB =" in inner and inner.count("MARKET_QUOTES.OBSERVED_AT_UTC >=") == 1


def test_a_dense_window_reads_in_bounded_time():
    """Tens of thousands of rows in the window: one ranking pass, not a probe per row.

    Measured on SQLite (30,000 rows, 48 series): the ranking 0.05 s, the anti-join it replaced
    4.3 s (24.7 s at 65,000). The bound sits forty times above the one and below the other.
    """

    engine = create_engine("sqlite+pysqlite://", future=True)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all(_generated(30_000, seed=11))
        session.commit()
        started = time.perf_counter()
        rows = list_market_quotes(session, latest_per_series=True, limit=500,
                                  since_utc=NOW - timedelta(days=7))
        elapsed = time.perf_counter() - started
    assert 0 < len(rows) <= len(HUBS) * len(PRODUCTS) * len(SOURCES) * 2
    assert elapsed < 2.0, f"newest-per-series over 30,000 rows took {elapsed:.2f} s"
