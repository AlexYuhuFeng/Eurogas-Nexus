"""Cargoes of every size added to the seeded desk's whole book, checked plan by plan.

The engine-level suite (``tests/optimization/test_whole_book_sizes.py``) checks synthetic
books; this one checks the book the live run composes from the seeded demo desk, with a cargo
added by the what-if (WB-10), from a 10 GWh small-scale cargo to a 2 TWh one:

- every plan of the changed book balances, holds its limits and adds up
  (``tests/support/whole_book_audit.py``), and the run never fails at any size;
- adding a cargo is the same as a book that holds that cargo as the what-if documents it (its
  own tank, the send-out rate by gas day, the window): same value, same steps;
- adding two cargoes is the same in either order;
- cancelling an added cargo gives back the plan without it, to the cent.

The desk's prices are simulated (demo marks), as on the demo.
"""

from __future__ import annotations

import importlib.util
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import whole_book_add_cargo as adding
from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.application import whole_book_what_if as asking
from eurogas_nexus.db.base import Base
from eurogas_quant.optimization.whole_book import Inflow, Link, Store, optimise
from tests.support.whole_book_audit import audit

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)
DAYS = tuple(TODAY + timedelta(days=offset) for offset in range(14))
#: Energy (MWh): a small-scale cargo, the old demo programme size, a part cargo, a standard
#: carrier (about 154,000 m3 at the desk's 6.5 MWh a m3) and twice that.
SIZES = (10_000.0, 65_000.0, 300_000.0, 1_000_000.0, 2_000_000.0)
#: A send-out rate a large terminal holds (MWh a gas day): a 1 TWh cargo takes ten gas days.
RATE = 100_000.0
TERMINAL = "Rotterdam terminal"


