"""A booking's contracted cost: a price per period is paid once for each period it spans.

``held_from_record`` read the price per MWh on the booking's first gas day only, so the
first period's length priced every day: 1,000 kWh/h booked February-March 2027 at 2.8 EUR
per kWh/h per month cost 2.8 / 28 a day for all 59 days, 5,900 EUR instead of the two monthly
prices, 5,600 EUR; a two-year booking at a yearly price took 2027/28's 366 days for 2028/29
too (14,100.71 EUR instead of 14,120).
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from eurogas_nexus.application.capacity_costs import held_from_record
from eurogas_quant.tariffs import precedence


def _booking(first: date, last: date, price: float, unit: str, quantity: float = 1000.0):
    return SimpleNamespace(
        booking_id="test-booking",
        quantity_unit="kWh/h",
        quantity=quantity,
        price=price,
        price_unit=unit,
        currency="EUR",
        first_gas_day=first,
        last_gas_day=last,
        acquired_via="auction",
        source_system="test",
    )


def _total(record) -> float:
    held = held_from_record(record)
    mwh_per_day = record.quantity * 24 / 1000
    breakdown = precedence.split(
        precedence.Requirement(record.first_gas_day, record.last_gas_day, mwh_per_day), [held]
    )
    assert breakdown.complete
    return breakdown.total_cost


def test_monthly_price_over_two_months_costs_two_monthly_prices() -> None:
    record = _booking(date(2027, 2, 1), date(2027, 3, 31), 2.8, "EUR/(kWh/h)/m")
    assert _total(record) == pytest.approx(2.8 * 1000 * 2)  # 5,600 EUR


def test_yearly_price_over_two_gas_years_costs_two_yearly_prices() -> None:
    # 2027/28 has 366 days (29 Feb 2028), 2028/29 has 365.
    record = _booking(date(2027, 10, 1), date(2029, 9, 30), 7.06, "EUR/(kWh/h)/y")
    assert _total(record) == pytest.approx(7.06 * 1000 * 2)  # 14,120 EUR


def test_one_leap_gas_year_is_spread_over_366_days() -> None:
    record = _booking(date(2027, 10, 1), date(2028, 9, 30), 7.06, "EUR/(kWh/h)/y")
    held = held_from_record(record)
    # 7.06 EUR per kWh/h a year / 366 days / 24 kWh a day x 1000 = EUR per MWh
    assert held.unit_cost == pytest.approx(7.06 / 366 / 24 * 1000)
    assert _total(record) == pytest.approx(7060.0)


def test_unreadable_price_unit_leaves_the_cost_unrecorded() -> None:
    held = held_from_record(_booking(date(2027, 1, 1), date(2027, 1, 31), 1.0, "EUR/furlong"))
    assert held.unit_cost is None


def test_a_long_booking_reads_its_price_once_per_period_length(monkeypatch) -> None:
    # A 15-year yearly booking read the unit once per gas day (5,479 reads, about 44 ms) inside
    # Today's route-capacity read; each distinct period length is read once, same total.
    from eurogas_nexus.domain.route_cost import tariff_units

    calls: list[date] = []
    real = tariff_units.per_mwh

    def counting(*args, **kwargs):
        calls.append(kwargs["on"])
        return real(*args, **kwargs)

    monkeypatch.setattr(tariff_units, "per_mwh", counting)
    record = _booking(date(2026, 10, 1), date(2041, 9, 30), 7.06, "EUR/(kWh/h)/y")
    assert _total(record) == pytest.approx(7.06 * 1000 * 15)
    assert len(calls) == 2  # 365- and 366-day gas years
    calls.clear()
    monthly = _booking(date(2027, 1, 1), date(2027, 12, 31), 2.8, "EUR/(kWh/h)/m")
    assert _total(monthly) == pytest.approx(2.8 * 1000 * 12)
    assert len(calls) == 3  # 28-, 30- and 31-day months
