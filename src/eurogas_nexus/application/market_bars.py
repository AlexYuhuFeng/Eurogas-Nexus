"""Hourly market quote bars backed by TimescaleDB ``market_quotes_1h_cagg`` with SQL fallback.

When PostgreSQL runs TimescaleDB CE and ``market_quotes_1h_cagg`` is materialized, multi-hour
and multi-day intraday quote history queries execute directly against the pre-aggregated 1-hour
continuous aggregate in single-digit milliseconds instead of scanning raw tick chunks. On plain
PostgreSQL or SQLite, transparently computes identical 1-hour OHLC/average bars over
``market_quotes`` with the same source-family entitlement enforcement.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from eurogas_nexus.application.projections.market_reads import filter_entitled_rows

_CAGG_LOCK = threading.Lock()
_CAGG_AVAILABLE: dict[str, bool] = {}


def clear_cagg_detection_cache() -> None:
    """Clear the cached ``market_quotes_1h_cagg`` availability lookup."""

    with _CAGG_LOCK:
        _CAGG_AVAILABLE.clear()


def _cagg_exists(session: Session) -> bool:
    bind = session.get_bind()
    if bind.dialect.name != "postgresql":
        return False
    key = str(bind.url)
    with _CAGG_LOCK:
        cached = _CAGG_AVAILABLE.get(key)
        if cached is not None:
            return cached
    try:
        found = bool(
            session.execute(
                text(
                    "SELECT 1 FROM timescaledb_information.continuous_aggregates "
                    "WHERE view_schema = current_schema() AND view_name = 'market_quotes_1h_cagg'"
                )
            ).scalar()
        )
    except Exception:  # noqa: BLE001 - plain PostgreSQL without TimescaleDB
        session.rollback()
        found = False
    with _CAGG_LOCK:
        _CAGG_AVAILABLE[key] = found
    return found


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def hourly_quote_bars(
    session: Session,
    principal: Any,
    *,
    hub: str | None = None,
    product: str | None = None,
    source_system: str | None = None,
    from_utc: datetime | None = None,
    to_utc: datetime | None = None,
    limit: int = 500,
) -> tuple[list[dict[str, Any]], str]:
    """Return entitled 1-hour quote bars newest-first and the backend used.

    Returns ``(bars, backend)`` where ``backend`` is ``"timescaledb_cagg"`` when served from
    ``market_quotes_1h_cagg`` or ``"sql_fallback"`` when aggregated from ``market_quotes``.
    """

    bounded_limit = max(1, min(int(limit), 2000))
    now = datetime.now(UTC)
    start = _as_utc(from_utc) if from_utc is not None else now - timedelta(days=7)
    end = _as_utc(to_utc) if to_utc is not None else now + timedelta(minutes=1)
    hub_norm = hub.strip().upper() if hub else None
    product_norm = product.strip().lower() if product else None
    source_norm = source_system.strip() if source_system else None

    if _cagg_exists(session):
        clauses = ["bucket >= :start_utc", "bucket <= :end_utc"]
        params: dict[str, Any] = {
            "start_utc": start,
            "end_utc": end,
            "row_limit": bounded_limit * 2,
        }
        if hub_norm:
            clauses.append("upper(hub) = :hub")
            params["hub"] = hub_norm
        if product_norm:
            clauses.append("lower(product) = :product")
            params["product"] = product_norm
        if source_norm:
            clauses.append("source_system = :source_system")
            params["source_system"] = source_norm
        sql = (
            "SELECT bucket, source_system, hub, product, "
            "low_price, high_price, avg_price, tick_count "
            "FROM market_quotes_1h_cagg "
            f"WHERE {' AND '.join(clauses)} "
            "ORDER BY bucket DESC, hub ASC, product ASC "
            "LIMIT :row_limit"
        )
        raw_rows = session.execute(text(sql), params).fetchall()
        dicts = [
            {
                "bucket_utc": _as_utc(r[0]).isoformat(),
                "source_system": str(r[1]),
                "hub": str(r[2]),
                "product": str(r[3]),
                "low_price": float(r[4]) if r[4] is not None else None,
                "high_price": float(r[5]) if r[5] is not None else None,
                "avg_price": round(float(r[6]), 6) if r[6] is not None else None,
                "tick_count": int(r[7] or 0),
            }
            for r in raw_rows
        ]
        entitled = filter_entitled_rows(principal, dicts, source_key="source_system")
        return entitled[:bounded_limit], "timescaledb_cagg"

    # Portable fallback over market_quotes (SQLite & plain PostgreSQL).
    from sqlalchemy import func

    from eurogas_nexus.db.models import MarketQuoteRecord as Q

    naive = session.get_bind().dialect.name == "sqlite"
    q = session.query(
        Q.observed_at_utc,
        Q.source_system,
        Q.hub,
        Q.product,
        Q.last_price,
        Q.bid_price,
        Q.ask_price,
    ).filter(
        Q.observed_at_utc >= (start.replace(tzinfo=None) if naive else start),
        Q.observed_at_utc <= (end.replace(tzinfo=None) if naive else end),
    )
    if hub_norm:
        q = q.filter(func.upper(Q.hub) == hub_norm)
    if product_norm:
        q = q.filter(func.lower(Q.product) == product_norm)
    if source_norm:
        q = q.filter(Q.source_system == source_norm)
    rows = q.order_by(Q.observed_at_utc.desc()).limit(50_000).all()

    buckets: dict[tuple[datetime, str, str, str], list[float]] = defaultdict(list)
    for obs, src, r_hub, r_prod, last_p, bid_p, ask_p in rows:
        price = last_p
        if price is None and bid_p is not None and ask_p is not None:
            price = 0.5 * (float(bid_p) + float(ask_p))
        elif price is None:
            price = bid_p if bid_p is not None else ask_p
        if price is None:
            continue
        obs_utc = _as_utc(obs)
        bkt = obs_utc.replace(minute=0, second=0, microsecond=0)
        buckets[(bkt, str(src), str(r_hub), str(r_prod))].append(float(price))

    dicts = []
    for (bkt, src, r_hub, r_prod), prices in sorted(
        buckets.items(), key=lambda item: (item[0][0], item[0][2], item[0][3]), reverse=True
    ):
        dicts.append(
            {
                "bucket_utc": bkt.isoformat(),
                "source_system": src,
                "hub": r_hub,
                "product": r_prod,
                "low_price": min(prices),
                "high_price": max(prices),
                "avg_price": round(sum(prices) / len(prices), 6),
                "tick_count": len(prices),
            }
        )
    entitled = filter_entitled_rows(principal, dicts, source_key="source_system")
    return entitled[:bounded_limit], "sql_fallback"


__all__ = ["clear_cagg_detection_cache", "hourly_quote_bars"]
