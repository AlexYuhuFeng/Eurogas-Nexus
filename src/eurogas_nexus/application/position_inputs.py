"""Physical and financial position legs and the monthly marks that value them.

Application layer: no HTTP here. The API adapters in ``api/positions.py`` turn a store
failure into a 503; a worker (monitoring) calls these functions with a firm caller.

One place builds what the position ladder, credit exposure, mandate usage and LNG cargo
bids all read: the caller's contracts (portfolio isolation applied, retired contracts left
out) and filled trades as legs, the deals captured from the exchange exports and by hand
(``application/captured_position``: a deal and its ETRM trade counted once, physical or
financial by the rule file), and the forward-curve marks with the latest-close fallback.
Keeping it here, not inside one router, means the risk reads cannot drift from the ladder.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from eurogas_nexus.application.bounded_reads import read_bounded
from eurogas_nexus.application.caller import caller_of
from eurogas_nexus.core.config import demo_marks_allowed
from eurogas_nexus.domain.ontology.identity import resolve_hub
from eurogas_nexus.domain.ontology.markets import european_gas_hubs, quote_currency
from eurogas_nexus.domain.ontology.provenance import is_simulated

_SHARED_POSITION_SNAPSHOT: ContextVar[dict[Any, Any] | None] = ContextVar(
    "shared_position_snapshot", default=None
)

# Materialized intraday book snapshot cache for PostgreSQL deployments (30 s TTL,
# immediately invalidated on deal capture/write via ``invalidate_book_snapshot_cache``).
# Bypassed on SQLite so unit/API tests always observe writes synchronously.
_BOOK_SNAPSHOT_TTL_SECONDS = 30.0
_BOOK_SNAPSHOT_MAX = 32
_BOOK_SNAPSHOT_GUARD = __import__("threading").Lock()
_BOOK_SNAPSHOT_CACHE: dict[tuple[Any, ...], tuple[float, tuple[Any, ...]]] = {}
_BOOK_SNAPSHOT_LOCKS: dict[tuple[Any, ...], Any] = {}


def invalidate_book_snapshot_cache() -> None:
    """Clear the materialized intraday PostgreSQL book snapshot cache immediately."""

    with _BOOK_SNAPSHOT_GUARD:
        _BOOK_SNAPSHOT_CACHE.clear()
        _BOOK_SNAPSHOT_LOCKS.clear()


@contextmanager
def shared_position_snapshot():
    """Share immutable per-request contract/order/FX/identity snapshots across ``ladder_inputs``.

    Composed reads such as ``/api/desk/today`` call ``ladder_inputs`` three times (book,
    credit lines, mandates) on the same principal within one request; sharing the underlying
    DB reads avoids tripling SQL/ORM hydration latency.
    """

    existing = _SHARED_POSITION_SNAPSHOT.get()
    if existing is not None:
        yield existing
        return
    token = _SHARED_POSITION_SNAPSHOT.set({})
    try:
        yield _SHARED_POSITION_SNAPSHOT.get()
    finally:
        _SHARED_POSITION_SNAPSHOT.reset(token)

HUB_CODES = european_gas_hubs()
HUB_CURRENCY = {code: quote_currency(code) for code in HUB_CODES}
CURVE_QUOTE_LOOKBACK_DAYS = 10


#: The warning a ladder read carries when simulated prices value it (said once, as its source).
SIMULATED_MARKS_WARNING = "Marks are simulated prices, not market prices."


def is_simulated_marks_warning(text: str) -> bool:
    """Whether a warning is the simulated-marks one (an older "DEMO: ..." wording counts too)."""

    return text == SIMULATED_MARKS_WARNING or text.startswith("DEMO")

#: Endings of the notes that say how a contract is shown on the ladder (a floating price, an
#: FOB cargo off the hubs): normal method, not a problem with the book.
#: How an index-priced contract is shown: its volume, with its flat-price exposure on the index.
INDEXED_NOTE_ENDING = "; volume on the ladder, its price exposure on that index"

METHOD_NOTE_ENDINGS = (
    "; volume only on the ladder",
    INDEXED_NOTE_ENDING,
    ": an FOB cargo is not on a European hub until it is sold or discharged",
)


def index_exposure(basis: dict, hub: str, eur_rates: dict[str, float]):
    """``(index hub, differential in the hub's currency)`` of an index-priced contract.

    The index hub is the European gas hub the index names (``TTF month-ahead`` -> TTF);
    ``(None, None)`` for a formula or an index that is not a European hub price (Henry Hub,
    Brent, JKM), whose flat-price exposure stays at the delivery hub. The differential is
    ``None`` when it cannot be put in the hub's currency (the leg is then not valued).
    """

    if basis.get("basis") != "index" or not basis.get("index"):
        return None, None
    index_hub = resolve_hub(str(basis["index"])).hub
    if index_hub is None or index_hub not in HUB_CURRENCY:
        return None, None
    differential, _warning = contract_price_in_hub_currency(
        float(basis.get("differential_mwh") or 0.0),
        basis.get("currency") or HUB_CURRENCY.get(hub, "EUR"),
        HUB_CURRENCY.get(hub),
        eur_rates,
    )
    return index_hub, differential


def is_method_note(text: str) -> bool:
    """Whether a ladder warning only says how a contract is shown (not that something failed)."""

    return text.endswith(METHOD_NOTE_ENDINGS)


#: Curve snapshot (quant review 2026-11-26): how much older than the hub's curve as-of a quote
#: may be, per tenor, in calendar days (a Friday close still prices Monday's months).
CURVE_STALENESS_DAYS = {"month": 3, "quarter": 3, "season": 5, "year": 7}
#: Price types that are not a price on their own: one side of the market.
ONE_SIDED_PRICE_TYPES = frozenset({"bid", "ask", "offer"})


def _curve_tenor(days: int) -> str | None:
    """The staleness class of a delivery window: month (or balance of month), quarter, ..."""

    if days <= 2:
        return None  # day-ahead and weekend: never on the forward curve
    if days <= 31:
        return "month"
    if days <= 92:
        return "quarter"
    if days <= 184:
        return "season"
    return "year"


def curve_snapshot(rows: list[dict]) -> tuple[list, list[str]]:
    """One consistent snapshot of quotes per hub for the forward curve, and what it left out.

    ``rows`` are entitled quotes in the hub's currency per MWh (``hub``, ``label``, ``first``,
    ``end``, ``price``, ``source_system``, ``observed_at``, ``settlement``, ``price_type``),
    time-ordered. The rule, per hub:

    - **as-of**: the newest trade date among the hub's usable quotes;
    - **price type**: a settlement or a mid/last/close price; a bid or an ask alone is not a
      price and is left out;
    - **products**: day-ahead and weekend windows are not curve products and are left out;
    - **source precedence**, per delivery window: settlements before other quotes; then the
      hub's primary source (the one quoting the most windows on the as-of day), then the
      others by name; then the newest; at the same instant a contract's own close before a
      close under a rolling label (``daily_closes.is_rolling_month_tenor`` on ``label``, the
      stated tenor) rolled onto its month, and of closes still tied the one read last, as the
      full-curve VaR series keeps a day's close (``tenor_series_of_closes``);
    - **staleness**: a quote older than its tenor's limit (``CURVE_STALENESS_DAYS``) against
      the as-of is left out, so a nine-day-old quarter never meets today's month.
    """

    from collections import Counter
    from datetime import timedelta

    from eurogas_nexus.application.projections.daily_closes import is_rolling_month_tenor
    from eurogas_nexus.domain.market.forward_curve import CurveQuote

    usable: dict[str, list[dict]] = {}
    for row in rows:
        if str(row.get("price_type") or "").lower() in ONE_SIDED_PRICE_TYPES:
            continue
        first, end = row["first"], row["end"]
        if first.day == 1 and 28 <= (end - first).days <= 31:
            end = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
        tenor = _curve_tenor((end - first).days)
        if tenor is None:
            continue
        usable.setdefault(row["hub"], []).append(
            {**row, "end": end, "tenor": tenor, "day": row["observed_at"].date()}
        )
    quotes, left_out = [], []
    for hub, hub_rows in sorted(usable.items()):
        as_of = max(row["day"] for row in hub_rows)
        on_day = Counter(
            row["source_system"] for row in hub_rows if row["day"] == as_of
        )
        primary = max(sorted(on_day), key=lambda source: on_day[source])
        stale: set[tuple] = set()
        chosen: dict[tuple, dict] = {}
        for row in hub_rows:
            if (as_of - row["day"]).days > CURVE_STALENESS_DAYS[row["tenor"]]:
                stale.add((row["first"], row["end"]))
                continue
            rank = (
                bool(row.get("settlement")),
                row["source_system"] == primary,
                _desc(row["source_system"]),
                row["observed_at"],
                # The VaR series' rule for two closes at one instant (``_later_close``): the
                # contract's own close beats a rolling label; a full tie keeps the close read
                # last (``>=``), which ``curve_quotes`` orders by the primary key in binary order.
                not is_rolling_month_tenor(row.get("label")),
            )
            key = (row["first"], row["end"])
            if key not in chosen or rank >= chosen[key]["_rank"]:
                chosen[key] = {**row, "_rank": rank}
        # A window with a quote in date is priced, not left out; a window whose delivery has
        # begun (yesterday's balance of month) is superseded, not missing.
        stale = {key for key in stale - set(chosen) if key[0] > as_of}
        if stale:
            left_out.append(
                f"{hub}: {len(stale)} product(s) quoted only longer ago than their tenor allows "
                f"against the curve's as-of {as_of.isoformat()}; left out of the curve"
            )
        quotes.extend(
            CurveQuote(
                hub, first, end, row["price"], label=row["label"],
                reference=row["source_system"], as_of=row["day"],
                simulated=bool(row.get("simulated")),
            )
            for (first, end), row in sorted(chosen.items())
        )
    return quotes, left_out


def curve_quotes(who: Any, date_from, date_to, *, left_out: list | None = None) -> list:
    """Entitled, non-simulated quotes for the curve, as one snapshot per hub (``curve_snapshot``).

    Only quotes in the hub's own currency are used (NBP in GBP, continental hubs in EUR),
    in that currency per MWh: a quote stored in pence per therm is converted through the
    unit authority (``domain.market.units``), never assumed.
    A window that starts on the 1st and lasts 28 to 31 days is read as that whole month,
    so a month-ahead quote with a gas-day-aligned end prices its month. ``left_out``, when
    given, receives the snapshot's sentences about the quotes it left out.

    The read is in the order of the VaR series' close read (``daily_closes._entitled_closes``):
    time, then at one instant a rolling label before a contract's own close, then the primary
    key in binary order (``daily_closes.same_instant_order``), so ``curve_snapshot`` keeps the
    close the VaR series keeps, on SQLite and PostgreSQL alike. Ordered by time alone, two
    closes at one instant (a contract's own close and the month-ahead rolled onto it) came in
    the database's order: SQLite's backward scan of the ``(observed_at_utc DESC, market_venue,
    product)`` index put the product name sorting last first, and PostgreSQL its own order
    (2026-12-13, 6-hub benchmark store: the month-ahead close priced all six Jan-27 points on
    SQLite and three on PostgreSQL, where the VaR series held the own close).
    """

    from datetime import UTC, datetime, time, timedelta

    from sqlalchemy import func, or_

    from eurogas_nexus.application.projections.daily_closes import (
        _price_unit,
        per_mwh,
        same_instant_order,
    )
    from eurogas_nexus.application.projections.market_reads import filter_entitled_rows
    from eurogas_nexus.db.models import MarketObservationRecord
    from eurogas_nexus.db.session import get_session_factory

    with get_session_factory()() as session:
        naive = session.get_bind().dialect.name == "sqlite"

        def bound(day):
            moment = datetime.combine(day, time.min, tzinfo=UTC)
            return moment.replace(tzinfo=None) if naive else moment

        records = read_bounded(
            session.query(
                MarketObservationRecord.product,
                MarketObservationRecord.price,
                MarketObservationRecord.unit,
                MarketObservationRecord.currency,
                MarketObservationRecord.period_start_utc,
                MarketObservationRecord.period_end_utc,
                MarketObservationRecord.observed_at_utc,
                MarketObservationRecord.source_system,
                MarketObservationRecord.metadata_json,
            )
            .filter(
                or_(
                    func.upper(MarketObservationRecord.unit).like("%MWH%"),
                    func.upper(MarketObservationRecord.unit).like("%/TH"),
                    func.upper(MarketObservationRecord.unit).like("%THERM%"),
                )
            )
            .filter(MarketObservationRecord.observed_at_utc >= bound(date_from))
            .filter(MarketObservationRecord.observed_at_utc < bound(date_to + timedelta(days=1)))
            .order_by(
                MarketObservationRecord.observed_at_utc,
                *same_instant_order(session.get_bind().dialect.name),
            ),
            20_000,
            what="market observation",
        )
    rows = []
    # Read once for the snapshot: an environment read per row was a fifth of Today's time.
    allow_simulated = demo_marks_allowed()
    for record in records:
        metadata = record.metadata_json or {}
        if (metadata.get("simulated") or record.source_system.endswith("_Sim")) and not (
            allow_simulated
        ):
            continue
        # A quote prices a hub only if its stated hub or its product resolves to one.
        hub = resolve_hub(metadata.get("hub") or record.product).hub
        if hub is None or (record.currency or "").upper() != HUB_CURRENCY.get(hub, "EUR"):
            continue
        # The curve is money per MWh: a quote in p/th is converted by the unit authority.
        converted = per_mwh(float(record.price), _price_unit(record.currency, record.unit))
        if converted is None or converted[1].split("/")[0].upper() != HUB_CURRENCY.get(hub):
            continue
        observed = record.observed_at_utc
        rows.append(
            {
                "hub": hub,
                "label": str(metadata.get("tenor") or record.product),
                "first": record.period_start_utc.date(),
                "end": record.period_end_utc.date(),
                "price": converted[0],
                "source_system": record.source_system,
                "observed_at": observed if observed.tzinfo else observed.replace(tzinfo=UTC),
                "settlement": bool(metadata.get("settlement"))
                or str(metadata.get("price_type") or "").lower() == "settlement",
                "price_type": metadata.get("price_type") or metadata.get("side"),
                "simulated": bool(metadata.get("simulated"))
                or is_simulated(record.source_system),
            }
        )
    entitled = filter_entitled_rows(caller_of(who).principal, rows, source_key="source_system")
    quotes, dropped = curve_snapshot(entitled)
    if left_out is not None:
        left_out.extend(dropped)
    return quotes


def hub_from_text(
    text: str, default: str | None = None, *, session=None
) -> str | None:
    """The hub a delivery point or product names, by the ontology's rules; else ``default``.

    There is no default hub: an unresolved name is reported and mapped, not valued at NBP.
    With ``session`` the deployment's ``delivery_point`` mappings in
    ``source_entity_mappings`` are consulted first (ONT-02, the one identity resolver).
    """

    if session is not None:
        from eurogas_nexus.application.identity_resolution import load_resolver

        return load_resolver(session).hub(text).hub or default
    return resolve_hub(text).hub or default


def gas_year_window(label: str, horizon_end) -> tuple | None:
    """``2026/27``, ``GY-26``, ``2026`` or ``2025+`` (open-ended) as first/last gas day."""

    import re
    from datetime import date, timedelta

    match = re.search(r"(\d{4})|GY-?(\d{2})", (label or "").upper())
    if not match:
        return None
    year = int(match.group(1)) if match.group(1) else 2000 + int(match.group(2))
    first = date(year, 10, 1)
    last = horizon_end if label.strip().endswith("+") else date(year + 1, 10, 1) - timedelta(days=1)
    return first, last


def books_by_id(session) -> dict:
    """Books the caller may see (all of them unless portfolio isolation restricts)."""

    from eurogas_nexus.db.models import TradingBookRecord
    from eurogas_nexus.domain.portfolio.books import Book
    from eurogas_nexus.security.portfolio_scope import restrict

    return {
        row.book_id: Book(
            book_id=row.book_id,
            name=row.name,
            legal_entity=row.legal_entity,
            region=row.region,
            business=row.business,
            base_currency=row.base_currency,
            commodities=tuple(row.commodities or ()),
            active=row.active,
        )
        for row in restrict(session.query(TradingBookRecord), TradingBookRecord, session).all()
    }


def book_of_order(session) -> dict[str, str]:
    from eurogas_nexus.db.models import ScreenOrderObservationRecord

    return {
        order_id: book_id
        for order_id, book_id in session.query(
            ScreenOrderObservationRecord.order_observation_id,
            ScreenOrderObservationRecord.book_id,
        )
        .filter(ScreenOrderObservationRecord.book_id.is_not(None))
        .all()
    }


def ecb_rates(session) -> dict[str, float]:
    """Latest ECB reference rate per currency, units of currency per EUR (EUR itself is 1)."""

    from eurogas_nexus.db.models import FxObservationRecord

    # Demo FX counts only when the operator runs a demo with demo marks, and a real ECB
    # fixing for the same currency always wins over it.
    sources = ("ECB", "DEMO_Sim") if demo_marks_allowed() else ("ECB",)
    rates: dict[str, tuple[int, str, float]] = {}
    for quote, value_date, rate, source in (
        session.query(
            FxObservationRecord.quote_currency,
            FxObservationRecord.value_date,
            FxObservationRecord.rate,
            FxObservationRecord.source_system,
        )
        .filter(FxObservationRecord.base_currency == "EUR")
        .filter(FxObservationRecord.source_system.in_(sources))
        .all()
    ):
        rank = 1 if source == "ECB" else 0
        held = rates.get(quote)
        if rate and (held is None or (rank, value_date) > (held[0], held[1])):
            rates[quote] = (rank, value_date, float(rate))
    return {"EUR": 1.0, **{quote: rate for quote, (_r, _d, rate) in rates.items()}}


def contract_price_in_hub_currency(
    price: float,
    currency: str,
    hub_currency: str | None,
    eur_rates: dict[str, float],
) -> tuple[float | None, str | None]:
    """A contract price in its hub's quote currency, for marking against that hub.

    A price in the hub's own currency is used as recorded. Another currency is
    translated at the latest ECB reference rates (units per EUR), which is how the
    mark-to-market of a fixed foreign-currency price is reported; without a rate the
    leg keeps its volume but is not valued, and the reason is returned.

    Returns:
        ``(price or None, warning or None)``.
    """

    currency = (currency or "GBP").upper()
    if hub_currency is None:
        return None, f"no quote currency for its hub; the {currency} price is not marked"
    if currency == hub_currency:
        return price, None
    from_rate, to_rate = eur_rates.get(currency), eur_rates.get(hub_currency)
    if not from_rate or not to_rate:
        return None, (
            f"no ECB rate to translate its {currency} price into {hub_currency};"
            " volume shown, not valued"
        )
    return price * to_rate / from_rate, (
        f"{currency} price translated into {hub_currency} at the latest ECB reference rate"
    )


def fx_by_hub_for(hubs, reporting_currency: str, eur_rates: dict[str, float]):
    """Multiplier from each hub's quote currency into the reporting currency (shared FX table)."""

    from datetime import date

    from eurogas_nexus.domain.ontology.currency import FxTable

    table = FxTable.from_pivot_map(eur_rates, as_of=date.today(), source="ECB")
    fx: dict[str, float] = {}
    missing: set[str] = set()
    for hub in hubs:
        currency = quote_currency(hub)
        if table.has(currency, reporting_currency):
            fx[hub] = table.rate(currency, reporting_currency)
        else:
            missing.add(currency)
    return fx, missing


def rollup(
    legs, books, level, *, horizon_start, horizon_end, marks, fx_by_hub, valuation=None
) -> list[dict]:
    """Totals per group at ``level`` (firm, legal entity, region, business or book)."""

    from eurogas_nexus.domain.portfolio.books import group_key
    from eurogas_nexus.domain.portfolio.position_ladder import build_ladder, mark_to_market

    groups: dict[str, list] = {}
    for leg in legs:
        groups.setdefault(group_key(leg.book_id, books, level), []).append(leg)
    rollup = []
    for key, members in sorted(groups.items()):
        rows = build_ladder(members, horizon_start=horizon_start, horizon_end=horizon_end)
        physical = sum(row.physical_mwh for row in rows)
        financial = sum(row.financial_mwh for row in rows)
        # Flat-price exposure of the physical legs: index-priced contracts carry none.
        physical_price = sum(row.physical_price_mwh for row in rows)
        value, _missing = mark_to_market(
            members,
            marks,
            horizon_start=horizon_start,
            horizon_end=horizon_end,
            fx_by_hub=fx_by_hub,
            valuation=valuation,
        )
        rollup.append(
            {
                "group": key,
                "level": level,
                "physical_mwh": round(physical, 1),
                "financial_mwh": round(financial, 1),
                "net_mwh": round(physical + financial, 1),
                "price_exposure_mwh": round(physical_price + financial, 1),
                "hedge_ratio": None
                if abs(physical_price) < 1e-9
                else round(-financial / physical_price, 4),
                "mark_to_market": None if value is None else round(value, 2),
                "legs": len(members),
            }
        )
    return rollup


#: Cargo statuses whose send-out can still be ahead: a delivered cargo's terminal may still be
#: sending out, a ballast voyage carries no cargo of the firm.
CARGO_PHYSICAL_STATUSES = ("loading", "laden", "discharging", "delivered")
_CARGO_UNDELIVERED = {"loading", "laden", "discharging"}


def _cargo_of(terms) -> str | None:
    """The vessel-feed cargo a cargo contract (Confirmation Notice) names, if any."""

    return getattr(terms, "lng_cargo_id", None)


def cargo_legs(
    session, *, on_ladder: dict[str, str], booked_refs: set[str], now=None
) -> tuple[list, list[str], set[str]]:
    """The firm's cargoes on the ladder: send-out by gas day and the hedges recorded on them.

    A cargo's physical exposure is its plan's send-out by gas day at the terminal's hub
    (``application/lng_in_transit.send_out_plan``, decision log 2026-11-24): one physical leg
    per gas day, ``source`` ``cargo_plan``. The hedges the desk recorded against the cargo
    (``lng_cargo_hedges``, not retired) are financial legs over their delivery month,
    ``source`` ``cargo_hedge``. Both carry ``reference`` ``cargo:<id>`` and the cargo's book.

    Nothing is counted twice: a cargo that a contract leg already on the ladder names
    (``on_ladder``: cargo id -> contract id, a DES Confirmation Notice) adds no send-out, and a
    hedge whose reference is a trade already on the ladder (``booked_refs``) is not added
    again. Returns the legs, warnings, and the ids of cargoes whose
    send-out is on the ladder.
    """

    from calendar import monthrange
    from datetime import UTC, date, datetime
    from decimal import Decimal

    from eurogas_nexus.application.lng_in_transit import CargoPlanError, send_out_plan
    from eurogas_nexus.db.models import LngCargoHedgeRecord, LngCargoRecord
    from eurogas_nexus.domain.market.delivery_split import delivery_split
    from eurogas_nexus.domain.portfolio.position_ladder import PositionLeg
    from eurogas_nexus.security.portfolio_scope import restrict

    moment = now or datetime.now(UTC)
    rows = (
        restrict(session.query(LngCargoRecord), LngCargoRecord, session)
        .filter(LngCargoRecord.book_id.isnot(None))
        .order_by(LngCargoRecord.cargo_id)
        .all()
    )
    if not rows:
        return [], [], set()
    by_id = {row.cargo_id: row for row in rows}
    legs: list = []
    warnings: list[str] = []
    planned: set[str] = set()
    for row in rows:
        if row.status not in CARGO_PHYSICAL_STATUSES:
            continue
        if row.cargo_id in on_ladder:
            warnings.append(
                f"cargo {row.cargo_id}: on the ladder as contract {on_ladder[row.cargo_id]}; "
                "its plan's send-out is not added again"
            )
            continue
        try:
            plan, _slot_id = send_out_plan(session, row.cargo_id, now=moment)
        except CargoPlanError as exc:
            if row.status in _CARGO_UNDELIVERED:
                warnings.append(
                    f"cargo {row.cargo_id}: no send-out on the ladder ({exc.message})"
                )
            continue
        hub = next((cover.hub for cover in plan.months if cover.physical_mwh > 0), None)
        if hub is None or not plan.send_out:
            if row.status in _CARGO_UNDELIVERED:
                warnings.append(
                    f"cargo {row.cargo_id}: no send-out on the ladder (slot {plan.slot_status})"
                )
            continue
        planned.add(row.cargo_id)
        for label, mwh in plan.send_out:
            day = date.fromisoformat(label)
            legs.append(
                PositionLeg(
                    kind="physical",
                    hub=hub,
                    first_gas_day=day,
                    last_gas_day=day,
                    mwh_per_day=mwh,
                    reference=f"cargo:{row.cargo_id}",
                    book_id=row.book_id or "",
                    source="cargo_plan",
                )
            )
    hedges = (
        session.query(LngCargoHedgeRecord)
        .filter(
            LngCargoHedgeRecord.cargo_id.in_(sorted(by_id)),
            LngCargoHedgeRecord.retired_at_utc.is_(None),
        )
        .order_by(LngCargoHedgeRecord.cargo_id, LngCargoHedgeRecord.delivery_month)
        .all()
    )
    hedged: set[str] = set()
    for hedge in hedges:
        if hedge.reference and hedge.reference in booked_refs:
            warnings.append(
                f"cargo {hedge.cargo_id}: hedge {hedge.reference} is a trade already on the "
                "ladder; not added again"
            )
            continue
        year, month = (int(part) for part in hedge.delivery_month.split("-"))
        days = monthrange(year, month)[1]
        first, last = date(year, month, 1), date(year, month, days)
        legs.append(
            PositionLeg(
                kind="financial",
                hub=hedge.hub.upper(),
                first_gas_day=first,
                last_gas_day=last,
                mwh_per_day=float(hedge.mwh) / days,
                # The hedge is a month at the hub: by the hours of each gas day where the hub
                # trades MW, equal per day at NBP (``domain/market/delivery_split``).
                delivery=delivery_split(
                    Decimal(hedge.mwh), first, last, hub=hedge.hub.upper()
                ),
                reference=f"cargo:{hedge.cargo_id}",
                book_id=by_id[hedge.cargo_id].book_id or "",
                source="cargo_hedge",
            )
        )
        hedged.add(hedge.cargo_id)
    if planned or hedged:
        warnings.append(
            f"{len(planned | hedged)} cargo(es) on the ladder from their plans and recorded "
            "hedges; volume only, not valued"
        )
    return legs, warnings, planned


@dataclass
class LadderInputs:
    """Legs and marks as the position ladder builds them, shared with the risk reads."""

    legs: list
    warnings: list[str]
    books: dict
    contracts: list
    orders: list
    marks: dict
    mark_method: dict
    closes: dict
    curve: object
    eur_rates: dict[str, float]
    simulated_skipped: int
    #: Per (hub, month) the resolved price behind the mark (``price_resolver.price_payload``).
    resolved: dict = field(default_factory=dict)
    #: Per hub, per close day: the contract the close prices (first gas day, gas days), so a
    #: move is taken within one contract (``domain.market.returns``).
    close_contracts: dict = field(default_factory=dict)
    #: Per hub: which product and source ``closes`` is (``HubCloseSeries.describe``).
    close_series: dict = field(default_factory=dict)
    #: Per hub: (day, price per MWh) of the latest day-ahead close (the spot price).
    day_ahead: dict = field(default_factory=dict)
    #: The FX reference rates, licensed forwards and benchmark fixings the caller may read
    #: (``market_normalisation.load_holdings``), for a forward, discounted valuation.
    fx_holdings: Any = None
    #: The captured deals in this read (``captured_position.CapturedBook``): which count,
    #: which ETRM trades they stand for, physical or financial, and whether it is an estimate.
    captured: Any = None
    #: Reads the per-(hub, month) close history for full-curve VaR (``tenor_close_history``)
    #: on first use of :attr:`tenor_closes`: most callers (credit, mandates, Today, alerts)
    #: never compute VaR and do not pay for that read.
    tenor_loader: Any = field(default=None, repr=False)
    _tenor: Any = field(default=None, repr=False)

    def _tenor_series(self) -> dict:
        if self._tenor is None:
            self._tenor = self.tenor_loader() if self.tenor_loader is not None else {}
            if any(series.simulated for series in self._tenor.values()) and not any(
                is_simulated_marks_warning(text) for text in self.warnings
            ):
                self.warnings.append(SIMULATED_MARKS_WARNING)
        return self._tenor

    @property
    def tenor_closes(self) -> dict:
        """Per ``(hub, "YYYY-MM")``: {close day: price per MWh} of that delivery month's
        contract, one source (``tenor_close_series``); what ``ladder_report`` takes as
        ``daily_closes_by_hub_tenor``. Read once, on first use."""

        return {key: series.closes for key, series in self._tenor_series().items()}

    @property
    def tenor_close_series(self) -> dict[str, dict]:
        """Per ``"HUB:YYYY-MM"``: which source and how many closes the curve history holds."""

        return {
            f"{hub}:{month}": series.describe()
            for (hub, month), series in sorted(self._tenor_series().items())
        }

    @property
    def estimate_label(self) -> str | None:
        """"desk estimate, before ETRM close" while a counted captured deal's day is open."""

        return getattr(self.captured, "label", None)

    @property
    def captured_kinds(self) -> dict[str, str]:
        """Per captured order id (and its ETRM twin), physical or financial by the rule file."""

        return dict(getattr(self.captured, "kinds", None) or {})

    @property
    def captured_counterparties(self) -> dict[str, str]:
        """Per captured order id, the counterparty of a bilateral deal (credit faces it)."""

        return dict(getattr(self.captured, "counterparties", None) or {})

    def valuation(self, reporting_currency: str, as_of):
        """Forward FX and discounting for a mark-to-market in ``reporting_currency``
        (``domain.portfolio.mtm_valuation``); ``None`` when no FX facts could be read."""

        from eurogas_nexus.domain.portfolio.mtm_valuation import ForwardValuation

        if self.fx_holdings is None:
            return None
        return ForwardValuation(self.fx_holdings, reporting_currency.upper(), as_of)


#: The product a hub's risk series is read from, in order of preference: the month-ahead
#: series prices the forward months the ladder holds; day-ahead only where no month-ahead
#: series is held, as one whole series, never day by day.
RISK_SERIES_TENORS = ("month-ahead", "day-ahead")


@dataclass
class HubCloseSeries:
    """One hub's daily closes for risk: one product (tenor) from one source."""

    tenor: str
    source_system: str
    closes: dict = field(default_factory=dict)
    contracts: dict = field(default_factory=dict)
    as_of: Any = None
    simulated: bool = False

    def describe(self) -> dict[str, Any]:
        return {
            "tenor": self.tenor,
            "source_system": self.source_system,
            "closes": len(self.closes),
            "first": min(self.closes).isoformat() if self.closes else None,
            "last": max(self.closes).isoformat() if self.closes else None,
        }


def hub_close_series(rows) -> dict[str, HubCloseSeries]:
    """Per hub, the daily close series VaR, freshness and the day P&L read: one product.

    ``rows`` are ``daily_rows`` closes (time-ordered; the caller has already applied the
    simulated-price policy). The product is the month-ahead series when the hub has one, else
    its day-ahead series (``RISK_SERIES_TENORS``); the source is the one holding the most
    closes of that product (a licensed source before a simulated one, then the newest close,
    then the name), so two sources never overwrite each other day by day. A day that series
    does not hold is missing: the VaR gap rule handles it. Each close carries the contract it
    prices (first gas day, gas days delivered) for the roll rule.
    """

    from collections import defaultdict

    grouped: dict[tuple[str, str, str], HubCloseSeries] = {}
    for row in rows:
        tenor = row.get("tenor")
        if tenor not in RISK_SERIES_TENORS:
            continue
        key = (row["hub"], tenor, row["source_system"])
        series = grouped.get(key)
        if series is None:
            series = grouped[key] = HubCloseSeries(tenor=tenor, source_system=key[2])
        day = row["day"]
        series.closes[day] = row["price_mwh"]  # time-ordered: the day's last close wins
        start, end = row.get("period_start_utc"), row.get("period_end_utc")
        if start is not None and end is not None:
            series.contracts[day] = (
                start.date().isoformat(),
                max(1, round((end - start).total_seconds() / 86_400)),
            )
        else:
            series.contracts.pop(day, None)
        series.simulated = series.simulated or bool(row.get("simulated"))
        if series.as_of is None or row["observed_at_utc"] >= series.as_of:
            series.as_of = row["observed_at_utc"]
    by_hub: dict[str, list[HubCloseSeries]] = defaultdict(list)
    for (hub, _tenor, _source), series in grouped.items():
        by_hub[hub].append(series)
    chosen: dict[str, HubCloseSeries] = {}
    for hub, candidates in by_hub.items():
        tenor = next(
            t for t in RISK_SERIES_TENORS if any(c.tenor == t for c in candidates)
        )
        chosen[hub] = max(
            (c for c in candidates if c.tenor == tenor),
            key=lambda c: (not c.simulated, len(c.closes), max(c.closes), _desc(c.source_system)),
        )
    return chosen


def delivery_month(start, end) -> str | None:
    """``"YYYY-MM"`` when a delivery window is exactly one calendar month, else ``None``.

    The window may carry a gas-day offset in its UTC instants (a month delivered from
    05:00 or 06:00 UTC on the 1st to the same hour on the next month's 1st): instants within
    twelve hours of midnight count as that day. The end is the next month's first day, or the
    month's last day for a feed that states it inclusively (as ``curve_snapshot`` reads a
    month window). A balance-of-month, a quarter or a day is not a month.
    """

    from datetime import timedelta

    if start is None or end is None:
        return None
    half_day = timedelta(hours=12)
    first, last = (start + half_day).date(), (end + half_day).date()
    if first.day != 1:
        return None
    after = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    if last not in (after, after - timedelta(days=1)):
        return None
    return f"{first.year:04d}-{first.month:02d}"


def horizon_months(horizon_start, horizon_end) -> tuple:
    """The first day of each calendar month from ``horizon_start``'s to ``horizon_end``'s."""

    from datetime import timedelta

    months = []
    month = horizon_start.replace(day=1)
    while month <= horizon_end:
        months.append(month)
        month = (month + timedelta(days=32)).replace(day=1)
    return tuple(months)


def tenor_close_series(rows) -> dict[tuple[str, str], HubCloseSeries]:
    """Per ``(hub, "YYYY-MM")``, the daily closes of that delivery month's contract.

    The history full-curve VaR reads (``domain.risk.curve_var``): one fixed contract per hub
    and month, so a series never rolls. ``rows`` are ``daily_rows`` closes (time-ordered;
    the caller has applied the simulated-price policy). Only windows of exactly one calendar
    month count (``delivery_month``); the tenor label is not used, so the contract keeps one
    series as its label changes from its own name to "month-ahead". The source is chosen as
    ``hub_close_series`` chooses it: a licensed source before a simulated one, then the one
    holding the most closes, then the newest close, then the name; two sources never mix.
    """

    return tenor_series_of_closes(
        (
            row["hub"],
            row.get("hub_resolved", True),
            row["source_system"],
            row["day"],
            row["observed_at_utc"],
            row.get("period_start_utc"),
            row.get("period_end_utc"),
            row["price_mwh"],
            row.get("simulated"),
            row.get("tenor"),
        )
        for row in rows
    )


def tenor_series_of_closes(closes) -> dict[tuple[str, str], HubCloseSeries]:
    """:func:`tenor_close_series` on ``daily_closes.curve_close_rows`` tuples (fields in
    ``daily_closes.CURVE_CLOSE_FIELDS`` order), the shape the ladder's curve read takes.

    A day's close is the one observed last. At the same instant a contract's own close wins
    over a close under a rolling label (``daily_closes.is_rolling_month_tenor``) that maps
    onto the same delivery month: the contract's row names its month itself, the month-ahead
    row only through the label's roll. This holds whatever order the closes come in; two
    closes still tied (one contract, one source, one instant) keep the read's order, which
    ``daily_closes`` makes total by the primary key, so every run and both databases pick
    the same close (2026-12-04: PostgreSQL's parallel sort moved the VaR between runs).
    """

    from collections import defaultdict

    grouped: dict[tuple[str, str, str], HubCloseSeries] = {}
    # Per series, per day: the close held. Most days hold one close; only a second close of
    # the same day is ranked against it (``_later_close``).
    held: dict[tuple[str, str, str], dict] = {}
    # One contract's closes share one delivery window: classify each window once.
    months: dict[tuple, str | None] = {}
    for close in closes:
        hub, _resolved, source, day, observed, start, end, price_mwh, simulated, tenor = close
        window = (start, end)
        month = months.get(window, "")
        if month == "":
            month = months[window] = delivery_month(start, end)
        if month is None:
            continue
        key = (hub, month, source)
        series = grouped.get(key)
        if series is None:
            series = grouped[key] = HubCloseSeries(tenor=month, source_system=source)
            held[key] = {}
        days = held[key]
        before = days.get(day)
        if before is None or _later_close(observed, tenor, before[4], before[9]):
            days[day] = close
            series.closes[day] = price_mwh
        series.simulated = series.simulated or bool(simulated)
        if series.as_of is None or observed >= series.as_of:
            series.as_of = observed
    by_month: dict[tuple[str, str], list[HubCloseSeries]] = defaultdict(list)
    for (hub, month, _source), series in grouped.items():
        by_month[(hub, month)].append(series)
    return {
        key: max(
            candidates,
            key=lambda c: (not c.simulated, len(c.closes), max(c.closes), _desc(c.source_system)),
        )
        for key, candidates in by_month.items()
    }


def _later_close(observed, tenor, held_observed, held_tenor) -> bool:
    """A close (``observed``, ``tenor``) of a day replaces the one held: it was observed
    later, or at the same instant and it is not a rolling label where the held one is (or
    neither or both are: the read's own order, total by primary key, then decides)."""

    from eurogas_nexus.application.projections.daily_closes import is_rolling_month_tenor

    if observed != held_observed:
        return observed > held_observed
    return not is_rolling_month_tenor(tenor) or is_rolling_month_tenor(held_tenor)


def held_hub_months(legs, horizon_start, horizon_end) -> set[tuple[str, str]]:
    """The ``(hub, "YYYY-MM")`` of the horizon where any one leg has a flat-price exposure.

    Leg by leg, not netted: a read that values a subset of the legs (a report section) may
    hold a month the whole book nets to zero, and still finds its history.
    """

    from eurogas_nexus.domain.portfolio.position_ladder import build_ladder

    return {
        (row.hub, row.month)
        for leg in legs
        for row in build_ladder([leg], horizon_start=horizon_start, horizon_end=horizon_end)
        if abs(row.price_exposure_mwh) > 1e-9
    }


def tenor_close_history(caller, today, horizon_start, horizon_end, legs=None) -> dict:
    """``tenor_close_series`` over the same 400 days the hub series reads, for the hub-months
    the book holds in the horizon (every month of the horizon when ``legs`` is not given).

    The read is bounded in SQL by delivery window (``daily_rows(delivery_months=...)``):
    only the contracts delivering a month the book holds, never every stored tenor (the
    reason the hub-series read is bounded by tenor, PR #80). Nothing held, nothing read.
    It is the same read in the narrow row shape (``daily_closes.curve_close_rows``): tuples
    of the fields the series needs instead of a 15-key dict per close.
    Simulated prices follow the hub series' policy: left out unless the operator runs a demo
    with demo marks.
    """

    from datetime import date, timedelta

    from eurogas_nexus.application.projections.daily_closes import curve_close_rows

    held = None if legs is None else held_hub_months(legs, horizon_start, horizon_end)
    if held is None:
        months = horizon_months(horizon_start, horizon_end)
    else:
        months = tuple(sorted({date.fromisoformat(f"{month}-01") for _hub, month in held}))
    if not months:
        return {}
    allow_simulated = demo_marks_allowed()
    # Fields in ``CURVE_CLOSE_FIELDS`` order: [1] hub_resolved, [8] simulated.
    closes = [
        row
        for row in curve_close_rows(
            caller, today - timedelta(days=400), today, delivery_months=months
        )
        if row[1] and (allow_simulated or not row[8])
    ]
    series = tenor_series_of_closes(closes)
    return series if held is None else {key: s for key, s in series.items() if key in held}


def _desc(text: str) -> tuple[int, ...]:
    """A key that orders names A before B under ``max``."""

    return tuple(-ord(char) for char in text)


def ladder_inputs(
    who: Any, today, horizon_start, horizon_end, *, now=None, price_book=None,
    prices: bool = True, cargoes: bool = True,
) -> LadderInputs:
    """Physical and financial legs in the caller's books, and the monthly marks for them.

    ``who`` is the API request or an explicit :class:`Caller` (a worker running firm-wide).
    Each month's mark is the one price every screen reads for that hub and month
    (``price_resolver``, P-08): the forward curve's month or a curve-derived
    month enters as a ``derived`` candidate beside the held ticks, closes and firm marks.
    ``price_book`` (or the book a composed read shares) is used when given; ``now`` is the
    instant (default: now, or the end of ``today`` for a past day).

    ``prices=False``: the legs, books, contracts and orders only, no closes, curve or marks
    (a read of quantities, such as the gas-day lines, that never values a leg).
    ``cargoes=False``: no cargo legs (a read that needs only contracts and trades, such as a
    record of contract lines' statuses).
    """

    from datetime import UTC, date, datetime, timedelta
    from decimal import Decimal

    from eurogas_nexus.application.projections.daily_closes import daily_rows
    from eurogas_nexus.application.projections.portfolio_reads import screen_orders
    from eurogas_nexus.domain.market.delivery_split import delivery_split
    from eurogas_nexus.domain.market.forward_curve import build_forward_curve
    from eurogas_nexus.domain.market.gas_day import gas_day_label
    from eurogas_nexus.domain.portfolio.position_ladder import PositionLeg

    caller = caller_of(who)
    legs: list[PositionLeg] = []
    warnings: list[str] = []
    import threading
    import time as _time

    from eurogas_nexus.db.models.route_cost import UpstreamResourceContractRecord
    from eurogas_nexus.db.session import get_session_factory, resolve_database_url

    shared = _SHARED_POSITION_SNAPSHOT.get()
    scopes_key = tuple(sorted(str(s) for s in (getattr(caller.principal, "data_scopes", ()) or ())))
    base_key = ("base", caller.principal_id, scopes_key)
    cap_key = ("captured", caller.principal_id, today, horizon_start)
    db_url = resolve_database_url() or ""
    use_pg_book_cache = db_url.startswith("postgresql")
    # BookScope depends solely on data_scopes (not principal_id), so traders sharing a book
    # scope share one materialized intraday book snapshot via single-flight locking.
    pg_snap_key = (db_url, scopes_key, today, horizon_start)

    pg_hit = None
    if use_pg_book_cache and (shared is None or base_key not in shared or cap_key not in shared):
        now_mono = _time.monotonic()
        with _BOOK_SNAPSHOT_GUARD:
            cached_snap = _BOOK_SNAPSHOT_CACHE.get(pg_snap_key)
            if cached_snap is not None and (now_mono - cached_snap[0]) < _BOOK_SNAPSHOT_TTL_SECONDS:
                pg_hit = cached_snap[1]

    if shared is not None and base_key in shared and cap_key in shared:
        contracts, books, order_books, identity, eur_rates, base_orders = shared[base_key]
        orders = list(base_orders)
        order_books = dict(order_books)
        captured = shared[cap_key]
    elif pg_hit is not None:
        contracts, books, base_order_books, identity, eur_rates, base_orders, captured = pg_hit
        orders = list(base_orders)
        order_books = dict(base_order_books)
        if shared is not None:
            shared[base_key] = (
                contracts,
                books,
                dict(base_order_books),
                identity,
                eur_rates,
                list(base_orders),
            )
            shared[cap_key] = captured
    else:
        snap_lock = None
        if use_pg_book_cache:
            with _BOOK_SNAPSHOT_GUARD:
                snap_lock = _BOOK_SNAPSHOT_LOCKS.setdefault(pg_snap_key, threading.Lock())
        lock_ctx = snap_lock if snap_lock is not None else __import__("contextlib").nullcontext()
        with lock_ctx:
            if snap_lock is not None:
                now_mono = _time.monotonic()
                with _BOOK_SNAPSHOT_GUARD:
                    cached_snap = _BOOK_SNAPSHOT_CACHE.get(pg_snap_key)
                    if (
                        cached_snap is not None
                        and (now_mono - cached_snap[0]) < _BOOK_SNAPSHOT_TTL_SECONDS
                    ):
                        pg_hit = cached_snap[1]
            if pg_hit is not None:
                (
                    contracts,
                    books,
                    base_order_books,
                    identity,
                    eur_rates,
                    base_orders,
                    captured,
                ) = pg_hit
                orders = list(base_orders)
                order_books = dict(base_order_books)
                if shared is not None:
                    shared[base_key] = (
                        contracts,
                        books,
                        dict(base_order_books),
                        identity,
                        eur_rates,
                        list(base_orders),
                    )
                    shared[cap_key] = captured
            else:
                with get_session_factory()() as session:
                    from eurogas_nexus.application.captured_position import captured_book

                    if shared is not None and base_key in shared:
                        contracts, books, base_order_books, identity, eur_rates, base_orders = (
                            shared[base_key]
                        )
                        orders = list(base_orders)
                        order_books = dict(base_order_books)
                    else:
                        from eurogas_nexus.application.identity_resolution import load_resolver
                        from eurogas_nexus.security.portfolio_scope import restrict

                        contracts = (
                            restrict(
                                session.query(UpstreamResourceContractRecord),
                                UpstreamResourceContractRecord,
                                session,
                            )
                            .filter(UpstreamResourceContractRecord.retired_at_utc.is_(None))
                            .all()
                        )
                        books = books_by_id(session)
                        order_books = book_of_order(session)
                        # ONT-02: the deployment's delivery-point mappings, loaded once.
                        identity = load_resolver(session)
                        eur_rates = ecb_rates(session)
                        orders = screen_orders(session, principal_id=caller.principal_id)
                        if shared is not None:
                            # Detach read-only snapshots safely by keeping values in memory.
                            session.expunge_all()
                            shared[base_key] = (
                                contracts,
                                books,
                                dict(order_books),
                                identity,
                                eur_rates,
                                list(orders),
                            )
                    # Captured deals (the one position source for them): each deal and its ETRM
                    # trade count once, whatever order they arrived in (``captured_position``).
                    captured = captured_book(session, today, horizon_start, orders, order_books)
                    if shared is not None:
                        session.expunge_all()
                        shared[cap_key] = captured
                    if use_pg_book_cache:
                        session.expunge_all()
                        with _BOOK_SNAPSHOT_GUARD:
                            _BOOK_SNAPSHOT_CACHE[pg_snap_key] = (
                                _time.monotonic(),
                                (
                                    contracts,
                                    books,
                                    dict(order_books),
                                    identity,
                                    eur_rates,
                                    list(orders),
                                    captured,
                                ),
                            )
                            if len(_BOOK_SNAPSHOT_CACHE) > _BOOK_SNAPSHOT_MAX:
                                evicted = next(iter(_BOOK_SNAPSHOT_CACHE))
                                _BOOK_SNAPSHOT_CACHE.pop(evicted, None)
                                if evicted != pg_snap_key:
                                    _BOOK_SNAPSHOT_LOCKS.pop(evicted, None)
    if captured.suppressed:
        orders = [o for o in orders if o.order_observation_id not in captured.suppressed]
    orders = [*orders, *captured.orders]
    order_books = {**order_books, **captured.books}
    # A captured deal states its quantity unit (MW, th/d, MWh, ...), which decides how it is
    # spread over its gas days, and holds its exact total. A screen or ETRM order holds only
    # its total (a float): it is spread by the hub's unit.
    captured_terms = {
        captured.order_id(record.deal_key): (
            getattr(record, "volume_unit", None), getattr(record, "total_mwh", None)
        )
        for record, _kind in captured.counted
    }
    warnings += captured.warnings
    from eurogas_nexus.domain.contracts import kinds

    cargo_contracts: dict[str, str] = {}  # cargo id -> the contract leg that already holds it
    fob_cargoes: list[tuple[str, str | None]] = []  # FOB contract id, the cargo it names

    for contract in contracts:
        # Contract kinds: a master is no position; an FOB cargo is
        # exposure to its formula, not to a European hub, until it is sold or discharged.
        terms = kinds.terms_of(contract.contract_kind, contract.kind_terms)
        if not kinds.feeds_book(contract.contract_kind, terms):
            if contract.contract_kind == kinds.LNG_CARGO:
                fob_cargoes.append((contract.contract_id, _cargo_of(terms)))
            continue
        window = kinds.position_window(contract.contract_kind, terms) or gas_year_window(
            contract.gas_year, horizon_end
        )
        if window is None:
            warnings.append(
                f"contract {contract.contract_id}: gas year {contract.gas_year!r} not understood"
            )
            continue
        hub = identity.hub(
            kinds.position_hub_text(contract.contract_kind, terms, contract.delivery_point_name)
        ).hub
        if hub is None:
            warnings.append(
                f"contract {contract.contract_id}: delivery point "
                f"{contract.delivery_point_name!r} does not name a hub; the contract is left "
                "out of positions and valuation until the point is mapped"
            )
            continue
        price, price_warning = contract_price_in_hub_currency(
            float(contract.contract_price_gbp_mwh),
            contract.contract_price_currency or "GBP",
            HUB_CURRENCY.get(hub),
            eur_rates,
        )
        agreed_currency = (contract.contract_price_currency or "GBP").upper()
        # A price agreed in another currency is converted at each month's forward when the
        # valuation is forward (``mtm_valuation``); ``price`` holds it at spot for the rest.
        foreign = agreed_currency != HUB_CURRENCY.get(hub)
        if price_warning:
            warnings.append(f"contract {contract.contract_id}: {price_warning}")
        basis = kinds.price_basis(contract.contract_kind, terms)
        index_hub, differential = None, None
        if basis["basis"] in {"index", "formula"}:
            # A floating price has no fixed figure to mark against. An index on a European
            # hub carries the leg's flat-price exposure (quant review 2026-11-26): the volume
            # is on the ladder, its price exposure on the index, valued on its premium.
            price = None
            index_hub, differential = index_exposure(basis, hub, eur_rates)
            named = basis.get("index") or basis.get("label")
            shown = INDEXED_NOTE_ENDING if index_hub else "; volume only on the ladder"
            warnings.append(f"contract {contract.contract_id}: price floats with {named}{shown}")
        legs.append(
            PositionLeg(
                kind="physical",
                hub=hub,
                first_gas_day=window[0],
                last_gas_day=window[1],
                mwh_per_day=float(contract.delivery_quantity_mwh_per_day),
                price=price,
                reference=contract.contract_id,
                book_id=contract.book_id or "",
                open_ended=(contract.gas_year or "").strip().endswith("+"),
                source="contract",
                label=contract.contract_name or contract.contract_id,
                index_hub=index_hub,
                index_differential=differential,
                price_native=float(contract.contract_price_gbp_mwh)
                if foreign and price is not None else None,
                price_currency=agreed_currency if foreign and price is not None else None,
            )
        )
        if _cargo_of(terms):
            cargo_contracts[_cargo_of(terms)] = contract.contract_id
    for order in orders:
        filled = float(order.filled_quantity_mwh or 0.0)
        if filled <= 0:
            continue
        start_at, end_at = (
            value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
            for value in (order.delivery_start_utc, order.delivery_end_utc)
        )
        # Delivery windows run gas day start to gas day start (05:00/06:00 UTC), so the number
        # of gas days is the whole days between them, not the calendar date of the end.
        # The first gas day is the one the start instant falls in, by the gas-day calendar:
        # a start before the morning boundary belongs to the previous gas day.
        first = date.fromisoformat(gas_day_label(start_at))
        days = max(1, round((end_at - start_at).total_seconds() / 86_400))
        last = first + timedelta(days=days - 1)
        sign = 1.0 if str(order.side).lower() in {"buy", "bid", "b"} else -1.0
        hub = order.hub.upper()
        # The trade's exact total over its gas days: by the hours of each gas day for a MW
        # trade (a clock-change day delivers 23 or 25 hours), equal per day for a fixed daily
        # quantity (NBP th/d). ``mwh_per_day`` stays the average over the days.
        unit, exact = captured_terms.get(order.order_observation_id, (None, None))
        total = Decimal(exact) if exact is not None else Decimal(repr(filled))
        delivery = delivery_split(
            total if sign > 0 else -total, first, last, hub=hub, quantity_unit=unit
        )
        currency_matches = (order.currency or "").upper() == HUB_CURRENCY.get(hub, "EUR")
        legs.append(
            PositionLeg(
                # A captured deal (or the ETRM trade standing for one) is physical or
                # financial by its classification; any other trade is financial.
                kind=captured.kinds.get(order.order_observation_id, "financial"),
                hub=hub,
                first_gas_day=first,
                last_gas_day=last,
                mwh_per_day=sign * filled / days,
                delivery=delivery,
                price=float(order.price) if currency_matches else None,
                # A trade in another currency is valued only by a forward valuation.
                price_native=None if currency_matches else float(order.price),
                price_currency=None if currency_matches else (order.currency or "").upper(),
                reference=order.order_observation_id,
                book_id=order_books.get(order.order_observation_id, ""),
                source="capture" if order.provider_id == "DEAL_CAPTURE" else "trade",
                label=" ".join(
                    part for part in (str(order.venue or ""), str(order.side or "").lower(), hub)
                    if part
                ),
            )
        )
    cargo, cargo_warnings, planned = [], [], set()
    if cargoes:
        with get_session_factory()() as session:
            cargo, cargo_warnings, planned = cargo_legs(
                session,
                on_ladder=cargo_contracts,
                booked_refs={order.order_observation_id for order in orders},
            )
    # An FOB cargo whose vessel has a plan is on the ladder by that plan's send-out.
    warnings += [
        f"contract {contract_id}: an FOB cargo is not on a European hub until it is sold or "
        "discharged"
        for contract_id, cargo_id in fob_cargoes
        if cargo_id not in planned
    ]
    legs += cargo
    warnings += cargo_warnings
    if not prices:
        return LadderInputs(
            captured=captured, legs=legs, warnings=warnings, books=books, contracts=contracts,
            orders=orders, marks={}, mark_method={}, closes={}, curve=None,
            eur_rates=eur_rates, simulated_skipped=0,
        )
    simulated_skipped = 0
    # One read of the setting for the whole call (it was read once per close row).
    demo_marks_on = demo_marks_allowed()
    demo_marks_used = demo_marks_on
    usable_rows = []
    for row in daily_rows(
        caller, today - timedelta(days=400), today, tenors=("month-ahead", "day-ahead")
    ):
        if not row.get("hub_resolved", True):
            continue  # a series whose product names no hub cannot mark a hub
        if row["simulated"]:
            # A simulated price must not become a mark or a risk figure (AGENTS.md rule 17),
            # unless the operator runs a demo with EUROGAS_NEXUS_DEMO_MARKS, and then it says so.
            if not demo_marks_on:
                simulated_skipped += 1
                continue
            demo_marks_used = True
        usable_rows.append(row)
    # One product from one source per hub (quant review 2026-11-26): a day the month-ahead
    # series does not hold is a gap, never filled with a day-ahead close or another source's.
    series_by_hub = hub_close_series(usable_rows)
    closes = {hub: series.closes for hub, series in series_by_hub.items()}
    close_contracts = {hub: series.contracts for hub, series in series_by_hub.items()}
    closes_as_of = {hub: series.as_of for hub, series in series_by_hub.items()}
    # The latest day-ahead close per hub: the spot price where a screen shows one, as the
    # day-ahead product it is (never a month-ahead close called spot).
    day_ahead: dict[str, tuple] = {}
    for row in usable_rows:
        if row.get("tenor") == "day-ahead":
            held = day_ahead.get(row["hub"])
            if held is None or row["observed_at_utc"] >= held[2]:
                day_ahead[row["hub"]] = (row["day"], row["price_mwh"], row["observed_at_utc"])
    for hub, series in sorted(series_by_hub.items()):
        if series.tenor != "month-ahead":
            warnings.append(
                f"{hub}: no month-ahead history held; its day-ahead series stands in for the "
                "forward months in VaR and the day P&L"
            )
    # One snapshot of quotes per hub (``curve_snapshot``); a month no quote prices is not
    # available, never filled flat with the latest close (which can be a day-ahead price).
    left_out: list[str] = []
    curve = build_forward_curve(
        curve_quotes(
            caller, today - timedelta(days=CURVE_QUOTE_LOOKBACK_DAYS), today, left_out=left_out
        ),
        first_month=horizon_start,
        last_month=horizon_end,
    )
    curve.warnings.extend(left_out)
    marks = curve.marks()
    mark_method = {
        (point.hub, point.month): point.method for point in curve.points if point.price is not None
    }
    # A curve month enters the resolver as of its snapshot's trade date, not the close's.
    curve_as_of = {
        hub: datetime.combine(day, datetime.min.time(), tzinfo=UTC)
        for hub, day in curve.as_of.items()
    }
    resolved, demo_resolved = _resolve_marks(
        caller,
        marks,
        mark_method,
        {**closes_as_of, **curve_as_of},
        horizon_start=horizon_start,
        horizon_end=horizon_end,
        today=today,
        now=now,
        price_book=price_book,
    )
    demo_marks_used = demo_marks_used or demo_resolved
    if demo_marks_used:
        warnings.append(
            # Shown to traders: plain words, not the switch's name (UX_REFERENCE rule 3). The
            # desk, explain, alerts and reports find it with ``is_simulated_marks_warning``.
            SIMULATED_MARKS_WARNING
        )
    try:
        from eurogas_nexus.application.market_normalisation import load_holdings

        fx_holdings = load_holdings(caller)
    except Exception:  # noqa: BLE001 - the valuation then says it is spot and undiscounted
        fx_holdings = None
    return LadderInputs(
        tenor_loader=lambda: tenor_close_history(
            caller, today, horizon_start, horizon_end, legs=legs
        ),
        captured=captured,
        fx_holdings=fx_holdings,
        legs=legs,
        warnings=warnings,
        books=books,
        contracts=contracts,
        orders=orders,
        marks=marks,
        mark_method=mark_method,
        closes=closes,
        close_contracts=close_contracts,
        day_ahead={hub: (day, price) for hub, (day, price, _at) in day_ahead.items()},
        close_series={hub: series.describe() for hub, series in series_by_hub.items()},
        curve=curve,
        eur_rates=eur_rates,
        simulated_skipped=simulated_skipped,
        resolved=resolved,
    )


#: Ladder ``mark_method`` for a month the resolver priced from a held price.
_METHOD_OF_KIND = {"live_tick": "quoted", "settlement": "quoted", "firm_mark": "firm_mark"}


def _resolve_marks(
    caller,
    marks: dict,
    mark_method: dict,
    closes_as_of: dict,
    *,
    horizon_start,
    horizon_end,
    today,
    now,
    price_book,
) -> tuple[dict, bool]:
    """Replace each month's mark by the one price for it (P-08); returns the payloads.

    The curve month or curve-derived month already in ``marks`` enters as a
    ``derived`` candidate (as of the hub's newest close) beside the held ticks, closes and
    firm marks, so a month's own price wins when it is in date and the old mark stands where
    nothing else is held. ``marks`` and ``mark_method`` are updated in place.
    """

    from datetime import UTC, datetime, time, timedelta

    from eurogas_nexus.application.price_resolver import (
        current_price_book,
        open_price_book,
        price_payload,
    )
    from eurogas_nexus.domain.market.price_resolution import DERIVED, PriceCandidate

    allow_simulated = demo_marks_allowed()
    book = price_book or current_price_book(caller.principal)
    if book is None:
        moment = now
        if moment is None:
            moment = datetime.now(UTC)
            if today < moment.date():
                moment = datetime.combine(today, time.max, tzinfo=UTC)
        try:
            book = open_price_book(None, caller, now=moment, allow_simulated=allow_simulated)
        except Exception:  # noqa: BLE001 - the curve marks stand without the resolver
            return {}, False
    hubs = {hub for hub, _ in marks} | {c.hub for c in book.candidates}
    months = []
    month = horizon_start.replace(day=1)
    while month <= horizon_end:
        months.append(month)
        month = (month + timedelta(days=32)).replace(day=1)
    resolved: dict = {}
    demo_used = False
    for hub in sorted(hubs):
        if hub not in HUB_CURRENCY:
            continue
        currency = HUB_CURRENCY[hub]
        as_of = closes_as_of.get(hub)
        for first in months:
            key = (hub, f"{first.year:04d}-{first.month:02d}")
            end = (first + timedelta(days=32)).replace(day=1)
            extra = []
            if key in marks and mark_method.get(key) != "quoted":
                extra.append(
                    PriceCandidate(
                        hub=hub,
                        period_start=first,
                        period_end=end,
                        kind=DERIVED,
                        value=float(marks[key]),
                        unit=f"{currency}/MWh",
                        source_system=f"curve:{mark_method.get(key)}",
                        as_of_utc=as_of if as_of is None or as_of.tzinfo else as_of.replace(
                            tzinfo=UTC),
                        reference=f"{hub}:{key[1]}:{mark_method.get(key)}",
                    )
                )
            answer = book.resolve(
                hub, first, end, extra=extra, allow_simulated=allow_simulated
            )
            if answer is None or answer.unit != f"{currency}/MWh":
                continue
            if answer.kind != DERIVED:
                marks[key] = answer.value
                mark_method[key] = _METHOD_OF_KIND.get(answer.kind, "quoted")
            demo_used = demo_used or answer.simulated
            resolved[key] = price_payload(answer)
    return resolved, demo_used
