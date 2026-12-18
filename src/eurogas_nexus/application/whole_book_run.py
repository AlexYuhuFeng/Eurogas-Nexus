"""The whole book re-planned when a constraint changes (WB-1).

Reads what the firm holds over the two weeks of gas days ahead (``HORIZON_DAYS``) into one
run of ``eurogas_quant/optimization/whole_book.py`` and keeps the result. Today and tomorrow are
the gas days the desk nominates and can trade as single days (``SCHEDULED_DAYS``); a later gas day
has no schedule yet, so it is planned from the contracts, cargoes and deliveries recorded for
it, at the price of the shortest product quoted that delivers it (the weekend, else the
balance of month, else the month) where it has none of its own, and what holds on several gas
days is said once for the span:

* every line of the gas days (``application/gas_day``: contracts, trades, cargo send-out,
  scheduled offtake and storage moves, every book) as gas in or gas out at its hub, at the
  quantity the line states. A contract's outage cap is not applied to the line: the line
  enters at its contract quantity and the outage is a restriction on it, so the run states
  what the outage costs;
* firm deliveries and pipeline supplies recorded for a book (``lng_delivery_obligations``,
  ``pipeline_supplies``, with their curtailed days), unless a contract line already carries
  them;
* a market at each hub of the book on each gas day: the bid and the ask of the valuation
  snapshot (the gas day's price, else the weekend's or balance of month's that delivers it,
  else the month's, said so), tradable to the depth the quote states for the gas day
  (``feed.TRADABLE_DEPTH_KEYS``; said so, and a simulated quote's named as the demo
  market's), else to the size it shows at the best price, else to the book's own volume that
  day (an assumption, named). A purchase and a
  sale also count the fee to trade held in the approved assumption set (``trading.fee``:
  exchange, clearing and broker fees per MWh); a hub with none held is traded at its quote
  and named;
* what money costs over the wait for a payment: what a gas day settles is taken as paid on
  the 20th of the month after it, so where the plan's gas days, or the stock it leaves at the
  end, fall in two delivery months the later month's money counts for less, by the
  organisation's approved financing rate (``financing.rate``) over the days between the two
  payment dates. Gas bought for one month and kept for the next has to earn that wait. With
  no rate approved the money counts in full and the plan says so; a plan inside one delivery
  month is not touched;
* what a right the desk could keep for later has to earn before the plan uses it: held
  storage, a contract's swing and its take-or-pay room are used only where a MWh earns more
  than the organisation's approved minimum gain (``flexibility.minimum_gain``), counted
  once on a MWh that goes into storage and comes out again or moves from one gas day to
  another under a contract. What it comes to is counted against the plan, so every figure a
  step shows is what is left after it. With none approved nothing is counted and the plan
  says so;
* routes on capacity the firm holds (``route_candidates`` with booked capacity) at what
  flowing costs a holder, and daily capacity that would have to be booked between the book's
  hubs at the public tariff (``application/route_tariff_cost``);
* storage the firm holds (``storage_facility_masters``) with its recorded stock level
  (``storage_inventory_observations``): the run sets its injections and withdrawals itself,
  within the facility's limits, fees and losses. A facility with no stock level recorded is
  named and not planned. Stock left at the end is valued at the hub's price for the first gas
  day after the plan; with no such price the plan leaves at least today's stock in it;
* a tender contract's daily swing (``upstream-tender`` terms: least and most a day): the
  take is the run's choice between the two and stays where it is scheduled unless moving it
  pays. Today's take stays as scheduled under day-ahead nomination, and moves only for the
  hours still to come otherwise;
* the share of its quantity a tender obliges the firm to lift over its period
  (``offtake_obligation_pct``): held over the plan's gas days together, so a take may dip on
  one gas day and be made up on another. What the period's earlier gas days lifted less or
  more than the share comes from the delivery record (``contract_daily_deliveries``) and is
  spread evenly over the rest of the period; where that record is not whole the share is
  counted from the plan's first gas day, and said. An outage the contract excuses relieves
  the share. No shortfall charge is recorded, so none is priced: the share is kept as far as
  the gas days can carry it;
* the hours left in today's gas day: a held route's flow, a terminal's send-out and a hub
  storage's moves keep the part of their schedule that has flowed (a schedule is taken as
  flat over the gas day) and move for the hours a re-nomination handed in now still
  changes; capacity and send-out on offer today are planned for those hours only;
* outages (REMIT) at a contract's source, at a pipeline supply and at a point of a route,
  each as a restriction;
* the traders' mandates (``trader_mandates``, kept by risk in the system of record): a hub
  trade is planned on a gas day only where a mandate in force allows physical gas there, and
  what a plan buys and sells at a hub over a delivery month stays inside the room the
  mandates' monthly size leaves (``application/whole_book_limits``). A hub where a book under
  no mandate has lines is not held, and the book is named; with no mandate on record nothing
  is held, and the plan says so. A mandate's hedge band is not a limit of the plan;
* a contract's recorded terms for ending it early (``ending_*`` in its typed terms: notice in
  days, a lump sum, an amount per MWh not taken): the book is planned once more without the
  contract from the gas day its notice runs out, and what that is worth is kept beside the
  best plan (``endings``): that plan against the best one, the rest of the term after the
  plan's last gas day at the hub's month prices, less the fee. It is never a step of a plan:
  ending a contract cannot be taken back and rests on prices beyond the plan. A contract
  with no such terms recorded, or with no end date to value to, is named and not valued;
* a cargo at an LNG terminal whose slot has its terms recorded (``lng_slot_terms``: gas days
  of send-out and the storage right): the cargo lands in the slot's tank on the gas day the
  cargo plan berths it, and when it is sent out is the run's choice, within the slot's daily
  send-out right and its storage right day by day. Extra send-out and extra storage on offer
  at the terminal (``lng_capacity_offers``) can be booked, at their price, in the plans that
  book capacity. An outage at the terminal caps its send-out. Gas the terminal cannot house
  or send out is left with no place there, and said so. A slot with no terms recorded is
  named and its send-out stays as the cargo plan has it;
* what a cargo still to berth costs, where a cargo contract (a Confirmation Notice) names
  it: the contract's price by its own formula on the energy it is paid on (unloaded for a DES
  cargo, loaded for an FOB cargo) and the terminal's regas charge for the cargo, per MWh the
  cargo sends out. It is the same whenever the gas is sent out and changes no choice; it is
  there so that a what-if on the cargo counts the cost saved beside the gas lost. The
  contract's own daily line is the same gas as the cargo's send-out and is left out. A cargo
  no contract names, a price that cannot be read and a cargo that has berthed are named and
  not costed.

A scheduled import and export that pair up on a held route are the plan the run replaces: they
are left out of the fixed lines and the run sets the route's flow itself. So are the scheduled
injections and withdrawals at a hub where exactly one planned facility stands.

Money is in EUR. A line whose price is not known in EUR (an index price, a prompt trade, a
scheduled offtake) is taken as scheduled and named, never priced (AGENTS rule 19).

The outbox consumer ``whole_book`` re-runs the book once per batch of changed inputs: an
outage, a contract, a cargo, capacity, a tariff, an assumption, a price, or the book's own
lines (``book.changed``, published by the event capture when any line of the horizon
differs, so a captured or cancelled deal, an import or a re-nomination is a trigger too). A
run row is kept (``optimization_runs``, type ``whole_book``) when the best plan or the
constraints in force changed; the trader is told then, once per plan, and not again within
:data:`COOLDOWN` when only prices moved. No model is called anywhere on this path.

What the trader is told leads with the steps to take now (``application/whole_book_steps``):
the best plan's differences from what the book holds or has scheduled on the gas days that
have a schedule, each with what leaving it out would cost and the limit it stands at, then
what the plan books ahead. Against the plan last told, only the new and the changed steps are
listed, the others are counted and the steps that plan asked for and this one does not are
named. The steps of later gas days are counted: they are in the plan kept with the run.

Nothing is traded, booked or nominated (AGENTS rule 8): every step of a plan is a person's.
"""

