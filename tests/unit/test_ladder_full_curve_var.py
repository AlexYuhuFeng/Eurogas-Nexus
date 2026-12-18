"""Full-curve VaR as the ladder runs it: which method ran, and why the curve did not.

``ladder_report`` tries full-curve FHS (``domain/risk/curve_var``) when tenor closes are given
and, when the flat-hub series are given too and the curve cannot give a figure, runs the
flat-hub method and names the fallback (review 2026-12-03, finding 4). The tenor history the
application builds (``position_inputs.tenor_close_series``) is one fixed contract per hub and
delivery month, whatever its label, from one source.
"""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, timedelta

import pytest

from eurogas_nexus.application.position_inputs import (
    delivery_month,
    horizon_months,
    tenor_close_series,
)
from eurogas_nexus.domain.portfolio.position_ladder import (
    VAR_MIN_OBSERVATIONS,
    PositionLeg,
    ladder_report,
)

JAN, FEB = date(2027, 1, 1), date(2027, 2, 1)
JAN_END, FEB_END = date(2027, 1, 31), date(2027, 2, 28)
#: The float tolerance for "the same number by two methods": both sort the same scenario P&L
#: and differ only in the order of a sum (NumPy against Python), far below one cent.
SAME = 1e-6


def _business_days(last: date, count: int) -> list[date]:
    days: list[date] = []
    day = last
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    return sorted(days)


def _walk(days: list[date], seed: int, start: float = 30.0, scale: float = 0.8) -> dict:
    rng = random.Random(seed)
    price, out = start, {}
    for day in days:
        price += rng.gauss(0.0, scale)
        out[day] = round(price, 4)
    return out


DAYS = _business_days(date(2026, 12, 2), 300)  # 299 one-day moves, no gap over four days


def test_flat_curve_case_gives_the_same_var_by_both_methods():
    """One month held per hub and its tenor series equal to the hub series: without EWMA the
    full-curve engine is historical simulation on the same scenarios, so the same figures."""

    ttf, nbp = _walk(DAYS, 1), _walk(DAYS, 2, start=28.0)
    legs = [
        PositionLeg("financial", "TTF", JAN, JAN_END, 1_000.0),
        PositionLeg("financial", "NBP", JAN, JAN_END, -400.0),
    ]
    fx = {"TTF": 1.0, "NBP": 1.17}
    common = dict(horizon_start=JAN, horizon_end=JAN_END, fx_by_hub=fx, reporting_currency="EUR")
    flat = ladder_report(legs, daily_closes_by_hub={"TTF": ttf, "NBP": nbp}, **common)
    curve = ladder_report(
        legs,
        daily_closes_by_hub={"TTF": ttf, "NBP": nbp},
        daily_closes_by_hub_tenor={("TTF", "2027-01"): ttf, ("NBP", "2027-01"): nbp},
        ewma_lambda=None,
        **common,
    )
    assert flat.var_method == "hs_flat_hub" and curve.var_method == "hs_full_curve"
    assert curve.var_method_fallback is None
    assert curve.var_observations == flat.var_observations == 299
    for name in ("var_95_1d", "var_99_1d", "cvar_975_1d"):
        assert getattr(flat, name) is not None and getattr(flat, name) > 0
        assert getattr(curve, name) == pytest.approx(getattr(flat, name), abs=SAME, rel=0)


def test_calendar_spread_runs_full_curve_with_ewma():
    jan = _walk(DAYS, 3)
    # Feb moves with Jan plus its own noise: a spread with risk, not a perfect hedge.
    noise = _walk(DAYS, 4, start=0.0, scale=0.3)
    feb = {day: jan[day] + 1.5 + noise[day] for day in DAYS}
    legs = [
        PositionLeg("financial", "TTF", JAN, JAN_END, 1_000.0),
        PositionLeg("financial", "TTF", FEB, FEB_END, -1_000.0),
    ]
    flat_only = ladder_report(
        legs, horizon_start=JAN, horizon_end=FEB_END, daily_closes_by_hub={"TTF": jan}
    )
    assert flat_only.var_95_1d is None and flat_only.var_method == "hs_flat_hub"
    assert any(n["code"] == "VAR_OFFSETTING_MONTHS" for n in flat_only.notes)

    report = ladder_report(
        legs,
        horizon_start=JAN,
        horizon_end=FEB_END,
        daily_closes_by_hub={"TTF": jan},
        daily_closes_by_hub_tenor={("TTF", "2027-01"): jan, ("TTF", "2027-02"): feb},
    )
    assert report.var_method == "fhs_full_curve_ewma"
    assert report.var_method_fallback is None
    assert report.var_95_1d is not None and report.var_95_1d > 0
    assert report.var_observations == 299
    assert not any(n["code"] == "VAR_OFFSETTING_MONTHS" for n in report.notes)
    payload = report.as_dict()
    assert payload["var_method"] == "fhs_full_curve_ewma"
    assert payload["var_method_fallback"] is None


