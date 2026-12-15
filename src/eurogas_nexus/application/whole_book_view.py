"""The whole-book plan as the desk reads it (WB-2): ``GET /api/desk/whole-book``.

The newest stored run of ``application/whole_book_run`` the caller may see, shaped for the
screen. Nothing is planned here: every figure is the stored run's own, so the screen, the
notification and the run row cannot disagree. A stored row is the plan still in force: the
run keeps a new row only when the best plan or the constraints in force change.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from eurogas_nexus.application.whole_book_run import OPTIMIZATION_TYPE

#: Stored runs looked at, newest first, to find one the caller may see.
_LOOKBACK = 20
_ACTION_FIELDS = (
    "kind",
    "where",
    "label",
    "first_day",
    "last_day",
    "mwh_per_day",
    "price_per_mwh",
    "amount",
)
_SHORTFALL_FIELDS = (
    "outflow_id",
    "label",
    "first_day",
    "last_day",
    "mwh_per_day",
    "penalty_per_mwh",
    "amount",
)
_UNPLACED_FIELDS = ("node", "first_day", "last_day", "mwh_per_day")
_IMBALANCE_FIELDS = (
    "node",
    "side",
    "first_day",
    "last_day",
    "mwh_per_day",
    "price_per_mwh",
    "amount",
)
_SEND_OUT_SAME = ("mwh", "scheduled_mwh")
_NOW_FIELDS = (
    "kind",
    "where",
    "label",
    "day",
    "last_day",
    "mwh",
    "scheduled_mwh",
    "minimum_mwh",
    "maximum_mwh",
    "price_per_mwh",
    "price_basis",
    "amount",
    "capped_by",
    "by",
    "ahead",
    "costed",
    "worth",
    "short_mwh",
    "needed",
    "status",
)
_ENDING_FIELDS = (
    "contract",
    "label",
    "first_day",
    "last_day",
    "notice_days",
    "mwh",
    "fee",
    "within_plan",
    "after_plan",
    "worth",
    "short_mwh",
    "pays",
)


def run_visible(session, run) -> bool:
    """A whole-book run holds the lines of every book in it: it is read only by a caller who
    may see each of those books."""

    if run.optimization_type != OPTIMIZATION_TYPE:
        return True
    from eurogas_nexus.security.portfolio_scope import visible_book_ids

    visible = visible_book_ids(session)
    if visible is None:
        return True
    books = set((run.input_snapshot or {}).get("books") or [])
    return bool(books) and books <= visible


def _trigger(text: str) -> dict[str, Any]:
    """``"outage.published outage:x (+3 more)"`` as its parts."""

    head, _, tail = (text or "").partition(" (+")
    event_type, _, subject = head.partition(" ")
    more = tail.split(" ", 1)[0] if tail else ""
    return {
        "event_type": event_type,
        "subject": subject,
        "more": int(more) if more.isdigit() else 0,
    }


def _pick(row: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    return {name: row.get(name) for name in fields}


def _now(found: dict[str, Any] | None) -> dict[str, Any] | None:
    """The steps to take now as stored (``whole_book_steps.steps_now``); ``None`` for a run
    kept before they were."""

    if not found:
        return None
    return {
        "days": list(found.get("days") or []),
        # ``not_in_time``: a step whose worth the time budget left unworked (only then).
        "steps": [
            _pick(item, _NOW_FIELDS) | ({"not_in_time": True} if item.get("not_in_time") else {})
            for item in found.get("steps") or []
        ],
        "later": int(found.get("later") or 0),
    }


def _storage(
    plan: dict[str, Any], stores: dict[str, dict[str, Any]], scheduled: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The plan's storage moves, one row per store, side and span of gas days with the same
    move, beside the schedule.

    A side is listed when the plan moves gas on it or the schedule did: a move the plan drops
    is a step for the desk as much as one it adds. ``mwh`` is a day's move; ``amount`` is the
    facility's fee over the span (a cost, negative); ``stock_mwh`` is the stock after the
    span's last day.
    """

    from eurogas_nexus.application.whole_book_run import over_days, storage_moves

    labels = {key: str(item.get("label") or key) for key, item in stores.items()}
    rows = []
    for move in storage_moves(labels, scheduled, plan.get("days") or []):
        store = stores.get(move["store"]) or {}
        for kind, fee in (("withdraw", "withdrawal"), ("inject", "injection")):
            mwh = move[f"{fee}_mwh"]
            was = move[f"scheduled_{fee}_mwh"]
            if mwh <= 0 and was <= 0:
                continue
            price = float(store.get(f"{fee}_cost_per_mwh") or 0.0)
            rows.append(
                {
                    "store": move["store"],
                    "label": move["label"],
                    "kind": kind,
                    "day": move["day"],
                    "mwh": mwh,
                    "scheduled_mwh": was,
                    "fee_per_mwh": price,
                    "amount": -round(mwh * price, 2),
                    "stock_mwh": move["stock_mwh"],
                }
            )
    return over_days(
        rows,
        of=("store", "kind"),
        same=("mwh", "scheduled_mwh", "fee_per_mwh"),
        summed=("amount",),
    )


