"""The ETRM ticket's file and its writer (D44, slice 2).

The file follows the export contract ``etrm.ticket.v1`` column for column, typed text cannot run
as a spreadsheet formula, and the writer is one small interface: a connection writer takes the
file writer's place and the record on the trade stays the same. Names are invented.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application.deal_capture import enter_manual_deal
from eurogas_nexus.application.etrm_ticket import (
    FileTicketWriter,
    Ticket,
    TicketDelivery,
    make_ticket,
    ticket_writer,
)
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import CapturedDealRecord, TradingBookRecord
from eurogas_nexus.domain.deals.ticket import (
    TICKET_CONTRACT,
    ticket_csv,
    ticket_file_name,
    ticket_row,
)

NOW = datetime(2026, 11, 26, 9, 45, tzinfo=UTC)
CALLER = SimpleNamespace(principal=SimpleNamespace(name="trader.a"))


def _trade(**changes):
    values = dict(
        deal_key="OTC:P-1", book_id="desk-a", trade_date=date(2026, 11, 26),
        trade_time_utc=datetime(2026, 11, 26, 9, 41, tzinfo=UTC), trader="trader.a",
        counterparty="Northwind Gas Trading", side="buy", hub="NBP", product="Q1-27",
        delivery_start=date(2027, 1, 1), delivery_end=date(2027, 3, 31),
        volume=Decimal("2000.000000"), volume_unit="th/d", total_mwh=Decimal("5275.279263"),
        price=Decimal("95.1000000000"), price_unit="GBp/th", price_currency="GBP",
        instrument="forward", physical=True, venue="OTC", call_reference=None,
    )  # fmt: skip
    values.update(changes)
    return SimpleNamespace(**values)


def test_the_file_follows_the_contract_column_for_column():
    rows = [ticket_row(_trade(), ticket_id="t1", resent=False)]
    text = ticket_csv(rows).decode("utf-8")
    assert not text.startswith("﻿") and text.endswith("\r\n")
    read = list(csv.DictReader(io.StringIO(text)))
    assert tuple(read[0]) == TICKET_CONTRACT.headers
    row = read[0]
    assert row["external_reference"] == "OTC:P-1" and row["side"] == "BUY"
    # Exact decimals, no float, no trailing zeros; the hub's own units as traded.
    assert (row["quantity"], row["quantity_unit"], row["total_mwh"]) == ("2000", "th/d",
                                                                         "5275.279263")
    assert (row["price"], row["price_unit"], row["currency"]) == ("95.1", "GBp/th", "GBP")
    assert row["trade_time"] == "2026-11-26T09:41:00Z" and row["resent"] == "NO"
    assert TICKET_CONTRACT.contract_id == "etrm.ticket.v1"
    assert ticket_file_name("0123456789abcdef", NOW) == "etrm-ticket-20261126T094500Z-01234567.csv"


def test_typed_text_cannot_run_as_a_formula():
    row = ticket_row(_trade(counterparty="=HYPERLINK(1)", call_reference="+44 line"),
                     ticket_id="t1", resent=True)
    read = next(csv.DictReader(io.StringIO(ticket_csv([row]).decode("utf-8"))))
    assert read["counterparty"] == "'=HYPERLINK(1)"
    assert read["call_reference"] == "'+44 line"
    assert read["resent"] == "YES"


@dataclass
class _Connection:
    """A stand-in for the ETRM's own import interface: it keeps what it was sent."""

    channel: str = "connection"
    sent: list | None = None

    def deliver(self, ticket: Ticket) -> TicketDelivery:
        self.sent = list(ticket.rows)
        return TicketDelivery(channel=self.channel, reference="ETRM-ACK-77")


def test_a_connection_takes_the_file_writers_place_and_the_trade_records_it():
    assert isinstance(ticket_writer(), FileTicketWriter)
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(TradingBookRecord(
            book_id="desk-a", name="DESK-A", legal_entity="EGN-A", region="europe",
            business="gas", base_currency="EUR", commodities=["gas"], active=True,
            updated_by="test", updated_at_utc=NOW))
        session.flush()
        key = enter_manual_deal(session, CALLER, {
            "book": "desk-a", "counterparty": "Northwind Gas Trading", "hub": "TTF",
            "product": "Dec-26", "side": "buy", "volume": "5", "volume_unit": "MW",
            "price": "31.25", "price_unit": "EUR/MWh"}, source="phone", now=NOW)["deal_key"]
        writer = _Connection()
        answer = make_ticket(session, CALLER, [key], writer=writer, now=NOW)
        assert answer["channel"] == "connection" and answer["content"] is None
        assert answer["reference"] == "ETRM-ACK-77"
        assert [row["external_reference"] for row in writer.sent] == [key]
        stored = session.query(CapturedDealRecord).filter_by(
            deal_key=key, superseded_at_utc=None).one()
        assert stored.ticket_file_name == "ETRM-ACK-77" and stored.tickets_made == 1
        assert stored.booking_state == "provisional"
        # Recorded when the call ends: the trade's time is when it was recorded.
        assert stored.trade_time_utc.replace(tzinfo=UTC) == NOW
