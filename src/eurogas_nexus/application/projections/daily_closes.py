"""Daily closes: entitled gas-price observations reduced to one close per series per day.

Spread lab, fundamentals and the position marks read the same closes. Entitlement is
applied for the caller (an API request or an explicit worker caller).
"""

from __future__ import annotations

import threading
import time as _time
from collections.abc import Iterator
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
_DAILY_ROWS_CACHE: dict[tuple[Any, ...], tuple[float, list[dict[str, Any]]]] = {}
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
    checks the window exactly (``position_inputs.delivery_month``).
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
        rows = _daily_rows(who, date_from, date_to, tenors, entitle=False, **extra)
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

    import json
    from datetime import UTC, datetime, time, timedelta

    from sqlalchemy import Text, and_, cast, func, or_

    from eurogas_nexus.application.projections.market_reads import _entitled_observation_sources
    from eurogas_nexus.db.models import MarketObservationRecord
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url
    from eurogas_nexus.domain.market.units import (
        PRICE_UNITS,
        UnitConversionError,
        canonical_price_unit,
        convert_price,
    )

    if resolve_database_url() is None:
        return []
    principal = caller_of(who).principal
    unit_scale_cache: dict[str, tuple[float, str] | None] = {}

    def _unit_scale(unit: str) -> tuple[float, str] | None:
        if unit in unit_scale_cache:
            return unit_scale_cache[unit]
        try:
            canonical = canonical_price_unit(unit)
        except UnitConversionError:
            res = (1.0, unit) if "MWH" in unit.upper() else None
            unit_scale_cache[unit] = res
            return res
        currency = PRICE_UNITS[canonical][0]
        target = f"{currency}/MWh"
        factor = 1.0 if canonical == target else convert_price(1.0, canonical, target)
        res = (factor, target)
        unit_scale_cache[unit] = res
        return res

    with get_session_factory()() as session:
        allowed_sources: set[str] | None = None
        if principal.auth_method != "legacy_public_token":
            allowed_sources = _entitled_observation_sources(session, principal)
            if not allowed_sources:
                return []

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
        query = session.query(
            MarketObservationRecord.product,
            MarketObservationRecord.price,
            MarketObservationRecord.unit,
            MarketObservationRecord.currency,
            MarketObservationRecord.observed_at_utc,
            MarketObservationRecord.source_system,
            # The stored JSON text, decoded below once per distinct text: a contract's rows
            # repeat one metadata text (hub, tenor, settlement), and the driver's per-row JSON
            # decoding was half of a 57 000-row curve read (2026-12-03, about 240 of 480 ms).
            cast(MarketObservationRecord.metadata_json, Text).label("metadata_text"),
            MarketObservationRecord.period_start_utc,
            MarketObservationRecord.period_end_utc,
        ).filter(MarketObservationRecord.unit.in_(_energy_units))
        if allowed_sources is not None:
            query = query.filter(MarketObservationRecord.source_system.in_(allowed_sources))
        # SQLite stores these timestamps without an offset; compare like with like.
        naive = session.get_bind().dialect.name == "sqlite"

        def bound(day: date) -> datetime:
            moment = datetime.combine(day, time.min, tzinfo=UTC)
            return moment.replace(tzinfo=None) if naive else moment

        if date_from:
            query = query.filter(MarketObservationRecord.observed_at_utc >= bound(date_from))
        if date_to:
            query = query.filter(
                MarketObservationRecord.observed_at_utc < bound(date_to + timedelta(days=1))
            )
        if tenors:
            stated = MarketObservationRecord.metadata_json["tenor"].as_string()
            query = query.filter(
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
            query = query.filter(or_(*windows))
        if session.get_bind().dialect.name == "postgresql":
            from sqlalchemy import literal_column

            # Push daily-close deduplication into PostgreSQL so multiple intraday snapshots
            # per (source, product, delivery period, UTC day) never cross the wire.
            utc_day = func.date(
                func.timezone(literal_column("'UTC'"), MarketObservationRecord.observed_at_utc)
            )
            records = (
                query.distinct(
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
                )
                .limit(MAX_OBSERVATION_ROWS + 1)
                .all()
            )
            records.sort(key=lambda r: r.observed_at_utc)
        else:
            records = (
                query.order_by(MarketObservationRecord.observed_at_utc)
                .limit(MAX_OBSERVATION_ROWS + 1)
                .all()
            )
        if len(records) > MAX_OBSERVATION_ROWS:
            raise ObservationWindowTooLarge(MAX_OBSERVATION_ROWS)
        rows = []
        resolved: dict[str, Any] = {}
        # Per (metadata text, product): the row's hub, tenor and flags. A contract's rows
        # repeat one metadata text, so each is decoded and resolved once (see the query).
        described: dict[tuple[str | None, str], tuple[str, bool, str, bool, bool]] = {}
        for record in records:
            text = record.metadata_text
            about = described.get((text, record.product))
            if about is None:
                metadata = (json.loads(text) if text else None) or {}
                stated = metadata.get("hub") or record.product
                resolution = resolved.get(stated)
                if resolution is None:
                    resolution = resolved[stated] = resolve_hub(stated)
                # An unresolved product keeps its stated text as its series name (the spread
                # lab lists it) and is marked unresolved, so nothing values a hub with it. No
                # first word is taken as a hub (ONT-02).
                about = described[(text, record.product)] = (
                    resolution.hub or str(stated).strip().upper(),
                    resolution.resolved,
                    str(metadata.get("tenor") or record.product).lower(),
                    bool(metadata.get("settlement")),
                    bool(metadata.get("simulated")),
                )
            hub, hub_resolved, tenor, settlement, simulated = about
            unit = _price_unit(record.currency, record.unit)
            scale = _unit_scale(unit)
            if scale is None:
                continue  # not a price per unit of energy this read can use
            raw_price = float(record.price)
            rows.append(
                {
                    "hub": hub,
                    "hub_resolved": hub_resolved,
                    "tenor": tenor,
                    "source_system": record.source_system,
                    "currency": record.currency,
                    "unit": unit,
                    "day": record.observed_at_utc.date(),
                    "observed_at_utc": record.observed_at_utc,
                    "period_start_utc": record.period_start_utc,
                    "period_end_utc": record.period_end_utc,
                    "settlement": settlement,
                    "price": raw_price,
                    "price_mwh": raw_price * scale[0],
                    "unit_mwh": scale[1],
                    "simulated": simulated or record.source_system.endswith("_Sim"),
                }
            )

    if allowed_sources is not None or not entitle:
        return rows
    return filter_entitled_rows(principal, rows, source_key="source_system")