from __future__ import annotations

import time as _time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import uuid4

from eurogas_nexus.application.whole_book_digest import (
    TAKE_SAME as TAKE_SAME,
)
from eurogas_nexus.application.whole_book_digest import (
    _idle as _idle,
)
from eurogas_nexus.application.whole_book_digest import (
    _moved as _moved,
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
    _MOVED as _MOVED,
)
from eurogas_nexus.application.whole_book_economics import (
    CURRENCY as CURRENCY,
)
from eurogas_nexus.application.whole_book_economics import (
    MINIMUM_GAIN_KEY as MINIMUM_GAIN_KEY,
)
from eurogas_nexus.application.whole_book_economics import (
    _day_spans as _day_spans,
)
from eurogas_nexus.application.whole_book_economics import (
    _digest as _digest,
)
from eurogas_nexus.application.whole_book_economics import (
    _lines as _lines,
)
from eurogas_nexus.application.whole_book_economics import (
    _Money as _Money,
)
from eurogas_nexus.application.whole_book_economics import (
    _no_own_price as _no_own_price,
)
from eurogas_nexus.application.whole_book_economics import (
    _span as _span,
)
from eurogas_nexus.application.whole_book_economics import (
    _stated_depth_said as _stated_depth_said,
)
from eurogas_nexus.application.whole_book_economics import (
    _wider as _wider,
)
from eurogas_quant.optimization.whole_book import (
    NotSolved,
    Result,
    deadline,
    optimise,
    result_dict,
)

