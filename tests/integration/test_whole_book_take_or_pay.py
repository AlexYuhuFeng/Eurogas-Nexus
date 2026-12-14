"""The whole-book plan keeps a contract's take-or-pay share over its period (WB-20).

A tender records the share of its daily quantity the firm is obliged to lift over its period.
The plan holds that share over its gas days together, not day by day: a take may dip on the
gas days where that pays and stand on the others, as long as the takes add up. What the
period's gas days before the plan lifted less or more than the share comes from the delivery
record and is spread evenly over the rest of the period; a record with a gas day missing is
not guessed at. An outage the contract excuses relieves the share, and a share the gas days
cannot carry is said, not priced: no charge for a shortfall is on record.
"""

from __future__ import annotations

import importlib.util
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.application import whole_book_what_if as asking
from eurogas_nexus.application.whole_book_steps import steps_now
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import ContractDeliveryRecord
from eurogas_nexus.optimization.whole_book import floor_owed, optimise
from tests.integration.whole_book_pricing import month_priced  # noqa: F401

#: Set on the month's price for the gas days after tomorrow (``whole_book_pricing``).
pytestmark = pytest.mark.usefixtures("month_priced")

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)
DAYS = tuple(TODAY + timedelta(days=offset) for offset in range(14))
#: The tender in force runs from 1 Nov to the end of February: 16 gas days before the plan,
#: 104 from the plan's first gas day on, 14 of them in the plan.
PERIOD_START = date(2026, 11, 1)
PART = 14 / 104
CONTRACT = "demo-tender-skarv"
TENDER = f"contract:{CONTRACT}"
NAME = "Skarv West tender"
#: 17,000 th/d; its swing is 13,600 to 20,400 th/d; the firm lifts at least 90% of it.
DCQ, LEAST, MOST, SHARE = 498.221, 398.577, 597.865, 448.399


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_take_or_pay", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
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
    """The seeded tender (an NBP supply with a daily swing) with its period begun on 1 Nov."""

    from eurogas_nexus.db.models import UpstreamResourceContractRecord
    from eurogas_nexus.domain.contracts import kinds

    row = session.get(UpstreamResourceContractRecord, CONTRACT)
    terms = kinds.parse_terms(
        "UPSTREAM_TENDER", {**row.kind_terms, "period_start": "2026-11-01", **changes}
    )
    base = kinds.derive_base_fields("UPSTREAM_TENDER", terms)
    row.kind_terms = kinds.canonical_terms(terms)
    row.gas_year = base["gas_year"]
    row.contract_price_gbp_mwh = base["contract_price_gbp_mwh"]
    session.commit()


def _delivered(
    session, mwh: float, *, days: int = 16, allocated: bool = True, start: date = PERIOD_START
) -> None:
    """The tender's delivery record: ``mwh`` on each of the first ``days`` of its period."""

    for offset in range(days):
        session.add(
            ContractDeliveryRecord(
                contract_id=CONTRACT,
                gas_day=start + timedelta(days=offset),
                nominated_mwh=mwh,
                allocated_mwh=mwh if allocated else None,
                source_system="TEST",
                source_reference="test:deliveries",
                updated_at_utc=NOW,
            )
        )
    session.commit()


def _floor(composed):
    (floor,) = composed.book.floors
    return floor


def _plan(composed) -> list[float]:
    best = optimise(composed.book).best
    return [round(dict(day.takes).get(TENDER, 0.0), 3) for day in best.days]


def _said(composed) -> list[str]:
    return [
        text
        for text in composed.assumptions
        if text.startswith(NAME) and ("oblige" in text or "that share" in text)
    ]


