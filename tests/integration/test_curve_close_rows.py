"""The full-curve risk read in its narrow row shape is the dict read, field for field.

``daily_closes.curve_close_rows`` is what the position ladder's full-curve VaR reads (through
``position_inputs.tenor_close_history``): the closes of the contracts delivering the held
months, as tuples of ``CURVE_CLOSE_FIELDS`` instead of one 15-key dict per close. It must be
the same read as ``daily_rows(delivery_months=...)``: the same SQL (entitlement pushed into
SQL as an ``IN``, the same delivery windows and row bound), the same hub resolution, unit
scale and simulated flag, and the same row-level licensing check for the deployment token.
These tests compare the two on one seeded table, for scoped principals (push-down) and the
deployment token (row filter), and check that the series the VaR reads are equal.

The read's order is total, and the series keeps one close per day by a stated rule: a later
close wins; at the same instant a contract's own close wins over a month-ahead (rolling label)
close of the same delivery month; any remaining tie goes by the primary key in binary order.
The tie tests build those ties in both row orders and check the series and the VaR.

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
    # Same rows, field for field, in the same order: the read's order is total (time, a
    # rolling label before a contract's own name, the primary key), so rows tied on
    # observed_at_utc (several sources share one instant here) come back alike on PostgreSQL.
    assert narrow == _as_curve_fields(dicts)
    observed = daily_closes.CURVE_CLOSE_FIELDS.index("observed_at_utc")
    assert [row[observed] for row in narrow] == sorted(row[observed] for row in narrow)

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


# ---------------------------------------------- one close per day when two share an instant
#
# A contract's own close and the month-ahead close of the same delivery month can be published
# at the same instant on the same trade date: both map onto that month's full-curve series.
# PostgreSQL's parallel sort does not keep the order of rows tied on ``observed_at_utc``, so
# which of the two the series kept changed between runs and moved the position ladder's VaR
# (2026-12-04, 6 hubs x 36 months: VaR 95 544,596.46 / 585,786.36 / 516,123.47 in three runs
# of one store). With main's one-close-per-product-and-day read (DISTINCT ON, then a stable
# time sort) the figure stopped moving but the product names' sort order picked the winner:
# "ZTP MA" sorts after "ZTP Jan-27" and won on PostgreSQL, "ZTP Front" sorts before it; the
# same store gave another VaR on SQLite (2026-12-09, 6 hubs: 572,078.19 against 506,299.43).
# The rule: at the same instant the contract's own close wins (it names its
# delivery month; the month-ahead row is a rolling label rolled onto it); a remaining tie
# goes by the primary key in binary order, never by physical order.

_TIE_HUB, _TIE_SOURCE = "ZTP", "EEX"
_JAN = (_at(date(2027, 1, 1), 5), _at(date(2027, 2, 1), 5))
_FEB = (_at(date(2027, 2, 1), 5), _at(date(2027, 3, 1), 5))
_TIE_DAYS = tuple(
    day
    for day in (date(2026, 10, 1) + timedelta(days=n) for n in range(61))
    if day.weekday() < 5
)
_TIE_WINDOW = (_TIE_DAYS[0], _TIE_DAYS[-1])


def _tie_price(series: int, k: int) -> float:
    """Invented closes: the own Jan-27, the month-ahead rolled onto Jan-27, the own Feb-27."""

    return round(
        (30.0, 41.0, 31.5)[series] + (0.37, -0.53, 0.29)[series] * ((k * 7) % 11 - 5), 4
    )


def _tie_record(oid: str, product: str, tenor: str, window: tuple, day: date, price: float,
                minute: int = 30) -> MarketObservationRecord:
    return MarketObservationRecord(
        observation_id=oid, market_venue="EEX", product=product, price=price,
        unit="EUR/MWh", currency="EUR", period_start_utc=window[0], period_end_utc=window[1],
        observed_at_utc=_at(day, 17) + timedelta(minutes=minute),
        source_system=_TIE_SOURCE, source_reference="test:tie", freshness="end_of_day",
        quality_score=1.0, research_only=True,
        metadata_json={"hub": _TIE_HUB, "tenor": tenor, "settlement": True},
    )


def _tie_records(own_first: bool, rolled_product: str = "ZTP MA") -> list[MarketObservationRecord]:
    """Each trade date: the own Jan-27 close and the month-ahead close of Jan-27 at one
    instant, and the own Feb-27 close. ``own_first`` flips both the insertion order and the
    primary keys, so neither physical order nor the key alone can decide the winner;
    ``rolled_product`` names the month-ahead product, so neither can its name's sort order."""

    records = []
    for k, day in enumerate(_TIE_DAYS):
        own = _tie_record(f"tie-{k:03d}-{'a' if own_first else 'b'}", "ZTP Jan-27", "jan-27",
                          _JAN, day, _tie_price(0, k))
        rolled = _tie_record(f"tie-{k:03d}-{'b' if own_first else 'a'}", rolled_product,
                             "month-ahead", _JAN, day, _tie_price(1, k))
        records += [own, rolled] if own_first else [rolled, own]
        records.append(_tie_record(f"tie-{k:03d}-feb", "ZTP Feb-27", "feb-27", _FEB, day,
                                   _tie_price(2, k)))
    return records


