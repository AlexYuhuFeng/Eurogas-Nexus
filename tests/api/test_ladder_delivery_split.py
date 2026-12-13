"""The one position source spreads a multi-day trade by the hours of each gas day (MW hubs).

``position_inputs.ladder_inputs`` turns every trade into a ladder leg. A 100 MW TTF trade over
Q1-27 (Jan 744 h, Feb 672 h, Mar 743 h with the 23-hour gas day of 27 Mar 2027) is 215,900 MWh:
the ladder reads 74,400 / 67,200 / 74,300 by month, and the gas-day sheet 2,300 MWh on the
short day. Split equally per gas day (the old rule) every day read 215,900 / 90 = 2,398.889 and
the months 74,365.6 / 67,168.9 / 74,365.6. NBP (therms/day) and a deal captured as MWh/d stay
equal per day. Invented trades; the day is stated.
"""

from __future__ import annotations

from datetime import date

import pytest

from eurogas_nexus.domain.portfolio.position_ladder import build_ladder

from .test_captured_position import END, _inputs, _load_etrm, desk  # noqa: F401
from .test_deal_capture_api import DAY

SHORT_DAY = date(2027, 3, 27)  # gas day 27 Mar 2027 06:00 CET to 28 Mar 06:00 CEST: 23 h
Q1 = ("E-Q1,2026-11-26T09:00:00Z,desk-a,TTF,BUY,2027-01-01,2027-03-31,100,MW,30.00,EUR/MWh,,"
      "ICE,9100091\n")
NBP = ("E-NBP,2026-11-26T09:05:00Z,desk-a,NBP,SELL,2027-03-01,2027-03-31,50000,th/d,95.00,"
       "GBp/th,,ICE,9100092\n")


def _months(inputs, hub: str) -> dict[str, float]:
    rows = build_ladder(inputs.legs, horizon_start=DAY, horizon_end=END)
    return {row.month: round(row.net_mwh, 6) for row in rows if row.hub == hub}


def test_a_mw_quarter_is_on_the_ladder_by_the_hours_of_each_month(desk):  # noqa: F811
    engine, _who, _client = desk
    _load_etrm(engine, Q1 + NBP)
    inputs = _inputs()
    assert _months(inputs, "TTF") == {"2027-01": 74_400, "2027-02": 67_200, "2027-03": 74_300}
    (leg,) = [leg for leg in inputs.legs if leg.hub == "TTF"]
    assert leg.mwh_on(SHORT_DAY) == 2_300 and leg.mwh_on(date(2027, 3, 26)) == 2_400
    assert leg.mwh_per_day == pytest.approx(215_900 / 90)  # the average stays as it was
    # NBP 50,000 th/d sold: the same every gas day, the 23-hour one too.
    (nbp,) = [leg for leg in inputs.legs if leg.hub == "NBP"]
    # (The ETRM import stores the month's total to 1 kWh, 45,426.016 MWh: 1,465.355 a day.)
    assert nbp.mwh_on(SHORT_DAY) == pytest.approx(nbp.mwh_on(date(2027, 3, 26)), abs=1e-6)
    assert nbp.mwh_on(SHORT_DAY) == pytest.approx(-45_426.016 / 31, abs=1e-6)
    assert _months(inputs, "NBP") == {"2027-03": -45_426.016}


def test_a_captured_daily_quantity_at_a_mw_hub_stays_equal_per_day(desk):  # noqa: F811
    _engine, who, client = desk
    body = {"book": "desk-a", "venue": "BROKER", "trade_date": DAY.isoformat(),
            "counterparty": "Invented Gas Trading", "hub": "ZTP", "product": "Mar-27",
            "side": "buy", "volume": "2400", "volume_unit": "MWh/d", "price": "29.5",
            "price_unit": "EUR/MWh", "physical": True}
    created = client.post("/api/desk/deals/manual", json=body, headers=who["trader.a"])
    assert created.status_code == 200, created.text
    inputs = _inputs()
    (leg,) = [leg for leg in inputs.legs if leg.hub == "ZTP"]
    # 2,400 MWh/d: 2,400 on the 23-hour gas day too (a daily quantity, not a rate per hour).
    assert leg.mwh_on(SHORT_DAY) == 2_400 and leg.mwh_on(date(2027, 3, 26)) == 2_400
    assert _months(inputs, "ZTP") == {"2027-03": 74_400}
