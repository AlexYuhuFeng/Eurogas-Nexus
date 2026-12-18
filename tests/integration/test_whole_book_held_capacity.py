"""Held capacity in the whole-book run comes from the imported bookings (WB-11).

A crossing between two neighbouring market areas is held for the least its legs are booked
for in ``capacity_bookings`` (the ETRM's or the booking platform's file). A route record over
the same crossing is the same capacity and is not counted beside the bookings.
"""

from __future__ import annotations

import hashlib
import importlib.util
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import market_event_capture as capture
from eurogas_nexus.application import market_events as outbox
from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import CapacityBookingRecord, OptimizationRunRecord
from eurogas_quant.optimization.whole_book import optimise, result_dict

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)
DAYS = tuple(TODAY + timedelta(days=offset) for offset in range(14))
RECORDED = "route:demo-route-ttf-nbp-bbl"
BOOKED = "route:booked-TTF-NBP-ITP-00063/ITP-00207"
#: At 09:42 UTC a re-nomination still moves the gas day from 12:00 UTC: 17 of its 24 hours.
LEFT = 17 / 24


def _today(scheduled: float, capacity: float) -> float:
    """The most a route scheduled for ``scheduled`` can still flow today."""

    return round(scheduled * (1 - LEFT) + capacity * LEFT, 3)


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_held_capacity", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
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
    with Session(engine) as session:
        _seed_module().seed(session, NOW, history_days=5)
        session.commit()
    return engine


def _booking(
    session,
    booking: str,
    point: str,
    direction: str,
    operator: str | None,
    quantity: float,
    unit: str = "MWh/d",
    *,
    first: date = TODAY,
    last: date = DAYS[-1],
    firmness: str = "FIRM",
    book: str | None = "demo-nl-ttf",
    released: datetime | None = None,
) -> None:
    session.add(
        CapacityBookingRecord(
            booking_id=f"ETRM:{booking}",
            source_system="ETRM",
            external_id=booking,
            book_id=book,
            kind=direction.lower(),
            facility_kind="point",
            facility_id=point,
            facility_name=None,
            operator=operator,
            direction=direction,
            product="MONTHLY",
            firmness=firmness,
            acquired_via="auction",
            first_gas_day=first,
            last_gas_day=last,
            quantity=quantity,
            quantity_unit=unit,
            quantity_basis="per_day",
            price=None,
            price_unit=None,
            currency=None,
            counterparty=None,
            source_reference="import:etrm.capacity_bookings.v1:etrm:test.csv",
            content_hash=hashlib.sha256(booking.encode()).hexdigest(),
            recorded_at_utc=NOW - timedelta(hours=1),
            updated_at_utc=NOW - timedelta(hours=1),
            released_at_utc=released,
        )
    )


def _bbl(session, **entry) -> None:
    """The three legs of TTF to NBP through BBL, each in the unit its operator books in."""

    _booking(session, "exit-julianadorp", "ITP-00063", "EXIT", "GTS", 40_000.0, "kWh/h")
    _booking(session, "bbl-forward", "ITP-00207", "EXIT", "BBL company", 900.0)
    _booking(
        session,
        "entry-bacton",
        "ITP-00207",
        "ENTRY",
        "National Gas TSO",
        800_000.0,
        "kWh/d",
        **entry,
    )
    session.commit()


def _held(composed) -> dict[str, dict[date, float]]:
    out: dict[str, dict[date, float]] = {}
    for link in composed.book.links:
        if link.level == "held":
            out.setdefault(link.link_id, {})[link.day] = link.capacity_mwh
    return out


def test_the_simulated_desk_plans_as_before_with_its_bookings_read(engine) -> None:
    # Its only pipeline booking is an entry at a beach point: no crossing between two hubs.
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
    assert _held(composed) == {RECORDED: dict.fromkeys(DAYS, 660.0)}
    said = " ".join([*composed.left_out, *composed.assumptions])
    assert "booked" not in said and "bookings" not in said


