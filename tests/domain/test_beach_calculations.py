"""Beach-delivered gas: every calculation against a hand-checked worked example per template,
plus the properties that hold whatever the figures (quantities conserve, pass-back lines add to
the total, units round-trip).

The three templates (``reference_data/desk/beach_contract_*.toml``) are the contracts used:

- A ``gb_day_ahead_premium``: NBP day-ahead of each gas day + 0.5 p/th, th/d, capacity in
  kWh/d booked 70 % annual, 90 % monthly, 101 % daily, overrun 0.2 p/kWh/d;
- B ``continental_fixed``: TTF, 31.25 EUR/MWh fixed, MWh/d, capacity in kWh/h booked 70 %
  quarterly then 101 % daily by the scheduling agent, overrun 0.05 EUR/(kWh/h)/d;
- C ``gb_month_average``: NBP month-ahead averaged over the month before delivery - 0.25 p/th.

Every figure is invented. The clock is a stated instant, never the calendar.
"""

from __future__ import annotations

import random
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from eurogas_nexus.domain.beach.balance import BalanceLine, contribution
from eurogas_nexus.domain.beach.capacity import (
    ExpectedFlow,
    Holding,
    capacity_position,
    public,
    stage_window,
)
from eurogas_nexus.domain.beach.cost import Input, daily_cost, fx_exposure
from eurogas_nexus.domain.beach.pass_back import CashOut, DayRecords, statement
from eurogas_nexus.domain.beach.performance import PerformanceDay, day_result, period_result
from eurogas_nexus.domain.beach.quantities import (
    charge,
    from_mwh,
    gas_day_hours,
    price_in_mwh,
    to_mwh,
)
from eurogas_nexus.domain.beach.terms import BeachSupplyTerms
from eurogas_nexus.domain.contracts.examples import beach_terms

TODAY = date(2026, 12, 3)
NOW = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
DAY = date(2026, 12, 4)
D = Decimal


def _terms(template: str) -> BeachSupplyTerms:
    return BeachSupplyTerms.model_validate(beach_terms(TODAY, template))


def _flow(value: str, unit: str, basis: str = "nomination") -> ExpectedFlow:
    return ExpectedFlow(D(value), unit, basis, "entered by hand")


# ----------------------------------------------------------------------------- units


def test_units_follow_the_unit_authority() -> None:
    # 1 MWh = 34.12141633127942 th (domain/market/units); 70 p/th = 23.885 GBP/MWh.
    assert to_mwh(D("34.12141633127942"), "th/d") == D(1)
    per, currency, _words = price_in_mwh(D("70"), "GBp/th")
    assert currency == "GBP"
    assert per.quantize(D("0.001")) == D("23.885")
    # kWh/h counts every hour of the gas day (06:00 to 06:00 CET): the gas day that holds the
    # spring change (27 March 2027) has 23 hours, the autumn one (24 October 2026) 25.
    assert gas_day_hours(date(2027, 3, 27)) == 23
    assert gas_day_hours(date(2026, 10, 24)) == 25
    assert gas_day_hours(DAY) == 24
    assert to_mwh(D("250000"), "kWh/h", D(24)) == D(6000)
    assert to_mwh(D("250000"), "kWh/h", D(23)) == D(5750)


@pytest.mark.parametrize("unit", ["th/d", "MWh/d", "kWh/d", "kWh/h"])
@pytest.mark.parametrize("hours", [D(23), D(24), D(25)])
def test_units_round_trip(unit: str, hours: Decimal) -> None:
    rng = random.Random(f"{unit}{hours}")
    for _ in range(50):
        value = D(rng.randint(1, 10**9)) / D(1000)
        back = from_mwh(to_mwh(value, unit, hours), unit, hours)
        assert abs(back - value) < D("1e-12")


