"""Database models for neutral persistence metadata."""

from datetime import datetime
from typing import Literal

from sqlalchemy import JSON, Boolean, DateTime, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models.agents import (
    AgentChallengeReportRecord,
    AgentResearchBudgetRecord,
    AgentResearchFindingRecord,
    AgentResearchPlanRecord,
    AgentReviewPackRecord,
    AgentRunRecord,
    AgentToolInvocationRecord,
)
from eurogas_nexus.db.models.ai_calls import AiCallRecord
from eurogas_nexus.db.models.analysis import (
    AnalysisRunRecord,
    GeneratedReportRecord,
)
from eurogas_nexus.db.models.beach import (
    BeachBenchmarkValueRecord,
    BeachDailyQuantityRecord,
)
from eurogas_nexus.db.models.benchmark_methodology import BenchmarkMethodologyRecord
from eurogas_nexus.db.models.books import TradingBookRecord
from eurogas_nexus.db.models.capacity_bookings import CapacityBookingRecord
from eurogas_nexus.db.models.certification import ProviderCertificationRecord
from eurogas_nexus.db.models.change_requests import ChangeRequestRecord, PrivilegedChangeRecord
from eurogas_nexus.db.models.commercial_assumptions import (
    AssumptionSetRecord,
    AssumptionSetVersionRecord,
    AssumptionValueRecord,
    FirmMarkRecord,
    ValuationSnapshotInputRecord,
    ValuationSnapshotRecord,
)
from eurogas_nexus.db.models.contract_terms import ContractDocumentRecord, ContractTermRecord
from eurogas_nexus.db.models.cost_observation import CostObservationRecord
from eurogas_nexus.db.models.data_platform import AnalysisSnapshotRecord
from eurogas_nexus.db.models.dataops import (
    DataOperationsHeartbeatRecord,
    IngestionRunIssueRecord,
    SourceRuntimeStateRecord,
)
from eurogas_nexus.db.models.deal_capture import (
    CapturedDealRecord,
    DailyPackRecord,
    DealDayCloseRecord,
    DealImportFileRecord,
    DealImportProblemRecord,
    DealPositionKindRecord,
    EtrmBookingRecord,
)
from eurogas_nexus.db.models.decision import (
    DecisionCaseDecisionRecord,
    DecisionCaseRecord,
)
from eurogas_nexus.db.models.demand import NationalGasActualDemandRecord
from eurogas_nexus.db.models.erp_references import ErpReferenceRecord
from eurogas_nexus.db.models.freight_route import FreightRouteRecord
from eurogas_nexus.db.models.functional import (
    FunctionalDependencyRecord,
    FunctionalModelRecord,
    FunctionalRunRecord,
)
from eurogas_nexus.db.models.gas_day import (
    GasDayDelegationRecord,
    GasDayNominationEventRecord,
    GasDayScheduleLineRecord,
)
from eurogas_nexus.db.models.gassco_nominations import GasscoExitNominationRecord
from eurogas_nexus.db.models.glossary import GlossaryTermRecord
from eurogas_nexus.db.models.identity import (
    IdentityApiKeyRecord,
    IdentityExternalIdRecord,
    IdentityLocalCredentialRecord,
    IdentityMfaRecord,
    IdentityPrincipalRecord,
    OidcAuthorizationStateRecord,
    UserSessionRecord,
)
from eurogas_nexus.db.models.identity_groups import (
    IdentityGroupMemberRecord,
    IdentityGroupRecord,
)
from eurogas_nexus.db.models.jobs import JobRecord
from eurogas_nexus.db.models.lng_disruption import (
    LngBerthCallRecord,
    LngCapacityOfferRecord,
    LngDeliveryObligationRecord,
    LngDisruptionDecisionRecord,
    LngDisruptionRunRecord,
    LngSlotTermsRecord,
    LngTerminalBerthRuleRecord,
    LngVoyageTermsRecord,
    PipelineOutageLinkRecord,
    PipelineSupplyRecord,
)
from eurogas_nexus.db.models.lng_positions import (
    LngCargoHedgeRecord,
    LngCargoRecord,
    RegasSlotRecord,
)
from eurogas_nexus.db.models.lng_terminal_marine import LngTerminalMarineRulesRecord
from eurogas_nexus.db.models.lng_terminal_tariff import (
    LngTerminalOperatorTermsRecord,
    LngTerminalTariffRecord,
)
from eurogas_nexus.db.models.market_data import LicensedDataUseRecord, MarketDataLicenceRecord
from eurogas_nexus.db.models.market_events import (
    MarketEventDeliveryRecord,
    MarketEventRecord,
)
from eurogas_nexus.db.models.market_intelligence import (
    CompanyTsoAccessRecord,
    IntradayOpportunityRecord,
    MarketQuoteRecord,
    MarketTradeRecord,
)
from eurogas_nexus.db.models.market_positioning import (
    PortfolioPnlSnapshotRecord,
    ScreenOrderObservationRecord,
)
from eurogas_nexus.db.models.market_report import MarketReportRecord
from eurogas_nexus.db.models.monitoring import (
    MonitoringAlertReaderStateRecord,
    MonitoringAlertRecord,
)
from eurogas_nexus.db.models.news import NewsItemRecord, NewsSourcePollRecord
from eurogas_nexus.db.models.observation import (
    AuditChainAnchorRecord,
    AuditChainRecord,
    AuditEventRecord,
    CapacityObservationRecord,
    EntitlementDecisionRecord,
    FlowObservationRecord,
    FxObservationRecord,
    InterestRateObservationRecord,
    LngObservationRecord,
    MarketObservationRecord,
    ObservationRevisionRecord,
    ProviderCredentialRecord,
    StorageObservationRecord,
)
from eurogas_nexus.db.models.opportunities import (
    OpportunityCheckRecord,
    OpportunityDependencyRecord,
    OpportunityEvaluationRecord,
    OpportunityLegRecord,
    OpportunityPendingInputRecord,
    OpportunityRecord,
    OpportunitySettingRecord,
    OpportunityUserStateRecord,
    OpportunityVersionRecord,
)
from eurogas_nexus.db.models.optimization import OptimizationRunRecord
from eurogas_nexus.db.models.option_settlement import OptionSettlementRecord
from eurogas_nexus.db.models.power import PowerObservationRecord
from eurogas_nexus.db.models.publication_watch import (
    PublisherConsentStateRecord,
    WatchedPublicationRecord,
)
from eurogas_nexus.db.models.raw_archive import RawPayloadArchiveRecord, RawPayloadContentRecord
from eurogas_nexus.db.models.reference_network import (
    NodeFacilityMapping,
    ReferenceEdge,
    ReferenceFacility,
    ReferenceMarketHub,
    ReferenceNode,
    ReferenceTsoAccessPoint,
    TopologyMarketMapping,
)
from eurogas_nexus.db.models.regas_auction import (
    RegasAuctionCaseRecord,
    RegasAuctionSnapshotRecord,
)
from eurogas_nexus.db.models.remit import RemitUmmRecord
from eurogas_nexus.db.models.research import (
    CanonicalEntityRecord,
    DatasetArtifactRecord,
    DatasetBuildIssueRecord,
    DatasetSnapshotDependencyRecord,
    DatasetSnapshotRecord,
    DatasetSpecRecord,
    FeatureDefinitionRecord,
    ForecastObservationRecord,
    ObservationTemporalMetadataRecord,
    ResamplingPolicyRecord,
    SeriesDefinitionRecord,
    SourceEntityMappingRecord,
    TargetDefinitionRecord,
)
from eurogas_nexus.db.models.retention import (
    RetentionArchiveRecord,
    RetentionPolicyRecord,
    RetentionRunRecord,
)
from eurogas_nexus.db.models.review import ReviewDecisionRecord
from eurogas_nexus.db.models.risk_controls import (
    ContractDeliveryRecord,
    CreditLineRecord,
    HedgeApprovalRecord,
    LngTerminalTermsRecord,
    TraderMandateRecord,
)
from eurogas_nexus.db.models.route_cost import (
    CapacityProfileRecord,
    LiveMarketMarkRecord,
    RouteCandidateRecord,
    TariffPublicationRecord,
    TsoTariffRecord,
    UpstreamContractRevisionRecord,
    UpstreamResourceContractRecord,
)
from eurogas_nexus.db.models.settings import (
    OrganisationSettingRecord,
    PrincipalPreferenceRecord,
)
from eurogas_nexus.db.models.setup import InstallationSetupRecord
from eurogas_nexus.db.models.storage_nomination import (
    NominationWindowMasterRecord,
    StorageFacilityMasterRecord,
    StorageInventoryObservationRecord,
)
from eurogas_nexus.db.models.support import (
    NotificationChannelRecord,
    NotificationDeliveryRecord,
    NotificationOutboxRecord,
    SupportReportRecord,
)
from eurogas_nexus.db.models.tariff_book import CapacityNoticeRecord, TariffVersionRecord
from eurogas_nexus.db.models.tso_tariff_entry import TsoTariffEntryRecord

