"""A what-if on the whole book (WB-10), on the seeded desk.

The desk names a change (a line of the book goes, arrives later, a route or a supply is out)
and what the plan may use; the book is planned without and with it and the answer is the
difference and the steps that answer it. Nothing is stored or told.
"""

from __future__ import annotations

import contextvars
import importlib.util
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.application import whole_book_what_if as asking
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    NotificationOutboxRecord,
    OptimizationRunRecord,
    ValuationSnapshotRecord,
)
from eurogas_nexus.optimization.whole_book import optimise

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)
DAYS = tuple(TODAY + timedelta(days=offset) for offset in range(14))
HALDOR = "contract:demo-haldor-24"
BBL = "route:demo-route-ttf-nbp-bbl"
# At 09:42 UTC, 7 of the gas day's 24 hours no longer move: that part of the route's
# scheduled 400 MWh has flowed whatever is asked.
FLOWED = round(400.0 * 7 / 24, 3)
CARGO = "cargo:demo-lng-a"


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_what_if", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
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
    # The seeded prices are simulated: the firm's worker reads them only with demo marks on.
    monkeypatch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "1")
    with Session(engine) as session:
        _seed_module().seed(session, NOW, history_days=5)
        session.commit()
    return engine


@pytest.fixture()
def composed(engine):
    with Session(engine) as session:
        return whole_book.compose(session, now=NOW)


def _late_cargo(engine):
    with Session(engine) as session:
        _seed_module().seed_lng_disruption_case(session, NOW)
        session.commit()
        return whole_book.compose(session, now=NOW)


def _steps(found, *statuses):
    return [step for step in found["plan"]["now"]["steps"] if step["status"] in statuses]


def test_the_book_says_what_can_be_asked(composed) -> None:
    offered = asking.choices(composed)

    assert offered["days"] == [day.isoformat() for day in DAYS]
    assert offered["hubs"] == sorted({market.node for market in composed.book.markets})
    assert offered["books"] == ["demo-nl-ttf", "demo-uk-nbp"]
    assert offered["fixed"] == ["trades", "capacity", "takes"]
    lines = {row["target"]: row for row in offered["lines"]}
    assert lines[f"in:{HALDOR}"] == {
        "target": f"in:{HALDOR}",
        "side": "in",
        "kind": "contract",
        "label": "Haldor supply (Easington)",
        "at": "NBP",
        "book": "demo-uk-nbp",
        "first_day": DAYS[0].isoformat(),
        "last_day": DAYS[-1].isoformat(),
        "mwh": 2400.0 * 14,
    }
    assert {row["side"] for row in offered["lines"]} == {"in", "out"}
    # Every line and route of the book can be named, each once; held routes come first.
    assert (
        len(lines)
        == len(offered["lines"])
        == len(
            {("in", item.inflow_id) for item in composed.book.inflows}
            | {("out", item.outflow_id) for item in composed.book.outflows}
        )
    )
    held = offered["routes"][0]
    assert (held["target"], held["label"], held["level"]) == (
        f"link:{BBL}",
        "TTF -> BBL -> NBP",
        "held",
    )
    assert (held["from"], held["to"], held["mwh_per_day"]) == ("TTF", "NBP", 660.0)
    assert len(offered["routes"]) == len({link.link_id for link in composed.book.links})


