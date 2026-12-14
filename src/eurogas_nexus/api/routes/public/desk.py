"""The Today read: ``GET /api/desk/today`` (UX-05, STAB-02, FRESH-02), the gas day's status
writes, its reconciliation (``GET /api/desk/gas-day/{gas_day}/reconciliation``, SCHED-1), the
whole-book plan in force (``GET /api/desk/whole-book``, WB-2), a what-if on the whole book
(``POST /api/desk/whole-book/what-if``, WB-10), who a sale of the plan could be dealt with
bilaterally (``GET /api/desk/whole-book/bilateral-room``, WB-21) and the Operations timeline
(``GET /api/desk/operations/timeline``).

What changed and does it touch us, from the data that exists, computed once on the server
(``application/desk_today.py``): key figures, what changed, the book against the market and
the fundamentals. A read: nothing is written, no model is called, and every figure is what
the caller may already see on its own page.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from eurogas_nexus.api.routes.public.portfolio_common import env as _env
from eurogas_nexus.application.refreshable_reads import FORMAT_DESCRIPTION, REFRESH_FORMAT_PATTERN
from eurogas_nexus.application.warm_views import ViewSpec, warm_view
from eurogas_nexus.domain.contracts.price_terms import PriceTerms

router = APIRouter(tags=["desk"])


@router.get("/api/desk/today")
@warm_view(ViewSpec("desk.today", max_age_seconds=60, follows_deals=True))
def get_today(request: Request) -> dict:
    """Today: prices and day change, positions, the tightest limit, alerts and outages,
    the book against the market, storage and the NW Europe balance.

    今日概览：价格与日变动、头寸、最紧的限额、告警与停运、账簿对市场、储气与西北欧平衡。

    Each figure carries ``unit``, ``as_of``, ``state`` (current, late, stale, never, manual)
    and ``simulated``; ``stale_figures`` names the late and stale ones. A section with no
    data carries ``empty`` with the reason and the next action.
    """

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.desk_today import BALANCE_DAYS, build_today
    from eurogas_nexus.application.position_inputs import shared_position_snapshot
    from eurogas_nexus.application.projections.daily_closes import shared_daily_rows
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url

    if resolve_database_url() is None:
        return _env({}, request, "runtime-db-not-configured", ["RUNTIME_DB_NOT_CONFIGURED"])

    def balance() -> dict | None:
        # The balance page's own read, so the two cannot disagree; pass request by keyword so
        # @warm_view intercepts it instead of bypassing the cache.
        from eurogas_nexus.api.routes.public.fundamentals import get_nwe_balance

        response = get_nwe_balance(
            request=request,
            days=1,
            history_days=max(7, BALANCE_DAYS),
            format="json",
        )
        return response.get("data") if isinstance(response, dict) else None

    try:
        # The book, credit lines and mandates read the same closes and position snapshot once.
        with shared_daily_rows(), shared_position_snapshot(), get_session_factory()() as session:
            data = build_today(session, caller_of(request), balance_reader=balance)
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "runtime_db_unavailable", "error_class": exc.__class__.__name__},
        ) from exc
    return _env(data, request, "runtime-postgresql:desk-today", data["warnings"])


class GasDayStatusRequest(BaseModel):
    """A nomination or terminal step's status, recorded by hand (labelled and audited)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    gas_day: date
    line_ref: str = Field(min_length=3, max_length=160)
    step: str = Field(min_length=3, max_length=32)
    status: str = Field(min_length=3, max_length=24)
    quantity_mwh: float | None = Field(default=None, ge=0, le=10_000_000)
    note: str | None = Field(default=None, max_length=500)


