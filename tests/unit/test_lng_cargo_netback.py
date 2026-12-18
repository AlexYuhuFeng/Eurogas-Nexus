"""The desk's reading of a cargo study: cost stack, verdict, reasons, two-sided sensitivity, DES
units and currency (``application/lng_cargo_netback.py``)."""

from __future__ import annotations

from decimal import Decimal as D

import pytest

from eurogas_nexus.application import lng_cargo_netback as desk
from eurogas_quant.lng.cargo_economics import (
    MMBTU_PER_MWH,
    CargoOffer,
    OtherCost,
    TerminalOption,
    Valued,
    evaluate_cargo,
)
from eurogas_quant.lng.voyage import Voyage
from eurogas_quant.valuation.quality import InputClass

A = InputClass.ASSUMPTION
S = InputClass.SOURCED
Q = D(3_600_000)


def _des(price="100", currency="EUR") -> CargoOffer:
    return CargoOffer(
        cargo_id="c1",
        label="c1",
        term="DES",
        q_load_mmbtu=Valued(Q, A, "entered"),
        des_price=Valued(D(price), A, "entered: DES price"),
        des_currency=currency,
    )


def _fob() -> CargoOffer:
    return CargoOffer(
        cargo_id="f1",
        label="f1",
        term="FOB",
        q_load_mmbtu=Valued(Q, A),
        hh=Valued(D("3.50"), S, "EIA"),
        slope=Valued(D("1.15"), A),
        fee=Valued(D("2.50"), A),
        voyage=Voyage(distance_nm=D(4_900)),
        hire_per_day=Valued(D(45_000), A),
        boil_off_pct_per_day=Valued(D("0.10"), A),
        ballast_fuel_mmbtu_per_day=Valued(D(2_000), A),
        port_load=Valued(D(150_000), A),
        port_discharge=Valued(D(150_000), A),
        insurance_pct=Valued(D("0.05"), A),
        canal=Valued(D(0), InputClass.DERIVED),
    )


def _option(tid, hub_price, regas_per_mwh, *, q_mwh, currency="EUR", gik="0.5", **kw):
    return TerminalOption(
        terminal_id=tid,
        name=tid.title(),
        hub="PEG",
        currency=currency,
        arrival_month="2027-01",
        hub_price=Valued(D(hub_price), InputClass.SIMULATED, "PEG 2027-01 mid (Demo)"),
        entry=Valued(D(0), A, "entry capacity not held: excluded"),
        gas_in_kind_pct=Valued(D(gik), S, "published"),
        regas_total=Valued(D(regas_per_mwh) * q_mwh, S, "published"),
        regas_basis="published_final",
        fx_usd_per_unit=Valued(D("1.09"), S, "ECB"),
        **kw,
    )


Q_MWH = Q / MMBTU_PER_MWH


def _stacks(result, offer, options, excluded=()):
    by_id = {o.terminal_id: o for o in options}
    return {
        row.terminal_id: desk.cost_stack(
            result,
            offer,
            by_id[row.terminal_id],
            row,
            {"excluded": list(excluded), "versions": {}},
        )
        for row in result.terminals
    }


def test_every_terminal_below_the_des_price_names_the_least_bad_and_its_breakeven():
    offer = _des("100")
    options = [
        _option("fos", "43.19", "0.888", q_mwh=Q_MWH, gik="0.1"),
        _option("montoir", "43.19", "0.800", q_mwh=Q_MWH, gik="0.5"),
        _option("brunsbuttel", "43.54", "13.16", q_mwh=Q_MWH, gik="0.9"),
    ]
    result = evaluate_cargo(offer, options)
    stacks = _stacks(result, offer, options, excluded=["entry"])
    verdict = desk.verdict(result, offer, stacks, "EUR", False)
    assert verdict["state"] == "all_negative"
    best = result.terminals[0]
    assert verdict["best_terminal_id"] == best.terminal_id == "fos"
    assert verdict["margin_total"] == pytest.approx(float(best.margin_per_mwh * Q_MWH), abs=0.05)
    # Break-even DES = the best netback: the price at which the cargo nets zero.
    assert verdict["breakeven"]["value"] == pytest.approx(float(best.netback_per_mwh), abs=1e-4)
    assert verdict["partial"] and verdict["partial"][0]["excluded"] == ["entry"]
    why = desk.reasons(result, stacks)
    assert why["fos"]["kind"] == "best"
    assert why["brunsbuttel"]["kind"] == "behind" and why["brunsbuttel"]["driver"] == "regas"
    assert why["montoir"]["driver"] == "gas_in_kind"