from .whole_book_assemble import (
    book_dict as book_dict,
)
from .whole_book_assemble import (
    book_event as book_event,
)
from .whole_book_assemble import (
    compose as compose,
)
from .whole_book_assemble import (
    given_document as given_document,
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
    _STORE_MOVES as _STORE_MOVES,
)
from .whole_book_assets import (
    ACCEPTED as ACCEPTED,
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
    _CargoCosts as _CargoCosts,
)
from .whole_book_assets import (
    _formula_price as _formula_price,
)
from .whole_book_assets import (
    _point_index as _point_index,
)
from .whole_book_assets import (
    _route_outages as _route_outages,
)
from .whole_book_assets import (
    terms_price as terms_price,
)
from .whole_book_endings import (
    _clock_alone as _clock_alone,
)
from .whole_book_endings import (
    _takes_worth as _takes_worth,
)
from .whole_book_endings import (
    endings as endings,
)
from .whole_book_terms import (
    _swing as _swing,
)


def _runs(session, limit: int = 20) -> list:
    """The newest stored plans (a failed re-plan's row is not a plan)."""

    from eurogas_nexus.db.models import OptimizationRunRecord

    return (
        session.query(OptimizationRunRecord)
        .filter(OptimizationRunRecord.optimization_type == OPTIMIZATION_TYPE)
        .filter(OptimizationRunRecord.status != "FAILED")
        .order_by(OptimizationRunRecord.created_at_utc.desc())
        .limit(limit)
        .all()
    )


def _take_over(session, row, given, out, source_refs, warnings, moment) -> bool:
    """Replace a refresh row's content with this run's, keeping its run id; False (nothing
    written) when the row changed since this run read it.

    A compare-and-set on the row's ``created_at_utc``, which every take-over moves: two
    writers that read the same refresh row cannot both write it, so neither update is lost
    (the second waits for the first's commit on PostgreSQL, then finds the row moved). Its
    own valuation snapshot (nothing else refers to it: the run was never told) goes with it,
    so a refresh does not leave a snapshot behind either.
    """

    from eurogas_nexus.db.models import (
        OptimizationRunRecord,
        ValuationSnapshotInputRecord,
        ValuationSnapshotRecord,
    )

    old = (row.input_snapshot or {}).get("snapshot_id")
    read_at = row.created_at_utc
    taken = (
        session.query(OptimizationRunRecord)
        .filter(OptimizationRunRecord.run_id == row.run_id)
        .filter(OptimizationRunRecord.created_at_utc == read_at)
        .update(
            {
                OptimizationRunRecord.input_snapshot: given,
                OptimizationRunRecord.output_snapshot: out,
                OptimizationRunRecord.source_refs: source_refs,
                OptimizationRunRecord.warnings: warnings,
                OptimizationRunRecord.created_at_utc: moment,
            },
            synchronize_session=False,
        )
    )
    session.expire(row)
    if not taken:
        return False
    session.flush()
    if old and old != given.get("snapshot_id"):
        session.query(ValuationSnapshotInputRecord).filter(
            ValuationSnapshotInputRecord.snapshot_id == old
        ).delete(synchronize_session=False)
        session.query(ValuationSnapshotRecord).filter(
            ValuationSnapshotRecord.snapshot_id == old
        ).delete(synchronize_session=False)
    return True


def _unmarked(now: Mapping[str, Any]) -> dict[str, Any]:
    """The steps of a run apart from how they compare with the run before."""

    return {
        "days": now.get("days"),
        "steps": [
            {key: value for key, value in row.items() if key != "status"}
            for row in now.get("steps") or []
        ],
    }


