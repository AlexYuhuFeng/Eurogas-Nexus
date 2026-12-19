"""A terminal's own marine and berthing rules, as the firm records them from its published
access code or marine rules (AGENTS.md rules 17, 19).

Kept by hand: the product never fetches these documents (the operators' terms forbid reuse of
their site content without written permission, ``lng_terminal_tariff_register.OPERATOR_TERMS``).
A person enters what the document states, names the document, and a second person reviews it
(four eyes, as the tariff register). Every version stays; the newest reviewed one is read. A
review-due date reminds the firm to check it against the publisher's page. Migration 0002.
"""

from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, Float, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from eurogas_nexus.db.base import Base


class LngTerminalMarineRulesRecord(Base):
    """One version of what one terminal states about berthing, from one source document."""

    __tablename__ = "lng_terminal_marine_rules"
    __table_args__ = (
        CheckConstraint(
            "review_status IN ('CANDIDATE', 'REVIEWED')", name="ck_lng_terminal_marine_review"
        ),
        CheckConstraint(
            "window_kind IN ('tidal', 'daylight', 'none_stated')",
            name="ck_lng_terminal_marine_window",
        ),
        Index("ix_lng_terminal_marine_terminal", "terminal_id", "recorded_at_utc"),
    )

    rule_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    terminal_id: Mapped[str] = mapped_column(String(64), nullable=False)
    #: Standard slot length in days, and the tides it spans, where the document states them.
    slot_days: Mapped[float | None] = mapped_column(Float, nullable=True)
    tides_per_slot: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: ``tidal`` (high water +/- ``tidal_hours_around_high_water``), ``daylight`` (daylight
    #: only) or ``none_stated``.
    window_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    tidal_hours_around_high_water: Mapped[float | None] = mapped_column(Float, nullable=True)
    #: The terminal's own stated limits; ``None`` where the document states none.
    wind_limit_kn: Mapped[float | None] = mapped_column(Float, nullable=True)
    wave_limit_hs_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    visibility_limit_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    #: The document the values were read from: title, URL (a reference, never fetched), the
    #: date it was issued and the date it took effect.
    document_title: Mapped[str] = mapped_column(String(256), nullable=False)
    document_url: Mapped[str] = mapped_column(String(500), nullable=False)
    document_issued_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    note: Mapped[str] = mapped_column(String(400), nullable=False, default="")
    #: When the values must next be checked against the publisher's page.
    review_due_on: Mapped[date] = mapped_column(Date, nullable=False)
    review_status: Mapped[str] = mapped_column(String(16), nullable=False)
    recorded_by: Mapped[str] = mapped_column(String(128), nullable=False)
    recorded_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reviewed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reviewed_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
