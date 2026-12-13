"""Position ladder: physical and financial positions by hub and delivery month.

A desk with upstream supply, cargoes and hub sales alongside screen hedges needs one
table that answers "how long or short am I, where and when, and how much of it is
hedged". Physical legs (contracted daily quantities) and financial legs (filled screen
trades) are spread over the gas days they deliver and summed per hub and calendar month
of the gas day. Long is positive.

Volume and price exposure are kept apart. A contract priced at a hub index (TTF month-ahead
plus a premium) delivers its volume, but its flat-price exposure is handed to the index: the
leg sits on the ladder as physical volume and as an equal and opposite ``index_mwh`` at the
index's hub and month. ``price_exposure_mwh`` (physical + index + financial) is what moves
with the flat price; it is what the hedge ratio, the tenor exposure, the shock scenario and
VaR act on. An index on the delivery hub leaves no flat-price exposure (its premium is fixed
and is valued in the mark-to-market); an index on another hub leaves the basis between the
two hubs. Averaging and fixing-lag risk of the index (the month before delivery against the
delivery month) is not decomposed, and a formula on oil or Henry Hub stays flat-price
exposure at the delivery hub (its other leg is not a European hub price).

Mark-to-market uses one price per hub and month when given. Value at risk is historical
simulation: the net position per hub times each observed daily change of that hub's price,
summed across hubs per day, and the loss at the chosen percentile. It is an indicator of
price risk on the open position, not a risk-system VaR: volume, basis, shape and credit risk
are not included, and that is stated with every result.

That flat-hub method cannot value a hub long in one month and short in another (a calendar
spread): it refuses with ``VAR_OFFSETTING_MONTHS``. Given each held month's own contract
history (``daily_closes_by_hub_tenor``), ``ladder_report`` runs full-curve filtered
historical simulation instead (``domain/risk/curve_var``, PR #81), which values the months
one by one; where that history is too short, or stale (a held month in delivery, whose
contract has stopped trading), it runs the flat-hub method and says so in ``var_method`` and
``var_method_fallback`` (review 2026-12-03, finding 4; PR #90 review, B1).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING

from eurogas_nexus.domain.market.delivery_split import DeliverySplit
from eurogas_nexus.domain.market.returns import Contract, contract_move
from eurogas_nexus.domain.ontology.markets import quote_currency
from eurogas_nexus.domain.ontology.notes import declare, note
from eurogas_nexus.domain.portfolio.mtm_valuation import ForwardValuation

if TYPE_CHECKING:  # NumPy is imported only when VaR runs (``ladder_report``).
    from eurogas_nexus.domain.risk.curve_var import CurveVarResult

INDICATIVE_PRICE_RISK_ONLY = declare(
    "INDICATIVE_PRICE_RISK_ONLY",
    "Indicative: price risk on the open position only; volume, basis, shape and credit risk "
    "are not included. Not a substitute for the risk system.",
)
LEG_MONTHS_NOT_VALUED = declare(
    "LEG_MONTHS_NOT_VALUED", "{count} leg-months have no mark or no price and are not valued."
)
VAR_OFFSETTING_MONTHS = declare(
    "VAR_OFFSETTING_MONTHS",
    "VaR unavailable: offsetting delivery months at {hubs} require tenor-level price history. "
    "Gross tenor exposure and a tenor shock scenario are shown instead.",
)
VAR_TENOR_HISTORY_STALE = declare(
    "VAR_TENOR_HISTORY_STALE",
    "VaR not given: the delivery months held share no close after {closes_to}, while the "
    "newest close is {newest_close} ({series} in delivery or no longer trading).",
)
VAR_SHORT_HISTORY = declare(
    "VAR_SHORT_HISTORY",
    "VaR needs at least {minimum} daily price changes on every hub held; {count} available: "
    "not enough history.",
)

#: The fewest one-day scenarios a 95 % historical VaR is given on: one year of trading days.
#: Below it the 5 % tail holds too few days to be a quantile (with 20-39 days the "95 % VaR"
#: was the single worst day), so the read says "not enough history" instead of a number.
VAR_MIN_OBSERVATIONS = 250

#: Leg sources that come from the firm's cargoes in transit, not from a contract or a trade.
CARGO_SOURCES = frozenset({"cargo_plan", "cargo_hedge"})

#: Longest gap between two closes that still counts as one day's move: a weekend plus a
#: holiday (Friday to Tuesday). A longer gap is missing data, not a one-day scenario.
MAX_VAR_GAP_DAYS = 4

#: VaR methods ``ladder_report`` names in ``var_method``.
VAR_METHOD_FLAT_HUB = "hs_flat_hub"

#: Why full-curve VaR was attempted and not given (``var_method_fallback.reason``): a held
#: hub-month has no close history of its own contract; the held hub-months share fewer one-day
#: moves than ``VAR_MIN_OBSERVATIONS``; a held hub has no FX rate to the reporting currency;
#: the history is stale: a held month is in delivery (its contract stopped trading) or the
#: last day common to the held months is more than ``MAX_VAR_GAP_DAYS`` behind the newest
#: close (``curve_var.CURVE_REFUSAL_STALE``).
CURVE_FALLBACK_NO_TENOR_HISTORY = "tenor_history_missing"
CURVE_FALLBACK_SHORT_HISTORY = "tenor_history_short"
CURVE_FALLBACK_NO_FX = "fx_rate_missing"
CURVE_FALLBACK_STALE = "tenor_history_stale"


def _single_currency(hubs: Iterable[str]) -> None:
    """Refuse adding hubs that quote in different currencies when no FX table is given."""

    currencies = {quote_currency(hub.upper()) for hub in hubs}
    if len(currencies) > 1:
        raise ValueError(
            "hubs quote in different currencies ("
            + ", ".join(sorted(currencies))
            + "); pass fx_by_hub to value them in one reporting currency"
        )

#: Gas days run 06:00 to 06:00 local; the ladder works in whole gas days by their start date.


@dataclass(frozen=True)
class PositionLeg:
    """One physical contract or one financial trade, in MWh per gas day."""

    kind: str  # "physical" or "financial"
    hub: str
    first_gas_day: date
    last_gas_day: date  # inclusive
    #: Long positive, short negative. A leg with ``delivery`` holds its average here (total
    #: over gas days); what it delivers on a given day is :meth:`mwh_on`.
    mwh_per_day: float
    price: float | None = None  # contract or trade price, in the hub's ladder currency/MWh
    reference: str = ""
    book_id: str = ""  # trading book; "" while unassigned
    open_ended: bool = False  # evergreen contract ("2025+"): runs to the horizon, renews yearly
    #: Where the leg comes from: "contract", "trade", "capture" (a deal captured from an
    #: exchange export or by hand), "cargo_plan" (a firm cargo's send-out by
    #: gas day) or "cargo_hedge" (a hedge the desk recorded against a cargo); "" when not said.
    source: str = ""
    #: The leg as a person names it (a contract's name, a trade's venue, side and hub), so a
    #: breach or a warning about it never has to show ``reference``.
    label: str = ""
    #: For a contract priced at a European hub index: the index's hub. Its flat-price
    #: exposure is on that index (``index_mwh``), not on the delivery hub's flat price.
    index_hub: str | None = None
    #: The fixed premium (+) or discount (-) over the index, in the hub's currency per MWh;
    #: ``None`` when not known in that currency (the leg is then not valued).
    index_differential: float | None = None
    #: A fixed price agreed in another currency than the hub's: the price as agreed and its
    #: currency. ``price`` holds it at the spot rate; a forward valuation converts it at the
    #: forward for each delivery month instead.
    price_native: float | None = None
    price_currency: str | None = None
    #: A trade's exact total and how it is spread over its gas days
    #: (``domain/market/delivery_split``): by the hours of each gas day for a quantity per
    #: hour (MW at the continental hubs), equal per day for a fixed daily quantity (NBP
    #: therms/day). ``None`` for a leg that delivers ``mwh_per_day`` every day (a contract's
    #: daily quantity, a cargo's send-out by day). It keeps the trade's own window, so a leg
    #: cut shorter (``dataclasses.replace`` of ``last_gas_day``) still reads each day's part.
    delivery: DeliverySplit | None = None

    @property
    def from_cargo(self) -> bool:
        return self.source in CARGO_SOURCES

    def mwh_on(self, day: date) -> float:
        """Signed MWh the leg delivers on the gas day ``day`` (zero outside the leg)."""

        return self.mwh_between(day, day)

    def mwh_between(self, first: date, last: date) -> float:
        """Signed MWh the leg delivers in the gas days ``first``..``last`` (inclusive).

        By the leg's delivery split when it has one (exact, converted to float here, at the
        ladder's boundary), else ``mwh_per_day`` times the days.
        """

        start, stop = max(first, self.first_gas_day), min(last, self.last_gas_day)
        if stop < start:
            return 0.0
        if self.delivery is not None:
            return float(self.delivery.between(start, stop))
        return self.mwh_per_day * ((stop - start).days + 1)


@dataclass(frozen=True)
class LadderRow:
    hub: str
    month: str  # "2026-11"
    physical_mwh: float  # physical volume delivered at the hub
    financial_mwh: float
    #: Flat-price exposure index-priced contracts hand to this hub's index (opposite sign to
    #: their volume); zero when no contract is priced at this hub's index.
    index_mwh: float = 0.0

    @property
    def net_mwh(self) -> float:
        """Net volume: physical plus financial MWh (an index-priced contract included)."""

        return self.physical_mwh + self.financial_mwh

    @property
    def physical_price_mwh(self) -> float:
        """The physical legs' flat-price exposure: their volume less what is index-priced."""

        return self.physical_mwh + self.index_mwh

    @property
    def price_exposure_mwh(self) -> float:
        """Net flat-price exposure: what moves with this hub-month's price."""

        return self.physical_price_mwh + self.financial_mwh

    @property
    def hedge_ratio(self) -> float | None:
        """Share of the physical price exposure offset by financial trades (1.0 = fully hedged).

        An index-priced contract has no flat-price exposure to hedge, so it is not counted:
        a month whose physical legs are all index-priced at this hub has no ratio.
        """

        if abs(self.physical_price_mwh) < 1e-9:
            return None
        return -self.financial_mwh / self.physical_price_mwh