def test_the_cost_stack_adds_up_to_netback_cost_and_net_value():
    offer = _fob()
    carbon = OtherCost("carbon_voyage", "EU ETS on the voyage", D(130_000), A, "desk")
    options = [_option("fos", "43.19", "0.888", q_mwh=Q_MWH, other_items=(carbon,))]
    result = evaluate_cargo(offer, options)
    row = result.terminals[0]
    stack = _stacks(result, offer, options)["fos"]
    value = {item["key"]: item["per_mwh"] for item in stack["value"]}
    cost = {item["key"]: item["per_mwh"] for item in stack["cost"]}
    assert sum(v for k, v in value.items() if k != "netback") == pytest.approx(
        value["netback"], abs=5e-4
    )
    assert sum(v for k, v in cost.items() if k != "cost") == pytest.approx(cost["cost"], abs=5e-4)
    assert set(cost) >= {"fob", "boil_off", "hire", "ballast_fuel", "ports", "canal", "insurance"}
    assert stack["net"]["per_mwh"] == pytest.approx(float(row.margin_per_mwh), abs=1e-4)
    assert value["carbon_voyage"] == pytest.approx(float(-D(130_000) / result.q_del_mwh), abs=1e-4)
    assert stack["fx"]["pair"] == "USD/EUR"


def test_a_gbp_des_price_at_a_eur_hub_is_converted_not_left_out():
    offer = _des("34.12", currency="GBP")
    plain = _option("fos", "43.19", "0.888", q_mwh=Q_MWH)
    assert evaluate_cargo(offer, [plain]).terminals[0].reason == "currency_mismatch"
    converted = _option(
        "fos", "43.19", "0.888", q_mwh=Q_MWH, des_fx=Valued(D("1.17"), S, "GBP/EUR via USD")
    )
    row = evaluate_cargo(offer, [converted]).terminals[0]
    assert row.reason is None
    assert row.cost_per_mwh == D("34.12") * D("1.17")


def test_des_price_units_convert_to_per_mwh():
    per_mmbtu, currency, how = desk.des_per_mwh(
        {"des_price": 10, "des_price_unit": "per_mmbtu", "des_currency": "USD"}
    )
    assert currency == "USD" and per_mmbtu == pytest.approx(34.1214, abs=1e-3)
    assert how["factor"].startswith("x 3.412")
    pence, currency, how = desk.des_per_mwh({"des_price": 100, "des_price_unit": "p_th"})
    # 100 p/th = 1 GBP/th x 34.1214 th/MWh.
    assert currency == "GBP" and pence == pytest.approx(34.1214, abs=1e-3)
    flat, currency, how = desk.des_per_mwh({"des_price": 100})
    assert (flat, currency, how["unit"]) == (100.0, "EUR", "per_mwh")


def test_units_show_the_cargo_in_mmbtu_mwh_and_therm():
    result = evaluate_cargo(_des(), [])
    units = desk.units(result, None)
    assert units["loaded"] == {"mmbtu": 3_600_000.0, "mwh": 1_055_055.85, "therm": 36_000_000.0}
    assert units["mwh_per_mmbtu"] == pytest.approx(0.293071, abs=1e-6)