def _cash_out(plan: dict[str, Any]) -> dict[str, float] | None:
    """The plan's gas left to cash-out and its money, by side, as the run stored them."""

    if not plan.get("imbalances"):
        return None
    money = plan.get("money") or {}
    return {
        "long_mwh": float(plan.get("imbalance_long_mwh") or 0.0),
        "short_mwh": float(plan.get("imbalance_short_mwh") or 0.0),
        "received": float(money.get("cash_out_received") or 0.0),
        "paid": float(money.get("cash_out_paid") or 0.0),
    }


def _plan(
    plan: dict[str, Any],
    links: dict[str, dict[str, Any]],
    uncharged: set[str],
    stores: dict[str, dict[str, Any]],
    scheduled: list[dict[str, Any]],
    inflows: list[dict[str, Any]],
    basis: dict[str, str],
    terminals: list[dict[str, Any]],
) -> dict:
    from eurogas_nexus.application.whole_book_run import (
        TAKE_SAME,
        over_days,
        send_out_rows,
        take_changes,
    )

    # What stands at an LNG terminal is told as the terminal's send-out, not as a route's
    # flow or a store's moves.
    at_terminals = {str(key) for item in terminals for key in item.get("links") or []}
    tanks = {str(key) for item in terminals for key in item.get("stores") or []}
    names = {str(item.get("node")): str(item.get("label") or "") for item in terminals}
    stores = {key: item for key, item in stores.items() if key not in tanks}
    # A route's flow, one row per span of gas days with the same quantity.
    flows = over_days(
        [
            {
                "route": link,
                "label": (links.get(link) or {}).get("label") or link,
                "level": (links.get(link) or {}).get("level") or "",
                "day": day.get("day"),
                "mwh": mwh,
                "flow_charge_held": link not in uncharged,
            }
            for day in plan.get("days") or []
            for link, mwh in day.get("flows") or []
            if mwh and mwh > 0 and link not in at_terminals
        ],
        of=("route",),
        same=("mwh",),
    )
    actions = []
    for item in plan.get("actions") or []:
        action = _pick(item, _ACTION_FIELDS)
        # A hub trade on a gas day with no price of its own is planned at the weekend's, the
        # balance of month's or the month's price (``whole_book_run.PRICE_BASES``).
        action["price_basis"] = basis.get(f"{item.get('where')}:{item.get('first_day')}")
        actions.append(action)
    return {
        "key": plan.get("key"),
        "rank": plan.get("rank"),
        "value": plan.get("value"),
        "value_vs_best": plan.get("value_vs_best"),
        "short_mwh": plan.get("short_mwh") or 0.0,
        "unpenalised_short_mwh": plan.get("unpenalised_short_mwh") or 0.0,
        "unplaced_mwh": plan.get("unplaced_mwh") or 0.0,
        "actions": actions,
        "shortfalls": [_pick(item, _SHORTFALL_FIELDS) for item in plan.get("shortfalls") or []],
        # Gas with nowhere to go: left long at a hub, or (``terminal`` named) more than an
        # LNG terminal's storage and send-out rights take.
        "unplaced": [
            _pick(item, _UNPLACED_FIELDS) | {"terminal": names.get(str(item.get("node")))}
            for item in plan.get("unplaced") or []
        ],
        # Gas left to the system operator's cash-out at a hub, priced: ``long`` gas the book
        # had to take and could not place, ``short`` firm gas it could not cover.
        "imbalances": sorted(
            (_pick(item, _IMBALANCE_FIELDS) for item in plan.get("imbalances") or []),
            key=lambda row: (row["first_day"], row["node"], row["side"]),
        ),
        "imbalance_mwh": round(
            (plan.get("imbalance_long_mwh") or 0.0) + (plan.get("imbalance_short_mwh") or 0.0), 3
        ),
        # The run's own totals of what is left to cash-out, by side, as it valued the plan
        # (``Plan.imbalance_*_mwh``, ``Money.cash_out_*``): passed on, never summed here, so
        # the screen can say the total without adding the rows up. ``None`` when nothing is.
        "cash_out": _cash_out(plan),
        "flows": flows,
        "storage": _storage(plan, stores, scheduled),
        # An LNG terminal's send-out beside what the cargo plan has: one row per span of gas
        # days with the same figures (``mwh`` a day; ``stock_mwh`` after the span's last day).
        "send_out": over_days(
            send_out_rows(terminals, plan.get("days") or []),
            of=("terminal",),
            same=_SEND_OUT_SAME,
        ),
        # Takes the plan moves within a contract's swing, beside what is scheduled: one row
        # per span of gas days with the same take (``mwh`` a day, ``amount`` over the span).
        "takes": over_days(
            take_changes(inflows, plan.get("days") or []),
            of=("inflow",),
            same=TAKE_SAME,
            summed=("amount",),
        ),
    }