def test_missing_tenor_history_falls_back_to_flat_hub_and_says_why():
    ttf = _walk(DAYS, 5)
    legs = [PositionLeg("financial", "TTF", JAN, FEB_END, 1_000.0)]  # Jan and Feb, one way
    report = ladder_report(
        legs,
        horizon_start=JAN,
        horizon_end=FEB_END,
        daily_closes_by_hub={"TTF": ttf},
        daily_closes_by_hub_tenor={("TTF", "2027-01"): ttf},
    )
    assert report.var_method == "hs_flat_hub"
    assert report.var_95_1d is not None  # the flat method gave its figure
    assert report.var_method_fallback == {
        "attempted": "fhs_full_curve_ewma",
        "reason": "tenor_history_missing",
        "hub_months": ["TTF:2027-02"],
    }
    assert report.as_dict()["var_method_fallback"]["reason"] == "tenor_history_missing"


def test_short_tenor_history_falls_back_and_a_spread_is_still_refused_by_name():
    short = DAYS[-100:]
    jan, feb = _walk(short, 6), _walk(short, 7)
    legs = [
        PositionLeg("financial", "TTF", JAN, JAN_END, 1_000.0),
        PositionLeg("financial", "TTF", FEB, FEB_END, -500.0),
    ]
    report = ladder_report(
        legs,
        horizon_start=JAN,
        horizon_end=FEB_END,
        daily_closes_by_hub={"TTF": _walk(DAYS, 8)},
        daily_closes_by_hub_tenor={("TTF", "2027-01"): jan, ("TTF", "2027-02"): feb},
    )
    assert report.var_method_fallback == {
        "attempted": "fhs_full_curve_ewma",
        "reason": "tenor_history_short",
        "observations": 99,
        "minimum": VAR_MIN_OBSERVATIONS,
    }
    # The flat-hub method cannot value offsetting months: it refuses, and says it was it.
    assert report.var_95_1d is None and report.var_method == "hs_flat_hub"
    assert any(n["code"] == "VAR_OFFSETTING_MONTHS" for n in report.notes)


def test_missing_fx_falls_back_with_its_reason():
    ttf, nbp = _walk(DAYS, 9), _walk(DAYS, 10)
    legs = [
        PositionLeg("financial", "TTF", JAN, JAN_END, 1_000.0),
        PositionLeg("financial", "NBP", JAN, JAN_END, 1_000.0),
    ]
    report = ladder_report(
        legs,
        horizon_start=JAN,
        horizon_end=JAN_END,
        daily_closes_by_hub={"TTF": ttf, "NBP": nbp},
        daily_closes_by_hub_tenor={("TTF", "2027-01"): ttf, ("NBP", "2027-01"): nbp},
        fx_by_hub={"TTF": 1.0},
        reporting_currency="EUR",
    )
    assert report.var_method_fallback == {
        "attempted": "fhs_full_curve_ewma",
        "reason": "fx_rate_missing",
        "hubs": ["NBP"],
    }
    assert report.var_method == "hs_flat_hub" and report.var_95_1d is None


def test_tenor_closes_alone_keep_their_old_behaviour():
    legs = [PositionLeg("financial", "TTF", JAN, JAN_END, 1_000.0)]
    report = ladder_report(
        legs,
        horizon_start=JAN,
        horizon_end=JAN_END,
        daily_closes_by_hub_tenor={("TTF", "2027-01"): _walk(DAYS[-20:], 11)},
    )
    assert report.var_95_1d is None and report.var_method == "fhs_full_curve_ewma"
    assert report.var_method_fallback is None
    assert any(n["code"] == "VAR_SHORT_HISTORY" for n in report.notes)


# ------------------------------------------------------------- the application's tenor series


def _at(day: date, hour: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=UTC)