def test_sensitivity_moves_each_input_both_ways_and_flags_a_change_of_best():
    offer = _fob()
    options = [
        _option("fos", "43.19", "0.888", q_mwh=Q_MWH),
        _option("near", "43.10", "0.85", q_mwh=Q_MWH),
    ]
    base = evaluate_cargo(offer, options)
    rows = {
        row["key"]: row
        for row in desk.sensitivity(offer, options, base, reporting=None, eua_eur_t=None)
    }
    assert {"hub", "hire", "boil_off", "hh", "fx"} <= set(rows)
    assert (
        rows["hire"]["down"]["margin_change_per_mwh"]
        > 0
        > rows["hire"]["up"]["margin_change_per_mwh"]
    )
    assert rows["boil_off"]["up"]["margin_change_per_mwh"] < 0
    assert rows["hire"]["margin_change_per_mwh"] == rows["hire"]["up"]["margin_change_per_mwh"]
    assert "des" not in rows and "eua" not in rows
    des_rows = desk.sensitivity(
        _des(), options, evaluate_cargo(_des(), options), reporting=None, eua_eur_t=None
    )
    assert {row["key"] for row in des_rows} == {"hub", "des"}


class _StubReader:
    """Minimal valuation snapshot reader stub for application-level DES and entry tests."""

    demo_desk = False
    fx_method = "forward"
    assumption_version = None

    def __init__(
        self,
        prices: dict[str, tuple[D, InputClass, str, str]],
        fx_usd: dict[str, D],
    ):
        self._prices = prices
        self._fx_usd = fx_usd

    def price(self, hub: str, period):
        from eurogas_nexus.domain.valuation.snapshot import InputKind, SnapshotInput
        from eurogas_nexus.domain.valuation.snapshot import missing as snap_missing

        hit = self._prices.get(hub.upper())
        if hit is None:
            return snap_missing(
                f"price:{hub}:{period.label}", InputKind.PRICE, f"{hub} {period.label}"
            )
        val, klass, unit, ref = hit
        return SnapshotInput(
            key=f"price:{hub}:{period.label}",
            kind=InputKind.PRICE,
            input_class=klass,
            value=val,
            unit=unit,
            currency="GBP" if hub.upper() == "NBP" else ("USD" if hub.upper() == "HH" else "EUR"),
            source_ref=ref,
            label=ref,
        )

    def fx(self, base: str, quote: str, period):
        from eurogas_nexus.domain.valuation.snapshot import InputKind, SnapshotInput
        from eurogas_nexus.domain.valuation.snapshot import missing as snap_missing

        if base == quote:
            rate = D(1)
        elif quote == "USD" and base in self._fx_usd:
            rate = self._fx_usd[base]
        elif base == "USD" and quote in self._fx_usd:
            rate = D(1) / self._fx_usd[quote]
        else:
            return snap_missing(f"fx:{base}/{quote}", InputKind.FX, f"FX {base}/{quote}")
        return SnapshotInput(
            key=f"fx:{base}/{quote}:{period.label}",
            kind=InputKind.FX,
            input_class=InputClass.DERIVED,
            value=rate,
            unit=f"{quote}/{base}",
            source_ref=f"CIP {base}/{quote}",
            label=f"CIP {base}/{quote}",
        )

    def assumption(self, key: str):
        from eurogas_nexus.domain.valuation.snapshot import InputKind
        from eurogas_nexus.domain.valuation.snapshot import missing as snap_missing

        return snap_missing(key, InputKind.ASSUMPTION, key)


