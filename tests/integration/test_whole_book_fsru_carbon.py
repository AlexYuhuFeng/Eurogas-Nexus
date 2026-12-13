"""The whole-book plan counts the CO2 cost a floating terminal passes on for a cargo (WB-23).

A terminal that regasifies on a ship burns part of the cargo as fuel and passes the cost of
that fuel's CO2 on to the cargo's owner. Where the terminal's price sheet publishes the factor,
the fuel is the gas the terminal keeps in kind, priced at the firm's approved carbon price; the
cost joins the cargo's cost, so a what-if on the cargo counts it saved. With no carbon price
approved it is not counted and the tonnes are named; no standard figure ever stands in. A
terminal that publishes no such charge is unchanged.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.application import whole_book_what_if as asking
from eurogas_nexus.application.lng_in_transit import send_out_plan
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    AssumptionSetRecord,
    AssumptionSetVersionRecord,
    AssumptionValueRecord,
    LngCapacityOfferRecord,
    LngCargoRecord,
    LngTerminalTermsRecord,
    RegasSlotRecord,
)
from eurogas_nexus.db.models.route_cost import UpstreamResourceContractRecord
from eurogas_nexus.domain.contracts import examples, kinds
from eurogas_nexus.domain.valuation.assumptions import AssumptionValue, values_digest

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
#: A run whose cargo berths in January 2027, after the 2026 price sheet has ended.
NEXT_YEAR = datetime(2026, 12, 28, 9, 42, tzinfo=UTC)
CARGO = "demo-lng-a"
FLOW = f"cargo:{CARGO}"
NAME = "Test cargo CN"
#: The firm's own terms for a floating terminal the published price sheets name.
FLOATING = "Wilhelmshaven 1"
#: Tonnes of CO2 per GJ of fuel on that terminal's 2026 price sheet.
FACTOR = 0.0561
GJ_PER_MWH = 3.6


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_fsru_carbon", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _desk(tmp_path, monkeypatch, now: datetime):
    url = f"sqlite+pysqlite:///{(tmp_path / 'desk.sqlite').as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "1")
    seed = _seed_module()
    with Session(engine) as session:
        seed.seed(session, now, history_days=5)
        session.commit()
        seed.seed_lng_disruption_case(session, now)
        session.commit()
    return engine


@pytest.fixture()
def engine(tmp_path, monkeypatch):
    return _desk(tmp_path, monkeypatch, NOW)


def _berth_at_floating_terminal(session, *, gas_in_kind_pct: float = 2.5) -> None:
    """Move the desk's Zeebrugge cargo, slot and offers to a floating terminal the firm uses."""

    held = session.get(LngTerminalTermsRecord, "demo-zee")
    terms = {column.name: getattr(held, column.name) for column in held.__table__.columns}
    session.add(
        LngTerminalTermsRecord(
            **{
                **terms,
                "terminal_id": "whv1",
                "name": FLOATING,
                "country": "DE",
                "hub": "THE",
                "fuel_retention_pct": gas_in_kind_pct,
            }
        )
    )
    for model, column in (
        (LngCargoRecord, "destination_terminal"),
        (RegasSlotRecord, "terminal_name"),
        (LngCapacityOfferRecord, "terminal_name"),
    ):
        for row in session.query(model).filter(getattr(model, column) == "Zeebrugge terminal"):
            setattr(row, column, FLOATING)
    session.commit()


def _name_cargo(session, now: datetime, terminal: str = FLOATING, hub: str = "THE") -> None:
    """A DES cargo contract at EUR 30 a MWh that names the cargo."""

    today = now.date()
    raw = {
        **examples.cargo_terms(today),
        "delivery_term": "DES",
        "discharge_terminal": terminal,
        "terminal_hub": hub,
        "window_start": (today + timedelta(days=3)).isoformat(),
        "window_end": (today + timedelta(days=13)).isoformat(),
        "pricing_month": f"{today:%Y-%m}",
        "price_formula": "fixed",
        "fixed_price": 30.0,
        "price_unit": "EUR/MWh",
        "slope": None,
        "constant": None,
        "lng_cargo_id": CARGO,
    }
    terms = kinds.parse_terms("LNG_CARGO", raw)
    master = kinds.parse_terms("LNG_MSPA", {**examples.mspa_terms(today), "counterparty_id": None})
    base = kinds.derive_base_fields("LNG_CARGO", terms, master=master)
    fields = base.pop("notes_fields")
    base.pop("variable_cost_gbp_mwh", None)
    session.add(
        UpstreamResourceContractRecord(
            contract_id="test-cargo-cn",
            contract_name=NAME,
            **base,
            tolerance_risk_allowance_gbp_mwh=None,
            owned_entry_capacity_mwh_per_day=None,
            owned_exit_capacity_mwh_per_day=None,
            notes=json.dumps({key: value for key, value in fields.items() if value is not None}),
            book_id="demo-lng-nwe",
            contract_kind="LNG_CARGO",
            contract_kind_reviewed=True,
            kind_terms=kinds.canonical_terms(terms),
            master_contract_id="demo-mspa-atlantic",
            created_at_utc=now,
            updated_at_utc=now,
        )
    )
    session.commit()


