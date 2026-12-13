"""Benchmark methodologies over HTTP (Desk -> Benchmarks; domain/benchmarks).

Reads need ``portfolio.read``; the contracts a series read lists are the caller's own books
(the ORM applies book scope). Recording a version needs ``portfolio.write`` and is a governed,
audited write under four eyes by default (``desk.benchmark_methodology.update``): it answers 202
with the proposal, which a different person on the desk approves through
``/api/portfolio/change-requests``. A model draft from a pasted notice needs ``portfolio.write``
and the AI authority, stores nothing and is audited. A reviewer or risk role reads and never
writes; a work mode or persona grants nothing. Nothing here fetches a publisher's document or a
licensed value.

基准方法接口：读取需 portfolio.read；记录新版本需 portfolio.write（默认四眼审批并审计）；
模型起草只提议、不存储；本产品从不获取发布方文件或需许可的数值。
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from eurogas_nexus.api.routes.public.portfolio_common import env as _env

router = APIRouter(tags=["benchmarks"])

_SOURCE = "runtime-postgresql:desk-benchmark-methodology"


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

    from eurogas_nexus.application.benchmark_methodology import MethodologyError
    from eurogas_nexus.application.maker_checker import ChangeRequestError
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url

    if resolve_database_url() is None:
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    try:
        with get_session_factory()() as session:
            result = work(session)
            if commit:
                session.commit()
            return result
    except MethodologyError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.payload()) from exc
    except ChangeRequestError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail()) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail={
            "code": "runtime_db_unavailable", "error_class": exc.__class__.__name__}) from exc


def _now() -> datetime:
    return datetime.now(UTC)


def _today(now: datetime) -> date:
    from eurogas_nexus.domain.market.gas_day import gas_day_label

    return date.fromisoformat(gas_day_label(now))


class PublicSourceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product: str = Field(min_length=3, max_length=32)
    tenor: Literal["day-ahead", "month-ahead"]


class MethodologyBody(BaseModel):
    """One version of a series' methodology, in the desk's own words."""

    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=128)
    hub: str = Field(min_length=2, max_length=8)
    product: str
    averaging: str
    n_days: int | None = None
    licence: Literal["licensed", "public"]
    unit: str = Field(min_length=3, max_length=16)
    value_rule_en: str = Field(min_length=1, max_length=600)
    value_rule_zh_cn: str = Field(min_length=1, max_length=600)
    definition_en: str = Field(min_length=1, max_length=600)
    definition_zh_cn: str = Field(min_length=1, max_length=600)
    reference: str = Field(min_length=1, max_length=240)
    effective_from: date
    public_source: PublicSourceBody | None = None
    #: Why the version is recorded (shown to the approver and kept with the version).
    change_reason: str = Field(default="", max_length=500)
    #: When the fields came from a model draft: the notice's SHA-256 the draft answered.
    notice_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    model_drafted: bool = False


class DraftBody(BaseModel):
    """A publisher's notice, pasted by the trader, for the model to read."""

    model_config = ConfigDict(extra="forbid")
    notice: str = Field(min_length=20, max_length=12_000)


# ----------------------------------------------------------------------------- reads


@router.get("/api/desk/benchmarks/methodologies")
def get_methodologies(request: Request) -> dict:
    """Each benchmark series: the methodology in force today and the latest recorded.

    每个基准序列：今日生效的方法与最新记录的版本。
    """

    from eurogas_nexus.application.benchmark_methodology import catalogue

    _require(request, "portfolio.read")
    today = _today(_now())
    data = _run(lambda session: {"series": catalogue(session, today=today),
                                 "as_of": today.isoformat()})
    return _env(data, request, _SOURCE, [])


@router.get("/api/desk/benchmarks/methodologies/{series}")
def get_methodology(series: str, request: Request) -> dict:
    """One series: every version and what changed, and the caller's contracts that name it.

    单个序列：全部版本及变更，以及本人账簿中引用它的合同。
    """

    from eurogas_nexus.application.benchmark_methodology import series_read

    _require(request, "portfolio.read")
    today = _today(_now())
    data = _run(lambda session: series_read(session, series, today=today))
    return _env(data, request, _SOURCE, [])