def plan_view(session, *, now: datetime | None = None) -> dict[str, Any]:
    """The plan in force for the caller's books, or why there is none to show."""

    from eurogas_nexus.application.whole_book_live import FAILED_STATUS, attempt_state
    from eurogas_nexus.db.models import OptimizationRunRecord

    moment = now or datetime.now(UTC)
    runs = (
        session.query(OptimizationRunRecord)
        .filter(OptimizationRunRecord.optimization_type == OPTIMIZATION_TYPE)
        # A failed re-plan is kept as a row of its own; the plan in force is the last good one.
        .filter(OptimizationRunRecord.status != FAILED_STATUS)
        .order_by(OptimizationRunRecord.created_at_utc.desc())
        .limit(_LOOKBACK)
        .all()
    )
    if not runs:
        # A book that has never planned may still have failed to: the desk is told why.
        attempt = attempt_state(session, planned_at=None)
        failing = {} if attempt["last_attempt_status"] != "failed" else attempt
        return {"plan": None, "empty": {"code": "no_plan"} | failing}
    run = next((row for row in runs if run_visible(session, row)), None)
    if run is None:
        return {"plan": None, "empty": {"code": "not_in_scope"}}
    created = run.created_at_utc
    if created is not None and created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    plan = plan_document(run.input_snapshot or {}, run.output_snapshot or {})
    return {
        "plan": {
            "run_id": run.run_id,
            "planned_at_utc": created.isoformat() if created is not None else None,
            "age_seconds": (
                max(0, int((moment - created).total_seconds())) if created is not None else None
            ),
        }
        # Whether the plan is current: ``stale_since_utc`` (re-plans have failed since then,
        # the plan shown is the last good one), the last attempt's time, status and reason.
        | attempt_state(session, planned_at=created)
        | plan,
        "empty": None,
    }


def plan_document(given: dict[str, Any], out: dict[str, Any]) -> dict[str, Any]:
    """A run's input and output as the plan the desk reads (a stored run's, or a what-if's
    that was never stored)."""

    links: dict[str, dict[str, Any]] = {}
    for link in (given.get("book") or {}).get("links") or []:
        links.setdefault(str(link.get("link_id")), link)
    uncharged = {str(item) for item in given.get("flow_charge_not_held") or []}
    stores = {
        str(item.get("store_id")): item for item in (given.get("book") or {}).get("stores") or []
    }
    scheduled = list(given.get("storage_scheduled") or [])
    terminals = list(given.get("terminals") or [])
    inflows = list((given.get("book") or {}).get("inflows") or [])
    basis = {str(key): str(value) for key, value in (given.get("market_basis") or {}).items()}
    sources = out.get("restriction_sources") or {}
    restrictions = []
    for item in out.get("restrictions") or []:
        source = sources.get(item.get("restriction_id")) or {}
        restrictions.append(
            {
                "restriction_id": item.get("restriction_id"),
                "label": item.get("label") or source.get("asset") or item.get("restriction_id"),
                "kind": item.get("kind"),
                "costed": bool(item.get("costed")),
                "cost": item.get("cost"),
                "short_mwh": item.get("short_mwh") or 0.0,
                "source": source.get("source") or "",
                "message_id": source.get("message_id") or "",
                "version": source.get("version"),
            }
        )
    return {
        "trigger": _trigger(str(given.get("trigger") or "")),
        "change": out.get("change"),
        "idle": bool(out.get("idle")),
        # The best plan's steps for the gas days that have a schedule and the bookings it
        # makes ahead: each a difference from what the book holds or has scheduled, with
        # what leaving it out would cost and the limit of its own it stands at.
        "now": _now(out.get("now")),
        # What the best plan gains by moving takes off their schedule; None when none moves.
        "takes_worth": out.get("takes_worth"),
        # What ending each contract that can be ended is worth against the best plan,
        # after its fee: beside the plan, never a step of it. Best first.
        "endings": [_pick(item, _ENDING_FIELDS) for item in out.get("endings") or []],
        # Per hub and month with a paper hedge: what the best plan leaves open against it.
        # Beside the plan like an ending: a hedge moves risk, not what the gas is worth.
        "hedges": list(out.get("hedges") or []),
        "simulated": bool(out.get("simulated")),
        "currency": out.get("currency"),
        "days": list(out.get("days") or []),
        "plans": [
            _plan(plan, links, uncharged, stores, scheduled, inflows, basis, terminals)
            for plan in out.get("plans") or []
        ],
        "restrictions": restrictions,
        "not_priced": len(out.get("not_priced") or []),
        "assumptions": list(given.get("assumptions") or []),
        "left_out": list(given.get("left_out") or []),
        "replaced": list(given.get("replaced") or []),
        "warnings": list(out.get("warnings") or []),
    } | (
        # What the time budget left unworked (``whole_book_run.Solved.late``): only then.
        {"not_computed_in_time": dict(out["not_computed_in_time"])}
        if out.get("not_computed_in_time")
        else {}
    )


__all__ = ["plan_document", "plan_view", "run_visible"]