@dataclass
class LadderResult:
    rows: list[LadderRow]
    mark_to_market: float | None = None
    unpriced_rows: int = 0
    var_95_1d: float | None = None
    var_99_1d: float | None = None
    cvar_975_1d: float | None = None
    var_observations: int = 0
    var_method: str | None = None
    #: When full-curve VaR was attempted and not given, so the flat-hub method ran instead:
    #: ``{"attempted", "reason", ...}`` (see ``CURVE_FALLBACK_*``); ``None`` otherwise.
    var_method_fallback: dict[str, object] | None = None
    #: The first and last close day full-curve VaR was taken from; ``None`` for another method.
    var_closes_from: date | None = None
    var_closes_to: date | None = None
    pca_factors: list[dict[str, object]] = field(default_factory=list)
    component_cvar_975_by_hub: dict[str, float] = field(default_factory=dict)
    fx_correlation_included: bool = False
    warnings: list[str] = field(default_factory=list)
    #: The same warnings as stable codes with their parameters (``{"code", "params"}``), so a
    #: client says them in the reader's language; ``warnings`` keeps the English sentence.
    notes: list[dict[str, object]] = field(default_factory=list)
    reporting_currency: str | None = None
    # Hubs whose months are long in one delivery month and short in another (#53).
    offsetting_hubs: list[str] = field(default_factory=list)
    scenario: dict[str, object] | None = None
    #: Per hub: (newest daily close behind its marks, its state) when closes were given
    #: (QA-R-07); the totals carry the least current hub's.
    marks_by_hub: dict[str, tuple[date | None, str]] = field(default_factory=dict)

    def note(self, code: str, **params: object) -> None:
        """Record a declared note: its English text in ``warnings``, the note in ``notes``."""
        item = note(code, **params)
        self.warnings.append(item.text)
        self.notes.append(item.as_dict())

    def _marks(self, hub: str) -> dict[str, object]:
        if not self.marks_by_hub:
            return {}
        day, state = self.marks_by_hub.get(hub, (None, "never"))
        return {"marks_as_of": day.isoformat() if day else None, "state": state}

    def as_dict(self) -> dict[str, object]:
        held = sorted({row.hub for row in self.rows})
        totals_marks: dict[str, object] = {}
        if self.marks_by_hub:
            days = [self.marks_by_hub[hub][0] for hub in held if hub in self.marks_by_hub]
            states = [self.marks_by_hub.get(hub, (None, "never"))[1] for hub in held]
            order = ("stale", "late", "never", "current")
            dated = [day for day in days if day is not None]
            totals_marks = {
                "marks_as_of": min(dated).isoformat() if dated else None,
                "marks_state": min(states, key=order.index) if states else "never",
            }
        return {
            "rows": [
                {
                    "hub": row.hub,
                    "month": row.month,
                    "physical_mwh": round(row.physical_mwh, 1),
                    "financial_mwh": round(row.financial_mwh, 1),
                    "net_mwh": round(row.net_mwh, 1),
                    "index_mwh": round(row.index_mwh, 1),
                    "physical_price_mwh": round(row.physical_price_mwh, 1),
                    "price_exposure_mwh": round(row.price_exposure_mwh, 1),
                    "hedge_ratio": None if row.hedge_ratio is None else round(row.hedge_ratio, 3),
                    **self._marks(row.hub),
                }
                for row in self.rows
            ],
            **totals_marks,
            # No net here: a net across hubs and delivery months is not a position (audit
            # EN-06). The net is per hub and month, in ``rows``.
            "totals": {
                "physical_mwh": round(sum(r.physical_mwh for r in self.rows), 1),
                "financial_mwh": round(sum(r.financial_mwh for r in self.rows), 1),
                "index_mwh": round(sum(r.index_mwh for r in self.rows), 1),
                # Gross tenor exposure (#53): what a curve shock acts on, so the price
                # exposure. A hub-flat calendar spread has net 0 and gross 2x its size;
                # neither is zero risk.
                "gross_tenor_mwh": round(sum(abs(r.price_exposure_mwh) for r in self.rows), 1),
            },
            "columns": {key: dict(value) for key, value in LADDER_COLUMNS.items()},
            "tenor_exposure": tenor_exposure(self.rows),
            "offsetting_hubs": list(self.offsetting_hubs),
            "scenario": self.scenario,
            "mark_to_market": None
            if self.mark_to_market is None
            else round(self.mark_to_market, 2),
            "unpriced_rows": self.unpriced_rows,
            "var_95_1d": None if self.var_95_1d is None else round(self.var_95_1d, 2),
            "var_99_1d": None if self.var_99_1d is None else round(self.var_99_1d, 2),
            "cvar_975_1d": None if self.cvar_975_1d is None else round(self.cvar_975_1d, 2),
            "var_observations": self.var_observations,
            "var_method": self.var_method,
            "var_method_fallback": None
            if self.var_method_fallback is None
            else dict(self.var_method_fallback),
            "var_closes_from": None
            if self.var_closes_from is None
            else self.var_closes_from.isoformat(),
            "var_closes_to": None if self.var_closes_to is None else self.var_closes_to.isoformat(),
            "pca_factors": [dict(item) for item in self.pca_factors],
            "component_cvar_975_by_hub": {
                hub: round(val, 2) for hub, val in self.component_cvar_975_by_hub.items()
            },
            "fx_correlation_included": self.fx_correlation_included,
            "reporting_currency": self.reporting_currency,
            "warnings": list(self.warnings),
            "notes": [dict(item) for item in self.notes],
        }


