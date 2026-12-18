"""Trader mandates as limits of the whole-book plan (WB-19).

A hub trade the plan proposes is a trade a trader has to be allowed to make. The mandates risk
keeps (imported from the system of record, never edited here) say where each trader may deal
physical gas, how far out, and how large a net position a delivery month may carry. The run
reads them as it reads an outage: a hub no mandate in force allows is not traded and is named,
and at the others every plan stays inside the room the mandates leave per hub and delivery
month, counted as if the whole plan were dealt now.

A mandate's hedge band is not held against the plan. It is a rule on the paper held against a
position; the plan deals no paper (the hedges are shown beside it), and a gas day's sale at the
hub is how a hedge settled on that day's price is meant to end, so holding the band against it
would send gas to cash-out instead of the hub. The band is judged where it is today, on the
open legs (Portfolio > Limits).

The plan is the desk's, not one trader's, so the room at a hub is what its traders may still
deal there between them: mandates over separate books add up, and mandates that share a book
count once, at the larger room. A mandate that runs out, or whose tenor ends, inside a month's
planned gas days is left out of that month's room (the gas days it still covers stay open
through the others).

A mandate speaks for its own books. Where a book with lines at a hub is under no mandate on
record (an LNG book beside two gas traders' mandates), its gas is traded there too, and the
plan cannot tell one book's trade from another's at a hub: that hub is not held to the other
books' mandates, and the plan names the book so risk can record one. With no mandate on record
at all the plan is not limited, and says so.

Nothing here judges a position (``domain.risk.limits`` and Portfolio > Limits do): the run only
keeps its own proposals inside the rules already recorded. No model call (AGENTS rule 8).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date
from math import isinf
from types import SimpleNamespace
from typing import Any

from eurogas_quant.optimization.whole_book import TradeLimit

#: A plan's net trade this close to a limit stands at it (MWh), as a step's quantity does.
_AT = 0.5


@dataclass(frozen=True)
class Mandates:
    """The mandates on record with what each one's books hold, as one run reads them."""

    today: date
    #: Each mandate's usage (``domain.risk.limits.MandateUsage``).
    usages: tuple[Any, ...] = ()

    @property
    def recorded(self) -> bool:
        return bool(self.usages)

    @property
    def banded(self) -> bool:
        """Whether a mandate carries a hedge band (which the plan is not held to)."""

        return any(
            usage.mandate.min_hedge_ratio_pct is not None
            or usage.mandate.max_hedge_ratio_pct is not None
            for usage in self.usages
        )

    def unheld(self, books: Iterable[str]) -> list[str]:
        """The books among ``books`` that no mandate on record covers (none with no mandate on
        record at all: then nothing is held anywhere)."""

        if not self.usages:
            return []
        covered = {book for usage in self.usages for book in usage.mandate.book_ids}
        return sorted(set(books) - covered)

    def allowing(self, hub: str, day: date) -> list[Any]:
        """The usages of the mandates that let physical gas be dealt at ``hub`` for ``day``."""

        from eurogas_nexus.domain.risk.limits import allows_physical

        return [
            usage
            for usage in self.usages
            if allows_physical(usage.mandate, hub, day, today=self.today)
        ]

    def allows(self, hub: str, day: date) -> bool:
        """Whether the plan may trade at ``hub`` for ``day``: always with no mandate on record."""

        return not self.usages or bool(self.allowing(hub, day))

    def limits(self, hub: str, days: Iterable[date]) -> list[TradeLimit]:
        """The room for the plan's trades at ``hub``, one limit per delivery month of ``days``
        (the gas days a trade is planned there). A month no rule holds has none."""

        from eurogas_nexus.domain.risk.limits import trade_room

        months: dict[str, list[date]] = {}
        for day in sorted(days):
            months.setdefault(f"{day.year:04d}-{day.month:02d}", []).append(day)
        found: list[TradeLimit] = []
        for month, planned in months.items():
            usages = self.allowing(hub, planned[-1])
            if not usages:
                continue
            bought = sold = 0.0
            for group in _sharing_a_book(usages):
                rooms = [trade_room(usage, hub, month) for usage in group]
                bought += max(room[0] for room in rooms)
                sold += max(room[1] for room in rooms)
            if isinf(bought) and isinf(sold):
                continue
            found.append(
                TradeLimit(
                    node=hub,
                    first_day=planned[0],
                    last_day=planned[-1],
                    most_bought_mwh=None if isinf(bought) else round(max(bought, 0.0), 3),
                    most_sold_mwh=None if isinf(sold) else round(max(sold, 0.0), 3),
                    label=month,
                )
            )
        return found

    def digest_rows(self, days: Iterable[date]) -> list[list]:
        """Each mandate's terms and what its books hold in the delivery months of ``days``,
        for the digest of the book the run re-plans on: a mandate imported, changed or run
        out, or a deal that moves a month's position, changes the room the plan has."""

        months = {f"{day.year:04d}-{day.month:02d}" for day in days}
        return sorted(
            [
                usage.mandate.mandate_id,
                sorted(usage.mandate.book_ids),
                sorted(hub.upper() for hub in usage.mandate.hubs),
                usage.mandate.max_net_mwh_per_month,
                usage.mandate.max_tenor_months,
                bool(usage.mandate.physical_allowed),
                sorted(item.casefold() for item in usage.mandate.instruments),
                usage.mandate.min_hedge_ratio_pct,
                usage.mandate.max_hedge_ratio_pct,
                str(usage.mandate.valid_until or ""),
                sorted(
                    [hub, month, round(net, 3)]
                    for (hub, month), net in usage.net.items()
                    if month in months
                ),
            ]
            for usage in self.usages
        )


