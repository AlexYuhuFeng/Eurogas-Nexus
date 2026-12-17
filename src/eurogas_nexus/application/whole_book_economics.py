"""Whole-book economic pricing, fees, financing, and flexibility-hurdle helpers.

Extracted from :mod:`eurogas_nexus.application.whole_book_run` so pricing, FX conversion,
trading fee, financing discount, and flexibility hurdle logic can be maintained and tested
independently while keeping full backward-compatible re-exports on ``whole_book_run``.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from typing import Any

from eurogas_nexus.optimization.whole_book import Inflow, Store, Worth

CURRENCY = "EUR"
#: The approved assumption that holds what trading one MWh at a hub costs in fees.
TRADE_FEE_KEY = "trading.fee"
#: The approved assumption that holds what money costs the organisation, in % a year.
FINANCING_KEY = "financing.rate"
#: The firm's approved carbon price (EUR a tonne of CO2).
CARBON_KEY = "carbon.eua_price"
#: The approved assumption that holds what using a right the book could keep for later
#: (held storage, a contract's swing, take-or-pay room) has to earn first, per MWh.
MINIMUM_GAIN_KEY = "flexibility.minimum_gain"
_GJ_PER_MWH = 3.6
_MOVED = 0.5  # MWh: a planned quantity this close to the scheduled one is the same


def _digest(document: Any) -> str:
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def _names(names: list[str], limit: int = 6) -> str:
    shown = ", ".join(names[:limit])
    return shown if len(names) <= limit else f"{shown} and {len(names) - limit} more"


def _span(first: date, last: date) -> str:
    if first == last:
        return f"{first:%d %b}"
    return f"{first:%d %b} to {last:%d %b}"


def _day_spans(days: Iterable[date]) -> str:
    """Gas days in words: ``18 Nov``, ``18 Nov to 30 Nov``, ``17 Nov, 19 Nov to 21 Nov``."""

    spans: list[list[date]] = []
    for day in sorted(set(days)):
        if spans and day == spans[-1][1] + timedelta(days=1):
            spans[-1][1] = day
        else:
            spans.append([day, day])
    return ", ".join(_span(first, last) for first, last in spans)


class _Notes:
    """Sentences said once each, in the order first said.

    A sentence that holds on several gas days is said once, for the days it holds on.
    """

    def __init__(self) -> None:
        self._seen: dict[str, list[date] | None] = {}

    def add(self, text: str) -> None:
        self._seen.setdefault(text, None)

    def on(self, text: str, day: date) -> None:
        """Say ``text`` for one gas day; ``{days}`` in it becomes every day it was said on."""

        days = self._seen.setdefault(text, [])
        if days is not None and day not in days:
            days.append(day)

    def items(self) -> list[str]:
        return [
            text if days is None else text.replace("{days}", _day_spans(days))
            for text, days in self._seen.items()
        ]


def _lines(view, days: Iterable[date]):
    """Every desk line of the horizon: ``(day, line)``, another owner's gas left out."""

    for day in days:
        for hub in sorted(view.balances.get(day, {})):
            for line in view.balances[day][hub].lines:
                if line.owner or line.mwh <= 0:
                    continue
                yield day, line


def _leg_prices(inputs) -> dict[str, list]:
    legs: dict[str, list] = defaultdict(list)
    for leg in inputs.legs:
        if leg.from_cargo or not leg.reference:
            continue
        trade = leg.kind == "financial" or leg.source in {"trade", "capture"}
        legs[f"{'trade' if trade else 'contract'}:{leg.reference}"].append(leg)
    return legs


#: What priced a hub's gas day in a plan (``price_basis`` of a step), narrowest first: its
#: own quote, the weekend strip, the balance of month, the calendar month (``_Money``).
PRICE_BASES = ("gas day", "weekend", "balance of month", "month")


def _wider(*bases: str) -> str:
    """The widest product among the bases of one figure (its bid and its ask)."""

    return max(bases, key=lambda basis: PRICE_BASES.index(basis) if basis in PRICE_BASES else 0)


def _no_own_price(bases: set[str], month_in_delivery: bool) -> str:
    """The assumption a plan states for gas days priced from a wider product than their own."""

    if bases == {"month"}:
        said = "A gas day with no price of its own is planned at the month's price."
    else:
        names = {"weekend": "the weekend", "balance of month": "the balance of the month",
                 "month": "the month"}
        said = (
            "A gas day with no price of its own is planned at the price of the shortest "
            "product quoted that delivers it ("
            + ", else ".join(names[item] for item in PRICE_BASES if item in bases)
            + "), one price for each of its gas days."
        )
    if month_in_delivery:
        said += " A month already in delivery no longer trades: its price is its last close."
    return said


