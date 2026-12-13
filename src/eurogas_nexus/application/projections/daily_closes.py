"""Daily closes: entitled gas-price observations reduced to one close per series per day.

Spread lab, fundamentals and the position marks read the same closes. Entitlement is
applied for the caller (an API request or an explicit worker caller).
"""

from __future__ import annotations

import threading
import time as _time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from typing import Any

from eurogas_nexus.application.caller import caller_of
from eurogas_nexus.application.projections.market_reads import filter_entitled_rows
from eurogas_nexus.domain.ontology.identity import resolve_hub

# Short single-flight cache for PostgreSQL deployments so concurrent desk endpoints
# (/api/desk/today, /api/research/spreads/board) do not run 16 simultaneous 150k-row
# scans over the single CPython GIL on cold boot. Bypassed on SQLite (unit tests).
_DAILY_ROWS_TTL_SECONDS = 15.0
_DAILY_ROWS_CACHE: dict[tuple[Any, ...], tuple[float, list[Any]]] = {}
_DAILY_ROWS_LOCKS: dict[tuple[Any, ...], threading.Lock] = {}
_DAILY_ROWS_GUARD = threading.Lock()


def clear_daily_rows_cache() -> None:
    """Clear the process-local ``daily_rows`` single-flight cache."""

    with _DAILY_ROWS_GUARD:
        _DAILY_ROWS_CACHE.clear()
        _DAILY_ROWS_LOCKS.clear()


class ObservationWindowTooLarge(ValueError):
    """The requested window holds more observations than one read may load."""


def _price_unit(currency: str, unit: str) -> str:
    """``EUR/MWh`` whether the stored unit already names the currency or not."""

    return unit if "/" in unit else f"{currency}/{unit}"


def per_mwh(price: float, unit: str) -> tuple[float, str] | None:
    """``price`` in its own currency per MWh, through the unit authority.

    ``84.50 GBp/th`` is ``28.83 GBP/MWh``; ``31.40 EUR/MWh`` is unchanged. A unit the
    authority does not know returns ``None`` unless it is already per MWh (a legacy row
    stored as ``MWh`` with its currency in the currency column), which is used as stored.
    """

    from eurogas_nexus.domain.market.units import (
        PRICE_UNITS,
        UnitConversionError,
        canonical_price_unit,
        convert_price,
    )

    try:
        canonical = canonical_price_unit(unit)
    except UnitConversionError:
        return (price, unit) if "MWH" in unit.upper() else None
    currency = PRICE_UNITS[canonical][0]
    target = f"{currency}/MWh"
    if canonical == target:
        return price, target
    return convert_price(price, canonical, target), target


def in_native_unit(hub: str, price: float, unit: str) -> tuple[float, str]:
    """``price`` in the hub's native quotation (NBP in pence per therm), for display.

    Prices are stored per MWh by the imports (a p/th settlement is stored in GBP/MWh with
    its native value in the metadata), and the desk reads NBP in p/th. The conversion is
    the unit authority's; a hub without a native unit, a unit the authority does not know,
    or a native unit in another currency (that would need FX) keeps the stored unit.
    """

    from eurogas_nexus.domain.market.units import (
        HUB_NATIVE_PRICE_UNIT,
        PRICE_UNITS,
        UnitConversionError,
        canonical_price_unit,
        convert_price,
    )

    native = HUB_NATIVE_PRICE_UNIT.get(hub)
    try:
        stored = canonical_price_unit(unit)
        if not native or canonical_price_unit(native) == stored:
            return price, unit
        native = canonical_price_unit(native)
        if PRICE_UNITS[native][0] != PRICE_UNITS[stored][0]:
            return price, unit
        return convert_price(price, stored, native), native
    except UnitConversionError:
        return price, unit


