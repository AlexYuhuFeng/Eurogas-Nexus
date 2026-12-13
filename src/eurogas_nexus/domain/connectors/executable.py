"""Typed extension & plugin contracts for EurogasNexus Core (3-repo modular architecture).

EurogasNexus Core serves as the European gas fundamentals, physical asset optimization,
risk, and bi-temporal data platform. External workloads plug in through three clean,
versioned contracts rather than tightly coupling heavy ML or ETRM lifecycles into Core:

1. :class:`ExecutableConnector` — runnable data-source plugins discovered via the
   ``eurogas_nexus.connectors`` entry-point group (Kpler, ICE, EEX, Gassco, etc.).
2. :class:`PortfolioSyncAdapter` — loosely-coupled ETRM integration contract implemented
   by ``EurogasETRM`` or a thin Enuit ENTRADE / Endur / Allegro adapter (inbound trade &
   position sync + stateless Pre-fill hand-off).
3. :class:`ExternalForecastPoint` / :class:`ExternalForecastBatch` — probabilistic
   forecast ingestion contract (``P10``/``P50``/``P90`` + scoring metadata) published by
   ``EurogasQuant`` or customer quant notebooks back into Core.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from eurogas_nexus.domain.connectors.manifest import ConnectorManifest


@dataclass(frozen=True)
class RawBatch:
    """One fetched batch from an :class:`ExecutableConnector`."""

    source_id: str
    records: tuple[Mapping[str, Any], ...]
    next_cursor: str | None = None
    fetched_at_utc: datetime | None = None
    content_sha256: str | None = None


@runtime_checkable
class ExecutableConnector(Protocol):
    """Runnable data-source plugin contract for scheduled ingestion."""

    manifest: ConnectorManifest

    def fetch_batch(
        self,
        *,
        cursor: str | None = None,
        since_utc: datetime | None = None,
        until_utc: datetime | None = None,
    ) -> RawBatch:
        """Fetch raw source records bounded by cursor or time window."""

    def normalize(self, batch: RawBatch) -> Sequence[Mapping[str, Any]]:
        """Map raw vendor records into canonical EurogasNexus observation rows."""

    def health_check(self) -> Mapping[str, Any]:
        """Return lightweight readiness & credential diagnostics without mutating state."""


@dataclass(frozen=True)
class PrefillHandoffReceipt:
    """Acknowledgement returned by an ETRM / Enuit ENTRADE adapter after receiving a pre-fill."""

    system_name: str
    idempotency_key: str
    status: str  # "accepted" | "booked" | "rejected"
    external_trade_id: str | None = None
    detail: str = ""


@runtime_checkable
class PortfolioSyncAdapter(Protocol):
    """Standard ETRM / Enuit ENTRADE integration bridge contract."""

    system_name: str

    def pull_trades(
        self,
        *,
        since_cursor: str | None = None,
    ) -> tuple[Sequence[Mapping[str, Any]], str | None]:
        """Pull canonical ETRM trades since ``since_cursor`` and return ``(rows, next_cursor)``."""

    def pull_positions(self, *, as_of_utc: datetime) -> Sequence[Mapping[str, Any]]:
        """Pull official EOD/intraday ETRM positions for reconciliation against Core."""

    def submit_prefill_handoff(
        self, handoff_pack: Mapping[str, Any]
    ) -> PrefillHandoffReceipt:
        """Submit a signed stateless Pre-fill trade proposal to the external ETRM."""


@dataclass(frozen=True)
class ExternalForecastPoint:
    """One probabilistic forecast point pushed from ``EurogasQuant`` or a quant workbench."""

    series_id: str
    entity_id: str
    forecast_issued_at: datetime
    forecast_valid_start: datetime
    forecast_valid_end: datetime
    horizon: str
    p50: float
    unit: str
    p10: float | None = None
    p90: float | None = None
    provenance: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ExternalForecastBatch:
    """Versioned forecast batch published into Core's ``forecast_observations`` table."""

    model_provider: str
    model_version: str
    source_system: str = "EXTERNAL_QUANT"
    dataset_snapshot_id: str | None = None
    points: tuple[ExternalForecastPoint, ...] = ()
