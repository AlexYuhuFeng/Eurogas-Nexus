"""A hypothetical cargo, priced at the terminals that could take it (decision support only).

"If I have a DES cargo of 140,000 m3 arriving tomorrow at NWE, how should I price it?" is
answered from the engines that already price cargoes, never from a model and never by a figure
written here:

* **the cargo's energy** through the units authority (``domain/market/units.py``): liquid LNG
  m3 at the desk's stated MWh per m3 (``DESK_ASSUMED_LNG_MWH_PER_M3``), gas m3 at the desk's
  gross calorific value, or an energy unit as stated; the factor is said and overridable;
* **the candidate terminals** from the registers the cargo study reads
  (``lng_cargo_economics._terminals``: the firm's terms, the tariff register, the published
  tariffs), narrowed to a region, a hub or named terminals. A region is the held region model:
  NWE is :data:`eurogas_nexus.domain.fundamentals.balance.NWE_COUNTRIES` (the countries the NW
  Europe balance reads), its hubs the hub registry's European gas hubs in those countries;
* **what the terminal can physically take**: the largest cargo class a held tariff offers
  (``domain/portfolio/lng_bid.CARGO_CLASSES``); berth, draught and ship-size limits are not
  held in any register and the answer says so;
* **the monthly economics** (cost at the ship's rail, netback, margin, every cost line with its
  class and source) from the cargo-economics engine for the arrival month, unchanged
  (``lng_cargo_economics._price_one``, ``domain/lng/cargo_economics.evaluate_cargo``);
* **the send-out view**: the gas days the cargo is sent out on (a held slot's rate, the tariff
  register's send-out days, or the stated assumption), each priced by the most specific product
  that delivers it - its own quote (WD, DA), the weekend, the balance of month, else the
  month - through the whole-book planner's strip-aware read (``whole_book_run._Money``); the
  energy-weighted hub price of those days replaces the month's in the same engine, so a cargo
  arriving tomorrow is never priced off an expired month. The cargo is ranked on this view;
  the arrival-month view stays beside it;
* **the break-even DES price** is the netback at the ship's rail (the engine's figure), stated
  in the hub's currency per MWh, in EUR/MWh and in USD/MMBtu at the arrival month's FX the
  engine reads, each conversion naming its rate. With no price offered the engine is given a
  zero DES price only to run (the netback does not depend on it) and no margin is shown.

Every figure the question did not state is an assumption listed with the request field that
overrides it. Nothing is stored, offered, nominated or sent.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from eurogas_nexus.application import lng_cargo_economics as economics
from eurogas_nexus.application.lng_cargo_economics import CargoEconomicsError
from eurogas_nexus.domain.lng.cargo_economics import (
    MMBTU_PER_MWH,
    Valued,
    evaluate_cargo,
    missing,
)
from eurogas_nexus.domain.valuation.periods import DeliveryPeriod
from eurogas_nexus.domain.valuation.quality import InputClass, weakest

#: The regions a question may name, each a set of countries from held reference data.
REGION_SOURCES = {
    "NWE": "the NW Europe balance's countries (domain/fundamentals/balance.py)",
    "ALL": "every terminal the cargo study's registers offer",
}
#: The region code that means no country filter: every terminal offered.
ALL_REGION = "ALL"
#: The longest arrival window (gas days) a question may state; a longer one is cut, and said.
MAX_ARRIVAL_WINDOW_DAYS = 31
#: The window priced when a question states no arrival (an assumption, said).
DEFAULT_WINDOW_DAYS = 7
#: The cargo priced when a question states no size (an assumption, said).
STANDARD_CARGO_M3 = 140_000
#: Gas days a cargo is assumed to be sent out over when neither the request, a held slot nor
#: the tariff register states it. An assumption, said with every answer that uses it, and
#: overridden by ``send_out_days`` or ``send_out_mwh_per_day``.
ASSUMED_SEND_OUT_DAYS = 20
#: The volume and energy units a question may state the cargo in.
VOLUME_UNITS = ("m3", "sm3", "MWh", "GWh", "TWh", "MMBtu", "TBtu", "therm")
MULTIPLIERS = {"": Decimal(1), "thousand": Decimal(1000), "ten_thousand": Decimal(10_000),
               "million": Decimal(1_000_000)}
_CARGO_ID = "hypothetical"
_Q4 = Decimal("0.0001")
_Q2 = Decimal("0.01")


def region_countries(region: str) -> tuple[str, ...]:
    """The countries a region names, from the held region model; raises when unknown."""

    from eurogas_nexus.domain.fundamentals.balance import NWE_COUNTRIES

    regions = {"NWE": tuple(NWE_COUNTRIES)}
    code = (region or "").strip().upper()
    if code not in regions:
        raise CargoEconomicsError(
            "unknown_region",
            f"Unknown region {region!r}; known: {', '.join(sorted(regions))}.",
        )
    return regions[code]


def region_hubs(countries: tuple[str, ...]) -> list[str]:
    """The hub registry's European gas hubs whose country is in ``countries``."""

    from eurogas_nexus.domain.ontology.markets import european_gas_hubs, find_market

    return [
        code
        for code in european_gas_hubs()
        if (market := find_market(code)) is not None and market.country in countries
    ]


# ------------------------------------------------------------------ the stated cargo


def _f(value: Decimal | None, places: Decimal = _Q4) -> float | None:
    return None if value is None else float(value.quantize(places))


def cargo_energy(request: dict[str, Any]) -> dict[str, Any]:
    """The cargo's energy in MWh and MMBtu, with the factor used and whether it is assumed."""

    from eurogas_nexus.domain.market.units import (
        DESK_ASSUMED_GCV_KWH_PER_M3,
        DESK_ASSUMED_LNG_MWH_PER_M3,
        DESK_GCV_REFERENCE_CONDITIONS,
        SLOT_ENERGY_UNITS,
        UnitConversionError,
        convert_energy,
        slot_energy_mwh,
        volume_to_mwh,
    )

    unit = request["volume_unit"]
    stated = Decimal(str(request["volume"])) * MULTIPLIERS[request.get("volume_multiplier") or ""]
    factor: dict[str, Any] | None = None
    try:
        if unit == "m3":
            given = request.get("mwh_per_m3_lng")
            per_m3 = DESK_ASSUMED_LNG_MWH_PER_M3 if given is None else Decimal(str(given))
            mwh, _ = slot_energy_mwh(stated, "m3_lng", per_m3)
            factor = {
                "value": float(per_m3),
                "unit": "MWh per m3 of LNG",
                "assumed": given is None,
                "source": "desk assumption (units authority)" if given is None else "entered",
                "override": "mwh_per_m3_lng",
            }
        elif unit == "sm3":
            given = request.get("gcv_kwh_per_m3")
            gcv = DESK_ASSUMED_GCV_KWH_PER_M3 if given is None else float(given)
            mwh = Decimal(str(volume_to_mwh(float(stated), gcv)))
            factor = {
                "value": gcv,
                "unit": f"kWh per m3 of gas ({DESK_GCV_REFERENCE_CONDITIONS})",
                "assumed": given is None,
                "source": "desk assumption (units authority)" if given is None else "entered",
                "override": "gcv_kwh_per_m3",
            }
        elif unit in SLOT_ENERGY_UNITS:
            mwh, _ = slot_energy_mwh(stated, unit)
        elif unit == "TWh":
            mwh = Decimal(str(convert_energy(float(stated), "TWh", "MWh")))
        elif unit == "TBtu":
            # A TBtu is a million MMBtu: the MMBtu factor of the units authority.
            mwh, _ = slot_energy_mwh(stated * Decimal(1_000_000), "MMBtu")
        else:
            raise CargoEconomicsError("unknown_unit", f"Unknown unit {unit!r}.")
    except UnitConversionError as exc:
        raise CargoEconomicsError("conversion_invalid", str(exc)) from exc
    return {
        "stated": float(stated),
        "unit": unit,
        "mwh": mwh,
        "mmbtu": mwh * MMBTU_PER_MWH,
        "factor": factor,
    }


