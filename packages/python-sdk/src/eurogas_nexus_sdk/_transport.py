"""Shared HTTP transport, lazy pagination, and response metadata for public SDK clients."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from eurogas_nexus_sdk import _http

T = TypeVar("T")


class ResponseMeta(BaseModel):
    """Metadata preserved from the backend response envelope."""

    model_config = ConfigDict(extra="allow")

    research_only: bool = True
    human_review_required: bool = True
    source_references: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


def _to_record(item: Any) -> dict[str, Any]:
    if isinstance(item, BaseModel):
        return item.model_dump(mode="json")
    if isinstance(item, dict):
        return dict(item)
    return {"value": item}


@dataclass(frozen=True, slots=True)
class SdkResult(Generic[T]):
    """Typed SDK data plus backend lineage and warning metadata."""

    data: T
    meta: ResponseMeta

    def to_records(self) -> list[dict[str, Any]]:
        """Convert ``data`` to JSON-safe dicts ready for DuckDB, pandas, or CSV export."""

        if isinstance(self.data, (list, tuple)):
            return [_to_record(item) for item in self.data]
        if self.data is None:
            return []
        return [_to_record(self.data)]

    def to_dataframe(self) -> Any:
        """Convert ``data`` to a ``pandas.DataFrame`` (requires optional ``pandas``)."""

        try:
            import pandas as pd
        except ImportError as exc:
            raise ImportError(
                "pandas is required for SdkResult.to_dataframe(); install pandas first."
            ) from exc
        return pd.DataFrame(self.to_records())

    def to_polars(self) -> Any:
        """Convert ``data`` to a ``polars.DataFrame`` (requires optional ``polars``)."""

        try:
            import polars as pl
        except ImportError as exc:
            raise ImportError(
                "polars is required for SdkResult.to_polars(); install polars first."
            ) from exc
        return pl.DataFrame(self.to_records())

    def to_arrow(self) -> Any:
        """Convert ``data`` to a ``pyarrow.Table`` (requires optional ``pyarrow``)."""

        try:
            import pyarrow as pa
        except ImportError as exc:
            raise ImportError(
                "pyarrow is required for SdkResult.to_arrow(); install pyarrow first."
            ) from exc
        return pa.Table.from_pylist(self.to_records())


class SdkProtocolError(RuntimeError):
    """Raised when a backend response violates the public envelope contract."""


def parse_envelope(response: Any) -> tuple[Any, ResponseMeta]:
    """Validate and extract ``(data, meta)`` from one HTTP response."""

    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError as exc:
        raise SdkProtocolError("Backend returned a non-JSON response.") from exc
    if not isinstance(payload, dict) or "data" not in payload or "meta" not in payload:
        raise SdkProtocolError("Backend response is missing data/meta envelope fields.")
    return payload["data"], ResponseMeta.model_validate(payload["meta"])


def get_envelope(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    timeout_seconds: float = 10.0,
) -> tuple[Any, ResponseMeta]:
    """GET and validate one public API response envelope."""

    response = _http.get(url, params=params, timeout=timeout_seconds)
    return parse_envelope(response)


def post_envelope(
    url: str,
    payload: dict[str, Any],
    *,
    timeout_seconds: float = 15.0,
) -> tuple[Any, ResponseMeta]:
    """POST and validate one public API response envelope."""

    response = _http.post(url, json=payload, timeout=timeout_seconds)
    return parse_envelope(response)


def api_url(base_url: str, path: str) -> str:
    """Join an operator-provided server URL with one canonical `/api` path."""

    return f"{base_url.rstrip('/')}/api/{path.lstrip('/')}"


class SdkPageLimitError(RuntimeError):
    """A paged read had more pages than the caller allowed; narrow the range."""


def iter_pages(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    max_pages: int = 100,
    timeout_seconds: float = 10.0,
) -> Iterator[tuple[list[Any], ResponseMeta]]:
    """Lazily yield ``(page_rows, page_meta)`` across a keyset-paged read.

    Follows ``meta.continuation.cursor`` until ``has_more`` is false, streaming pages one
    at a time instead of buffering up to ``max_pages`` pages in memory. Raises
    :class:`SdkPageLimitError` if the response exceeds ``max_pages``.
    """

    query = dict(params or {})
    for _page in range(max_pages):
        data, meta = get_envelope(url, params=query, timeout_seconds=timeout_seconds)
        yield list(data), meta
        continuation = (meta.model_extra or {}).get("continuation") or {}
        if not continuation.get("has_more") or not continuation.get("cursor"):
            return
        query = {**(params or {}), "cursor": continuation["cursor"]}
    raise SdkPageLimitError(
        f"more than {max_pages} pages; ask for a narrower from_utc/to_utc range"
    )


def get_pages(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    max_pages: int = 100,
    timeout_seconds: float = 10.0,
) -> tuple[list[Any], ResponseMeta]:
    """GET every page of a keyset-paged read (``meta.continuation``), in order.

    Follows ``meta.continuation.cursor`` until ``has_more`` is false. Raises
    :class:`SdkPageLimitError` rather than return part of the range when more than
    ``max_pages`` pages would be needed. Returns the rows and the first page's meta.
    """

    rows: list[Any] = []
    first_meta: ResponseMeta | None = None
    for page_rows, meta in iter_pages(
        url, params=params, max_pages=max_pages, timeout_seconds=timeout_seconds
    ):
        first_meta = first_meta or meta
        rows.extend(page_rows)
    assert first_meta is not None
    return rows, first_meta