def test_a_cancelled_supply_is_what_the_plan_without_it_comes_to(composed) -> None:
    found = asking.answer(composed, changes=[{"kind": "cancel", "target": f"in:{HALDOR}"}])

    book = composed.book
    before = optimise(book).best
    without = optimise(
        replace(
            book,
            inflows=tuple(item for item in book.inflows if item.inflow_id != HALDOR),
            restrictions=tuple(item for item in book.restrictions if item.target_id != HALDOR),
        )
    ).best
    assert found["before"]["value"] == round(before.value, 2)
    assert found["after"]["value"] == round(without.value, 2)
    assert found["before"]["key"] == before.key and found["after"]["key"] == without.key
    assert found["impact"]["amount"] == pytest.approx(without.value - before.value, abs=0.01)
    assert found["impact"]["short_mwh"] == pytest.approx(
        without.short_mwh - before.short_mwh, abs=0.001
    )
    assert found["limits_cost"] is None
    assert found["asked"] == {
        "changes": [
            {
                "kind": "cancel",
                "target": f"in:{HALDOR}",
                "label": "Haldor supply (Easington)",
                "priced": True,
                "first_day": DAYS[0].isoformat(),
                "last_day": DAYS[-1].isoformat(),
                "mwh": 33600.0,
            }
        ],
        "limits": {"hubs": None, "books": None, "fixed": []},
    }
    # The plan with the change reads as a plan does: its steps to take now are marked
    # against the plan without the change, and the outage on the supply went with it.
    plan = found["plan"]
    assert plan["days"] == [day.isoformat() for day in DAYS] and plan["currency"] == "EUR"
    assert plan["plans"][0]["value"] == round(without.value, 2)
    assert {item["restriction_id"] for item in plan["restrictions"]} == {"outage:demo-umm-2"}
    assert plan["now"]["days"] == [DAYS[0].isoformat(), DAYS[1].isoformat()]
    assert {step["status"] for step in plan["now"]["steps"]} <= {"new", "changed", "same"}
    moved = _steps(found, "new", "changed")
    assert moved and all(step["costed"] for step in moved)
    # NBP is short of the supply now: the sale there is gone or smaller, or gas is bought.
    at_nbp = [step for step in moved if step["where"] == "NBP"]
    sold = [step for step in found["gone"] if (step["kind"], step["where"]) == ("sell", "NBP")]
    assert at_nbp or sold
    assert set(plan) >= {"now", "plans", "restrictions", "assumptions", "left_out", "simulated"}
    assert "endings" not in plan and "trigger" not in plan


def test_a_cancel_from_a_later_gas_day_keeps_the_days_before(composed) -> None:
    after, (told,) = asking.changed(
        composed,
        [{"kind": "cancel", "target": f"in:{HALDOR}", "from_day": DAYS[2].isoformat()}],
    )

    assert sorted(item.day for item in after.book.inflows if item.inflow_id == HALDOR) == [
        DAYS[0],
        DAYS[1],
    ]
    assert (told["first_day"], told["last_day"], told["mwh"]) == (
        DAYS[2].isoformat(),
        DAYS[-1].isoformat(),
        2400.0 * 12,
    )
    # The outage on it holds on the days the supply is still there, and no longer after.
    caps = [item for item in after.book.restrictions if item.target_id == HALDOR]
    assert caps and all(item.last_day <= DAYS[1] for item in caps)
    assert len(caps) < len([i for i in composed.book.restrictions if i.target_id == HALDOR])
    # A delivery can be cancelled as a supply can.
    sale = "trade:demo-etrm-ald-1"
    after, (told,) = asking.changed(composed, [{"kind": "cancel", "target": f"out:{sale}"}])
    assert not [item for item in after.book.outflows if item.outflow_id == sale]
    assert told["label"] == "Aldermoor Energy plc" and told["mwh"] == 600.0 * 14


