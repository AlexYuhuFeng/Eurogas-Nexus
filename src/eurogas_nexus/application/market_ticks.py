"""Store ticks from a licensed exchange/broker feed (or the demo simulator).

One call stores a batch of top-of-book quotes with the session fields the feed carries
(``domain/market/feed.py``) and the trade prints, under the source family. PostgreSQL stays
the event log the quote stream reads.

Sources: the licensed families the operator import accepts (``EEX``, ``ICE_OCM``,
``Trayport``), entitled per principal as every quote is; and ``EEX_Sim`` (the demo exchange
feed simulator) only where simulated sources are allowed (the demo profile), stored
``simulated``. Prices arrive in the hub's native quotation (NBP p/th, the others EUR/MWh) and
are stored per MWh in the quote currency with the native values in the metadata; sizes arrive
in the screen convention (MW, NBP therms/day) and are stored per gas day in MWh, as the CSV
import does. A tick may also state the tradable depth of each side over the gas day
(``bid_depth_mwh`` / ``ask_depth_mwh``, MWh per gas day, ``feed.TRADABLE_DEPTH_KEYS``): kept
in the metadata as stated, apart from the size at the touch.

许可行情源（或演示模拟器）的逐笔报价与成交入库。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from eurogas_nexus.domain.market.feed import (
    TRADABLE_DEPTH_KEYS,
    FeedError,
    TradePrint,
    check_jump,
    check_not_future,
    check_plausible_price,
)
from eurogas_nexus.domain.market.gas_day import gas_day_label
from eurogas_nexus.domain.market.products import ProductCodeError, board_tenor, resolve_product
from eurogas_nexus.domain.market.units import HUB_NATIVE_PRICE_UNIT, convert_energy, convert_price
from eurogas_nexus.ingestion.licensed_quote_import import (
    _PRODUCT_ALIASES,
    LICENSED_QUOTE_SOURCES,
    SUPPORTED_HUBS,
    intake_hub,
)

SIMULATED_FEED_SOURCES = {"EEX_Sim": "EEX (simulated)", "DEMO_Sim": "Exchange feed (simulated)"}
MAX_TICKS_PER_CALL = 5_000
_SESSION_PRICE_FIELDS = ("open", "high", "low", "vwap", "settlement", "prior_settlement", "last")


@dataclass
class TickBatchResult:
    quotes: int
    trades: int
    quote_rows: tuple[dict[str, Any], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {"quotes": self.quotes, "trades": self.trades}


def _venue(source_system: str) -> str:
    return LICENSED_QUOTE_SOURCES.get(source_system) or SIMULATED_FEED_SOURCES[source_system]


def check_source(source_system: str, *, simulated_allowed: bool) -> bool:
    """Whether ``source_system`` may be stored here; returns whether it is simulated.

    Hard customer-delivery boundary: ``trial`` and ``release`` environments NEVER accept
    simulated exchange feeds (``DEMO_Sim``, ``EEX_Sim``), even if a caller passes
    ``simulated_allowed=True``.
    """

    if source_system in LICENSED_QUOTE_SOURCES:
        return False
    if source_system in SIMULATED_FEED_SOURCES:
        from eurogas_nexus.core.config import runtime_environment

        if runtime_environment() in {"trial", "release"} or not simulated_allowed:
            raise FeedError("simulated feeds are accepted only in the demo profile")
        return True
    raise FeedError(
        f"source must be one of {sorted([*LICENSED_QUOTE_SOURCES, *SIMULATED_FEED_SOURCES])}"
    )


#: Data-scope prefix that lets a connector's service key publish a venue's prices.
PUBLISH_PREFIX = "PUBLISH:"


def publisher_refusal(principal: Any, source_system: str) -> str | None:
    """Why ``principal`` may not deliver ticks under ``source_system``, or ``None``.

    A licensed label (``EEX``, ``ICE_OCM``, ``Trayport``) tells every reader the price came
    from that venue under the firm's licence. Only the venue's connector may write it
    (security review H4): a **service** identity, authenticated by its own **identity key**,
    whose data scopes name ``PUBLISH:<family>``. Reading a family (``EEX``) or everything
    (``*``) is not a licence to publish as the venue; a person, a browser session and the
    deployment token never publish one. A person who holds a screen export imports it as a
    file, which is labelled as a file import by that person. Simulated sources are labelled
    simulated wherever they travel and need no grant.
    """

    from eurogas_nexus.security.identity import normalize_data_scope

    if source_system not in LICENSED_QUOTE_SOURCES:
        return None
    if getattr(principal, "auth_method", None) != "identity_key":
        return (
            f"{source_system} prices are delivered only by the venue's connector with its own "
            "service key; import a screen export as a file instead"
        )
    if str(getattr(principal, "principal_type", "")).upper() != "SERVICE":
        return (
            f"a person may not publish {source_system} prices; the venue's connector does, "
            "and a screen export is imported as a file labelled with who imported it"
        )
    scopes = {
        normalize_data_scope(scope).casefold()
        for scope in getattr(principal, "data_scopes", ()) or ()
    }
    if f"{PUBLISH_PREFIX}{source_system}".casefold() in scopes:
        return None
    return (
        f"this key may not deliver {source_system} prices: its data scopes must name "
        f"{PUBLISH_PREFIX}{source_system} (reading a family, or '*', publishes nothing)"
    )


def _when(value: Any, field: str) -> datetime:
    if isinstance(value, datetime):
        stamp = value
    else:
        try:
            stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError as exc:
            raise FeedError(f"{field} must be ISO 8601") from exc
    if stamp.tzinfo is None:
        raise FeedError(f"{field} needs an explicit UTC offset")
    return stamp.astimezone(UTC)


def _period(hub: str, product: str, observed: datetime):
    hub = intake_hub(hub)
    if hub not in SUPPORTED_HUBS:
        raise FeedError(f"unsupported hub {hub!r}")
    code = _PRODUCT_ALIASES.get((product or "").strip().upper(), (product or "").strip())
    # The trade date is the gas day the tick falls in (06:00 CET boundary), not the UTC date.
    trade_date = date.fromisoformat(gas_day_label(observed))
    try:
        period = resolve_product(code, trade_date)
    except ProductCodeError as exc:
        raise FeedError(f"{hub} {product}: {exc}") from exc
    return hub, code, period, board_tenor(code, period.kind, period.label)


def _price(
    hub: str, value: Any, *, kind: str = "", label: str = ""
) -> tuple[float | None, float | None, str]:
    """(per MWh in the quote currency, native, native unit); implausible prices refused."""

    if value is None or value == "":
        return None, None, ""
    native = float(value)
    if native != native or abs(native) > 1e6:
        raise FeedError("price out of range")
    unit = HUB_NATIVE_PRICE_UNIT.get(hub, "EUR/MWh")
    check_plausible_price(native, unit, product_kind=kind, label=label or hub)
    per_mwh_unit = "GBP/MWh" if unit == "GBp/th" else unit
    return round(convert_price(native, unit, per_mwh_unit), 6), native, unit


def _size(hub: str, value: Any, hours_per_day: float) -> float | None:
    """Screen size (MW, or therms/day for NBP) as MWh per gas day."""

    if value is None or value == "":
        return None
    size = float(value)
    if size < 0 or size != size or size > 1e10:
        raise FeedError("size out of range")
    if HUB_NATIVE_PRICE_UNIT.get(hub) == "GBp/th":
        return round(convert_energy(size, "therm", "MWh"), 6)
    return round(size * hours_per_day, 6)


def _depth(value: Any, label: str) -> float | None:
    """A stated tradable depth, MWh per gas day (``feed.TRADABLE_DEPTH_KEYS``), or none."""

    if value is None or value == "":
        return None
    try:
        depth = float(value)
    except (TypeError, ValueError):
        raise FeedError(f"{label}: not a number") from None
    if isinstance(value, bool) or depth != depth or depth < 0 or depth > 1e10:
        raise FeedError(f"{label}: out of range")
    return round(depth, 6)


def _when_with_ns(value: Any, field: str, explicit_ns: Any = None) -> tuple[datetime, int | None]:
    """Parse exchange timestamp, preserving nanosecond precision when supplied."""

    from eurogas_nexus.domain.market.feed_integrity import parse_nanosecond_timestamp

    if explicit_ns is not None and not isinstance(explicit_ns, bool):
        try:
            ns_int = int(explicit_ns)
            dt_from_ns, parsed_ns = parse_nanosecond_timestamp(ns_int)
        except (TypeError, ValueError) as exc:
            raise FeedError(f"{field}_ns must be a valid int64 Unix epoch nanosecond") from exc
        if value is None:
            return dt_from_ns, parsed_ns
        return _when(value, field), parsed_ns

    if isinstance(value, str):
        text = value.strip()
        # Preserve 7–9 fractional second digits (sub-microsecond) when present with explicit TZ.
        has_tz = text.endswith("Z") or ("+" in text[10:] or "-" in text[10:])
        if "." in text and has_tz:
            try:
                dt, parsed_ns = parse_nanosecond_timestamp(text)
                return dt, parsed_ns
            except ValueError:
                pass
    return _when(value, field), None


def _parse_seq_num(value: Any) -> int | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        seq = int(value)
    except (TypeError, ValueError):
        return None
    return seq if seq >= 0 else None


def quote_row(source_system: str, simulated: bool, tick: dict[str, Any],
              received: datetime) -> dict[str, Any]:
    observed, venue_ts_ns = _when_with_ns(
        tick.get("exchange_time") or tick.get("timestamp"),
        "exchange_time",
        explicit_ns=tick.get("exchange_time_ns"),
    )
    hub, code, period, tenor = _period(tick.get("hub"), tick.get("product"), observed)
    label = f"{hub} {code}"
    check_not_future(observed, received, label=label)
    hours = period.hours / period.gas_days

    def price(field: str):
        return _price(hub, tick.get(field), kind=period.kind, label=f"{label} {field}")

    bid, native_bid, unit = price("bid")
    ask, native_ask, _ = price("ask")
    if bid is None and ask is None:
        raise FeedError(f"{hub} {code}: bid or ask is required")
    if bid is not None and ask is not None and bid > ask:
        raise FeedError(f"{hub} {code}: crossed quote")
    session = {name: price(name)[0] for name in _SESSION_PRICE_FIELDS}
    venue = _venue(source_system)
    instrument_id = f"{venue.upper().replace(' ', '-')}-{hub}-{period.label}"[:128]
    sequence = str(tick.get("sequence") or "")
    venue_sequence_num = _parse_seq_num(tick.get("sequence"))
    identity = (
        f"{source_system}|{hub}|{period.label}|{observed.isoformat()}|"
        f"{venue_ts_ns if venue_ts_ns is not None else ''}|{sequence}"
        if venue_ts_ns is not None
        else f"{source_system}|{hub}|{period.label}|{observed.isoformat()}|{sequence}"
    )
    trade_count = tick.get("trade_count")
    metadata = {
        "source_family": source_system.removesuffix("_Sim"),
        "product_label": period.label,
        "product_kind": period.kind,
        "native_unit": unit,
        "native_bid": native_bid,
        "native_ask": native_ask,
        "price_level": "L1",
        "simulated": simulated,
        "official_entitlement_required": True,
    }
    # The tradable depth a source states for the gas day (optional, MWh per gas day, not the
    # size at the touch): kept as stated, only where the tick carries it.
    for key in TRADABLE_DEPTH_KEYS.values():
        stated = _depth(tick.get(key), f"{label} {key}")
        if stated is not None:
            metadata[key] = stated
    return {
        "quote_id": f"tick-{source_system.lower()}-"
        f"{hashlib.sha256(identity.encode()).hexdigest()[:24]}",
        "source_system": source_system,
        "source_record_id": f"{instrument_id}@{observed.isoformat()}"[:128],
        "venue": venue,
        "instrument_id": instrument_id,
        "hub": hub,
        "product": tenor,
        "delivery_start_utc": period.delivery_start_utc,
        "delivery_end_utc": period.delivery_end_utc,
        "bid_price": bid,
        "ask_price": ask,
        "last_price": session["last"],
        "bid_quantity_mwh": _size(hub, tick.get("bid_qty"), hours),
        "ask_quantity_mwh": _size(hub, tick.get("ask_qty"), hours),
        "currency": "GBP" if unit == "GBp/th" else unit.split("/")[0],
        "unit": "MWh",
        "observed_at_utc": observed,
        "received_at_utc": received,
        "source_reference": "feed:simulated-exchange" if simulated else f"feed:{source_system}",
        "freshness": "simulated" if simulated else "streaming",
        "quality_score": 0.0 if simulated else 1.0,
        "simulated": simulated,
        "last_quantity_mwh": _size(hub, tick.get("last_qty"), hours),
        "session_open": session["open"],
        "session_high": session["high"],
        "session_low": session["low"],
        "vwap": session["vwap"],
        "volume_mwh": _size(hub, tick.get("volume"), hours),
        "trade_count": None if trade_count in (None, "") else int(trade_count),
        "settlement_price": session["settlement"],
        "prior_settlement_price": session["prior_settlement"],
        "open_interest_mwh": _size(hub, tick.get("open_interest"), hours),
        "venue_ts_ns": venue_ts_ns,
        "venue_sequence_num": venue_sequence_num,
        "metadata_json": metadata,
    }


def trade_row(source_system: str, simulated: bool, item: dict[str, Any],
              received: datetime) -> dict[str, Any]:
    traded = _when(item.get("exchange_time") or item.get("timestamp"), "exchange_time")
    hub, code, period, tenor = _period(item.get("hub"), item.get("product"), traded)
    check_not_future(traded, received, label=f"{hub} {code} trade")
    price, native, unit = _price(
        hub, item.get("price"), kind=period.kind, label=f"{hub} {code} trade"
    )
    hours = period.hours / period.gas_days
    size = _size(hub, item.get("qty"), hours)
    printed = TradePrint(
        trade_id=str(item.get("trade_id") or ""), hub=hub, product=tenor,
        price=price if price is not None else float("nan"), quantity_mwh=size or 0.0,
        traded_at_utc=traded, trade_type=str(item.get("trade_type") or "screen"),
        aggressor=item.get("aggressor"), venue=_venue(source_system), broker=item.get("broker"),
    )
    printed.validate()
    return {
        "trade_id": f"{source_system.lower()}-{printed.trade_id}"[:128],
        "source_system": source_system,
        "venue": printed.venue,
        "instrument_id": f"{printed.venue.upper().replace(' ', '-')}-{hub}-{period.label}"[:128],
        "hub": hub,
        "product": tenor,
        "delivery_start_utc": period.delivery_start_utc,
        "delivery_end_utc": period.delivery_end_utc,
        "price": price,
        "quantity_mwh": size,
        "currency": "GBP" if unit == "GBp/th" else unit.split("/")[0],
        "trade_type": printed.trade_type,
        "aggressor": printed.aggressor,
        "broker": printed.broker,
        "traded_at_utc": traded,
        "received_at_utc": received,
        "simulated": simulated,
        "metadata_json": {"native_price": native, "native_unit": unit,
                          "product_label": period.label, "simulated": simulated},
    }


def _mid(row: dict[str, Any]) -> float | None:
    bid, ask = row.get("bid_price"), row.get("ask_price")
    if bid is not None and ask is not None:
        return (bid + ask) / 2
    return bid if bid is not None else ask


_LAST_MID_LOCK = __import__("threading").Lock()
# Maps (db_url, source_system, instrument_id, delivery_start_utc) -> (observed_at_utc, mid)
_LAST_MID_CACHE: dict[tuple[str, str, str, datetime], tuple[datetime, float]] = {}
_LAST_MID_CACHE_MAX = 4096


def clear_last_mid_cache() -> None:
    """Clear the process-local PostgreSQL last-mid jump-check cache."""

    with _LAST_MID_LOCK:
        _LAST_MID_CACHE.clear()


def _check_jumps(session: Session, quote_rows: list[dict[str, Any]]) -> None:
    """Refuse a quote whose mid jumped implausibly from the last one for its instrument.

    The previous mid is the newest stored quote from the same source for the same instrument
    and delivery, then each earlier quote of the batch in exchange-time order. Uses a
    process-local PostgreSQL last-mid cache + 1 batched ``DISTINCT ON`` query for cache misses,
    eliminating N+1 queries per tick batch (bypassed on SQLite for unit-test isolation).
    """

    if not quote_rows:
        return
    from eurogas_nexus.db.models import MarketQuoteRecord
    from eurogas_nexus.db.session import session_database_url

    dialect = session.get_bind().dialect.name
    use_cache = dialect == "postgresql"
    db_url = session_database_url(session) if use_cache else ""

    ordered = sorted(quote_rows, key=lambda item: item["observed_at_utc"])
    # Collect the earliest observed_at_utc for each (source, instrument, delivery_start).
    earliest: dict[tuple[str, str, datetime], datetime] = {}
    for row in ordered:
        k3 = (row["source_system"], row["instrument_id"], row["delivery_start_utc"])
        if k3 not in earliest:
            earliest[k3] = row["observed_at_utc"]

    previous: dict[tuple[str, str, datetime], float | None] = {}
    misses: list[tuple[str, str, datetime]] = []
    if use_cache:
        with _LAST_MID_LOCK:
            for k3, first_obs in earliest.items():
                cached = _LAST_MID_CACHE.get((db_url, *k3))
                if cached is not None and cached[0] <= first_obs:
                    previous[k3] = cached[1]
                else:
                    misses.append(k3)
    else:
        misses = list(earliest.keys())

    if misses:
        if dialect == "postgresql":
            sources = sorted({k[0] for k in misses})
            instruments = sorted({k[1] for k in misses})
            deliveries = sorted({k[2] for k in misses})
            max_obs = max(earliest[k] for k in misses)
            stored_rows = (
                session.query(
                    MarketQuoteRecord.source_system,
                    MarketQuoteRecord.instrument_id,
                    MarketQuoteRecord.delivery_start_utc,
                    MarketQuoteRecord.observed_at_utc,
                    MarketQuoteRecord.bid_price,
                    MarketQuoteRecord.ask_price,
                )
                .filter(
                    MarketQuoteRecord.source_system.in_(sources),
                    MarketQuoteRecord.instrument_id.in_(instruments),
                    MarketQuoteRecord.delivery_start_utc.in_(deliveries),
                    MarketQuoteRecord.observed_at_utc <= max_obs,
                )
                .distinct(
                    MarketQuoteRecord.source_system,
                    MarketQuoteRecord.instrument_id,
                    MarketQuoteRecord.delivery_start_utc,
                )
                .order_by(
                    MarketQuoteRecord.source_system,
                    MarketQuoteRecord.instrument_id,
                    MarketQuoteRecord.delivery_start_utc,
                    MarketQuoteRecord.observed_at_utc.desc(),
                )
                .all()
            )
            found_map = {
                (r[0], r[1], r[2]): (r[3], _mid({"bid_price": r[4], "ask_price": r[5]}))
                for r in stored_rows
            }
            for k3 in misses:
                hit = found_map.get(k3)
                if hit is not None and hit[0] <= earliest[k3]:
                    previous[k3] = hit[1]
                else:
                    # Fallback if max_obs returned a newer row than earliest[k3].
                    stored = (
                        session.query(MarketQuoteRecord.bid_price, MarketQuoteRecord.ask_price)
                        .filter(
                            MarketQuoteRecord.source_system == k3[0],
                            MarketQuoteRecord.instrument_id == k3[1],
                            MarketQuoteRecord.delivery_start_utc == k3[2],
                            MarketQuoteRecord.observed_at_utc <= earliest[k3],
                        )
                        .order_by(MarketQuoteRecord.observed_at_utc.desc())
                        .first()
                    )
                    previous[k3] = (
                        _mid({"bid_price": stored[0], "ask_price": stored[1]})
                        if stored
                        else None
                    )
        else:
            for k3 in misses:
                stored = (
                    session.query(MarketQuoteRecord.bid_price, MarketQuoteRecord.ask_price)
                    .filter(
                        MarketQuoteRecord.source_system == k3[0],
                        MarketQuoteRecord.instrument_id == k3[1],
                        MarketQuoteRecord.delivery_start_utc == k3[2],
                        MarketQuoteRecord.observed_at_utc <= earliest[k3],
                    )
                    .order_by(MarketQuoteRecord.observed_at_utc.desc())
                    .first()
                )
                previous[k3] = (
                    _mid({"bid_price": stored[0], "ask_price": stored[1]}) if stored else None
                )

    updated_mids: dict[tuple[str, str, datetime], tuple[datetime, float]] = {}
    for row in ordered:
        k3 = (row["source_system"], row["instrument_id"], row["delivery_start_utc"])
        mid = _mid(row)
        if mid is None:
            continue
        label = f"{row['hub']} {row['metadata_json']['product_label']}"
        check_jump(mid, previous.get(k3), label=label)
        previous[k3] = mid
        updated_mids[k3] = (row["observed_at_utc"], mid)

    if use_cache and updated_mids:
        with _LAST_MID_LOCK:
            for k3, val in updated_mids.items():
                ck = (db_url, *k3)
                prev_cached = _LAST_MID_CACHE.get(ck)
                if prev_cached is None or val[0] >= prev_cached[0]:
                    _LAST_MID_CACHE[ck] = val
            if len(_LAST_MID_CACHE) > _LAST_MID_CACHE_MAX:
                _LAST_MID_CACHE.clear()


def ingest_ticks(
    session: Session,
    *,
    source_system: str,
    quotes: list[dict[str, Any]],
    trades: list[dict[str, Any]] | None = None,
    simulated_allowed: bool = False,
    received_at: datetime | None = None,
) -> TickBatchResult:
    """Store one batch of quotes and trade prints.

    Raises:
        FeedError: an unknown source, a bad tick or print; nothing of the batch is stored.
    """

    from sqlalchemy import insert

    from eurogas_nexus.db.models import MarketQuoteRecord, MarketTradeRecord

    trades = trades or []
    if len(quotes) + len(trades) > MAX_TICKS_PER_CALL:
        raise FeedError(f"at most {MAX_TICKS_PER_CALL} ticks per call")
    simulated = check_source(source_system, simulated_allowed=simulated_allowed)
    received = received_at or datetime.now(UTC)
    quote_rows = [quote_row(source_system, simulated, tick, received) for tick in quotes]
    trade_rows = [trade_row(source_system, simulated, item, received) for item in trades]
    _check_jumps(session, quote_rows)
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as pg_insert

        if trade_rows:
            session.execute(pg_insert(MarketTradeRecord).on_conflict_do_nothing(), trade_rows)
        if quote_rows:
            session.execute(pg_insert(MarketQuoteRecord).on_conflict_do_nothing(), quote_rows)
    else:
        if trade_rows:
            ids = [row["trade_id"] for row in trade_rows]
            min_traded = min(row["traded_at_utc"] for row in trade_rows) - timedelta(days=1)
            held = {
                value
                for (value,) in session.query(MarketTradeRecord.trade_id).filter(
                    MarketTradeRecord.traded_at_utc >= min_traded,
                    MarketTradeRecord.trade_id.in_(ids),
                )
            }
            fresh = [row for row in trade_rows if row["trade_id"] not in held]
            if fresh:
                session.execute(insert(MarketTradeRecord), fresh)
        if quote_rows:
            ids = [row["quote_id"] for row in quote_rows]
            min_observed = min(row["observed_at_utc"] for row in quote_rows) - timedelta(days=1)
            held = {
                value
                for (value,) in session.query(MarketQuoteRecord.quote_id).filter(
                    MarketQuoteRecord.observed_at_utc >= min_observed,
                    MarketQuoteRecord.quote_id.in_(ids),
                )
            }
            fresh_quotes = [row for row in quote_rows if row["quote_id"] not in held]
            if fresh_quotes:
                session.execute(insert(MarketQuoteRecord), fresh_quotes)
    session.flush()
    return TickBatchResult(len(quote_rows), len(trade_rows), tuple(quote_rows))