def latest(session) -> Any | None:
    """The newest stored whole-book run, or ``None``."""

    found = _runs(session, limit=1)
    return found[0] if found else None


def rerun(
    session,
    *,
    trigger: str,
    now: datetime,
    price_only: bool = False,
    demo_desk: bool | None = None,
    budget: float | None = None,
) -> dict[str, Any]:
    """Plan the whole book now; keep a run row and tell the trader when the plan changed.

    Reads, solves and stores in the caller's session (``whole_book_live.drain`` runs the same
    three parts in three transactions of their own). ``budget``: the seconds the re-plan may
    take in all (``solve``).
    """

    from eurogas_nexus.application import whole_book_live as live

    moment = _aware(now)
    started = _time.perf_counter()
    composed = None
    try:
        composed = compose(session, now=moment, demo_desk=demo_desk)
        read_ms = (_time.perf_counter() - started) * 1000.0
        if composed.empty:
            live.resolve_failures(session, now=moment)
            return {"status": "empty"}
        if trigger != "manual" and budget is None:
            from eurogas_nexus.application.whole_book_cache import (
                default_whole_book_cache,
                solve_cached,
            )

            solved = solve_cached(
                composed,
                cache=default_whole_book_cache(),
                read_ms=read_ms,
                started=started,
                budget=budget,
            )
        else:
            solved = solve(composed, read_ms=read_ms, started=started, budget=budget)
    except (ValueError, NotSolved) as exc:
        # Kept as a failed attempt; the plan in force stays the last good one.
        return live.failed(session, exc, composed=composed, trigger=trigger, now=moment)
    outcome = store(session, solved, trigger=trigger, now=moment, price_only=price_only)
    live.resolve_failures(session, now=moment)
    return outcome


def _with_late(body: str, late: Mapping[str, Any]) -> str:
    """A notification's body with what the time budget left unworked said before its close."""

    parts = []
    if late.get("steps"):
        parts.append(f"the worth of {late['steps']} steps")
    if late.get("endings"):
        parts.append(
            "ending " + ", ".join(str(item.get("label") or item.get("contract"))
                                  for item in late["endings"])
        )
    if late.get("takes_worth"):
        parts.append("what moving takes gains")
    if not parts:
        return body
    line = f"Not worked out in time: {'; '.join(parts)}."
    head, sep, close = body.rpartition("\n")
    return f"{head}\n{line}\n{close}" if sep else f"{line}\n{body}"


def inputs_digest(composed: Composed) -> str:
    """The identity of what a run read (its stored input, apart from when and why it ran)."""

    return _digest(given_document(composed))


@dataclass
class Solved:
    """One re-plan's figures, before anything is decided or stored (no session holds them)."""

    composed: Composed
    result: Result
    worth: dict[str, float] | None
    ended: list[dict[str, Any]]
    steps: dict[str, Any]
    hedges: list[dict[str, Any]]
    timing: dict[str, float]
    #: What was not worked out within the time budget: ``takes_worth`` (true), ``endings``
    #: (``[{"contract", "label"}]``), ``steps`` (how many steps' worth). Empty when all was.
    late: dict[str, Any] = field(default_factory=dict)


def solve(
    composed: Composed,
    *,
    read_ms: float = 0.0,
    started: float | None = None,
    budget: float | None = None,
) -> Solved:
    """Plan a composed book and everything kept beside the best plan. Reads nothing.

    ``budget`` is the time in seconds the whole re-plan may take, counted from ``started``
    (``time.perf_counter``; the read is in it): the best plan is solved first, then what is
    kept beside it (what moving takes gains, the contract endings, the steps' worth) in what
    is left. What was not worked out in time is named in ``Solved.late``; it is never given
    as nothing. ``None``: no overall limit (each solve keeps its own).

    Raises:
        ValueError, NotSolved: The book could not be planned (``BudgetSpent``: not within
            the budget).
    """

    from eurogas_nexus.application.whole_book_hedges import hedge_rows
    from eurogas_nexus.application.whole_book_steps import steps_now

    began = _time.perf_counter() if started is None else started
    left = None if budget is None else budget - (_time.perf_counter() - began)
    late: dict[str, Any] = {}
    with deadline(left):
        result = optimise(composed.book)
        worth = _takes_worth(composed, result, late)
        ended = endings(composed, result, late)
        steps = steps_now(composed, result)
        hedges = hedge_rows(composed, result.best)
    uncosted = sum(1 for row in steps.get("steps") or [] if row.get("not_in_time"))
    if uncosted:
        late["steps"] = uncosted
    solve_ms = (_time.perf_counter() - began) * 1000.0 - read_ms
    return Solved(
        composed,
        result,
        worth,
        ended,
        steps,
        hedges,
        {"read_ms": round(read_ms, 1), "solve_ms": round(solve_ms, 1)},
        late,
    )