def test_capacity_charges_spread_a_period_price_over_its_days() -> None:
    # 175,000 kWh/h at 3.65 EUR/(kWh/h)/y: 638,750 EUR a year, 1,750.00 a gas day.
    amount, currency, _ = charge(D("175000"), "kWh/h", D("3.65"), "EUR/(kWh/h)/y", on=DAY)
    assert (amount, currency) == (D("1750.00"), "EUR")
    # 10,000,000 kWh/d at 0.01 p/kWh/d: 1,000.00 GBP for the gas day.
    amount, currency, _ = charge(D("10000000"), "kWh/d", D("0.01"), "p/kWh/d", on=DAY)
    assert (amount, currency) == (D("1000.00"), "GBP")
    # An energy tariff is on the day's energy: 14,023,450.708 kWh at 0.035 p/kWh.
    amount, _, _ = charge(D("478500"), "th/d", D("0.035"), "p/kWh", on=DAY)
    assert amount == D("4908.21")


# ----------------------------------------------------------------------------- capacity


def test_capacity_worked_example_template_a() -> None:
    """A, gas day 2026-12-04 at 10:00 UTC on 2026-12-03.

    Nomination 480,000 th/d = 14,067.411368 MWh = 14,067,411.368 kWh/d (E).
    Annual stage 70 %: needs 9,847,187.958; 10,000,000 booked: held.
    Monthly stage 90 %: needs 12,660,670.231; 2,500,000 booked, 12,500,000 to here: short
    160,670.231, window closed 2026-11-21 17:00 GMT.
    Daily stage 101 %: needs 14,208,085.482; nothing booked: short 1,708,085.482; window open
    until 2026-12-03 15:00 GMT (15:00 UTC): the next deadline.
    Overrun if nothing more is booked: 14,067,411.368 - 12,500,000 = 1,567,411.368 kWh/d at
    3 x the highest capacity price recorded for the day (UNC TPD B 2.12, multiplier 3 since
    UNC 0716): the monthly 0.015 p/kWh/d, so 1,567,411.368 x 0.045 p = 705.34 GBP.
    """

    terms = _terms("gb_day_ahead_premium")
    holdings = [
        Holding("A1", "annual", D("10000000"), "kWh/d", "annual", D("0.01"), "p/kWh/d"),
        Holding("M1", "monthly", D("2500000"), "kWh/d", "monthly", D("0.015"), "p/kWh/d"),
    ]
    out = public(capacity_position(terms, DAY, _flow("480000", "th/d"), holdings, now=NOW))
    stages = {row["key"]: row for row in out["stages"]}
    assert out["expected_flow"]["value"] == "14067411.368"
    assert stages["annual"]["status"] == "held"
    assert stages["annual"]["need"] == "9847187.958"
    assert (stages["monthly"]["status"], stages["monthly"]["shortfall"]) == (
        "closed_short", "160670.231")
    assert stages["monthly"]["window"]["closes_local"] == "2026-11-21T17:00:00+00:00"
    assert (stages["daily"]["status"], stages["daily"]["shortfall"]) == ("open", "1708085.482")
    assert out["next_deadline"] == {
        "stage": "daily", "label": "Day-ahead top-up",
        "closes_local": "2026-12-03T15:00:00+00:00", "zone": "Europe/London",
        "zone_abbreviation": "GMT", "closes_at_utc": "2026-12-03T15:00:00+00:00",
        "shortfall": "1708085.482", "unit": "kWh/d",
    }
    assert out["overrun"]["quantity"] == "1567411.368"
    assert (out["overrun"]["cost"], out["overrun"]["currency"]) == ("705.34", "GBP")
    assert (out["overrun"]["multiplier"], out["overrun"]["price_from"]) == ("3", "M1")
    assert out["overrun"]["basis"].startswith("if nothing more is booked: 3 x (")


