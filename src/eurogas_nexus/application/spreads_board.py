"""Research → Spreads opens on the desk's spread board (owner, 2026-11-19; AGENTS.md rule 19).

Computed on load from what the store holds (prices, FX, the tariff register, the firm's
assumption set), with no typing:

- **Locational**: each focus hub against TTF, front month and day-ahead: gross (hub − TTF, EUR
  per MWh at the day's FX), net of the cheapest route in the direction gas would move
  (``route_tariff_cost.cheapest_route``; "route not fully priced" names the missing legs), where
  today's gross sits in its one-year range (percentile) and its last 30 closes;
- **Time**: per focus hub, DA − MA, M+1 − M+2, Win − Sum (next summer to the winter after it,
  against the storage carry where the firm's assumption set holds it), Cal+1 − Cal+2, in the
  hub's currency per MWh with the native-unit figures beside;
- **Cross-commodity**: Henry Hub against TTF delivered (the cargo chain on the desk's standard
  cargo, every assumption labelled) and the clean spark spread where power and carbon are held
  (said so where not).

Each row carries the StrategySpec that opens it in the Spreads workbench. Nothing is stored; no
order or nomination exists.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, timedelta
from typing import Any

from eurogas_nexus.application.instrument_catalogue import source_class
from eurogas_nexus.application.market_normalisation import NormalisationError, conversion
from eurogas_nexus.application.route_tariff_cost import weakest
from eurogas_nexus.application.spreads_workbench import Holdings, _curve_points, _native
from eurogas_nexus.domain.market.fx_forward import Delivery

#: The majors the board always shows (with the user's focus hubs first).
#: Deliberately not the registry: a display subset (CEGH, PVB and ETF show only as focus hubs).
MAJOR_HUBS = ("TTF", "NBP", "THE", "PEG", "ZTP", "PSV")
REFERENCE_HUB = "TTF"
UNIT = "EUR/MWh"
HISTORY_DAYS = 365
SPARK_DAYS = 30


# ----------------------------------------------------------------------------- series



def spread_direction(gross: float, hub: str, reference: str) -> tuple[str, str]:
    """Where the gas would flow to earn a spread of ``hub`` minus ``reference``.

    Gas moves from the cheaper hub to the dearer one, so a positive spread is priced from the
    reference to the hub and a negative one from the hub to the reference, and the spread earns
    its absolute value less that route's cost. Desk > Today and Research > Spreads both use this
    rule, so one spread never gets two verdicts (QA-R-06).
    """

    return (reference, hub) if gross >= 0 else (hub, reference)


#: What a locational spread's legs are priced at (``locational_spread``): the one price every
#: screen reads for the hub and month now (``price_resolver``), or the settlement closes of a
#: day when no price book is given (a board for a past day).
PRICE_BASIS_ONE_PRICE = "one_price"
PRICE_BASIS_CLOSE = "close"


def locational_spread(
    hub: str,
    reference: str,
    delivery: Delivery,
    *,
    legs: Mapping[str, Mapping[str, Any]],
    to_eur,
    route_cost,
    prices=None,
) -> dict[str, Any]:
    """The one locational spread service: ``hub`` minus ``reference`` for a delivery period.

    Desk > Today ("My market"), Research > Spreads and the opportunity scan's mid all read this
    definition, so one pair, tenor and instant has one gross, one direction, one cost and one
    net (finding 1, acceptance 2026-12-03):

    * each leg is the one price for the hub and delivery window (``prices``, a
      ``price_resolver.PriceBook``: a live tick when one is current, else the newest
      settlement), else the close in ``legs`` (``{"value", "unit"}`` per hub, the close of
      ``legs[hub]["day"]``);
    * ``to_eur(hub, value, unit)`` puts each leg in EUR/MWh at the FX for the delivery period
      (forward by interest parity for a month), the caller's one conversion;
    * the sign is ``hub`` minus ``reference`` (``sign``); gas moves from the cheaper hub to the
      dearer one (``spread_direction``) and the spread earns its absolute value less the
      marginal route cost ``route_cost(start, end, gas_price)`` (EUR/MWh or ``None``), so a
      negative spread and a positive net are one statement: "NBP is 3.09 under TTF; NBP → TTF
      earns 0.84 after 2.25 transport".

    Returns ``{"gross", "sign", "direction", "from", "to", "cost", "net", "verdict",
    "price_basis", "legs"}``; ``gross`` is ``None`` with ``reason`` when a leg is not held or
    not convertible.
    """

    basis = PRICE_BASIS_ONE_PRICE if prices is not None else PRICE_BASIS_CLOSE
    priced: dict[str, dict[str, Any]] = {}
    for name in (hub, reference):
        leg = dict(legs.get(name) or {})
        if prices is not None:
            found = prices.resolve(name, delivery.first, delivery.last + timedelta(days=1))
            if found is not None:
                leg = {**leg, "value": found.value, "unit": found.unit,
                       "kind": found.kind, "as_of_utc": None if found.as_of_utc is None
                       else found.as_of_utc.isoformat(), "simulated": found.simulated,
                       "source_system": found.source_system}
            else:
                basis = PRICE_BASIS_CLOSE
        if leg.get("value") is None:
            return {"gross": None, "reason": f"no {name} price held", "price_basis": basis,
                    "sign": f"{hub} minus {reference}"}
        eur = to_eur(name, float(leg["value"]), str(leg["unit"]))
        if eur is None:
            return {"gross": None, "reason": f"{name} in {leg['unit']} not convertible to EUR",
                    "price_basis": basis, "sign": f"{hub} minus {reference}"}
        priced[name] = {**leg, "eur": eur}
    gross = priced[hub]["eur"] - priced[reference]["eur"]
    start, end = spread_direction(gross, hub, reference)
    cost = route_cost(start, end, priced[start]["eur"])
    net = None if cost is None else abs(gross) - cost
    return {
        "gross": gross,
        "sign": f"{hub} minus {reference}",
        "direction": f"{start} → {end}",
        "from": start,
        "to": end,
        "cost": cost,
        "net": net,
        "verdict": None if net is None else ("in_the_money" if net > 0 else "out_of_the_money"),
        "price_basis": basis,
        "legs": priced,
    }

def _daily(holdings: Holdings, hub: str, tenor: str) -> dict[date, dict[str, Any]]:
    """One close per trade date for a hub and tenor: a real series beats a simulated one."""

    best: dict[date, dict[str, Any]] = {}
    for row in holdings.rows:
        if row.get("hub") != hub or str(row.get("tenor")) != tenor:
            continue
        if not row.get("hub_resolved", True):
            continue
        day = row["day"]
        held = best.get(day)
        rank = (not row.get("simulated"), row["observed_at_utc"])
        if held is None or rank > held["_rank"]:
            best[day] = {**row, "_rank": rank}
    return best


def _same_class_legs(holdings: Holdings, hub: str, reference: str, tenor: str
                     ) -> tuple[dict[date, dict[str, Any]], dict[date, dict[str, Any]]]:
    """Both legs' closes, real against real or simulated against simulated, never mixed.

    Where both hubs hold real closes on common days, only those days are used; otherwise the
    simulated closes of both (the demo market). A real price is never set against a simulated
    one, and each pair of closes is of the same day.
    """

    def split(target: str) -> tuple[dict, dict]:
        real: dict[date, dict[str, Any]] = {}
        simulated: dict[date, dict[str, Any]] = {}
        for row in holdings.rows:
            if row.get("hub") != target or str(row.get("tenor")) != tenor:
                continue
            if not row.get("hub_resolved", True):
                continue
            bucket = simulated if row.get("simulated") else real
            held = bucket.get(row["day"])
            if held is None or row["observed_at_utc"] > held["observed_at_utc"]:
                bucket[row["day"]] = {**row, "_rank": (not row.get("simulated"),
                                                       row["observed_at_utc"])}
        return real, simulated

    real_mine, sim_mine = split(hub)
    real_ref, sim_ref = split(reference)
    if set(real_mine) & set(real_ref):
        return real_mine, real_ref
    return sim_mine, sim_ref


def _eur(holdings: Holdings, row: Mapping[str, Any], *, delivery: Delivery | None = None):
    """A close in EUR/MWh at that day's FX (forward for a forward ``delivery``), or None."""

    try:
        conv = conversion(
            str(row["unit"]), UNIT, holdings=holdings.fx, as_of=row["day"], delivery=delivery
        )
    except NormalisationError:
        return None, None
    return float(row["price"]) * conv.factor, conv.fx


