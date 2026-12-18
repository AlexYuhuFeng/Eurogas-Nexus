"""Wave 8 tests: Plan Attribution Diff, Draft ETRM Ticket Bridge, and Historical Plan Replay."""

from __future__ import annotations

import csv
import io
from datetime import UTC, date, datetime

import pytest

from eurogas_nexus.application.plan_ticket_bridge import (
    DraftTradeAction,
    draft_etrm_ticket_from_plan_actions,
    whole_book_actions_to_draft_trades,
)
from eurogas_nexus.domain.deals.ticket import TICKET_CONTRACT
from eurogas_quant.optimization.whole_book import (
    Book,
    Bound,
    Inflow,
    Link,
    Market,
    Outflow,
    Restriction,
    Store,
    optimise,
)
from eurogas_quant.optimization.whole_book_diff import diff_whole_book_plans
from eurogas_quant.optimization.whole_book_replay import replay_whole_book_plan


def _base_book() -> Book:
    d1 = date(2026, 11, 10)
    d2 = date(2026, 11, 11)
    return Book(
        days=(d1, d2),
        currency="EUR",
        markets=(
            Market(node="TTF", day=d1, bid=30.0, ask=31.0, max_buy_mwh=500.0, max_sell_mwh=500.0),
            Market(node="TTF", day=d2, bid=44.0, ask=45.0, max_buy_mwh=500.0, max_sell_mwh=500.0),
        ),
        inflows=(
            Inflow(
                "norway",
                "contract",
                "NORWAY",
                d1,
                maximum_mwh=200.0,
                minimum_mwh=0.0,
                cost_per_mwh=25.0,
            ),
            Inflow(
                "norway",
                "contract",
                "NORWAY",
                d2,
                maximum_mwh=200.0,
                minimum_mwh=0.0,
                cost_per_mwh=25.0,
            ),
        ),
        outflows=(
            Outflow("demand", "obligation", "TTF", d1, 150.0, 150.0, 50.0),
            Outflow("demand", "obligation", "TTF", d2, 150.0, 150.0, 50.0),
        ),
        links=(
            Link("pipe_no_ttf", "NORWAY", "TTF", d1, 200.0, 1.0),
            Link("pipe_no_ttf", "NORWAY", "TTF", d2, 200.0, 1.0),
        ),
        stores=(
            Store(
                store_id="cavern_1",
                node="TTF",
                opening_mwh=100.0,
                minimum_mwh=0.0,
                maximum_mwh=300.0,
                injection_limit_mwh=100.0,
                withdrawal_limit_mwh=100.0,
                injection_cost_per_mwh=0.5,
                withdrawal_cost_per_mwh=0.5,
                closing_minimum_mwh=100.0,
                closing_value_per_mwh=36.0,
            ),
        ),
    )


def test_diff_whole_book_plans_telescopes_exactly_across_all_four_buckets() -> None:
    book_a = _base_book()
    d1, d2 = book_a.days

    book_b = Book(
        days=book_a.days,
        currency="EUR",
        # 1. Higher TTF prices on both days
        markets=(
            Market(node="TTF", day=d1, bid=33.0, ask=34.0, max_buy_mwh=500.0, max_sell_mwh=500.0),
            Market(node="TTF", day=d2, bid=48.0, ask=49.0, max_buy_mwh=500.0, max_sell_mwh=500.0),
        ),
        inflows=book_a.inflows,
        # 2. Higher physical obligation on Day 2
        outflows=(
            Outflow("demand", "obligation", "TTF", d1, 150.0, 150.0, 50.0),
            Outflow("demand", "obligation", "TTF", d2, 210.0, 210.0, 50.0),
        ),
        links=book_a.links,
        stores=book_a.stores,
        # 3. REMIT outage cuts Norway pipeline to 120 MWh on Day 1
        restrictions=(
            Restriction(
                restriction_id="remit_1",
                target="link",
                target_id="pipe_no_ttf",
                first_day=d1,
                last_day=d1,
                maximum_mwh=120.0,
                label="Norway maintenance",
            ),
        ),
        # 4. Intraday clock caps Day 1 injection at 40 MWh
        bounds=(Bound("injection", "cavern_1", d1, 0.0, 40.0),),
    )

    diff = diff_whole_book_plans(book_a, book_b)
    reconstructed = (
        diff.price_and_market_delta
        + diff.physical_book_delta
        + diff.restrictions_and_outages_delta
        + diff.limits_and_clock_delta
    )
    assert reconstructed == pytest.approx(diff.total_delta_value, abs=1e-6)
    assert diff.restrictions_and_outages_delta < 0.0  # outage hurts the book
    assert diff.limits_and_clock_delta <= 0.0  # tighter injection clock bound cannot improve value
    assert diff.human_review_required is True
    payload = diff.as_dict()
    assert set(payload["attribution"]) == {
        "price_and_market_delta",
        "physical_book_delta",
        "restrictions_and_outages_delta",
        "limits_and_clock_delta",
    }


