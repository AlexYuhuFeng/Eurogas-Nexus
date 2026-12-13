"""Give a trade its trader and book, link the decision behind it, keep look-alikes apart, and
say how the trades reach the desk (D44, slice 3: the Trades page).

A screen trade arrives with the trader and book its export or feed carries; a phone trade with
what the trader typed. A person may assign another trader or book while the ETRM has not booked
the trade: that is a new version of the trade (``assigned by``), audited, and a later export of
the same screen trade keeps it (``deal_capture.keep_assignment``). Once booked, the ETRM's
booking is the record and its trader and book are changed there, not here.

The decision behind a trade (an opportunity, or the contract whose approved hedge band the
trade serves) is what Nexus adds that the ETRM does not hold. It is set on the current version
(like a phone trade's call reference), kept on every later one, may be set or cleared on a
booked trade too, and is audited.

Two live trades of the day with the same counterparty, side, hub, delivery period, volume (MWh)
and price (per MWh) are shown as possibly the same trade twice (a trade on the feed and a phone
record of it), unless a trader said they are different trades (kept both).

Nothing here writes to the ETRM, places an order or books a trade (AGENTS.md rule 8).

交易分配：指定交易员与账簿（ETRM 预订前）、关联交易背后的决策、标记疑似重复的交易；不写入 ETRM。
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from eurogas_nexus.application.deal_capture import (
    DROP_DIR_ENV,
    DealCaptureError,
    _aware_utc,
    _require_book,
    actor_of,
    current_deals,
    price_per_mwh,
    store_deal,
)
from eurogas_nexus.domain.deals.record import CanonicalDeal

#: The decisions a trade may be linked to.
DECISION_KINDS = ("opportunity", "hedge_band")
#: Opportunity states a trade may be linked to: on the list, watched, or converted into a deal.
LINKABLE_OPPORTUNITY_STATES = ("actionable", "indicative", "watch", "converted")
#: How many decisions the Trades page offers to link (newest first).
MAX_DECISION_CHOICES = 40

Entitled = Callable[[str], bool]


def _current(session, deal_key: str):
    from eurogas_nexus.db.models import CapturedDealRecord

    return (
        session.query(CapturedDealRecord)
        .filter(CapturedDealRecord.deal_key == deal_key,
                CapturedDealRecord.superseded_at_utc.is_(None))
        .one_or_none()
    )


def canonical_of(record, *, trader: str, book_id: str | None,
                 entered_by_hand: Iterable[str]) -> CanonicalDeal:
    """A stored version as a canonical deal, with another trader and book (its terms as they
    are, so only what was assigned differs)."""

    return CanonicalDeal(
        venue=record.venue, venue_trade_id=record.venue_trade_id, leg_id=record.leg_id or "",
        trade_date=record.trade_date,
        trade_time_utc=(_aware_utc(record.trade_time_utc) if record.trade_time_utc else None),
        trader=trader, counterparty=record.counterparty or "", cleared=record.cleared,
        hub=record.hub, product=record.product, delivery_start=record.delivery_start,
        delivery_end=record.delivery_end, side=record.side, volume=Decimal(record.volume),
        volume_unit=record.volume_unit, total_mwh=Decimal(record.total_mwh),
        price=Decimal(record.price), price_currency=record.price_currency,
        price_unit=record.price_unit, physical=record.physical, instrument=record.instrument,
        fees=Decimal(record.fees) if record.fees is not None else None,
        fee_currency=record.fee_currency, status=record.status, book_id=book_id,
        origin=record.origin, source_file=record.file_name, source_line=record.line,
        entered_by_hand=tuple(sorted(set(entered_by_hand))),
    )  # fmt: skip


def _find_decision(session, kind: str, ref: str, entitled: Entitled | None):
    """The opportunity or hedge band a link names, if the caller may see it, else ``None``."""

    if kind == "opportunity":
        from eurogas_nexus.application.opportunities.listing import visible_to
        from eurogas_nexus.db.models import OpportunityRecord
        from eurogas_nexus.security.portfolio_scope import visible_book_ids

        row = session.get(OpportunityRecord, ref)
        if row is None or not visible_to(row, visible_book_ids(session),
                                         entitled or (lambda _family: True)):
            return None
        return row
    from eurogas_nexus.db.models import HedgeApprovalRecord

    # Book scope applies through the ORM: a contract outside the caller's books is not found.
    return session.get(HedgeApprovalRecord, ref)


def assign_trade(
    session,
    caller,
    deal_key: str,
    *,
    trader: str | None = None,
    book: str | None = None,
    decision_kind: str | None = None,
    decision_ref: str | None = None,
    clear_decision: bool = False,
    keep_apart_from: list[str] | None = None,
    entitled: Entitled | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Assign a live trade's trader and book, link or clear its decision, or keep look-alikes
    apart; one audit row says what changed.

    A trader or book change needs a trade the ETRM has not booked (``409
    trade_booked_in_etrm``) and a book of the caller's (``book_not_in_scope``); it is a new
    version. A decision must exist and be visible to the caller (``404 decision_not_found``).
    A cancelled trade is not assigned (``409 trade_not_live``).
    """

    from eurogas_nexus.db.repositories.audit import record_audit_event

    now = now or datetime.now(UTC)
    actor = actor_of(caller)
    trader = (trader or "").strip()[:128] or None
    book = (book or "").strip() or None
    kind = (decision_kind or "").strip() or None
    ref = (decision_ref or "").strip()[:128] or None
    apart = sorted({key.strip() for key in keep_apart_from or [] if key and key.strip()})
    if not (trader or book or kind or clear_decision or apart):
        raise DealCaptureError("assignment_empty",
                               "say the trader, the book, the decision or the trade kept apart")
    if kind is not None and (kind not in DECISION_KINDS or not ref):
        raise DealCaptureError("decision_kind_unknown",
                               "a decision is an opportunity or a hedge band, with its id",
                               kinds=list(DECISION_KINDS))
    current = _current(session, deal_key)
    if current is None:
        raise DealCaptureError("deal_not_found", "no such deal in your books", status=404)
    if current.status != "live":
        raise DealCaptureError("trade_not_live", "a cancelled trade is not assigned",
                               status=409)
    changed: list[str] = []
    ticket_made_before = False
    trader = None if trader == current.trader else trader
    book = None if book == (current.book_id or None) else book
    if trader or book:
        if (current.booking_state or "provisional") == "booked":
            raise DealCaptureError(
                "trade_booked_in_etrm",
                "the ETRM has booked this trade: its trader and book are changed in the ETRM",
                status=409, etrm_booking_id=current.etrm_booking_id)
        if book:
            _require_book(session, book)
        fields = set(current.entered_by_hand or [])
        if trader:
            fields.add("trader")
            changed.append(f"trader {current.trader} -> {trader}")
        if book:
            fields.add("book")
            changed.append(f"book {current.book_id} -> {book}")
        ticket_made_before = current.ticket_id is not None
        deal = canonical_of(current, trader=trader or current.trader,
                            book_id=book or current.book_id, entered_by_hand=fields)
        outcome = store_deal(session, deal, entered_by=actor, now=now, file_id=current.file_id,
                             reason=f"assigned by {actor}: " + ", ".join(changed))
        if outcome == "held_elsewhere":  # pragma: no cover - the caller sees the trade
            raise DealCaptureError("held_elsewhere", "this trade id is held in another book",
                                   status=409)
        from eurogas_nexus.application.etrm_bookings import refresh_booking_states

        # The new version pairs with the ETRM's bookings as the earlier one did.
        refresh_booking_states(session, {current.trade_date}, now=now)
        current = _current(session, deal_key)
    if kind is not None:
        if _find_decision(session, kind, ref, entitled) is None:
            raise DealCaptureError("decision_not_found",
                                   f"no {kind.replace('_', ' ')} {ref!r} in your books",
                                   status=404, kind=kind, ref=ref)
        if (current.decision_kind, current.decision_ref) != (kind, ref):
            current.decision_kind, current.decision_ref = kind, ref
            current.decision_linked_by, current.decision_linked_at_utc = actor, now
            changed.append(f"decision {kind} {ref}")
    elif clear_decision and current.decision_kind:
        changed.append(f"decision {current.decision_kind} {current.decision_ref} cleared")
        current.decision_kind = current.decision_ref = None
        current.decision_linked_by = current.decision_linked_at_utc = None
    if apart:
        for key in apart:
            other = None if key == deal_key else _current(session, key)
            if other is None or other.trade_date != current.trade_date:
                raise DealCaptureError("deal_not_found",
                                       f"no other trade {key!r} of the same day in your books",
                                       status=404)
        added = keep_apart(session, deal_key, apart)
        if added:
            changed.append("kept apart from " + ", ".join(added))
    session.flush()
    if changed:
        record_audit_event(
            session, event_type="desk.deal_capture", principal=actor, action="deals.assign",
            resource=f"deal:{deal_key}", outcome="assigned", now_utc=now,
            detail="; ".join(changed)[:500],
        )
    current = _current(session, deal_key)
    from eurogas_nexus.application.deal_capture import decision_of

    return {
        "deal_key": deal_key,
        "outcome": "assigned" if changed else "unchanged",
        "changed": changed,
        "trader": current.trader,
        "book_id": current.book_id,
        "version": current.version,
        "decision": decision_of(current),
        "kept_beside": list(current.kept_beside or []),
        # The ETRM ticket was made with the earlier trader or book: make it again.
        "ticket_made_before": ticket_made_before,
    }


