"""DB-first /api/contracts routes for capacity and route context."""

from fastapi import APIRouter, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool

router = APIRouter(tags=["contracts"])


@router.get("/api/contracts/capacity")
def list_capacity_contracts(request: Request) -> dict:
    """List capacity profile contracts from the runtime DB.

    返回容量档案契约列表（按生效时间倒序）；DB 未配置或不可用时
    降级为空数据并告警，绝不返回编造的容量。

    Args:
        request: Incoming FastAPI request (envelope context).

    Returns:
        Enveloped capacity rows with ``runtime-postgresql`` source tag,
        or an empty enveloped response with a warning.

    Raises:
        HTTPException: 503 ``runtime_db_unavailable`` when the DB is
            configured but the read fails.
    """

    if not _db_is_configured():
        return _env(
            [],
            request,
            source="runtime-db-not-configured",
            warnings=["Runtime DB is required for capacity profile context."],
        )

    sqlalchemy_error = _sqlalchemy_error_type()
    try:
        from eurogas_nexus.db.models import CapacityProfileRecord
        from eurogas_nexus.db.session import get_session_factory

        with get_session_factory()() as session:
            rows = (
                session.query(CapacityProfileRecord)
                .order_by(CapacityProfileRecord.valid_from_utc.desc())
                .all()
            )
            data = [
                {
                    "contract_id": row.contract_id,
                    "route_name": row.point_name,
                    "from_node_id": row.point_name,
                    "to_node_id": row.point_name,
                    "capacity_boe_d": row.capacity_mwh_per_day,
                    "unit": "MWh/d",
                    "start_utc": row.valid_from_utc.isoformat(),
                    "end_utc": row.valid_to_utc.isoformat(),
                    "status": row.firmness,
                    "source_reference": row.source_reference,
                }
                for row in rows
            ]
            warnings = [] if data else ["No capacity profiles are stored in the runtime DB."]
            return _env(data, request, source="runtime-postgresql", warnings=warnings)
    except sqlalchemy_error as exc:
        raise _db_unavailable(exc) from exc


@router.get("/api/contracts/routes")
def list_route_eligibility(request: Request) -> dict:
    """List route eligibility context (no generated routes are returned).

    返回路线资格上下文：路由发现必须由源拓扑/TSO 准入/容量/费率推导，
    本端点不生成路线，未配置 DB 时降级为空并告警。

    Args:
        request: Incoming FastAPI request (envelope context).

    Returns:
        Enveloped empty list with a derivation warning.
    """

    if not _db_is_configured():
        return _env(
            [],
            request,
            source="runtime-db-not-configured",
            warnings=["Runtime DB is required for route eligibility context."],
        )

    return _env(
        [],
        request,
        source="runtime-postgresql",
        warnings=[
            "Route discovery must be derived from source topology, TSO access, "
            "capacity profiles, and tariff rows; no generated routes are returned."
        ],
    )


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
            "message": "Runtime database is configured but unavailable for contract reads.",
            "error_class": exc.__class__.__name__,
        },
    )


def _env(
    data: object,
    _request: Request,
    *,
    source: str,
    warnings: list[str] | None = None,
) -> dict:
    return {
        "data": data,
        "meta": {
            "research_only": True,
            "human_review_required": True,
            "source_references": [source],
            "warnings": warnings or [],
        },
    }


