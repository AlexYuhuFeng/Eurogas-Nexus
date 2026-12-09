"""Position ladder: physical and financial legs by hub and month, MtM and historical VaR."""

from datetime import date, timedelta

import pytest

from eurogas_nexus.domain.portfolio.position_ladder import (
    PositionLeg,
    build_ladder,
    historical_var,
    ladder_report,
    mark_to_market,
)

NOV, DEC = date(2026, 11, 1), date(2026, 12, 1)


def _legs():
    return [
        # Upstream supply: long 10,000 MWh/d at TTF for Nov and Dec at 30.
        PositionLeg("physical", "TTF", NOV, date(2026, 12, 31), 10_000, price=30.0),
        # Hedge: sold 6,000 MWh/d TTF Nov-26 at 34.
        PositionLeg("financial", "TTF", NOV, date(2026, 11, 30), -6_000, price=34.0),
        # NBP hub sale for December.
        PositionLeg("physical", "NBP", DEC, date(2026, 12, 31), -2_000, price=33.0),
    ]


def test_ladder_by_hub_and_month_with_hedge_ratio():
    rows = build_ladder(_legs(), horizon_start=NOV, horizon_end=date(2027, 1, 31))
    by_key = {(r.hub, r.month): r for r in rows}
    nov = by_key[("TTF", "2026-11")]
    assert (nov.physical_mwh, nov.financial_mwh, nov.net_mwh) == (300_000, -180_000, 120_000)
    assert nov.hedge_ratio == pytest.approx(0.6)
    assert by_key[("TTF", "2026-12")].net_mwh == 310_000
    assert by_key[("NBP", "2026-12")].physical_mwh == -62_000
    assert [r.month for r in rows] == ["2026-11", "2026-12", "2026-12"]


def test_mark_to_market_and_unpriced_legs():
    marks = {("TTF", "2026-11"): 35.0, ("TTF", "2026-12"): 36.0}
    report = ladder_report(_legs(), horizon_start=NOV, horizon_end=date(2026, 12, 31), marks=marks)
    # TTF supply: (35-30)*300k + (36-30)*310k; hedge: (35-34)*(-180k). NBP has no mark.
    assert report.mark_to_market == pytest.approx(5 * 300_000 + 6 * 310_000 - 180_000)
    assert report.unpriced_rows == 1


def test_historical_var_needs_history_and_scales_with_position():
    closes = {date(2026, 9, 1) + timedelta(days=i): 30 + (i % 5) * 0.5 for i in range(41)}
    var, n = historical_var({"TTF": 100_000}, {"TTF": closes}, min_observations=20)
    assert n == 40
    assert var == pytest.approx(200_000)  # worst daily move is -2.0 EUR/MWh on 100,000 MWh
    assert historical_var({"TTF": 100_000}, {"TTF": dict(list(closes.items())[:5])},
                          min_observations=20)[0] is None
    flat, _ = historical_var({"TTF": 0.0}, {"TTF": closes})
    assert flat == 0.0


def test_nothing_valued_is_unknown_not_zero():
    report = ladder_report(_legs(), horizon_start=NOV, horizon_end=date(2026, 12, 31), marks={})
    assert report.mark_to_market is None
    assert report.unpriced_rows == 4


def test_gbp_and_eur_hubs_are_not_added_without_fx():
    marks = {("TTF", "2026-11"): 35.0, ("NBP", "2026-11"): 30.0}
    legs = [
        PositionLeg("physical", "TTF", NOV, date(2026, 11, 30), 1000.0, 30.0, "a"),
        PositionLeg("physical", "NBP", NOV, date(2026, 11, 30), 1000.0, 25.0, "b"),
    ]
    with pytest.raises(ValueError, match="different currencies"):
        mark_to_market(legs, marks, horizon_start=NOV, horizon_end=date(2026, 11, 30))
    value, _ = mark_to_market(
        legs, marks, horizon_start=NOV, horizon_end=date(2026, 11, 30),
        fx_by_hub={"TTF": 1.0, "NBP": 1.15},
    )
    assert value == pytest.approx(5 * 30_000 + 5 * 30_000 * 1.15)


def test_a_gap_in_the_closes_is_not_a_one_day_move():
    closes = {date(2026, 9, 1) + timedelta(days=i): 30.0 + (i % 5) * 0.5 for i in range(30)}
    # Ten days missing, then a price 8 higher: a data gap, not a one-day scenario.
    closes[date(2026, 10, 11)] = 46.0
    var, n = historical_var({"TTF": 100_000}, {"TTF": closes}, min_observations=20)
    assert n == 29
    assert var == pytest.approx(200_000)


def test_hub_net_flat_calendar_spread_has_no_hub_only_var():
    legs = [
        PositionLeg("financial", "TTF", NOV, NOV, 100),
        PositionLeg("financial", "TTF", DEC, DEC, -100),
    ]
    report = ladder_report(legs, horizon_start=NOV, horizon_end=DEC, daily_closes_by_hub={})
    assert [row.net_mwh for row in report.rows] == [100, -100]
    assert report.var_95_1d is None
    assert any("offsetting delivery months at TTF" in warning for warning in report.warnings)
    # Each warning also travels as a code with its parameters, for the reader's language.
    notes = report.as_dict()["notes"]
    assert [note["code"] for note in notes] == [
        "INDICATIVE_PRICE_RISK_ONLY",
        "VAR_OFFSETTING_MONTHS",
    ]
    assert notes[1]["params"] == {"hubs": "TTF"}
    assert len(notes) == len(report.warnings)


