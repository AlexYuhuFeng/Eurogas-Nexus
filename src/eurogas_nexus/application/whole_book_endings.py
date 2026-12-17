"""When a whole-book plan stops paying: the worth of the takes, the endings and the clock
alone (see ``whole_book_run``)."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from typing import Any

from eurogas_nexus.application.whole_book_digest import (
    _CAPPED as _CAPPED,
)
from eurogas_nexus.application.whole_book_digest import (
    _PLAN_NAMES as _PLAN_NAMES,
)
from eurogas_nexus.application.whole_book_digest import (
    _STORE_SAME as _STORE_SAME,
)
from eurogas_nexus.application.whole_book_digest import (
    TAKE_SAME as TAKE_SAME,
)
from eurogas_nexus.application.whole_book_digest import (
    _basis_said as _basis_said,
)
from eurogas_nexus.application.whole_book_digest import (
    _cashed_mwh as _cashed_mwh,
)
from eurogas_nexus.application.whole_book_digest import (
    _eur as _eur,
)
from eurogas_nexus.application.whole_book_digest import (
    _held_plan as _held_plan,
)
from eurogas_nexus.application.whole_book_digest import (
    _idle as _idle,
)
from eurogas_nexus.application.whole_book_digest import (
    _left_out as _left_out,
)
from eurogas_nexus.application.whole_book_digest import (
    _moved as _moved,
)
from eurogas_nexus.application.whole_book_digest import (
    _part as _part,
)
from eurogas_nexus.application.whole_book_digest import (
    _quantity as _quantity,
)
from eurogas_nexus.application.whole_book_digest import (
    _sent_off_schedule as _sent_off_schedule,
)
from eurogas_nexus.application.whole_book_digest import (
    _step_line as _step_line,
)
from eurogas_nexus.application.whole_book_digest import (
    _store_rows as _store_rows,
)
from eurogas_nexus.application.whole_book_digest import (
    _today_moves as _today_moves,
)
from eurogas_nexus.application.whole_book_digest import (
    message as message,
)
from eurogas_nexus.application.whole_book_digest import (
    over_days as over_days,
)
from eurogas_nexus.application.whole_book_digest import (
    plan_digest as plan_digest,
)
from eurogas_nexus.application.whole_book_digest import (
    send_out_rows as send_out_rows,
)
from eurogas_nexus.application.whole_book_digest import (
    storage_moves as storage_moves,
)
from eurogas_nexus.application.whole_book_digest import (
    take_changes as take_changes,
)
from eurogas_nexus.application.whole_book_economics import (
    _GJ_PER_MWH as _GJ_PER_MWH,
)
from eurogas_nexus.application.whole_book_economics import (
    _MOVED as _MOVED,
)
from eurogas_nexus.application.whole_book_economics import (
    CARBON_KEY as CARBON_KEY,
)
from eurogas_nexus.application.whole_book_economics import (
    CURRENCY as CURRENCY,
)
from eurogas_nexus.application.whole_book_economics import (
    FINANCING_KEY as FINANCING_KEY,
)
from eurogas_nexus.application.whole_book_economics import (
    MINIMUM_GAIN_KEY as MINIMUM_GAIN_KEY,
)
from eurogas_nexus.application.whole_book_economics import (
    PRICE_BASES as PRICE_BASES,
)
from eurogas_nexus.application.whole_book_economics import (
    TRADE_FEE_KEY as TRADE_FEE_KEY,
)
from eurogas_nexus.application.whole_book_economics import (
    _day_spans as _day_spans,
)
from eurogas_nexus.application.whole_book_economics import (
    _digest as _digest,
)
from eurogas_nexus.application.whole_book_economics import (
    _Financing as _Financing,
)
from eurogas_nexus.application.whole_book_economics import (
    _leg_prices as _leg_prices,
)
from eurogas_nexus.application.whole_book_economics import (
    _lines as _lines,
)
from eurogas_nexus.application.whole_book_economics import (
    _minimum_gain as _minimum_gain,
)
from eurogas_nexus.application.whole_book_economics import (
    _Money as _Money,
)
from eurogas_nexus.application.whole_book_economics import (
    _names as _names,
)
from eurogas_nexus.application.whole_book_economics import (
    _no_own_price as _no_own_price,
)
from eurogas_nexus.application.whole_book_economics import (
    _Notes as _Notes,
)
from eurogas_nexus.application.whole_book_economics import (
    _span as _span,
)
from eurogas_nexus.application.whole_book_economics import (
    _stated_depth_said as _stated_depth_said,
)
from eurogas_nexus.application.whole_book_economics import (
    _TradeFees as _TradeFees,
)
from eurogas_nexus.application.whole_book_economics import (
    _wider as _wider,
)
from eurogas_nexus.optimization.whole_book import (
    Bound,
    BudgetSpent,
    NotSolved,
    Result,
    optimise,
)

from .whole_book_assets import (
    _IN as _IN,
)
from .whole_book_assets import (
    _INFLOW_KIND as _INFLOW_KIND,
)
from .whole_book_assets import (
    _OUT as _OUT,
)
from .whole_book_assets import (
    _OUTFLOW_KIND as _OUTFLOW_KIND,
)
from .whole_book_assets import (
    _PAIRED as _PAIRED,
)
from .whole_book_assets import (
    _ROUTE_KINDS as _ROUTE_KINDS,
)
from .whole_book_assets import (
    _STORE_FEE_CURRENCY as _STORE_FEE_CURRENCY,
)
from .whole_book_assets import (
    _STORE_MOVES as _STORE_MOVES,
)
from .whole_book_assets import (
    _TERMINAL_OFFERS as _TERMINAL_OFFERS,
)
from .whole_book_assets import (
    ACCEPTED as ACCEPTED,
)
from .whole_book_assets import (
    BOOK_EVENT_SOURCE as BOOK_EVENT_SOURCE,
)
from .whole_book_assets import (
    BOOK_EVENT_SUBJECT as BOOK_EVENT_SUBJECT,
)
from .whole_book_assets import (
    CONSUMER_NAME as CONSUMER_NAME,
)
from .whole_book_assets import (
    COOLDOWN as COOLDOWN,
)
from .whole_book_assets import (
    HORIZON_DAYS as HORIZON_DAYS,
)
from .whole_book_assets import (
    MAX_ENDINGS as MAX_ENDINGS,
)
from .whole_book_assets import (
    OPTIMIZATION_TYPE as OPTIMIZATION_TYPE,
)
from .whole_book_assets import (
    PRICE_EVENTS as PRICE_EVENTS,
)
from .whole_book_assets import (
    SCHEDULED_DAYS as SCHEDULED_DAYS,
)
from .whole_book_assets import (
    Composed as Composed,
)
from .whole_book_assets import (
    Endable as Endable,
)
from .whole_book_assets import (
    _aware as _aware,
)
from .whole_book_assets import (
    _booked_routes as _booked_routes,
)
from .whole_book_assets import (
    _CargoCosts as _CargoCosts,
)
from .whole_book_assets import (
    _formula_price as _formula_price,
)
from .whole_book_assets import (
    _held_stores as _held_stores,
)
from .whole_book_assets import (
    _index_lookup as _index_lookup,
)
from .whole_book_assets import (
    _outage_cut as _outage_cut,
)
from .whole_book_assets import (
    _outage_source as _outage_source,
)
from .whole_book_assets import (
    _point_index as _point_index,
)
from .whole_book_assets import (
    _point_index_of as _point_index_of,
)
from .whole_book_assets import (
    _route_outages as _route_outages,
)
from .whole_book_assets import (
    _same_crossing as _same_crossing,
)
from .whole_book_assets import (
    _Swing as _Swing,
)
from .whole_book_assets import (
    _Terminals as _Terminals,
)
from .whole_book_assets import (
    _terminals as _terminals,
)
from .whole_book_assets import (
    terms_price as terms_price,
)
from .whole_book_terms import (
    RENOMINATION_LEAD as RENOMINATION_LEAD,
)
from .whole_book_terms import (
    _cash_out as _cash_out,
)
from .whole_book_terms import (
    _Clock as _Clock,
)
from .whole_book_terms import (
    _endable as _endable,
)
from .whole_book_terms import (
    _hours_left as _hours_left,
)
from .whole_book_terms import (
    _lifted_before as _lifted_before,
)
from .whole_book_terms import (
    _swing as _swing,
)
from .whole_book_terms import (
    _take_floors as _take_floors,
)
from .whole_book_terms import (
    obliged_share as obliged_share,
)


def _takes_worth(
    composed: Composed, result: Result, late: dict[str, Any] | None = None
) -> dict[str, float] | None:
    """What the best plan gains by moving takes off their schedule.

    The same book is planned once more with every take left as scheduled; ``amount`` is the
    best plan's value less that plan's, ``more_delivered_mwh`` the firm gas it delivers on
    top. ``None`` when the best plan moves no take, or that second plan cannot be solved;
    one not solved within the run's time budget is noted in ``late`` (``takes_worth``).
    """

    best = result.best
    if not take_changes(composed.book.inflows, best.days):
        return None
    inflows = []
    for item in composed.book.inflows:
        if item.scheduled_mwh is not None:
            held = min(max(item.scheduled_mwh, item.minimum_mwh), item.maximum_mwh)
            item = replace(item, minimum_mwh=held, maximum_mwh=held, scheduled_mwh=None)
        inflows.append(item)
    try:
        as_scheduled = optimise(replace(composed.book, inflows=tuple(inflows))).best
    except BudgetSpent:
        if late is not None:
            late["takes_worth"] = True
        return None
    except (ValueError, NotSolved):
        return None
    return {
        "amount": round(best.value - as_scheduled.value, 2),
        "more_delivered_mwh": round(max(as_scheduled.short_mwh - best.short_mwh, 0.0), 3),
    }


def endings(
    composed: Composed, result: Result, late: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    """What ending each contract that can be ended is worth against the best plan.

    The book is planned once more without the contract from the gas day its notice runs
    out. ``within_plan`` is that plan's value less the best plan's; ``after_plan`` what the
    rest of the term is worth ended, after the plan's last gas day; ``worth`` the two less
    the fee. ``pays`` only when the worth is positive and no more firm gas with no recorded
    penalty is left short. A contract whose plan cannot be solved is left out; one not
    solved within the run's time budget is named in ``late`` (``endings``: ``{"contract",
    "label"}``), so it reads as not worked out, never as not paying.
    """

    best = result.best
    rows: list[dict[str, Any]] = []
    for item in composed.endable:
        within, short = 0.0, 0.0
        if item.drop:
            gone = {
                side: {(flow, day) for at, flow, day in item.drop if at == side}
                for side in ("in", "out")
            }
            sides = {"inflow": "in", "outflow": "out"}
            ended_ids = {(side, flow) for side, flow, _day in item.drop}
            restrictions = []
            for restriction in composed.book.restrictions:
                side = sides.get(restriction.target)
                if side is not None and (side, restriction.target_id) in ended_ids:
                    if restriction.first_day >= item.first_day:
                        continue
                    if restriction.last_day >= item.first_day:
                        restriction = replace(
                            restriction, last_day=item.first_day - timedelta(days=1)
                        )
                restrictions.append(restriction)
            book = replace(
                composed.book,
                inflows=tuple(
                    flow
                    for flow in composed.book.inflows
                    if (flow.inflow_id, flow.day) not in gone["in"]
                ),
                outflows=tuple(
                    flow
                    for flow in composed.book.outflows
                    if (flow.outflow_id, flow.day) not in gone["out"]
                ),
                restrictions=tuple(restrictions),
            )
            try:
                ended = optimise(book).best
            except BudgetSpent:
                if late is not None:
                    late.setdefault("endings", []).append(
                        {"contract": item.contract_id, "label": item.label}
                    )
                continue
            except (ValueError, NotSolved):
                continue
            within = ended.value - best.value
            short = max(ended.unpenalised_short_mwh - best.unpenalised_short_mwh, 0.0)
        worth = within + item.after_plan - item.fee
        rows.append(
            {
                "contract": item.contract_id,
                "label": item.label,
                "first_day": item.first_day.isoformat(),
                "last_day": item.last_day.isoformat(),
                "notice_days": item.notice_days,
                "mwh": round(item.mwh, 3),
                "fee": round(item.fee, 2),
                "within_plan": round(within, 2),
                "after_plan": round(item.after_plan, 2),
                "worth": round(worth, 2),
                "short_mwh": round(short, 3),
                "pays": worth > _MOVED and short <= _MOVED,
            }
        )
    return sorted(rows, key=lambda row: (-row["worth"], row["contract"]))


def _clock_alone(composed: Composed, told: Any) -> bool:
    """Whether the hours gone are all that moved the plan off the one last told: the book as
    it stands now, planned for the hours today had left then, is that plan again.

    A changed line, price, outage or cut-off that moves the plan is told, however much less
    it asks of today.
    """

    core = (told.output_snapshot or {}).get("core_digest")
    stored = ((told.input_snapshot or {}).get("book") or {}).get("bounds")
    if core is None or stored is None:
        return False
    book = composed.book
    found = {
        "link": {item.link_id for item in book.links},
        "injection": {item.store_id for item in book.stores},
        "withdrawal": {item.store_id for item in book.stores},
    }
    try:
        then = tuple(
            Bound(
                str(item["target"]),
                str(item["target_id"]),
                date.fromisoformat(str(item["day"])),
                float(item["minimum_mwh"]),
                None if item.get("maximum_mwh") is None else float(item["maximum_mwh"]),
            )
            for item in stored
            if str(item["target_id"]) in found.get(str(item["target"]), ())
        )
        again = optimise(replace(book, bounds=then))
    except (KeyError, TypeError, ValueError, NotSolved):
        return False
    return plan_digest(again, book.inflows) == core
