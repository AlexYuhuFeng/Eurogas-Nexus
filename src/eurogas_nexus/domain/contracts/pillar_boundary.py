"""Quant / ETRM / Nexus architectural pillar boundary contracts.

This pure domain module defines the three-pillar boundary separating:

- ``ETRM``: the firm's external authoritative system of record for booked trades,
  confirmations, settlements, and physical nominations (``AGENTS.md`` Rule 8).
  Eurogas Nexus never submits orders and never amends, cancels or deletes an ETRM booking;
  it may book a trader-confirmed, already-executed trade through the ETRM's own import
  interface, pending the ETRM's validation.
- ``QUANT``: pure deterministic quantitative analytics and optimization engines
  (Eurogas Quant). Every module under :data:`PURE_QUANT_MODULES` must stay free
  of database, ORM, HTTP, and web-API imports (enforced by AST gate per
  ``AGENTS.md`` Rule 2).
- ``NEXUS``: operational desk shell, live data ingestion, valuation snapshot
  assembly, persistence, API presentation, and human-in-the-loop workflows.

All boundary payloads crossing between pillars are versioned, immutable, and
content-addressed via deterministic SHA-256 digests over canonical sorted JSON.
Pure domain module: no database, ORM, HTTP, or web-layer imports.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

Pillar = Literal["ETRM", "QUANT", "NEXUS"]

#: Allowed pillar identifiers for runtime validation.
VALID_PILLARS: frozenset[str] = frozenset({"ETRM", "QUANT", "NEXUS"})

#: Canonical versioned boundary contract identifiers.
ETRM_BOOKINGS_V1 = "etrm.bookings.v1"
ETRM_TICKET_V1 = "etrm.ticket.v1"
MARKET_VALUATION_SNAPSHOT_V1 = "market.valuation_snapshot.v1"
QUANT_PLAN_BUNDLE_V1 = "quant.plan_bundle.v1"


@dataclass(frozen=True, slots=True)
class BoundaryContract:
    """Versioned data contract crossing an architectural pillar boundary.

    Attributes:
        contract_id: Versioned contract identifier (e.g. ``quant.plan_bundle.v1``).
        producer: Pillar that emits the contract payload.
        consumer: Primary pillar that consumes the contract payload.
        direction: Human-readable flow direction across pillars.
        authoritative_owner: Pillar that owns the authoritative truth for this contract.
        description: Concise summary of contract semantics and guardrails.
        human_review_required: Whether a human trader/analyst must review before
            any downstream action; defaults to ``True`` (fail-closed per Rule 8).
    """

    contract_id: str
    producer: Pillar
    consumer: Pillar
    direction: str
    authoritative_owner: Pillar
    description: str
    human_review_required: bool = True

    def __post_init__(self) -> None:
        if not self.contract_id or not self.contract_id.strip():
            raise ValueError("contract_id must be a non-empty string")
        if not self.direction or not self.direction.strip():
            raise ValueError("direction must be a non-empty string")
        if not self.description or not self.description.strip():
            raise ValueError("description must be a non-empty string")
        for field_name, value in (
            ("producer", self.producer),
            ("consumer", self.consumer),
            ("authoritative_owner", self.authoritative_owner),
        ):
            if value not in VALID_PILLARS:
                raise ValueError(
                    f"{field_name} must be one of {sorted(VALID_PILLARS)}, got {value!r}"
                )

    def as_dict(self) -> dict[str, Any]:
        """Serialize the boundary contract metadata to a plain dictionary."""

        return {
            "contract_id": self.contract_id,
            "producer": self.producer,
            "consumer": self.consumer,
            "direction": self.direction,
            "authoritative_owner": self.authoritative_owner,
            "description": self.description,
            "human_review_required": self.human_review_required,
        }


#: The four canonical versioned boundary contracts across ETRM, NEXUS, and QUANT.
CANONICAL_BOUNDARY_CONTRACTS: tuple[BoundaryContract, ...] = (
    BoundaryContract(
        contract_id=ETRM_BOOKINGS_V1,
        producer="ETRM",
        consumer="NEXUS",
        direction="ETRM -> NEXUS/QUANT",
        authoritative_owner="ETRM",
        description=(
            "Authoritative booked trades synced read-only from the firm's ETRM "
            "system of record; ETRM bookings replace provisional Nexus copies and "
            "win on any discrepancy (AGENTS.md Rule 8)."
        ),
        human_review_required=False,
    ),
    BoundaryContract(
        contract_id=ETRM_TICKET_V1,
        producer="NEXUS",
        consumer="ETRM",
        direction="NEXUS -> ETRM",
        authoritative_owner="ETRM",
        description=(
            "Draft trade ticket pre-fill prepared for manual trader review and "
            "confirmation inside the firm's ETRM; Nexus never submits, edits, or "
            "deletes ETRM bookings (AGENTS.md Rule 8)."
        ),
        human_review_required=True,
    ),
    BoundaryContract(
        contract_id=MARKET_VALUATION_SNAPSHOT_V1,
        producer="NEXUS",
        consumer="QUANT",
        direction="NEXUS -> QUANT",
        authoritative_owner="NEXUS",
        description=(
            "Frozen, content-addressed market curve, FX, and mark snapshot "
            "assembled by Nexus and passed to Eurogas Quant for deterministic "
            "valuation and optimization."
        ),
        human_review_required=True,
    ),
    BoundaryContract(
        contract_id=QUANT_PLAN_BUNDLE_V1,
        producer="QUANT",
        consumer="NEXUS",
        direction="QUANT -> NEXUS",
        authoritative_owner="QUANT",
        description=(
            "Immutable optimization decision, attribution diff, and historical "
            "replay bundle emitted by Eurogas Quant for desk inspection and "
            "human review in Nexus (AGENTS.md Rule 8)."
        ),
        human_review_required=True,
    ),
)

_CONTRACTS_BY_ID: dict[str, BoundaryContract] = {
    contract.contract_id: contract for contract in CANONICAL_BOUNDARY_CONTRACTS
}


def get_boundary_contract(contract_id: str) -> BoundaryContract:
    """Look up a canonical boundary contract by its versioned identifier.

    Args:
        contract_id: Versioned contract identifier from
            :data:`CANONICAL_BOUNDARY_CONTRACTS`.

    Returns:
        The matching :class:`BoundaryContract`.

    Raises:
        KeyError: If ``contract_id`` is not a declared canonical contract.
    """

    try:
        return _CONTRACTS_BY_ID[contract_id]
    except KeyError as exc:
        raise KeyError(f"Unknown boundary contract: {contract_id!r}") from exc


#: Pure Eurogas Quant modules and packages that must remain strictly decoupled
#: from database, ORM, HTTP, web-API, and ETRM persistence layers.
#: Trailing slashes denote package directories expanded recursively by the
#: machine-checked AST import gate (AGENTS.md Rule 2).
PURE_QUANT_MODULES: tuple[str, ...] = (
    "src/eurogas_nexus/quant_sdk.py",
    "src/eurogas_nexus/optimization/",
    "src/eurogas_nexus/domain/lng/milp_optimizer.py",
    "src/eurogas_nexus/domain/lng/stochastic_diversion.py",
    "src/eurogas_nexus/domain/lng/quality_and_laytime.py",
    "src/eurogas_nexus/domain/risk/fundamental_stress.py",
    "src/eurogas_nexus/domain/risk/margin_stress.py",
    "src/eurogas_nexus/domain/risk/curve_var.py",
    "src/eurogas_nexus/domain/risk/capital_and_credit.py",
    "src/eurogas_nexus/domain/portfolio/pnl_explain.py",
    "src/eurogas_nexus/domain/market/intraday_balancing.py",
    "src/eurogas_nexus/domain/market/feed_integrity.py",
    "src/eurogas_nexus/domain/market/roll_and_fx_checks.py",
    "src/eurogas_nexus/domain/market/tso_microstructure.py",
)


def _normalize_for_json(value: Any) -> Any:
    """Recursively normalize nested mappings and sequences for canonical JSON."""

    if isinstance(value, Mapping):
        return {
            str(key): _normalize_for_json(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_normalize_for_json(item) for item in value]
    return value


def _canonical_sha256(payload: Mapping[str, Any]) -> str:
    """Compute a deterministic lowercase hex SHA-256 over canonical sorted JSON."""

    normalized = _normalize_for_json(payload)
    encoded = json.dumps(
        normalized,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class MarketValuationSnapshotV1:
    """Frozen NEXUS -> QUANT market curve, FX, and mark snapshot (``market.valuation_snapshot.v1``).

    Attributes:
        snapshot_id: Stable identifier for this valuation snapshot.
        as_of_utc: ISO-8601 UTC timestamp for which market inputs are frozen.
        base_currency: Reporting currency code (e.g. ``"EUR"``).
        curves: Hub/product forward curve levels keyed by hub and delivery label.
        fx_rates: Spot or forward FX conversion rates keyed by currency pair.
        marks: Additional frozen valuation marks (e.g. storage, basis, volatility).
        provenance: Non-sensitive source and entitlement summary metadata.
        manual_overrides: Names of any inputs entered manually (``AGENTS.md`` Rule 19).
        contract_id: Fixed contract identifier (``market.valuation_snapshot.v1``).
        human_review_required: Always ``True`` to preserve advisory review semantics.
    """

    snapshot_id: str
    as_of_utc: str
    base_currency: str = "EUR"
    curves: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    fx_rates: Mapping[str, float] = field(default_factory=dict)
    marks: Mapping[str, Any] = field(default_factory=dict)
    provenance: Mapping[str, Any] = field(default_factory=dict)
    manual_overrides: tuple[str, ...] = ()
    contract_id: str = MARKET_VALUATION_SNAPSHOT_V1
    human_review_required: bool = True

    def __post_init__(self) -> None:
        if not self.snapshot_id or not self.snapshot_id.strip():
            raise ValueError("snapshot_id must be a non-empty string")
        if not self.as_of_utc or not self.as_of_utc.strip():
            raise ValueError("as_of_utc must be a non-empty string")
        if not self.base_currency or not self.base_currency.strip():
            raise ValueError("base_currency must be a non-empty string")
        if self.contract_id != MARKET_VALUATION_SNAPSHOT_V1:
            raise ValueError(
                f"contract_id must be {MARKET_VALUATION_SNAPSHOT_V1!r}, got {self.contract_id!r}"
            )
        if self.human_review_required is not True:
            raise ValueError("human_review_required must remain True on boundary payloads")

    def _canonical_body(self) -> dict[str, Any]:
        return {
            "contract_id": self.contract_id,
            "human_review_required": True,
            "snapshot_id": self.snapshot_id,
            "as_of_utc": self.as_of_utc,
            "base_currency": self.base_currency,
            "curves": _normalize_for_json(self.curves),
            "fx_rates": _normalize_for_json(self.fx_rates),
            "marks": _normalize_for_json(self.marks),
            "provenance": _normalize_for_json(self.provenance),
            "manual_overrides": list(self.manual_overrides),
        }

    def content_digest(self) -> str:
        """Return the deterministic SHA-256 hex digest of this frozen snapshot."""

        return _canonical_sha256(self._canonical_body())

    def as_dict(self) -> dict[str, Any]:
        """Serialize the snapshot with ``contract_id``, ``human_review_required``, and digest."""

        body = self._canonical_body()
        body["content_digest"] = _canonical_sha256(body)
        return body


@dataclass(frozen=True, slots=True)
class QuantPlanBundleV1:
    """Immutable QUANT -> NEXUS decision, diff, and replay bundle (``quant.plan_bundle.v1``).

    Attributes:
        bundle_id: Stable identifier for this decision bundle.
        valuation_snapshot_id: Identifier of the input :class:`MarketValuationSnapshotV1`.
        valuation_snapshot_digest: SHA-256 digest of the input valuation snapshot.
        solver_engine: Identifier and version of the deterministic Quant engine.
        generated_at_utc: ISO-8601 UTC timestamp when the bundle was assembled.
        decision_summary: Headline economic metrics and feasibility summary.
        actions: Ordered advisory physical/commercial actions proposed by Quant.
        diff_summary: Optional plan-to-plan attribution diff payload.
        replay_summary: Optional realized-vs-modeled historical replay payload.
        warnings: Explicit solver, infeasibility, or input-assumption warnings.
        contract_id: Fixed contract identifier (``quant.plan_bundle.v1``).
        human_review_required: Always ``True`` (``AGENTS.md`` Rule 8).
    """

    bundle_id: str
    valuation_snapshot_id: str
    valuation_snapshot_digest: str
    solver_engine: str
    generated_at_utc: str
    decision_summary: Mapping[str, Any] = field(default_factory=dict)
    actions: tuple[Mapping[str, Any], ...] = ()
    diff_summary: Mapping[str, Any] | None = None
    replay_summary: Mapping[str, Any] | None = None
    warnings: tuple[str, ...] = ()
    contract_id: str = QUANT_PLAN_BUNDLE_V1
    human_review_required: bool = True

    def __post_init__(self) -> None:
        for field_name, value in (
            ("bundle_id", self.bundle_id),
            ("valuation_snapshot_id", self.valuation_snapshot_id),
            ("valuation_snapshot_digest", self.valuation_snapshot_digest),
            ("solver_engine", self.solver_engine),
            ("generated_at_utc", self.generated_at_utc),
        ):
            if not value or not value.strip():
                raise ValueError(f"{field_name} must be a non-empty string")
        if self.contract_id != QUANT_PLAN_BUNDLE_V1:
            raise ValueError(
                f"contract_id must be {QUANT_PLAN_BUNDLE_V1!r}, got {self.contract_id!r}"
            )
        if self.human_review_required is not True:
            raise ValueError("human_review_required must remain True (AGENTS.md Rule 8)")

    def _canonical_body(self) -> dict[str, Any]:
        return {
            "contract_id": self.contract_id,
            "human_review_required": True,
            "bundle_id": self.bundle_id,
            "valuation_snapshot_id": self.valuation_snapshot_id,
            "valuation_snapshot_digest": self.valuation_snapshot_digest,
            "solver_engine": self.solver_engine,
            "generated_at_utc": self.generated_at_utc,
            "decision_summary": _normalize_for_json(self.decision_summary),
            "actions": [_normalize_for_json(action) for action in self.actions],
            "diff_summary": (
                None if self.diff_summary is None else _normalize_for_json(self.diff_summary)
            ),
            "replay_summary": (
                None if self.replay_summary is None else _normalize_for_json(self.replay_summary)
            ),
            "warnings": list(self.warnings),
        }

    def content_digest(self) -> str:
        """Return the deterministic SHA-256 hex digest of this immutable bundle."""

        return _canonical_sha256(self._canonical_body())

    def as_dict(self) -> dict[str, Any]:
        """Serialize the bundle with ``contract_id``, ``human_review_required``, and digest."""

        body = self._canonical_body()
        body["content_digest"] = _canonical_sha256(body)
        return body


def _normalize_module_path(module_path: str) -> str:
    """Normalize a repository path or dotted import path to ``src/eurogas_nexus/...``."""

    raw = module_path.strip().replace("\\", "/")
    if not raw:
        raise ValueError("module_path must be a non-empty path under src/eurogas_nexus/")

    while raw.startswith("./"):
        raw = raw[2:]

    if "/" not in raw and raw.startswith("eurogas_nexus."):
        raw = "src/" + raw.replace(".", "/") + ".py"
    elif raw == "eurogas_nexus":
        raw = "src/eurogas_nexus/"
    elif "/src/eurogas_nexus/" in raw:
        raw = raw[raw.index("/src/eurogas_nexus/") + 1 :]
    elif raw.startswith("eurogas_nexus/"):
        raw = "src/" + raw

    if raw != "src/eurogas_nexus" and not raw.startswith("src/eurogas_nexus/"):
        raise ValueError(
            "module_path must reside under 'src/eurogas_nexus/' "
            f"(ETRM is an external authoritative system of record per AGENTS.md Rule 8); "
            f"got {module_path!r}"
        )

    return raw


def classify_module_pillar(module_path: str) -> Pillar:
    """Classify an in-repository module path between ``QUANT`` and ``NEXUS``.

    ``ETRM`` is intentionally never assigned to an in-repository module because
    the ETRM is the firm's external authoritative system of record for booked
    trades, confirmations, nominations, and settlements (``AGENTS.md`` Rule 8).

    Args:
        module_path: Repo-relative path (``src/eurogas_nexus/...``), absolute path
            containing ``/src/eurogas_nexus/``, or dotted module name
            (``eurogas_nexus....``).

    Returns:
        ``"QUANT"`` if ``module_path`` belongs to :data:`PURE_QUANT_MODULES`,
        otherwise ``"NEXUS"``.

    Raises:
        ValueError: If ``module_path`` is empty or outside ``src/eurogas_nexus/``.
    """

    normalized = _normalize_module_path(module_path)
    for entry in PURE_QUANT_MODULES:
        if entry.endswith("/"):
            prefix = entry.rstrip("/")
            if normalized == prefix or normalized.startswith(entry):
                return "QUANT"
        elif normalized == entry or f"{normalized}.py" == entry:
            return "QUANT"
    return "NEXUS"