@pytest.mark.parametrize(
    ("start", "end", "month"),
    [
        (_at(JAN, 5), _at(FEB, 5), "2027-01"),  # gas-day aligned, winter
        (_at(date(2027, 6, 1), 4), _at(date(2027, 7, 1), 4), "2027-06"),  # summer offset
        (_at(JAN), _at(FEB), "2027-01"),  # midnight to midnight
        (_at(date(2026, 12, 31), 23), _at(JAN_END, 23), "2027-01"),  # CET midnight in UTC
        (_at(JAN, 5), _at(JAN_END, 5), "2027-01"),  # inclusive end (last day)
        (_at(FEB), _at(date(2027, 3, 1)), "2027-02"),  # 28-day month
        (_at(JAN), _at(date(2027, 4, 1)), None),  # a quarter
        (_at(date(2027, 1, 15)), _at(FEB), None),  # balance of month
        (_at(JAN, 5), _at(date(2027, 1, 2), 5), None),  # a day
        (_at(JAN), _at(date(2027, 1, 29)), None),  # not a whole month
    ],
)
def test_delivery_month_reads_one_calendar_month_with_gas_day_offsets(start, end, month):
    assert delivery_month(start, end) == month


def test_horizon_months_are_the_first_days_of_the_ladder_months():
    assert horizon_months(date(2026, 12, 3), date(2027, 2, 28)) == (
        date(2026, 12, 1), JAN, FEB,
    )


FEB_START, FEB_AFTER = _at(FEB, 5), _at(date(2027, 3, 1), 5)


def _row(day, source, price, *, start=FEB_START, end=FEB_AFTER,
         tenor="feb-27", simulated=False, hub="TTF"):
    return {
        "hub": hub,
        "tenor": tenor,
        "source_system": source,
        "period_start_utc": start,
        "period_end_utc": end,
        "day": day,
        "price_mwh": price,
        "simulated": simulated,
        "observed_at_utc": _at(day, 18),
    }


def test_tenor_series_follows_one_contract_through_its_label_change_from_one_source():
    days = [date(2026, 12, 28), date(2026, 12, 29), date(2027, 1, 4), date(2027, 1, 5)]
    rows = [
        # The Feb-27 contract under its own name, then as month-ahead: one series.
        _row(days[0], "LICENSED", 30.0),
        _row(days[1], "LICENSED", 30.5),
        _row(days[2], "LICENSED", 31.0, tenor="month-ahead"),
        _row(days[3], "LICENSED", 31.2, tenor="month-ahead"),
        # A simulated source with more closes does not win over a licensed one.
        *[_row(day, "DEMO_Sim", 99.0, simulated=True)
          for day in [date(2026, 12, d) for d in range(1, 20)]],
        # A second licensed source with fewer closes does not mix in.
        _row(days[0], "OTHER", 50.0),
        # A quarter and a day-ahead are not month contracts.
        _row(days[0], "LICENSED", 40.0, start=_at(date(2027, 4, 1)), end=_at(date(2027, 7, 1))),
        _row(days[0], "LICENSED", 20.0, start=_at(days[1], 5), end=_at(days[2], 5)),
        # Another hub's Feb-27 is its own series.
        _row(days[0], "LICENSED", 9.0, hub="NBP"),
    ]
    series = tenor_close_series(rows)
    assert sorted(series) == [("NBP", "2027-02"), ("TTF", "2027-02")]
    ttf = series[("TTF", "2027-02")]
    assert ttf.source_system == "LICENSED" and not ttf.simulated
    assert ttf.closes == dict(zip(days, [30.0, 30.5, 31.0, 31.2], strict=True))
    assert ttf.describe()["tenor"] == "2027-02" and ttf.describe()["closes"] == 4


def test_held_hub_months_are_taken_leg_by_leg_with_index_exposure():
    from eurogas_nexus.application.position_inputs import held_hub_months

    legs = [
        # Long and short TTF Jan: net zero, but each leg holds Jan (a subset may value one).
        PositionLeg("financial", "TTF", JAN, JAN_END, 1_000.0),
        PositionLeg("financial", "TTF", JAN, JAN_END, -1_000.0),
        # A THE contract priced at the TTF index: long THE and short TTF in Feb (the basis).
        PositionLeg("physical", "THE", FEB, FEB_END, 500.0, index_hub="TTF",
                    index_differential=0.5),
        # Outside the horizon: not held.
        PositionLeg("financial", "NBP", date(2027, 6, 1), date(2027, 6, 30), 100.0),
    ]
    assert held_hub_months(legs, JAN, FEB_END) == {
        ("TTF", "2027-01"), ("THE", "2027-02"), ("TTF", "2027-02"),
    }