@router.post("/api/desk/gas-day/status")
def post_gas_day_status(body: GasDayStatusRequest, request: Request) -> dict:
    """Record a nomination or terminal step's status for today's or tomorrow's gas day.

    记录提名或码头步骤状态（手工录入，标注并审计）；不提交任何提名。

    Status tracking only: nothing is nominated or sent. The line must be in the caller's own
    gas day (the books their mandate covers, or every book they may see without one); the
    status is stored as entered by hand, with who and when, and an audit event is written.
    Needs ``gas_day.record`` (SCHEDULER or ANALYST).
    """

    from datetime import UTC, datetime

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.gas_day_checklist import ChecklistError, record_status
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url
    from eurogas_nexus.security.authorization import Permission, authorize

    principal = getattr(request.state, "identity", None)
    if principal is None or not authorize(principal, Permission.GAS_DAY_RECORD).allowed:
        raise HTTPException(
            status_code=403,
            detail={"code": "permission_denied", "permission": Permission.GAS_DAY_RECORD.value},
        )
    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    try:
        with get_session_factory()() as session:
            result = record_status(
                session, caller_of(request), gas_day=body.gas_day, line_ref=body.line_ref,
                step=body.step, status=body.status, quantity_mwh=body.quantity_mwh,
                note=body.note, now=datetime.now(UTC),
            )
            session.commit()
        if not result.get("unchanged"):
            _gas_day_recorded()
    except ChecklistError as exc:
        status = 404 if exc.code == "line_not_in_scope" else 422
        raise HTTPException(status_code=status,
                            detail={"code": exc.code, "message": exc.detail}) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "runtime_db_unavailable", "error_class": exc.__class__.__name__},
        ) from exc
    return _env(result, request, "runtime-postgresql:desk-gas-day", [])


def _gas_day_recorded() -> None:
    """A status was recorded: the timeline and Today read it, for every reader of the desk,
    so the next read of either computes instead of answering from before it (review round 3,
    R11: a colleague's record showed about two minutes later, the poll plus a warm view
    answering from before the write). Those views follow captured deals; a record is rare
    (a few a gas day), so it uses the same signal."""

    import contextlib

    from eurogas_nexus.application.warm_views import views

    with contextlib.suppress(Exception):
        views().note_deals()


class GasDayStatusBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lines: list[GasDayStatusRequest] = Field(min_length=1, max_length=200)


@router.post("/api/desk/gas-day/status/batch")
def post_gas_day_status_batch(body: GasDayStatusBatchRequest, request: Request) -> dict:
    """Record several lines' statuses at once (an instruction sheet's lines).

    批量记录提名状态（每行单独审计，重复记录不新增）；不提交任何提名。

    The same check and record as ``POST /api/desk/gas-day/status`` for each line, the caller's
    gas day read once: each line gets its own audit row, a line already at the same status and
    quantity is left as it is (``unchanged``), and a line that cannot be recorded is reported
    (``refused`` with the reason) without stopping the others. Needs ``gas_day.record``.
    Nothing is nominated or sent.
    """

    from datetime import UTC, datetime

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.gas_day_checklist import ChecklistError, record_statuses
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url
    from eurogas_nexus.security.authorization import Permission, authorize

    principal = getattr(request.state, "identity", None)
    if principal is None or not authorize(principal, Permission.GAS_DAY_RECORD).allowed:
        raise HTTPException(
            status_code=403,
            detail={"code": "permission_denied", "permission": Permission.GAS_DAY_RECORD.value},
        )
    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    try:
        with get_session_factory()() as session:
            result = record_statuses(
                session, caller_of(request), now=datetime.now(UTC),
                items=[{"gas_day": line.gas_day, "line_ref": line.line_ref, "step": line.step,
                        "status": line.status, "quantity_mwh": line.quantity_mwh,
                        "note": line.note} for line in body.lines],
            )
            session.commit()
        if result.get("recorded"):
            _gas_day_recorded()
    except ChecklistError as exc:
        raise HTTPException(status_code=422,
                            detail={"code": exc.code, "message": exc.detail}) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "runtime_db_unavailable", "error_class": exc.__class__.__name__},
        ) from exc
    return _env(result, request, "runtime-postgresql:desk-gas-day", [])