def _klass(row: Mapping[str, Any]) -> str:
    return source_class(
        str(row.get("source_system") or ""),
        simulated=bool(row.get("simulated")),
        settlement=bool(row.get("settlement")),
    )


def _percentile(values: Sequence[float], value: float) -> float | None:
    if len(values) < 20:
        return None
    return round(100.0 * sum(1 for item in values if item <= value) / len(values), 1)


# ----------------------------------------------------------------------------- routes


def _route(holdings: Holdings, start: str, end: str, delivery: Delivery,
           gas_price: float | None = None):
    """The marginal cost of the spread's route (quant review 2026-11-26): the short-term
    capacity product its delivery buys (daily for day-ahead, monthly for a month) with the
    commodity charges and fuel gas the register holds; the yearly firm route at 100 % load
    factor beside it as sunk capacity. Legs in another currency at the stated FX."""

    from eurogas_nexus.application.route_tariff_cost import marginal_route_cost
    from eurogas_nexus.application.spreads_workbench import _fx_factors

    currencies = {str(row.get("currency") or "").upper() for row in holdings.tariffs} - {""}
    fx = _fx_factors(holdings, currencies, "EUR", delivery)
    marginal = marginal_route_cost(
        start, end, delivery, holdings.tariff_rows_for, fx=fx,
        bookings=getattr(holdings, "bookings", ()), orders=getattr(holdings, "orders", None),
        gas_price=gas_price,
    )
    return marginal.choice, marginal