def keep_apart(session, deal_key: str, others: list[str]) -> list[str]:
    """Record on both sides that ``deal_key`` and each of ``others`` are different trades
    (kept both); returns the keys newly recorded."""

    current = _current(session, deal_key)
    if current is None:
        return []
    added: list[str] = []
    for key in others:
        other = _current(session, key)
        if other is None or key == deal_key:
            continue
        mine = list(current.kept_beside or [])
        if key not in mine:
            current.kept_beside = sorted([*mine, key])
            added.append(key)
        theirs = list(other.kept_beside or [])
        if deal_key not in theirs:
            other.kept_beside = sorted([*theirs, deal_key])
    session.flush()
    return added


# ----------------------------------------------------------------------------- reading


def lookalike_key(record) -> tuple:
    """What makes two trades of a day look like the same trade (as the phone-trade duplicate
    guard compares them)."""

    return (
        (record.counterparty or "").strip().casefold(), record.side, record.hub,
        record.delivery_start, record.delivery_end, Decimal(record.total_mwh),
        record.price_currency, price_per_mwh(record),
    )


def same_trade_twice(records) -> dict[str, list[str]]:
    """Per live trade, the other live trades of the day that look the same and that nobody
    kept apart: possibly the same trade twice (on the feed and recorded by phone)."""

    groups: dict[tuple, list] = {}
    for record in records:
        if record.status == "live":
            groups.setdefault(lookalike_key(record), []).append(record)
    out: dict[str, list[str]] = {}
    for group in groups.values():
        if len(group) < 2:
            continue
        for record in group:
            apart = set(record.kept_beside or [])
            same = sorted(other.deal_key for other in group
                          if other.deal_key != record.deal_key
                          and other.deal_key not in apart
                          and record.deal_key not in set(other.kept_beside or []))
            if same:
                out[record.deal_key] = same
    return out