def store(
    session, solved: Solved, *, trigger: str, now: datetime, price_only: bool = False
) -> dict[str, Any]:
    """Decide what a solved re-plan changes against the runs kept, keep it and tell the trader
    when the plan changed (commit is the caller's)."""

    from eurogas_nexus.application.alert_routing import addressed_line, route_for
    from eurogas_nexus.application.notifications import queue_notification
    from eurogas_nexus.application.valuation_snapshot import freeze_snapshot
    from eurogas_nexus.application.whole_book_hedges import hedge_digest
    from eurogas_nexus.application.whole_book_steps import marked
    from eurogas_nexus.db.repositories.optimization import persist_optimization_run

    moment = _aware(now)
    composed, result, worth = solved.composed, solved.result, solved.worth
    ended, steps, hedges, timing = solved.ended, solved.steps, solved.hedges, solved.timing
    late = solved.late
    digest = plan_digest(result, composed.book.inflows, ended, hedges)
    # What is open against the paper hedges, to the MWh: the plan the desk reads is kept
    # current on it, and the desk is told only when a hedge loses or regains its gas.
    hedged = hedge_digest(hedges) or None
    # The cut-off each step carries: the plan the desk reads is kept current on it too.
    due = [
        [row["kind"], row["where"], row["day"], row["by"]["at_utc"]]
        for row in steps["steps"]
        if row.get("by")
    ]
    timed = _digest(due) if due else None
    # The plan apart from today, and how far each of today's steps still moves: today is
    # partly gone, and a step that only shrinks as its hours pass is not news.
    rest = plan_digest(result, composed.book.inflows, ended, hedges, without=composed.today)
    moves = _today_moves(steps, composed.today)
    runs = _runs(session)
    last = runs[0] if runs else None
    last_out = (last.output_snapshot or {}) if last is not None else {}
    # An ending that pays, or a hedge with no gas behind it, is something for the desk to
    # decide, so the plan is not idle.
    idle = (
        _idle(composed, result)
        and not any(row["pays"] for row in ended)
        and not any(row["state"] == "over" for row in hedges)
    )
    # Everything the desk reads of the run, apart from how it differs from the run before:
    # a plan that asks the same of a person can still hold other quantities, lines or value.
    content = _digest(
        {
            "given": given_document(composed),
            "result": result_dict(result),
            "takes_worth": worth,
            "endings": ended,
            "hedges": hedges,
            "steps": _unmarked(steps),
            "idle": idle,
            "restrictions": composed.restriction_sources,
        }
    )
    current = last is not None and last_out.get("content_digest") == content
    kept = False
    if idle and (last is None or (last_out.get("idle") and last_out.get("hedge_digest") == hedged)):
        if current:
            return {"status": "as_planned", "timing": timing}
        kept = True
    same = last is not None and last_out.get("digest") == digest
    # A plan kept during the cooldown and never told is told once the cooldown is over.
    waiting = same and last_out.get("decision") == "cooldown"
    hedges_moved = same and (
        last_out.get("hedge_digest") != hedged or last_out.get("cutoff_digest") != timed
    )
    if same and not waiting and not hedges_moved and not kept:
        if current:
            return {"status": "unchanged", "digest": digest, "timing": timing}
        kept = True
    before = set(last_out.get("restriction_ids") or [])
    now_ids = {item.restriction_id for item in result.restrictions}
    change = "constraint" if last is None or before != now_ids else "plan"
    told = next((row for row in runs if (row.output_snapshot or {}).get("notified")), None)
    told_digest = None if told is None else (told.output_snapshot or {}).get("digest")
    decision = "notified"
    if told_digest == digest:
        decision = "duplicate"
    elif (
        (price_only or waiting)
        and change == "plan"
        and told is not None
        and moment - _aware(told.created_at_utc) < COOLDOWN
    ):
        decision = "cooldown"
    if hedges_moved and decision == "notified" and not waiting:
        # The same plan with another amount open against its hedges, or another cut-off on
        # a step, is kept, not told again.
        decision = "duplicate"
    told_out = {} if told is None else (told.output_snapshot or {})
    told_today = told_out.get("today") or {}
    if (
        decision == "notified"
        and told_out.get("rest_digest") == rest
        and told_today.get("day") == composed.today.isoformat()
        and all(
            mwh <= float((told_today.get("moves") or {}).get(step, 0.0)) + _MOVED
            for step, mwh in moves.items()
        )
        and _clock_alone(composed, told)
    ):
        # The plan last told, with no step of today's asking for more than it did then, and
        # nothing but the hours gone behind it. Kept for the desk to read, not told again.
        decision = "duplicate"
    if waiting and decision != "notified" and not hedges_moved and not kept:
        if current:
            return {"status": "unchanged", "digest": digest, "timing": timing}
        kept = True
    if kept:
        # The ask is the one the desk already has (or there is nothing to ask): the stored plan
        # is refreshed to this book and no one is told. A plan held for its cooldown stays so.
        change = (last_out.get("change") or "plan") if last is not None else "plan"
        decision = "cooldown" if waiting else "duplicate"
    # Between two told plans there is at most one refresh row: a refresh that follows another
    # (never told, written by this path) takes that row over, so the run id stays and the
    # table does not grow with every price tick.
    over = (
        last
        if kept and last is not None and last_out.get("refresh") and not last_out.get("notified")
        else None
    )
    base = (runs[1] if len(runs) > 1 else None) if over is not None else last
    base_now = ((base.output_snapshot or {}).get("now")) if base is not None else None
    manifest = freeze_snapshot(
        session, composed.reader, purpose=OPTIMIZATION_TYPE, created_by=CONSUMER_NAME
    )
    simulated = bool(getattr(manifest, "simulated", False))
    notified = False
    if decision == "notified":
        # The trader is told what is new or changed since the plan last told, not that plan
        # over again.
        told_now = None if told is None else (told.output_snapshot or {}).get("now")
        title, body = message(
            composed,
            result,
            simulated=simulated,
            takes_worth=worth,
            ended=ended,
            now=marked(steps, told_now),
            hedges=hedges,
        )
        if late:
            body = _with_late(body, late)
        physical = bool(
            result.restrictions
            or result.best.shortfalls
            or result.best.imbalance_short_mwh > _MOVED
        )
        route = route_for("physical" if physical else "opportunity")
        notified = queue_notification(
            session,
            category=route.notification_category,
            severity="warning" if physical else "info",
            title=title,
            body=body + "\n\n" + addressed_line(route),
            # Once per plan and the plan it replaces: two workers on one change tell it once.
            dedupe_key=f"whole_book:{digest}:{told_digest or 'first'}",
            now=moment,
        )
    run_id = over.run_id if over is not None else f"wb-{uuid4().hex[:24]}"
    warnings = list(result.warnings)
    input_snapshot = {
        "trigger": trigger[:160],
        "as_of_utc": moment.isoformat(),
        "snapshot_id": manifest.snapshot_id,
    } | given_document(composed)
    output_snapshot = (
        result_dict(result)
        | {
            "digest": digest,
            "content_digest": content,
            "change": change,
            "decision": decision,
            "notified": notified,
            "idle": idle,
            "takes_worth": worth,
            "endings": ended,
            "hedges": hedges,
            "hedge_digest": hedged,
            "cutoff_digest": timed,
            "rest_digest": rest,
            "core_digest": plan_digest(result, composed.book.inflows),
            "today": {"day": composed.today.isoformat(), "moves": moves},
            # The steps of the gas days that have a schedule, each against the plan before.
            "now": (
                base_now
                if kept and base_now and _unmarked(base_now) == _unmarked(steps)
                else marked(steps, base_now)
            ),
            "restriction_ids": sorted(now_ids),
            "restriction_sources": composed.restriction_sources,
            "simulated": simulated,
            "timing": timing,
        }
        | ({"refresh": True} if kept else {})
        # What the time budget left unworked (``Solved.late``): said, never read as nothing.
        | ({"not_computed_in_time": late} if late else {})
    )
    source_refs = [manifest.snapshot_id] + sorted(
        {
            str(item.get("reference"))
            for item in composed.restriction_sources.values()
            if item.get("reference")
        }
    )
    if over is not None and not _take_over(
        session, over, input_snapshot, output_snapshot, source_refs, warnings, moment
    ):
        # Another writer refreshed the row after this run read it: its content is kept and
        # this run's is a row of its own (the read picks the newest), never written over it.
        over, run_id = None, f"wb-{uuid4().hex[:24]}"
    if over is None:
        persist_optimization_run(
            session,
            run_id=run_id,
            optimization_type=OPTIMIZATION_TYPE,
            decision_context="RUNTIME_DECISION",
            status="COMPLETED",
            input_snapshot=input_snapshot,
            output_snapshot=output_snapshot,
            source_refs=source_refs,
            warnings=warnings,
            created_at_utc=moment,
        )
    return {
        "status": "refreshed" if kept else "recorded",
        "run_id": run_id,
        "change": change,
        "decision": decision,
        "notified": notified,
        "digest": digest,
        "best": result.best.key,
        "timing": timing,
    }