def _stated_depth_said(simulated: set[bool]) -> str:
    """The assumption a plan states where a quote's stated tradable depth caps a hub trade."""

    said = (
        "Where a quote states what can be traded over the gas day at about its price, a hub "
        "trade is planned up to that depth at the quoted price, not only the size shown at "
        "the best price"
    )
    if simulated == {True}:
        return said + "; the simulated quotes' depth is the demo market's stated depth by hub "\
            "and product, not a venue's."
    if True in simulated:
        return said + "; a simulated quote's depth is the demo market's stated depth by hub "\
            "and product, not a venue's."
    return said + "."


class _Money:
    """Prices and FX of one run, read from the valuation snapshot."""

    def __init__(self, reader) -> None:
        from eurogas_nexus.domain.valuation.periods import DeliveryPeriod

        self._reader = reader
        self._period = DeliveryPeriod
        self._rates: dict[tuple[str, date], float | None] = {}
        #: Per ``(hub, gas day, side)`` whose depth is the quote's stated tradable depth for the
        #: gas day (``feed.TRADABLE_DEPTH_KEYS``), not the size at the touch: whether the quote
        #: stating it is simulated.
        self.stated_depth: dict[tuple[str, date, str], bool] = {}

    def rate(self, currency: str, day: date) -> float | None:
        """EUR per one unit of ``currency`` for the gas day, or ``None`` when not held."""

        currency = (currency or "").upper()
        if currency == CURRENCY:
            return 1.0
        key = (currency, day)
        if key not in self._rates:
            item = self._reader.fx(currency, CURRENCY, self._period.gas_day(day))
            self._rates[key] = None if item.value is None else float(item.value)
        return self._rates[key]

    def _priced(self, hub: str, day: date, side: str):
        """``(input, basis)``: the price of the most specific product held that delivers the
        gas day, as a desk trades it (owner, 2026-12-13).

        The gas day's own quote (within-day, day-ahead, a gas-day quote); else the narrowest
        strip that delivers it, the weekend before the balance of month, at the strip's one
        price; else the calendar month's price (for a month already in delivery, its last
        close). ``basis`` is one of :data:`PRICE_BASES`.
        """

        item = self._reader.price(hub, self._period.gas_day(day), side)
        if item.value is not None:
            return item, "gas day"
        item = self._reader.strip_price(hub, day, side)
        if item.value is not None:
            return item, str((item.detail or {}).get("strip") or "month")
        return self._reader.price(hub, self._period.month(day.year, day.month), side), "month"

    def quote(self, hub: str, day: date, side: str) -> tuple[float | None, float | None, str]:
        """``(EUR per MWh, depth in MWh, basis)`` of one side at a hub for a gas day.

        The depth is the tradable depth the quote states for a gas day where it holds one
        (``feed.TRADABLE_DEPTH_KEYS``, noted in :attr:`stated_depth`), else its stated quantity
        a gas day; a strip's or a month's as a gas day's (every intake stores a quote's quantity
        per gas day).
        """

        item, basis = self._priced(hub, day, side)
        if item.value is None or not item.currency:
            return None, None, basis
        rate = self.rate(item.currency, day)
        if rate is None:
            return None, None, basis
        depth = (item.detail or {}).get("depth_mwh")
        held = float(depth) if isinstance(depth, int | float) and depth > 0 else None
        if held is not None and (item.detail or {}).get("depth_basis") == "stated tradable depth":
            self.stated_depth[(hub, day, side)] = item.input_class == "simulated"
        return float(item.value) * rate, held, basis

    def carbon(self) -> tuple[float, str] | None:
        """EUR per tonne of CO2 and where it was read, or ``None`` when none is approved.

        The firm's approved carbon price. The price book the snapshot reads holds energy
        prices only, so an EU allowance settlement the firm holds is not read here, and no
        standard figure ever stands in for it.
        """

        approved = self._reader.assumption(CARBON_KEY)
        if not approved.held or approved.value is None:
            return None
        detail = approved.detail or {}
        name, version = detail.get("set_name"), detail.get("version")
        said = "the approved carbon price" + (f" ({name} v{version})" if name and version else "")
        return float(approved.value), said

    def day_mid(self, hub: str, day: date) -> tuple[float, str, str] | None:
        """The middle of a hub's bid and ask for a gas day: ``(per MWh, currency, basis)``.

        The gas day's own bid and ask where both are held, else the narrowest strip's that
        delivers it (weekend, balance of month), else the month's (as the plan trades that
        day); ``None`` when none is held.
        """

        readers = (
            lambda side: self._reader.price(hub, self._period.gas_day(day), side),
            lambda side: self._reader.strip_price(hub, day, side),
            lambda side: self._reader.price(hub, self._period.month(day.year, day.month), side),
        )
        for read, basis in zip(readers, ("gas day", None, "month"), strict=True):
            sides = [read(side) for side in ("bid", "ask")]
            if any(item.value is None or not item.currency for item in sides):
                continue
            if sides[0].currency != sides[1].currency:
                continue
            if basis is None:
                kinds = {(item.detail or {}).get("strip") for item in sides}
                windows = {
                    ((item.detail or {}).get("window_start"), (item.detail or {}).get("window_end"))
                    for item in sides
                }
                if len(windows) != 1:
                    continue  # bid and ask of two strips: no one middle
                basis = str(kinds.pop())
            mid = (float(sides[0].value) + float(sides[1].value)) / 2
            return mid, str(sides[0].currency), basis
        return None

    def line_price(self, legs: list, hub: str, day: date) -> tuple[float | None, str]:
        """A contract's or trade's price in EUR per MWh on the day, or why there is none."""

        from eurogas_nexus.domain.ontology.markets import quote_currency

        leg = next((item for item in legs if item.first_gas_day <= day <= item.last_gas_day), None)
        if leg is None:
            return None, "no price recorded"
        if leg.index_hub:
            return None, f"priced at the {leg.index_hub} index"
        if leg.price_native is not None and leg.price_currency:
            amount, currency = float(leg.price_native), leg.price_currency
        elif leg.price is not None:
            amount, currency = float(leg.price), quote_currency(leg.hub or hub)
        else:
            return None, "no price recorded"
        rate = self.rate(currency, day)
        if rate is None:
            return None, f"no {currency}/{CURRENCY} rate held"
        return amount * rate, ""