def test_index_linked_des_pricing_same_currency_cross_currency_and_p_th():
    from eurogas_nexus.application import lng_cargo_economics as app_cargo

    reader = _StubReader(
        prices={
            "TTF": (D("42.50"), InputClass.SOURCED, "EUR/MWh", "ICE TTF Jan-27"),
            "NBP": (D("36.00"), InputClass.SOURCED, "GBP/MWh", "ICE NBP Jan-27"),
        },
        fx_usd={"EUR": D("1.10"), "GBP": D("1.25")},
    )

    # 1. Same-currency: TTF - 0.35 EUR/MWh
    cargo_ttf = {
        "cargo_id": "des-ttf",
        "term": "DES",
        "q_load_mmbtu": 3_600_000,
        "des_pricing_mode": "index",
        "des_benchmark": "TTF",
        "des_premium": -0.35,
        "des_price_unit": "per_mwh",
        "des_currency": "EUR",
    }
    offer_ttf = app_cargo._offer(None, reader, cargo_ttf, "2027-01", arrival_month="2027-01")
    _, _, how_ttf = app_cargo._resolve_des_offer(reader, cargo_ttf, "2027-01")
    assert offer_ttf.des_price.held
    assert offer_ttf.des_currency == "EUR"
    assert offer_ttf.des_price.value == pytest.approx(D("42.15"), abs=D("1e-6"))
    assert "TTF 2027-01 (42.50 EUR/MWh) - 0.35 EUR/MWh" == offer_ttf.des_price.source
    result_ttf = evaluate_cargo(offer_ttf, [])
    units_ttf = desk.units(result_ttf, how_ttf)
    assert units_ttf["des"]["mode"] == "index"
    assert units_ttf["des"]["benchmark"] == "TTF"
    assert units_ttf["des"]["benchmark_price"] == pytest.approx(42.50)
    assert units_ttf["des"]["per_mwh"] == pytest.approx(42.15)

    # 2. Cross-currency: TTF - 0.40 USD/MMBtu
    cargo_usd = {
        "cargo_id": "des-usd",
        "term": "DES",
        "q_load_mmbtu": 3_600_000,
        "des_pricing_mode": "index",
        "des_benchmark": "TTF",
        "des_premium": -0.40,
        "des_price_unit": "per_mmbtu",
        "des_currency": "USD",
    }
    offer_usd = app_cargo._offer(None, reader, cargo_usd, "2027-01", arrival_month="2027-01")
    _, _, how_usd = app_cargo._resolve_des_offer(reader, cargo_usd, "2027-01")
    expected_usd = D("42.50") * D("1.10") - D("0.40") * MMBTU_PER_MWH
    assert offer_usd.des_price.held
    assert offer_usd.des_currency == "USD"
    assert offer_usd.des_price.value == pytest.approx(expected_usd, abs=D("1e-6"))
    assert "TTF 2027-01 (42.50 EUR/MWh) - 0.4 USD/MMBtu" == offer_usd.des_price.source
    assert how_usd["mode"] == "index"
    assert how_usd["benchmark_currency"] == "EUR"
    assert how_usd["currency"] == "USD"

    # 3. NBP - 1.50 p/th (currency forced to GBP, 1.50 p/th -> GBP/MWh via MMBTU_PER_MWH * 10 / 100)
    cargo_nbp = {
        "cargo_id": "des-nbp",
        "term": "DES",
        "q_load_mmbtu": 3_600_000,
        "des_pricing_mode": "index",
        "des_benchmark": "NBP",
        "des_premium": -1.50,
        "des_price_unit": "p_th",
        "des_currency": "EUR",  # overridden by p_th -> GBP
    }
    offer_nbp = app_cargo._offer(None, reader, cargo_nbp, "2027-01", arrival_month="2027-01")
    _, _, how_nbp = app_cargo._resolve_des_offer(reader, cargo_nbp, "2027-01")
    expected_gbp = D("36.00") - D("1.50") * MMBTU_PER_MWH * D(10) / D(100)
    assert offer_nbp.des_price.held
    assert offer_nbp.des_currency == "GBP"
    assert offer_nbp.des_price.value == pytest.approx(expected_gbp, abs=D("1e-6"))
    assert "NBP 2027-01 (36.00 GBP/MWh) - 1.5 p/th" == offer_nbp.des_price.source
    assert how_nbp["mode"] == "index"
    assert how_nbp["unit"] == "p_th"
    assert how_nbp["currency"] == "GBP"


