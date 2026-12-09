"""Runtime DB and service status route 鈥?/api/runtime/db."""

from datetime import datetime

from fastapi import APIRouter, Request

from eurogas_nexus.release.versioning import display_version

router = APIRouter(tags=["runtime"])


@router.get("/api/runtime/db")
def runtime_db_status(request: Request) -> dict:
    """Read-only runtime DB status with research metadata."""
    from eurogas_nexus.db.registry import list_required_tables
    from eurogas_nexus.db.session import redact_database_url, resolve_database_url

    url = resolve_database_url()
    report = {
        "database_url_present": url is not None,
        "redacted_database_url": redact_database_url(url),
        "connectivity": {"ok": False, "error": None},
        "alembic_revision": None,
        "required_tables": list(list_required_tables()),
        "missing_tables": list(list_required_tables()),
        "warnings": [],
    }

    if url is None:
        report["connectivity"]["error"] = "No database URL configured."
        report["warnings"].append(
            "Set RUNTIME_STORE_DATABASE_URL, DATABASE_URL, or EUROGAS_NEXUS_DB_DSN."
        )
    else:
        try:
            from sqlalchemy import inspect, text

            from eurogas_nexus.db.session import get_session_factory

            # One pooled connection (the API's own pool), not three new engines a call: every
            # workspace load reads this, and under ingestion load opening fresh connections
            # failed and the page said "Data store not connected" while it was not.
            with get_session_factory()() as session:
                session.execute(text("SELECT 1")).scalar_one()
                report["connectivity"] = {"ok": True, "error": None}
                try:
                    revision = session.execute(
                        text("SELECT version_num FROM alembic_version LIMIT 1")
                    ).scalar_one_or_none()
                    report["alembic_revision"] = str(revision) if revision else None
                except Exception:  # noqa: BLE001 - no version table: no revision
                    session.rollback()
                present = set(inspect(session.connection()).get_table_names())
                missing = [table for table in list_required_tables() if table not in present]
                report["missing_tables"] = missing
                if missing:
                    report["warnings"].append(f"Missing tables: {', '.join(missing)}")
        except Exception as exc:
            from eurogas_nexus.db.health import _safe_error_message

            report["connectivity"] = {
                "ok": False,
                "error": _safe_error_message(exc, url, redact_database_url(url)),
            }
            report["warnings"].append("DB connectivity check failed.")

    return {
        "data": report,
        "meta": {
            "research_only": True,
            "human_review_required": True,
            "source_references": [
                "runtime-postgresql" if report["connectivity"]["ok"] else "runtime-unavailable"
            ],
            "warnings": report["warnings"],
        },
    }


#: Basemaps a deployment may run (clients/web/src/app/mapTileProviders.ts): OpenStreetMap through
#: OpenFreeMap everywhere, the bundled outline in a mainland China installation.
MAP_PROVIDERS = {"openfreemap", "outline"}


def deployment_profile(environ: dict[str, str] | None = None) -> dict[str, str]:
    """The installation's region and its basemap.

    The map has one basemap: OpenStreetMap data through OpenFreeMap's vector styles (ODbL,
    free for commercial use with attribution, no key). Maps published in mainland China must
    come from an approved provider, so a China installation draws the bundled ``outline``
    (Natural Earth land served by the application, no borders). The client also falls back to
    the outline by itself when OpenFreeMap cannot be reached (offline, an office proxy).
    ``EUROGAS_NEXUS_MAP_DEFAULT_PROVIDER=outline`` forces the outline (an air-gapped site).
    """

    import os

    env = os.environ if environ is None else environ
    region = str(env.get("EUROGAS_NEXUS_DEPLOYMENT_REGION") or "global").strip().lower()
    chosen = str(env.get("EUROGAS_NEXUS_MAP_DEFAULT_PROVIDER") or "").strip().lower()
    if chosen not in MAP_PROVIDERS:
        chosen = "outline" if region == "china" else "openfreemap"
    return {"region": region, "map_default_provider": chosen}


@router.get("/api/runtime/release")
def runtime_release_metadata(request: Request) -> dict:
    """Release identity and compatibility metadata (safe, no secrets).

    Application version, channel, and commit are separate fields by design.
    Clients use this contract to decide client/server compatibility without
    parsing installer filenames.
    """

    from eurogas_nexus.core.config import Settings, demo_marks_allowed
    from eurogas_nexus.release.constants import (
        API_CONTRACT_VERSION,
        DB_SCHEMA_REVISION,
        MINIMUM_SUPPORTED_CLIENT_VERSION,
        MINIMUM_SUPPORTED_SERVER_VERSION,
        SOLVER_VERSION,
    )

    settings = getattr(request.app.state, "settings", Settings())
    return {
        "data": {
            "application_version": settings.app_version,
            "display_version": display_version(settings.app_version),
            "release_channel": settings.release_channel,
            "git_sha": settings.build_git_sha,
            "git_ref": settings.build_git_ref,
            "build_run_id": settings.build_run_id,
            "build_timestamp": settings.build_timestamp,
            "api_contract_version": API_CONTRACT_VERSION,
            "database_schema_revision": DB_SCHEMA_REVISION,
            "minimum_supported_client": MINIMUM_SUPPORTED_CLIENT_VERSION,
            "minimum_supported_server": MINIMUM_SUPPORTED_SERVER_VERSION,
            "solver_version": SOLVER_VERSION,
            "deployment": deployment_profile(),
            # True only in a demo run with simulated demo marks; the client then labels every
            # screen, since such prices must never be read as market prices.
            "demo_marks": demo_marks_allowed(),
        },
        "meta": {
            "research_only": False,
            "human_review_required": False,
            "source_references": ["build-metadata"],
            "warnings": [],
        },
    }