@router.get("/api/desk/gas-day/{gas_day}/reconciliation")
def get_gas_day_reconciliation(
    gas_day: date,
    request: Request,
    hub: str | None = Query(default=None, min_length=2, max_length=16),
    counterparty: str | None = Query(default=None, min_length=1, max_length=160),
    kind: str | None = Query(default=None, max_length=32),
    book_id: str | None = Query(default=None, min_length=1, max_length=64),
    breaks_only: bool = Query(default=False),
    format: str = Query(default="json", pattern=REFRESH_FORMAT_PATTERN,
                        description=FORMAT_DESCRIPTION),
):
    """Why the gas day's trades, confirmations and nominations disagree (SCHED-1).

    燃气日对账：按枢纽与交易对手核对交易、对手确认、提名与 TSO 匹配，逐项解释差异与下一步（只读）。

    Per hub (point) and counterparty: the bilateral deals delivering on the gas day, the
    counterparty's confirmation where imported, the nominated quantity and the TSO's matched
    quantity where the scheduling import holds them; each break with its arithmetic in plain
    words and the next thing to check, ordered by the time left to the hub's next cut-off and
    the MWh at risk, with an indicative cash-out at the approved rate. Scope is the caller's
    gas day (mandated books, else every book they may see); needs ``portfolio.read``.
    ``format=csv``: one row per break, fixed header (the GOV-1 export decision applies).
    Read only: nothing is nominated, confirmed or sent.
    """

    from datetime import UTC, datetime

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.gas_day_reconciliation import (
        CSV_COLUMNS,
        ReconciliationError,
        csv_rows,
        reconciliation,
    )
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url
    from eurogas_nexus.security.authorization import Permission, authorize

    principal = getattr(request.state, "identity", None)
    if principal is None or not authorize(principal, Permission.PORTFOLIO_READ).allowed:
        raise HTTPException(
            status_code=403,
            detail={"code": "permission_denied", "permission": Permission.PORTFOLIO_READ.value},
        )
    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    try:
        with get_session_factory()() as session:
            payload = reconciliation(
                session, caller_of(request), gas_day, now=datetime.now(UTC), hub=hub,
                counterparty=counterparty, kind=kind, book_id=book_id, breaks_only=breaks_only,
            )
    except ReconciliationError as exc:
        status = 404 if exc.code == "book_not_in_scope" else 422
        raise HTTPException(status_code=status,
                            detail={"code": exc.code, "message": exc.detail}) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "runtime_db_unavailable", "error_class": exc.__class__.__name__},
        ) from exc
    if format == "csv":
        from eurogas_nexus.api.csv_export import csv_response

        return csv_response(csv_rows(payload), report=f"gas-day-reconciliation-{gas_day}",
                            columns=CSV_COLUMNS)
    return _env(payload, request, "runtime-postgresql:desk-gas-day-reconciliation", [])


@router.get("/api/desk/whole-book")
def get_whole_book_plan(request: Request) -> dict:
    """The whole-book plan in force: the ranked complete options of the latest run (WB-2).

    全账簿计划：最近一次运行给出的完整方案排序（只读）。

    The newest stored whole-book run (``application/whole_book_run``: every supply, delivery,
    route and hub market of today's and tomorrow's gas day as one network, re-planned when an
    input changes): each plan's steps (buy, sell, book capacity) with day, quantity, price and
    money, the flows on routes, the firm gas still short, what each outage costs the book, and
    what the run assumed and left out. ``plan`` is ``null`` with ``empty.code`` when no run is
    stored (``no_plan``) or the caller does not see every book in it (``not_in_scope``).
    Needs ``portfolio.read``. Read only: nothing is planned, traded, booked or nominated here.
    """

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.whole_book_view import plan_view
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url
    from eurogas_nexus.security.authorization import Permission, authorize

    principal = getattr(request.state, "identity", None)
    if principal is None or not authorize(principal, Permission.PORTFOLIO_READ).allowed:
        raise HTTPException(
            status_code=403,
            detail={"code": "permission_denied", "permission": Permission.PORTFOLIO_READ.value},
        )
    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    try:
        with get_session_factory()() as session:
            payload = plan_view(session)
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "runtime_db_unavailable", "error_class": exc.__class__.__name__},
        ) from exc
    warnings = list((payload.get("plan") or {}).get("warnings") or [])
    return _env(payload, request, "runtime-postgresql:desk-whole-book", warnings)


