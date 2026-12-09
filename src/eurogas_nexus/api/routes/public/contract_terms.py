"""A contract's term bank over HTTP (application/contract_terms.py).

Reads need ``portfolio.read``; a contract outside the caller's books answers 404 (the ORM
applies book scope). Recording, confirming, rejecting or removing a term, and reading a signed or
scanned copy into proposals, need ``portfolio.write`` and are governed, audited writes
(``contract.terms.update``, ``contract.terms.document``). A reviewer or risk role reads and
never writes; a work mode or persona grants nothing. The document is never kept (only its
SHA-256 and page counts), and nothing is sent to anyone. The model is asked only when the
caller asks for it, holds the AI authority, the use is on, and the administrator's AI data
sharing allows contract text (individual contracts and counterparty names).

合同条款库接口：读取需 portfolio.read；记录、确认、驳回、删除条款及读取合同文件需
portfolio.write，均审计；文件不保存；仅在管理员允许合同文本外发时才调用模型。
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from eurogas_nexus.api.routes.public.portfolio_common import env as _env

router = APIRouter(tags=["contract-terms"])

_SOURCE = "runtime-postgresql:contract-term-bank"


def _now() -> datetime:
    return datetime.now(UTC)


def _today(now: datetime) -> date:
    from eurogas_nexus.domain.market.gas_day import gas_day_label

    return date.fromisoformat(gas_day_label(now))


def _require(request: Request, permission_name: str) -> Any:
    from eurogas_nexus.security.authorization import Permission, authorize

    permission = Permission(permission_name)
    principal = getattr(request.state, "identity", None)
    if principal is None or not authorize(principal, permission).allowed:
        raise HTTPException(status_code=403, detail={"code": "permission_denied",
                                                     "permission": permission.value})
    return principal


def _actor(principal: Any) -> str:
    return str(getattr(principal, "name", None) or getattr(principal, "principal_id", None)
               or "api")


def _run(work, *, commit: bool = False):
    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.contract_terms import TermBankError
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url

    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    try:
        with get_session_factory()() as session:
            result = work(session)
            if commit:
                session.commit()
            return result
    except TermBankError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.payload()) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail={
            "code": "runtime_db_unavailable", "error_class": exc.__class__.__name__}) from exc


class TermBody(BaseModel):
    """One term: add or change it (``confirmed`` or ``proposed`` with ``params``), confirm the
    waiting proposal (``confirmed`` without ``params``), reject it, or remove the term."""

    model_config = ConfigDict(extra="forbid")
    term_type: str | None = Field(default=None, max_length=32)
    params: dict[str, Any] | None = None
    status: Literal["confirmed", "proposed", "rejected", "removed"]
    reason: str | None = Field(default=None, max_length=500)


@router.get("/api/contracts/{contract_id}/terms")
def get_terms(contract_id: str, request: Request) -> dict:
    """The contract's terms (in force and waiting), the documents read and its methodology.

    合同条款（生效与待确认）、已读取的文件，以及由已确认条款生成的计算方法。
    """

    from eurogas_nexus.application.contract_terms import bank

    _require(request, "portfolio.read")
    return _env(_run(lambda session: bank(session, contract_id)), request, _SOURCE, [])


@router.get("/api/contracts/{contract_id}/terms/ledger")
def get_ledger(contract_id: str, request: Request, first: date | None = Query(None),
               last: date | None = Query(None)) -> dict:
    """The confirmed terms run over the allocated quantities: the tolerance band each day,
    each take-or-pay period and the make-up balance, in MWh.

    按日分配量运行已确认条款：容差带、照付不议期间与补提余额（MWh）。
    """

    from eurogas_nexus.application.contract_terms import default_window, ledger_read

    _require(request, "portfolio.read")
    today = _today(_now())
    lo, hi = default_window(today)
    data = _run(lambda session: ledger_read(session, contract_id, first=first or lo,
                                            last=last or hi, today=today))
    warnings = []
    if data.get("missing"):
        warnings.append("Not confirmed yet, so not calculated: "
                        + ", ".join(data["missing"]) + ".")
    return _env(data, request, _SOURCE, warnings)


@router.get("/api/contracts/{contract_id}/terms/{term_key}/revisions")
def get_revisions(contract_id: str, term_key: str, request: Request) -> dict:
    """Every revision of one term, oldest first. 单条条款的全部修订。"""

    from eurogas_nexus.application.contract_terms import history

    _require(request, "portfolio.read")
    return _env(_run(lambda session: history(session, contract_id, term_key)), request,
                _SOURCE, [])


@router.put("/api/contracts/{contract_id}/terms/{term_key}")
def put_term(contract_id: str, term_key: str, body: TermBody, request: Request) -> dict:
    """Record one term by hand, confirm or reject the proposal waiting on it, or remove it.

    人工记录条款、确认或驳回待定提议，或删除条款（需说明原因）；均审计。
    """

    from eurogas_nexus.application.contract_terms import record_term

    principal = _require(request, "portfolio.write")
    now = _now()
    data = _run(lambda session: record_term(
        session, _actor(principal), contract_id, term_key, term_type=body.term_type,
        params=body.params, status=body.status, reason=body.reason, now=now), commit=True)
    return _env(data, request, _SOURCE, [])


def _read_document(contract_id: str, content: bytes, file_name: str, actor: str,
                   model: Any, want_model: bool, request: Request, principal: Any) -> Any:
    from eurogas_nexus.application.contract_terms import read_document

    now = _now()

    def work(session):
        result = read_document(session, actor, contract_id, content, file_name, now=now,
                               model=model, want_model=want_model)
        if want_model and model is not None and result.ai != "off":
            from eurogas_nexus.api.routes.public.explain import _audit

            _audit(session, request, principal, f"contract:{contract_id}",
                   f"ai={result.ai}; proposed={len(result.recorded)}; "
                   f"set_aside={len(result.set_aside)}",
                   action="ai.contract_terms_draft", model=model)
        return result

    return _run(work, commit=True)


@router.post("/api/contracts/{contract_id}/terms/documents")
async def post_document(
    contract_id: str,
    request: Request,
    file_name: str = Query("contract.pdf", max_length=200),
    use_model: bool = Query(False),
) -> dict:
    """Read the contract's signed or scanned PDF and record the terms it states as proposals.

    The body is the PDF (``Content-Type: application/pdf``). Each term found is recorded as a
    proposal with its page and words; terms already held with the same parameters are left as
    they are. With ``use_model=true`` the model may propose the terms the product's reading
    missed (see the module docstring for when it is asked). The document is not kept.

    读取合同签署件或扫描件，将识别出的条款记为待确认提议（附页码与原文）；文件不保存。
    """

    from eurogas_nexus.application.contract_intake import MAX_PDF_BYTES
    from eurogas_nexus.security.rate_limit import read_body_limited

    principal = _require(request, "portfolio.write")
    model = None
    if use_model:
        from eurogas_nexus.api.dependencies.ai_authority import ai_caller
        from eurogas_nexus.api.routes.public.explain import _model_for

        model = _model_for(ai_caller(request), answer=True, use="contract_terms_draft")
    raw_length = (request.headers.get("content-length") or "").strip()
    if raw_length.isdigit() and int(raw_length) > MAX_PDF_BYTES:
        raise HTTPException(status_code=413, detail={"code": "pdf_too_large"})
    try:
        content = await read_body_limited(request, MAX_PDF_BYTES)
    except HTTPException as exc:
        raise HTTPException(status_code=413, detail={"code": "pdf_too_large"}) from exc
    result = await run_in_threadpool(_read_document, contract_id, content, file_name,
                                     _actor(principal), model, use_model, request, principal)
    warnings = list(result.warnings)
    if use_model and model is None:
        warnings.insert(0, "The model was not used: it is not available to you here. Only the "
                           "product's own reading is proposed.")
    data = {"contract_id": contract_id, "document": result.document,
            "proposed": result.recorded, "already_held": result.unchanged,
            "set_aside": result.set_aside, "ai": result.ai}
    return _env(data, request, _SOURCE, warnings)