def test_capacity_worked_example_template_b_continental_zone() -> None:
    """B, gas day 2026-12-04: nomination 6,000 MWh/d = 250,000 kWh/h (24 h).

    Quarterly 70 %: 175,000 kWh/h needed and booked: held. Daily 101 %: 252,500 needed, short
    77,500 kWh/h, booked by the scheduling agent; window closes 2026-12-03 16:30 CET = 15:30 UTC.
    No overrun on the nomination: 250,000 - 175,000 = 75,000 kWh/h x 0.05 EUR/(kWh/h)/d is the
    cost if nothing more is booked: 3,750.00 EUR.
    """

    terms = _terms("continental_fixed")
    holdings = [Holding("Q1", "quarterly", D("175000"), "kWh/h", "quarterly")]
    out = public(capacity_position(terms, DAY, _flow("6000", "MWh/d"), holdings, now=NOW))
    stages = {row["key"]: row for row in out["stages"]}
    assert out["expected_flow"]["value"] == "250000"
    assert stages["quarterly"]["status"] == "held"
    assert stages["daily"]["booked_by"] == "scheduling_agent"
    assert stages["daily"]["shortfall"] == "77500"
    assert out["next_deadline"]["closes_local"] == "2026-12-03T16:30:00+01:00"
    assert out["next_deadline"]["zone_abbreviation"] == "CET"
    assert out["next_deadline"]["closes_at_utc"] == "2026-12-03T15:30:00+00:00"
    assert (out["overrun"]["cost"], out["overrun"]["currency"]) == ("3750.00", "EUR")


def test_deadline_zone_follows_the_date() -> None:
    gb = _terms("gb_day_ahead_premium")
    eu = _terms("continental_fixed")
    summer = date(2027, 6, 15)
    gb_daily = stage_window(gb.stage("daily"), summer, gb.zone)
    eu_daily = stage_window(eu.stage("daily"), summer, eu.zone)
    assert (gb_daily["closes_local"], gb_daily["zone_abbreviation"]) == (
        "2027-06-14T15:00:00+01:00", "BST")
    assert gb_daily["closes_at_utc"] == "2027-06-14T14:00:00+00:00"
    assert (eu_daily["closes_local"], eu_daily["zone_abbreviation"]) == (
        "2027-06-14T16:30:00+02:00", "CEST")
    # The annual product's window is anchored on the gas year (1 October).
    annual = stage_window(gb.stage("annual"), DAY, gb.zone)
    assert annual["period_start"] == "2026-10-01"


def test_no_shortfall_gives_no_deadline_and_no_overrun() -> None:
    terms = _terms("gb_day_ahead_premium")
    holdings = [Holding("A1", "annual", D("20000000"), "kWh/d")]
    out = public(capacity_position(terms, DAY, _flow("480000", "th/d"), holdings, now=NOW))
    assert out["next_deadline"] is None
    assert out["shortfall"] == "0"
    assert out["overrun"]["cost"] == "0.00"


# ----------------------------------------------------------------------------- daily cost


def _input(name: str, value: str, unit: str, **extra) -> Input:
    return Input(name=name, value=D(value), unit=unit, source="entered by hand",
                 hand_entered=True, **extra)


def test_daily_cost_worked_examples_per_template() -> None:
    # A: 478,500 th allocated at (70.00 + 0.50) p/th = 33,734,250 p = 337,342.50 GBP.
    a = daily_cost(_terms("gb_day_ahead_premium"), DAY,
                   quantities={"allocation": _input("allocation", "478500", "th/d"),
                               "nomination": _input("nomination", "480000", "th/d")},
                   benchmark=_input("benchmark", "70.00", "GBp/th", licensed=True))
    assert a["quantity"]["basis"] == "allocation"
    assert a["price"]["value"] == "70.5"
    assert a["cost"] == {"value": "337342.50", "currency": "GBP"}
    assert a["hand_entered"] == ["allocation", "benchmark"]

    # B: 5,940 MWh allocated at 31.25 EUR/MWh = 185,625.00 EUR; no benchmark needed.
    b = daily_cost(_terms("continental_fixed"), DAY,
                   quantities={"allocation": _input("allocation", "5940", "MWh/d")},
                   benchmark=None)
    assert b["cost"] == {"value": "185625.00", "currency": "EUR"}

    # C: December's value 68.40 p/th - 0.25 = 68.15 p/th; 200,000 th = 136,300.00 GBP.
    c = daily_cost(_terms("gb_month_average"), DAY, quantities={},
                   benchmark=_input("benchmark", "68.40", "GBp/th"))
    assert c["quantity"]["basis"] == "contract_quantity"
    assert c["price"]["value"] == "68.15"
    assert c["cost"] == {"value": "136300.00", "currency": "GBP"}


