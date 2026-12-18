"""One table of conversion factors: the ontology's. Other modules derive from it."""

from __future__ import annotations

import ast
import math
from pathlib import Path

import pytest

from eurogas_quant.market import units as market_units
from eurogas_quant.ontology import quantity
from eurogas_quant.ontology.currency import FxTable

SRC = Path(__file__).resolve().parents[2] / "src" / "eurogas_nexus"
ENERGY = ("MWh", "kWh", "GWh", "TWh", "GJ", "therm", "MMBtu")


def _ontology(code: str) -> str:
    return "th" if code == "therm" else code


@pytest.mark.parametrize("source", ENERGY)
@pytest.mark.parametrize("target", ENERGY)
def test_energy_conversions_agree_with_the_ontology(source, target):
    for value in (0.0, 1.0, 29.3071, 1_000_000.0):
        assert market_units.convert_energy(value, source, target) == pytest.approx(
            quantity.convert(value, _ontology(source), _ontology(target)), rel=1e-12
        )


def test_reference_factors_are_the_published_ones():
    # 1 therm = 100,000 Btu(IT) = 29.3071 kWh; 1 MMBtu = 293.071 kWh; 1 MWh = 3.6 GJ.
    assert quantity.convert(1, "th", "kWh") == pytest.approx(29.3071, rel=1e-5)
    assert quantity.convert(1, "MMBtu", "kWh") == pytest.approx(293.071, rel=1e-5)
    assert quantity.convert(1, "MWh", "GJ") == pytest.approx(3.6)
    assert market_units.ENERGY_UNITS_PER_MWH["therm"] == pytest.approx(34.1214, rel=1e-5)


@pytest.mark.parametrize(
    ("source", "target"),
    [("EUR/MWh", "GBp/th"), ("GBp/th", "EUR/MWh"), ("USD/MMBtu", "EUR/MWh"),
     ("EUR/MWh", "USD/MMBtu"), ("EUR/GJ", "GBP/MWh"), ("GBP/MWh", "GBp/th"),
     ("GBP/th", "EUR/MWh"), ("EUR/MWh", "GBP/th"), ("GBP/th", "GBp/th")],
)
def test_price_conversions_agree_with_the_ontology(source, target):
    from datetime import date

    eur_rates = {"GBP": 0.853, "USD": 1.087, "CAD": 1.48}
    fx = FxTable.from_pivot_map(eur_rates, as_of=date(2026, 11, 11), source="test")
    for price in (0.01, 34.65, 112.4):
        ours = market_units.convert_price(price, source, target, eur_rates=eur_rates)
        theirs = quantity.convert_price(price, source, target, fx)
        assert math.isclose(ours, theirs, rel_tol=1e-12), (source, target, price)


@pytest.mark.parametrize("spelling", ["p/th", "GBp/th", "GBX/th", "pence/therm", "P/TH",
                                      "GBp/therm", "gbx/th"])
def test_pence_per_therm_spellings_are_pence(spelling):
    assert market_units.canonical_price_unit(spelling) == "GBp/th"


@pytest.mark.parametrize("spelling", ["GBP/th", "£/th", "GBP/therm", "GBP/TH", "£/therm"])
def test_pounds_per_therm_spellings_are_pounds(spelling):
    assert market_units.canonical_price_unit(spelling) == "GBP/th"


