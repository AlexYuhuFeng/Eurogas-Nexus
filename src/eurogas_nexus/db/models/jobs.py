"""Unified Job persistence model (Architecture V2 Wave 8)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from eurogas_nexus.db.base import Base


class JobRecord(Base):
    """One tracked long-running operation (ingestion, build, optimisation, agent)."""

    __tablename__ = "job_records"
    __table_args__ = (
        Index("ix_job_records_created_at", "created_at_utc"),
        Index("ix_job_records_kind", "kind"),
        Index("ix_job_records_principal", "principal"),
        Index("ix_job_records_status", "status"),
    )

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    job_version: Mapped[str] = mapped_column(
        String(16), nullable=False, default="job/v1", server_default="job/v1"
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    principal: Mapped[str] = mapped_column(String(64), nullable=False)
    owner_principal_id: Mapped[str | None] = mapped_column(
        String(80),
        ForeignKey(
            "identity_principals.principal_id", ondelete="SET NULL", name="fk_job_owner_identity"
        ),
        nullable=True,
        index=True,
    )
    scope_refs_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    snapshot_id: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=""
    )
    input_hash: Mapped[str] = mapped_column(
        String(128), nullable=False, default="", server_default=""
    )
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, server_default="0")
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    output_refs_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    error_code: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", server_default=""
    )
    error_message: Mapped[str | None] = mapped_column(Text(), nullable=True)
    retryable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    cancellable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    provenance_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # Background jobs (0077): step progress, and the process running the job with its last
    # heartbeat, so a job whose process died is failed with a reason. Empty for jobs tracked
    # inside a request.
    progress_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    progress_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    progress_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    runner_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    heartbeat_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