def _seed(store, records) -> None:
    with sessionmaker(bind=store)() as session:
        session.add_all(records)
        session.commit()


def _var(series_by_key) -> tuple[float | None, float | None]:
    """Full-curve VaR 95 and ES 97.5 of a long Jan-27 / short Feb-27 ZTP calendar spread."""

    from eurogas_nexus.domain.risk.curve_var import CurveExposure, compute_full_curve_var

    result = compute_full_curve_var(
        [
            CurveExposure(_TIE_HUB, "2027-01", 31_000.0),
            CurveExposure(_TIE_HUB, "2027-02", -28_000.0),
        ],
        {key: dict(closes) for key, closes in series_by_key.items()},
        min_observations=20,
    )
    return result.var_95_1d, result.cvar_975_1d


_OWN_JAN = {day: _tie_price(0, k) for k, day in enumerate(_TIE_DAYS)}
_ROLLED_JAN = {day: _tie_price(1, k) for k, day in enumerate(_TIE_DAYS)}
_OWN_FEB = {day: _tie_price(2, k) for k, day in enumerate(_TIE_DAYS)}


@pytest.mark.parametrize("rolled_product", ["ZTP MA", "ZTP Front"])
@pytest.mark.parametrize("own_first", [True, False], ids=["own_first", "month_ahead_first"])
def test_a_contracts_own_close_wins_a_tie_with_the_month_ahead_in_either_row_order(
    store, own_first, rolled_product
) -> None:
    _seed(store, _tie_records(own_first, rolled_product))
    caller = Caller(_PRINCIPALS["every_family"])

    narrow = daily_closes.curve_close_rows(caller, *_TIE_WINDOW, delivery_months=_MONTHS)
    dicts = daily_closes.daily_rows(caller, *_TIE_WINDOW, delivery_months=_MONTHS)
    ties = [row for row in narrow if row[0] == _TIE_HUB]
    assert len(ties) == 3 * len(_TIE_DAYS)

    # SQL: a total order. At one instant the month-ahead row comes first and the contract's
    # own close last, whatever the insertion order or the primary keys; the two shapes agree.
    tenor = daily_closes.CURVE_CLOSE_FIELDS.index("tenor")
    jan = [row[tenor] for row in ties if row[tenor] != "feb-27"]
    assert jan == ["month-ahead", "jan-27"] * len(_TIE_DAYS)
    assert narrow == _as_curve_fields(dicts)

    # Python: the own close is kept, in the read's order and in the reverse order.
    expected = {(_TIE_HUB, "2027-01"): _OWN_JAN, (_TIE_HUB, "2027-02"): _OWN_FEB}
    for rows in (ties, ties[::-1]):
        series = position_inputs.tenor_series_of_closes(rows)
        assert {key: s.closes for key, s in series.items()} == expected
    for rows in (dicts, dicts[::-1]):
        series = position_inputs.tenor_close_series(rows)
        assert {key: series[key].closes for key in expected} == expected

    # The VaR is the figure of the own closes alone (computed from the seeded prices, not
    # through the read), and the month-ahead closes would have given another one.
    by_read = position_inputs.tenor_series_of_closes(narrow)
    var = _var({key: s.closes for key, s in by_read.items() if key in expected})
    assert var == _var(expected)
    assert var[0] is not None and var[0] > 0
    assert _var({(_TIE_HUB, "2027-01"): _ROLLED_JAN, (_TIE_HUB, "2027-02"): _OWN_FEB}) != var


