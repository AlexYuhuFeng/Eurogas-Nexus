"""Review gate for string enums defined outside the executable ontology.

``eurogas_nexus.domain.ontology`` is the semantic source of truth for
gas-market vocabulary. A new ``StrEnum`` under ``eurogas_nexus.domain`` must
either be added to the ontology vocabulary or be explicitly reviewed and
recorded here. This gate turns "someone added an arbitrary enum string" into
a test failure instead of a silent ontology drift.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
DOMAIN_ROOT = SRC / "eurogas_nexus" / "domain"

# Reviewed non-ontology enums that are allowed to stay in domain modules.
# Adding an entry here is an ontology-review decision; prefer putting the
# vocabulary into domain/ontology/vocabulary.py instead.
_REVIEWED_DOMAIN_STR_ENUMS: set[str] = {
    # Deployment namespaces, not gas-market geography or legal residency claims.
    # Offline provisional exchange contract; transport remains disabled.
    "eurogas_nexus.domain.federation.contracts:Region",
    "eurogas_nexus.domain.analysis.contracts:AnalysisTask",
    "eurogas_nexus.domain.ingestion.certification:CertificationStage",
    "eurogas_nexus.domain.market.gas_day:GasDayCalendar",
    "eurogas_nexus.domain.market_intelligence.opportunity_engine:AccessStatus",
    "eurogas_nexus.domain.market_intelligence.opportunity_engine:OpportunityStatus",
    "eurogas_nexus.domain.monitoring.freshness:FreshnessStatus",
    # Outbox publication outcome (new, revision, duplicate, out of order): an
    # event-processing lifecycle state like FreshnessStatus, not gas semantics
    # (ADR Decision 28).
    "eurogas_nexus.domain.market_events.model:PublishKind",
    # Tariff version change kind (first, revised, status change, withdrawn): a record
    # versioning state like PublishKind, not gas semantics (TAR-1, ADR Decision 34).
    "eurogas_nexus.domain.tariffs.model:ChangeKind",
    "eurogas_nexus.domain.observations.market:ObservationFreshness",
    "eurogas_nexus.domain.research.backtest:BacktestResultStatus",
    "eurogas_nexus.domain.research.feasibility:FeasibilityStatus",
    # Shared dated cash valuation (Architecture V2 shared-capability scope).
    # This is the cash-flow-leg vocabulary of the single deterministic
    # decision-support engine, not gas-market semantics: it deliberately reuses
    # the value strings of the allowlisted research cost taxonomy
    # (research/models.py:CostComponentType: fuel/transport/regas/storage/
    # other) and names only the cargo cash categories that taxonomy does not
    # cover (cargo purchase/sale, shipping, demurrage, boil-off). It stays
    # beside the engine instead of entering the GRM ontology; the reviewed
    # decision is unchanged from the earlier LNG-scope entry, whose enum was
    # moved here verbatim (same members and values) when the shared engine was
    # extracted. The LNG module now aliases this single definition.
    "eurogas_nexus.domain.research.cash_valuation:CashFlowLegCategory",
    "eurogas_nexus.domain.research.models:AlertSeverity",
    "eurogas_nexus.domain.research.models:CandidateAction",
    "eurogas_nexus.domain.research.models:CostComponentType",
    "eurogas_nexus.domain.research.models:FeasibilityStatus",
    "eurogas_nexus.domain.research.models:ShadowRunStatus",
    "eurogas_nexus.domain.research.monitoring:AlertSeverity",
    "eurogas_nexus.domain.research.shadow_run:PaperAction",
    "eurogas_nexus.domain.research.shadow_run:ShadowRunStatus",
    "eurogas_nexus.domain.dataops.contracts:AccessMode",
    "eurogas_nexus.domain.dataops.contracts:CertificationState",
    "eurogas_nexus.domain.dataops.contracts:CircuitState",
    "eurogas_nexus.domain.dataops.contracts:EntitlementOutcome",
    "eurogas_nexus.domain.dataops.contracts:FailureCategory",
    "eurogas_nexus.domain.dataops.contracts:FreshnessState",
    "eurogas_nexus.domain.dataops.contracts:IngestionRunStatus",
    "eurogas_nexus.domain.dataops.contracts:IngestionTriggerType",
    "eurogas_nexus.domain.dataops.contracts:QualityResult",
    "eurogas_nexus.domain.dataops.contracts:QualitySeverity",
    "eurogas_nexus.domain.dataops.contracts:ScheduleType",
    "eurogas_nexus.domain.dataops.contracts:SourceCalendar",
    "eurogas_nexus.domain.dataops.contracts:SourceClass",
    "eurogas_nexus.domain.operations.errors:OperationalErrorCategory",
    # Reviewed LNG reference-contract control codes (2026-10-27). These four are
    # the terminal-reference contract's review, lookup, error and source-change
    # lifecycle states, not gas/energy semantics; their reviewed owner remains
    # domain/route_cost/lng_terminal_reference.py as
    # the LNG vocabulary ownership decision records. The semantic LNG
    # vocabularies (LngEnergyStageKind, LngDownstreamChargeBasis, QuantityBasis
    # and FactParameter) are deliberately not listed here: they live in
    # domain/ontology/vocabulary.py.
    "eurogas_nexus.domain.route_cost.lng_terminal_reference:FactReviewStatus",
    "eurogas_nexus.domain.route_cost.lng_terminal_reference:LngFactLookupStatus",
    "eurogas_nexus.domain.route_cost.lng_terminal_reference:LngReferenceErrorCode",
    "eurogas_nexus.domain.route_cost.lng_terminal_reference:SourceChangeStatus",
    # CR-14 / P13 research-data ontology review. These enums are part of the
    # executable research ontology owned by domain/research/ontology.py and
    # its companion semantic modules. They deliberately use StrEnum so API
    # and persistence layers can serialize them without implicit casting.
    "eurogas_nexus.domain.research.capabilities:CapabilityReadWriteClass",
    "eurogas_nexus.domain.research.capabilities:CapabilitySideEffectClass",
    "eurogas_nexus.domain.research.datasets:DatasetSplitType",
    "eurogas_nexus.domain.research.features:FeatureAvailabilityClass",
    "eurogas_nexus.domain.research.leakage:LeakageSeverity",
    "eurogas_nexus.domain.research.ontology:CanonicalEntityType",
    "eurogas_nexus.domain.research.resampling:MissingDataPolicy",
    "eurogas_nexus.domain.research.resampling:ResamplingAggregation",
    "eurogas_nexus.domain.research.series:MetricType",
    "eurogas_nexus.domain.research.series:TemporalSeriesType",
    "eurogas_nexus.domain.research.targets:TargetKind",
    "eurogas_nexus.domain.research.temporal:DatasetMode",
    "eurogas_nexus.domain.research.temporal:ObservationKind",
    "eurogas_nexus.domain.research.temporal:TemporalIntegrityState",
    # CR-15 / P14 agent-native contract review. These enums are the typed
    # control vocabulary for capability orchestration; they deliberately
    # contain no execution verbs and are owned by the research/agent domain.
    "eurogas_nexus.domain.agents.challenge:ChallengeResult",
    "eurogas_nexus.domain.agents.contracts:ActionPolicy",
    "eurogas_nexus.domain.agents.contracts:AgentRunStatus",
    "eurogas_nexus.domain.agents.contracts:CapabilityDomain",
    "eurogas_nexus.domain.agents.contracts:CapabilityFailureCode",
    "eurogas_nexus.domain.agents.contracts:CapabilityStatus",
    "eurogas_nexus.domain.agents.contracts:DeterminismClass",
    "eurogas_nexus.domain.agents.contracts:IdempotencyClass",
    "eurogas_nexus.domain.agents.contracts:SideEffectClass",
    # Architecture V2 Wave 4 / Unified Data Platform ontology review. These are
    # data-contract posture vocabularies, not gas-market semantics, so they stay
    # beside their contract instead of entering the GRM ontology: availability
    # and confidence describe how much of a declared Data Product exists today,
    # SurfaceKind names where a product is served, AvailabilityState says whether
    # one Analysis Snapshot descriptor field could be resolved, and TimeBasis
    # names the basis a data product's values are expressed in. The gas-day part
    # of TimeBasis is owned by domain/market/gas_day.py, whose GasDayCalendar is
    # allowlisted here for the same reason, and the time-basis vocabulary is the
    # data-contract companion of the allowlisted
    # domain.monitoring.freshness:FreshnessStatus.
    "eurogas_nexus.domain.data_platform.products:DataProductAvailability",
    "eurogas_nexus.domain.data_platform.products:DataProductConfidence",
    "eurogas_nexus.domain.data_platform.products:SurfaceKind",
    "eurogas_nexus.domain.data_platform.products:TimeBasis",
    "eurogas_nexus.domain.data_platform.snapshots:AvailabilityState",
    # Architecture V2 Wave 8 product error taxonomy. These are failure families and
    # response metadata, not gas-market vocabulary, so they stay in their own
    # operations module instead of entering the market ontology.
    "eurogas_nexus.domain.operations.error_taxonomy:ErrorFamily",
    "eurogas_nexus.domain.operations.error_taxonomy:ErrorSeverity",
    "eurogas_nexus.domain.operations.error_taxonomy:Recoverability",
    # Architecture V2 Wave 8 unified job lifecycle. Operational state vocabulary
    # shared by ingestion, dataset builds, optimisation, backtests, reporting and
    # agent work - not gas-market semantics, so it stays with its contract.
    # Commercial design basis 2, CP-07. Valuation-input posture vocabularies, not gas-market
    # semantics: where an input came from (its data-quality class, design B.2), what kind
    # of input a snapshot row is, and the review state of a firm's assumption-set version.
    "eurogas_nexus.domain.valuation.quality:InputClass",
    "eurogas_nexus.domain.valuation.snapshot:InputKind",
    "eurogas_nexus.domain.valuation.assumptions:ReviewState",
    # CP-08: the opportunity object's control vocabulary (design B.2/B.3/B.5): its type,
    # lane, system state, arithmetic row role, check kind and result, dismissal reason.
    "eurogas_nexus.domain.opportunities.model:OpportunityType",
    "eurogas_nexus.domain.opportunities.model:Lane",
    "eurogas_nexus.domain.opportunities.model:OpportunityState",
    "eurogas_nexus.domain.opportunities.model:LegKind",
    "eurogas_nexus.domain.opportunities.model:CheckKind",
    "eurogas_nexus.domain.opportunities.model:CheckResult",
    "eurogas_nexus.domain.opportunities.model:DismissReason",
    "eurogas_nexus.domain.operations.jobs:JobKind",
    "eurogas_nexus.domain.operations.jobs:JobState",
    # RFC-0003 weather-to-demand research lifecycle and method-assessment states.
    # ModelKind, ModelSelectionStatus, ModelUseStatus, PromotionStatus and
    # ValidationBasis name a fitted model's family, selection/use/promotion
    # posture and the basis of its out-of-sample evidence. They are research
    # governance vocabulary, not gas-market semantics, so they stay beside the
    # frozen weather-demand core instead of entering the GRM ontology. Their
    # gas/data semantic companions (TemperatureInputType, TargetScope,
    # DemandTargetQuality, WeatherFeature and TemperatureDerivationMethod) live
    # in domain/ontology/vocabulary.py.
    "eurogas_nexus.domain.research.weather_demand._common:ModelKind",
    "eurogas_nexus.domain.research.weather_demand._common:ModelSelectionStatus",
    "eurogas_nexus.domain.research.weather_demand._common:ModelUseStatus",
    "eurogas_nexus.domain.research.weather_demand._common:PromotionStatus",
    "eurogas_nexus.domain.research.weather_demand._common:ValidationBasis",
    # RFC-0008 target-label evidence clock, orthogonal to weather ValidationBasis.
    # Research methodology only: no target quality, unit or market meaning changes.
    "eurogas_nexus.domain.research.weather_demand._common:DemandTargetLabelBasis",
    # Wave 13A ENTSOG ITP bilateral reconciliation methodology and macro inflow grouping.
    # Pure-domain data-engineering vocabulary (bilateral aggregation strategy, H/L-gas
    # network partition, and supply origin corridor rollup) orthogonal to GRM unit/hub ontology.
    "eurogas_nexus.domain.fundamentals.itp_reconciliation:GasQualityClass",
    "eurogas_nexus.domain.fundamentals.itp_reconciliation:ReconciliationStrategy",
    "eurogas_nexus.domain.fundamentals.itp_reconciliation:SupplyOriginCorridor",
}



def _is_str_enum(node: ast.ClassDef) -> bool:
    return any("StrEnum" in ast.unparse(base) for base in node.bases)


def _defined_domain_str_enums() -> set[str]:
    found: set[str] = set()

    for path in sorted(DOMAIN_ROOT.rglob("*.py")):
        if "ontology" in path.parts:
            continue

        module = ".".join(path.relative_to(SRC).with_suffix("").parts)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and _is_str_enum(node):
                found.add(f"{module}:{node.name}")

    return found


def test_new_domain_str_enums_require_ontology_review() -> None:
    found = _defined_domain_str_enums()

    unreviewed = sorted(found - _REVIEWED_DOMAIN_STR_ENUMS)
    assert not unreviewed, (
        "New domain StrEnum definitions are outside the executable ontology. "
        "Move the vocabulary to eurogas_nexus.domain.ontology.vocabulary or "
        f"record an explicit ontology-review entry: {unreviewed}"
    )


def test_domain_str_enum_review_entries_do_not_go_stale() -> None:
    found = _defined_domain_str_enums()

    stale = sorted(_REVIEWED_DOMAIN_STR_ENUMS - found)
    assert not stale, (
        f"Reviewed enum entries no longer exist; remove them from the review allowlist: {stale}"
    )