def test_the_share_is_held_over_the_plans_gas_days_together(engine) -> None:
    with Session(engine) as session:
        _tender_in_force(session)
        _delivered(session, SHARE)
        composed = whole_book.compose(session, now=NOW)

    # Each gas day may be taken down to the contract's least: the share is no day's floor.
    takes = {i.day: i for i in composed.book.inflows if i.inflow_id == TENDER}
    assert (takes[DAYS[1]].minimum_mwh, takes[DAYS[1]].maximum_mwh) == (LEAST, MOST)
    floor = _floor(composed)
    assert (floor.inflow_id, floor.first_day, floor.last_day) == (TENDER, DAYS[0], DAYS[-1])
    assert (floor.per_day_mwh, floor.outage_relieves) == (SHARE, True)
    assert floor.carried_mwh == pytest.approx(0.0, abs=0.01)
    assert _said(composed) == [
        f"{NAME}: its takes from 17 Nov to 30 Nov add up to at least 6,278 MWh, which keeps "
        "the firm at the 90% of its daily quantity the contract obliges it to lift over its "
        "period."
    ]
    # The take costs a little more than NBP pays on every gas day, most of all tomorrow. Today
    # is nominated; tomorrow dips to the contract's least, and so do the last six gas days:
    # together the takes stand at the share. Gas days priced alike dip from the last one back.
    assert _plan(composed) == [DCQ, LEAST, *[DCQ] * 6, *[LEAST] * 6]
    assert sum(_plan(composed)) == pytest.approx(14 * SHARE, abs=0.01)


def test_a_take_stops_dipping_where_the_share_is_reached(engine) -> None:
    with Session(engine) as session:
        # The period ends tomorrow: no later gas day can make up for tomorrow's dip.
        _tender_in_force(session, period_end="2026-11-18")
        # 16 gas days at 445.274 MWh: 50 MWh behind the share, to make up by tomorrow.
        _delivered(session, 445.274)
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
        steps = steps_now(composed, result, cost=True)["steps"]
        _title, body = whole_book.message(composed, result, simulated=True)

    floor = _floor(composed)
    assert (floor.first_day, floor.last_day) == (DAYS[0], DAYS[1])
    assert floor.carried_mwh == pytest.approx(50.0, abs=0.001)
    assert _said(composed) == [
        f"{NAME}: its takes from 17 Nov to 18 Nov add up to at least 947 MWh, which keeps the "
        "firm at the 90% of its daily quantity the contract obliges it to lift over its "
        "period. Its takes before 17 Nov ran 50 MWh behind that share."
    ]
    # Today's take is nominated, so tomorrow's dips only as far as the share lets it.
    plan = [round(dict(day.takes).get(TENDER, 0.0), 3) for day in result.best.days]
    assert plan[:3] == [DCQ, pytest.approx(2 * SHARE + 50.0 - DCQ, abs=0.002), 0.0]
    (step,) = [row for row in steps if row["kind"] == "take"]
    assert (step["day"], step["mwh"]) == ("2026-11-18", pytest.approx(448.577, abs=0.002))
    assert step["capped_by"] == {"code": "obligation", "mwh": pytest.approx(946.798, abs=0.002)}
    assert step["costed"] and step["needed"] is False and step["worth"] > 0
    assert (
        "- Take 449 MWh under Skarv West tender, 18 Nov (498 MWh scheduled; its swing allows "
        "399 to 598); capped by the share the contract obliges the firm to lift"
    ) in body


def test_a_take_the_share_lifts_above_its_schedule_says_so(engine) -> None:
    with Session(engine) as session:
        _tender_in_force(session, period_end="2026-11-18")
        # 16 gas days at 440 MWh: 134 MWh behind, more than tomorrow's schedule makes up.
        _delivered(session, 440.0)
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
        steps = steps_now(composed, result, cost=True)["steps"]

    owed = 2 * SHARE + 16 * (SHARE - 440.0)
    plan = [round(dict(day.takes).get(TENDER, 0.0), 3) for day in result.best.days]
    assert plan[:2] == [DCQ, pytest.approx(owed - DCQ, abs=0.002)]
    (step,) = [row for row in steps if row["kind"] == "take"]
    assert step["mwh"] > step["scheduled_mwh"]
    assert step["capped_by"] == {"code": "obligation", "mwh": pytest.approx(owed, abs=0.002)}
    # Left at its schedule the takes would not reach the share: no plan holds without it.
    assert step["needed"] is True


