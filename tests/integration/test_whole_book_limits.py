"""The whole-book plan keeps inside the traders' mandates (WB-19).

Risk keeps each trader's mandate; core holds what the system of record sent. A hub no mandate
in force allows is not traded, and at the others every plan stays inside the room the mandates
leave per delivery month. A book under no mandate is not held to the others', and with no
mandate on record nothing is held; the plan says which.
"""

from __future__ import annotations

import importlib.util
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.application import market_event_capture as capture
from eurogas_nexus.application import market_events as outbox
from eurogas_nexus.application import whole_book_run as whole_book
from eurogas_nexus.application.whole_book_limits import Mandates, binding, read_mandates
from eurogas_nexus.application.whole_book_steps import step_rows
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import (
    LngCargoHedgeRecord,
    OptimizationRunRecord,
    TraderMandateRecord,
)
from eurogas_nexus.domain.portfolio.position_ladder import PositionLeg
from eurogas_nexus.domain.risk.limits import Mandate, MandateLeg, mandate_usage
from eurogas_nexus.optimization.whole_book import TradeLimit, optimise

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 17, 9, 42, tzinfo=UTC)
TODAY = date(2026, 11, 17)
DAYS = tuple(TODAY + timedelta(days=offset) for offset in range(14))
NOT_HELD = "No trader's mandate is held: hub trades are not limited to what one allows."


