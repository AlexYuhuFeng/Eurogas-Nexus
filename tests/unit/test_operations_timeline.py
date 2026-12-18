"""Operations' rolling timeline (web client stage 2): every flow per hub and gas day, no sums.

The read composes the gas-day lines, the hub balances and the checklist; it stores nothing and
sends nothing. These tests run it on the seeded demo desk.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import eurogas_nexus.db.models  # noqa: F401  (registers every table)
from eurogas_nexus.application.caller import Caller
from eurogas_nexus.application.operations_timeline import (
    DEFAULT_DAYS,
    MAX_DAYS,
    TRACKED_DAYS,
    operations_timeline,
)
from eurogas_nexus.db.base import Base
from eurogas_nexus.security import portfolio_scope
from eurogas_nexus.security.identity import AuthenticatedPrincipal

SEED = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "seed_demo_desk.py"
NOW = datetime(2026, 11, 7, 7, tzinfo=UTC)


def _caller(*scopes: str) -> Caller:
    return Caller(
        AuthenticatedPrincipal(
            principal_id="p-analyst",
            name="analyst",
            principal_type="USER",
            role="ANALYST",
            status="ACTIVE",
            data_scopes=scopes,
            roles=("ANALYST",),
        )
    )


@pytest.fixture
def desk(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{tmp_path / 'desk.sqlite'}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "true")
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    spec = importlib.util.spec_from_file_location("seed_demo_desk", SEED)
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    with Session(engine) as session:
        seed.seed(session, NOW)
        session.commit()
    return engine


def _timeline(engine, caller, days=DEFAULT_DAYS):
    with Session(engine) as session:
        return operations_timeline(session, caller, now=NOW, days=days)


def test_every_flow_per_hub_and_day_in_the_hubs_unit_with_statuses_on_tracked_days(desk):
    data = _timeline(desk, _caller("DEMO", "BOOKS:*"))
    assert [day["gas_day"] for day in data["days"]][:2] == ["2026-11-07", "2026-11-08"]
    assert len(data["days"]) == DEFAULT_DAYS
    assert [day["tracked"] for day in data["days"]] == [True] * TRACKED_DAYS + [False] * (
        DEFAULT_DAYS - TRACKED_DAYS)
    assert data["populated"] is True
    hubs = {hub["hub"]: hub for hub in data["hubs"]}
    # NBP first, in therms a day; the continent in MWh a day.
    assert data["hubs"][0]["hub"] == "NBP"
    assert hubs["NBP"]["unit"] == "th/d"
    assert all(hub["unit"] == "MWh/d" for name, hub in hubs.items() if name != "NBP")
    tracked = {day["gas_day"] for day in data["days"] if day["tracked"]}
    statuses = 0
    for hub in data["hubs"]:
        assert hub["rows"], hub["hub"]
        for row in hub["rows"]:
            assert row["group"] in {"entry", "send_out", "storage", "other", "trades"}
            for day, cell in row["days"].items():
                assert cell["quantity"]["unit"] == hub["unit"], (hub["hub"], row["key"])
                # Signed into the hub: in is positive, out negative.
                if row["direction"] == "in":
                    assert cell["quantity"]["mwh"] >= 0
                else:
                    assert cell["quantity"]["mwh"] <= 0
                if cell["status"] is not None:
                    statuses += 1
                    assert day in tracked
                    assert cell["status"]["status"] in data["statuses"]
        # One balance per hub and gas day; never a total across hubs or days.
        assert len({day["gas_day"] for day in hub["days"]}) == len(hub["days"])
    assert statuses > 0
    text = json.dumps(data)
    assert '"total' not in text
    assert data["execution"].startswith("none")


def test_days_are_bounded_and_a_caller_without_books_reads_an_empty_timeline(desk, monkeypatch):
    assert len(_timeline(desk, _caller("DEMO", "BOOKS:*"), days=99)["days"]) == MAX_DAYS
    assert len(_timeline(desk, _caller("DEMO", "BOOKS:*"), days=1)["days"]) == TRACKED_DAYS
    monkeypatch.setenv(portfolio_scope.ISOLATION_ENV, "true")
    portfolio_scope.set_request_scope(("DEMO", "BOOKS:BOOK:SOMEONE-ELSES"))
    try:
        empty = _timeline(desk, _caller("DEMO", "BOOKS:BOOK:SOMEONE-ELSES"))
    finally:
        portfolio_scope._current.set(None)
    assert empty["populated"] is False
    assert empty["empty"]["code"] == "no_flows"
    assert all(not hub["rows"] for hub in empty["hubs"])


def test_the_route_serves_the_read_and_refuses_an_out_of_range_window(desk):
    from eurogas_nexus.api.app import create_app

    client = TestClient(create_app())
    response = client.get("/api/desk/operations/timeline", params={"days": 3})
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["data"]["days"]) == 3
    assert body["meta"]["source_references"] == ["runtime-postgresql:desk-operations-timeline"]
    assert client.get("/api/desk/operations/timeline", params={"days": 1}).status_code == 422
    assert client.get("/api/desk/operations/timeline", params={"days": 15}).status_code == 422


# ---------------------------------------------------------------- review round 1


def _add(engine, *rows):
    with Session(engine) as session:
        for row in rows:
            session.add(row)
        session.commit()


def _hub(data, name):
    return next(hub for hub in data["hubs"] if hub["hub"] == name)


def test_two_lines_of_one_flow_on_a_day_keep_their_own_rows_refs_and_flags(desk):
    """Item 6: lines with different references are never summed into one cell."""

    from eurogas_nexus.db.models import GasDayScheduleLineRecord

    day = NOW.date()
    _add(desk, *[GasDayScheduleLineRecord(
        line_id=line_id, gas_day=day, hub="NBP", book_id="demo-uk-nbp", direction="out",
        kind="export", label="Split export", point="Split", counterparty=None,
        contract_id=None, quantity_mwh=mwh, source_system="TEST", source_reference="t",
        simulated=simulated, updated_at_utc=NOW) for line_id, mwh, simulated in (
        ("t-split-a", 100.0, False), ("t-split-b", 40.0, True))])
    nbp = _hub(_timeline(desk, _caller("DEMO", "BOOKS:*")), "NBP")
    rows = [row for row in nbp["rows"] if row["label"] == "Split export"]
    cells = {row["days"][day.isoformat()]["ref"]: row for row in rows}
    assert set(cells) == {"schedule:t-split-a", "schedule:t-split-b"}
    assert len({row["key"] for row in rows}) == 2
    a, b = cells["schedule:t-split-a"], cells["schedule:t-split-b"]
    assert a["days"][day.isoformat()]["quantity"]["mwh"] == -100.0
    assert b["days"][day.isoformat()]["quantity"]["mwh"] == -40.0
    assert a["simulated"] is False and b["simulated"] is True
    # Each keeps its own status, read for its own reference.
    assert a["days"][day.isoformat()]["status"]["status"] == "to_send"
    assert b["days"][day.isoformat()]["status"]["status"] == "to_send"
    assert a["days"][day.isoformat()]["basis"] == b["days"][day.isoformat()]["basis"] == \
        "scheduled"


def _agency_case(case_id: str, purchase: bool):
    from eurogas_nexus.db.models.regas_auction import RegasAuctionCaseRecord

    seam = {"booked": False, "hedges": [], "hedges_note": None if purchase else
            "The owner keeps the gas and its price: the desk books no hedge for it.",
            "cargo_purchase": {"counterparty": "Owner Co"} if purchase else None}
    return RegasAuctionCaseRecord(
        case_id=case_id, book_id="demo-nl-ttf", title="Agency slot", terminal_id="demo-gate",
        terminal_name="Rotterdam terminal", hub="TTF", counterparty_id=None,
        counterparty_name="Owner Co", state="won", auction_closes_at_utc=NOW, inputs={},
        version=1, created_by="t", created_at_utc=NOW, updated_by="t", updated_at_utc=NOW,
        position_seam=seam)


def _auction_slot(slot_id: str, case_id: str):
    from eurogas_nexus.db.models.lng_positions import RegasSlotRecord
    from eurogas_quant.market.gas_day import gas_day_start_for_date

    return RegasSlotRecord(
        slot_id=slot_id, terminal_name="Rotterdam terminal", terminal_country="NL",
        terminal_lat=None, terminal_lon=None,
        window_start_utc=gas_day_start_for_date(NOW.date()),
        window_end_utc=gas_day_start_for_date(date(2026, 11, 9)), send_out_gwh_d=2.0,
        energy_gwh=4.0, cargo_id=None, book_id="demo-nl-ttf", source_system="REGAS_AUCTION",
        source_reference=case_id, updated_at_utc=NOW)


def test_an_agency_send_out_is_the_owners_gas_apart_from_the_desk_balance(desk):
    """Item 12: an owner's cargo is shown apart, never netted into the desk's balance or put
    on its sheet; a slot whose cargo the desk buys stays the desk's."""

    before = _hub(_timeline(desk, _caller("DEMO", "BOOKS:*")), "TTF")
    _add(desk, _agency_case("case-agency", purchase=False),
         _auction_slot("slot-agency", "case-agency"),
         _agency_case("case-principal", purchase=True),
         _auction_slot("slot-principal", "case-principal"))
    data = _timeline(desk, _caller("DEMO", "BOOKS:*"))
    ttf = _hub(data, "TTF")
    today = NOW.date().isoformat()
    owner = [row for row in ttf["rows"] if row["ref"] == "lng:slot-agency"]
    desk_row = [row for row in ttf["rows"] if row["ref"] == "lng:slot-principal"]
    assert len(owner) == 1 and owner[0]["whose"] == "owner" and owner[0]["owner"] == "Owner Co"
    assert owner[0]["days"][today]["status"] is None  # never on the instruction sheet
    assert owner[0]["days"][today]["quantity"]["mwh"] == 2000.0
    assert desk_row and desk_row[0]["whose"] == "desk"
    assert desk_row[0]["days"][today]["status"] is not None
    net = {day["gas_day"]: day["net"]["mwh"] for day in ttf["days"]}
    net_before = {day["gas_day"]: day["net"]["mwh"] for day in before["days"]}
    # Only the principal slot's 2,000 MWh enters the desk's net.
    assert round(net[today] - net_before[today], 1) == 2000.0
    assert all(item["ref"] != "lng:slot-agency" for item in data["steps"])


