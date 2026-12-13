"""Beach-delivered gas over HTTP (Desk -> Beach delivery).

Reads need ``portfolio.read`` and show only the caller's books (the ORM applies book scope).
The daily records (the seller's nomination received, entry capacity booked and its
confirmation, the instruction to the scheduling agent, the allocation) need ``gas_day.record``;
benchmark values need ``portfolio.write``. Every write is audited. A reviewer or risk role reads
and never writes; a work mode or persona grants nothing. Nothing here sends a nomination, an
instruction, a booking or an order to anyone (AGENTS.md rule 8): the product records what a
person did elsewhere.

海滩交付接口：读取限本人账簿；每日记录需 gas_day.record，基准价格需 portfolio.write，
均记入审计；本产品从不发送提名、指示、预订或订单。
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from eurogas_nexus.api.routes.public.portfolio_common import env as _env

router = APIRouter(tags=["beach-delivery"])

_SOURCE = "runtime-postgresql:desk-beach-delivery"
_SIMULATED = "Simulated figures are marked simulated: an illustration, not a market price."
#: The largest benchmark file read in one request.
MAX_UPLOAD_BYTES = 2_000_000


def _require(request: Request, permission_name: str) -> Any:
    from eurogas_nexus.security.authorization import Permission, authorize

    permission = Permission(permission_name)
    principal = getattr(request.state, "identity", None)
    if principal is None or not authorize(principal, permission).allowed:
        raise HTTPException(status_code=403, detail={"code": "permission_denied",
                                                     "permission": permission.value})
    return principal


def _run(work, *, commit: bool = False):
    """Run ``work(session)`` with the store's errors as HTTP answers."""

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.beach_delivery import BeachError
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url
    from eurogas_nexus.security.portfolio_scope import BookScopeViolation

    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    try:
        with get_session_factory()() as session:
            result = work(session)
            if commit:
                session.commit()
            return result
    except BeachError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.payload()) from exc
    except BookScopeViolation as exc:
        raise HTTPException(status_code=403, detail={"code": "book_outside_scope",
                                                     "message": str(exc)}) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail={
            "code": "runtime_db_unavailable", "error_class": exc.__class__.__name__}) from exc


def _now() -> datetime:
    return datetime.now(UTC)


def _today(now: datetime) -> date:
    from eurogas_nexus.domain.market.gas_day import gas_day_label

    return date.fromisoformat(gas_day_label(now))


def _period(first: date | None, last: date | None, *, default_first: date,
            default_last: date) -> tuple[date, date]:
    from eurogas_nexus.application.beach_delivery import MAX_DAYS

    first = first or default_first
    last = last or (default_last if first == default_first else first)
    if last < first:
        raise HTTPException(status_code=422, detail={"code": "period_reversed",
                                                     "message": "last is before first"})
    if (last - first).days + 1 > MAX_DAYS:
        raise HTTPException(status_code=422, detail={
            "code": "period_too_long", "message": f"at most {MAX_DAYS} gas days a read"})
    return first, last


def _warnings(data: Any) -> list[str]:
    return [_SIMULATED] if _simulated(data) else []


def _simulated(data: Any) -> bool:
    if isinstance(data, dict):
        if data.get("simulated") is True:
            return True
        return any(_simulated(value) for value in data.values())
    if isinstance(data, list):
        return any(_simulated(value) for value in data)
    return False


# ----------------------------------------------------------------------------- reads


@router.get("/api/desk/beach/templates")
def get_templates(request: Request) -> dict:
    """The desk's beach contract templates: a starting point for a new contract's terms.

    海滩合同模板（新合同条款的起点）。
    """

    from eurogas_nexus.application.beach_delivery import templates

    _require(request, "portfolio.read")
    return _env({"templates": templates()}, request, "reference_data/desk", [])


@router.get("/api/desk/beach/contracts")
def get_contracts(request: Request) -> dict:
    """The active beach supply contracts in the caller's books, with their terms.

    本人账簿中的有效海滩供气合同及其条款。
    """

    from eurogas_nexus.application.beach_delivery import contract_payload, contracts

    _require(request, "portfolio.read")
    data = _run(lambda session: {"contracts": [
        {**contract_payload(item), "terms": item.terms.model_dump(mode="json")}
        for item in contracts(session)]})
    return _env(data, request, _SOURCE, [])


