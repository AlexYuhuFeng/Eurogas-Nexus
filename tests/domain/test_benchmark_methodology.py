"""Benchmark methodologies: the shipped baseline, versions, fit and values from public prices.

Pure: no clock and no store. Dates are fixed in each test.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from eurogas_nexus.application.benchmark_methodology import seeds
from eurogas_nexus.domain.benchmarks.methodology import (
    Methodology,
    Point,
    differences,
    fit,
    in_force,
    public_value,
)
from eurogas_nexus.domain.contracts.price_terms import PriceIndex


def _with(series: str, **changes) -> Methodology:
    return Methodology.model_validate({**seeds()[series].body(), **changes})


def test_the_shipped_baseline_reads_and_names_no_publisher() -> None:
    held = seeds()
    assert set(held) == {"nbp-da-assessment", "nbp-ma-settlement", "pvb-da", "pvb-ma"}
    assert held["nbp-da-assessment"].licence == "licensed"
    assert held["nbp-da-assessment"].public_source is None
    assert held["pvb-ma"].public_source.product == "PVB month-ahead"
    assert held["pvb-ma"].words() == "PVB month-ahead: the average over the month before delivery"


def test_a_licensed_series_has_no_public_source() -> None:
    with pytest.raises(ValidationError, match="licensed series has no public source"):
        _with("nbp-da-assessment",
              public_source={"product": "NBP day-ahead", "tenor": "day-ahead"})


def test_a_source_matches_the_product_and_the_unit_the_hub_currency() -> None:
    with pytest.raises(ValidationError, match="read from a day-ahead source"):
        _with("pvb-da", public_source={"product": "PVB month-ahead", "tenor": "month-ahead"})
    with pytest.raises(ValidationError, match="PVB is priced in EUR, not USD"):
        _with("pvb-da", unit="USD/MMBtu")
    with pytest.raises(ValidationError, match="states N"):
        _with("pvb-ma", averaging="last_n_trading_days")
    assert _with("pvb-ma", averaging="last_n_trading_days", n_days=5).n_days == 5


def test_differences_say_each_changed_field_before_and_after() -> None:
    before = seeds()["pvb-ma"]
    after = _with("pvb-ma", averaging="delivery_month", effective_from="2027-01-01")
    changes = differences(before, after)
    assert [change["field"] for change in changes] == ["averaging", "effective_from"]
    assert changes[0]["words"] == ("averaging: the average over the month before delivery -> "
                                   "the average over the delivery month")
    assert differences(before, before) == []
    assert differences(None, before)[0]["words"].endswith("first methodology recorded")


def test_the_version_in_force_is_the_latest_effective_on_the_day() -> None:
    base = seeds()["pvb-ma"]
    later = _with("pvb-ma", averaging="delivery_month", effective_from="2027-01-01")
    corrected = _with("pvb-ma", averaging="delivery_month", effective_from="2027-01-01",
                      reference="Notice of 2 November 2026, corrected")
    held = [(0, base), (1, later), (2, corrected)]
    assert in_force(held, date(2026, 12, 31))[0] == 0
    assert in_force(held, date(2027, 1, 1))[0] == 2
    assert in_force([(1, later)], date(2026, 12, 31)) is None


def test_a_contract_fits_its_series_or_says_where_it_differs() -> None:
    methodology = seeds()["pvb-ma"]
    fits = PriceIndex(index="PVB", product="month_ahead", averaging="month_before_delivery")
    assert fit(methodology, fits, "public") == []
    differs = PriceIndex(index="TTF", product="day_ahead", averaging="delivery_day")
    gaps = fit(methodology, differs, "licensed")
    assert len(gaps) == 4
    assert gaps[2] == ("the contract takes the value of each delivery day; the series' "
                       "methodology forms the average over the month before delivery")


def test_a_delivery_day_takes_the_price_for_that_day() -> None:
    methodology = seeds()["pvb-da"]
    points = [Point(date(2026, 12, 3), date(2026, 12, 4), Decimal("31.10")),
              Point(date(2026, 12, 4), date(2026, 12, 5), Decimal("31.40"))]
    found = public_value(methodology, date(2026, 12, 4), points, held_through=date(2026, 12, 4))
    assert found.value == Decimal("31.10") and found.count == 1
    assert found.words == "PVB day-ahead daily price for 2026-12-04, traded 2026-12-03"
    missing = public_value(methodology, date(2026, 12, 6), points,
                           held_through=date(2026, 12, 4))
    assert missing.value is None
    assert missing.words == "not available: PVB day-ahead daily price for 2026-12-06 is not held"


def test_the_month_before_delivery_is_averaged_only_once_it_is_over() -> None:
    methodology = seeds()["pvb-ma"]
    closes = [Point(date(2026, 11, day), date(2026, 12, 1), Decimal(30 + day % 3))
              for day in range(2, 31) if date(2026, 11, day).weekday() < 5]
    running = public_value(methodology, date(2026, 12, 4), closes[:10],
                           held_through=date(2026, 11, 13))
    assert running.value is None
    assert running.words == ("not available: the month before delivery (2026-11) is not over "
                             "in the held prices; 10 close(s) held so far")
    done = public_value(methodology, date(2026, 12, 4), closes, held_through=date(2026, 12, 1))
    expected = sum((point.value for point in closes), Decimal(0)) / len(closes)
    assert done.value == expected.quantize(Decimal("0.000001"))
    assert done.count == len(closes) == 21
    assert done.first == date(2026, 11, 2) and done.last == date(2026, 11, 30)
    # A close for another delivery month or traded in another month is not averaged.
    stray = [*closes, Point(date(2026, 11, 30), date(2027, 1, 1), Decimal(99)),
             Point(date(2026, 12, 1), date(2026, 12, 1), Decimal(99))]
    assert public_value(methodology, date(2026, 12, 4), stray,
                        held_through=date(2026, 12, 1)).value == done.value


def test_the_delivery_month_is_averaged_once_every_day_is_held() -> None:
    methodology = _with("pvb-da", averaging="delivery_month")
    first = date(2027, 2, 1)
    days = [Point(first + timedelta(days=n - 1), first + timedelta(days=n), Decimal(20 + n % 2))
            for n in range(28)]
    assert public_value(methodology, date(2027, 2, 10), days[:20],
                        held_through=date(2027, 2, 20)).words.startswith(
        "not available: 20 of the 28 delivery days of 2027-02 are held")
    done = public_value(methodology, date(2027, 2, 10), days, held_through=date(2027, 2, 28))
    assert done.count == 28 and done.value == Decimal("20.500000")


def test_a_series_without_a_public_source_or_rule_is_not_formed() -> None:
    assert public_value(seeds()["nbp-ma-settlement"], date(2026, 12, 4), [],
                        held_through=None).words == (
        "not available: no public source of NBP month-ahead settlement is held; enter the "
        "value by hand or import it")
    last_n = _with("pvb-ma", averaging="last_n_trading_days", n_days=5)
    assert "does not form" in public_value(last_n, date(2026, 12, 4), [],
                                           held_through=None).words
