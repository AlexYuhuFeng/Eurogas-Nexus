"""The regas contract layer against hand-worked examples (exact decimals, no network).

Every example shares the market and slot of the first version's example A: a TTF slot of
1,000,000 MWh unloaded, sent out evenly over 10-13 January 2027 at 30.00, 30.40, 30.80 and 31.20
EUR/MWh; gas in kind 1 %; regasification fee 450,000; entry 0.50 EUR/MWh sent out; hedging at the
desk default of half a bid/offer of 0.05 EUR/MWh (no quotes held). By hand, for every contract:

    E_out    = 1,000,000 x 0.99                       =    990,000 MWh
    gross    = 250,000 x (30.00 + 30.40 + 30.80 + 31.20) = 30,600,000.00
    in kind  = gross - 247,500 x 122.40               =    306,000.00
    entry    = 990,000 x 0.50                         =    495,000.00
    hedging  = 990,000 x 0.05 (one leg: sell January) =     49,500.00

Principal DES (the desk buys at 28.00 EUR/MWh, port dues 120,000, financing 4.0 % for 30 days
ACT/365 on the cargo payment, keeps at least 0.25 EUR/MWh sent out):

    desk before slot = 30,600,000 - 306,000 - 450,000 - 495,000 - 120,000 - 49,500
                       - 92,054.79 - 28,000,000                       = 1,087,445.21
    price at target margin = 1,087,445.21 - 0.25 x 990,000             =   839,945.21
    break-even slot price  = 1,087,445.21 (the desk nets zero)

Agency, fixed fee (the owner carries the terminal costs and the slot; port dues 120,000 paid by
the desk and recharged at cost; the desk earns 0.12 EUR/MWh sent out and carries balancing at
0.03 EUR/MWh sent out; the owner must net 29.00 EUR/MWh unloaded):

    owner before slot and fee = 30,600,000 - 306,000 - 450,000 - 495,000 - 120,000 - 49,500
                              = 29,179,500
    fee                       = 0.12 x 990,000 = 118,800
    slot price limit (owner)  = 29,179,500 - 118,800 - 29,000,000 = 60,700  (0.0607 /MWh)
    desk                      = 118,800 - 29,700 = 89,100 at any slot price

Agency, profit share (20 % of the owner's net, slot included, above 28.50 EUR/MWh unloaded,
floor 50,000; no port dues; the owner must net 29.00 EUR/MWh unloaded):

    owner before fee = 29,299,500 - B;   profit = 799,500 - B;   fee = 0.2 x profit
    29,299,500 - B - 0.2 x (799,500 - B) = 29,000,000   ->   B = 174,500, fee 125,000
    with the base at 28.95 the share (20,000 at that bid) is under the floor:
    fee 50,000, B = 249,500
"""

from __future__ import annotations

import tomllib
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest

from eurogas_quant.lng.cargo_economics import (
    MMBTU_PER_MWH,
    CargoOffer,
    OtherCost,
    TerminalOption,
    Valued,
    evaluate_cargo,
)
from eurogas_quant.lng.price_terms import formula_per_mwh, price_per_mwh
from eurogas_quant.lng.regas_auction import (
    CargoTerms,
    CostLine,
    Market,
    SlotCase,
    evaluate,
    serialise,
)
from eurogas_quant.lng.regas_contract import (
    ContractError,
    FxHedge,
    Settlement,
    describe_price,
    fx_schedule,
    parse_contract,
    profile_errors,
    risks,
    solve_decreasing,
    timing,
)
from eurogas_quant.valuation.quality import InputClass

S = InputClass.SOURCED
DESK = Path(__file__).resolve().parents[2] / "src" / "eurogas_nexus" / "reference_data" / "desk"
DAYS = tuple(date(2027, 1, 10 + i) for i in range(4))
PRICES = ("30.00", "30.40", "30.80", "31.20")
FINANCING = D(28_000_000) * D("4.0") / 100 * D(30) / D(365)


def v(value, klass=S, source="test") -> Valued:
    return Valued(D(str(value)), klass, source)


def same(a: D, b: D) -> bool:
    """Equal in 28-digit decimal arithmetic (a division by 365 rounds at the 28th digit)."""

    return abs(a - b) < D("1E-15")