def _sharing_a_book(usages: Sequence[Any]) -> list[list[Any]]:
    """``usages`` in groups whose mandates share a book, directly or through another."""

    groups: list[tuple[set[str], list[Any]]] = []
    for usage in usages:
        books = set(usage.mandate.book_ids)
        joined: list[Any] = [usage]
        rest = []
        for held, members in groups:
            if books and held & books:
                books |= held
                joined = members + joined
            else:
                rest.append((held, members))
        groups = [*rest, (books, joined)]
    return [members for _books, members in groups]


def read_mandates(session, inputs, today: date) -> Mandates:
    """The mandates on record against the open legs of ``inputs`` (the run's ladder read).

    An evergreen contract's leg is counted to the end of the gas year, as the limits screen
    counts it, however short the run's own horizon is.
    """

    from eurogas_nexus.application.limits_service import (
        books_elsewhere,
        mandate_legs,
        mandate_of,
    )
    from eurogas_nexus.db.models import TraderMandateRecord
    from eurogas_nexus.domain.risk.limits import gas_year_end, mandate_usage

    records = session.query(TraderMandateRecord).order_by(TraderMandateRecord.mandate_id).all()
    if not records:
        return Mandates(today=today)
    year_end = gas_year_end(today)
    whole = SimpleNamespace(
        orders=inputs.orders,
        legs=[
            replace(leg, last_gas_day=max(leg.last_gas_day, year_end)) if leg.open_ended else leg
            for leg in inputs.legs
        ],
    )
    legs = mandate_legs(whole, today)
    return Mandates(
        today=today,
        usages=tuple(
            mandate_usage(
                mandate_of(record),
                legs,
                today=today,
                books_elsewhere=books_elsewhere(records, record),
            )
            for record in records
        ),
    )


def book_names(session, unheld: dict[str, list[str]], traded: Iterable[str]) -> list[str]:
    """What the plan says of each book under no mandate: the hubs among ``traded`` it has lines
    at, where the plan's trades are therefore not held to a mandate."""

    from eurogas_nexus.db.models import TradingBookRecord

    planned = set(traded)
    hubs_of: dict[str, list[str]] = {}
    for hub in sorted(unheld):
        if hub in planned:
            for book in unheld[hub]:
                hubs_of.setdefault(book, []).append(hub)
    if not hubs_of:
        return []
    names = dict(
        session.query(TradingBookRecord.book_id, TradingBookRecord.name).filter(
            TradingBookRecord.book_id.in_(sorted(hubs_of))
        )
    )
    return [
        f"Book {names.get(book) or book} has lines at {', '.join(hubs)} and no trader's mandate "
        "on record: hub trades there are not held to one."
        for book, hubs in sorted(hubs_of.items())
    ]


def binding(limits: Sequence[TradeLimit], plan_days: Iterable[Any]) -> dict[tuple[str, date], str]:
    """Per node and gas day whose limit a plan has used up: the side that is full (``buy`` or
    ``sell``). ``plan_days`` are a plan's days (each with ``day``, ``buys``, ``sells``)."""

    net: dict[int, float] = {}
    where: dict[tuple[str, date], int] = {}
    days = list(plan_days)
    for index, limit in enumerate(limits):
        for day in days:
            if not limit.first_day <= day.day <= limit.last_day:
                continue
            where[(limit.node, day.day)] = index
            net[index] = (
                net.get(index, 0.0)
                + sum(mwh for node, mwh in day.buys if node == limit.node)
                - sum(mwh for node, mwh in day.sells if node == limit.node)
            )
    full: dict[int, str] = {}
    for index, limit in enumerate(limits):
        traded = net.get(index, 0.0)
        if limit.most_bought_mwh is not None and traded >= limit.most_bought_mwh - _AT:
            full[index] = "buy"
        elif limit.most_sold_mwh is not None and -traded >= limit.most_sold_mwh - _AT:
            full[index] = "sell"
    return {key: full[index] for key, index in where.items() if index in full}


__all__ = ["Mandates", "binding", "book_names", "read_mandates"]
