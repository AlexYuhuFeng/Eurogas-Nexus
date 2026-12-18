"""Machine-checked contract tests for the Quant / ETRM / Nexus pillar boundary.

Enforces ``AGENTS.md`` Rule 2 (machine-checked architecture gates) and Rule 8
(ETRM authoritative ownership; human review required on draft tickets and
advisory Quant decision bundles).
"""

from __future__ import annotations

import ast
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from eurogas_nexus.domain.contracts.pillar_boundary import (
    CANONICAL_BOUNDARY_CONTRACTS,
    ETRM_BOOKINGS_V1,
    ETRM_TICKET_V1,
    MARKET_VALUATION_SNAPSHOT_V1,
    PURE_QUANT_MODULES,
    QUANT_PLAN_BUNDLE_V1,
    BoundaryContract,
    MarketValuationSnapshotV1,
    QuantPlanBundleV1,
    classify_module_pillar,
    get_boundary_contract,
)

ROOT = Path(__file__).resolve().parents[2]

#: Modules forbidden inside pure Eurogas Quant code (AGENTS.md Rule 2).
FORBIDDEN_QUANT_IMPORT_PREFIXES: tuple[str, ...] = (
    "eurogas_nexus.db",
    "sqlalchemy",
    "fastapi",
    "starlette",
    "eurogas_nexus.api",
)


def _expand_pure_quant_files() -> list[Path]:
    """Expand ``PURE_QUANT_MODULES`` entries (files and directories) to concrete ``.py`` files."""

    files: list[Path] = []
    seen: set[Path] = set()
    for entry in PURE_QUANT_MODULES:
        target = ROOT / entry
        assert target.exists(), (
            f"PURE_QUANT_MODULES entry does not exist on disk: {entry!r} "
            "(AGENTS.md Rule 2: pillar boundary registry must stay aligned with the tree)."
        )
        if target.is_dir():
            expanded = sorted(target.rglob("*.py"))
            assert expanded, f"PURE_QUANT_MODULES directory contains no .py files: {entry!r}"
            for path in expanded:
                if path not in seen:
                    seen.add(path)
                    files.append(path)
        else:
            assert target.suffix == ".py", f"Expected .py file in PURE_QUANT_MODULES: {entry!r}"
            if target not in seen:
                seen.add(target)
                files.append(target)
    return files


def _matches_forbidden(module_name: str, prefixes: tuple[str, ...]) -> str | None:
    """Return the matched forbidden prefix if ``module_name`` violates any prefix."""

    for prefix in prefixes:
        if module_name == prefix or module_name.startswith(f"{prefix}."):
            return prefix
    return None


def _collect_forbidden_imports(path: Path, prefixes: tuple[str, ...]) -> list[str]:
    """Inspect all ``ast.Import`` and ``ast.ImportFrom`` nodes in ``path``."""

    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    rel = path.relative_to(ROOT).as_posix()
    violations: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                matched = _matches_forbidden(alias.name, prefixes)
                if matched is not None:
                    violations.append(
                        f"{rel}:{node.lineno}: forbidden `import {alias.name}` (blocked: {matched})"
                    )
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            matched = _matches_forbidden(mod, prefixes)
            if matched is not None:
                violations.append(
                    f"{rel}:{node.lineno}: forbidden `from {mod} import ...` (blocked: {matched})"
                )
                continue
            # Also catch `from eurogas_nexus import db` or `from eurogas_nexus import api`.
            if mod:
                for alias in node.names:
                    candidate = f"{mod}.{alias.name}"
                    matched_alias = _matches_forbidden(candidate, prefixes)
                    if matched_alias is not None:
                        violations.append(
                            f"{rel}:{node.lineno}: forbidden `from {mod} import {alias.name}` "
                            f"(blocked: {matched_alias})"
                        )
    return violations


