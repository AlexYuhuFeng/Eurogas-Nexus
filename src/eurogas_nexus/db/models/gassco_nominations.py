"""Gassco exit nominations: one row each time a published figure for a gas day changes."""

from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Float, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from eurogas_nexus.db.base import Base


class GasscoExitNominationRecord(Base):
    """The nominated volume Gassco published for one exit point and gas day.

    Gassco republishes the day's aggregated nominations through the day (hourly when read
    on 2026-12-10), each time under new entry identifiers. A row is added
    only when the figure for a point and gas day differs from the last one stored, so the
    table holds the day's revisions and readers take the latest row per point. Figures stay
    in the published unit (MSm3) and are kept apart from ``flow_observations``: they are
    shippers' nominations at the Norwegian side, not the measured flow ENTSOG reports at
    the landing point, and the two must not be added together.
    """

    __tablename__ = "gassco_exit_nominations"
    __table_args__ = (
        UniqueConstraint(
            "gas_day", "exit_point", "published_at_utc",
            name="uq_gassco_exit_nominations_point_publication",
        ),
        Index("ix_gassco_exit_nominations_gas_day_point", "gas_day", "exit_point"),
    )

    record_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    gas_day: Mapped[date] = mapped_column(Date(), nullable=False)
    exit_point: Mapped[str] = mapped_column(String(96), nullable=False)
    #: The feed's own sum over the exit points, kept as published and never re-added.
    is_total: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    nomination: Mapped[float] = mapped_column(Float, nullable=False)
    value_text: Mapped[str] = mapped_column(String(32), nullable=False)
    unit: Mapped[str] = mapped_column(String(16), nullable=False)
    published_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_system: Mapped[str] = mapped_column(String(32), nullable=False)
    source_reference: Mapped[str] = mapped_column(String(160), nullable=False)
    ingested_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