_RELATIVE = re.compile(r"^\+(\d{1,3})$")
_NO_YEAR_DAY = re.compile(r"^--(\d{2})-(\d{2})$")
_NO_YEAR_MONTH = re.compile(r"^--(\d{2})$")


def resolve_arrival(text: str, today: date) -> dict[str, Any]:
    """The arrival gas day a question names: ``today``, ``tomorrow``, ``+N`` days, a date
    (``YYYY-MM-DD``, or ``--MM-DD`` for its next occurrence), or a month (``YYYY-MM``, or
    ``--MM`` for its next occurrence), whose first gas day is assumed (today's, for the
    current month)."""

    raw = (text or "").strip().lower()
    assumed = None
    try:
        if raw == "today":
            day = today
        elif raw == "tomorrow":
            day = today + timedelta(days=1)
        elif match := _RELATIVE.match(raw):
            day = today + timedelta(days=int(match.group(1)))
        elif match := _NO_YEAR_DAY.match(raw):
            month, dom = int(match.group(1)), int(match.group(2))
            day = date(today.year, month, dom)
            if day < today:
                day = date(today.year + 1, month, dom)
        elif re.match(r"^\d{4}-\d{2}-\d{2}$", raw):
            day = date.fromisoformat(raw)
        else:
            if match := _NO_YEAR_MONTH.match(raw):
                month = int(match.group(1))
                year = today.year if month >= today.month else today.year + 1
            elif re.match(r"^\d{4}-\d{2}$", raw):
                year, month = int(raw[:4]), int(raw[5:7])
            else:
                raise ValueError(raw)
            day = date(year, month, 1)
            if day.year == today.year and day.month == today.month:
                day = today
            assumed = "month"
    except ValueError as exc:
        raise CargoEconomicsError(
            "arrival_invalid",
            "Arrival is today, tomorrow, +N days, a date or a month.",
        ) from exc
    if day < today:
        raise CargoEconomicsError("arrival_in_the_past", "The arrival day has passed.")
    if day > today + timedelta(days=730):
        raise CargoEconomicsError("arrival_too_far", "The arrival is more than two years out.")
    return {"stated": text, "gas_day": day, "month": f"{day:%Y-%m}", "assumed": assumed}


def _month_code(text: str | None, today: date) -> str | None:
    """``YYYY-MM`` from ``YYYY-MM`` or ``--MM`` (its next occurrence, this month included)."""

    if not text:
        return None
    if match := _NO_YEAR_MONTH.match(text):
        month = int(match.group(1))
        year = today.year if month >= today.month else today.year + 1
        return f"{year:04d}-{month:02d}"
    if re.match(r"^\d{4}-(0[1-9]|1[0-2])$", text):
        return text
    raise CargoEconomicsError("price_month_invalid", f"Unknown pricing month {text!r}.")


# ------------------------------------------------------------------ terminals


def _registered_countries(session) -> dict[str, str]:
    """Country of each terminal the firm's terms or the tariff register name."""

    from eurogas_nexus.db.models import LngTerminalTariffRecord, LngTerminalTermsRecord

    found: dict[str, str] = {}
    for row in session.query(LngTerminalTariffRecord).all():
        if row.country:
            found.setdefault(row.terminal_id, row.country)
    for row in session.query(LngTerminalTermsRecord).all():
        if row.country:
            found[row.terminal_id] = row.country
    return found


def _country(terminal, registered: dict[str, str]) -> str | None:
    published = terminal.published
    return registered.get(terminal.terminal_id) or (published.country if published else None)


def _matches(terminal, word: str) -> bool:
    text = word.strip().lower()
    if not text:
        return False
    published = terminal.published
    return (
        terminal.terminal_id.lower() == text
        or terminal.name.lower() == text
        or terminal.name.lower().startswith(text + " ")
        or (published is not None and published.known_as(text))
    )


def candidates(session, request: dict[str, Any]) -> dict[str, Any]:
    """The terminals the question names: terminals (ids or names), a hub, a region; NWE when
    nothing is named (an assumption)."""

    every = economics._terminals(session, [], study=True)
    registered = _registered_countries(session)
    words = [str(word) for word in request.get("terminals") or []]
    hub = (request.get("hub") or "").strip().upper() or None
    region = (request.get("region") or "").strip().upper() or None
    assumed_region = False
    if not words and not hub and not region:
        region, assumed_region = "NWE", True
    chosen = list(every)
    unresolved: list[str] = []
    if words:
        named = []
        for word in words:
            hit = next((t for t in every if _matches(t, word)), None)
            if hit is None:
                # A demo or firm-only terminal named by id (``_terminals`` drops demo by default).
                hit = next(iter(economics._terminals(session, [word], study=True)), None)
            if hit is None:
                unresolved.append(word)
            elif hit not in named:
                named.append(hit)
        chosen = named
    region_payload = None
    if region == ALL_REGION:
        # Every terminal the study register offers (narrowed by terminals or a hub if named).
        countries = tuple(sorted({c for t in chosen if (c := _country(t, registered))}))
        hubs = sorted({t.hub for t in chosen if t.hub})
        region_payload = {
            "code": ALL_REGION,
            "countries": list(countries),
            "hubs": hubs,
            "declared_in": REGION_SOURCES[ALL_REGION],
            "assumed": False,
        }
    elif region:
        countries = region_countries(region)
        hubs = region_hubs(countries)
        chosen = [
            t for t in chosen
            if _country(t, registered) in countries
            or (not _country(t, registered) and t.hub in hubs)
        ]
        region_payload = {
            "code": region,
            "countries": list(countries),
            "hubs": hubs,
            "declared_in": REGION_SOURCES[region],
            "assumed": assumed_region,
        }
    if hub:
        chosen = [t for t in chosen if t.hub == hub]
    return {
        "terminals": chosen,
        "unresolved": unresolved,
        "region": region_payload,
        "hub": hub,
        "countries": {t.terminal_id: _country(t, registered) for t in chosen},
    }


def size_limit(session, terminal_id: str, cargo_mwh: Decimal) -> dict[str, Any]:
    """The largest cargo a held tariff by cargo class offers at the terminal, and whether this
    cargo fits; ``held: False`` when no register holds a size limit for it."""

    from eurogas_nexus.db.models import LngTerminalTariffRecord, LngTerminalTermsRecord
    from eurogas_nexus.domain.portfolio.lng_bid import CARGO_CLASSES

    offered: dict[str, Any] | None = None
    source = ""
    firm = session.get(LngTerminalTermsRecord, terminal_id)
    if firm is not None and firm.by_cargo_class:
        offered, source = firm.by_cargo_class, "your terminal terms (cargo classes)"
    else:
        rows = (
            session.query(LngTerminalTariffRecord)
            .filter(LngTerminalTariffRecord.terminal_id == terminal_id)
            .filter(LngTerminalTariffRecord.charge_basis == "per_cargo_class")
            .all()
        )
        row = next((r for r in rows if r.by_cargo_class), None)
        if row is not None:
            offered, source = row.by_cargo_class, f"tariff register: {row.document_title}"
    if not offered:
        return {
            "held": False,
            "fits": None,
            "note": "No register holds this terminal's berth, draught or ship-size limits.",
        }
    classes = [(name, energy) for name, energy in CARGO_CLASSES if offered.get(name) is not None]
    if not classes:
        return {"held": False, "fits": None, "note": "No cargo class with a charge is held."}
    name, energy = classes[-1]
    # The register's own rule: a class takes a cargo up to 5 % above its nominal energy.
    limit = Decimal(str(energy)) * Decimal("1.05")
    return {
        "held": True,
        "fits": cargo_mwh <= limit,
        "largest_class": name,
        "limit_mwh": _f(limit, _Q2),
        "source": source,
        "note": "Berth and draught limits are not held in any register.",
    }