def test_index_linked_des_with_missing_benchmark_blocks_cleanly():
    from eurogas_nexus.application import lng_cargo_economics as app_cargo

    reader = _StubReader(prices={}, fx_usd={"EUR": D("1.10")})
    cargo = {
        "cargo_id": "des-missing-bench",
        "term": "DES",
        "q_load_mmbtu": 3_600_000,
        "des_pricing_mode": "index",
        "des_benchmark": "TTF",
        "des_premium": -0.35,
        "des_price_unit": "per_mwh",
        "des_currency": "EUR",
    }
    offer = app_cargo._offer(None, reader, cargo, "2027-01", arrival_month="2027-01")
    assert not offer.des_price.held
    assert offer.des_price.input_class == InputClass.MISSING
    assert "DES benchmark TTF" in offer.des_price.source
    evaluated = evaluate_cargo(offer, [])
    assert evaluated.blocked == "no_des_price"


def test_entsog_tso_entry_tariff_autofetch_conversions_simulator_filter_and_excluded():
    from datetime import UTC, date, datetime

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    import eurogas_nexus.db.models  # noqa: F401
    from eurogas_nexus.application import lng_cargo_economics as app_cargo
    from eurogas_nexus.db.base import Base
    from eurogas_nexus.db.models import TsoTariffRecord

    # Unit conversion checks: EUR/(kWh/h)/y, EUR/(kWh/h)/m (Jan=31d), EUR/(kWh/d)/d
    jan_1 = date(2027, 1, 1)
    assert app_cargo._convert_tso_tariff_to_per_mwh(
        8.76, "EUR/(kWh/h)/y", arrival_day=jan_1, currency="EUR"
    ) == pytest.approx(D("1.0"), abs=D("1e-9"))
    assert app_cargo._convert_tso_tariff_to_per_mwh(
        0.744, "EUR/(kWh/h)/m", arrival_day=jan_1, currency="EUR"
    ) == pytest.approx(D("1.0"), abs=D("1e-9"))  # 0.744 * 1000 / (31 * 24)
    assert app_cargo._convert_tso_tariff_to_per_mwh(
        0.0005, "EUR/(kWh/d)/d", arrival_day=jan_1, currency="EUR"
    ) == pytest.approx(D("0.5"), abs=D("1e-9"))

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    def _row(
        tariff_id: str,
        point_id: str,
        point_name: str,
        tso: str,
        value: float,
        unit: str,
        status: str,
        product: str = "MONTHLY",
    ):
        return TsoTariffRecord(
            tariff_id=tariff_id,
            document_id="entsog-test-doc",
            country="DE",
            tso=tso,
            market_area="THE",
            gas_year="2026/27",
            point_id=point_id,
            source_point_name=point_name,
            direction="ENTRY",
            capacity_product=product,
            firmness="FIRM",
            tariff_value=value,
            currency="EUR",
            unit=unit,
            effective_from=datetime(2026, 10, 1, tzinfo=UTC),
            effective_to=datetime(2027, 9, 30, tzinfo=UTC),
            tariff_status=status,
            source_table="ENTSOG TP tariffsfulls",
            source_page=None,
            source_refs=[],
            manual_review_required=status != "FINAL",
            created_at_utc=datetime(2026, 11, 20, tzinfo=UTC),
        )

    with Session(engine) as session:
        # Wilhelmshaven (LNG-00083) gets a FINAL row; Brunsbüttel (LNG-00060) gets
        # SIMULATOR_ONLY so it must be ignored and stay honestly excluded.
        session.add_all(
            [
                _row(
                    "entsog-whv-final",
                    "LNG-00083",
                    "Wilhelmshaven LNG",
                    "Open Grid Europe",
                    4.38,
                    "EUR/(kWh/h)/y",
                    "FINAL",
                    "ANNUAL",
                ),
                _row(
                    "entsog-bruns-sim",
                    "LNG-00060",
                    "Brunsbüttel LNG",
                    "Gasunie Deutschland",
                    9.99,
                    "EUR/(kWh/h)/y",
                    "SIMULATOR_ONLY",
                    "ANNUAL",
                ),
            ]
        )
        session.flush()

        reader = _StubReader(
            prices={"THE": (D("40.00"), InputClass.SOURCED, "EUR/MWh", "THE Jan-27")},
            fx_usd={"EUR": D("1.10")},
        )
        terms = {t.terminal_id: t for t in app_cargo._terminals(session, [], study=True)}
        whv_term = terms["wilhelmshaven:fsru-1"]
        bruns_term = terms["brunsbuttel"]
        assert whv_term.published is not None

        opt_whv, meta_whv = app_cargo._option(
            session,
            reader,
            whv_term,
            request={"arrival_month": "2027-01", "product": "spot"},
            q_del_mwh=1_000_000.0,
        )
        assert opt_whv.entry.held
        assert opt_whv.entry.input_class == InputClass.SOURCED
        assert opt_whv.entry.value == pytest.approx(D("0.5"), abs=D("1e-9"))
        assert "entry" not in meta_whv["excluded"]
        assert "ENTSOG: Open Grid Europe, Wilhelmshaven LNG" in opt_whv.entry.source
        assert meta_whv["versions"]["entry"][0]["charge_id"] == "entsog-whv-final"

        opt_bruns, meta_bruns = app_cargo._option(
            session,
            reader,
            bruns_term,
            request={"arrival_month": "2027-01", "product": "spot"},
            q_del_mwh=1_000_000.0,
        )
        assert opt_bruns.entry.value == D(0)
        assert "entry" in meta_bruns["excluded"]

        # Add a real Brunsbüttel LNG-00060 row: populates entry and removes "entry" from excluded.
        session.add(
            _row(
                "entsog-bruns-real",
                "LNG-00060",
                "Brunsbüttel LNG",
                "Gasunie Deutschland",
                0.744,
                "EUR/(kWh/h)/m",
                "FINAL",
                "MONTHLY",
            )
        )
        session.flush()
        opt_bruns_real, meta_bruns_real = app_cargo._option(
            session,
            reader,
            bruns_term,
            request={"arrival_month": "2027-01", "product": "spot"},
            q_del_mwh=1_000_000.0,
        )
        assert opt_bruns_real.entry.value == pytest.approx(D("1.0"), abs=D("1e-9"))
        assert "entry" not in meta_bruns_real["excluded"]
        assert meta_bruns_real["versions"]["entry"][0]["charge_id"] == "entsog-bruns-real"