def test_fx_exposure_is_shown_day_by_day_against_the_book_currency() -> None:
    # B on a GBP book: each day's 185,625.00 EUR is open in EUR; a day without a price is
    # listed with its reason and counts in no total. On a EUR book nothing is open.
    terms = _terms("continental_fixed")
    priced = daily_cost(terms, DAY, quantities={"allocation": _input("allocation", "5940",
                                                                     "MWh/d")}, benchmark=None)
    gap = {"gas_day": "2026-12-05", "_cost": None,
           "cost": {"value": None, "reason": "not available: no quantity"}}
    out = fx_exposure([priced, priced, gap], "GBP")
    assert [row.get("amount") for row in out["days"]] == ["185625.00", "185625.00", None]
    assert out["days"][0]["exposed"] is True
    assert out["open"] == [{"currency": "EUR", "amount": "371250.00"}]
    assert "no hedge" in out["basis"]
    assert fx_exposure([priced], "EUR")["open"] == []


def test_a_missing_benchmark_is_not_available_never_zero() -> None:
    a = daily_cost(_terms("gb_day_ahead_premium"), DAY, quantities={}, benchmark=None)
    assert a["available"] is False
    assert a["cost"] == {"value": None,
                         "reason": "not available: benchmark for 2026-12-04 not entered"}
    c = daily_cost(_terms("gb_month_average"), DAY, quantities={}, benchmark=None)
    assert c["cost"]["reason"] == "not available: benchmark for 2026-12 not entered"


# ----------------------------------------------------------------------------- pass-back


def _records_b() -> DayRecords:
    terms = _terms("continental_fixed")
    holdings = [Holding("Q1", "quarterly", D("175000"), "kWh/h", "quarterly", D("3.65"),
                        "EUR/(kWh/h)/y")]
    allocation = _input("allocation", "5940", "MWh/d", ref="beach_allocation:1")
    confirmed = _input("confirmed", "6000", "MWh/d", ref="nomination_event:2")
    flow = ExpectedFlow(allocation.value, allocation.unit, "allocation", "entered by hand")
    position = capacity_position(terms, DAY, flow, holdings, now=NOW)
    return DayRecords(
        gas_day=DAY, holdings=holdings, flowed=allocation, confirmed=confirmed,
        allocated=allocation, overrun_cost=position["overrun"]["_amount"],
        overrun_currency=position["overrun"]["currency"],
        overrun_working=position["overrun"]["basis"],
        cash_out=CashOut(D("1.50"), D("0.80"), "EUR", "approved assumption"),
        refs={"overrun": ["capacity_booking:Q1", "beach_allocation:1"]},
    )


def test_pass_back_worked_example_template_b() -> None:
    """B, gas day 2026-12-04.

    Entry capacity: 175,000 kWh/h x 3.65 EUR/(kWh/h)/y / 365 = 1,750.00, half passed back:
    875.00. Overrun on the allocation: 5,940 MWh/d = 247,500 kWh/h; over 175,000 by 72,500 x
    0.05 = 3,625.00 at cost. Imbalance: allocated 5,940 against 6,000 confirmed, 60 MWh short x
    1.50 EUR/MWh = 90.00. Terminal fee 150.00 a gas day. Total 4,740.00 EUR.
    """

    result = statement(_terms("continental_fixed"), [_records_b()])
    amounts = {line["line"]: line["amount"] for line in result["lines"]}
    assert amounts == {"entry_capacity": "875.00", "overrun": "3625.00", "imbalance": "90.00",
                       "other": "150.00"}
    assert result["totals"] == [{"currency": "EUR", "amount": "4740.00"}]
    assert result["complete"] is True
    imbalance = next(line for line in result["lines"] if line["line"] == "imbalance")
    assert imbalance["refs"] == ["beach_allocation:1", "nomination_event:2"]


