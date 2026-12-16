"""Clocks, swing, take floors, ending conditions and cash-out prices for a whole-book
run (see ``whole_book_run``)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any

from eurogas_nexus.application.whole_book_digest import (
    _CAPPED as _CAPPED,
)
from eurogas_nexus.application.whole_book_digest import (
    _PLAN_NAMES as _PLAN_NAMES,
)
from eurogas_nexus.application.whole_book_digest import (
    _STORE_SAME as _STORE_SAME,
)
from eurogas_nexus.application.whole_book_digest import (
    TAKE_SAME as TAKE_SAME,
)
from eurogas_nexus.application.whole_book_digest import (
    _basis_said as _basis_said,
)
from eurogas_nexus.application.whole_book_digest import (
    _cashed_mwh as _cashed_mwh,
)
from eurogas_nexus.application.whole_book_digest import (
    _eur as _eur,
)
from eurogas_nexus.application.whole_book_digest import (
    _held_plan as _held_plan,
)
from eurogas_nexus.application.whole_book_digest import (
    _idle as _idle,
)
from eurogas_nexus.application.whole_book_digest import (
    _left_out as _left_out,
)
from eurogas_nexus.application.whole_book_digest import (
    _moved as _moved,
)
from eurogas_nexus.application.whole_book_digest import (
    _part as _part,
)
from eurogas_nexus.application.whole_book_digest import (
    _quantity as _quantity,
)
from eurogas_nexus.application.whole_book_digest import (
    _sent_off_schedule as _sent_off_schedule,
)
from eurogas_nexus.application.whole_book_digest import (
    _step_line as _step_line,
)
from eurogas_nexus.application.whole_book_digest import (
    _store_rows as _store_rows,
)
from eurogas_nexus.application.whole_book_digest import (
    _today_moves as _today_moves,
)
from eurogas_nexus.application.whole_book_digest import (
    message as message,
)
from eurogas_nexus.application.whole_book_digest import (
    over_days as over_days,
)
from eurogas_nexus.application.whole_book_digest import (
    plan_digest as plan_digest,
)
from eurogas_nexus.application.whole_book_digest import (
    send_out_rows as send_out_rows,
)
from eurogas_nexus.application.whole_book_digest import (
    storage_moves as storage_moves,
)
from eurogas_nexus.application.whole_book_digest import (
    take_changes as take_changes,
)
from eurogas_nexus.application.whole_book_economics import (
    _GJ_PER_MWH as _GJ_PER_MWH,
)
from eurogas_nexus.application.whole_book_economics import (
    _MOVED as _MOVED,
)
from eurogas_nexus.application.whole_book_economics import (
    CARBON_KEY as CARBON_KEY,
)
from eurogas_nexus.application.whole_book_economics import (
    CURRENCY as CURRENCY,
)
from eurogas_nexus.application.whole_book_economics import (
    FINANCING_KEY as FINANCING_KEY,
)
from eurogas_nexus.application.whole_book_economics import (
    MINIMUM_GAIN_KEY as MINIMUM_GAIN_KEY,
)
from eurogas_nexus.application.whole_book_economics import (
    PRICE_BASES as PRICE_BASES,
)
from eurogas_nexus.application.whole_book_economics import (
    TRADE_FEE_KEY as TRADE_FEE_KEY,
)
from eurogas_nexus.application.whole_book_economics import (
    _day_spans as _day_spans,
)
from eurogas_nexus.application.whole_book_economics import (
    _digest as _digest,
)
from eurogas_nexus.application.whole_book_economics import (
    _Financing as _Financing,
)
from eurogas_nexus.application.whole_book_economics import (
    _leg_prices as _leg_prices,
)
from eurogas_nexus.application.whole_book_economics import (
    _lines as _lines,
)
from eurogas_nexus.application.whole_book_economics import (
    _minimum_gain as _minimum_gain,
)
from eurogas_nexus.application.whole_book_economics import (
    _Money as _Money,
)
from eurogas_nexus.application.whole_book_economics import (
    _names as _names,
)
from eurogas_nexus.application.whole_book_economics import (
    _no_own_price as _no_own_price,
)
from eurogas_nexus.application.whole_book_economics import (
    _Notes as _Notes,
)
from eurogas_nexus.application.whole_book_economics import (
    _span as _span,
)
from eurogas_nexus.application.whole_book_economics import (
    _stated_depth_said as _stated_depth_said,
)
from eurogas_nexus.application.whole_book_economics import (
    _TradeFees as _TradeFees,
)
from eurogas_nexus.application.whole_book_economics import (
    _wider as _wider,
)
from eurogas_nexus.optimization.whole_book import (
    Book,
    Bound,
    CashOut,
    Inflow,
    Link,
    Restriction,
    Store,
    TakeFloor,
    floor_owed,
)

from .whole_book_assets import (
    MAX_ENDINGS,
    Endable,
    _formula_price,
    _Swing,
)

#: A re-nomination joins the cycle that starts at the next full hour, and the flow changes two
#: hours after the cycle starts (Regulation (EU) 312/2014, Article 15(2) and (3)): the default
#: where the system operator allows nothing earlier, taken as an assumption and said so.
RENOMINATION_LEAD = timedelta(hours=2)


class _Clock:
    """The time left to change each gas day, from the cut-offs Gas days shows.

    A hub's cut-offs are the windows the firm declares for its market area, else the network
    code's defaults (``gas_day.cutoffs_for``): the day-ahead nomination deadline first, the
    last re-nomination last. A contract's take and a hub trade are not planned past the
    cut-off that closes them, and each step to take now carries the cut-off it is handed in
    by.
    """

    def __init__(self, session, moment: datetime) -> None:
        from eurogas_nexus.application.gas_day import nomination_windows

        self._session, self._moment = session, moment
        self._windows = nomination_windows(session, moment) or []
        self._cutoffs: dict[tuple[str, date], list[dict[str, Any]]] = {}

    def cutoffs(self, hub: str, day: date) -> list[dict[str, Any]]:
        """The gas day's cut-offs at the hub in time order, the end of the gas day left out."""

        from eurogas_nexus.application.gas_day import cutoffs_for
        from eurogas_nexus.domain.market.hub_cutoffs import DEFAULT_BASIS, nomination_deadline

        key = (hub.upper(), day)
        if key not in self._cutoffs:
            found = cutoffs_for(self._session, hub, day, self._moment, windows=self._windows)
            cuts = [cut for cut in found if cut["key"] != "gas_day_end"]
            if not any(cut["key"] == "nomination" for cut in cuts):
                # Declared windows are the re-nominations inside the gas day: the day-ahead
                # nomination ahead of them is the network code's, an assumption.
                first = nomination_deadline(day)
                cuts.insert(
                    0,
                    {
                        "key": "nomination",
                        "name": None,
                        "at_utc": first.isoformat(),
                        "basis": "assumption",
                        "source": DEFAULT_BASIS,
                        "passed": first <= self._moment,
                    },
                )
            self._cutoffs[key] = cuts
        return self._cutoffs[key]

    def ahead(self, hub: str, day: date) -> dict[str, Any] | None:
        """The gas day's cut-offs still ahead, as a step carries them: ``next`` (a
        nomination is handed in by it) and ``last`` (a trade for the day is done by it)."""

        found = [
            {name: cut.get(name) for name in ("at_utc", "key", "name", "basis", "source")}
            for cut in self.cutoffs(hub, day)
            if not cut["passed"]
        ]
        return {"next": found[0], "last": found[-1]} if found else None

    def closed(self, hub: str, day: date) -> bool:
        """Whether nothing can be handed in for the gas day any more."""

        return all(cut["passed"] for cut in self.cutoffs(hub, day))

    def nominated(self, hub: str, day: date) -> bool:
        """Whether the gas day's first cut-off, the day-ahead nomination, has passed."""

        cuts = self.cutoffs(hub, day)
        return bool(cuts) and bool(cuts[0]["passed"])

    def cycle(self) -> datetime:
        """The start of the next re-nomination cycle: the next full hour."""

        hour = self._moment.replace(minute=0, second=0, microsecond=0)
        return hour if hour == self._moment else hour + timedelta(hours=1)

    def share(self, hub: str, day: date) -> float:
        """The share of the gas day a re-nomination handed in now still moves: from two hours
        after the start of the next hour to the end of the gas day, none once the last
        cut-off has passed."""

        from eurogas_nexus.domain.market.gas_day import gas_day_start_for_date

        if self.closed(hub, day):
            return 0.0
        start, end = gas_day_start_for_date(day), gas_day_start_for_date(day + timedelta(days=1))
        moves = max(self.cycle() + RENOMINATION_LEAD, start)
        return min(max((end - moves) / (end - start), 0.0), 1.0)


