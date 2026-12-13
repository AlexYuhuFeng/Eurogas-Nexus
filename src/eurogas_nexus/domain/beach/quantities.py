"""A day's gas and its money, exact, from the unit authority's factors (no converter of its own).

Every factor is read from ``domain.market.units`` (``ENERGY_UNITS_PER_MWH``, the price quotation
factors through ``domain.lng.price_terms.price_per_mwh``) and capacity tariffs are read through
``domain.route_cost.tariff_units.parse_unit`` / ``period_days``. This module only says how a
*daily* figure becomes energy for one gas day:

- ``MWh/d``, ``th/d``, ``kWh/d``: the figure is the day's energy in that unit;
- ``kWh/h``: an hourly rate, so the day's energy is the rate times the gas day's hours (23 or
  25 on the days the clocks change; 24 otherwise).

Money is ``energy in MWh x price per MWh`` in the price's own currency; a price in another
currency is refused (the contract's FX rule is not modelled). 70 p/th on 10,000 th is
10,000 x 70 / 100 = 7,000.00 GBP, through MWh: 293.071 MWh x 23.885 GBP/MWh.

海滩交付的日气量与金额换算：所有系数取自单位权威，本模块只处理"按日"与"按小时"的口径。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from eurogas_nexus.domain.lng.price_terms import price_per_mwh as _price_per_mwh
from eurogas_nexus.domain.market.gas_day import gas_day_start_for_date
from eurogas_nexus.domain.market.units import ENERGY_UNITS_PER_MWH, price_per_mwh_factor
from eurogas_nexus.domain.route_cost.tariff_units import parse_unit, period_days

#: Daily units: (the authority's energy unit, per hour).
_DAILY = {
    "MWh/d": ("MWh", False),
    "th/d": ("therm", False),
    "kWh/d": ("kWh", False),
    "kWh/h": ("kWh", True),
}
HOURS_IN_A_DAY = Decimal(24)
CENT = Decimal("0.01")


class BeachUnitError(ValueError):
    """A unit the beach calculations do not read, or a price in another currency."""


def per_mwh(energy: str) -> Decimal:
    """How many of ``energy`` make one MWh (the unit authority's factor, exact as written)."""

    return Decimal(str(ENERGY_UNITS_PER_MWH[energy]))


def gas_day_hours(day: date) -> Decimal:
    """Hours in the gas day ``day`` (the harmonised gas day: 23, 24 or 25)."""

    start = gas_day_start_for_date(day)
    end = gas_day_start_for_date(date.fromordinal(day.toordinal() + 1))
    return Decimal(int((end - start).total_seconds())) / Decimal(3600)


def daily_unit(unit: str) -> tuple[str, bool]:
    try:
        return _DAILY[unit]
    except KeyError as exc:
        raise BeachUnitError(f"{unit!r} is not a daily quantity unit") from exc


def to_mwh(value: Decimal, unit: str, hours: Decimal = HOURS_IN_A_DAY) -> Decimal:
    """A daily figure in ``unit`` as the gas day's energy in MWh."""

    energy, hourly = daily_unit(unit)
    amount = value * hours if hourly else value
    return amount / per_mwh(energy)


def from_mwh(mwh: Decimal, unit: str, hours: Decimal = HOURS_IN_A_DAY) -> Decimal:
    """A gas day's energy in MWh as a daily figure in ``unit`` (the inverse of :func:`to_mwh`)."""

    energy, hourly = daily_unit(unit)
    amount = mwh * per_mwh(energy)
    return amount / hours if hourly else amount


def price_in_mwh(value: Decimal, unit: str) -> tuple[Decimal, str, str]:
    """A price as money per MWh: (value, currency, the factor in words)."""

    currency = price_per_mwh_factor(unit)[0]
    converted, words = _price_per_mwh(value, unit)
    return converted, currency, words


def money(mwh: Decimal, price: Decimal, unit: str) -> tuple[Decimal, str]:
    """``mwh`` of gas at ``price`` in ``unit``: the amount (to the cent) and its currency."""

    per, currency, _words = price_in_mwh(price, unit)
    return (mwh * per).quantize(CENT), currency


def same_currency_sum(price_a: tuple[Decimal, str], price_b: tuple[Decimal, str],
                      unit: str) -> Decimal:
    """``a + b`` in ``unit`` where each is given in its own unit (a benchmark plus a premium).

    Raises:
        BeachUnitError: When the two are in different currencies.
    """

    a, a_unit = price_a
    b, b_unit = price_b
    if a_unit == unit and b_unit == unit:
        return a + b
    a_mwh, a_ccy, _ = price_in_mwh(a, a_unit)
    b_mwh, b_ccy, _ = price_in_mwh(b, b_unit)
    target_ccy = price_per_mwh_factor(unit)[0]
    if {a_ccy, b_ccy} != {target_ccy}:
        raise BeachUnitError(f"{a_unit} and {b_unit} are not both in {target_ccy}")
    factor = price_per_mwh_factor(unit)[1]
    return (a_mwh + b_mwh) / factor


def charge(quantity: Decimal, quantity_unit: str, rate: Decimal, rate_unit: str, *,
           on: date, hours: Decimal = HOURS_IN_A_DAY) -> tuple[Decimal, str, str] | None:
    """One gas day's charge for ``quantity`` at a tariff ``rate``: (amount, currency, words).

    A capacity tariff (``p/kWh/d``, ``EUR/(kWh/h)/y``) is charged on the capacity: the
    quantity is read as kWh/d or kWh/h (whichever the tariff states) and the period's price is
    spread over the gas days of the period. An energy tariff (``GBP/MWh``, ``p/kWh``) is
    charged on the day's energy. ``None`` when the tariff unit is not one the product reads.
    """

    parsed = parse_unit(rate_unit)
    if parsed is None:
        return None
    scale = Decimal(str(parsed.money_scale))
    mwh = to_mwh(quantity, quantity_unit, hours)
    if not parsed.is_capacity:
        energy = mwh * (per_mwh("kWh") if parsed.energy == "kWh" else Decimal(1))
        amount = energy * rate * scale
        words = f"{_fmt(energy)} {parsed.energy} x {rate} {rate_unit}"
        return amount.quantize(CENT), parsed.currency, words
    basis = "kWh/h" if parsed.capacity_basis == "h" else "kWh/d"
    capacity = from_mwh(mwh, basis, hours)
    days = Decimal(str(period_days(parsed.period or "d", on)))
    if parsed.period == "h":
        # An hourly capacity price is charged for every hour of the gas day.
        days = Decimal(1) / hours
    amount = capacity * rate * scale / days
    spread = "" if days == 1 else f" / {_fmt(days)} days"
    words = f"{_fmt(capacity)} {basis} x {rate} {rate_unit}{spread}"
    return amount.quantize(CENT), parsed.currency, words


def per_day_currency(unit: str) -> str | None:
    """``GBP`` for a per-gas-day amount ``GBP/d``, else None."""

    head, _, tail = unit.partition("/")
    return head.upper() if tail.strip().lower() in {"d", "day"} and len(head) == 3 else None


def _fmt(value: Decimal) -> str:
    text = f"{value.quantize(Decimal('0.001')):,f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


__all__ = [
    "BeachUnitError",
    "charge",
    "from_mwh",
    "gas_day_hours",
    "money",
    "per_day_currency",
    "price_in_mwh",
    "same_currency_sum",
    "to_mwh",
]