def test_pass_back_lists_what_it_cannot_compute_and_keeps_it_out_of_the_total() -> None:
    records = _records_b()
    records.cash_out = None
    records.holdings = [Holding("Q2", "quarterly", D("175000"), "kWh/h")]  # no price recorded
    result = statement(_terms("continental_fixed"), [records])
    assert {item["line"] for item in result["incomplete"]} == {"entry_capacity", "imbalance"}
    assert result["complete"] is False
    assert result["totals"] == [{"currency": "EUR", "amount": "3775.00"}]


def test_pass_back_lines_always_add_to_the_total() -> None:
    rng = random.Random(7)
    terms = _terms("gb_day_ahead_premium")
    days = []
    for offset in range(20):
        day = date(2026, 12, 1 + offset)
        allocated = _input("allocation", str(rng.randint(300_000, 560_000)), "th/d")
        confirmed = _input("confirmed", str(rng.randint(300_000, 560_000)), "th/d")
        holdings = [Holding(f"H{offset}", "annual", D(rng.randint(5, 15) * 1_000_000), "kWh/d",
                            "annual", D("0.01"), "p/kWh/d")]
        flow = ExpectedFlow(allocated.value, "th/d", "allocation", "entered by hand")
        position = capacity_position(terms, day, flow, holdings, now=NOW)
        days.append(DayRecords(
            gas_day=day, holdings=holdings, flowed=allocated, confirmed=confirmed,
            allocated=allocated, overrun_cost=position["overrun"]["_amount"],
            overrun_currency="GBP", overrun_working=position["overrun"]["basis"],
            cash_out=CashOut(D("1.20"), D("0.90"), "GBP", "approved assumption"),
        ))
    result = statement(terms, days)
    assert result["complete"] is True
    total = sum((line_amount for line_amount in result["_amounts"]), D(0))
    assert total == result["_totals"]["GBP"]
    by_line = sum((D(item["amount"]) for items in result["by_line"].values()
                   for item in items), D(0))
    assert by_line == total


# ----------------------------------------------------------------------------- balance


def test_balance_worked_example_and_conservation() -> None:
    lines = [
        BalanceLine("contract:beach-a", "in", D("14023.451"), "supply", "Beach A", "nominated"),
        BalanceLine("contract:other", "in", D("2000"), "supply", "Other", "nominated"),
        BalanceLine("deal:1", "out", D("15000"), "sale", "Sale", "deal"),
    ]
    out = contribution("contract:beach-a", lines)
    assert out["beach_intake_mwh"] == D("14023.451")
    assert out["imbalance_mwh"] == D("1023.451")
    assert out["state"] == "long"
    rng = random.Random(3)
    for _ in range(100):
        lines = [BalanceLine(f"r{i}", rng.choice(["in", "out"]), D(rng.randint(0, 10**7)) / 1000,
                             "k", "l", "b") for i in range(rng.randint(0, 12))]
        got = contribution("r0", lines)
        assert got["beach_intake_mwh"] + got["other_in_mwh"] - got["out_mwh"] == got[
            "imbalance_mwh"]
        assert got["beach_intake_mwh"] + got["other_in_mwh"] == sum(
            (line.mwh for line in lines if line.direction == "in"), D(0))


# ----------------------------------------------------------------------------- performance


def test_performance_worked_example_both_reads_together() -> None:
    """293.071 MWh at a mark of 25.0000 GBP/MWh; benchmark 70 p/th = 23.8850 GBP/MWh; premium
    0.5 p/th = 0.1706 GBP/MWh. Against the benchmark: (25 - 23.885) x 293.071 = 326.77 GBP.
    Against benchmark + premium: (25 - 23.885 - 0.1706) x 293.071 = 0.9444 x 293.071 = 276.78 GBP.
    The two differ by 0.1706 x 293.071 = 50.00 (to the cent, after each is rounded)."""

    day = PerformanceDay(gas_day="2026-12-04", mwh=D("293.071"), mark=D("25.0000"),
                         mark_source="book mark", mark_simulated=False, benchmark=D("23.8850"),
                         premium=D("0.1706"))
    out = day_result(day)
    assert out["vs_benchmark"] == {"value": "326.77", "currency": "GBP"}
    assert out["vs_contract_price"] == {"value": "276.78", "currency": "GBP"}
    # The period is the sum of the days as shown, to the cent: 2 x 276.78.
    period = period_result([day, day])
    assert period["period"]["vs_benchmark"] == {"value": "653.54", "currency": "GBP"}
    assert period["period"]["vs_contract_price"] == {"value": "553.56", "currency": "GBP"}


