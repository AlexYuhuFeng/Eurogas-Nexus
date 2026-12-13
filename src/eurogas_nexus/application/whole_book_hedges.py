"""Whether the paper hedges the book holds still fit the whole-book plan (WB-13).

A booked hub trade delivers gas at the hub: it is a line of the gas day, the plan serves it,
and when the gas behind it moves the plan already says what to trade at the hub instead. What
the plan does not move is paper: a cash-settled swap, and a hedge recorded against a cargo.

For each hub and month of the plan's gas days this states

- what the plan leaves at a price that is not fixed yet: the gas it still sells at the hub
  less the gas it still buys there, and the gas bought or sold at an index of that hub that
  has not been published;
- the paper hedges held over the same gas days;
- what is open once the two are put together, and the paper trade that would close it.

A hedge larger than the gas it stands against, or on the same side as it, has no gas behind
that part: the row says how much. Only hubs and months with a paper hedge are returned: where
none is held, what the plan trades at the hub is the plan's own steps and is not said twice.

Nothing here is a step of the plan. A hedge moves risk, not what the gas is worth, so it is
shown beside the plan and never ranked in it (AGENTS rule 8: nothing trades).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from eurogas_nexus.optimization.whole_book import Plan

    from .whole_book_run import Composed

#: Below this a quantity is nothing (MWh over the row's gas days).
_TINY = 0.5
#: A hedge within this share of the gas it stands against is matched.
_MATCHED_SHARE = 0.005
#: How many hedges a row names.
_NAMED = 3


def paper_hedges(session, inputs, days: Sequence[date]) -> list[dict[str, Any]]:
    """The paper hedges that touch the plan's gas days, as plain values.

    A hedge recorded against a cargo (its delivery month, spread evenly over the month's gas
    days) and a captured deal the rule file classes financial (cash-settled). Any other trade
    moves gas at the hub and is a line of the plan, not paper.
    """

    from eurogas_nexus.db.models import LngCargoRecord

    kinds = getattr(inputs, "captured_kinds", None) or {}
    found = []
    for leg in inputs.legs:
        if leg.kind != "financial" or not leg.hub:
            continue
        on_cargo = leg.source == "cargo_hedge"
        if not on_cargo and kinds.get(leg.reference) != "financial":
            continue
        if leg.last_gas_day < days[0] or leg.first_gas_day > days[-1]:
            continue
        if abs(leg.mwh_per_day) * len(days) <= _TINY:
            continue
        found.append((leg, on_cargo))
    cargo_ids = sorted(
        {
            leg.reference.split(":", 1)[1]
            for leg, on_cargo in found
            if on_cargo and ":" in leg.reference
        }
    )
    vessels = (
        {
            str(row.cargo_id): str(row.vessel_name)
            for row in session.query(LngCargoRecord).filter(LngCargoRecord.cargo_id.in_(cargo_ids))
        }
        if cargo_ids
        else {}
    )
    hedges = []
    for leg, on_cargo in found:
        cargo = leg.reference.split(":", 1)[1] if on_cargo and ":" in leg.reference else ""
        label = leg.label or ("Swap" if not on_cargo else "")
        if on_cargo:
            label = f"Hedge on {vessels[cargo]}" if cargo in vessels else "Hedge on a cargo"
        hedges.append(
            {
                "reference": leg.reference,
                "kind": "cargo_hedge" if on_cargo else "swap",
                "label": label,
                "hub": str(leg.hub).upper(),
                "first_day": leg.first_gas_day.isoformat(),
                "last_day": leg.last_gas_day.isoformat(),
                "mwh_per_day": round(float(leg.mwh_per_day), 6),
                "book_id": leg.book_id or "",
            }
        )
    return sorted(hedges, key=lambda item: (item["hub"], item["first_day"], item["reference"]))


def floating_indexes(contract: Any, day: date, today: date) -> list[tuple[str, float]]:
    """The hub indexes a contract's price for ``day`` still moves with: ``(hub, weight)``.

    An index floats while the window it is read over has not closed: a day-ahead price of the
    delivery day until that day, a month-ahead average until the month before delivery is
    over, a delivery-month average until the month is. A fixed price, a published index and
    an index that is not a European hub (Henry Hub, Brent, JKM) give nothing.
    """

    import json

    from eurogas_nexus.application.position_inputs import HUB_CURRENCY
    from eurogas_nexus.domain.contracts import kinds
    from eurogas_nexus.domain.contracts.price_terms import averaging_window

    try:
        notes = json.loads(contract.notes or "{}")
    except ValueError:
        notes = {}
    try:
        terms = kinds.terms_of(contract.contract_kind, contract.kind_terms)
        formula, _why = kinds.price_terms_for(
            contract.contract_kind,
            terms,
            contract_price=contract.contract_price_gbp_mwh,
            currency=contract.contract_price_currency,
            index_basis=notes.get("index_basis") if isinstance(notes, dict) else None,
        )
    except (ValueError, TypeError):
        return []
    if formula is None or formula.basis == "fixed":
        return []
    parts = (
        [(formula.index, 1.0)]
        if formula.basis == "index" and formula.index is not None
        else [(part.index, float(part.weight)) for part in formula.components]
    )
    weights: dict[str, float] = defaultdict(float)
    for index, weight in parts:
        hub = index.index.upper()
        if hub not in HUB_CURRENCY:
            continue
        _first, last = averaging_window(index, day, day, formula.pricing_month)
        still_open = last > today or (last == today and index.averaging != "delivery_day")
        if still_open:
            weights[hub] += weight
    return sorted((hub, weight) for hub, weight in weights.items() if abs(weight) > 1e-9)


def hedge_rows(composed: Composed, plan: Plan) -> list[dict[str, Any]]:
    """Per hub and month with a paper hedge: what the plan leaves open against it.

    Quantities are MWh over the plan's gas days in the month, long positive (the book gains
    when the hub's price rises). ``state`` is ``matched``, ``open`` (gas at a price not fixed
    that no hedge covers) or ``over`` (``excess_mwh`` of hedge with no such gas behind it).
    ``close`` is the paper trade that would bring the row to nothing, with what trading it
    costs at half the hub's bid-ask over those days (``None`` when no quote is held).
    """

    book = composed.book
    if not composed.paper:
        return []
    floating: dict[tuple[str, str, str], list[tuple[str, float]]] = defaultdict(list)
    for item in composed.indexed:
        floating[(str(item["side"]), str(item["flow"]), str(item["day"]))].append(
            (str(item["hub"]), float(item["weight"]))
        )
    traded: dict[tuple[str, str], float] = defaultdict(float)
    indexed: dict[tuple[str, str], float] = defaultdict(float)
    for day in plan.days:
        month, iso = f"{day.day:%Y-%m}", day.day.isoformat()
        for hub, mwh in day.sells:
            traded[(hub, month)] += mwh
        for hub, mwh in day.buys:
            traded[(hub, month)] -= mwh
        # Gas left to cash-out settles at the hub's price of the day, like a trade there.
        for hub, mwh in day.imbalance:
            traded[(hub, month)] += mwh
        for flow, mwh in day.takes:
            for hub, weight in floating.get(("in", flow, iso), ()):
                indexed[(hub, month)] -= weight * mwh
        for flow, mwh in day.deliveries:
            for hub, weight in floating.get(("out", flow, iso), ()):
                indexed[(hub, month)] += weight * mwh
    held: dict[tuple[str, str], float] = defaultdict(float)
    named: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: defaultdict(float))
    spans: dict[str, list[date]] = defaultdict(list)
    for day in book.days:
        spans[f"{day:%Y-%m}"].append(day)
    for hedge in composed.paper:
        first, last = date.fromisoformat(hedge["first_day"]), date.fromisoformat(hedge["last_day"])
        for day in book.days:
            if first <= day <= last:
                key = (str(hedge["hub"]), f"{day:%Y-%m}")
                held[key] += float(hedge["mwh_per_day"])
                named[key][str(hedge["label"])] += float(hedge["mwh_per_day"])
    half_spread: dict[tuple[str, str], list[float]] = defaultdict(list)
    for market in book.markets:
        if market.ask >= market.bid:
            half_spread[(market.node, f"{market.day:%Y-%m}")].append((market.ask - market.bid) / 2)
    rows = []
    for key in sorted(held):
        hub, month = key
        hedged = held[key]
        if abs(hedged) <= _TINY:
            continue
        exposure = traded[key] + indexed[key]
        open_mwh = exposure + hedged
        against = exposure * hedged < 0
        if not against or abs(exposure) <= _TINY:
            excess = abs(hedged)
        else:
            excess = max(abs(hedged) - abs(exposure), 0.0)
        matched = abs(open_mwh) <= max(_TINY, _MATCHED_SHARE * abs(exposure))
        state = "matched" if matched else "over" if excess > _TINY else "open"
        close = None
        if not matched:
            spreads = half_spread.get(key) or []
            close = {
                "side": "sell" if open_mwh > 0 else "buy",
                "mwh": round(abs(open_mwh), 3),
                "cost": (
                    round(abs(open_mwh) * sum(spreads) / len(spreads), 2) if spreads else None
                ),
            }
        rows.append(
            {
                "hub": hub,
                "month": month,
                "first_day": spans[month][0].isoformat(),
                "last_day": spans[month][-1].isoformat(),
                "traded_mwh": round(traded[key], 3),
                "indexed_mwh": round(indexed[key], 3),
                "exposure_mwh": round(exposure, 3),
                "hedged_mwh": round(hedged, 3),
                "open_mwh": round(open_mwh, 3),
                "state": state,
                "excess_mwh": round(excess, 3) if state == "over" else 0.0,
                "close": close,
                "hedges": [
                    {"label": label, "mwh": round(mwh, 3)}
                    for label, mwh in sorted(
                        named[key].items(), key=lambda item: (-abs(item[1]), item[0])
                    )[:_NAMED]
                ],
            }
        )
    return rows


def hedge_digest(rows: Iterable[Mapping[str, Any]]) -> list[list[Any]]:
    """The part of the rows a stored plan is compared on: what is open, to the MWh."""

    return [
        [row["hub"], row["month"], row["state"], round(float(row["open_mwh"]), 0)] for row in rows
    ]


def over_hedged(rows: Iterable[Mapping[str, Any]]) -> list[str]:
    """Hubs and months whose hedge has no gas behind part of it: news whatever the amount."""

    return sorted(f"{row['hub']}:{row['month']}" for row in rows if row.get("state") == "over")


def hedge_lines(rows: Iterable[Mapping[str, Any]], most: int = 4) -> list[str]:
    """The rows as the notice words them: hedges with no gas behind them first."""

    from .whole_book_run import _span

    def days(row: Mapping[str, Any]) -> str:
        return _span(date.fromisoformat(row["first_day"]), date.fromisoformat(row["last_day"]))

    said = []
    ordered = sorted(rows, key=lambda row: (row["state"] != "over", row["hub"], row["month"]))
    for row in ordered:
        if row["state"] == "matched":
            continue
        if row["state"] == "over":
            back = "buying" if row["hedged_mwh"] < 0 else "selling"
            said.append(
                f"Paper hedges at {row['hub']}, {days(row)}: {row['excess_mwh']:,.0f} MWh has no "
                f"gas of this plan behind it; {back} that much back brings the hedge in line."
            )
        else:
            side = "long" if row["open_mwh"] > 0 else "short"
            said.append(
                f"Paper hedges at {row['hub']}, {days(row)}: {abs(row['open_mwh']):,.0f} MWh "
                f"of this plan stays {side} at prices not fixed yet, beyond what is hedged."
            )
    if len(said) > most:
        said = said[:most] + [f"- and {len(said) - most} more hubs or months"]
    if said:
        said.append("A hedge is the desk's own decision and is not a step of this plan.")
    return said


__all__ = [
    "floating_indexes",
    "hedge_digest",
    "hedge_lines",
    "hedge_rows",
    "over_hedged",
    "paper_hedges",
]