class WholeBookChange(BaseModel):
    """One change a what-if assumes: a line of the book goes, arrives later, or a line or a
    route is out."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: Literal["cancel", "delay", "outage"]
    #: ``in:<id>`` or ``out:<id>`` (a line of the book) or ``link:<id>`` (a route), as the
    #: read's ``choices`` name them.
    target: str = Field(min_length=4, max_length=200)
    #: cancel: the first gas day the line is gone (the plan's first gas day when not given).
    from_day: date | None = None
    #: delay: gas days later.
    days: int | None = Field(default=None, ge=1, le=31)
    #: outage: its gas days (one gas day when ``last_day`` is not given) and what is left.
    first_day: date | None = None
    last_day: date | None = None
    available_pct: float | None = Field(default=None, ge=0, le=100)


class WholeBookAddedCargo(BaseModel):
    """A cargo that is not in the book, added to the what-if: where it berths, its size,
    when, how fast it is sent out, what it costs and the book it would sit in."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: Literal["add_cargo"]
    #: A terminal's id or name, or a hub, as the read's ``choices.cargo`` names them.
    at: str = Field(min_length=2, max_length=128)
    #: Its size: energy aboard (MWh) or liquid LNG (m3), one of the two.
    energy_mwh: float | None = Field(default=None, gt=0, le=2_000_000)
    volume_m3: float | None = Field(default=None, gt=0, le=300_000)
    #: MWh per m3 of liquid LNG for ``volume_m3``; the desk's assumed factor when not given.
    mwh_per_m3: float | None = Field(default=None, ge=5.5, le=7.5)
    #: The gas day it berths (tomorrow's when not given).
    arrival_day: date | None = None
    #: Send-out a gas day (the terminal's rate on record when not given) and the last gas
    #: day of its send-out window (the cargo plan's last gas day of send-out when not given).
    send_out_mwh_per_day: float | None = Field(default=None, gt=0, le=1_000_000)
    send_out_last_day: date | None = None
    #: Days the ship still sails before it berths: the size is then what was loaded, and
    #: boil-off over them is taken off.
    sailing_days: float | None = Field(default=None, ge=0, le=60)
    #: Its purchase price (``price-terms/v1``, as a cargo contract holds it): fixed, or a hub
    #: index with a premium or discount. Not given: its cost is not in the plan's money.
    price_terms: PriceTerms | None = None
    #: The book it would sit in, one the plan holds lines of.
    book: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def _one_size(self) -> WholeBookAddedCargo:
        if (self.energy_mwh is None) == (self.volume_m3 is None):
            raise ValueError("an added cargo states its energy_mwh or its volume_m3, one of them")
        if self.mwh_per_m3 is not None and self.volume_m3 is None:
            raise ValueError("mwh_per_m3 goes with volume_m3")
        terms = self.price_terms
        if terms is not None:
            if terms.unit not in ("EUR/MWh", "GBP/MWh", "GBp/th", "USD/MMBtu"):
                raise ValueError("a cargo is priced in EUR/MWh, GBP/MWh, GBp/th or USD/MMBtu")
            if terms.basis == "formula":
                raise ValueError("a cargo here is priced fixed or at a hub index")
        return self


