"""A degree-day integral on a day with an allowed gap is not shrunk by the gap."""

from datetime import date, timedelta

import pytest

from eurogas_nexus.domain.research.weather_demand import (
    DegreeDayPolicy,
    DegreeDayRequest,
    compute_degree_days,
)
from eurogas_quant.market.gas_day import gas_day_start_for_date
from tests.unit.test_weather_demand import _forecast, _single_weight


def _day(covered_hours: int, *, gas_day: date = date(2025, 1, 15)):
    start = gas_day_start_for_date(gas_day)
    request = DegreeDayRequest(
        region="GB",
        gas_days=(gas_day,),
        prediction_origin=start - timedelta(hours=1),
        location_weights=_single_weight(),
        intervals=(_forecast(gas_day, 8.0, start=start,
                             end=start + timedelta(hours=covered_hours)),),
    )
    policy = DegreeDayPolicy(heating_base_c=18.0, cooling_base_c=20.0,
                             max_gap_minutes=180, min_covered_fraction=0.85)
    return compute_degree_days(request, policy).daily[0]


def test_partial_coverage_integral_matches_the_covered_rate() -> None:
    """8 C against an 18 C base for the 21 covered hours of 24: 10 degree days, not 8.75."""

    day = _day(21)
    assert day.coverage_complete and day.covered_fraction == pytest.approx(0.875)
    assert day.daily_mean_hdd == pytest.approx(10.0)
    assert day.time_integral_heating_degree_day == pytest.approx(10.0)


def test_partial_coverage_on_a_25_hour_gas_day_keeps_the_day_length() -> None:
    """The 25 Oct 2025 gas day (clocks go back on the 26th) is 25 h.

    23 covered hours at 10 degrees below base: 10 x 25 / 24.
    """

    day = _day(23, gas_day=date(2025, 10, 25))
    assert day.duration_hours == pytest.approx(25.0)
    assert day.time_integral_heating_degree_day == pytest.approx(10.0 * 25.0 / 24.0)
