"""Credit exposure and mandate usage as a service, for a person or for the firm.

The risk pages and the monitoring worker read the same figures. Both call this module with an
explicit :class:`~eurogas_nexus.application.caller.Caller`: the API passes the request's
caller (portfolio isolation and data scopes applied), the worker passes the firm caller and
sees every book. Nothing here depends on an HTTP request.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any

from eurogas_nexus.application.caller import Caller
from eurogas_nexus.domain.ontology.markets import quote_currency

HORIZON_MONTHS = 36


def horizon(today: date) -> tuple[date, date]:
    """Today to the last day of the month 36 months on: the ladder's credit horizon."""

    from eurogas_nexus.domain.portfolio.position_ladder import ladder_horizon

    return ladder_horizon(today, HORIZON_MONTHS)


@dataclass
class LimitRows:
    """Rows for a limits report, the warnings behind them and the books each row touches."""

    rows: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    #: Book ids behind each row, in row order (for scoping alerts to who may see them).
    books: list[tuple[str, ...]] = field(default_factory=list)
    #: Newest daily close behind the marks (ISO date), for the figures' method notes.
    marks_as_of: str | None = None
    #: "desk estimate, before ETRM close" while captured deals of an open day are in it.
    estimate_label: str | None = None


def latest_close_day(closes: dict) -> str | None:
    """The newest close date across the hubs' daily close series, as an ISO date."""

    days = [max(series) for series in closes.values() if series]
    return max(days).isoformat() if days else None


@dataclass
class CounterpartyBook:
    """One credit line with the legs that face its counterparty and the marks that value them."""

    line: Any
    legs: list
    books: tuple[str, ...]


@dataclass
class CreditInputs:
    """Every credit line's legs, with the marks, FX and warnings of the position ladder."""

    lines: list[CounterpartyBook]
    mark: Any
    fx: Any
    warnings: list[str]
    marks_as_of: str | None
    simulated_marks: bool
    #: Hub -> {close day: price}: the daily closes the marks fall back to, for per-row as-of.
    closes: dict = field(default_factory=dict)
    #: ``valuation(currency, as_of)``: forward FX and discounting (``LadderInputs.valuation``).
    valuation: Any = None
    #: "desk estimate, before ETRM close" while captured deals of an open day are in it.
    estimate_label: str | None = None


#: What kind of limit a row measures, one vocabulary for Limits, Today and the alerts
#: (acceptance 2026-12-03: the banner said "credit", the alert "mandate"-like wording, the
#: tester could not tell which limit was read). ``position_limit`` is reserved: no position
#: limit is recorded apart from a mandate's size cap yet.
LIMIT_KIND_CREDIT_LINE = "credit_line"
LIMIT_KIND_MANDATE = "mandate"
LIMIT_KIND_POSITION = "position_limit"
#: Credit usage is valued at the settlement closes, never at a live tick: one figure per
#: business day on every screen that reads it (Limits 118.3 %, the banner 121 % and the alert
#: 119 % were the same line valued at three instants of the simulated feed).
CREDIT_VALUED_AT = "settlement"


#: One composed read's credit and mandate inputs, computed once (``shared_limit_reads``).
_SHARED_READS: ContextVar[dict | None] = ContextVar("limits_shared_reads", default=None)


@contextlib.contextmanager
def shared_limit_reads() -> Iterator[None]:
    """Within the block, credit inputs and mandate rows are computed once per caller and day.

    Today read them seven times (its tightest limit, the discoveries twice, the book), each a
    full position-ladder build: 4-5 s of its 6 s (2026-12-03 speed pass). Outside the block
    every call computes, as before.
    """

    token = _SHARED_READS.set({})
    try:
        yield
    finally:
        _SHARED_READS.reset(token)


def _who(caller: Caller) -> tuple:
    principal = caller.principal
    return (
        getattr(principal, "principal_id", None),
        getattr(principal, "role", None),
        tuple(getattr(principal, "roles", ()) or ()),
        tuple(getattr(principal, "data_scopes", ()) or ()),
        getattr(principal, "auth_method", None),
        id(principal) if getattr(principal, "principal_id", None) is None else None,
    )