# ------------------------------------------------------------------ send-out


def _held_slot_rate(session, terminal, day: date) -> tuple[Decimal, str] | None:
    """The send-out rate of a regas slot the firm holds at the terminal on the arrival day and
    has not given to a cargo, MWh per gas day."""

    from eurogas_nexus.db.models import RegasSlotRecord

    moment = datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=12)
    for row in session.query(RegasSlotRecord).filter(RegasSlotRecord.cargo_id.is_(None)).all():
        start, end = row.window_start_utc, row.window_end_utc
        if start.tzinfo is None:
            start, end = start.replace(tzinfo=UTC), end.replace(tzinfo=UTC)
        if not (start <= moment < end) or not row.send_out_gwh_d:
            continue
        if _matches(terminal, row.terminal_name) or row.terminal_name.lower().startswith(
            terminal.name.lower().split(" (")[0]
        ):
            rate = Decimal(str(row.send_out_gwh_d)) * Decimal(1000)
            return rate, f"your regas slot {row.slot_id} ({row.send_out_gwh_d:g} GWh/d)"
    return None


def _register_send_out_days(session, terminal_id: str, product: str) -> tuple[int, str] | None:
    from eurogas_nexus.db.models import LngTerminalTariffRecord

    rows = (
        session.query(LngTerminalTariffRecord)
        .filter(LngTerminalTariffRecord.terminal_id == terminal_id)
        .all()
    )
    rows = [r for r in rows if r.sendout_days] or []
    row = next((r for r in rows if r.product == product), rows[0] if rows else None)
    if row is None:
        return None
    said = f"tariff register: {row.sendout_days:g} send-out days ({row.document_title})"
    return int(row.sendout_days), said


def send_out_rate(
    session, terminal, request: dict[str, Any], sent_out_mwh: Decimal, day: date
) -> dict[str, Any]:
    """MWh per gas day the cargo is sent out at, where it comes from and its class."""

    stated_rate = request.get("send_out_mwh_per_day")
    stated_days = request.get("send_out_days")
    if stated_rate:
        return {"rate": Decimal(str(stated_rate)), "source": "entered: send-out rate",
                "input_class": str(InputClass.ASSUMPTION), "assumed": False}
    if stated_days:
        return {"rate": sent_out_mwh / Decimal(int(stated_days)),
                "source": f"entered: {int(stated_days)} send-out days",
                "input_class": str(InputClass.ASSUMPTION), "assumed": False}
    if request.get("slot_held") is not False:
        held = _held_slot_rate(session, terminal, day)
        if held is not None:
            return {"rate": held[0], "source": held[1], "input_class": str(InputClass.FIRM_MARK),
                    "assumed": False}
    register = _register_send_out_days(session, terminal.terminal_id,
                                       request.get("product") or "spot")
    if register is not None:
        return {"rate": sent_out_mwh / Decimal(register[0]), "source": register[1],
                "input_class": str(InputClass.SOURCED), "assumed": False}
    return {
        "rate": sent_out_mwh / Decimal(ASSUMED_SEND_OUT_DAYS),
        "source": f"assumption: {ASSUMED_SEND_OUT_DAYS} send-out days (no slot or tariff "
        "states them)",
        "input_class": str(InputClass.ASSUMPTION),
        "assumed": True,
    }


def send_out_days(
    arrival: date, sent_out_mwh: Decimal, rate: Decimal
) -> list[tuple[date, Decimal]]:
    """The energy sent out per gas day from the start of the arrival gas day at a flat rate
    (``domain/lng/in_transit._send_out``, the cargo plan's own split)."""

    from eurogas_nexus.domain.lng.in_transit import _send_out
    from eurogas_nexus.domain.market.gas_day import (
        DEFAULT_GAS_DAY_CALENDAR,
        gas_day_start_for_date,
    )

    if sent_out_mwh <= 0 or rate <= 0:
        return []
    split, _end = _send_out(
        gas_day_start_for_date(arrival), float(sent_out_mwh), float(rate),
        DEFAULT_GAS_DAY_CALENDAR,
    )
    days = [(date.fromisoformat(label), Decimal(str(mwh))) for label, mwh in split if mwh > 1e-6]
    return days


def _product_name(basis: str, day: date, today: date, item) -> str:
    """The desk's product name for what priced a gas day (UX rule 9)."""

    if basis == "gas day":
        return "WD" if day == today else "DA" if day == today + timedelta(days=1) else "gas day"
    if basis == "weekend":
        return "WE"
    if basis == "balance of month":
        return "BOM"
    return f"{day:%b}-{day:%y}"


def prompt_price(reader, hub: str, days: list[tuple[date, Decimal]], today: date) -> dict[str, Any]:
    """The send-out days priced as the whole-book planner prices a gas day, and their
    energy-weighted price in the hub's currency per MWh (``None`` when a day has no price)."""

    from eurogas_nexus.application.whole_book_run import _Money

    money = _Money(reader)
    segments: list[dict[str, Any]] = []
    missing_days: list[str] = []
    classes: list[InputClass] = []
    weighted = Decimal(0)
    energy = Decimal(0)
    for day, mwh in days:
        item, basis = money._priced(hub, day, "mid")
        if item.value is None:
            missing_days.append(day.isoformat())
            continue
        price = Decimal(str(item.value))
        klass = InputClass(item.input_class)
        classes.append(klass)
        weighted += price * mwh
        energy += mwh
        product = _product_name(basis, day, today, item)
        label = item.label or item.key
        last = segments[-1] if segments else None
        if (
            last is not None
            and last["product"] == product
            and last["source"] == label
            and date.fromisoformat(last["last_day"]) + timedelta(days=1) == day
        ):
            last["last_day"] = day.isoformat()
            last["days"] += 1
            last["mwh"] += mwh
            continue
        segments.append(
            {
                "product": product,
                "basis": basis,
                "first_day": day.isoformat(),
                "last_day": day.isoformat(),
                "days": 1,
                "mwh": mwh,
                "price": float(price.quantize(_Q4)),
                "input_class": str(klass),
                "simulated": klass == InputClass.SIMULATED,
                "source": label,
                "as_of": item.as_of_utc.isoformat() if item.as_of_utc else None,
            }
        )
    for segment in segments:
        segment["mwh"] = _f(segment["mwh"], _Q2)
    if missing_days or energy <= 0:
        return {"price": None, "segments": segments, "missing_days": missing_days,
                "input_class": str(InputClass.MISSING), "simulated": False, "source": ""}
    grade = weakest(classes)
    source = f"{hub} send-out " + "; ".join(
        f"{s['product']} {s['first_day']}" + (f" to {s['last_day']}" if s["days"] > 1 else "")
        for s in segments
    )
    return {
        "price": weighted / energy,
        "segments": segments,
        "missing_days": [],
        "input_class": str(grade),
        "simulated": InputClass.SIMULATED in classes,
        "source": source,
    }


