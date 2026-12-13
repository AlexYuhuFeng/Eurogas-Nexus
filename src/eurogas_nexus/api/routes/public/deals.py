"""Deal capture over HTTP: import exchange exports, the blotter, phone trades and their ETRM
ticket, the ETRM entry sheet, the ETRM's bookings and the open differences, the close, and the
daily pack (SMALL_DESK_PLAN section 4, steps 1-2; D44: trades are provisional until the ETRM
books them).

Reads need ``portfolio.read`` and show only the caller's books (the ORM applies book scope);
writes (an import, a manual or phone deal, an ETRM ticket, assigning a trade's trader, book or
decision, a close, sending a pack, the pack schedule) need
``portfolio.write`` and are audited. The risk pack needs ``risk.limits.read`` as well. Nothing
here places, sends or pre-fills an order, nominates, settles or books (AGENTS.md rule 8).

交易捕获接口：导入、交易记录簿、ETRM 录入表、日终核对与日结、每日报告；仅限本人账簿，写入有审计。
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from eurogas_nexus.api.routes.public.portfolio_common import env as _env
from eurogas_nexus.application.warm_views import ViewSpec, warm_view

router = APIRouter(tags=["deals"])

MAX_UPLOAD_BYTES = 16 * 1024 * 1024
_SOURCE = "runtime-postgresql:desk-deals"


def _require(request: Request, permission_name: str) -> Any:
    from eurogas_nexus.security.authorization import Permission, authorize

    permission = Permission(permission_name)
    principal = getattr(request.state, "identity", None)
    if principal is None or not authorize(principal, permission).allowed:
        raise HTTPException(status_code=403, detail={"code": "permission_denied",
                                                     "permission": permission.value})
    return principal


def _entitled(principal):
    """The caller's commercial entitlement per source family (for linking an opportunity)."""

    from eurogas_nexus.application.projections.market_reads import row_allowed

    return lambda family: row_allowed(principal, family)


def _session_factory():
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url

    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    return get_session_factory()


def _run(work, *, commit: bool = False):
    """Run ``work(session)`` with the store's errors as HTTP answers."""

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.deal_capture import DealCaptureError
    from eurogas_nexus.security.portfolio_scope import BookScopeViolation

    factory = _session_factory()
    try:
        with factory() as session:
            result = work(session)
            if commit:
                session.commit()
            return result
    except DealCaptureError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail()) from exc
    except BookScopeViolation as exc:
        raise HTTPException(status_code=403, detail={"code": "book_outside_scope",
                                                     "message": str(exc)}) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "runtime_db_unavailable", "error_class": exc.__class__.__name__},
        ) from exc


def _deals_changed() -> None:
    """A deal was captured, corrected, cancelled or reclassified, or a day closed: the
    position views stop answering from before it and every open stream hears it now, not at
    the next poll (small-desk plan section 5, "within one second of a new deal")."""

    import contextlib

    from eurogas_nexus.api.stream_hub import get_hub
    from eurogas_nexus.application.warm_views import views

    with contextlib.suppress(Exception):
        views().note_deals()
    with contextlib.suppress(Exception):
        get_hub().poll_soon()


def _today() -> date:
    return datetime.now(UTC).date()


async def _body(request: Request) -> bytes:
    body = await request.body()
    if len(body) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail={"code": "file_too_large",
                                                     "message": f"at most {MAX_UPLOAD_BYTES} "
                                                                "bytes"})
    return body


# ----------------------------------------------------------------------------- reads


@router.get("/api/desk/deals/formats")
def get_deal_formats(request: Request) -> dict:
    """The export layouts the desk can import, the ETRM sheet layout, and file errors.

    交易文件格式与 ETRM 录入表布局（可编辑的格式文件）。
    """

    from eurogas_nexus.application.deal_capture import formats_catalogue

    _require(request, "portfolio.read")
    data = formats_catalogue()
    return _env(data, request, "deal-formats", data["errors"])