def _seed_module():
    spec = importlib.util.spec_from_file_location(
        "seed_demo_desk_limits", ROOT / "scripts" / "demo" / "seed_demo_desk.py"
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


def _mandate(session, mandate_id: str, **terms) -> None:
    record = session.get(TraderMandateRecord, mandate_id)
    for name, value in terms.items():
        setattr(record, name, value)
    session.commit()


def _markets(composed) -> dict[str, list[date]]:
    found: dict[str, list[date]] = {}
    for market in composed.book.markets:
        found.setdefault(market.node, []).append(market.day)
    return found


def _net(plan, node: str) -> float:
    return round(
        sum(mwh for day in plan.days for hub, mwh in day.buys if hub == node)
        - sum(mwh for day in plan.days for hub, mwh in day.sells if hub == node),
        3,
    )


def _runs(session) -> list[OptimizationRunRecord]:
    return (
        session.query(OptimizationRunRecord)
        .filter(OptimizationRunRecord.optimization_type == whole_book.OPTIMIZATION_TYPE)
        .order_by(OptimizationRunRecord.created_at_utc)
        .all()
    )


def _deliver(session, now=NOW, kinds=capture.KINDS) -> dict:
    capture.capture(session, now_utc=now, kinds=kinds)
    session.commit()
    summary = outbox.process(session, whole_book.CONSUMER_NAME, now_utc=now, limit=5000)
    session.commit()
    return summary


# ------------------------------------------------------------------------------ the room


def _usage(mandate_id: str, books: tuple[str, ...], per_day: float = 0.0, **terms):
    """A mandate's usage with ``per_day`` MWh long at TTF in its first book all November."""

    mandate = Mandate(mandate_id, mandate_id, mandate_id, book_ids=books, **terms)
    legs = [
        MandateLeg(
            f"leg-{mandate_id}", "physical", "TTF", books[0], "", TODAY, date(2026, 11, 30), per_day
        )
    ]
    return mandate_usage(mandate, legs if per_day else [], today=TODAY)


def test_mandates_over_separate_books_add_up_and_a_shared_book_counts_once() -> None:
    separate = Mandates(
        TODAY,
        (
            _usage("A", ("a",), 1000.0, max_net_mwh_per_month=20_000.0),
            _usage("B", ("b",), max_net_mwh_per_month=5_000.0),
        ),
    )
    # A is 14,000 MWh long of its 20,000: 6,000 to buy and 34,000 to sell, beside B's 5,000.
    assert separate.limits("TTF", DAYS) == [
        TradeLimit("TTF", DAYS[0], DAYS[-1], 11_000.0, 39_000.0, "2026-11")
    ]
    shared = Mandates(
        TODAY,
        (
            _usage("A", ("a",), 1000.0, max_net_mwh_per_month=20_000.0),
            _usage("B", ("a", "b"), max_net_mwh_per_month=5_000.0),
        ),
    )
    # B's size is measured on the same book: the two are one room, the larger.
    (limit,) = shared.limits("TTF", DAYS)
    assert (limit.most_bought_mwh, limit.most_sold_mwh) == (6_000.0, 34_000.0)


def test_each_delivery_month_has_its_own_room_and_a_mandate_with_no_size_has_none() -> None:
    held = Mandates(TODAY, (_usage("A", ("a",), 1000.0, max_net_mwh_per_month=20_000.0),))
    days = tuple(date(2026, 11, 28) + timedelta(days=offset) for offset in range(6))
    assert held.limits("TTF", days) == [
        TradeLimit("TTF", days[0], date(2026, 11, 30), 6_000.0, 34_000.0, "2026-11"),
        TradeLimit("TTF", date(2026, 12, 1), days[-1], 20_000.0, 20_000.0, "2026-12"),
    ]
    free = Mandates(TODAY, (*held.usages, _usage("B", ("b",))))
    assert free.limits("TTF", days) == []


def test_a_mandate_that_runs_out_inside_the_month_is_left_out_of_its_room() -> None:
    held = Mandates(
        TODAY,
        (
            _usage("A", ("a",), max_net_mwh_per_month=20_000.0, valid_until=DAYS[3]),
            _usage("B", ("b",), max_net_mwh_per_month=5_000.0, hubs=("TTF",)),
        ),
    )
    assert held.allows("TTF", DAYS[-1]) and held.allows("NBP", DAYS[3])
    assert not held.allows("NBP", DAYS[4])
    (limit,) = held.limits("TTF", DAYS)
    assert (limit.most_bought_mwh, limit.most_sold_mwh) == (5_000.0, 5_000.0)
    # At a hub only the mandate that runs out allows, its gas days are held to its own room.
    assert held.limits("NBP", DAYS[:4]) == [
        TradeLimit("NBP", DAYS[0], DAYS[3], 20_000.0, 20_000.0, "2026-11")
    ]


def test_a_limit_is_full_on_the_side_the_plan_has_used_up() -> None:
    limits = (
        TradeLimit("TTF", DAYS[0], DAYS[1], 500.0, 300.0),
        TradeLimit("NBP", DAYS[0], DAYS[1]),
    )
    plan = [
        SimpleNamespace(day=DAYS[0], buys=(("TTF", 700.0), ("NBP", 9e6)), sells=()),
        SimpleNamespace(day=DAYS[1], buys=(), sells=(("TTF", 200.0),)),
        SimpleNamespace(day=DAYS[2], buys=(("TTF", 50.0),), sells=()),
    ]
    assert binding(limits, plan) == {("TTF", DAYS[0]): "buy", ("TTF", DAYS[1]): "buy"}
    plan[0] = SimpleNamespace(day=DAYS[0], buys=(), sells=(("TTF", 100.0),))
    assert binding(limits, plan) == {("TTF", DAYS[0]): "sell", ("TTF", DAYS[1]): "sell"}
    plan[1] = SimpleNamespace(day=DAYS[1], buys=(), sells=())
    assert binding(limits, plan) == {}


def test_an_evergreen_contract_counts_to_the_end_of_the_gas_year(engine) -> None:
    evergreen = PositionLeg(
        "physical", "TTF", TODAY, DAYS[-1], 1000.0, book_id="demo-nl-ttf", open_ended=True
    )
    with Session(engine) as session:
        held = read_mandates(session, SimpleNamespace(orders=[], legs=[evergreen]), TODAY)
    usage = next(item for item in held.usages if item.mandate.mandate_id == "DEMO-NL-1")
    assert usage.net[("TTF", "2026-11")] == 14_000.0
    assert usage.net[("TTF", "2026-12")] == 31_000.0
    assert max(month for _hub, month in usage.net) == "2027-09"


# ------------------------------------------------------------------------- the desk's plan


def test_the_desk_is_planned_inside_the_room_its_mandates_leave(engine) -> None:
    with Session(engine) as session:
        composed = whole_book.compose(session, now=NOW)
        best = optimise(composed.book).best

    # The NBP trader is 39,200 MWh long at NBP of a 160,000 MWh mandate; TTF is open to both
    # traders and CEGH to the continental one, who has no position there.
    assert composed.book.limits == (
        TradeLimit("CEGH", DAYS[0], DAYS[-1], 90_000.0, 90_000.0, "2026-11"),
        TradeLimit("NBP", DAYS[0], DAYS[-1], 120_800.0, 199_200.0, "2026-11"),
        TradeLimit("TTF", DAYS[0], DAYS[-1], 216_617.727, 283_382.273, "2026-11"),
    )
    assert sorted(_markets(composed)) == ["CEGH", "NBP", "TTF"]
    assert not any("mandate" in text for text in composed.left_out)
    assert NOT_HELD not in composed.assumptions
    # The plan is well inside each: no step names a mandate as its limit.
    assert all(-199_200 < _net(best, hub) < 90_000 for hub in ("CEGH", "NBP", "TTF"))
    assert not any(
        (row["capped_by"] or {}).get("code") == "mandate" for row in step_rows(composed, best, DAYS)
    )
    # No paper is held over these gas days, so nothing is said about a hedge band.
    assert not any("hedge band" in text for text in composed.assumptions)


def test_where_paper_is_held_the_plan_says_the_hedge_band_is_not_one_of_its_limits(engine) -> None:
    with Session(engine) as session:
        session.add(
            LngCargoHedgeRecord(
                link_id="hedge-1",
                cargo_id="demo-ops-cargo-20261117",
                hub="TTF",
                delivery_month="2026-11",
                mwh=-60_000.0,
                reference=None,
                created_at_utc=NOW,
                created_by="test",
            )
        )
        session.commit()
        composed = whole_book.compose(session, now=NOW)
        free = optimise(composed.book).best

    assert composed.paper
    assert (
        "A mandate's hedge band is not held against the plan: the plan deals no paper, and "
        "the band is judged on the open positions, in Portfolio > Limits."
    ) in composed.assumptions
    # The NBP mandate's band (0 to 80% hedged) does not stop the gas day's sales there.
    assert _net(free, "NBP") < -37_100.0


def test_a_hub_no_mandate_in_force_allows_is_not_traded(engine) -> None:
    with Session(engine) as session:
        _mandate(session, "DEMO-NL-1", hubs=["TTF", "THE", "ZTP", "PEG"])
        composed = whole_book.compose(session, now=NOW)

    assert sorted(_markets(composed)) == ["NBP", "TTF"]
    assert [limit.node for limit in composed.book.limits] == ["NBP", "TTF"]
    assert (
        "CEGH: no trader's mandate in force allows a physical trade there for 17 Nov to "
        "30 Nov; no trade planned"
    ) in composed.left_out


def test_a_mandate_that_runs_out_closes_its_hub_from_the_next_gas_day(engine) -> None:
    with Session(engine) as session:
        _mandate(session, "DEMO-UK-1", valid_until=DAYS[3])
        composed = whole_book.compose(session, now=NOW)

    assert _markets(composed)["NBP"] == list(DAYS[:4])
    assert (
        "NBP: no trader's mandate in force allows a physical trade there for 21 Nov to "
        "30 Nov; no trade planned"
    ) in composed.left_out
    limits = {limit.node: limit for limit in composed.book.limits}
    assert (limits["NBP"].first_day, limits["NBP"].last_day) == (DAYS[0], DAYS[3])
    # TTF stays open through the continental trader, on that mandate's room alone.
    assert _markets(composed)["TTF"] == list(DAYS)
    assert limits["TTF"].most_bought_mwh + limits["TTF"].most_sold_mwh == 2 * 90_000.0


def test_a_mandate_that_allows_no_physical_gas_or_ends_its_tenor_allows_no_trade(engine) -> None:
    with Session(engine) as session:
        _mandate(session, "DEMO-UK-1", instruments=["future", "swap"])
        assert "NBP" not in _markets(whole_book.compose(session, now=NOW))
        _mandate(session, "DEMO-UK-1", instruments=[], physical_allowed=False)
        assert "NBP" not in _markets(whole_book.compose(session, now=NOW))
        _mandate(session, "DEMO-UK-1", physical_allowed=True, max_tenor_months=0)
        assert _markets(whole_book.compose(session, now=NOW))["NBP"] == list(DAYS)


def test_a_plan_stops_at_the_room_and_its_step_names_the_limit(engine) -> None:
    with Session(engine) as session:
        free = optimise(whole_book.compose(session, now=NOW).book).best
        # 39,200 MWh long at NBP of a 500 MWh mandate: nothing to buy, 39,700 MWh to sell.
        _mandate(session, "DEMO-UK-1", max_net_mwh_per_month=500.0)
        composed = whole_book.compose(session, now=NOW)
        result = optimise(composed.book)
        best = result.best
        _title, body = whole_book.message(composed, result, simulated=True)

    limit = next(item for item in composed.book.limits if item.node == "NBP")
    assert (limit.most_bought_mwh, limit.most_sold_mwh) == (0.0, 39_700.0)
    assert _net(free, "NBP") < -39_700.0
    assert _net(best, "NBP") == -39_700.0
    assert best.value < free.value
    capped = [
        row
        for row in step_rows(composed, best, DAYS)
        if (row["capped_by"] or {}).get("code") == "mandate"
    ]
    assert capped and all((row["kind"], row["where"]) == ("sell", "NBP") for row in capped)
    assert capped[0]["capped_by"] == {"code": "mandate", "mwh": 39_700.0}
    assert "capped by all the mandates allow that month" in body


def test_a_book_under_no_mandate_is_not_held_to_the_others(engine) -> None:
    with Session(engine) as session:
        _seed_module().seed_lng_disruption_case(session, NOW)
        session.commit()
        composed = whole_book.compose(session, now=NOW)

    # The LNG book has lines at the hubs its terminals feed and no mandate: none of those is
    # held to the gas traders' size, and the plan names the book. The rest stay held.
    assert [limit.node for limit in composed.book.limits] == ["CEGH", "NBP"]
    assert sorted(_markets(composed)) == ["CEGH", "NBP", "PEG", "PVB", "TTF", "ZTP"]
    assert not any("mandate" in text for text in composed.left_out)
    assert (
        "Book LNG NWE has lines at PEG, PVB, TTF, ZTP and no trader's mandate on record: hub "
        "trades there are not held to one."
    ) in composed.assumptions


def test_no_mandate_on_record_limits_nothing_and_the_plan_says_so(engine) -> None:
    with Session(engine) as session:
        session.query(TraderMandateRecord).delete()
        session.commit()
        composed = whole_book.compose(session, now=NOW)

    assert composed.book.limits == ()
    assert sorted(_markets(composed)) == ["CEGH", "NBP", "TTF"]
    assert NOT_HELD in composed.assumptions


def test_a_changed_mandate_runs_the_book_again_and_an_unchanged_one_does_not(engine) -> None:
    with Session(engine) as session:
        _deliver(session)
        assert len(_runs(session)) == 1
        same = _deliver(session, now=NOW + timedelta(minutes=3), kinds=("book",))
        assert same["claimed"] == 0 and len(_runs(session)) == 1

        _mandate(session, "DEMO-UK-1", max_net_mwh_per_month=500.0)
        changed = _deliver(session, now=NOW + timedelta(minutes=6), kinds=("book",))
        runs = _runs(session)
        assert changed["claimed"] == 1 and len(runs) == 2
        assert runs[1].input_snapshot["trigger"] == "book.changed book:gas-days"
        stored = {item["node"]: item for item in runs[1].input_snapshot["book"]["limits"]}
        assert stored["NBP"] == {
            "node": "NBP",
            "first_day": "2026-11-17",
            "last_day": "2026-11-30",
            "most_bought_mwh": 0.0,
            "most_sold_mwh": 39700.0,
            "label": "2026-11",
        }