# ------------------------------------------------- freshness: the month in delivery (PR #90 B1)

#: The desk's day in the in-delivery cases: the Dec-26 contract stopped trading on 2026-11-26;
#: the Jan-27 contract trades to 2026-12-24 (the last close before the Christmas holiday).
LATE_DEC = date(2026, 12, 28)
DEC, DEC_END = date(2026, 12, 1), date(2026, 12, 31)
DEC_EXPIRED = _business_days(date(2026, 11, 26), 300)
JAN_TRADING = _business_days(date(2026, 12, 24), 300)


def _in_delivery_spread():
    legs = [
        PositionLeg("financial", "TTF", DEC, DEC_END, 1_000.0),
        PositionLeg("financial", "TTF", JAN, JAN_END, -1_000.0),
    ]
    tenor = {("TTF", "2026-12"): _walk(DEC_EXPIRED, 1), ("TTF", "2027-01"): _walk(JAN_TRADING, 2)}
    return legs, tenor, {"TTF": _walk(JAN_TRADING, 3)}


@pytest.mark.parametrize("today", [LATE_DEC, None])
def test_an_expired_held_month_is_not_valued_on_its_expired_history(today):
    """Before the fix: ``fhs_full_curve_ewma`` on 279 moves ending 2026-11-26 (the expired
    Dec contract cut every month's history there), ``closes_to`` read 2026-12-24, no word of
    it. Now the curve is refused by name and the flat-hub method runs; without ``today`` the
    gap rule alone (last common close 28 days behind the newest) refuses it."""

    legs, tenor, hub = _in_delivery_spread()
    report = ladder_report(
        legs,
        horizon_start=LATE_DEC,
        horizon_end=JAN_END,
        daily_closes_by_hub=hub,
        daily_closes_by_hub_tenor=tenor,
        today=today,
    )
    assert report.var_method == "hs_flat_hub"
    assert report.var_method_fallback == {
        "attempted": "fhs_full_curve_ewma",
        "reason": "tenor_history_stale",
        "series": ["TTF:2026-12"],
        "closes_to": "2026-11-26",
        "newest_close": "2026-12-24",
    }
    # The flat-hub method cannot value the spread: refused by name, never a stale number.
    assert report.var_95_1d is None
    assert any(n["code"] == "VAR_OFFSETTING_MONTHS" for n in report.notes)
    assert report.var_closes_to is None


def test_a_month_in_delivery_is_refused_even_when_its_last_close_is_recent():
    """Held alone, the in-delivery month's history is the newest there is, so only ``today``
    tells: its contract stopped trading, the flat-hub method values the month instead."""

    legs = [PositionLeg("financial", "TTF", DEC, DEC_END, 1_000.0)]
    hub = _walk(JAN_TRADING, 4)
    report = ladder_report(
        legs,
        horizon_start=date(2026, 12, 3),
        horizon_end=DEC_END,
        daily_closes_by_hub={"TTF": hub},
        daily_closes_by_hub_tenor={("TTF", "2026-12"): _walk(DEC_EXPIRED, 5)},
        today=date(2026, 12, 3),
    )
    assert report.var_method == "hs_flat_hub" and report.var_95_1d is not None
    assert report.var_method_fallback["reason"] == "tenor_history_stale"
    assert report.var_method_fallback["series"] == ["TTF:2026-12"]


def test_tenor_closes_alone_say_the_history_is_stale():
    legs, tenor, _hub = _in_delivery_spread()
    report = ladder_report(
        legs,
        horizon_start=LATE_DEC,
        horizon_end=JAN_END,
        daily_closes_by_hub_tenor=tenor,
        today=LATE_DEC,
    )
    assert report.var_95_1d is None and report.var_method == "fhs_full_curve_ewma"
    codes = [n["code"] for n in report.notes]
    assert "VAR_TENOR_HISTORY_STALE" in codes and "VAR_SHORT_HISTORY" not in codes
    stale = next(n for n in report.notes if n["code"] == "VAR_TENOR_HISTORY_STALE")
    assert stale["params"] == {
        "closes_to": "2026-11-26", "newest_close": "2026-12-24", "series": "TTF:2026-12",
    }