def test_performance_without_a_benchmark_says_so_for_both_reads() -> None:
    known = PerformanceDay("2026-12-03", D("100"), D("25"), "m", False, D("23.885"), D("0.17"))
    missing = PerformanceDay("2026-12-04", D("100"), D("25"), "m", False, None, D("0.17"))
    out = day_result(missing)
    reason = "not available: benchmark for 2026-12-04 not entered"
    assert out["vs_benchmark"] == {"value": None, "reason": reason}
    assert out["vs_contract_price"] == {"value": None, "reason": reason}
    period = period_result([known, missing])["period"]
    assert period["vs_benchmark"]["value"] is None
    assert period["vs_benchmark"]["reason"] == reason
    assert period["missing_benchmark_days"] == ["2026-12-04"]
    # Said first even when the mark is missing too: the benchmark is the desk's to enter.
    neither = PerformanceDay("2026-12-05", D("100"), None, "m", False, None, D("0.17"))
    assert day_result(neither)["vs_benchmark"]["reason"].startswith("not available: benchmark")


def test_performance_of_a_fixed_price_has_no_benchmark_read() -> None:
    day = PerformanceDay("2026-12-04", D("6000"), D("32.00"), "m", False, None, None,
                         fixed_price=D("31.25"), currency="EUR")
    out = day_result(day)
    assert out["vs_benchmark"]["reason"] == "not applicable: a fixed price has no benchmark"
    assert out["vs_contract_price"] == {"value": "4500.00", "currency": "EUR"}


def test_the_two_reads_differ_by_the_premium_times_the_quantity() -> None:
    rng = random.Random(11)
    for _ in range(200):
        mwh = D(rng.randint(1, 10**7)) / 1000
        premium = D(rng.randint(-500, 500)) / 10000
        day = PerformanceDay("2026-12-04", mwh, D(rng.randint(1000, 5000)) / 100, "m", False,
                             D(rng.randint(1000, 5000)) / 100, premium)
        out = day_result(day)
        gap = D(out["vs_benchmark"]["value"]) - D(out["vs_contract_price"]["value"])
        assert abs(gap - premium * mwh) <= D("0.01")


# ----------------------------------------------------------------------------- terms


def test_every_template_validates_and_states_no_period_or_counterparty() -> None:
    from eurogas_nexus.application.beach_delivery import templates

    found = {item["key"]: item for item in templates()}
    assert set(found) == {"gb_day_ahead_premium", "continental_fixed", "gb_month_average"}
    for item in found.values():
        assert "error" not in item, item
        assert "period_start" not in item["terms"]
        assert "counterparty_id" not in item["terms"]
    assert _terms("gb_day_ahead_premium").zone == "Europe/London"
    assert _terms("continental_fixed").zone == "Europe/Berlin"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"entry_point": {"name": "X", "key": "X", "system": "GB", "hub": "TTF"}}, "NBP"),
        ({"benchmark": None}, "benchmark"),
        ({"dcq": "0"}, "greater than 0"),
    ],
)
def test_terms_refuse_what_does_not_hold_together(change: dict, message: str) -> None:
    data = {**beach_terms(TODAY, "gb_day_ahead_premium"), **change}
    with pytest.raises(ValueError) as refused:
        BeachSupplyTerms.model_validate(data)
    assert message in str(refused.value)


