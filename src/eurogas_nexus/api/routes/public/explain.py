""""Why?" next to an alert, an outage, a credit line, a mandate or a P&L figure; desk briefs.

``POST /api/analysis/explain`` takes only the object's kind and id; the server loads the
evidence the caller may see and returns two to four deterministic lines with their sources.
When the deployment enables a provider and the caller holds the analysis capability, the
model condenses them into one desk note that must pass ``application/ai_style`` checks;
otherwise the rule text is returned. The model never sees licensed rows the caller is not
entitled to, and every model call is audited under the caller's identity.

``POST /api/analysis/brief`` drafts the morning brief or end-of-day report from the same
reads (``application/desk_brief.py``) for a person to edit and send.

``POST /api/analysis/ask`` answers a question typed into the answer bar from the caller's
Today facts (``application/desk_ask.py``): the fact lines with their sources and as-of
always, and a checked model answer of two to five sentences when the model may be used.

``POST /api/analysis/transcribe`` turns a short spoken question into text for the answer bar
(dictation; ``application/ai_call.transcribe_speech``): the text goes back into the search box
for the person to read, correct and send. Nothing is run on it here.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from eurogas_nexus.api.dependencies.ai_authority import ai_authority_denial, ai_caller
from eurogas_nexus.api.routes.public.portfolio_common import env as _env

router = APIRouter(tags=["analysis"])


class ExplainRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject: Literal["alert", "outage", "credit", "mandate", "pnl"]
    id: str = Field(min_length=1, max_length=200)
    language: Literal["en", "zh-CN"] = "en"


@router.post("/api/analysis/explain")
def post_explain(body: ExplainRequest, request: Request) -> dict:
    """Two or three sentences on why this object matters, with the evidence they rest on.

    解释"为什么"：基于证据的两三句话（规则文本，或经校验的模型简述）。
    """

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.caller import Caller
    from eurogas_nexus.application.explain import NotFound, explain
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url

    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    principal = ai_caller(request)
    model = _model_for(principal)
    try:
        with get_session_factory()() as session:
            result = explain(
                session,
                Caller(principal),
                body.subject,
                body.id,
                language=body.language,
                model=model,
            )
            if model is not None:
                _audit(session, request, principal, f"{body.subject}:{body.id}", result.basis,
                       model=model)
                session.commit()
    except NotFound as exc:
        raise HTTPException(status_code=404, detail={"code": "not_found"}) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "runtime_db_unavailable", "error_class": exc.__class__.__name__},
        ) from exc
    return _env(result.as_dict(), request, "runtime-postgresql", result.warnings)


class BriefRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["morning", "eod"] = "morning"
    language: Literal["en", "zh-CN"] = "en"


@router.post("/api/analysis/brief")
def post_brief(body: BriefRequest, request: Request) -> dict:
    """A morning brief or end-of-day draft from the caller's view of the desk, to edit and send.

    晨报/日终报告草稿：按调用者可见的数据分节生成，供人工编辑后发送。
    """

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.caller import Caller
    from eurogas_nexus.application.desk_brief import build_brief
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url

    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    principal = ai_caller(request)
    model = _model_for(principal, use="brief")
    try:
        with get_session_factory()() as session:
            brief = build_brief(
                session, Caller(principal), body.kind, model=model, language=body.language
            )
            if model is not None:
                _audit(session, request, principal, f"brief:{body.kind}", brief.lead_basis,
                       model=model)
                session.commit()
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "runtime_db_unavailable", "error_class": exc.__class__.__name__},
        ) from exc
    return _env(brief.as_dict(), request, "runtime-postgresql", brief.warnings)


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=3, max_length=500)
    language: Literal["en", "zh-CN"] = "en"


@router.post("/api/analysis/ask")
def post_ask(body: AskRequest, request: Request) -> dict:
    """A question from the answer bar, answered from the facts the caller may already see.

    答案栏提问：依据调用者可见的"今日"事实作答；模型仅在规则与依据校验通过时给出简答。

    The facts are the Today read's (prices, outages, alerts, storage, the NW Europe balance;
    the book and limits only for a caller with ``portfolio.read``), each line with its source
    and as-of. ``ai`` says whether the model answered (``used``), was not available to this
    caller or deployment (``off``), or wrote text the checks refused (``refused``; the warning
    ``ASK_MODEL_TEXT_REFUSED:<check>:<token>`` names the check and the offending token, and the
    audit outcome the check). A cargo or "what do I do today" question adds the cargo board's
    lines and the checklist's and stored plan's, and a rule-based ``headline`` built from them.
    """

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.caller import Caller
    from eurogas_nexus.application.desk_ask import ask
    from eurogas_nexus.application.desk_today import BALANCE_DAYS
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url
    from eurogas_nexus.security.authorization import authorize

    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    principal = ai_caller(request)
    model = _model_for(principal, answer=True, use="answer")
    book_allowed = authorize(principal, "portfolio.read").allowed

    def balance() -> dict | None:
        # The balance page's own read, so the answer and the page cannot disagree.
        from eurogas_nexus.api.routes.public.fundamentals import get_nwe_balance

        response = get_nwe_balance(request, days=1, history_days=max(7, BALANCE_DAYS),
                                   format="json")
        return response.get("data") if isinstance(response, dict) else None

    def cargoes(session) -> list[dict]:
        # The cargo board's own read (portfolio.read, the caller's book scope).
        from eurogas_nexus.application.lng_in_transit import cargo_plans

        return cargo_plans(session)

    def stored_plan(session) -> dict | None:
        from eurogas_nexus.application.whole_book_view import plan_view

        return plan_view(session)

    try:
        with get_session_factory()() as session:
            result = ask(
                session,
                Caller(principal),
                body.question,
                language=body.language,
                model=model,
                book_allowed=book_allowed,
                balance_reader=balance,
                cargo_reader=cargoes,
                plan_reader=stored_plan,
            )
            if model is not None and result.lines:
                refused = f":{result.refusal_check}" if result.refusal_check else ""
                _audit(session, request, principal, f"ask:{','.join(result.topics)}",
                       f"{result.basis}; ai={result.ai}{refused}", action="ai.ask", model=model)
                session.commit()
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "runtime_db_unavailable", "error_class": exc.__class__.__name__},
        ) from exc
    return _env(result.as_dict(), request, "runtime-postgresql:desk-today", result.warnings)


@router.post("/api/analysis/transcribe")
async def post_transcribe(
    request: Request,
    seconds: float | None = Query(None, ge=0, le=600),
    language: str | None = Query(None, pattern="^[a-z]{2}$"),
) -> dict:
    """One spoken question turned into text, for the person to check before asking it.

    听写：将一段简短语音转为文字，放回搜索框，由用户核对后自行发送。

    The body is the clip itself (``Content-Type`` one of ``audio/webm``, ``audio/ogg``,
    ``audio/mp4``, ``audio/mpeg``, ``audio/wav``), at most 2 MiB (a 16 kHz mono 16-bit WAV, which is what the browser sends,
    is 32 kB a second: 60 s is 1.92 MB); the endpoints' dialects may take fewer types, sizes
    and seconds, and a clip an endpoint cannot read is not sent to it. ``seconds`` is its
    length as the browser measured it (a WAV clip's header decides instead), at most ``EUROGAS_NEXUS_AI_SPEECH_MAX_SECONDS`` (30 s);
    ``language`` (ISO-639-1) only when the person chose one, else the model detects it. The
    same permission and per-minute limit as the ask (``/api/analysis/``), the caller's AI
    authority, and the use's switch apply. The clip is never written to disk or the database
    and neither it nor the text is logged: the audit row and the call record hold sizes,
    outcome and hashes. ``outcome`` is ``answered`` (``text``), ``skipped`` (``reason``: why
    dictation is not available), ``refused`` or ``failed`` (try again).
    """

    from starlette.concurrency import run_in_threadpool

    from eurogas_nexus.application.ai_call import (
        MAX_AUDIO_BYTES,
        audio_type,
        speech_max_seconds,
        transcribe_speech,
    )
    from eurogas_nexus.security.rate_limit import read_body_limited

    kind = audio_type(request.headers.get("content-type"))
    if kind is None:
        raise HTTPException(status_code=415, detail={
            "code": "audio_type_unsupported",
            "message": "Send the clip as audio/webm, audio/ogg, audio/mp4, audio/mpeg or "
                       "audio/wav."})
    raw_length = (request.headers.get("content-length") or "").strip()
    if raw_length.isdigit() and int(raw_length) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail={"code": "audio_too_large"})
    limit = speech_max_seconds()
    if seconds is not None and seconds > limit + 1.0:
        raise HTTPException(status_code=422, detail={
            "code": "audio_too_long", "message": f"A clip may be at most {int(limit)} s."})
    principal = ai_caller(request)
    try:
        audio = await read_body_limited(request, MAX_AUDIO_BYTES)
    except HTTPException as exc:
        raise HTTPException(status_code=413, detail={"code": "audio_too_large"}) from exc
    if not audio:
        raise HTTPException(status_code=422, detail={"code": "audio_required"})
    return await run_in_threadpool(_transcribe, request, principal, audio, kind, seconds,
                                   language, transcribe_speech)


def _transcribe(request: Request, principal, audio: bytes, kind: str, seconds: float | None,
                language: str | None, transcribe_speech) -> dict:
    import logging

    from eurogas_nexus.application.ai_call import AiResult

    request_id = getattr(request.state, "request_id", None)
    if ai_authority_denial(principal):
        result = AiResult(feature="voice_dictation", outcome="skipped", reason="role",
                          status="role", audio_bytes=len(audio))
    else:
        result = transcribe_speech(
            "voice_dictation", audio, content_type=kind, seconds=seconds, language=language,
            principal_id=getattr(principal, "principal_id", None),
            correlation_id=request_id[:64] if request_id else None)
    # Sizes and the outcome only: never the clip or the text.
    logging.getLogger(__name__).info(
        "dictation outcome=%s reason=%s bytes=%d seconds=%s provider=%s", result.outcome,
        result.reason, len(audio), result.audio_seconds, result.provider)
    _audit_dictation(request, principal, result)
    data = {
        "outcome": result.outcome,
        "reason": result.reason,
        "text": result.text if result.answered else None,
        "language": result.language,
        "provider": result.provider,
        "model": result.model,
        "seconds": result.audio_seconds,
    }
    return _env(data, request, "ai-dictation", [])


def _audit_dictation(request: Request, principal, result) -> None:
    """Audit one dictation like the ask: who, outcome, provider; the hashes, never the text."""

    from eurogas_nexus.application.ai_controls import provenance_summary
    from eurogas_nexus.application.audit_service import record_audit_event

    request_id = getattr(request.state, "request_id", None)
    record_audit_event(
        event_type="governance.policy",
        action="ai.dictation",
        resource="dictation:voice_dictation",
        principal=principal.principal_id[:64],
        outcome=result.outcome,
        severity="info",
        detail=(f"dictation; outcome={result.outcome}; reason={result.reason}; "
                f"bytes={result.audio_bytes}; seconds={result.audio_seconds}")[:900],
        source_system="analysis",
        request_id=request_id[:64] if request_id else None,
        after_summary=provenance_summary([result.provenance] if result.provenance else []),
    )


def _model_for(principal, *, answer: bool = False, use: str = "explain"):
    """A model call bound to the caller and one registered AI use, or ``None``.

    ``None`` when the deployment has no provider, the caller lacks the analysis capability,
    no key is stored, or the organisation switched the use off (GOV-1); the reader then gets
    the rule text. ``answer`` uses the answer budget (``ai_style.ANSWER_CALL``) instead of
    the note's. The returned :class:`GovernedModel` records each call's provenance for the
    audit row.
    """

    from eurogas_nexus.application.ai_call import preflight
    from eurogas_nexus.application.ai_controls import ai_use_enabled, governed_model
    from eurogas_nexus.application.ai_style import ANSWER_CALL, NOTE_CALL
    from eurogas_nexus.core.config import get_settings

    if not get_settings().llm_external_provider_enabled or ai_authority_denial(principal):
        return None
    if not ai_use_enabled(use):
        return None
    if preflight(use) is not None:
        # No provider may take the call (no key, or none allowed this data): the rule text.
        return None
    return governed_model(use, budget=ANSWER_CALL if answer else NOTE_CALL,
                          principal_id=getattr(principal, "principal_id", None))


def _audit(
    session,
    request: Request,
    principal,
    resource: str,
    basis: str,
    *,
    action: str = "ai.explain",
    model=None,
) -> None:
    """Audit one AI request; with ``model``, its prompt version, model id and hashes (GOV-1)."""

    from eurogas_nexus.db.repositories.audit import record_audit_event

    request_id = getattr(request.state, "request_id", None)
    summary = model.audit_summary() if hasattr(model, "audit_summary") else None
    record_audit_event(
        session,
        event_type="governance.policy",
        principal=principal.principal_id[:64],
        action=action,
        resource=resource[:128],
        outcome=basis,
        severity="info",
        detail=f"{resource.split(':')[0]}; shown={basis}",
        source_system="analysis",
        now_utc=datetime.now(UTC),
        correlation_id=request_id[:64] if request_id else None,
        after_summary=summary,
    )
