"""A multi-day trade is spread over its gas days by hours (MW hubs) or equally (daily quantity).

Continental hubs trade a rate per hour (MW): each gas day delivers the rate times its own
hours, 23 on the spring clock change and 25 on the autumn one. NBP trades a fixed quantity per
gas day (therms/day). One shared rule (``domain/market/delivery_split``) serves the position
ladder, its mark-to-market, the gas-day sheet and the scheduler's reconciliation, so they
cannot drift. Every figure below is worked by hand in the comment beside it; the fixtures are
invented trades.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eurogas_nexus.application.gas_day_reconciliation import trade_fact
from eurogas_nexus.domain.deals.parse import factor
from eurogas_nexus.domain.market.delivery_split import (
    BY_DAYS,
    BY_HOURS,
    DeliverySplit,
    delivery_split,
    gas_day_hours,
    split_by_gas_day,
    spread_basis,
)
from eurogas_nexus.domain.market.gas_day import gas_day_start_for_date
from eurogas_nexus.domain.portfolio.position_ladder import PositionLeg, build_ladder

#: The gas day that starts 24 Oct 2026 06:00 CEST and ends 25 Oct 06:00 CET: 25 hours.
LONG_DAY = date(2026, 10, 24)
#: The gas day that starts 28 Mar 2026 06:00 CET and ends 29 Mar 06:00 CEST: 23 hours.
SHORT_DAY = date(2026, 3, 28)


def _month(year: int, month: int) -> tuple[date, date]:
    first = date(year, month, 1)
    after = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    return first, after - timedelta(days=1)


def test_the_clock_change_gas_days_are_25_and_23_hours():
    assert gas_day_hours(LONG_DAY) == 25
    assert gas_day_hours(SHORT_DAY) == 23
    assert gas_day_hours(LONG_DAY + timedelta(days=1)) == 24


def test_a_100_mw_october_month_is_2500_on_the_long_day_and_2400_otherwise():
    # 31 gas days, one of 25 hours: 745 h x 100 MW = 74,500 MWh.
    first, last = _month(2026, 10)
    parts = dict(split_by_gas_day(Decimal(74_500), first, last, hub="TTF"))
    assert len(parts) == 31
    assert parts[LONG_DAY] == Decimal(2_500)
    assert {mwh for day, mwh in parts.items() if day != LONG_DAY} == {Decimal(2_400)}
    assert sum(parts.values()) == Decimal(74_500)  # exactly, not 74,500.000001


def test_a_100_mw_march_month_is_2300_on_the_short_day_and_2400_otherwise():
    # 31 gas days, one of 23 hours: 743 h x 100 MW = 74,300 MWh.
    first, last = _month(2026, 3)
    parts = dict(split_by_gas_day(Decimal(74_300), first, last, hub="THE"))
    assert parts[SHORT_DAY] == Decimal(2_300)
    assert {mwh for day, mwh in parts.items() if day != SHORT_DAY} == {Decimal(2_400)}
    assert sum(parts.values()) == Decimal(74_300)


def test_an_nbp_therms_a_day_trade_is_equal_every_gas_day_whatever_its_hours():
    # 50,000 th/d over October (31 gas days, one of 25 hours): each gas day the same
    # 50,000 th x 0.029307107 MWh/th = 1,465.355351 MWh (to the 1 Wh deal capture stores);
    # the month 31 times that, 45,426.015881 MWh.
    daily = (Decimal(50_000) * factor("th", "MWh")).quantize(Decimal("0.000001"))
    assert daily == Decimal("1465.355351")
    first, last = _month(2026, 10)
    total = daily * 31
    assert spread_basis("NBP") == BY_DAYS
    parts = split_by_gas_day(total, first, last, hub="NBP")
    assert {mwh for _day, mwh in parts} == {daily}
    assert sum(mwh for _day, mwh in parts) == total


def test_the_trade_s_own_unit_decides_before_the_hub_s():
    assert spread_basis("TTF") == BY_HOURS  # the hub trades MW
    assert spread_basis("TTF", "MW") == BY_HOURS
    assert spread_basis("TTF", "kWh/h") == BY_HOURS
    assert spread_basis("TTF", "MWh/d") == BY_DAYS  # a daily quantity at a MW hub
    assert spread_basis("NBP", "th/d") == BY_DAYS
    assert spread_basis("NBP", "MW") == BY_HOURS  # stated per hour at NBP
    assert spread_basis("TTF", "MWh") == BY_HOURS  # a total: the hub's unit decides
    assert spread_basis("NBP", "th") == BY_DAYS
    assert spread_basis("VTP") == BY_HOURS  # an alias resolves to its hub (CEGH)
    assert spread_basis("HH") == BY_DAYS  # MMBtu/d on the NAESB gas day
    assert spread_basis("NOT-A-HUB") == BY_DAYS  # unknown: equal per day, as before


def test_a_daily_quantity_at_a_mw_hub_is_equal_per_day():
    # 2,400 MWh/d at TTF over October: 2,400 on the 25-hour day too, 74,400 in all.
    first, last = _month(2026, 10)
    split = delivery_split(Decimal(74_400), first, last, hub="TTF", quantity_unit="MWh/d")
    assert split.on(LONG_DAY) == Decimal(2_400)
    assert split.between(first, last) == Decimal(74_400)


def test_a_trade_starting_mid_month_counts_the_hours_of_its_own_gas_days():
    # 100 MW from gas day 20 Oct to 10 Nov 2026: 22 gas days, one of 25 hours = 529 h.
    first, last = date(2026, 10, 20), date(2026, 11, 10)
    split = delivery_split(Decimal(52_900), first, last, hub="TTF")
    # October part: 20..31 Oct = 12 gas days, 289 h = 28,900; November 1..10 = 240 h.
    assert split.between(first, date(2026, 10, 31)) == Decimal(28_900)
    assert split.between(date(2026, 11, 1), last) == Decimal(24_000)
    assert split.on(LONG_DAY) == Decimal(2_500)
    assert split.on(date(2026, 10, 19)) == 0  # before it starts
    assert split.on(date(2026, 11, 11)) == 0  # after it ends


def test_a_single_day_trade_is_its_whole_total():
    # Day-ahead on the 25-hour day: 100 MW x 25 h = 2,500 MWh, all on that day.
    split = delivery_split(Decimal(2_500), LONG_DAY, LONG_DAY, hub="TTF")
    assert split.parts() == [(LONG_DAY, Decimal(2_500))]
    nbp = delivery_split(Decimal("1465.355"), LONG_DAY, LONG_DAY, hub="NBP")
    assert nbp.parts() == [(LONG_DAY, Decimal("1465.355"))]


def test_a_rounding_remainder_lands_deterministically_and_the_parts_add_up_exactly():
    # 100 MWh over 3 equal days: running totals 33.333333, 66.666667, 100 (to 1 Wh), so
    # the parts are 33.333333, 33.333334, 33.333333 and add up to 100 exactly.
    split = DeliverySplit(Decimal(100), date(2027, 1, 1), date(2027, 1, 3), BY_DAYS)
    assert [mwh for _d, mwh in split.parts()] == [
        Decimal("33.333333"), Decimal("33.333334"), Decimal("33.333333")]
    assert sum(mwh for _d, mwh in split.parts()) == Decimal(100)
    # A sale keeps its sign; any run of days adds up to the difference of running totals.
    sale = DeliverySplit(Decimal(-100), date(2027, 1, 1), date(2027, 1, 3), BY_DAYS)
    assert sale.between(date(2027, 1, 2), date(2027, 1, 3)) == Decimal("-66.666667")
    # An awkward total over a 25-hour month: no part more than 1 Wh from its exact share.
    first, last = _month(2026, 10)
    odd = delivery_split(Decimal("1000.000001"), first, last, hub="TTF")
    for day, mwh in odd.parts():
        exact = Decimal("1000.000001") * gas_day_hours(day) / 745
        assert abs(mwh - exact) <= Decimal("0.000001")
    assert sum(mwh for _d, mwh in odd.parts()) == Decimal("1000.000001")


def test_a_split_refuses_a_float_total_and_a_reversed_window():
    with pytest.raises(TypeError):
        DeliverySplit(74_500.0, date(2026, 10, 1), date(2026, 10, 31))  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        DeliverySplit(Decimal(1), date(2026, 10, 2), date(2026, 10, 1))


# ------------------------------------------------------------------ the ladder


def _leg(total: int, first: date, last: date, hub: str = "TTF") -> PositionLeg:
    days = (last - first).days + 1
    return PositionLeg("financial", hub, first, last, total / days, price=30.0,
                       delivery=delivery_split(Decimal(total), first, last, hub=hub))


def test_the_ladder_buckets_a_quarter_by_the_hours_of_each_month():
    # 100 MW TTF Q4-26: Oct 745 h, Nov 720 h, Dec 744 h = 2,209 h, 220,900 MWh. Split equally
    # per day (the old rule) October would read 220,900 x 31/92 = 74,433.7 MWh.
    leg = _leg(220_900, date(2026, 10, 1), date(2026, 12, 31))
    rows = build_ladder([leg], horizon_start=date(2026, 10, 1), horizon_end=date(2026, 12, 31))
    assert {row.month: row.financial_mwh for row in rows} == {
        "2026-10": 74_500, "2026-11": 72_000, "2026-12": 74_400}


def test_the_ladder_from_mid_month_counts_the_hours_left():
    # Horizon from gas day 20 Oct: the 100 MW October month has 12 gas days left, 289 h.
    leg = _leg(74_500, *_month(2026, 10))
    (row,) = build_ladder([leg], horizon_start=date(2026, 10, 20), horizon_end=date(2026, 10, 31))
    assert row.financial_mwh == 28_900
    assert leg.mwh_on(LONG_DAY) == 2_500 and leg.mwh_on(date(2026, 10, 23)) == 2_400


def test_a_leg_cut_shorter_keeps_each_day_s_part():
    # ``credit_moves`` cuts a leg at a month end with ``dataclasses.replace``: the October
    # part of a Q4 leg stays October's 74,500 MWh, not the quarter re-spread over October.
    leg = _leg(220_900, date(2026, 10, 1), date(2026, 12, 31))
    cut = replace(leg, last_gas_day=date(2026, 10, 31))
    assert cut.mwh_between(date(2026, 10, 1), date(2026, 12, 31)) == 74_500


def test_a_leg_without_a_split_still_delivers_its_daily_quantity():
    leg = PositionLeg("physical", "TTF", date(2026, 10, 1), date(2026, 10, 31), 1_000.0)
    assert leg.mwh_on(LONG_DAY) == 1_000.0
    assert leg.mwh_between(date(2026, 10, 1), date(2026, 10, 31)) == 31_000.0


# ------------------------------------------------------------------ the reconciliation


def _order(first: date, last: date, total: float, hub: str = "TTF", side: str = "BUY"):
    return SimpleNamespace(
        order_observation_id="etrm-T-1", external_order_id="T-1", hub=hub,
        account_label="Invented Counterparty", side=side, quantity_mwh=total,
        delivery_start_utc=gas_day_start_for_date(first),
        delivery_end_utc=gas_day_start_for_date(last + timedelta(days=1)),
        observed_at_utc=datetime(2026, 9, 1, 9, tzinfo=UTC), book_id="book-a",
        source_system="ETRM", source_reference="invented",
    )


@pytest.mark.parametrize(
    ("month", "day", "total", "expected"),
    [((2026, 10), LONG_DAY, 74_500.0, 2_500.0), ((2026, 3), SHORT_DAY, 74_300.0, 2_300.0),
     ((2026, 10), date(2026, 10, 23), 74_500.0, 2_400.0)],
)
def test_the_reconciliation_reads_a_mw_month_by_the_hours_of_the_day(month, day, total, expected):
    fact = trade_fact(_order(*_month(*month), total), day)
    assert fact is not None and fact.mwh == expected and not fact.misaligned


def test_the_reconciliation_reads_an_nbp_month_equally_per_day():
    # 1,465.355 MWh a day (50,000 th/d) over October: the same on the 25-hour day.
    fact = trade_fact(_order(*_month(2026, 10), 1_465.355 * 31, hub="NBP"), LONG_DAY)
    assert fact is not None and fact.mwh == 1_465.355


# ------------------------------------------------------------------ the day's readers


def test_the_gas_day_sheet_and_today_read_the_day_s_own_part():
    from eurogas_nexus.application.desk_today import net_positions
    from eurogas_nexus.application.gas_day import trade_lines

    leg = replace(_leg(74_500, *_month(2026, 10)), reference="etrm-T-1")
    inputs = SimpleNamespace(orders=[_order(*_month(2026, 10), 74_500.0)], legs=[leg])
    lines = trade_lines(inputs, [date(2026, 10, 23), LONG_DAY], date(2026, 9, 30))
    assert [(day, line.mwh) for day, line in lines] == [
        (date(2026, 10, 23), 2_400), (LONG_DAY, 2_500)]
    # Today's net on the long day, and November as the front month (720 h of the Q4 leg).
    q4 = _leg(220_900, date(2026, 10, 1), date(2026, 12, 31))
    net = net_positions([q4], LONG_DAY)["TTF"]
    assert net["today"] == 2_500
    assert net["front_month"] == pytest.approx(72_000 / 30)


# ------------------------------------------------------------------ limits


def test_mandate_size_and_credit_read_the_months_the_ladder_reads():
    from eurogas_nexus.domain.risk.limits import (
        CounterpartyLeg,
        CreditLine,
        Mandate,
        MandateLeg,
        credit_exposure,
        mandate_usage,
    )

    first, last = date(2026, 10, 1), date(2026, 12, 31)
    split = delivery_split(Decimal(220_900), first, last, hub="TTF")  # 100 MW Q4-26
    leg = MandateLeg("T-1", "financial", "TTF", "book-a", "", first, last, 220_900 / 92,
                     "future", delivery=split)
    mandate = Mandate("m-1", "trader.a", "TTF desk", book_ids=("book-a",), hubs=("TTF",),
                      max_net_mwh_per_month=74_450)
    usage = mandate_usage(mandate, [leg], today=first)
    # October holds 745 h: 74,500 MWh, over the 74,450 limit. Equal per day it read
    # 220,900 x 31/92 = 74,433.7 and passed.
    assert (usage.largest_net_mwh, usage.largest_at) == (74_500, "TTF Oct-26")
    assert usage.status == "breach"

    # Credit: bought 100 MW Q4 at 30 against a mark of 31 in every month: replacement value
    # is the remaining MWh x 1. From gas day 20 Oct: 289 + 720 + 744 h = 175,300 MWh.
    bought = CounterpartyLeg("T-1", "otc_trade", "TTF", "EUR", first, last, 220_900 / 92,
                             30.0, delivery=split)
    line = CreditLine("cp-1", "Invented Gas Trading", 1e9, "EUR")
    exposure = credit_exposure(line, [bought], today=date(2026, 10, 20),
                               mark=lambda _hub, _month: 31.0, fx=lambda _a, _b: 1.0)
    assert exposure.remaining_mwh == pytest.approx(175_300)
    assert exposure.replacement_exposure == pytest.approx(175_300)