def per_mwh_in_hub_currency(hub: str, value: float, unit: str | None) -> float:
    """A price or price change entered in ``unit`` (NBP in p/th, as the desk quotes it) as the
    per-MWh figure in the hub's own currency that valuations use; the inverse of
    ``in_native_unit``. Without a unit the value already is that figure.

    Raises:
        ValueError: The unit is unknown, or in another currency than the hub's (that would need
            FX, which an entered price never silently gets).
    """

    from eurogas_nexus.domain.market.units import (
        PRICE_UNITS,
        UnitConversionError,
        canonical_price_unit,
        convert_price,
    )
    from eurogas_nexus.domain.ontology.markets import quote_currency

    if not unit:
        return value
    target_text = f"{quote_currency(hub)}/MWh"
    try:
        given, target = canonical_price_unit(unit), canonical_price_unit(target_text)
    except UnitConversionError as exc:
        raise ValueError(f"unit {unit!r} is not known") from exc
    if PRICE_UNITS[given][0] != PRICE_UNITS[target][0]:
        raise ValueError(f"unit {unit!r} is not in {hub}'s currency ({target_text})")
    return convert_price(value, given, target)


#: A spread reads daily closes; this bounds the rows one request may load (about ten years
#: of daily closes for 40 series, or less history when intraday ticks are stored too).
MAX_OBSERVATION_ROWS = 150_000


#: Within :func:`shared_daily_rows`, identical reads are answered once (see there).
_SHARED_READS: ContextVar[dict | None] = ContextVar("daily_rows_shared", default=None)


@contextmanager
def shared_daily_rows() -> Iterator[None]:
    """Answer identical :func:`daily_rows` reads once inside this block (one composed read).

    The Today read builds the book, the credit lines and the mandates, and each reads 400 days
    of closes for the same caller: three identical reads of every stored price, about 1.4 s
    each on the demo store (2026-11-18). Inside this block the second and third are served
    from the first. Rows are shared, so callers must not mutate them (none does).
    """

    token = _SHARED_READS.set({})
    try:
        yield
    finally:
        _SHARED_READS.reset(token)


def daily_rows(
    who: Any,
    date_from: date | None = None,
    date_to: date | None = None,
    *,
    tenors: tuple[str, ...] | None = None,
    delivery_months: tuple[date, ...] | None = None,
) -> list[dict[str, Any]]:
    """Entitled gas-price closes, one per series per trade date (see :func:`_daily_rows`).

    ``tenors`` narrows the read in SQL to rows whose stated tenor (``metadata_json.tenor``) is
    one of them, ignoring case as the rows' own ``tenor`` does; a row that states none is
    still read, and the caller's own tenor check decides. The marks need month-ahead and
    day-ahead only; the demo market alone stores some 30 000 closes of other tenors
    (2026-11-18).

    ``delivery_months`` (the first day of each calendar month) narrows the read in SQL to the
    contracts that deliver one of those months: a delivery window that starts within a day of
    the month's first day and ends within a day of the next month's first day (or of the
    month's last day, for a feed that states the end inclusively), so a gas-day offset in the
    stored UTC instants (05:00 or 06:00) still matches. It bounds the full-curve risk read to
    the months a book can hold (the ladder horizon) instead of every stored tenor; the caller
    checks the window exactly (``position_inputs.delivery_month``). That risk read takes these
    rows in a narrow shape, tuples instead of dicts (:func:`curve_close_rows`).
    """


    # Only a bounded curve read names delivery months; every other read calls as before.
    extra = {"delivery_months": tuple(delivery_months)} if delivery_months else {}
    shared = _SHARED_READS.get()
    principal = caller_of(who).principal
    if shared is not None:
        key = (
            getattr(principal, "principal_id", None),
            tuple(getattr(principal, "data_scopes", ()) or ()),
            date_from,
            date_to,
            tenors,
            extra.get("delivery_months"),
        )
        if key not in shared:
            shared[key] = _daily_rows_cached(who, principal, date_from, date_to, tenors, extra)
        return list(shared[key])
    return _daily_rows_cached(who, principal, date_from, date_to, tenors, extra)