#: What each quantity column of a ladder row (and of ``totals``) is: its unit and basis, so a
#: reader labels it and never adds two columns of different bases. Every column is energy in
#: MWh over the row's delivery month (the part of it inside the horizon): not MWh/d, not
#: therms. The identities hold row by row (``totals`` carries no net: hubs and delivery months
#: are not netted against each other):
#: ``net_mwh = physical_mwh + financial_mwh`` and
#: ``price_exposure_mwh = physical_mwh + index_mwh + financial_mwh``. A screen that shows
#: physical and financial beside a "net" shows ``net_mwh``; ``price_exposure_mwh`` is the
#: flat-price exposure (index-priced physical volume taken out) and is labelled so.
LADDER_COLUMNS: dict[str, dict[str, str]] = {
    "physical_mwh": {
        "unit": "MWh", "per": "delivery month",
        "basis": "physical volume delivered at the hub in the month (contracts, cargo "
                 "send-out); long positive",
    },
    "financial_mwh": {
        "unit": "MWh", "per": "delivery month",
        "basis": "financial trades (futures, forwards, swaps) for the month; bought positive",
    },
    "index_mwh": {
        "unit": "MWh", "per": "delivery month",
        "basis": "flat-price exposure index-priced physical contracts hand to this hub's "
                 "index (opposite sign to their volume)",
    },
    "net_mwh": {
        "unit": "MWh", "per": "delivery month",
        "basis": "net volume: physical_mwh + financial_mwh",
    },
    "physical_price_mwh": {
        "unit": "MWh", "per": "delivery month",
        "basis": "physical flat-price exposure: physical_mwh + index_mwh",
    },
    "price_exposure_mwh": {
        "unit": "MWh", "per": "delivery month",
        "basis": "net flat-price exposure: physical_mwh + index_mwh + financial_mwh",
    },
}