def _shared(name: str, caller: Caller, today: date, compute: Callable[[], Any]) -> Any:
    store = _SHARED_READS.get()
    if store is None:
        return compute()
    key = (name, _who(caller), today)
    if key not in store:
        store[key] = compute()
    return store[key]


def settled_price_book(caller: Caller, today: date):
    """The caller's price book without live ticks: settlements, derived months and firm marks.

    ``None`` when no book can be opened (the curve marks then stand, as before).
    """

    from datetime import UTC, datetime, time

    from eurogas_nexus.application.price_resolver import (
        PriceBook,
        current_price_book,
        open_price_book,
    )
    from eurogas_nexus.core.config import demo_marks_allowed
    from eurogas_nexus.domain.market.price_resolution import LIVE_TICK

    book = current_price_book(caller.principal)
    if book is None:
        moment = datetime.now(UTC)
        if today < moment.date():
            moment = datetime.combine(today, time.max, tzinfo=UTC)
        try:
            book = open_price_book(None, caller, now=moment,
                                   allow_simulated=demo_marks_allowed())
        except Exception:  # noqa: BLE001 - the curve marks stand without the resolver
            return None
    return PriceBook(
        now=book.now,
        candidates=[item for item in book.candidates if item.kind != LIVE_TICK],
        principal=book.principal,
        allow_simulated=book.allow_simulated,
        known_at=book.known_at,
    )


def credit_inputs(caller: Caller, today: date) -> CreditInputs:
    """The legs facing each counterparty with an approved credit line (one place builds them)."""

    return _shared("credit_inputs", caller, today, lambda: _credit_inputs(caller, today))


def _credit_inputs(caller: Caller, today: date) -> CreditInputs:

    from eurogas_nexus.application.position_inputs import ladder_inputs
    from eurogas_nexus.core.config import demo_marks_allowed
    from eurogas_nexus.db.models import CreditLineRecord
    from eurogas_nexus.db.session import get_session_factory
    from eurogas_nexus.domain.risk.limits import CounterpartyLeg, CreditLine, fx_lookup

    start, end = horizon(today)
    with get_session_factory()() as session:
        lines = session.query(CreditLineRecord).order_by(CreditLineRecord.name).all()
        session.expunge_all()
    # Receivables look back before today, so read legs from the earliest look-back.
    lookback = max([line.receivable_days for line in lines] or [0])
    inputs = ladder_inputs(caller, today, start - timedelta(days=lookback), end,
                           price_book=settled_price_book(caller, today))
    legs_by_ref = {leg.reference: leg for leg in inputs.legs}
    etrm_by_name: dict[str, list[str]] = {}
    captured = inputs.captured_counterparties
    for order in inputs.orders:
        if str(order.provider_id).upper() == "ETRM":
            etrm_by_name.setdefault(order.account_label.casefold(), []).append(
                order.order_observation_id
            )
        elif order.order_observation_id in captured and captured[order.order_observation_id]:
            # A captured bilateral deal faces its counterparty (``captured_position``).
            etrm_by_name.setdefault(
                captured[order.order_observation_id].casefold(), []
            ).append(order.order_observation_id)

    def mark(hub: str, month: str) -> float | None:
        return inputs.marks.get((hub, month))

    # Contract kinds: a typed contract names the credit line it faces (a cargo, its master's).
    from eurogas_nexus.domain.contracts import kinds

    records_by_id = {item.contract_id: item for item in inputs.contracts}
    typed_by_counterparty: dict[str, list[str]] = {}
    for item in inputs.contracts:
        master = records_by_id.get(item.master_contract_id or "")
        counterparty = kinds.counterparty_id_of(
            kinds.terms_of(item.contract_kind, item.kind_terms),
            kinds.terms_of(master.contract_kind, master.kind_terms) if master else None,
        )
        if counterparty:
            typed_by_counterparty.setdefault(counterparty, []).append(item.contract_id)

    out = []
    for record in lines:
        names = {record.name, record.counterparty_id, *(record.aliases or [])}
        references = [
            *(record.contract_ids or []),
            *typed_by_counterparty.get(record.counterparty_id, []),
        ]
        for name in names:
            references += etrm_by_name.get(str(name).casefold(), [])
        legs, books = [], set()
        for reference in dict.fromkeys(references):
            leg = legs_by_ref.get(reference)
            if leg is None:
                continue
            books.add(leg.book_id or "")
            legs.append(
                CounterpartyLeg(
                    reference=reference,
                    kind="supply_contract" if leg.kind == "physical" else "otc_trade",
                    hub=leg.hub,
                    currency=quote_currency(leg.hub),
                    first_gas_day=leg.first_gas_day,
                    last_gas_day=leg.last_gas_day,
                    mwh_per_day=leg.mwh_per_day,
                    price=leg.price,
                    open_ended=leg.open_ended,
                    delivery=leg.delivery,
                )
            )
        line = CreditLine(
            counterparty_id=record.counterparty_id,
            name=record.name,
            limit_amount=float(record.limit_amount),
            currency=record.currency,
            collateral_amount=float(record.collateral_amount or 0.0),
            receivable_days=int(record.receivable_days or 0),
            valid_until=record.valid_until,
            legal_entity=record.legal_entity,
            rating=record.rating,
        )
        out.append(CounterpartyBook(line, legs, tuple(sorted(books))))
    warnings = list(inputs.warnings)
    if not lines:
        warnings.append("No credit lines are recorded; risk adds them under Portfolio > Limits.")
    return CreditInputs(
        lines=out,
        mark=mark,
        fx=fx_lookup(inputs.eur_rates),
        warnings=warnings,
        marks_as_of=latest_close_day(inputs.closes),
        simulated_marks=demo_marks_allowed(),
        closes=inputs.closes,
        valuation=inputs.valuation,
        estimate_label=inputs.estimate_label,
    )


