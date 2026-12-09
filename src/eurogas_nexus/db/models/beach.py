"""Beach delivery records: the seller's nominations and the allocations, and benchmark values.

Migration ``0105_beach_delivery``. The other daily records of a beach contract reuse what the
product already holds:

- entry capacity booked per stage: ``capacity_bookings`` (TAR-2), with the contract, the stage,
  who booked it and when, and its confirmation;
- the instruction to the scheduling agent: ``gas_day_nomination_events`` (step
  ``nomination``: ``to_send`` prepared, ``sent`` marked as sent, ``confirmed`` with the
  quantity the agent confirmed). Recording an instruction sends nothing;

``beach_daily_quantities``: each revision of the seller's nomination for a gas day as received,
and of the allocation (the metered quantity), in the unit the contract is written in, typed by
a trader or imported, with the contract's book so book isolation applies (``db/book_scope``).
The newest revision of each is also written to ``contract_daily_deliveries`` (``nominated_mwh``,
which "My gas day" reads; ``allocated_mwh``, which delivery performance reads).

``beach_benchmark_values``: values of the benchmark a contract is priced on. A licensed
assessment enters only through the customer's own entitlement: typed by hand (who, when) or
imported from the customer's exported file (its name and SHA-256 are kept, not the file).
The product never fetches, embeds or ships a publisher's values. Firm-wide (no book): every
desk prices on the same published figure. Rows are never changed; a correction is a new
revision.

海滩交付记录：卖方提名（按修订保存）与基准价值（手工录入或由客户导出文件导入，保留来源）。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from eurogas_nexus.db.base import Base

ORIGINS = ("hand", "import")


class BeachDailyQuantityRecord(Base):
    """One revision of a nomination received or an allocation, for one gas day of a contract."""

    __tablename__ = "beach_daily_quantities"
    __table_args__ = (
        UniqueConstraint("contract_id", "gas_day", "kind", "revision",
                         name="uq_beach_daily_quantities_revision"),
        CheckConstraint("kind IN ('nomination', 'allocation')",
                        name="ck_beach_daily_quantities_kind"),
        CheckConstraint("origin IN ('hand', 'import')", name="ck_beach_daily_quantities_origin"),
        Index("ix_beach_daily_quantities_day", "contract_id", "gas_day", "kind"),
    )

    quantity_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    contract_id: Mapped[str] = mapped_column(String(128), nullable=False)
    #: ``nomination``: the seller's nomination as received; ``allocation``: metered.
    kind: Mapped[str] = mapped_column(String(12), nullable=False)
    #: The contract's book when the figure was recorded (book isolation).
    book_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    gas_day: Mapped[date] = mapped_column(Date, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    #: The quantity as the seller stated it, in ``quantity_unit`` (th/d, MWh/d, kWh/h).
    quantity: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    quantity_unit: Mapped[str] = mapped_column(String(8), nullable=False)
    quantity_mwh: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    #: When the figure reached the desk (the seller's message, the allocation report).
    received_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: ``hand``: typed by a trader; ``import``: read from a file or system.
    origin: Mapped[str] = mapped_column(String(8), nullable=False)
    recorded_by: Mapped[str] = mapped_column(String(128), nullable=False)
    recorded_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source_reference: Mapped[str | None] = mapped_column(String(256), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    #: A demonstration figure, never a seller's.
    simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False,
                                            server_default="false")


class BeachBenchmarkValueRecord(Base):
    """One value of a benchmark series for a gas day or a month (one revision)."""

    __tablename__ = "beach_benchmark_values"
    __table_args__ = (
        UniqueConstraint("series", "period", "revision",
                         name="uq_beach_benchmark_values_revision"),
        CheckConstraint("period_kind IN ('gas_day', 'month')",
                        name="ck_beach_benchmark_values_period_kind"),
        CheckConstraint("licence IN ('licensed', 'public')",
                        name="ck_beach_benchmark_values_licence"),
        CheckConstraint("origin IN ('hand', 'import')", name="ck_beach_benchmark_values_origin"),
        Index("ix_beach_benchmark_values_period", "series", "period"),
    )

    value_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    #: The series key a contract's terms name (``benchmark.series``).
    series: Mapped[str] = mapped_column(String(32), nullable=False)
    period_kind: Mapped[str] = mapped_column(String(8), nullable=False)
    #: ``2026-12-04`` for a gas day, ``2026-12`` for a month.
    period: Mapped[str] = mapped_column(String(10), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    #: A price unit the unit authority reads (``GBp/th``, ``EUR/MWh``).
    unit: Mapped[str] = mapped_column(String(16), nullable=False)
    licence: Mapped[str] = mapped_column(String(8), nullable=False)
    #: ``hand``: typed by a person; ``import``: read from the customer's exported file.
    origin: Mapped[str] = mapped_column(String(8), nullable=False)
    entered_by: Mapped[str] = mapped_column(String(128), nullable=False)
    entered_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: The imported file's name and SHA-256 (``name sha256:<hex>``); the file is not kept.
    source_file: Mapped[str | None] = mapped_column(String(256), nullable=True)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    #: A demonstration figure, never a published one.
    simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False,
                                            server_default="false")
