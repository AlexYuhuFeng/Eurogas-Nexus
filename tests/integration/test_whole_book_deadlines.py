"""The whole-book plan reads the clock (WB-17).

A gas day closes in steps: the day-ahead nomination deadline, then the last re-nomination.
The plan reads the cut-offs Gas days shows (the windows the firm declares for a market area,
else the network code's defaults) and asks for nothing a passed cut-off has closed: a take
nominated the day before stays as scheduled once that deadline has passed, today's take moves
only for the hours a re-nomination handed in now still changes, and no hub trade is planned
for a gas day whose last re-nomination has passed. Each step to take now carries the cut-off
it is handed in by, and a cut-off that passes re-plans the book.

Today's route flows, send-out and storage moves keep what their schedule has already flowed
and move only for the hours left; a plan that differs from the one last told only by asking
less of today is kept for the desk to read and not told again.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.application.whole_book_steps import steps_now
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models.storage_nomination import NominationWindowMasterRecord
from eurogas_nexus.optimization.whole_book import optimise

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)
TOMORROW = TODAY + timedelta(days=1)
#: Tomorrow's day-ahead nomination deadline: 14:00 CET on 17 Nov.
DEADLINE = datetime(2026, 11, 17, 13, 0, tzinfo=UTC)
#: Today's last re-nomination: three hours before the gas day ends at 05:00 UTC.
LAST = datetime(2026, 11, 18, 2, 0, tzinfo=UTC)
TENDER = "contract:demo-tender-skarv"
NAME = "Skarv West tender"
BBL = "route:demo-route-ttf-nbp-bbl"
CAVERN = "storage:demo-storage-cegh"


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_deadlines", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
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


def _tender_in_force(session, **changes) -> None:
    """The seeded tender (an NBP supply with a daily swing) with its period begun."""

    from eurogas_nexus.db.models import UpstreamResourceContractRecord
    from eurogas_nexus.domain.contracts import kinds

    row = session.get(UpstreamResourceContractRecord, "demo-tender-skarv")
    terms = kinds.parse_terms(
        "UPSTREAM_TENDER", {**row.kind_terms, "period_start": "2026-11-01", **changes}
    )
    base = kinds.derive_base_fields("UPSTREAM_TENDER", terms)
    row.kind_terms = kinds.canonical_terms(terms)
    row.gas_year = base["gas_year"]
    row.contract_price_gbp_mwh = base["contract_price_gbp_mwh"]
    session.commit()


def _takes(composed) -> dict[date, tuple]:
    return {
        item.day: (item.minimum_mwh, item.scheduled_mwh, item.maximum_mwh)
        for item in composed.book.inflows
        if item.inflow_id == TENDER
    }


def _steps(composed) -> list[dict]:
    return steps_now(composed, optimise(composed.book), cost=False)["steps"]


def _left(composed) -> dict[tuple[str, str], tuple[float, float | None]]:
    """What the clock leaves each route and store of today: the least and the most."""

    assert all(item.day == TODAY for item in composed.book.bounds)
    return {
        (item.target, item.target_id): (item.minimum_mwh, item.maximum_mwh)
        for item in composed.book.bounds
    }


def test_a_day_ahead_take_stays_as_scheduled_once_its_deadline_has_passed(engine) -> None:
    with Session(engine) as session:
        _tender_in_force(session)
        before = whole_book.compose(session, now=DEADLINE - timedelta(minutes=1))
        after = whole_book.compose(session, now=DEADLINE)

    # Up to the deadline tomorrow's take is a choice inside the swing; from it on it stands.
    assert _takes(before)[TOMORROW] == (448.399, 498.221, 597.865)
    assert _takes(after)[TOMORROW] == (498.221, None, 498.221)
    # The day after is still ahead of its own deadline.
    assert _takes(after)[TOMORROW + timedelta(days=1)] == (448.399, 498.221, 597.865)
    assert (
        f"{NAME}: nominated the day before, and the deadline for 18 Nov has passed, so that "
        "day's take stays as scheduled."
    ) in after.assumptions
    assert (
        f"{NAME}: the take is planned between 448 and 598 MWh a day (19 Nov to 30 Nov), its swing."
    ) in after.assumptions


def test_todays_take_moves_only_for_the_hours_a_renomination_still_changes(engine) -> None:
    with Session(engine) as session:
        _tender_in_force(session, nomination="within_day", offtake_obligation_pct=None)
        morning = whole_book.compose(session, now=NOW)
        on_the_hour = whole_book.compose(session, now=datetime(2026, 11, 17, 10, 0, tzinfo=UTC))
        late = whole_book.compose(session, now=LAST - timedelta(minutes=1))
        closed = whole_book.compose(session, now=LAST)

    def moves(composed) -> float:
        least, scheduled, most = _takes(composed)[TODAY]
        assert most - scheduled == pytest.approx(scheduled - least, abs=0.002)
        return (most - scheduled) / (597.865 - 498.221)

    # Handed in at 09:42 a re-nomination joins the 10:00 cycle and moves the flow from 12:00,
    # two hours on: 17 of the gas day's 24 hours. On the hour it joins that hour's cycle.
    assert moves(morning) == pytest.approx(17 / 24, abs=1e-4)
    assert moves(on_the_hour) == pytest.approx(17 / 24, abs=1e-4)
    # One minute before the last re-nomination the 02:00 cycle moves the last hour only.
    assert moves(late) == pytest.approx(1 / 24, abs=1e-4)
    # From the last re-nomination on today's take is not a choice.
    assert _takes(closed)[TODAY] == (498.221, None, 498.221)
    assert (
        f"{NAME}: the last re-nomination for today has passed, so today's take stays as scheduled."
    ) in closed.assumptions
    # A within-day take for tomorrow is still a choice past tomorrow's day-ahead deadline.
    assert _takes(closed)[TOMORROW] == (398.577, 498.221, 597.865)


def test_no_trade_is_planned_at_a_hub_past_the_gas_days_last_renomination(engine) -> None:
    with Session(engine) as session:
        open_ = whole_book.compose(session, now=LAST - timedelta(minutes=1))
        closed = whole_book.compose(session, now=LAST)

    def hubs(composed, day) -> set[str]:
        return {item.node for item in composed.book.markets if item.day == day}

    assert hubs(open_, TODAY) == hubs(open_, TOMORROW) != set()
    assert hubs(closed, TODAY) == set()
    assert hubs(closed, TOMORROW) == hubs(open_, TOMORROW)
    assert (
        "TTF: the last re-nomination for 17 Nov has passed; no trade planned, and what is "
        "open there goes to cash-out"
    ) in closed.left_out
    assert not any("last re-nomination" in text for text in open_.left_out)
    # The plan still holds: today's gas days are planned around what stands.
    result = optimise(closed.book)
    assert not any(day.buys or day.sells for day in result.best.days if day.day == TODAY)


def test_each_step_carries_the_cut_off_it_is_handed_in_by(engine) -> None:
    with Session(engine) as session:
        _tender_in_force(session)
        composed = whole_book.compose(session, now=NOW)
        document = whole_book.given_document(composed)
    steps = _steps(composed)

    # A hub trade is done by the gas day's last re-nomination; a booking has no time read.
    trades = [row for row in steps if row["kind"] in ("buy", "sell")]
    assert trades
    for row in trades:
        day = date.fromisoformat(row["day"])
        last = LAST + (day - TODAY)
        assert (row["by"]["key"], row["by"]["at_utc"]) == ("last_renomination", last.isoformat())
        assert row["by"]["basis"] == "assumption"
        assert "Regulation 312/2014" in row["by"]["source"]
    assert all(row["by"] is None for row in steps if row["kind"].startswith("book"))
    # A take nominated the day before is handed in by tomorrow's nomination deadline.
    takes = [row for row in steps if row["kind"] == "take"]
    assert [row["day"] for row in takes] == [TOMORROW.isoformat()]
    assert (takes[0]["by"]["key"], takes[0]["by"]["at_utc"]) == (
        "nomination",
        DEADLINE.isoformat(),
    )
    # The run keeps the cut-offs it read for the gas days that have a schedule.
    assert sorted(document["cutoffs"])[:2] == ["CEGH:2026-11-17", "CEGH:2026-11-18"]
    assert document["cutoffs"]["NBP:2026-11-18"]["next"]["at_utc"] == DEADLINE.isoformat()
    assert document["cutoffs"]["NBP:2026-11-17"]["next"]["key"] == "last_renomination"
    assert any(
        text.startswith("Each step carries its hub's nomination cut-off")
        for text in composed.assumptions
    )


def test_a_declared_window_replaces_the_default_last_renomination(engine) -> None:
    with Session(engine) as session:
        # The firm declares one re-nomination window for Great Britain, closing 22:00 UTC.
        session.add(
            NominationWindowMasterRecord(
                window_id="gb-evening",
                name="Evening re-nomination",
                country="GB",
                opens_at=time(6),
                closes_at=time(22),
                maximum_change_mwh=None,
                maximum_change_pct=None,
                valid_from_utc=datetime(2026, 1, 1, tzinfo=UTC),
                valid_to_utc=None,
                source_system="desk",
                source_reference="test window",
                active=True,
                created_at_utc=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
        session.commit()
        _tender_in_force(session)
        evening = datetime(2026, 11, 17, 22, 0, tzinfo=UTC)
        composed = whole_book.compose(session, now=NOW)
        closed = whole_book.compose(session, now=evening)

    cut = composed.cutoffs["NBP:2026-11-17"]["last"]
    assert (cut["key"], cut["name"], cut["basis"]) == ("window", "Evening re-nomination", "held")
    assert cut["at_utc"] == evening.isoformat()
    # The day-ahead deadline ahead of the declared window is still the network code's.
    ahead = composed.cutoffs["NBP:2026-11-18"]["next"]
    assert (ahead["key"], ahead["basis"], ahead["at_utc"]) == (
        "nomination",
        "assumption",
        DEADLINE.isoformat(),
    )
    # NBP closes for today at the declared window; the other hubs at the default.
    today = {item.node for item in closed.book.markets if item.day == TODAY}
    assert "NBP" not in today and "TTF" in today
    assert _takes(closed)[TOMORROW] == (498.221, None, 498.221)


def test_a_cut_off_that_passes_is_a_change_of_the_book(engine) -> None:
    def digest(session, now: datetime) -> str:
        return whole_book.book_event(session, now_utc=now).payload["lines_digest"]

    with Session(engine) as session:
        morning = digest(session, NOW)
        # Time alone changes nothing until a cut-off passes.
        assert digest(session, DEADLINE - timedelta(minutes=1)) == morning
        afternoon = digest(session, DEADLINE)
        assert afternoon != morning
        assert digest(session, LAST - timedelta(minutes=1)) == afternoon
        assert digest(session, LAST) != afternoon


def _told(session) -> int:
    from eurogas_nexus.db.models import NotificationOutboxRecord

    return (
        session.query(NotificationOutboxRecord)
        .filter(NotificationOutboxRecord.dedupe_key.like("whole_book:%"))
        .count()
    )


def _stored_flow(session, day: date) -> dict:
    run = whole_book.latest(session)
    return next(
        row
        for row in run.output_snapshot["now"]["steps"]
        if row["kind"] == "flow" and row["day"] == day.isoformat()
    )


def test_a_step_whose_cut_off_moved_is_kept_and_not_told_again(engine) -> None:
    def flow_by(session, day: date) -> tuple[str, str]:
        step = _stored_flow(session, day)
        return step["by"]["key"], step["by"]["at_utc"]

    with Session(engine) as session:
        first = whole_book.rerun(session, trigger="test", now=NOW)
        session.commit()
        assert (first["status"], first["notified"]) == ("recorded", True)
        # Tomorrow's flow is handed in by tomorrow's day-ahead nomination; today's counts
        # from the next re-nomination cycle, the next full hour.
        assert flow_by(session, TOMORROW) == ("nomination", DEADLINE.isoformat())
        assert flow_by(session, TODAY) == ("cycle", "2026-11-17T10:00:00+00:00")
        # Time alone keeps the plan the desk reads, within the hour.
        soon = whole_book.rerun(session, trigger="test", now=NOW + timedelta(minutes=5))
        assert soon["status"] == "unchanged"
        # Past the deadline the plan is kept with the cut-offs now ahead, and not told.
        after = whole_book.rerun(session, trigger="test", now=DEADLINE + timedelta(minutes=1))
        session.commit()
        assert (after["status"], after["decision"], after["notified"]) == (
            "recorded",
            "duplicate",
            False,
        )
        assert flow_by(session, TOMORROW) == (
            "last_renomination",
            (LAST + timedelta(days=1)).isoformat(),
        )
        assert flow_by(session, TODAY) == ("cycle", "2026-11-17T14:00:00+00:00")
        assert _told(session) == 1
        again = whole_book.rerun(session, trigger="test", now=DEADLINE + timedelta(minutes=5))
        assert again["status"] == "unchanged"


def test_todays_flows_and_storage_moves_keep_what_has_flowed_and_move_for_the_hours_left(
    engine,
) -> None:
    with Session(engine) as session:
        morning = whole_book.compose(session, now=NOW)
        later = whole_book.compose(session, now=datetime(2026, 11, 17, 11, 5, tzinfo=UTC))

    # Handed in at 09:42 a re-nomination moves the flow from 12:00: 7 of the 24 hours of the
    # 400 MWh scheduled on the route have flowed, and the 660 held carry the other 17.
    assert _left(morning)[("link", BBL)] == (116.667, 584.167)
    # At 11:05 it moves the flow from 14:00: 9 hours have flowed and 15 are left.
    assert _left(later)[("link", BBL)] == (150.0, 562.5)
    # Nothing is scheduled at the storage: its daily rates for the hours left.
    assert _left(morning)[("injection", CAVERN)] == (0.0, 708.333)
    assert _left(morning)[("withdrawal", CAVERN)] == (0.0, 850.0)
    # New capacity for today is offered for those hours only.
    offered = [
        link for link in morning.book.links if link.day == TODAY and link.level == "capacity"
    ]
    assert offered
    for link in offered:
        most = round(link.capacity_mwh * 17 / 24, 3)
        assert _left(morning)[("link", link.link_id)] == (0.0, most)
    assert any(
        text.startswith("Today's route flows, send-out and storage moves keep the part of")
        for text in morning.assumptions
    )

    steps = {(row["kind"], row["day"]): row for row in _steps(morning)}
    today, tomorrow = steps[("flow", TODAY.isoformat())], steps[("flow", TOMORROW.isoformat())]
    assert (today["mwh"], today["scheduled_mwh"]) == (584.167, 400.0)
    assert today["capped_by"] == {"code": "hours_left", "mwh": 584.167}
    assert (tomorrow["mwh"], tomorrow["capped_by"]) == (660.0, {"code": "held", "mwh": 660.0})
    injected = steps[("inject", TODAY.isoformat())]
    assert (injected["mwh"], injected["capped_by"]) == (
        708.333,
        {"code": "hours_left", "mwh": 708.333},
    )
    assert steps[("inject", TOMORROW.isoformat())]["capped_by"] == {"code": "rate", "mwh": 1000.0}


def test_nothing_is_asked_of_a_gas_day_past_its_last_renomination(engine) -> None:
    with Session(engine) as session:
        closed = whole_book.compose(session, now=LAST + timedelta(minutes=30))

    # The route's schedule stands; nothing else of today can still move.
    left = _left(closed)
    assert left.pop(("link", BBL)) == (400.0, 400.0)
    assert left and set(left.values()) == {(0.0, 0.0)}
    result = optimise(closed.book)
    today = result.best.days[0]
    assert today.day == TODAY and today.flows == ((BBL, 400.0),)
    assert not (today.buys or today.sells or today.injections or today.withdrawals)
    steps = _steps(closed)
    assert steps and not any(row["day"] == TODAY.isoformat() for row in steps)


def test_a_plan_that_only_asks_less_of_today_is_kept_and_not_told_again(engine) -> None:
    later = datetime(2026, 11, 17, 11, 5, tzinfo=UTC)
    with Session(engine) as session:
        first = whole_book.rerun(session, trigger="test", now=NOW)
        session.commit()
        assert (first["status"], first["notified"]) == ("recorded", True)
        assert _stored_flow(session, TODAY)["mwh"] == 584.167

        # Two re-nomination cycles on, today's steps move less; the rest is the same plan.
        shrunk = whole_book.rerun(session, trigger="test", now=later)
        session.commit()
        assert (shrunk["status"], shrunk["decision"], shrunk["notified"]) == (
            "recorded",
            "duplicate",
            False,
        )
        assert shrunk["digest"] != first["digest"]
        assert _stored_flow(session, TODAY)["mwh"] == 562.5
        stored = whole_book.latest(session).output_snapshot
        assert stored["today"]["day"] == TODAY.isoformat()
        assert stored["today"]["moves"][f"flow:{BBL}"] == 162.5
        assert _told(session) == 1

        # A change to the rest of the plan is told as before: the tender's period begins,
        # and tomorrow's take is a step.
        _tender_in_force(session)
        changed = whole_book.rerun(session, trigger="test", now=later + timedelta(minutes=5))
        session.commit()
        assert (changed["status"], changed["decision"], changed["notified"]) == (
            "recorded",
            "notified",
            True,
        )
        assert _told(session) == 2


def test_a_changed_line_that_asks_less_of_today_is_still_told(engine) -> None:
    from eurogas_nexus.db.models import GasDayScheduleLineRecord

    later = datetime(2026, 11, 17, 11, 5, tzinfo=UTC)
    with Session(engine) as session:
        first = whole_book.rerun(session, trigger="test", now=NOW)
        session.commit()
        assert first["notified"] is True
        sold = whole_book.latest(session).output_snapshot["today"]["moves"]["sell:NBP"]

        # The customer takes 80 MWh more today: less is left to sell at NBP. No step of
        # today's asks for more and the rest of the plan is the same, but it is not the
        # hours gone that moved the plan: with the hours as they were, the book gives
        # another plan than the one told.
        line = session.get(GasDayScheduleLineRecord, "demo-gd-20261117-uk-offtake")
        line.quantity_mwh = float(line.quantity_mwh) + 80.0
        session.commit()
        changed = whole_book.rerun(session, trigger="test", now=later)
        session.commit()
        assert (changed["status"], changed["decision"], changed["notified"]) == (
            "recorded",
            "notified",
            True,
        )
        moves = whole_book.latest(session).output_snapshot["today"]["moves"]
        assert moves["sell:NBP"] < sold - 80.0
        assert _told(session) == 2


def test_a_step_of_todays_that_asks_for_more_than_the_plan_last_told_is_told(engine) -> None:
    with Session(engine) as session:
        whole_book.rerun(session, trigger="test", now=NOW)
        session.commit()
        # The plan last told asked less of the route today than the next one will.
        told = whole_book.latest(session)
        moves = dict(told.output_snapshot["today"]["moves"]) | {f"flow:{BBL}": 100.0}
        told.output_snapshot = told.output_snapshot | {
            "today": {"day": TODAY.isoformat(), "moves": moves}
        }
        session.commit()

        more = whole_book.rerun(
            session, trigger="test", now=datetime(2026, 11, 17, 11, 5, tzinfo=UTC)
        )
        session.commit()
        assert (more["status"], more["decision"], more["notified"]) == (
            "recorded",
            "notified",
            True,
        )
        assert _told(session) == 2