class _TradeFees:
    """What trading one MWh at a hub costs in fees (exchange, clearing, broker), per gas day.

    Read from the approved assumption set in force on the gas day (``trading.fee``): the set
    of the hub's own books first, the book with most gas there first, then the organisation's.
    A hub with no fee held is traded at its quote and named; a fee is never estimated.
    """

    def __init__(
        self, session, money: _Money, hub_books: Mapping[str, Mapping[str, float]]
    ) -> None:
        self._session, self._money = session, money
        self._books = {
            hub: sorted(found, key=lambda book: (-found[book], book))
            for hub, found in hub_books.items()
        }
        #: Approved versions per book, shared with the cash-out read of the same run.
        self.memo: dict = {}
        self._found: dict[tuple[str, date], tuple[float, dict[str, Any] | None, str]] = {}
        #: Per hub the plan trades at, the first fee counted: ``{"hub", "source",
        #: "currency", "fee"}`` in the fee's own currency per MWh.
        self.said: list[dict[str, Any]] = []
        self._not_held: dict[str, list[date]] = defaultdict(list)
        self._no_rate: dict[tuple[str, str], list[date]] = defaultdict(list)

    def _read(self, hub: str, day: date) -> tuple[float, dict[str, Any] | None, str]:
        from eurogas_nexus.db.repositories.commercial_assumptions import (
            approved_versions,
            in_force_version,
        )
        from eurogas_nexus.domain.ontology.markets import quote_currency

        for book in [*self._books.get(hub, ()), None]:
            key = ("versions", book)
            try:
                if key not in self.memo:
                    self.memo[key] = approved_versions(self._session, book_id=book)
                resolved = in_force_version(self.memo[key], day)
            except Exception:  # noqa: BLE001 - no assumption store: not estimated
                return 0.0, None, "not held"
            if resolved is None:
                continue
            version = resolved[1]
            value = version.value(TRADE_FEE_KEY)
            if value is None:
                continue
            currency = (value.currency or quote_currency(hub)).upper()
            basis = {
                "hub": hub,
                "source": f"{version.name} v{version.version}",
                "currency": currency,
                "fee": float(value.value),
            }
            rate = self._money.rate(currency, day)
            if rate is None:
                return 0.0, basis, "no rate"
            return float(value.value) * rate, basis, ""
        return 0.0, None, "not held"

    def at(self, hub: str, day: date) -> float:
        """The fee in EUR per MWh at the hub for the gas day; 0 where none can be counted."""

        if (hub, day) not in self._found:
            self._found[(hub, day)] = self._read(hub, day)
        return self._found[(hub, day)][0]

    def traded(self, hub: str, day: date) -> float:
        """The fee for a gas day the plan may trade the hub on; what is missing is noted."""

        fee = self.at(hub, day)
        _fee, basis, missing = self._found[(hub, day)]
        if missing == "not held":
            self._not_held[hub].append(day)
        elif missing:
            self._no_rate[(hub, basis["currency"])].append(day)
        elif not any(item["hub"] == hub for item in self.said):
            self.said.append(basis)
        return fee

    def say(self, assumptions: _Notes, left_out: _Notes) -> None:
        """Name the fees counted and the hubs traded with none, hubs alike said together."""

        counted: dict[tuple[str, float, str], list[str]] = defaultdict(list)
        for item in self.said:
            counted[(item["currency"], item["fee"], item["source"])].append(item["hub"])
        if counted:
            parts = "; ".join(
                f"{currency} {fee:g} a MWh at {_names(sorted(hubs))} ({source})"
                for (currency, fee, source), hubs in counted.items()
            )
            assumptions.add(
                "A hub trade counts the fee to trade, on what is bought and on what is sold, "
                f"from the approved assumption set: {parts}."
            )
        missing: dict[tuple[date, ...], list[str]] = defaultdict(list)
        for hub, days in sorted(self._not_held.items()):
            missing[tuple(days)].append(hub)
        for days, hubs in missing.items():
            left_out.add(
                f"No fee to trade is held for {_names(hubs)} on {_day_spans(days)}; trades "
                "there are counted at the quote."
            )
        for (hub, currency), days in sorted(self._no_rate.items()):
            left_out.add(
                f"{hub}: its fee to trade is recorded in {currency} and no "
                f"{currency}/{CURRENCY} rate is held for {_day_spans(days)}; trades there are "
                "counted at the quote."
            )