def trade_feeds(session) -> dict[str, Any]:
    """How trades reach the desk now: the venues' trade feeds (none is connected in this
    release: ``feeds`` stays empty until a feed connector reports here, each as ``{"name",
    "state": "live" | "delayed", "last_trade_at_utc"}``), whether the watched folder is set,
    and when the last export file of the caller's books was read."""

    from sqlalchemy import func

    from eurogas_nexus.db.models import DealImportFileRecord

    last = session.query(func.max(DealImportFileRecord.received_at_utc)).scalar()
    return {
        "feeds": [],
        "watched_folder": bool(os.environ.get(DROP_DIR_ENV, "").strip()),
        "last_file_at_utc": _aware_utc(last).isoformat() if last else None,
    }


def decision_labels(session, decisions: Iterable[tuple[str, str]],
                    entitled: Entitled | None = None) -> dict[str, str]:
    """``"<kind>:<ref>"`` -> the decision's name in words, for the decisions the caller may see
    (an opportunity's claim and period; a hedge band's contract name). No figures."""

    from eurogas_nexus.db.models import UpstreamResourceContractRecord

    out: dict[str, str] = {}
    for kind, ref in set(decisions):
        row = _find_decision(session, kind, ref, entitled)
        if row is None:
            continue
        if kind == "opportunity":
            out[f"{kind}:{ref}"] = f"{row.claim_text} {row.period_label}".strip()[:200]
        else:
            contract = session.get(UpstreamResourceContractRecord, ref)
            out[f"{kind}:{ref}"] = (contract.contract_name if contract else ref)[:200]
    return out