class WholeBookLimits(BaseModel):
    """What the plan may use: only these hubs to trade at, only these books' lines, and what
    is left alone (``trades``, ``capacity``, ``takes``)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    hubs: list[str] | None = Field(default=None, max_length=40)
    books: list[str] | None = Field(default=None, max_length=200)
    fixed: list[Literal["trades", "capacity", "takes"]] = Field(default_factory=list)


class WholeBookWhatIfRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    changes: list[
        Annotated[WholeBookChange | WholeBookAddedCargo, Field(discriminator="kind")]
    ] = Field(default_factory=list, max_length=12)
    limits: WholeBookLimits = Field(default_factory=WholeBookLimits)

    @model_validator(mode="after")
    def _few_cargoes(self) -> WholeBookWhatIfRequest:
        from eurogas_nexus.application.whole_book_add_cargo import MAX_CARGOES

        if sum(1 for item in self.changes if item.kind == "add_cargo") > MAX_CARGOES:
            raise ValueError(f"at most {MAX_CARGOES} added cargoes in one question")
        return self


@router.post("/api/desk/whole-book/what-if")
def post_whole_book_what_if(body: WholeBookWhatIfRequest, request: Request) -> dict:
    """What a change the caller names would do to the whole book, and the steps that answer it
    (WB-10).

    全账簿假设分析：取消或推迟一条业务线、假设一次停运、加入一船不在账簿中的货物，或限定可用的枢纽与账簿；返回影响与应对步骤（只读，不保存）。

    The book is read as the live run reads it and planned by the same engine without and with
    what was asked (``application/whole_book_what_if``): ``changes`` cancel a line (a cargo, a
    supply contract, a delivery), delay it by gas days, cap a line or a route for some gas
    days, or add a cargo that is not in the book (``add_cargo``: at a terminal or a hub, its
    size in MWh or m3 of LNG, its berth gas day, send-out rate and window, and its price as
    ``price-terms/v1``); ``limits`` name the only hubs to trade at, the only books to plan,
    and what to leave alone (new hub trades, new capacity, nominated takes). The answer is the
    money and the firm gas the change costs with the best plan, and that plan with its steps
    to take now, each marked against the plan without the change. With nothing asked it returns only
    ``choices``: the lines, routes, hubs and books that can be named, and under ``cargo`` the
    terminals (with the send-out rate on record), books, gas days and price terms a cargo can
    be added with. ``what_if`` is ``null``
    with ``empty.code`` when no line is in the plan's gas days (``no_book``) or the caller does
    not see every book in it (``not_in_scope``). Needs ``portfolio.read``. Nothing is stored,
    told, traded, booked or nominated, and no model is called.
    """

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.whole_book_what_if import WhatIfError, what_if
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url
    from eurogas_nexus.optimization.whole_book import NotSolved
    from eurogas_nexus.security.authorization import Permission, authorize

    principal = getattr(request.state, "identity", None)
    if principal is None or not authorize(principal, Permission.PORTFOLIO_READ).allowed:
        raise HTTPException(
            status_code=403,
            detail={"code": "permission_denied", "permission": Permission.PORTFOLIO_READ.value},
        )
    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    limits = body.limits.model_dump()
    changes = [item.model_dump(exclude_none=True, by_alias=True) for item in body.changes]
    try:
        with get_session_factory()() as session:
            payload = what_if(session, changes=changes, limits=limits)
    except WhatIfError as exc:
        raise HTTPException(
            status_code=422, detail={"code": "what_if_not_possible", "message": str(exc)}
        ) from exc
    except (ValueError, NotSolved) as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": "what_if_not_planned", "message": f"{type(exc).__name__}: {exc}"[:300]},
        ) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "runtime_db_unavailable", "error_class": exc.__class__.__name__},
        ) from exc
    found = payload.get("what_if") or {}
    warnings = ["A what-if: nothing is stored, traded, booked or nominated."]
    warnings += list((found.get("plan") or {}).get("warnings") or [])
    return _env(payload, request, "runtime-postgresql:desk-whole-book-what-if", warnings)


@router.get("/api/desk/whole-book/bilateral-room")
def get_whole_book_bilateral_room(
    request: Request,
    amount: float = Query(gt=0, le=1e12, description="The sale's worth, in `currency`."),
    currency: str = Query(pattern="^[A-Z]{3}$", description="The plan's currency."),
) -> dict:
    """Who a hub sale of the plan could be dealt with bilaterally: the room on each
    onboarded counterparty's credit line before and after the sale (WB-21).

    计划中的卖出若以双边方式成交：已准入交易对手的信用额度余额（只读）。

    A sell step names no buyer, and a sale over an exchange uses no credit line, so this is
    asked for one step, on request, and is never part of the plan
    (``application/whole_book_credit``). ``counterparties`` are those on the ETRM's access
    list in force today that hold a credit line, each with ``room`` (the Limits page's
    headroom), ``sale`` (the worth in the line's currency) and ``room_after``; ``fits`` is
    ``null`` where the sale cannot be converted to the line's currency. ``access_listed`` is
    ``false`` while the access list names no counterparty: every line is then given.
    Needs ``portfolio.read`` and ``risk.limits.read``. Read only: nothing deals.
    """

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application import whole_book_credit
    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.db.session import resolve_database_url
    from eurogas_nexus.security.authorization import Permission, authorize

    principal = getattr(request.state, "identity", None)
    for needed in (Permission.PORTFOLIO_READ, Permission.RISK_LIMITS_READ):
        if principal is None or not authorize(principal, needed).allowed:
            raise HTTPException(
                status_code=403,
                detail={"code": "permission_denied", "permission": needed.value},
            )
    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    try:
        payload = whole_book_credit.bilateral_room(
            caller_of(request), whole_book_credit.clock().date(),
            amount=amount, currency=currency,
        )
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "runtime_db_unavailable", "error_class": exc.__class__.__name__},
        ) from exc
    if payload is None:
        raise HTTPException(
            status_code=403,
            detail={"code": "permission_denied",
                    "permission": Permission.RISK_LIMITS_READ.value},
        )
    return _env(payload, request, "runtime-postgresql:desk-whole-book-bilateral-room", [])


@router.get("/api/desk/operations/timeline")
# Measured 1.1-1.6 s a read on the demo desk before the read stopped resolving marks it never
# uses (2026-12-03). Kept warm like deal P&L: a captured deal makes it unservable
# (``follows_deals``), and a recorded status (a write) makes the writer's view due first.
@warm_view(
    ViewSpec(
        "desk.operations_timeline", max_age_seconds=60, shared_by_scope=True, follows_deals=True
    )
)
def get_operations_timeline(
    request: Request,
    days: int = Query(default=8, ge=2, le=14),
) -> dict:
    """Operations: every physical flow per hub and gas day, from today's gas day on.

    运营时间线：从今日燃气日起，按枢纽列出每条实物流、每日平衡、截止时间与提名状态（只读）。

    The same lines and scope as "My gas day" and the daily balance, for ``days`` gas days; for
    today's and tomorrow's gas day each line carries its recorded status from the gas day
    checklist (to send, sent, confirmed, renominated; who recorded it and when). Quantities are
    in each hub's desk unit, signed into the hub + and out -, never added across hubs or days.
    Needs ``portfolio.read``. Read only: the product prepares the instruction sheet; a person
    sends it to the scheduling agent and records it with ``POST /api/desk/gas-day/status``.
    """

    from datetime import UTC, datetime

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.operations_timeline import operations_timeline
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url
    from eurogas_nexus.security.authorization import Permission, authorize

    principal = getattr(request.state, "identity", None)
    if principal is None or not authorize(principal, Permission.PORTFOLIO_READ).allowed:
        raise HTTPException(
            status_code=403,
            detail={"code": "permission_denied", "permission": Permission.PORTFOLIO_READ.value},
        )
    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    try:
        with get_session_factory()() as session:
            payload = operations_timeline(session, caller_of(request), now=datetime.now(UTC),
                                          days=days)
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "runtime_db_unavailable", "error_class": exc.__class__.__name__},
        ) from exc
    return _env(payload, request, "runtime-postgresql:desk-operations-timeline", [])