def _daily_rows_cached(
    who: Any,
    principal: Any,
    date_from: date | None,
    date_to: date | None,
    tenors: tuple[str, ...] | None,
    extra: dict[str, Any],
) -> list[dict[str, Any]]:
    """Single-flight 15 s cache over PostgreSQL so concurrent desk users share one curve scan.

    The cache holds rows before the deployment token's row check, and the check runs on every
    call, hit or miss: whether a row may be read depends on the caller (one that presented
    nothing does not read consented families), which the key does not carry, and each call
    notes its own licensed reads. Other callers' rows are bounded in SQL by their data scopes,
    which the key carries.
    """

    from eurogas_nexus.application.projections.market_reads import filter_entitled_rows
    from eurogas_nexus.db.session import resolve_database_url

    db_url = resolve_database_url()
    if db_url is None or db_url.startswith("sqlite"):
        return _daily_rows(who, date_from, date_to, tenors, **extra)
    rows = _daily_rows_shared(db_url, who, principal, date_from, date_to, tenors, extra)
    if getattr(principal, "auth_method", None) == "legacy_public_token":
        return filter_entitled_rows(principal, rows, source_key="source_system")
    return rows


def _daily_rows_shared(
    db_url: str,
    who: Any,
    principal: Any,
    date_from: date | None,
    date_to: date | None,
    tenors: tuple[str, ...] | None,
    extra: dict[str, Any],
) -> list[dict[str, Any]]:
    """The single-flight read behind :func:`_daily_rows_cached`, before the token's row check."""

    cache_key = (
        db_url,
        getattr(principal, "auth_method", None),
        tuple(sorted(str(s) for s in (getattr(principal, "data_scopes", ()) or ()))),
        date_from,
        date_to,
        tuple(sorted(t.lower() for t in (tenors or ()))),
        extra.get("delivery_months"),
    )
    return _single_flight(
        cache_key, lambda: _daily_rows(who, date_from, date_to, tenors, entitle=False, **extra)
    )


def _single_flight(cache_key: tuple[Any, ...], load: Callable[[], list[Any]]) -> list[Any]:
    """``load()`` once per ``cache_key`` for :data:`_DAILY_ROWS_TTL_SECONDS`: concurrent
    callers of one key wait for the first read and share its rows (PostgreSQL only; the
    callers bypass it on SQLite). :func:`daily_rows` and :func:`curve_close_rows` use it."""

    now_mono = _time.monotonic()
    with _DAILY_ROWS_GUARD:
        cached = _DAILY_ROWS_CACHE.get(cache_key)
        if cached is not None and (now_mono - cached[0]) < _DAILY_ROWS_TTL_SECONDS:
            return list(cached[1])
        key_lock = _DAILY_ROWS_LOCKS.setdefault(cache_key, threading.Lock())

    with key_lock:
        now_mono = _time.monotonic()
        with _DAILY_ROWS_GUARD:
            cached = _DAILY_ROWS_CACHE.get(cache_key)
            if cached is not None and (now_mono - cached[0]) < _DAILY_ROWS_TTL_SECONDS:
                return list(cached[1])
        rows = load()
        with _DAILY_ROWS_GUARD:
            _DAILY_ROWS_CACHE[cache_key] = (_time.monotonic(), list(rows))
            if len(_DAILY_ROWS_CACHE) > 24:
                evicted = next(iter(_DAILY_ROWS_CACHE))
                _DAILY_ROWS_CACHE.pop(evicted, None)
                if evicted != cache_key:
                    _DAILY_ROWS_LOCKS.pop(evicted, None)
        return rows


def _daily_rows(
    who: Any,
    date_from: date | None = None,
    date_to: date | None = None,
    tenors: tuple[str, ...] | None = None,
    delivery_months: tuple[date, ...] | None = None,
    *,
    entitle: bool = True,
) -> list[dict[str, Any]]:
    """Entitled gas-price observations reduced to one close per series per trade date.

    Gas prices per unit of energy in the requested window are read, in their stored
    (native) unit: NBP in pence per therm, continental hubs in EUR/MWh. Each row also
    carries ``price_mwh`` and ``unit_mwh``, the same price in its currency per MWh through
    the unit authority (``domain.market.units``); anything that multiplies a price by MWh
    (marks, P&L, exposure) uses those, never ``price``.

    ``who`` is an API request or a :class:`~eurogas_nexus.application.caller.Caller`.
    ``entitle=False`` leaves out the deployment token's row check, for the shared cache only,
    which runs that check on every call.

    Raises:
        ObservationWindowTooLarge: above :data:`MAX_OBSERVATION_ROWS` rows.
        SQLAlchemyError: when the runtime store is unavailable.
    """

    rows: list[dict[str, Any]] = []
    with _entitled_closes(who, date_from, date_to, tenors, delivery_months) as read:
        about, scale_of = _Described(), _UnitScales()
        for product, price, unit_text, currency, observed, source, text, start, end in read.records:
            hub, hub_resolved, tenor, settlement, simulated = about(text, product)
            unit = _price_unit(currency, unit_text)
            scale = scale_of(unit)
            if scale is None:
                continue  # not a price per unit of energy this read can use
            raw_price = float(price)
            rows.append(
                {
                    "hub": hub,
                    "hub_resolved": hub_resolved,
                    "tenor": tenor,
                    "source_system": source,
                    "currency": currency,
                    "unit": unit,
                    "day": observed.date(),
                    "observed_at_utc": observed,
                    "period_start_utc": start,
                    "period_end_utc": end,
                    "settlement": settlement,
                    "price": raw_price,
                    "price_mwh": raw_price * scale[0],
                    "unit_mwh": scale[1],
                    "simulated": simulated or _simulated_source(source),
                }
            )
    if not read.filter_rows or not entitle:
        return rows
    return filter_entitled_rows(read.principal, rows, source_key="source_system")