@pytest.fixture(scope="module")
def engine(tmp_path_factory):
    path = tmp_path_factory.mktemp("sizes") / "desk.sqlite"
    url = f"sqlite+pysqlite:///{path.as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("RUNTIME_STORE_DATABASE_URL", url)
        patch.delenv("DATABASE_URL", raising=False)
        # The seeded prices are simulated: the firm's worker reads them only with demo marks.
        patch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "1")
        spec = importlib.util.spec_from_file_location(
            "seed_demo_desk_sizes", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with Session(engine) as session:
            module.seed(session, NOW, history_days=5)
            session.commit()
        yield engine


@pytest.fixture(scope="module")
def composed(engine):
    with Session(engine) as session:
        return whole_book.compose(session, now=NOW)


def _cargo(mwh: float, **more) -> dict:
    # Tomorrow and as many gas days as the rate needs, and one to spare (past the plan's
    # last gas day for the largest: the tank then holds what is still to send out).
    last = DAYS[1] + timedelta(days=int(-(-mwh // RATE)))
    return {
        "kind": "add_cargo",
        "at": TERMINAL,
        "energy_mwh": mwh,
        "send_out_mwh_per_day": RATE,
        "send_out_last_day": last.isoformat(),
    } | more


def _with(engine, composed, *changes):
    with Session(engine) as session:
        return asking.changed(composed, adding.resolved(session, composed, changes, now=NOW))


def _steps(plan, rename: dict[str, str] | None = None) -> list:
    """The plan's quantities by gas day, ids renamed, zero stock rows left out."""

    rename = rename or {}

    def ids(rows, drop_zero=False):
        return sorted(
            (rename.get(key, key), round(mwh, 3))
            for key, mwh in rows
            if not (drop_zero and abs(mwh) < 5e-4)
        )

    return [
        (
            day.day,
            ids(day.takes),
            ids(day.deliveries),
            ids(day.flows),
            ids(day.buys),
            ids(day.sells),
            ids(day.injections),
            ids(day.withdrawals),
            ids(day.stock, drop_zero=True),
            ids(day.unplaced),
            ids(day.imbalance),
        )
        for day in plan.days
    ]


@pytest.mark.parametrize("mwh", SIZES)
def test_a_cargo_of_any_size_gives_plans_that_balance_hold_their_limits_and_add_up(
    engine, composed, mwh
) -> None:
    after, (told,) = _with(engine, composed, _cargo(mwh))
    result = optimise(after.book)
    best = result.best

    assert audit(after.book, result) == []
    # Every MWh the terminal sends out is in the plan: it lands in its tank and leaves it by
    # its send-out only, and nothing is left in the tank once the window has closed.
    node = f"{TERMINAL}, added cargo 1"
    landed = sum(mwh for d in best.days for key, mwh in d.takes if key == "added:1")
    sent = sum(mwh for d in best.days for key, mwh in d.flows if key == "sendout:added:1")
    left = sum(mwh for d in best.days for key, mwh in d.unplaced if key == node)
    tank = {d.day: dict(d.stock).get("tank:added:1", 0.0) for d in best.days}
    last = date.fromisoformat(told["send_out_last_day"])
    assert landed == pytest.approx(told["delivered_mwh"], abs=1e-3)
    assert sent + left + tank[DAYS[-1]] == pytest.approx(landed, abs=1e-3)
    assert all(tank[day] == pytest.approx(0.0, abs=1e-6) for day in DAYS if day > last)


@pytest.mark.parametrize(
    ("mwh", "value", "long_mwh", "sold_mwh"),
    [
        # 2026-12-14 (D1, D2): was 29,659,610.81 (trade_and_book) with 289,186 MWh unplaced
        # (91,000 at the terminal, 198,186 at TTF where a long price is held) and 424,995 MWh
        # bought while gas was left unplaced.
        (1_000_000.0, 40_240_752.29, 727_255.083, 331_654.538),
        # 2026-12-14 (D1, D2): was 61,188,064.86 with 480,186 MWh unplaced and 600,530 bought.
        (2_000_000.0, 78_773_899.79, 918_255.083, 331_654.538),
    ],
)
def test_a_cargo_past_what_the_desk_can_sell_is_left_long_at_cash_out_not_unplaced(
    engine, composed, mwh, value, long_mwh, sold_mwh
) -> None:
    # The hubs and the mandate take 331,655 MWh; every other MWh the terminal sends out in
    # the plan's gas days reaches TTF, where a long price is held, and is left long at it.
    # Nothing is bought but the 14,342.5 MWh the book's own deliveries need, and nothing is
    # unplaced. The heavier levels change nothing against these two and are left out.
    after, _told = _with(engine, composed, _cargo(mwh))
    result = optimise(after.book)
    best = result.best

    assert audit(after.book, result) == []
    assert [plan.key for plan in result.plans] == ["trade", "held"]
    assert best.key == "trade" and best.value == pytest.approx(value, abs=0.01)
    assert best.unplaced_mwh == 0.0
    assert best.imbalance_long_mwh == pytest.approx(long_mwh, abs=1e-3)
    assert sum(mwh for d in best.days for _hub, mwh in d.sells) == pytest.approx(sold_mwh, abs=1e-3)
    assert sum(mwh for d in best.days for _hub, mwh in d.buys) == pytest.approx(14_342.5, abs=1e-3)


def _documented(composed, told, store: Store) -> tuple:
    """The cargo as the what-if documents it, built here from what it told: delivered on its
    arrival gas day into a tank of its own, sent out at its rate on every gas day of its
    window, the tank empty after the window."""

    node = f"{TERMINAL}, added cargo 1"
    arrival = date.fromisoformat(told["arrival_day"])
    last = date.fromisoformat(told["send_out_last_day"])
    delivered = told["delivered_mwh"]
    window = [day for day in DAYS if arrival <= day <= last]
    inflow = Inflow(
        "added:1",
        "lng",
        node,
        arrival,
        maximum_mwh=delivered,
        minimum_mwh=delivered,
        priced=False,
        label=f"{TERMINAL} added cargo",
    )
    links = tuple(
        Link(
            "sendout:added:1",
            node,
            "TTF",
            day,
            capacity_mwh=told["send_out_mwh_per_day"],
            label=f"{TERMINAL} added cargo send-out",
        )
        for day in window
    )
    tank = Store(
        "tank:added:1",
        node,
        opening_mwh=0.0,
        maximum_mwh=delivered,
        injection_limit_mwh=delivered,
        withdrawal_limit_mwh=delivered,
        closing_value_per_mwh=store.closing_value_per_mwh,
        label=f"{TERMINAL} added cargo tank",
        stock_limits=tuple((day, 0.0) for day in DAYS if day > last),
    )
    return replace(
        composed.book,
        inflows=(*composed.book.inflows, inflow),
        links=(*composed.book.links, *links),
        stores=(*composed.book.stores, tank),
    )


@pytest.mark.parametrize("mwh", (65_000.0, 1_000_000.0))
def test_adding_a_cargo_is_the_book_that_holds_it(engine, composed, mwh) -> None:
    after, (told,) = _with(engine, composed, _cargo(mwh))
    (tank,) = [store for store in after.book.stores if store.store_id == "tank:added:1"]
    held = _documented(composed, told, tank)
    asked, built = optimise(after.book), optimise(held)

    assert told["send_out_last_day"] < DAYS[-1].isoformat()
    assert [(p.key, p.value) for p in asked.plans] == [(p.key, p.value) for p in built.plans]
    for mine, theirs in zip(asked.plans, built.plans, strict=True):
        assert _steps(mine) == _steps(theirs)


@pytest.mark.parametrize(("small", "large"), [(10_000.0, 65_000.0), (10_000.0, 1_000_000.0)])
def test_two_added_cargoes_plan_the_same_in_either_order(engine, composed, small, large) -> None:
    small = _cargo(small)
    large = _cargo(large)
    first, _told = _with(engine, composed, small, large)
    second, _told = _with(engine, composed, large, small)
    one, other = optimise(first.book), optimise(second.book)
    swap = {
        "added:1": "added:2",
        "added:2": "added:1",
        "sendout:added:1": "sendout:added:2",
        "sendout:added:2": "sendout:added:1",
        "tank:added:1": "tank:added:2",
        "tank:added:2": "tank:added:1",
        f"{TERMINAL}, added cargo 1": f"{TERMINAL}, added cargo 2",
        f"{TERMINAL}, added cargo 2": f"{TERMINAL}, added cargo 1",
    }

    assert [(p.key, p.value) for p in one.plans] == [(p.key, p.value) for p in other.plans]
    # 2026-12-14 (D1): with 1 TWh added nothing is unplaced any more (was 289,186 MWh, on
    # gas days the solver broke a tie for by the order of the lines): what the hubs cannot
    # take is left long at TTF, and the two orders give the same steps.
    assert one.best.unplaced_mwh == other.best.unplaced_mwh == 0.0
    assert _steps(one.best) == _steps(other.best, swap)


@pytest.mark.parametrize("mwh", (10_000.0, 1_000_000.0))
def test_cancelling_an_added_cargo_gives_back_the_plan_without_it(engine, composed, mwh) -> None:
    before = optimise(composed.book)
    after, _told = _with(engine, composed, _cargo(mwh), {"kind": "cancel", "target": "in:added:1"})
    again = optimise(after.book)

    assert [(p.key, p.value) for p in again.plans] == [(p.key, p.value) for p in before.plans]
    for mine, theirs in zip(again.plans, before.plans, strict=True):
        assert _steps(mine) == _steps(theirs)


@pytest.fixture(scope="module")
def rolled(tmp_path_factory):
    """The demo as it runs: the seeded desk and its LNG book rolled to the day."""

    path = tmp_path_factory.mktemp("rolled") / "desk.sqlite"
    url = f"sqlite+pysqlite:///{path.as_posix()}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("RUNTIME_STORE_DATABASE_URL", url)
        patch.delenv("DATABASE_URL", raising=False)
        patch.setenv("EUROGAS_NEXUS_DEMO_MARKS", "1")
        spec = importlib.util.spec_from_file_location(
            "seed_demo_desk_rolled", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with Session(engine) as session:
            module.seed(session, NOW, history_days=5)
            session.flush()
            module.roll_demo_book(session, NOW)
            session.commit()
        yield engine


def test_a_standard_cargo_added_on_the_demo_is_placed_by_hub_sales(rolled) -> None:
    # The owner's case (2026-12-14): a 140,000 m3 cargo added at Rotterdam went mostly to
    # cash-out because the mandate, not the market, capped the sales at TTF. At the declared
    # scale it is sold at the hubs over its send-out window, inside every mandate.
    with Session(rolled) as session:
        composed = whole_book.compose(session, now=NOW)
        change = {"kind": "add_cargo", "at": TERMINAL, "volume_m3": 140_000}
        after, (told,) = asking.changed(
            composed, adding.resolved(session, composed, [change], now=NOW)
        )
    result = optimise(after.book)
    best = result.best

    assert told["delivered_mwh"] == pytest.approx(140_000 * 6.5 * (1 - 0.009), abs=0.01)
    assert audit(after.book, result) == []
    assert best.imbalance_long_mwh == 0.0 and best.unplaced_mwh == 0.0
    sent = sum(mwh for d in best.days for key, mwh in d.flows if key == "sendout:added:1")
    tank = dict(best.days[-1].stock).get("tank:added:1", 0.0)
    assert sent + tank == pytest.approx(told["delivered_mwh"], abs=1e-3)