def marks_freshness(day: date | None, today: date) -> dict[str, Any]:
    """``marks_as_of``, ``state`` and ``freshness_state`` of a figure priced off ``day``'s close.

    One rule (``domain.monitoring.freshness.close_state``): the previous weekday's close is
    ``current``, one business day older ``late``, more ``stale``, none ``never``;
    ``freshness_state`` is the same verdict in the quotes' vocabulary (FRESH, LATE, STALE,
    MISSING) through the freshness contract's one mapping.
    """

    from eurogas_nexus.application.freshness_contract import projection_state
    from eurogas_nexus.domain.monitoring.freshness import close_state

    state = close_state(day, today)
    return {
        "marks_as_of": day.isoformat() if day else None,
        "state": state,
        "freshness_state": projection_state(state),
    }


#: A mandate is measured in MWh from the firm's own books: no price feeds it, so its figures
#: are as current as the read (Today's mandate headroom says "current" on the same basis).
MANDATE_FRESHNESS = {"marks_as_of": None, "state": "current", "freshness_state": "FRESH"}


LIMITS_NOT_GRANTED = (
    "Credit and mandate limits are read by the risk function and the front office; "
    "ask an administrator for the limits read grant."
)


def _limits_refused(caller: Caller) -> LimitRows | None:
    """No rows for a caller without ``risk.limits.read`` (security review H1).

    Every reader of credit exposure and mandate usage (the routes, Today, explanations,
    discoveries, monitoring) goes through these two functions, so the grant is checked here
    once rather than at each reader.
    """

    from eurogas_nexus.security.authorization import Permission, authorize

    if authorize(caller.principal, Permission.RISK_LIMITS_READ).allowed:
        return None
    return LimitRows(warnings=[LIMITS_NOT_GRANTED])


