"""The room on each credit line for a hub sale dealt bilaterally (WB-21).

A sell step of the whole-book plan names a hub, a gas day and a quantity, never a buyer: the
plan sells at the hub's bid. Sold over an exchange the sale faces the clearing house and uses
no credit line; dealt bilaterally it faces one counterparty, whose line then carries the gas
delivered until it is paid. Which of the two a sale will be is the desk's choice when it
deals, and no record says it beforehand, so a credit line cannot cap the plan itself.

What this answers, on request and beside the plan, is who such a sale could be dealt with:

- only counterparties the organisation has onboarded, as the ETRM's access list says it
  (``application/market_access``); while the list names no counterparty at all, every
  counterparty with a credit line is given and the answer says so;
- for each, the room left on its line, by the one credit measure of the platform
  (``limits_service.credit_inputs`` and ``domain/risk/limits.credit_exposure``: the figure
  the Limits page shows), and the room left once the sale's worth is owed.

A sale's worth is its quantity at the plan's price: what the counterparty owes from delivery
until it pays. Dealt at the market it has no replacement value on the day, so nothing else is
added. A line whose own currency the sale cannot be converted to, or whose exposure holds a
deal that is not valued, is given with that said; its room is never read as nothing or as
enough (AGENTS rule 19).

Nothing here is part of a run, changes a plan or picks a counterparty, and nothing deals
(AGENTS rule 8).

全账簿计划的卖出步骤若以双边方式成交：已准入交易对手的信用额度余额（只读）。
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from eurogas_nexus.application.caller import Caller

#: The access list's kind that says who the organisation has onboarded.
KIND = "counterparty"


def clock() -> datetime:
    """Now; the credit pages measure as of today's date (``risk`` routes)."""

    return datetime.now(UTC)


def _names(session) -> dict[str, list[str]]:
    """Every way a credit line's counterparty is named: its id, its name and its aliases."""

    from eurogas_nexus.db.models import CreditLineRecord

    return {
        record.counterparty_id: [
            str(name)
            for name in (record.counterparty_id, record.name, *(record.aliases or []))
            if name
        ]
        for record in session.query(CreditLineRecord)
    }


def bilateral_room(
    caller: Caller, today: date, *, amount: float, currency: str
) -> dict[str, Any] | None:
    """Who a sale worth ``amount`` (in ``currency``) could be dealt with bilaterally, and the
    room on each one's credit line before and after it.

    ``None`` when the caller may not read limits. Rows are the onboarded counterparties with
    a credit line that has not expired, the ones the sale fits first and the most room left
    first; ``left_out`` counts the lines not given and why.
    """

    from eurogas_nexus.application.limits_service import _limits_refused, credit_inputs
    from eurogas_nexus.application.market_access import read_access
    from eurogas_nexus.db.session import get_session_factory
    from eurogas_nexus.domain.risk.limits import credit_exposure

    if _limits_refused(caller) is not None:
        return None
    built = credit_inputs(caller, today)
    with get_session_factory()() as session:
        access = read_access(session)
        names = _names(session)
    listed = access.recorded(KIND)
    rows: list[dict[str, Any]] = []
    not_onboarded = expired = 0
    for item in built.lines:
        line = item.line
        state = access.state(KIND, names.get(line.counterparty_id, [line.name]), today)
        if state != "in_force":
            not_onboarded += 1
            continue
        measured = credit_exposure(
            line,
            item.legs,
            today=today,
            mark=built.mark,
            fx=built.fx,
            valuation=built.valuation(line.currency, today) if built.valuation else None,
        ).as_row()
        if measured["status"] == "expired":
            expired += 1
            continue
        rate = built.fx(currency, line.currency)
        owed = None if rate is None else round(amount * rate, 2)
        room = measured["headroom"]
        after = None if owed is None else round(room - owed, 2)
        rows.append(
            {
                "counterparty_id": line.counterparty_id,
                "counterparty": line.name,
                "rating": line.rating,
                "currency": line.currency,
                "limit": measured["limit"],
                "room": room,
                "sale": owed,
                "room_after": after,
                "fits": None if after is None else after >= 0,
                # Deals facing the counterparty that could not be valued are not in ``room``.
                "unvalued_legs": measured["unvalued_legs"],
                "valid_until": measured["valid_until"],
            }
        )
    # The sale fits first, then not known, then does not fit; within each the most room
    # left first, compared in the sale's currency.
    order = {True: 0, None: 1, False: 2}

    def left(row: dict[str, Any]) -> float:
        rate = built.fx(currency, row["currency"])
        after = row["room_after"] if row["room_after"] is not None else row["room"]
        return after / rate if rate else after

    rows.sort(key=lambda row: (order[row["fits"]], -left(row), row["counterparty"]))
    return {
        "amount": round(amount, 2),
        "currency": currency,
        "as_of": today.isoformat(),
        "marks_as_of": built.marks_as_of,
        "estimate_label": built.estimate_label,
        # ``False``: the access list names no counterparty, so no line is held back by it.
        "access_listed": listed,
        "counterparties": rows,
        "left_out": {"not_onboarded": not_onboarded, "expired": expired},
    }