def _route_cost_eur(holdings: Holdings, route: Any, delivery: Delivery) -> float | None:
    if route.total is None or not route.currency:
        return None
    try:
        return (
            route.total
            * conversion(
                f"{route.currency}/MWh",
                UNIT,
                holdings=holdings.fx,
                as_of=holdings.today,
                delivery=delivery,
            ).factor
        )
    except NormalisationError:
        return None


def _why(code: str, text: str, **params: Any) -> dict[str, Any]:
    """A reason the board cannot show a figure: the English sentence (exports, the API's own
    readers) and the code with its parameters, which the client says in the reader's language."""

    return {"reason": text, "reasons": [{"code": code, "params": params}]}


# ----------------------------------------------------------------------------- locational


def _pair(
    holdings: Holdings, hub: str, tenor: str, prices=None, reference: str = REFERENCE_HUB
) -> dict[str, Any]:
    """One locational row: ``hub`` − ``reference`` (TTF unless named) for the tenor
    (``month-ahead`` or ``day-ahead``).

    The spread, its range and percentile compare closes with closes. With ``prices`` (a
    ``price_resolver.PriceBook``), each front-month leg also carries ``resolved_price``: the
    one price every other screen shows for that hub and month now (P-08).
    """

    code = "MA" if tenor == "month-ahead" else "DA"
    mine, ref = _same_class_legs(holdings, hub, reference, tenor)
    days = sorted(set(mine) & set(ref))
    out: dict[str, Any] = {"tenor": code, "available": False}
    if not days:
        out.update(
            _why(
                "no_close_both",
                f"no {code} close held for both {hub} and {reference}",
                tenor=code,
                hub=hub,
                reference=reference,
            )
        )
        return out
    since = holdings.today - timedelta(days=HISTORY_DAYS)
    series: list[tuple[date, float]] = []
    for day in days:
        if day < since:
            continue
        a, _fx_a = _eur(holdings, mine[day])
        b, _fx_b = _eur(holdings, ref[day])
        if a is not None and b is not None:
            series.append((day, a - b))
    last_day = days[-1]
    last, last_ref = mine[last_day], ref[last_day]
    start = last.get("period_start_utc")
    end = last.get("period_end_utc")
    if code == "MA" and start is not None and end is not None:
        first = start.date() if hasattr(start, "date") else start
        final = (end.date() if hasattr(end, "date") else end) - timedelta(days=1)
        delivery = Delivery(first, final, "month", f"{first:%b}-{first:%y}")
    else:
        from eurogas_nexus.domain.market.products import resolve_product

        # The day-ahead product's delivery: the next working day (Friday's DA is Monday).
        tomorrow = resolve_product("DA", holdings.today).first_gas_day
        delivery = Delivery(tomorrow, tomorrow, "day_ahead", tomorrow.isoformat())
    a, fx_a = _eur(holdings, last, delivery=delivery if code == "MA" else None)
    b, _ = _eur(holdings, last_ref, delivery=delivery if code == "MA" else None)
    if a is None or b is None:
        out.update(_why("no_fx_delivery", "FX for the delivery period not held"))
        return out
    close_gross = a - b
    routes: dict[tuple[str, str], tuple[Any, Any]] = {}

    def to_eur(_name: str, value: float, unit: str) -> float | None:
        # The FX of the close day for the delivery period, as the closes and Today read it.
        try:
            conv = conversion(unit, UNIT, holdings=holdings.fx, as_of=last_day,
                              delivery=delivery if code == "MA" else None)
        except NormalisationError:
            return None
        return value * conv.factor

    def route_cost(start: str, end: str, gas_price: float) -> float | None:
        # Fuel gas is valued at the gas at the route's start (the cheaper hub).
        choice, marginal = _route(holdings, start, end, delivery, gas_price=gas_price)
        routes[(start, end)] = (choice, marginal)
        capacity = _route_cost_eur(holdings, choice.chosen, delivery)
        return None if capacity is None else capacity + marginal.holder

    # The one spread service: the legs at the one price for the month now (a live tick when
    # current), the closes for a past day or the day-ahead (its contract is a new one daily).
    spread = locational_spread(
        hub, reference, delivery,
        legs={hub: {"value": float(last["price"]), "unit": str(last["unit"])},
              reference: {"value": float(last_ref["price"]), "unit": str(last_ref["unit"])}},
        to_eur=to_eur, route_cost=route_cost,
        prices=prices if code == "MA" else None,
    )
    if spread["gross"] is None:
        out.update(_why("no_fx_delivery", "FX for the delivery period not held"))
        return out
    a, b = spread["legs"][hub]["eur"], spread["legs"][reference]["eur"]
    gross = spread["gross"]
    start_hub, end_hub = spread["from"], spread["to"]
    choice, marginal = routes[(start_hub, end_hub)]
    route = choice.chosen
    cost = spread["cost"]
    values = [value for _day, value in series]
    # Each leg in the hub's own quotation (NBP in p/th), at the price the spread used.
    native_a, unit_a = _native(hub, {"price": spread["legs"][hub]["value"],
                                     "unit": spread["legs"][hub]["unit"]})
    native_b, unit_b = _native(reference, {"price": spread["legs"][reference]["value"],
                                           "unit": spread["legs"][reference]["unit"]})
    classes = [_klass(last), _klass(last_ref)]
    if fx_a is not None:
        classes.append(fx_a.input_class)
    if cost is not None:
        classes.append(route.input_class)
    out.update(
        {
            "available": True,
            "close_day": last_day.isoformat(),
            "delivery": delivery.label if code == "MA" else "DA",
            "legs": [
                {"hub": hub, "native_value": native_a, "native_unit": unit_a, "value": a,
                 "day": last_day.isoformat(), "source_system": last.get("source_system"),
                 "simulated": bool(last.get("simulated")),
                 **_leg_price(prices, hub, code, delivery)},
                {"hub": reference, "native_value": native_b, "native_unit": unit_b, "value": b,
                 "day": last_day.isoformat(), "source_system": last_ref.get("source_system"),
                 "simulated": bool(last_ref.get("simulated")),
                 **_leg_price(prices, reference, code, delivery)},
            ],
            "gross": gross,
            # Hub minus reference; the legs' prices (``price_basis``: the one price now, or
            # the closes of ``close_day``); the spread at the closes stays beside it, the one
            # its range and percentile compare with.
            "sign": spread["sign"],
            "price_basis": spread["price_basis"],
            "close_gross": close_gross,
            "direction": spread["direction"],
            "cost": cost,
            "net": spread["net"],
            "verdict": spread["verdict"],
            "route": {
                "hubs": list(route.hubs),
                "through": list(route.hubs[1:-1]),
                "complete": route.complete,
                "missing": route.missing_legs(),
                # Which capacity product priced it, the flow charges, what a holder of
                # capacity pays and the yearly capacity it has sunk (quant review 3.7).
                "product": marginal.product,
                "gas_years": route.gas_years,
                "issues": list(choice.issues),
                "marginal": marginal.as_dict(),
            },
            "percentile": _percentile(values, gross),
            "range": {"low": min(values), "high": max(values), "days": len(values)}
            if values
            else None,
            "spark": {
                "days": [day.isoformat() for day, _v in series[-SPARK_DAYS:]],
                "values": [value for _d, value in series[-SPARK_DAYS:]],
            },
            "input_class": weakest(classes),
            "simulated": "simulated" in classes,
        }
    )
    return out