@router.get("/api/desk/deals")
def get_deals(
    request: Request,
    day: date | None = Query(default=None, description="Trade date; default today (UTC)"),
    trader: str | None = Query(default=None, max_length=128),
    hub: str | None = Query(default=None, max_length=16),
    venue: str | None = Query(default=None, max_length=32),
    book_id: str | None = Query(default=None, max_length=64),
    format: str = Query(default="json", pattern="^(json|csv)$"),
):
    """The day's trades (the Trades page): each with where it came from, its ETRM state, the
    decision linked and any look-alike (``same_as``: possibly the same trade twice), the unread
    rows, totals, the decisions a trade may be linked to (``choices.decisions``) and how trades
    reach the desk (``feeds``).

    当日交易：来源、ETRM 状态、关联决策、疑似重复、无法读取的行、汇总、
    可关联的决策与交易数据源状态。
    """

    from eurogas_nexus.application.deal_capture import blotter, books_choice
    from eurogas_nexus.application.trade_assignment import with_trades_page

    principal = _require(request, "portfolio.read")
    when = day or _today()
    entitled = _entitled(principal)

    def work(session):
        data = blotter(session, day=when, trader=trader, hub=hub, venue=venue, book_id=book_id)
        data["books"] = books_choice(session)
        return with_trades_page(session, data, day=when, entitled=entitled)

    data = _run(work)
    if format == "csv":
        from eurogas_nexus.api.csv_export import csv_response

        def flat(row: dict) -> dict:
            decision = row.get("decision") or {}
            out = {k: v for k, v in row.items()
                   if k not in ("source", "decision", "kept_beside", "same_as", "assigned")}
            out["source"] = (f"{row['source'].get('file_name')} line {row['source'].get('line')}"
                             if row["source"]["kind"] == "file" else
                             f"entered by hand by {row['source'].get('entered_by')}")
            out["decision"] = (f"{decision.get('kind')} {decision.get('ref')}"
                               if decision else "")
            return out

        rows = [flat(row) for row in data["deals"]]
        return csv_response(rows, report=f"deal-blotter-{when.isoformat()}")
    warnings = [] if not data["unreadable"] else [
        f"{len(data['unreadable'])} row(s) of the day's files could not be read"]
    return _env(data, request, _SOURCE, warnings)


@router.get("/api/desk/deals/history")
def get_deal_history(request: Request, deal_key: str = Query(min_length=3, max_length=200)
                     ) -> dict:
    """Every version of one deal, oldest first (corrections and cancellations kept)."""

    from eurogas_nexus.application.deal_capture import deal_history

    _require(request, "portfolio.read")
    return _env(_run(lambda session: deal_history(session, deal_key)), request, _SOURCE, [])


@router.get("/api/desk/deals/etrm-sheet")
def get_etrm_sheet(
    request: Request,
    day: date | None = Query(default=None),
    format: str = Query(default="xlsx", pattern="^(csv|xlsx)$"),
):
    """The day's deals laid out as the ETRM entry template (``etrm_entry_sheet.toml``).

    按 ETRM 录入模板布局生成当日交易（CSV 或 XLSX）。
    """

    from eurogas_nexus.api.csv_export import file_response
    from eurogas_nexus.application.deal_capture import etrm_sheet

    _require(request, "portfolio.read")
    when = day or _today()
    content, media, name = _run(lambda session: etrm_sheet(session, day=when,
                                                           file_format=format))
    return file_response(content, media_type=media, file_name=name, file_format=format)


@router.get("/api/desk/deals/pnl")
# Measured 0.6-0.9 s on every read of the demo desk (2026-12-03); a captured deal makes the
# view unservable (``follows_deals``), so no read shows P&L from before a deal.
@warm_view(ViewSpec("desk.deal_pnl", max_age_seconds=60, shared_by_scope=True, follows_deals=True))
def get_deal_pnl(request: Request, day: date | None = Query(default=None)) -> dict:
    """Day, month and year to date P&L of captured deals by trader and hub (desk estimate).

    捕获交易的当日、月初至今与年初至今损益（交易台估算，按交易员与枢纽）。
    """

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.deal_capture import day_pnl, day_status

    _require(request, "portfolio.read")
    when = day or _today()

    def work(session):
        pnl = day_pnl(session, caller_of(request), day=when)
        public = {key: pnl[key] for key in ("business_date", "by_trader_hub", "totals",
                                            "not_valued", "simulated_marks", "method")}
        public["status"] = day_status(session, when)
        # Beach gas bought at a benchmark plus a premium, month to date, at the same marks:
        # against the benchmark alone and against benchmark + premium, always together.
        from eurogas_nexus.application.beach_delivery import pnl_block

        beach = pnl_block(session, caller_of(request), day=when, marks=pnl["marks"],
                          simulated=bool(pnl["simulated_marks"]), now=datetime.now(UTC))
        if beach is not None:
            public["beach"] = beach
        return public, pnl["warnings"]

    data, warnings = _run(work)
    return _env(data, request, _SOURCE, warnings)