def market(extra=None) -> Market:
    held = {("TTF", day.isoformat()): v(p) for day, p in zip(DAYS, PRICES, strict=True)}
    for i in range(1, 9):
        held[("TTF", (DAYS[-1] + timedelta(days=i)).isoformat())] = v("31.20")
        held[("TTF", (DAYS[0] - timedelta(days=i)).isoformat())] = v("29.80")
    held.update(extra or {})
    return Market(held)


def template(name: str, **figures) -> dict:
    """A desk template with the contract's own figures filled in."""

    terms = tomllib.loads((DESK / f"regas_contract_{name}.toml").read_text(encoding="utf-8"))
    for element in terms.get("element", []):
        if element["key"] in figures and element.get("source") == "contract":
            element["value"] = figures.pop(element["key"])
    for path, value in figures.items():
        node = terms
        *head, last = path.split(".")
        for part in head:
            node = node[part][0] if isinstance(node[part], list) else node[part]
        node[last] = value
    return terms


def case_for(terms: dict, figures: dict[str, str], *, cargo=None, level="0.10", **overrides
             ) -> SlotCase:
    """A case under ``terms``: each declared cost from ``figures`` (as the register or a trader
    would give it), contract figures from the contract, computed costs computed."""

    contract = parse_contract(terms)
    lines = []
    for e in contract.elements:
        if e.figure == "terminal_other":
            continue
        if e.key in figures:
            value = v(figures[e.key])
        elif e.source == "contract":
            value = e.value
        elif e.source == "computed":
            value = (Valued(e.default, InputClass.ASSUMPTION, "desk default")
                     if e.default is not None else Valued(D(0), InputClass.DERIVED, "computed"))
        else:
            value = Valued(None, InputClass.MISSING, f"{e.label}: not held: published by "
                           f"{e.published_by}")
        lines.append(CostLine(e.key, e.label, e.basis, value,
                              origin="computed" if e.source == "computed" else "hand",
                              bearer=e.bearer, desk_share_pct=e.desk_share_pct,
                              pass_through=e.pass_through, when=e.when, free_days=e.free_days,
                              days=e.days, capacity=e.capacity, financing_on=e.financing_on))
    base = {
        "hub": "TTF", "currency": "EUR", "energy_mwh": v(1_000_000), "days": DAYS,
        "weights": (D(1),) * 4,
        "cargo": cargo if cargo is not None else (
            CargoTerms(kind="fixed", fixed_price=v("28.00")) if contract.purchase
            else CargoTerms(kind="none")),
        "cost_lines": tuple(lines), "level": v(level), "rate_pct": v("4.0"),
        "settlement": Settlement(contract),
    }
    base.update(overrides)
    return SlotCase(**base)


COMMON = {"gas_in_kind": "1", "regas_fee": "450000", "entry": "0.50"}


def principal(**changes) -> SlotCase:
    terms = template("principal_des", demurrage="40000")
    return case_for(terms, {**COMMON, "port_dues": "120000"}, level="0.60", **changes)


def agency_fee(**changes) -> SlotCase:
    terms = template("agency_fixed_fee", **{"remuneration.fixed.amount": "0.12",
                                            "bid_limit.minimum": "29.00"})
    return case_for(terms, {**COMMON, "port_dues": "120000", "balancing": "0.03"},
                    level="0.05", **changes)


def agency_share(base="28.50") -> SlotCase:
    terms = template("agency_profit_share", **{"remuneration.share.pct": "20",
                                               "remuneration.share.above_per_mwh": base,
                                               "remuneration.floor": "50000",
                                               "bid_limit.minimum": "29.00"})
    return case_for(terms, {**COMMON, "balancing": "0.03"}, level="0.15")


# ----------------------------------------------------------------------------- templates


def test_principal_des_template_hand_worked():
    case = principal()
    answer = evaluate(case, market())
    core = answer.core
    assert answer.computed and answer.state == "room"
    assert core.gross == D(30_600_000) and core.revenue == D(30_294_000)
    assert dict(core.lines)["financing"] == FINANCING
    assert same(core.margin_before_slot, D("1179500") - FINANCING)
    assert same(core.max_bid, D("1179500") - FINANCING - D(247_500))
    out = serialise(case, answer)
    assert out["max_bid_total"] == "839945.21" and out["max_bid_quoted"] == "0.8399"
    # The waterfall is the desk's account and adds up to the bid.
    rows = {row["key"]: row["total"] for row in out["waterfall"]}
    assert rows["gross"] == "30600000.00" and rows["gas_in_kind"] == "-306000.00"
    assert rows["minimum"] == "-247500.00" and rows["max_bid"] == "839945.21"
    accounts = case.settlement.accounts(case, core, core.max_bid)
    assert same(accounts.total("desk"), D(247_500))  # the minimum the desk keeps
    assert accounts.total("owner") == D(28_000_000)  # the cargo sold to the desk
    # Demurrage is a late-only term: not needed, not charged at the planned date.
    assert "demurrage" not in dict(core.lines)