#: The fields of a :func:`curve_close_rows` row, in order. ``day`` is the trade date of
#: ``observed_at_utc``; ``price_mwh`` is the close in its currency per MWh, as in
#: :func:`daily_rows`; ``simulated`` as there (a flagged row or a ``*_Sim`` source);
#: ``tenor`` the stated tenor, as there, so a close under a rolling label
#: (:func:`is_rolling_month_tenor`) gives way to the contract's own close at the same time.
CURVE_CLOSE_FIELDS = (
    "hub",
    "hub_resolved",
    "source_system",
    "day",
    "observed_at_utc",
    "period_start_utc",
    "period_end_utc",
    "price_mwh",
    "simulated",
    "tenor",
)

#: Stated tenors (lower case, as the rows carry them) that are the rolling front-month
#: label, not a delivery month: ``month-ahead`` (what the imports store and every reader
#: keys on) and the aliases ``instrument_catalogue.classify_tenor`` reads as the rolling
#: ``M+1`` (``ma``, ``m+1``) or the resource pool as month-ahead (``front-month``). A
#: contract's own close names its delivery month itself; a close under one of these labels is
#: that contract's price only through the label's roll onto it.
ROLLING_MONTH_TENORS = ("month-ahead", "front-month", "ma", "m+1")


def is_rolling_month_tenor(tenor: str | None) -> bool:
    """``tenor`` is a rolling front-month label (:data:`ROLLING_MONTH_TENORS`).

    The SQL side of the same test is :func:`_rolling_label_first`; the two must agree.
    """

    return bool(tenor) and tenor.lower() in ROLLING_MONTH_TENORS


#: Marks a :func:`curve_close_rows` read among the composed reads :func:`shared_daily_rows`
#: answers once, so it never answers a :func:`daily_rows` read of the same window.
_CURVE_READ = object()
_UNSEEN = object()


def curve_close_rows(
    who: Any,
    date_from: date | None,
    date_to: date | None,
    *,
    delivery_months: tuple[date, ...],
) -> list[tuple]:
    """The full-curve risk read: the closes of the contracts delivering ``delivery_months``,
    as tuples of :data:`CURVE_CLOSE_FIELDS` instead of :func:`daily_rows` dicts.

    The same read as ``daily_rows(who, date_from, date_to, delivery_months=...)``: the same
    statement (entitlement pushed into SQL, the same delivery windows, time order and row
    bound), the same hub resolution, unit scale and simulated flag, and the same row-level
    licensing check for the deployment token; the rows are those, field for field, cut to
    what ``position_inputs.tenor_close_series`` needs. A heavy book reads some 57 000 closes
    here, and building a 15-key dict per row through the ORM was most of the position
    ladder's time (2026-12-04: 620 of 1 010 ms on a 6-hub, 36-month fixture). On PostgreSQL
    it goes through the same single-flight cache as :func:`daily_rows` (its own key).
    """

    months = tuple(delivery_months)
    if not months:
        return []
    shared = _SHARED_READS.get()
    principal = caller_of(who).principal
    if shared is None:
        return _curve_close_rows_cached(who, principal, date_from, date_to, months)
    key = (
        _CURVE_READ,
        getattr(principal, "principal_id", None),
        tuple(getattr(principal, "data_scopes", ()) or ()),
        date_from,
        date_to,
        months,
    )
    if key not in shared:
        shared[key] = _curve_close_rows_cached(who, principal, date_from, date_to, months)
    return list(shared[key])