def test_takes_that_ran_ahead_give_the_plans_gas_days_their_part_of_the_room(engine) -> None:
    with Session(engine) as session:
        _tender_in_force(session)
        _delivered(session, DCQ)
        composed = whole_book.compose(session, now=NOW)

    ahead = 16 * (DCQ - SHARE)
    assert _floor(composed).carried_mwh == pytest.approx(-ahead * PART, abs=0.01)
    assert _said(composed) == [
        f"{NAME}: its takes from 17 Nov to 30 Nov add up to at least 6,170 MWh, which keeps "
        "the firm at the 90% of its daily quantity the contract obliges it to lift over its "
        "period. Its takes before 17 Nov ran 797 MWh ahead of that share, used evenly over "
        "the rest of its period: 107 MWh in these gas days."
    ]
    # Room for eight dips and a little of a ninth: tomorrow's, then from the last gas day back.
    plan = _plan(composed)
    assert plan[:6] == [DCQ, LEAST, *[DCQ] * 4] and plan[7:] == [LEAST] * 7
    assert LEAST < plan[6] < DCQ
    assert sum(plan) == pytest.approx(14 * SHARE - ahead * PART, abs=0.01)


def test_a_shortfall_before_the_plan_leaves_less_room_to_dip(engine) -> None:
    with Session(engine) as session:
        _tender_in_force(session)
        _delivered(session, 400.0)
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)

    behind = 16 * (SHARE - 400.0)
    assert _floor(composed).carried_mwh == pytest.approx(behind * PART, abs=0.01)
    assert _said(composed) == [
        f"{NAME}: its takes from 17 Nov to 30 Nov add up to at least 6,382 MWh, which keeps "
        "the firm at the 90% of its daily quantity the contract obliges it to lift over its "
        "period. Its takes before 17 Nov ran 774 MWh behind that share, made up evenly over "
        "the rest of its period: 104 MWh in these gas days."
    ]
    # The 774 MWh are not all made up in two weeks: the plan's gas days carry 104 of them,
    # which leaves room for five dips and most of a sixth.
    plan = [round(dict(day.takes)[TENDER], 3) for day in result.best.days]
    assert plan[:9] == [DCQ, LEAST, *[DCQ] * 7] and plan[10:] == [LEAST] * 4
    assert LEAST < plan[9] < DCQ
    assert sum(plan) == pytest.approx(14 * SHARE + behind * PART, abs=0.01)


def test_a_shortfall_at_the_end_of_the_period_lifts_the_takes_above_their_schedule(
    engine,
) -> None:
    with Session(engine) as session:
        # The period ends on 20 Nov: what ran behind is all due in the plan.
        _tender_in_force(session, period_end="2026-11-20")
        _delivered(session, 430.0)
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)

    owed = 4 * SHARE + 16 * (SHARE - 430.0)
    assert _said(composed) == [
        f"{NAME}: its takes from 17 Nov to 20 Nov add up to at least 2,088 MWh, which keeps "
        "the firm at the 90% of its daily quantity the contract obliges it to lift over its "
        "period. Its takes before 17 Nov ran 294 MWh behind that share."
    ]
    # Tomorrow's take still dips (it costs the most over NBP); the two gas days after it make
    # up for that and for the shortfall, the last of them first.
    plan = [round(dict(day.takes).get(TENDER, 0.0), 3) for day in result.best.days]
    assert plan[:2] == [DCQ, LEAST] and plan[3:] == [MOST, *[0.0] * 10]
    assert plan[2] == pytest.approx(owed - DCQ - LEAST - MOST, abs=0.01)
    # Tomorrow's dip is at the contract's least: the share is not what stops it.
    steps = steps_now(composed, result, cost=False)["steps"]
    (step,) = [row for row in steps if row["kind"] == "take"]
    assert (step["day"], step["capped_by"]["code"]) == ("2026-11-18", "contract_least")


