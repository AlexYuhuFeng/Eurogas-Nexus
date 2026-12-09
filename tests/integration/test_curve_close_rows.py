"""The full-curve risk read in its narrow row shape is the dict read, field for field.

``daily_closes.curve_close_rows`` is what the position ladder's full-curve VaR reads (through
``position_inputs.tenor_close_history``): the closes of the contracts delivering the held
months, as tuples of ``CURVE_CLOSE_FIELDS`` instead of one 15-key dict per close. It must be
the same read as ``daily_rows(delivery_months=...)``: the same SQL (entitlement pushed into
SQL as an ``IN``, the same delivery windows and row bound), the same hub resolution, unit
scale and simulated flag, and the same row-level licensing check for the deployment token.
These tests compare the two on one seeded table, for scoped principals (push-down) and the
deployment token (row filter), and check that the series the VaR reads are equal.

SQLite always; PostgreSQL when ``EUROGAS_NEXUS_TEST_POSTGRES_URL`` (or a PostgreSQL
``RUNTIME_STORE_DATABASE_URL``) is set, in a disposable schema, as
``test_daily_closes_entitlement_pushdown`` does. Invented prices.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

import eurogas_nexus.db.models  # noqa: F401  (registers every table on Base.metadata)
from eurogas_nexus.application import position_inputs
from eurogas_nexus.application.caller import Caller
from eurogas_nexus.application.projections import daily_closes
from eurogas_nexus.db import session as db_session
from eurogas_nexus.db.models import MarketObservationRecord
from eurogas_nexus.governance import usage
from eurogas_nexus.security.identity import ANONYMOUS_IDENTITY_SOURCE, AuthenticatedPrincipal

_POSTGRES_URL = os.environ.get("EUROGAS_NEXUS_TEST_POSTGRES_URL") or os.environ.get(
    "RUNTIME_STORE_DATABASE_URL", ""
)

_DAYS = (date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4))
_MONTHS = (date(2027, 1, 1), date(2027, 2, 1))
_SOURCES = ("ENTSOG", "EEX", "EEX_Sim", "ICE_OCM", "ICE_PUBLIC", "UNKNOWN_VENDOR", "")


def _at(day: date, hour: int) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=UTC)


# (product, metadata, unit, currency, price, window start, window end). Windows: Jan-27 from
# 05:00 UTC, Feb-27 from 06:00 UTC, Jan-27 with an inclusive end (the 31st), a quarter and a
# day (neither is a month of the horizon, so the SQL leaves them out), and a month outside
# the requested months (Mar-27). Units: EUR/MWh, pence per therm, a legacy per-MWh unit, and
# USD/MMBtu (in the read's unit list since main's indexed unit filter; HH is read in USD/MWh).
# Metadata: hub stated, hub from the product, none, a simulated flag, and an unresolved hub.
_SERIES = (
    ("TTF Jan-27", {"hub": "TTF", "tenor": "jan-27"}, "EUR/MWh", "EUR", 31.25,
     _at(date(2027, 1, 1), 5), _at(date(2027, 2, 1), 5)),
    ("THE Feb-27", {"tenor": "feb-27", "settlement": True}, "EUR/MWh", "EUR", 32.5,
     _at(date(2027, 2, 1), 6), _at(date(2027, 3, 1), 6)),
    ("NBP Jan-27", {"hub": "NBP", "tenor": "jan-27"}, "p/th", "GBp", 81.4,
     _at(date(2027, 1, 1), 6), _at(date(2027, 2, 1), 6)),
    ("PEG Jan-27", None, "MWh", "EUR", 30.75,
     datetime(2027, 1, 1, tzinfo=UTC), datetime(2027, 1, 31, tzinfo=UTC)),
    ("TTF Feb-27", {"hub": "TTF", "simulated": True}, "EUR/MWh", "EUR", 33.0,
     _at(date(2027, 2, 1), 5), _at(date(2027, 3, 1), 5)),
    ("XYZ Jan-27", {"hub": "XYZ"}, "EUR/MWh", "EUR", 29.0,
     _at(date(2027, 1, 1), 5), _at(date(2027, 2, 1), 5)),
    ("HH Jan-27", {"hub": "HH"}, "USD/MMBtu", "USD", 3.1,
     _at(date(2027, 1, 1), 5), _at(date(2027, 2, 1), 5)),
    ("TTF Q1-27", {"hub": "TTF", "tenor": "q1-27"}, "EUR/MWh", "EUR", 34.0,
     _at(date(2027, 1, 1), 5), _at(date(2027, 4, 1), 5)),
    ("TTF DA", {"hub": "TTF", "tenor": "day-ahead"}, "EUR/MWh", "EUR", 28.0,
     _at(date(2027, 1, 1), 5), _at(date(2027, 1, 2), 5)),
    ("TTF Mar-27", {"hub": "TTF", "tenor": "mar-27"}, "EUR/MWh", "EUR", 35.0,
     _at(date(2027, 3, 1), 5), _at(date(2027, 4, 1), 5)),
)


def _principal(*scopes: str, pid: str = "curve-test", **kw) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        principal_id=pid, name=pid, principal_type="USER", role="ANALYST", status="ACTIVE",
        data_scopes=scopes, roles=("ANALYST",), **kw,
    )


_PRINCIPALS = {
    "eex_only": _principal("EEX"),
    "eex_and_ice": _principal("EEX", "ICE_OCM"),
    "every_family": _principal("*"),
    "no_licensed_family": _principal(),
    # The deployment token: no push-down; the row-level check applies.
    "deployment_token": _principal("*", auth_method="legacy_public_token"),
    "deployment_token_anonymous": _principal(
        "*", auth_method="legacy_public_token", identity_source=ANONYMOUS_IDENTITY_SOURCE
    ),
}


def _records() -> list[MarketObservationRecord]:
    records = []
    for day_index, day in enumerate(_DAYS):
        for source_index, source in enumerate(_SOURCES):
            for series_index, (product, metadata, unit, currency, price, start, end) in (
                enumerate(_SERIES)
            ):
                records.append(
                    MarketObservationRecord(
                        observation_id=f"c-{day_index}-{source_index}-{series_index}",
                        market_venue=source or "blank",
                        product=product,
                        price=price + day_index + source_index / 10,
                        unit=unit,
                        currency=currency,
                        period_start_utc=start,
                        period_end_utc=end,
                        # Several sources share one instant, so ties in ORDER BY are exercised.
                        observed_at_utc=_at(day, 17) + timedelta(minutes=series_index % 2),
                        source_system=source,
                        source_reference="test:curve",
                        freshness="end_of_day",
                        quality_score=1.0,
                        research_only=True,
                        metadata_json=metadata,
                    )
                )
    return records


def _sqlite(tmp_path) -> Iterator[tuple[object, sessionmaker]]:
    url = f"sqlite+pysqlite:///{(tmp_path / 'curve.sqlite').as_posix()}"
    engine = create_engine(url)
    MarketObservationRecord.__table__.create(engine)
    try:
        yield engine, sessionmaker(bind=engine)
    finally:
        engine.dispose()


def _postgres() -> Iterator[tuple[object, sessionmaker]]:
    url = make_url(_POSTGRES_URL).render_as_string(hide_password=False)
    engine = create_engine(url)
    schema = f"curve_{uuid4().hex}"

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
        yield engine, sessionmaker(bind=engine)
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
def store(request, tmp_path, monkeypatch):
    """A seeded market_observations table the close reads are pointed at; the engine."""

    backend = _sqlite(tmp_path) if request.param == "sqlite" else _postgres()
    engine, factory = next(backend)
    try:
        with factory() as session:
            session.add_all(_records())
            session.commit()
        url = engine.url.render_as_string(hide_password=False)
        monkeypatch.setattr(db_session, "resolve_database_url", lambda *a, **k: url)
        monkeypatch.setattr(db_session, "get_session_factory", lambda *a, **k: factory)
        # The PostgreSQL single-flight cache keys on the URL, which every test here shares.
        daily_closes.clear_daily_rows_cache()
        yield engine
    finally:
        daily_closes.clear_daily_rows_cache()
        next(backend, None)


_WINDOW = (date(2026, 11, 1), date(2026, 11, 30))


def _as_curve_fields(rows: list[dict]) -> list[tuple]:
    return [tuple(row[field] for field in daily_closes.CURVE_CLOSE_FIELDS) for row in rows]


@pytest.mark.parametrize("who", sorted(_PRINCIPALS))
def test_curve_rows_are_the_dict_rows_cut_to_the_curve_fields(store, who) -> None:
    caller = Caller(_PRINCIPALS[who])

    dicts = daily_closes.daily_rows(caller, *_WINDOW, delivery_months=_MONTHS)
    narrow = daily_closes.curve_close_rows(caller, *_WINDOW, delivery_months=_MONTHS)

    assert all(isinstance(row, tuple) for row in narrow)
    assert all(len(row) == len(daily_closes.CURVE_CLOSE_FIELDS) for row in narrow)
    # Same rows, field for field (ties in observed_at_utc may come back in another order on
    # PostgreSQL, so compare as multisets and check the time order separately).
    assert sorted(map(repr, narrow)) == sorted(map(repr, _as_curve_fields(dicts)))
    observed = daily_closes.CURVE_CLOSE_FIELDS.index("observed_at_utc")
    assert [row[observed] for row in narrow] == [row["observed_at_utc"] for row in dicts]

    # Not vacuous: windows and units were cut in SQL and Python, and entitlement applied.
    sources = {row[2] for row in narrow}
    token = who.startswith("deployment_token")
    assert "ENTSOG" in sources  # a public baseline family
    # The deployment token keeps its single-trust-domain view (row-level check only).
    assert ({"UNKNOWN_VENDOR", ""} <= sources) is token
    assert ("ICE_OCM" in sources) is (who in {"eex_and_ice", "every_family"} or token)
    assert ("ICE_PUBLIC" in sources) is (who != "deployment_token_anonymous")
    assert {row[0] for row in narrow} == {"TTF", "THE", "NBP", "PEG", "XYZ", "HH"}
    # Only the month windows of the requested months: no quarter, day or Mar-27 row.
    windows = {(_naive(row[5]), _naive(row[6])) for row in narrow}
    assert windows == {
        (_naive(start), _naive(end))
        for product, _m, unit, _c, _p, start, end in _SERIES
        if product.split()[1] in {"Jan-27", "Feb-27"}
    }
    # 81.40 p/th (ENTSOG, the first day) is 0.8140 GBP/th / 0.0293071 MWh/th GBP/MWh.
    (nbp,) = [row for row in narrow if row[0] == "NBP" and row[2] == "ENTSOG" and
              row[3] == _DAYS[0]]
    assert nbp[7] == pytest.approx(0.814 / 0.0293071, rel=1e-6)


def _naive(moment: datetime) -> datetime:
    """SQLite returns stored instants without an offset, PostgreSQL in UTC."""

    return moment.astimezone(UTC).replace(tzinfo=None) if moment.tzinfo else moment


@pytest.mark.parametrize("who", ["eex_only", "every_family", "deployment_token"])
def test_the_curve_read_runs_the_dict_reads_statement(store, who) -> None:
    """One SQL statement, the same text and parameters: the push-down is unchanged."""

    statements: list[tuple[str, object]] = []

    def capture(_conn, _cursor, statement, parameters, _context, _executemany):
        if "FROM market_observations" in statement and "metadata_text" in statement:
            statements.append((statement, parameters))

    event.listen(store, "before_cursor_execute", capture)
    try:
        caller = Caller(_PRINCIPALS[who])
        daily_closes.daily_rows(caller, *_WINDOW, delivery_months=_MONTHS)
        daily_closes.curve_close_rows(caller, *_WINDOW, delivery_months=_MONTHS)
    finally:
        event.remove(store, "before_cursor_execute", capture)

    assert len(statements) == 2
    (dict_sql, dict_params), (curve_sql, curve_params) = statements
    assert curve_sql == dict_sql
    assert repr(curve_params) == repr(dict_params)
    # The entitled sources are pushed down as an IN (the unit filter is an IN for everyone).
    assert ("market_observations.source_system IN " in curve_sql) is (who != "deployment_token")


def test_the_deployment_token_notes_the_same_licensed_reads(store, monkeypatch) -> None:
    noted: list[str] = []
    monkeypatch.setattr(usage, "note_licensed_read", noted.append)
    caller = Caller(_PRINCIPALS["deployment_token"])

    daily_closes.daily_rows(caller, *_WINDOW, delivery_months=_MONTHS)
    by_dicts = sorted(noted)
    noted.clear()
    daily_closes.curve_close_rows(caller, *_WINDOW, delivery_months=_MONTHS)

    assert by_dicts and sorted(noted) == by_dicts


def test_the_curve_read_refuses_a_window_above_the_row_bound(store, monkeypatch) -> None:
    caller = Caller(_PRINCIPALS["every_family"])
    count = len(daily_closes.curve_close_rows(caller, *_WINDOW, delivery_months=_MONTHS))
    # Each bound is checked by a read, not by the PostgreSQL cache's copy of an earlier one.
    daily_closes.clear_daily_rows_cache()
    monkeypatch.setattr(daily_closes, "MAX_OBSERVATION_ROWS", count)
    assert len(daily_closes.curve_close_rows(caller, *_WINDOW, delivery_months=_MONTHS)) == count
    daily_closes.clear_daily_rows_cache()
    monkeypatch.setattr(daily_closes, "MAX_OBSERVATION_ROWS", count - 1)
    with pytest.raises(daily_closes.ObservationWindowTooLarge):
        daily_closes.curve_close_rows(caller, *_WINDOW, delivery_months=_MONTHS)
    with pytest.raises(daily_closes.ObservationWindowTooLarge):
        daily_closes.daily_rows(caller, *_WINDOW, delivery_months=_MONTHS)


@pytest.mark.parametrize("who", ["eex_and_ice", "deployment_token"])
def test_the_var_series_are_the_same_from_either_shape(store, who) -> None:
    caller = Caller(_PRINCIPALS[who])
    dicts = daily_closes.daily_rows(caller, *_WINDOW, delivery_months=_MONTHS)
    narrow = daily_closes.curve_close_rows(caller, *_WINDOW, delivery_months=_MONTHS)

    from_dicts = position_inputs.tenor_close_series(dicts)
    from_tuples = position_inputs.tenor_series_of_closes(narrow)

    assert from_tuples == from_dicts
    assert {("TTF", "2027-01"), ("THE", "2027-02"), ("NBP", "2027-01")} <= set(from_tuples)
    assert all(series.closes for series in from_tuples.values())


def test_tenor_close_history_reads_the_narrow_shape_and_keeps_its_policy(
    store, monkeypatch
) -> None:
    """Unresolved hubs and (outside a demo) simulated closes stay out of the VaR history."""

    monkeypatch.setattr(position_inputs, "demo_marks_allowed", lambda: False)
    caller = Caller(_PRINCIPALS["every_family"])
    history = position_inputs.tenor_close_history(
        caller, date(2026, 11, 30), date(2027, 1, 1), date(2027, 2, 28)
    )

    dicts = [
        row
        for row in daily_closes.daily_rows(
            caller, date(2026, 11, 30) - timedelta(days=400), date(2026, 11, 30),
            delivery_months=_MONTHS,
        )
        if row["hub_resolved"] and not row["simulated"]
    ]
    assert history == position_inputs.tenor_close_series(dicts)
    assert all(hub != "XYZ" for hub, _month in history)
    assert all(not series.simulated for series in history.values())
    assert {series.source_system for series in history.values()} <= {
        "ENTSOG", "EEX", "ICE_OCM", "ICE_PUBLIC"
    }


def test_a_composed_read_answers_the_curve_read_once_and_apart(store, monkeypatch) -> None:
    calls: list[tuple] = []
    original = daily_closes._curve_close_rows

    def counting(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(daily_closes, "_curve_close_rows", counting)
    caller = Caller(_PRINCIPALS["eex_only"])
    with daily_closes.shared_daily_rows():
        first = daily_closes.curve_close_rows(caller, *_WINDOW, delivery_months=_MONTHS)
        second = daily_closes.curve_close_rows(caller, *_WINDOW, delivery_months=_MONTHS)
        dicts = daily_closes.daily_rows(caller, *_WINDOW, delivery_months=_MONTHS)
    assert len(calls) == 1
    assert first == second and first is not second
    # The dict read of the same window is its own read, never the tuples.
    assert dicts and all(isinstance(row, dict) for row in dicts)
    assert daily_closes.curve_close_rows(caller, *_WINDOW, delivery_months=()) == []


def test_the_curve_read_shares_the_postgresql_single_flight_cache(store, monkeypatch) -> None:
    """On PostgreSQL a repeat of the curve read within the cache's life runs no second read,
    as a ``daily_rows`` read does there; the dict read keeps its own key (never the tuples).
    SQLite bypasses the cache, so every read runs."""

    calls: list[tuple] = []
    original = daily_closes._curve_close_rows

    def counting(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(daily_closes, "_curve_close_rows", counting)
    caller = Caller(_PRINCIPALS["every_family"])
    first = daily_closes.curve_close_rows(caller, *_WINDOW, delivery_months=_MONTHS)
    dicts = daily_closes.daily_rows(caller, *_WINDOW, delivery_months=_MONTHS)
    second = daily_closes.curve_close_rows(caller, *_WINDOW, delivery_months=_MONTHS)

    postgres = store.dialect.name == "postgresql"
    assert len(calls) == (1 if postgres else 2)
    assert first and first == second
    assert dicts and all(isinstance(row, dict) for row in dicts)


def test_the_shared_curve_read_checks_the_deployment_token_on_every_call(store, monkeypatch):
    """As for ``daily_rows``: a caller that presented nothing never gets consented rows cached
    for an identified one, and a cache hit notes the same licensed reads as the first read."""

    daily_closes.clear_daily_rows_cache()
    noted: list[str] = []
    monkeypatch.setattr(usage, "note_licensed_read", noted.append)
    identified = Caller(_PRINCIPALS["deployment_token"])
    anonymous = Caller(_PRINCIPALS["deployment_token_anonymous"])
    try:
        first = daily_closes.curve_close_rows(identified, *_WINDOW, delivery_months=_MONTHS)
        first_notes = sorted(noted)
        noted.clear()
        again = daily_closes.curve_close_rows(identified, *_WINDOW, delivery_months=_MONTHS)
        assert first_notes and sorted(noted) == first_notes
        assert again == first
        assert "ICE_PUBLIC" in {row[2] for row in first}

        after = daily_closes.curve_close_rows(anonymous, *_WINDOW, delivery_months=_MONTHS)
        daily_closes.clear_daily_rows_cache()
        cold = daily_closes.curve_close_rows(anonymous, *_WINDOW, delivery_months=_MONTHS)
        assert "ICE_PUBLIC" not in {row[2] for row in after}
        assert after == cold
    finally:
        daily_closes.clear_daily_rows_cache()