def test_diff_whole_book_plans_rejects_mismatched_days_or_currency() -> None:
    book_a = _base_book()
    with pytest.raises(ValueError, match="currency"):
        diff_whole_book_plans(
            book_a,
            Book(days=book_a.days, currency="GBP"),
        )
    with pytest.raises(ValueError, match="identical gas days"):
        diff_whole_book_plans(
            book_a,
            Book(days=(book_a.days[0],), currency="EUR"),
        )


def test_draft_etrm_ticket_from_whole_book_actions_conforms_to_contract() -> None:
    book = _base_book()
    res = optimise(book)
    drafts = whole_book_actions_to_draft_trades(res.best.actions, currency="EUR", venue="ICE")
    assert len(drafts) >= 1

    ticket = draft_etrm_ticket_from_plan_actions(
        drafts,
        ticket_id="TKT-20261110-01",
        book_id="EU-PHYS-01",
        trader="Jane Doe",
        counterparty="=HYPERLINK(\"http://bad\")",  # CSV formula injection must be neutralized
        reviewed_by="desk.head@example.com",
        trade_time_utc=datetime(2026, 11, 10, 8, 30, tzinfo=UTC),
    )

    assert ticket.contract_id == "etrm.ticket.v1"
    assert ticket.human_review_required is True
    assert ticket.row_count == len(drafts)
    assert ticket.file_name.startswith("etrm-ticket-20261110T083000Z-")
    assert b"\r\n" in ticket.csv_bytes

    reader = csv.DictReader(io.StringIO(ticket.csv_bytes.decode("utf-8")))
    assert tuple(reader.fieldnames or ()) == TICKET_CONTRACT.headers
    parsed = list(reader)
    assert len(parsed) == len(drafts)
    assert parsed[0]["source"] == "PLAN_DRAFT"
    assert parsed[0]["external_reference"] == "PLAN:TKT-20261110-01:001"
    # Neutralised formula cell starts with apostrophe
    assert parsed[0]["counterparty"].startswith("'")
    assert "reviewed_by=desk.head@example.com" in parsed[0]["call_reference"]


def test_draft_etrm_ticket_requires_human_reviewer() -> None:
    action = DraftTradeAction(
        side="BUY",
        hub="TTF",
        first_day=date(2026, 11, 10),
        last_day=date(2026, 11, 10),
        mwh_per_day=50.0,
        price_per_mwh=32.5,
    )
    with pytest.raises(ValueError, match="reviewed_by"):
        draft_etrm_ticket_from_plan_actions(
            [action],
            ticket_id="TKT-1",
            book_id="BK-1",
            trader="Trader A",
            counterparty="Sample Counterparty Ltd",
            reviewed_by="   ",
            trade_time_utc=datetime(2026, 11, 10, 9, 0, tzinfo=UTC),
        )


def test_replay_whole_book_plan_measures_slippage_and_hindsight_regret() -> None:
    planned = _base_book()
    d1, d2 = planned.days

    # 1. Exact realization -> zero slippage and zero hindsight regret.
    exact = replay_whole_book_plan(planned)
    assert exact.modeled_vs_realized_slippage == pytest.approx(0.0, abs=1e-6)
    assert exact.hindsight_regret == pytest.approx(0.0, abs=1e-6)
    assert exact.locked_storage_bounds_count > 0

    # 2. Price inversion: ex-ante plan injected on Day 1 expecting Day 2 spike,
    #    but realized prices spiked on Day 1 (45) and collapsed on Day 2 (30).
    inverted_markets = (
        Market(node="TTF", day=d1, bid=44.0, ask=45.0, max_buy_mwh=500.0, max_sell_mwh=500.0),
        Market(node="TTF", day=d2, bid=30.0, ask=31.0, max_buy_mwh=500.0, max_sell_mwh=500.0),
    )
    rep = replay_whole_book_plan(planned, realized_markets=inverted_markets)
    assert rep.hindsight_optimal_value > rep.realized_actual_value
    assert rep.hindsight_regret > 1_000.0
    assert rep.modeled_vs_realized_slippage < 0.0
    assert rep.human_review_required is True
    assert rep.as_dict()["hindsight_regret"] > 1_000.0