def test_an_assumed_outage_caps_a_held_route_and_is_costed(composed) -> None:
    out = [DAYS[0], DAYS[1], DAYS[2]]
    found = asking.answer(
        composed,
        changes=[
            {
                "kind": "outage",
                "target": f"link:{BBL}",
                "first_day": out[0].isoformat(),
                "last_day": out[-1].isoformat(),
                "available_pct": 0,
            }
        ],
    )

    (told,) = found["asked"]["changes"]
    assert told == {
        "kind": "outage",
        "target": f"link:{BBL}",
        "label": "TTF -> BBL -> NBP",
        "first_day": out[0].isoformat(),
        "last_day": out[-1].isoformat(),
        "available_pct": 0.0,
        # Today the outage takes what the 17 hours left could still carry, not the 7 hours
        # of the route's scheduled 400 that have already flowed.
        "mwh": round(660.0 * 17 / 24, 3) + 660.0 * 2,
    }
    best = found["plan"]["plans"][0]
    flows = {
        (row["day"], row["last_day"]): row["mwh"] for row in best["flows"] if row["route"] == BBL
    }
    assert flows == {
        (DAYS[0].isoformat(), DAYS[0].isoformat()): FLOWED,
        (DAYS[3].isoformat(), DAYS[-1].isoformat()): 660.0,
    }
    assert found["impact"]["amount"] < 0
    assumed = next(
        item for item in found["plan"]["restrictions"] if item["restriction_id"] == "what-if:1"
    )
    assert assumed["label"] == "TTF -> BBL -> NBP, assumed" and assumed["source"] == "what-if"
    # The outage costs the plan what the question's answer says it does.
    assert assumed["costed"] and assumed["cost"] == pytest.approx(
        -found["impact"]["amount"], abs=0.01
    )
    # The route is still a step to take now: today it keeps what has flowed and no more,
    # and tomorrow nothing flows on it.
    today, ahead = [step for step in _steps(found, "changed") if step["where"] == BBL]
    assert (today["kind"], today["day"], today["mwh"]) == ("flow", DAYS[0].isoformat(), FLOWED)
    assert today["capped_by"] == {"code": "hours_left", "mwh": FLOWED}
    assert (ahead["kind"], ahead["day"], ahead["mwh"]) == ("flow", DAYS[1].isoformat(), 0.0)
    # Half an outage on a supply, for one gas day.
    after, (told,) = asking.changed(
        composed,
        [{"kind": "outage", "target": "in:contract:demo-brae-10", "available_pct": 50}],
    )
    (cap,) = [item for item in after.book.restrictions if item.restriction_id == "what-if:1"]
    assert (cap.target, cap.first_day, cap.last_day, cap.maximum_mwh) == (
        "inflow",
        DAYS[0],
        DAYS[0],
        500.0,
    )
    assert told["mwh"] == 500.0 and told["priced"] is True


def test_a_delayed_line_moves_and_what_passes_the_plans_end_leaves_it(composed) -> None:
    after, (told,) = asking.changed(
        composed, [{"kind": "delay", "target": f"in:{HALDOR}", "days": 3}]
    )

    days = sorted(item.day for item in after.book.inflows if item.inflow_id == HALDOR)
    assert days == list(DAYS[3:])
    assert told == {
        "kind": "delay",
        "target": f"in:{HALDOR}",
        "label": "Haldor supply (Easington)",
        "priced": True,
        "days": 3,
        "mwh": 33600.0,
        "after_plan_mwh": 7200.0,
    }
    # Every other line is as it was.
    assert [i for i in after.book.inflows if i.inflow_id != HALDOR] == [
        i for i in composed.book.inflows if i.inflow_id != HALDOR
    ]
    found = asking.answer(
        composed, changes=[{"kind": "delay", "target": f"in:{HALDOR}", "days": 3}]
    )
    assert found["after"]["value"] == round(optimise(after.book).best.value, 2)


def test_limits_alone_are_costed_against_the_plan_without_them(composed) -> None:
    found = asking.answer(composed, limits={"hubs": ["NBP"]})

    open_plan = optimise(composed.book).best
    assert found["before"]["value"] == round(open_plan.value, 2)
    assert found["asked"] == {
        "changes": [],
        "limits": {"hubs": ["NBP"], "books": None, "fixed": []},
    }
    trades = [
        step for step in found["plan"]["plans"][0]["actions"] if step["kind"] in ("buy", "sell")
    ]
    assert trades and {step["where"] for step in trades} == {"NBP"}
    assert found["impact"]["amount"] <= 0 and found["limits_cost"] is None
    # Trades the open plan makes at other hubs are steps this plan no longer asks for.
    assert {step["where"] for step in found["gone"] if step["kind"] in ("buy", "sell")} - {"NBP"}

    # With a change too, both sides keep the limits and what the limits cost is said apart.
    both = asking.answer(
        composed,
        changes=[{"kind": "cancel", "target": f"in:{HALDOR}"}],
        limits={"hubs": ["NBP"]},
    )
    assert both["before"]["value"] == found["after"]["value"]
    assert both["limits_cost"]["amount"] == found["impact"]["amount"]
    assert both["impact"]["amount"] == pytest.approx(
        both["after"]["value"] - both["before"]["value"], abs=0.01
    )


