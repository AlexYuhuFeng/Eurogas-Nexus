"""Unified synchronous and asynchronous Eurogas Nexus API clients (Wave 13).

Provides an institutional client architecture matching modern financial/developer SDKs:

* **Per-instance configuration & isolation**: ``base_url``, ``api_token``, ``principal``,
  ``identity_bearer``, ``timeout``, and ``retry_policy`` live on the client instance rather
  than global ``os.environ``, enabling concurrent multi-environment or multi-principal calls.
* **Persistent HTTP keep-alive connection pooling**: backed by a dedicated ``httpx.Client``
  or ``httpx.AsyncClient`` (usable as a context manager ``with NexusClient(...) as client:``).
* **Automatic ETag / 304 conditional caching & jittered retries**: pairs directly with the
  server's ``ConditionalReadMiddleware`` and ``Retry-After`` rate-limit headers.
* **Lazy pagination**: ``iter_pages`` (sync) and ``async for page in client.iter_pages(...)``
  stream keyset-paged datasets without buffering 100 pages into memory.
* **Ergonomic domain namespaces**: ``client.health``, ``client.market``, ``client.portfolio``,
  ``client.optimization``, ``client.lng``, ``client.fundamentals``, ``client.physical``,
  ``client.research``, ``client.monitoring``, ``client.sources``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Sequence
from typing import Any
from urllib.parse import quote

import httpx

from eurogas_nexus_sdk._http import (
    DEFAULT_RETRY_POLICY,
    EtagCache,
    RetryPolicy,
    async_send_with_client,
    build_auth_headers,
    send_with_client,
)
from eurogas_nexus_sdk._transport import (
    ResponseMeta,
    SdkPageLimitError,
    SdkResult,
    api_url,
    parse_envelope,
)
from eurogas_nexus_sdk.health_client import HealthPayload
from eurogas_nexus_sdk.lng import LngMilpResultDTO
from eurogas_nexus_sdk.optimization import StorageExtrinsicResultDTO, StorageExtrinsicRunDTO


def _clean_params(params: dict[str, Any] | None) -> dict[str, Any] | None:
    if not params:
        return None
    cleaned = {k: v for k, v in params.items() if v is not None}
    return cleaned or None


class _SyncNamespace:
    def __init__(self, client: NexusClient) -> None:
        self._client = client


class _HealthNamespace(_SyncNamespace):
    def status(self) -> HealthPayload:
        resp = self._client.request("GET", "health", timeout=5.0)
        resp.raise_for_status()
        return HealthPayload.model_validate(resp.json())

    def live(self) -> dict[str, Any]:
        resp = self._client.request("GET", "health/live", timeout=5.0)
        resp.raise_for_status()
        payload = resp.json()
        return dict(payload["data"] if isinstance(payload, dict) and "data" in payload else payload)

    def ready(self) -> dict[str, Any]:
        resp = self._client.request("GET", "health/ready", timeout=5.0)
        resp.raise_for_status()
        payload = resp.json()
        return dict(payload["data"] if isinstance(payload, dict) and "data" in payload else payload)


class _MarketNamespace(_SyncNamespace):
    def quotes(
        self, *, hub: str | None = None, product: str | None = None
    ) -> SdkResult[list[dict[str, Any]]]:
        data, meta = self._client.get_envelope(
            "market/quotes", params=_clean_params({"hub": hub, "product": product})
        )
        return SdkResult(data=list(data), meta=meta)

    def prices(self, *, hubs: Sequence[str] | None = None) -> SdkResult[dict[str, Any]]:
        params = {"hubs": ",".join(hubs)} if hubs else None
        data, meta = self._client.get_envelope("market/prices", params=params)
        return SdkResult(data=dict(data), meta=meta)

    def fx(self) -> SdkResult[list[dict[str, Any]]]:
        data, meta = self._client.get_envelope("market/fx")
        return SdkResult(data=list(data), meta=meta)

    def observations(
        self,
        *,
        hub: str | None = None,
        from_utc: str | None = None,
        to_utc: str | None = None,
        limit: int = 500,
    ) -> SdkResult[list[dict[str, Any]]]:
        rows, meta = self._client.get_pages(
            "market/observations",
            params=_clean_params(
                {"hub": hub, "from_utc": from_utc, "to_utc": to_utc, "limit": limit}
            ),
        )
        return SdkResult(data=rows, meta=meta)


class _PortfolioNamespace(_SyncNamespace):
    def position_ladder(
        self, *, months: int = 12, reporting_currency: str | None = None
    ) -> SdkResult[dict[str, Any]]:
        data, meta = self._client.get_envelope(
            "portfolio/position-ladder",
            params=_clean_params({"months": months, "reporting_currency": reporting_currency}),
        )
        return SdkResult(data=dict(data), meta=meta)

    def live_summary(self) -> SdkResult[dict[str, Any]]:
        data, meta = self._client.get_envelope("portfolio/live-summary")
        return SdkResult(data=dict(data), meta=meta)

    def books(self) -> SdkResult[list[dict[str, Any]]]:
        data, meta = self._client.get_envelope("portfolio/books")
        return SdkResult(data=list(data), meta=meta)

    def pnl_explain(
        self, payload: dict[str, Any], *, timeout: float = 30.0
    ) -> SdkResult[dict[str, Any]]:
        data, meta = self._client.post_envelope("portfolio/pnl-explain", payload, timeout=timeout)
        return SdkResult(data=dict(data), meta=meta)

    def margin_stress(
        self, payload: dict[str, Any], *, timeout: float = 30.0
    ) -> SdkResult[dict[str, Any]]:
        data, meta = self._client.post_envelope("portfolio/margin-stress", payload, timeout=timeout)
        return SdkResult(data=dict(data), meta=meta)


def _storage_extrinsic_payload(
    facility: dict[str, Any],
    periods: list[dict[str, Any]],
    curve_params: dict[str, Any] | None,
    lsmc_paths: int,
    rolling_intrinsic_paths: int,
    inventory_grid_points: int,
    seed: int,
) -> dict[str, Any]:
    """The storage extrinsic request, the same for the live call and the background run."""

    payload: dict[str, Any] = {
        "facility": facility,
        "periods": periods,
        "lsmc_paths": lsmc_paths,
        "rolling_intrinsic_paths": rolling_intrinsic_paths,
        "inventory_grid_points": inventory_grid_points,
        "seed": seed,
        "decision_context": "SANDBOX_SCENARIO",
    }
    if curve_params is not None:
        payload["curve_params"] = curve_params
    return payload


class _OptimizationNamespace(_SyncNamespace):
    def storage_dispatch(
        self,
        *,
        facility: dict[str, Any],
        periods: list[dict[str, Any]],
        inventory_step_mwh: float | None = None,
        timeout: float = 30.0,
    ) -> SdkResult[dict[str, Any]]:
        payload: dict[str, Any] = {
            "facility": facility,
            "periods": periods,
            "decision_context": "SANDBOX_SCENARIO",
        }
        if inventory_step_mwh is not None:
            payload["inventory_step_mwh"] = inventory_step_mwh
        data, meta = self._client.post_envelope(
            "optimization/storage-dispatch", payload, timeout=timeout
        )
        return SdkResult(data=dict(data), meta=meta)

    def storage_extrinsic(
        self,
        *,
        facility: dict[str, Any],
        periods: list[dict[str, Any]],
        curve_params: dict[str, Any] | None = None,
        lsmc_paths: int = 512,
        rolling_intrinsic_paths: int = 64,
        inventory_grid_points: int = 15,
        seed: int = 42,
        timeout: float = 30.0,
    ) -> SdkResult[StorageExtrinsicResultDTO]:
        payload: dict[str, Any] = {
            "facility": facility,
            "periods": periods,
            "lsmc_paths": lsmc_paths,
            "rolling_intrinsic_paths": rolling_intrinsic_paths,
            "inventory_grid_points": inventory_grid_points,
            "seed": seed,
            "decision_context": "SANDBOX_SCENARIO",
        }
        if curve_params is not None:
            payload["curve_params"] = curve_params
        data, meta = self._client.post_envelope(
            "optimization/storage-extrinsic", payload, timeout=timeout
        )
        return SdkResult(data=StorageExtrinsicResultDTO.model_validate(data), meta=meta)

    def submit_storage_extrinsic_run(
        self,
        *,
        facility: dict[str, Any],
        periods: list[dict[str, Any]],
        idempotency_key: str,
        curve_params: dict[str, Any] | None = None,
        lsmc_paths: int = 512,
        rolling_intrinsic_paths: int = 64,
        inventory_grid_points: int = 15,
        seed: int = 42,
        deadline_seconds: int = 60,
        timeout: float = 30.0,
    ) -> SdkResult[StorageExtrinsicRunDTO]:
        payload = _storage_extrinsic_payload(
            facility, periods, curve_params, lsmc_paths, rolling_intrinsic_paths,
            inventory_grid_points, seed,
        )
        payload["idempotency_key"] = idempotency_key
        payload["deadline_seconds"] = deadline_seconds
        data, meta = self._client.post_envelope(
            "optimization/storage-extrinsic/runs", payload, timeout=timeout
        )
        return SdkResult(data=StorageExtrinsicRunDTO.model_validate(data), meta=meta)

    def get_storage_extrinsic_run(self, run_id: str) -> SdkResult[StorageExtrinsicRunDTO]:
        data, meta = self._client.get_envelope(
            f"optimization/storage-extrinsic/runs/{quote(run_id, safe='')}"
        )
        return SdkResult(data=StorageExtrinsicRunDTO.model_validate(data), meta=meta)


class _LngNamespace(_SyncNamespace):
    def terminals(self) -> SdkResult[list[dict[str, Any]]]:
        data, meta = self._client.get_envelope("lng/terminals")
        return SdkResult(data=list(data), meta=meta)

    def cargo_plans(self) -> SdkResult[list[dict[str, Any]]]:
        data, meta = self._client.get_envelope("lng/cargoes/plans")
        return SdkResult(data=list(data), meta=meta)

    def optimize_fleet_milp(
        self,
        *,
        cargoes: list[dict[str, Any]],
        terminals: list[dict[str, Any]],
        voyage_options: list[dict[str, Any]],
        horizon_days: int = 30,
        max_anchorage_wait_days: int = 7,
        must_deliver_all: bool = True,
        eur_usd_fx: float = 1.08,
        timeout: float = 30.0,
    ) -> SdkResult[LngMilpResultDTO]:
        data, meta = self._client.post_envelope(
            "lng/milp/optimize",
            {
                "cargoes": cargoes,
                "terminals": terminals,
                "voyage_options": voyage_options,
                "horizon_days": horizon_days,
                "max_anchorage_wait_days": max_anchorage_wait_days,
                "must_deliver_all": must_deliver_all,
                "eur_usd_fx": eur_usd_fx,
            },
            timeout=timeout,
        )
        return SdkResult(data=LngMilpResultDTO.model_validate(data), meta=meta)


class _FundamentalsNamespace(_SyncNamespace):
    def storage(self, *, region: str = "eu") -> SdkResult[dict[str, Any]]:
        data, meta = self._client.get_envelope("fundamentals/storage", params={"region": region})
        return SdkResult(data=dict(data), meta=meta)

    def flows(self) -> SdkResult[dict[str, Any]]:
        data, meta = self._client.get_envelope("fundamentals/flows")
        return SdkResult(data=dict(data), meta=meta)

    def lng(self) -> SdkResult[dict[str, Any]]:
        data, meta = self._client.get_envelope("fundamentals/lng")
        return SdkResult(data=dict(data), meta=meta)

    def itp_reconcile(
        self, payload: dict[str, Any], *, timeout: float = 30.0
    ) -> SdkResult[dict[str, Any]]:
        data, meta = self._client.post_envelope(
            "fundamentals/itp-reconcile", payload, timeout=timeout
        )
        return SdkResult(data=dict(data), meta=meta)


class _PhysicalNamespace(_SyncNamespace):
    def flows(self) -> SdkResult[list[dict[str, Any]]]:
        data, meta = self._client.get_envelope("physical/flows")
        return SdkResult(data=list(data), meta=meta)

    def outages(self, *, horizon_days: int = 14) -> SdkResult[list[dict[str, Any]]]:
        data, meta = self._client.get_envelope(
            "physical/outages", params={"horizon_days": horizon_days}
        )
        return SdkResult(data=list(data), meta=meta)


class _ResearchNamespace(_SyncNamespace):
    def spreads_board(self, *, hubs: Sequence[str] | None = None) -> SdkResult[dict[str, Any]]:
        params = {"hubs": ",".join(hubs)} if hubs else None
        data, meta = self._client.get_envelope("research/spreads/board", params=params)
        return SdkResult(data=dict(data), meta=meta)


class _MonitoringNamespace(_SyncNamespace):
    def summary(self) -> SdkResult[dict[str, Any]]:
        data, meta = self._client.get_envelope("monitoring/summary")
        return SdkResult(data=dict(data), meta=meta)

    def alerts(self) -> SdkResult[list[dict[str, Any]]]:
        data, meta = self._client.get_envelope("monitoring/alerts")
        return SdkResult(data=list(data), meta=meta)


class _SourcesNamespace(_SyncNamespace):
    def list(self) -> SdkResult[list[dict[str, Any]]]:
        data, meta = self._client.get_envelope("sources")
        return SdkResult(data=list(data), meta=meta)


class _DatasetsNamespace(_SyncNamespace):
    """Governed point-in-time ML dataset catalog, build, quality & artifact download."""

    def list(self) -> SdkResult[list[dict[str, Any]]]:
        data, meta = self._client.get_envelope("research/datasets")
        return SdkResult(data=list(data), meta=meta)

    def get(self, snapshot_id: str) -> SdkResult[dict[str, Any]]:
        data, meta = self._client.get_envelope(f"research/datasets/{snapshot_id}")
        return SdkResult(data=dict(data), meta=meta)

    def validate(self, dataset_spec: dict[str, Any]) -> SdkResult[dict[str, Any]]:
        data, meta = self._client.post_envelope(
            "research/datasets/validate", {"dataset_spec": dataset_spec}
        )
        return SdkResult(data=dict(data), meta=meta)

    def build(
        self,
        dataset_spec: dict[str, Any],
        *,
        snapshot_id: str | None = None,
        materialize: bool = True,
        background: bool = False,
        timeout: float = 120.0,
    ) -> SdkResult[dict[str, Any]]:
        payload: dict[str, Any] = {
            "dataset_spec": dataset_spec,
            "materialize": materialize,
            "background": background,
        }
        if snapshot_id is not None:
            payload["snapshot_id"] = snapshot_id
        data, meta = self._client.post_envelope("research/datasets", payload, timeout=timeout)
        return SdkResult(data=dict(data), meta=meta)

    def quality(self, snapshot_id: str) -> SdkResult[dict[str, Any]]:
        data, meta = self._client.get_envelope(f"research/datasets/{snapshot_id}/quality")
        return SdkResult(data=dict(data), meta=meta)

    def export(self, snapshot_id: str, *, format: str = "parquet") -> SdkResult[dict[str, Any]]:
        data, meta = self._client.post_envelope(
            f"research/datasets/{snapshot_id}/export", {"format": format}
        )
        return SdkResult(data=dict(data), meta=meta)

    def download(
        self, snapshot_id: str, *, format: str = "csv", timeout: float = 60.0
    ) -> bytes:
        resp = self._client.request(
            "GET",
            f"research/datasets/{snapshot_id}/download",
            params={"format": format},
            timeout=timeout,
        )
        resp.raise_for_status()
        return resp.content

    def publish_external_forecasts(
        self,
        *,
        model_provider: str,
        model_version: str,
        points: Sequence[dict[str, Any]],
        source_system: str = "EXTERNAL_QUANT",
        dataset_snapshot_id: str | None = None,
        timeout: float = 30.0,
    ) -> SdkResult[dict[str, Any]]:
        payload: dict[str, Any] = {
            "model_provider": model_provider,
            "model_version": model_version,
            "source_system": source_system,
            "points": list(points),
        }
        if dataset_snapshot_id is not None:
            payload["dataset_snapshot_id"] = dataset_snapshot_id
        data, meta = self._client.post_envelope(
            "research/forecasts/external", payload, timeout=timeout
        )
        return SdkResult(data=dict(data), meta=meta)

    def list_external_forecasts(
        self,
        *,
        series_id: str | None = None,
        entity_id: str | None = None,
        model_provider: str | None = None,
        limit: int = 100,
    ) -> SdkResult[list[dict[str, Any]]]:
        params: dict[str, Any] = {"limit": limit}
        if series_id is not None:
            params["series_id"] = series_id
        if entity_id is not None:
            params["entity_id"] = entity_id
        if model_provider is not None:
            params["model_provider"] = model_provider
        data, meta = self._client.get_envelope("research/forecasts/external", params=params)
        return SdkResult(data=list(data), meta=meta)


class _SeriesNamespace(_SyncNamespace):
    """Unified strongly-typed time-series query API (``POST /api/v1/series/query``)."""

    def query(
        self,
        *,
        dataset: str = "market",
        entity: str | None = None,
        from_utc: str | None = None,
        to_utc: str | None = None,
        as_of_utc: str | None = None,
        limit: int = 500,
        timeout: float = 30.0,
    ) -> SdkResult[dict[str, Any]]:
        payload: dict[str, Any] = {"dataset": dataset, "limit": limit}
        if entity is not None:
            payload["entity"] = entity
        if from_utc is not None:
            payload["from_utc"] = from_utc
        if to_utc is not None:
            payload["to_utc"] = to_utc
        if as_of_utc is not None:
            payload["as_of_utc"] = as_of_utc
        data, meta = self._client.post_envelope("series/query", payload, timeout=timeout)
        return SdkResult(data=dict(data), meta=meta)


class _StreamNamespace(_SyncNamespace):
    """Server-sent event streams with automatic ``Last-Event-ID`` reconnect."""

    def iter_events(
        self,
        channel: str,
        *,
        max_events: int | None = None,
        max_reconnects: int = 3,
        timeout: float = 30.0,
    ) -> Iterator[dict[str, Any]]:
        import json as _json

        last_event_id: str | None = None
        yielded = 0
        url = api_url(self._client.base_url, f"stream/{channel.lstrip('/')}")
        for _attempt in range(max(1, max_reconnects + 1)):
            headers = dict(self._client._base_headers)
            headers["Accept"] = "text/event-stream"
            if last_event_id:
                headers["Last-Event-ID"] = last_event_id
            try:
                with self._client._http_client.stream(
                    "GET", url, headers=headers, timeout=timeout
                ) as resp:
                    resp.raise_for_status()
                    event_name: str | None = None
                    for line in resp.iter_lines():
                        if not line:
                            event_name = None
                            continue
                        if line.startswith("id:"):
                            last_event_id = line[3:].strip()
                        elif line.startswith("event:"):
                            event_name = line[6:].strip()
                        elif line.startswith("data:"):
                            raw = line[5:].strip()
                            try:
                                parsed: Any = _json.loads(raw)
                            except ValueError:
                                parsed = raw
                            yield {"event": event_name, "id": last_event_id, "data": parsed}
                            yielded += 1
                            if max_events is not None and yielded >= max_events:
                                return
                return
            except httpx.TransportError:
                if _attempt >= max_reconnects:
                    raise

    def quotes(
        self, *, max_events: int | None = None, max_reconnects: int = 3
    ) -> Iterator[dict[str, Any]]:
        return self.iter_events(
            "quotes", max_events=max_events, max_reconnects=max_reconnects
        )

    def alerts(
        self, *, max_events: int | None = None, max_reconnects: int = 3
    ) -> Iterator[dict[str, Any]]:
        return self.iter_events(
            "alerts", max_events=max_events, max_reconnects=max_reconnects
        )


class NexusClient:
    """Pooled synchronous Eurogas Nexus API client with retry, ETag 304 cache & typed namespaces.

    Example::

        with NexusClient("https://demo.eurogasnexus.com", api_token="...") as client:
            quotes = client.market.quotes(hub="TTF")
            records = quotes.to_records()
    """

    def __init__(
        self,
        base_url: str,
        *,
        api_token: str | None = None,
        principal: str | None = None,
        identity_bearer: str | None = None,
        timeout: float = 15.0,
        retry_policy: RetryPolicy | None = None,
        enable_etag_cache: bool = True,
        etag_cache_size: int = 512,
        fallback_to_env: bool = True,
        transport: httpx.BaseTransport | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = float(timeout)
        self.retry_policy = retry_policy if retry_policy is not None else DEFAULT_RETRY_POLICY
        self._base_headers = {
            **build_auth_headers(
                api_token=api_token,
                principal=principal,
                identity_bearer=identity_bearer,
                fallback_to_env=fallback_to_env,
            ),
            **(headers or {}),
        }
        self.etag_cache: EtagCache | None = (
            EtagCache(max_entries=etag_cache_size) if enable_etag_cache else None
        )
        self._http_client = httpx.Client(
            limits=httpx.Limits(max_keepalive_connections=20, max_connections=50),
            transport=transport,
            follow_redirects=False,
        )

        self.health = _HealthNamespace(self)
        self.market = _MarketNamespace(self)
        self.portfolio = _PortfolioNamespace(self)
        self.optimization = _OptimizationNamespace(self)
        self.lng = _LngNamespace(self)
        self.fundamentals = _FundamentalsNamespace(self)
        self.physical = _PhysicalNamespace(self)
        self.research = _ResearchNamespace(self)
        self.monitoring = _MonitoringNamespace(self)
        self.sources = _SourcesNamespace(self)
        self.datasets = _DatasetsNamespace(self)
        self.series = _SeriesNamespace(self)
        self.stream = _StreamNamespace(self)

    def close(self) -> None:
        self._http_client.close()

    def __enter__(self) -> NexusClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        timeout: float | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        merged = {**self._base_headers, **(headers or {})}
        kwargs: dict[str, Any] = {
            "headers": merged,
            "timeout": self.timeout if timeout is None else timeout,
            "retry_policy": self.retry_policy,
            "etag_cache": self.etag_cache,
        }
        if params is not None:
            kwargs["params"] = params
        if json is not None:
            kwargs["json"] = json
        return send_with_client(self._http_client, method, api_url(self.base_url, path), **kwargs)

    def get_envelope(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> tuple[Any, ResponseMeta]:
        resp = self.request("GET", path, params=params, timeout=timeout)
        return parse_envelope(resp)

    def post_envelope(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        timeout: float | None = None,
    ) -> tuple[Any, ResponseMeta]:
        resp = self.request("POST", path, json=payload, timeout=timeout)
        return parse_envelope(resp)

    def iter_pages(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        max_pages: int = 100,
        timeout: float | None = None,
    ) -> Iterator[tuple[list[Any], ResponseMeta]]:
        query = dict(params or {})
        for _page in range(max_pages):
            data, meta = self.get_envelope(path, params=query or None, timeout=timeout)
            yield list(data), meta
            continuation = (meta.model_extra or {}).get("continuation") or {}
            if not continuation.get("has_more") or not continuation.get("cursor"):
                return
            query = {**(params or {}), "cursor": continuation["cursor"]}
        raise SdkPageLimitError(
            f"more than {max_pages} pages; ask for a narrower from_utc/to_utc range"
        )

    def get_pages(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        max_pages: int = 100,
        timeout: float | None = None,
    ) -> tuple[list[Any], ResponseMeta]:
        rows: list[Any] = []
        first_meta: ResponseMeta | None = None
        for page_rows, meta in self.iter_pages(
            path, params=params, max_pages=max_pages, timeout=timeout
        ):
            first_meta = first_meta or meta
            rows.extend(page_rows)
        assert first_meta is not None
        return rows, first_meta


class _AsyncNamespace:
    def __init__(self, client: AsyncNexusClient) -> None:
        self._client = client


class _AsyncHealthNamespace(_AsyncNamespace):
    async def status(self) -> HealthPayload:
        resp = await self._client.request("GET", "health", timeout=5.0)
        resp.raise_for_status()
        return HealthPayload.model_validate(resp.json())

    async def live(self) -> dict[str, Any]:
        resp = await self._client.request("GET", "health/live", timeout=5.0)
        resp.raise_for_status()
        payload = resp.json()
        return dict(payload["data"] if isinstance(payload, dict) and "data" in payload else payload)

    async def ready(self) -> dict[str, Any]:
        resp = await self._client.request("GET", "health/ready", timeout=5.0)
        resp.raise_for_status()
        payload = resp.json()
        return dict(payload["data"] if isinstance(payload, dict) and "data" in payload else payload)


class _AsyncMarketNamespace(_AsyncNamespace):
    async def quotes(
        self, *, hub: str | None = None, product: str | None = None
    ) -> SdkResult[list[dict[str, Any]]]:
        data, meta = await self._client.get_envelope(
            "market/quotes", params=_clean_params({"hub": hub, "product": product})
        )
        return SdkResult(data=list(data), meta=meta)

    async def prices(self, *, hubs: Sequence[str] | None = None) -> SdkResult[dict[str, Any]]:
        params = {"hubs": ",".join(hubs)} if hubs else None
        data, meta = await self._client.get_envelope("market/prices", params=params)
        return SdkResult(data=dict(data), meta=meta)


class _AsyncPortfolioNamespace(_AsyncNamespace):
    async def position_ladder(
        self, *, months: int = 12, reporting_currency: str | None = None
    ) -> SdkResult[dict[str, Any]]:
        data, meta = await self._client.get_envelope(
            "portfolio/position-ladder",
            params=_clean_params({"months": months, "reporting_currency": reporting_currency}),
        )
        return SdkResult(data=dict(data), meta=meta)


class _AsyncOptimizationNamespace(_AsyncNamespace):
    async def storage_extrinsic(
        self,
        *,
        facility: dict[str, Any],
        periods: list[dict[str, Any]],
        curve_params: dict[str, Any] | None = None,
        lsmc_paths: int = 512,
        rolling_intrinsic_paths: int = 64,
        inventory_grid_points: int = 15,
        seed: int = 42,
        timeout: float = 30.0,
    ) -> SdkResult[StorageExtrinsicResultDTO]:
        payload: dict[str, Any] = {
            "facility": facility,
            "periods": periods,
            "lsmc_paths": lsmc_paths,
            "rolling_intrinsic_paths": rolling_intrinsic_paths,
            "inventory_grid_points": inventory_grid_points,
            "seed": seed,
            "decision_context": "SANDBOX_SCENARIO",
        }
        if curve_params is not None:
            payload["curve_params"] = curve_params
        data, meta = await self._client.post_envelope(
            "optimization/storage-extrinsic", payload, timeout=timeout
        )
        return SdkResult(data=StorageExtrinsicResultDTO.model_validate(data), meta=meta)

    async def submit_storage_extrinsic_run(
        self,
        *,
        facility: dict[str, Any],
        periods: list[dict[str, Any]],
        idempotency_key: str,
        curve_params: dict[str, Any] | None = None,
        lsmc_paths: int = 512,
        rolling_intrinsic_paths: int = 64,
        inventory_grid_points: int = 15,
        seed: int = 42,
        deadline_seconds: int = 60,
        timeout: float = 30.0,
    ) -> SdkResult[StorageExtrinsicRunDTO]:
        payload = _storage_extrinsic_payload(
            facility, periods, curve_params, lsmc_paths, rolling_intrinsic_paths,
            inventory_grid_points, seed,
        )
        payload["idempotency_key"] = idempotency_key
        payload["deadline_seconds"] = deadline_seconds
        data, meta = await self._client.post_envelope(
            "optimization/storage-extrinsic/runs", payload, timeout=timeout
        )
        return SdkResult(data=StorageExtrinsicRunDTO.model_validate(data), meta=meta)

    async def get_storage_extrinsic_run(self, run_id: str) -> SdkResult[StorageExtrinsicRunDTO]:
        data, meta = await self._client.get_envelope(
            f"optimization/storage-extrinsic/runs/{quote(run_id, safe='')}"
        )
        return SdkResult(data=StorageExtrinsicRunDTO.model_validate(data), meta=meta)


class _AsyncLngNamespace(_AsyncNamespace):
    async def optimize_fleet_milp(
        self,
        *,
        cargoes: list[dict[str, Any]],
        terminals: list[dict[str, Any]],
        voyage_options: list[dict[str, Any]],
        horizon_days: int = 30,
        max_anchorage_wait_days: int = 7,
        must_deliver_all: bool = True,
        eur_usd_fx: float = 1.08,
        timeout: float = 30.0,
    ) -> SdkResult[LngMilpResultDTO]:
        data, meta = await self._client.post_envelope(
            "lng/milp/optimize",
            {
                "cargoes": cargoes,
                "terminals": terminals,
                "voyage_options": voyage_options,
                "horizon_days": horizon_days,
                "max_anchorage_wait_days": max_anchorage_wait_days,
                "must_deliver_all": must_deliver_all,
                "eur_usd_fx": eur_usd_fx,
            },
            timeout=timeout,
        )
        return SdkResult(data=LngMilpResultDTO.model_validate(data), meta=meta)


class _AsyncFundamentalsNamespace(_AsyncNamespace):
    async def storage(self, *, region: str = "eu") -> SdkResult[dict[str, Any]]:
        data, meta = await self._client.get_envelope(
            "fundamentals/storage", params={"region": region}
        )
        return SdkResult(data=dict(data), meta=meta)

    async def flows(self) -> SdkResult[dict[str, Any]]:
        data, meta = await self._client.get_envelope("fundamentals/flows")
        return SdkResult(data=dict(data), meta=meta)


class _AsyncDatasetsNamespace(_AsyncNamespace):
    async def list(self) -> SdkResult[list[dict[str, Any]]]:
        data, meta = await self._client.get_envelope("research/datasets")
        return SdkResult(data=list(data), meta=meta)

    async def get(self, snapshot_id: str) -> SdkResult[dict[str, Any]]:
        data, meta = await self._client.get_envelope(f"research/datasets/{snapshot_id}")
        return SdkResult(data=dict(data), meta=meta)

    async def build(
        self,
        dataset_spec: dict[str, Any],
        *,
        snapshot_id: str | None = None,
        materialize: bool = True,
        background: bool = False,
        timeout: float = 120.0,
    ) -> SdkResult[dict[str, Any]]:
        payload: dict[str, Any] = {
            "dataset_spec": dataset_spec,
            "materialize": materialize,
            "background": background,
        }
        if snapshot_id is not None:
            payload["snapshot_id"] = snapshot_id
        data, meta = await self._client.post_envelope(
            "research/datasets", payload, timeout=timeout
        )
        return SdkResult(data=dict(data), meta=meta)

    async def download(
        self, snapshot_id: str, *, format: str = "csv", timeout: float = 60.0
    ) -> bytes:
        resp = await self._client.request(
            "GET",
            f"research/datasets/{snapshot_id}/download",
            params={"format": format},
            timeout=timeout,
        )
        resp.raise_for_status()
        return resp.content

    async def publish_external_forecasts(
        self,
        *,
        model_provider: str,
        model_version: str,
        points: Sequence[dict[str, Any]],
        source_system: str = "EXTERNAL_QUANT",
        dataset_snapshot_id: str | None = None,
        timeout: float = 30.0,
    ) -> SdkResult[dict[str, Any]]:
        payload: dict[str, Any] = {
            "model_provider": model_provider,
            "model_version": model_version,
            "source_system": source_system,
            "points": list(points),
        }
        if dataset_snapshot_id is not None:
            payload["dataset_snapshot_id"] = dataset_snapshot_id
        data, meta = await self._client.post_envelope(
            "research/forecasts/external", payload, timeout=timeout
        )
        return SdkResult(data=dict(data), meta=meta)

    async def list_external_forecasts(
        self,
        *,
        series_id: str | None = None,
        entity_id: str | None = None,
        model_provider: str | None = None,
        limit: int = 100,
    ) -> SdkResult[list[dict[str, Any]]]:
        params: dict[str, Any] = {"limit": limit}
        if series_id is not None:
            params["series_id"] = series_id
        if entity_id is not None:
            params["entity_id"] = entity_id
        if model_provider is not None:
            params["model_provider"] = model_provider
        data, meta = await self._client.get_envelope(
            "research/forecasts/external", params=params
        )
        return SdkResult(data=list(data), meta=meta)


class _AsyncSeriesNamespace(_AsyncNamespace):
    """Async strongly-typed time-series query API (``POST /api/v1/series/query``)."""

    async def query(
        self,
        *,
        dataset: str = "market",
        entity: str | None = None,
        from_utc: str | None = None,
        to_utc: str | None = None,
        as_of_utc: str | None = None,
        limit: int = 500,
        timeout: float = 30.0,
    ) -> SdkResult[dict[str, Any]]:
        payload: dict[str, Any] = {"dataset": dataset, "limit": limit}
        if entity is not None:
            payload["entity"] = entity
        if from_utc is not None:
            payload["from_utc"] = from_utc
        if to_utc is not None:
            payload["to_utc"] = to_utc
        if as_of_utc is not None:
            payload["as_of_utc"] = as_of_utc
        data, meta = await self._client.post_envelope("series/query", payload, timeout=timeout)
        return SdkResult(data=dict(data), meta=meta)


class AsyncNexusClient:
    """Pooled asynchronous Eurogas Nexus API client for high-concurrency ``asyncio`` workloads."""

    def __init__(
        self,
        base_url: str,
        *,
        api_token: str | None = None,
        principal: str | None = None,
        identity_bearer: str | None = None,
        timeout: float = 15.0,
        retry_policy: RetryPolicy | None = None,
        enable_etag_cache: bool = True,
        etag_cache_size: int = 512,
        fallback_to_env: bool = True,
        transport: httpx.AsyncBaseTransport | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = float(timeout)
        self.retry_policy = retry_policy if retry_policy is not None else DEFAULT_RETRY_POLICY
        self._base_headers = {
            **build_auth_headers(
                api_token=api_token,
                principal=principal,
                identity_bearer=identity_bearer,
                fallback_to_env=fallback_to_env,
            ),
            **(headers or {}),
        }
        self.etag_cache: EtagCache | None = (
            EtagCache(max_entries=etag_cache_size) if enable_etag_cache else None
        )
        self._http_client = httpx.AsyncClient(
            limits=httpx.Limits(max_keepalive_connections=20, max_connections=50),
            transport=transport,
            follow_redirects=False,
        )

        self.health = _AsyncHealthNamespace(self)
        self.market = _AsyncMarketNamespace(self)
        self.portfolio = _AsyncPortfolioNamespace(self)
        self.optimization = _AsyncOptimizationNamespace(self)
        self.lng = _AsyncLngNamespace(self)
        self.fundamentals = _AsyncFundamentalsNamespace(self)
        self.datasets = _AsyncDatasetsNamespace(self)
        self.series = _AsyncSeriesNamespace(self)

    async def aclose(self) -> None:
        await self._http_client.aclose()

    async def __aenter__(self) -> AsyncNexusClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: Any = None,
        timeout: float | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        merged = {**self._base_headers, **(headers or {})}
        kwargs: dict[str, Any] = {
            "headers": merged,
            "timeout": self.timeout if timeout is None else timeout,
            "retry_policy": self.retry_policy,
            "etag_cache": self.etag_cache,
        }
        if params is not None:
            kwargs["params"] = params
        if json is not None:
            kwargs["json"] = json
        return await async_send_with_client(
            self._http_client, method, api_url(self.base_url, path), **kwargs
        )

    async def get_envelope(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> tuple[Any, ResponseMeta]:
        resp = await self.request("GET", path, params=params, timeout=timeout)
        return parse_envelope(resp)

    async def post_envelope(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        timeout: float | None = None,
    ) -> tuple[Any, ResponseMeta]:
        resp = await self.request("POST", path, json=payload, timeout=timeout)
        return parse_envelope(resp)

    async def iter_pages(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        max_pages: int = 100,
        timeout: float | None = None,
    ) -> AsyncIterator[tuple[list[Any], ResponseMeta]]:
        query = dict(params or {})
        for _page in range(max_pages):
            data, meta = await self.get_envelope(path, params=query or None, timeout=timeout)
            yield list(data), meta
            continuation = (meta.model_extra or {}).get("continuation") or {}
            if not continuation.get("has_more") or not continuation.get("cursor"):
                return
            query = {**(params or {}), "cursor": continuation["cursor"]}
        raise SdkPageLimitError(
            f"more than {max_pages} pages; ask for a narrower from_utc/to_utc range"
        )