IngestionRunStatus = Literal[
    "queued",
    "running",
    "succeeded",
    "failed",
    "QUEUED",
    "RUNNING",
    "SUCCEEDED",
    "SUCCEEDED_WITH_WARNINGS",
    "FAILED",
    "CANCELLED",
]


class IngestionRunRecord(Base):
    """SQLAlchemy model for production-shaped ingestion run metadata.

    Legacy rows written by the R33 ingestor keep their old lowercase statuses;
    CR-09 adds the structured operational columns with backward-compatible
    server defaults.
    """

    __tablename__ = "ingestion_runs"
    __table_args__ = (
        Index("ix_ingestion_runs_source_started", "source_id", "started_at_utc"),
        Index("ix_ingestion_runs_status_scheduled", "status", "scheduled_for_utc"),
        Index(
            "uq_ingestion_runs_scheduled_source",
            "source_id",
            "scheduled_for_utc",
            unique=True,
            postgresql_where=text("trigger_type = 'SCHEDULED'"),
        ),
    )

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_name: Mapped[str] = mapped_column(String(128), nullable=False)
    source_id: Mapped[str] = mapped_column(
        String(128), nullable=False, default="", server_default=""
    )
    dataset: Mapped[str] = mapped_column(String(128), nullable=False, default="", server_default="")
    trigger_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="MANUAL", server_default="MANUAL"
    )
    requested_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    scheduled_for_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    started_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    window_start_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    window_end_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempt_number: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    rows_received: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    rows_accepted: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    rows_rejected: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    rows_inserted: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    rows_updated: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    duplicate_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    quality_warning_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    quality_error_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    error_category: Mapped[str | None] = mapped_column(String(40), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(96), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    adapter_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    retry_of_run_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fallback_used: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    lineage_refs: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text(), nullable=True)