def test_what_is_left_alone_is_not_a_step_of_the_plan(composed) -> None:
    no_trades = asking.answer(composed, limits={"fixed": ["trades"]})
    kinds = {step["kind"] for plan in no_trades["plan"]["plans"] for step in plan["actions"]}
    assert not kinds & {"buy", "sell"}

    no_capacity = asking.limited(composed, fixed=["capacity"])
    assert {link.level for link in no_capacity.book.links} == {"held"}
    assert {link.level for link in composed.book.links} == {"held", "capacity"}
    found = asking.answer(composed, limits={"fixed": ["capacity", "trades"]})
    assert [plan["key"] for plan in found["plan"]["plans"]] == ["held"]
    assert found["asked"]["limits"]["fixed"] == ["capacity", "trades"]


def test_takes_left_as_nominated_do_not_move(engine) -> None:
    from eurogas_nexus.db.models import UpstreamResourceContractRecord
    from eurogas_nexus.domain.contracts import kinds

    tender = "contract:demo-tender-skarv"
    with Session(engine) as session:
        row = session.get(UpstreamResourceContractRecord, "demo-tender-skarv")
        terms = kinds.parse_terms(
            "UPSTREAM_TENDER", {**row.kind_terms, "period_start": "2026-11-01"}
        )
        base = kinds.derive_base_fields("UPSTREAM_TENDER", terms)
        row.kind_terms = kinds.canonical_terms(terms)
        row.gas_year = base["gas_year"]
        row.contract_price_gbp_mwh = base["contract_price_gbp_mwh"]
        session.commit()
        composed = whole_book.compose(session, now=NOW)

    swing = [item for item in composed.book.inflows if item.inflow_id == tender]
    nominated = [item for item in swing if item.scheduled_mwh is not None]
    assert nominated and any(item.minimum_mwh < item.maximum_mwh for item in nominated)
    held = asking.limited(composed, fixed=["takes"])
    for item, was in zip(
        [item for item in held.book.inflows if item.inflow_id == tender], swing, strict=True
    ):
        if was.scheduled_mwh is None:
            # A gas day with no nomination yet has nothing to leave as nominated.
            assert item == was
            continue
        assert item.minimum_mwh == item.maximum_mwh == was.scheduled_mwh
        assert item.scheduled_mwh is None
    found = asking.answer(composed, limits={"fixed": ["takes"]})
    assert all(plan["takes"] == [] for plan in found["plan"]["plans"])
    assert not [step for step in found["plan"]["now"]["steps"] if step["kind"] == "take"]


def test_only_the_named_books_lines_are_planned(composed) -> None:
    uk = asking.limited(composed, books=["demo-uk-nbp"])

    assert {item.book_id for item in uk.book.inflows} == {"demo-uk-nbp"}
    assert {item.book_id for item in uk.book.outflows} <= {"demo-uk-nbp", ""}
    kept = {item.inflow_id for item in uk.book.inflows}
    assert all(item.target_id in kept for item in uk.book.restrictions if item.target == "inflow")
    assert len(uk.book.restrictions) < len(composed.book.restrictions)
    # The routes, the stores and the markets are the firm's: they stay.
    assert uk.book.links == composed.book.links and uk.book.stores == composed.book.stores
    found = asking.answer(composed, limits={"books": ["demo-uk-nbp"]})
    assert found["after"]["value"] == round(optimise(uk.book).best.value, 2)


