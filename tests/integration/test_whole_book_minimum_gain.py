"""The whole-book plan uses a right kept for later only above the approved minimum gain (WB-24).

Held storage, a contract's swing and its take-or-pay room can be used now or kept for a later,
better moment. The plan holds no view of that later worth: the desk states it as one figure per
MWh, the organisation's approved minimum gain. The plan moves gas into or out of held storage,
or a take off its schedule, only where that earns more than the figure, counts it once on a MWh
that goes in and comes out again or moves from one gas day to another under a contract, and
counts what it comes to against the plan, so a step shows what it earns above the figure. With
none approved nothing is counted and the plan says so.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.application.whole_book_steps import steps_now
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    AssumptionSetRecord,
    AssumptionSetVersionRecord,
    AssumptionValueRecord,
    ContractDeliveryRecord,
)
from eurogas_nexus.domain.valuation.assumptions import (
    ASSUMPTION_CATALOGUE,
    AssumptionValue,
    values_digest,
)
from eurogas_quant.optimization.whole_book import optimise

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)
STORE = "storage:demo-storage-cegh"
CONTRACT = "demo-tender-skarv"
TENDER = f"contract:{CONTRACT}"
KEY = whole_book.MINIMUM_GAIN_KEY


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_minimum_gain", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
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
    return engine


def _approve(session, version: int, gain: str | None, currency: str = "EUR") -> None:
    """The organisation's set, approved after the seeded one: a service speed, and the
    minimum gain where one is given. The set in force is one whole set, so every version
    here holds the same values but for the minimum gain."""

    held = [AssumptionValue(key="lng.speed", value=Decimal("17"), unit="kn", currency=None)]
    if gain is not None:
        held.append(
            AssumptionValue(key=KEY, value=Decimal(gain), unit=f"{currency}/MWh", currency=currency)
        )
    if session.get(AssumptionSetRecord, "test-house") is None:
        session.add(
            AssumptionSetRecord(
                set_id="test-house",
                name="House",
                book_id=None,
                description="Test values.",
                created_by="test",
                created_at_utc=NOW,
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
            created_at_utc=NOW,
            approved_by="test.risk",
            approved_at_utc=NOW + timedelta(minutes=version),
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
                currency=item.currency,
                range_low=None,
                range_high=None,
                note="",
            )
        )
    session.commit()


def _tender_in_force(session) -> None:
    """The seeded tender (an NBP supply with a daily swing) with its period begun on 1 Nov,
    and its takes before the plan on the share the contract obliges the firm to lift."""

    from eurogas_nexus.db.models import UpstreamResourceContractRecord
    from eurogas_nexus.domain.contracts import kinds

    row = session.get(UpstreamResourceContractRecord, CONTRACT)
    terms = kinds.parse_terms("UPSTREAM_TENDER", {**row.kind_terms, "period_start": "2026-11-01"})
    base = kinds.derive_base_fields("UPSTREAM_TENDER", terms)
    row.kind_terms = kinds.canonical_terms(terms)
    row.gas_year = base["gas_year"]
    row.contract_price_gbp_mwh = base["contract_price_gbp_mwh"]
    for offset in range(16):
        session.add(
            ContractDeliveryRecord(
                contract_id=CONTRACT,
                gas_day=date(2026, 11, 1) + timedelta(days=offset),
                nominated_mwh=448.399,
                allocated_mwh=448.399,
                source_system="TEST",
                source_reference="test:deliveries",
                updated_at_utc=NOW,
            )
        )
    session.commit()


def _composed(engine, version: int, gain: str | None, currency: str = "EUR"):
    with Session(engine) as session:
        _approve(session, version, gain, currency)
    with Session(engine) as session:
        return whole_book.compose(session, now=NOW)


def _injected(plan) -> list[float]:
    return [round(sum(mwh for _store, mwh in day.injections), 3) for day in plan.days]


def _moved_takes(composed, plan) -> list[date]:
    scheduled = {
        (item.inflow_id, item.day): item.scheduled_mwh
        for item in composed.book.inflows
        if item.scheduled_mwh is not None
    }
    return [
        day.day
        for day in plan.days
        for flow, mwh in day.takes
        if (flow, day.day) in scheduled and abs(mwh - scheduled[(flow, day.day)]) > 0.5
    ]


def _said(notes) -> list[str]:
    return [text for text in notes if "minimum gain" in text]


def test_the_minimum_gain_is_an_assumption_the_organisation_approves() -> None:
    spec = ASSUMPTION_CATALOGUE[KEY]

    assert (spec.unit, spec.low, spec.high) == ("{ccy}/MWh", Decimal("0"), Decimal("20"))
    assert spec.used_by == "whole-portfolio plan"


def test_with_no_minimum_gain_approved_nothing_is_counted_and_the_plan_says_so(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)

    assert all(store.minimum_gain_per_mwh == 0.0 for store in composed.book.stores)
    assert composed.minimum_gain == {}
    assert "minimum_gain" not in whole_book.given_document(composed)
    assert _said(composed.assumptions) == []
    assert _said(composed.left_out) == [
        "No minimum gain is approved, so the plan uses held storage wherever that earns "
        "anything at all."
    ]
    assert optimise(composed.book).best.money.minimum_gain == 0.0


def test_held_storage_is_used_only_where_it_earns_more_than_the_minimum_gain(engine) -> None:
    free = _composed(engine, 1, None)
    free_plan = optimise(free.book).best
    # With no figure the store is filled at its daily rate on every gas day of the plan.
    assert all(mwh > 0 for mwh in _injected(free_plan))

    composed = _composed(engine, 2, "0.6")
    # The firm's own facility carries the figure; tanks and storage on offer do not.
    gains = {store.store_id: store.minimum_gain_per_mwh for store in composed.book.stores}
    assert gains.pop(STORE) == 0.6
    assert set(gains.values()) <= {0.0}
    assert composed.minimum_gain == {
        "per_mwh": 0.6,
        "value": 0.6,
        "currency": "EUR",
        "source": "House v2",
    }
    assert whole_book.given_document(composed)["minimum_gain"] == composed.minimum_gain
    assert _said(composed.left_out) == []
    (said,) = _said(composed.assumptions)
    assert said.startswith(
        "The plan uses held storage only where a MWh earns more than the approved minimum "
        "gain of 0.6 EUR a MWh (House v2); a MWh put into storage and taken out again "
        "counts it once. The plan's value, and what a step is worth, are what is left after it."
    )

    # Only the weekend (21-22 Nov, its strip quoted below the balance of month) still earns
    # more than 0.60 a MWh: today, tomorrow and the balance-of-month days stay out.
    plan = optimise(composed.book).best
    injected = _injected(plan)
    assert injected[4:6] == _injected(free_plan)[4:6]
    assert not any(injected[:4]) and not any(injected[6:])
    store = next(item for item in composed.book.stores if item.store_id == STORE)
    left = dict(plan.days[-1].stock)[STORE] - store.opening_mwh
    assert plan.money.minimum_gain == pytest.approx(0.3 * (sum(injected) + left), abs=0.01)
    assert 0 < plan.money.minimum_gain < free_plan.value - plan.value

    # A figure no gas day reaches leaves the store as it is, and nothing is counted.
    high = optimise(_composed(engine, 3, "3").book).best
    assert not any(_injected(high)) and high.money.minimum_gain == 0.0


def test_a_step_shows_what_it_earns_above_the_minimum_gain_and_the_notice_says_so(engine) -> None:
    def injecting(composed) -> tuple[dict, str]:
        result = optimise(composed.book)
        now = steps_now(composed, result)
        (row,) = [
            row
            for row in now["steps"]
            if row["kind"] == "inject" and row["day"] == TODAY.isoformat()
        ]
        return row, whole_book.message(composed, result, simulated=True, now=now)[1]

    free, plain = injecting(_composed(engine, 1, None))
    # Every gas day earns more than 0.30 a MWh in the store (the days after tomorrow at the
    # balance of month and the weekend that deliver them): all of it is counted.
    held, body = injecting(_composed(engine, 2, "0.3"))

    assert held["mwh"] == free["mwh"]
    # Half the figure is counted on the MWh at the hub, half on what reaches the stock.
    assert free["worth"] - held["worth"] == pytest.approx(0.3 * held["mwh"], rel=0.01)
    assert "minimum gain" not in plain
    assert (
        "These figures are after the minimum gain of 0.3 EUR a MWh on the storage and take "
        "room the plan uses: EUR 4,102." in body
    )


def test_a_take_leaves_its_schedule_only_above_the_minimum_gain(engine) -> None:
    with Session(engine) as session:
        _tender_in_force(session)
    free = _composed(engine, 1, None)
    assert _said(free.left_out) == [
        "No minimum gain is approved, so the plan uses held storage and a contract's swing "
        "and take-or-pay room wherever that earns anything at all."
    ]
    # With no figure the plan dips the take wherever buying at the hub is a little cheaper.
    assert len(_moved_takes(free, optimise(free.book).best)) >= 2

    composed = _composed(engine, 2, "0.3")
    takes = [item for item in composed.book.inflows if item.inflow_id == TENDER]
    assert {item.minimum_gain_per_mwh for item in takes if item.scheduled_mwh is not None} == {0.3}
    # A take that is no longer a choice carries none.
    assert all(item.minimum_gain_per_mwh == 0.0 for item in takes if item.scheduled_mwh is None)
    (said,) = _said(composed.assumptions)
    assert (
        "a MWh put into storage and taken out again, or a MWh a take gives up on one gas day "
        "and makes up on another, counts it once" in said
    )
    # None of those dips earns 0.30 a MWh: every take stays where it is scheduled.
    plan = optimise(composed.book).best
    assert _moved_takes(composed, plan) == []


def test_a_minimum_gain_in_another_currency_is_converted_or_not_counted(engine) -> None:
    sterling = _composed(engine, 1, "0.25", "GBP")
    gained = sterling.minimum_gain
    assert (gained["value"], gained["currency"]) == (0.25, "GBP")
    assert 0.25 < gained["per_mwh"] < 0.35
    assert (
        next(
            store.minimum_gain_per_mwh for store in sterling.book.stores if store.store_id == STORE
        )
        == gained["per_mwh"]
    )
    assert "minimum gain of 0.25 GBP a MWh (House v1)" in _said(sterling.assumptions)[0]

    # No rate is held for it: nothing is counted, and no figure stands in.
    other = _composed(engine, 2, "1", "NOK")
    assert other.minimum_gain == {}
    assert all(store.minimum_gain_per_mwh == 0.0 for store in other.book.stores)
    assert _said(other.left_out) == [
        "The minimum gain is approved in NOK and no NOK/EUR rate is held, so none is "
        "counted: the plan uses held storage wherever that earns anything at all."
    ]


def test_a_minimum_gain_of_zero_counts_nothing_and_is_not_named_as_missing(engine) -> None:
    composed = _composed(engine, 1, "0")

    assert composed.minimum_gain == {}
    assert _said(composed.assumptions) == _said(composed.left_out) == []
    assert all(store.minimum_gain_per_mwh == 0.0 for store in composed.book.stores)