class _Financing:
    """What money paid for a later gas day is worth against money paid for the first.

    What a gas day settles is taken as paid on the 20th of the month after it (the payment
    date the valuation discounts to), so the plan's money falls on one payment date per
    delivery month, and the stock left at the end on the payment date of the gas day after
    the last. Money paid later counts for less by the organisation's financing rate over the
    days between the two dates (simple interest, actual days over 365), read from the
    approved assumption set (``financing.rate``). With no rate approved nothing is counted
    and the plan says so: a benchmark is never put in its place.
    """

    def __init__(self, reader, days: Sequence[date], *, stock: bool) -> None:
        from eurogas_nexus.domain.portfolio.mtm_valuation import payment_date

        def paid(day: date) -> date:
            return payment_date(f"{day:%Y-%m}")

        self._first = paid(days[0])
        after = days[-1] + timedelta(days=1)
        # Per later payment date: the gas days paid then, and whether the stock left is.
        self._later: dict[date, list[date]] = defaultdict(list)
        for day in days:
            if paid(day) > self._first:
                self._later[paid(day)].append(day)
        self._ending = paid(after) if stock and paid(after) > self._first else None
        if self._ending is not None:
            self._later.setdefault(self._ending, [])
        #: What the engine counts each later gas day's money at; empty where nothing waits.
        self.worth: tuple[Worth, ...] = ()
        self.said: dict[str, Any] = {}
        self._missing = False
        if not self._later:
            return
        try:
            rate = reader.assumption(FINANCING_KEY)
        except Exception:  # noqa: BLE001 - no assumption store: not estimated
            rate = None
        if rate is None or not rate.held or rate.value is None:
            self._missing = True
            return
        pct = float(rate.value)
        if pct == 0.0:
            return
        worth: list[Worth] = []
        later: list[dict[str, Any]] = []
        for on, found in sorted(self._later.items()):
            waited = (on - self._first).days
            factor = round(1.0 / (1.0 + pct / 100.0 * waited / 365.0), 10)
            worth.extend(Worth(day, factor) for day in found)
            if on == self._ending:
                worth.append(Worth(after, factor))
            later.append(
                {
                    "paid_on": on.isoformat(),
                    "days_later": waited,
                    "worth": factor,
                    "gas_days": [found[0].isoformat(), found[-1].isoformat()] if found else [],
                    "closing_stock": on == self._ending,
                }
            )
        self.worth = tuple(sorted(worth, key=lambda item: item.day))
        self.said = {
            "rate_pct": pct,
            "source": f"{rate.detail.get('set_name', '')} v{rate.detail.get('version', '')}",
            "first_paid_on": self._first.isoformat(),
            "later": later,
        }

    def _what(self, on: date) -> str:
        found = self._later[on]
        parts = ([_day_spans(found)] if found else []) + (
            ["the stock left at the end"] if on == self._ending else []
        )
        return (
            f"{' and '.join(parts)}, paid on {on:%d %b}, {(on - self._first).days} days after "
            f"{self._first:%d %b}"
        )

    def say(self, assumptions: _Notes, left_out: _Notes) -> None:
        """Say what the later money counts for, or that no rate is approved to count it."""

        if self._missing:
            left_out.add(
                "No financing rate is approved, so money paid later counts in full: "
                + "; ".join(self._what(on) for on in sorted(self._later))
                + "."
            )
        elif self.said:
            parts = "; ".join(
                f"{(1.0 - item['worth']) * 100:.2f}% less for "
                f"{self._what(date.fromisoformat(item['paid_on']))}"
                for item in self.said["later"]
            )
            assumptions.add(
                "Money paid later counts for less, at the financing rate of "
                f"{self.said['rate_pct']:g}% a year ({self.said['source']}): {parts}. A gas "
                "day is taken as paid on the 20th of the month after it."
            )


