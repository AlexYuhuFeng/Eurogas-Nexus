"""Zero-infrastructure PostgreSQL LISTEN/NOTIFY wake helper (Rule 5 compliant).

Emits lightweight cursor/topic wake signals inside the caller's PostgreSQL
transaction (``SELECT pg_notify(:channel, :payload)``) so live SSE/WebSocket
hubs can wake immediately on ``COMMIT`` without polling or adding Redis/Kafka.

Payloads carry only topic and cursor metadata — never commercial prices,
positions, or confidential data — and stay strictly under PostgreSQL's 8,000
byte ``NOTIFY`` limit. On SQLite and other non-PostgreSQL dialects,
``notify_live_topic`` validates inputs and returns ``False`` as a clean no-op.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

LIVE_WAKE_CHANNEL = "eurogas_live_wake"
MAX_NOTIFY_PAYLOAD_BYTES = 7_500

_CHANNEL_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}\Z")


def validate_channel_name(channel: str) -> str:
    """Validate a PostgreSQL LISTEN/NOTIFY channel identifier strictly.

    Allows lowercase ASCII letters, digits, and underscores starting with a
    letter, up to 63 characters (PostgreSQL ``NAMEDATALEN - 1``), preventing
    SQL injection and malformed channel names.
    """

    if not isinstance(channel, str) or not _CHANNEL_RE.match(channel):
        raise ValueError(
            "Invalid PostgreSQL NOTIFY channel name "
            f"{channel!r}: must match ^[a-z][a-z0-9_]{{0,62}}$"
        )
    return channel


def encode_notify_payload(
    topic: str,
    *,
    event_id: str | None = None,
    sequence: int | None = None,
    as_of_utc: datetime | None = None,
) -> str:
    """Encode a compact metadata-only JSON wake payload (<= 7,500 UTF-8 bytes).

    Never accepts commercial prices or arbitrary data blobs; only ``topic`` and
    optional cursor metadata (``event_id``, ``sequence``, ``as_of_utc``).
    """

    if not isinstance(topic, str) or not topic.strip():
        raise ValueError("NOTIFY topic must be a non-empty string")

    body: dict[str, Any] = {"topic": topic.strip()}
    if event_id is not None:
        if not isinstance(event_id, str) or not event_id.strip():
            raise ValueError("NOTIFY event_id must be a non-empty string when provided")
        body["event_id"] = event_id.strip()
    if sequence is not None:
        if isinstance(sequence, bool) or not isinstance(sequence, int):
            raise ValueError("NOTIFY sequence must be an integer when provided")
        body["sequence"] = sequence
    if as_of_utc is not None:
        aware = (
            as_of_utc.replace(tzinfo=UTC)
            if as_of_utc.tzinfo is None
            else as_of_utc.astimezone(UTC)
        )
        body["as_of_utc"] = aware.isoformat()

    payload = json.dumps(body, separators=(",", ":"), sort_keys=True, ensure_ascii=True)
    byte_length = len(payload.encode("utf-8"))
    if byte_length > MAX_NOTIFY_PAYLOAD_BYTES:
        raise ValueError(
            f"PostgreSQL NOTIFY payload exceeds {MAX_NOTIFY_PAYLOAD_BYTES} bytes "
            f"({byte_length} bytes)"
        )
    return payload


def notify_live_topic(
    session: Session,
    topic: str,
    *,
    channel: str = LIVE_WAKE_CHANNEL,
    event_id: str | None = None,
    sequence: int | None = None,
    as_of_utc: datetime | None = None,
) -> bool:
    """Send a PostgreSQL ``pg_notify`` wake signal in the active transaction.

    Validates channel and payload on all dialects. Executes
    ``SELECT pg_notify(:channel, :payload)`` and returns ``True`` when the
    session is bound to PostgreSQL; returns ``False`` as a clean no-op on
    SQLite or other non-PostgreSQL dialects.
    """

    valid_channel = validate_channel_name(channel)
    payload = encode_notify_payload(
        topic,
        event_id=event_id,
        sequence=sequence,
        as_of_utc=as_of_utc,
    )

    bind = session.get_bind()
    dialect_name = getattr(getattr(bind, "dialect", None), "name", "") or ""
    if dialect_name != "postgresql":
        return False

    session.execute(
        text("SELECT pg_notify(:channel, :payload)"),
        {"channel": valid_channel, "payload": payload},
    )
    return True


def drain_pg_notifications(
    dbapi_conn: Any, *, timeout_seconds: float = 1.0
) -> list[tuple[str, str]]:
    """Wait up to ``timeout_seconds`` for PostgreSQL NOTIFY messages on an autocommit connection.

    Uses ``select.select`` on the underlying socket when available (``pg8000`` exposes ``_usock``)
    so idle listening issues zero database queries. Returns ``[(channel, payload), ...]``.
    """

    import select

    sock = getattr(dbapi_conn, "_usock", None)
    if sock is not None and hasattr(sock, "fileno"):
        readable, _, _ = select.select([sock], [], [], max(0.0, float(timeout_seconds)))
        if not readable:
            return []

    cursor = dbapi_conn.cursor()
    try:
        cursor.execute("SELECT 1")
        cursor.fetchall()
    finally:
        cursor.close()

    queue = getattr(dbapi_conn, "notifications", None)
    if not queue:
        return []
    out: list[tuple[str, str]] = []
    while queue:
        item = queue.popleft() if hasattr(queue, "popleft") else queue.pop(0)
        if len(item) >= 3:
            out.append((str(item[1]), str(item[2])))
        elif len(item) == 2:
            out.append((str(item[0]), str(item[1])))
    return out


def listen_pg_channel(
    engine: Any,
    channel: str,
    on_notify: Any,
    *,
    stop_event: Any = None,
    should_continue: Any = None,
    poll_timeout_seconds: float = 1.0,
) -> bool:
    """Listen on a PostgreSQL ``LISTEN`` channel until stopped or connection drops.

    Returns ``False`` immediately if ``engine`` is not PostgreSQL; returns ``True`` when stopped
    cleanly. Never executes unvalidated identifiers (channel is strictly checked first).
    """

    valid_channel = validate_channel_name(channel)
    dialect_name = getattr(getattr(engine, "dialect", None), "name", "") or ""
    if dialect_name != "postgresql":
        return False

    raw_conn = engine.raw_connection()
    try:
        dbapi_conn = getattr(raw_conn, "driver_connection", raw_conn)
        if hasattr(dbapi_conn, "autocommit"):
            dbapi_conn.autocommit = True
        cursor = dbapi_conn.cursor()
        try:
            cursor.execute(f"LISTEN {valid_channel}")
        finally:
            cursor.close()

        while (stop_event is None or not stop_event.is_set()) and (
            should_continue is None or should_continue()
        ):
            events = drain_pg_notifications(dbapi_conn, timeout_seconds=poll_timeout_seconds)
            for ch, payload in events:
                on_notify(ch, payload)
        return True
    finally:
        try:
            raw_conn.close()
        except Exception:  # noqa: BLE001 - best-effort cleanup
            pass


__all__ = [
    "LIVE_WAKE_CHANNEL",
    "MAX_NOTIFY_PAYLOAD_BYTES",
    "drain_pg_notifications",
    "encode_notify_payload",
    "listen_pg_channel",
    "notify_live_topic",
    "validate_channel_name",
]