@router.get("/api/desk/deals/etrm-bookings")
def get_etrm_bookings(request: Request, day: date | None = Query(default=None)) -> dict:
    """The day's ETRM bookings read and the open differences: only what does not match.

    A trade the ETRM booked as captured is not listed. A difference is a field that differs
    (``field_differs``), a trade the ETRM has not booked (``not_booked``, still provisional)
    or a booking with no trade here (``etrm_only``).

    当日 ETRM 预订读取情况与未结差异（仅不一致项）。
    """

    from eurogas_nexus.application.etrm_bookings import open_differences

    _require(request, "portfolio.read")
    when = day or _today()
    data = _run(lambda session: open_differences(session, when))
    warnings = [] if data["read"] else ["the ETRM's bookings of this day have not been read"]
    return _env(data, request, _SOURCE, warnings)


@router.get("/api/desk/deals/pack")
def get_daily_pack(
    request: Request,
    day: date | None = Query(default=None),
    kind: str = Query(default="management", pattern="^(management|risk)$"),
    language: str = Query(default="en", pattern="^(en|zh-CN)$"),
    format: str = Query(default="pdf", pattern="^(pdf|xlsx)$"),
):
    """The daily pack as a file, for sending by hand (the same files the e-mail carries).

    每日报告文件（PDF 或 XLSX，中英文），可手工发送。
    """

    from eurogas_nexus.api.csv_export import file_response
    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.daily_pack import pack_data, render

    _require(request, "portfolio.read")
    if kind == "risk":
        _require(request, "risk.limits.read")
    when = day or _today()

    def work(session):
        data = pack_data(session, caller_of(request), day=when)
        return render(data, kind, language)

    pdf, xlsx, name = _run(work)
    if format == "pdf":
        return file_response(pdf, media_type="application/pdf", file_name=f"{name}.pdf",
                             file_format="pdf")
    return file_response(
        xlsx, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        file_name=f"{name}.xlsx", file_format="xlsx")


@router.get("/api/desk/deals/pack-schedule")
def get_pack_schedule(request: Request) -> dict:
    """When the daily pack is sent by itself, and whether recipient lists exist."""

    from eurogas_nexus.application.daily_pack import KINDS, load_schedule, recipient_channels

    _require(request, "portfolio.read")

    def work(session):
        data = load_schedule(session)
        data["recipients"] = {kind: len(recipient_channels(session, kind)) for kind in KINDS}
        return data

    return _env(_run(work), request, _SOURCE, [])


# ----------------------------------------------------------------------------- writes