def credit_exposure_rows(caller: Caller, today: date) -> LimitRows:
    """Exposure to each counterparty with an approved credit line, against its limit.

    Each row carries ``marks_as_of`` (the oldest newest close among the hubs its legs are
    marked at; the newest close of any hub when it has no leg) and its ``state`` and
    ``freshness_state`` by :func:`marks_freshness` (QA-R-07).
    """

    from eurogas_nexus.domain.monitoring.freshness import marks_as_of
    from eurogas_nexus.domain.risk.limits import credit_exposure

    refused = _limits_refused(caller)
    if refused is not None:
        return refused
    built = credit_inputs(caller, today)
    result = LimitRows(warnings=built.warnings, marks_as_of=built.marks_as_of,
                       estimate_label=built.estimate_label)
    newest = date.fromisoformat(built.marks_as_of) if built.marks_as_of else None
    for item in built.lines:
        row = credit_exposure(
            item.line, item.legs, today=today, mark=built.mark, fx=built.fx,
            valuation=built.valuation(item.line.currency, today) if built.valuation else None,
        ).as_row()
        hubs = {leg.hub for leg in item.legs}
        day = marks_as_of(hubs, built.closes) if hubs else newest
        row.update(marks_freshness(day, today))
        row["limit_kind"] = LIMIT_KIND_CREDIT_LINE
        row["valued_at"] = CREDIT_VALUED_AT
        result.rows.append(row)
        result.books.append(item.books)
    return result


def mandate_legs(inputs, today: date) -> list:
    """The ladder's legs as mandate legs: each with its book, account and instrument."""

    from eurogas_nexus.domain.risk.limits import MandateLeg, gas_year_end

    accounts = {
        order.order_observation_id: order.account_label
        for order in inputs.orders
        if str(order.provider_id).upper() != "ETRM"
    }
    instruments = {order.order_observation_id: instrument_of(order) for order in inputs.orders}
    return [
        MandateLeg(
            reference=leg.reference,
            kind=leg.kind,
            hub=leg.hub,
            book_id=leg.book_id,
            account=accounts.get(leg.reference, ""),
            first_gas_day=leg.first_gas_day,
            # An evergreen contract is committed only to the end of the current gas year, so
            # its tenor is not "to the horizon" (the same rule credit applies).
            last_gas_day=min(leg.last_gas_day, gas_year_end(today))
            if leg.open_ended
            else leg.last_gas_day,
            mwh_per_day=leg.mwh_per_day,
            delivery=leg.delivery,
            index_hub=leg.index_hub,
            instrument="physical"
            if leg.kind == "physical"
            else instruments.get(leg.reference, "future"),
            label=getattr(leg, "label", ""),
        )
        for leg in inputs.legs
    ]


def mandate_of(record):
    """The domain mandate of a stored ``TraderMandateRecord``."""

    from eurogas_nexus.domain.risk.limits import Mandate

    return Mandate(
        mandate_id=record.mandate_id,
        trader=record.trader,
        display_name=record.display_name,
        book_ids=tuple(record.book_ids or ()),
        hubs=tuple(record.hubs or ()),
        max_net_mwh_per_month=record.max_net_mwh_per_month,
        max_tenor_months=record.max_tenor_months,
        physical_allowed=bool(record.physical_allowed),
        financial_allowed=bool(record.financial_allowed),
        valid_until=record.valid_until,
        min_hedge_ratio_pct=record.min_hedge_ratio_pct,
        max_hedge_ratio_pct=record.max_hedge_ratio_pct,
        instruments=tuple(record.instruments or ()),
    )


def books_elsewhere(records, record) -> frozenset[str]:
    """The books the trader's *other* mandates cover (``mandate_usage``'s own-account rule)."""

    return frozenset(
        book
        for other in records
        if other.trader == record.trader and other.mandate_id != record.mandate_id
        for book in (other.book_ids or ())
    ) - set(record.book_ids or ())


def mandate_usage_rows(caller: Caller, today: date) -> LimitRows:
    """Each trader's open positions against their mandate: size, hubs, tenor and products."""

    held = _shared("mandate_usage_rows", caller, today,
                   lambda: _mandate_usage_rows(caller, today))
    # Each reader gets its own rows to annotate.
    return replace(held, rows=[dict(row) for row in held.rows], warnings=list(held.warnings),
                   books=list(held.books))