def test_closes_to_is_the_last_day_common_to_every_month_held():
    """Feb's last close is one business day behind Jan's (within the gap rule): the figure is
    given, valued on the last common day, and that day is what ``closes_to`` says."""

    from eurogas_nexus.api.routes.public.portfolio import _ladder_methods

    jan = _walk(DAYS, 12)
    feb = {day: price + 1.0 for day, price in _walk(DAYS[:-1], 13).items()}
    legs = [
        PositionLeg("financial", "TTF", JAN, JAN_END, 1_000.0),
        PositionLeg("financial", "TTF", FEB, FEB_END, -1_000.0),
    ]
    report = ladder_report(
        legs,
        horizon_start=JAN,
        horizon_end=FEB_END,
        daily_closes_by_hub={"TTF": jan},
        daily_closes_by_hub_tenor={("TTF", "2027-01"): jan, ("TTF", "2027-02"): feb},
        today=date(2026, 12, 3),
    )
    assert report.var_method == "fhs_full_curve_ewma" and report.var_95_1d is not None
    assert report.var_closes_to == DAYS[-2] and report.var_closes_from == DAYS[0]
    payload = report.as_dict()
    assert payload["var_closes_to"] == DAYS[-2].isoformat()
    note = _ladder_methods(payload, {"TTF": jan}, date(2026, 12, 3))["var_95_1d"]
    assert note["key"] == "var_full_curve"
    assert note["inputs_as_of"]["closes_to"] == DAYS[-2].isoformat()
    assert note["inputs_as_of"]["closes_from"] == DAYS[0].isoformat()


def test_a_book_of_forward_months_only_is_unchanged_by_the_freshness_rule():
    jan = _walk(DAYS, 3)
    noise = _walk(DAYS, 4, start=0.0, scale=0.3)
    feb = {day: jan[day] + 1.5 + noise[day] for day in DAYS}
    legs = [
        PositionLeg("financial", "TTF", JAN, JAN_END, 1_000.0),
        PositionLeg("financial", "TTF", FEB, FEB_END, -1_000.0),
    ]
    common = dict(
        horizon_start=JAN,
        horizon_end=FEB_END,
        daily_closes_by_hub={"TTF": jan},
        daily_closes_by_hub_tenor={("TTF", "2027-01"): jan, ("TTF", "2027-02"): feb},
    )
    without_day = ladder_report(legs, **common)
    with_day = ladder_report(legs, today=date(2026, 12, 3), **common)
    for report in (without_day, with_day):
        assert report.var_method == "fhs_full_curve_ewma"
        assert report.var_method_fallback is None
        assert report.var_observations == 299
    assert with_day.var_95_1d == without_day.var_95_1d
    assert with_day.cvar_975_1d == without_day.cvar_975_1d


def test_the_engine_reports_the_refusal_and_the_days_it_used():
    from eurogas_quant.risk.curve_var import (
        CURVE_REFUSAL_STALE,
        CurveExposure,
        compute_full_curve_var,
    )

    _legs, tenor, _hub = _in_delivery_spread()
    exposures = [CurveExposure("TTF", "2026-12", 4_000.0), CurveExposure("TTF", "2027-01", -31_000)]
    refused = compute_full_curve_var(exposures, tenor)
    assert refused.var_95_1d is None and refused.refusal == CURVE_REFUSAL_STALE
    assert refused.stale_series == ("TTF:2026-12",)
    assert refused.closes_to == date(2026, 11, 26)
    assert refused.newest_close == date(2026, 12, 24)
    assert refused.as_dict()["refusal"] == "tenor_history_stale"

    forward = compute_full_curve_var([CurveExposure("TTF", "2027-01", -31_000)], tenor)
    assert forward.var_95_1d is not None and forward.refusal is None
    assert forward.closes_to == date(2026, 12, 24)


def test_the_daily_report_values_the_same_way_and_names_the_fallback():
    from types import SimpleNamespace

    from eurogas_nexus.application.reports.lang import writing
    from eurogas_nexus.application.reports.portfolio import _ladder, _var_fallback_words

    legs, tenor, hub = _in_delivery_spread()
    data = {
        "inputs": SimpleNamespace(marks={}, closes=hub, tenor_closes=tenor, close_contracts=None),
        "w": {"today": LATE_DEC},
    }
    report = _ladder(data, legs, start=LATE_DEC, end=JAN_END, fx={"TTF": 1.0}, currency="EUR")
    assert report.var_method_fallback["reason"] == "tenor_history_stale"
    words = _var_fallback_words(report.var_method_fallback)
    assert "TTF:2026-12 in delivery or no longer trading" in words
    assert "2026-11-26" in words and words.startswith("Forward-curve value at risk not computed")
    with writing("zh-CN"):
        assert "正在交割或已停止交易" in _var_fallback_words(report.var_method_fallback)
