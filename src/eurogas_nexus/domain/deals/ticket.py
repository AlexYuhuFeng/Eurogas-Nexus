"""The ETRM ticket: a phone trade pre-filled in the ETRM's own fields (export ``etrm.ticket.v1``).

D44: a phone trade is recorded once in Nexus, and Nexus may pre-fill a ticket for
the ETRM to book; the ETRM's own controls decide whether it is booked, and Nexus never writes the
ETRM's books. This module is the export contract (a versioned id and documented columns, in the
style of the import contracts) and the rows and file it describes. It is framework-free; making a
ticket, recording it on the trades and auditing it is ``application/etrm_ticket``.

The column that matters most is ``external_reference``: our trade id (the deal key shown on the
blotter, for example ``OTC:P-1A2B3C4D5E``), keyed into the field the ETRM keeps as the external
reference. The ETRM's bookings export carries it back (``etrm.bookings.v1``
``external_reference``), and the booking then replaces the provisional trade one to one.

ETRM 预填单：电话交易按 ETRM 字段预填（导出契约 etrm.ticket.v1）；外部参考列为本系统交易编号。
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

FORMAT = "CSV, UTF-8 without a byte-order mark, header row, comma-separated, CRLF line ends"


@dataclass(frozen=True)
class ExportColumn:
    name: str
    required: bool
    description: str

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "required": self.required, "description": self.description}


@dataclass(frozen=True)
class ExportContract:
    """One versioned file shape Nexus writes for another system to read."""

    name: str
    version: int
    title: str
    goes_to: str
    key: str
    columns: tuple[ExportColumn, ...]
    notes: str = ""

    @property
    def contract_id(self) -> str:
        return f"{self.name}.v{self.version}"

    @property
    def headers(self) -> tuple[str, ...]:
        return tuple(column.name for column in self.columns)

    def as_dict(self) -> dict[str, Any]:
        return {
            "contract_id": self.contract_id,
            "name": self.name,
            "version": self.version,
            "title": self.title,
            "goes_to": self.goes_to,
            "key": self.key,
            "columns": [column.as_dict() for column in self.columns],
            "notes": self.notes,
            "format": FORMAT,
        }


def _c(name: str, required: bool, description: str) -> ExportColumn:
    return ExportColumn(name, required, description)


TICKET_CONTRACT = ExportContract(
    name="etrm.ticket",
    version=1,
    title="A pre-filled ETRM ticket for phone trades",
    goes_to="the ETRM's trade import (a file now; the ETRM's own import interface later). "
    "The ETRM's own controls decide whether each row is booked",
    key="external_reference (one row per trade)",
    columns=(
        _c("ticket_id", True, "The ticket the row was made in: one file, one id"),
        _c("external_reference", True, "Our trade id (the deal key on the blotter, for example "
           "OTC:P-1A2B3C4D5E), for the ETRM's external reference field. The ETRM's bookings "
           "export carries it back (etrm.bookings.v1 external_reference) and the booking then "
           "replaces the provisional trade one to one"),
        _c("resent", True, "YES when a ticket for this trade was made before (made again on "
           "purpose): the ETRM should not book it twice. Otherwise NO"),
        _c("source", True, "How the trade was done: PHONE"),
        _c("book_id", True, "Book (portfolio) the trade belongs in"),
        _c("trade_date", True, "Trade date, YYYY-MM-DD"),
        _c("trade_time", True, "When the trade was struck, ISO 8601 in UTC "
           "(2026-11-26T09:41:00Z)"),
        _c("trader", True, "The trader who did the trade"),
        _c("counterparty", True, "Counterparty short name, as typed when the trade was "
           "recorded"),
        _c("side", True, "BUY or SELL, from the desk's side"),
        _c("hub", True, "Delivery hub (TTF, THE, NBP, PEG, PSV, ZTP...)"),
        _c("product", True, "The delivery period as the desk names it (Dec-26, Q1-27, Cal-27, "
           "WD...)"),
        _c("delivery_start", True, "First gas day, YYYY-MM-DD"),
        _c("delivery_end", True, "Last gas day, YYYY-MM-DD (inclusive)"),
        _c("quantity", True, "Positive quantity as traded; the sign is the side"),
        _c("quantity_unit", True, "MW, MWh/d, th/d or MWh (total)"),
        _c("total_mwh", True, "The quantity over the whole period in MWh (a check figure)"),
        _c("price", True, "Deal price as traded"),
        _c("price_unit", True, "Price quote, EUR/MWh or GBp/th"),
        _c("currency", True, "Currency of the price, ISO 4217 (EUR, GBP)"),
        _c("instrument", True, "forward, spot, future, swap or option"),
        _c("physical", True, "YES for physical delivery, NO for financial"),
        _c("venue", False, "Where the trade was done: OTC for a bilateral trade, or the "
           "broker"),
        _c("call_reference", False, "The call's reference as the trader typed it (a recorder "
           "id, a line and time)"),
    ),
    notes="Only provisional phone trades are ticketed, each once; a ticket made again says so "
    "(resent YES) and is recorded. Nothing is written to the ETRM's books by Nexus.",
)


def _day(value: date | datetime | None) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        value = value.date()
    return value.isoformat()


def _instant(value: datetime | None) -> str:
    if value is None:
        return ""
    aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return aware.strftime("%Y-%m-%dT%H:%M:%SZ")


def _number(value: Decimal | None) -> str:
    if value is None:
        return ""
    text = format(Decimal(value).normalize(), "f")
    return "0" if text in {"-0", ""} else text


def ticket_row(trade: Any, *, ticket_id: str, resent: bool) -> dict[str, str]:
    """One trade (a captured deal's current version) as one row of the ticket."""

    return {
        "ticket_id": ticket_id,
        "external_reference": trade.deal_key,
        "resent": "YES" if resent else "NO",
        "source": "PHONE",
        "book_id": trade.book_id or "",
        "trade_date": _day(trade.trade_date),
        "trade_time": _instant(trade.trade_time_utc),
        "trader": trade.trader or "",
        "counterparty": trade.counterparty or "",
        "side": (trade.side or "").upper(),
        "hub": trade.hub,
        "product": trade.product,
        "delivery_start": _day(trade.delivery_start),
        "delivery_end": _day(trade.delivery_end),
        "quantity": _number(trade.volume),
        "quantity_unit": trade.volume_unit,
        "total_mwh": _number(trade.total_mwh),
        "price": _number(trade.price),
        "price_unit": trade.price_unit,
        "currency": trade.price_currency,
        "instrument": trade.instrument,
        "physical": "YES" if trade.physical else "NO",
        "venue": trade.venue or "",
        "call_reference": trade.call_reference or "",
    }  # fmt: skip


#: Columns typed by a person: a spreadsheet that opens the file must not run them as formulas.
_FREE_TEXT = ("trader", "counterparty", "venue", "call_reference")


def ticket_csv(rows: list[dict[str, str]]) -> bytes:
    """The ticket file: the contract's header and one row per trade (``FORMAT``)."""

    from eurogas_nexus.core.csv_safety import neutralise

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(TICKET_CONTRACT.headers)
    for row in rows:
        writer.writerow([neutralise(row[name]) if name in _FREE_TEXT else row[name]
                         for name in TICKET_CONTRACT.headers])
    return buffer.getvalue().encode("utf-8")


def ticket_file_name(ticket_id: str, made_at: datetime) -> str:
    """``etrm-ticket-20261126T094100Z-1a2b3c4d.csv``: sortable by time, unique by id."""

    aware = made_at.replace(tzinfo=UTC) if made_at.tzinfo is None else made_at.astimezone(UTC)
    return f"etrm-ticket-{aware.strftime('%Y%m%dT%H%M%SZ')}-{ticket_id[:8]}.csv"


__all__ = [
    "TICKET_CONTRACT",
    "ExportColumn",
    "ExportContract",
    "ticket_csv",
    "ticket_file_name",
    "ticket_row",
]
