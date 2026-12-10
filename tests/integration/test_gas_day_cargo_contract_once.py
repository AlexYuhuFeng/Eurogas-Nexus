"""A cargo with its purchase contract linked is on the gas day once: as its slot's send-out."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from eurogas_nexus.application.caller import Caller
from eurogas_nexus.application.gas_day import (
    cargoes_on_slots,
    contract_lines,
    gas_day_view,
    lng_lines,
)
from eurogas_nexus.application.lng_in_transit import send_out_plan
from eurogas_nexus.db.models.lng_positions import RegasSlotRecord
from eurogas_nexus.db.models.route_cost import UpstreamResourceContractRecord
from eurogas_nexus.domain.contracts import kinds
from eurogas_nexus.domain.portfolio.position_ladder import PositionLeg
from eurogas_nexus.security.identity import AuthenticatedPrincipal
from tests.api.test_lng_cargo_plan_api import _setup

CONTRACT = "CN-own-1"


def _caller() -> Caller:
    return Caller(
        AuthenticatedPrincipal(
            principal_id="p-ops",
            name="ops",
            principal_type="USER",
            role="ANALYST",
            status="ACTIVE",
            data_scopes=("*",),
            roles=("ANALYST",),
        )
    )


def _contract(now, start: date) -> UpstreamResourceContractRecord:
    """A DES Confirmation Notice for cargo own-1: ten days of 100,000 MWh at TTF."""

    return UpstreamResourceContractRecord(
        contract_id=CONTRACT,
        contract_name="Own-1 DES",
        resource_type="LNG",
        delivery_point_name="Gate Terminal",
        gas_year=str(start.year),
        delivery_quantity_mwh_per_day=100_000.0,
        contract_price_gbp_mwh=30.0,
        contract_price_currency="EUR",
        settlement_frequency="monthly",
        upstream_payment_lag_days=20,
        screen_sale_cash_lag_days=1,
        delivery_tolerance_pct=2.0,
        nomination_tolerance_pct=1.0,
        annual_financing_rate_pct=5.0,
        allowed_exit_points=["TTF"],
        eligible_sale_modes=["LOCAL_MARKET_SALE"],
        book_id="lng-nwe",
        contract_kind=kinds.LNG_CARGO,
        kind_terms={
            "schema": "lng-cargo/v1",
            "delivery_term": "DES",
            "discharge_terminal": "Gate Terminal",
            "terminal_hub": "TTF",
            "window_start": start.isoformat(),
            "window_end": (start + timedelta(days=9)).isoformat(),
            "quantity_mmbtu": 3_400_000,
            "tolerance_pct": 5,
            "price_formula": "fixed",
            "fixed_price": 30,
            "price_unit": "EUR/MWh",
            "pricing_month": f"{start:%Y-%m}",
            "lng_cargo_id": "own-1",
        },
        created_at_utc=now,
        updated_at_utc=now,
    )


def _inputs(row, start: date):
    """The ladder's inputs for the contract: its quantity a day over its delivery window, the
    leg the ladder holds for a cargo a contract names (its send-out is not added there)."""

    leg = PositionLeg(
        kind="physical",
        hub="TTF",
        first_gas_day=start,
        last_gas_day=start + timedelta(days=9),
        mwh_per_day=100_000.0,
        reference=row.contract_id,
        book_id=row.book_id,
        source="contract",
        label=row.contract_name,
    )
    return SimpleNamespace(legs=[leg], contracts=[row], orders=[], books={}, warnings=[])


def _lines(view, day: date) -> list:
    return [line for hub in view.balances[day].values() for line in hub.lines]


@pytest.fixture
def desk(tmp_path, monkeypatch):
    engine, _who, now = _setup(tmp_path, monkeypatch)
    start = (now + timedelta(days=5)).date()
    with Session(engine) as session:
        session.add(_contract(now, start))
        session.commit()
    return engine, now, start


def test_the_cargo_is_one_line_a_day_its_slots_send_out(desk):
    engine, now, start = desk
    with Session(engine) as session:
        row = session.get(UpstreamResourceContractRecord, CONTRACT)
        plan, _slot = send_out_plan(session, "own-1", now=now)
        days = [date.fromisoformat(label) for label, _mwh in plan.send_out]
        view = gas_day_view(
            session, _caller(), now=now, inputs=_inputs(row, start), days=days, all_books=True
        )
        sent = dict(plan.send_out)
        for day in days:
            lines = _lines(view, day)
            assert [line.ref for line in lines] == ["lng:gate-slot-1"]
            assert lines[0].mwh == pytest.approx(sent[day.isoformat()])
        assert sum(line.mwh for day in days for line in _lines(view, day)) == pytest.approx(
            plan.delivered_mwh
        )


def test_a_day_of_the_contracts_window_with_no_send_out_shows_no_gas(desk):
    engine, now, start = desk
    with Session(engine) as session:
        row = session.get(UpstreamResourceContractRecord, CONTRACT)
        plan, _slot = send_out_plan(session, "own-1", now=now)
        first = min(date.fromisoformat(label) for label, _mwh in plan.send_out)
        before = [start + timedelta(days=n) for n in range(10) if start + timedelta(days=n) < first]
        if not before:
            pytest.skip("the cargo sends out from the first day of the contract's window")
        view = gas_day_view(
            session, _caller(), now=now, inputs=_inputs(row, start), days=before, all_books=True
        )
        assert sum(line.mwh for day in before for line in _lines(view, day)) == 0.0


def test_the_contract_stands_where_no_slot_sends_the_cargo_out(desk):
    engine, now, start = desk
    with Session(engine) as session:
        session.get(RegasSlotRecord, "gate-slot-1").cargo_id = None
        session.commit()
        row = session.get(UpstreamResourceContractRecord, CONTRACT)
        assert cargoes_on_slots(session, None) == set()
        lines = contract_lines(
            _inputs(row, start), [start], {}, on_slots=cargoes_on_slots(session, None)
        )
        assert [(line.ref, line.mwh) for _day, line in lines] == [
            (f"contract:{CONTRACT}", 100_000.0)
        ]


def test_a_slot_the_caller_may_not_see_leaves_the_contract_line(desk):
    engine, _now, start = desk
    with Session(engine) as session:
        row = session.get(UpstreamResourceContractRecord, CONTRACT)
        assert cargoes_on_slots(session, {"another-book"}) == set()
        assert cargoes_on_slots(session, {"lng-nwe"}) == {"own-1"}
        hidden = contract_lines(
            _inputs(row, start), [start], {}, on_slots=cargoes_on_slots(session, {"another-book"})
        )
        assert [line.ref for _day, line in hidden] == [f"contract:{CONTRACT}"]


def test_the_slots_lines_are_as_before(desk):
    engine, now, _start = desk
    with Session(engine) as session:
        plan, _slot = send_out_plan(session, "own-1", now=now)
        days = [date.fromisoformat(label) for label, _mwh in plan.send_out]
        lines = lng_lines(session, days, None, now)
        assert [(day, line.ref, line.basis, line.source_ref) for day, line in lines] == [
            (day, "lng:gate-slot-1", "cargo_plan", "cargo:own-1") for day in days
        ]
        assert [line.mwh for _day, line in lines] == pytest.approx(
            [mwh for _label, mwh in plan.send_out]
        )