def test_forward_hedging_and_financing_execution_costs_flow_into_netback_and_cost_stack():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    import eurogas_nexus.db.models  # noqa: F401
    from eurogas_nexus.application import lng_cargo_economics as app_cargo
    from eurogas_nexus.db.base import Base

    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)

    reader = _StubReader(
        prices={
            "TTF": (D("40.00"), InputClass.SOURCED, "EUR/MWh", "ICE TTF Jan-27"),
        },
        fx_usd={"EUR": D("1.10")},
    )
    term = app_cargo._Terminal(
        terminal_id="gate",
        name="Gate",
        hub="TTF",
        gas_in_kind_pct=0.5,
        entry_per_mwh=0.45,
        excludes=(),
        gik_from="firm",
    )
    base_cargo = {
        "cargo_id": "fob-hedge-base",
        "term": "FOB",
        "q_load_mmbtu": 3_800_000,
        "hh": 3.50,
        "slope": 1.15,
        "fee": 2.50,
        "distance_nm": 4900,
        "speed_kn": 17,
        "hire_per_day": 45_000,
        "boil_off_pct_per_day": 0.10,
        "ballast_fuel_mmbtu_per_day": 2_000,
        "port_cost": 150_000,
        "insurance_pct": 0.05,
    }
    hedge_cargo = {
        **base_cargo,
        "cargo_id": "fob-hedge-with-costs",
        "exchange_clearing_fee_per_mwh": 0.05,
        "hedge_slippage_per_mwh": 0.15,
        "financing_rate_pct": 6.0,
        "working_capital_days": 30,
    }

    with Session(engine) as session:

        def _run(cargo):
            offer, options, evaluated, metas, reporting, des_how = app_cargo._price_one(
                session,
                reader,
                {
                    "arrival_month": "2027-01",
                    "product": "spot",
                    "terminal_inputs": {"gate": {"regas_per_mwh": 0.95}},
                },
                [term],
                cargo,
                "2027-01",
                full=True,
            )
            serialised = app_cargo.serialise(evaluated)
            app_cargo._desk_reading(
                serialised,
                offer,
                options,
                evaluated,
                metas,
                reporting,
                cargo,
                {"arrival_month": "2027-01"},
                des_how=des_how,
            )
            return evaluated, serialised

        base_eval, base_ser = _run(base_cargo)
        hedge_eval, hedge_ser = _run(hedge_cargo)

    base_row = base_ser["terminals"][0]
    hedge_row = hedge_ser["terminals"][0]
    keep = D("0.995")
    expected_clearing_per_del = D("0.05") * keep
    expected_slip_per_del = D("0.15") * keep
    expected_carry_per_del = D("40.00") * keep * D("0.06") * (D(30) / D(365))
    expected_total_extra_per_del = (
        expected_clearing_per_del + expected_slip_per_del + expected_carry_per_del
    )

    assert hedge_row["netback_per_mwh"] == pytest.approx(
        base_row["netback_per_mwh"] - float(expected_total_extra_per_del), abs=1e-3
    )
    assert hedge_row["margin_per_mwh"] == pytest.approx(
        base_row["margin_per_mwh"] - float(expected_total_extra_per_del), abs=1e-3
    )
    assert hedge_row["margin_total"] < base_row["margin_total"]

    value_items = {item["key"]: item for item in hedge_row["cost_stack"]["value"]}
    assert "exchange_clearing" in value_items
    assert "hedge_slippage" in value_items
    assert "financing_carry" in value_items
    assert value_items["exchange_clearing"]["per_mwh"] == pytest.approx(
        -float(expected_clearing_per_del), abs=1e-4
    )
    assert value_items["hedge_slippage"]["per_mwh"] == pytest.approx(
        -float(expected_slip_per_del), abs=1e-4
    )
    assert value_items["financing_carry"]["per_mwh"] == pytest.approx(
        -float(expected_carry_per_del), abs=1e-4
    )
    step_keys = [step["key"] for step in hedge_row["steps"]]
    assert {"exchange_clearing", "hedge_slippage", "financing_carry"} <= set(step_keys)
    # Sensitivity and reasons still run without KeyError when extra items exist.
    assert hedge_ser["verdict"]["margin_per_mwh"] == hedge_row["margin_per_mwh"]
    assert hedge_ser["sensitivity"]