def test_agency_fixed_fee_template_hand_worked():
    case = agency_fee()
    answer = evaluate(case, market())
    core = answer.core
    assert answer.state == "room"
    assert core.cargo_cost == 0 and core.max_bid == D(60_700)
    assert serialise(case, answer)["max_bid_quoted"] == "0.0607"
    at_bid = case.settlement.accounts(case, core, core.max_bid)
    assert at_bid.total("owner") == D(29_000_000)
    assert at_bid.remuneration == D(118_800)
    # The desk's account does not move with the slot price; the recharge nets to zero.
    assert at_bid.total("desk") == D(89_100)
    assert case.settlement.accounts(case, core, D(0)).total("desk") == D(89_100)
    desk = {e.key: e.amount for e in at_bid.of("desk")}
    assert desk["port_dues"] == -D(120_000) and desk["port_dues:recharge"] == D(120_000)


def test_the_break_even_slot_price_under_a_contract():
    """Principal: the slot price at which the desk nets zero, 1,087,445.21, and the waterfall
    names the price at target margin. Agency with the owner paying the slot: the desk's account
    does not move with the slot price, so there is no break-even slot price (absent, not
    invented), and the figure the contract measures is a contractual limit."""

    case = principal()
    out = serialise(case, evaluate(case, market()))
    assert out["break_even_slot_total"] == "1087445.21"
    assert out["break_even_slot_quoted"] == "1.0874"
    assert out["price_at_target_margin_total"] == "839945.21"
    assert {r["key"]: r["label"] for r in out["waterfall"]}["max_bid"] == (
        "Price at target margin")
    fee = agency_fee()
    out = serialise(fee, evaluate(fee, market()))
    assert out["break_even_slot_total"] is None and out["break_even_slot_quoted"] is None
    assert out["max_bid_total"] == "60700.00"
    assert {r["key"]: r["label"] for r in out["waterfall"]}["max_bid"] == (
        "Slot price limit under the contract")


def test_agency_profit_share_template_hand_worked():
    case = agency_share()
    answer = evaluate(case, market())
    core = answer.core
    assert core.max_bid == D(174_500)
    accounts = case.settlement.accounts(case, core, core.max_bid)
    assert accounts.remuneration == D(125_000)
    assert accounts.total("owner") == D(29_000_000)
    assert accounts.total("desk") == D(125_000) - D(29_700)


def test_profit_share_floor_binds():
    case = agency_share(base="28.95")
    answer = evaluate(case, market())
    assert answer.core.max_bid == D(249_500)
    accounts = case.settlement.accounts(case, answer.core, answer.core.max_bid)
    assert accounts.remuneration == D(50_000)  # 20 % of 100,000 is under the floor


def test_templates_are_starting_points_with_figures_set_by_the_contract():
    terms = template("agency_fixed_fee")  # no fee, no minimum entered
    case = case_for(terms, {**COMMON, "port_dues": "1", "balancing": "0.03"})
    answer = evaluate(case, market())
    assert answer.state == "missing_inputs"
    assert {"contract:fixed_fee_1", "contract:bid_limit_minimum"} <= set(answer.missing)
    for name in sorted((DESK).glob("regas_contract_*.toml")):
        parse_contract(tomllib.loads(name.read_text(encoding="utf-8")))


def test_nothing_refers_to_a_template_by_name():
    """The calculation reads declared terms: a renamed copy of a template gives the same bid."""

    terms = template("principal_des", demurrage="40000")
    renamed = {**terms, "name": "Anything", "role": "something else"}
    a = evaluate(case_for(terms, {**COMMON, "port_dues": "120000"}), market())
    b = evaluate(case_for(renamed, {**COMMON, "port_dues": "120000"}), market())
    assert a.core.max_bid == b.core.max_bid
    import eurogas_quant.lng.regas_contract as contract_module

    source = Path(contract_module.__file__).read_text(encoding="utf-8")
    for word in ("principal_des", "agency_fixed_fee", "agency_profit_share"):
        assert word not in source