@router.post(
    "/api/desk/deals/import",
    openapi_extra={"requestBody": {"required": True, "content": {
        "text/csv": {"schema": {"type": "string"}},
        "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        "description": "The exchange export as sent by the exchange (CSV)"}},
)
async def post_deal_import(
    request: Request,
    book_id: str = Query(min_length=1, max_length=64),
    file_name: str = Query(default="upload.csv", min_length=1, max_length=256),
    format: str | None = Query(default=None, max_length=64,
                               description="A format name; omitted: recognised by headers"),
) -> dict:
    """Import an exchange export into a book: new, corrected, cancelled, repeated, unread.

    导入交易所导出文件：新增、更正、取消、重复与无法读取的行逐一报告。
    """

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.deal_capture import import_file

    _require(request, "portfolio.write")
    body = await _body(request)
    caller = caller_of(request)

    def work(session):
        return import_file(session, caller, body, file_name=file_name, book_id=book_id,
                           format_name=format, origin="upload").as_dict()

    data = await run_in_threadpool(lambda: _run(work, commit=True))
    _deals_changed()
    warnings = [] if not data["problems"] else [
        f"{len(data['problems'])} row(s) could not be read; they are listed on the blotter"]
    assumed = sum(1 for deal in data["deals"] if deal.get("notes"))
    if assumed:
        warnings.append(f"{assumed} row(s) stated no price unit and were read in the hub's quote "
                        "unit; each says which")
    return _env(data, request, _SOURCE, warnings)


class ManualDeal(BaseModel):
    """A deal entered by hand (canonical field names); marked as entered by hand."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    deal_key: str | None = Field(default=None, max_length=200)
    venue: str | None = Field(default=None, max_length=32)
    venue_trade_id: str | None = Field(default=None, max_length=128)
    trade_date: date | None = None
    trade_time: datetime | None = None
    trader: str | None = Field(default=None, max_length=128)
    counterparty: str | None = Field(default=None, max_length=160)
    cleared: bool | None = None
    hub: str | None = Field(default=None, max_length=16)
    product: str | None = Field(default=None, max_length=32)
    delivery_start: date | None = None
    delivery_end: date | None = None
    side: str | None = Field(default=None, pattern="^(buy|sell)$")
    volume: str | None = Field(default=None, max_length=32, pattern=r"^-?[0-9]+(\.[0-9]+)?$")
    volume_unit: str | None = Field(default=None, max_length=16)
    price: str | None = Field(default=None, max_length=32, pattern=r"^-?[0-9]+(\.[0-9]+)?$")
    price_unit: str | None = Field(default=None, max_length=16)
    physical: bool | None = None
    instrument: str | None = Field(default=None, max_length=16)
    fees: str | None = Field(default=None, max_length=32, pattern=r"^-?[0-9]+(\.[0-9]+)?$")
    fee_currency: str | None = Field(default=None, pattern="^[A-Z]{3}$")
    status: str | None = Field(default=None, pattern="^(live|cancelled)$")
    book: str = Field(min_length=1, max_length=64)
    #: ``phone``: a phone trade recorded once (D44); default ``hand``.
    source: str | None = Field(default=None, pattern="^(hand|phone)$")
    #: A phone trade's call reference (free text: a recorder id, a line and time).
    call_reference: str | None = Field(default=None, max_length=200)
    #: Keep the trade beside a possible duplicate the answer named (``possible_duplicate_trade``).
    keep_both: bool = False


@router.post("/api/desk/deals/manual")
def post_manual_deal(body: ManualDeal, request: Request) -> dict:
    """Enter a broker or bilateral deal by hand, record a phone trade once (``source``
    ``phone``: the ETRM's fields and the call reference), or correct or cancel either.

    A new phone trade that looks like a live trade of the same day (same counterparty, side,
    hub, period, volume and price) answers ``409 possible_duplicate_trade`` with those trades;
    sent again with ``keep_both`` it is kept beside them. Audited.

    手工录入经纪或双边交易，或一次性录入电话交易（ETRM 字段与通话参考），
    或更正、取消（标注来源并审计）；疑似重复时提示，确认后保留两笔。
    """

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.deal_capture import enter_manual_deal

    _require(request, "portfolio.write")
    values = body.model_dump(exclude_none=True,
                             exclude={"source", "call_reference", "keep_both"})
    for name in ("cleared", "physical"):
        if name in values:
            values[name] = "yes" if values[name] else "no"
    for name in ("trade_date", "delivery_start", "delivery_end"):
        if name in values:
            values[name] = values[name].isoformat()
    if "trade_time" in values:
        moment = values["trade_time"]
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        values["trade_time"] = moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S")
    caller = caller_of(request)
    data = _run(lambda session: enter_manual_deal(
        session, caller, values, source=body.source or "hand",
        call_reference=body.call_reference, keep_both=body.keep_both), commit=True)
    _deals_changed()
    warnings = [] if not data.get("kept_beside") else [
        f"kept beside a possible duplicate: {', '.join(data['kept_beside'])}"]
    return _env(data, request, _SOURCE, warnings)


class EtrmTicket(BaseModel):
    """Make the ETRM ticket (``etrm.ticket.v1``) for provisional phone trades."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    deal_keys: list[str] = Field(min_length=1, max_length=200)
    #: Make it again for a trade ticketed before (the file says ``resent YES``; recorded).
    again: bool = False


@router.post("/api/desk/deals/etrm-ticket")
def post_etrm_ticket(body: EtrmTicket, request: Request) -> dict:
    """Make the pre-filled ETRM ticket for provisional phone trades not yet ticketed.

    The answer carries the ticket file (``content``, ``file_name``, ``media_type``; our trade
    id in the ``external_reference`` column). Each trade records the ticket (when, by whom, the
    file's name), audited. A trade ticketed before needs ``again`` (``409
    ticket_already_made``); a trade that is not a live, provisional phone trade is refused
    (``409 ticket_trade_not_eligible``). Nothing is written to the ETRM: its own controls book
    the ticket.

    为临时电话交易生成 ETRM 预填单（etrm.ticket.v1），在每笔交易上记录并审计；不写入 ETRM。
    """

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.etrm_ticket import make_ticket

    _require(request, "portfolio.write")
    caller = caller_of(request)
    data = _run(lambda session: make_ticket(session, caller, body.deal_keys, again=body.again),
                commit=True)
    _deals_changed()
    warnings = [] if not data["again"] else [
        "made again: the ETRM may already hold a ticket for these trades (resent YES)"]
    return _env(data, request, _SOURCE, warnings)


class AssignTrade(BaseModel):
    """Give a trade its trader and book, link the decision behind it, or keep look-alikes
    apart (each optional; at least one)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    deal_key: str = Field(min_length=3, max_length=200)
    trader: str | None = Field(default=None, max_length=128)
    book: str | None = Field(default=None, max_length=64)
    #: ``opportunity`` (an opportunity's id) or ``hedge_band`` (the contract's id).
    decision_kind: str | None = Field(default=None, pattern="^(opportunity|hedge_band)$")
    decision_ref: str | None = Field(default=None, max_length=128)
    #: Remove the decision linked.
    clear_decision: bool = False
    #: Trades of the same day that look the same and are different trades (kept both).
    keep_apart_from: list[str] | None = Field(default=None, max_length=20)


@router.post("/api/desk/deals/assign")
def post_assign_trade(body: AssignTrade, request: Request) -> dict:
    """Assign a live trade's trader and book (only before the ETRM books it: ``409
    trade_booked_in_etrm``; a new version, kept by later exports), link or clear the decision
    behind it (an opportunity or a hedge band of the caller's: ``404 decision_not_found``), or
    record that a look-alike trade of the day is a different trade. Audited. Nothing is
    written to the ETRM.

    指定交易的交易员与账簿（ETRM 预订前）、关联或取消关联决策、
    或确认相似交易为不同交易；有审计，不写入 ETRM。
    """

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.trade_assignment import assign_trade

    principal = _require(request, "portfolio.write")
    caller = caller_of(request)
    entitled = _entitled(principal)
    data = _run(lambda session: assign_trade(
        session, caller, body.deal_key, trader=body.trader, book=body.book,
        decision_kind=body.decision_kind, decision_ref=body.decision_ref,
        clear_decision=body.clear_decision, keep_apart_from=body.keep_apart_from,
        entitled=entitled), commit=True)
    _deals_changed()
    warnings = [] if not data["ticket_made_before"] else [
        "the ETRM ticket was made with the earlier trader or book: make it again"]
    return _env(data, request, _SOURCE, warnings)


class ResolveProblem(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    note: str = Field(min_length=3, max_length=300)


@router.post("/api/desk/deals/problems/{problem_id}/resolve")
def post_resolve_problem(problem_id: str, body: ResolveProblem, request: Request) -> dict:
    """Mark an unread row as dealt with (entered by hand, or not a deal), with a note."""

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.deal_capture import resolve_problem

    _require(request, "portfolio.write")
    caller = caller_of(request)
    data = _run(lambda session: resolve_problem(session, caller, problem_id, note=body.note),
                commit=True)
    return _env(data, request, _SOURCE, [])


@router.post(
    "/api/desk/deals/eod-check",
    deprecated=True,
    openapi_extra={"requestBody": {"required": True, "content": {
        "text/csv": {"schema": {"type": "string"}}},
        "description": "The ETRM's trade export for the day (import_etrm_trades columns)"}},
)
async def post_eod_check(
    request: Request,
    day: date | None = Query(default=None),
    file_name: str = Query(default="etrm-export.csv", min_length=1, max_length=256),
) -> dict:
    """Deprecated: compare the day's captured deals with an ETRM export file (stores nothing).

    The ETRM's bookings are read once through ``POST /api/desk/deals/etrm-bookings`` and the
    open differences are ``GET /api/desk/deals/etrm-bookings``.

    已弃用：ETRM 预订记录改由 etrm-bookings 读取并保存。
    """

    from eurogas_nexus.application.deal_capture import eod_check

    _require(request, "portfolio.read")
    body = await _body(request)
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = body.decode("cp1252", errors="replace")
    when = day or _today()
    data = await run_in_threadpool(
        lambda: _run(lambda session: eod_check(session, day=when, etrm_text=text,
                                               etrm_file_name=file_name)))
    return _env(data, request, _SOURCE, [_EOD_CHECK_DEPRECATED])


_EOD_CHECK_DEPRECATED = (
    "DEPRECATED: POST /api/desk/deals/eod-check is replaced by POST /api/desk/deals/etrm-bookings "
    "(read and store the ETRM's bookings) and GET /api/desk/deals/etrm-bookings (the open "
    "differences); removal planned 2027-03-31"
)


class PositionKind(BaseModel):
    """A person's choice that a captured deal counts as physical or financial."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    deal_key: str = Field(min_length=3, max_length=200)
    #: ``physical`` or ``financial``; ``null`` withdraws the choice (the rule file decides).
    kind: str | None = Field(default=None, pattern="^(physical|financial)$")
    note: str | None = Field(default=None, max_length=300)


@router.post("/api/desk/deals/position-kind")
def post_position_kind(body: PositionKind, request: Request) -> dict:
    """Count a captured deal as physical or financial (entered by hand, audited), or withdraw
    the choice so the rule file decides again.

    指定捕获交易在头寸中计为实物或金融（手工录入并审计），或撤销指定。
    """

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.deal_capture import set_position_kind

    _require(request, "portfolio.write")
    caller = caller_of(request)
    data = _run(lambda session: set_position_kind(session, caller, body.deal_key,
                                                  kind=body.kind, note=body.note),
                commit=True)
    _deals_changed()
    return _env(data, request, _SOURCE, [])


@router.post(
    "/api/desk/deals/etrm-bookings",
    openapi_extra={"requestBody": {"required": True, "content": {
        "text/csv": {"schema": {"type": "string"}},
        "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        "description": "The ETRM's bookings export (etrm.bookings.v1 columns)"}},
)
async def post_etrm_bookings(
    request: Request,
    file_name: str = Query(default="etrm-bookings.csv", min_length=1, max_length=256),
) -> dict:
    """Read the ETRM's bookings and store each one (``etrm.bookings.v1``); audited.

    Rows in books that are not yours are not read and are listed with the reason. The trades
    of the days the file covers are matched again: booked, or still provisional.

    读取并逐条保存 ETRM 预订记录（etrm.bookings.v1），重新匹配相关交易日的交易；有审计。
    """

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.etrm_bookings import import_bookings

    _require(request, "portfolio.write")
    body = await _body(request)
    caller = caller_of(request)
    data = await run_in_threadpool(lambda: _run(
        lambda session: import_bookings(session, caller, body, file_name=file_name),
        commit=True))
    _deals_changed()
    refused = data["import"]["refused"]
    warnings = [] if not refused else [f"{len(refused)} row(s) of the file were not read"]
    return _env(data, request, _SOURCE, warnings)


class TakeBooking(BaseModel):
    """Take the ETRM's booking for one open difference (the ETRM wins)."""

    model_config = ConfigDict(extra="forbid")
    day: date
    difference_id: str = Field(min_length=8, max_length=32, pattern="^[0-9a-f]+$")


@router.post("/api/desk/deals/etrm-bookings/take")
def post_take_etrm_booking(body: TakeBooking, request: Request) -> dict:
    """Take the ETRM's booking for an open difference: the trade takes the ETRM's values (a
    new version; the earlier one is kept), or a booking with no trade is added as booked.
    Taking the same difference twice answers 404 ``difference_not_open``. Audited.

    采用 ETRM 预订：交易按 ETRM 记录更新（保留旧版本），或将仅 ETRM 有的预订加入；有审计。
    """

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.etrm_bookings import take_booking

    _require(request, "portfolio.write")
    caller = caller_of(request)
    data = _run(lambda session: take_booking(session, caller, day=body.day,
                                             difference_id=body.difference_id), commit=True)
    _deals_changed()
    return _env(data, request, _SOURCE, [])


class CloseDay(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: date
    #: Refused when not empty: the close reads the stored ETRM bookings
    #: (``POST /api/desk/deals/etrm-bookings``), not a file sent with it.
    etrm_file_name: str | None = Field(default=None, max_length=256)
    etrm_csv: str | None = Field(default=None, max_length=MAX_UPLOAD_BYTES)
    #: Refused when not empty: a pair that agrees needs no note; one note covers the close.
    acknowledgements: dict[str, str] | None = Field(default=None, max_length=5000)
    #: Required when open differences remain; recorded with each of them.
    note: str | None = Field(default=None, max_length=500)


@router.post("/api/desk/deals/close")
def post_close_day(body: CloseDay, request: Request) -> dict:
    """Close the day against the ETRM's stored bookings; with open differences left, a note
    is needed and recorded with each. Trades still provisional are named. Audited.

    日结：依据已保存的 ETRM 预订；仍有未结差异时须填写说明；仍为临时的交易逐一列明；有审计。
    """

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.deal_capture import close_day

    _require(request, "portfolio.write")
    refused = [name for name in ("etrm_file_name", "etrm_csv", "acknowledgements")
               if getattr(body, name)]
    if refused:
        raise HTTPException(status_code=422, detail={
            "code": "close_takes_no_etrm_file",
            "message": "the close reads the ETRM's stored bookings; read the export with POST "
                       "/api/desk/deals/etrm-bookings and send only the day and a note",
            "fields": refused})
    caller = caller_of(request)
    data = _run(lambda session: close_day(session, caller, day=body.day, note=body.note),
                commit=True)
    _deals_changed()
    return _env(data, request, _SOURCE, [])


class SendPack(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: date | None = None
    kinds: list[str] = Field(default_factory=lambda: ["management", "risk"], max_length=2)
    languages: list[str] = Field(default_factory=lambda: ["en", "zh-CN"], max_length=2)


@router.post("/api/desk/deals/pack/send")
def post_send_pack(body: SendPack, request: Request) -> dict:
    """Queue the daily packs for e-mail to the configured recipient lists (a trader's click).

    将每日报告加入邮件发送队列（发送至已配置的收件人列表）。
    """

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.daily_pack import queue_packs

    _require(request, "portfolio.write")
    if "risk" in body.kinds:
        _require(request, "risk.limits.read")
    caller = caller_of(request)
    data = _run(lambda session: queue_packs(
        session, caller, day=body.day or _today(), kinds=body.kinds,
        languages=body.languages, trigger="click"), commit=True)
    return _env({"queued": data}, request, _SOURCE, [])


class PackSchedule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool
    at_local: str = Field(default="18:30", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    timezone: str = Field(default="Europe/London", max_length=64)
    weekdays: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4], max_length=7)
    kinds: list[str] = Field(default_factory=lambda: ["management", "risk"], max_length=2)
    languages: list[str] = Field(default_factory=lambda: ["en", "zh-CN"], max_length=2)


@router.put("/api/desk/deals/pack-schedule")
def put_pack_schedule(body: PackSchedule, request: Request) -> dict:
    """Turn the scheduled daily pack on or off and set its time (audited)."""

    from eurogas_nexus.application.caller import caller_of
    from eurogas_nexus.application.daily_pack import save_schedule
    from eurogas_nexus.application.deal_capture import actor_of

    _require(request, "portfolio.write")
    actor = actor_of(caller_of(request))
    data = _run(lambda session: save_schedule(session, body.model_dump(), actor=actor,
                                              now=datetime.now(UTC)), commit=True)
    return _env(data, request, _SOURCE, [])
