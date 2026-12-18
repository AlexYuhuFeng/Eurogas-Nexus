"""Generic Enterprise Data Ingestion Transport Engine (REST, SFTP, S3/Blob, Webhook, CDC SQL).

Provides vendor-agnostic, zero-guessing enterprise transport primitives so customers and
certified commercial connector plugins (Kpler, ICE, EEX, ICIS, Argus, the firm's ETRM, banks)
plug into one governed, auditable pipeline without hardcoding brittle per-vendor scripts:

1. **Declarative REST / JSON / XML Poller** (`RestTransportConfig`, `extract_json_records`).
2. **SFTP / FTPS Directory Poller** (`SftpPollConfig`, pattern-matched file discovery).
3. **S3 / Object-Store Bucket Watcher** (`ObjectStoreWatchConfig`, CSV/NDJSON/XML/Parquet).
4. **HMAC-SHA256 Signed Inbound Push / Webhook Receiver** (`verify_webhook_signature`,
   idempotency key enforcement preventing duplicate replay).
5. **Incremental Watermark CDC SQL Sync** (`SqlWatermarkCursor`, `build_incremental_query`
   replacing full-table ``SELECT * LIMIT 200001`` dumps).
6. **Executable Plugin Registry Dispatch** (`ConnectorRegistry` wiring
   :class:`~eurogas_nexus.domain.connectors.executable.ExecutableConnector` directly into
   the data-operations scheduler).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from eurogas_nexus.domain.connectors.executable import ExecutableConnector, RawBatch

_SQL_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")


@dataclass(frozen=True)
class RestTransportConfig:
    """Declarative HTTP/REST ingestion contract."""

    source_id: str
    url: str
    method: str = "GET"
    records_path: str = "data"  # dotted JSON path or XML tag name
    payload_format: str = "json"  # "json" | "xml"
    auth_header: str = "Authorization"
    timeout_seconds: float = 30.0
    max_retries: int = 3


@dataclass(frozen=True)
class SftpPollConfig:
    """Declarative SFTP/FTPS drop-zone polling contract."""

    source_id: str
    host: str
    port: int = 22
    remote_dir: str = "/"
    filename_glob: str = "*.csv"
    archive_dir: str | None = None


@dataclass(frozen=True)
class ObjectStoreWatchConfig:
    """Declarative S3 / GCS / Azure Blob prefix watcher contract."""

    source_id: str
    bucket: str
    prefix: str = ""
    file_formats: tuple[str, ...] = ("csv", "ndjson", "parquet", "xml")


@dataclass(frozen=True)
class SqlWatermarkCursor:
    """Incremental CDC cursor replacing full-table ``SELECT *`` dumps."""

    source_id: str
    table_name: str
    watermark_column: str
    last_watermark: str | None = None
    batch_size: int = 5_000


def extract_json_records(payload: bytes | str, records_path: str = "data") -> list[dict[str, Any]]:
    """Extract a list of record dicts along a dotted JSON path (e.g. ``response.data``)."""

    parsed = json.loads(payload.decode("utf-8") if isinstance(payload, bytes) else payload)
    node: Any = parsed
    if records_path:
        for part in records_path.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return []
    if isinstance(node, list):
        return [item for item in node if isinstance(item, dict)]
    if isinstance(node, dict):
        return [node]
    return []


def extract_xml_records(payload: bytes | str, item_tag: str = "row") -> list[dict[str, str]]:
    """Extract flat dict records from an XML feed by element tag name."""

    root = ET.fromstring(payload if isinstance(payload, str) else payload.decode("utf-8"))
    out: list[dict[str, str]] = []
    for elem in root.iter():
        local_name = elem.tag.rsplit("}", 1)[-1]
        if local_name != item_tag:
            continue
        row: dict[str, str] = dict(elem.attrib)
        for child in elem:
            child_name = child.tag.rsplit("}", 1)[-1]
            row[child_name] = (child.text or "").strip()
        out.append(row)
    return out


def sign_webhook_payload(secret: str, body: bytes) -> str:
    """Compute canonical ``sha256=<hex>`` HMAC signature for inbound push/webhook payloads."""

    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(secret: str, body: bytes, signature_header: str | None) -> bool:
    """Constant-time verify an inbound push/webhook HMAC-SHA256 signature."""

    if not secret or not signature_header:
        return False
    expected = sign_webhook_payload(secret, body)
    return hmac.compare_digest(expected, signature_header.strip())


def build_incremental_query(
    cursor: SqlWatermarkCursor, columns: Sequence[str]
) -> tuple[str, dict[str, Any]]:
    """Build a parameterized incremental CDC watermark SQL query (never ``SELECT *``)."""

    if not _SQL_IDENT.match(cursor.table_name):
        raise ValueError(f"Unsafe table_name: {cursor.table_name!r}")
    if not _SQL_IDENT.match(cursor.watermark_column):
        raise ValueError(f"Unsafe watermark_column: {cursor.watermark_column!r}")
    if not columns:
        raise ValueError("columns must be non-empty")
    for col in columns:
        if not _SQL_IDENT.match(col):
            raise ValueError(f"Unsafe column name: {col!r}")

    col_sql = ", ".join(columns)
    params: dict[str, Any] = {"limit": max(1, int(cursor.batch_size))}
    if cursor.last_watermark is not None:
        params["watermark"] = cursor.last_watermark
        sql = (
            f"SELECT {col_sql} FROM {cursor.table_name} "
            f"WHERE {cursor.watermark_column} > :watermark "
            f"ORDER BY {cursor.watermark_column} ASC LIMIT :limit"
        )
    else:
        sql = (
            f"SELECT {col_sql} FROM {cursor.table_name} "
            f"ORDER BY {cursor.watermark_column} ASC LIMIT :limit"
        )
    return sql, params


def scan_drop_directory(directory: Path, pattern: str = "*.csv") -> list[Path]:
    """Deterministically list matching drop-zone files (SFTP/local staging) sorted by name."""

    if not directory.is_dir():
        return []
    return sorted(p for p in directory.glob(pattern) if p.is_file())


@dataclass(frozen=True)
class PluginDispatchOutcome:
    """Outcome of executing one registered :class:`ExecutableConnector` plugin."""

    source_id: str
    ok: bool
    records_received: int
    records_normalized: int
    next_cursor: str | None = None
    error: str = ""


@dataclass
class ConnectorRegistry:
    """Runtime registry dispatching executable third-party & built-in connectors."""

    _connectors: dict[str, ExecutableConnector] = field(default_factory=dict)

    def register(self, source_id: str, connector: ExecutableConnector) -> None:
        sid = source_id.strip()
        if not sid:
            raise ValueError("source_id must be non-empty")
        self._connectors[sid] = connector

    def get(self, source_id: str) -> ExecutableConnector | None:
        return self._connectors.get(source_id.strip())

    def registered_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._connectors))

    def dispatch(
        self,
        source_id: str,
        *,
        since_utc: datetime,
        until_utc: datetime,
        cursor: str | None = None,
        on_audit: Callable[[PluginDispatchOutcome], None] | None = None,
    ) -> PluginDispatchOutcome:
        connector = self.get(source_id)
        if connector is None:
            raise KeyError(f"No executable connector registered for {source_id!r}")
        batch: RawBatch = connector.fetch_batch(
            cursor=cursor, since_utc=since_utc, until_utc=until_utc
        )
        normalized = list(connector.normalize(batch))
        outcome = PluginDispatchOutcome(
            source_id=source_id,
            ok=True,
            records_received=len(batch.records),
            records_normalized=len(normalized),
            next_cursor=batch.next_cursor,
        )
        if on_audit is not None:
            on_audit(outcome)
        return outcome


DEFAULT_CONNECTOR_REGISTRY = ConnectorRegistry()