class WholeBookConsumer:
    """Re-plans the whole book once per batch of changed inputs."""

    name = CONSUMER_NAME

    def accepts(self, record) -> bool:
        return record.event_type in ACCEPTED

    def handle(self, session, records, *, now_utc: datetime) -> dict[str, Any]:
        """Re-plan in the caller's transaction (``market_events.process``: tests, the ops
        script's one-off ``drain``). The live drain plans out of the claim instead
        (``whole_book_live.drain``). Either way one re-plan runs at a time: with the flight
        held elsewhere this raises, and the outbox retries the batch after its backoff."""

        from eurogas_nexus.application.whole_book_live import ReplanBusy, single_flight

        with single_flight(session.get_bind()) as held:
            if not held:
                raise ReplanBusy("another whole-book re-plan is running")
            return self._handle(session, records, now_utc=now_utc)

    def _handle(self, session, records, *, now_utc: datetime) -> dict[str, Any]:
        from eurogas_nexus.application.whole_book_live import replan_budget

        trigger, price_only = prepare(session, records, now=now_utc)
        summary = rerun(
            session, trigger=trigger, now=now_utc, price_only=price_only, budget=replan_budget()
        )
        return summary | {"events": len(records), "notified": bool(summary.get("notified"))}

    def drain_detached(self, session_factory, **options: Any) -> list[dict[str, Any]]:
        """The live drain: claim, solve and store in transactions of their own."""

        from eurogas_nexus.application.whole_book_live import drain

        return drain(session_factory, **options)


