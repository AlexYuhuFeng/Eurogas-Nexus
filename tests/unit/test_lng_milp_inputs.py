"""What the MILP panel is pre-filled with, and what it says about each value (rules 17, 19).

Every figure below is invented. Terminal ids are the product's own register ids; the EIC codes
and prices are synthetic.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import lng_milp_inputs as milp
from eurogas_nexus.application.caller import Caller
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    CapacityObservationRecord,
    LngObservationRecord,
    LngTerminalTariffRecord,
    LngTerminalTermsRecord,
    ReferenceNode,
    SourceEntityMappingRecord,
)
from eurogas_nexus.db.repositories.commercial_assumptions import put_firm_marks
from eurogas_nexus.domain.valuation.firm_marks import validate_firm_mark
from eurogas_nexus.security.identity import legacy_public_token_principal
from eurogas_quant.valuation.quality import InputClass

NOW = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
MONTH = "2027-01"
GATE = "gate-terminal"
SITE_EIC = "21ZSYNTHETIC0001"  # invented
ALL = lambda rows: list(rows)  # noqa: E731  (an entitlement filter that lets every row through)
NONE = lambda rows: []  # noqa: E731


@pytest.fixture
def session(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'milp.sqlite').as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        yield db


def _caller() -> Caller:
    return Caller(legacy_public_token_principal())


def _firm_terms(db, terminal_id=GATE, regas=0.95, hub="TTF"):
    db.add(
        LngTerminalTermsRecord(
            terminal_id=terminal_id, name="Gate (synthetic)", country="NL", hub=hub,
            regas_tariff_per_mwh=regas, source_note="invented for the test", updated_by="desk",
            updated_at_utc=NOW - timedelta(days=3),
        )
    )


def _mark(db, hub="TTF", value="31.50"):
    put_firm_marks(
        db, [validate_firm_mark(hub, MONTH, value, "EUR/MWh")], actor="trader",
        now_utc=NOW - timedelta(hours=2),
    )


def _lng_point(db, point="LNG-00027", eic=SITE_EIC):
    db.add(
        ReferenceNode(
            id=f"entsog-{point.lower()}", name="Gate entry (synthetic)", node_type="lng",
            country="NL", lat=51.9, lon=4.0, source_system="ENTSOG",
            source_record_id=point, data_quality="published",
            metadata_json={"point_eic_code": eic},
        )
    )


def _alsi(db, code=SITE_EIC, *, dtmi=3.2, inventory=1.4, send_out=0.18, day_offset=1):
    if len(code) > 2:
        # GIE rows are served only for identifiers the product resolves (country series are
        # built in): a facility series is served once its code is mapped.
        db.add(
            SourceEntityMappingRecord(
                mapping_id=f"map-{code}", canonical_entity_id=f"ent:lng_terminal:{code}",
                source_id="src-gie", source_entity_type="gie_lng_country",
                source_identifier=code, valid_from_utc=NOW - timedelta(days=900),
                mapping_status="ACTIVE", confidence="CONFIRMED", evidence="synthetic",
                created_at_utc=NOW,
            )
        )
    start = (NOW - timedelta(days=day_offset)).replace(hour=5, minute=0)
    db.add(
        LngObservationRecord(
            observation_id=f"alsi-{code}-{day_offset}", source_dataset="ALSI", terminal_id=code,
            terminal_name=code, country=code, inventory_twh=inventory, send_out_twh_d=send_out,
            dtmi_twh=dtmi, period_start_utc=start, period_end_utc=start + timedelta(days=1),
            observed_at_utc=start + timedelta(days=1, hours=2), source_system="GIE",
            source_reference="gie-alsi-api", freshness="live", research_only=True,
            metadata_json={},
        )
    )


def _capacity(db, point="LNG-00027", gwh=250.0, unit="kWh/d"):
    start = (NOW - timedelta(days=1)).replace(hour=5, minute=0)
    value = gwh * 1_000_000 if unit == "kWh/d" else gwh
    db.add(
        CapacityObservationRecord(
            observation_id=f"cap-{point}", point_id=point, point_name=point, direction="entry",
            capacity_type="firm_technical", original_value=value, original_unit=unit,
            period_start_utc=start, period_end_utc=start + timedelta(days=1),
            observed_at_utc=start, source_system="ENTSOG", source_reference="entsog",
            freshness="daily", research_only=True, metadata_json={},
            normalizer_version="entsog-native-units-v1",
            native_rate_json={"value": value, "unit": unit},
        )
    )


def _run(db, entitled=ALL):
    data = milp.terminal_inputs(
        db, as_of=NOW, caller=_caller(), entitled=entitled, arrival_month=MONTH,
        cargo_mwh=1_000_000.0,
    )
    return {t["terminal_id"]: t for t in data["terminals"]}, data


def test_a_terminal_with_every_source_present_is_prefilled_with_provenance(session):
    _firm_terms(session)
    _mark(session)
    _lng_point(session)
    _alsi(session)
    _capacity(session)
    session.commit()

    terminals, data = _run(session)
    gate = terminals[GATE]
    inputs = gate["inputs"]

    assert (gate["name"], gate["hub"], gate["country"]) == ("Gate (synthetic)", "TTF", "NL")
    assert data["arrival_month"] == MONTH and data["as_of"] == NOW.isoformat()
    assert set(inputs) == set(milp.INPUT_FIELDS)

    assert inputs["hub_price_eur_mwh"]["value"] == pytest.approx(31.5)
    assert inputs["hub_price_eur_mwh"]["basis"] == "held"  # the firm's own mark
    assert inputs["regas_tariff_eur_mwh"]["value"] == pytest.approx(0.95)
    assert inputs["regas_tariff_eur_mwh"]["basis"] == "held"
    assert inputs["regas_tariff_eur_mwh"]["source"] == "firm terms: Gate (synthetic)"
    assert inputs["tank_capacity_mwh"]["value"] == pytest.approx(3_200_000.0)
    assert inputs["initial_tank_mwh"]["value"] == pytest.approx(1_400_000.0)
    assert inputs["max_sendout_mwh_per_day"]["value"] == pytest.approx(250_000.0)
    for name in ("tank_capacity_mwh", "initial_tank_mwh"):
        assert inputs[name]["basis"] == "held"
        assert "GIE ALSI" in inputs[name]["source"]
        assert inputs[name]["detail"]["freshness"] == "live"
        assert inputs[name]["detail"]["research_only"] is True
    assert "ENTSOG" in inputs["max_sendout_mwh_per_day"]["source"]
    for name, field in inputs.items():
        if name in ("available_arrival_days", "berth_turnaround_days"):  # none recorded here
            assert field["basis"] == "missing" and field["reason"]
            continue
        assert field["reason"] is None and field["as_of"]


def test_nothing_held_is_missing_with_a_reason_never_a_number(session):
    session.commit()
    terminals, _ = _run(session)

    assert terminals, "the published terminals are still offered for the picker"
    for terminal in terminals.values():
        for name, field in terminal["inputs"].items():
            if field["basis"] == "missing":
                assert field["value"] is None and field["source"] is None, name
                assert len(field["reason"]) > 20, name
    gate = terminals[GATE]["inputs"]
    assert gate["hub_price_eur_mwh"]["basis"] == "missing"
    assert "TTF" in gate["hub_price_eur_mwh"]["reason"]
    assert gate["tank_capacity_mwh"]["basis"] == "missing"
    assert gate["max_sendout_mwh_per_day"]["basis"] == "missing"


def test_a_terminal_with_no_link_to_alsi_or_entsog_says_so(session):
    _firm_terms(session, terminal_id="nowhere-terminal")
    session.commit()
    terminals, _ = _run(session)
    inputs = terminals["nowhere-terminal"]["inputs"]
    for name in ("tank_capacity_mwh", "initial_tank_mwh", "max_sendout_mwh_per_day"):
        assert inputs[name]["basis"] == "missing"
        assert "no link" in inputs[name]["reason"]


def test_a_candidate_tariff_is_indicative(session):
    session.add(
        LngTerminalTariffRecord(
            tariff_id="t-1", terminal_id="zeebrugge:term", operator="fluxys_lng",
            terminal_name="Zeebrugge (synthetic)", country="BE", hub="ZTP",
            regime="regulated", service="bundled_slot", product="term",
            charge_basis="per_mwh_unloaded", amount=0.40, currency="EUR", unit="EUR/MWh",
            indexation="none", valid_from=date(2026, 1, 1), excludes=[],
            source_url="https://example.invalid/tariff.pdf", source_sha256="a" * 64,
            retrieved_at_utc=NOW, document_title="synthetic", review_status="CANDIDATE",
            recorded_by="refresh", created_at_utc=NOW,
        )
    )
    session.commit()
    terminals, _ = _run(session)
    tariff = terminals["zeebrugge:term"]["inputs"]["regas_tariff_eur_mwh"]
    assert tariff["basis"] == "indicative"
    assert tariff["value"] == pytest.approx(0.40)
    assert "candidate" in tariff["source"] and "not yet reviewed" in tariff["source"]
    assert tariff["as_of"] == "2026-01-01"


def test_an_operator_needing_terms_is_not_read_and_the_reason_says_why(session):
    # Brunsbuettel's operator needs the firm's recorded permission; none is recorded and no row.
    session.add(
        LngTerminalTermsRecord(
            terminal_id="brunsbuttel", name="Brunsbuettel (synthetic)", country="DE", hub="THE",
            regas_tariff_per_mwh=0.0, source_note="x", updated_by="d", updated_at_utc=NOW,
            source_url="https://example.invalid/not-firm",  # a refresh row, not firm terms
        )
    )
    session.commit()
    terminals, _ = _run(session)
    tariff = terminals["brunsbuttel"]["inputs"]["regas_tariff_eur_mwh"]
    assert tariff["basis"] == "missing"
    assert "permission" in tariff["reason"]


def test_actual_send_out_is_never_passed_off_as_a_capacity(session):
    _firm_terms(session)
    _lng_point(session)
    _alsi(session, send_out=0.18)  # an actual flow of 180 GWh/d, and no published capacity
    session.commit()
    terminals, _ = _run(session)
    cap = terminals[GATE]["inputs"]["max_sendout_mwh_per_day"]
    assert cap["basis"] == "missing" and cap["value"] is None
    assert "not a capacity" in cap["reason"] and "180 GWh/d" in cap["reason"]
    # The same row still gives the tank figures: only the send-out is withheld.
    assert terminals[GATE]["inputs"]["tank_capacity_mwh"]["basis"] == "held"


def test_a_capacity_not_stated_per_day_or_a_placeholder_is_not_a_cap(session):
    _firm_terms(session)
    _lng_point(session)
    _capacity(session, gwh=250.0, unit="kWh/h")  # a rate per hour: not converted
    session.commit()
    terminals, _ = _run(session)
    assert terminals[GATE]["inputs"]["max_sendout_mwh_per_day"]["basis"] == "missing"


def test_a_country_aggregate_is_not_a_terminals_tank(session):
    _firm_terms(session)
    _lng_point(session)
    _alsi(session, code="NL", dtmi=9.0, inventory=4.0)  # GIE's country row, not the site's
    session.commit()
    terminals, _ = _run(session)
    inputs = terminals[GATE]["inputs"]
    assert inputs["tank_capacity_mwh"]["basis"] == "missing"
    assert "country" in inputs["tank_capacity_mwh"]["reason"]
    assert inputs["initial_tank_mwh"]["basis"] == "missing"


def test_a_facility_row_whose_code_the_product_does_not_resolve_is_withheld(session):
    _firm_terms(session)
    _lng_point(session)
    _alsi(session)
    session.query(SourceEntityMappingRecord).delete()  # the code is no known identity
    session.commit()
    terminals, _ = _run(session)
    assert terminals[GATE]["inputs"]["tank_capacity_mwh"]["basis"] == "missing"


def test_rows_the_caller_may_not_read_are_not_used(session):
    _firm_terms(session)
    _lng_point(session)
    _alsi(session)
    _capacity(session)
    session.commit()
    terminals, _ = _run(session, entitled=NONE)
    inputs = terminals[GATE]["inputs"]
    for name in ("tank_capacity_mwh", "initial_tank_mwh", "max_sendout_mwh_per_day"):
        assert inputs[name]["basis"] == "missing"


def test_a_terminal_entering_through_several_points_has_no_single_cap(session):
    _firm_terms(session, terminal_id="fos-cavaou")
    _capacity(session, point="LNG-00020")
    session.commit()
    terminals, _ = _run(session)
    cap = terminals["fos-cavaou"]["inputs"]["max_sendout_mwh_per_day"]
    assert cap["basis"] == "missing" and "several" in cap["reason"]


def test_the_reviewed_gie_facility_alias_finds_the_terminals_alsi_row(session):
    # shipped alias: GIE facility 37W000000000107A is the grid connection LNG-00060 (Brunsbuettel).
    _firm_terms(session, terminal_id="brunsbuttel", hub="THE")
    _alsi(session, code="37W000000000107A", dtmi=1.5, inventory=0.5)
    session.commit()
    terminals, _ = _run(session)
    inputs = terminals["brunsbuttel"]["inputs"]
    assert inputs["tank_capacity_mwh"]["value"] == pytest.approx(1_500_000.0)
    assert inputs["initial_tank_mwh"]["value"] == pytest.approx(500_000.0)


# --- pure parts, with a stubbed valuation reader ------------------------------------------------


def _input(value, currency="EUR", klass=InputClass.INDICATIVE, label="TTF 2027-01"):
    return SimpleNamespace(
        held=value is not None, value=None if value is None else Decimal(str(value)),
        currency=currency, input_class=klass, label=label, source_family="ICE",
        as_of_utc=NOW, source_ref="ref-1",
        detail={"native_value": str(value), "native_unit": f"{currency}/MWh"},
    )


class _Reader:
    def __init__(self, price, fx=None):
        self._price, self._fx = price, fx

    def price(self, hub, period, side="mid"):
        return self._price

    def fx(self, base, quote, period):
        return self._fx or _input(None)


def test_a_mid_is_indicative_and_a_firm_mark_is_held():
    mid = milp.hub_price_field(_Reader(_input(30)), "TTF", MONTH)
    assert (mid["basis"], mid["value"]) == ("indicative", 30.0)
    mark = milp.hub_price_field(_Reader(_input(30, klass=InputClass.FIRM_MARK)), "TTF", MONTH)
    assert mark["basis"] == "held"


def test_a_demonstration_price_is_not_offered_as_a_market_price():
    field = milp.hub_price_field(_Reader(_input(30, klass=InputClass.SIMULATED)), "TTF", MONTH)
    assert field["basis"] == "missing" and field["value"] is None
    assert "not a market price" in field["reason"]


def test_a_price_in_another_currency_is_converted_with_the_held_rate_or_withheld():
    gbp = _input(25, currency="GBP", label="NBP 2027-01")
    rate = _input("1.15", currency="EUR", label="GBP/EUR")
    converted = milp.hub_price_field(_Reader(gbp, rate), "NBP", MONTH)
    assert converted["value"] == pytest.approx(28.75)
    assert "GBP/EUR" in converted["source"]
    withheld = milp.hub_price_field(_Reader(gbp), "NBP", MONTH)
    assert withheld["basis"] == "missing" and "GBP/EUR" in withheld["reason"]


def test_no_price_held_is_missing_with_the_hub_named():
    field = milp.hub_price_field(_Reader(_input(None)), "TTF", MONTH)
    assert field["basis"] == "missing" and "TTF" in field["reason"]


def test_a_hand_entered_path_must_name_a_field_of_the_request():
    request = {
        "cargoes": [{"cargo_id": "C1", "loaded_energy_mwh": 1.0}],
        "terminals": [{"terminal_id": "GATE", "regas_tariff_eur_mwh": 0.5}],
        "voyage_options": [
            {"cargo_id": "C1", "terminal_id": "GATE", "speed_mode": "fast", "voyage_days": 12}
        ],
        "horizon_days": 28,
    }
    good = [
        "terminals[GATE].regas_tariff_eur_mwh",
        "cargoes[C1].loaded_energy_mwh",
        "voyage_options[C1/GATE/fast].voyage_days",
        "horizon_days",
    ]
    assert milp.invalid_hand_entered(good, request) == []
    bad = [
        "terminals[GATE].tank_capacity_mwh",  # not sent
        "terminals[OTHER].regas_tariff_eur_mwh",
        "voyage_options[C1/GATE/eco].voyage_days",
        "ships[1].size",
        "regas_tariff_eur_mwh",
    ]
    assert milp.invalid_hand_entered(bad, request) == bad


def test_the_default_arrival_month_is_two_weeks_after_as_of():
    assert milp.default_arrival_month(datetime(2026, 12, 20, tzinfo=UTC)) == "2027-01"
    assert milp.default_arrival_month(datetime(2026, 12, 1, tzinfo=UTC)) == "2026-12"