def _leg_price(prices, hub: str, code: str, delivery: Delivery) -> dict[str, Any]:
    """``{"resolved_price": ...}`` for a front-month leg when a price book is given."""

    if prices is None or code != "MA":
        return {}
    from eurogas_nexus.application.price_resolver import price_payload

    found = prices.resolve(hub, delivery.first, delivery.last + timedelta(days=1))
    return {"resolved_price": price_payload(found)}


def locational_rows(
    holdings: Holdings,
    hubs: Sequence[str],
    prices=None,
    pairs: Sequence[tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Each hub against TTF, or with ``pairs`` each ``(hub, reference)`` the desk named
    (Desk → Board: TTF–NBP, ZTP–NBP, ...), priced by the same rule."""

    wanted = (
        list(pairs)
        if pairs is not None
        else [(hub, REFERENCE_HUB) for hub in hubs if hub != REFERENCE_HUB]
    )
    rows = []
    for hub, reference in wanted:
        rows.append(
            {
                "pair": f"{hub}–{reference}",
                "hub": hub,
                "reference": reference,
                "tenors": [
                    _pair(holdings, hub, "month-ahead", prices, reference),
                    _pair(holdings, hub, "day-ahead", reference=reference),
                ],
                "spec": {
                    "kind": "curve",
                    "legs": [{"hub": hub, "weight": 1}, {"hub": reference, "weight": -1}],
                    "unit": UNIT,
                    "fx": "forward",
                    "cost": {"from_hub": reference, "to_hub": hub},
                },
            }
        )
    return rows


# ----------------------------------------------------------------------------- time


def _latest(holdings: Holdings, hub: str, tenor: str) -> dict[str, Any] | None:
    closes = _daily(holdings, hub, tenor)
    return closes[max(closes)] if closes else None


def _latest_same_class(holdings: Holdings, hub: str, near: str, far: str
                       ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """The newest close of two tenors, both real or both simulated (never one of each).

    Real closes are used where both tenors have one; the newest common day when there is one,
    else each tenor's newest (the row then states each leg's day).
    """

    def split(tenor: str) -> tuple[dict, dict]:
        real: dict = {}
        simulated: dict = {}
        for row in holdings.rows:
            if row.get("hub") != hub or str(row.get("tenor")) != tenor:
                continue
            if not row.get("hub_resolved", True):
                continue
            bucket = simulated if row.get("simulated") else real
            held = bucket.get(row["day"])
            if held is None or row["observed_at_utc"] > held["observed_at_utc"]:
                bucket[row["day"]] = row
        return real, simulated

    real_near, sim_near = split(near)
    real_far, sim_far = split(far)
    for a, b in ((real_near, real_far), (sim_near, sim_far)):
        if a and b:
            common = set(a) & set(b)
            if common:
                day = max(common)
                return a[day], b[day]
            return a[max(a)], b[max(b)]
    return None, None


def _per_mwh(row: Mapping[str, Any]) -> float | None:
    value = row.get("price_mwh")
    return float(value) if value is not None else None


def _season_months(today: date) -> tuple[list[date], list[date]]:
    """The next summer that has not begun (Apr–Sep) and the winter after it (Oct–Mar)."""

    year = today.year if today.month < 4 else today.year + 1
    summer = [date(year, month, 1) for month in range(4, 10)]
    winter = [date(year, month, 1) for month in (10, 11, 12)]
    winter += [date(year + 1, month, 1) for month in (1, 2, 3)]
    return summer, winter


def _average(curve: Mapping[str, Mapping[str, Any]], months: Sequence[date]):
    rows = [curve.get(month.isoformat()) for month in months]
    if any(row is None or _per_mwh(row) is None for row in rows):
        return None, [m for m, row in zip(months, rows, strict=True) if row is None]
    return sum(_per_mwh(row) for row in rows) / len(rows), []  # type: ignore[misc]


def time_rows(holdings: Holdings, hub: str, carry: Mapping[str, Any] | None) -> dict[str, Any]:
    curve = _curve_points(holdings.rows, hub, holdings.today)
    months = sorted(curve)
    currency = None
    out: list[dict[str, Any]] = []

    def add(key: str, label: str, near, far, *, spec=None, extra=None) -> None:
        nonlocal currency
        if near is None or far is None:
            out.append({"key": key, "label": label, "available": False, **(extra or {})})
            return
        value = near - far
        out.append(
            {
                "key": key,
                "label": label,
                "available": True,
                "value": value,
                "near": near,
                "far": far,
                "spec": spec,
                **(extra or {}),
            }
        )

    da, ma = _latest_same_class(holdings, hub, "day-ahead", "month-ahead")
    for row in (da, ma, *(curve[m] for m in months[:1])):
        if row is not None and currency is None:
            currency = str(row.get("unit_mwh") or "").split("/")[0] or None

    def history(near: str, far: str) -> dict[str, Any]:
        return {
            "kind": "history",
            "legs": [
                {"hub": hub, "tenor": near, "weight": 1},
                {"hub": hub, "tenor": far, "weight": -1},
            ],
        }

    add(
        "da_ma",
        "DA − MA",
        _per_mwh(da) if da else None,
        _per_mwh(ma) if ma else None,
        spec=history("DA", "MA"),
        extra=({"near_day": da["day"].isoformat(), "far_day": ma["day"].isoformat(),
                "simulated": bool(da.get("simulated"))} if da and ma
               else _why("no_da_or_ma", "DA or MA close not held")),
    )
    if len(months) >= 2:
        m1, m2 = curve[months[0]], curve[months[1]]
        add(
            "m1_m2",
            f"{m1['_label']} − {m2['_label']}",
            _per_mwh(m1),
            _per_mwh(m2),
            spec=history("M+1", "M+2"),
        )
    else:
        add(
            "m1_m2",
            "M+1 − M+2",
            None,
            None,
            extra=_why("no_two_months", "two forward months not held"),
        )
    summer, winter = _season_months(holdings.today)
    sum_avg, sum_gap = _average(curve, summer)
    win_avg, win_gap = _average(curve, winter)
    season = f"Win-{winter[0]:%y} − Sum-{summer[0]:%y}"
    extra: dict[str, Any] = {}
    if sum_avg is None or win_avg is None:
        gap = sum_gap + win_gap
        extra.update(
            _why(
                "months_not_held",
                "months not held: " + ", ".join(f"{m:%b-%y}" for m in gap),
                months=[f"{m:%Y-%m}" for m in gap],
            )
        )
    elif carry is not None:
        cost = carry_cost(carry, sum_avg)
        extra["carry"] = cost
        if cost.get("total") is not None:
            extra["net_of_carry"] = win_avg - sum_avg - cost["total"]
    else:
        extra["carry"] = {
            "total": None,
            **_why("no_carry", "storage costs not in the firm's assumption set"),
        }
    add("win_sum", season, win_avg, sum_avg, extra=extra)
    cal1 = [date(holdings.today.year + 1, m, 1) for m in range(1, 13)]
    cal2 = [date(holdings.today.year + 2, m, 1) for m in range(1, 13)]
    c1, gap1 = _average(curve, cal1)
    c2, gap2 = _average(curve, cal2)
    cal_extra: dict[str, Any] = {}
    if c1 is None or c2 is None:
        cal_extra.update(
            _why(
                "months_count_not_held",
                f"{len(gap1) + len(gap2)} months not held",
                count=len(gap1) + len(gap2),
            )
        )
    elif _identical_simulated_years(curve, cal1, cal2):
        # Two simulated years with the same shape: their difference is the simulator's, not a
        # finding. Said so instead of a spread of 0.000.
        c1 = c2 = None
        cal_extra = {
            **_why("uninformative", "not informative on simulated data"),
            "uninformative": True,
        }
    add(
        f"cal{cal1[0]:%y}_cal{cal2[0]:%y}",
        f"Cal-{cal1[0]:%y} − Cal-{cal2[0]:%y}",
        c1,
        c2,
        extra=cal_extra,
    )
    simulated = any(
        row is not None and row.get("simulated")
        for row in (da, ma, *(curve[m] for m in months[:24]))
    )
    unit = f"{currency}/MWh" if currency else UNIT
    native_unit = _native_quote(hub, unit)
    for row in out:
        if not row.get("available"):
            continue
        # NBP in pence per therm like the Prices board (the shared unit rule); the per-MWh
        # figure in the reporting currency on hover.
        row["native_value"] = _in_unit(hub, row["value"], unit)
        if row.get("net_of_carry") is not None:
            row["native_net_of_carry"] = _in_unit(hub, row["net_of_carry"], unit)
        row["reporting_value"] = _reporting(holdings, row["value"], unit)
    return {
        "hub": hub,
        "unit": unit,
        "native_unit": native_unit,
        "reporting_unit": UNIT,
        "rows": out,
        "simulated": simulated,
    }


def _native_quote(hub: str, unit: str) -> str:
    from eurogas_nexus.application.projections.daily_closes import in_native_unit

    return in_native_unit(hub, 1.0, unit)[1]


def _in_unit(hub: str, value: float, unit: str) -> float:
    """A per-MWh difference in the hub's quotation (linear, so a spread converts as a price)."""

    from eurogas_nexus.application.projections.daily_closes import in_native_unit

    return in_native_unit(hub, value, unit)[0]


def _reporting(holdings: Holdings, value: float, unit: str) -> float | None:
    if unit == UNIT:
        return value
    try:
        conv = conversion(unit, UNIT, holdings=holdings.fx, as_of=holdings.today)
    except NormalisationError:
        return None
    return value * conv.factor


def _identical_simulated_years(curve, first: Sequence[date], second: Sequence[date]) -> bool:
    """Both years simulated and month for month the same price (a repeated demo shape)."""

    rows = [curve.get(month.isoformat()) for month in (*first, *second)]
    if any(row is None or not row.get("simulated") for row in rows):
        return False
    a = [_per_mwh(curve[m.isoformat()]) for m in first]
    b = [_per_mwh(curve[m.isoformat()]) for m in second]
    return all(
        x is not None and y is not None and abs(x - y) < 1e-6 for x, y in zip(a, b, strict=True)
    )


#: The firm's assumption keys a storage carry reads.
CARRY_KEYS = (
    "storage.capacity_fee",
    "storage.injection_fee",
    "storage.withdrawal_fee",
    "storage.fuel",
    "financing.rate",
)


def carry_cost(carry: Mapping[str, Any], summer_price: float) -> dict[str, Any]:
    """Win − Sum's cost of holding gas, per MWh: fees, fuel at the summer price, financing of
    the summer price for six months; only the assumption keys held count (named)."""

    parts: dict[str, float] = {}
    for key in ("storage.capacity_fee", "storage.injection_fee", "storage.withdrawal_fee"):
        if carry.get(key) is not None:
            parts[key] = float(carry[key])
    if carry.get("storage.fuel") is not None:
        parts["storage.fuel"] = float(carry["storage.fuel"]) / 100 * summer_price
    if carry.get("financing.rate") is not None:
        parts["financing.rate"] = float(carry["financing.rate"]) / 100 * 0.5 * summer_price
    if not parts:
        return {"total": None, **_why("no_carry", "storage costs not in the firm's assumption set")}
    return {
        "total": sum(parts.values()),
        "parts": parts,
        "missing": [key for key in CARRY_KEYS if key not in parts],
    }


# ----------------------------------------------------------------------------- the board


def board(
    holdings: Holdings,
    hubs: Sequence[str],
    *,
    carry: Mapping[str, Any] | None,
    cross: Sequence[dict[str, Any]] = (),
    prices=None,
    pairs: Sequence[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """The whole board for ``hubs`` (focus hubs first, then the majors).

    ``prices`` (a ``price_resolver.PriceBook`` for now) adds each front-month leg's
    ``resolved_price``; a board for a past day is read without it. With ``pairs`` (Desk →
    Board) the locational rows are those pairs and the time rows are for exactly ``hubs``,
    held or not, so a hub without prices says so instead of dropping out.
    """

    order = list(dict.fromkeys([*hubs, *MAJOR_HUBS]))
    held = set(holdings.hubs())
    shown = [hub for hub in order if hub in held] or [hub for hub in order][:6]
    if pairs is not None:
        shown = list(dict.fromkeys(hubs))
    locational = locational_rows(holdings, shown, prices, pairs)
    time = [time_rows(holdings, hub, carry) for hub in (shown if pairs is not None else shown[:4])]
    simulated = (
        any(t.get("simulated") for row in locational for t in row["tenors"])
        or any(item["simulated"] for item in time)
        or any(item.get("simulated") for item in cross)
    )
    return {
        "as_of": holdings.today.isoformat(),
        "unit": UNIT,
        "reference": REFERENCE_HUB,
        "hubs": shown,
        "locational": locational,
        "time": time,
        "cross": list(cross),
        "simulated": simulated,
    }


# ----------------------------------------------------------------------------- reads


def carry_inputs(session, caller) -> dict[str, Any] | None:
    """The firm's storage carry assumptions held in its approved set (None when none)."""

    from eurogas_nexus.application.valuation_snapshot import open_valuation_snapshot

    reader = open_valuation_snapshot(session, caller=caller)
    held = {}
    for key in CARRY_KEYS:
        item = reader.assumption(key)
        if item.held and item.value is not None:
            held[key] = float(item.value)
    return held or None


def _month_after(today: date, months: int) -> str:
    index = today.year * 12 + today.month - 1 + months
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def cross_rows(session, caller, today: date) -> list[dict[str, Any]]:
    """Henry Hub against TTF delivered (the desk's standard cargo through the CP-12 chain) and
    the clean spark spread where power and carbon are held."""

    from eurogas_nexus.application.lng_cargo_economics import CargoEconomicsError, cargo_economics

    arrival = _month_after(today, 2)
    rows: list[dict[str, Any]] = []
    failed = _why("no_cargo_priced", "no cargo priced")
    try:
        result = cargo_economics(
            session,
            {
                "arrival_month": arrival,
                "cargoes": [
                    {
                        "cargo_id": "standard",
                        "term": "FOB",
                        "standard": True,
                        "pricing_month": _month_after(today, 1),
                    }
                ],
            },
            caller=caller,
        )
    except CargoEconomicsError as exc:
        result = None
        failed = _why(f"cargo.{exc.code}", exc.message)
    cargo = (result or {}).get("cargoes", [None])[0] if result else None
    row: dict[str, Any] = {
        "key": "hh_ttf",
        "label": "HH − TTF delivered",
        "available": False,
        "arrival": arrival,
    }
    if cargo is None:
        row.update(failed if result is None else _why("no_cargo_priced", "no cargo priced"))
    elif cargo.get("blocked"):
        row.update(_why(f"cargo.{cargo['blocked']}", cargo["blocked"]))
    else:
        priced = [
            t for t in cargo["terminals"] if t.get("reason") is None and t.get("delivered_spread")
        ]
        first = priced[0] if priced else None
        chosen = next((t for t in priced if t["hub"] == REFERENCE_HUB), first)
        if chosen is None:
            row.update(_why("no_terminal_priced", "no terminal priced"))
        else:
            spread = chosen["delivered_spread"]
            hh = next((leg for leg in cargo["legs"] if leg["key"] == "hh"), None)
            row.update(
                {
                    "available": True,
                    "terminal": chosen["name"],
                    "hub": chosen["hub"],
                    "currency": chosen["currency"],
                    "hh": None if hh is None else hh["amount"],
                    "hh_source": None if hh is None else hh["source"],
                    "hub_price": spread["hub_per_mwh"],
                    "delivered": spread["delivered_per_mwh"],
                    "value": spread["arb_per_mwh"],
                    "netback_usd_mmbtu": spread["fob_netback_usd_mmbtu"],
                    "assumptions": cargo["assumptions"],
                    "input_class": chosen["grade"],
                    "simulated": chosen["grade"] == "simulated",
                }
            )
    rows.append(row)
    rows.append(_clean_spark(session))
    return rows


def _clean_spark(session) -> dict[str, Any]:
    from eurogas_nexus.application.identity_resolution import identity_clause
    from eurogas_nexus.db.models import MarketObservationRecord
    from eurogas_nexus.db.models.power import PowerObservationRecord

    power = (
        session.query(PowerObservationRecord.observation_id)
        .filter(identity_clause(session, PowerObservationRecord))
        .first()
        is not None
    )
    carbon = (
        session.query(MarketObservationRecord.observation_id)
        .filter(MarketObservationRecord.product.ilike("%EUA%"))
        .filter(identity_clause(session, MarketObservationRecord))
        .first()
        is not None
    )
    missing = [
        _why(code, text)
        for code, text, held in (
            ("no_power_price", "no power price held", power),
            ("no_carbon_price", "no carbon (EUA) price held", carbon),
        )
        if not held
    ] or [_why("not_computed", "not computed yet")]
    return {
        "key": "clean_spark",
        "label": "Clean spark",
        "available": False,
        "reason": "; ".join(item["reason"] for item in missing),
        "reasons": [reason for item in missing for reason in item["reasons"]],
    }
