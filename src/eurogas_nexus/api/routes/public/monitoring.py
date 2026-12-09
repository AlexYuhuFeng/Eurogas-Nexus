"""Unified monitoring alert and live DeepSeek interaction routes."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from eurogas_nexus.api.dependencies.acting_actor import require_acting_actor
from eurogas_nexus.api.dependencies.ai_authority import require_ai_authority
from eurogas_nexus.application.ai_payloads import alert_answer_messages
from eurogas_nexus.application.ai_style import ANSWER_CALL
from eurogas_nexus.llm import invoke_deepseek
from eurogas_nexus.llm.provider import LlmEndpointError, configured_endpoint
from eurogas_nexus.security.provider_keys import load_provider_api_key

router = APIRouter(tags=["monitoring"])


class AlertAnalysisRequest(BaseModel):
    """Request body for LLM-assisted alert analysis.

    Attributes:
        question: Analyst question (2-2000 chars).
        language: Output language (``en`` or ``zh-CN``).
        model: Provider model (only ``deepseek-v4-flash`` accepted).
    """

    question: str = Field(min_length=2, max_length=2000)
    language: Literal["en", "zh-CN"] = "en"
    model: Literal["deepseek-v4-flash"] = "deepseek-v4-flash"


@router.get("/api/monitoring/alerts")
def get_alerts(
    status: Literal["open", "acknowledged", "resolved"] | None = None,
    category: str | None = Query(default=None, max_length=64),
    severity: Literal["info", "warning", "critical"] | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    """List monitoring alerts with optional filters.

    列出监控告警（可按状态/分类/级别过滤并限制条数）。

    Args:
        status: Alert status filter, or None.
        category: Category filter (max 64 chars), or None.
        severity: Severity filter, or None.
        limit: Max results (1-500).

    Returns:
        Enveloped alert list from the runtime DB.
    """

    from eurogas_nexus.application.alert_scope import alert_visibility
    from eurogas_nexus.db.repositories.monitoring import list_monitoring_alerts

    with _session() as session:
        data = list_monitoring_alerts(
            session,
            status=status,
            category=category,
            severity=severity,
            limit=limit,
            visible=alert_visibility(session),
        )
    return _env(data)


@router.get("/api/monitoring/summary")
def get_alert_summary() -> dict:
    """Return the aggregated monitoring alert summary.

    返回按状态/级别聚合的告警摘要。

    Returns:
        Enveloped summary dict from the runtime DB.
    """

    from eurogas_nexus.application.alert_scope import alert_visibility
    from eurogas_nexus.db.repositories.monitoring import monitoring_summary

    with _session() as session:
        data = monitoring_summary(session, alert_visibility(session))
    return _env(data)


@router.post("/api/monitoring/alerts/{alert_id}/acknowledge")
def acknowledge_alert(alert_id: str, request: Request) -> dict:
    """Acknowledge one open monitoring alert under the authenticated principal.

    确认（acknowledge）一条告警，返回更新后的告警载荷。

    Acknowledgement is a governed write (GOVERNED permission, ANALYST floor, inside the
    commercial-data boundary): the actor is the authenticated principal - never a
    caller-supplied name - and it is resolved before any database change. The state
    transition and its audit event are written in one transaction, so a stored
    acknowledgement always has exactly one attributable audit record naming the principal,
    the alert and the request correlation id. A repeat, no-op or resolved alert changes
    nothing and writes no second success record.

    Args:
        alert_id: Alert id to acknowledge.
        request: Incoming request, carrying the authenticated principal and request id.

    Returns:
        Enveloped updated alert payload.

    Raises:
        HTTPException: 401 when the request carries no resolved identity (refused before
            any database change), 404 when the alert does not exist, and 503 when the
            runtime database is not configured.
    """

    from eurogas_nexus.application.alert_scope import alert_visibility
    from eurogas_nexus.db.repositories.monitoring import (
        acknowledge_monitoring_alert,
        get_monitoring_alert,
        monitoring_alert_payload,
    )

    principal = require_acting_actor(request)
    now_utc = datetime.now(UTC)
    with _session() as session:
        existing = get_monitoring_alert(session, alert_id)
        if existing is not None and not alert_visibility(session)(existing):
            raise _not_found(alert_id)
        result = acknowledge_monitoring_alert(session, alert_id, now_utc=now_utc)
        if result is None:
            raise _not_found(alert_id)
        row, transitioned = result
        if transitioned:
            # In the same transaction on purpose: if the audit row cannot be written, the
            # acknowledgement rolls back rather than persisting unattributed.
            _record_acknowledgement_audit(
                session,
                request=request,
                alert_id=alert_id,
                principal_id=principal.principal_id,
                role=principal.role,
                now_utc=now_utc,
            )
        session.commit()
        data = monitoring_alert_payload(row)
    return _env(data)


def _record_acknowledgement_audit(
    session,
    *,
    request: Request,
    alert_id: str,
    principal_id: str,
    role: str,
    now_utc: datetime,
) -> None:
    """Append the acknowledgement audit row into the transition's transaction.

    The audit row is the attribution the alert itself cannot hold without a migration, so a
    failure to write it must fail the acknowledgement: the caller propagates, the session
    rolls back, and the alert stays open. It records the authenticated principal id, the
    alert resource, the transition and the request correlation id - never a body value and
    never alert content beyond the resource id.
    """

    from eurogas_nexus.db.repositories.audit import record_audit_event

    request_id = getattr(request.state, "request_id", None)
    record_audit_event(
        session,
        event_type="governance.monitoring",
        principal=principal_id[:64],
        action="monitoring.alert.acknowledge",
        resource=f"monitoring_alert:{alert_id}"[:128],
        outcome="acknowledged",
        severity="info",
        detail=f"actor_id={principal_id}; role={role}; transition=open->acknowledged",
        source_system="monitoring",
        now_utc=now_utc,
        correlation_id=request_id[:64] if request_id else None,
        before_summary={"status": "open"},
        after_summary={"status": "acknowledged", "acknowledged_at_utc": now_utc.isoformat()},
    )


class AlertReaderActionRequest(BaseModel):
    """A person's own mark on alerts in their alert centre.

    Attributes:
        action: ``read`` (seen), ``dismiss`` (hide from my list until it recurs or
            escalates) or ``restore`` (show a dismissed alert again).
        alert_ids: The alerts to mark (1-500).
    """

    action: Literal["read", "dismiss", "restore"]
    alert_ids: list[str] = Field(min_length=1, max_length=500)


@router.get("/api/me/alert-state")
def get_alert_reader_state(request: Request) -> dict:
    """Return the caller's own read and dismissed marks on the alerts they can see.

    返回当前用户对可见告警的已读与忽略标记。

    Reading and dismissing are personal: they change the caller's list only and leave the
    shared, audited alert status alone. A mark lapses when the alert recurs or escalates.

    Returns:
        Enveloped ``{"alerts": {alert_id: {read, dismissed, read_at_utc,
        dismissed_at_utc}}}``; alerts with no current mark are left out.
    """

    from eurogas_nexus.application.alert_scope import alert_visibility
    from eurogas_nexus.db.models import MonitoringAlertRecord
    from eurogas_nexus.db.repositories.monitoring import reader_state

    principal_id = _reader_principal_id(request)
    with _session() as session:
        visible = alert_visibility(session)
        rows = [
            row
            for row in session.query(MonitoringAlertRecord)
            .filter(MonitoringAlertRecord.status != "resolved")
            .all()
            if visible(row)
        ]
        data = {"alerts": reader_state(session, principal_id, rows)}
    return _env(data)


@router.post("/api/me/alert-state")
def post_alert_reader_state(payload: AlertReaderActionRequest, request: Request) -> dict:
    """Mark alerts read, dismissed or restored for the caller only.

    为当前用户标记告警为已读、忽略或恢复（不影响其他用户与告警的共享状态）。

    Only alerts the caller can see are marked; ids that are unknown or not visible are
    returned under ``not_found`` and nothing is written for them.

    Returns:
        Enveloped ``{"changed": n, "not_found": [...], "alerts": {...}}`` with the caller's
        marks on the requested alerts after the change.
    """

    from eurogas_nexus.application.alert_scope import alert_visibility
    from eurogas_nexus.db.models import MonitoringAlertRecord
    from eurogas_nexus.db.repositories.monitoring import apply_reader_action, reader_state

    principal_id = _reader_principal_id(request)
    requested = list(dict.fromkeys(payload.alert_ids))
    with _session() as session:
        visible = alert_visibility(session)
        rows = [
            row
            for row in session.query(MonitoringAlertRecord)
            .filter(MonitoringAlertRecord.alert_id.in_(requested))
            .all()
            if visible(row)
        ]
        found = {row.alert_id for row in rows}
        changed = apply_reader_action(
            session, principal_id, rows, payload.action, now_utc=datetime.now(UTC)
        )
        session.commit()
        data = {
            "changed": changed,
            "not_found": [alert_id for alert_id in requested if alert_id not in found],
            "alerts": reader_state(session, principal_id, rows),
        }
    return _env(data)


def _reader_principal_id(request: Request) -> str:
    """The person whose marks these are; the shared compatibility token is not a person."""

    principal = getattr(request.state, "identity", None)
    principal_id = getattr(principal, "principal_id", None)
    if not principal_id or getattr(principal, "auth_method", "") == "legacy_public_token":
        raise HTTPException(
            status_code=401,
            detail={
                "code": "named_principal_required",
                "message": "Sign in as a named user to keep your own alert marks.",
            },
        )
    return str(principal_id)


@router.post("/api/monitoring/alerts/{alert_id}/analysis")
def analyze_alert(alert_id: str, payload: AlertAnalysisRequest, request: Request) -> dict:
    """Ask live DeepSeek about one alert without exposing the API credential.

    AI inherits the caller's authority (Architecture V2 rule 22), so the invocation is
    re-authorised against the calling identity before any provider credential is loaded
    or any model output is produced, and the run is attributed to that identity.
    """

    principal = require_ai_authority(request)

    from eurogas_nexus.application.alert_scope import alert_visibility
    from eurogas_nexus.db.repositories.monitoring import (
        get_monitoring_alert,
        monitoring_alert_payload,
    )

    with _session() as session:
        row = get_monitoring_alert(session, alert_id)
        if row is None or not alert_visibility(session)(row):
            raise _not_found(alert_id)
        alert_snapshot = monitoring_alert_payload(row)

    from eurogas_nexus.application.ai_controls import (
        ai_use_enabled,
        call_budget,
        counterparty_aliases,
        provenance,
        provider_key,
    )

    if not ai_use_enabled("alert_analysis"):
        # GOV-1: the organisation switched this AI use off; no provider call, the alert's own
        # rule text stands.
        data = {
            "analysis_id": None,
            "alert_id": alert_id,
            "provider_id": "DEEPSEEK",
            "provider_status": "switched_off",
            "answer": None,
            "model": payload.model,
            "language": payload.language,
            "source_refs": alert_snapshot["source_refs"],
            "warnings": ["ai_use_switched_off:alert_analysis"],
            "human_review_required": True,
        }
        return _env(data, warnings=data["warnings"])

    api_key = provider_key(load_provider_api_key)
    if api_key is None:
        data = {
            "analysis_id": None,
            "alert_id": alert_id,
            "provider_id": "DEEPSEEK",
            "provider_status": "missing_credential",
            "answer": None,
            "model": payload.model,
            "language": payload.language,
            "source_refs": alert_snapshot["source_refs"],
            "warnings": ["DeepSeek credential is not configured or is disabled."],
            "human_review_required": True,
        }
        return _env(data, warnings=data["warnings"])

    try:
        endpoint = configured_endpoint()
        provider_id, model_used = endpoint.provider_name, endpoint.model
    except LlmEndpointError:
        provider_id, model_used = "DEEPSEEK", payload.model
    messages = _analysis_messages(alert_snapshot, payload)
    # Counterparty names stay on the platform unless the administrator allows them.
    aliases = counterparty_aliases()
    sent = aliases.hide_messages(messages) if aliases is not None else messages
    result = invoke_deepseek(
        api_key=api_key, messages=sent, **call_budget("alert_analysis", ANSWER_CALL)
    )
    if result.status == "success" and aliases is not None and result.content:
        result = replace(result, content=aliases.restore(result.content))
    call = provenance(
        "alert_analysis",
        messages=sent,
        output=result.content if result.status == "success" else None,
        status=result.status,
    )
    analysis_id = f"monitoring-analysis-{uuid4().hex}"
    warnings = list(alert_snapshot.get("warnings") or [])
    if result.status != "success":
        warnings.append(f"{provider_id.lower()}:{result.error_code or result.status}")
    answer = result.content
    if result.status == "success":
        # The answer is shown only if it passes the same checks as every model text
        # (ai_style.answer_verdict); otherwise the alert's own rule text stands.
        from eurogas_nexus.application.ai_style import answer_verdict

        verdict = answer_verdict(
            result.content,
            evidence_text=_analysis_messages(alert_snapshot, payload)[1]["content"],
            simulated=bool(alert_snapshot.get("simulated")),
            language=payload.language,
        )
        if not verdict.ok:
            answer = None
            warnings.append(f"model_answer_refused:{verdict.check}")
    data = {
        "analysis_id": analysis_id,
        "alert_id": alert_id,
        "provider_id": provider_id,
        "provider_status": result.status,
        "answer": answer,
        "model": model_used,
        "language": payload.language,
        "source_refs": alert_snapshot["source_refs"],
        "warnings": list(dict.fromkeys(warnings)),
        "human_review_required": True,
    }
    _persist_analysis_run(
        analysis_id=analysis_id,
        request=payload,
        alert_snapshot=alert_snapshot,
        result=data,
        actor={
            "principal_id": principal.principal_id,
            "role": principal.role,
            "roles": list(principal.roles),
            "auth_method": principal.auth_method,
        },
    )
    from eurogas_nexus.application.ai_controls import provenance_summary
    from eurogas_nexus.application.audit_service import record_audit_event

    record_audit_event(
        event_type="governance.policy",
        action="ai.alert_analysis",
        resource=f"monitoring_alert:{alert_id}"[:128],
        principal=principal.principal_id[:64],
        outcome="model" if answer else "rule",
        detail=f"analysis_id={analysis_id}; status={result.status}",
        source_system="monitoring",
        request_id=getattr(request.state, "request_id", None),
        after_summary=provenance_summary([call]),
    )
    return _env(data, warnings=data["warnings"])


def _analysis_messages(
    alert_snapshot: dict,
    request: AlertAnalysisRequest,
) -> list[dict[str, str]]:
    return alert_answer_messages(alert_snapshot, request.question, request.language)


def _persist_analysis_run(
    *,
    analysis_id: str,
    request: AlertAnalysisRequest,
    alert_snapshot: dict,
    result: dict,
    actor: dict | None = None,
) -> None:
    """Persist the run, attributed to the identity it ran under.

    AI runs are observable actions rather than hidden reasoning (Architecture V2
    the V2 decision and AI design), so the acting principal is recorded
    with the prompt snapshot. The run record keeps its existing columns; the actor
    travels inside the snapshot because attribution is evidence about the call, not a
    new schema requirement.
    """

    try:
        from eurogas_nexus.db.models import AnalysisRunRecord
        from eurogas_nexus.db.session import get_session_factory

        with get_session_factory()() as session:
            session.add(
                AnalysisRunRecord(
                    analysis_id=analysis_id,
                    task="MONITORING_ALERT_ANALYSIS",
                    provider_id="DEEPSEEK",
                    provider_status=result["provider_status"],
                    prompt_snapshot={
                        "question": request.question,
                        "language": request.language,
                        "model": request.model,
                        **({"actor": actor} if actor else {}),
                    },
                    input_snapshot=alert_snapshot,
                    output_snapshot=result,
                    source_refs=list(result["source_refs"]),
                    warnings=list(result["warnings"]),
                    created_at_utc=datetime.now(UTC),
                    research_only=False,
                    human_review_required=True,
                )
            )
            session.commit()
    except Exception:
        return


def _session():
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url

    if resolve_database_url() is None:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "runtime_database_not_configured",
                "message": "Runtime PostgreSQL is required for monitoring alerts.",
            },
        )
    return get_session_factory()()


def _not_found(alert_id: str) -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={
            "code": "monitoring_alert_not_found",
            "message": f"Monitoring alert {alert_id} was not found.",
        },
    )


def _env(data: object, *, warnings: list[str] | None = None) -> dict:
    return {
        "data": data,
        "meta": {
            "research_only": False,
            "human_review_required": True,
            "source_references": ["runtime-postgresql"],
            "warnings": list(dict.fromkeys(warnings or [])),
        },
    }