def _curve_close_rows_cached(
    who: Any,
    principal: Any,
    date_from: date | None,
    date_to: date | None,
    delivery_months: tuple[date, ...],
) -> list[tuple]:
    """:func:`curve_close_rows` through the PostgreSQL single-flight cache that
    :func:`daily_rows` uses (:func:`_single_flight`), under its own key, with the same
    caller and window parts as a ``daily_rows(delivery_months=...)`` read."""

    from eurogas_nexus.db.session import resolve_database_url

    db_url = resolve_database_url()
    if db_url is None or db_url.startswith("sqlite"):
        return _curve_close_rows(who, date_from, date_to, delivery_months)
    rows = _curve_close_rows_shared(db_url, who, principal, date_from, date_to, delivery_months)
    if getattr(principal, "auth_method", None) == "legacy_public_token":
        return _token_checked_curve_rows(principal, rows)
    return rows


def _curve_close_rows_shared(
    db_url: str,
    who: Any,
    principal: Any,
    date_from: date | None,
    date_to: date | None,
    delivery_months: tuple[date, ...],
) -> list[tuple]:
    """The single-flight read behind :func:`_curve_close_rows_cached`, before the token's row
    check, which runs on every call as for :func:`daily_rows` (see :func:`_daily_rows_cached`)."""

    cache_key = (
        _CURVE_READ,
        db_url,
        getattr(principal, "auth_method", None),
        tuple(sorted(str(s) for s in (getattr(principal, "data_scopes", ()) or ()))),
        date_from,
        date_to,
        delivery_months,
    )
    return _single_flight(
        cache_key,
        lambda: _curve_close_rows(who, date_from, date_to, delivery_months, entitle=False),
    )


def _curve_close_rows(
    who: Any,
    date_from: date | None,
    date_to: date | None,
    delivery_months: tuple[date, ...],
    *,
    entitle: bool = True,
) -> list[tuple]:
    """:func:`curve_close_rows` without the composed-read sharing; ``entitle=False`` leaves out
    the deployment token's row check, for the shared cache only."""

    rows: list[tuple] = []
    append = rows.append
    with _entitled_closes(who, date_from, date_to, None, delivery_months) as read:
        about, scale_of = _Described(), _UnitScales()
        # Per (unit, currency): the per-MWh factor, or None for a unit this read skips.
        factors: dict[tuple[str, str], float | None] = {}
        for product, price, unit_text, currency, observed, source, text, start, end in read.records:
            factor = factors.get((unit_text, currency), _UNSEEN)
            if factor is _UNSEEN:
                scale = scale_of(_price_unit(currency, unit_text))
                factor = factors[(unit_text, currency)] = None if scale is None else scale[0]
            if factor is None:
                continue  # not a price per unit of energy this read can use
            hub, hub_resolved, tenor, _settlement, simulated = about(text, product)
            append(
                (
                    hub,
                    hub_resolved,
                    source,
                    observed.date(),
                    observed,
                    start,
                    end,
                    float(price) * factor,
                    simulated or _simulated_source(source),
                    tenor,
                )
            )
    if not read.filter_rows or not entitle:
        return rows
    return _token_checked_curve_rows(read.principal, rows)


def _token_checked_curve_rows(principal: Any, rows: list[tuple]) -> list[tuple]:
    """The deployment token's row check on :func:`curve_close_rows` tuples:
    ``filter_entitled_rows``' own per-row decision (and licensed-read note) for each row."""

    from eurogas_nexus.application.projections.market_reads import row_allowed

    return [row for row in rows if row_allowed(principal, row[2])]


def _simulated_source(source: str) -> bool:
    """A ``*_Sim`` source: the one test both close shapes apply, as before (case kept)."""

    return source.endswith("_Sim")


