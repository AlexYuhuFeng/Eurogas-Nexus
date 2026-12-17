"""Research data foundation API (CR-14).

Read-only catalog plus governed dataset materialization. No raw unrestricted
licensed data is returned.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, ValidationError

from eurogas_nexus.api.errors import ApiError
from eurogas_nexus.application.research_registry import DatasetRegistryError
from eurogas_nexus.domain.research.datasets import (
    DatasetBuildResult,
    DatasetEvidenceRecord,
    DatasetSpec,
)
from eurogas_nexus.domain.research.temporal import (
    ObservationKind,
    TemporalIntegrityState,
)
from eurogas_nexus.security.identity import (
    AuthenticatedPrincipal,
    legacy_public_token_principal,
)
from eurogas_nexus.security.research_entitlement import (
    authorized_source_definitions,
    definition_for_runtime_source,
    effective_entitlement_envelope,
    principal_can_read_snapshot,
    row_export_policy,
)

router = APIRouter(tags=["research-data"])


class DatasetValidateRequest(BaseModel):
    dataset_spec: dict[str, Any]


class DatasetMaterializeRequest(BaseModel):
    dataset_spec: dict[str, Any]
    snapshot_id: str | None = Field(default=None, max_length=128)
    materialize: bool = True
    #: Run the build as a background job and answer with the job at once (202).
    background: bool = False


class DatasetExportRequest(BaseModel):
    format: str = Field(default="parquet", pattern="^(parquet|csv)$")


def _session():
    if not _db_configured():
        raise ApiError(
            503,
            "runtime_db_required",
            "Runtime PostgreSQL is required for research data.",
        )
    from eurogas_nexus.db.session import get_session_factory

    return get_session_factory()()


def _db_configured() -> bool:
    from eurogas_nexus.db.session import resolve_database_url

    return resolve_database_url() is not None


def _env(data: object, request: Request, *, source: str, warnings: list[str] | None = None) -> dict:
    return {
        "data": data,
        "meta": {
            "research_only": True,
            "human_review_required": True,
            "source_references": [source],
            "warnings": warnings or [],
        },
    }


def _feature_payload(row) -> dict[str, Any]:
    return {
        "feature_id": row.feature_id,
        "content_hash": row.content_hash,
        "status": row.status,
        "definition": row.definition_json,
    }


def _target_payload(row) -> dict[str, Any]:
    return {
        "target_id": row.target_id,
        "content_hash": row.content_hash,
        "status": row.status,
        "definition": row.definition_json,
    }


def _dataset_spec_error(exc: ValidationError) -> HTTPException:
    """Convert DatasetSpec validation into a safe, stable 422 contract."""

    issues: list[dict[str, str]] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ())) or "dataset_spec"
        message = str(error.get("msg") or "")
        if error.get("type") == "extra_forbidden":
            issues.append(
                {
                    "field": location[:128],
                    "code": "dataset_field_unknown",
                    "message": "Unknown dataset specification field; it would be ignored.",
                }
            )
            continue
        if location in {"timezone", "output_format"}:
            issues.append(
                {
                    "field": location,
                    "code": f"{location}_unsupported",
                    "message": (
                        "Only 'UTC' is supported; origins are aligned in UTC."
                        if location == "timezone"
                        else "Only the 'long' output format is supported."
                    ),
                }
            )
            continue
        # Split checks come first: their messages mention `end must be after start` and
        # dates too, so a later branch would classify a split fault as a top-level one and
        # the caller would look in the wrong place for the mistake.
        if "split" in message and "overlaps" in message:
            code = "split_overlap"
            location = "split_specs"
            safe_message = (
                "Two declared splits overlap. An observation cannot belong to two splits, "
                "and an overlapping holdout is not held back."
            )
        elif "split" in message and "outside the dataset period" in message:
            code = "split_outside_period"
            location = "split_specs"
            safe_message = (
                "A declared split lies outside the dataset period, so the build can never "
                "select rows for it."
            )
        elif "split" in message and "end must be after start" in message:
            code = "split_bounds_invalid"
            location = "split_specs"
            safe_message = "A declared split ends before it starts."
        elif "split" in message and "non-negative" in message:
            code = "split_embargo_invalid"
            location = "split_specs"
            safe_message = "A split's embargo_before and gap_after must be non-negative."
        elif "origin count" in message:
            code = "origin_count_limit"
            location = "forecast_origin_frequency"
            safe_message = "The requested dataset has too many forecast origins."
        elif location == "forecast_origin_frequency" or "forecast_origin_frequency" in message:
            code = "frequency_invalid"
            location = "forecast_origin_frequency"
            safe_message = (
                "forecast_origin_frequency must be a positive integer with suffix 'h' or 'd'."
            )
        elif location in {"start", "end"} or "end must be after start" in message:
            location = "start/end"
            code = "date_bounds_invalid"
            safe_message = "end must be after start."
        elif location == "history_lookback" or "history_lookback" in message:
            location = "history_lookback"
            code = "history_lookback_invalid"
            safe_message = "history_lookback must be non-negative and no greater than 3650 days."
        else:
            code = "dataset_field_invalid"
            safe_message = "The dataset specification contains an invalid field."
        issues.append({"field": location, "code": code, "message": safe_message})
    return HTTPException(
        status_code=422,
        detail={
            "error": "dataset_spec_invalid",
            "message": "Dataset specification failed validation.",
            "issues": issues,
        },
    )


def _dataset_build_error() -> HTTPException:
    """Return a safe 422 for a dataset build rejected by domain validation."""

    return HTTPException(
        status_code=422,
        detail={
            "error": "dataset_build_invalid",
            "message": "Dataset specification cannot be materialized.",
        },
    )


def _registry_error(exc: DatasetRegistryError) -> HTTPException:
    """Return a safe, field-level 422 for unresolvable registry ids."""

    return HTTPException(
        status_code=422,
        detail={
            "error": exc.error_code,
            "message": "Dataset specification references unavailable registry ids.",
            "issues": exc.issues,
        },
    )


def _integrity_detail(exc: Exception) -> str:
    """Extract the database's own explanation from an IntegrityError.

    SQLAlchemy wraps the driver error, and the useful text (`duplicate key value violates
    unique constraint "dataset_snapshots_pkey"`) sits in the original exception or in the
    message. Only the constraint sentence is returned: the parameter values are not
    echoed, because they include row content.
    """

    original = getattr(exc, "orig", None)
    text = str(original or exc)
    marker = "M': '"
    if marker in text:
        start = text.index(marker) + len(marker)
        end = text.find("'", start)
        if end > start:
            return text[start:end]
    return text.splitlines()[0][:200] if text else "integrity constraint violated"


def _snapshot_conflict_error(detail: str) -> HTTPException:
    """Return a 409 naming a snapshot-id conflict, with the reason attached.

    A conflict is not a server fault: the caller asked for a snapshot id that already
    describes different content, or two builds produced the same content at once. The
    structured `issues` entry is what the client's refusal panel renders, so a conflict
    no longer reaches the user as an empty panel.
    """

    return HTTPException(
        status_code=409,
        detail={
            "error": "dataset_snapshot_conflict",
            "message": (
                "A dataset snapshot with this identity already exists with different "
                "content, or an identical build is already in progress."
            ),
            "issues": [
                {
                    "field": "dataset_spec",
                    "code": "dataset_snapshot_conflict",
                    "message": detail,
                }
            ],
        },
    )


def _artifact_store_error(detail: str) -> HTTPException:
    """Return a safe 503 when research artifacts cannot be stored."""

    return HTTPException(
        status_code=503,
        detail={
            "code": "artifact_store_unavailable",
            "message": "Research artifact storage is not available.",
            "detail": detail[:256],
        },
    )


def _source_attributions(metadata: object) -> list[dict[str, str | None]]:
    """Who supplied a snapshot's rows and the credit each source's terms require.

    Derived from the snapshot's persisted ``trusted_source_ids`` (one per source whose rows
    entered it, e.g. ``src-gie`` and ``src-national-gas-supply`` for NW Europe storage), so
    a GB row is credited to National Gas or Elexon, not to the table's other source.
    """

    from eurogas_nexus.domain.connectors.registry import source_attribution
    from eurogas_nexus.domain.dataops.registry import definition_for_source

    source_ids = metadata.get("trusted_source_ids") if isinstance(metadata, dict) else None
    out: list[dict[str, str | None]] = []
    for source_id in source_ids or []:
        definition = definition_for_source(str(source_id))
        out.append(
            {
                "source_id": str(source_id),
                "provider": definition.provider if definition else None,
                "attribution": source_attribution(str(source_id)) or None,
            }
        )
    return out


def _request_principal(request: Request) -> AuthenticatedPrincipal:
    """Return the authenticated principal, preserving dev-token compatibility."""

    return getattr(request.state, "identity", legacy_public_token_principal())


def _source_access_denied() -> HTTPException:
    return HTTPException(
        status_code=403,
        detail={
            "code": "source_entitlement_denied",
            "message": "The current identity is not entitled to the requested sources.",
        },
    )


@router.get("/api/research/features")
def list_features(request: Request) -> dict:
    from eurogas_nexus.db.repositories.research import list_feature_definitions

    with _session() as session:
        rows = list_feature_definitions(session)
    return _env([_feature_payload(row) for row in rows], request, source="research-catalog")


@router.get("/api/research/features/{feature_id}")
def get_feature(feature_id: str, request: Request) -> dict:
    from eurogas_nexus.db.models import FeatureDefinitionRecord

    with _session() as session:
        row = session.get(FeatureDefinitionRecord, feature_id)
        if row is None:
            raise ApiError(
                404,
                "research_feature_not_found",
                f'Unknown feature: {feature_id}',
                params={"feature_id": feature_id},
            )
        payload = _feature_payload(row)
    return _env(payload, request, source="research-catalog")


@router.get("/api/research/targets")
def list_targets(request: Request) -> dict:
    from eurogas_nexus.db.repositories.research import list_target_definitions

    with _session() as session:
        rows = list_target_definitions(session)
    return _env([_target_payload(row) for row in rows], request, source="research-catalog")


@router.get("/api/research/targets/{target_id}")
def get_target(target_id: str, request: Request) -> dict:
    from eurogas_nexus.db.models import TargetDefinitionRecord

    with _session() as session:
        row = session.get(TargetDefinitionRecord, target_id)
        if row is None:
            raise ApiError(
                404,
                "research_target_not_found",
                f'Unknown target: {target_id}',
                params={"target_id": target_id},
            )
        payload = _target_payload(row)
    return _env(payload, request, source="research-catalog")


@router.get("/api/research/capabilities")
def list_research_capabilities(request: Request) -> dict:
    from eurogas_nexus.domain.research.capabilities import REGISTERED_RESEARCH_CAPABILITIES

    return _env(
        [capability.public_metadata() for capability in REGISTERED_RESEARCH_CAPABILITIES],
        request,
        source="domain-contract",
    )


@router.post("/api/research/datasets/validate")
def validate_dataset_spec(body: DatasetValidateRequest, request: Request) -> dict:
    """Validate a spec against the canonical registry, without building it.

    CR14-SEMANTICS-001: validation resolves feature/target/entity/source/policy
    ids through the same resolver the build path uses, so an unknown or
    unhonourable id fails here with a structured field issue instead of
    surfacing later as an opaque build failure. ``issues`` entries are
    ``{field, code, message}`` objects; the envelope keys are unchanged.
    """

    try:
        spec = DatasetSpec.model_validate(body.dataset_spec)
    except ValidationError as exc:
        raise _dataset_spec_error(exc) from None
    registry_status = "RESOLVED"
    if _db_configured():
        from eurogas_nexus.application.research_registry import (
            resolve_dataset_registry,
        )

        with _session() as session:
            resolution = resolve_dataset_registry(session, spec)
        issues = resolution.issue_list()
    else:
        # Fail closed: without the registry the spec cannot be proven valid, so
        # validation reports a blocker instead of claiming success.
        registry_status = "UNAVAILABLE"
        issues = [
            {
                "field": "dataset_spec",
                "code": "registry_unavailable",
                "message": "Runtime PostgreSQL is required to resolve dataset registry ids.",
            }
        ]
    return _env(
        {
            "ok": not issues,
            "issues": issues,
            "spec_hash": spec.content_hash(),
            "registry_resolution": registry_status,
        },
        request,
        source="domain-contract",
    )


@router.get("/api/research/datasets")
def list_datasets(request: Request) -> dict:
    from eurogas_nexus.db.repositories.research import list_dataset_snapshots

    principal = _request_principal(request)
    with _session() as session:
        rows = list_dataset_snapshots(session)
    payload = [
        {
            "dataset_snapshot_id": row.dataset_snapshot_id,
            "dataset_spec_id": row.dataset_spec_id,
            "source_cutoff_utc": row.source_cutoff_utc.isoformat(),
            "row_count": row.row_count,
            "column_count": row.column_count,
            "coverage": row.coverage,
            "temporal_integrity": row.temporal_integrity,
            "status": row.status,
            "created_at_utc": row.created_at_utc.isoformat(),
        }
        for row in rows
        if principal_can_read_snapshot(principal, row.metadata_json) is not None
    ]
    return _env(payload, request, source="research-catalog")


@router.post("/api/research/datasets")
def materialize_dataset(
    body: DatasetMaterializeRequest,
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
) -> dict:
    """Build and persist one immutable point-in-time dataset snapshot.

    With ``background: true`` the build runs as a background job: the answer (202) is the
    QUEUED job at once, the build runs after the response, and the user follows it in
    ``GET /api/jobs/{job_id}`` (step x of 6, then the ``dataset_snapshot:`` output, or a
    stable code and a reason). A background build always materializes, since its rows are
    read back from the stored snapshot. Without it the build answers in the request, as
    before.
    """

    if not _db_configured():
        raise ApiError(
            503,
            "runtime_db_required",
            "Runtime PostgreSQL is required for dataset builds.",
        )
    principal = _request_principal(request)
    try:
        spec = DatasetSpec.model_validate(body.dataset_spec)
    except ValidationError as exc:
        raise _dataset_spec_error(exc) from None
    job_spec = {
        "kind": "DATASET_BUILD",
        "principal": principal.name,
        "owner_principal_id": (
            principal.principal_id if ":" not in principal.principal_id else None
        ),
        "scope_refs": (f"SNAPSHOT:{body.snapshot_id}",) if body.snapshot_id else (),
        "snapshot_id": body.snapshot_id,
        "inputs": body.dataset_spec,
        "correlation_id": getattr(request.state, "request_id", None),
        "provenance": ("research-datasets",),
    }
    if body.background:
        return _queue_dataset_build(
            body, spec, principal, job_spec, request, response, background_tasks
        )
    with _session() as session:
        # Architecture V2 Wave 8: a dataset build is tracked under the shared job
        # lifecycle, so its outcome is visible in /api/jobs together with the
        # artefacts it produced and a stable code when it fails.
        from eurogas_nexus.application.jobs import track_job

        with track_job(session, **job_spec) as job:
            result = _materialize(session, spec, body, principal, job)
        # The tracked outcome commits with the work it describes; a validate-only
        # build persists nothing but its job record.
        session.commit()
    metadata = result.as_metadata()
    return _env(
        {
            **metadata,
            "source_attributions": _source_attributions(metadata),
            "rows": result.rows[:100],
            "temporal_integrity": result.quality_report["temporal_integrity"],
        },
        request,
        source="runtime-postgresql",
        warnings=result.warnings,
    )


#: The steps of a dataset build, in order, as recorded on its background job.
DATASET_BUILD_STEPS: tuple[str, ...] = (
    "dataset.resolve",
    "dataset.read_prices",
    "dataset.read_fundamentals",
    "dataset.compute",
    "dataset.write_files",
    "dataset.save_snapshot",
)


def _queue_dataset_build(body, spec, principal, job_spec, request, response, background_tasks):
    """Create the QUEUED build job, schedule the build, and answer with the job (202)."""

    from eurogas_nexus.application.background_jobs import (
        JobQueueFull,
        run_background_job,
        submit_background_job,
    )
    from eurogas_nexus.db.session import get_session_factory

    if not body.materialize:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "background_requires_materialize",
                "message": "A background build stores its snapshot; set materialize to true.",
            },
        )
    if job_spec["owner_principal_id"] is None:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "background_job_requires_named_identity",
                "message": "Background builds are followed per user; sign in to start one.",
            },
        )
    factory = get_session_factory()
    with factory() as session:
        try:
            job = submit_background_job(
                session,
                **job_spec,
                steps_total=len(DATASET_BUILD_STEPS),
            )
        except JobQueueFull as exc:
            raise HTTPException(
                status_code=429,
                detail={
                    "error": exc.code,
                    "message": "You already have three jobs running. Wait for one to finish.",
                },
            ) from exc
        session.commit()

    def work(work_session, progress) -> None:
        _materialize_in_background(work_session, spec, body, principal, progress)

    background_tasks.add_task(
        run_background_job, factory, job["job_id"], work, steps_total=len(DATASET_BUILD_STEPS)
    )
    response.status_code = 202
    return _env(job, request, source="job-records")


def _materialize_in_background(session, spec, body, principal, progress) -> None:
    """Run one build for a background job, turning refusals into a code and a reason."""

    from eurogas_nexus.application.background_jobs import BackgroundJobFailure

    def step(name: str) -> None:
        progress.step(DATASET_BUILD_STEPS.index(name) + 1, name)

    try:
        _materialize(session, spec, body, principal, progress, step=step)
    except HTTPException as exc:
        code, reason = _failure_reason(exc)
        raise BackgroundJobFailure(code, reason, retryable=exc.status_code >= 500) from exc


def _failure_reason(exc: HTTPException) -> tuple[str, str]:
    """The stable code and plain reason of a refused build, for the job record."""

    detail = exc.detail
    if isinstance(detail, dict):
        code = str(detail.get("error") or detail.get("code") or "dataset_build_failed")
        reason = str(detail.get("message") or "The dataset could not be built.")
        issues = detail.get("issues")
        if isinstance(issues, list) and issues and isinstance(issues[0], dict):
            first = issues[0]
            reason = f"{reason} {first.get('field', '')}: {first.get('message', '')}".strip()
        return code, reason[:500]
    if exc.status_code == 422:
        return "dataset_no_observations", str(detail)[:500]
    return "dataset_build_failed", str(detail or "The dataset could not be built.")[:500]


def _materialize(session, spec, body, principal, job, *, step=None):
    """Build one dataset and, when asked, write its files and persist the snapshot.

    ``job`` records the artefacts (a request-scoped job handle or a background job's
    progress); ``step`` reports each named step of :data:`DATASET_BUILD_STEPS`. Raises the
    route's HTTP refusals; never commits.
    """

    try:
        result, dependency_rows, issue_rows = _build_from_runtime(
            session, spec, snapshot_id=body.snapshot_id, principal=principal, step=step
        )
    except HTTPException:
        raise
    except DatasetRegistryError as exc:
        raise _registry_error(exc) from exc
    except (KeyError, TypeError, ValueError) as exc:
        raise _dataset_build_error() from exc
    if body.materialize:
        # SQLAlchemy is imported here rather than at module scope: a contract test
        # asserts that importing the API does not import the database layer, so a
        # top-level `from sqlalchemy.exc import IntegrityError` would couple them.
        from sqlalchemy.exc import IntegrityError

        from eurogas_nexus.application import research_artifacts
        from eurogas_nexus.db.repositories.research import (
            DatasetSnapshotConflict,
            persist_dataset_snapshot,
        )

        if step is not None:
            step("dataset.write_files")
        try:
            # CR14-ARTIFACT-001: materialize the format-specific artifacts
            # this deployment can produce before persisting the snapshot, so
            # a snapshot can never reference an artifact that was not
            # written, and an unusable store fails closed.
            artifacts = research_artifacts.write_dataset_artifacts(result)
        except research_artifacts.ArtifactStoreUnavailable as exc:
            raise _artifact_store_error(exc.detail) from exc
        if step is not None:
            step("dataset.save_snapshot")
        try:
            _, created = persist_dataset_snapshot(
                session,
                metadata=result.as_metadata(),
                dependencies=dependency_rows,
                issues=issue_rows,
                artifacts=artifacts,
            )
        except DatasetSnapshotConflict as exc:
            # The id already describes different content. Rolling back keeps the
            # session usable and the message names the conflict rather than
            # surfacing a driver error.
            session.rollback()
            raise _snapshot_conflict_error(str(exc)) from exc
        except IntegrityError as exc:
            # A unique violation that slipped past the existence check, for
            # instance two builds racing on the same content. Previously this
            # escaped as an unhandled 500 with no structured issues, which is the
            # defect the review recorded.
            session.rollback()
            raise _snapshot_conflict_error(_integrity_detail(exc)) from exc
        job.add_output(f"dataset_snapshot:{result.dataset_snapshot_id}")
        if not created:
            job.add_output("dataset_snapshot_reused:true")
    return result


@router.get("/api/research/datasets/{dataset_snapshot_id}")
def get_dataset(dataset_snapshot_id: str, request: Request) -> dict:
    from eurogas_nexus.db.repositories.research import get_dataset_snapshot

    principal = _request_principal(request)
    with _session() as session:
        row = get_dataset_snapshot(session, dataset_snapshot_id)
        if row is None:
            raise ApiError(
                404,
                "dataset_snapshot_not_found",
                f'Unknown dataset snapshot: {dataset_snapshot_id}',
                params={"dataset_snapshot_id": dataset_snapshot_id},
            )
        if principal_can_read_snapshot(principal, row.metadata_json) is None:
            raise _source_access_denied()
        payload = {
            "dataset_snapshot_id": row.dataset_snapshot_id,
            "dataset_spec_id": row.dataset_spec_id,
            "spec_hash": row.spec_hash,
            "ontology_version": row.ontology_version,
            "source_cutoff_utc": row.source_cutoff_utc.isoformat(),
            "row_count": row.row_count,
            "column_count": row.column_count,
            "coverage": row.coverage,
            "temporal_integrity": row.temporal_integrity,
            "entitlement_envelope": row.entitlement_envelope,
            "artifact_ref": row.artifact_ref,
            "status": row.status,
            "metadata": row.metadata_json,
            "source_attributions": _source_attributions(row.metadata_json),
        }
    return _env(payload, request, source="runtime-postgresql")


@router.get("/api/research/datasets/{dataset_snapshot_id}/quality")
def get_dataset_quality(dataset_snapshot_id: str, request: Request) -> dict:
    from eurogas_nexus.db.repositories.research import get_dataset_snapshot

    principal = _request_principal(request)
    with _session() as session:
        row = get_dataset_snapshot(session, dataset_snapshot_id)
        if row is None:
            raise ApiError(
                404,
                "dataset_snapshot_not_found",
                f'Unknown dataset snapshot: {dataset_snapshot_id}',
                params={"dataset_snapshot_id": dataset_snapshot_id},
            )
        if principal_can_read_snapshot(principal, row.metadata_json) is None:
            raise _source_access_denied()
        metadata = row.metadata_json or {}
        payload = {
            "dataset_snapshot_id": row.dataset_snapshot_id,
            "quality_report": metadata.get("quality_report", {}),
            "leakage_issues": metadata.get("leakage_issues", []),
            "warnings": metadata.get("warnings", []),
        }
    return _env(payload, request, source="runtime-postgresql")


@router.post("/api/research/datasets/{dataset_snapshot_id}/export")
def export_dataset(dataset_snapshot_id: str, body: DatasetExportRequest, request: Request) -> dict:
    """Return a reference to the stored artifact of the requested format.

    CR14-ARTIFACT-001: the requested format is matched against the snapshot's
    persisted ``dataset_artifacts`` rows. Rights are derived server-side from
    canonical provenance (a request envelope never authorizes an export), and the
    call fails closed with a structured error when no artifact of that format was
    registered -- it never returns HTTP 200 with a null reference.
    """

    from eurogas_nexus.application import research_artifacts
    from eurogas_nexus.db.repositories.research import (
        get_dataset_snapshot,
        list_dataset_artifacts,
    )

    principal = _request_principal(request)
    with _session() as session:
        row = get_dataset_snapshot(session, dataset_snapshot_id)
        if row is None:
            raise ApiError(
                404,
                "dataset_snapshot_not_found",
                f'Unknown dataset snapshot: {dataset_snapshot_id}',
                params={"dataset_snapshot_id": dataset_snapshot_id},
            )
        definitions = principal_can_read_snapshot(principal, row.metadata_json)
        if definitions is None:
            raise _source_access_denied()
        if getattr(row, "status", None) == "BLOCKED":
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "snapshot_blocked",
                    "message": (
                        "This snapshot failed its STRICT leakage checks and cannot be "
                        "exported for training. See its quality report."
                    ),
                    "reason": "BUILD_BLOCKED",
                },
            )
        envelope = effective_entitlement_envelope(definitions)
        policy = envelope["export_policy"]
        if policy != "EXPORT_ALLOWED":
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "export_denied_entitlement",
                    "message": "Export is not permitted by the canonical source policy.",
                    "policy": policy,
                },
            )
        artifacts = list_dataset_artifacts(session, dataset_snapshot_id)
        available_formats = sorted({artifact.format for artifact in artifacts})
        artifact = next((item for item in artifacts if item.format == body.format), None)
        if artifact is None:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "artifact_not_available",
                    "message": (
                        "No stored artifact matches the requested format for this snapshot."
                    ),
                    "format": body.format,
                    "available_formats": available_formats,
                    "reason": "FORMAT_NOT_REGISTERED",
                },
            )
        file_present = True
        try:
            file_present = research_artifacts.resolve_artifact_file(
                artifact.artifact_path
            ).is_file()
        except research_artifacts.ArtifactStoreUnavailable:
            file_present = False
        if not file_present:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "artifact_not_available",
                    "message": "The registered artifact is no longer present in storage.",
                    "format": body.format,
                    "available_formats": available_formats,
                    "reason": "FILE_MISSING",
                },
            )
        payload = {
            "dataset_snapshot_id": dataset_snapshot_id,
            "format": body.format,
            "artifact_ref": artifact.artifact_path,
            "artifact_id": artifact.artifact_id,
            "artifact_sha256": artifact.sha256,
            "available_formats": available_formats,
            "entitlement_policy": policy,
            "source_attributions": _source_attributions(row.metadata_json),
        }
    return _env(
        payload,
        request,
        source="runtime-postgresql",
        warnings=[
            "EXPORT_REFERENCE_ONLY: the artifact stays server-side; this response "
            "returns a governed reference, not dataset rows."
        ],
    )


@router.get("/api/research/datasets/{dataset_snapshot_id}/download")
def download_dataset(
    dataset_snapshot_id: str,
    request: Request,
    format: Literal["parquet", "csv"] = Query(default="csv"),
) -> Response:
    """Stream the verified, entitled dataset artifact (Parquet or CSV) over HTTP.

    Applies the identical server-side entitlement, STRICT-block, and artifact integrity
    gates as ``POST .../export``, then returns raw bytes with ``X-Content-SHA256`` and
    ``Cache-Control: no-store`` so quant workflows can pull training data directly.
    """

    from eurogas_nexus.application import research_artifacts
    from eurogas_nexus.db.repositories.research import (
        get_dataset_snapshot,
        list_dataset_artifacts,
    )

    principal = _request_principal(request)
    with _session() as session:
        row = get_dataset_snapshot(session, dataset_snapshot_id)
        if row is None:
            raise ApiError(
                404,
                "dataset_snapshot_not_found",
                f"Unknown dataset snapshot: {dataset_snapshot_id}",
                params={"dataset_snapshot_id": dataset_snapshot_id},
            )
        definitions = principal_can_read_snapshot(principal, row.metadata_json)
        if definitions is None:
            raise _source_access_denied()
        if getattr(row, "status", None) == "BLOCKED":
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "snapshot_blocked",
                    "message": (
                        "This snapshot failed its STRICT leakage checks and cannot be "
                        "downloaded for training. See its quality report."
                    ),
                    "reason": "BUILD_BLOCKED",
                },
            )
        envelope = effective_entitlement_envelope(definitions)
        policy = envelope["export_policy"]
        if policy != "EXPORT_ALLOWED":
            raise HTTPException(
                status_code=403,
                detail={
                    "code": "export_denied_entitlement",
                    "message": "Export is not permitted by the canonical source policy.",
                    "policy": policy,
                },
            )
        artifacts = list_dataset_artifacts(session, dataset_snapshot_id)
        available_formats = sorted({item.format for item in artifacts})
        artifact = next((item for item in artifacts if item.format == format), None)
        if artifact is None:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "artifact_not_available",
                    "message": (
                        "No stored artifact matches the requested format for this snapshot."
                    ),
                    "format": format,
                    "available_formats": available_formats,
                    "reason": "FORMAT_NOT_REGISTERED",
                },
            )
        try:
            artifact_file = research_artifacts.resolve_artifact_file(artifact.artifact_path)
            if not artifact_file.is_file():
                raise research_artifacts.ArtifactStoreUnavailable("missing")
            content = artifact_file.read_bytes()
        except research_artifacts.ArtifactStoreUnavailable as exc:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "artifact_not_available",
                    "message": "The registered artifact is no longer present in storage.",
                    "format": format,
                    "available_formats": available_formats,
                    "reason": "FILE_MISSING",
                },
            ) from exc
        sha256 = artifact.sha256

    media_type = "application/vnd.apache.parquet" if format == "parquet" else "text/csv"
    safe_name = "".join(
        ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in dataset_snapshot_id
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name}.{format}"',
            "X-Content-SHA256": str(sha256 or ""),
            "Cache-Control": "no-store",
        },
    )


class ExternalForecastPointRequest(BaseModel):
    """One probabilistic forecast point pushed from an external quant workbench (EurogasQuant)."""

    series_id: str = Field(..., min_length=1, max_length=160)
    entity_id: str = Field(..., min_length=1, max_length=128)
    forecast_issued_at: datetime
    forecast_valid_start: datetime
    forecast_valid_end: datetime
    horizon: str = Field(..., min_length=1, max_length=32)
    p50: float
    unit: str = Field(..., min_length=1, max_length=32)
    p10: float | None = None
    p90: float | None = None
    provenance: dict[str, Any] = Field(default_factory=dict)


class ExternalForecastPublishRequest(BaseModel):
    """Versioned batch of external forecasts published into ``forecast_observations``."""

    model_provider: str = Field(..., min_length=1, max_length=64)
    model_version: str = Field(..., min_length=1, max_length=64)
    source_system: str = Field(default="EXTERNAL_QUANT", min_length=1, max_length=64)
    dataset_snapshot_id: str | None = Field(default=None, max_length=128)
    points: list[ExternalForecastPointRequest] = Field(..., min_length=1, max_length=1000)


@router.post("/api/research/forecasts/external")
def publish_external_forecasts(body: ExternalForecastPublishRequest, request: Request) -> dict:
    """Ingest versioned probabilistic forecasts (P10/P50/P90) from EurogasQuant or a quant repo."""

    import hashlib

    from eurogas_nexus.db.models.research import ForecastObservationRecord

    principal = _request_principal(request)
    published_by = getattr(principal, "name", None) or getattr(principal, "principal_id", "quant")
    now = datetime.now(UTC)

    def _aware_utc(ts: datetime) -> datetime:
        return ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts.astimezone(UTC)

    inserted = 0
    updated = 0
    ids: list[str] = []
    with _session() as session:
        for pt in body.points:
            issued = _aware_utc(pt.forecast_issued_at)
            v_start = _aware_utc(pt.forecast_valid_start)
            v_end = _aware_utc(pt.forecast_valid_end)
            if v_end < v_start:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "invalid_forecast_window",
                        "message": "forecast_valid_end must be >= forecast_valid_start",
                    },
                )
            key_material = (
                f"{body.source_system}|{body.model_provider}|{body.model_version}|"
                f"{pt.series_id}|{pt.entity_id}|{issued.isoformat()}|"
                f"{v_start.isoformat()}|{pt.horizon}"
            )
            obs_id = f"extfc-{hashlib.sha256(key_material.encode('utf-8')).hexdigest()[:32]}"
            ids.append(obs_id)
            prov = {
                **dict(pt.provenance or {}),
                "model_provider": body.model_provider,
                "model_version": body.model_version,
                "dataset_snapshot_id": body.dataset_snapshot_id,
                "published_by": str(published_by),
                "quantiles": {"p10": pt.p10, "p50": pt.p50, "p90": pt.p90},
            }
            existing = session.get(ForecastObservationRecord, obs_id)
            if existing is None:
                session.add(
                    ForecastObservationRecord(
                        forecast_observation_id=obs_id,
                        series_id=pt.series_id,
                        entity_id=pt.entity_id,
                        forecast_issued_at=issued,
                        forecast_valid_start=v_start,
                        forecast_valid_end=v_end,
                        horizon=pt.horizon,
                        value=float(pt.p50),
                        unit=pt.unit,
                        source_system=body.source_system,
                        model_provider=body.model_provider,
                        available_at_utc=issued,
                        ingested_at_utc=now,
                        provenance=prov,
                        quality_state="OBSERVED",
                    )
                )
                inserted += 1
            else:
                existing.value = float(pt.p50)
                existing.unit = pt.unit
                existing.forecast_valid_end = v_end
                existing.provenance = prov
                existing.ingested_at_utc = now
                updated += 1
        session.commit()

    return _env(
        {
            "model_provider": body.model_provider,
            "model_version": body.model_version,
            "source_system": body.source_system,
            "dataset_snapshot_id": body.dataset_snapshot_id,
            "inserted": inserted,
            "updated": updated,
            "forecast_observation_ids": ids,
        },
        request,
        source="runtime-postgresql",
    )


@router.get("/api/research/forecasts/external")
def list_external_forecasts(
    request: Request,
    series_id: str | None = Query(default=None),
    entity_id: str | None = Query(default=None),
    model_provider: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    """List ingested external probabilistic forecast points."""

    from eurogas_nexus.db.models.research import ForecastObservationRecord

    with _session() as session:
        query = session.query(ForecastObservationRecord)
        if series_id:
            query = query.filter(ForecastObservationRecord.series_id == series_id)
        if entity_id:
            query = query.filter(ForecastObservationRecord.entity_id == entity_id)
        if model_provider:
            query = query.filter(ForecastObservationRecord.model_provider == model_provider)
        rows = (
            query.order_by(
                ForecastObservationRecord.forecast_issued_at.desc(),
                ForecastObservationRecord.forecast_valid_start.asc(),
            )
            .limit(limit)
            .all()
        )
        items = [
            {
                "forecast_observation_id": row.forecast_observation_id,
                "series_id": row.series_id,
                "entity_id": row.entity_id,
                "forecast_issued_at": row.forecast_issued_at.isoformat(),
                "forecast_valid_start": row.forecast_valid_start.isoformat(),
                "forecast_valid_end": row.forecast_valid_end.isoformat(),
                "horizon": row.horizon,
                "p50": row.value,
                "p10": ((row.provenance or {}).get("quantiles") or {}).get("p10"),
                "p90": ((row.provenance or {}).get("quantiles") or {}).get("p90"),
                "unit": row.unit,
                "source_system": row.source_system,
                "model_provider": row.model_provider,
                "model_version": (row.provenance or {}).get("model_version"),
                "dataset_snapshot_id": (row.provenance or {}).get("dataset_snapshot_id"),
                "provenance": row.provenance or {},
            }
            for row in rows
        ]
    return _env(items, request, source="runtime-postgresql")


def _build_from_runtime(
    session,
    spec: DatasetSpec,
    *,
    snapshot_id: str | None = None,
    principal: AuthenticatedPrincipal | None = None,
    step=None,
) -> tuple[DatasetBuildResult, list[dict[str, str]], list[dict[str, str]]]:
    """Build one snapshot from runtime observation tables.

    Market observations are mapped through their metadata (hub/tenor) into
    canonical series. Temporal metadata is consulted when present; otherwise
    the source is TEMPORAL_APPROXIMATE and STRICT builds fail.

    CR14-SEMANTICS-001: the spec's registry ids are resolved through the same
    shared resolver used by validation (raising ``DatasetRegistryError`` with
    field-level issues when they cannot be resolved), records are filtered by
    ``spec.entity_ids``, and the resolved ``spec.resampling_policy_id`` is the
    policy actually applied by the builder.
    """

    from eurogas_nexus.application.research_registry import require_dataset_registry
    from eurogas_nexus.db.models import (
        MarketObservationRecord,
        ObservationTemporalMetadataRecord,
    )
    from eurogas_nexus.domain.research.ontology import (
        CanonicalEntityType,
        canonical_entity_id,
    )

    def report(name: str) -> None:
        if step is not None:
            step(name)

    report("dataset.resolve")
    principal = principal or legacy_public_token_principal()
    resolution = require_dataset_registry(session, spec)
    authorized_sources = authorized_source_definitions(principal, spec.source_restrictions)
    if not authorized_sources:
        raise _source_access_denied()
    source_systems = [definition.provider for definition in authorized_sources]
    source_by_system = {
        definition.provider.casefold(): definition for definition in authorized_sources
    }

    features = resolution.features
    targets = resolution.targets
    policy = resolution.resampling_policy
    if policy is None:  # pragma: no cover - guarded by require_dataset_registry
        raise DatasetRegistryError(
            [
                {
                    "field": "resampling_policy_id",
                    "code": "unknown_resampling_policy_id",
                    "message": "resampling policy could not be resolved",
                }
            ]
        )
    requested_entity_ids = set(resolution.entity_ids)

    report("dataset.read_prices")
    records: list[DatasetEvidenceRecord] = []
    history_start = spec.start - spec.history_lookback
    market_query = (
        session.query(MarketObservationRecord)
        .filter(MarketObservationRecord.observed_at_utc >= history_start)
        .filter(MarketObservationRecord.observed_at_utc < spec.end)
    )
    market_query = market_query.filter(MarketObservationRecord.source_system.in_(source_systems))
    market_rows = market_query.all()
    temporal_query = (
        session.query(ObservationTemporalMetadataRecord)
        .join(
            MarketObservationRecord,
            ObservationTemporalMetadataRecord.observation_id
            == MarketObservationRecord.observation_id,
        )
        .filter(MarketObservationRecord.source_system.in_(source_systems))
        .filter(MarketObservationRecord.observed_at_utc >= history_start)
        .filter(MarketObservationRecord.observed_at_utc < spec.end)
    )
    temporal_rows = {row.observation_id: row for row in temporal_query.all()}
    trusted_source_ids: set[str] = set()
    for row in market_rows:
        source_definition = source_by_system.get(
            str(row.source_system).casefold()
        ) or definition_for_runtime_source(str(row.source_system))
        if source_definition is None:
            continue
        metadata = row.metadata_json or {}
        hub = str(metadata.get("hub") or row.market_venue).strip().upper()
        tenor = str(metadata.get("tenor") or row.product).strip().lower()
        if not hub.isalnum() or len(hub) > 8:
            continue  # a venue label, not a hub code
        entity_id = canonical_entity_id(CanonicalEntityType.MARKET_HUB, hub)
        # An empty entity_ids list means "no entity restriction"; otherwise the
        # requested canonical entities are the only rows that may enter the build.
        if requested_entity_ids and entity_id not in requested_entity_ids:
            continue
        series_id = f"market.price.{hub}.{tenor.upper().replace('-', '_')}"
        temporal = temporal_rows.get(row.observation_id)
        if temporal is not None and temporal.available_at_utc is not None:
            available_at = temporal.available_at_utc
            integrity = TemporalIntegrityState(temporal.temporal_integrity)
        else:
            available_at = None
            integrity = TemporalIntegrityState.TEMPORAL_APPROXIMATE
        superseded = getattr(row, "superseded_at_utc", None)
        records.append(
            DatasetEvidenceRecord(
                # A historical version is a distinct record: the id names when it ended.
                record_id=(
                    row.observation_id
                    if superseded is None
                    else f"{row.observation_id}@{superseded.isoformat()}"
                ),
                series_id=series_id,
                entity_id=entity_id,
                observed_at=row.observed_at_utc,
                available_at=available_at,
                ingested_at=temporal.ingested_at_utc if temporal else None,
                value=row.price,
                unit=row.unit,
                currency=row.currency,
                observation_kind=(
                    ObservationKind.SIMULATED
                    if str(row.source_system).endswith("_Sim")
                    else ObservationKind.ACTUAL
                ),
                temporal_integrity=integrity,
                source_reference=row.source_reference,
                export_policy=row_export_policy(source_definition),
            )
        )
        trusted_source_ids.add(source_definition.source_id)
    # Fundamentals beyond prices: power (ENTSO-E), storage (AGSI), LNG (ALSI) and flows
    # (ENTSOG). Only the series the requested features depend on are read, so a dataset over
    # one storage site does not scan every flow point in Europe.
    report("dataset.read_fundamentals")
    needed = {
        series_id for feature in features.values() for series_id in feature.input_dependencies
    }
    physical_records, physical_sources = _fundamental_evidence(
        session,
        needed,
        source_by_system,
        history_start=history_start,
        end=spec.end,
        requested_entity_ids=requested_entity_ids,
    )
    records.extend(physical_records)
    trusted_source_ids.update(physical_sources)
    option_records, option_sources = _option_evidence(
        session,
        needed,
        source_by_system,
        history_start=history_start,
        end=spec.end,
        requested_entity_ids=requested_entity_ids,
    )
    records.extend(option_records)
    trusted_source_ids.update(option_sources)
    if not records:
        raise ApiError(
            422,
            "dataset_no_eligible_observations",
            "No eligible runtime observations matched the dataset spec.",
        )

    from eurogas_nexus.domain.research.datasets import build_dataset

    report("dataset.compute")
    result = build_dataset(
        spec,
        records,
        features,
        targets,
        policy,
        snapshot_id=snapshot_id,
    )
    trusted_ids = sorted(trusted_source_ids)
    result.trusted_source_ids = trusted_ids
    used_definitions = tuple(
        definition
        for definition in authorized_sources
        if definition.source_id in trusted_source_ids
    )
    result.effective_entitlement_envelope = effective_entitlement_envelope(used_definitions)
    dependencies = [
        {
            "dependency_id": f"dep:{result.dataset_snapshot_id}:{feature_id}",
            "dependency_type": "feature",
            "dependency_id_ref": feature_id,
            "version_ref": features[feature_id].version(),
        }
        for feature_id in spec.feature_ids
    ]
    issue_rows = [
        {
            "issue_id": f"issue:{result.dataset_snapshot_id}:{index}",
            "severity": str(issue.get("severity")),
            "code": str(issue.get("code")),
            "detail": str(issue.get("detail")),
        }
        for index, issue in enumerate(result.leakage_issues)
    ]
    return result, dependencies, issue_rows


def _fundamental_evidence(
    session,
    needed: set[str],
    source_by_system: dict,
    *,
    history_start,
    end,
    requested_entity_ids: set[str],
) -> tuple[list[DatasetEvidenceRecord], set[str]]:
    """Evidence for ``power.*``, ``storage.*``, ``lng.*`` and ``flow.*`` series a dataset uses.

    Series ids: ``power.<metric>.<zone>`` (ENTSO-E; GB from Elexon),
    ``storage.<metric>.<facility_id>`` and ``lng.<metric>.<terminal_id>`` (GIE AGSI/ALSI; GB
    from National Gas, TWh or %), ``flow.gwh_d.<point_id>.<direction>``
    (ENTSOG energy as published) and ``flow.mcm_d.<point_id>.<direction>`` (a published volume
    only; native ENTSOG rows have none). Flows take one operator's report per point and gas
    day (``pipeline_supply.OPERATOR_SELECTION_RULE``) and closed gas days only
    (``pipeline_supply.CLOSED_DAY_RULE``). Availability is the receipt of the value
    (power: the publication deadline), so it is approximate rather than certified.

    **Revisions.** A power, storage, LNG or flow value a provider revised yields one record
    per version (``observation_revisions``), each available from its own receipt (a power
    row's first version from its publication), so a dataset built for an earlier origin
    takes the value known then, never the later revision.

    **Provenance per row.** A table holds more than one source (power: ENTSO-E and Elexon;
    storage and LNG: GIE and National Gas), so each row's source definition, export policy
    and entitlement come from its own ``source_system``, never from the table. A row whose
    source the caller is not authorised for (absent from ``source_by_system``) is left out.
    """

    from eurogas_nexus.db.models import FlowObservationRecord
    from eurogas_nexus.db.models.observation import (
        LngObservationRecord,
        StorageObservationRecord,
    )
    from eurogas_nexus.db.models.power import PowerObservationRecord
    from eurogas_nexus.db.repositories.observation_revisions import (
        all_versions,
        value_received_at,
    )

    by_prefix: dict[str, set[tuple[str, ...]]] = {}
    for series_id in needed:
        parts = tuple(series_id.split("."))
        if parts and parts[0] in {"power", "storage", "lng", "flow"} and len(parts) >= 3:
            by_prefix.setdefault(parts[0], set()).add(parts[1:])
    records: list[DatasetEvidenceRecord] = []
    sources: set[str] = set()

    def definition_of(row):
        """The authorised source definition of this row's own source system, or None."""

        return source_by_system.get(str(getattr(row, "source_system", "") or "").casefold())

    def add(
        series_id, entity_id, observed_at, available_at, ingested_at, value, unit, row, definition
    ) -> None:
        if value is None or (requested_entity_ids and entity_id not in requested_entity_ids):
            return
        observed_at, available_at, ingested_at = (
            moment.replace(tzinfo=UTC) if moment is not None and moment.tzinfo is None else moment
            for moment in (observed_at, available_at, ingested_at)
        )
        superseded = getattr(row, "superseded_at_utc", None)
        records.append(
            DatasetEvidenceRecord(
                # A historical version is a distinct record: the id names when it ended.
                record_id=(
                    row.observation_id
                    if superseded is None
                    else f"{row.observation_id}@{superseded.isoformat()}"
                ),
                series_id=series_id,
                entity_id=entity_id,
                observed_at=observed_at,
                available_at=available_at,
                ingested_at=ingested_at,
                value=float(value),
                unit=unit,
                observation_kind=ObservationKind.ACTUAL,
                temporal_integrity=TemporalIntegrityState.TEMPORAL_APPROXIMATE,
                source_reference=row.source_reference,
                export_policy=row_export_policy(definition),
            )
        )
        sources.add(definition.source_id)

    if by_prefix.get("power"):
        wanted = by_prefix["power"]
        from eurogas_nexus.application.identity_resolution import identity_clause

        rows = (
            session.query(PowerObservationRecord)
            .filter(identity_clause(session, PowerObservationRecord))
            .filter(PowerObservationRecord.metric.in_({w[0] for w in wanted}))
            .filter(PowerObservationRecord.zone.in_({w[1] for w in wanted if len(w) > 1}))
            .filter(PowerObservationRecord.period_start_utc >= history_start)
            .filter(PowerObservationRecord.period_start_utc < end)
            .all()
        )
        # One record per version: the first available from its publication, a revision from
        # its receipt (``value_received_at``), so an earlier origin never sees a revision.
        for row in all_versions(session, rows):
            definition = definition_of(row)
            if definition is None:
                continue
            add(
                f"power.{row.metric}.{row.zone}",
                f"ent:bidding_zone:{row.zone}",
                row.period_start_utc,
                value_received_at(row),
                row.ingested_at_utc,
                row.value,
                row.unit,
                row,
                definition,
            )

    for prefix, model, key_column, entity_kind, metrics in (
        (
            "storage",
            StorageObservationRecord,
            "facility_id",
            "storage_site",
            {
                "inventory_twh": "TWh",
                "fill_pct": "%",
                "injection_twh_d": "TWh/d",
                "withdrawal_twh_d": "TWh/d",
            },
        ),
        (
            "lng",
            LngObservationRecord,
            "terminal_id",
            "lng_terminal",
            {"inventory_twh": "TWh", "send_out_twh_d": "TWh/d", "dtmi_twh": "TWh"},
        ),
    ):
        wanted = by_prefix.get(prefix)
        if not wanted:
            continue
        column = getattr(model, key_column)
        from eurogas_nexus.application.identity_resolution import identity_clause

        rows = (
            session.query(model)
            .filter(identity_clause(session, model))
            .filter(column.in_({w[1] for w in wanted if len(w) > 1}))
            .filter(model.period_start_utc >= history_start)
            .filter(model.period_start_utc < end)
            .all()
        )
        for row in all_versions(session, rows):
            definition = definition_of(row)
            if definition is None:
                continue
            key = getattr(row, key_column)
            received = value_received_at(row)
            for metric, unit in metrics.items():
                if (metric, key) in wanted:
                    add(
                        f"{prefix}.{metric}.{key}",
                        f"ent:{entity_kind}:{key}",
                        row.period_start_utc,
                        received,
                        received,
                        getattr(row, metric),
                        unit,
                        row,
                        definition,
                    )

    wanted = by_prefix.get("flow")
    if wanted:
        from eurogas_nexus.application.pipeline_supply import (
            published_after_close,
            row_energy_gwh,
            select_operator_rows,
        )

        points = {w[1] for w in wanted if len(w) > 2}
        from eurogas_nexus.application.identity_resolution import identity_clause

        rows = (
            session.query(FlowObservationRecord)
            .filter(identity_clause(session, FlowObservationRecord))
            .filter(FlowObservationRecord.point_id.in_(points))
            .filter(FlowObservationRecord.period_start_utc >= history_start)
            .filter(FlowObservationRecord.period_start_utc < end)
            .all()
        )
        # One operator's report per point and gas day (OPERATOR_SELECTION_RULE): the other
        # side of an interconnection publishes the same flow, so both would be a duplicate.
        # Only rows of a source the caller may read enter the choice.
        chosen = select_operator_rows(row for row in rows if definition_of(row) is not None)
        for row in all_versions(session, chosen):
            if not published_after_close(row):
                continue  # a partial-day snapshot (CLOSED_DAY_RULE), not the day's flow
            definition = definition_of(row)
            received = value_received_at(row)
            direction = str(row.direction or "").lower()
            if ("mcm_d", row.point_id, direction) in wanted:
                # A published volume only: native ENTSOG rows publish energy and leave the
                # volume NULL, which is a missing value, not zero; read ``gwh_d`` for them.
                add(
                    f"flow.mcm_d.{row.point_id}.{direction}",
                    f"ent:point:{row.point_id}",
                    row.period_start_utc,
                    received,
                    received,
                    row.flow_mcm_d,
                    "mcm/d",
                    row,
                    definition,
                )
            if ("gwh_d", row.point_id, direction) in wanted:
                energy, from_volume = row_energy_gwh(row)
                add(
                    f"flow.gwh_d.{row.point_id}.{direction}",
                    f"ent:point:{row.point_id}",
                    row.period_start_utc,
                    received,
                    received,
                    None if from_volume else energy,  # energy as published, no assumed GCV
                    "GWh/d",
                    row,
                    definition,
                )
    return records, sources


def _option_evidence(
    session,
    needed: set[str],
    source_by_system: dict,
    *,
    history_start,
    end,
    requested_entity_ids: set[str],
) -> tuple[list[DatasetEvidenceRecord], set[str]]:
    """Evidence for ``options.<metric>.<hub>.M<n>`` series (gas option settlements).

    Metrics: ``atm_iv`` (%), ``rr25`` and ``bf25`` (volatility points) and ``pc_oi_ratio``,
    of the hub's ``n``-th unexpired monthly option contract on each trade date
    (``application.option_surface``). Only rows of sources the caller is authorised for enter
    the per-contract source precedence (exchange > licensed vendor > simulated), so an
    unentitled exchange file never silently gives way to the simulator either: the caller
    sees what it may see. A value is observed at the settlement (18:00 UTC on the trade date)
    and available from the receipt of the file, so it is approximate rather than certified;
    simulated rows enter as ``SIMULATED``.
    """

    from eurogas_nexus.application.option_surface import (
        OPTION_SERIES_METRICS,
        OptionHistoryTooLarge,
        option_rows,
        summaries_by_day,
    )

    wanted: set[tuple[str, str, str]] = set()
    for series_id in needed:
        parts = tuple(series_id.split("."))
        if len(parts) == 4 and parts[0] == "options" and parts[1] in OPTION_SERIES_METRICS:
            wanted.add((parts[1], parts[2].upper(), parts[3].upper()))
    if not wanted:
        return [], set()
    systems = {definition.provider for definition in source_by_system.values()}
    first = history_start.date() if hasattr(history_start, "date") else history_start
    last = end.date() if hasattr(end, "date") else end
    try:
        rows = option_rows(
            session,
            hubs={hub for _, hub, _ in wanted},
            first=first,
            last=last,
            source_systems=systems,
        )
    except OptionHistoryTooLarge as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": exc.code, "message": str(exc)},
        ) from exc
    records: list[DatasetEvidenceRecord] = []
    sources: set[str] = set()
    for (hub, trade_day), summaries in summaries_by_day(rows).items():
        entity_id = canonical_entity_id_for_hub(hub)
        if requested_entity_ids and entity_id not in requested_entity_ids:
            continue
        for summary in summaries:
            tenor = summary.get("tenor")
            definition = source_by_system.get(str(summary["source_system"]).casefold())
            if tenor is None or definition is None:
                continue
            observed = datetime(trade_day.year, trade_day.month, trade_day.day, 18, tzinfo=UTC)
            if not history_start <= observed < end:
                continue
            received = summary["ingested_at_utc"]
            if received is not None and received.tzinfo is None:
                received = received.replace(tzinfo=UTC)
            for metric, (key, unit) in OPTION_SERIES_METRICS.items():
                value = summary["metrics"].get(key)
                if (metric, hub, tenor) not in wanted or value is None:
                    continue
                records.append(
                    DatasetEvidenceRecord(
                        record_id=(
                            f"optm:{summary['source_system']}:{hub}:{tenor}:{metric}:"
                            f"{trade_day.isoformat()}"
                        ),
                        series_id=f"options.{metric}.{hub}.{tenor}",
                        entity_id=entity_id,
                        observed_at=observed,
                        available_at=received,
                        ingested_at=received,
                        value=float(value),
                        unit=unit,
                        observation_kind=(
                            ObservationKind.SIMULATED
                            if summary["simulated"]
                            else ObservationKind.ACTUAL
                        ),
                        temporal_integrity=TemporalIntegrityState.TEMPORAL_APPROXIMATE,
                        source_reference=summary["source_reference"],
                        export_policy=row_export_policy(definition),
                    )
                )
                sources.add(definition.source_id)
    return records, sources


def canonical_entity_id_for_hub(hub: str) -> str:
    """The canonical market-hub entity id (the same one market price series use)."""

    from eurogas_nexus.domain.research.ontology import CanonicalEntityType, canonical_entity_id

    return canonical_entity_id(CanonicalEntityType.MARKET_HUB, hub)
