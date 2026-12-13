"""Make the ETRM ticket for provisional phone trades and record it on each trade (ADR 44).

A phone trade is recorded once in Nexus (``deal_capture.enter_manual_deal`` with source
``phone``). Its ETRM ticket pre-fills the trade in the ETRM's own fields through the export
contract ``etrm.ticket.v1`` (``domain/deals/ticket``), with our trade id in the external
reference column so the ETRM's booking comes back paired one to one (``etrm.bookings.v1``).

Only a live, provisional phone trade is ticketed, and each once: a second ticket for the same
trade needs ``again`` (the file then says ``resent YES``) and is recorded too. Each trade keeps
the last ticket made for it (its id, when, by whom, the file's name, how many were made); its
``booking_state`` is not changed, because a ticket made is not a booking. Every ticket is
audited per trade in the same transaction: if the audit row cannot be written, no ticket is
recorded.

How the ticket reaches the ETRM is a :class:`TicketWriter`. Today it is a file
(:class:`FileTicketWriter`): the desk downloads it and the ETRM imports it. A direct connection
to the ETRM's own import interface is a second writer with the same method (see
:func:`ticket_writer`); nothing else changes. Either way the ETRM's own controls decide whether
a ticket is booked, and Nexus never edits, cancels or deletes a booking in the ETRM.

ETRM 预填单：仅为临时电话交易生成，每笔一次（再次生成须注明并记录）；
以文件交付，日后可改为直连接口。
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from eurogas_nexus.application.deal_capture import DealCaptureError, actor_of
from eurogas_nexus.domain.deals.ticket import (
    TICKET_CONTRACT,
    ticket_csv,
    ticket_file_name,
    ticket_row,
)

CONTRACT_ID = TICKET_CONTRACT.contract_id
#: At most this many trades in one ticket.
MAX_TRADES = 200


@dataclass(frozen=True)
class Ticket:
    """One ticket: its id, who made it and when, and its rows (``etrm.ticket.v1``)."""

    ticket_id: str
    made_at: datetime
    made_by: str
    rows: list[dict[str, str]]
    again: bool
    contract_id: str = CONTRACT_ID


@dataclass(frozen=True)
class TicketDelivery:
    """What a writer did with a ticket.

    A file writer returns the file (name, media type, bytes) for the desk to give the ETRM; a
    connection writer would return the ETRM's own acknowledgement in ``reference`` and no file.
    """

    channel: str  # file | connection
    reference: str
    file_name: str | None = None
    media_type: str | None = None
    content: bytes | None = None
    sha256: str | None = None


class TicketWriter(Protocol):
    """Delivers a ticket to the ETRM. ``channel`` is recorded with the ticket."""

    channel: str

    def deliver(self, ticket: Ticket) -> TicketDelivery: ...


@dataclass
class FileTicketWriter:
    """The ticket as a file in the contract's layout, for the ETRM's file import."""

    channel: str = field(default="file")

    def deliver(self, ticket: Ticket) -> TicketDelivery:
        content = ticket_csv(ticket.rows)
        name = ticket_file_name(ticket.ticket_id, ticket.made_at)
        return TicketDelivery(channel=self.channel, reference=name, file_name=name,
                              media_type="text/csv; charset=utf-8", content=content,
                              sha256=hashlib.sha256(content).hexdigest())


def ticket_writer() -> TicketWriter:
    """The writer the deployment uses.

    A direct connection plugs in here: a class with ``channel = "connection"`` whose
    ``deliver`` sends ``ticket.rows`` to the ETRM's own import interface (where the firm
    provides one, with credentials kept in Data sources) and returns the ETRM's acknowledgement
    as ``reference``, chosen by a deployment setting. The contract, the checks, the record on
    each trade and the audit stay as they are.
    """

    return FileTicketWriter()


def _refusals(records: dict[str, Any], keys: list[str]) -> list[dict[str, str]]:
    out = []
    for key in keys:
        record = records[key]
        if record.origin != "phone":
            out.append({"deal_key": key, "reason": "not_a_phone_trade"})
        elif record.status != "live":
            out.append({"deal_key": key, "reason": "cancelled"})
        elif (record.booking_state or "provisional") == "booked":
            out.append({"deal_key": key, "reason": "booked"})
    return out


def make_ticket(session, caller, deal_keys: list[str], *, again: bool = False,
                writer: TicketWriter | None = None, now: datetime | None = None
                ) -> dict[str, Any]:
    """Make one ETRM ticket for ``deal_keys`` and record it on each trade; audited.

    Refused as a whole, nothing recorded: a key not in the caller's books (``404
    deal_not_found``); a trade that is not a live, provisional phone trade (``409
    ticket_trade_not_eligible``, each with its reason: ``not_a_phone_trade``, ``cancelled`` or
    ``booked``); a trade ticketed before without ``again`` (``409 ticket_already_made``, each
    with when, by whom and the file).
    """

    from eurogas_nexus.db.models import CapturedDealRecord
    from eurogas_nexus.db.repositories.audit import record_audit_event

    now = now or datetime.now(UTC)
    actor = actor_of(caller)
    keys = list(dict.fromkeys(key.strip() for key in deal_keys if key and key.strip()))
    if not keys:
        raise DealCaptureError("ticket_no_trades", "choose the phone trades to ticket")
    if len(keys) > MAX_TRADES:
        raise DealCaptureError("ticket_too_many_trades",
                               f"at most {MAX_TRADES} trades in one ticket")
    found = {
        record.deal_key: record
        for record in session.query(CapturedDealRecord).filter(
            CapturedDealRecord.deal_key.in_(keys),
            CapturedDealRecord.superseded_at_utc.is_(None))
    }
    missing = [key for key in keys if key not in found]
    if missing:
        raise DealCaptureError("deal_not_found", "no such deal in your books", status=404,
                               deal_keys=missing)
    refused = _refusals(found, keys)
    if refused:
        raise DealCaptureError(
            "ticket_trade_not_eligible",
            "only a live phone trade the ETRM has not booked gets a ticket", status=409,
            trades=refused)
    made = [found[key] for key in keys if found[key].ticket_id]
    if made and not again:
        raise DealCaptureError(
            "ticket_already_made",
            "a ticket was made for this trade already; make it again only if the ETRM did not "
            "receive it (send again)", status=409,
            trades=[{"deal_key": record.deal_key, "ticket_id": record.ticket_id,
                     "ticket_made_at_utc": _iso(record.ticket_made_at_utc),
                     "ticket_made_by": record.ticket_made_by,
                     "ticket_file_name": record.ticket_file_name} for record in made])
    ticket_id = uuid.uuid4().hex
    rows = [ticket_row(found[key], ticket_id=ticket_id, resent=bool(found[key].ticket_id))
            for key in keys]
    ticket = Ticket(ticket_id=ticket_id, made_at=now, made_by=actor, rows=rows,
                    again=bool(made))
    delivery = (writer or ticket_writer()).deliver(ticket)
    trades = []
    for key in keys:
        record = found[key]
        resent = bool(record.ticket_id)
        record.ticket_id = ticket_id
        record.ticket_made_at_utc = now
        record.ticket_made_by = actor
        record.ticket_file_name = (delivery.file_name or delivery.reference)[:256]
        record.tickets_made = (record.tickets_made or 0) + 1
        trades.append({"deal_key": key, "resent": resent, "tickets_made": record.tickets_made})
        record_audit_event(
            session, event_type="desk.deal_capture", principal=actor,
            action="deals.etrm_ticket", resource=f"deal:{key}",
            outcome="made_again" if resent else "made", now_utc=now,
            detail=(f"{CONTRACT_ID} ticket {ticket_id} by {delivery.channel}: "
                    f"{delivery.file_name or delivery.reference}"
                    + (f" sha256 {delivery.sha256}" if delivery.sha256 else "")
                    + f"; {len(keys)} trade(s)" + ("; made again" if resent else ""))[:500],
        )
    session.flush()
    return {
        "ticket_id": ticket_id,
        "contract_id": CONTRACT_ID,
        "channel": delivery.channel,
        "reference": delivery.reference,
        "file_name": delivery.file_name,
        "media_type": delivery.media_type,
        "content": delivery.content.decode("utf-8") if delivery.content is not None else None,
        "sha256": delivery.sha256,
        "made_at_utc": now.isoformat(),
        "made_by": actor,
        "again": bool(made),
        "trades": trades,
    }


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return (value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
            ).isoformat()


__all__ = [
    "CONTRACT_ID",
    "FileTicketWriter",
    "Ticket",
    "TicketDelivery",
    "TicketWriter",
    "make_ticket",
    "ticket_writer",
]