# ----------------------------------------------------------------------------- bearers


def test_an_owner_borne_cost_changes_the_owner_net_not_the_desk():
    terms = template("principal_des", demurrage="40000")
    case = case_for(terms, {**COMMON, "port_dues": "120000"})
    owner_terms = template("principal_des", demurrage="40000")
    for element in owner_terms["element"]:
        if element["key"] == "port_dues":
            element["bearer"] = "owner"
    owner_case = case_for(owner_terms, {**COMMON, "port_dues": "120000"})
    base, moved = evaluate(case, market()).core, evaluate(owner_case, market()).core
    slot = D(500_000)
    a = case.settlement.accounts(case, base, slot)
    b = owner_case.settlement.accounts(owner_case, moved, slot)
    assert b.total("desk") - a.total("desk") == D(120_000)
    assert b.total("owner") - a.total("owner") == -D(120_000)
    assert "port_dues" not in {e.key for e in b.of("desk")}
    # Both accounts together are the slot's value whoever carries the cost.
    assert a.total("desk") + a.total("owner") == b.total("desk") + b.total("owner")


def test_a_shared_cost_splits_in_the_stated_proportion():
    terms = template("principal_des", demurrage="40000")
    for element in terms["element"]:
        if element["key"] == "regas_fee":
            element.update(bearer="shared", desk_share_pct=40)
    case = case_for(terms, {**COMMON, "port_dues": "120000"})
    core = evaluate(case, market()).core
    entries = case.settlement.accounts(case, core, D(0)).entries
    regas = {e.party: e.amount for e in entries if e.key == "regas_fee"}
    assert regas == {"desk": -D(180_000), "owner": -D(270_000)}


def test_a_contract_with_no_gas_in_kind_computes_none():
    terms = template("principal_des", demurrage="40000")
    terms["element"] = [e for e in terms["element"] if e["key"] != "gas_in_kind"]
    case = case_for(terms, {"regas_fee": "450000", "entry": "0.50", "port_dues": "120000"})
    core = evaluate(case, market()).core
    assert core.e_out == core.e_unl == D(1_000_000)
    assert core.gross == core.revenue and core.in_kind == ()
    assert not any(e.kind == "in_kind" for e in case.settlement.accounts(case, core, D(0)).entries)


# ----------------------------------------------------------------------------- the limit


def test_a_contract_silent_on_the_limit_gives_no_bid_and_asks():
    terms = template("principal_des", demurrage="40000")
    terms["bid_limit"] = {}
    case = case_for(terms, {**COMMON, "port_dues": "120000"})
    answer = evaluate(case, market())
    assert answer.computed and answer.state == "bid_limit_undefined"
    assert answer.quoted is None and answer.core.max_bid is None
    out = serialise(case, answer)
    assert out["max_bid_total"] is None and out["margin_before_slot"] == "1087445.21"


def test_a_limit_the_slot_price_does_not_move_is_unbound():
    terms = template("agency_fixed_fee", **{"remuneration.fixed.amount": "0.12",
                                            "bid_limit.minimum": "0"})
    terms["bid_limit"]["measured_against"] = "desk"  # the owner pays the slot
    case = case_for(terms, {**COMMON, "port_dues": "1", "balancing": "0.03"})
    assert evaluate(case, market()).state == "bid_limit_unbound"


def test_the_solver_is_exact_on_each_segment():
    def f(x: D) -> D:
        return D(100) - x - D("0.2") * max(D(50) - x, D(0))

    # below 50: 100 - x - 0.2 x (50 - x) = 90 - 0.8 x = 60 gives x = 37.5
    assert solve_decreasing(f, D(60), [D(50)]) == D("37.5")
    assert solve_decreasing(f, D(20), [D(50)]) == D(80)
    assert solve_decreasing(lambda x: D(5), D(1), []) is None


# ----------------------------------------------------------------------------- price terms


