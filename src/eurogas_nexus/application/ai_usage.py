"""What the AI calls cost and how they went, by use, provider and day (administrators).

Read from ``ai_call_records`` (one row per ``ai_call.ask_model`` call). Sums are made here, on
the server: calls by outcome, cache hits, fallbacks, tokens, cost per currency (calls with no
declared price are counted apart and add nothing; no cost is guessed), latency.

AI 用量：按功能、供应商与日期汇总调用结果、令牌、成本与延迟（服务器端计算）。
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

MAX_DAYS = 92


def usage_summary(session: Any, *, days: int = 30, now: datetime | None = None) -> dict[str, Any]:
    """Rows per (day, use, provider), newest day first, and the totals over the window."""

    from sqlalchemy import case, func

    from eurogas_nexus.db.models import AiCallRecord

    days = max(1, min(int(days), MAX_DAYS))
    now = now or datetime.now(UTC)
    since = datetime.combine(now.date() - timedelta(days=days - 1), datetime.min.time(), UTC)
    day = func.date(AiCallRecord.created_at_utc)
    query = (
        session.query(
            day, AiCallRecord.feature, AiCallRecord.provider, AiCallRecord.outcome,
            AiCallRecord.cache, AiCallRecord.fallback, AiCallRecord.cost_currency,
            func.count(), func.sum(AiCallRecord.input_tokens),
            func.sum(AiCallRecord.output_tokens), func.sum(AiCallRecord.cost),
            func.sum(AiCallRecord.latency_ms), func.max(AiCallRecord.latency_ms),
            func.sum(case((AiCallRecord.cost.is_(None), 1), else_=0)),
            func.sum(AiCallRecord.audio_seconds),
        )
        .filter(AiCallRecord.created_at_utc >= since)
        .group_by(day, AiCallRecord.feature, AiCallRecord.provider, AiCallRecord.outcome,
                  AiCallRecord.cache, AiCallRecord.fallback, AiCallRecord.cost_currency)
    )
    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    for (when, feature, provider, outcome, cache, fallback, currency, calls, tokens_in,
         tokens_out, cost, latency_sum, latency_max, unpriced, audio_seconds) in query:
        key = (_day(when), feature, provider or "none")
        row = groups.setdefault(key, _empty(*key))
        _add(row, outcome=outcome, cache=cache, fallback=bool(fallback), currency=currency,
             calls=int(calls or 0), tokens_in=tokens_in, tokens_out=tokens_out, cost=cost,
             latency_sum=latency_sum, latency_max=latency_max, unpriced=int(unpriced or 0),
             audio_seconds=audio_seconds)
    rows = sorted(groups.values(), key=lambda r: (r["day"], r["feature"], r["provider"]),
                  reverse=True)
    total = _empty("", "", "")
    for row in rows:
        _merge(total, row)
    return {
        "days": days,
        "since": since.date().isoformat(),
        "rows": [_public(row) for row in rows],
        "total": {key: value for key, value in _public(total).items()
                  if key not in {"day", "feature", "provider"}},
    }


def _day(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)[:10]


def _empty(day: str, feature: str, provider: str) -> dict[str, Any]:
    return {
        "day": day, "feature": feature, "provider": provider, "calls": 0,
        "outcomes": {"answered": 0, "skipped": 0, "refused": 0, "failed": 0},
        "cache_hits": 0, "fallbacks": 0, "input_tokens": 0, "output_tokens": 0,
        "cost": {}, "unpriced_calls": 0, "_latency_sum": 0, "_timed": 0, "latency_ms_max": 0,
        # Speech to text: seconds of audio, where a text call has tokens.
        "audio_seconds": Decimal(0),
    }


def _add(row: dict[str, Any], *, outcome: str, cache: str, fallback: bool, currency: Any,
         calls: int, tokens_in: Any, tokens_out: Any, cost: Any, latency_sum: Any,
         latency_max: Any, unpriced: int, audio_seconds: Any = None) -> None:
    row["calls"] += calls
    row["outcomes"][outcome] = row["outcomes"].get(outcome, 0) + calls
    if cache == "hit":
        row["cache_hits"] += calls
    if fallback:
        row["fallbacks"] += calls
    row["input_tokens"] += int(tokens_in or 0)
    row["output_tokens"] += int(tokens_out or 0)
    if audio_seconds is not None:
        row["audio_seconds"] += Decimal(str(audio_seconds))
    if cost is not None and currency:
        row["cost"][currency] = row["cost"].get(currency, Decimal(0)) + Decimal(str(cost))
    row["unpriced_calls"] += unpriced if cache != "hit" else 0
    row["_latency_sum"] += int(latency_sum or 0)
    row["_timed"] += calls
    row["latency_ms_max"] = max(row["latency_ms_max"], int(latency_max or 0))


def _merge(total: dict[str, Any], row: dict[str, Any]) -> None:
    for key in ("calls", "cache_hits", "fallbacks", "input_tokens", "output_tokens",
                "unpriced_calls", "_latency_sum", "_timed", "audio_seconds"):
        total[key] += row[key]
    for name, count in row["outcomes"].items():
        total["outcomes"][name] = total["outcomes"].get(name, 0) + count
    for currency, amount in row["cost"].items():
        total["cost"][currency] = total["cost"].get(currency, Decimal(0)) + amount
    total["latency_ms_max"] = max(total["latency_ms_max"], row["latency_ms_max"])


def _public(row: dict[str, Any]) -> dict[str, Any]:
    out = {key: value for key, value in row.items() if not key.startswith("_")}
    out["cost"] = {currency: str(amount.quantize(Decimal("0.000001")))
                   for currency, amount in sorted(row["cost"].items())}
    out["audio_seconds"] = str(row["audio_seconds"].quantize(Decimal("0.1")))
    out["latency_ms_avg"] = round(row["_latency_sum"] / row["_timed"]) if row["_timed"] else None
    return out


__all__ = ["MAX_DAYS", "usage_summary"]
