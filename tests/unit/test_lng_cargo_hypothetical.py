"""A hypothetical cargo priced at the terminals that could take it (owner, 2026-12-13).

"If I have a DES cargo 140,000 m3 arriving tomorrow at NWE, how should I price it?" The figures
are synthetic: the firm's terms for Gate, a small FSRU that offers only the Med-Max class, the
published reference for the other NWE terminals, TTF quotes for the prompt (day-ahead, weekend,
balance of month) and a simulated January, the expired December's last close, an ECB rate.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import lng_cargo_hypothetical as hypo
from eurogas_nexus.application.caller import Caller
from eurogas_nexus.application.lng_cargo_economics import CargoEconomicsError
from eurogas_nexus.application.price_resolver import PriceBook
from eurogas_nexus.application.valuation_snapshot import LiveSnapshotReader, SpotEcbFx
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import FxObservationRecord, LngTerminalTermsRecord
from eurogas_nexus.domain.lng.cargo_economics import MMBTU_PER_MWH
from eurogas_nexus.domain.market.price_resolution import LIVE_TICK, SETTLEMENT, PriceCandidate

NOW = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)  # a Sunday; tomorrow is Mon 14 Dec
D = date


def _tick(start, end, bid, ask, *, ref, hub="TTF", simulated=False):
    return PriceCandidate(
        hub=hub, period_start=start, period_end=end, kind=LIVE_TICK, value=(bid + ask) / 2,
        unit="EUR/MWh", source_system="DEMO_Sim" if simulated else "Trayport",
        as_of_utc=NOW - timedelta(minutes=5), simulated=simulated, reference=ref, bid=bid,
        ask=ask, state="current", detail="venue",
    )


DAY_AHEAD = _tick(D(2026, 12, 14), D(2026, 12, 15), 73.9, 74.1, ref="da")
WEEKEND = _tick(D(2026, 12, 19), D(2026, 12, 21), 71.4, 71.6, ref="we")
BOM = _tick(D(2026, 12, 14), D(2027, 1, 1), 72.9, 73.1, ref="bom")
JANUARY_SIM = _tick(D(2027, 1, 1), D(2027, 2, 1), 69.9, 70.1, ref="jan", simulated=True)
DECEMBER = PriceCandidate(
    hub="TTF", period_start=D(2026, 12, 1), period_end=D(2027, 1, 1), kind=SETTLEMENT,
    value=42.0, unit="EUR/MWh", source_system="EEX",
    as_of_utc=datetime(2026, 11, 27, 17, 30, tzinfo=UTC), reference="dec", detail="settlement",
)


@pytest.fixture
def session():
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(
            LngTerminalTermsRecord(
                terminal_id="gate", name="Gate", country="NL", hub="TTF",
                regas_tariff_per_mwh=0.95, entry_tariff_per_mwh=0.45, fuel_retention_pct=0.5,
                source_note="our terminal agreement (synthetic)", updated_by="desk",
                updated_at_utc=NOW,
            )
        )
        db.add(
            LngTerminalTermsRecord(
                terminal_id="small-fsru", name="Small FSRU", country="DE", hub="THE",
                regas_tariff_per_mwh=1.10, entry_tariff_per_mwh=0.30, fuel_retention_pct=0.6,
                by_cargo_class={"med_max": 400_000.0},
                source_note="invented terms", updated_by="desk", updated_at_utc=NOW,
            )
        )
        db.add(
            FxObservationRecord(
                observation_id="ecb-usd", pair="EURUSD", base_currency="EUR",
                quote_currency="USD", rate=1.16, rate_type="reference",
                value_date="2026-12-11", observed_at_utc=NOW - timedelta(days=2),
                source_system="ECB", source_reference="ecb", freshness="daily",
                research_only=True,
            )
        )
        db.commit()
        yield db


def _reader(db, *candidates, demo=True):
    reader = LiveSnapshotReader(
        db, caller=Caller(None), as_of_utc=NOW, demo_desk=demo,
        fx_source=SpotEcbFx(demo_desk=demo), assumption=None,
    )
    reader._price_book = PriceBook(now=NOW, candidates=list(candidates), allow_simulated=demo)
    return reader


QUESTION = {
    "delivery_term": "DES", "volume": 140, "volume_multiplier": "thousand",
    "volume_unit": "m3", "arrival": "tomorrow", "region": "NWE",
}
ALL = (DAY_AHEAD, WEEKEND, BOM, JANUARY_SIM, DECEMBER)


def _answer(db, request=None, *candidates):
    return hypo.cargo_hypothetical(
        db, {**QUESTION, **(request or {})}, caller=Caller(None), now=NOW,
        reader=_reader(db, *(candidates or ALL)),
    )


def test_140k_m3_des_tomorrow_at_nwe_ranks_terminals_with_a_break_even(session):
    answer = _answer(session)
    request = answer["request"]
    assert request["volume"] == 140_000.0
    assert request["energy_mwh"] == pytest.approx(910_000.0)  # 140,000 m3 x 6.5 MWh/m3
    assert request["conversion"]["assumed"] is True
    assert request["arrival"]["gas_day"] == "2026-12-14"
    assert request["region"]["code"] == "NWE"
    assert set(request["region"]["hubs"]) >= {"TTF", "NBP", "THE", "PEG", "ZTP"}
    best = answer["rows"][0]
    assert best["rank"] == 1 and best["terminal_id"] == "gate"
    assert answer["headline"]["state"] == "priced"
    assert answer["headline"]["terminal_id"] == "gate"
    # The break-even DES price is the netback at the ship's rail, in EUR/MWh and USD/MMBtu.
    be = best["break_even"]
    assert be["native"]["unit"] == "EUR/MWh"
    assert be["eur_mwh"]["value"] == pytest.approx(be["native"]["value"])
    usd = Decimal(str(be["eur_mwh"]["value"])) * Decimal("1.16") / MMBTU_PER_MWH
    assert be["usd_mmbtu"]["value"] == pytest.approx(float(usd), abs=1e-3)
    assert be["usd_mmbtu"]["rate"] == pytest.approx(1.16)
    # No price was offered: no margin, and the assumption says so.
    assert best["margin"] is None
    assert "price" in {item["key"] for item in answer["assumptions"]}
    # Netback: hub less gas in kind, entry and regas (the engine's figure).
    hub = best["basis"]["hub_price"]
    keep = 1 - 0.005
    netback = (hub - 0.45) * keep - 0.95
    assert be["native"]["value"] == pytest.approx(netback, abs=1e-3)
    # Terminals the data cannot price are kept with the reason, after the ranked ones.
    unpriced = [row for row in answer["rows"] if row["rank"] is None]
    assert unpriced and all(row["reason"] for row in unpriced)


def test_the_basis_names_the_product_that_priced_each_send_out_day(session):
    best = _answer(session)["rows"][0]
    flow = best["send_out"]
    assert flow["first_gas_day"] == "2026-12-14"
    assert flow["rate_assumed"] is True  # no slot or tariff states the days
    assert len(flow["days"]) == hypo.ASSUMED_SEND_OUT_DAYS
    products = [(s["product"], s["first_day"], s["last_day"]) for s in flow["pricing"]["segments"]]
    assert products[0] == ("DA", "2026-12-14", "2026-12-14")
    assert ("BOM", "2026-12-15", "2026-12-18") in products
    assert ("WE", "2026-12-19", "2026-12-20") in products
    assert ("BOM", "2026-12-21", "2026-12-31") in products
    assert products[-1][0] == "Jan-27"
    # The expired December month's last close (42) prices no send-out day.
    assert all(s["price"] != pytest.approx(42.0) for s in flow["pricing"]["segments"])
    assert 70 < best["basis"]["hub_price"] < 74.1
    # The arrival-month view stays beside it, read from the month as the cargo study does.
    month = best["arrival_month_view"]
    assert month["month"] == "2026-12"
    assert month["hub_price"] == pytest.approx(42.0)


def test_simulated_inputs_are_flagged(session):
    answer = _answer(session)
    best = answer["rows"][0]
    january = [s for s in best["send_out"]["pricing"]["segments"] if s["product"] == "Jan-27"]
    assert january and january[0]["simulated"] is True
    assert best["basis"]["simulated"] is True
    assert best["simulated"] is True and answer["simulated"] is True
    # Without the simulated January (a send-out ending in December) nothing is simulated.
    real = _answer(session, {"send_out_days": 10}, DAY_AHEAD, WEEKEND, BOM, DECEMBER)
    assert real["rows"][0]["simulated"] is False and real["simulated"] is False


def test_missing_inputs_are_named_never_guessed(session):
    answer = _answer(session)
    best = answer["rows"][0]
    keys = {item["key"] for item in best["not_held"]}
    assert {"discharge_port_cost", "exchange_clearing_fee_per_mwh", "demurrage"} <= keys
    # A terminal on a hub with no price: left out with the reason.
    nbp = next(row for row in answer["rows"] if row["hub"] == "NBP")
    assert nbp["rank"] is None and nbp["reason"] == "no_hub_price"
    assert nbp["break_even"] is None
    # Every cost line carries its class and source.
    for line in best["cost_lines"]:
        assert line["input_class"] and "source" in line


def test_an_offered_price_yields_a_margin(session):
    fixed = _answer(session, {"price": {"mode": "fixed", "value": 60.0}})
    best = fixed["rows"][0]
    assert best["margin"]["per_mwh"] == pytest.approx(best["break_even"]["native"]["value"] - 60)
    assert best["margin"]["currency"] == "EUR"
    index = _answer(
        session,
        {"price": {"mode": "index", "benchmark": "TTF", "benchmark_month": "--01",
                   "premium": -0.1}},
    )
    margin = index["rows"][0]["margin"]
    # TTF Jan-27 (simulated mid 70.0) minus 0.1.
    assert margin["price_per_mwh"] == pytest.approx(69.9)
    assert "TTF 2027-01" in margin["price_source"]


def test_a_cargo_too_large_for_a_terminal_excludes_it_with_the_reason(session):
    answer = _answer(session)
    small = next(item for item in answer["excluded"] if item["terminal_id"] == "small-fsru")
    assert small["reason"] == "too_large"
    assert "med_max" in small["detail"]
    assert "small-fsru" not in {row["terminal_id"] for row in answer["rows"]}
    # A smaller cargo fits.
    fits = _answer(session, {"volume": 50, "terminals": ["small-fsru"], "region": None})
    assert fits["excluded"] == []
    assert fits["rows"][0]["size"]["fits"] is True
    # Where no register holds a limit, the answer says so.
    assert answer["rows"][0]["size"]["held"] is False


def test_assumptions_are_explicit_and_overridable(session):
    answer = _answer(session, {"region": None})
    keys = {item["key"]: item["override"] for item in answer["assumptions"]}
    assert keys["region"] == "region"
    assert keys["conversion"] == "mwh_per_m3_lng"
    assert keys["send_out"] == "send_out_days"
    assert keys["slot_held"] == "slot_held"
    assert keys["product"] == "product"
    stated = _answer(session, {"mwh_per_m3_lng": 6.2, "send_out_days": 5, "slot_held": False,
                               "product": "spot"})
    keys = {item["key"] for item in stated["assumptions"]}
    assert not keys & {"conversion", "send_out", "slot_held", "product"}
    assert stated["request"]["energy_mwh"] == pytest.approx(868_000.0)
    assert len(stated["rows"][0]["send_out"]["days"]) == 5


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("today", "2026-12-13"),
        ("tomorrow", "2026-12-14"),
        ("+3", "2026-12-16"),
        ("--12-20", "2026-12-20"),
        ("--01-05", "2027-01-05"),
        ("2027-02", "2027-02-01"),
        ("--12", "2026-12-13"),
    ],
)
def test_arrival_words(text, expected):
    assert hypo.resolve_arrival(text, D(2026, 12, 13))["gas_day"].isoformat() == expected


def test_refusals():
    with pytest.raises(CargoEconomicsError) as past:
        hypo.resolve_arrival("2026-12-01", D(2026, 12, 13))
    assert past.value.code == "arrival_in_the_past"
    with pytest.raises(CargoEconomicsError) as region:
        hypo.region_countries("ASIA")
    assert region.value.code == "unknown_region"


def test_energy_units_through_the_units_authority():
    mwh = hypo.cargo_energy({"volume": 3.4, "volume_unit": "TBtu"})["mwh"]
    assert float(mwh) == pytest.approx(3_400_000 / float(MMBTU_PER_MWH))
    assert float(hypo.cargo_energy({"volume": 1, "volume_unit": "TWh"})["mwh"]) == 1_000_000
    gas = hypo.cargo_energy({"volume": 1, "volume_multiplier": "million", "volume_unit": "sm3"})
    assert float(gas["mwh"]) == pytest.approx(11_000.0)
    assert gas["factor"]["assumed"] is True


def test_words_the_bar_sends_are_read_by_the_server(session):
    wan = hypo.cargo_energy({"volume": 14, "volume_multiplier": "ten_thousand",
                             "volume_unit": "m3"})
    assert float(wan["mwh"]) == pytest.approx(910_000.0)  # 14万方 = 140,000 m3
    usd = _answer(session, {"price": {"mode": "fixed", "value": 9.5, "unit": "per_mmbtu"}})
    assert "price_currency" in {item["key"] for item in usd["assumptions"]}
    assert usd["rows"][0]["margin"] is not None
    assert hypo._slope({"slope_percent": 115}) == pytest.approx(1.15)