@pytest.mark.parametrize("insert_first", ["tie-B", "tie-a"])
def test_a_remaining_tie_goes_by_the_primary_key_in_binary_order(store, insert_first) -> None:
    """Two closes of one contract from one source at one instant (a republished close): the
    one whose key sorts last in binary order is read last and kept, on SQLite and PostgreSQL
    alike, whatever the insertion order ("tie-B" < "tie-a" in binary; a linguistic collation
    would put "tie-a" first)."""

    day = _TIE_DAYS[0]
    first = _tie_record("tie-B", "ZTP Jan-27", "jan-27", _JAN, day, 30.0)
    second = _tie_record("tie-a", "ZTP Jan-27", "jan-27", _JAN, day, 30.5)
    _seed(store, [first, second] if insert_first == "tie-B" else [second, first])
    caller = Caller(_PRINCIPALS["every_family"])

    narrow = daily_closes.curve_close_rows(caller, day, day, delivery_months=_MONTHS)
    ties = [row for row in narrow if row[0] == _TIE_HUB]
    # SQLite reads both, the kept one last; PostgreSQL's one-close-per-contract-and-day read
    # (DISTINCT ON) returns only that one.
    postgres = store.dialect.name == "postgresql"
    assert [row[7] for row in ties] == ([30.5] if postgres else [30.0, 30.5])
    series = position_inputs.tenor_series_of_closes(narrow)
    assert series[(_TIE_HUB, "2027-01")].closes == {day: 30.5}



# The curve snapshot (``position_inputs.curve_quotes``) reads the same table with its own
# statement. It ordered by time alone and kept the first of two closes at one instant, so the
# database's row order priced the month: on the 6-hub benchmark store (2026-12-13) SQLite showed
# the month-ahead close on all six Jan-27 points and PostgreSQL on three, while the VaR series
# held the own close. The snapshot now applies the VaR series' rule (own close over a rolling
# label at one instant, then the primary key in binary order, the close read last kept).


def _snapshot_jan(caller, last_day: date) -> list[tuple[float, str]]:
    """The tie hub's Jan-27 quote in the curve snapshot as of ``last_day``: (price, label)."""

    quotes = position_inputs.curve_quotes(
        caller, last_day - timedelta(days=position_inputs.CURVE_QUOTE_LOOKBACK_DAYS), last_day
    )
    return [
        (quote.price, quote.label)
        for quote in quotes
        if quote.hub == _TIE_HUB and quote.first_day == _JAN[0].date()
    ]


@pytest.mark.parametrize("rolled_product", ["ZTP MA", "ZTP Front"])
@pytest.mark.parametrize("own_first", [True, False], ids=["own_first", "month_ahead_first"])
def test_the_curve_snapshot_prices_a_month_with_the_close_the_var_series_keeps(
    store, own_first, rolled_product
) -> None:
    """Own Jan-27 close and the month-ahead close rolled onto Jan-27 at one instant, in both
    insertion orders and key orders, with a month-ahead product named to sort after ("ZTP MA")
    and before ("ZTP Front") the contract: the snapshot's Jan-27 is the contract's own close,
    the one the full-curve VaR series keeps for that day, on SQLite and PostgreSQL alike."""

    _seed(store, _tie_records(own_first, rolled_product))
    caller = Caller(_PRINCIPALS["every_family"])
    last = _TIE_DAYS[-1]

    narrow = daily_closes.curve_close_rows(caller, *_TIE_WINDOW, delivery_months=_MONTHS)
    var_close = position_inputs.tenor_series_of_closes(narrow)[(_TIE_HUB, "2027-01")].closes[last]
    assert var_close == _OWN_JAN[last] != _ROLLED_JAN[last]
    assert _snapshot_jan(caller, last) == [(var_close, "jan-27")]