@router.get("/api/contracts/delivery-performance")
def get_delivery_performance(
    request: Request,
    days: int = Query(90, ge=7, le=730),
    contract_id: str | None = Query(None, max_length=128, pattern=r"^[A-Za-z0-9._-]+$"),
    format: str = Query("json", pattern="^(json|csv|xlsx|pdf)$"),
):
    """Bilateral supply delivered against nominations and DCQ, per contract.

    双边供应合同的实际交付：分配量对比提名量与日合同量，偏差、波动与摇摆使用。

    One summary row per stored upstream contract with delivery records in the window:
    deviation from nominations (short and long days beyond the nomination tolerance, the
    imbalance volume), delivery volatility and the 7-day trend against DCQ, and days outside
    the contract's swing. With ``contract_id`` the response adds that contract's daily
    series. Contracts follow portfolio isolation.
    """

    from datetime import UTC, datetime, timedelta

    from eurogas_nexus.domain.risk.delivery import (
        DeliveryDay,
        DeliveryTerms,
        daily_series,
        delivery_performance,
    )

    if not _db_is_configured():
        return _env(
            {"rows": []},
            request,
            source="runtime-db-not-configured",
            warnings=["RUNTIME_DB_NOT_CONFIGURED"],
        )
    since = datetime.now(UTC).date() - timedelta(days=days)
    sqlalchemy_error = _sqlalchemy_error_type()
    try:
        from eurogas_nexus.db.models import (
            ContractDeliveryRecord,
            UpstreamResourceContractRecord,
        )
        from eurogas_nexus.db.session import get_session_factory
        from eurogas_nexus.security.portfolio_scope import restrict

        with get_session_factory()() as session:
            query = restrict(
                session.query(UpstreamResourceContractRecord),
                UpstreamResourceContractRecord,
                session,
            )
            if contract_id:
                query = query.filter(UpstreamResourceContractRecord.contract_id == contract_id)
            contracts = {row.contract_id: row for row in query.all()}
            records = (
                session.query(ContractDeliveryRecord)
                .filter(ContractDeliveryRecord.contract_id.in_(list(contracts) or [""]))
                .filter(ContractDeliveryRecord.gas_day >= since)
                .all()
                if contracts
                else []
            )
            # ONT-02: hubs through the one resolver, with the deployment's point mappings.
            from eurogas_nexus.application.identity_resolution import load_resolver

            identity = load_resolver(session)
    except sqlalchemy_error as exc:
        raise _db_unavailable(exc) from exc
    by_contract: dict[str, list] = {}
    tso: dict[str, str] = {}
    for record in records:
        by_contract.setdefault(record.contract_id, []).append(
            DeliveryDay(record.gas_day, record.nominated_mwh, record.allocated_mwh)
        )
        if record.tso:
            tso[record.contract_id] = record.tso
    rows, series = [], []
    for key in sorted(by_contract):
        contract = contracts[key]
        terms = DeliveryTerms(
            contract_id=key,
            contract_name=contract.contract_name,
            hub=identity.hub(contract.delivery_point_name).hub or "",
            dcq_mwh=float(contract.delivery_quantity_mwh_per_day),
            nomination_tolerance_pct=float(contract.nomination_tolerance_pct or 0.0),
            delivery_tolerance_pct=float(contract.delivery_tolerance_pct or 0.0),
            tso=tso.get(key, ""),
        )
        rows.append(delivery_performance(terms, by_contract[key]))
        if contract_id:
            series = daily_series(terms, by_contract[key])
    warnings = (
        []
        if rows
        else [
            "No nominations or allocations are loaded for this window; load them with "
            "scripts/ops/import_contract_deliveries.py."
        ]
    )
    if format != "json":
        from eurogas_nexus.api.csv_export import report_response

        return report_response(
            series if contract_id else rows,
            report=f"delivery-{contract_id}" if contract_id else "delivery-performance",
            format=format,
            title=f"Deliveries {contract_id}" if contract_id else "Delivery performance",
            about=[("Window", f"last {days} gas days")],
        )
    return _env(
        {"rows": rows, "series": series, "days": days},
        request,
        source="runtime-postgresql",
        warnings=warnings,
    )