def test_a_share_the_gas_days_cannot_carry_is_said_and_the_plan_still_stands(engine) -> None:
    with Session(engine) as session:
        # In force since 1 Sep with nothing lifted: 77 gas days behind.
        _tender_in_force(session, period_start="2026-09-01")
        _delivered(session, 0.0, days=77, start=date(2026, 9, 1))
        composed = whole_book.compose(session, now=NOW)
        late = _said(composed)
        # The same at the end of a period: what is left is not lifted at all.
        _tender_in_force(session, period_start="2026-09-01", period_end="2026-11-20")
        ending = whole_book.compose(session, now=NOW)

    behind = 77 * SHARE
    asked, most = floor_owed(composed.book, _floor(composed))
    assert asked == pytest.approx(14 * SHARE + behind * PART, abs=0.01)
    assert most == pytest.approx(DCQ + 13 * MOST, abs=0.01)
    assert late == [
        f"{NAME}: its takes from 17 Nov to 30 Nov add up to at least 8,270 MWh, which keeps "
        "the firm at the 90% of its daily quantity the contract obliges it to lift over its "
        "period. Its takes before 17 Nov ran 34,527 MWh behind that share, made up evenly "
        "over the rest of its period: 4,648 MWh in these gas days.",
        f"{NAME}: its most to 30 Nov leaves 2,655 MWh of that share to make up later in its "
        "period.",
    ]
    assert _plan(composed) == [DCQ, *[MOST] * 13]
    assert _said(ending)[-1] == (
        f"{NAME}: its most to 20 Nov leaves 34,029 MWh of that share not lifted by the end of "
        "its period."
    )
    assert _plan(ending) == [DCQ, *[MOST] * 3, *[0.0] * 10]


@pytest.mark.parametrize("allocated", [True, False])
def test_a_gas_day_counts_as_allocated_or_else_as_nominated(engine, allocated) -> None:
    with Session(engine) as session:
        _tender_in_force(session)
        _delivered(session, 430.0, allocated=allocated)
        composed = whole_book.compose(session, now=NOW)

    assert _floor(composed).carried_mwh == pytest.approx(16 * (SHARE - 430.0) * PART, abs=0.01)


def test_a_record_with_a_gas_day_missing_is_not_guessed_at(engine) -> None:
    with Session(engine) as session:
        _tender_in_force(session)
        _delivered(session, 400.0, days=15)
        composed = whole_book.compose(session, now=NOW)

    assert _floor(composed).carried_mwh == 0.0
    assert _said(composed) == [
        f"{NAME}: its takes before 17 Nov are not all on record, so the share the contract "
        "obliges the firm to lift is counted from that gas day.",
        f"{NAME}: its takes from 17 Nov to 30 Nov add up to at least 6,278 MWh, which keeps "
        "the firm at the 90% of its daily quantity the contract obliges it to lift over its "
        "period.",
    ]


def test_a_contract_with_no_share_or_none_above_its_least_has_no_floor(engine) -> None:
    with Session(engine) as session:
        _tender_in_force(session, offtake_obligation_pct=None)
        free = whole_book.compose(session, now=NOW)
        # 80% of the daily quantity is the swing's least: every gas day already keeps it.
        _tender_in_force(session, offtake_obligation_pct=80)
        least = whole_book.compose(session, now=NOW)

    for composed in (free, least):
        assert composed.book.floors == ()
        assert _said(composed) == []
        assert _plan(composed) == [DCQ, *[LEAST] * 13]


def test_the_tender_before_its_period_has_no_floor(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)

    assert composed.book.floors == ()


def _outage(composed, first: date, last: date):
    after, _told = asking.changed(
        composed,
        [
            {
                "kind": "outage",
                "target": f"in:{TENDER}",
                "first_day": first.isoformat(),
                "last_day": last.isoformat(),
                "available_pct": 0,
            }
        ],
    )
    return after