@router.get("/api/desk/beach/operations")
def get_operations(request: Request) -> dict:
    """Today's and tomorrow's gas day for every beach contract: expected flow, nomination,
    capacity held against need by stage, the next deadline, the instruction and its confirmed
    quantity, each with its unit, source and as-of.

    今日与明日气日：预期流量、提名、分阶段容量、下一截止时间、指示与确认量。
    """

    from eurogas_nexus.application.beach_delivery import operations

    _require(request, "portfolio.read")
    now = _now()
    data = _run(lambda session: operations(session, now=now))
    return _env(data, request, _SOURCE, _warnings(data))


@router.get("/api/desk/beach/performance")
def get_performance(
    request: Request,
    first: date | None = Query(default=None, description="First gas day; default the 1st of "
                               "this month"),
    last: date | None = Query(default=None, description="Last gas day; default today"),
    contract_id: str | None = Query(default=None, max_length=128),
) -> dict:
    """Benchmark-priced beach gas against the benchmark alone and against benchmark + premium,
    always together, per gas day and for the period.

    相对基准与相对基准加升水的表现（逐日与期间，二者并列）。
    """

    from eurogas_nexus.application.beach_delivery import performance_read
    from eurogas_nexus.application.caller import caller_of

    _require(request, "portfolio.read")
    now = _now()
    today = _today(now)
    first, last = _period(first, last, default_first=today.replace(day=1), default_last=today)
    caller = caller_of(request)
    data = _run(lambda session: performance_read(session, caller, first=first, last=last,
                                                 now=now, contract_id=contract_id))
    return _env(data, request, _SOURCE, _warnings(data))


@router.get("/api/desk/beach/benchmarks")
def get_benchmarks(
    request: Request,
    series: str | None = Query(default=None, max_length=32),
    since: str | None = Query(default=None, max_length=10,
                              description="Periods from this gas day or month on"),
) -> dict:
    """Benchmark values entered by hand or imported from the customer's own file (newest
    revision of each period), with who entered them and when.

    手工录入或自客户文件导入的基准价格（每期最新修订）。
    """

    from eurogas_nexus.application.beach_delivery import benchmark_values

    _require(request, "portfolio.read")
    data = _run(lambda session: {"values": benchmark_values(session, series=series,
                                                            since=since)})
    return _env(data, request, _SOURCE, _warnings(data))


@router.get("/api/desk/beach/{contract_id}/capacity")
def get_capacity(
    contract_id: str,
    request: Request,
    first: date | None = Query(default=None, description="First gas day; default today"),
    last: date | None = Query(default=None),
) -> dict:
    """Capacity need against held per gas day and stage: shortfall, the next deadline with its
    zone, and the overrun cost if nothing more is booked.

    每气日、每阶段的容量需求与持有：缺口、下一截止时间（含时区）与超量费用。
    """

    from eurogas_nexus.application.beach_delivery import capacity_read

    _require(request, "portfolio.read")
    now = _now()
    today = _today(now)
    first, last = _period(first, last, default_first=today, default_last=today + timedelta(1))
    data = _run(lambda session: capacity_read(session, contract_id, first, last, now=now))
    return _env(data, request, _SOURCE, _warnings(data))


@router.get("/api/desk/beach/{contract_id}/cost")
def get_cost(
    contract_id: str,
    request: Request,
    first: date | None = Query(default=None, description="First gas day; default the 1st of "
                               "this month"),
    last: date | None = Query(default=None),
) -> dict:
    """The cost of each gas day's gas at the contract price, in the contract's own units, with
    every input's source and whether it was entered by hand.

    按合同价格计算的每日气量成本（合同原生单位，注明来源与手工录入）。
    """

    from eurogas_nexus.application.beach_delivery import cost_read

    _require(request, "portfolio.read")
    now = _now()
    today = _today(now)
    first, last = _period(first, last, default_first=today.replace(day=1), default_last=today)
    data = _run(lambda session: cost_read(session, contract_id, first, last, now=now))
    return _env(data, request, _SOURCE, _warnings(data))


@router.get("/api/desk/beach/{contract_id}/pass-back")
def get_pass_back(
    contract_id: str,
    request: Request,
    first: date | None = Query(default=None, description="First gas day; default the 1st of "
                               "this month"),
    last: date | None = Query(default=None),
) -> dict:
    """The pass-back statement: each cost line the seller bears, per gas day, reconcilable to
    the daily records it was built from.

    成本转嫁对账单：卖方承担的每一项费用，逐日可追溯至每日记录。
    """

    from eurogas_nexus.application.beach_delivery import pass_back_read

    _require(request, "portfolio.read")
    now = _now()
    today = _today(now)
    first, last = _period(first, last, default_first=today.replace(day=1), default_last=today)
    data = _run(lambda session: pass_back_read(session, contract_id, first, last, now=now))
    return _env(data, request, _SOURCE, _warnings(data))