def _approve(session, version: int, now: datetime = NOW, **values: str) -> None:
    """The organisation's set, approved after the seeded one, with ``values`` by key."""

    units = {"carbon_eua_price": ("carbon.eua_price", "EUR/t"), "lng_speed": ("lng.speed", "kn")}
    held = [
        AssumptionValue(key=units[name][0], value=Decimal(text), unit=units[name][1], currency=None)
        for name, text in values.items()
    ]
    if session.get(AssumptionSetRecord, "test-house") is None:
        session.add(
            AssumptionSetRecord(
                set_id="test-house",
                name="House",
                book_id=None,
                description="Test values.",
                created_by="test",
                created_at_utc=now,
            )
        )
        session.flush()
    version_id = f"test-house-v{version}"
    session.add(
        AssumptionSetVersionRecord(
            version_id=version_id,
            set_id="test-house",
            version=version,
            effective_from=date(2026, 1, 1),
            effective_to=None,
            review_state="approved",
            note="Test values.",
            values_sha256=values_digest(held),
            created_by="test",
            created_at_utc=now,
            approved_by="test.risk",
            approved_at_utc=now + timedelta(minutes=version),
        )
    )
    session.flush()
    for item in held:
        session.add(
            AssumptionValueRecord(
                version_id=version_id,
                key=item.key,
                value=item.value,
                unit=item.unit,
                currency=None,
                range_low=None,
                range_high=None,
                note="",
            )
        )
    session.commit()


def _cargo(composed):
    (cargo,) = [item for item in composed.book.inflows if item.inflow_id == FLOW]
    return cargo


def _said(notes, *words: str) -> list[str]:
    return [line for line in notes if all(word in line for word in words)]


def test_the_co2_cost_a_floating_terminal_passes_on_is_in_the_cargos_cost(engine) -> None:
    with Session(engine) as session:
        _berth_at_floating_terminal(session)
        _name_cargo(session, NOW)
        _approve(session, 1, lng_speed="17")
        before = whole_book.compose(session, now=NOW)
        _approve(session, 2, lng_speed="17", carbon_eua_price="70")
        composed = whole_book.compose(session, now=NOW)
        plan, _slot = send_out_plan(session, CARGO, now=NOW)

    assert plan.gas_in_kind_mwh > 0
    tonnes = plan.gas_in_kind_mwh * GJ_PER_MWH * FACTOR
    cargo = _cargo(composed)
    # The same cargo costs that much more: the fuel's tonnes at the approved price.
    assert cargo.maximum_mwh == pytest.approx(plan.delivered_mwh)
    assert (cargo.cost_per_mwh - _cargo(before).cost_per_mwh) * cargo.maximum_mwh == pytest.approx(
        tonnes * 70.0, abs=1.0
    )
    (line,) = _said(composed.assumptions, f"{FLOATING} cargo", NAME)
    assert "regas charge of EUR" in line
    assert f"EUR {tonnes * 70.0:,.0f} for the CO2 of the fuel the floating terminal burns" in line
    assert f"{tonnes:,.0f} t at EUR 70.00 a tonne, the approved carbon price (House v2)" in line
    assert "the factor is the terminal's Price sheet 2026)" in line
    assert "so none is counted" not in line