def test_pure_quant_modules_ast_import_gate() -> None:
    """AGENTS.md Rule 2: pure Eurogas Quant modules must never import DB, ORM, or web layers."""

    quant_files = _expand_pure_quant_files()
    assert len(quant_files) >= 5

    violations: list[str] = []
    for path in quant_files:
        violations.extend(_collect_forbidden_imports(path, FORBIDDEN_QUANT_IMPORT_PREFIXES))

    assert violations == [], (
        "Pure Eurogas Quant pillar boundary violated (AGENTS.md Rule 2). "
        "Modules in PURE_QUANT_MODULES must stay free of DB/ORM/HTTP/API imports:\n"
        + "\n".join(violations)
    )


def test_pillar_boundary_module_itself_is_pure_domain() -> None:
    """The pillar boundary module itself must carry zero DB, ORM, HTTP, or API imports."""

    boundary_file = ROOT / "src" / "eurogas_nexus" / "domain" / "contracts" / "pillar_boundary.py"
    extra_forbidden = FORBIDDEN_QUANT_IMPORT_PREFIXES + ("httpx", "urllib", "requests")
    violations = _collect_forbidden_imports(boundary_file, extra_forbidden)
    assert violations == [], (
        "pillar_boundary.py must remain a pure domain module with zero DB/HTTP/API imports:\n"
        + "\n".join(violations)
    )


def test_canonical_boundary_contracts_uniqueness_and_rule8_invariants() -> None:
    """Canonical boundary contracts are unique and enforce AGENTS.md Rule 8 ownership & review."""

    contract_ids = [contract.contract_id for contract in CANONICAL_BOUNDARY_CONTRACTS]
    assert len(contract_ids) == len(set(contract_ids)), "Duplicate contract_id found"
    assert set(contract_ids) == {
        ETRM_BOOKINGS_V1,
        ETRM_TICKET_V1,
        MARKET_VALUATION_SNAPSHOT_V1,
        QUANT_PLAN_BUNDLE_V1,
    }

    bookings = get_boundary_contract(ETRM_BOOKINGS_V1)
    assert bookings.producer == "ETRM"
    assert bookings.authoritative_owner == "ETRM"
    assert "ETRM" in bookings.direction and "QUANT" in bookings.direction

    ticket = get_boundary_contract(ETRM_TICKET_V1)
    assert ticket.producer == "NEXUS"
    assert ticket.consumer == "ETRM"
    assert ticket.authoritative_owner == "ETRM"
    assert ticket.human_review_required is True

    snapshot = get_boundary_contract(MARKET_VALUATION_SNAPSHOT_V1)
    assert snapshot.producer == "NEXUS"
    assert snapshot.consumer == "QUANT"
    assert snapshot.authoritative_owner == "NEXUS"

    plan_bundle = get_boundary_contract(QUANT_PLAN_BUNDLE_V1)
    assert plan_bundle.producer == "QUANT"
    assert plan_bundle.consumer == "NEXUS"
    assert plan_bundle.authoritative_owner == "QUANT"
    assert plan_bundle.human_review_required is True

    assert ticket.as_dict()["contract_id"] == ETRM_TICKET_V1
    assert ticket.as_dict()["human_review_required"] is True

    with pytest.raises(KeyError):
        get_boundary_contract("nonexistent.contract.v99")


def test_boundary_contract_validation() -> None:
    """BoundaryContract rejects empty metadata or unknown pillar identifiers."""

    with pytest.raises(ValueError, match="contract_id"):
        BoundaryContract(
            contract_id="  ",
            producer="NEXUS",
            consumer="QUANT",
            direction="NEXUS -> QUANT",
            authoritative_owner="NEXUS",
            description="Invalid empty contract_id",
        )

    with pytest.raises(ValueError, match="producer"):
        BoundaryContract(
            contract_id="bad.v1",
            producer="UNKNOWN",  # type: ignore[arg-type]
            consumer="QUANT",
            direction="UNKNOWN -> QUANT",
            authoritative_owner="QUANT",
            description="Invalid producer pillar",
        )


