"""REMIT II tamper-evident Decision Evidence Pack builder and verifier.

Binds an immutable Eurogas Quant decision bundle (:class:`QuantPlanBundleV1`),
its frozen market valuation snapshot (:class:`MarketValuationSnapshotV1`),
relevant REMIT inside-information/outage identifiers, and mandatory human
reviewer sign-off (``AGENTS.md`` Rule 8) into a single SHA-256 content-addressed
manifest suitable for regulatory audit trails.

No database, HTTP, or execution calls.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from eurogas_nexus.domain.contracts.pillar_boundary import (
    MarketValuationSnapshotV1,
    QuantPlanBundleV1,
)

#: Versioned schema identifier for REMIT II decision evidence packs.
DECISION_EVIDENCE_PACK_SCHEMA = "remit2.decision_evidence_pack.v1"

_REQUIRED_MANIFEST_KEYS: tuple[str, ...] = (
    "schema_version",
    "pack_id",
    "plan_bundle_id",
    "plan_bundle_digest",
    "valuation_snapshot_id",
    "valuation_snapshot_digest",
    "remit_outage_ids",
    "reviewed_by",
    "created_at_utc",
    "rationale",
    "human_review_required",
)


def _format_utc(value: datetime) -> str:
    """Normalize a ``datetime`` into an aware UTC ISO-8601 string."""

    if not isinstance(value, datetime):
        raise TypeError(f"created_at_utc must be a datetime, got {type(value).__name__}")
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _compute_manifest_digest(manifest_body: Mapping[str, Any]) -> str:
    """Compute a deterministic lowercase hex SHA-256 over canonical sorted JSON."""

    encoded = json.dumps(
        dict(manifest_body),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class DecisionEvidencePack:
    """Tamper-evident REMIT II decision audit manifest.

    Attributes:
        pack_id: Stable identifier for this evidence pack.
        schema_version: Versioned evidence pack schema identifier.
        plan_bundle_id: Identifier of the bound :class:`QuantPlanBundleV1`.
        plan_bundle_digest: SHA-256 digest of the bound Quant plan bundle.
        valuation_snapshot_id: Identifier of the bound :class:`MarketValuationSnapshotV1`.
        valuation_snapshot_digest: SHA-256 digest of the bound market valuation snapshot.
        remit_outage_ids: Canonical sorted tuple of REMIT outage/UMM message IDs in scope.
        reviewed_by: Non-empty identity of the human reviewer (``AGENTS.md`` Rule 8).
        created_at_utc: Aware UTC ISO-8601 timestamp when the evidence pack was sealed.
        rationale: Optional desk rationale documenting the decision context.
        manifest_digest: Tamper-evident SHA-256 digest binding all manifest fields.
        human_review_required: Always ``True`` (``AGENTS.md`` Rule 8).
    """

    pack_id: str
    schema_version: str
    plan_bundle_id: str
    plan_bundle_digest: str
    valuation_snapshot_id: str
    valuation_snapshot_digest: str
    remit_outage_ids: tuple[str, ...]
    reviewed_by: str
    created_at_utc: str
    rationale: str
    manifest_digest: str
    human_review_required: bool = True

    def as_dict(self) -> dict[str, Any]:
        """Serialize the evidence pack to a JSON-ready dictionary including ``manifest_digest``."""

        return {
            "schema_version": self.schema_version,
            "pack_id": self.pack_id,
            "plan_bundle_id": self.plan_bundle_id,
            "plan_bundle_digest": self.plan_bundle_digest,
            "valuation_snapshot_id": self.valuation_snapshot_id,
            "valuation_snapshot_digest": self.valuation_snapshot_digest,
            "remit_outage_ids": list(self.remit_outage_ids),
            "reviewed_by": self.reviewed_by,
            "created_at_utc": self.created_at_utc,
            "rationale": self.rationale,
            "human_review_required": True,
            "manifest_digest": self.manifest_digest,
        }


def build_decision_evidence_pack(
    *,
    pack_id: str,
    plan_bundle: QuantPlanBundleV1,
    valuation_snapshot: MarketValuationSnapshotV1,
    remit_outage_ids: Sequence[str],
    reviewed_by: str,
    created_at_utc: datetime,
    rationale: str = "",
) -> DecisionEvidencePack:
    """Seal a tamper-evident REMIT II decision evidence pack.

    Args:
        pack_id: Stable non-empty identifier for the evidence pack.
        plan_bundle: Immutable :class:`QuantPlanBundleV1` produced by Eurogas Quant.
        valuation_snapshot: Frozen :class:`MarketValuationSnapshotV1` used to generate
            ``plan_bundle``.
        remit_outage_ids: Sequence of REMIT outage/UMM identifiers considered in the
            decision (normalized to sorted unique non-empty strings).
        reviewed_by: Explicit non-empty human reviewer identifier (required by
            ``AGENTS.md`` Rule 8).
        created_at_utc: Timestamp when the evidence pack is sealed.
        rationale: Optional free-text rationale captured alongside the review.

    Returns:
        Sealed :class:`DecisionEvidencePack` carrying its SHA-256 ``manifest_digest``.

    Raises:
        ValueError: If ``pack_id`` or ``reviewed_by`` is empty, or if ``plan_bundle``
            does not match ``valuation_snapshot``'s ID and SHA-256 digest.
    """

    clean_pack_id = pack_id.strip()
    if not clean_pack_id:
        raise ValueError("pack_id must be a non-empty string")

    clean_reviewer = reviewed_by.strip()
    if not clean_reviewer:
        raise ValueError("reviewed_by must be a non-empty human reviewer id (AGENTS.md Rule 8)")

    snapshot_digest = valuation_snapshot.content_digest()
    if plan_bundle.valuation_snapshot_id != valuation_snapshot.snapshot_id:
        raise ValueError(
            "plan_bundle.valuation_snapshot_id does not match valuation_snapshot.snapshot_id "
            f"({plan_bundle.valuation_snapshot_id!r} != {valuation_snapshot.snapshot_id!r})"
        )
    if plan_bundle.valuation_snapshot_digest != snapshot_digest:
        raise ValueError(
            "plan_bundle.valuation_snapshot_digest does not match "
            "valuation_snapshot.content_digest()"
        )

    normalized_outages = tuple(
        sorted({outage_id.strip() for outage_id in remit_outage_ids if outage_id.strip()})
    )
    plan_digest = plan_bundle.content_digest()
    created_iso = _format_utc(created_at_utc)
    clean_rationale = rationale.strip()

    manifest_body: dict[str, Any] = {
        "schema_version": DECISION_EVIDENCE_PACK_SCHEMA,
        "pack_id": clean_pack_id,
        "plan_bundle_id": plan_bundle.bundle_id,
        "plan_bundle_digest": plan_digest,
        "valuation_snapshot_id": valuation_snapshot.snapshot_id,
        "valuation_snapshot_digest": snapshot_digest,
        "remit_outage_ids": list(normalized_outages),
        "reviewed_by": clean_reviewer,
        "created_at_utc": created_iso,
        "rationale": clean_rationale,
        "human_review_required": True,
    }
    manifest_digest = _compute_manifest_digest(manifest_body)

    return DecisionEvidencePack(
        pack_id=clean_pack_id,
        schema_version=DECISION_EVIDENCE_PACK_SCHEMA,
        plan_bundle_id=plan_bundle.bundle_id,
        plan_bundle_digest=plan_digest,
        valuation_snapshot_id=valuation_snapshot.snapshot_id,
        valuation_snapshot_digest=snapshot_digest,
        remit_outage_ids=normalized_outages,
        reviewed_by=clean_reviewer,
        created_at_utc=created_iso,
        rationale=clean_rationale,
        manifest_digest=manifest_digest,
        human_review_required=True,
    )


def verify_decision_evidence_pack(pack_dict: Mapping[str, Any]) -> bool:
    """Verify that a serialized REMIT II decision evidence pack has not been tampered with.

    Recomputes the canonical SHA-256 digest over the manifest fields and compares
    it in constant time against ``pack_dict["manifest_digest"]``. Also fails closed
    if required fields are missing, ``reviewed_by`` is empty, or
    ``human_review_required`` is not strictly ``True``.

    Args:
        pack_dict: Mapping produced by :meth:`DecisionEvidencePack.as_dict` or loaded
            from audit storage.

    Returns:
        ``True`` if and only if the pack is structurally valid and untampered.
    """

    if not isinstance(pack_dict, Mapping):
        return False

    claimed_digest = pack_dict.get("manifest_digest")
    if not isinstance(claimed_digest, str) or len(claimed_digest) != 64:
        return False

    for key in _REQUIRED_MANIFEST_KEYS:
        if key not in pack_dict:
            return False

    if pack_dict.get("human_review_required") is not True:
        return False

    reviewer = pack_dict.get("reviewed_by")
    if not isinstance(reviewer, str) or not reviewer.strip():
        return False

    outages = pack_dict.get("remit_outage_ids")
    if not isinstance(outages, (list, tuple)) or not all(isinstance(item, str) for item in outages):
        return False

    manifest_body = {
        key: list(pack_dict[key]) if key == "remit_outage_ids" else pack_dict[key]
        for key in _REQUIRED_MANIFEST_KEYS
    }
    try:
        expected_digest = _compute_manifest_digest(manifest_body)
    except (TypeError, ValueError):
        return False

    return hmac.compare_digest(expected_digest, claimed_digest)