def test_capacity_is_paired_by_facility_id_hub_and_book_and_otherwise_unpaired(desk):
    """Item 8: a booking pairs with the flows through its own facility in its own book, never
    by a shared word; one that nothing links to is listed unpaired."""

    from eurogas_nexus.db.models import CapacityBookingRecord
    from eurogas_nexus.db.models.lng_positions import RegasSlotRecord
    from eurogas_quant.market.gas_day import gas_day_start_for_date

    def booking(booking_id, kind, facility_kind, facility_id, name, direction, book, qty, unit):
        return CapacityBookingRecord(
            booking_id=booking_id, source_system="TEST", external_id=booking_id, book_id=book,
            kind=kind, facility_kind=facility_kind, facility_id=facility_id,
            facility_name=name, operator=None, direction=direction, product="DAY",
            firmness="firm", acquired_via="auction", first_gas_day=NOW.date(),
            last_gas_day=date(2026, 11, 20), quantity=qty, quantity_unit=unit,
            quantity_basis="per_day", price=None, price_unit=None, currency=None,
            counterparty=None, source_reference="t", content_hash="x", recorded_at_utc=NOW,
            updated_at_utc=NOW, released_at_utc=None)

    _add(desk,
         RegasSlotRecord(
             slot_id="slot-gate-today", terminal_name="Rotterdam terminal",
             terminal_country="NL", terminal_lat=None, terminal_lon=None,
             window_start_utc=gas_day_start_for_date(NOW.date()),
             window_end_utc=gas_day_start_for_date(date(2026, 11, 8)), send_out_gwh_d=1.0,
             energy_gwh=1.0, cargo_id=None, book_id="demo-nl-ttf", source_system="DEMO_Sim",
             source_reference="t", updated_at_utc=NOW),
         booking("T:gate", "send_out", "terminal", "demo-gate", "Gate send-out", None,
                 "demo-nl-ttf", 24.0, "GWh/d"),
         # Same terminal, another book: not the NL desk's capacity.
         booking("T:gate-uk", "send_out", "terminal", "demo-gate", "Gate send-out", None,
                 "demo-uk-nbp", 5000.0, "MWh/d"),
         # Shares the word "Rotterdam" but is a point, not the terminal.
         booking("T:word", "entry", "point", "NL-ROTTERDAM-NORTH", "Rotterdam North entry",
                 "ENTRY", "demo-nl-ttf", 100.0, "MWh/d"))
    data = _timeline(desk, _caller("DEMO", "BOOKS:*"))
    ttf = _hub(data, "TTF")
    paired = {item["booking_id"]: item for item in ttf["capacity"]}
    assert "T:gate" in paired and not {"T:gate-uk", "T:word"} & set(paired)
    gate_rows = [row["key"] for row in ttf["rows"] if row["ref"] == "lng:slot-gate-today"]
    assert set(gate_rows) <= set(paired["T:gate"]["rows"])
    today = paired["T:gate"]["per_day"][NOW.date().isoformat()]
    assert today["held"]["mwh"] == 24000.0 and today["held"]["unit"] == "MWh/d"
    assert paired["T:gate"]["held"] == {"value": 24.0, "unit": "GWh/d", "basis": "per_day"}
    unpaired = {item["booking_id"] for item in data["unpaired_capacity"]}
    assert {"T:gate-uk", "T:word"} <= unpaired