# ------------------------------------------------------------------ the engine call


def _engine_cargo(
    request: dict[str, Any], energy: dict[str, Any], today: date
) -> tuple[dict, bool]:
    """The cargo-economics engine's cargo for the question; ``probe`` when no price was
    offered (the engine needs one to run; the netback does not depend on it)."""

    term = request["delivery_term"]
    cargo: dict[str, Any] = {
        "cargo_id": _CARGO_ID,
        "label": "Hypothetical cargo",
        "term": term,
        "q_load_mmbtu": float(energy["mmbtu"]),
    }
    for key in ("discharge_port_cost", "exchange_clearing_fee_per_mwh", "hedge_slippage_per_mwh",
                "route_id", "distance_nm", "laden_days", "speed_kn", "boil_off_pct_per_day"):
        if request.get(key) is not None:
            cargo[key] = request[key]
    price = request.get("price") or None
    probe = price is None
    if term == "FOB":
        # The desk's standard cargo fills each voyage and freight figure the firm's assumption
        # set does not hold, each labelled "desk standard" by the engine.
        cargo["standard"] = True
        if price is not None:
            if price.get("mode") == "fixed":
                cargo["fob_price"] = price.get("value")
            else:
                cargo["slope"] = _slope(price)
                cargo["fee"] = price.get("premium") or 0
                month = _month_code(price.get("benchmark_month"), today)
                if month:
                    cargo["pricing_month"] = month
        return cargo, False if price is not None else probe
    if price is None:
        cargo.update({"des_pricing_mode": "fixed", "des_price": 0, "des_currency": "EUR",
                      "des_price_unit": "per_mwh"})
        return cargo, True
    unit = price.get("unit") or "per_mwh"
    # A price per MMBtu with no currency is in US dollars, as LNG is quoted (said in the
    # assumptions); per MWh, in euros.
    stated = price.get("currency") or ("USD" if unit == "per_mmbtu" else "EUR")
    currency = "GBP" if unit == "p_th" else stated
    cargo.update({"des_price_unit": unit, "des_currency": currency})
    if price.get("mode") == "fixed":
        cargo.update({"des_pricing_mode": "fixed", "des_price": price.get("value")})
    else:
        cargo.update(
            {
                "des_pricing_mode": "index",
                "des_benchmark": price.get("benchmark") or "TTF",
                "des_premium": price.get("premium") or 0,
                "des_slope": _slope(price),
            }
        )
        month = _month_code(price.get("benchmark_month"), today)
        if month:
            cargo["pricing_month"] = month
    return cargo, False


def _slope(price: dict[str, Any]) -> float:
    """The slope as the engine takes it: stated, a percentage of the index, else 1."""

    if price.get("slope") is not None:
        return float(price["slope"])
    if price.get("slope_percent") is not None:
        return float(Decimal(str(price["slope_percent"])) / Decimal(100))
    return 1.0


def _conversions(reader, currency: str, period: DeliveryPeriod, per_mwh: Decimal) -> dict:
    """A hub-currency per-MWh figure in EUR/MWh and USD/MMBtu at the month's FX, each naming its
    rate (UX rule 23); a missing rate is said, never assumed."""

    eur = economics._cross(reader, currency, "EUR", period)
    usd = economics._usd_per(reader, currency, period)
    return {
        "native": {"value": _f(per_mwh), "unit": f"{currency}/MWh"},
        "eur_mwh": None
        if not eur.held
        else {
            "value": _f(per_mwh * eur.value),
            "unit": "EUR/MWh",
            "rate": _f(eur.value, Decimal("0.000001")),
            "pair": f"{currency}/EUR",
            "rate_source": eur.source,
            "input_class": str(eur.input_class),
        },
        "usd_mmbtu": None
        if not usd.held
        else {
            "value": _f(per_mwh * usd.value / MMBTU_PER_MWH),
            "unit": "USD/MMBtu",
            "rate": _f(usd.value, Decimal("0.000001")),
            "pair": f"{currency}/USD",
            "rate_source": usd.source,
            "input_class": str(usd.input_class),
        },
        "not_converted": [
            name for name, held in (("EUR", eur.held), ("USD", usd.held)) if not held
        ],
    }


#: Cost lines a desk may add that the question did not state: named, never guessed.
_OPTIONAL_LINES = (
    ("discharge_port_cost", "Discharge port costs (buyer's account)"),
    ("exchange_clearing_fee_per_mwh", "Exchange and clearing fees"),
    ("hedge_slippage_per_mwh", "Forward hedge bid-ask slippage"),
)


def _not_held(row, stack: dict | None, request: dict[str, Any], term: str) -> list[dict]:
    out: list[dict] = []
    if row.reason:
        out.append({"key": row.reason, "text": row.reason})
    for key in (stack or {}).get("excluded", []):
        out.append({"key": key, "text": f"{key.replace('_', ' ')} not held: excluded"})
    for key, label in _OPTIONAL_LINES:
        if request.get(key) is None:
            out.append({"key": key, "text": f"{label}: not stated", "override": key})
    if term == "DES":
        out.append({"key": "demurrage", "text": "Laytime and demurrage: not assessed"})
    return out


def _monthly_view(row, option, reader, month: str) -> dict[str, Any]:
    period = economics._month(month)
    base = {
        "month": month,
        "hub_price": _f(option.hub_price.value) if option and option.hub_price.held else None,
        "input_class": str(option.hub_price.input_class) if option else str(InputClass.MISSING),
        "source": option.hub_price.source if option else "",
        "reason": row.reason if row is not None else "not_priced",
    }
    if row is None or row.reason is not None or row.netback_per_mwh is None:
        return {**base, "break_even": None}
    return {
        **base,
        "reason": None,
        "break_even": _conversions(reader, row.currency, period, row.netback_per_mwh),
    }


# ------------------------------------------------------------------ the whole-book what-if

#: How an offered price's unit and currency read as an added cargo's price unit
#: (``whole_book_add_cargo.PRICE_UNITS``); anything else is not carried.
_WHAT_IF_UNITS = {
    ("per_mwh", "EUR"): "EUR/MWh",
    ("per_mwh", "GBP"): "GBP/MWh",
    ("per_mmbtu", "USD"): "USD/MMBtu",
    ("p_th", "GBP"): "GBp/th",
}


def _what_if_price(price: dict[str, Any], arrival_month: str, today: date):
    """The offered price as ``price-terms/v1`` for an added cargo, or ``(None, why)``."""

    from eurogas_nexus.application.whole_book_add_cargo import _indexes

    unit = price.get("unit") or "per_mwh"
    currency = price.get("currency") or ("USD" if unit == "per_mmbtu" else "EUR")
    if unit == "p_th":
        currency = "GBP"
    carried = _WHAT_IF_UNITS.get((unit, currency))
    if carried is None:
        return None, f"{currency} {unit.replace('per_', 'per ')} is not a unit a cargo is priced in"
    if price.get("mode") == "fixed":
        if price.get("value") is None:
            return None, "no fixed price value"
        return {"schema": "price-terms/v1", "basis": "fixed", "unit": carried,
                "fixed_price": float(price["value"])}, None
    index = (price.get("benchmark") or "TTF").upper()
    if index not in _indexes():
        return None, f"{index} is not an index an added cargo is priced at"
    if _slope(price) != 1.0:
        return None, "a slope other than 1 is a formula, which an added cargo does not take"
    return {
        "schema": "price-terms/v1",
        "basis": "index",
        "unit": carried,
        "index": {"index": index, "product": "pricing_month", "averaging": "pricing_month"},
        "premium": float(price.get("premium") or 0),
        "pricing_month": _month_code(price.get("benchmark_month"), today) or arrival_month,
    }, None