def _hours_left(
    clock: _Clock,
    today: date,
    links: Iterable[Link],
    stores: Iterable[Store],
    flowing: Mapping[str, float],
    moving: Mapping[str, Mapping[str, Any]],
    at_hub: Mapping[str, str],
) -> list[Bound]:
    """What the clock leaves of today's gas day for each route, send-out and storage move.

    A schedule is taken as flat over the gas day. The part of it before a re-nomination
    handed in now takes effect has flowed whatever is decided, so it is the least the day
    can be; the most is that and the capacity (a store's daily rate) for the hours after.
    Capacity and storage on offer have no schedule: they are offered for those hours only.

    Args:
        clock: The run's clock.
        today: The gas day that is partly gone.
        links: The run's routes and send-out (held and on offer).
        stores: The storage facilities the desk nominates (a terminal's tank is not one).
        flowing: Per held link, its scheduled flow today.
        moving: Per store, its scheduled ``injection_mwh`` and ``withdrawal_mwh`` today.
        at_hub: Per node, the hub whose cut-offs stand for it.
    """

    def band(scheduled: float, most: float, share: float) -> tuple[float, float]:
        flowed = scheduled * (1.0 - share)
        return round(flowed, 3), round(flowed + most * share, 3)

    bounds: list[Bound] = []
    for link in links:
        if link.day != today:
            continue
        share = min(
            clock.share(at_hub.get(node, node), today) for node in (link.source, link.target)
        )
        scheduled = flowing.get(link.link_id, 0.0) if link.level == "held" else 0.0
        bounds.append(
            Bound("link", link.link_id, today, *band(scheduled, link.capacity_mwh, share))
        )
    for store in stores:
        share = clock.share(at_hub.get(store.node, store.node), today)
        scheduled = moving.get(store.store_id) or {}
        for target, most in (
            ("injection", store.injection_limit_mwh),
            ("withdrawal", store.withdrawal_limit_mwh),
        ):
            was = float(scheduled.get(f"{target}_mwh") or 0.0)
            bounds.append(Bound(target, store.store_id, today, *band(was, most, share)))
    return bounds