def test_a_crossing_booked_on_every_leg_is_held_for_the_least_of_them(engine) -> None:
    with Session(engine) as session:
        _bbl(session, last=DAYS[9])
        composed = whole_book.compose(session, now=NOW)
        plan = result_dict(optimise(composed.book))["plans"][0]

    # 40,000 kWh/h is 960 MWh/d, the pipeline 900, the entry 800,000 kWh/d: 800 a gas day,
    # and only on the gas days every leg is booked for.
    assert _held(composed) == {BOOKED: dict.fromkeys(DAYS[:10], 800.0)}
    link = next(item for item in composed.book.links if item.link_id == BOOKED)
    assert (link.source, link.target, link.label) == (
        "TTF",
        "NBP",
        "TTF to NBP booked at Bacton (BBL)",
    )
    # The route record over the same crossing is the same capacity: said, not added.
    assert (
        "TTF -> BBL -> NBP: the imported capacity bookings cover this crossing; the plan "
        "takes them as the capacity held."
    ) in composed.assumptions
    # The schedule that flowed on the route record is this crossing's schedule now.
    assert {
        "route": "booked-TTF-NBP-ITP-00063/ITP-00207",
        "label": "TTF to NBP booked at Bacton (BBL)",
        "day": TODAY.isoformat(),
        "mwh": 400.0,
    } in composed.replaced
    # The best plan flows the crossing to what is booked, on the gas days it is booked for:
    # today for the hours left, on top of what its schedule has already flowed.
    flows = {day["day"]: dict(day["flows"]).get(BOOKED) for day in plan["days"]}
    assert flows[TODAY.isoformat()] == _today(400.0, 800.0) == 683.333
    assert flows[DAYS[1].isoformat()] == 800.0
    assert all(flows[day.isoformat()] is None for day in DAYS[10:])


def test_the_step_on_a_booked_crossing_carries_its_schedule_and_its_limit(engine) -> None:
    with Session(engine) as session:
        _bbl(session)
        capture.capture(session, now_utc=NOW, kinds=capture.KINDS)
        session.commit()
        outbox.process(session, whole_book.CONSUMER_NAME, now_utc=NOW, limit=5000)
        session.commit()
        (run,) = (
            session.query(OptimizationRunRecord)
            .filter(OptimizationRunRecord.optimization_type == whole_book.OPTIMIZATION_TYPE)
            .all()
        )
        steps = {
            (row["kind"], row["where"], row["day"]): row
            for row in run.output_snapshot["now"]["steps"]
        }
    flow = steps[("flow", BOOKED, TODAY.isoformat())]
    assert (flow["mwh"], flow["scheduled_mwh"]) == (683.333, 400.0)
    assert flow["capped_by"] == {"code": "hours_left", "mwh": 683.333}
    assert flow["label"] == "TTF to NBP booked at Bacton (BBL)"
    later = steps[("flow", BOOKED, DAYS[1].isoformat())]
    assert (later["mwh"], later["scheduled_mwh"]) == (800.0, 400.0)
    assert later["capped_by"] == {"code": "held", "mwh": 800.0}


def test_a_booking_imported_or_released_runs_the_book_again(engine) -> None:
    def deliver(session, now, kinds=capture.KINDS):
        capture.capture(session, now_utc=now, kinds=kinds)
        session.commit()
        summary = outbox.process(session, whole_book.CONSUMER_NAME, now_utc=now, limit=5000)
        session.commit()
        return summary

    def runs(session):
        return (
            session.query(OptimizationRunRecord)
            .filter(OptimizationRunRecord.optimization_type == whole_book.OPTIMIZATION_TYPE)
            .order_by(OptimizationRunRecord.created_at_utc)
            .all()
        )

    with Session(engine) as session:
        deliver(session, NOW)
        assert len(runs(session)) == 1
        # Nothing changed: no run.
        assert deliver(session, NOW + timedelta(minutes=1), kinds=("book",))["claimed"] == 0

        _bbl(session)
        summary = deliver(session, NOW + timedelta(minutes=3), kinds=("book",))
        assert summary["claimed"] == 1 and summary["result"]["status"] == "recorded"
        second = runs(session)[1]
        assert second.input_snapshot["trigger"] == "book.changed book:gas-days"
        flows = dict(second.output_snapshot["plans"][0]["days"][0]["flows"])
        assert flows[BOOKED] == _today(400.0, 800.0)

        entry = session.get(CapacityBookingRecord, "ETRM:entry-bacton")
        entry.released_at_utc = NOW + timedelta(minutes=4)
        session.commit()
        summary = deliver(session, NOW + timedelta(minutes=6), kinds=("book",))
        assert summary["claimed"] == 1
        third = runs(session)[2]
        assert dict(third.output_snapshot["plans"][0]["days"][0]["flows"]) == {
            RECORDED: _today(400.0, 660.0)
        }


