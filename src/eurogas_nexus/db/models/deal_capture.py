"""Deals captured from exchange exports and by hand, the files they came from, the day's close.

``captured_deals`` keeps every version of a deal (one row per version): a repeated export of
the same trade adds nothing, a correction or a cancellation adds a version and marks the
earlier one superseded; nothing is deleted. Money and volume are exact decimals. Each row
says where it came from (file and line, or entered by hand, by whom). These are the desk's
own provisional copy of the day's trades; the ETRM stays the sole record (D44):
``booking_state`` says whether the ETRM has booked a trade (``booked``, with its deal number
and when) or not yet (``provisional``, the default). A phone trade (``origin`` ``phone``) carries
its call reference, and the ``ticket_*`` fields say when a pre-filled ETRM ticket was made for
it (``etrm.ticket.v1``), by whom and in which file; a ticket made does not change
``booking_state``. The ``decision_*`` fields link a trade to the decision behind it (an
opportunity or a hedge band), and ``kept_beside`` names look-alike trades a trader kept as
different trades (both only in Nexus; the ETRM does not hold them).

``etrm_bookings`` holds every booking read from the ETRM (``etrm.bookings.v1``), one row per
system and ETRM deal number; a cancelled booking keeps its row.

``deal_day_closes`` records that a business day was closed for a book: who closed it, when,
and the end-of-day differences they acknowledged, with the figures the daily pack used.
``daily_packs`` holds the files of a pack queued for e-mail until it is sent.
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from eurogas_nexus.db.base import Base


class DealImportFileRecord(Base):
    """One export file received (upload or watched folder) and what it gave."""

    __tablename__ = "deal_import_files"

    file_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    file_name: Mapped[str] = mapped_column(String(256), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    format_name: Mapped[str] = mapped_column(String(64), nullable=False)
    #: The book the file was imported into (rows may name their own).
    book_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    origin: Mapped[str] = mapped_column(String(16), nullable=False)  # upload | folder
    received_by: Mapped[str] = mapped_column(String(128), nullable=False)
    received_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rows_total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_new: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_amended: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_cancelled: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_duplicate: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rows_unreadable: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class DealImportProblemRecord(Base):
    """A row of an export that could not be read, with the reason (shown, never dropped)."""

    __tablename__ = "deal_import_problems"
    __table_args__ = (Index("ix_deal_import_problems_day", "business_date"),)

    problem_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    file_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    file_name: Mapped[str] = mapped_column(String(256), nullable=False)
    line: Mapped[int] = mapped_column(Integer, nullable=False)
    reason_code: Mapped[str] = mapped_column(String(48), nullable=False)
    message: Mapped[str] = mapped_column(String(500), nullable=False)
    field_name: Mapped[str | None] = mapped_column(String(48), nullable=True)
    raw_value: Mapped[str | None] = mapped_column(String(200), nullable=True)
    raw_row: Mapped[str] = mapped_column(String(2000), nullable=False, default="")
    book_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: The day the file was received (a row that could not be read has no trade date).
    business_date: Mapped[date] = mapped_column(Date, nullable=False)
    recorded_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: Set when a later file or a manual entry supplied the deal (the row is then history).
    resolved_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                              nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)


class CapturedDealRecord(Base):
    """One version of one captured deal; the newest unsuperseded version is current."""

    __tablename__ = "captured_deals"
    __table_args__ = (
        UniqueConstraint("deal_key", "version", name="uq_captured_deals_version"),
        Index("ix_captured_deals_day", "trade_date", "superseded_at_utc"),
        Index("ix_captured_deals_key", "deal_key"),
    )

    version_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    deal_key: Mapped[str] = mapped_column(String(200), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # live | cancelled
    venue: Mapped[str] = mapped_column(String(32), nullable=False)
    venue_trade_id: Mapped[str] = mapped_column(String(128), nullable=False)
    leg_id: Mapped[str] = mapped_column(String(16), nullable=False, default="")
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    trade_time_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                            nullable=True)
    trader: Mapped[str] = mapped_column(String(128), nullable=False)
    counterparty: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    cleared: Mapped[bool] = mapped_column(Boolean, nullable=False)
    hub: Mapped[str] = mapped_column(String(16), nullable=False)
    product: Mapped[str] = mapped_column(String(32), nullable=False)
    delivery_start: Mapped[date] = mapped_column(Date, nullable=False)
    delivery_end: Mapped[date] = mapped_column(Date, nullable=False)
    side: Mapped[str] = mapped_column(String(4), nullable=False)
    volume: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    volume_unit: Mapped[str] = mapped_column(String(16), nullable=False)
    total_mwh: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(28, 10), nullable=False)
    price_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    price_unit: Mapped[str] = mapped_column(String(16), nullable=False)
    physical: Mapped[bool] = mapped_column(Boolean, nullable=False)
    instrument: Mapped[str] = mapped_column(String(16), nullable=False)
    fees: Mapped[Decimal | None] = mapped_column(Numeric(28, 10), nullable=True)
    fee_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    book_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    origin: Mapped[str] = mapped_column(String(8), nullable=False)  # file | manual
    file_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    file_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: The fields a person typed for a manual deal (rule 19: the result says so).
    entered_by_hand: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    entered_by: Mapped[str] = mapped_column(String(128), nullable=False)
    recorded_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    superseded_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                               nullable=True)
    change_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    #: ``provisional`` until a stored ETRM booking matches the trade, then ``booked``.
    booking_state: Mapped[str] = mapped_column(String(16), nullable=False,
                                               default="provisional",
                                               server_default="provisional")
    #: The ETRM's deal number of the booking that matched the trade (or that it was taken from).
    etrm_booking_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: When the ETRM booked it (as the ETRM states, else when Nexus first read the booking).
    booked_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                           nullable=True)
    #: A phone trade's call reference as the trader typed it (free text; ``origin`` ``phone``).
    call_reference: Mapped[str | None] = mapped_column(String(200), nullable=True)
    #: The last ETRM ticket made for the trade (``etrm.ticket.v1``): its id, when, by whom and
    #: the file's name. Kept apart from ``booking_state``: a ticket made is not a booking.
    ticket_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ticket_made_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                                nullable=True)
    ticket_made_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ticket_file_name: Mapped[str | None] = mapped_column(String(256), nullable=True)
    #: How many tickets were made for the trade (more than one only when made again).
    tickets_made: Mapped[int] = mapped_column(Integer, nullable=False, default=0,
                                              server_default="0")
    #: The decision behind the trade, which the ETRM does not hold (D44, item 3):
    #: ``opportunity`` (an opportunity's id) or ``hedge_band`` (the contract whose approved
    #: hedge band the trade serves), who linked it and when. Kept on every later version.
    decision_kind: Mapped[str | None] = mapped_column(String(16), nullable=True)
    decision_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    decision_linked_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    decision_linked_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                                    nullable=True)
    #: Trades of the day that look the same as this one and that a trader said are different
    #: trades (kept both): no longer shown as the same trade twice. Kept on every later version.
    kept_beside: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)


class EtrmBookingRecord(Base):
    """One booking as the ETRM holds it, read through ``etrm.bookings.v1`` (never written to
    the ETRM). Matched one to one with a captured trade by the references it carries."""

    __tablename__ = "etrm_bookings"
    __table_args__ = (
        Index("ix_etrm_bookings_day", "trade_date"),
        Index("ix_etrm_bookings_external", "external_reference"),
        Index("ix_etrm_bookings_venue_ref", "venue_reference"),
    )

    #: ``<system>:<booking_id>``: the row's key on every re-read.
    booking_key: Mapped[str] = mapped_column(String(96), primary_key=True)
    system: Mapped[str] = mapped_column(String(16), nullable=False)
    #: The ETRM's own deal number.
    booking_id: Mapped[str] = mapped_column(String(64), nullable=False)
    book_id: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # booked | cancelled
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    trade_time_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                            nullable=True)
    trader: Mapped[str] = mapped_column(String(128), nullable=False, default="", server_default="")
    counterparty: Mapped[str] = mapped_column(
        String(160),
        nullable=False,
        default="",
        server_default="",
    )
    venue: Mapped[str] = mapped_column(String(32), nullable=False, default="", server_default="")
    #: The venue's trade id, where the ETRM carries it.
    venue_reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    #: The Nexus trade id (deal key) the ETRM carries in its external reference field.
    external_reference: Mapped[str | None] = mapped_column(String(200), nullable=True)
    hub: Mapped[str] = mapped_column(String(16), nullable=False)
    product: Mapped[str] = mapped_column(String(32), nullable=False)
    delivery_start: Mapped[date] = mapped_column(Date, nullable=False)
    delivery_end: Mapped[date] = mapped_column(Date, nullable=False)
    side: Mapped[str] = mapped_column(String(4), nullable=False)
    volume: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    volume_unit: Mapped[str] = mapped_column(String(16), nullable=False)
    total_mwh: Mapped[Decimal] = mapped_column(Numeric(20, 6), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(28, 10), nullable=False)
    price_unit: Mapped[str] = mapped_column(String(16), nullable=False)
    price_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    #: When the ETRM says it booked the trade (optional in the file).
    booked_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                           nullable=True)
    content_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    #: The file the booking was last read from.
    file_name: Mapped[str] = mapped_column(String(256), nullable=False)
    first_read_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True),
                                                        nullable=False)
    changed_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_read_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DealDayCloseRecord(Base):
    """A business day closed for one book, with the differences a named person acknowledged."""

    __tablename__ = "deal_day_closes"
    __table_args__ = (Index("ix_deal_day_closes_day", "business_date", "book_id"),)

    close_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    business_date: Mapped[date] = mapped_column(Date, nullable=False)
    book_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    closed_by: Mapped[str] = mapped_column(String(128), nullable=False)
    closed_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    etrm_file_name: Mapped[str] = mapped_column(String(256), nullable=False)
    etrm_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    #: Every difference listed at the close, each with its acknowledgement.
    differences: Mapped[list] = mapped_column(JSON, nullable=False)
    #: Per deal key, the deal's value at the close's marks (decimal text), for the next day's
    #: P&L; and the day's P&L by trader and hub (decimal text).
    figures: Mapped[dict] = mapped_column(JSON, nullable=False)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    superseded_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                               nullable=True)


class DealPositionKindRecord(Base):
    """A person's choice that a captured deal counts as physical or financial (entered by hand).

    Overrides the rule file (``reference_data/desk/position_kinds.toml``) for that deal key in
    every version; a later choice supersedes it and the earlier one is kept.
    """

    __tablename__ = "deal_position_kinds"
    __table_args__ = (Index("ix_deal_position_kinds_key", "deal_key", "superseded_at_utc"),)

    choice_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    deal_key: Mapped[str] = mapped_column(String(200), nullable=False)
    book_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # physical | financial
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    entered_by: Mapped[str] = mapped_column(String(128), nullable=False)
    entered_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    superseded_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                               nullable=True)


class DailyPackRecord(Base):
    """The files of one daily pack queued for e-mail (attached when the outbox row is sent)."""

    __tablename__ = "daily_packs"

    pack_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    notification_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    business_date: Mapped[date] = mapped_column(Date, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # management | risk
    language: Mapped[str] = mapped_column(String(8), nullable=False)
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)  # click | schedule
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: The books the pack's figures cover (the generating person's or the service's scope).
    scope_note: Mapped[str] = mapped_column(String(500), nullable=False)
    warnings: Mapped[list] = mapped_column(JSON, nullable=False)
    pdf: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    xlsx: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    sent_at_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
