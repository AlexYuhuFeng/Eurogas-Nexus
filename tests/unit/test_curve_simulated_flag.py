"""A curve price says where it rests on a simulated quote, per point and per hub (issue #123)."""

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

from eurogas_nexus.domain.market.forward_curve import CurveQuote, build_forward_curve


def _next_months():
    first = datetime.now(UTC).date().replace(day=1)
    second = (first + timedelta(days=32)).replace(day=1)
    third = (second + timedelta(days=32)).replace(day=1)
    return first, second, third


def _quotes():
    """TTF holds a simulated month; THE holds real ones; both hold a real quarter-less set."""

    first, second, third = _next_months()
    return [
        CurveQuote("TTF", first, second, 40.0, label="M1", simulated=True),
        CurveQuote("THE", first, second, 41.0, label="M1"),
        CurveQuote("THE", second, third, 42.0, label="M2"),
    ]


def test_each_point_and_the_as_dict_carry_the_flag_per_hub():
    first, second, _third = _next_months()
    curve = build_forward_curve(_quotes(), first_month=first)
    assert curve.point("TTF", f"{first:%Y-%m}").simulated is True
    assert curve.point("THE", f"{first:%Y-%m}").simulated is False
    flags = {(p["hub"], p["month"]): p["simulated"] for p in curve.as_dict()["points"]}
    assert flags[("TTF", f"{first:%Y-%m}")] is True
    assert flags[("THE", f"{second:%Y-%m}")] is False


def test_a_month_derived_from_a_simulated_quote_or_beside_one_is_simulated():
    jan, feb, apr = date(2027, 1, 1), date(2027, 2, 1), date(2027, 4, 1)
    real_month_sim_quarter = [
        CurveQuote("TTF", jan, feb, 40.0, label="Jan-27"),
        CurveQuote("TTF", jan, apr, 38.0, label="Q1-27", simulated=True),
    ]
    curve = build_forward_curve(real_month_sim_quarter, first_month=jan)
    assert curve.point("TTF", "2027-01").simulated is False
    assert curve.point("TTF", "2027-02").simulated is True
    sim_month_real_quarter = [
        CurveQuote("TTF", jan, feb, 40.0, label="Jan-27", simulated=True),
        CurveQuote("TTF", jan, apr, 38.0, label="Q1-27"),
    ]
    curve = build_forward_curve(sim_month_real_quarter, first_month=jan)
    assert curve.point("TTF", "2027-02").simulated is True  # its price rests on the sim Jan


def test_forward_balance_curve_column_flags_each_hub(monkeypatch):
    from eurogas_nexus.api import forward_balance
    from eurogas_nexus.application import position_inputs

    first, second, _third = _next_months()
    monkeypatch.setattr(position_inputs, "curve_quotes", lambda *a, **k: _quotes())
    months = [f"{first:%Y-%m}", f"{second:%Y-%m}"]
    ttf = forward_balance._curve(object(), months, "TTF")
    the = forward_balance._curve(object(), months, "THE")
    assert [row["simulated"] for row in ttf] == [True]
    assert [row["simulated"] for row in the] == [False, False]


def test_contract_estimate_is_simulated_only_for_a_hub_with_simulated_quotes(monkeypatch):
    from eurogas_nexus.application import contract_pricing, position_inputs
    from eurogas_nexus.core import config

    first, _second, _third = _next_months()
    monkeypatch.setattr(position_inputs, "curve_quotes", lambda *a, **k: _quotes())
    # Demo marks on: the old rule called every estimate simulated.
    monkeypatch.setattr(config, "demo_marks_allowed", lambda: True)
    lookup = contract_pricing.IndexLookup(None, object(), today=first)
    index = SimpleNamespace(averaging="calendar_month")
    assert lookup._forward("TTF", index, first).input_class == "simulated"
    assert lookup._forward("THE", index, first).input_class == "indicative"


def test_the_snapshot_hands_a_rows_simulated_flag_to_its_quote():
    from eurogas_nexus.application.position_inputs import curve_snapshot

    observed = datetime(2026, 11, 26, 17, tzinfo=UTC)
    base = {
        "hub": "TTF", "label": "", "first": date(2027, 1, 1), "end": date(2027, 2, 1),
        "price": 40.0, "observed_at": observed, "settlement": False, "price_type": None,
    }
    quotes, _left_out = curve_snapshot([
        {**base, "source_system": "ICE_Sim", "simulated": True},
        {**base, "hub": "THE", "source_system": "EEX", "simulated": False},
    ])
    assert {q.hub: q.simulated for q in quotes} == {"TTF": True, "THE": False}