@router.get("/api/contracts/{contract_id}/price")
def get_contract_price(
    contract_id: str,
    request: Request,
    month: str = Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
) -> dict:
    """One contract's price for a delivery month, from its own formula and the held indices.

    The formula in words, the price in the contract's own unit, each index input with its
    class, source and averaging window, and the indices not held (named, never guessed). A
    future window reads the forward curve's mark as an estimate, labelled as one. A contract
    outside the caller's books is 404. Decision support: nothing is settled or invoiced.
    """

    if not _db_is_configured():
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    sqlalchemy_error = _sqlalchemy_error_type()
    try:
        from eurogas_nexus.application.caller import caller_of
        from eurogas_nexus.application.contract_pricing import contract_price
        from eurogas_nexus.db.models import UpstreamResourceContractRecord
        from eurogas_nexus.db.session import get_session_factory
        from eurogas_nexus.security.portfolio_scope import restrict

        with get_session_factory()() as session:
            record = (
                restrict(
                    session.query(UpstreamResourceContractRecord),
                    UpstreamResourceContractRecord,
                    session,
                )
                .filter(UpstreamResourceContractRecord.contract_id == contract_id)
                .one_or_none()
            )
            if record is None:
                raise HTTPException(status_code=404, detail={"code": "contract_not_found"})
            data = contract_price(session, caller_of(request), record, month)
            return _env(data, request, source="runtime-postgresql")
    except sqlalchemy_error as exc:
        raise _db_unavailable(exc) from exc


def _read_contract_pdf(content: bytes, file_name: str, actor: str | None):
    """Read the PDF and audit the upload by its digest (blocking: run in the thread pool)."""

    import hashlib

    from eurogas_nexus.application.contract_intake import IntakeError, intake_pdf

    try:
        result = intake_pdf(content, file_name=file_name)
    except IntakeError as exc:
        raise HTTPException(
            status_code=422, detail={"code": "pdf_unreadable", "message": str(exc)}
        ) from exc
    digest = hashlib.sha256(content).hexdigest()
    if _db_is_configured():
        try:
            from eurogas_nexus.db.repositories.audit import record_audit_event
            from eurogas_nexus.db.session import get_session_factory

            with get_session_factory()() as session:
                record_audit_event(
                    session,
                    event_type="contract.intake",
                    principal=actor or "api",
                    action="contract.intake.read",
                    resource=f"pdf:{digest[:16]}",
                    outcome="extracted",
                    severity="info",
                    detail=f"sha256={digest} pages={result.pages} terms={len(result.terms)}",
                )
                session.commit()
        except _sqlalchemy_error_type() as exc:
            raise _db_unavailable(exc) from exc
    payload = result.as_dict()
    payload["sha256"] = digest
    return result, payload


@router.post("/api/contracts/intake")
async def post_contract_intake(
    request: Request,
    file_name: str = Query("contract.pdf", max_length=200),
) -> dict:
    """Read a contract or confirmation PDF into a draft for review (nothing is stored).

    合同 PDF 导入：提取文本（扫描件在服务器装有 Tesseract 时做 OCR），识别合同条款并给出
    页码与原文证据；只返回草稿，由人工核对后经受治理的合同写入保存。

    The body is the PDF itself (``Content-Type: application/pdf``). The response holds the
    draft ``record`` the contract workbench loads, every recognised term with its page and
    the words it came from, and warnings for scans, conversions and terms not found. The
    upload is audited by its SHA-256 only; the document is not kept.
    """

    from eurogas_nexus.application.contract_intake import MAX_PDF_BYTES

    raw_length = request.headers.get("content-length")
    if raw_length is None or not raw_length.strip():
        declared = 0
    else:
        try:
            declared = int(raw_length)
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "invalid_content_length",
                    "message": "Content-Length header must be a non-negative integer.",
                },
            ) from exc
    if declared < 0:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "invalid_content_length",
                "message": "Content-Length header must be a non-negative integer.",
            },
        )
    if declared > MAX_PDF_BYTES:
        raise HTTPException(status_code=413, detail={"code": "pdf_too_large"})
    # A chunked body has no Content-Length: the limit is applied while reading (M7).
    from eurogas_nexus.security.rate_limit import read_body_limited

    try:
        content = await read_body_limited(request, MAX_PDF_BYTES)
    except HTTPException as exc:
        raise HTTPException(status_code=413, detail={"code": "pdf_too_large"}) from exc
    actor = getattr(getattr(request.state, "identity", None), "principal_id", None)
    # Parsing (and OCR) and the audit write block: the thread pool, not the event loop.
    result, payload = await run_in_threadpool(_read_contract_pdf, content, file_name, actor)
    return _env(payload, request, source="contract-intake", warnings=result.warnings)