# ---------------------------------------------------------------------------- writes


@router.put("/api/desk/benchmarks/methodologies/{series}")
def put_methodology(series: str, body: MethodologyBody, request: Request,
                    response: Response) -> dict:
    """Record a new version of a series' methodology (governed, audited, four eyes).

    With four eyes in force (the default) the version is proposed and answers 202 with
    ``pending_approval``; a different person on the desk approves it. A change to a series
    queues one notice for the firm's channels when it takes effect.

    记录新版本（受治理写入，审计；默认四眼审批，批准后通知）。
    """

    from eurogas_nexus.application import benchmark_methodology as methods
    from eurogas_nexus.application import maker_checker

    principal = _require(request, "portfolio.write")
    actor = str(principal.principal_id)
    values = body.model_dump(mode="json")
    reason = values.pop("change_reason", "") or ""
    notice = values.pop("notice_sha256", None)
    drafted = bool(values.pop("model_drafted", False))
    now = _now()

    def work(session) -> dict[str, Any]:
        item = methods.validate(series, values)
        if maker_checker.four_eyes_required(session, methods.ACTION):
            held = methods.latest(session, series)
            from eurogas_nexus.domain.benchmarks.methodology import differences

            changes = differences(None if held is None else held[1], item)
            if held is not None and not changes:
                raise methods.MethodologyError("methodology_unchanged",
                                               "this version is the one held already")
            names = sorted({change["field"] for change in changes} - {"series"}) or ["label"]
            before = methods.methodology_snapshot(session, series, names)
            after = {name: item.body().get(name) for name in names}
            change = maker_checker.propose_change(
                session, action=methods.ACTION, target_key=series,
                resource=f"benchmark_methodology:{series}", subject=item.label,
                payload={"values": item.body(), "notice_sha256": notice,
                         "model_drafted": drafted},
                before=before, after=after, reason=reason, actor=actor, now_utc=now,
            )
            return {"series": series, "pending_approval": True,
                    "change": maker_checker.describe(session, change, identity=principal),
                    "changes": changes}
        payload = methods.record_version(
            session, series, item.body(), actor=actor, reason=reason, now=now,
            notice_sha256=notice, model_drafted=drafted)
        return {**payload, "series": series, "pending_approval": False}

    data = _run(work, commit=True)
    if data.get("pending_approval"):
        response.status_code = 202
    return _env(data, request, _SOURCE, [])


@router.post("/api/desk/benchmarks/methodologies/{series}/draft")
def post_draft(series: str, body: DraftBody, request: Request) -> dict:
    """The model's proposed changes to a series' methodology from a pasted notice.

    Each proposed value carries the sentence of the notice it rests on and is kept only when
    that sentence is in the notice; nothing is stored. A person reads the proposal, edits it and
    records it as a version (``PUT``), which a second person approves.

    模型根据粘贴的通知提议方法变更（每项附原文引用，未在通知中出现的引用被搁置）；不存储。
    """

    from eurogas_nexus.api.dependencies.ai_authority import ai_caller
    from eurogas_nexus.api.routes.public.explain import _audit, _model_for
    from eurogas_nexus.application import benchmark_methodology as methods

    _require(request, "portfolio.write")
    principal = ai_caller(request)
    model = _model_for(principal, answer=True, use="benchmark_methodology_draft")
    today = _today(_now())

    def work(session) -> dict[str, Any]:
        held = methods.methodology_in_force(session, methods.check_series(series), today)
        if held is None:
            held = methods.latest(session, series)
        if held is None:
            raise methods.MethodologyError("series_not_found",
                                           f"no methodology is held for {series}", status=404)
        result = methods.draft_from_notice(body.notice, held[1], model)
        _audit(session, request, principal, f"benchmark_methodology:{series}",
               f"{result['basis']}; ai={result['ai']}; kept={len(result['changes'])}; "
               f"set_aside={len(result['set_aside'])}",
               action="ai.benchmark_methodology_draft", model=model)
        return {**result, "series": series, "version_read": held[0]}

    data = _run(work, commit=True)
    warnings = ([] if data["ai"] == "used" else
                ["The model was not used: no proposal. Record the version by hand."])
    return _env(data, request, _SOURCE, warnings)