class _Described:
    """Per (metadata text, product): the row's hub, whether it resolved, tenor, settlement
    and simulated flags. A contract's rows repeat one metadata text, so each is decoded and
    resolved once (see :func:`_entitled_closes`)."""

    def __init__(self) -> None:
        self._described: dict[tuple[str | None, str], tuple[str, bool, str, bool, bool]] = {}
        self._resolved: dict[str, Any] = {}

    def __call__(self, text: str | None, product: str) -> tuple[str, bool, str, bool, bool]:
        about = self._described.get((text, product))
        if about is not None:
            return about
        import json

        metadata = (json.loads(text) if text else None) or {}
        stated = metadata.get("hub") or product
        resolution = self._resolved.get(stated)
        if resolution is None:
            resolution = self._resolved[stated] = resolve_hub(stated)
        # An unresolved product keeps its stated text as its series name (the spread lab
        # lists it) and is marked unresolved, so nothing values a hub with it. No first word
        # is taken as a hub (ONT-02).
        about = self._described[(text, product)] = (
            resolution.hub or str(stated).strip().upper(),
            resolution.resolved,
            str(metadata.get("tenor") or product).lower(),
            bool(metadata.get("settlement")),
            bool(metadata.get("simulated")),
        )
        return about


class _UnitScales:
    """Per stored unit: (factor to its currency per MWh, that unit), or ``None`` for a unit
    the read cannot use; the unit authority is asked once per distinct unit."""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[float, str] | None] = {}

    def __call__(self, unit: str) -> tuple[float, str] | None:
        if unit in self._cache:
            return self._cache[unit]
        from eurogas_nexus.domain.market.units import (
            PRICE_UNITS,
            UnitConversionError,
            canonical_price_unit,
            convert_price,
        )

        try:
            canonical = canonical_price_unit(unit)
        except UnitConversionError:
            res = (1.0, unit) if "MWH" in unit.upper() else None
            self._cache[unit] = res
            return res
        currency = PRICE_UNITS[canonical][0]
        target = f"{currency}/MWh"
        factor = 1.0 if canonical == target else convert_price(1.0, canonical, target)
        res = (factor, target)
        self._cache[unit] = res
        return res


class _Read:
    """One entitled close read in progress (:func:`_entitled_closes`)."""

    def __init__(self, principal: Any) -> None:
        self.principal = principal
        #: Selected rows: product, price, unit, currency, observed_at_utc, source_system,
        #: metadata text, period_start_utc, period_end_utc; in a total order (see
        #: :func:`_entitled_closes`): time, a rolling label before a contract's own name,
        #: then the primary key.
        self.records: Any = ()
        #: True when no entitlement was pushed into SQL (the deployment token): the caller
        #: applies the row-level licensing check (``market_reads.filter_entitled_rows``).
        self.filter_rows = False


