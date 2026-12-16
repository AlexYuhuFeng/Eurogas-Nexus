"""One row per model call through ``application/ai_call.ask_model`` (owner, 2026-12-15)."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Index, Integer, Numeric, String, text
from sqlalchemy.orm import Mapped, mapped_column

from eurogas_nexus.db.base import Base


class AiCallRecord(Base):
    """What one model call came to: which use, provider and model, tokens, cost, time, outcome.

    Hashes and versions stay on the audit row (``ai_controls.provenance``); no prompt or reply
    text is held here. ``cost`` is computed from the installation's declared price table
    (``EUROGAS_NEXUS_AI_PRICES``) and is null when no price is declared for the model: it is
    never guessed. A cache hit is a row with ``cache='hit'`` and no tokens or cost.
    """

    __tablename__ = "ai_call_records"
    __table_args__ = (
        Index("ix_ai_call_records_created_feature", "created_at_utc", "feature"),
    )

    record_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    feature: Mapped[str] = mapped_column(String(64), nullable=False)
    #: ``answered``, ``skipped``, ``refused`` or ``failed``.
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    #: Why it was skipped, the check that refused it, or the cause it failed.
    reason: Mapped[str] = mapped_column(String(160), nullable=False, default="", server_default="")
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    #: ``hit``, ``miss`` or ``off``.
    cache: Mapped[str] = mapped_column(
        String(8),
        nullable=False,
        default="off",
        server_default="off",
    )
    fallback: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    cost_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    principal_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: Speech to text (migration 0113): seconds and bytes of audio sent, in place of input
    #: tokens; null on every text call.
    audio_seconds: Mapped[Decimal | None] = mapped_column(Numeric(7, 2), nullable=True)
    audio_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