def test_henry_hub_formula_with_units_and_currency_stated():
    """120 % of Henry Hub + 4.50 USD/MMBtu, HH January 3.00 USD/MMBtu, 0.92 EUR per USD:

        (1.2 x 3.00 + 4.50) USD/MMBtu = 8.10 USD/MMBtu
        x 3.412141633 MMBtu/MWh       = 27.63835 USD/MWh
        x 0.92 EUR/USD                = 25.4273 EUR/MWh
    """

    hh_per_mwh = D("3.00") * MMBTU_PER_MWH
    cargo = CargoTerms(kind="formula", index_hub="HH", pricing="month", pricing_month="2027-01",
                       slope=v("1.2"), constant=v("4.50"), constant_unit="MMBtu")
    case = principal(cargo=cargo, index_fx=v("0.92"), index_currency="USD")
    answer = evaluate(case, market({("HH", "2027-01"): v(hh_per_mwh)}))
    core = answer.core
    assert core.cargo_price == D("8.10") * MMBTU_PER_MWH * D("0.92")
    assert core.cargo_cost == D(1_000_000) * D("8.10") * MMBTU_PER_MWH * D("0.92")
    stated = describe_price(case, core)
    assert stated["stated"] == "1.2 x HH + 4.50 USD/MMBtu"
    assert stated["factor"] == "x 3.412142 MMBtu/MWh"
    assert stated["rate"] == D("0.92")
    assert stated["per_mwh"].quantize(D("0.0001")) == D("27.6383")
    assert core.cargo_price.quantize(D("0.0001")) == D("25.4273")
    # The formula is short HH in the month: a hedge leg the desk would buy back.
    assert any(leg.hub == "HH" and leg.side == "buy" for leg in core.hedges)


def test_both_tools_price_a_cargo_through_one_conversion():
    from eurogas_nexus.application.lng_cargo_netback import des_per_mwh

    per_mwh, currency, how = des_per_mwh(
        {"des_pricing_mode": "index", "des_benchmark": "TTF", "des_slope": "1.1",
         "des_premium": "0.40", "des_price_unit": "per_mmbtu", "des_currency": "EUR"},
        benchmark_price_per_mwh=D("30"), benchmark_currency="EUR",
        benchmark_in_des_ccy_per_mwh=D("30"))
    assert per_mwh == float(formula_per_mwh(D("1.1"), D("30"), D("0.40"), "MMBtu"))
    assert price_per_mwh(D("70"), "GBp/th")[0] == price_per_mwh(D("70"), "p_th")[0]


@pytest.mark.parametrize("unit", ["USD/GJ", "EUR/th", "per_gj", "USD/bbl", ""])
def test_a_price_unit_the_authority_does_not_know_is_refused(unit):
    """Never read as per MWh: USD/GJ used to come back unchanged, as if it were USD/MWh."""

    from eurogas_quant.market.units import UnitConversionError

    with pytest.raises(UnitConversionError):
        price_per_mwh(D("3.00"), unit)


def test_the_conversion_uses_the_unit_authority_factors():
    from eurogas_quant.market.units import price_per_mwh_factor

    assert price_per_mwh(D("3.00"), "USD/MMBtu")[0] == D("3.00") * price_per_mwh_factor(
        "USD/MMBtu")[1]
    assert price_per_mwh(D("3.00"), "MMBtu")[0] == D("3.00") * MMBTU_PER_MWH
    assert price_per_mwh(D("70"), "GBp/th")[0] == D("70") * price_per_mwh_factor("GBp/th")[1]
    assert price_per_mwh(D("30.6"), "EUR/MWh") == (D("30.6"), "")


# ----------------------------------------------------------------------------- one model


def test_the_cargo_study_and_a_principal_case_give_one_margin():
    """The cargo study's DES netback and a principal contract with the same inputs agree.

    Same cargo (DES at 1.1 x TTF January + 0.50 EUR/MWh), same terminal (gas in kind 1 %, entry
    0.50 EUR/MWh sent out, regas 450,000, a 120,000 discharge-port cost), same hub price on every
    send-out day: the study's margin x energy delivered is the case's value before the slot.
    """

    q_mmbtu = D(1_000_000) * MMBTU_PER_MWH
    des = formula_per_mwh(D("1.1"), D("30.00"), D("0.50"))
    offer = CargoOffer(cargo_id="c", label="c", term="DES", q_load_mmbtu=v(q_mmbtu),
                       des_price=v(des), des_currency="EUR")
    option = TerminalOption(
        terminal_id="t", name="t", hub="TTF", currency="EUR", arrival_month="2027-01",
        hub_price=v("30.60"), entry=v("0.50"), gas_in_kind_pct=v("1"),
        regas_total=v("450000"),
        other_items=(OtherCost("port", "Discharge port", D(120_000)),))
    study = evaluate_cargo(offer, [option]).terminals[0]

    terms = template("principal_des", demurrage="40000")
    terms["element"] = [e for e in terms["element"]
                        if e["key"] not in ("hedging", "financing", "demurrage")]
    terms["bid_limit"] = {"measured_against": "desk", "minimum": "0"}
    flat = Market({**{("TTF", d.isoformat()): v("30.60") for d in DAYS},
                   ("TTF", "2027-01"): v("30.00")})
    cargo = CargoTerms(kind="formula", index_hub="TTF", pricing="month", pricing_month="2027-01",
                       slope=v("1.1"), constant=v("0.50"))
    case = case_for(terms, {**COMMON, "port_dues": "120000"}, cargo=cargo,
                    energy_mwh=v(q_mmbtu / MMBTU_PER_MWH))
    core = evaluate(case, flat).core
    assert same(core.margin_before_slot, study.margin_total)
    assert same(core.max_bid, study.margin_total)
    assert core.cargo_price == des


