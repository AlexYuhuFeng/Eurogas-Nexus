"""Personal preferences (/api/me/preferences) and organisation defaults.

The user owns their preferences; the platform administrator owns the organisation
defaults. Neither changes what a person may see: they choose how permitted data is shown.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, HTTPException, Request

from eurogas_nexus.domain.ai.register import (
    AI_ENABLED_SETTING,
    AI_FEATURES_SETTING,
    AI_SHARING_SETTING,
)
from eurogas_nexus.domain.pricing.financial_institutions import SETTING as INSTITUTIONS_SETTING
from eurogas_nexus.domain.pricing.source_precedence import SETTING as SOURCE_PRECEDENCE_SETTING
from eurogas_nexus.domain.settings.preferences import (
    SettingsError,
    effective_preferences,
    validate_organisation_defaults,
    validate_preferences,
)
from eurogas_nexus.domain.settings.screen_layouts import SCREEN_LAYOUTS_KEY, merge_screen_layouts
from eurogas_nexus.governance.four_eyes import FOUR_EYES_SETTING
from eurogas_nexus.security.authorization import Permission, authorize
from eurogas_nexus.security.workspace import (
    JOB_WORKSPACES_SETTING,
    WORKSPACE_PREFERENCE_KEYS,
    EffectiveWorkspace,
    PlaceAccess,
    WorkspaceError,
    fallback_layout,
    job_defaults,
    job_function_of,
    resolve_workspace,
    validate_job_workspaces,
    validate_personal_workspace,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

MERGED_SETTINGS = frozenset(
    {
        AI_FEATURES_SETTING,
        AI_SHARING_SETTING,
        FOUR_EYES_SETTING,
        SOURCE_PRECEDENCE_SETTING,
        INSTITUTIONS_SETTING,
        # One row per job function: setting one job's default leaves the others as they were.
        JOB_WORKSPACES_SETTING,
    }
)

router = APIRouter(tags=["preferences"])


def _env(data: object) -> dict:
    return {
        "data": data,
        "meta": {
            "research_only": True,
            "human_review_required": False,
            "source_references": ["runtime-postgresql"],
            "warnings": [],
        },
    }


def _principal_id(request: Request) -> str:
    principal = getattr(request.state, "identity", None)
    principal_id = getattr(principal, "principal_id", None)
    if not principal_id or getattr(principal, "auth_method", "") == "legacy_public_token":
        # The shared compatibility token is not a person; it has no preferences.
        raise HTTPException(status_code=401, detail={"code": "named_principal_required"})
    return str(principal_id)


def _workspace(session, principal, personal: dict[str, Any]) -> EffectiveWorkspace:
    organisation = _organisation(session)
    return resolve_workspace(
        PlaceAccess.of(principal),
        personal,
        job_function_of(principal),
        organisation.get(JOB_WORKSPACES_SETTING),
    )


def effective_workspace_for(principal) -> EffectiveWorkspace:
    """The workspace that takes effect for a principal, for ``GET /api/auth/me``.

    The person's own choice and the organisation's job defaults come from the runtime store;
    without one (or for the shared compatibility token, which is not a person) the built-in job
    default or the global fallback stands. Composition only: it grants nothing.
    """

    from eurogas_nexus.security.workspace import workspace_for

    principal_id = getattr(principal, "principal_id", None)
    if not principal_id or getattr(principal, "auth_method", "") == "legacy_public_token":
        return workspace_for(principal, {})
    try:
        from eurogas_nexus.db.models import PrincipalPreferenceRecord
        from eurogas_nexus.db.session import get_session_factory, resolve_database_url

        if resolve_database_url() is None:
            return workspace_for(principal, {})
        with get_session_factory()() as session:
            row = session.get(PrincipalPreferenceRecord, str(principal_id))
            personal = dict(row.preferences_json) if row else {}
            return _workspace(session, principal, personal)
    except Exception:  # noqa: BLE001 - an unreadable store leaves the defaults, never a 500
        return workspace_for(principal, {})


def _session() -> Session:
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url

    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_required"})
    return get_session_factory()()


def _organisation(session) -> dict[str, Any]:
    from eurogas_nexus.db.models import OrganisationSettingRecord

    return {row.setting_key: row.value_json for row in session.query(OrganisationSettingRecord)}


def _organisation_view(session) -> dict[str, Any]:
    """The stored organisation settings, plus every job's default workspace as it takes effect.

    ``job_workspace_defaults`` is read-only: the built-in landing table with the organisation's
    ``job_workspaces`` rows over it. An administrator changes a row through ``job_workspaces``.
    """

    organisation = _organisation(session)
    table = job_defaults(organisation.get(JOB_WORKSPACES_SETTING))
    return {
        **organisation,
        "job_workspace_defaults": {job: layout.to_payload() for job, layout in table.items()},
    }


def _payload(session, principal_id: str, principal=None) -> dict[str, Any]:
    from eurogas_nexus.db.models import PrincipalPreferenceRecord

    organisation = _organisation(session)
    row = session.get(PrincipalPreferenceRecord, principal_id)
    personal = dict(row.preferences_json) if row else {}
    payload: dict[str, Any] = {
        "personal": personal,
        "organisation_defaults": organisation,
        "effective": effective_preferences(organisation, personal),
        "updated_at_utc": row.updated_at_utc.isoformat() if row else None,
    }
    if principal is not None:
        # The start page and the pages of the workspace, as they take effect for this person.
        payload["workspace"] = _workspace(session, principal, personal).to_payload()
    return payload


@router.get("/api/me/preferences")
def read_preferences(request: Request) -> dict:
    """The caller's own choices, the organisation defaults, and what takes effect.

    返回本人偏好、组织默认值与最终生效值。
    """

    principal_id = _principal_id(request)
    principal = request.state.identity
    with _session() as session:
        return _env(_payload(session, principal_id, principal))


@router.put("/api/me/preferences")
def write_preferences(body: dict[str, Any], request: Request) -> dict:
    """Merge the caller's choices; ``null`` clears one back to the organisation default.

    ``start_place`` and ``workspace_places`` (an ordered list) are the person's workspace: every
    page must be one they can open, and the start page one of the workspace's pages.
    ``screen_layouts`` maps a screen to the person's panel arrangement on it (a versioned,
    bounded value, validated again here; ``null`` puts the built-in arrangement back).

    Raises:
        HTTPException: 422 ``preference_invalid`` for an unknown key or value.
    """

    from eurogas_nexus.db.models import PrincipalPreferenceRecord

    principal_id = _principal_id(request)
    principal = request.state.identity
    workspace_patch = {
        key: value for key, value in body.items() if key in WORKSPACE_PREFERENCE_KEYS
    }
    own_keys = WORKSPACE_PREFERENCE_KEYS | {SCREEN_LAYOUTS_KEY}
    try:
        accepted = validate_preferences(
            {key: value for key, value in body.items() if key not in own_keys}
        )
    except SettingsError as exc:
        raise HTTPException(
            status_code=422, detail={"code": "preference_invalid", "message": str(exc)}
        ) from exc
    cleared = {key for key, value in body.items() if value is None}
    with _session() as session:
        row = session.get(PrincipalPreferenceRecord, principal_id)
        if workspace_patch:
            access = PlaceAccess.of(principal)
            fallback = fallback_layout(
                access,
                job_function_of(principal),
                _organisation(session).get(JOB_WORKSPACES_SETTING),
            )
            try:
                checked = validate_personal_workspace(
                    workspace_patch, dict(row.preferences_json) if row else {}, access, fallback
                )
            except WorkspaceError as exc:
                raise HTTPException(
                    status_code=422, detail={"code": "preference_invalid", "message": str(exc)}
                ) from exc
            accepted.update({key: value for key, value in checked.items() if value is not None})
        merged = {**(row.preferences_json if row else {}), **accepted}
        merged = {key: value for key, value in merged.items() if key not in cleared}
        if SCREEN_LAYOUTS_KEY in body:
            try:
                layouts = merge_screen_layouts(
                    merged.get(SCREEN_LAYOUTS_KEY), body[SCREEN_LAYOUTS_KEY]
                )
            except SettingsError as exc:
                raise HTTPException(
                    status_code=422, detail={"code": "preference_invalid", "message": str(exc)}
                ) from exc
            merged.pop(SCREEN_LAYOUTS_KEY, None)
            if layouts is not None:
                merged[SCREEN_LAYOUTS_KEY] = layouts
        now = datetime.now(UTC)
        if row is None:
            session.add(
                PrincipalPreferenceRecord(
                    principal_id=principal_id, preferences_json=merged, updated_at_utc=now
                )
            )
        else:
            row.preferences_json = merged
            row.updated_at_utc = now
        session.commit()
        return _env(_payload(session, principal_id, principal))


@router.get("/api/settings/ai")
def read_ai_settings(request: Request) -> dict:
    """What an administrator set for AI and what is in force (administrators only).

    The master switch (``ai_enabled``), what may be sent (``ai_data_sharing``), the per-use
    switches, the model endpoint the installation names (``EUROGAS_NEXUS_LLM_*``; the key
    is never shown) and the time limits. Changed with ``PUT /api/settings/organisation``.
    人工智能设置：总开关、可发送的数据类别、各功能开关、模型端点与超时。
    """

    from eurogas_nexus.application.ai_controls import ai_enabled, ai_state, ai_switches
    from eurogas_nexus.domain.ai.register import AI_SHARING_CATEGORIES, AI_USES

    principal = getattr(request.state, "identity", None)
    if principal is None or not authorize(principal, Permission.IDENTITY_MANAGE).allowed:
        raise HTTPException(status_code=403, detail={"code": "permission_denied"})
    from eurogas_nexus.api.dependencies.ai_authority import ai_authority_denial

    state = ai_state(role_denied=bool(ai_authority_denial(principal)))
    try:
        switches = ai_switches()
    except Exception:  # noqa: BLE001 - unreadable switches are off (ai_use_enabled)
        switches = {item.use: False for item in AI_USES}
    return _env(
        {
            **state,
            "enabled": ai_enabled(),
            "uses": [
                {
                    "use": item.use,
                    "title": item.title,
                    "timing": item.timing,
                    "on": switches.get(item.use, False),
                    "default_on": item.default_on,
                }
                for item in AI_USES
                if item.calls_model
            ],
            # Dictation: whether a speech model is configured and why it would not run now.
            "dictation": _dictation_admin_state(),
            "sharing_categories": [
                {"category": name, "description": text, "allowed": state["sharing"][name]}
                for name, text in AI_SHARING_CATEGORIES.items()
            ],
        }
    )


def _dictation_admin_state() -> dict:
    from eurogas_nexus.application.ai_call import dictation_state

    try:
        return dictation_state()
    except Exception:  # noqa: BLE001 - the settings page still shows the rest
        return {"available": False, "reason": "switched_off", "provider": None}


@router.get("/api/settings/ai/usage")
def read_ai_usage(request: Request, days: int = 30) -> dict:
    """AI calls by use, provider and day: outcomes, cache hits, fallbacks, tokens, cost, time.

    Administrators only, as ``GET /api/settings/ai``. Read from ``ai_call_records``; cost is
    summed per currency from the declared price table and calls with no declared price are
    counted apart (``unpriced_calls``). Sums are made on the server.
    人工智能用量：按功能、供应商与日期汇总（仅管理员）。
    """

    principal = getattr(request.state, "identity", None)
    if principal is None or not authorize(principal, Permission.IDENTITY_MANAGE).allowed:
        raise HTTPException(status_code=403, detail={"code": "permission_denied"})
    from eurogas_nexus.application.ai_usage import usage_summary
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url

    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    with get_session_factory()() as session:
        return _env(usage_summary(session, days=days))


@router.get("/api/settings/organisation")
def read_organisation_settings(request: Request) -> dict:
    """Organisation defaults every signed-in user starts from.

    ``job_workspace_defaults`` (read-only) is each job function's default start page and pages
    as they take effect: the built-in table, with the organisation's ``job_workspaces`` over it.
    """

    with _session() as session:
        return _env(_organisation_view(session))


@router.get("/api/settings/market-access")
def read_market_access(request: Request) -> dict:
    """Where the organisation is registered to act, as the ETRM's list says it (WB-12).

    组织的市场准入清单（TSO、接收站、储气、枢纽、平台、交易对手）：只读，ETRM 为准。

    The read copy the ``etrm.market_access.v1`` import holds: each access with its kind,
    party, status, dates and its state on today's gas day, the kinds the whole-book plan is
    limited by and those it is not for want of any row. Nothing is edited here: the list is
    kept in the ETRM and arrives by import. Read only; nothing registers or onboards anywhere.
    """

    from datetime import date

    from eurogas_nexus.application.market_access import access_document
    from eurogas_nexus.domain.market.gas_day import gas_day_label

    today = date.fromisoformat(gas_day_label(datetime.now(UTC)))
    with _session() as session:
        return _env(access_document(session, today))


def _security_relevant(accepted: dict[str, Any]) -> list[str]:
    """The security-relevant parts of an organisation change (security review H7).

    A four-eyes switch turned off, and an AI use turned on (which sends the firm's data to a
    model provider). Turning a control back on, or an AI use off, needs no second person.
    """

    from eurogas_nexus.domain.ai.register import AI_FEATURES_SETTING
    from eurogas_nexus.governance.four_eyes import FOUR_EYES_SETTING

    parts = []
    for name, value in (accepted.get(FOUR_EYES_SETTING) or {}).items():
        if value is False:
            parts.append(f"four eyes off for {name}")
    for name, value in (accepted.get(AI_FEATURES_SETTING) or {}).items():
        if value is True:
            parts.append(f"AI use {name} on")
    if accepted.get(AI_ENABLED_SETTING) is True:
        parts.append("AI on")
    for name, value in (accepted.get(AI_SHARING_SETTING) or {}).items():
        if value is True:
            parts.append(f"AI may be sent {name}")
    return parts


@router.put("/api/settings/organisation")
def write_organisation_settings(body: dict[str, Any], request: Request) -> dict:
    """Set organisation defaults (platform administrators only); audited.

    Raises:
        HTTPException: 403 without identity administration; 422 ``setting_invalid``.
    """

    from eurogas_nexus.db.models import OrganisationSettingRecord

    principal = getattr(request.state, "identity", None)
    if principal is None or not authorize(principal, Permission.IDENTITY_MANAGE).allowed:
        raise HTTPException(status_code=403, detail={"code": "permission_denied"})
    try:
        accepted = validate_organisation_defaults(
            {key: value for key, value in body.items() if key != JOB_WORKSPACES_SETTING}
        )
        if JOB_WORKSPACES_SETTING in body:
            # Each job function's default start page and pages (owner, 2026-12-04).
            accepted[JOB_WORKSPACES_SETTING] = validate_job_workspaces(body[JOB_WORKSPACES_SETTING])
    except (SettingsError, WorkspaceError) as exc:
        raise HTTPException(
            status_code=422, detail={"code": "setting_invalid", "message": str(exc)}
        ) from exc
    sensitive = _security_relevant(accepted)
    if sensitive:
        # Switching four eyes off or an AI use on is itself four-eyed (H7).
        from eurogas_nexus.api.dual_control import require_dual_control

        require_dual_control(
            request,
            kind="organisation_security_setting",
            body=body,
            summary="organisation settings: " + ", ".join(sensitive),
        )
    with _session() as session:
        before = _organisation(session)
        now = datetime.now(UTC)
        for key, value in accepted.items():
            row = session.get(OrganisationSettingRecord, key)
            if key in MERGED_SETTINGS and row is not None and isinstance(row.value_json, dict):
                # Switches merge: turning one AI use (or one write's four eyes) off leaves the
                # others as they were.
                # TAR-2: the source order and the banks merge per kind / institution too; a
                # bank set to null is removed.
                value = {k: v for k, v in {**row.value_json, **value}.items() if v is not None}
            if isinstance(value, dict) and key in MERGED_SETTINGS:
                value = {k: v for k, v in value.items() if v is not None}
            if row is None:
                session.add(
                    OrganisationSettingRecord(
                        setting_key=key,
                        value_json=value,
                        updated_by=principal.principal_id,
                        updated_at_utc=now,
                    )
                )
            else:
                row.value_json = value
                row.updated_by = principal.principal_id
                row.updated_at_utc = now
        from eurogas_nexus.application.audit_service import record_governed_audit

        session.flush()
        after = _organisation(session)
        # GOV-1 (P5): organisation defaults include the AI switches, a governed write: the
        # audit row is part of it and the change fails without it.
        record_governed_audit(
            session,
            event_type="governance.settings",
            principal=principal.principal_id,
            action="settings.organisation.update",
            resource="organisation_settings",
            outcome="updated",
            detail=json.dumps({"before": before, "after": after}, sort_keys=True)[:4000],
            source_system="settings-api",
            now_utc=now,
            before_summary=before or None,
            after_summary=after,
        )
        session.commit()
        return _env(_organisation_view(session))