def _mandate_usage_rows(caller: Caller, today: date) -> LimitRows:

    from eurogas_nexus.application.position_inputs import ladder_inputs
    from eurogas_nexus.db.models import TraderMandateRecord
    from eurogas_nexus.db.session import get_session_factory
    from eurogas_nexus.domain.risk.limits import mandate_usage

    refused = _limits_refused(caller)
    if refused is not None:
        return refused
    start, end = horizon(today)
    with get_session_factory()() as session:
        records = session.query(TraderMandateRecord).order_by(TraderMandateRecord.trader).all()
        session.expunge_all()
    inputs = ladder_inputs(caller, today, start, end)
    legs = mandate_legs(inputs, today)
    result = LimitRows(warnings=list(inputs.warnings), estimate_label=inputs.estimate_label)
    for record in records:
        mandate = mandate_of(record)
        elsewhere = books_elsewhere(records, record)
        result.rows.append(
            {
                **mandate_usage(mandate, legs, today=today, books_elsewhere=elsewhere).as_row(),
                **MANDATE_FRESHNESS,
                "limit_kind": LIMIT_KIND_MANDATE,
            }
        )
        # A mandate on the trader's own account (no books) is head-office only when isolated.
        result.books.append(tuple(sorted(mandate.book_ids)) or ("",))
    if not records:
        result.warnings.append(
            "No trader mandates are recorded; risk adds them under Portfolio > Limits."
        )
    return result


def mandate_usage_with(caller: Caller, today: date, extra_legs: list, *,
                       books: tuple[str, ...] = ()) -> list[dict[str, Any]]:
    """Each mandate covering ``books`` before and after ``extra_legs`` are added, read-only.

    A what-if (the regas auction desk: a won slot and its hedges): the legs are the ladder's
    own (the one position source) plus the hypothetical ones; nothing is stored or booked.
    """

    from eurogas_nexus.application.position_inputs import ladder_inputs
    from eurogas_nexus.db.models import TraderMandateRecord
    from eurogas_nexus.db.session import get_session_factory
    from eurogas_nexus.domain.risk.limits import mandate_usage

    if _limits_refused(caller) is not None:
        return []
    start, end = horizon(today)
    with get_session_factory()() as session:
        records = session.query(TraderMandateRecord).order_by(TraderMandateRecord.trader).all()
        session.expunge_all()
    legs = mandate_legs(ladder_inputs(caller, today, start, end), today)
    out = []
    for record in records:
        if books and not set(books) & set(record.book_ids or ()):
            continue
        mandate = mandate_of(record)
        elsewhere = books_elsewhere(records, record)
        before = mandate_usage(mandate, legs, today=today, books_elsewhere=elsewhere).as_row()
        after = mandate_usage(mandate, [*legs, *extra_legs], today=today,
                              books_elsewhere=elsewhere).as_row()
        out.append({"mandate_id": record.mandate_id, "name": before["name"],
                    "before": before, "after": after})
    return out


def credit_exposure_with(caller: Caller, today: date, counterparty_id: str, extra_legs: list
                         ) -> dict[str, Any] | None:
    """One counterparty's exposure against its line before and after ``extra_legs``,
    read-only (a what-if); ``None`` when the caller may not read limits or no line is held."""

    from eurogas_nexus.domain.risk.limits import credit_exposure

    if _limits_refused(caller) is not None:
        return None
    built = credit_inputs(caller, today)
    item = next((line for line in built.lines if line.line.counterparty_id == counterparty_id),
                None)
    if item is None:
        return None

    def row(legs):
        return credit_exposure(
            item.line, legs, today=today, mark=built.mark, fx=built.fx,
            valuation=built.valuation(item.line.currency, today) if built.valuation else None,
        ).as_row()

    return {"counterparty_id": counterparty_id, "before": row(item.legs),
            "after": row([*item.legs, *extra_legs]), "marks_as_of": built.marks_as_of}


def instrument_of(order) -> str:
    """What kind of financial trade a filled order is, for the mandate's instrument list."""

    if str(order.provider_id).upper() == "DEAL_CAPTURE":
        return str(order.order_type)  # the captured deal's own instrument
    text = f"{order.product} {order.order_type} {order.contract_code}".casefold()
    if "option" in text or " call" in text or " put" in text:
        return "option"
    if "swap" in text:
        return "swap"
    if str(order.provider_id).upper() == "ETRM":
        return "forward"  # bilateral OTC from the ETRM
    return "future"  # exchange screen trade