def _what_if_terminal(terminal, known) -> Any | None:
    """The what-if's own terminal record for a ranked terminal, by identity: the same id, an id
    the published reference knows it by, or the name the what-if itself reads ``at`` by. ``None``
    when the what-if holds no record of it (never a different terminal)."""

    from eurogas_nexus.application.lng_in_transit import _normal

    published = terminal.published
    for item in known:
        if item.terminal_id == terminal.terminal_id:
            return item
    for item in known:
        if published is not None and (published.known_as(item.terminal_id)):
            return item
    for item in known:
        if _normal(item.name) == _normal(terminal.name):
            return item
    return None


def _offered_book(session, offered: dict[str, Any] | None):
    """The what-if's own choices for the caller's book (``choices.cargo``): the ids of the
    terminals it offers and its hubs; ``None`` when they cannot be read (then nothing is
    checked here and the what-if itself answers)."""

    if offered is None:
        try:
            from eurogas_nexus.application.whole_book_what_if import cargo_choices

            offered = cargo_choices(session)
        except Exception:  # noqa: BLE001 - a book that cannot be read is the what-if's to say
            offered = None
    if offered is None:
        return None
    return (
        {str(item["id"]) for item in offered.get("terminals") or []},
        {str(hub).upper() for hub in offered.get("hubs") or []},
    )