def test_an_outage_the_contract_excuses_relieves_the_share(engine) -> None:
    with Session(engine) as session:
        _tender_in_force(session)
        _delivered(session, SHARE)
        excused = whole_book.compose(session, now=NOW)
        _tender_in_force(session, field_outage_force_majeure=False)
        owed = whole_book.compose(session, now=NOW)

    # The field is out for the plan's last six gas days.
    first, last = DAYS[8], DAYS[13]
    assert _floor(excused).outage_relieves and not _floor(owed).outage_relieves
    relieved = _outage(excused, first, last)
    asked, _most = floor_owed(relieved.book, _floor(relieved))
    assert asked == pytest.approx(8 * SHARE, abs=0.01)
    # Excused: the eight gas days left owe only their own share, so tomorrow still dips and
    # the later ones dip as far as their own share lets them.
    plan = _plan(relieved)
    assert plan[8:] == [0.0] * 6
    assert plan[1] == LEAST
    assert sum(plan) == pytest.approx(8 * SHARE, abs=0.01)
    # Not excused: the gas days left make up for the outage as far as they can.
    held = _outage(owed, first, last)
    asked, most = floor_owed(held.book, _floor(held))
    assert asked == pytest.approx(14 * SHARE, abs=0.01)
    assert most == pytest.approx(DCQ + 7 * MOST, abs=0.01)
    assert _plan(held) == [DCQ, *[MOST] * 7, *[0.0] * 6]


def test_a_changed_delivery_record_replans_the_book(engine) -> None:
    def digest(session) -> str:
        return whole_book.book_event(session, now_utc=NOW).payload["lines_digest"]

    with Session(engine) as session:
        idle = digest(session)
        # A record for a contract whose period has not begun is no change of the book.
        _delivered(session, SHARE, days=15)
        assert digest(session) == idle
        _tender_in_force(session)
        open_record = digest(session)
        _delivered_day = ContractDeliveryRecord(
            contract_id=CONTRACT,
            gas_day=PERIOD_START + timedelta(days=15),
            nominated_mwh=SHARE,
            allocated_mwh=None,
            source_system="TEST",
            source_reference="test:deliveries",
            updated_at_utc=NOW,
        )
        session.add(_delivered_day)
        session.commit()
        whole = digest(session)
        _delivered_day.allocated_mwh = 430.0
        session.commit()
        corrected = digest(session)

    # The last gas day nominated, then its allocation in: each changes what the plan owes.
    assert len({idle, open_record, whole, corrected}) == 4


def test_ending_the_contract_leaves_the_share_of_the_gas_days_it_still_delivers(engine) -> None:
    with Session(engine) as session:
        _tender_in_force(session, ending_notice_days=5, ending_fee=20000)
        _delivered(session, SHARE)
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
        rows = whole_book.endings(composed, result)

    # The plan without the contract from the gas day its notice runs out is still a plan.
    (row,) = [item for item in rows if item["contract"] == CONTRACT]
    assert (row["first_day"], row["notice_days"]) == ("2026-11-22", 5)
    # The five gas days it still delivers owe their own share between them.
    ended = replace(
        composed.book,
        inflows=tuple(
            item
            for item in composed.book.inflows
            if item.inflow_id != TENDER or item.day < date(2026, 11, 22)
        ),
    )
    asked, _most = floor_owed(ended, _floor(composed))
    assert asked == pytest.approx(5 * SHARE, abs=0.01)
    plan = [round(dict(day.takes).get(TENDER, 0.0), 3) for day in optimise(ended).best.days]
    assert plan[:3] == [DCQ, LEAST, DCQ] and plan[4:] == [LEAST, *[0.0] * 9]
    assert plan[3] == pytest.approx(5 * SHARE - 2 * DCQ - 2 * LEAST, abs=0.01)