def test_market_valuation_snapshot_v1_digest_stability_and_perturbation() -> None:
    """MarketValuationSnapshotV1 digest is key-order invariant and perturbation-sensitive."""

    snap_a = MarketValuationSnapshotV1(
        snapshot_id="snap-2026-12-15-001",
        as_of_utc="2026-12-15T16:00:00Z",
        base_currency="EUR",
        curves={
            "TTF": {"2026-12-16": 34.50, "2027-01": 35.10},
            "NBP": {"2026-12-16": 86.25, "2027-01": 87.80},
        },
        fx_rates={"GBP/EUR": 1.185, "USD/EUR": 0.925},
        marks={"storage_carry": {"hub": "TTF", "spread": 1.45}},
        provenance={"settlement": "public_exchange", "tier": "firm_mark"},
        manual_overrides=("fx:USD/EUR",),
    )

    # Identical logical payload constructed with reversed dictionary insertion order everywhere.
    snap_b = MarketValuationSnapshotV1(
        snapshot_id="snap-2026-12-15-001",
        as_of_utc="2026-12-15T16:00:00Z",
        base_currency="EUR",
        curves={
            "NBP": {"2027-01": 87.80, "2026-12-16": 86.25},
            "TTF": {"2027-01": 35.10, "2026-12-16": 34.50},
        },
        fx_rates={"USD/EUR": 0.925, "GBP/EUR": 1.185},
        marks={"storage_carry": {"spread": 1.45, "hub": "TTF"}},
        provenance={"tier": "firm_mark", "settlement": "public_exchange"},
        manual_overrides=("fx:USD/EUR",),
    )

    digest_a = snap_a.content_digest()
    digest_b = snap_b.content_digest()
    assert len(digest_a) == 64
    assert digest_a == digest_b

    payload = snap_a.as_dict()
    assert payload["contract_id"] == MARKET_VALUATION_SNAPSHOT_V1
    assert payload["human_review_required"] is True
    assert payload["content_digest"] == digest_a

    # Any perturbation must change the digest.
    snap_perturbed = MarketValuationSnapshotV1(
        snapshot_id="snap-2026-12-15-001",
        as_of_utc="2026-12-15T16:00:00Z",
        base_currency="EUR",
        curves={
            "TTF": {"2026-12-16": 34.51, "2027-01": 35.10},
            "NBP": {"2026-12-16": 86.25, "2027-01": 87.80},
        },
        fx_rates={"GBP/EUR": 1.185, "USD/EUR": 0.925},
        marks={"storage_carry": {"hub": "TTF", "spread": 1.45}},
        provenance={"settlement": "public_exchange", "tier": "firm_mark"},
        manual_overrides=("fx:USD/EUR",),
    )
    assert snap_perturbed.content_digest() != digest_a

    with pytest.raises(FrozenInstanceError):
        snap_a.base_currency = "GBP"  # type: ignore[misc]

    with pytest.raises(ValueError, match="human_review_required"):
        MarketValuationSnapshotV1(
            snapshot_id="snap-bad",
            as_of_utc="2026-12-15T16:00:00Z",
            human_review_required=False,
        )


