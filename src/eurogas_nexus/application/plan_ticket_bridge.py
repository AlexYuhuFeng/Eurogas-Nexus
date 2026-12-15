"""Reviewed Optimization Action -> Draft ``etrm.ticket.v1`` Pre-Fill Bridge.

Strict ``AGENTS.md`` Rule 8 / D44 boundary:
* Never executes orders, never submits nominations, never writes to an ETRM.
* Requires an explicit human reviewer (``reviewed_by``) before generating a draft CSV.
* Emits rows strictly matching :data:`eurogas_nexus.domain.deals.ticket.TICKET_CONTRACT`
  (``etrm.ticket.v1``) so a trader can inspect and import the pre-filled file into the firm's
  own ETRM, where the ETRM's controls decide whether each row is booked.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Literal

from eurogas_nexus.domain.deals.ticket import (
    TICKET_CONTRACT,
    ticket_csv,
    ticket_file_name,
)
from eurogas_nexus.optimization.whole_book import Action


@dataclass(frozen=True, slots=True)
class DraftTradeAction:
    """One human-reviewed trade recommendation (hub trade, storage hedge, or LNG hedge)."""

    side: Literal["BUY", "SELL"]
    hub: str
    first_day: date
    last_day: date
    mwh_per_day: float
    price_per_mwh: float
    currency: str = "EUR"
    instrument: str = "forward"
    physical: bool = True
    venue: str = "OTC"
    reference_note: str = ""

    def __post_init__(self) -> None:
        if self.side not in ("BUY", "SELL"):
            raise ValueError("side must be 'BUY' or 'SELL'")
        if self.last_day < self.first_day:
            raise ValueError("last_day must be on or after first_day")
        if self.mwh_per_day <= 0.0:
            raise ValueError("mwh_per_day must be strictly positive")


@dataclass(frozen=True, slots=True)
class DraftPlanTicket:
    """Human-reviewed draft ETRM ticket artifact conforming to ``etrm.ticket.v1``."""

    contract_id: str
    ticket_id: str
    file_name: str
    reviewed_by: str
    row_count: int
    rows: tuple[dict[str, str], ...]
    csv_bytes: bytes
    human_review_required: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "contract_id": self.contract_id,
            "ticket_id": self.ticket_id,
            "file_name": self.file_name,
            "reviewed_by": self.reviewed_by,
            "row_count": self.row_count,
            "rows": list(self.rows),
            "human_review_required": self.human_review_required,
        }


def whole_book_actions_to_draft_trades(
    actions: Sequence[Action], *, currency: str = "EUR", venue: str = "OTC"
) -> tuple[DraftTradeAction, ...]:
    """Extract hub buy/sell actions from a Whole-Book ``Plan.actions`` list as draft trades."""

    drafts: list[DraftTradeAction] = []
    for action in actions:
        if action.kind not in ("buy", "sell") or action.mwh_per_day <= 0.0:
            continue
        drafts.append(
            DraftTradeAction(
                side="BUY" if action.kind == "buy" else "SELL",
                hub=action.where,
                first_day=action.first_day,
                last_day=action.last_day,
                mwh_per_day=action.mwh_per_day,
                price_per_mwh=action.price_per_mwh,
                currency=currency,
                instrument="spot" if action.first_day == action.last_day else "forward",
                physical=True,
                venue=venue,
                reference_note=action.label or f"whole-book {action.kind}",
            )
        )
    return tuple(drafts)


def _product_label(first_day: date, last_day: date) -> str:
    if first_day == last_day:
        return f"D-{first_day.isoformat()}"
    if first_day.year == last_day.year and first_day.month == last_day.month:
        return first_day.strftime("%b-%y")
    return f"{first_day.isoformat()}..{last_day.isoformat()}"


def _fmt_dec(value: float, places: int = 4) -> str:
    d = Decimal(f"{value:.{places}f}").normalize()
    text = format(d, "f")
    return "0" if text in {"-0", ""} else text


def draft_etrm_ticket_from_plan_actions(
    actions: Sequence[DraftTradeAction],
    *,
    ticket_id: str,
    book_id: str,
    trader: str,
    counterparty: str,
    reviewed_by: str,
    trade_time_utc: datetime,
    resent: bool = False,
) -> DraftPlanTicket:
    """Render reviewed optimization actions into a draft ``etrm.ticket.v1`` CSV file.

    Raises:
        ValueError: If ``reviewed_by``, ``ticket_id``, ``book_id``, or ``actions`` is empty.
    """

    if not reviewed_by.strip():
        raise ValueError(
            "reviewed_by is required: a person must review before pre-filling a ticket"
        )
    if not ticket_id.strip() or not book_id.strip():
        raise ValueError("ticket_id and book_id are required")
    if not actions:
        raise ValueError("at least one reviewed trade action is required")

    aware = (
        trade_time_utc.replace(tzinfo=UTC)
        if trade_time_utc.tzinfo is None
        else trade_time_utc.astimezone(UTC)
    )
    trade_date_str = aware.date().isoformat()
    trade_time_str = aware.strftime("%Y-%m-%dT%H:%M:%SZ")

    rows: list[dict[str, str]] = []
    for idx, item in enumerate(actions, start=1):
        n_days = (item.last_day - item.first_day).days + 1
        total_mwh = item.mwh_per_day * n_days
        price_unit = "GBp/th" if item.currency.upper() == "GBP" else f"{item.currency.upper()}/MWh"
        rows.append(
            {
                "ticket_id": ticket_id.strip(),
                "external_reference": f"PLAN:{ticket_id.strip()}:{idx:03d}",
                "resent": "YES" if resent else "NO",
                "source": "PLAN_DRAFT",
                "book_id": book_id.strip(),
                "trade_date": trade_date_str,
                "trade_time": trade_time_str,
                "trader": trader.strip(),
                "counterparty": counterparty.strip(),
                "side": item.side,
                "hub": item.hub.strip().upper(),
                "product": _product_label(item.first_day, item.last_day),
                "delivery_start": item.first_day.isoformat(),
                "delivery_end": item.last_day.isoformat(),
                "quantity": _fmt_dec(item.mwh_per_day, 3),
                "quantity_unit": "MWh/d",
                "total_mwh": _fmt_dec(total_mwh, 3),
                "price": _fmt_dec(item.price_per_mwh, 4),
                "price_unit": price_unit,
                "currency": item.currency.upper(),
                "instrument": item.instrument,
                "physical": "YES" if item.physical else "NO",
                "venue": item.venue.strip(),
                "call_reference": (
                    f"reviewed_by={reviewed_by.strip()}; {item.reference_note}".strip("; ")
                ),
            }
        )

    csv_bytes = ticket_csv(rows)
    return DraftPlanTicket(
        contract_id=TICKET_CONTRACT.contract_id,
        ticket_id=ticket_id.strip(),
        file_name=ticket_file_name(ticket_id.strip(), aware),
        reviewed_by=reviewed_by.strip(),
        row_count=len(rows),
        rows=tuple(rows),
        csv_bytes=csv_bytes,
    )
