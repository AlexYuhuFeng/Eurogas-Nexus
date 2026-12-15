"""A hypothetical cargo priced at the terminals that could take it (owner, 2026-12-13).

"If I have a DES cargo 140,000 m3 arriving tomorrow at NWE, how should I price it?" The figures
are synthetic: the firm's terms for Gate, a small FSRU that offers only the Med-Max class, the
published reference for the other NWE terminals, TTF quotes for the prompt (day-ahead, weekend,
balance of month) and a simulated January, the expired December's last close, an ECB rate.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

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


# ---------------------------------------------------------------- the whole-book what-if hand-off


def _rows(answer):
    return {row["terminal_id"]: row for row in answer["rows"]}


def test_each_row_carries_the_what_if_change_built_from_the_answers_own_figures(session):
    answer = _answer(session)
    rows = _rows(answer)
    gate = rows["gate"]
    change = gate["what_if_change"]
    # The firm's own terminal is the what-if's own record: added there, not at its hub.
    assert change["kind"] == "add_cargo" and change["at"] == "gate"
    # The size is the server's read (140,000 m3 at 6.5), the arrival and rate those the answer used.
    assert change["energy_mwh"] == answer["request"]["energy_mwh"] == 910_000.0
    assert change["arrival_day"] == answer["request"]["arrival"]["gas_day"] == "2026-12-14"
    assert change["send_out_mwh_per_day"] == gate["send_out"]["rate_mwh_per_day"]
    assert "price_terms" not in change and gate["what_if_notes"] == []


def test_a_terminal_the_what_if_has_no_record_of_is_added_at_its_hub_and_says_so(
    session, monkeypatch
):
    from eurogas_nexus.application import lng_cargo_economics

    # The what-if holds no record of any terminal here: Gate is added at its hub, never swapped
    # for another terminal, and the note names both.
    monkeypatch.setattr(lng_cargo_economics, "known_terminals", lambda _session: [])
    row = _answer(session)["rows"][0]
    assert row["terminal_id"] == "gate" and row["what_if_change"]["at"] == "TTF"
    (note,) = row["what_if_notes"]
    assert note["key"] == "hub_fallback" and note["hub"] == "TTF" and note["terminal"] == "Gate"
    assert note["text"] == "Added at the hub TTF: the what-if has no terminal record for Gate."


def test_a_terminal_the_published_reference_knows_by_another_id_is_linked(session):
    from types import SimpleNamespace

    published = SimpleNamespace(known_as=lambda key: key in {"gate-terminal", "demo-gate"})
    ranked = SimpleNamespace(terminal_id="gate-terminal", name="Gate terminal", published=published)
    known = [SimpleNamespace(terminal_id="demo-gate", name="Rotterdam terminal")]
    assert hypo._what_if_terminal(ranked, known) is known[0]
    other = SimpleNamespace(terminal_id="fos-cavaou", name="Fos Cavaou", published=None)
    assert hypo._what_if_terminal(other, known) is None


def test_a_fixed_and_an_index_price_are_carried_as_price_terms(session):
    fixed = _answer(session, {"price": {"mode": "fixed", "value": 60.0}})["rows"][0]
    assert fixed["what_if_change"]["price_terms"] == {
        "schema": "price-terms/v1", "basis": "fixed", "unit": "EUR/MWh", "fixed_price": 60.0,
    }
    index = _answer(
        session,
        {"price": {"mode": "index", "benchmark": "TTF", "benchmark_month": "--01",
                   "premium": -0.1}},
    )["rows"][0]["what_if_change"]["price_terms"]
    assert index == {
        "schema": "price-terms/v1", "basis": "index", "unit": "EUR/MWh",
        "index": {"index": "TTF", "product": "pricing_month", "averaging": "pricing_month"},
        "premium": -0.1, "pricing_month": "2027-01",
    }
    usd = _answer(
        session, {"price": {"mode": "fixed", "value": 9.5, "unit": "per_mmbtu"}}
    )["rows"][0]["what_if_change"]["price_terms"]
    assert (usd["unit"], usd["fixed_price"]) == ("USD/MMBtu", 9.5)


def test_a_price_the_what_if_cannot_take_is_left_out_with_a_note(session):
    row = _answer(
        session,
        {"price": {"mode": "index", "benchmark": "TTF", "slope_percent": 115, "premium": 0.5}},
    )["rows"][0]
    assert "price_terms" not in row["what_if_change"]
    (note,) = [n for n in row["what_if_notes"] if n["key"] == "price_not_carried"]
    assert "slope" in note["reason"]


def test_a_fob_cargo_is_not_handed_to_the_what_if(session):
    row = {"terminal_id": "gate", "name": "Gate", "hub": "TTF", "reason": None,
           "send_out": {"rate_mwh_per_day": 1000.0}}
    arrival = {"gas_day": D(2026, 12, 14), "month": "2026-12"}
    energy = {"mwh": Decimal(1000)}
    hypo.what_if_changes(
        session, {"delivery_term": "FOB"}, energy, arrival, [row], [], D(2026, 12, 13), False
    )
    assert row["what_if_change"] is None
    assert [n["key"] for n in row["what_if_notes"]] == ["not_des"]


# ------------------------------------------- the change is checked against what the what-if offers


def _ranked_rows():
    def row(rank, tid, name, hub):
        return {"rank": rank, "terminal_id": tid, "name": name, "hub": hub, "reason": None,
                "send_out": {"rate_mwh_per_day": 45_500.0}}

    return [row(1, "fos-cavaou", "Fos Cavaou", "PEG"), row(2, "gate", "Gate", "TTF"),
            row(3, "zee", "Zee", "ZTP")]


def _offer(terminals, hubs):
    return {"terminals": [{"id": i, "label": n, "hub": h} for i, n, h in terminals],
            "hubs": hubs}


def _changes(session, offered, term="DES"):
    rows = _ranked_rows()
    arrival = {"gas_day": D(2026, 12, 14), "month": "2026-12"}
    pick = hypo.what_if_changes(
        session, {"delivery_term": term}, {"mwh": Decimal(910000)}, arrival, rows,
        [SimpleNamespace(terminal_id=r["terminal_id"], name=r["name"], published=None)
         for r in rows],
        D(2026, 12, 13), False, offered,
    )
    return {r["terminal_id"]: r for r in rows}, pick


def test_a_hub_the_book_has_no_market_at_gets_no_change_and_the_best_takeable_row_is_named(
    session, monkeypatch
):
    from eurogas_nexus.application import lng_cargo_economics

    monkeypatch.setattr(lng_cargo_economics, "known_terminals", lambda _s: [
        SimpleNamespace(terminal_id="demo-gate", name="Rotterdam terminal", hub="TTF")])
    rows, pick = _changes(session, _offer([("demo-gate", "Rotterdam terminal", "TTF")],
                                          ["CEGH", "NBP", "TTF", "ZTP"]))
    fos = rows["fos-cavaou"]
    assert fos["what_if_change"] is None and fos["what_if_at"] is None
    (note,) = fos["what_if_notes"]
    assert note["key"] == "no_market" and note["hub"] == "PEG"
    assert note["text"] == "The whole book has no market at PEG: a cargo cannot be added there."
    # Gate has no identity link to the book's terminal: taken at its hub, and says so.
    assert rows["gate"]["what_if_change"]["at"] == "TTF"
    assert rows["gate"]["what_if_at"] == {"kind": "hub", "id": "TTF"}
    assert [n["key"] for n in rows["gate"]["what_if_notes"]] == ["hub_fallback"]
    assert rows["zee"]["what_if_change"]["at"] == "ZTP"
    assert pick["terminal_id"] == "gate" and pick["rank"] == 2 and pick["at"] == "hub"
    assert pick["is_top"] is False and pick["top"]["terminal_id"] == "fos-cavaou"


def test_a_terminal_the_book_offers_is_matched_by_identity_not_by_hub(session):
    rows, pick = _changes(session, _offer([("gate", "Gate", "TTF")], ["TTF"]))
    assert rows["gate"]["what_if_change"]["at"] == "gate"
    assert rows["gate"]["what_if_at"] == {"kind": "terminal", "id": "gate"}
    assert rows["gate"]["what_if_notes"] == []
    assert rows["zee"]["what_if_change"] is None
    assert pick["terminal_id"] == "gate"


def test_a_terminal_only_the_registers_know_is_not_taken_when_the_book_does_not_offer_it(session):
    # "gate" is known, but the book offers no such terminal and no TTF market.
    rows, pick = _changes(session, _offer([], ["NBP"]))
    assert all(r["what_if_change"] is None for r in rows.values())
    assert pick is None


def test_the_top_row_is_the_pick_when_the_book_can_take_it(session):
    _, pick = _changes(session, _offer([], ["PEG", "TTF"]))
    assert pick["terminal_id"] == "fos-cavaou" and pick["is_top"] is True


# ---------------------------------------- arrival window, origin, where (owner, 2026-12-15)


def test_an_arrival_window_is_priced_at_both_ends_and_says_so(session):
    answer = _answer(session, {"arrival": "2026-12-21", "arrival_window_days": 7})
    window = answer["request"]["arrival"]["window"]
    assert answer["window"] == window
    assert (window["first_gas_day"], window["last_gas_day"], window["days"]) == (
        "2026-12-21", "2026-12-27", 7)
    assert window["capped"] is False and window["priced_at"] == "first_mid_last"
    assert answer["request"]["arrival"]["gas_day"] == "2026-12-21"
    assert window["last_day"]["gas_day"] == "2026-12-27"
    assert {row["terminal_id"] for row in window["last_day"]["rows"]} >= {"gate"}
    assert answer["assumptions"][0]["key"] == "arrival_window"
    assert "first, middle and last" in answer["assumptions"][0]["text"]


def test_a_window_longer_than_the_maximum_is_cut_and_the_cut_is_stated(session):
    answer = _answer(session, {"arrival": "2026-12-20", "arrival_window_days": 90})
    window = answer["request"]["arrival"]["window"]
    assert window["days"] == hypo.MAX_ARRIVAL_WINDOW_DAYS == 31
    assert window["capped"] is True and window["requested_days"] == 90
    assert window["last_gas_day"] == "2027-01-19"
    assert "cut from 90" in answer["assumptions"][0]["text"]


def test_a_single_day_has_no_window(session):
    answer = _answer(session, {"arrival_window_days": 1})
    assert "window" not in answer and "window" not in answer["request"]["arrival"]


def test_the_where_answer_names_the_best_terminal_and_ranks_the_others(session):
    where = _answer(session)["where"]
    assert where["state"] == "priced" and where["terminal_id"] == "gate"
    first = where["ranked"][0]
    assert (first["rank"], first["terminal_id"], first["name"], first["hub"]) == (
        1, "gate", "Gate", "TTF")
    assert first["break_even_eur_mwh"] is not None
    assert where["priced"] == len(where["ranked"]) <= where["considered"]
    assert where["text"].startswith("Regas at Gate (TTF)")


def test_region_all_considers_every_terminal_the_registers_offer(session):
    nwe = _answer(session)["request"]["terminals"]
    every = _answer(session, {"region": "ALL"})
    assert every["request"]["region"]["code"] == "ALL"
    assert every["request"]["region"]["assumed"] is False
    assert set(nwe) <= set(every["request"]["terminals"])


def test_an_origin_is_noted_for_des_and_never_priced_as_a_voyage(session):
    answer = _answer(session, {"origin": "United States"})
    assert answer["request"]["origin"]["stated"] == "United States"
    note = next(a for a in answer["assumptions"] if a["key"] == "origin")
    assert "not priced" in note["text"]


def test_a_fob_origin_with_one_saved_route_uses_it_and_otherwise_says_what_it_used(session):
    from eurogas_nexus.db.models import FreightRouteRecord

    session.add(FreightRouteRecord(
        row_id="r1", route_id="sabine-gate", version=1, load_port="Sabine Pass",
        discharge_port="Rotterdam", discharge_terminal_id="gate", routing="direct",
        distance_nm=4800.0, canal="none", source="chart (synthetic)", recorded_by="desk",
        recorded_at_utc=NOW,
    ))
    session.commit()
    fob = {"delivery_term": "FOB"}
    hit = _answer(session, {**fob, "origin": "Sabine Pass"})
    assert hit["request"]["origin"]["route_ids"] == ["sabine-gate"]
    assert "saved route sabine-gate" in next(
        a for a in hit["assumptions"] if a["key"] == "origin")["text"]
    miss = _answer(session, {**fob, "origin": "Qatar"})
    assert miss["request"]["origin"]["route_ids"] == []
    assert "desk standard voyage" in next(
        a for a in miss["assumptions"] if a["key"] == "origin")["text"]
    assert hypo.choices(session)["origins"] == ["Sabine Pass"]


def test_the_range_is_the_min_and_max_of_the_answers_own_rows(session):
    answer = _answer(session, {"arrival": "2026-12-14", "arrival_window_days": 3})
    summary = answer["range"]
    assert summary["days"] == ["2026-12-14", "2026-12-15", "2026-12-16"]
    priced_first = [row for row in answer["rows"] if row["rank"] is not None]
    values = [row["break_even"]["eur_mwh"]["value"] for row in priced_first]
    ends = summary["break_even"]
    # Over every priced day the ends bracket the first day's own rows.
    assert ends["min"]["value"] <= min(values) and ends["max"]["value"] >= max(values)
    assert ends["min"]["value"] <= ends["max"]["value"]
    assert {ends["min"]["terminal_id"], ends["max"]["terminal_id"]} <= {
        row["terminal_id"] for row in priced_first}
    assert ends["min"]["gas_day"] in summary["days"]
    assert summary["terminals"] == len(priced_first)


def test_a_single_day_range_is_exactly_the_rows_min_and_max(session):
    answer = _answer(session)
    values = {row["terminal_id"]: row["break_even"]["eur_mwh"]["value"]
              for row in answer["rows"] if row["rank"] is not None}
    ends = answer["range"]["break_even"]
    assert ends["min"]["value"] == min(values.values())
    assert ends["max"]["value"] == max(values.values())
    assert answer["range"]["days"] == ["2026-12-14"]


def test_an_offered_price_gives_a_margin_range(session):
    answer = _answer(session, {"price": {"mode": "fixed", "value": 25.0}})
    margin = answer["range"]["margin"]["EUR"]
    assert margin["min"]["value"] <= margin["max"]["value"]


def test_no_size_and_no_arrival_are_assumed_and_said_never_refused(session):
    request = {k: v for k, v in QUESTION.items() if k not in {"volume", "volume_unit", "arrival"}}
    answer = hypo.cargo_hypothetical(
        session, {"delivery_term": "DES", **{k: v for k, v in request.items() if k == "region"}},
        caller=Caller(None), now=NOW, reader=_reader(session, *ALL),
    )
    keys = [a["key"] for a in answer["assumptions"]]
    assert "size" in keys and "arrival_default" in keys and "arrival_window" in keys
    assert answer["request"]["volume"] == hypo.STANDARD_CARGO_M3
    assert answer["window"]["days"] == hypo.DEFAULT_WINDOW_DAYS
    ends = answer["range"]["break_even"]
    assert ends["min"]["value"] <= ends["max"]["value"]


def test_naming_a_terminal_and_a_day_collapses_the_range_to_a_point(session):
    wide = _answer(session, {"arrival": "2026-12-14", "arrival_window_days": 3})
    point = _answer(session, {"terminals": ["Gate"]})
    ends = point["range"]["break_even"]
    assert point["range"]["terminals"] == 1 and point["range"]["days"] == ["2026-12-14"]
    assert ends["min"]["value"] == ends["max"]["value"]
    assert wide["range"]["terminals"] >= 1


def test_the_range_leads_with_the_best_terminal_then_the_others_and_counts_why_not(session):
    answer = _answer(session, {"arrival": "2026-12-14", "arrival_window_days": 3})
    summary = answer["range"]
    best_id = answer["best_terminal_id"]
    assert summary["best"]["terminal_id"] == best_id
    best = summary["best"]["ends"]
    assert best["min"]["terminal_id"] == best["max"]["terminal_id"] == best_id
    assert best["min"]["value"] <= best["max"]["value"]
    assert best["min"]["gas_day"] in summary["days"]
    # Against the answer's own first-day row for that terminal.
    row = next(r for r in answer["rows"] if r["terminal_id"] == best_id)
    assert best["min"]["value"] <= row["break_even"]["eur_mwh"]["value"] <= best["max"]["value"]
    # The whole range is the best's and the others' ends together.
    ends = [summary["break_even"]["min"]["value"], summary["break_even"]["max"]["value"]]
    pool = [best["min"]["value"], best["max"]["value"]]
    if summary["others"]:
        pool += [summary["others"]["min"]["value"], summary["others"]["max"]["value"]]
        assert all(o["terminal_id"] != best_id for o in summary["others"].values())
    assert min(pool) == ends[0] and max(pool) == ends[1]
    assert summary["others_terminals"] == len(
        {r["terminal_id"] for r in answer["rows"] if r["rank"] is not None} - {best_id})
    # Counts: considered = priced + not priced by reason (each reason from the server).
    unpriced = [r for r in answer["rows"] if r["rank"] is None]
    assert summary["considered"] == len(answer["rows"]) + len(answer["excluded"])
    assert sum(summary["not_priced"].values()) == len(unpriced) + len(answer["excluded"])
    assert summary["considered"] - sum(summary["not_priced"].values()) == summary["terminals"]
