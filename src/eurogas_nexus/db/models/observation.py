"""Observation domain SQLAlchemy models.

观测域模型：市场/汇率/流量/容量/储气/LNG 观测与审计、授权、凭据记录。
所有观测行都携带 source_reference 溯源、freshness 与 research_only
标记（fail-closed 数据纪律的落库形态）。
"""

from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from eurogas_nexus.db.base import Base


class MarketObservationRecord(Base):
    """A market price observation (assessment/index/settlement row).

    对应表 ``market_observations``；metadata_json 承载 hub/tenor 等
    规范化辅助字段。
    """

    __tablename__ = "market_observations"
    __table_args__ = (
        Index("ix_market_obs_source_unit_obs_at", "source_system", "unit", "observed_at_utc"),
        Index("ix_market_observations_source_time", "source_system", "observed_at_utc"),
        Index(
            "ix_market_observations_observed_venue_product",
            text("observed_at_utc DESC"),
            "market_venue",
            "product",
        ),
    )

    observation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    market_venue: Mapped[str] = mapped_column(String(32), nullable=False)
    product: Mapped[str] = mapped_column(String(32), nullable=False)
    price: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(16), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    period_start_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    observed_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    source_system: Mapped[str] = mapped_column(String(64), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    source_record_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    freshness: Mapped[str] = mapped_column(String(16), nullable=False)
    quality_score: Mapped[float] = mapped_column(Float, nullable=False)
    research_only: Mapped[bool] = mapped_column(Boolean, nullable=False)
    metadata_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class FxObservationRecord(Base):
    """An FX reference observation (e.g. ECB eurofxref row).

    对应表 ``fx_observations``；用于跨币种换算的 as-of 汇率。
    """

    __tablename__ = "fx_observations"
    __table_args__ = (
        Index("ix_fx_observations_pair_value_date", "pair", "value_date"),
    )

    observation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    pair: Mapped[str] = mapped_column(String(16), nullable=False)
    base_currency: Mapped[str] = mapped_column(String(8), nullable=False)
    quote_currency: Mapped[str] = mapped_column(String(8), nullable=False)
    rate: Mapped[float] = mapped_column(Float, nullable=False)
    rate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    value_date: Mapped[str] = mapped_column(String(16), nullable=False)
    observed_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_system: Mapped[str] = mapped_column(String(64), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    source_record_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    freshness: Mapped[str] = mapped_column(String(16), nullable=False)
    research_only: Mapped[bool] = mapped_column(Boolean, nullable=False)
    metadata_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class InterestRateObservationRecord(Base):
    """One overnight benchmark fixing (SONIA, €STR, SOFR) from its administrator.

    对应表 ``interest_rate_observations``；合同融资利率（基准 + 点差）的定盘来源。
    """

    __tablename__ = "interest_rate_observations"
    __table_args__ = (
        UniqueConstraint("benchmark_id", "value_date", name="uq_interest_rate_benchmark_date"),
    )

    observation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    benchmark_id: Mapped[str] = mapped_column(String(16), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    value_date: Mapped[date] = mapped_column(Date, nullable=False)
    rate_pct: Mapped[float] = mapped_column(Float, nullable=False)
    day_count: Mapped[str] = mapped_column(String(16), nullable=False)
    source_system: Mapped[str] = mapped_column(String(32), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    ingested_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class FlowObservationRecord(Base):
    """A physical flow observation at a network point.

    对应表 ``flow_observations``；``kind`` 标记性质
    （actual/nomination/allocation/forecast，Gate 2 语义）。
    """

    __tablename__ = "flow_observations"
    __table_args__ = (
        Index("ix_flow_obs_source_period", "source_system", "period_start_utc"),
        # Mirrors migration 0010 (entity/period) and 0048 (source/time).
        Index("ix_flow_observations_point_period", "point_id", "period_start_utc"),
        Index(
            "ix_flow_observations_source_observed", "source_system", text("observed_at_utc DESC")
        ),
        CheckConstraint(
            "("
            "normalizer_version IS NULL AND native_rate_json IS NULL "
            "AND flow_mcm_d IS NOT NULL"
            ") OR ("
            "normalizer_version IS NOT NULL AND native_rate_json IS NOT NULL "
            "AND normalizer_version = 'entsog-native-units-v1'"
            ")",
            name="ck_flow_observations_native_rate_evidence",
        ),
    )

    observation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    point_id: Mapped[str] = mapped_column(String(64), nullable=False)
    point_name: Mapped[str] = mapped_column(String(128), nullable=False)
    direction: Mapped[str] = mapped_column(String(8), nullable=False)
    kind: Mapped[str] = mapped_column(
        String(32), nullable=False, default="actual", server_default="actual"
    )  # "actual" | "nomination" | "allocation" | "forecast"
    flow_mcm_d: Mapped[float | None] = mapped_column(Float, nullable=True)
    original_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    original_unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    period_start_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    observed_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    #: When the current value was received, if a provider revision replaced the first one
    #: (``observed_at_utc`` stays the first receipt; the prior values are in
    #: ``observation_revisions``). NULL: the value is the first one received.
    revised_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    source_system: Mapped[str] = mapped_column(String(64), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    source_record_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    freshness: Mapped[str] = mapped_column(String(16), nullable=False)
    research_only: Mapped[bool] = mapped_column(Boolean, nullable=False)
    metadata_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    normalizer_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    native_rate_json: Mapped[dict | None] = mapped_column(
        JSON(none_as_null=True), nullable=True
    )


class CapacityObservationRecord(Base):
    """A capacity observation at a network point (ENTSOG style).

    对应表 ``capacity_observations``；capacity_type 区分容量种类。
    """

    __tablename__ = "capacity_observations"
    __table_args__ = (
        # Mirrors migration 0012 (entity/period, type/period) and 0048 (source/time).
        Index("ix_capacity_observations_point_period", "point_id", "period_start_utc"),
        Index("ix_capacity_observations_type_period", "capacity_type", "period_start_utc"),
        Index(
            "ix_capacity_observations_source_observed",
            "source_system",
            text("observed_at_utc DESC"),
        ),
        CheckConstraint(
            "("
            "normalizer_version IS NULL AND native_rate_json IS NULL "
            "AND capacity_mcm_d IS NOT NULL"
            ") OR ("
            "normalizer_version IS NOT NULL AND native_rate_json IS NOT NULL "
            "AND normalizer_version = 'entsog-native-units-v1'"
            ")",
            name="ck_capacity_observations_native_rate_evidence",
        ),
    )

    observation_id: Mapped[str] = mapped_column(String(96), primary_key=True)
    point_id: Mapped[str] = mapped_column(String(64), nullable=False)
    point_name: Mapped[str] = mapped_column(String(128), nullable=False)
    direction: Mapped[str] = mapped_column(String(8), nullable=False)
    capacity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    capacity_mcm_d: Mapped[float | None] = mapped_column(Float, nullable=True)
    original_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    original_unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    period_start_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    observed_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    #: When the current value was received, if a provider revision replaced the first one
    #: (``observed_at_utc`` stays the first receipt; the prior values are in
    #: ``observation_revisions``). NULL: the value is the first one received.
    revised_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    source_system: Mapped[str] = mapped_column(String(64), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    source_record_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    freshness: Mapped[str] = mapped_column(String(16), nullable=False)
    research_only: Mapped[bool] = mapped_column(Boolean, nullable=False)
    metadata_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    normalizer_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    native_rate_json: Mapped[dict | None] = mapped_column(
        JSON(none_as_null=True), nullable=True
    )


class StorageObservationRecord(Base):
    """A storage facility observation (GIE AGSI style).

    对应表 ``storage_observations``；库存/工作气量/注采率按设施日粒度。
    """

    __tablename__ = "storage_observations"
    __table_args__ = (
        Index("ix_storage_obs_country_period", "country", "period_start_utc"),
        # Mirrors migration 0010 (entity/period) and 0048 (source/time).
        Index("ix_storage_observations_facility_period", "facility_id", "period_start_utc"),
        Index(
            "ix_storage_observations_source_observed", "source_system", text("observed_at_utc DESC")
        ),
    )

    observation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_dataset: Mapped[str] = mapped_column(String(16), nullable=False)
    facility_id: Mapped[str] = mapped_column(String(64), nullable=False)
    facility_name: Mapped[str] = mapped_column(String(128), nullable=False)
    country: Mapped[str] = mapped_column(String(8), nullable=False)
    inventory_twh: Mapped[float | None] = mapped_column(Float, nullable=True)
    working_capacity_twh: Mapped[float | None] = mapped_column(Float, nullable=True)
    fill_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    injection_twh_d: Mapped[float | None] = mapped_column(Float, nullable=True)
    withdrawal_twh_d: Mapped[float | None] = mapped_column(Float, nullable=True)
    period_start_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    observed_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    #: When the current value was received, if a provider revision replaced the first one
    #: (``observed_at_utc`` stays the first receipt; the prior values are in
    #: ``observation_revisions``). NULL: the value is the first one received.
    revised_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    source_system: Mapped[str] = mapped_column(String(64), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    source_record_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    freshness: Mapped[str] = mapped_column(String(16), nullable=False)
    research_only: Mapped[bool] = mapped_column(Boolean, nullable=False)
    metadata_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class LngObservationRecord(Base):
    """An LNG terminal observation (GIE ALSI style).

    对应表 ``lng_observations``；库存/外输/DTMI 按终端日粒度。
    """

    __tablename__ = "lng_observations"
    __table_args__ = (
        # Mirrors migration 0010 (entity/period) and 0048 (source/time).
        Index("ix_lng_observations_terminal_period", "terminal_id", "period_start_utc"),
        Index("ix_lng_observations_source_observed", "source_system", text("observed_at_utc DESC")),
    )

    observation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_dataset: Mapped[str] = mapped_column(String(16), nullable=False)
    terminal_id: Mapped[str] = mapped_column(String(64), nullable=False)
    terminal_name: Mapped[str] = mapped_column(String(128), nullable=False)
    country: Mapped[str] = mapped_column(String(8), nullable=False)
    inventory_twh: Mapped[float | None] = mapped_column(Float, nullable=True)
    send_out_twh_d: Mapped[float | None] = mapped_column(Float, nullable=True)
    dtmi_twh: Mapped[float | None] = mapped_column(Float, nullable=True)
    period_start_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    observed_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    #: When the current value was received, if a provider revision replaced the first one
    #: (``observed_at_utc`` stays the first receipt; the prior values are in
    #: ``observation_revisions``). NULL: the value is the first one received.
    revised_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    source_system: Mapped[str] = mapped_column(String(64), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    source_record_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    freshness: Mapped[str] = mapped_column(String(16), nullable=False)
    research_only: Mapped[bool] = mapped_column(Boolean, nullable=False)
    metadata_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class ObservationRevisionRecord(Base):
    """One superseded value of a flow, capacity, storage, LNG or power observation (append-only).

    Providers (ENTSOG, GIE) publish provisional values and revise them. The observation
    table holds the provider's latest value; each time it is replaced, the version it
    replaces is written here, in the same transaction, and never changed afterwards. The
    version was the known value from ``prior_received_at_utc`` until
    ``superseded_at_utc``, which is what an as-of read uses.

    对应表 ``observation_revisions``；只追加，不更新、不删除。
    """

    __tablename__ = "observation_revisions"
    __table_args__ = (
        CheckConstraint(
            "reason IN ('value_changed', 'period_closed', 'range_resplit')",
            name="ck_observation_revisions_reason",
        ),
        CheckConstraint(
            "observation_table IN ('flow_observations', 'capacity_observations', "
            "'storage_observations', 'lng_observations', 'power_observations')",
            name="ck_observation_revisions_table",
        ),
        Index(
            "ix_observation_revisions_observation",
            "observation_table",
            "observation_id",
            "superseded_at_utc",
        ),
        Index("ix_observation_revisions_recorded", "observation_table", "recorded_at_utc"),
    )

    revision_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    observation_table: Mapped[str] = mapped_column(String(64), nullable=False)
    observation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_system: Mapped[str] = mapped_column(String(64), nullable=False)
    #: ``value_changed`` (the provider revised the figure) or ``period_closed`` (a row
    #: received while its period was open, confirmed by a receipt after it ended).
    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    changed_fields: Mapped[list] = mapped_column(JSON, nullable=False)
    #: Every column of the superseded version, as stored (timestamps as ISO text).
    prior_row_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    prior_received_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    superseded_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    prior_source_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    superseding_source_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    recorded_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AuditEventRecord(Base):
    """One audit event row (who did what, when, with what outcome).

    对应表 ``audit_events``；全链路审计的持久化载体。
    """

    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_event_ts_utc", "event_ts_utc"),
        Index("ix_audit_events_event_type", "event_type"),
        Index("ix_audit_events_actor_action", "principal", "action"),
        # Keyset order of the investigation walk (#59): newest first, stable under ties.
        Index("ix_audit_events_ts_id", "event_ts_utc", "event_id"),
    )


    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    principal: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    resource: Mapped[str] = mapped_column(String(128), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    event_ts_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    source_system: Mapped[str] = mapped_column(String(64), nullable=False)
    human_review_required: Mapped[bool] = mapped_column(Boolean, nullable=False)
    permission: Mapped[str | None] = mapped_column(String(64), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    client_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    before_summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after_summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class AuditChainRecord(Base):
    """One link of the audit hash chain (security review H5, migration 0095).

    Kept beside ``audit_events`` rather than as columns of it, so the application role needs
    only INSERT on both tables: an audit row is never updated, not even to seal it. A link
    names its event, its place in the chain, the previous link's hash and its own hash over
    the event's content and that previous hash (``db/audit_chain.py``).
    """

    __tablename__ = "audit_chain"

    chain_seq: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    row_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    sealed_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AuditChainAnchorRecord(Base):
    """A point the audit chain is verified from: a prune's last removed row, or a checkpoint.

    Pruning removes the oldest rows; the anchor keeps the sequence number and hash of the last
    removed row, so the first remaining row still proves its place. A checkpoint anchor is a
    signed digest of the chain head, for export to the firm's SIEM or a WORM store.
    """

    __tablename__ = "audit_chain_anchors"

    anchor_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    chain_seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    row_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    signature: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")


class EntitlementDecisionRecord(Base):
    """One persisted entitlement decision (fail-closed audit trail).

    对应表 ``entitlement_decisions``；每次授权裁决留痕。
    """

    __tablename__ = "entitlement_decisions"

    decision_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_system: Mapped[str] = mapped_column(String(64), nullable=False)
    source_dataset: Mapped[str] = mapped_column(String(128), nullable=False)
    granted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    evaluated_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    human_review_required: Mapped[bool] = mapped_column(Boolean, nullable=False)


class ProviderCredentialRecord(Base):
    """One stored provider credential (encrypted at rest).

    对应表 ``provider_credentials``；仅存加密载荷与脱敏预览，
    明文密钥永不落库。
    """

    __tablename__ = "provider_credentials"

    provider_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    encrypted_payload: Mapped[str] = mapped_column(Text(), nullable=False)
    redacted_preview: Mapped[str] = mapped_column(String(32), nullable=False)
    credential_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_tested_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    last_test_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_test_message: Mapped[str | None] = mapped_column(Text(), nullable=True)
    research_only: Mapped[bool] = mapped_column(Boolean, nullable=False)
    human_review_required: Mapped[bool] = mapped_column(Boolean, nullable=False)