@router.get("/api/runtime/dependencies")
def runtime_dependencies(request: Request) -> dict:
    """Return the dependency/failure matrix snapshot (safe, no secrets)."""

    from datetime import UTC, datetime

    from eurogas_nexus.db.registry import list_missing_required_tables
    from eurogas_nexus.db.session import get_engine, resolve_database_url
    from eurogas_nexus.security.oidc import oidc_configured

    now = datetime.now(UTC)
    database_url = resolve_database_url()
    db = {
        "state": "UNAVAILABLE",
        "detail": "Runtime PostgreSQL is not configured.",
        "detail_code": "database_not_configured",
    }
    if database_url:
        engine = None
        try:
            engine = get_engine(database_url, one_off=True)
            missing = list(list_missing_required_tables(engine))
            db = {
                "state": "AVAILABLE" if not missing else "DEGRADED",
                "detail": "schema incomplete" if missing else "schema ok",
                "detail_code": "schema_incomplete" if missing else "schema_ok",
                "missing_tables": sorted(missing),
                "checked_at_utc": now.isoformat(),
            }
        except Exception as exc:
            db = {
                "state": "UNAVAILABLE",
                "detail": exc.__class__.__name__,
                "detail_code": "database_error",
                "checked_at_utc": now.isoformat(),
            }
        finally:
            if engine is not None:
                engine.dispose()

    schedulers = {"dataops": {"state": "UNKNOWN"}}
    if database_url:
        try:
            from eurogas_nexus.db.models import DataOperationsHeartbeatRecord
            from eurogas_nexus.db.session import get_session_factory

            with get_session_factory()() as session:
                dataops = session.get(DataOperationsHeartbeatRecord, "primary")
                schedulers["dataops"] = _heartbeat_state(
                    dataops.last_heartbeat_at_utc if dataops else None, now
                )
                # What the running scheduler last reported, so the Runtime page shows the
                # scheduler's own count instead of guessing it from source rows (a store no
                # scheduler ever scanned has none, which read as "0/42 scheduled").
                from eurogas_nexus.domain.dataops.registry import source_definitions

                schedulers["dataops"]["registered_sources"] = len(source_definitions())
                if dataops is not None:
                    schedulers["dataops"]["sources_scheduled"] = int(dataops.sources_scheduled)
                    if dataops.last_scan_at_utc is not None:
                        from eurogas_nexus.domain.dataops.contracts import as_utc

                        schedulers["dataops"]["last_scan_at_utc"] = as_utc(
                            dataops.last_scan_at_utc
                        ).isoformat()
        except Exception:
            pass

    return {
        "data": {
            "generated_at_utc": now.isoformat(),
            "database": db,
            "schedulers": schedulers,
            "oidc": {
                "configured": oidc_configured(),
                "state": "AVAILABLE" if oidc_configured() else "NOT_REQUIRED",
            },
            "llm": {
                "state": "GATED",
                "detail": "external provider calls are profile-gated",
                "detail_code": "provider_calls_gated",
            },
            "streaming": {
                "state": "AVAILABLE",
                "detail": "SSE is advisory; PostgreSQL/API remain canonical",
                "detail_code": "stream_advisory",
            },
        },
        "meta": {
            "research_only": True,
            "human_review_required": False,
            "source_references": ["runtime-postgresql", "scheduler-heartbeats"],
            "warnings": [],
        },
    }


def _heartbeat_state(last: datetime | None, now: datetime) -> dict:
    if last is None:
        return {
            "state": "UNKNOWN",
            "detail": "no heartbeat recorded",
            "detail_code": "no_heartbeat",
        }
    from eurogas_nexus.domain.dataops.contracts import as_utc

    age_seconds = max(0.0, (now - as_utc(last)).total_seconds())
    if age_seconds <= 180:
        state = "AVAILABLE"
    elif age_seconds <= 900:
        state = "DEGRADED"
    else:
        state = "UNAVAILABLE"
    return {
        "state": state,
        "last_heartbeat_at_utc": as_utc(last).isoformat(),
        "age_seconds": round(age_seconds, 1),
        "detail_code": "heartbeat_age",
    }


@router.get("/api/runtime/pipeline-health")
def pipeline_health_status(request: Request) -> dict:
    """Read-only pipeline health aggregation (freshness/errors/open alerts)."""

    from sqlalchemy.exc import SQLAlchemyError

    from eurogas_nexus.application.pipeline_health import (
        empty_pipeline_health,
        pipeline_health,
    )
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url

    warnings: list[str] = []
    if resolve_database_url() is None:
        data = empty_pipeline_health()
        warnings.append("RUNTIME_DB_NOT_CONFIGURED")
    else:
        try:
            with get_session_factory()() as session:
                data = pipeline_health(session)
        except SQLAlchemyError:
            data = empty_pipeline_health()
            warnings.append("RUNTIME_POSTGRESQL_UNAVAILABLE")

    return {
        "data": data,
        "meta": {
            "research_only": True,
            "human_review_required": False,
            "source_references": ["runtime-postgresql"],
            "warnings": warnings,
        },
    }