@router.get("/api/desk/beach/{contract_id}/balance")
def get_balance(contract_id: str, request: Request) -> dict:
    """The contract's part in its book's hub balance today and tomorrow: beach intake, sales
    out, the imbalance and its cash-out cost.

    合同在其账簿枢纽平衡中的贡献：海滩进气、售出、不平衡及其结算成本。
    """

    from eurogas_nexus.application.beach_delivery import balance_read
    from eurogas_nexus.application.caller import caller_of

    _require(request, "portfolio.read")
    now = _now()
    caller = caller_of(request)
    data = _run(lambda session: balance_read(session, caller, contract_id, now=now))
    return _env(data, request, _SOURCE, _warnings(data))


# ----------------------------------------------------------------------------- writes


class QuantityBody(BaseModel):
    """A nomination received from the seller, or an allocation, for one gas day."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    gas_day: date
    quantity: str = Field(min_length=1, max_length=32)
    unit: str | None = Field(default=None, max_length=16)
    #: When it was received (nomination) or published (allocation); default now.
    received_at: datetime | None = None
    origin: str = Field(default="hand", pattern="^(hand|import)$")
    source_reference: str | None = Field(default=None, max_length=160)
    note: str | None = Field(default=None, max_length=500)


class CapacityBody(BaseModel):
    """Entry capacity booked on the platform for one stage of the contract's plan."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    stage: str = Field(min_length=1, max_length=24)
    first_gas_day: date
    last_gas_day: date | None = None
    quantity: str = Field(min_length=1, max_length=32)
    unit: str | None = Field(default=None, max_length=16)
    price: str | None = Field(default=None, max_length=32)
    price_unit: str | None = Field(default=None, max_length=32)
    booked_by: str | None = Field(default=None, max_length=128)
    booked_at: datetime | None = None
    acquired_via: str = Field(default="auction", max_length=16)
    reference: str | None = Field(default=None, max_length=160)
    note: str | None = Field(default=None, max_length=500)


class ConfirmBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reference: str | None = Field(default=None, max_length=160)
    confirmed_at: datetime | None = None


class InstructionBody(BaseModel):
    """The instruction to the scheduling agent: prepared, marked as sent, or confirmed."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    gas_day: date
    status: str = Field(pattern="^(prepared|sent|confirmed)$")
    quantity: str | None = Field(default=None, max_length=32)
    unit: str | None = Field(default=None, max_length=16)
    note: str | None = Field(default=None, max_length=400)
    sent_at: datetime | None = Field(
        default=None, description="When it was actually sent (with its zone); only with "
        "status sent. The deadlines are read against it; unstated, the recorded time is used.")


class BenchmarkBody(BaseModel):
    """One benchmark value typed by hand from the customer's own entitlement."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    series: str = Field(min_length=1, max_length=32)
    period: str = Field(min_length=7, max_length=10, description="YYYY-MM-DD or YYYY-MM")
    value: str = Field(min_length=1, max_length=32)
    unit: str = Field(min_length=1, max_length=16)
    licence: str = Field(pattern="^(licensed|public)$")
    note: str | None = Field(default=None, max_length=500)


def _quantity(contract_id: str, kind: str, body: QuantityBody, request: Request) -> dict:
    from eurogas_nexus.application.beach_delivery import record_quantity

    principal = _require(request, "gas_day.record")
    now = _now()
    data = _run(lambda session: record_quantity(
        session, principal, contract_id, kind=kind, gas_day=body.gas_day,
        quantity=body.quantity, unit=body.unit, received_at=body.received_at,
        origin=body.origin, source_reference=body.source_reference, note=body.note, now=now),
        commit=True)
    return _env(data, request, _SOURCE, [])


@router.post("/api/desk/beach/{contract_id}/nominations")
def post_nomination(contract_id: str, body: QuantityBody, request: Request) -> dict:
    """Record the seller's nomination received for a gas day (a new revision; audited).

    记录卖方当日提名（新修订，记入审计）。
    """

    return _quantity(contract_id, "nomination", body, request)


@router.post("/api/desk/beach/{contract_id}/allocations")
def post_allocation(contract_id: str, body: QuantityBody, request: Request) -> dict:
    """Record the allocation for a gas day (a new revision; audited).

    记录气日分配量（新修订，记入审计）。
    """

    return _quantity(contract_id, "allocation", body, request)