def prepare(session, records: Sequence[Any], *, now: datetime) -> tuple[str, bool]:
    """Link a batch's outages and name it: ``(trigger, price_only)`` (in the caller's
    transaction, before the book is read)."""

    from eurogas_nexus.application.pipeline_outages import link_outages

    # Link each REMIT message to the pipeline supplies it touches before the book is read
    # (the same call the LNG consumer makes: a repeated or older version changes nothing).
    outages = {
        str((record.payload_json or {}).get("message_id")): record.event_id
        for record in records
        if record.event_type == "outage.published"
        and (record.payload_json or {}).get("message_id")
    }
    if outages:
        link_outages(session, message_ids=set(outages), event_ids=outages, now=now)
    first = min(records, key=lambda record: (record.priority, record.event_id))
    trigger = f"{first.event_type} {first.subject_key}"
    if len(records) > 1:
        trigger += f" (+{len(records) - 1} more)"
    return trigger, all(record.event_type in PRICE_EVENTS for record in records)


def register() -> WholeBookConsumer:
    """Subscribe the consumer to the outbox (idempotent)."""

    from eurogas_nexus.application import market_events

    try:
        return market_events.consumer(CONSUMER_NAME)  # type: ignore[return-value]
    except KeyError:
        return market_events.register_consumer(WholeBookConsumer())  # type: ignore[return-value]


__all__ = [
    "ACCEPTED",
    "CONSUMER_NAME",
    "COOLDOWN",
    "HORIZON_DAYS",
    "OPTIMIZATION_TYPE",
    "SCHEDULED_DAYS",
    "TAKE_SAME",
    "Composed",
    "Endable",
    "WholeBookConsumer",
    "book_dict",
    "book_event",
    "compose",
    "endings",
    "given_document",
    "latest",
    "message",
    "over_days",
    "plan_digest",
    "register",
    "rerun",
    "take_changes",
]
