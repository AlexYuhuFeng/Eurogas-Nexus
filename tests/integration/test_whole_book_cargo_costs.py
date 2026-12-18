"""The whole-book plan counts what a cargo still to berth costs (WB-16).

A cargo is costed where a cargo contract (a Confirmation Notice) names it: the contract's price
by its own formula on the energy the price is paid on (what is unloaded for a DES cargo, what
was loaded for an FOB cargo), with the terminal's regas charge for the cargo. The cost is the
same whenever the gas is sent out, so it changes no choice of the plan; it is what makes a
what-if on the cargo count the cost saved beside the gas lost. A cargo no contract names, a
price that cannot be read and a cargo that has berthed are not costed and are named. The
contract's own daily line is the same gas as the cargo's send-out and is not counted beside it.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.application import whole_book_what_if as asking
from eurogas_nexus.application.lng_in_transit import send_out_plan
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import LngTerminalTermsRecord
from eurogas_nexus.db.models.route_cost import UpstreamResourceContractRecord
from eurogas_nexus.domain.contracts import examples, kinds
from eurogas_quant.optimization.whole_book import optimise

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)
DAYS = tuple(TODAY + timedelta(days=offset) for offset in range(14))
#: The late cargo case's cargo, planned at its Zeebrugge slot (a tank and a send-out right).
CARGO = "demo-lng-a"
FLOW = f"cargo:{CARGO}"
#: The desk's cargo at a Rotterdam slot with no slot terms: its send-out is gas-day lines.
OPS_CARGO = "demo-ops-cargo-20261117"
OPS_FLOW = "lng:demo-ops-slot-20261117"
CONTRACT = "test-cargo-cn"
NAME = "Test cargo CN"


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_cargo_costs", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def engine(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'desk.sqlite').as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "1")
    seed = _seed_module()
    with Session(engine) as session:
        seed.seed(session, NOW, history_days=5)
        session.commit()
        seed.seed_lng_disruption_case(session, NOW)
        session.commit()
    return engine


def _name_cargo(session, cargo_id: str = CARGO, **changes) -> None:
    """A cargo contract that names the cargo: DES at EUR 30 a MWh unless ``changes`` say."""

    raw = {
        **examples.cargo_terms(TODAY),
        "delivery_term": "DES",
        "discharge_terminal": "Zeebrugge",
        "terminal_hub": "ZTP",
        "window_start": "2026-11-20",
        "window_end": "2026-11-30",
        "pricing_month": "2026-11",
        "price_formula": "fixed",
        "fixed_price": 30.0,
        "price_unit": "EUR/MWh",
        "slope": None,
        "constant": None,
        "lng_cargo_id": cargo_id,
        **changes,
    }
    terms = kinds.parse_terms("LNG_CARGO", raw)
    master = kinds.parse_terms("LNG_MSPA", {**examples.mspa_terms(TODAY), "counterparty_id": None})
    base = kinds.derive_base_fields("LNG_CARGO", terms, master=master)
    fields = base.pop("notes_fields")
    base.pop("variable_cost_gbp_mwh", None)
    session.add(
        UpstreamResourceContractRecord(
            contract_id=CONTRACT,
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
            created_at_utc=NOW,
            updated_at_utc=NOW,
        )
    )
    session.commit()


def _flow(composed, flow: str):
    return [item for item in composed.book.inflows if item.inflow_id == flow]


def _said(notes, *words: str) -> list[str]:
    return [line for line in notes if all(word in line for word in words)]


def test_a_cargo_no_contract_names_is_not_costed_and_the_plan_says_so(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)

    (cargo,) = _flow(composed, FLOW)
    assert cargo.priced is False and cargo.cost_per_mwh == 0.0
    assert all(not item.priced for item in _flow(composed, OPS_FLOW))
    (line,) = _said(composed.left_out, "no purchase contract names the cargo")
    assert "Zeebrugge terminal cargo" in line and "Rotterdam terminal" in line
    assert "a what-if on it counts the gas only" in line


def test_a_des_cargo_costs_its_contract_price_on_what_is_unloaded_and_the_regas_charge(
    engine,
) -> None:
    with Session(engine) as session:
        before = whole_book.compose(session, now=NOW)
        _name_cargo(session)
        composed = whole_book.compose(session, now=NOW)
        plan, _slot = send_out_plan(session, CARGO, now=NOW)
        regas = float(session.get(LngTerminalTermsRecord, "demo-zee").regas_tariff_per_mwh)

    (cargo,) = _flow(composed, FLOW)
    unloaded = plan.delivered_mwh + plan.gas_in_kind_mwh
    assert plan.gas_in_kind_mwh > 0
    assert cargo.priced and cargo.maximum_mwh == pytest.approx(plan.delivered_mwh)
    # EUR 30 a MWh and the terminal's regas charge, both on what is unloaded, per MWh sent out.
    assert cargo.cost_per_mwh == pytest.approx((30.0 + regas) * unloaded / plan.delivered_mwh)
    (line,) = _said(composed.assumptions, "Zeebrugge terminal cargo", NAME)
    assert f"{unloaded:,.0f} MWh unloaded" in line and "regas charge of EUR" in line
    assert not _said(composed.left_out, "Zeebrugge terminal cargo", "no purchase contract")
    # The cost is the same whatever the plan does: every plan is worth that much less and
    # none of its steps changes.
    then, now = optimise(before.book), optimise(composed.book)
    cost = cargo.cost_per_mwh * cargo.maximum_mwh
    assert now.plans[0].money.value == pytest.approx(then.plans[0].money.value - cost, abs=1.0)
    assert [(a.kind, a.where, a.first_day, a.mwh_per_day) for a in now.plans[0].actions] == [
        (a.kind, a.where, a.first_day, a.mwh_per_day) for a in then.plans[0].actions
    ]


def test_the_contracts_own_daily_line_is_not_counted_beside_the_cargo(engine) -> None:
    with Session(engine) as session:
        before = whole_book.compose(session, now=NOW)
        _name_cargo(session)
        composed = whole_book.compose(session, now=NOW)

    assert not _flow(composed, f"contract:{CONTRACT}")
    assert sum(item.maximum_mwh for item in composed.book.inflows) == pytest.approx(
        sum(item.maximum_mwh for item in before.book.inflows)
    )
    # Gas days shows this cargo and the contract that names it once (the cargo's send-out), so
    # the contract's own line does not reach the plan here and the plan says nothing of it.


def test_an_fob_cargo_pays_on_what_was_loaded_and_the_voyage_is_named(engine) -> None:
    with Session(engine) as session:
        _name_cargo(session, delivery_term="FOB", discharge_terminal=None, terminal_hub=None)
        composed = whole_book.compose(session, now=NOW)
        plan, _slot = send_out_plan(session, CARGO, now=NOW)
        regas = float(session.get(LngTerminalTermsRecord, "demo-zee").regas_tariff_per_mwh)

    (cargo,) = _flow(composed, FLOW)
    unloaded = plan.delivered_mwh + plan.gas_in_kind_mwh
    loaded = unloaded + plan.boil_off_mwh
    assert plan.boil_off_mwh > 0
    assert cargo.cost_per_mwh == pytest.approx(
        (30.0 * loaded + regas * unloaded) / plan.delivered_mwh
    )
    (line,) = _said(composed.assumptions, "Zeebrugge terminal cargo", NAME)
    assert f"{loaded:,.0f} MWh loaded" in line
    assert "the voyage's own costs are not counted" in line


def test_a_formula_price_is_read_as_the_contract_reads_it(engine) -> None:
    with Session(engine) as session:
        _name_cargo(
            session,
            price_formula="hh",
            slope=1.15,
            constant=2.5,
            fixed_price=None,
            price_unit="USD/MMBtu",
        )
        composed = whole_book.compose(session, now=NOW)

    (cargo,) = _flow(composed, FLOW)
    assert cargo.priced and 5.0 < cargo.cost_per_mwh < 60.0
    # Henry Hub is no hub of the plan: nothing of the cargo moves with a hub's price.
    assert not [item for item in composed.indexed if item["flow"] == FLOW]


def test_a_price_that_cannot_be_read_leaves_the_cargo_uncosted_and_named(engine) -> None:
    with Session(engine) as session:
        _name_cargo(
            session,
            price_formula="hh",
            slope=1.15,
            constant=2.5,
            fixed_price=None,
            price_unit="USD/MMBtu",
            pricing_month="2029-06",
        )
        composed = whole_book.compose(session, now=NOW)

    (cargo,) = _flow(composed, FLOW)
    assert cargo.priced is False
    (line,) = _said(composed.left_out, f"the price of {NAME} cannot be read")
    assert line.startswith("Zeebrugge terminal cargo:")
    # Its gas is still the cargo's send-out alone.
    assert not _flow(composed, f"contract:{CONTRACT}")


def test_a_cargo_on_send_out_lines_is_costed_on_each_line(engine) -> None:
    with Session(engine) as session:
        _name_cargo(
            session,
            OPS_CARGO,
            discharge_terminal="Rotterdam",
            terminal_hub="TTF",
            window_start="2026-11-15",
            window_end="2026-11-25",
        )
        composed = whole_book.compose(session, now=NOW)
        plan, _slot = send_out_plan(session, OPS_CARGO, now=NOW)

    lines = _flow(composed, OPS_FLOW)
    assert lines and all(item.priced for item in lines)
    assert len({item.cost_per_mwh for item in lines}) == 1
    unloaded = plan.delivered_mwh + plan.gas_in_kind_mwh
    assert lines[0].cost_per_mwh >= 30.0 * unloaded / plan.delivered_mwh - 1e-6
    assert _said(composed.assumptions, "Rotterdam terminal", NAME)


def test_a_cargo_that_has_berthed_is_not_costed(engine) -> None:
    later = NOW + timedelta(days=1)
    with Session(engine) as session:
        _name_cargo(
            session,
            OPS_CARGO,
            discharge_terminal="Rotterdam",
            terminal_hub="TTF",
            window_start="2026-11-15",
            window_end="2026-11-25",
        )
        composed = whole_book.compose(session, now=later)

    lines = _flow(composed, OPS_FLOW)
    assert lines and all(not item.priced for item in lines)
    assert _said(composed.left_out, "Rotterdam terminal", "the cargo has berthed")


def test_a_cancelled_cargo_counts_the_cost_saved(engine) -> None:
    change = [{"kind": "cancel", "target": f"in:{FLOW}"}]
    with Session(engine) as session:
        bare = asking.answer(whole_book.compose(session, now=NOW), changes=change)
        _name_cargo(session)
        composed = whole_book.compose(session, now=NOW)
        found = asking.answer(composed, changes=change)

    (cargo,) = _flow(composed, FLOW)
    cost = cargo.cost_per_mwh * cargo.maximum_mwh
    assert bare["asked"]["changes"][0]["priced"] is False
    assert found["asked"]["changes"][0]["priced"] is True
    # Without the cargo the plan loses its gas and saves what it costs.
    assert bare["impact"]["amount"] < 0
    assert found["impact"]["amount"] == pytest.approx(bare["impact"]["amount"] + cost, abs=2.0)


def test_a_cargo_priced_on_a_hub_index_not_published_yet_is_open_to_that_hub(engine) -> None:
    with Session(engine) as session:
        _name_cargo(
            session,
            price_formula="hub",
            hub_index="ZTP day-ahead",
            constant=-1.0,
            fixed_price=None,
        )
        composed = whole_book.compose(session, now=NOW)

    (cargo,) = _flow(composed, FLOW)
    assert cargo.priced
    # Its price moves with ZTP until the index is published: the hedge rows count it.
    assert [item for item in composed.indexed if item["flow"] == FLOW] == [
        {"side": "in", "flow": FLOW, "day": cargo.day.isoformat(), "hub": "ZTP", "weight": 1.0}
    ]
    assert _said(composed.assumptions, NAME, "ZTP day-ahead index, not published yet")
