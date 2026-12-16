"""Read-only portfolio, screen-order, and PnL observation routes.

The loading and shaping code lives in
``eurogas_nexus.application.projections.portfolio_reads`` so the Wave 5
PortfolioSnapshot projection composes exactly these reads instead of
re-implementing them. This module keeps the HTTP concerns: the runtime-database
guard, the ``503 runtime_db_unavailable`` translation and the response envelope.
Every response field of every endpoint below is unchanged.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from eurogas_nexus.api.positions import (  # noqa: F401 - re-exported for older importers
    HUB_CURRENCY,
    books_by_id,
    fx_by_hub_for,
    hub_from_text,
    ladder_inputs,
    rollup,
)
from eurogas_nexus.api.routes.public.portfolio_common import (
    db_is_configured as _db_is_configured,
)
from eurogas_nexus.api.routes.public.portfolio_common import (
    db_unavailable as _db_unavailable,
)
from eurogas_nexus.api.routes.public.portfolio_common import env as _env
from eurogas_nexus.api.routes.public.portfolio_common import identity_id as _identity_id
from eurogas_nexus.api.routes.public.portfolio_common import (
    load_pnl_snapshots as _load_pnl_snapshots,
)
from eurogas_nexus.api.routes.public.portfolio_common import (
    load_screen_orders as _load_screen_orders,
)
from eurogas_nexus.api.routes.public.portfolio_common import (
    sqlalchemy_error_type as _sqlalchemy_error_type,
)
from eurogas_nexus.application.warm_views import ViewSpec, not_json, warm_view
from eurogas_nexus.domain.market_positioning import (
    summarize_portfolio,
)
from eurogas_nexus.domain.ontology.markets import quote_currency

router = APIRouter(tags=["portfolio"])


@router.get("/api/portfolio/screen-orders")
def list_screen_orders(
    request: Request,
    provider_id: str | None = Query(None),
    venue: str | None = Query(None),
    status: str | None = Query(None),
) -> dict:
    """List imported read-only external screen order observations."""

    orders, source, warnings = _load_screen_orders(_identity_id(request))
    if provider_id:
        orders = [order for order in orders if order.provider_id == provider_id]
    if venue:
        venue_key = venue.casefold()
        orders = [order for order in orders if order.venue.casefold() == venue_key]
    if status:
        status_key = status.casefold()
        orders = [order for order in orders if order.status.casefold() == status_key]
    return _env([order.model_dump(mode="json") for order in orders], request, source, warnings)


@router.get("/api/portfolio/pnl-snapshots")
def list_pnl_snapshots(
    request: Request,
    portfolio_id: str | None = Query(None),
    resource_id: str | None = Query(None),
    strategy_id: str | None = Query(None),
    format: str = Query("json", pattern="^(json|csv|xlsx|pdf)$"),
):
    """List indicative PnL snapshots for portfolio/resource/strategy context.

    ``format`` csv, xlsx or pdf returns the same snapshots as a download.
    """

    snapshots, source, warnings = _load_pnl_snapshots(_identity_id(request))
    if portfolio_id:
        snapshots = [snapshot for snapshot in snapshots if snapshot.portfolio_id == portfolio_id]
    if resource_id:
        snapshots = [snapshot for snapshot in snapshots if snapshot.resource_id == resource_id]
    if strategy_id:
        snapshots = [snapshot for snapshot in snapshots if snapshot.strategy_id == strategy_id]
    if format != "json":
        from eurogas_nexus.api.csv_export import report_response

        return report_response(
            [snapshot.model_dump(mode="json") for snapshot in snapshots],
            report="pnl-snapshots",
            format=format,
            title="P&L snapshots",
            about=[("Source", source), *[("Warning", item) for item in warnings[:20]]],
        )
    from eurogas_nexus.domain.risk.method_notes import method_note

    return _env(
        [
            {
                **snapshot.model_dump(mode="json"),
                "method": method_note(
                    "pnl_snapshot", inputs_as_of={"valuation": snapshot.valuation_time_utc}
                ),
            }
            for snapshot in snapshots
        ],
        request,
        source,
        warnings,
    )


@router.get("/api/portfolio/live-summary")
def get_live_summary(
    request: Request,
    portfolio_id: str | None = Query(None),
) -> dict:
    """Return a cockpit summary of latest imported order/PnL observations."""

    orders, order_source, order_warnings = _load_screen_orders(_identity_id(request))
    snapshots, pnl_source, pnl_warnings = _load_pnl_snapshots(_identity_id(request))
    if portfolio_id:
        snapshots = [snapshot for snapshot in snapshots if snapshot.portfolio_id == portfolio_id]
    # No snapshot evidence (unconfigured runtime, degraded read, empty table, or
    # a filter that matched nothing) is carried through as an explicit unknown:
    # summarize_portfolio returns None aggregates plus VALUATION_EVIDENCE_MISSING
    # and latest_valuation_time_utc=None. The route must not fill those in with 0,
    # which would present a missing measurement as a measured zero
    # (UX01-EXPOSURE-001, "never fabricate evidence").
    summary = summarize_portfolio(orders, snapshots)
    source = (
        "runtime-postgresql"
        if {order_source, pnl_source} == {"runtime-postgresql"}
        else "runtime-db-not-configured"
    )
    # The summary's own warnings (notably VALUATION_EVIDENCE_MISSING) are
    # domain facts about the returned data, so they are surfaced in the envelope
    # meta alongside the loader warnings instead of being dropped. This informs
    # consumers why the GBP totals are null; it never substitutes a number for
    # the missing evidence.
    from eurogas_nexus.domain.risk.method_notes import method_note

    data = summary.model_dump(mode="json")
    data["method"] = method_note(
        "live_summary_pnl", inputs_as_of={"valuation": summary.latest_valuation_time_utc}
    )
    return _env(
        data,
        request,
        source=source,
        warnings=[*order_warnings, *pnl_warnings, *summary.warnings],
    )


@router.get("/api/portfolio/position-ladder")
@warm_view(
    ViewSpec(
        "portfolio.position_ladder", max_age_seconds=60, shared_by_scope=True, follows_deals=True
    ),
    skip=not_json,
)
def get_position_ladder(
    request: Request,
    months: int = Query(12, ge=1, le=36),
    group_by: str = Query("hub", pattern="^(hub|firm|legal_entity|region|business|book)$"),
    reporting_currency: str | None = Query(None, pattern="^[A-Z]{3}$"),
    format: str = Query("json", pattern="^(json|csv|xlsx|pdf)$"),
    shock: list[str] = Query(
        default_factory=list,
        max_length=60,
        description="Tenor price shock, HUB:YYYY-MM:delta per MWh in the hub's currency (#53)",
    ),
):
    """Physical and financial positions by hub and delivery month, MtM and indicative VaR.

    按枢纽与交割月份汇总实物与金融头寸，附盯市价值与历史模拟 VaR（指示性）。

    Physical legs are the stored upstream contracts (daily contract quantity over their gas
    year, hub from the delivery point); financial legs are filled screen trades (buy long,
    sell short) spread over their delivery days. The firm's cargoes add their plan's send-out
    by gas day (physical) and the hedges recorded on them (financial), each row naming the
    cargoes in it (``cargoes``); a cargo a contract already holds is not counted twice.
    Each month's mark is the one price every screen reads for that hub and month (P-08,
    ``application/price_resolver``): the freshest in-date tick or settlement, else the firm's
    mark, else the monthly forward curve built from the latest entitled quotes (months,
    quarters, seasons, years) or, beyond it, the hub's latest daily close, and the warnings
    say so; ``resolved_price`` on each row names the kind, source, as-of and state. Legs in a
    currency other than the hub's mark are left unvalued. VaR is full-curve filtered historical
    simulation on each held month's own contract closes when every held month has a year of
    them, none is in delivery and their last common close is current (``var_method``
    ``fhs_full_curve_ewma``), else the flat-hub proxy (``hs_flat_hub``) with
    ``var_method_fallback`` naming why (``tenor_history_stale`` for a month in delivery).
    """

    from eurogas_nexus.application.projections.daily_closes import in_native_unit
    from eurogas_nexus.domain.portfolio.position_ladder import ladder_horizon, ladder_report

    # The module's clock (``datetime`` imported at the top), so a test can pin the day.
    today = datetime.now(UTC).date()
    # The one horizon (``ladder_horizon``) Today's book and the reports read too.
    horizon_start, horizon_end = ladder_horizon(today, months)
    if not _db_is_configured():
        return _env(
            {"rows": [], "warnings": ["RUNTIME_DB_NOT_CONFIGURED"]},
            request,
            source="runtime-db-not-configured",
            warnings=["RUNTIME_DB_NOT_CONFIGURED"],
        )
    inputs = ladder_inputs(request, today, horizon_start, horizon_end)
    legs, warnings = inputs.legs, inputs.warnings
    marks, mark_method = inputs.marks, inputs.mark_method
    books, closes, curve, eur_rates = inputs.books, inputs.closes, inputs.curve, inputs.eur_rates
    simulated_skipped = inputs.simulated_skipped
    if reporting_currency is None:
        # One currency across the positions: report in it; otherwise in EUR.
        held = {quote_currency(leg.hub) for leg in legs}
        reporting_currency = held.pop() if len(held) == 1 else "EUR"
    fx_by_hub, missing_fx = fx_by_hub_for({leg.hub for leg in legs}, reporting_currency, eur_rates)
    if missing_fx:
        warnings.append(
            f"No ECB rate to {reporting_currency} for {', '.join(sorted(missing_fx))}; "
            "positions in those currencies are not valued."
        )
    tenor_shocks = _parse_tenor_shocks(shock)
    # Quant review 2026-11-26: each month's value at the forward FX for its delivery month,
    # discounted to its payment date (``domain.portfolio.mtm_valuation``).
    valuation = inputs.valuation(reporting_currency, today)
    # Full-curve VaR (``domain/risk/curve_var``) on each held month's own contract history,
    # so a calendar spread gets a figure; the flat-hub method where that history is short,
    # named in ``var_method`` and ``var_method_fallback`` (review 2026-12-03, finding 4).
    report = ladder_report(
        legs,
        horizon_start=horizon_start,
        horizon_end=horizon_end,
        marks=marks,
        daily_closes_by_hub=closes,
        daily_closes_by_hub_tenor=inputs.tenor_closes,
        fx_by_hub=fx_by_hub,
        reporting_currency=reporting_currency,
        tenor_shocks=tenor_shocks or None,
        today=today,
        close_contracts_by_hub=inputs.close_contracts,
        valuation=valuation,
    )
    warnings += curve.warnings
    if simulated_skipped:
        warnings.append(
            "Simulated prices are not used for marks or VaR; connect or import licensed prices."
        )
    if report.var_method_fallback is not None:
        warnings.append(var_fallback_sentence(report.var_method_fallback))
    payload = report.as_dict()
    for row in payload["rows"]:
        key = (row["hub"], row["month"])
        row["mark"] = round(marks[key], 4) if key in marks else None
        row["mark_method"] = mark_method.get(key)
        # QA-03: a price carries its unit (marks are the hub's currency per MWh).
        row["mark_unit"] = f"{quote_currency(row['hub'])}/MWh"
        # The same mark as the desk quotes the hub (NBP in p/th, rule 17), for display; the
        # ladder values the book with the per-MWh ``mark``.
        if row["mark"] is not None:
            quoted, quoted_unit = in_native_unit(row["hub"], row["mark"], row["mark_unit"])
            row["mark_quote"], row["mark_quote_unit"] = round(quoted, 4), quoted_unit
        else:
            row["mark_quote"], row["mark_quote_unit"] = None, row["mark_unit"]
    payload["curve"] = [
        {**point, "unit": f"{quote_currency(point['hub'])}/MWh"}
        for point in curve.as_dict()["points"]
    ]
    if valuation is not None:
        warnings += valuation.notes()
    else:
        warnings.append(
            "Mark-to-market at the spot reference rate and undiscounted: no FX or benchmark "
            "rates could be read."
        )
    payload["horizon"] = {"start": horizon_start.isoformat(), "end": horizon_end.isoformat()}
    # Captured deals in the position (the one position source): exact rows in desk units,
    # the deals not valued, and "desk estimate, before ETRM close" while a day is open.
    from eurogas_nexus.application.captured_position import summary as captured_summary

    payload["estimate_label"] = inputs.estimate_label
    payload["captured"] = captured_summary(
        inputs.captured, horizon_start=horizon_start, horizon_end=horizon_end, marks=marks
    )
    # Which product and source each hub's VaR and freshness read (one series per hub).
    payload["close_series"] = inputs.close_series
    payload["methods"] = _ladder_methods(payload, closes, today)
    payload["legs"] = {
        "physical": sum(1 for leg in legs if leg.kind == "physical"),
        "financial": sum(1 for leg in legs if leg.kind == "financial"),
        "cargoes": len({leg.reference for leg in legs if leg.from_cargo}),
    }
    # QA-L-03: which firm cargoes a row holds, by cargo id (send-out and recorded hedges).
    if format == "json":
        by_cargo = _cargo_rows(legs, horizon_start, horizon_end)
        for row in payload["rows"]:
            row["cargoes"] = by_cargo.get((row["hub"], row["month"]), [])
            # P-08: the one price behind the mark (kind, source, as-of, state), as every
            # other screen reads that hub and month; null where no price is held.
            row["resolved_price"] = inputs.resolved.get((row["hub"], row["month"]))
            # The instant and kind of the price that marked this row (a live tick of today
            # or a settlement): ``marks_as_of`` is the newest close behind the hub's marks
            # (its freshness), not the time of the mark, so a live mark is never labelled
            # with the previous close's day.
            resolved = row["resolved_price"] or {}
            row["mark_as_of_utc"] = resolved.get("as_of_utc")
            row["mark_kind"] = resolved.get("kind")
    if group_by != "hub":
        payload["rollup"] = rollup(
            legs,
            books,
            group_by,
            horizon_start=horizon_start,
            horizon_end=horizon_end,
            marks=marks,
            fx_by_hub=fx_by_hub,
            valuation=valuation,
        )
        payload["group_by"] = group_by
    if format != "json":
        from eurogas_nexus.api.csv_export import report_response

        about = [("Horizon", f"{horizon_start.isoformat()} to {horizon_end.isoformat()}")]
        if inputs.estimate_label:
            about.append(("Status", inputs.estimate_label))
        totals = payload["totals"]
        about.append(("Gross tenor exposure (MWh)", str(totals["gross_tenor_mwh"])))
        if payload["offsetting_hubs"]:
            about.append(
                (
                    "Offsetting delivery months",
                    ", ".join(payload["offsetting_hubs"])
                    + " - hub-net VaR withheld; see gross tenor exposure",
                )
            )
        if payload.get("scenario"):
            about.append(
                ("Tenor shock scenario P&L", f"{payload['scenario']['pnl']} {reporting_currency}")
            )
        about += [("Warning", item) for item in [*warnings, *report.warnings][:20]]
        if group_by != "hub":
            rows = [{**row, "currency": reporting_currency} for row in payload["rollup"]]
            return report_response(
                rows,
                report=f"positions-by-{group_by}",
                format=format,
                title=f"Positions by {group_by.replace('_', ' ')}",
                about=about,
            )
        return report_response(
            _export_rows(payload["rows"], inputs.resolved),
            report="position-ladder",
            format=format,
            title="Position ladder",
            about=about,
        )
    from eurogas_nexus.application.manual_inputs import attach, manual_input

    # Rule 19: each tenor shock is a price move typed by hand.
    return attach(
        _env(
            payload, request, source="runtime-postgresql", warnings=[*warnings, *report.warnings]
        ),
        [
            manual_input(f"shock:{hub}:{month}", delta, "per MWh (hub currency)")
            for (hub, month), delta in sorted(tenor_shocks.items())
        ],
    )


def _export_rows(rows: list[dict], resolved: dict) -> list[dict]:
    """Ladder rows for a file: each mark with its own provenance beside it (audit EN-11).

    The mark's instant (UTC), source, kind, freshness state and whether it is simulated come
    from the one resolved price that marked the row, as the JSON's ``resolved_price`` does; a
    simulated mark says so in ``mark_simulated`` (the price strip export's convention). The
    rows' ``marks_as_of``/``state`` describe the hub's daily close history (what VaR and the
    freshness rule read), not the mark, so the file names them ``close_history_*``.
    """

    out = []
    for row in rows:
        price = resolved.get((row["hub"], row["month"])) or {}
        mark_kind = price.get("kind")
        item: dict = {}
        for key, value in row.items():
            if key == "marks_as_of":
                item["close_history_as_of"] = value
            elif key == "state":
                item["close_history_state"] = value
            else:
                item[key] = value
            if key == "mark_quote_unit":
                item["mark_as_of_utc"] = price.get("as_of_utc")
                item["mark_source_system"] = price.get("source_system")
                item["mark_kind"] = mark_kind
                item["mark_state"] = price.get("state")
                item["mark_simulated"] = (
                    bool(price.get("simulated")) if row.get("mark") is not None else None
                )
        out.append(item)
    return out


def _cargo_rows(legs, horizon_start, horizon_end) -> dict[tuple[str, str], list[dict]]:
    """Per (hub, month): each cargo's send-out and recorded hedge in that row, by cargo id."""

    from eurogas_nexus.domain.portfolio.position_ladder import build_ladder

    grouped: dict[str, list] = {}
    for leg in legs:
        if leg.from_cargo:
            grouped.setdefault(leg.reference.removeprefix("cargo:"), []).append(leg)
    out: dict[tuple[str, str], list[dict]] = {}
    for cargo_id, members in sorted(grouped.items()):
        for row in build_ladder(members, horizon_start=horizon_start, horizon_end=horizon_end):
            out.setdefault((row.hub, row.month), []).append(
                {
                    "cargo_id": cargo_id,
                    "physical_mwh": round(row.physical_mwh, 1),
                    "financial_mwh": round(row.financial_mwh, 1),
                }
            )
    return out


#: ``var_method`` values of the full-curve engine (``domain/risk/curve_var``): with EWMA
#: filtering (the ladder's default) and without.
FULL_CURVE_METHODS = frozenset({"fhs_full_curve_ewma", "hs_full_curve"})


def var_fallback_sentence(fallback: dict) -> str:
    """The plain-English warning beside ``var_method_fallback`` (the field carries the code)."""

    reason = fallback.get("reason")
    if reason == "tenor_history_missing":
        months = list(fallback.get("hub_months") or [])
        named = ", ".join(months[:6]) + (f" and {len(months) - 6} more" if len(months) > 6 else "")
        why = f"no close history of their own contract for {named}"
    elif reason == "tenor_history_short":
        why = (
            f"the delivery months held share {fallback.get('observations')} one-day moves, "
            f"fewer than {fallback.get('minimum')}"
        )
    elif reason == "fx_rate_missing":
        why = f"no FX rate for {', '.join(fallback.get('hubs') or [])}"
    elif reason == "tenor_history_stale":
        why = (
            f"the delivery months held share no close after {fallback.get('closes_to')}, "
            f"while the newest is {fallback.get('newest_close')}; "
            f"{', '.join(fallback.get('series') or [])} in delivery or no longer trading"
        )
    else:
        why = str(reason)
    return f"Full-curve VaR not computed ({why}); VaR is the flat-hub method."


def _ladder_methods(payload: dict, closes: dict, today) -> dict:
    """Method notes for the ladder's risk figures, keyed by the response field (NUM-05).

    The VaR note is the one for the method that ran (``var_method``): ``var_full_curve`` for
    full-curve FHS, otherwise ``var_proxy`` (flat hub), with ``var_method_fallback`` beside it.
    """

    from eurogas_nexus.application.limits_service import latest_close_day
    from eurogas_nexus.domain.risk.method_notes import method_note

    held = {row["hub"] for row in payload["rows"]}
    held_days = [day for hub in held for day in closes.get(hub, {})]
    positions = {"positions": today.isoformat()}
    marks = {**positions, "marks": latest_close_day(closes)}
    if payload.get("var_method") in FULL_CURVE_METHODS:
        # The days the scenarios were actually taken from (``curve_var.closes_to`` is the last
        # day common to every month held), not the newest close of any one month.
        var_note = method_note(
            "var_full_curve",
            inputs_as_of={
                **positions,
                "closes_from": payload.get("var_closes_from"),
                "closes_to": payload.get("var_closes_to"),
            },
            params={"observations": payload["var_observations"]},
        )
    else:
        var_note = method_note(
            "var_proxy",
            inputs_as_of={
                **positions,
                "closes_from": min(held_days).isoformat() if held_days else None,
                "closes_to": max(held_days).isoformat() if held_days else None,
            },
            params={"observations": payload["var_observations"]},
        )
    methods = {
        "mark_to_market": method_note("mark_to_market", inputs_as_of=marks),
        "var_95_1d": var_note,
        "tenor_exposure": method_note("tenor_exposure", inputs_as_of=positions),
    }
    if payload.get("scenario"):
        methods["scenario"] = method_note("tenor_shock", inputs_as_of=positions)
    return methods


class BookRequest(BaseModel):
    """A trading book and the contracts and screen trades to hold in it."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=128)
    legal_entity: str = Field(min_length=1, max_length=64)
    region: str = Field(pattern="^(europe|north_america|asia|global)$")
    business: str = Field(min_length=1, max_length=128)
    base_currency: str = Field(default="EUR", pattern="^[A-Z]{3}$")
    commodities: list[str] = Field(default_factory=list, max_length=8)
    active: bool = True
    #: Contracts and screen trades to hold in this book (moved from any other book).
    contract_ids: list[str] = Field(default_factory=list, max_length=5000)
    order_ids: list[str] = Field(default_factory=list, max_length=20000)


@router.get("/api/portfolio/books")
def list_books(request: Request) -> dict:
    """Trading books and their hierarchy: legal entity, region, business, book.

    交易账簿及其层级（法人实体、区域、业务、账簿），用于组合汇总。
    """

    from eurogas_nexus.domain.portfolio.books import hierarchy

    if not _db_is_configured():
        return _env([], request, source="runtime-db-not-configured", warnings=[])
    sqlalchemy_error = _sqlalchemy_error_type()
    try:
        from sqlalchemy import func

        from eurogas_nexus.db.models import (
            ScreenOrderObservationRecord,
            UpstreamResourceContractRecord,
        )
        from eurogas_nexus.db.session import get_session_factory

        with get_session_factory()() as session:
            books = books_by_id(session)
            contracts = dict(
                session.query(UpstreamResourceContractRecord.book_id, func.count()).group_by(
                    UpstreamResourceContractRecord.book_id
                )
            )
            orders = dict(
                session.query(ScreenOrderObservationRecord.book_id, func.count()).group_by(
                    ScreenOrderObservationRecord.book_id
                )
            )
    except sqlalchemy_error as exc:
        raise _db_unavailable(exc) from exc
    rows = [
        {
            "book_id": book.book_id,
            "name": book.name,
            "legal_entity": book.legal_entity,
            "region": book.region,
            "business": book.business,
            "base_currency": book.base_currency,
            "commodities": list(book.commodities),
            "active": book.active,
            "contracts": contracts.get(book.book_id, 0),
            "orders": orders.get(book.book_id, 0),
        }
        for book in sorted(books.values(), key=lambda b: b.book_id)
    ]
    unassigned = {"contracts": contracts.get(None, 0), "orders": orders.get(None, 0)}
    return _env(
        {"books": rows, "hierarchy": hierarchy(books.values()), "unassigned": unassigned},
        request,
        source="runtime-postgresql",
        warnings=[],
    )


@router.put("/api/portfolio/books/{book_id}")
def put_book(book_id: str, body: BookRequest, request: Request) -> dict:
    """Define a book and assign contracts and screen trades to it (operator, audited)."""

    from datetime import UTC, datetime

    from eurogas_nexus.domain.ontology.markets import Commodity
    from eurogas_nexus.security.authorization import Permission as FinePermission
    from eurogas_nexus.security.authorization import authorize
    from eurogas_nexus.security.identity import legacy_public_token_principal

    caller_identity = getattr(request.state, "identity", legacy_public_token_principal())
    caller_functions = {
        str(fn).strip().upper()
        for fn in (getattr(caller_identity, "job_functions", ()) or ())
        if str(fn).strip()
    }
    if (
        "DATA_OPERATOR" in caller_functions
        and "PLATFORM_ADMINISTRATOR" not in caller_functions
        and not authorize(caller_identity, FinePermission.PORTFOLIO_WRITE).allowed
        and not authorize(caller_identity, FinePermission.PORTFOLIO_READ).allowed
    ):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "data_ops_cannot_modify_books",
                "message": (
                    "IT/data operations identities cannot modify legal trading book "
                    "structures; assign middle-office book authority instead."
                ),
            },
        )
    if not book_id or len(book_id) > 64 or book_id.upper() == "UNASSIGNED":
        raise HTTPException(status_code=422, detail={"code": "book_id_invalid"})
    unknown = [c for c in body.commodities if c not in {m.value for m in Commodity}]
    if unknown:
        raise HTTPException(
            status_code=422, detail={"code": "unknown_commodity", "values": unknown}
        )
    if not _db_is_configured():
        raise HTTPException(status_code=503, detail={"code": "runtime_db_not_configured"})
    actor = _identity_id(request) or "api"
    sqlalchemy_error = _sqlalchemy_error_type()
    try:
        from eurogas_nexus.db.models import (
            ScreenOrderObservationRecord,
            TradingBookRecord,
            UpstreamResourceContractRecord,
        )
        from eurogas_nexus.db.repositories.audit import record_audit_event
        from eurogas_nexus.db.session import get_session_factory

        with get_session_factory()() as session:
            from eurogas_nexus.security.portfolio_scope import current_scope, restrict

            row = session.get(TradingBookRecord, book_id)
            scope = current_scope()
            if scope is not None and not (
                scope.allows(book_id, body.legal_entity, body.region)
                and (row is None or scope.allows(row.book_id, row.legal_entity, row.region))
            ):
                raise HTTPException(
                    status_code=403,
                    detail={
                        "code": "book_outside_scope",
                        "message": "Books can be defined only in your legal entity or region.",
                    },
                )
            created = row is None
            if row is None:
                row = TradingBookRecord(book_id=book_id)
                session.add(row)
            row.name = body.name
            row.legal_entity = body.legal_entity
            row.region = body.region
            row.business = body.business
            row.base_currency = body.base_currency
            row.commodities = body.commodities or None
            row.active = body.active
            row.updated_by = actor
            row.updated_at_utc = datetime.now(UTC)
            moved_contracts = moved_orders = 0
            if body.contract_ids:
                moved_contracts = (
                    restrict(
                        session.query(UpstreamResourceContractRecord),
                        UpstreamResourceContractRecord,
                        session,
                    )
                    .filter(UpstreamResourceContractRecord.contract_id.in_(body.contract_ids))
                    .update({"book_id": book_id}, synchronize_session=False)
                )
            if body.order_ids:
                moved_orders = (
                    restrict(
                        session.query(ScreenOrderObservationRecord),
                        ScreenOrderObservationRecord,
                        session,
                    )
                    .filter(ScreenOrderObservationRecord.order_observation_id.in_(body.order_ids))
                    .update({"book_id": book_id}, synchronize_session=False)
                )
            record_audit_event(
                session,
                event_type="portfolio.book",
                principal=actor,
                action="portfolio.book.update",
                resource=f"trading_book:{book_id}",
                outcome="created" if created else "updated",
                severity="info",
                detail=f"contracts={moved_contracts} orders={moved_orders}",
                source_system="portfolio-api",
                now_utc=datetime.now(UTC),
            )
            from eurogas_nexus.application.opportunities.schedule import note_input_changed

            note_input_changed(session, "book", reason=f"book {book_id}")
            if body.contract_ids:
                from eurogas_nexus.application.market_event_capture import capture_desk

                capture_desk(session, contract_ids=body.contract_ids)
            session.commit()
    except sqlalchemy_error as exc:
        raise _db_unavailable(exc) from exc
    return _env(
        {
            "book_id": book_id,
            "created": created,
            "contracts_assigned": moved_contracts,
            "orders_assigned": moved_orders,
        },
        request,
        source="runtime-postgresql",
        warnings=[],
    )


@router.get("/api/portfolio/map-situation")
@warm_view(ViewSpec("portfolio.map_situation", max_age_seconds=60, shared_by_scope=True))
def map_situation(
    request: Request,
    outage_horizon_days: int = Query(14, ge=1, le=90),
    history_days: int = Query(0, ge=0, le=365),
) -> dict:
    """The live map: outages, point flows, the firm's contracts, LNG cargoes and regas slots.

    实时地图态势：停运、管点流量、本公司上游合同、LNG 船货与再气化窗口，均按来源定位。

    ``history_days`` adds the firm's own cargoes delivered and regas slots ended in that
    many past days, for looking back at (and replaying) a completed deal.

    Items are placed only where a source locates them (EIC code or point name, or the
    coordinates the vessel feed supplied); the rest are counted in ``unlocated``.
    Book-held items follow portfolio isolation; market items the caller's data scopes.
    """

    from eurogas_nexus.api.dependencies.row_entitlement import current_principal, filter_rows
    from eurogas_nexus.application.map_situation import build_map_situation
    from eurogas_nexus.domain.dataops.entitlement import principal_allows_source

    if not _db_is_configured():
        return _env({}, request, source="runtime-db-not-configured", warnings=[])
    sqlalchemy_error = _sqlalchemy_error_type()
    try:
        from datetime import UTC, datetime

        from eurogas_nexus.db.session import get_session_factory

        with get_session_factory()() as session:
            data = build_map_situation(
                session,
                now=datetime.now(UTC),
                entitled=lambda rows: list(filter_rows(request, rows)),
                vessel_feed_entitled=principal_allows_source(current_principal(request), "Kpler"),
                # The "Our book" view's opportunity paths follow the opportunity core's own
                # visibility for this caller (book scope and entitlement).
                principal=current_principal(request),
                outage_horizon_days=outage_horizon_days,
                history_days=history_days,
            )
    except sqlalchemy_error as exc:
        raise _db_unavailable(exc) from exc
    warnings = [
        f"{count} {kind.replace('_', ' ')} could not be located on the map"
        for kind, count in data["unlocated"].items()
        if count
    ]
    known = (data.get("outage_placement") or {}).get("known_facility_no_position")
    if known:
        warnings.append(
            f"{known} outages are at known facilities with no published position"
        )
    # A conditional read (api/middleware/conditional.py): a map revalidating an unchanged
    # situation gets 304 though the picture was computed again (its as_of_utc is not tagged).
    return _env(data, request, source="runtime-postgresql:map-situation", warnings=warnings)


def _parse_tenor_shocks(values: list[str]) -> dict[tuple[str, str], float]:
    """``HUB:YYYY-MM:delta[:unit]`` items as {(hub, month): delta per MWh in the hub's currency}.

    A shock is entered as the desk quotes the hub (NBP in p/th, AGENTS rule 17) and names its
    unit; the unit authority (``domain.market.units``) converts it to the per-MWh figure the
    ladder values with. Without a unit the delta is already per MWh in the hub's currency (the
    earlier form). A malformed item, an unknown unit or a unit in another currency is a 422.
    """

    import re

    from eurogas_nexus.application.projections.daily_closes import per_mwh_in_hub_currency

    def invalid(item: str, message: str) -> HTTPException:
        return HTTPException(
            status_code=422,
            detail={"error_code": "tenor_shock_invalid", "message": f"shock {item!r} {message}"},
        )

    shocks: dict[tuple[str, str], float] = {}
    for item in values:
        match = re.fullmatch(
            r"([A-Za-z_]{2,16}):(\d{4}-\d{2}):(-?\d+(?:\.\d+)?)(?::([A-Za-z/ ]{3,20}))?",
            item.strip(),
        )
        if not match:
            raise invalid(item, "is not HUB:YYYY-MM:delta[:unit]")
        hub, month = match.group(1).upper(), match.group(2)
        try:
            delta = per_mwh_in_hub_currency(hub, float(match.group(3)), match.group(4))
        except ValueError as exc:
            raise invalid(item, str(exc)) from exc
        shocks[(hub, month)] = delta
    return shocks


@router.post("/api/portfolio/desk-replay")
def post_desk_replay(request: Request, body: dict) -> dict:
    """Reconcile one book, hub and gas day as it was knowable, and compare responses (#48-#50).

    The caller supplies normalized, authorised evidence: positions (availability and confirmed
    commitments per resource), versioned outages and evaluated alternatives. Only revisions
    available at ``as_of`` count; the result freezes them with an input fingerprint so the same
    decision can be replayed later. Missing evidence yields an unknown remaining quantity, never
    zero. Alternatives are assessed, never executed: no trade, nomination or dispatch is sent.
    """

    from pydantic import ValidationError

    from eurogas_nexus.domain.portfolio.desk_replay import DeskReplay, replay

    try:
        evidence = DeskReplay.model_validate(body)
        result = replay(evidence)
    except (ValidationError, ValueError) as exc:
        message = exc.errors()[0]["msg"] if isinstance(exc, ValidationError) else str(exc)
        raise HTTPException(
            status_code=422, detail={"error_code": "desk_replay_invalid", "message": message}
        ) from exc
    return _env(
        json.loads(json.dumps(result, default=str)),
        request,
        source="caller-evidence",
        warnings=[
            "Assessment only: alternatives are compared, never executed.",
            *(
                [f"{len(result['unmatched_record_ids'])} records match no position resource"]
                if result["unmatched_record_ids"]
                else []
            ),
        ],
    )


class PnlExplainPositionItem(BaseModel):
    """Prior-day open position leg for daily P&L attribution."""

    hub: str
    tenor: str
    net_mwh: float
    currency: str = "EUR"
    book_id: str = "default"
    gamma: float = 0.0
    theta_daily: float = 0.0


class PnlExplainNewTradeItem(BaseModel):
    """Intraday new-trade leg executed on the reporting day."""

    hub: str
    tenor: str
    signed_mwh: float
    trade_price: float
    currency: str = "EUR"
    book_id: str = "default"


class PnlExplainImbalanceItem(BaseModel):
    """Physical TSO imbalance cashout leg for daily P&L attribution."""

    hub: str
    imbalance_mwh: float
    cashout_price: float
    reference_price: float
    currency: str = "EUR"


class PnlExplainRequest(BaseModel):
    """Request payload for ``POST /api/portfolio/pnl-explain``."""

    reporting_currency: str = "EUR"
    prior_positions: list[PnlExplainPositionItem] = Field(default_factory=list)
    prior_prices: dict[str, float] = Field(default_factory=dict)  # "HUB:YYYY-MM" -> price
    today_prices: dict[str, float] = Field(default_factory=dict)
    prior_fx: dict[str, float] = Field(default_factory=lambda: {"EUR": 1.0})
    today_fx: dict[str, float] = Field(default_factory=lambda: {"EUR": 1.0})
    new_trades: list[PnlExplainNewTradeItem] = Field(default_factory=list)
    imbalances: list[PnlExplainImbalanceItem] = Field(default_factory=list)
    actual_total_pnl: float | None = None


@router.post("/api/portfolio/pnl-explain")
def post_pnl_explain(request: Request, body: PnlExplainRequest) -> dict:
    """Institutional daily P&L attribution (curve shift/slope, new trades, FX, imbalance)."""

    from eurogas_nexus.domain.portfolio.pnl_explain import (
        NewTradeLeg,
        PhysicalImbalanceLeg,
        PositionSnapshotLeg,
        compute_pnl_explain,
    )

    def _parse_curve(raw: dict[str, float]) -> dict[tuple[str, str], float]:
        out: dict[tuple[str, str], float] = {}
        for k, v in raw.items():
            if ":" not in k:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "error_code": "invalid_curve_key",
                        "message": f"Expected HUB:TENOR, got {k!r}",
                    },
                )
            h, t = k.split(":", 1)
            out[(h.strip().upper(), t.strip())] = float(v)
        return out

    from eurogas_nexus.application.quant_bulkhead import (
        BulkheadFullError,
        default_quant_bulkhead,
    )

    try:
        breakdown = default_quant_bulkhead().run(
            "pnl-explain",
            compute_pnl_explain,
            prior_positions=[PositionSnapshotLeg(**p.model_dump()) for p in body.prior_positions],
            prior_prices=_parse_curve(body.prior_prices),
            today_prices=_parse_curve(body.today_prices),
            prior_fx=body.prior_fx,
            today_fx=body.today_fx,
            reporting_currency=body.reporting_currency,
            new_trades=[NewTradeLeg(**t.model_dump()) for t in body.new_trades],
            imbalances=[PhysicalImbalanceLeg(**i.model_dump()) for i in body.imbalances],
            actual_total_pnl=body.actual_total_pnl,
        )
    except BulkheadFullError as exc:
        raise HTTPException(
            status_code=503,
            headers={"Retry-After": "2"},
            detail={"code": "quant_bulkhead_full", "message": str(exc)},
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail={"error_code": "pnl_explain_invalid", "message": str(exc)}
        ) from exc
    return _env(breakdown.as_dict(), request, source="pnl-explain", warnings=[])


class ClearedPositionItem(BaseModel):
    """One exchange-cleared position held at ICE Clear Europe or EEX ECC."""

    ccp: str = "ICE_CLEAR_EUROPE"
    hub: str
    tenor: str
    net_mwh: float
    mark_price: float
    daily_vol_pct: float = 0.045


class MarginStressRequest(BaseModel):
    """Request payload for ``POST /api/portfolio/margin-stress``."""

    reporting_currency: str = "EUR"
    positions: list[ClearedPositionItem] = Field(default_factory=list)
    posted_collateral: float = 0.0
    available_liquidity: float = 0.0


@router.post("/api/portfolio/margin-stress")
def post_margin_stress(request: Request, body: MarginStressRequest) -> dict:
    """Clearinghouse Initial Margin (IM) & Variation Margin (VM) liquidity stress report."""

    from eurogas_nexus.application.quant_bulkhead import (
        BulkheadFullError,
        default_quant_bulkhead,
    )
    from eurogas_nexus.domain.risk.margin_stress import ClearedPosition, compute_margin_stress

    try:
        report = default_quant_bulkhead().run(
            "margin-stress",
            compute_margin_stress,
            positions=[ClearedPosition(**p.model_dump()) for p in body.positions],
            posted_collateral=body.posted_collateral,
            available_liquidity=body.available_liquidity,
            reporting_currency=body.reporting_currency,
        )
    except BulkheadFullError as exc:
        raise HTTPException(
            status_code=503,
            headers={"Retry-After": "2"},
            detail={"code": "quant_bulkhead_full", "message": str(exc)},
        ) from exc
    return _env(report.as_dict(), request, source="margin-stress", warnings=[])