def test_with_no_carbon_price_approved_the_co2_cost_is_named_and_not_counted(engine) -> None:
    with Session(engine) as session:
        _berth_at_floating_terminal(session)
        _name_cargo(session, NOW)
        composed = whole_book.compose(session, now=NOW)
        plan, _slot = send_out_plan(session, CARGO, now=NOW)
        regas = float(session.get(LngTerminalTermsRecord, "whv1").regas_tariff_per_mwh)

    unloaded = plan.delivered_mwh + plan.gas_in_kind_mwh
    tonnes = plan.gas_in_kind_mwh * GJ_PER_MWH * FACTOR
    cargo = _cargo(composed)
    # The price and the regas charge alone: nothing stands in for the carbon price.
    assert cargo.cost_per_mwh == pytest.approx((30.0 + regas) * unloaded / plan.delivered_mwh)
    (line,) = _said(composed.assumptions, f"{FLOATING} cargo", NAME)
    assert (
        "no carbon price is approved for the CO2 cost of the fuel the floating terminal burns, "
        f"which it passes on ({tonnes:,.0f} t), so none is counted"
    ) in line


def test_a_terminal_that_publishes_no_such_charge_is_unchanged(engine) -> None:
    with Session(engine) as session:
        _name_cargo(session, NOW, terminal="Zeebrugge", hub="ZTP")
        _approve(session, 1, lng_speed="17")
        before = whole_book.compose(session, now=NOW)
        _approve(session, 2, lng_speed="17", carbon_eua_price="70")
        composed = whole_book.compose(session, now=NOW)

    assert _cargo(composed).cost_per_mwh == pytest.approx(_cargo(before).cost_per_mwh)
    (line,) = _said(composed.assumptions, "Zeebrugge terminal cargo", NAME)
    assert "CO2" not in line and "carbon" not in line


def test_a_terminal_with_no_gas_in_kind_held_cannot_be_sized_and_says_so(engine) -> None:
    with Session(engine) as session:
        _berth_at_floating_terminal(session, gas_in_kind_pct=0.0)
        _name_cargo(session, NOW)
        _approve(session, 1, carbon_eua_price="70")
        composed = whole_book.compose(session, now=NOW)
        plan, _slot = send_out_plan(session, CARGO, now=NOW)
        regas = float(session.get(LngTerminalTermsRecord, "whv1").regas_tariff_per_mwh)

    assert plan.gas_in_kind_mwh == 0
    assert _cargo(composed).cost_per_mwh == pytest.approx(30.0 + regas)
    (line,) = _said(composed.assumptions, f"{FLOATING} cargo", NAME)
    assert "no gas in kind is held for the terminal to size the CO2 cost" in line
    assert "so none is counted" in line


def test_a_berth_after_the_price_sheet_ends_carries_its_factor_forward_and_says_so(
    tmp_path, monkeypatch
) -> None:
    engine = _desk(tmp_path, monkeypatch, NEXT_YEAR)
    with Session(engine) as session:
        _berth_at_floating_terminal(session)
        _name_cargo(session, NEXT_YEAR)
        _approve(session, 1, now=NEXT_YEAR, carbon_eua_price="70")
        composed = whole_book.compose(session, now=NEXT_YEAR)
        plan, _slot = send_out_plan(session, CARGO, now=NEXT_YEAR)

    assert min(date.fromisoformat(day) for day, _mwh in plan.send_out) >= date(2027, 1, 1)
    tonnes = plan.gas_in_kind_mwh * GJ_PER_MWH * FACTOR
    (line,) = _said(composed.assumptions, f"{FLOATING} cargo", NAME)
    assert f"{tonnes:,.0f} t at EUR 70.00 a tonne" in line
    assert "the factor is the terminal's Price sheet 2026, carried forward)" in line


def test_a_cancelled_cargo_counts_the_co2_cost_saved(engine) -> None:
    change = [{"kind": "cancel", "target": f"in:{FLOW}"}]
    with Session(engine) as session:
        _berth_at_floating_terminal(session)
        _name_cargo(session, NOW)
        _approve(session, 1, lng_speed="17")
        without = asking.answer(whole_book.compose(session, now=NOW), changes=change)
        _approve(session, 2, lng_speed="17", carbon_eua_price="70")
        counted = asking.answer(whole_book.compose(session, now=NOW), changes=change)
        plan, _slot = send_out_plan(session, CARGO, now=NOW)

    saved = plan.gas_in_kind_mwh * GJ_PER_MWH * FACTOR * 70.0
    # Losing the cargo costs that much less: its CO2 cost is saved with it.
    assert counted["impact"]["amount"] == pytest.approx(
        without["impact"]["amount"] + saved, abs=2.0
    )