@contextmanager
def _entitled_closes(
    who: Any,
    date_from: date | None,
    date_to: date | None,
    tenors: tuple[str, ...] | None,
    delivery_months: tuple[date, ...] | None,
) -> Iterator[_Read]:
    """The one close statement :func:`daily_rows` and :func:`curve_close_rows` share.

    Prices per unit of energy (MWh, therm), the caller's entitled sources pushed into SQL as
    an ``IN`` (PR #80; the deployment token keeps its row-level check, see :class:`_Read`),
    the trade-date window, the stated tenors and the delivery windows (see
    :func:`daily_rows`), bounded at :data:`MAX_OBSERVATION_ROWS`. Units are matched as an
    ``IN`` list, which the ``(source_system, unit, observed_at_utc)`` index serves (migration
    0103). On PostgreSQL the read keeps one close per source, product, delivery window and
    UTC day (the last, ``DISTINCT ON``), so intraday snapshots never cross the wire. Rows
    are streamed from a Core statement: the ORM's per-row entities cost more than the SQL
    itself on a 57 000-row read.

    The order is total, so both databases return the same rows in the same order on every
    run. Readers keep a day's last close per series, and two closes can share an instant: a
    contract's own close and the month-ahead close of the same delivery month, published at
    the same time on the same trade date, both map onto that month's full-curve series.
    Ordered by time alone, which of the two came last was left to the database: PostgreSQL's
    parallel sort moved the full-curve VaR from run to run (2026-12-04), and with the
    ``DISTINCT ON`` read the product names' sort order decided it (a month-ahead product
    named after the contract's sorts last and won). At equal time a close under a rolling
    label (:func:`is_rolling_month_tenor`) comes first, so the contract's own close, which
    names its delivery month itself, is read last and wins; any remaining tie is ordered by
    the primary key in binary (code point) order, the same on SQLite and on PostgreSQL
    whatever the database's collation, never by physical order. Within one ``DISTINCT ON``
    group the close kept is the last in that same order, the one SQLite's readers keep.
    ``position_inputs.tenor_series_of_closes`` applies the same preference itself; the curve
    snapshot's own read (``position_inputs.curve_quotes``) orders by the same terms
    (:func:`same_instant_order`) and its pick (``curve_snapshot``) applies the same preference.
    """

    from datetime import UTC, datetime, time, timedelta

    from sqlalchemy import Text, and_, cast, func, or_, select

    from eurogas_nexus.application.projections.market_reads import _entitled_observation_sources
    from eurogas_nexus.db.models import MarketObservationRecord
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url

    read = _Read(caller_of(who).principal)
    if resolve_database_url() is None:
        yield read
        return
    principal = read.principal
    with get_session_factory()() as session:
        allowed_sources: set[str] | None = None
        if principal.auth_method != "legacy_public_token":
            allowed_sources = _entitled_observation_sources(session, principal)
            if not allowed_sources:
                yield read
                return

        _energy_units = (
            "EUR/MWh",
            "GBP/MWh",
            "USD/MWh",
            "CAD/MWh",
            "eur/mwh",
            "gbp/mwh",
            "usd/mwh",
            "EUR/MWH",
            "GBP/MWH",
            "USD/MWH",
            "MWh",
            "GBp/th",
            "p/th",
            "P/TH",
            "p/therm",
            "GBp/therm",
            "GBP/therm",
            "USD/MMBtu",
            "EUR/MWh/d",
            "GBP/MWh/d",
        )
        statement = select(
            MarketObservationRecord.product,
            MarketObservationRecord.price,
            MarketObservationRecord.unit,
            MarketObservationRecord.currency,
            MarketObservationRecord.observed_at_utc,
            MarketObservationRecord.source_system,
            # The stored JSON text, decoded once per distinct text (``_Described``): a
            # contract's rows repeat one metadata text (hub, tenor, settlement), and the
            # driver's per-row JSON decoding was half of a 57 000-row curve read (2026-12-03,
            # about 240 of 480 ms).
            cast(MarketObservationRecord.metadata_json, Text).label("metadata_text"),
            MarketObservationRecord.period_start_utc,
            MarketObservationRecord.period_end_utc,
        ).where(MarketObservationRecord.unit.in_(_energy_units))
        if allowed_sources is not None:
            statement = statement.where(MarketObservationRecord.source_system.in_(allowed_sources))
        else:
            read.filter_rows = True
        # SQLite stores these timestamps without an offset; compare like with like.
        naive = session.get_bind().dialect.name == "sqlite"

        def bound(day: date) -> datetime:
            moment = datetime.combine(day, time.min, tzinfo=UTC)
            return moment.replace(tzinfo=None) if naive else moment

        if date_from:
            statement = statement.where(MarketObservationRecord.observed_at_utc >= bound(date_from))
        if date_to:
            statement = statement.where(
                MarketObservationRecord.observed_at_utc < bound(date_to + timedelta(days=1))
            )
        if tenors:
            stated = MarketObservationRecord.metadata_json["tenor"].as_string()
            statement = statement.where(
                or_(
                    stated.is_(None),
                    func.lower(stated).in_([tenor.lower() for tenor in tenors]),
                )
            )
        if delivery_months:
            windows = []
            for first in sorted(set(delivery_months)):
                after = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
                windows.append(
                    and_(
                        MarketObservationRecord.period_start_utc
                        >= bound(first - timedelta(days=1)),
                        MarketObservationRecord.period_start_utc
                        < bound(first + timedelta(days=1)),
                        # The next month's first day, or the month's last (an inclusive end).
                        MarketObservationRecord.period_end_utc
                        >= bound(after - timedelta(days=2)),
                        MarketObservationRecord.period_end_utc
                        < bound(after + timedelta(days=1)),
                    )
                )
            statement = statement.where(or_(*windows))
        observation_id = MarketObservationRecord.observation_id
        if session.get_bind().dialect.name == "postgresql":
            from sqlalchemy import literal_column

            # Push daily-close deduplication into PostgreSQL so multiple intraday snapshots
            # per (source, product, delivery period, UTC day) never cross the wire.
            utc_day = func.date(
                func.timezone(literal_column("'UTC'"), MarketObservationRecord.observed_at_utc)
            )
            closes = (
                statement.add_columns(
                    observation_id.label("observation_key"),
                    _rolling_label_first().label("rolling_rank"),
                )
                .distinct(
                    MarketObservationRecord.source_system,
                    MarketObservationRecord.product,
                    MarketObservationRecord.period_start_utc,
                    MarketObservationRecord.period_end_utc,
                    utc_day,
                )
                .order_by(
                    MarketObservationRecord.source_system,
                    MarketObservationRecord.product,
                    MarketObservationRecord.period_start_utc,
                    MarketObservationRecord.period_end_utc,
                    utc_day,
                    MarketObservationRecord.observed_at_utc.desc(),
                    # The group's last close in the order below (binary key order).
                    observation_id.collate("C").desc(),
                )
                .limit(MAX_OBSERVATION_ROWS + 1)
                .subquery("closes")
            )
            statement = select(
                *(closes.c[column.name] for column in statement.selected_columns)
            ).order_by(
                closes.c.observed_at_utc,
                closes.c.rolling_rank,
                closes.c.observation_key.collate("C"),
            )
        else:
            statement = statement.order_by(
                MarketObservationRecord.observed_at_utc,
                # Rolling labels first, then the key in binary order (PostgreSQL's "C" above).
                *same_instant_order(session.get_bind().dialect.name),
            ).limit(MAX_OBSERVATION_ROWS + 1)
        read.records = _bounded(session.connection().execute(statement))
        yield read


