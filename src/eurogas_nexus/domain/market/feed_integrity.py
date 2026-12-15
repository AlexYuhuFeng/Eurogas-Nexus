"""Trading-grade market-data feed integrity, nanosecond ordering, and snapshot-stream stitching.

Implements three institutional market-data reliability patterns using 100% portable Python
and standard PostgreSQL primitives (no custom C extensions required on managed Postgres;
``AGENTS.md`` Rules 5, 6, 18):

1. **Lossless Nanosecond & Sequence Ordering** (:func:`parse_nanosecond_timestamp`,
   :class:`TickOrderingKey`): parses ISO-8601 timestamps with up to 9 fractional digits or
   Unix-epoch ``int64`` nanoseconds (1970–2262, matching the representation popularized by
   Optiver's ``timestamp9``) alongside monotonic venue sequence numbers for deterministic
   sub-microsecond tie-breaking.
2. **Market-Data Feed Integrity Guard** (:class:`FeedIntegrityGuard`): per-venue/channel
   sequence-gap detection, out-of-order/duplicate filtering, nanosecond clock-regression
   checks, crossed-book rejection, and heartbeat staleness circuit-breakers
   (``LIVE -> STALE -> HALTED``) so bad or stale quotes cannot poison Whole-Book plans.
3. **Snapshot + Live-Stream Watermark Stitcher** (:class:`SnapshotStreamStitcher`):
   implements the Repeatable-Read snapshot + concurrent WAL/event-stream reconciliation
   pattern (as described in Optiver's PG Feed architecture) so clients joining mid-burst
   observe zero missed updates, zero duplicates, and zero stale overwrites.

Pure domain analytics: no DB, no HTTP, no wall-clock dependency.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Generic, Literal, TypeVar

T = TypeVar("T")

_NS_PER_SEC = 1_000_000_000
_MIN_EPOCH_NS = 0  # 1970-01-01T00:00:00Z
_MAX_EPOCH_NS = 9_223_372_036_854_775_807  # int64 max (~2262-04-11)
_ISO_FRAC_RE = re.compile(
    r"^(?P<base>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})"
    r"(?:\.(?P<frac>\d{1,9}))?"
    r"(?P<tz>Z|[+-]\d{2}:?\d{2})?$"
)

FeedChannelState = Literal["LIVE", "DEGRADED", "STALE", "HALTED"]


def datetime_to_ns(value: datetime) -> int:
    """Convert an aware (or UTC-assumed) ``datetime`` to integer Unix epoch nanoseconds."""

    aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    delta = aware - epoch
    whole_sec = delta.days * 86_400 + delta.seconds
    ns = whole_sec * _NS_PER_SEC + delta.microseconds * 1_000
    if ns < _MIN_EPOCH_NS or ns > _MAX_EPOCH_NS:
        raise ValueError(f"timestamp out of int64 nanosecond epoch range [1970, 2262]: {value}")
    return ns


def parse_nanosecond_timestamp(raw: str | int | datetime) -> tuple[datetime, int]:
    """Parse an ISO-8601 string (up to 9 fractional digits), int64 epoch ns, or ``datetime``.

    Returns:
        ``(datetime_utc, epoch_ns)`` where ``datetime_utc`` has microsecond resolution for
        PostgreSQL ``TIMESTAMPTZ`` compatibility and ``epoch_ns`` preserves full nanosecond
        precision for exact sub-microsecond ordering.
    """

    if isinstance(raw, bool):
        raise ValueError("timestamp cannot be boolean")
    if isinstance(raw, int):
        if raw < _MIN_EPOCH_NS or raw > _MAX_EPOCH_NS:
            raise ValueError(f"nanosecond epoch out of range: {raw}")
        secs, rem_ns = divmod(raw, _NS_PER_SEC)
        dt = datetime.fromtimestamp(secs, tz=UTC).replace(microsecond=rem_ns // 1_000)
        return dt, raw
    if isinstance(raw, datetime):
        aware = raw.replace(tzinfo=UTC) if raw.tzinfo is None else raw.astimezone(UTC)
        return aware, datetime_to_ns(aware)
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("timestamp string must be non-empty")

    text = raw.strip()
    m = _ISO_FRAC_RE.match(text)
    if m is None:
        # Fallback to Python's ISO parser for date-only or other valid forms.
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
        return aware, datetime_to_ns(aware)

    frac = m.group("frac") or ""
    padded_ns = int(frac.ljust(9, "0"))
    us = padded_ns // 1_000
    sub_us_ns = padded_ns % 1_000
    tz_part = m.group("tz") or "Z"
    if tz_part == "Z":
        tz_iso = "+00:00"
    elif len(tz_part) == 5 and ":" not in tz_part:
        tz_iso = f"{tz_part[:3]}:{tz_part[3:]}"
    else:
        tz_iso = tz_part
    base_iso = f"{m.group('base')}.{us:06d}{tz_iso}"
    dt = datetime.fromisoformat(base_iso).astimezone(UTC)
    epoch_ns = datetime_to_ns(dt) + sub_us_ns
    return dt, epoch_ns


@dataclass(frozen=True, slots=True, order=True)
class TickOrderingKey:
    """Deterministic total ordering key for market ticks across clocks and bursts."""

    epoch_ns: int
    venue_sequence_num: int
    record_id: str

    @classmethod
    def from_tick(
        cls,
        *,
        observed_at_utc: datetime,
        venue_ts_ns: int | None = None,
        venue_sequence_num: int | None = None,
        record_id: str = "",
    ) -> TickOrderingKey:
        ns = venue_ts_ns if venue_ts_ns is not None else datetime_to_ns(observed_at_utc)
        seq = venue_sequence_num if venue_sequence_num is not None else -1
        return cls(epoch_ns=ns, venue_sequence_num=seq, record_id=record_id)


@dataclass(frozen=True, slots=True)
class FeedTickVerdict:
    """Per-tick integrity check verdict from :class:`FeedIntegrityGuard`."""

    accepted: bool
    reasons: tuple[str, ...]
    sequence_gap: int
    out_of_order: bool
    clock_regression_ns: int
    channel_state: FeedChannelState

    def as_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "reasons": list(self.reasons),
            "sequence_gap": self.sequence_gap,
            "out_of_order": self.out_of_order,
            "clock_regression_ns": self.clock_regression_ns,
            "channel_state": self.channel_state,
        }


@dataclass(frozen=True, slots=True)
class FeedChannelHealth:
    """Point-in-time health and circuit-breaker status of one venue feed channel."""

    source_system: str
    venue: str
    channel: str
    state: FeedChannelState
    last_sequence_num: int | None
    last_ts_ns: int | None
    last_received_at_utc: datetime | None
    age_seconds: float | None
    total_accepted: int
    total_rejected: int
    total_gaps: int
    total_gap_messages: int
    total_out_of_order: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_system": self.source_system,
            "venue": self.venue,
            "channel": self.channel,
            "state": self.state,
            "last_sequence_num": self.last_sequence_num,
            "last_ts_ns": self.last_ts_ns,
            "last_received_at_utc": (
                None if self.last_received_at_utc is None else self.last_received_at_utc.isoformat()
            ),
            "age_seconds": None if self.age_seconds is None else round(self.age_seconds, 3),
            "total_accepted": self.total_accepted,
            "total_rejected": self.total_rejected,
            "total_gaps": self.total_gaps,
            "total_gap_messages": self.total_gap_messages,
            "total_out_of_order": self.total_out_of_order,
        }


@dataclass(slots=True)
class _ChannelState:
    last_seq: int | None = None
    last_ts_ns: int | None = None
    last_received: datetime | None = None
    accepted: int = 0
    rejected: int = 0
    gaps: int = 0
    gap_messages: int = 0
    out_of_order: int = 0
    unresolved_gap: bool = False


class FeedIntegrityGuard:
    """Institutional market-data feed-handler guard (sequence, book & staleness circuit-breaker)."""

    def __init__(
        self,
        *,
        stale_after_seconds: float = 30.0,
        halt_after_seconds: float = 120.0,
        max_spread_pct: float | None = 0.25,
        reject_out_of_order: bool = True,
    ) -> None:
        if stale_after_seconds <= 0.0 or halt_after_seconds < stale_after_seconds:
            raise ValueError("require 0 < stale_after_seconds <= halt_after_seconds")
        if max_spread_pct is not None and (
            not math.isfinite(max_spread_pct) or max_spread_pct <= 0.0
        ):
            raise ValueError("max_spread_pct must be finite and positive")
        self._stale_after = stale_after_seconds
        self._halt_after = halt_after_seconds
        self._max_spread_pct = max_spread_pct
        self._reject_out_of_order = reject_out_of_order
        self._channels: dict[tuple[str, str, str], _ChannelState] = {}

    def observe_tick(
        self,
        *,
        source_system: str,
        venue: str,
        channel: str,
        observed_at_utc: datetime,
        received_at_utc: datetime,
        venue_ts_ns: int | None = None,
        venue_sequence_num: int | None = None,
        bid: float | None = None,
        ask: float | None = None,
    ) -> FeedTickVerdict:
        """Validate one incoming tick and update per-channel sequence & freshness state."""

        key = (source_system, venue, channel)
        st = self._channels.setdefault(key, _ChannelState())
        ts_ns = venue_ts_ns if venue_ts_ns is not None else datetime_to_ns(observed_at_utc)
        reasons: list[str] = []
        accepted = True
        seq_gap = 0
        out_of_order = False
        clock_reg = 0

        # 1. Book sanity: reject crossed book or non-finite prices.
        if bid is not None and not math.isfinite(bid):
            accepted = False
            reasons.append("non_finite_bid")
        if ask is not None and not math.isfinite(ask):
            accepted = False
            reasons.append("non_finite_ask")
        if (
            accepted
            and bid is not None
            and ask is not None
            and bid > ask
        ):
            accepted = False
            reasons.append("crossed_book")
        if (
            accepted
            and self._max_spread_pct is not None
            and bid is not None
            and ask is not None
            and bid > 0.0
        ):
            mid = 0.5 * (bid + ask)
            if mid > 0.0 and (ask - bid) / mid > self._max_spread_pct:
                accepted = False
                reasons.append("excessive_spread")

        # 2. Sequence monotonicity & gap detection.
        if venue_sequence_num is not None and st.last_seq is not None:
            if venue_sequence_num <= st.last_seq:
                out_of_order = True
                st.out_of_order += 1
                reasons.append(
                    "duplicate_sequence"
                    if venue_sequence_num == st.last_seq
                    else "out_of_order_sequence"
                )
                if self._reject_out_of_order:
                    accepted = False
            elif venue_sequence_num > st.last_seq + 1:
                seq_gap = venue_sequence_num - (st.last_seq + 1)
                st.gaps += 1
                st.gap_messages += seq_gap
                st.unresolved_gap = True
                reasons.append(f"sequence_gap:{seq_gap}")

        # 3. Nanosecond clock regression detection.
        if st.last_ts_ns is not None and ts_ns < st.last_ts_ns:
            clock_reg = st.last_ts_ns - ts_ns
            reasons.append("clock_regression")

        if accepted:
            st.accepted += 1
            if venue_sequence_num is not None:
                if st.last_seq is None or venue_sequence_num > st.last_seq:
                    st.last_seq = venue_sequence_num
            if st.last_ts_ns is None or ts_ns > st.last_ts_ns:
                st.last_ts_ns = ts_ns
            st.last_received = (
                received_at_utc.replace(tzinfo=UTC)
                if received_at_utc.tzinfo is None
                else received_at_utc.astimezone(UTC)
            )
        else:
            st.rejected += 1

        health = self.channel_health(
            source_system=source_system,
            venue=venue,
            channel=channel,
            now_utc=received_at_utc,
        )
        return FeedTickVerdict(
            accepted=accepted,
            reasons=tuple(reasons),
            sequence_gap=seq_gap,
            out_of_order=out_of_order,
            clock_regression_ns=clock_reg,
            channel_state=health.state,
        )

    def acknowledge_snapshot_recovery(
        self, *, source_system: str, venue: str, channel: str, recovered_seq: int | None = None
    ) -> None:
        """Clear unresolved sequence-gap state after a clean snapshot re-sync."""

        st = self._channels.get((source_system, venue, channel))
        if st is None:
            return
        st.unresolved_gap = False
        if recovered_seq is not None:
            st.last_seq = recovered_seq

    def channel_health(
        self, *, source_system: str, venue: str, channel: str, now_utc: datetime
    ) -> FeedChannelHealth:
        """Evaluate circuit-breaker state (``LIVE | DEGRADED | STALE | HALTED``)."""

        st = self._channels.get((source_system, venue, channel))
        if st is None or st.last_received is None:
            return FeedChannelHealth(
                source_system=source_system,
                venue=venue,
                channel=channel,
                state="HALTED",
                last_sequence_num=None if st is None else st.last_seq,
                last_ts_ns=None if st is None else st.last_ts_ns,
                last_received_at_utc=None,
                age_seconds=None,
                total_accepted=0 if st is None else st.accepted,
                total_rejected=0 if st is None else st.rejected,
                total_gaps=0 if st is None else st.gaps,
                total_gap_messages=0 if st is None else st.gap_messages,
                total_out_of_order=0 if st is None else st.out_of_order,
            )

        now_aware = (
            now_utc.replace(tzinfo=UTC) if now_utc.tzinfo is None else now_utc.astimezone(UTC)
        )
        age = max(0.0, (now_aware - st.last_received).total_seconds())
        if age >= self._halt_after:
            state: FeedChannelState = "HALTED"
        elif age >= self._stale_after:
            state = "STALE"
        elif st.unresolved_gap:
            state = "DEGRADED"
        else:
            state = "LIVE"

        return FeedChannelHealth(
            source_system=source_system,
            venue=venue,
            channel=channel,
            state=state,
            last_sequence_num=st.last_seq,
            last_ts_ns=st.last_ts_ns,
            last_received_at_utc=st.last_received,
            age_seconds=age,
            total_accepted=st.accepted,
            total_rejected=st.rejected,
            total_gaps=st.gaps,
            total_gap_messages=st.gap_messages,
            total_out_of_order=st.out_of_order,
        )


@dataclass(frozen=True, slots=True)
class StampedUpdate(Generic[T]):
    """One snapshot row or concurrent live-stream update stamped with monotonic ordering."""

    series_key: str
    epoch_ns: int
    sequence_num: int
    payload: T


@dataclass(frozen=True, slots=True)
class StitchedStreamState(Generic[T]):
    """Gap-free, duplicate-free state stitched from a snapshot and concurrent live stream."""

    state: Mapping[str, StampedUpdate[T]]
    watermark_ns: int
    watermark_seq: int
    applied_stream_count: int
    dropped_stale_count: int
    sequence_gap_detected: bool


def stitch_snapshot_and_stream(
    snapshot_rows: Sequence[StampedUpdate[T]],
    buffered_stream: Sequence[StampedUpdate[T]],
    *,
    snapshot_watermark_seq: int | None = None,
) -> StitchedStreamState[T]:
    """Reconcile a ``REPEATABLE READ`` snapshot with concurrent live updates (PG Feed pattern).

    1. Seeds ``state`` from ``snapshot_rows``, keeping the highest ``(epoch_ns, sequence_num)``
       per ``series_key``.
    2. Computes the snapshot's global sequence watermark (explicit ``snapshot_watermark_seq``
       when provided, else the maximum ``sequence_num`` observed in ``snapshot_rows``).
    3. Sorts ``buffered_stream`` by ``(sequence_num, epoch_ns)``, drops updates already
       reflected in the snapshot (``sequence_num <= snapshot_watermark`` or older than the
       series' own stamp), detects any global sequence jump, and applies strictly newer updates.
    """

    state: dict[str, StampedUpdate[T]] = {}
    max_ns = 0
    max_seq = -1
    for row in snapshot_rows:
        prev = state.get(row.series_key)
        if prev is None or (row.epoch_ns, row.sequence_num) > (prev.epoch_ns, prev.sequence_num):
            state[row.series_key] = row
        max_ns = max(max_ns, row.epoch_ns)
        max_seq = max(max_seq, row.sequence_num)

    watermark_seq = max_seq if snapshot_watermark_seq is None else snapshot_watermark_seq
    watermark_ns = max_ns

    ordered_stream = sorted(buffered_stream, key=lambda u: (u.sequence_num, u.epoch_ns))
    applied = 0
    dropped = 0
    gap_detected = False
    last_seq = watermark_seq

    for upd in ordered_stream:
        if watermark_seq >= 0 and upd.sequence_num <= watermark_seq:
            dropped += 1
            continue
        prev = state.get(upd.series_key)
        if prev is not None and (upd.epoch_ns, upd.sequence_num) <= (
            prev.epoch_ns,
            prev.sequence_num,
        ):
            dropped += 1
            continue
        if last_seq >= 0 and upd.sequence_num > last_seq + 1:
            gap_detected = True
        state[upd.series_key] = upd
        applied += 1
        last_seq = max(last_seq, upd.sequence_num)
        watermark_ns = max(watermark_ns, upd.epoch_ns)

    return StitchedStreamState(
        state=state,
        watermark_ns=watermark_ns,
        watermark_seq=last_seq,
        applied_stream_count=applied,
        dropped_stale_count=dropped,
        sequence_gap_detected=gap_detected,
    )