def test_same_month_offset_remains_flat_under_hub_only_var():
    legs = [
        PositionLeg("physical", "TTF", NOV, NOV, 100),
        PositionLeg("financial", "TTF", NOV, NOV, -100),
    ]
    report = ladder_report(legs, horizon_start=NOV, horizon_end=NOV, daily_closes_by_hub={})
    assert report.var_95_1d == 0


def test_a_hub_flat_calendar_spread_still_shows_gross_tenor_exposure() -> None:
    """#53: long 100 MWh TTF Jan, short 100 MWh TTF Feb is net 0 but gross 200."""
    from datetime import date

    from eurogas_nexus.domain.portfolio.position_ladder import PositionLeg, ladder_report

    legs = [
        PositionLeg("financial", "TTF", date(2027, 1, 1), date(2027, 1, 31), 100 / 31),
        PositionLeg("financial", "TTF", date(2027, 2, 1), date(2027, 2, 28), -100 / 28),
    ]
    report = ladder_report(
        legs,
        horizon_start=date(2027, 1, 1),
        horizon_end=date(2027, 2, 28),
        daily_closes_by_hub={},
        tenor_shocks={("TTF", "2027-01"): -2.0},
    ).as_dict()
    # The months stay apart: no net across them (audit EN-06), each row nets on its own.
    assert "net_mwh" not in report["totals"]
    assert "price_exposure_mwh" not in report["totals"]
    assert [row["net_mwh"] for row in report["rows"]] == [100.0, -100.0]
    assert report["totals"]["gross_tenor_mwh"] == 200.0
    assert report["offsetting_hubs"] == ["TTF"]
    assert report["var_95_1d"] is None
    # EUR 2/MWh fall in January, February unchanged: a EUR 200 loss, not zero.
    assert report["scenario"]["pnl"] == -200.0
    assert report["scenario"]["unshocked"] == ["TTF 2027-02"]


def test_a_tenor_shock_without_an_fx_rate_is_excluded_and_named() -> None:
    from eurogas_nexus.domain.portfolio.position_ladder import LadderRow, tenor_scenario

    rows = [LadderRow("NBP", "2027-01", 0.0, 100.0), LadderRow("TTF", "2027-01", 0.0, 50.0)]
    result = tenor_scenario(
        rows,
        {("NBP", "2027-01"): 1.0, ("TTF", "2027-01"): 1.0},
        fx_by_hub={"TTF": 1.0},
    )
    assert result["pnl"] == 50.0
    assert result["excluded_no_fx"] == ["NBP"]


def test_the_horizon_counts_whole_calendar_months_without_drift():
    from eurogas_nexus.domain.portfolio.position_ladder import ladder_horizon

    assert ladder_horizon(date(2026, 11, 26), 12) == (date(2026, 11, 26), date(2027, 10, 31))
    # ``today + 32 x 36 days`` reached a 37th month; 36 months end in October 2029.
    assert ladder_horizon(date(2026, 11, 26), 36)[1] == date(2029, 10, 31)
    assert ladder_horizon(date(2026, 12, 31), 1)[1] == date(2026, 12, 31)


def test_every_ladder_column_is_mwh_per_month_and_physical_plus_financial_is_net() -> None:
    """Finding 4 (2026-12-03): Book showed physical 1,208,449 and financial -480,000 beside a
    "net" of 574,000. All three are MWh over the delivery month; the 574,000 was
    ``price_exposure_mwh`` (index-priced physical taken out), not ``net_mwh``. The payload
    states each column's unit and basis, and the identities hold in one unit."""

    jan = date(2027, 1, 1)
    legs = [
        PositionLeg("physical", "NBP", jan, date(2027, 1, 31), 34_000, price=30.0),
        # Supply at NBP priced on the NBP index: volume, but no NBP flat-price exposure.
        PositionLeg("physical", "NBP", jan, date(2027, 1, 31), 4_982.21, index_hub="NBP",
                    index_differential=-0.5),
        PositionLeg("financial", "NBP", jan, date(2027, 1, 31), -480_000 / 31, price=33.4),
    ]
    payload = ladder_report(legs, horizon_start=jan, horizon_end=date(2027, 1, 31)).as_dict()
    columns = payload["columns"]
    for key in ("physical_mwh", "financial_mwh", "index_mwh", "net_mwh",
                "physical_price_mwh", "price_exposure_mwh"):
        assert columns[key]["unit"] == "MWh" and columns[key]["per"] == "delivery month"
    [row] = payload["rows"]
    assert row["physical_mwh"] + row["financial_mwh"] == pytest.approx(row["net_mwh"], abs=0.2)
    assert row["physical_mwh"] + row["index_mwh"] + row["financial_mwh"] == pytest.approx(
        row["price_exposure_mwh"], abs=0.2)
    assert row["physical_mwh"] == pytest.approx(1_208_448.5, abs=0.5)
    assert row["net_mwh"] == pytest.approx(728_448.5, abs=0.5)
    assert row["price_exposure_mwh"] == pytest.approx(574_000, abs=0.5)
    assert "net_mwh" not in payload["totals"]