@router.post("/api/desk/beach/{contract_id}/capacity")
def post_capacity(contract_id: str, body: CapacityBody, request: Request) -> dict:
    """Record entry capacity booked on the platform for a stage (audited). The booking itself
    is made on the platform, not here.

    记录在平台上预订的入口容量（记入审计）；预订本身不在本产品中进行。
    """

    from eurogas_nexus.application.beach_delivery import record_capacity

    principal = _require(request, "gas_day.record")
    now = _now()
    data = _run(lambda session: record_capacity(
        session, principal, contract_id, stage_key=body.stage, first_gas_day=body.first_gas_day,
        last_gas_day=body.last_gas_day, quantity=body.quantity, unit=body.unit,
        price=body.price, price_unit=body.price_unit, booked_by=body.booked_by,
        booked_at=body.booked_at, acquired_via=body.acquired_via, reference=body.reference,
        note=body.note, now=now), commit=True)
    return _env(data, request, _SOURCE, [])


@router.post("/api/desk/beach/{contract_id}/capacity/{booking_id}/confirm")
def post_capacity_confirm(contract_id: str, booking_id: str, body: ConfirmBody,
                          request: Request) -> dict:
    """Record that the platform confirmed a booking: who recorded it, when, its reference.

    记录平台对预订的确认（记录人、时间与参考号）。
    """

    from eurogas_nexus.application.beach_delivery import confirm_capacity

    principal = _require(request, "gas_day.record")
    now = _now()
    data = _run(lambda session: confirm_capacity(
        session, principal, contract_id, booking_id, reference=body.reference,
        confirmed_at=body.confirmed_at, now=now), commit=True)
    return _env(data, request, _SOURCE, [])


@router.post("/api/desk/beach/{contract_id}/instructions")
def post_instruction(contract_id: str, body: InstructionBody, request: Request) -> dict:
    """Record the instruction to the scheduling agent: prepared, marked as sent (who, when it
    was recorded and ``sent_at``, when it was actually sent, read against the nomination
    deadlines), or the quantity the scheduling agent confirmed. The product never sends it.

    记录给调度代理的指示：已准备、已标记发送（记录时间与实际发送时间，按实际发送时间判断截止）
    或代理确认量；本产品从不发送。
    """

    from eurogas_nexus.application.beach_delivery import record_instruction

    principal = _require(request, "gas_day.record")
    now = _now()
    data = _run(lambda session: record_instruction(
        session, principal, contract_id, gas_day=body.gas_day, status=body.status,
        quantity=body.quantity, unit=body.unit, note=body.note, now=now,
        sent_at=body.sent_at), commit=True)
    return _env(data, request, _SOURCE, [])


@router.post("/api/desk/beach/benchmarks")
def post_benchmark(body: BenchmarkBody, request: Request) -> dict:
    """Record one benchmark value typed by hand (a new revision; who and when are kept).

    手工录入一个基准价格（新修订，保留录入人与时间）。
    """

    from eurogas_nexus.application.beach_delivery import record_benchmark

    principal = _require(request, "portfolio.write")
    now = _now()
    data = _run(lambda session: record_benchmark(
        session, principal, series=body.series, period=body.period, value=body.value,
        unit=body.unit, licence=body.licence, note=body.note, now=now), commit=True)
    return _env(data, request, _SOURCE, [])


@router.post(
    "/api/desk/beach/benchmarks/import",
    openapi_extra={"requestBody": {"required": True, "content": {
        "text/csv": {"schema": {"type": "string"}}},
        "description": "The customer's own exported file: series,period,value,unit[,note]"}},
)
async def post_benchmark_import(
    request: Request,
    licence: str = Query(pattern="^(licensed|public)$"),
    file_name: str = Query(default="benchmarks.csv", min_length=1, max_length=256),
) -> dict:
    """Import benchmark values from the customer's own exported file; nothing is imported
    unless every row reads. The file is not stored: its name and SHA-256 are.

    自客户自有导出文件导入基准价格；任一行无法读取则全部不导入；文件本身不保存。
    """

    from eurogas_nexus.application.beach_delivery import import_benchmarks

    principal = _require(request, "portfolio.write")
    body = await request.body()
    if len(body) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail={
            "code": "file_too_large", "message": f"at most {MAX_UPLOAD_BYTES} bytes"})
    try:
        content = body.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=422, detail={
            "code": "file_not_text", "message": "the file is not UTF-8 text"}) from exc
    now = _now()
    data = await run_in_threadpool(lambda: _run(lambda session: import_benchmarks(
        session, principal, content=content, file_name=file_name, licence=licence, now=now),
        commit=True))
    return _env(data, request, _SOURCE, [])