def what_if_changes(
    session, request: dict[str, Any], energy: dict[str, Any], arrival: dict[str, Any],
    rows: list[dict[str, Any]], terminals: list, today: date, price_offered: bool,
    offered: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Give each row the whole-book what-if's ``add_cargo`` change for it, built here from the
    figures of this answer (the size as read, the arrival gas day, the send-out rate the answer
    used, the offered price as ``price-terms/v1``), so a client forwards it as it is.

    ``what_if_change`` is ``None`` with ``what_if_notes`` saying why when the what-if cannot
    take the row. What it can take is what the what-if offers for the caller's book
    (``offered`` = ``choices.cargo``, read when not given): the what-if's own record of the same
    terminal where the registers link them; else the row's hub when the book has a market
    there, with a note naming the terminal the what-if has no record of (``hub_fallback``);
    else nothing (``no_market``), never a change the what-if would refuse. ``what_if_at`` says
    which. The send-out is the rate the answer used; the what-if reads the cargo's gas in kind
    from its own record and works out the last gas day itself.

    Returns ``what_if_pick``: the best-ranked row the book can take (``is_top`` false when the
    top row cannot be), or ``None`` when no row can be taken.
    """

    from eurogas_nexus.application.lng_cargo_economics import known_terminals

    known = known_terminals(session)
    by_id = {t.terminal_id: t for t in terminals}
    book = None
    if request["delivery_term"] == "DES" and any(
        row.get("reason") is None and (row.get("send_out") or {}).get("rate_mwh_per_day")
        for row in rows
    ):
        book = _offered_book(session, offered)
    for row in rows:
        notes: list[dict[str, Any]] = []
        change: dict[str, Any] | None = None
        at: dict[str, str] | None = None
        rate = (row.get("send_out") or {}).get("rate_mwh_per_day")
        if request["delivery_term"] != "DES":
            notes.append({"key": "not_des", "text": "The what-if adds a cargo delivered "
                          "(DES); a FOB cargo's voyage is not modelled there."})
        elif row.get("reason") is not None or not rate:
            notes.append({"key": "not_priced", "text": "This terminal was not priced, so "
                          "there is no send-out to add to the book."})
        else:
            on_offer = known if book is None else [k for k in known if k.terminal_id in book[0]]
            linked = _what_if_terminal(by_id[row["terminal_id"]], on_offer)
            hub = str(row["hub"] or "").upper()
            if linked is not None:
                at = {"kind": "terminal", "id": linked.terminal_id}
            elif book is None or hub in book[1]:
                at = {"kind": "hub", "id": row["hub"]}
            if at is None:
                notes.append({
                    "key": "no_market", "hub": row["hub"], "terminal": row["name"],
                    "text": f"The whole book has no market at {row['hub']}: a cargo cannot be "
                    "added there.",
                })
            else:
                change = {
                    "kind": "add_cargo",
                    "at": at["id"],
                    "energy_mwh": _f(energy["mwh"], _Q2),
                    "arrival_day": arrival["gas_day"].isoformat(),
                    "send_out_mwh_per_day": rate,
                }
            if change is not None and at["kind"] == "hub":
                notes.append({
                    "key": "hub_fallback", "hub": row["hub"], "terminal": row["name"],
                    "text": f"Added at the hub {row['hub']}: the what-if has no terminal record "
                    f"for {row['name']}.",
                })
            if change is not None and price_offered and request.get("price"):
                terms, why = _what_if_price(request["price"], arrival["month"], today)
                if terms is not None:
                    change["price_terms"] = terms
                else:
                    notes.append({"key": "price_not_carried", "reason": why,
                                  "text": f"The offered price is not carried to the what-if "
                                  f"({why}): the cargo's own cost is left out there."})
        row["what_if_change"] = change
        row["what_if_at"] = at if change is not None else None
        row["what_if_notes"] = notes
    ranked = sorted((row for row in rows if row.get("rank")), key=lambda row: row["rank"])
    pick = next((row for row in ranked if row["what_if_change"] is not None), None)
    if pick is None:
        return None
    top = ranked[0]
    return {
        "terminal_id": pick["terminal_id"], "name": pick["name"], "hub": pick["hub"],
        "rank": pick["rank"], "at": pick["what_if_at"]["kind"],
        "is_top": pick is top,
        "top": {"terminal_id": top["terminal_id"], "name": top["name"], "hub": top["hub"],
                "rank": top["rank"]},
    }


def _price_hypothetical(
    session,
    request: dict[str, Any],
    *,
    caller,
    now: datetime | None = None,
    reader=None,
) -> dict[str, Any]:
    """The question's cargo priced at one arrival gas day at each candidate terminal."""

    from eurogas_nexus.application import lng_cargo_netback as desk
    from eurogas_nexus.application.valuation_snapshot import open_valuation_snapshot
    from eurogas_nexus.domain.market.gas_day import gas_day_label

    moment = (now or datetime.now(UTC)).astimezone(UTC)
    today = date.fromisoformat(gas_day_label(moment))
    term = request["delivery_term"]
    if term not in {"DES", "FOB"}:
        raise CargoEconomicsError("term_invalid", "The delivery term is DES or FOB.")
    if request.get("volume_unit") not in VOLUME_UNITS:
        raise CargoEconomicsError("unknown_unit", f"Unknown unit {request.get('volume_unit')!r}.")
    energy = cargo_energy(request)
    if energy["mwh"] <= 0:
        raise CargoEconomicsError("no_cargo_size", "The cargo has no energy.")
    arrival = resolve_arrival(str(request["arrival"]), today)
    month = arrival["month"]
    product = request.get("product") or "spot"
    found = candidates(session, request)
    if reader is None:
        reader = open_valuation_snapshot(
            session, caller=caller, as_of_utc=moment,
            assumption_set_id=request.get("assumption_set_id") or None,
        )
    cargo, probe = _engine_cargo(request, energy, today)

    excluded: list[dict[str, Any]] = []
    fitting = []
    sizes: dict[str, dict] = {}
    for terminal in found["terminals"]:
        size = size_limit(session, terminal.terminal_id, energy["mwh"])
        sizes[terminal.terminal_id] = size
        if size.get("fits") is False:
            excluded.append(
                {
                    "terminal_id": terminal.terminal_id,
                    "name": terminal.name,
                    "hub": terminal.hub,
                    "reason": "too_large",
                    "detail": f"largest class held {size['largest_class']} "
                    f"(up to {size['limit_mwh']:,.0f} MWh), {size['source']}",
                }
            )
        else:
            fitting.append(terminal)

    engine_request = {
        "arrival_month": month,
        "product": product,
        "cargoes": [cargo],
        "terminal_inputs": request.get("terminal_inputs") or {},
        "reporting_currency": request.get("reporting_currency") or "EUR",
        "eua_eur_t": request.get("eua_eur_t"),
        "assumption_set_id": request.get("assumption_set_id"),
    }
    offer, options, evaluated, metas, reporting, _how = economics._price_one(
        session, reader, engine_request, fitting, cargo, month, full=True, tso_cache={}
    )
    period = economics._month(month)
    by_option = {option.terminal_id: option for option in options}
    monthly = {row.terminal_id: row for row in evaluated.terminals}

    # The send-out view: the same engine with the send-out days' price for the hub.
    send_out: dict[str, dict[str, Any]] = {}
    moved = []
    q_del = evaluated.q_del_mwh
    for option in options:
        gik = option.gas_in_kind_pct
        if q_del is None or not gik.held:
            send_out[option.terminal_id] = {"reason": "no_gas_in_kind" if q_del else "blocked"}
            moved.append(replace(option, hub_price=missing("send-out not priced")))
            continue
        sent = q_del * (1 - gik.value / Decimal(100))
        terminal = next(t for t in fitting if t.terminal_id == option.terminal_id)
        rate = send_out_rate(session, terminal, request, sent, arrival["gas_day"])
        days = send_out_days(arrival["gas_day"], sent, rate["rate"])
        priced = prompt_price(reader, option.hub, days, today)
        send_out[option.terminal_id] = {
            "rate_mwh_per_day": _f(rate["rate"], _Q2),
            "rate_source": rate["source"],
            "rate_class": rate["input_class"],
            "rate_assumed": rate["assumed"],
            "first_gas_day": days[0][0].isoformat() if days else None,
            "last_gas_day": days[-1][0].isoformat() if days else None,
            "days": [{"gas_day": d.isoformat(), "mwh": _f(m, _Q2)} for d, m in days],
            "pricing": {k: v for k, v in priced.items() if k != "price"}
            | {"price": _f(priced["price"]), "unit": f"{option.currency}/MWh"},
        }
        hub_price = (
            Valued(priced["price"], InputClass(priced["input_class"]), priced["source"])
            if priced["price"] is not None
            else missing(f"no price for gas days {', '.join(priced['missing_days'][:3])}")
        )
        moved.append(
            replace(option, hub_price=hub_price, hub_price_before=None, hub_price_after=None)
        )
    prompt = evaluate_cargo(offer, moved, reporting=reporting) if moved else evaluated
    moved_by_id = {option.terminal_id: option for option in moved}

    rows: list[dict[str, Any]] = []
    rank = 0
    for row in prompt.terminals:
        option = moved_by_id.get(row.terminal_id)
        stack = (
            desk.cost_stack(prompt, offer, option, row, metas.get(row.terminal_id, {}))
            if option is not None and row.reason is None
            else None
        )
        priced = row.reason is None and row.netback_per_mwh is not None
        if priced:
            rank += 1
        lines = list((stack or {}).get("value", []))
        break_even = None
        if priced:
            break_even = _conversions(reader, row.currency, period, row.netback_per_mwh)
            if term == "FOB" and row.fob_netback_usd_mmbtu is not None:
                break_even["fob_usd_mmbtu"] = _f(row.fob_netback_usd_mmbtu)
        margin = None
        if priced and not probe:
            margin = {
                "per_mwh": _f(row.margin_per_mwh),
                "total": _f(row.margin_total, _Q2),
                "currency": row.currency,
                "price_per_mwh": _f(row.cost_per_mwh),
                "price_source": offer.des_price.source if term == "DES" else (
                    offer.fob_price.source if offer.fob_price.held else "formula"),
            }
        flow = send_out.get(row.terminal_id, {})
        grade = row.grade if priced else InputClass.MISSING
        rows.append(
            {
                "rank": rank if priced else None,
                "terminal_id": row.terminal_id,
                "name": row.name,
                "hub": row.hub,
                "currency": row.currency,
                "country": found["countries"].get(row.terminal_id),
                "reason": row.reason,
                "size": sizes.get(row.terminal_id),
                "delivered": {
                    "delivered_mwh": _f(q_del, _Q2) if q_del is not None else None,
                    "sent_out_mwh": _f(row.sent_out_mwh, _Q2) if row.sent_out_mwh else None,
                    "gas_in_kind_pct": _f(option.gas_in_kind_pct.value)
                    if option is not None and option.gas_in_kind_pct.held
                    else None,
                    "boil_off": "seller's account before discharge (DES)"
                    if term == "DES"
                    else "per the voyage (engine)",
                },
                "send_out": flow,
                "basis": {
                    "view": "send_out",
                    "hub_price": _f(option.hub_price.value)
                    if option is not None and option.hub_price.held
                    else None,
                    "unit": f"{row.currency}/MWh",
                    "input_class": str(option.hub_price.input_class)
                    if option is not None
                    else str(InputClass.MISSING),
                    "source": option.hub_price.source if option is not None else "",
                    "simulated": bool(flow.get("pricing", {}).get("simulated")),
                },
                "break_even": break_even,
                "margin": margin,
                "cost_lines": lines,
                "not_held": _not_held(row, stack, request, term),
                "grade": str(grade),
                "simulated": grade == InputClass.SIMULATED
                or bool(flow.get("pricing", {}).get("simulated")),
                "assumptions": row.assumptions if priced else None,
                "arrival_month_view": _monthly_view(
                    monthly.get(row.terminal_id), by_option.get(row.terminal_id), reader, month
                ),
            }
        )

    what_if_pick = what_if_changes(
        session, request, energy, arrival, rows, fitting, today, not probe
    )
    best = next((row for row in rows if row["rank"] == 1), None)
    assumptions = _assumptions(request, energy, arrival, found, rows, probe, term, product, metas)
    headline = (
        {
            "state": "priced",
            "terminal_id": best["terminal_id"],
            "name": best["name"],
            "hub": best["hub"],
            "break_even": best["break_even"],
            "margin": best["margin"],
            "products": [
                s["product"] for s in best["send_out"].get("pricing", {}).get("segments", [])
            ],
            "simulated": best["simulated"],
            "no_winner": prompt.no_winner,
        }
        if best is not None
        else {"state": "blocked" if evaluated.blocked else "none_priced",
              "reason": evaluated.blocked or ("no_terminal" if not found["terminals"] else
                                              "none_priced")}
    )
    return {
        "request": {
            "delivery_term": term,
            "volume": energy["stated"],
            "volume_unit": energy["unit"],
            "energy_mwh": _f(energy["mwh"], _Q2),
            "energy_mmbtu": _f(energy["mmbtu"], _Q2),
            "conversion": energy["factor"],
            "arrival": {
                "stated": arrival["stated"],
                "gas_day": arrival["gas_day"].isoformat(),
                "month": month,
                "assumed": arrival["assumed"],
            },
            "region": found["region"],
            "hub": found["hub"],
            "terminals": [t.terminal_id for t in found["terminals"]],
            "unresolved_terminals": found["unresolved"],
            # The offered price as read: a month without a year resolved (``--01`` -> 2027-01).
            "price": None
            if not request.get("price")
            else {
                **request["price"],
                **(
                    {"benchmark_month": _month_code(request["price"]["benchmark_month"], today)}
                    if request["price"].get("benchmark_month")
                    else {}
                ),
                **(
                    {"slope": _slope(request["price"])}
                    if request["price"].get("slope_percent") is not None
                    else {}
                ),
            },
            "price_offered": not probe,
            "slot_held": request.get("slot_held"),
            "product": product,
        },
        "headline": headline,
        "rows": rows,
        "excluded": excluded,
        "assumptions": assumptions,
        "best_terminal_id": best["terminal_id"] if best else None,
        "what_if_pick": what_if_pick,
        "no_winner": prompt.no_winner,
        "blocked": evaluated.blocked,
        "simulated": any(row["simulated"] for row in rows if row["rank"]),
        "as_of_utc": reader.as_of_utc.isoformat(),
        "fx_method": reader.fx_method,
        "reporting_currency": engine_request["reporting_currency"],
        "assumption_version": reader.assumption_version,
        "eua": next((meta["eua"] for meta in metas.values() if meta.get("eua")), None),
        "views": {
            "ranked_on": "send_out",
            "send_out": "Each send-out gas day priced by the most specific product that delivers "
            "it (WD, DA, WE, BOM, else the month).",
            "arrival_month": "The cargo study's arrival-month figures, shown beside.",
        },
    }


def _assumptions(request, energy, arrival, found, rows, probe, term, product, metas) -> list[dict]:
    """Every figure the question did not state, with the request field that overrides it."""

    out: list[dict[str, Any]] = []
    region = found["region"]
    if region and region["assumed"]:
        out.append({"key": "region", "text": "No terminal, hub or region stated: NWE assumed.",
                    "override": "region"})
    if region:
        out.append({"key": "region_set", "override": "terminals",
                    "text": f"{region['code']} is {', '.join(region['countries'])} "
                    f"({region['declared_in']}); hubs {', '.join(region['hubs'])}."})
    factor = energy["factor"]
    if factor and factor["assumed"]:
        out.append({"key": "conversion", "override": factor["override"],
                    "text": f"{factor['value']:g} {factor['unit']} (desk assumption)."})
    if arrival["assumed"] == "month":
        out.append({"key": "arrival", "override": "arrival",
                    "text": f"Arrival in {arrival['month']}: on gas day "
                    f"{arrival['gas_day'].isoformat()}."})
    out.append({"key": "send_out_start", "override": "arrival",
                "text": "Send-out starts on the arrival gas day."})
    if any(row["send_out"].get("rate_assumed") for row in rows):
        out.append({"key": "send_out", "override": "send_out_days",
                    "text": f"{ASSUMED_SEND_OUT_DAYS} send-out days where no slot or tariff "
                    "states them."})
    if request.get("slot_held") is None:
        out.append({"key": "slot_held", "override": "slot_held",
                    "text": "Slot not stated: a slot the firm holds and has not given to a "
                    "cargo sets the send-out rate where one covers the arrival; the regas "
                    "charge is your terminal terms where held, else the published tariff."})
    if not request.get("product"):
        out.append({"key": "product", "override": "product",
                    "text": f"Regas capacity product {product} assumed."})
    if probe and term == "DES":
        out.append({"key": "price", "override": "price",
                    "text": "No price offered: the break-even is shown, no margin."})
    elif term == "DES" and not (request.get("price") or {}).get("unit"):
        out.append({"key": "price_unit", "override": "price.unit",
                    "text": "Price unit not stated: EUR/MWh assumed."})
    elif (term == "DES" and (request.get("price") or {}).get("unit") == "per_mmbtu"
          and not (request.get("price") or {}).get("currency")):
        out.append({"key": "price_currency", "override": "price.currency",
                    "text": "Price per MMBtu with no currency: USD assumed."})
    if term == "FOB":
        out.append({"key": "voyage", "override": "distance_nm",
                    "text": "Voyage and freight not stated: the firm's assumption set, else the "
                    "desk's standard US Gulf cargo, each labelled in the cost lines."})
    eua = next((meta["eua"] for meta in metas.values() if meta.get("eua")), None)
    stated_eua = request.get("eua_eur_t") is not None
    if eua and eua.get("input_class") == str(InputClass.ASSUMPTION) and not stated_eua:
        out.append({"key": "eua", "override": "eua_eur_t", "text": eua.get("source", "")})
    return out


# ------------------------------------------------------------------ window, origin, where


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).split())