__all__ = [
    "AiCallRecord",
    "OpportunityPendingInputRecord",
    "FreightRouteRecord",
    "GasDayDelegationRecord",
    "GasDayNominationEventRecord",
    "GasDayScheduleLineRecord",
    "GasscoExitNominationRecord",
    "FunctionalDependencyRecord",
    "FunctionalRunRecord",
    "FunctionalModelRecord",
    "AuditChainAnchorRecord",
    "PrivilegedChangeRecord",
    "IdentityMfaRecord",
    "AuditChainRecord",
    "AuditEventRecord",
    "DataOperationsHeartbeatRecord",
    "IngestionRunIssueRecord",
    "SourceRuntimeStateRecord",
    "AnalysisRunRecord",
    "AnalysisSnapshotRecord",
    "DecisionCaseDecisionRecord",
    "DecisionCaseRecord",
    "NationalGasActualDemandRecord",
    "CapacityObservationRecord",
    "ChangeRequestRecord",
    "CompanyTsoAccessRecord",
    "CostObservationRecord",
    "AssumptionSetRecord",
    "AssumptionSetVersionRecord",
    "AssumptionValueRecord",
    "FirmMarkRecord",
    "MarketEventDeliveryRecord",
    "MarketEventRecord",
    "OpportunityCheckRecord",
    "OpportunityDependencyRecord",
    "OpportunityEvaluationRecord",
    "OpportunityLegRecord",
    "OpportunityRecord",
    "OpportunitySettingRecord",
    "OpportunityUserStateRecord",
    "OpportunityVersionRecord",
    "ValuationSnapshotInputRecord",
    "ValuationSnapshotRecord",
    "EntitlementDecisionRecord",
    "FlowObservationRecord",
    "FxObservationRecord",
    "InterestRateObservationRecord",
    "OrganisationSettingRecord",
    "LngBerthCallRecord",
    "LngTerminalBerthRuleRecord",
    "PipelineOutageLinkRecord",
    "PipelineSupplyRecord",
    "PowerObservationRecord",
    "ErpReferenceRecord",
    "NewsItemRecord",
    "NewsSourcePollRecord",
    "PublisherConsentStateRecord",
    "WatchedPublicationRecord",
    "RegasAuctionCaseRecord",
    "RegasAuctionSnapshotRecord",
    "LicensedDataUseRecord",
    "MarketDataLicenceRecord",
    "MarketReportRecord",
    "TradingBookRecord",
    "RemitUmmRecord",
    "LngCapacityOfferRecord",
    "LngCargoHedgeRecord",
    "LngCargoRecord",
    "LngDeliveryObligationRecord",
    "LngDisruptionDecisionRecord",
    "LngDisruptionRunRecord",
    "LngSlotTermsRecord",
    "LngVoyageTermsRecord",
    "NotificationChannelRecord",
    "NotificationDeliveryRecord",
    "NotificationOutboxRecord",
    "SupportReportRecord",
    "ContractDeliveryRecord",
    "CreditLineRecord",
    "CapturedDealRecord",
    "DailyPackRecord",
    "DealDayCloseRecord",
    "DealImportFileRecord",
    "DealImportProblemRecord",
    "DealPositionKindRecord",
    "EtrmBookingRecord",
    "LngTerminalOperatorTermsRecord",
    "LngTerminalMarineRulesRecord",
    "LngTerminalTariffRecord",
    "TsoTariffEntryRecord",
    "TariffVersionRecord",
    "BeachBenchmarkValueRecord",
    "BeachDailyQuantityRecord",
    "BenchmarkMethodologyRecord",
    "ContractDocumentRecord",
    "ContractTermRecord",
    "CapacityBookingRecord",
    "CapacityNoticeRecord",
    "OptionSettlementRecord",
    "LngTerminalTermsRecord",
    "HedgeApprovalRecord",
    "TraderMandateRecord",
    "RegasSlotRecord",
    "PrincipalPreferenceRecord",
    "GlossaryTermRecord",
    "JobRecord",
    "GeneratedReportRecord",
    "IngestionRunRecord",
    "IngestionRunStatus",
    "IdentityApiKeyRecord",
    "IdentityGroupMemberRecord",
    "IdentityGroupRecord",
    "IdentityExternalIdRecord",
    "IdentityLocalCredentialRecord",
    "InstallationSetupRecord",
    "IdentityPrincipalRecord",
    "OidcAuthorizationStateRecord",
    "UserSessionRecord",
    "IntradayOpportunityRecord",
    "LngObservationRecord",
    "CanonicalEntityRecord",
    "DatasetArtifactRecord",
    "DatasetBuildIssueRecord",
    "DatasetSnapshotDependencyRecord",
    "DatasetSnapshotRecord",
    "DatasetSpecRecord",
    "FeatureDefinitionRecord",
    "ForecastObservationRecord",
    "ObservationRevisionRecord",
    "ObservationTemporalMetadataRecord",
    "ResamplingPolicyRecord",
    "SeriesDefinitionRecord",
    "SourceEntityMappingRecord",
    "TargetDefinitionRecord",
    "CapacityProfileRecord",
    "LiveMarketMarkRecord",
    "MarketObservationRecord",
    "MarketQuoteRecord",
    "MarketTradeRecord",
    "MonitoringAlertReaderStateRecord",
    "MonitoringAlertRecord",
    "NodeFacilityMapping",
    "NominationWindowMasterRecord",
    "OptimizationRunRecord",
    "PortfolioPnlSnapshotRecord",
    "ProviderCertificationRecord",
    "ProviderCredentialRecord",
    "ReferenceEdge",
    "ReferenceFacility",
    "ReferenceMarketHub",
    "ReferenceNode",
    "ReferenceTsoAccessPoint",
    "ReviewDecisionRecord",
    "RouteCandidateRecord",
    "RawPayloadArchiveRecord",
    "RawPayloadContentRecord",
    "RetentionArchiveRecord",
    "RetentionPolicyRecord",
    "RetentionRunRecord",
    "ScreenOrderObservationRecord",
    "StorageFacilityMasterRecord",
    "StorageInventoryObservationRecord",
    "StorageObservationRecord",
    "TariffPublicationRecord",
    "TsoTariffRecord",
    "TopologyMarketMapping",
    "UpstreamContractRevisionRecord",
    "UpstreamResourceContractRecord",
    "AgentChallengeReportRecord",
    "AgentResearchBudgetRecord",
    "AgentResearchFindingRecord",
    "AgentResearchPlanRecord",
    "AgentReviewPackRecord",
    "AgentRunRecord",
    "AgentToolInvocationRecord",
]

# Book isolation is enforced on every Session once the models are loaded (security review H1).
from eurogas_nexus.db import book_scope as _book_scope  # noqa: E402

_book_scope.install()

# Audit rows are sealed into a hash chain when their transaction commits (security review H5).
from eurogas_nexus.db import audit_chain as _audit_chain  # noqa: E402

_audit_chain.install()