def decision_choices(session, entitled: Entitled | None = None) -> list[dict[str, str]]:
    """The decisions a trade may be linked to: the caller's opportunities on the list, watched
    or converted (newest first), then the approved hedge bands of the caller's contracts."""

    from eurogas_nexus.application.opportunities.listing import visible_to
    from eurogas_nexus.db.models import (
        HedgeApprovalRecord,
        OpportunityRecord,
        UpstreamResourceContractRecord,
    )
    from eurogas_nexus.security.portfolio_scope import visible_book_ids

    books = visible_book_ids(session)
    allowed = entitled or (lambda _family: True)
    choices: list[dict[str, str]] = []
    rows = (
        session.query(OpportunityRecord)
        .filter(OpportunityRecord.state.in_(LINKABLE_OPPORTUNITY_STATES))
        .order_by(OpportunityRecord.last_changed_utc.desc())
        .limit(MAX_DECISION_CHOICES * 3)
        .all()
    )
    for row in rows:
        if len(choices) >= MAX_DECISION_CHOICES:
            break
        if visible_to(row, books, allowed):
            choices.append({"kind": "opportunity", "ref": row.opportunity_id,
                            "label": f"{row.claim_text} {row.period_label}".strip()[:200]})
    names = {row.contract_id: row.contract_name
             for row in session.query(UpstreamResourceContractRecord).all()}
    for band in session.query(HedgeApprovalRecord).order_by(HedgeApprovalRecord.contract_id):
        choices.append({"kind": "hedge_band", "ref": band.contract_id,
                        "label": names.get(band.contract_id, band.contract_id)[:200]})
    return choices


def with_trades_page(session, data: dict[str, Any], *, day: date,
                     entitled: Entitled | None = None) -> dict[str, Any]:
    """The blotter's answer with what the Trades page adds: per trade the look-alikes (same
    trade twice) and the linked decision's name, the decisions to link, and the trade feeds."""

    records = current_deals(session, day=day)
    twice = same_trade_twice(records)
    labels = decision_labels(
        session,
        [(row["decision"]["kind"], row["decision"]["ref"]) for row in data["deals"]
         if row.get("decision")],
        entitled,
    )
    for row in data["deals"]:
        row["same_as"] = twice.get(row["deal_key"], [])
        if row.get("decision"):
            row["decision"]["label"] = labels.get(
                f"{row['decision']['kind']}:{row['decision']['ref']}")
    data["counts"]["same_twice"] = sum(1 for row in data["deals"] if row["same_as"])
    data["choices"]["decisions"] = decision_choices(session, entitled)
    data["feeds"] = trade_feeds(session)
    return data