def same_instant_order(dialect_name: str) -> tuple[Any, Any]:
    """The ORDER BY terms that follow ``observed_at_utc`` in a read of closes: at one instant a
    rolling label first (:func:`_rolling_label_first`), then the primary key in binary order
    (``COLLATE "C"`` on PostgreSQL, SQLite's default), so a reader that keeps the last close of
    an instant keeps the contract's own close, and the same one on both databases.

    The order of :func:`_entitled_closes` (its SQLite read; its PostgreSQL read orders the
    ``DISTINCT ON`` subquery's columns the same way) and of the curve snapshot's own read
    (``position_inputs.curve_quotes``): one definition, so the snapshot and the VaR series
    agree on each contract's last close.
    """

    from eurogas_nexus.db.models import MarketObservationRecord

    key = MarketObservationRecord.observation_id
    return _rolling_label_first(), key.collate("C") if dialect_name == "postgresql" else key


def _rolling_label_first() -> Any:
    """0 for a row whose stated tenor is a rolling month label, else 1: the SQL side of
    :func:`is_rolling_month_tenor`, on the tenor ``_Described`` states (the metadata's
    ``tenor`` when it is not empty, else the product, in lower case)."""

    from sqlalchemy import case, func

    from eurogas_nexus.db.models import MarketObservationRecord

    stated = func.lower(
        func.coalesce(
            func.nullif(MarketObservationRecord.metadata_json["tenor"].as_string(), ""),
            MarketObservationRecord.product,
        )
    )
    # A simple CASE: the stated tenor is extracted once per row (the sort evaluates this for
    # every row of a 57 000-row read; a searched CASE with IN and LIKE extracted it twice).
    return case({tenor: 0 for tenor in ROLLING_MONTH_TENORS}, value=stated, else_=1)


def _bounded(records: Iterable[Any]) -> Iterator[Any]:
    """``records`` one by one, refusing the read past :data:`MAX_OBSERVATION_ROWS`."""

    count = 0
    for record in records:
        count += 1
        if count > MAX_OBSERVATION_ROWS:
            raise ObservationWindowTooLarge(MAX_OBSERVATION_ROWS)
        yield record