def test_the_book_a_booking_serves_is_a_book_of_the_run(engine) -> None:
    with Session(engine) as session:
        session.query(CapacityBookingRecord).delete()
        _booking(session, "exit", "ITP-00063", "EXIT", "GTS", 500.0, book="demo-capacity")
        _booking(session, "pipe", "ITP-00207", "EXIT", "BBL company", 500.0, book=None)
        _booking(session, "entry", "ITP-00207", "ENTRY", "National Gas TSO", 500.0, book=None)
        session.commit()
        composed = whole_book.compose(session, now=NOW)
    assert _held(composed) == {BOOKED: dict.fromkeys(DAYS, 500.0)}
    assert "demo-capacity" in composed.books


def test_a_crossing_booked_on_part_only_is_named_and_not_held(engine) -> None:
    with Session(engine) as session:
        _booking(session, "exit-julianadorp", "ITP-00063", "EXIT", "GTS", 900.0)
        _booking(session, "bbl-forward", "ITP-00207", "EXIT", "BBL company", 900.0)
        session.commit()
        composed = whole_book.compose(session, now=NOW)
    assert _held(composed) == {RECORDED: dict.fromkeys(DAYS, 660.0)}
    assert (
        "TTF to NBP booked at Bacton (BBL): capacity is booked on part of the crossing only "
        "(not booked: entry at Bacton (BBL) (National Gas TSO)); not planned as held"
    ) in composed.left_out


def test_capacity_that_is_not_firm_or_is_released_is_not_held(engine) -> None:
    with Session(engine) as session:
        _booking(session, "exit", "ITP-00063", "EXIT", "GTS", 900.0)
        _booking(session, "pipe", "ITP-00207", "EXIT", "BBL company", 900.0)
        _booking(
            session,
            "entry",
            "ITP-00207",
            "ENTRY",
            "National Gas TSO",
            900.0,
            firmness="INTERRUPTIBLE",
        )
        session.commit()
        composed = whole_book.compose(session, now=NOW)
        assert BOOKED not in _held(composed)
        assert (
            "ITP-00207: the capacity booked is not firm; not planned as held" in composed.left_out
        )

        entry = session.get(CapacityBookingRecord, "ETRM:entry")
        entry.firmness = "FIRM"
        session.commit()
        assert _held(whole_book.compose(session, now=NOW)) == {BOOKED: dict.fromkeys(DAYS, 900.0)}

        entry.released_at_utc = NOW - timedelta(minutes=5)
        session.commit()
        assert _held(whole_book.compose(session, now=NOW)) == {RECORDED: dict.fromkeys(DAYS, 660.0)}


def test_bookings_in_the_other_direction_hold_the_other_crossing(engine) -> None:
    with Session(engine) as session:
        _booking(session, "exit", "ITP-00207", "EXIT", "National Gas TSO", 300.0)
        _booking(session, "pipe", "ITP-00207", "ENTRY", "BBL company", 300.0)
        _booking(session, "entry", "ITP-00063", "ENTRY", "GTS", 250.0)
        session.commit()
        composed = whole_book.compose(session, now=NOW)
    held = _held(composed)
    # The route record runs the other way: it stays beside the booked crossing.
    assert held == {
        RECORDED: dict.fromkeys(DAYS, 660.0),
        "route:booked-NBP-TTF-ITP-00207/ITP-00063": dict.fromkeys(DAYS, 250.0),
    }