def _swing(
    contract: Any,
    scheduled: float,
    day: date,
    today: date,
    assumptions: _Notes,
    clock: _Clock,
    hub: str,
) -> _Swing | None:
    """The least and the most the firm may take under ``contract`` on ``day``.

    ``None`` when the take is not a choice: the contract states no daily swing (only a tender
    does; a supply agreement's tolerances are operational, an LNG contract's are per cargo or
    per year), the day is outside its period, or the day's nomination is closed: a take
    nominated the day before once that day's nomination deadline at ``hub`` has passed, any
    take once the day's last re-nomination has.
    """

    from eurogas_nexus.domain.contracts import kinds

    if contract is None:
        return None
    terms = kinds.terms_of(contract.contract_kind, contract.kind_terms)
    if not isinstance(terms, kinds.UpstreamTenderTerms):
        return None
    if not terms.period_start <= day <= terms.period_end:
        return None
    low, high = terms.min_mwh(), terms.max_mwh()
    if high - low <= _MOVED:
        return None
    name = str(contract.contract_name or contract.contract_id)
    if day == today and terms.nomination == "day_ahead":
        assumptions.add(f"{name}: nominated the day before, so today's take stays as scheduled.")
        return None
    if terms.nomination == "day_ahead" and clock.nominated(hub, day):
        assumptions.add(
            f"{name}: nominated the day before, and the deadline for {day:%d %b} has passed, "
            "so that day's take stays as scheduled."
        )
        return None
    if day == today and clock.closed(hub, day):
        assumptions.add(
            f"{name}: the last re-nomination for today has passed, so today's take stays as "
            "scheduled."
        )
        return None
    said: list[str] = []
    if day == today:
        left = clock.share(hub, day)
        low = scheduled - max(scheduled - low, 0.0) * left
        high = scheduled + max(high - scheduled, 0.0) * left
        said.append(
            f"{name}: today's take can move only for the hours a re-nomination handed in now "
            "still changes, from two hours after the start of the next hour (the network "
            "code's lead time, taken as an assumption)."
        )
    low, high = round(low, 3), round(high, 3)
    if high - low <= _MOVED:
        return None
    said.append(
        f"{name}: the take is planned between {low:,.0f} and {high:,.0f} MWh a day ({{days}}), "
        "its swing."
    )
    lifting = None
    if terms.entry_cost_per_mwh:
        lifting = (float(terms.entry_cost_per_mwh), kinds.price_per_mwh(0.0, terms.price_unit)[1])
        said.append(
            f"{name}: its entry cost of {lifting[0]:g} {lifting[1]} per MWh is counted in what "
            "a take costs."
        )
    return _Swing(low, high, tuple(said), lifting)