def test_quant_plan_bundle_v1_digest_stability_and_perturbation() -> None:
    """QuantPlanBundleV1 SHA-256 digest is deterministic and always enforces Rule 8 metadata."""

    snap = MarketValuationSnapshotV1(
        snapshot_id="snap-2026-12-15-002",
        as_of_utc="2026-12-15T16:05:00Z",
        curves={"TTF": {"2026-12-16": 34.50}},
    )
    snap_digest = snap.content_digest()

    bundle_a = QuantPlanBundleV1(
        bundle_id="plan-2026-12-15-001",
        valuation_snapshot_id=snap.snapshot_id,
        valuation_snapshot_digest=snap_digest,
        solver_engine="highs-milp-1.8",
        generated_at_utc="2026-12-15T16:05:02Z",
        decision_summary={"objective_eur": 125400.50, "feasible": True},
        actions=(
            {"hub": "TTF", "side": "sell", "mwh_per_day": 12000.0},
            {"hub": "THE", "side": "buy", "mwh_per_day": 12000.0},
        ),
        diff_summary={"price_delta": 1400.0, "physical_delta": -200.0},
        replay_summary={"capture_ratio": 0.94, "hindsight_regret": 3100.0},
        warnings=("indicative_curve_point",),
    )

    bundle_b = QuantPlanBundleV1(
        bundle_id="plan-2026-12-15-001",
        valuation_snapshot_id=snap.snapshot_id,
        valuation_snapshot_digest=snap_digest,
        solver_engine="highs-milp-1.8",
        generated_at_utc="2026-12-15T16:05:02Z",
        decision_summary={"feasible": True, "objective_eur": 125400.50},
        actions=(
            {"mwh_per_day": 12000.0, "side": "sell", "hub": "TTF"},
            {"mwh_per_day": 12000.0, "hub": "THE", "side": "buy"},
        ),
        diff_summary={"physical_delta": -200.0, "price_delta": 1400.0},
        replay_summary={"hindsight_regret": 3100.0, "capture_ratio": 0.94},
        warnings=("indicative_curve_point",),
    )

    digest_a = bundle_a.content_digest()
    assert len(digest_a) == 64
    assert digest_a == bundle_b.content_digest()

    payload = bundle_a.as_dict()
    assert payload["contract_id"] == QUANT_PLAN_BUNDLE_V1
    assert payload["human_review_required"] is True
    assert payload["content_digest"] == digest_a

    # Perturbing even a single action quantity changes the bundle digest.
    bundle_perturbed = QuantPlanBundleV1(
        bundle_id="plan-2026-12-15-001",
        valuation_snapshot_id=snap.snapshot_id,
        valuation_snapshot_digest=snap_digest,
        solver_engine="highs-milp-1.8",
        generated_at_utc="2026-12-15T16:05:02Z",
        decision_summary={"objective_eur": 125400.50, "feasible": True},
        actions=(
            {"hub": "TTF", "side": "sell", "mwh_per_day": 12001.0},
            {"hub": "THE", "side": "buy", "mwh_per_day": 12000.0},
        ),
        diff_summary={"price_delta": 1400.0, "physical_delta": -200.0},
        replay_summary={"capture_ratio": 0.94, "hindsight_regret": 3100.0},
        warnings=("indicative_curve_point",),
    )
    assert bundle_perturbed.content_digest() != digest_a

    with pytest.raises(FrozenInstanceError):
        bundle_a.solver_engine = "other"  # type: ignore[misc]

    with pytest.raises(ValueError, match="human_review_required"):
        QuantPlanBundleV1(
            bundle_id="plan-bad",
            valuation_snapshot_id=snap.snapshot_id,
            valuation_snapshot_digest=snap_digest,
            solver_engine="highs-milp-1.8",
            generated_at_utc="2026-12-15T16:05:02Z",
            human_review_required=False,
        )


def test_classify_module_pillar() -> None:
    """classify_module_pillar cleanly separates QUANT vs NEXUS and rejects external paths."""

    for quant_file in _expand_pure_quant_files():
        rel = quant_file.relative_to(ROOT).as_posix()
        assert classify_module_pillar(rel) == "QUANT", f"Expected QUANT for {rel}"

    # Dotted module notation and absolute paths are supported cleanly.
    assert classify_module_pillar("eurogas_nexus.domain.market.feed_integrity") == "QUANT"
    assert classify_module_pillar("eurogas_nexus.domain.market.tso_microstructure") == "QUANT"
    assert (
        classify_module_pillar(str(ROOT / "src/eurogas_nexus/domain/market/roll_and_fx_checks.py"))
        == "QUANT"
    )

    # Nexus operational, DB, API, ingestion, and contract modules classify as NEXUS.
    for nexus_path in (
        "src/eurogas_nexus/domain/contracts/pillar_boundary.py",
        "src/eurogas_nexus/db/models/observation.py",
        "src/eurogas_nexus/api/routes/public/market.py",
        "src/eurogas_nexus/application/workflows/desk.py",
        "src/eurogas_nexus/ingestion/public_sources.py",
        "eurogas_nexus.api.app",
    ):
        assert classify_module_pillar(nexus_path) == "NEXUS", f"Expected NEXUS for {nexus_path}"

    # External paths (including external ETRM systems) are rejected explicitly.
    with pytest.raises(ValueError, match="src/eurogas_nexus/"):
        classify_module_pillar("external/etrm/bookings.py")
    with pytest.raises(ValueError, match="non-empty"):
        classify_module_pillar("   ")