def _minimum_gain(
    reader,
    money: _Money,
    first: date,
    inflows: Sequence[Inflow],
    stores: Sequence[Store],
    tanks: bool,
    assumptions: _Notes,
    left_out: _Notes,
) -> tuple[list[Inflow], list[Store], dict[str, Any]]:
    """The takes and the held stores with the minimum gain their use has to earn first.

    Held storage, a contract's swing and its take-or-pay room are rights the desk could also
    keep for a later, better moment; the plan holds no view of that later worth. The desk
    states it as one figure per MWh, the organisation's approved minimum gain
    (``flexibility.minimum_gain``): the plan moves a take off its schedule, or gas into or
    out of held storage, only where that earns more, and counts the figure against the plan
    for each MWh so used. With none approved nothing is counted, and the plan says so: a
    standard figure is never put in its place. Storage on offer and a cargo's send-out from
    the terminal's tank are not held to it (WB-24).
    """

    def swings(item: Inflow) -> bool:
        return (
            item.priced
            and item.scheduled_mwh is not None
            and item.maximum_mwh - item.minimum_mwh > _MOVED
        )

    takes = any(swings(item) for item in inflows)
    held = any(store.level == "held" for store in stores)
    if not takes and not held:
        return list(inflows), list(stores), {}
    rights = " and ".join(
        part
        for part in (
            "held storage" if held else "",
            "a contract's swing and take-or-pay room" if takes else "",
        )
        if part
    )
    try:
        approved = reader.assumption(MINIMUM_GAIN_KEY)
    except Exception:  # noqa: BLE001 - no assumption store: not estimated
        approved = None
    if approved is None or not approved.held or approved.value is None:
        left_out.add(
            f"No minimum gain is approved, so the plan uses {rights} wherever that earns "
            "anything at all."
        )
        return list(inflows), list(stores), {}
    value = float(approved.value)
    currency = (approved.currency or CURRENCY).upper()
    rate = money.rate(currency, first)
    if rate is None:
        left_out.add(
            f"The minimum gain is approved in {currency} and no {currency}/{CURRENCY} rate "
            f"is held, so none is counted: the plan uses {rights} wherever that earns "
            "anything at all."
        )
        return list(inflows), list(stores), {}
    per_mwh = round(value * rate, 6)
    if per_mwh <= 0:
        return list(inflows), list(stores), {}
    detail = approved.detail or {}
    source = f"{detail.get('set_name', '')} v{detail.get('version', '')}".strip()
    once = ", or ".join(
        part
        for part in (
            "a MWh put into storage and taken out again" if held else "",
            "a MWh a take gives up on one gas day and makes up on another" if takes else "",
        )
        if part
    )
    assumptions.add(
        f"The plan uses {rights} only where a MWh earns more than the approved minimum gain "
        f"of {value:g} {currency} a MWh ({source}); {once}{',' if held and takes else ''} "
        "counts it once. The plan's value, "
        "and what a step is worth, are what is left after it."
        + (" A cargo's send-out from the terminal's tank is not held to it." if tanks else "")
    )
    return (
        [
            replace(item, minimum_gain_per_mwh=per_mwh) if item.scheduled_mwh is not None else item
            for item in inflows
        ],
        [
            replace(store, minimum_gain_per_mwh=per_mwh) if store.level == "held" else store
            for store in stores
        ],
        {"per_mwh": per_mwh, "value": value, "currency": currency, "source": source},
    )
