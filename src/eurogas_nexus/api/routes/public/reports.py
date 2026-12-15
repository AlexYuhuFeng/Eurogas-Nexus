"""Market reports: generate, list, reopen and read as HTML (``/api/reports/...``).

A report is assembled from the catalogue's sections (``application/reports``), each read
through the entitled service its page uses, as the caller. The model may only reword a
section's rule commentary under the checked-note path, and only when the deployment enables
a provider and the caller holds the analysis capability. Every generated report is stored
once and can be reopened; reading it re-checks that the reader may see its sources and
books. Nothing here trades, nominates or settles.

- ``GET  /api/reports/catalogue``          kinds, sections, chart types, default plans
- ``POST /api/reports/plan``               a question to a validated, editable plan
- ``POST /api/reports/market``             generate (and store) a report
- ``GET  /api/reports/market``             stored reports the caller may open
- ``GET  /api/reports/market/{report_id}`` metadata of one report
- ``GET  /api/reports/market/{report_id}/html`` the report as one self-contained HTML file
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from eurogas_nexus.api.dependencies.ai_authority import ai_caller
from eurogas_nexus.api.routes.public.portfolio_common import env as _env
from eurogas_nexus.application.warm_views import ViewSpec, warm_view

router = APIRouter(tags=["reports"])

PDF_NOTE = (
    "PDF is produced by printing the HTML (Print / Save as PDF in the viewer or any browser); "
    "the print stylesheet sets A4 pages, repeated table headers and unclipped charts."
)


class ReportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["daily", "weekly", "monthly", "situation", "ask"] = "daily"
    variant: Literal["morning", "eod"] | None = None
    audience: Literal["internal", "shareable"] = "internal"
    sections: list[str] | None = Field(default=None, max_length=20)
    hubs: list[str] | None = Field(default=None, max_length=8)
    countries: list[str] | None = Field(default=None, max_length=7)
    period_start: str | None = Field(default=None, max_length=10)
    period_end: str | None = Field(default=None, max_length=10)
    alert_id: str | None = Field(default=None, max_length=128)
    outage_id: str | None = Field(default=None, max_length=128)
    question: str | None = Field(default=None, max_length=500)
    #: Print the data annex; omitted: the kind's default (weekly and monthly).
    annex: bool | None = None
    #: Optional reporting currency and energy unit (prices keep their native unit).
    currency: Literal["EUR", "GBP", "USD"] | None = None
    energy_unit: Literal["MWh", "th", "MMBtu"] | None = None
    language: Literal["en", "zh-CN"] = "en"
    use_model: bool = True
    #: The answer bar's hypothetical cargo (``POST /api/lng/cargo-hypothetical``'s body), for
    #: a ``cargo_hypothetical`` section.
    cargo: dict[str, Any] | None = None


class ReportTitle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=256)


class ReportIds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    report_ids: list[str] = Field(min_length=1, max_length=100)


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=3, max_length=500)
    audience: Literal["internal", "shareable"] = "internal"
    language: Literal["en", "zh-CN"] = "en"
    use_model: bool = True


def _db():
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url

    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    return get_session_factory()()


def _editor_for(principal):
    """The report editor bound to the caller, or ``None`` when the model may not be used.

    ``None`` too when the organisation switched the ``report_editor`` use off (GOV-1); the
    report is then assembled by rule.
    """

    from eurogas_nexus.api.dependencies.ai_authority import ai_authority_denial
    from eurogas_nexus.application.ai_call import preflight
    from eurogas_nexus.application.ai_controls import ai_use_enabled, governed_model
    from eurogas_nexus.application.reports.editor import EDITOR_CALL
    from eurogas_nexus.core.config import get_settings

    if not get_settings().llm_external_provider_enabled or ai_authority_denial(principal):
        return None
    if not ai_use_enabled("report_editor"):
        return None
    if preflight("report_editor") is not None:
        return None
    return governed_model("report_editor", budget=EDITOR_CALL,
                          principal_id=getattr(principal, "principal_id", None))


_BALANCE_CACHE_TTL_SECONDS = 60.0
_BALANCE_CACHE: dict[tuple[str, str], tuple[float, Any]] = {}
_BALANCE_CACHE_LOCK = threading.RLock()


def balance_reader():
    """The NW Europe balance page's own read, for the report's balance section (60 s TTL)."""

    import time

    from eurogas_nexus.api.routes.public.fundamentals import get_nwe_balance
    from eurogas_nexus.db.session import resolve_database_url

    cache_key = (resolve_database_url(), datetime.now(UTC).date().isoformat())
    now_mono = time.monotonic()
    with _BALANCE_CACHE_LOCK:
        cached = _BALANCE_CACHE.get(cache_key)
        if cached is not None and (now_mono - cached[0]) < _BALANCE_CACHE_TTL_SECONDS:
            return cached[1]
    response = get_nwe_balance(None, days=14, history_days=400, format="json")
    data = response.get("data") if isinstance(response, dict) else None
    if data is not None:
        with _BALANCE_CACHE_LOCK:
            _BALANCE_CACHE[cache_key] = (time.monotonic(), data)
            if len(_BALANCE_CACHE) > 8:
                _BALANCE_CACHE.pop(next(iter(_BALANCE_CACHE)))
    return data


def _unavailable(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={"code": "runtime_db_unavailable", "error_class": exc.__class__.__name__},
    )


#: How long the catalogue waits for its availability probe (every section read for today, as a
#: report would read it) before it answers without it: the form opens at once and says the
#: offer is still being read; the probe goes on and the next open finds it ready.
CATALOGUE_PROBE_SECONDS = 4.0
_PROBES: dict[tuple, object] = {}
_PROBE_LOCK = threading.RLock()  # the pool is made under it too
_PROBE_POOL = None


def _probe_pool():
    global _PROBE_POOL
    with _PROBE_LOCK:
        if _PROBE_POOL is None:
            from concurrent.futures import ThreadPoolExecutor

            _PROBE_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="report-probe")
        return _PROBE_POOL


def _read_availability(principal, language: str):
    from eurogas_nexus.application.caller import Caller
    from eurogas_nexus.application.reports.availability import availability

    with _db() as session:
        return availability(session, Caller(principal), ai=_ai_state(principal),
                            balance_reader=balance_reader, language=language)


def _availability_within_budget(principal, language: str):
    """The probe's answer, or raise ``TimeoutError`` once the budget passed (it goes on).

    One probe per scope (role, data scopes) and language at a time: a second open while one
    runs waits on it instead of launching redundant dry-runs."""

    import contextvars
    from concurrent.futures import TimeoutError as FutureTimeout

    key = (
        getattr(principal, "role", ""),
        tuple(sorted(getattr(principal, "data_scopes", ()) or ())),
        language,
    )
    with _PROBE_LOCK:
        future = _PROBES.get(key)
        if future is None or future.done():
            # The caller's scope (books, entitlements) travels with the probe's thread.
            context = contextvars.copy_context()
            future = _probe_pool().submit(context.run, _read_availability, principal, language)
            _PROBES[key] = future
    try:
        return future.result(timeout=CATALOGUE_PROBE_SECONDS)
    except FutureTimeout as exc:
        raise TimeoutError("report availability probe still running") from exc
    finally:
        with _PROBE_LOCK:
            if future.done() and _PROBES.get(key) is future:
                _PROBES.pop(key, None)


@router.get("/api/reports/catalogue")
@warm_view(ViewSpec("reports.catalogue", max_age_seconds=300, shared_by_scope=True))
def get_report_catalogue(request: Request, language: str = "en") -> dict:
    """The report kinds and the sections a report is assembled from.

    Always answers 200 with the catalogue. ``availability`` (what the form may offer this
    caller) is ``null`` when it could not be read, with ``availability_state.code``:
    ``report_availability_pending`` (the probe is still reading; open again shortly) or
    ``report_availability_unavailable`` (the store or a section could not be read). Neither
    depends on an AI provider: AI editing is reported as not available when none is set up.

    报告目录：报告类型、可选章节、各章节的数据来源与图表类型。
    """

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.reports.catalogue import catalogue_payload

    principal = ai_caller(request)
    warnings: list[str] = []
    state = {"code": "report_availability_ready"}
    try:
        offer = _availability_within_budget(principal, language)
    except TimeoutError:
        offer = None
        state = {"code": "report_availability_pending", "retry_after_seconds": 10}
        warnings.append("report availability still being read")
    except (SQLAlchemyError, HTTPException) as exc:
        # The form still opens: it says the store cannot be read instead of failing later.
        offer = None
        state = {"code": "report_availability_unavailable", "error_class": exc.__class__.__name__}
        warnings.append(f"report availability not read ({exc.__class__.__name__})")
    except Exception as exc:  # a section that failed to read must not fail the catalogue
        import logging

        logging.getLogger(__name__).exception("report availability probe failed")
        offer = None
        state = {"code": "report_availability_unavailable", "error_class": exc.__class__.__name__}
        warnings.append(f"report availability not read ({exc.__class__.__name__})")
    payload = _env({**catalogue_payload(), "pdf": PDF_NOTE, "availability": offer,
                    "availability_state": state}, request, "report-catalogue", warnings)
    if offer is None:
        # Not kept as the warm view's answer: the next open asks the probe again.
        from fastapi.encoders import jsonable_encoder
        from fastapi.responses import JSONResponse

        return JSONResponse(jsonable_encoder(payload))  # type: ignore[return-value]
    return payload


def _ai_state(principal) -> tuple[bool, str]:
    """Whether the model may edit this caller's reports, and why not.

    Never raises: there is no default model provider (security review M10), so a deployment
    with AI on but no provider or key set up reads as "no key", not as an error."""

    from eurogas_nexus.api.dependencies.ai_authority import ai_authority_denial
    from eurogas_nexus.application.ai_call import preflight
    from eurogas_nexus.application.ai_controls import ai_use_enabled
    from eurogas_nexus.core.config import get_settings

    try:
        if not get_settings().llm_external_provider_enabled or not ai_use_enabled(
            "report_editor"
        ):
            return False, "switched_off"
        denial = ai_authority_denial(principal)
        if denial:
            return False, "role"
        if preflight("report_editor") is not None:
            return False, "no_key"
    except Exception:  # an incomplete provider set-up is "not available", never a failure
        return False, "no_key"
    return True, ""


def _db_configured_for_audit() -> bool:
    from eurogas_nexus.db.session import resolve_database_url

    return resolve_database_url() is not None


@router.post("/api/reports/plan")
def post_report_plan(body: PlanRequest, request: Request) -> dict:
    """Map a question to a report plan the user can edit before generating.

    将问题映射为可编辑的报告计划（结构化、经目录校验；无模型时使用关键词规则）。
    """

    from eurogas_nexus.api.routes.public.explain import _model_for
    from eurogas_nexus.application.reports.plan import plan_for_question

    principal = ai_caller(request)
    model = _model_for(principal, use="report_plan") if body.use_model else None
    proposal = plan_for_question(body.question, audience=body.audience, model=model)
    if model is not None and model.calls and _db_configured_for_audit():
        # GOV-1: every model call is attributable, with its prompt version and hashes.
        from sqlalchemy.exc import SQLAlchemyError

        from eurogas_nexus.api.routes.public.explain import _audit
        from eurogas_nexus.db.session import get_session_factory

        try:
            with get_session_factory()() as session:
                _audit(session, request, principal, "report:plan",
                       str(proposal.get("basis", "model")), action="ai.report_plan",
                       model=model)
                session.commit()
        except SQLAlchemyError:
            pass  # the audit store being down does not hide the proposed plan
    return _env(proposal, request, "report-plan", [])


@router.post("/api/reports/market")
def post_market_report(body: ReportRequest, request: Request) -> dict:
    """Generate a market report as the caller, store it and return its metadata.

    生成市场报告：按调用者的数据权限与账簿范围组装、存档并返回元数据。
    """

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.api.routes.public.explain import _audit
    from eurogas_nexus.application.caller import Caller
    from eurogas_nexus.application.reports.catalogue import PlanError
    from eurogas_nexus.application.reports.engine import ReportRefused, generate_report

    principal = ai_caller(request)
    editor = _editor_for(principal) if body.use_model else None
    model = None
    raw = body.model_dump(exclude={"language", "use_model"}, exclude_none=True)
    if body.cargo is not None:
        from pydantic import ValidationError

        from eurogas_nexus.api.routes.public.lng import (
            CargoHypotheticalBody,
            hypothetical_payload,
        )

        try:
            raw["cargo"] = hypothetical_payload(CargoHypotheticalBody.model_validate(body.cargo))
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail={"code": "cargo_invalid",
                                                         "message": str(exc)[:500]}) from exc
    trigger = {"type": "user"}
    if body.alert_id:
        trigger = {"type": "alert", "alert_id": body.alert_id}
    elif body.outage_id:
        trigger = {"type": "outage", "outage_id": body.outage_id}
    try:
        with _db() as session:
            report = generate_report(session, Caller(principal), raw, model=model,
                                     editor=editor, language=body.language, trigger=trigger,
                                     balance_reader=balance_reader)
            if editor is not None:
                use = report.snapshot["model_use"]
                _audit(session, request, principal, f"report:{report.report_id}",
                       f"rewrote {use['passed']}/{use['attempted']}", model=editor)
                session.commit()
    except PlanError as exc:
        raise HTTPException(status_code=422,
                            detail={"code": exc.code, "message": str(exc)}) from exc
    except ReportRefused as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc),
                                                     **exc.detail}) from exc
    except SQLAlchemyError as exc:
        raise _unavailable(exc) from exc
    return _env({**report.metadata(), "pdf": PDF_NOTE,
                 "html_url": f"/api/reports/market/{report.report_id}/html"},
                request, "runtime-postgresql:market-report", [])


@router.get("/api/reports/market")
def list_market_reports(
    request: Request,
    kind: str | None = Query(None, pattern="^(daily|weekly|monthly|situation|ask)$"),
    limit: int = Query(50, ge=1, le=200),
) -> dict:
    """Stored reports the caller may open, newest first.

    已存档报告（仅列出调用者可查看的报告）。
    """

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.caller import Caller
    from eurogas_nexus.application.reports.store import list_reports

    try:
        with _db() as session:
            rows = list_reports(session, Caller(ai_caller(request)), kind=kind, limit=limit)
    except SQLAlchemyError as exc:
        raise _unavailable(exc) from exc
    return _env(rows, request, "runtime-postgresql:market-report", [])


def _record(session, report_id: str, request: Request):
    from eurogas_nexus.application.caller import Caller
    from eurogas_nexus.application.reports.store import reader_may_see
    from eurogas_nexus.db.models import MarketReportRecord

    record = session.get(MarketReportRecord, report_id)
    if record is None:
        raise HTTPException(status_code=404, detail={"code": "report_not_found"})
    allowed, reason = reader_may_see(session, record, Caller(ai_caller(request)))
    if not allowed:
        # Nothing about the report's contents is echoed to a reader who may not see it.
        raise HTTPException(status_code=403, detail={"code": reason})
    return record


@router.get("/api/reports/market/{report_id}")
def get_market_report(report_id: str, request: Request) -> dict:
    """One stored report's metadata: plan, sections, sources, model use, hashes.

    单份报告的元数据（计划、章节、来源、模型使用与哈希）。
    """

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.reports.store import metadata

    try:
        with _db() as session:
            data = metadata(_record(session, report_id, request))
    except SQLAlchemyError as exc:
        raise _unavailable(exc) from exc
    return _env({**data, "pdf": PDF_NOTE}, request, "runtime-postgresql:market-report", [])


@router.get("/api/reports/market/{report_id}/html", response_class=HTMLResponse)
def get_market_report_html(report_id: str, request: Request) -> HTMLResponse:
    """The stored report as one self-contained HTML file (print it for the PDF).

    报告 HTML（自包含；打印即得 PDF）。
    """

    from sqlalchemy.exc import SQLAlchemyError

    try:
        with _db() as session:
            record = _record(session, report_id, request)
            html, title = record.html, record.title
    except SQLAlchemyError as exc:
        raise _unavailable(exc) from exc
    from urllib.parse import quote

    # Headers are Latin-1: an ASCII name for every client, the title itself (a Chinese
    # report's, say) in the RFC 6266 form beside it.
    safe = "".join(ch if (ch.isascii() and ch.isalnum()) or ch in "-_" else "-"
                   for ch in title)[:80].strip("-") or report_id
    return HTMLResponse(
        html,
        headers={
            "Content-Disposition": f"inline; filename=\"{safe}.html\"; "
                                   f"filename*=UTF-8''{quote(title[:80] + '.html')}",
            # The report runs no remote code and loads nothing: a strict policy costs nothing.
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
            "script-src 'unsafe-inline'; img-src data:; frame-ancestors 'self'",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


def _manage(request: Request, report_ids: list[str], action: str, title: str | None = None):
    from datetime import UTC, datetime

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.caller import Caller
    from eurogas_nexus.application.reports.store import manage_reports

    request_id = getattr(request.state, "request_id", None)
    try:
        with _db() as session:
            return manage_reports(session, Caller(ai_caller(request)), report_ids,
                                  action=action, title=title, now=datetime.now(UTC),
                                  correlation_id=request_id[:64] if request_id else None)
    except SQLAlchemyError as exc:
        raise _unavailable(exc) from exc


def _one(outcome: dict, report_id: str) -> None:
    if report_id in outcome["done"]:
        return
    code = outcome["refused"][0]["code"] if outcome["refused"] else "report_not_found"
    raise HTTPException(status_code=404 if code == "report_not_found" else 403,
                        detail={"code": code})


@router.delete("/api/reports/market/{report_id}")
def delete_market_report(report_id: str, request: Request) -> dict:
    """Delete one stored report: the principal who generated it, or an administrator; audited.

    删除一份已存档报告（仅生成者或管理员；记录审计）。
    """

    outcome = _manage(request, [report_id], "delete")
    _one(outcome, report_id)
    return _env({"deleted": outcome["done"]}, request, "runtime-postgresql:market-report", [])


@router.patch("/api/reports/market/{report_id}")
def rename_market_report(report_id: str, body: ReportTitle, request: Request) -> dict:
    """Give a stored report a new title (the document itself is unchanged); audited.

    重命名一份已存档报告（报告正文不变；记录审计）。
    """

    outcome = _manage(request, [report_id], "rename", body.title)
    _one(outcome, report_id)
    return _env({"renamed": outcome["done"], "title": body.title.strip()[:256]}, request,
                "runtime-postgresql:market-report", [])


@router.post("/api/reports/market/bulk-delete")
def bulk_delete_market_reports(body: ReportIds, request: Request) -> dict:
    """Delete several stored reports; each is checked and audited on its own and the reply
    lists what was deleted and what was refused.

    批量删除报告：逐份校验与审计，返回已删除与被拒绝的列表。
    """

    outcome = _manage(request, body.report_ids, "delete")
    return _env({"deleted": outcome["done"], "refused": outcome["refused"]}, request,
                "runtime-postgresql:market-report", [])


class ReportSchedules(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schedules: list[dict] = Field(default_factory=list, max_length=20)


@router.get("/api/reports/schedules")
def get_report_schedules(request: Request) -> dict:
    """The scheduled reports: what is generated when, in which language, and for which roles.

    定时报告：生成时间、语言与分发角色。
    """

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.reports.schedule import load

    try:
        with _db() as session:
            value = load(session)
    except SQLAlchemyError as exc:
        raise _unavailable(exc) from exc
    return _env({"schedules": value["schedules"], "last_slots": value["last_slots"]}, request,
                "runtime-postgresql:organisation-settings", [])


@router.put("/api/reports/schedules")
def put_report_schedules(body: ReportSchedules, request: Request) -> dict:
    """Replace the scheduled reports (administrators); each is validated and the change audited.
    A scheduled report is for distribution (no book sections) and runs as the configured
    service principal.

    更新定时报告（管理员）；逐项校验并审计。定时报告均为对外分发版本，以服务身份运行。
    """

    from datetime import UTC, datetime

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.reports.schedule import ScheduleError, replace_schedules
    from eurogas_nexus.db.repositories.audit import record_audit_event

    principal = ai_caller(request)
    now = datetime.now(UTC)
    try:
        with _db() as session:
            try:
                schedules = replace_schedules(session, body.schedules,
                                              actor=principal.principal_id or "admin", now=now)
            except ScheduleError as exc:
                raise HTTPException(status_code=422,
                                    detail={"code": exc.code, "message": str(exc)}) from exc
            record_audit_event(session, event_type="report.schedules", principal=(
                principal.principal_id or "admin"), action="replace",
                resource="report-schedules", now_utc=now,
                detail=f"{len(schedules)} schedule(s)")
            session.commit()
    except SQLAlchemyError as exc:
        raise _unavailable(exc) from exc
    return _env({"schedules": schedules}, request, "runtime-postgresql:organisation-settings",
                [])
