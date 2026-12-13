"""The entitlement filter pushed into SQL keeps exactly the rows the Python filter kept.

``daily_closes._daily_rows`` used to read every gas-price close and then drop the ones the
caller may not see with ``filter_entitled_rows``; since PR #80 it resolves the caller's
entitled ``source_system`` values first (``_entitled_observation_sources``) and reads only
those with an ``IN`` predicate. This compares the two on one seeded table for principals
entitled to a subset of sources: the old path is replayed by letting the read fetch every
source and then applying ``filter_entitled_rows`` (what the code did before the push-down).

SQLite always; PostgreSQL when ``EUROGAS_NEXUS_TEST_POSTGRES_URL`` (or a PostgreSQL
``RUNTIME_STORE_DATABASE_URL``) is set, in a disposable schema, as the other
``tests/integration/*_postgres.py`` modules do.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

import eurogas_nexus.db.models  # noqa: F401  (registers every table on Base.metadata)
from eurogas_nexus.application.caller import Caller
from eurogas_nexus.application.projections import daily_closes, market_reads
from eurogas_nexus.db import session as db_session
from eurogas_nexus.db.models import MarketObservationRecord
from eurogas_nexus.security.identity import ANONYMOUS_IDENTITY_SOURCE, AuthenticatedPrincipal

_POSTGRES_URL = os.environ.get("EUROGAS_NEXUS_TEST_POSTGRES_URL") or os.environ.get(
    "RUNTIME_STORE_DATABASE_URL", ""
)

# Invented closes on three trade days. Sources cover each entitlement case: a public baseline
# family (ENTSOG), a licensed family and its simulated twin (EEX, EEX_Sim), licensed families
# the principals below do not hold (ICE_OCM, TRAYPORT), a family fetched under a publisher's
# consent (ICE_PUBLIC), an unknown family and a blank source (both fail closed). Units cover
# EUR/MWh, pence per therm and one the read skips (USD/MMBtu).
_DAYS = (date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4))
_SOURCES = (
    "ENTSOG",
    "EEX",
    "EEX_Sim",
    "ICE_OCM",
    "ICE_OCM_Sim",
    "TRAYPORT",
    "ICE_PUBLIC",
    "UNKNOWN_VENDOR",
    "",
)
_SERIES = (
    ("TTF month-ahead", {"hub": "TTF", "tenor": "month-ahead"}, "EUR/MWh", "EUR", 31.25),
    ("THE day-ahead", {"hub": "THE", "tenor": "day-ahead"}, "EUR/MWh", "EUR", 32.5),
    ("NBP month-ahead", {"hub": "NBP", "tenor": "month-ahead"}, "p/th", "GBp", 81.4),
    ("TTF Q+1", None, "EUR/MWh", "EUR", 33.0),
    ("HH month-ahead", {"hub": "HH", "tenor": "month-ahead"}, "USD/MMBtu", "USD", 3.1),
)


def _principal(*scopes: str, pid: str = "pushdown-test") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        principal_id=pid,
        name=pid,
        principal_type="USER",
        role="ANALYST",
        status="ACTIVE",
        data_scopes=scopes,
        roles=("ANALYST",),
        auth_method="identity_key",
    )


# Each principal is entitled to a strict subset of the seeded sources.
_PRINCIPALS = {
    "eex_only": _principal("EEX"),
    "eex_casefolded": _principal("eex"),
    "eex_and_trayport": _principal("EEX", "TRAYPORT"),
    "no_licensed_family": _principal(),
    "family_not_stored": _principal("PEGAS"),
}


def _records() -> list[MarketObservationRecord]:
    records = []
    for day_index, day in enumerate(_DAYS):
        # Several sources share one timestamp so ties in ORDER BY are exercised too.
        observed = datetime(day.year, day.month, day.day, 16, 30, tzinfo=UTC)
        for source_index, source in enumerate(_SOURCES):
            for series_index, (product, metadata, unit, currency, price) in enumerate(_SERIES):
                records.append(
                    MarketObservationRecord(
                        observation_id=f"o-{day_index}-{source_index}-{series_index}",
                        market_venue=source or "blank",
                        product=product,
                        price=price + day_index + source_index / 10,
                        unit=unit,
                        currency=currency,
                        period_start_utc=observed,
                        period_end_utc=observed + timedelta(days=1),
                        observed_at_utc=observed + timedelta(minutes=series_index % 2),
                        source_system=source,
                        source_reference="test:pushdown",
                        freshness="daily",
                        quality_score=1.0,
                        research_only=True,
                        metadata_json=metadata,
                    )
                )
    return records


def _sqlite(tmp_path) -> Iterator[tuple[str, sessionmaker]]:
    url = f"sqlite+pysqlite:///{(tmp_path / 'pushdown.sqlite').as_posix()}"
    engine = create_engine(url)
    MarketObservationRecord.__table__.create(engine)
    try:
        yield url, sessionmaker(bind=engine)
    finally:
        engine.dispose()


def _postgres() -> Iterator[tuple[str, sessionmaker]]:
    url = make_url(_POSTGRES_URL).render_as_string(hide_password=False)
    engine = create_engine(url)
    schema = f"pushdown_{uuid4().hex}"

    @event.listens_for(engine, "connect")
    def _search_path(dbapi_connection, _record):  # noqa: ANN001 - DBAPI callback
        cursor = dbapi_connection.cursor()
        cursor.execute(f'SET search_path TO "{schema}"')
        cursor.close()

    try:
        with engine.connect() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.commit()
        MarketObservationRecord.__table__.create(engine)
        yield url, sessionmaker(bind=engine)
    finally:
        with engine.connect() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            connection.commit()
        engine.dispose()


@pytest.fixture(
    params=[
        "sqlite",
        pytest.param(
            "postgresql",
            marks=pytest.mark.skipif(
                not _POSTGRES_URL.startswith("postgresql"),
                reason="EUROGAS_NEXUS_TEST_POSTGRES_URL not set to a PostgreSQL URL",
            ),
        ),
    ]
)
def store(request, tmp_path, monkeypatch) -> Iterator[str]:
    """A seeded market_observations table the daily-close read is pointed at."""

    backend = _sqlite(tmp_path) if request.param == "sqlite" else _postgres()
    url, factory = next(backend)
    try:
        with factory() as session:
            session.add_all(_records())
            session.commit()
        # _daily_rows imports these inside the function, so patching the module is enough.
        monkeypatch.setattr(db_session, "resolve_database_url", lambda *a, **k: url)
        monkeypatch.setattr(db_session, "get_session_factory", lambda *a, **k: factory)
        yield request.param
    finally:
        next(backend, None)


def _fetch_then_filter(principal: AuthenticatedPrincipal, monkeypatch, *window, **kw):
    """The read as it was before the push-down: every source fetched, then filtered."""

    def every_source(session: Session, _principal: AuthenticatedPrincipal) -> set[str]:
        return {source for (source,) in session.query(MarketObservationRecord.source_system)}

    with monkeypatch.context() as patch:
        patch.setattr(market_reads, "_entitled_observation_sources", every_source)
        fetched = daily_closes._daily_rows(Caller(principal), *window, **kw)
    return market_reads.filter_entitled_rows(principal, fetched, source_key="source_system")


def _key(row: dict) -> tuple:
    return tuple(sorted((k, repr(v)) for k, v in row.items()))


@pytest.mark.parametrize("who", sorted(_PRINCIPALS))
@pytest.mark.parametrize(
    ("window", "tenors"),
    [
        ((None, None), None),
        ((_DAYS[1], _DAYS[2]), None),
        ((_DAYS[0], _DAYS[0]), ("month-ahead",)),
    ],
    ids=["all-days", "two-days", "one-day-month-ahead"],
)
def test_sql_filtered_rows_equal_fetch_then_filter_entitled_rows(
    store, who, window, tenors, monkeypatch
) -> None:
    principal = _PRINCIPALS[who]

    pushed = daily_closes._daily_rows(Caller(principal), *window, tenors)
    replayed = _fetch_then_filter(principal, monkeypatch, *window, tenors=tenors)

    # Same rows, field for field. Rows with equal observed_at_utc may come back in another
    # order (the read orders by that column only, before and after), so compare as multisets
    # and check the time order separately.
    assert sorted(map(_key, pushed)) == sorted(map(_key, replayed))
    assert [r["observed_at_utc"] for r in pushed] == [r["observed_at_utc"] for r in replayed]

    # The comparison is not vacuous: each principal sees some rows and is refused others.
    seen = {row["source_system"] for row in pushed}
    assert seen, who
    assert seen < {source for source in _SOURCES}
    assert {"ICE_OCM", "ICE_OCM_Sim", "UNKNOWN_VENDOR", ""}.isdisjoint(seen)
    assert {"ENTSOG", "ICE_PUBLIC"} <= seen  # public baseline and consented families
    holds_eex = who.startswith("eex")
    assert ({"EEX", "EEX_Sim"} <= seen) is holds_eex
    assert ("TRAYPORT" in seen) is (who == "eex_and_trayport")


def _deployment_token(*, anonymous: bool) -> AuthenticatedPrincipal:
    extra = {"identity_source": ANONYMOUS_IDENTITY_SOURCE} if anonymous else {}
    return AuthenticatedPrincipal(
        principal_id="deployment",
        name="deployment",
        principal_type="USER",
        role="ANALYST",
        status="ACTIVE",
        data_scopes=("*",),
        roles=("ANALYST",),
        auth_method="legacy_public_token",
        **extra,
    )


def test_the_shared_close_read_checks_the_deployment_token_on_every_call(store, monkeypatch):
    """A caller that presented nothing never gets consented rows read for an identified one.

    On PostgreSQL ``daily_rows`` shares one read per key for 15 s; the key carries the token's
    method and scopes, not whether the caller presented anything. So the row check, and the
    licensed reads it notes, run on every call, a cache hit included.
    """

    from eurogas_nexus.governance import usage

    daily_closes.clear_daily_rows_cache()
    noted: list[str] = []
    monkeypatch.setattr(usage, "note_licensed_read", noted.append)
    identified = Caller(_deployment_token(anonymous=False))
    anonymous = Caller(_deployment_token(anonymous=True))
    try:
        first = daily_closes.daily_rows(identified)
        first_notes = sorted(noted)
        noted.clear()
        again = daily_closes.daily_rows(identified)
        assert sorted(noted) == first_notes
        assert first_notes, "the store holds licensed families the token reads"
        assert sorted(map(_key, again)) == sorted(map(_key, first))
        assert "ICE_PUBLIC" in {row["source_system"] for row in first}

        after = daily_closes.daily_rows(anonymous)
        daily_closes.clear_daily_rows_cache()
        cold = daily_closes.daily_rows(anonymous)
        assert "ICE_PUBLIC" not in {row["source_system"] for row in after}
        assert sorted(map(_key, after)) == sorted(map(_key, cold))
    finally:
        daily_closes.clear_daily_rows_cache()
