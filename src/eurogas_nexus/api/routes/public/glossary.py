"""Read-only /api/glossary routes for English and Mandarin terms."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

from eurogas_nexus.api.errors import ApiError
from eurogas_nexus.domain.analysis import build_glossary_context
from eurogas_nexus.domain.glossary import GlossaryTerm, baseline_glossary_terms

router = APIRouter(tags=["glossary"])


@router.get("/api/glossary")
def list_terms(
    request: Request,
    lang: str = Query("en", pattern="^(en|zh|zh-CN)$"),
    category: str | None = Query(None),
    q: str | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
) -> dict:
    """List glossary terms, optionally filtered by category and query.

    列出术语表（可按分类/关键词过滤并限制条数）；数据源为运行时 DB
    或基线回退（见 _load_terms）。

    Args:
        request: Incoming FastAPI request (unused except wiring).
        lang: Output language (``en``/``zh``/``zh-CN``).
        category: Category filter, or None.
        q: Free-text filter, or None.
        limit: Max results (1-1000).

    Returns:
        Enveloped list of localized term payloads.
    """

    terms, source, warnings = _load_terms()
    filtered = _filter_terms(terms, category=category, query=q)
    return _env(
        [term.localized(lang) for term in filtered[:limit]],
        source=source,
        warnings=warnings,
    )


@router.get("/api/glossary/{term}")
def get_term(
    term: str,
    request: Request,
    lang: str = Query("en", pattern="^(en|zh|zh-CN)$"),
) -> dict:
    """Return one glossary term by name, id, or alias.

    按术语名/term_id/别名精确匹配返回单条术语（大小写不敏感）。

    Args:
        term: Term, term_id, or alias.
        request: Incoming FastAPI request (unused except wiring).
        lang: Output language.

    Returns:
        Enveloped localized term payload.

    Raises:
        HTTPException: 404 when no term matches.
    """

    terms, source, warnings = _load_terms()
    normalized = term.strip().lower()
    for item in terms:
        candidates = {
            item.term.lower(),
            item.term_id.lower(),
            *(alias.lower() for alias in item.aliases),
        }
        if normalized in candidates:
            return _env(item.localized(lang), source=source, warnings=warnings)
    raise ApiError(
        404,
        "glossary_term_not_found",
        f"Term '{term}' not found.",
        params={"term": term},
    )


@router.get("/api/glossary/{term}/context")
def get_term_context(
    term: str,
    request: Request,
    lang: str = Query("en", pattern="^(en|zh|zh-CN)$"),
    duration_start_utc: Annotated[datetime | None, Query()] = None,
    duration_end_utc: Annotated[datetime | None, Query()] = None,
) -> dict:
    """Return operational context for a glossary term when known."""

    from eurogas_nexus.api.routes.public.analysis import _load_snapshot

    snapshot = _load_snapshot(
        duration_start_utc=duration_start_utc,
        duration_end_utc=duration_end_utc,
    )
    context = build_glossary_context(
        term,
        snapshot,
        duration_start_utc=duration_start_utc,
        duration_end_utc=duration_end_utc,
        lang=lang,
    )
    return _env(
        context.model_dump(mode="json"),
        source=snapshot.source,
        warnings=context.warnings,
    )


def _filter_terms(
    terms: list[GlossaryTerm],
    *,
    category: str | None,
    query: str | None,
) -> list[GlossaryTerm]:
    filtered = terms
    if category:
        category_key = category.strip().lower()
        filtered = [term for term in filtered if term.category.lower() == category_key]
    if query:
        query_key = query.strip().lower()
        filtered = [
            term
            for term in filtered
            if query_key in term.term.lower()
            or query_key in term.definition_en.lower()
            or query_key in term.definition_zh_cn.lower()
            or any(query_key in alias.lower() for alias in term.aliases)
        ]
    return sorted(filtered, key=lambda item: (item.category, item.term.lower()))


def _load_terms() -> tuple[list[GlossaryTerm], str, list[str]]:
    if not _db_is_configured():
        return (
            baseline_glossary_terms() + _benchmark_terms(None),
            "baseline-glossary",
            ["No runtime DB configured; using built-in bilingual glossary baseline."],
        )

    sqlalchemy_error = _sqlalchemy_error_type()
    try:
        from eurogas_nexus.db.models import GlossaryTermRecord
        from eurogas_nexus.db.session import get_session_factory

        with get_session_factory()() as session:
            rows = (
                session.query(GlossaryTermRecord)
                .filter(GlossaryTermRecord.active.is_(True))
                .order_by(GlossaryTermRecord.category, GlossaryTermRecord.term)
            )
            terms = [
                GlossaryTerm(
                    term_id=row.term_id,
                    term=row.term,
                    category=row.category,
                    definition_en=row.definition_en,
                    definition_zh_cn=row.definition_zh_cn,
                    aliases=row.aliases,
                    related_terms=row.related_terms,
                    source_refs=row.source_refs,
                )
                for row in rows.all()
            ]
            # Each benchmark's methodology in force today (category "benchmark"): the shipped
            # baseline and the versions the desk recorded (application/benchmark_methodology).
            benchmarks = _benchmark_terms(session)
        if terms:
            # The shipped glossary is the baseline; the firm's own rows add to it and
            # override a shipped term with the same id, so new shipped terms always appear.
            merged = {term.term_id: term for term in baseline_glossary_terms()}
            merged.update({term.term_id: term for term in terms})
            merged.update({term.term_id: term for term in benchmarks})
            return list(merged.values()), "runtime-postgresql+baseline", []
        return (
            baseline_glossary_terms() + benchmarks,
            "baseline-glossary",
            ["Runtime DB has no active glossary terms; using built-in bilingual baseline."],
        )
    except sqlalchemy_error as exc:
        raise _db_unavailable(exc) from exc


def _benchmark_terms(session) -> list[GlossaryTerm]:
    """Each benchmark's methodology in force on today's gas day, as a glossary term."""

    from datetime import UTC, date

    from eurogas_nexus.application.benchmark_methodology import glossary_terms
    from eurogas_nexus.domain.market.gas_day import gas_day_label

    today = date.fromisoformat(gas_day_label(datetime.now(UTC)))
    return glossary_terms(session, today=today)


def _db_is_configured() -> bool:
    from eurogas_nexus.db.session import resolve_database_url

    return resolve_database_url() is not None


def _sqlalchemy_error_type() -> type[Exception]:
    from sqlalchemy.exc import SQLAlchemyError

    return SQLAlchemyError


def _db_unavailable(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={
            "code": "runtime_db_unavailable",
            "message": "Runtime database is configured but unavailable for glossary reads.",
            "error_class": exc.__class__.__name__,
        },
    )


def _env(data: object, *, source: str, warnings: list[str] | None = None) -> dict:
    return {
        "data": data,
        "meta": {
            "research_only": True,
            "human_review_required": True,
            "source_references": [source],
            "warnings": list(dict.fromkeys(warnings or [])),
        },
    }