def resolve_origin(session, text: str) -> dict[str, Any]:
    """Where the cargo loads, matched against the freight-route register's load ports.

    The register is the only reference data that names loading places, so a country or a
    terminal is matched by words against it (``Sabine Pass`` against a route's load port);
    nothing is guessed beyond it. ``route_ids`` are the routes that load there.
    """

    stated = (text or "").strip()
    wanted = _norm(stated)
    routes = economics.current_routes(session)
    matched = []
    for route in routes:
        port = _norm(route.load_port)
        if wanted and port and (wanted in port or port in wanted):
            matched.append(route)
    return {
        "stated": stated,
        "route_ids": [route.route_id for route in matched],
        "load_ports": sorted({route.load_port for route in matched}),
    }


def choices(session) -> dict[str, Any]:
    """What a question may name that the server holds: loading ports, regions, window cap."""

    return {
        "origins": sorted({route.load_port for route in economics.current_routes(session)}),
        "regions": sorted(REGION_SOURCES),
        "max_window_days": MAX_ARRIVAL_WINDOW_DAYS,
    }


def _where(result: dict[str, Any]) -> dict[str, Any]:
    """The answer to "where should I regas it": the best terminal and the ranked others, from
    the rows the answer already holds."""

    ranked = [
        {"rank": row["rank"], "terminal_id": row["terminal_id"], "name": row["name"],
         "hub": row["hub"],
         "break_even_eur_mwh": ((row.get("break_even") or {}).get("eur_mwh") or {}).get("value"),
         "simulated": row["simulated"]}
        for row in result["rows"]
        if row["rank"] is not None
    ]
    headline = result["headline"]
    best = ranked[0] if ranked else None
    where = {
        "state": headline["state"],
        "terminal_id": best["terminal_id"] if best else None,
        "name": best["name"] if best else None,
        "hub": best["hub"] if best else None,
        "ranked": ranked,
        "considered": len(result["request"]["terminals"]),
        "priced": len(ranked),
        "no_winner": result["no_winner"],
    }
    where["text"] = (
        f"Regas at {best['name']} ({best['hub']}); {len(ranked)} of "
        f"{where['considered']} terminals priced."
        if best
        else "No terminal could be priced."
    )
    return where