def _lifted_before(session, contract_id: str, first: date, before: date) -> float | None:
    """What a contract delivered from ``first`` to the gas day before ``before``: allocated
    where the allocation is in, nominated where it is not. ``None`` unless every one of those
    gas days has a quantity on record (an unknown take is never taken as the daily quantity)."""

    from sqlalchemy import func

    from eurogas_nexus.db.models import ContractDeliveryRecord as Delivered

    quantity = func.coalesce(Delivered.allocated_mwh, Delivered.nominated_mwh)
    days, total = (
        session.query(func.count(quantity), func.sum(quantity))
        .filter(Delivered.contract_id == contract_id)
        .filter(Delivered.gas_day >= first)
        .filter(Delivered.gas_day < before)
        .one()
    )
    return float(total or 0.0) if int(days or 0) == (before - first).days else None


def obliged_share(contract: Any) -> tuple[Any, float] | None:
    """A tender's terms and the MWh a gas day owes of the share the contract obliges the firm
    to lift over its period; ``None`` where it states none above its daily least."""

    from eurogas_nexus.domain.contracts import kinds

    if contract is None:
        return None
    terms = kinds.terms_of(contract.contract_kind, contract.kind_terms)
    if not isinstance(terms, kinds.UpstreamTenderTerms) or not terms.offtake_obligation_pct:
        return None
    share = round(terms.dcq_mwh() * terms.offtake_obligation_pct / 100, 3)
    return (terms, share) if share > terms.min_mwh() + _MOVED else None