@pytest.mark.parametrize("insert_first", ["tie-B", "tie-a"])
def test_the_curve_snapshot_breaks_a_remaining_tie_by_the_primary_key_in_binary_order(
    store, insert_first
) -> None:
    """A republished close (one contract, one source, one instant): the snapshot keeps the
    close whose key sorts last in binary order, as the VaR series does, whatever the insertion
    order or the database's collation ("tie-B" < "tie-a" in binary order)."""

    day = _TIE_DAYS[0]
    first = _tie_record("tie-B", "ZTP Jan-27", "jan-27", _JAN, day, 30.0)
    second = _tie_record("tie-a", "ZTP Jan-27", "jan-27", _JAN, day, 30.5)
    _seed(store, [first, second] if insert_first == "tie-B" else [second, first])
    caller = Caller(_PRINCIPALS["every_family"])

    narrow = daily_closes.curve_close_rows(caller, day, day, delivery_months=_MONTHS)
    assert position_inputs.tenor_series_of_closes(narrow)[(_TIE_HUB, "2027-01")].closes == {
        day: 30.5
    }
    assert _snapshot_jan(caller, day) == [(30.5, "jan-27")]


#: Stated tenors (metadata, else the product) and whether each is a rolling month label.
_LABELS = (
    ({"tenor": "month-ahead"}, "ZTP X", True),
    ({"tenor": "Month-Ahead"}, "ZTP X", True),
    ({"tenor": "front-month"}, "ZTP X", True),
    ({"tenor": "MA"}, "ZTP X", True),
    ({"tenor": "m+1"}, "ZTP X", True),
    ({"tenor": ""}, "month-ahead", True),  # an empty tenor: the product is the tenor
    (None, "month-ahead", True),
    ({"hub": "ZTP"}, "ZTP Jan-27", False),
    ({"tenor": "jan-27"}, "month-ahead", False),  # the stated tenor, not the product
    ({"tenor": "2027-01"}, "ZTP X", False),
    ({"tenor": "m+2"}, "ZTP X", False),
)


def test_the_sql_order_and_the_python_rule_agree_on_which_labels_are_rolling(store) -> None:
    day = _TIE_DAYS[0]
    records = []
    for index, (metadata, product, _rolling) in enumerate(_LABELS):
        # One instant; each its own delivery start (minutes apart, still January), so
        # PostgreSQL's one close per product, window and day keeps every row.
        window = (_JAN[0] + timedelta(minutes=index), _JAN[1])
        record = _tie_record(f"label-{index:02d}", product, "", window, day, 30.0 + index)
        record.metadata_json = None if metadata is None else {"hub": _TIE_HUB, **metadata}
        records.append(record)
    _seed(store, records)
    caller = Caller(_PRINCIPALS["every_family"])

    rows = [
        row
        for row in daily_closes.daily_rows(caller, day, day, delivery_months=_MONTHS)
        if row["source_system"] == _TIE_SOURCE and row["price"] >= 30.0
    ]
    by_price = {30.0 + index: rolling for index, (_m, _p, rolling) in enumerate(_LABELS)}
    assert [daily_closes.is_rolling_month_tenor(row["tenor"]) for row in rows] == [
        by_price[row["price"]] for row in rows
    ]
    # Every rolling label first, then every other row (each group in key order).
    assert [by_price[row["price"]] for row in rows] == sorted(by_price.values(), reverse=True)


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
