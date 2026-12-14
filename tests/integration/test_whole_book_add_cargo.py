"""A cargo that is not in the book, added to a whole-book what-if (WB-10), on the seeded desk.

The desk is assigned a cargo late, to berth tomorrow, priced at a hub index less a discount,
and asks how to arrange the book around it. The cargo is added as a real one enters the live
run; the book is planned without and with it, and nothing is stored or told. The what-ifs the
desk could already ask answer as they did before.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import whole_book_add_cargo as adding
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
#: TTF month-ahead for January 2027 less 0.10: the price the owner's question names.
JANUARY_LESS = {
    "basis": "index",
    "unit": "EUR/MWh",
    "index": {"index": "TTF", "product": "pricing_month", "averaging": "pricing_month"},
    "premium": -0.1,
    "pricing_month": "2027-01",
}


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_add_cargo", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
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


def _cargo(**more):
    return {
        "kind": "add_cargo",
        "at": "TTF",
        "energy_mwh": 30000,
        "send_out_mwh_per_day": 10000,
    } | more


def _asked(session, composed, *changes):
    """The book with the changes asked, the plans without and with them, and what was told."""

    after, told = asking.changed(composed, adding.resolved(session, composed, changes, now=NOW))
    return after, optimise(composed.book).best, optimise(after.book).best, told


def _net_sold(plan) -> float:
    return sum(mwh for day in plan.days for _hub, mwh in day.sells) - sum(
        mwh for day in plan.days for _hub, mwh in day.buys
    )


def test_choices_say_where_and_how_a_cargo_can_be_added(engine) -> None:
    with Session(engine) as session:
        offered = asking.what_if(session, now=NOW)["choices"]["cargo"]
        composed = whole_book.compose(session, now=NOW)

    nodes = {market.node for market in composed.book.markets}
    terminals = {row["label"]: row for row in offered["terminals"]}
    assert terminals and all(row["hub"] in nodes for row in offered["terminals"])
    rotterdam = terminals["Rotterdam terminal"]
    assert (rotterdam["terminal"], rotterdam["hub"]) == ("demo-gate", "TTF")
    # The send-out rate on record: the terminal's latest slot's.
    assert rotterdam["send_out_mwh_per_day"] > 0 and rotterdam["rate_source"].startswith("slot ")
    assert offered["hubs"] == sorted(nodes)
    assert offered["books"] == ["demo-nl-ttf", "demo-uk-nbp"]
    assert offered["days"] == [day.isoformat() for day in DAYS]
    assert offered["arrival_day"] == DAYS[1].isoformat()
    assert offered["price"]["bases"] == ["fixed", "index"] and "TTF" in offered["price"]["indexes"]
    assert offered["price"]["products"] == ["day_ahead", "month_ahead", "pricing_month"]
    assert offered["max_cargoes"] == adding.MAX_CARGOES == 3
    assert offered["lng_mwh_per_m3"] == 6.5


def test_a_cargo_at_a_hub_is_placed_there_by_its_send_out(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
        after, before, best, (told,) = _asked(session, composed, _cargo())

    # Tomorrow and the two gas days after it, 10,000 MWh each: delivered at TTF as scheduled.
    added = [item for item in after.book.inflows if item.inflow_id == "added:1"]
    assert [(item.node, item.day, item.minimum_mwh, item.maximum_mwh) for item in added] == [
        ("TTF", DAYS[1 + k], 10000.0, 10000.0) for k in range(3)
    ]
    assert told["scheduled"] == [{"day": DAYS[1 + k].isoformat(), "mwh": 10000.0} for k in range(3)]
    assert (told["delivered_mwh"], told["mwh"], told["arrival_day"]) == (
        30000.0,
        30000.0,
        DAYS[1].isoformat(),
    )
    # Every MWh of it is sold or placed: what the book sells net grows by the cargo.
    assert _net_sold(best) - _net_sold(before) == pytest.approx(30000.0, abs=0.01)
    assert best.unplaced_mwh == before.unplaced_mwh
    # With no price its own cost is not in the money: the answer counts what its gas brings.
    assert told["priced"] is False and told["price"] is None
    assert best.value > before.value
    assert any("no purchase price given" in text for text in after.left_out)
    # Every other line of the book is as it was.
    assert [i for i in after.book.inflows if i.inflow_id != "added:1"] == list(
        composed.book.inflows
    )


def test_a_hub_indexed_price_puts_the_cargos_cost_in_the_plans_money(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
        _after, before, unpriced, _told = _asked(session, composed, _cargo())
        _after, _before, priced, (told,) = _asked(
            session, composed, _cargo(price_terms=JANUARY_LESS)
        )

    price = told["price"]
    (read,) = price["inputs"]
    # TTF January as the forward curve marks it (an estimate, simulated on the demo desk),
    # less 0.10, on every MWh: at a hub there is no gas in kind or regas charge.
    assert read["window"] == ["2027-01-01", "2027-01-31"] and read["input_class"] == "simulated"
    assert price["input_class"] == "simulated"
    assert price["per_mwh"] == pytest.approx(read["value"] - 0.1, abs=1e-4)
    assert price["cost"] == pytest.approx(price["per_mwh"] * 30000.0, abs=1.0)
    assert price["words"].endswith("pricing month 2027-01")
    assert told["priced"] is True
    # The same gas is placed the same way; the plan's money now pays for the cargo.
    assert priced.value == pytest.approx(unpriced.value - price["cost"], abs=1.0)
    assert priced.value < before.value < unpriced.value


def test_a_terminal_sends_the_cargo_out_within_its_rate_and_window(engine) -> None:
    last = DAYS[5]
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
        after, _before, best, (told,) = _asked(
            session,
            composed,
            _cargo(
                at="Rotterdam terminal",
                energy_mwh=None,
                volume_m3=5000,
                send_out_mwh_per_day=9000,
                send_out_last_day=last.isoformat(),
            ),
        )

    # 5,000 m3 at the desk's 6.5 MWh a m3; the terminal keeps 0.9 % in kind.
    assert told["size"] == {
        "given": "volume",
        "volume_m3": 5000.0,
        "mwh_per_m3": 6.5,
        "factor_given": False,
        "energy_mwh": 32500.0,
    }
    assert told["gas_in_kind_mwh"] == pytest.approx(292.5)
    assert told["delivered_mwh"] == pytest.approx(32207.5)
    assert told["terminal"] == "demo-gate" and told["hub"] == "TTF"
    # It lands in its own tank tomorrow and leaves it by the send-out link only.
    (landed,) = [item for item in after.book.inflows if item.inflow_id == "added:1"]
    assert (landed.day, landed.node) == (DAYS[1], "Rotterdam terminal, added cargo 1")
    links = [link for link in after.book.links if link.link_id == "sendout:added:1"]
    assert [(link.day, link.capacity_mwh) for link in links] == [
        (DAYS[1 + k], 9000.0) for k in range(5)
    ]
    assert [item["node"] for item in after.terminals] == ["Rotterdam terminal, added cargo 1"]
    sent = {row["day"]: row["send_out_mwh"] for row in adding.planned(told, best)}
    assert all(mwh <= 9000.0 + 1e-6 for mwh in sent.values())
    assert set(sent) <= {DAYS[1 + k].isoformat() for k in range(5)}
    assert sum(sent.values()) == pytest.approx(32207.5, abs=0.01)
    tank = {day.day: dict(day.stock).get("tank:added:1", 0.0) for day in best.days}
    assert all(tank[day] == pytest.approx(0.0, abs=1e-6) for day in DAYS if day > last)
    # Assumptions say what was taken: the factor, the gas in kind, the tank of its own.
    said = " ".join(after.assumptions)
    assert "6.5 MWh a m3" in said and "0.9 % in kind" in said and "tank of its own" in said


def test_the_answer_says_where_the_gas_goes_and_what_to_do_now(engine) -> None:
    with Session(engine) as session:
        found = asking.what_if(
            session,
            now=NOW,
            changes=[
                _cargo(
                    at="demo-gate",
                    energy_mwh=60000,
                    send_out_mwh_per_day=20000,
                    price_terms=JANUARY_LESS,
                    book="demo-nl-ttf",
                )
            ],
        )["what_if"]

    (told,) = found["asked"]["changes"]
    assert told["kind"] == "add_cargo" and told["book"] == "demo-nl-ttf"
    assert told["price"]["cost"] > 0 and told["price"]["regas"] is not None
    # Where the best plan sends it, by gas day, and what its tank holds.
    assert sum(row["send_out_mwh"] for row in told["planned"]) == pytest.approx(
        told["delivered_mwh"], abs=0.01
    )
    plan = found["plan"]
    assert plan["simulated"] is True
    (sent,) = {row["terminal"] for row in plan["plans"][0]["send_out"]}
    assert sent == "Rotterdam terminal, added cargo 1"
    # Tomorrow's sale at TTF is a new step, with its price, its price basis and its cut-off.
    sells = [
        step
        for step in plan["now"]["steps"]
        if (step["kind"], step["where"], step["day"]) == ("sell", "TTF", DAYS[1].isoformat())
    ]
    assert sells and sells[0]["status"] == "new"
    assert sells[0]["price_per_mwh"] > 0 and sells[0]["price_basis"] == "gas day"
    assert sells[0]["by"] is not None
    # The added terminal's send-out is nominated by its hub's cut-off.
    out = [step for step in plan["now"]["steps"] if step["kind"] == "send_out"]
    assert all(step["by"] is not None for step in out)
    assert found["impact"]["amount"] == pytest.approx(
        found["after"]["value"] - found["before"]["value"], abs=0.01
    )
    assert any("its cost is in the plan's money" in text for text in plan["assumptions"])


def test_asking_with_an_added_cargo_keeps_nothing(engine) -> None:
    with Session(engine) as session:
        first = asking.what_if(session, now=NOW, changes=[_cargo()])["what_if"]
        again = asking.what_if(session, now=NOW, changes=[_cargo()])["what_if"]
        kept = (
            session.query(OptimizationRunRecord).count(),
            session.query(NotificationOutboxRecord)
            .filter(NotificationOutboxRecord.dedupe_key.like("whole_book:%"))
            .count(),
            session.query(ValuationSnapshotRecord).count(),
            session.new,
            session.dirty,
        )
    assert kept[:3] == (0, 0, 0) and not kept[3] and not kept[4]
    drop = ("timing",)
    assert {k: v for k, v in first.items() if k not in drop} == {
        k: v for k, v in again.items() if k not in drop
    }


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (_cargo(at="Nowhere terminal"), "no terminal or hub called 'Nowhere terminal'"),
        (_cargo(arrival_day="2026-12-31"), "outside the plan's gas days"),
        (_cargo(arrival_day="2026-11-16"), "outside the plan's gas days"),
        (_cargo(send_out_last_day=DAYS[2].isoformat()), "higher send-out rate or a later"),
        (_cargo(send_out_last_day=DAYS[0].isoformat()), "on or after arrival_day"),
        (_cargo(send_out_mwh_per_day=100), "at most 60 gas days; at 100 MWh a gas day"),
        (_cargo(send_out_mwh_per_day=None), "no send-out rate is held for TTF"),
        (_cargo(volume_m3=1000), "one of them"),
        (_cargo(energy_mwh=None), "one of them"),
        (_cargo(volume_m3=1000, energy_mwh=None, mwh_per_m3=9), "LNG factor"),
        (_cargo(book="nobody"), "no line of nobody"),
        (_cargo(price_terms={"basis": "fixed", "unit": "USD/bbl", "fixed_price": 80}), "priced"),
        (_cargo(price_terms={"basis": "index", "unit": "EUR/MWh"}), "price_terms"),
    ],
)
def test_a_cargo_that_does_not_fit_the_book_is_refused(engine, change, why) -> None:
    with Session(engine) as session, pytest.raises(asking.WhatIfError, match=why):
        asking.what_if(session, now=NOW, changes=[change])


def test_more_cargoes_than_one_question_holds_are_refused(engine) -> None:
    with Session(engine) as session:
        with pytest.raises(asking.WhatIfError, match="at most 3 added cargoes"):
            asking.what_if(session, now=NOW, changes=[_cargo()] * 4)
        composed = whole_book.compose(session, now=NOW)
    # An added cargo is read with the book: asked without it, it is refused.
    with pytest.raises(asking.WhatIfError, match="ask it through what_if"):
        asking.answer(composed, changes=[_cargo()])
    # A cargo in a book the limits leave out is refused too.
    with Session(engine) as session, pytest.raises(asking.WhatIfError, match="limits leave out"):
        asking.what_if(
            session,
            now=NOW,
            changes=[_cargo(book="demo-nl-ttf")],
            limits={"books": ["demo-uk-nbp"]},
        )


# The what-ifs the desk could ask before cargoes could be added, on the seeded desk with the
# late-cargo case: (question, value before, value after, impact). The figures are the answers
# main gave before this change (whole_book_what_if at d8858d1d), to the cent.
# 2026-12-14: re-derived: the seeded quotes state a tradable depth and the North Sea pipeline
# delivers 98,000 MWh/d (was 30,000) so the planted ZTP capacity case still arises.
_PINNED = [
    ([{"kind": "cancel", "target": "in:contract:demo-haldor-24"}], 127311441.27, -134425.69),
    ([{"kind": "delay", "target": "in:contract:demo-haldor-24", "days": 3}], 127436941.4, -8925.56),
    (
        [
            {
                "kind": "outage",
                "target": "link:route:demo-route-ttf-nbp-bbl",
                "first_day": "2026-11-17",
                "last_day": "2026-11-19",
                "available_pct": 0,
            }
        ],
        127443719.76,
        -2147.2,
    ),
    ([{"kind": "cancel", "target": "in:cargo:demo-lng-a"}], 92860495.07, -34585371.89),
    ([{"kind": "delay", "target": "in:cargo:demo-lng-a", "days": 2}], 121349995.07, -6095871.89),
    (
        [
            {
                "kind": "outage",
                "target": "link:sendout:demo-d1-zee",
                "first_day": "2026-11-25",
                "last_day": "2026-11-26",
                "available_pct": 50,
            }
        ],
        127423902.71,
        -21964.25,
    ),
]


def test_the_what_ifs_the_desk_could_already_ask_answer_as_before(engine) -> None:
    with Session(engine) as session:
        _seed_module().seed_lng_disruption_case(session, NOW)
        session.commit()
        for changes, after, impact in _PINNED:
            found = asking.what_if(session, now=NOW, changes=changes)["what_if"]
            assert found["before"]["value"] == 127445866.96, changes
            assert (found["after"]["value"], found["impact"]["amount"]) == (after, impact), changes
            assert not [item for item in found["asked"]["changes"] if "planned" in item]
