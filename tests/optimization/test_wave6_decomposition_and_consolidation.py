"""Wave 6 tests: whole_book_run decomposition, LRU solve cache, and legacy solver consolidation."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from eurogas_nexus.application import (
    whole_book_digest,
    whole_book_economics,
    whole_book_run,
)
from eurogas_nexus.application.whole_book_cache import WholeBookSolveCache, solve_cached
from eurogas_quant.optimization.joint import (
    JointRequest,
    Sale,
    Supply,
    Transport,
    optimize_joint,
)
from eurogas_quant.optimization.joint import (
    Store as JointStore,
)
from eurogas_quant.optimization.legacy_bridge import (
    joint_net_value_from_whole_book,
    solve_joint_via_whole_book,
    solve_resource_pool_via_whole_book,
)
from eurogas_quant.optimization.models import SaleOption, SupplyResource
from eurogas_quant.optimization.resource_pool import optimize_resource_pool
from eurogas_quant.optimization.whole_book import Book, Inflow, Outflow
from tests.support.whole_book_patch import replace_in_run


def test_whole_book_run_preserves_all_reexports() -> None:
    """Economics & digest symbols callers read through whole_book_run stay identically bound.

    whole_book_run re-exports only names its callers read through it (Wave 19A); that every
    such read resolves is checked across the repository by
    tests/contract/test_whole_book_facades.py."""

    for sym in (
        "_Money",
        "_span",
        "_day_spans",
        "_digest",
        "CURRENCY",
        "MINIMUM_GAIN_KEY",
    ):
        assert getattr(whole_book_run, sym) is getattr(whole_book_economics, sym)

    for sym in (
        "storage_moves",
        "send_out_rows",
        "over_days",
        "take_changes",
        "plan_digest",
        "message",
        "TAKE_SAME",
        "_step_line",
        "_idle",
    ):
        assert getattr(whole_book_run, sym) is getattr(whole_book_digest, sym)


def test_whole_book_solve_cache_hits_evicts_and_skips_partial(monkeypatch) -> None:
    d1 = date(2026, 11, 10)
    book_a = Book(
        days=(d1,),
        currency="EUR",
        inflows=(Inflow("s1", "contract", "TTF", d1, 0.0, 100.0, 25.0),),
        outflows=(Outflow("o1", "sale", "TTF", d1, 100.0, 0.0, 35.0),),
    )
    book_b = Book(
        days=(d1,),
        currency="EUR",
        inflows=(Inflow("s1", "contract", "TTF", d1, 0.0, 100.0, 26.0),),
        outflows=(Outflow("o1", "sale", "TTF", d1, 100.0, 0.0, 35.0),),
    )
    composed_a = whole_book_run.Composed(book=book_a, today=d1)
    composed_b = whole_book_run.Composed(book=book_b, today=d1)

    calls = 0

    def fake_solve(composed, *, budget_seconds=None, start=None):
        nonlocal calls
        calls += 1
        return SimpleNamespace(
            result=SimpleNamespace(tag=calls),
            late={"endings": [{"contract": "c1"}]} if budget_seconds == 0.01 else {},
        )

    replace_in_run(monkeypatch, "solve", fake_solve)

    cache = WholeBookSolveCache(max_entries=1)
    # 1. Partial/budgeted solve is NOT cached.
    r_partial = solve_cached(composed_a, cache=cache, budget_seconds=0.01)
    assert r_partial.late
    assert cache.stats().skipped_partial == 1
    assert cache.stats().size == 0

    # 2. Full solve populates cache; second identical call hits cache without invoking solve().
    r1 = solve_cached(composed_a, cache=cache)
    r2 = solve_cached(composed_a, cache=cache)
    assert r1 is r2
    assert calls == 2  # 1 partial + 1 full; third call was cache hit
    assert cache.stats().hits == 1
    assert cache.stats().size == 1

    # 3. Different Composed evicts LRU entry (max_entries=1).
    r3 = solve_cached(composed_b, cache=cache)
    assert r3 is not r1
    assert cache.stats().size == 1
    assert calls == 3

    cache.clear()
    assert cache.stats().size == 0
    assert cache.stats().hits == 0


def test_legacy_joint_bridge_matches_optimize_joint_objective() -> None:
    d1 = date(2026, 11, 1)
    d2 = date(2026, 11, 2)
    req = JointRequest(
        days=(d1, d2),
        currency="GBP",
        supplies=(
            Supply(
                supply_id="sup_d1",
                node="NBP",
                day=d1,
                maximum_mwh=500.0,
                minimum_mwh=100.0,
                cost_gbp_mwh=28.0,
                annual_financing_rate_pct=5.0,
                funding_days=30,
                day_count="ACT/365F",
            ),
            Supply(
                supply_id="sup_d2",
                node="NBP",
                day=d2,
                maximum_mwh=300.0,
                minimum_mwh=0.0,
                cost_gbp_mwh=34.0,
                annual_financing_rate_pct=5.0,
                funding_days=30,
                day_count="ACT/365F",
            ),
        ),
        sales=(
            Sale(
                sale_id="sale_ttf_d1",
                node="TTF",
                day=d1,
                maximum_mwh=200.0,
                minimum_mwh=50.0,
                value_gbp_mwh=33.0,
            ),
            Sale(
                sale_id="sale_ttf_d2",
                node="TTF",
                day=d2,
                maximum_mwh=450.0,
                minimum_mwh=100.0,
                value_gbp_mwh=42.0,
            ),
        ),
        transports=(
            Transport(
                edge_id="bacton_ic",
                source="NBP",
                target="TTF",
                capacity_by_day={d1: 350.0, d2: 350.0},
                tariff_gbp_mwh=1.2,
                access_confirmed=True,
            ),
            Transport(
                edge_id="unconfirmed_pipe",
                source="NBP",
                target="TTF",
                capacity_by_day={d1: 500.0, d2: 500.0},
                tariff_gbp_mwh=0.1,
                access_confirmed=False,
            ),
        ),
        stores=(
            JointStore(
                storage_id="nbp_cavern",
                node="NBP",
                initial_mwh=100.0,
                minimum_mwh=20.0,
                maximum_mwh=400.0,
                injection_limit_mwh=200.0,
                withdrawal_limit_mwh=200.0,
                injection_cost_gbp_mwh=0.4,
                withdrawal_cost_gbp_mwh=0.5,
                terminal_minimum_mwh=50.0,
                terminal_maximum_mwh=250.0,
                terminal_value_gbp_mwh=35.0,
                initial_value_gbp_mwh=30.0,
            ),
        ),
    )

    legacy = optimize_joint(req)
    wb = solve_joint_via_whole_book(req)
    assert legacy["status"] == "optimal"
    reconciled = joint_net_value_from_whole_book(req, wb)
    assert reconciled == pytest.approx(legacy["net_value_gbp"], abs=1e-2)


def test_legacy_resource_pool_bridge_matches_optimize_resource_pool_objective() -> None:
    resources = [
        SupplyResource(
            resource_id="res_norway",
            available_mwh=400.0,
            unit_cost_gbp_mwh=26.0,
            minimum_take_mwh=100.0,
            source_node="NORWAY",
            required_tso_access=("GTS",),
        ),
        SupplyResource(
            resource_id="res_lng",
            available_mwh=250.0,
            unit_cost_gbp_mwh=31.0,
            minimum_take_mwh=50.0,
            source_node="GATE",
            required_tso_access=("GTS",),
        ),
    ]
    sale_options = [
        SaleOption(
            option_id="opt_ttf",
            destination_node="TTF",
            sale_price_gbp_mwh=38.0,
            variable_cost_gbp_mwh=0.5,
            capacity_mwh=300.0,
            required_tso_access=("GTS",),
        ),
        SaleOption(
            option_id="opt_the",
            destination_node="THE",
            sale_price_gbp_mwh=41.0,
            variable_cost_gbp_mwh=1.0,
            capacity_mwh=200.0,
            required_tso_access=("THE",),  # blocked when accessible_tsos == {"GTS"}
        ),
        SaleOption(
            option_id="opt_zee",
            destination_node="ZEE",
            sale_price_gbp_mwh=34.0,
            variable_cost_gbp_mwh=0.4,
            capacity_mwh=250.0,
            required_tso_access=("GTS",),
        ),
    ]

    legacy = optimize_resource_pool(resources, sale_options, accessible_tsos={"GTS"})
    wb = solve_resource_pool_via_whole_book(resources, sale_options, accessible_tsos={"GTS"})
    assert legacy.status == "optimal"
    assert wb.best.value == pytest.approx(legacy.objective_value_gbp, abs=1e-2)