def price_range(priced: list[tuple[date, dict[str, Any]]]) -> dict[str, Any]:
    """The lowest and highest break-even DES (EUR/MWh) over the priced terminals and the priced
    arrival days, with the terminal and gas day at each end; margins likewise per currency.
    Read from the rows the answer holds, nothing recomputed."""

    cells = []
    margins: dict[str, list[dict[str, Any]]] = {}
    for day, answer in priced:
        for row in answer["rows"]:
            if row["rank"] is None:
                continue
            at = {"terminal_id": row["terminal_id"], "name": row["name"], "hub": row["hub"],
                  "gas_day": day.isoformat()}
            value = ((row.get("break_even") or {}).get("eur_mwh") or {}).get("value")
            if value is not None:
                cells.append({**at, "value": value, "simulated": row["simulated"]})
            margin = row.get("margin")
            if margin and margin.get("per_mwh") is not None:
                margins.setdefault(margin["currency"], []).append(
                    {**at, "value": margin["per_mwh"], "simulated": row["simulated"]})

    def ends(items: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not items:
            return None
        return {"min": min(items, key=lambda c: c["value"]),
                "max": max(items, key=lambda c: c["value"])}

    first = priced[0][1]
    best_id = first["best_terminal_id"]
    best_cells = [c for c in cells if c["terminal_id"] == best_id]
    other_cells = [c for c in cells if c["terminal_id"] != best_id]
    # Why the terminals not in the range are not: the first day's own reasons, counted.
    not_priced: dict[str, int] = {}
    for row in first["rows"]:
        if row["rank"] is None:
            reason = row.get("reason") or "not_priced"
            not_priced[reason] = not_priced.get(reason, 0) + 1
    for item in first["excluded"]:
        not_priced[item["reason"]] = not_priced.get(item["reason"], 0) + 1
    return {
        "unit": "EUR/MWh",
        "days": [day.isoformat() for day, _ in priced],
        "terminals": len({c["terminal_id"] for c in cells}),
        "considered": len(first["rows"]) + len(first["excluded"]),
        "not_priced": not_priced,
        "best": {
            "terminal_id": best_id,
            "name": best_cells[0]["name"] if best_cells else None,
            "hub": best_cells[0]["hub"] if best_cells else None,
            "ends": ends(best_cells),
        },
        "others": ends(other_cells),
        "others_terminals": len({c["terminal_id"] for c in other_cells}),
        "break_even": ends(cells),
        "margin": {currency: ends(items) for currency, items in margins.items()},
        "simulated": any(c["simulated"] for c in cells),
    }


def _slim(result: dict[str, Any]) -> dict[str, Any]:
    """The other end of a window: who ranks where and at what break-even."""

    return {
        "gas_day": result["request"]["arrival"]["gas_day"],
        "best_terminal_id": result["best_terminal_id"],
        "headline": result["headline"],
        "rows": [
            {
                "terminal_id": row["terminal_id"],
                "name": row["name"],
                "hub": row["hub"],
                "rank": row["rank"],
                "break_even_eur_mwh": ((row.get("break_even") or {}).get("eur_mwh") or {}).get(
                    "value"
                ),
            }
            for row in result["rows"]
        ],
    }


def cargo_hypothetical(
    session,
    request: dict[str, Any],
    *,
    caller,
    now: datetime | None = None,
    reader=None,
) -> dict[str, Any]:
    """The question's cargo priced at each candidate terminal, best first (see module doc).

    An arrival window (``arrival_window_days``, from the ``arrival`` gas day, at most
    :data:`MAX_ARRIVAL_WINDOW_DAYS`) is priced at both ends: the answer is the first gas day's,
    the last gas day's is returned beside it (``window.last_day``), and the assumptions say so.
    ``origin`` is matched to a saved freight route (FOB only uses it, when exactly one route
    loads there); an unmatched origin is said, never guessed.
    """

    from eurogas_nexus.domain.market.gas_day import gas_day_label

    request = dict(request)
    term = request.get("delivery_term")
    origin_text = (request.pop("origin", None) or "").strip()
    asked_days = request.pop("arrival_window_days", None) or 1
    origin = resolve_origin(session, origin_text) if origin_text else None
    origin_note = None
    if origin is not None:
        stated_voyage = any(
            request.get(key) is not None for key in ("route_id", "distance_nm", "laden_days")
        )
        ids = origin["route_ids"]
        if term != "FOB":
            origin_note = (f"Origin {origin['stated']} noted: a DES price is the netback at the "
                           "ship's rail, so the voyage is not priced.")
        elif stated_voyage:
            origin_note = (f"Origin {origin['stated']} noted: the voyage you stated is used.")
        elif len(ids) == 1:
            request["route_id"] = ids[0]
            origin_note = (f"Origin {origin['stated']}: saved route {ids[0]} "
                           f"(loads at {origin['load_ports'][0]}).")
        elif ids:
            origin_note = (f"Origin {origin['stated']} matches several saved routes "
                           f"({', '.join(ids)}): none chosen, the desk standard voyage "
                           "(US Gulf to NW Europe) is used; name route_id to choose.")
        else:
            origin_note = (f"Origin {origin['stated']}: no saved route loads there, so the "
                           "desk standard voyage (US Gulf to NW Europe) is used.")

    stated_notes: list[dict[str, Any]] = []
    if not request.get("volume") or not request.get("volume_unit"):
        request.update({"volume": STANDARD_CARGO_M3, "volume_multiplier": "",
                        "volume_unit": "m3"})
        stated_notes.append({
            "key": "size", "override": "volume",
            "text": f"No size stated: a standard cargo of {STANDARD_CARGO_M3:,} m3 is assumed; "
            "the per-MWh figures do not depend on it, the totals do.",
        })
    if not request.get("arrival"):
        request["arrival"] = "tomorrow"
        asked_days = asked_days if asked_days > 1 else DEFAULT_WINDOW_DAYS
        stated_notes.append({
            "key": "arrival_default", "override": "arrival",
            "text": f"No arrival stated: the next {asked_days} gas days from tomorrow.",
        })
    result = _price_hypothetical(session, request, caller=caller, now=now, reader=reader)
    days = min(int(asked_days), MAX_ARRIVAL_WINDOW_DAYS)
    first = date.fromisoformat(result["request"]["arrival"]["gas_day"])
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    today = date.fromisoformat(gas_day_label(moment))
    # A window never reaches past the horizon an arrival may name.
    days = max(1, min(days, (today + timedelta(days=730) - first).days + 1))
    window = None
    priced = [(first, result)]
    if days > 1:
        last = first + timedelta(days=days - 1)
        middle = first + timedelta(days=(days - 1) // 2)
        for day in sorted({middle, last} - {first}):
            priced.append((day, _price_hypothetical(
                session, {**request, "arrival": day.isoformat()}, caller=caller, now=now,
                reader=reader,
            )))
        end = priced[-1][1]
        window = {
            "first_gas_day": first.isoformat(),
            "last_gas_day": last.isoformat(),
            "days": days,
            "requested_days": int(asked_days),
            "capped": int(asked_days) > days,
            "max_days": MAX_ARRIVAL_WINDOW_DAYS,
            "priced_at": "first_mid_last" if len(priced) == 3 else "first_and_last",
            "priced_days": [day.isoformat() for day, _ in priced],
            "last_day": _slim(end),
            "best_changes": end["best_terminal_id"] != result["best_terminal_id"],
        }
        result["request"]["arrival"]["window"] = window
        result["window"] = window
        cap = (f" (cut from {int(asked_days)} days: the longest window is "
               f"{MAX_ARRIVAL_WINDOW_DAYS})" if window["capped"] else "")
        shown = ", ".join(window["priced_days"])
        result["assumptions"].insert(0, {
            "key": "arrival_window", "override": "arrival_window_days",
            "text": f"Arrival window {first.isoformat()} to {last.isoformat()}, {days} gas "
            f"days{cap}: priced on {shown} (first, middle and last gas day), not every day; "
            "send-out starts on the arrival day each is priced for.",
        })
    for note in reversed(stated_notes):
        result["assumptions"].insert(0, note)
    result["range"] = price_range(priced)
    if origin is not None:
        result["request"]["origin"] = origin
        result["assumptions"].append(
            {"key": "origin", "override": "route_id", "text": origin_note}
        )
    result["where"] = _where(result)
    result["choices"] = choices(session)
    return result