def test_stage_targets_never_fall() -> None:
    data = beach_terms(TODAY, "gb_day_ahead_premium")
    data["capacity"]["stages"][1]["target_pct"] = "60"
    with pytest.raises(ValueError):
        BeachSupplyTerms.model_validate(data)


# ------------------------------------------------- overrun forms and instruction deadlines


def test_an_overrun_is_a_stated_rate_or_a_multiple_of_the_highest_price_not_both() -> None:
    from pydantic import ValidationError

    from eurogas_nexus.domain.beach.terms import Overrun

    assert Overrun(rate=D("0.05"), unit="EUR/(kWh/h)/d").multiplier is None
    assert Overrun(multiplier=D("3"), of="highest_capacity_price").rate is None
    for bad in ({"rate": D("1"), "unit": "p/kWh/d", "multiplier": D("3"),
                 "of": "highest_capacity_price"}, {"multiplier": D("3")}, {"rate": D("1")},
                {}):
        with pytest.raises(ValidationError):
            Overrun(**bad)


def test_a_multiple_overrun_without_a_recorded_price_is_not_counted_as_zero() -> None:
    terms = _terms("gb_day_ahead_premium")
    holdings = [Holding("A1", "annual", D("10000000"), "kWh/d", "annual")]
    out = public(capacity_position(terms, DAY, _flow("480000", "th/d"), holdings, now=NOW))
    assert out["overrun"]["cost"] is None
    assert out["overrun"]["basis"] == (
        "not available: no capacity price recorded for 2026-12-04 to take 3 times")


def test_instruction_deadlines_gb_winter_from_the_unc() -> None:
    """GB, gas day 2026-12-04: the agent's cut-off 13:30 and the TSO's 14:30 on 3 December
    (GMT, so the same in UTC); renominations to 03:00 within the gas day, on 5 December."""

    from eurogas_nexus.domain.beach.nominations import timing

    terms = _terms("gb_day_ahead_premium")
    recorded = datetime(2026, 12, 3, 16, 0, tzinfo=UTC)
    cases = [
        (datetime(2026, 12, 3, 13, 0, tzinfo=UTC), "before_nomination_deadline"),
        (datetime(2026, 12, 3, 14, 0, tzinfo=UTC), "after_agent_cut_off"),
        (datetime(2026, 12, 3, 15, 0, tzinfo=UTC), "renomination_window"),
        (datetime(2026, 12, 5, 3, 1, tzinfo=UTC), "after_renominations_close"),
    ]
    for sent_at, reading in cases:
        out = timing(terms, DAY, sent_at=sent_at, recorded_at=recorded)
        assert (out["read_against"], out["reading"]) == ("sent_at", reading), sent_at
    out = timing(terms, DAY, sent_at=None, recorded_at=recorded)
    assert (out["read_against"], out["reading"]) == ("recorded_at", "renomination_window")
    assert out["nomination_deadline"]["utc"] == "2026-12-03T14:30:00+00:00"
    assert out["renominations_close"]["utc"] == "2026-12-05T03:00:00+00:00"


def test_instruction_deadlines_continental_summer_from_the_balancing_code() -> None:
    """Continental, gas day 2027-06-15: 14:00 CEST on 14 June is 12:00 UTC (Reg. 312/2014
    Art. 14(1)); renominations to 03:00 CEST on 16 June, three hours before the day ends."""

    from eurogas_nexus.domain.beach.nominations import deadlines

    terms = _terms("continental_fixed")
    out = deadlines(terms, date(2027, 6, 15))
    assert out["nomination_deadline"]["utc"] == "2027-06-14T12:00:00+00:00"
    assert out["nomination_deadline"]["zone_abbreviation"] == "CEST"
    assert out["renominations_close"]["utc"] == "2027-06-16T01:00:00+00:00"
    assert out["instruction_cut_off"] is None
    assert out["source"].startswith("Regulation (EU) 312/2014 Art. 14(1)")
    winter = deadlines(terms, date(2027, 1, 15))
    assert winter["nomination_deadline"]["utc"] == "2027-01-14T13:00:00+00:00"