def _take_floors(
    session,
    swung: Mapping[str, Any],
    inflows: Sequence[Inflow],
    restrictions: Sequence[Restriction],
    assumptions: _Notes,
) -> list[TakeFloor]:
    """The share of its quantity a contract obliges the firm to lift, held over the plan's gas
    days together and not day by day (WB-20).

    ``swung`` is each inflow whose take is a choice on some gas day, with its contract. Each
    gas day of the contract's period owes the share of the daily quantity. What the gas days
    of the period before the plan lifted less, or more, than that comes from the delivery
    record (``contract_daily_deliveries``) and is spread evenly over the rest of the period:
    the plan's gas days carry their part of it. So the plan keeps the firm on a straight line
    to what the period obliges; leaving more for later, or catching up sooner, would be a bet
    on prices the plan does not hold.
    """

    floors: list[TakeFloor] = []
    for identity, contract in sorted(swung.items()):
        found = obliged_share(contract)
        if found is None:
            continue
        terms, share = found
        days = sorted(
            item.day
            for item in inflows
            if item.inflow_id == identity and terms.period_start <= item.day <= terms.period_end
        )
        if not days:
            continue
        name = str(contract.contract_name or contract.contract_id)
        first, last = days[0], days[-1]
        behind, carried = 0.0, 0.0
        if first > terms.period_start:
            lifted = _lifted_before(session, str(contract.contract_id), terms.period_start, first)
            if lifted is None:
                assumptions.add(
                    f"{name}: its takes before {first:%d %b} are not all on record, so the share "
                    "the contract obliges the firm to lift is counted from that gas day."
                )
            else:
                behind = share * (first - terms.period_start).days - lifted
                left = (terms.period_end - first).days + 1
                carried = behind * ((last - first).days + 1) / left
        floor = TakeFloor(
            identity,
            first,
            last,
            share,
            round(carried, 3),
            outage_relieves=bool(terms.field_outage_force_majeure),
            label=name,
        )
        floors.append(floor)
        whole = Book(
            CURRENCY, tuple(days), inflows=tuple(inflows), restrictions=tuple(restrictions)
        )
        asked, most = floor_owed(whole, floor)
        ran = ""
        if abs(behind) > _MOVED:
            ran = (
                f" Its takes before {first:%d %b} ran {abs(behind):,.0f} MWh "
                f"{'behind' if behind > 0 else 'ahead of'} that share"
            )
            if last < terms.period_end:
                ran += (
                    f", {'made up' if behind > 0 else 'used'} evenly over the rest of its "
                    f"period: {abs(carried):,.0f} MWh in these gas days"
                )
            ran += "."
        assumptions.add(
            f"{name}: its takes from {first:%d %b} to {last:%d %b} add up to at least "
            f"{min(asked, most):,.0f} MWh, which keeps the firm at the "
            f"{terms.offtake_obligation_pct:g}% of its daily quantity the contract obliges it "
            f"to lift over its period.{ran}"
        )
        if asked - most > _MOVED:
            assumptions.add(
                f"{name}: its most to {last:%d %b} leaves {asked - most:,.0f} MWh of that share "
                + (
                    "to make up later in its period."
                    if last < terms.period_end
                    else "not lifted by the end of its period."
                )
            )
    return floors