def test_financing_on_the_hub_value_is_the_cargo_study_carry():
    terms = template("principal_des", demurrage="40000")
    for element in terms["element"]:
        if element["key"] == "financing":
            element["financing_on"] = "hub_value"
    case = case_for(terms, {**COMMON, "port_dues": "120000"})
    core = evaluate(case, market()).core
    # sent out x hub price x rate x days / 365, as the study's financing carry.
    expected = D(30_294_000) * D("4.0") / 100 * D(30) / D(365)
    assert dict(core.lines)["financing"].quantize(D("0.0001")) == expected.quantize(D("0.0001"))


# ----------------------------------------------------------------------------- timing


def test_early_and_late_arrival_use_only_declared_terms():
    case = principal()
    m = market()
    planned = evaluate(case, m).core
    rows = {row["offset"]: row for row in timing(case, m, range(-1, 2),
                                                  slot_cost=planned.max_bid)}
    # One day late: the days move to 11-14 Jan (31.20 on the 14th): revenue + 297,000;
    # financing one more day (- 3,068.49); demurrage 40,000 (late only, the desk's).
    late = rows[1]["max_bid"] - planned.max_bid
    assert same(late, D(297_000) - D(28_000_000) * D("0.04") / D(365) - D(40_000))
    # One day early: 9-12 Jan (29.80 on the 9th): revenue - 346,500 (247,500 x 1.40);
    # financing one day less; no demurrage.
    early = rows[-1]["max_bid"] - planned.max_bid
    assert same(early, -D(346_500) + D(28_000_000) * D("0.04") / D(365))
    assert rows[0]["desk"] == planned.max_bid - planned.max_bid + D(247_500)
    # Without a demurrage rate the planned answer stands; the late row says it is not held.
    terms = template("principal_des")
    silent = case_for(terms, {**COMMON, "port_dues": "120000"})
    assert evaluate(silent, m).computed
    assert timing(silent, m, [1], slot_cost=D(0))[0]["computed"] is False
    assert evaluate(replace(silent, delay_days=1), m).missing == ("cost:demurrage",)


# ----------------------------------------------------------------------------- FX


def _usd_case(days=20) -> SlotCase:
    first = date(2027, 2, 1)
    span = tuple(first + timedelta(days=i) for i in range(days))
    terms = template("principal_des", demurrage="40000")
    return case_for(terms, {**COMMON, "port_dues": "120000"},
                    cargo=CargoTerms(kind="fixed", fixed_price=v("9.00"),
                                     price_unit="USD/MMBtu"),
                    days=span, weights=(D(1),) * days, energy_mwh=v(2_000_000),
                    cargo_fx=v("0.92")), span


def test_fx_exposure_over_twenty_days_is_open_unless_a_hedge_is_recorded():
    case, span = _usd_case()
    m = Market({("TTF", day.isoformat()): v("30.00") for day in span})
    core = evaluate(case, m).core
    payment = D(2_000_000) * D("9.00") * MMBTU_PER_MWH
    open_fx = fx_schedule(case, core, [])
    assert open_fx["currency"] == "USD" and open_fx["payment"] == payment
    assert len(open_fx["days"]) == 20
    assert all(row["amount"] == payment / 20 for row in open_fx["days"])
    assert open_fx["covered"] == 0 and open_fx["open"] == payment
    assert open_fx["per_one_pct"] == payment * D("0.92") / 100
    assert open_fx["statement"].startswith("Open: the desk carries this exchange risk")
    # A recorded hedge of 20,000,000 USD at 0.90 covers that much, pro rata by day.
    covered = fx_schedule(case, core, [FxHedge(D(20_000_000), D("0.90"), "hand", "fwd-1")])
    assert covered["covered"] == D(20_000_000)
    assert covered["open"] == payment - D(20_000_000)
    assert covered["covered_value_at_hedge_rates"] == D(18_000_000)
    assert all(row["covered"] == D(1_000_000) for row in covered["days"])
    assert covered["per_one_pct"] == (payment - D(20_000_000)) * D("0.92") / 100
    assert "Partly covered" in covered["statement"]
    # Exposure is shown, never hedged: a case in EUR has none; the desk keeps the risk named.
    assert any(item["key"] == "fx" for item in risks(case.settlement.contract, case))