def test_des_benchmark_normalization_extracts_leading_hub_code():
    from eurogas_nexus.application import lng_cargo_economics as app_cargo

    assert desk.normalize_des_benchmark("TTF day-ahead") == "TTF"
    assert desk.normalize_des_benchmark("peg front-month") == "PEG"
    assert desk.normalize_des_benchmark("NBP:Q1") == "NBP"
    assert desk.normalize_des_benchmark("THE") == "THE"

    reader = _StubReader(
        prices={"TTF": (D("42.50"), InputClass.SOURCED, "EUR/MWh", "ICE TTF Jan-27")},
        fx_usd={"EUR": D("1.10")},
    )
    cargo = {
        "cargo_id": "des-ttf-da",
        "term": "DES",
        "q_load_mmbtu": 3_600_000,
        "des_pricing_mode": "index",
        "des_benchmark": "TTF day-ahead",
        "des_premium": 0.5,
        "des_price_unit": "per_mwh",
        "des_currency": "EUR",
    }
    offer = app_cargo._offer(None, reader, cargo, "2027-01", arrival_month="2027-01")
    _, _, how = app_cargo._resolve_des_offer(reader, cargo, "2027-01")
    assert offer.des_price.held
    assert offer.des_price.value == pytest.approx(D("43.00"), abs=D("1e-6"))
    assert how["benchmark"] == "TTF"