#: The ladder's default horizon, in months counting the current one; Today's book reads it.
DEFAULT_HORIZON_MONTHS = 12


def ladder_horizon(today: date, months: int = DEFAULT_HORIZON_MONTHS) -> tuple[date, date]:
    """Today to the last day of the ``months``-th calendar month counting the current one.

    The one horizon every "net position over the next N months" reads (the ladder, Today's
    book, the reports). It replaced ``today + 32 x months days`` (which reached a 37th month
    at 36) and Today's own "current month plus 12", which made Today's NBP net 0.72 TWh larger
    than the ladder's on the demo (one more month).
    """

    if months < 1:
        raise ValueError("months must be at least 1")
    index = today.year * 12 + today.month - 1 + months
    first_after = date(index // 12, index % 12 + 1, 1)
    return today, first_after - timedelta(days=1)


def net_position_by_hub(rows: Sequence[LadderRow]) -> dict[str, float]:
    """Per hub, the net flat-price exposure summed over the delivery months (long positive).

    The one net position per hub: the ladder's ``tenor_exposure`` and Today's book both read
    it, so the two screens cannot disagree for the same legs and horizon.
    """

    out: dict[str, float] = {}
    for row in rows:
        out[row.hub] = out.get(row.hub, 0.0) + row.price_exposure_mwh
    return out


def tenor_exposure(rows: Sequence[LadderRow]) -> list[dict[str, object]]:
    """Per hub: the net and the gross (sum of |net| over delivery months) position (#53).

    Both are price exposure (``LadderRow.price_exposure_mwh``): what a curve shock acts on.
    """

    by_hub: dict[str, dict[str, float]] = {}
    net = net_position_by_hub(rows)
    for row in rows:
        entry = by_hub.setdefault(row.hub, {"net": net[row.hub], "gross": 0.0, "months": 0.0})
        entry["gross"] += abs(row.price_exposure_mwh)
        entry["months"] += 1 if abs(row.price_exposure_mwh) > 1e-9 else 0
    return [
        {
            "hub": hub,
            "net_mwh": round(values["net"], 1),
            "gross_mwh": round(values["gross"], 1),
            "months_held": int(values["months"]),
        }
        for hub, values in sorted(by_hub.items())
    ]


def tenor_scenario(
    rows: Sequence[LadderRow],
    shocks: Mapping[tuple[str, str], float],
    *,
    fx_by_hub: Mapping[str, float] | None = None,
) -> dict[str, object]:
    """P&L of a price shock per (hub, delivery month) on the open position (#53).

    Each month's net MWh moves with its own shock, so a calendar spread that is flat at the
    hub level still loses when one leg moves and the other does not. Months held with no
    shock are listed as unshocked rather than assumed to move by zero silently; a hub with no
    FX rate to the reporting currency is excluded and named.
    """

    contributions: list[dict[str, object]] = []
    unshocked: list[str] = []
    no_fx: set[str] = set()
    total = 0.0
    for row in rows:
        exposure = row.price_exposure_mwh
        if abs(exposure) < 1e-9:
            continue
        key = (row.hub, row.month)
        if key not in shocks:
            unshocked.append(f"{row.hub} {row.month}")
            continue
        rate = 1.0 if fx_by_hub is None else fx_by_hub.get(row.hub)
        if rate is None:
            no_fx.add(row.hub)
            continue
        pnl = exposure * shocks[key] * rate
        total += pnl
        contributions.append(
            {
                "hub": row.hub,
                "month": row.month,
                "net_mwh": round(exposure, 1),
                "shock_per_mwh": shocks[key],
                "pnl": round(pnl, 2),
            }
        )
    return {
        "pnl": round(total, 2),
        "contributions": contributions,
        "unshocked": unshocked,
        "excluded_no_fx": sorted(no_fx),
    }


def _month_key(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def _leg_months(leg: PositionLeg, horizon_start: date, horizon_end: date):
    """(month key, MWh) for each calendar month a leg delivers in, within the horizon."""

    first = max(leg.first_gas_day, horizon_start)
    last = min(leg.last_gas_day, horizon_end)
    day = first
    while day <= last:
        # Whole months at a time: the leg's MWh in the gas days of this month (by the hours
        # of each gas day for a MW trade: ``PositionLeg.mwh_between``).
        month_end = (day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        stop = min(month_end, last)
        yield _month_key(day), leg.mwh_between(day, stop)
        day = stop + timedelta(days=1)


def build_ladder(
    legs: Iterable[PositionLeg],
    *,
    horizon_start: date,
    horizon_end: date,
) -> list[LadderRow]:
    """Sum legs per hub and month over ``[horizon_start, horizon_end]`` (gas days, inclusive)."""

    if horizon_end < horizon_start:
        raise ValueError("horizon_end is before horizon_start")
    buckets: dict[tuple[str, str], list[float]] = {}
    for leg in legs:
        hub, side = leg.hub.upper(), 0 if leg.kind == "physical" else 1
        index = leg.index_hub.upper() if leg.index_hub else None
        for month, mwh in _leg_months(leg, horizon_start, horizon_end):
            bucket = buckets.setdefault((hub, month), [0.0, 0.0, 0.0])
            bucket[side] += mwh
            if index:
                # The flat-price exposure goes to the index: equal and opposite.
                buckets.setdefault((index, month), [0.0, 0.0, 0.0])[2] -= mwh
    return [
        LadderRow(
            hub=hub, month=month, physical_mwh=values[0], financial_mwh=values[1],
            index_mwh=values[2],
        )
        for (hub, month), values in sorted(
            buckets.items(), key=lambda item: (item[0][1], item[0][0])
        )
    ]


def mark_to_market(
    legs: Iterable[PositionLeg],
    marks: Mapping[tuple[str, str], float],
    *,
    horizon_start: date,
    horizon_end: date,
    fx_by_hub: Mapping[str, float] | None = None,
    valuation: ForwardValuation | None = None,
) -> tuple[float | None, int]:
    """Value of each leg against the mark for its hub and month: (mark − price) × MWh.

    An index-priced leg's price is the index hub's mark plus its differential, so it is
    valued at ``(mark − index mark − differential) × MWh``: its premium, and the basis when
    the index is another hub's (in the same currency; otherwise not valued).

    Hubs quote in different currencies (NBP in GBP, continental hubs in EUR). With
    ``fx_by_hub`` each hub's value is multiplied into one reporting currency, and a hub
    without a rate is left unvalued; without it all hubs must share one currency.
    Returns the total (``None`` when no leg-month could be valued) and the number of
    leg-months without a mark, a leg price or an FX rate.

    With ``valuation`` (``domain.portfolio.mtm_valuation``) each month's value is a present
    value in its reporting currency: converted at the forward FX for the delivery month (a
    price agreed in a third currency too) and discounted to the month's payment date.
    """

    if horizon_end < horizon_start:
        raise ValueError("horizon_end is before horizon_start")
    total, missing, valued = 0.0, 0, 0
    valued_hubs: set[str] = set()
    for leg in legs:
        hub = leg.hub.upper()
        fx = 1.0 if fx_by_hub is None else fx_by_hub.get(hub)
        hub_currency = quote_currency(hub)
        for month, mwh in _leg_months(leg, horizon_start, horizon_end):
            mark = marks.get((hub, month))
            price = leg.price
            if valuation is not None:
                to_reporting = valuation.fx(hub_currency, valuation.reporting_currency, month)
                fx = None if to_reporting is None else to_reporting * valuation.discount(month)
                if leg.price_native is not None and leg.price_currency:
                    rate = valuation.fx(leg.price_currency, hub_currency, month)
                    price = None if rate is None else leg.price_native * rate
            if leg.index_hub:
                index_mark = marks.get((leg.index_hub.upper(), month))
                same_currency = quote_currency(leg.index_hub.upper()) == quote_currency(hub)
                price = (
                    index_mark + leg.index_differential
                    if index_mark is not None
                    and leg.index_differential is not None
                    and same_currency
                    else None
                )
            if mark is None or price is None or fx is None:
                missing += 1
                continue
            total += (mark - price) * mwh * fx
            valued += 1
            valued_hubs.add(hub)
    if fx_by_hub is None and valuation is None:
        # Without FX the hubs that were valued must share one currency (GBP + EUR is no sum).
        _single_currency(valued_hubs)
    # Nothing valued is unknown, not zero.
    return (total if valued else None), missing


def _historical_scenarios(
    net_mwh_by_hub: Mapping[str, float],
    daily_closes_by_hub: Mapping[str, Mapping[date, float]],
    *,
    fx_by_hub: Mapping[str, float] | None = None,
    contracts_by_hub: Mapping[str, Mapping[date, Contract]] | None = None,
) -> tuple[list[float] | None, int]:
    """Build daily P&L scenario vector across common trading days (None if FX missing)."""

    hubs = [hub for hub, mwh in net_mwh_by_hub.items() if abs(mwh) > 1e-9]
    if not hubs:
        return [], 0
    if fx_by_hub is None:
        _single_currency(hubs)
    fx = {hub: 1.0 if fx_by_hub is None else fx_by_hub.get(hub) for hub in hubs}
    if any(rate is None for rate in fx.values()):
        return None, 0
    common: set[date] | None = None
    for hub in hubs:
        days = set(daily_closes_by_hub.get(hub, {}))
        common = days if common is None else common & days
    ordered = sorted(common or ())
    scenarios: list[float] = []
    contracts = contracts_by_hub or {}
    for previous, current in zip(ordered, ordered[1:], strict=False):
        if (current - previous).days > MAX_VAR_GAP_DAYS:
            continue
        moves = []
        for hub in hubs:
            held = contracts.get(hub) or {}
            moves.append(
                contract_move(
                    daily_closes_by_hub[hub][previous],
                    daily_closes_by_hub[hub][current],
                    held.get(previous),
                    held.get(current),
                )
            )
        if any(move is None for move in moves):
            continue  # a roll on a hub held: not a one-day move of the position
        scenarios.append(
            sum(net_mwh_by_hub[hub] * move * fx[hub] for hub, move in zip(hubs, moves, strict=True))
        )
    return scenarios, len(scenarios)


def historical_var(
    net_mwh_by_hub: Mapping[str, float],
    daily_closes_by_hub: Mapping[str, Mapping[date, float]],
    *,
    confidence: float = 0.95,
    min_observations: int = VAR_MIN_OBSERVATIONS,
    fx_by_hub: Mapping[str, float] | None = None,
    contracts_by_hub: Mapping[str, Mapping[date, Contract]] | None = None,
) -> tuple[float | None, int]:
    """One-day historical-simulation VaR of the open position (a positive loss figure).

    Each hub's closes are one product from one source (``position_inputs.hub_close_series``).
    Uses the days on which every hub with a position has a close on that day and the day
    before. Two closes more than ``MAX_VAR_GAP_DAYS`` apart are not a one-day move (missing
    data), and with ``contracts_by_hub`` two closes of different contracts of a rolling
    product are not one either (``domain.market.returns.contract_move``, the spread lab's
    roll rule): neither pair is a scenario. Without ``fx_by_hub`` the hubs must quote in one
    currency. Returns ``(None, n)`` with fewer than ``min_observations`` scenarios.
    """

    hubs = [hub for hub, mwh in net_mwh_by_hub.items() if abs(mwh) > 1e-9]
    if not hubs:
        return 0.0, 0
    scenarios, n_obs = _historical_scenarios(
        net_mwh_by_hub,
        daily_closes_by_hub,
        fx_by_hub=fx_by_hub,
        contracts_by_hub=contracts_by_hub,
    )
    if scenarios is None or n_obs < min_observations:
        return None, n_obs
    ordered_pnl = sorted(scenarios)
    index = max(0, math.floor((1 - confidence) * len(ordered_pnl)) - 1)
    return max(0.0, -ordered_pnl[index]), n_obs


def ladder_report(
    legs: Sequence[PositionLeg],
    *,
    horizon_start: date,
    horizon_end: date,
    marks: Mapping[tuple[str, str], float] | None = None,
    daily_closes_by_hub: Mapping[str, Mapping[date, float]] | None = None,
    daily_closes_by_hub_tenor: Mapping[tuple[str, str], Mapping[date, float]] | None = None,
    daily_fx_by_currency: Mapping[str, Mapping[date, float]] | None = None,
    fx_by_hub: Mapping[str, float] | None = None,
    reporting_currency: str | None = None,
    tenor_shocks: Mapping[tuple[str, str], float] | None = None,
    today: date | None = None,
    close_contracts_by_hub: Mapping[str, Mapping[date, Contract]] | None = None,
    close_contracts_by_hub_tenor: (
        Mapping[tuple[str, str], Mapping[date, Contract]] | None
    ) = None,
    valuation: ForwardValuation | None = None,
    ewma_lambda: float | None = 0.94,
) -> LadderResult:
    """The ladder, its mark-to-market and VaR, with each row's marks date and state.

    With ``daily_closes_by_hub_tenor`` (tenor-level daily closes per ``(hub, YYYY-MM)``),
    computes Full-Curve Filtered Historical Simulation VaR (95% and 99%), CVaR (ES 97.5%),
    3-factor Curve PCA and joint FX correlation — including portfolios with offsetting
    calendar spreads (e.g. long Winter / short Summer at one hub).

    With ``daily_closes_by_hub`` only, falls back to flat-hub historical simulation and
    refuses VaR when a hub has offsetting delivery months (``VAR_OFFSETTING_MONTHS``).

    With both, the full-curve method is tried first. When it cannot give a figure (a held
    hub-month without a close history of its own, a stale history (a held month in delivery
    on ``today``, or the held months' last common close more than ``MAX_VAR_GAP_DAYS`` behind
    the newest), fewer common one-day moves than ``VAR_MIN_OBSERVATIONS``, or no FX rate for
    a held hub) the flat-hub method runs and
    ``var_method_fallback`` names the method attempted and why it was not used; never a
    silent switch. With tenor closes only, a short history gives no VaR, as before.
    """

    from eurogas_nexus.domain.monitoring.freshness import close_state, marks_as_of
    from eurogas_nexus.domain.risk.curve_var import (
        CURVE_REFUSAL_STALE,
        CurveExposure,
        compute_full_curve_var,
    )

    rows = build_ladder(legs, horizon_start=horizon_start, horizon_end=horizon_end)
    result = LadderResult(rows=rows, reporting_currency=reporting_currency)
    if daily_closes_by_hub is not None and today is not None:
        for hub in {row.hub for row in rows}:
            day = marks_as_of([hub], daily_closes_by_hub)
            result.marks_by_hub[hub] = (day, close_state(day, today))
    long_by_hub = {row.hub for row in rows if row.price_exposure_mwh > 1e-9}
    short_by_hub = {row.hub for row in rows if row.price_exposure_mwh < -1e-9}
    result.offsetting_hubs = sorted(long_by_hub & short_by_hub)
    if tenor_shocks:
        result.scenario = tenor_scenario(rows, tenor_shocks, fx_by_hub=fx_by_hub)
    result.note(INDICATIVE_PRICE_RISK_ONLY)
    if marks is not None:
        value, missing = mark_to_market(
            legs, marks, horizon_start=horizon_start, horizon_end=horizon_end,
            fx_by_hub=fx_by_hub, valuation=valuation,
        )
        result.mark_to_market, result.unpriced_rows = value, missing
        if missing:
            result.note(LEG_MONTHS_NOT_VALUED, count=missing)

    if daily_closes_by_hub_tenor is not None:
        exposures = [
            CurveExposure(hub=row.hub, month=row.month, mwh=row.price_exposure_mwh)
            for row in rows
            if abs(row.price_exposure_mwh) > 1e-9
        ]
        curve_var = compute_full_curve_var(
            exposures,
            daily_closes_by_hub_tenor,
            fx_by_hub=fx_by_hub,
            daily_fx_by_currency=daily_fx_by_currency,
            contracts_by_hub_tenor=close_contracts_by_hub_tenor,
            reporting_currency=reporting_currency,
            ewma_lambda=ewma_lambda,
            min_observations=VAR_MIN_OBSERVATIONS,
            max_gap_days=MAX_VAR_GAP_DAYS,
            as_of=today,
        )
        if curve_var.var_95_1d is not None or daily_closes_by_hub is None:
            result.var_95_1d = curve_var.var_95_1d
            result.var_99_1d = curve_var.var_99_1d
            result.cvar_975_1d = curve_var.cvar_975_1d
            result.var_observations = curve_var.observations
            result.var_method = curve_var.method
            result.pca_factors = [item.as_dict() for item in curve_var.pca_factors]
            result.component_cvar_975_by_hub = dict(curve_var.component_cvar_975_by_hub)
            result.fx_correlation_included = curve_var.fx_correlation_included
            if result.var_95_1d is not None:
                result.var_closes_from = curve_var.closes_from
                result.var_closes_to = curve_var.closes_to
            elif curve_var.refusal == CURVE_REFUSAL_STALE:
                result.note(
                    VAR_TENOR_HISTORY_STALE,
                    closes_to=_iso(curve_var.closes_to),
                    newest_close=_iso(curve_var.newest_close),
                    series=", ".join(curve_var.stale_series),
                )
            else:
                result.note(
                    VAR_SHORT_HISTORY,
                    count=result.var_observations,
                    minimum=VAR_MIN_OBSERVATIONS,
                )
            return result
        # The flat-hub series are given too: run that method and say why the curve did not.
        result.var_method_fallback = _curve_fallback(
            curve_var,
            [(exp.hub_upper, exp.month) for exp in exposures],
            daily_closes_by_hub_tenor,
            fx_by_hub,
        )

    if daily_closes_by_hub is not None:
        net_by_hub: dict[str, float] = {}
        long_hubs: set[str] = set()
        short_hubs: set[str] = set()
        for row in rows:
            exposure = row.price_exposure_mwh
            net_by_hub[row.hub] = net_by_hub.get(row.hub, 0.0) + exposure
            if exposure > 1e-9:
                long_hubs.add(row.hub)
            elif exposure < -1e-9:
                short_hubs.add(row.hub)
        offsetting_hubs = long_hubs & short_hubs
        if offsetting_hubs:
            hubs = ", ".join(sorted(offsetting_hubs))
            result.note(VAR_OFFSETTING_MONTHS, hubs=hubs)
            # The method that refused: a hub-flat VaR cannot value offsetting months.
            result.var_method = VAR_METHOD_FLAT_HUB
            return result
        held_hubs = [hub for hub, mwh in net_by_hub.items() if abs(mwh) > 1e-9]
        if not held_hubs:
            result.var_95_1d = 0.0
            result.var_99_1d = 0.0
            result.cvar_975_1d = 0.0
            result.var_observations = 0
            result.var_method = VAR_METHOD_FLAT_HUB
            return result
        scenarios, n_obs = _historical_scenarios(
            net_by_hub,
            daily_closes_by_hub,
            fx_by_hub=fx_by_hub,
            contracts_by_hub=close_contracts_by_hub,
        )
        result.var_observations = n_obs
        result.var_method = VAR_METHOD_FLAT_HUB
        if scenarios is None or n_obs < VAR_MIN_OBSERVATIONS:
            result.var_95_1d = None
            result.note(
                VAR_SHORT_HISTORY,
                count=result.var_observations,
                minimum=VAR_MIN_OBSERVATIONS,
            )
        else:
            ordered_pnl = sorted(scenarios)
            idx_95 = max(0, math.floor(0.05 * n_obs) - 1)
            idx_99 = max(0, math.floor(0.01 * n_obs) - 1)
            tail_975 = max(1, math.ceil(0.025 * n_obs))
            result.var_95_1d = max(0.0, -ordered_pnl[idx_95])
            result.var_99_1d = max(0.0, -ordered_pnl[idx_99])
            result.cvar_975_1d = max(0.0, -sum(ordered_pnl[:tail_975]) / tail_975)
    return result


def _iso(day: date | None) -> str | None:
    return None if day is None else day.isoformat()


def _curve_fallback(
    curve_var: CurveVarResult,
    held: Sequence[tuple[str, str]],
    daily_closes_by_hub_tenor: Mapping[tuple[str, str], Mapping[date, float]],
    fx_by_hub: Mapping[str, float] | None,
) -> dict[str, object]:
    """Why full-curve VaR gave no figure, as ``var_method_fallback`` (codes ``CURVE_FALLBACK_*``).

    Checked in the order the engine refuses: a held hub without an FX rate, a held hub-month
    without a close history of its own contract, a stale history (a held month in delivery,
    or the held months' last common close more than ``MAX_VAR_GAP_DAYS`` behind the newest),
    then too few common one-day moves.
    """

    from eurogas_nexus.domain.risk.curve_var import CURVE_REFUSAL_STALE

    attempted = curve_var.method

    if fx_by_hub is not None:
        no_fx = sorted({hub for hub, _month in held if fx_by_hub.get(hub) is None})
        if no_fx:
            return {"attempted": attempted, "reason": CURVE_FALLBACK_NO_FX, "hubs": no_fx}
    given = {(hub.upper(), month) for (hub, month), series in daily_closes_by_hub_tenor.items()
             if series}
    missing = sorted({f"{hub}:{month}" for hub, month in held if (hub, month) not in given})
    if missing:
        return {
            "attempted": attempted,
            "reason": CURVE_FALLBACK_NO_TENOR_HISTORY,
            "hub_months": missing,
        }
    if curve_var.refusal == CURVE_REFUSAL_STALE:
        return {
            "attempted": attempted,
            "reason": CURVE_FALLBACK_STALE,
            "series": list(curve_var.stale_series),
            "closes_to": _iso(curve_var.closes_to),
            "newest_close": _iso(curve_var.newest_close),
        }
    return {
        "attempted": attempted,
        "reason": CURVE_FALLBACK_SHORT_HISTORY,
        "observations": curve_var.observations,
        "minimum": VAR_MIN_OBSERVATIONS,
    }