def test_pounds_and_pence_per_therm_convert_a_hundredfold_apart():
    """1 therm = 0.0293071 MWh, so 1.05 GBP/th = 1.05 / 0.0293071 = 35.8275 GBP/MWh and, at
    0.85 GBP per EUR, 35.8275 / 0.85 = 42.1500 EUR/MWh; 1.05 GBp/th is a hundredth of each
    (0.358275 GBP/MWh, 0.421500 EUR/MWh). GBP/th used to be read as pence (0.358275)."""

    rates = {"GBP": 0.85}
    pounds = market_units.convert_price(1.05, "GBP/th", "GBP/MWh")
    pence = market_units.convert_price(1.05, "GBp/th", "GBP/MWh")
    assert round(pounds, 4) == 35.8275 and round(pence, 6) == 0.358275
    assert pounds == pytest.approx(100 * pence, rel=1e-12)
    assert round(market_units.convert_price(1.05, "GBP/th", "EUR/MWh", eur_rates=rates),
                 4) == 42.15
    assert round(market_units.convert_price(1.05, "GBp/th", "EUR/MWh", eur_rates=rates),
                 6) == 0.4215
    assert market_units.price_per_mwh_factor("GBP/th")[1] == 100 * (
        market_units.price_per_mwh_factor("GBp/th")[1])
    # Round trip, and one into the other.
    for unit in ("GBP/th", "GBp/th"):
        back = market_units.convert_price(
            market_units.convert_price(1.05, unit, "EUR/MWh", eur_rates=rates),
            "EUR/MWh", unit, eur_rates=rates)
        assert back == pytest.approx(1.05, rel=1e-12)
    assert market_units.convert_price(1.05, "GBP/th", "p/th") == pytest.approx(105.0)


def test_the_normalisation_service_reads_pounds_and_pence_per_therm_apart():
    from eurogas_nexus.application.market_normalisation import parse_price_unit

    pounds, pence = parse_price_unit("GBP/th"), parse_price_unit("GBp/th")
    assert (pounds.currency, pounds.divisor, pounds.unit.code) == ("GBP", 1, "th")
    assert (pence.currency, pence.divisor, pence.unit.code) == ("GBP", 100, "th")
    assert parse_price_unit("GBP/therm").divisor == 1
    assert parse_price_unit("pence/therm").divisor == 100


def test_lng_price_terms_say_pounds_per_therm_as_therms():
    from decimal import Decimal

    from eurogas_quant.lng.price_terms import energy_unit, price_per_mwh

    assert energy_unit("GBP/th") == "th" and energy_unit("GBp/th") == "p/th"
    pounds, said = price_per_mwh(Decimal("1.05"), "GBP/th")
    assert pounds == 100 * price_per_mwh(Decimal("1.05"), "GBp/th")[0]
    assert pounds.quantize(Decimal("0.0001")) == Decimal("35.8275") and "/ 100 p" not in said


def test_no_other_module_writes_its_own_energy_factor():
    """A literal Btu, therm or joule factor outside the ontology is a second table."""

    factors = {
        1055.05585262, 29.3071, 293.071, 293.07107, 105.505585262, 0.293071, 0.0293071,
    }
    offenders = []
    for path in SRC.rglob("*.py"):
        relative = path.relative_to(SRC).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, float):
                if any(math.isclose(node.value, factor, rel_tol=1e-6) for factor in factors):
                    offenders.append(f"{relative}:{node.lineno} {node.value}")
    assert offenders == []


@pytest.mark.parametrize("unit", sorted(market_units.PRICE_UNITS))
def test_the_exact_per_mwh_factor_agrees_with_convert_price(unit):
    """``price_per_mwh_factor`` is the authority's own factor, as Decimal, for exact sums."""

    from decimal import Decimal

    currency, factor = market_units.price_per_mwh_factor(unit)
    assert currency == market_units.PRICE_UNITS[unit][0]
    # One unit of every currency per EUR, so the conversion to EUR/MWh is the energy factor.
    parity = {code: 1.0 for code in ("GBP", "USD", "CAD")}
    assert math.isclose(float(Decimal("12.5") * factor),
                        market_units.convert_price(12.5, unit, "EUR/MWh", eur_rates=parity),
                        rel_tol=1e-12)


def test_the_exact_factor_reads_henry_hub_and_nbp_in_their_own_quotation():
    from decimal import Decimal

    assert market_units.price_per_mwh_factor("USD/MMBtu") == (
        "USD", Decimal(str(market_units.ENERGY_UNITS_PER_MWH["MMBtu"])))
    assert (Decimal("8.10") * market_units.price_per_mwh_factor("$/MMBtu")[1]).quantize(
        Decimal("0.0001")) == Decimal("27.6383")
    currency, factor = market_units.price_per_mwh_factor("p/th")
    assert currency == "GBP" and (Decimal("70") * factor).quantize(Decimal("0.0001")) == \
        Decimal("23.8850")
    with pytest.raises(market_units.UnitConversionError):
        market_units.price_per_mwh_factor("USD/GJ")