# ----------------------------------------------------------------------------- inputs


def test_profile_validation_against_the_slot_and_terminal_limits():
    assert profile_errors([D(250_000)] * 4, D(1_000_000)) == []
    assert "add up to 990000" in profile_errors([D(250_000)] * 3 + [D(240_000)],
                                               D(1_000_000))[0]
    errors = profile_errors([D(400_000), D(200_000), D(200_000), D(200_000)], D(1_000_000),
                            minimum=D(210_000), maximum=D(350_000))
    assert len(errors) == 4


def test_a_contract_that_cannot_be_used_says_what_to_change():
    with pytest.raises(ContractError, match="measure"):
        parse_contract({"element": [{"key": "x", "measure": "per_week", "source": "hand"}]})
    with pytest.raises(ContractError, match="recharged at cost"):
        parse_contract({"element": [{"key": "x", "measure": "per_cargo", "source": "hand",
                                     "bearer": "desk", "pass_through": True}]})
    with pytest.raises(ContractError, match="unknown term"):
        parse_contract({"hedge_automatically": True})


# ----------------------------------------------------------------------------- review fixes


def _hand(key: str, measure: str = "per_cargo", **fields) -> dict:
    return {"key": key, "measure": measure, "source": "hand", **fields}


@pytest.mark.parametrize(("terms", "said"), [
    ({"element": [_hand("x")], "remuneration": {"fixed": [{"amount": "1"}], "floor": "500",
                                                 "cap": "100"}}, "below the floor"),
    ({"element": [_hand("x", when="late", free_days="-1")]}, "whole number of days"),
    ({"element": [_hand("x", when="late", free_days="1.5")]}, "whole number of days"),
    ({"element": [_hand("x", "per_day", days="400")]}, "whole number of days"),
    ({"element": [_hand("x")], "bid_limit": {"measured_against": "owner", "minimum": "-1"}},
     "not below zero"),
    ({"element": [_hand("x")], "remuneration": {"fixed": [{"amount": "1"}], "floor": "-5"}},
     "not below zero"),
    ({"element": [_hand("k" * 41)]}, "at most 40 characters"),
    ({"element": [_hand(f"x{i}") for i in range(41)]}, "at most 40 cost elements"),
    ({"element": [_hand("x")], "remuneration": {"fixed": [{"amount": "1"}] * 9}},
     "at most 8 fixed fees"),
    ({"element": [_hand("x")], "notes": ["n"] * 21}, "at most 20"),
    ({"element": [_hand("x")], "remuneration": {"fixed": [{"amount": "1", "basis": "per_period",
                                                           "period_days": "0"}]}},
     "whole number of days, 1"),
    ({"element": [_hand("x")], "remuneration": {"share": {"pct": "1E-30"}, "floor": "50000"}},
     "profit share"),
    ({"element": [_hand("x")], "remuneration": {"share": {"pct": "101"}}}, "profit share"),
    ({"element": [_hand("x")], "bid_limit": {"measured_against": "desk", "limit": "1"}},
     "unknown field"),
    ({"element": [{"key": "fuel", "measure": "percent_in_kind", "source": "contract",
                   "value": "100"}]}, "under 100"),
    ({"element": [{"key": "fuel", "measure": "percent_in_kind", "source": "contract",
                   "value": "60"},
                  {"key": "boil_off", "measure": "percent_in_kind", "source": "contract",
                   "value": "40"}]}, "under 100"),
])
def test_a_contract_out_of_bounds_is_refused_with_what_to_change(terms, said):
    with pytest.raises(ContractError, match=said):
        parse_contract(terms)