def test_a_cancelled_cargo_takes_its_terminal_out_of_the_plan(engine) -> None:
    composed = _late_cargo(engine)
    (terminal,) = composed.terminals
    assert terminal["label"] == "Zeebrugge terminal"

    found = asking.answer(composed, changes=[{"kind": "cancel", "target": f"in:{CARGO}"}])

    (told,) = found["asked"]["changes"]
    # What the cargo costs is not held, so it is not in the plan's money: the answer says so.
    assert told["priced"] is False and told["mwh"] == pytest.approx(974106.375)
    # The gas days said are the ones the line is gone from: a cargo's one gas day.
    assert told["first_day"] == told["last_day"] == DAYS[8].isoformat()
    after, _told = asking.changed(composed, [{"kind": "cancel", "target": f"in:{CARGO}"}])
    assert after.terminals == []
    gone = set(terminal["links"]) | set(terminal["stores"])
    assert not gone & {link.link_id for link in after.book.links}
    assert not gone & {store.store_id for store in after.book.stores}
    assert all(plan["send_out"] == [] for plan in found["plan"]["plans"])
    # The send-out and the storage the plan before booked at the terminal are no step now.
    assert {step["where"] for step in found["gone"] if step["kind"].startswith("book")} >= {
        "offer:demo-d1-send",
        "offer:demo-d1-store",
    }

    # A cargo two gas days later lands with less of its slot left: gas has no place.
    late = asking.answer(composed, changes=[{"kind": "delay", "target": f"in:{CARGO}", "days": 2}])
    assert late["asked"]["changes"][0]["after_plan_mwh"] == 0.0
    assert late["impact"]["unplaced_mwh"] > 0 and late["impact"]["amount"] < 0
    # An outage on the terminal's own send-out is answered by booking more of what is offered.
    out = asking.answer(
        composed,
        changes=[
            {
                "kind": "outage",
                "target": "link:sendout:demo-d1-zee",
                "first_day": DAYS[8].isoformat(),
                "last_day": DAYS[9].isoformat(),
                "available_pct": 50,
            }
        ],
    )
    assert out["impact"]["amount"] < 0
    assert [
        step
        for step in _steps(out, "new", "changed")
        if step["where"].startswith("offer:") and step["ahead"]
    ]


def test_a_contract_with_terms_for_ending_it_says_what_ending_costs(engine) -> None:
    from eurogas_nexus.db.models import UpstreamResourceContractRecord
    from eurogas_nexus.domain.contracts import kinds

    kestrel = "demo-kestrel-18"
    with Session(engine) as session:
        row = session.get(UpstreamResourceContractRecord, kestrel)
        parsed = kinds.parse_terms(
            "SUPPLY_GSA",
            {
                "schema": "supply-gsa/v1",
                "ending_notice_days": 2,
                "ending_fee": 5000,
                "ending_fee_per_mwh": 0.5,
            },
        )
        row.kind_terms = kinds.canonical_terms(parsed)
        session.commit()
        composed = whole_book.compose(session, now=NOW)

    (ending,) = composed.endable
    _after, (told,) = asking.changed(
        composed, [{"kind": "cancel", "target": f"in:contract:{kestrel}"}]
    )
    assert told["ending"] == {
        "fee": round(ending.fee, 2),
        "notice_days": 2,
        "first_day": DAYS[2].isoformat(),
    }
    _after, (other,) = asking.changed(composed, [{"kind": "cancel", "target": f"in:{HALDOR}"}])
    assert "ending" not in other


