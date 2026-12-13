"""Benchmark methodology versions the desk relies on (migration ``0106_benchmark_methodology``).

One row per approved version of one series' methodology (``domain/benchmarks/methodology``):
the typed body, since when it is in force, who recorded it and, when a second person approved
it, the proposal (``change_requests``, P-17). Rows are never changed; a change is a new version.
Firm-wide (no book): every desk reads the same published series. When a version was drafted
with the model from a notice the trader pasted, only the notice's SHA-256 is kept, never its
text.

基准方法版本：每个已批准版本一行（类型化内容、生效日期、记录人、批准提议）；只追加。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Date, DateTime, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from eurogas_nexus.db.base import Base


class BenchmarkMethodologyRecord(Base):
    """One approved version of one benchmark series' methodology."""

    __tablename__ = "benchmark_methodology_versions"
    __table_args__ = (
        UniqueConstraint("series", "version", name="uq_benchmark_methodology_version"),
        Index("ix_benchmark_methodology_series", "series"),
    )

    row_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    series: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    #: ``benchmark-methodology/v1`` as validated.
    body_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    recorded_by: Mapped[str] = mapped_column(String(128), nullable=False)
    recorded_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    #: The approved proposal that set this row (P-17); ``None`` when set without a second person.
    change_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    #: SHA-256 of the notice a model draft was read from; the notice itself is not kept.
    notice_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: True when the fields were first proposed by the model and then checked by a person.
    model_drafted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False,
                                                server_default="false")