def test_gas_in_kind_of_a_hundred_percent_or_more_is_not_a_case():
    """Nothing would be sent out: every per-MWh figure would divide by zero (a server error)."""

    from eurogas_quant.lng.regas_auction import RegasAuctionError

    terms = template("principal_des", demurrage="40000")
    terms["element"].append({"key": "boil_off", "label": "Boil-off", "measure": "percent_in_kind",
                             "source": "hand", "bearer": "desk"})
    with pytest.raises(RegasAuctionError, match="under 100 %"):
        case_for(terms, {**COMMON, "gas_in_kind": "60", "boil_off": "40", "port_dues": "1"})


def _share_without_floor(pct: str, minimum: str) -> SlotCase:
    terms = template("agency_profit_share", **{"remuneration.share.pct": pct,
                                               "remuneration.share.above_per_mwh": "28.50",
                                               "bid_limit.minimum": minimum})
    terms["remuneration"].pop("floor", None)
    return case_for(terms, {**COMMON, "balancing": "0.03"}, level="0.15")


def test_a_limit_flat_at_the_minimum_is_its_highest_slot_price():
    """A 100 % share above 28.50 leaves the owner exactly 28.50 x E for any slot price up to
    799,500 (the profit reaches zero there): the owner still nets the minimum at 799,500, so
    that is the limit (the left end of the flat piece, 799,499, was given before)."""

    case = _share_without_floor("100", "28.50")
    answer = evaluate(case, market())
    assert answer.core.max_bid == D(799_500)
    accounts = case.settlement.accounts(case, answer.core, D(799_500))
    assert accounts.total("owner") == D(28_500_000)


def test_a_minimum_no_slot_price_reaches_is_a_stop_not_an_open_question():
    """The desk earns 0.12 EUR/MWh sent out less 0.03 balancing = 89,100 whatever the slot
    costs (the owner pays it). A desk minimum of 100,000 is out of reach: stop. A minimum of
    50,000 is always kept: the slot price sets no limit."""

    def desk_fee(minimum: str) -> SlotCase:
        terms = template("agency_fixed_fee", **{"remuneration.fixed.amount": "0.12",
                                                "bid_limit.minimum": minimum})
        terms["bid_limit"].update(measured_against="desk", basis="total")
        return case_for(terms, {**COMMON, "port_dues": "1", "balancing": "0.03"})

    stop = evaluate(desk_fee("100000"), market())
    assert stop.computed and stop.state == "stop"
    assert stop.core.max_bid is None and stop.core.limit_reason == "minimum_unreachable"
    assert serialise(desk_fee("100000"), stop)["limit_reason"] == "minimum_unreachable"
    kept = evaluate(desk_fee("50000"), market())
    assert kept.state == "bid_limit_unbound" and kept.core.limit_reason == "no_limit"


def test_the_solver_names_why_there_is_no_number():
    from eurogas_quant.lng.regas_contract import NO_LIMIT, UNREACHABLE, solve_limit

    assert solve_limit(lambda x: D(5), D(1), []) == (None, NO_LIMIT)
    assert solve_limit(lambda x: D(5), D(9), []) == (None, UNREACHABLE)
    assert solve_limit(lambda x: D(5), D(5), []) == (None, NO_LIMIT)
    # Flat at the target up to 10, falling after: the highest slot price is 10.
    assert solve_limit(lambda x: D(5) - max(x - 10, D(0)), D(5), [D(10)]) == (D(10), "")
    # A breakpoint far beyond the context's precision does not break the arithmetic.
    far = D("5E+36")
    assert solve_limit(lambda x: D(100) - min(x, far) * D("1E-34"), D(99), [far])[0] == D(10**34)


def test_a_late_or_early_ship_moving_send_out_outside_the_slot_says_so():
    from eurogas_quant.lng.regas_contract import outside_window, window_statement

    case = principal()
    assert outside_window(case, 0) == ()
    assert outside_window(case, 1) == (date(2027, 1, 14),)
    assert outside_window(case, -2) == (date(2027, 1, 8), date(2027, 1, 9))
    assert window_statement(case, 0) == ""
    said = window_statement(case, 2)
    assert "2 days late" in said and "2 send-out days past the slot's last day (2027-01-13)" \
        in said and "must agree" in said
    rows = {row["offset"]: row for row in timing(case, market(), range(-1, 2), slot_cost=D(0))}
    assert [rows[k]["outside_window_days"] for k in (-1, 0, 1)] == [1, 0, 1]