@pytest.mark.parametrize(
    ("changes", "limits", "why"),
    [
        ([], {}, "needs a change or a limit"),
        ([{"kind": "cancel", "target": "in:contract:nobody"}], {}, "not in the plan"),
        ([{"kind": "cancel", "target": "contract"}], {}, "names no line or route"),
        ([{"kind": "cancel", "target": f"link:{BBL}"}], {}, "ask for an outage"),
        ([{"kind": "delay", "target": f"link:{BBL}", "days": 1}], {}, "ask for an outage"),
        ([{"kind": "delay", "target": f"in:{HALDOR}"}], {}, "number of gas days"),
        ([{"kind": "delay", "target": f"in:{HALDOR}", "days": 14}], {}, "1 to 13"),
        ([{"kind": "sell", "target": f"in:{HALDOR}"}], {}, "one of cancel"),
        (
            [{"kind": "cancel", "target": f"in:{HALDOR}", "from_day": "2027-01-01"}],
            {},
            "outside the plan",
        ),
        (
            [{"kind": "outage", "target": f"in:{HALDOR}", "available_pct": 150}],
            {},
            "from 0 to 100",
        ),
        (
            [
                {
                    "kind": "outage",
                    "target": f"in:{HALDOR}",
                    "first_day": "2026-11-20",
                    "last_day": "2026-11-18",
                }
            ],
            {},
            "ends on or after",
        ),
        ([], {"hubs": ["JKM"]}, "no market at JKM"),
        ([], {"books": ["nobody"]}, "no line of nobody"),
        ([], {"fixed": ["storage"]}, "can be left alone"),
        ([{"kind": "cancel", "target": f"in:{HALDOR}"}] * 13, {}, "at most 12"),
    ],
)
def test_a_question_that_does_not_fit_the_book_is_refused(composed, changes, limits, why) -> None:
    with pytest.raises(asking.WhatIfError, match=why):
        asking.answer(composed, changes=changes, limits=limits)


def test_asking_reads_the_book_and_keeps_nothing(engine, monkeypatch) -> None:
    from eurogas_nexus.security import portfolio_scope

    with Session(engine) as session:
        nothing = asking.what_if(session, now=NOW)
        found = asking.what_if(
            session, now=NOW, changes=[{"kind": "cancel", "target": f"in:{HALDOR}"}]
        )
        again = asking.what_if(
            session, now=NOW, changes=[{"kind": "cancel", "target": f"in:{HALDOR}"}]
        )
        kept = (
            session.query(OptimizationRunRecord).count(),
            session.query(NotificationOutboxRecord)
            .filter(NotificationOutboxRecord.dedupe_key.like("whole_book:%"))
            .count(),
            session.query(ValuationSnapshotRecord).count(),
            session.new,
            session.dirty,
        )
        monkeypatch.setenv(portfolio_scope.ISOLATION_ENV, "true")

        def narrow():
            # A request's scope lives in its own context: the caller sees one book of the two.
            portfolio_scope.set_request_scope(("BOOKS:BOOK:demo-nl-ttf",))
            cancel = [{"kind": "cancel", "target": f"in:{HALDOR}"}]
            return asking.what_if(session, now=NOW, changes=cancel), asking.what_if(
                session, now=NOW
            )

        hidden, offered = contextvars.copy_context().run(narrow)

    # With nothing asked: what can be asked, and no answer.
    assert nothing["what_if"] is None and nothing["empty"] is None
    assert nothing["choices"]["hubs"] and nothing["choices"]["lines"]
    answer = found["what_if"]
    assert answer["as_of_utc"] == NOW.isoformat() and answer["plan"]["simulated"] is True
    assert set(answer["timing"]) == {"read_ms", "solve_ms"}
    assert found["choices"] == nothing["choices"]
    # The same question on the same book has the same answer.
    drop = ("timing",)
    assert {k: v for k, v in again["what_if"].items() if k not in drop} == {
        k: v for k, v in answer.items() if k not in drop
    }
    assert kept[:3] == (0, 0, 0) and not kept[3] and not kept[4]
    # A caller who does not see every book in the plan is told nothing of it.
    assert hidden == {"what_if": None, "choices": None, "empty": {"code": "not_in_scope"}}
    assert offered == hidden


def test_an_empty_book_has_nothing_to_ask_about(tmp_path, monkeypatch) -> None:
    url = f"sqlite+pysqlite:///{(tmp_path / 'empty.sqlite').as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with Session(engine) as session:
        assert asking.what_if(session, now=NOW) == {
            "what_if": None,
            "choices": None,
            "empty": {"code": "no_book"},
        }