def _endable(
    session,
    caller,
    money: _Money,
    contracts: Mapping[str, Any],
    legs: Mapping[str, list],
    flows: Mapping[str, list[tuple[str, str, date, float, bool]]],
    days: list[date],
    today: date,
    assumptions: _Notes,
    left_out: _Notes,
) -> tuple[Endable, ...]:
    """The contracts of the book the firm may end early, each with what is known outside
    the plan: the first gas day without it, its fee, and what the rest of its term is worth
    after the plan's last gas day.

    ``flows`` are a contract's lines in the run: ``(side, flow id, gas day, MWh, priced)``.
    A contract with no terms for ending it recorded, with no end date, with a line or a
    month that has no price, or with no rate for its fee is named and not valued (AGENTS.md
    rule 19).
    """

    from calendar import monthrange

    from eurogas_nexus.domain.contracts import kinds

    found: list[Endable] = []
    unrecorded: list[str] = []
    for contract_id in sorted(contracts):
        contract = contracts[contract_id]
        ref = f"contract:{contract_id}"
        own, lines = legs.get(ref) or [], flows.get(ref) or []
        if not own and not lines:
            continue
        name = str(contract.contract_name or contract_id)
        terms = kinds.terms_of(contract.contract_kind, contract.kind_terms)
        ending = kinds.ending_of(terms, currency=contract.contract_price_currency)
        if ending is None:
            unrecorded.append(name)
            continue
        if any(leg.open_ended for leg in own):
            # Its price leg stops where the plan does, not where the contract does.
            left_out.add(
                f"{name}: ending it is not valued (it runs with no end date recorded, so "
                "the rest of its term has no value to compare)."
            )
            continue
        # Today's gas is nominated: the first gas day without the contract is tomorrow's at
        # the earliest.
        first = today + timedelta(days=max(ending.notice_days, 1))
        last = max([leg.last_gas_day for leg in own] + [line[2] for line in lines])
        if first > last:
            left_out.add(
                f"{name}: its term is over before a notice given today would run out; "
                "ending it is not valued."
            )
            continue
        inside = [line for line in lines if line[2] >= first]
        why = "its price is not read" if any(not line[4] for line in inside) else ""
        mwh = sum(line[3] for line in inside)
        after = 0.0
        lifting = getattr(terms, "entry_cost_per_mwh", None) or 0.0
        cursor = max(first, days[-1] + timedelta(days=1))
        while not why and cursor <= last:
            month_end = cursor.replace(day=monthrange(cursor.year, cursor.month)[1])
            leg = next(
                (item for item in own if item.first_gas_day <= cursor <= item.last_gas_day),
                None,
            )
            if leg is None:
                cursor = month_end + timedelta(days=1)
                continue
            # One month's price at a time, and no further than this leg runs.
            until = min(month_end, last, leg.last_gas_day)
            count = (until - cursor).days + 1
            bought = leg.mwh_per_day > 0
            price, reason = money.line_price(own, leg.hub, cursor)
            if price is None:
                price, reason = _formula_price(session, caller, money, contract, cursor, today)
            if price is not None and lifting and bought:
                rate = money.rate(kinds.price_per_mwh(0.0, terms.price_unit)[1], cursor)
                price = None if rate is None else price + float(lifting) * rate
                reason = "no rate held for its entry cost"
            mid = money.day_mid(leg.hub, cursor)
            rate = None if mid is None else money.rate(mid[1], cursor)
            if price is None:
                why = f"{reason} for {cursor:%b %Y}"
            elif mid is None or rate is None:
                why = f"no {leg.hub} price held for {cursor:%b %Y}"
            else:
                # Kept, a bought MWh is worth the hub's price less the contract's; a sold
                # one the contract's less the hub's. Ending gives that up.
                kept = (mid[0] * rate - price) * (1 if bought else -1)
                after -= kept * abs(leg.mwh_per_day) * count
                mwh += abs(leg.mwh_per_day) * count
            cursor = until + timedelta(days=1)
        rate = money.rate(ending.currency, today)
        if not why and rate is None:
            why = f"no {ending.currency}/{CURRENCY} rate held for its fee"
        if why:
            left_out.add(f"{name}: ending it is not valued ({why}).")
            continue
        found.append(
            Endable(
                contract_id=contract_id,
                label=name,
                first_day=first,
                last_day=last,
                notice_days=ending.notice_days,
                mwh=round(mwh, 3),
                fee=round((ending.fee + ending.fee_per_mwh * mwh) * rate, 2),
                after_plan=round(after, 2),
                drop=tuple((line[0], line[1], line[2]) for line in inside),
            )
        )
    if unrecorded:
        left_out.add(
            f"No terms for ending it early are recorded for {_names(unrecorded)}; "
            "ending a contract without them is not valued."
        )
    if len(found) > MAX_ENDINGS:
        left_out.add(
            f"Ending is valued for {MAX_ENDINGS} contracts a run; not valued this run: "
            f"{_names([item.label for item in found[MAX_ENDINGS:]])}."
        )
        found = found[:MAX_ENDINGS]
    if found:
        assumptions.add(
            "Ending a contract is valued beside the plan, never as a step of it: the plan "
            "without the contract from the gas day its notice runs out, what the rest of its "
            "term is worth after the plan's last gas day at the hub's month prices (at its "
            "full daily quantity, not discounted), less its recorded fee."
        )
    return tuple(found)


def _cash_out(
    session,
    money: _Money,
    hubs: Iterable[str],
    days: list[date],
    today: date,
    hub_books: Mapping[str, Mapping[str, float]],
    assumptions: _Notes,
    left_out: _Notes,
    memo: dict | None = None,
) -> tuple[list[CashOut], list[dict[str, Any]]]:
    """What an imbalance at each hub settles at, per gas day, as Gas days reads it.

    The system operator's newest published cash-out as of today where it is held, else the
    approved assumption set in force on the gas day (``gas_day.cash_out_assumption``): a
    premium a short position pays over the day's price and a discount a long one takes. The
    day's price is the middle of the hub's bid and ask, as the plan trades that day.
    """

    from eurogas_nexus.application.gas_day import _published_cash_out, cash_out_assumption
    from eurogas_nexus.domain.ontology.markets import quote_currency

    rows: list[CashOut] = []
    said: list[dict[str, Any]] = []
    memo = {} if memo is None else memo
    for hub in hubs:
        currency = quote_currency(hub)
        books = sorted(hub_books.get(hub, {}), key=lambda book: -hub_books[hub][book])
        published = _published_cash_out(session, hub, today)
        if published and published.get("currency") != currency:
            published = None
        first: dict[str, Any] | None = None
        for day in days:
            if published:
                found = {
                    "hub": hub,
                    "basis": "published",
                    "source": f"{published['source_system']}, gas day {published['gas_day']}",
                    "currency": currency,
                    "short_premium": float(published["short_premium"]),
                    "long_discount": float(published["long_discount"]),
                }
            else:
                held = cash_out_assumption(session, books, hub, day, memo=memo)
                if not held or "set" not in held:
                    if not books:
                        # No line of the book sits at this hub: nothing of it is settled there.
                        continue
                    left_out.on(
                        f"{hub}: no cash-out premium held for {{days}}; gas left long there "
                        "is not valued and firm gas is served ahead of everything else",
                        day,
                    )
                    continue
                found = {
                    "hub": hub,
                    "basis": "assumption",
                    "source": f"{held['set']} v{held['version']}",
                    "currency": currency,
                    "short_premium": held["short_premium"],
                    "long_discount": held["long_discount"],
                }
            bid, _bid_depth, _bid_basis = money.quote(hub, day, "bid")
            ask, _ask_depth, _ask_basis = money.quote(hub, day, "ask")
            rate = money.rate(currency, day)
            if bid is None or ask is None or rate is None:
                left_out.on(
                    f"{hub}: no price held for {{days}} to settle an imbalance at; gas left "
                    "long there is not valued",
                    day,
                )
                continue
            middle = (bid + ask) / 2
            short = found["short_premium"]
            long_ = found["long_discount"]
            rows.append(
                CashOut(
                    node=hub,
                    day=day,
                    long_price=(
                        None if long_ is None else round(max(middle - long_ * rate, 0.0), 6)
                    ),
                    short_price=None if short is None else round(middle + short * rate, 6),
                    label=hub,
                )
            )
            first = first or found
        if first is not None:
            said.append(first)
    if rows:
        assumptions.add(
            "Gas the plan cannot place or cover at a hub is left to cash-out, at the gas day's "
            "price less the discount when long and plus the premium when short: the system "
            "operator's newest published prices where held, else the approved assumption set."
        )
    return rows, said
