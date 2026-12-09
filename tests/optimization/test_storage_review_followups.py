"""Storage dispatch and extrinsic valuation: the PR #90 review's non-blocking items.

A solve stopped at its time limit is not "infeasible" and names the engine that ran; the
storage-extrinsic response warns when its LSMC check did not converge; a rolling-intrinsic
re-solve that returns no plan is a named error, not an IndexError; a non-concave ratchet curve
is refused at input; and a brute-force enumeration of each period's direction, solved as its
own LP, agrees with the engine under ratchets. All fixtures are invented values.
"""

from __future__ import annotations

import itertools
import random
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

highspy = pytest.importorskip("highspy")

from eurogas_nexus.optimization import storage as storage_module  # noqa: E402
from eurogas_nexus.optimization import storage_extrinsic as extrinsic_module  # noqa: E402
from eurogas_nexus.optimization.storage import (  # noqa: E402
    StorageDispatchResult,
    StorageFacility,
    StoragePeriod,
    StorageRatchetSegment,
    optimize_storage_dispatch,
)
from eurogas_nexus.optimization.storage_extrinsic import (  # noqa: E402
    StorageSolveNotOptimal,
    TwoFactorCurveParams,
    value_storage_extrinsic,
)

LOSSY = StorageFacility(50, 0, 100, 20, 25, 0.9, 0.8, 0.5, 0.3)


def _periods(prices: list[float]) -> list[StoragePeriod]:
    return [StoragePeriod(f"p{i:02d}", float(price)) for i, price in enumerate(prices)]


# ----------------------------------------------------------------- item 1: the time limit


def test_a_milp_stopped_at_the_time_limit_says_so_and_names_the_milp(monkeypatch) -> None:
    """Before: ``status="infeasible"`` and ``solver_backend="highs_lp"`` although the mode
    binaries were in the model and nothing was shown infeasible."""

    monkeypatch.setattr(storage_module, "STORAGE_TIME_LIMIT_SECONDS", 0.0)
    rng = random.Random(7)
    prices = [round(rng.uniform(-60, 0), 2) for _ in range(400)]
    result = optimize_storage_dispatch(LOSSY, _periods(prices), solver="highs")
    assert result.status == "time_limit_reached"
    assert result.solver_backend == "highs_milp"
    assert result.warnings == ("SOLVER_TIME_LIMIT_REACHED",)
    assert result.decisions == ()
    # No usable dispatch, so no objective and no ending inventory (audit EN-13): a 0 here
    # read as a solved break-even.
    assert result.objective_value_gbp is None
    assert result.terminal_inventory_mwh is None


def test_the_time_limit_status_maps_to_a_blocked_run() -> None:
    from eurogas_nexus.api.routes.public.optimization import _status_kind

    assert _status_kind("time_limit_reached") == "BLOCKED"
    assert _status_kind("infeasible") == "BLOCKED"


# ------------------------------------------------------- item 2: LSMC convergence in the meta


def test_the_storage_extrinsic_response_warns_when_lsmc_did_not_converge(monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from eurogas_nexus.api.app import create_app
    from eurogas_nexus.core.config import Settings

    def fake(*_args, converged: bool, **_kwargs):
        return SimpleNamespace(
            lsmc_converged=converged,
            as_dict=lambda: {"lsmc_converged": converged, "headline_method": "rolling_intrinsic"},
        )

    body = {
        "facility": {
            "initial_inventory_mwh": 0, "minimum_inventory_mwh": 0,
            "maximum_inventory_mwh": 100, "maximum_injection_mwh": 10,
            "maximum_withdrawal_mwh": 10,
        },
        "periods": [{"period_id": f"m{i}", "market_price_gbp_mwh": 20 + i} for i in range(3)],
    }
    client = TestClient(create_app(Settings(api_profile="development")))
    for converged, expected in ((False, ["LSMC_NOT_CONVERGED"]), (True, [])):
        monkeypatch.setattr(
            extrinsic_module,
            "value_storage_extrinsic",
            lambda *a, converged=converged, **k: fake(*a, converged=converged, **k),
        )
        response = client.post("/api/optimization/storage-extrinsic", json=body)
        assert response.status_code == 200, response.text
        assert response.json()["meta"]["warnings"] == expected


def test_the_sdk_does_not_invent_a_headline_an_older_server_did_not_send() -> None:
    from eurogas_nexus_sdk.optimization import StorageExtrinsicResultDTO

    payload = {
        "intrinsic_value_gbp": 1.0, "rolling_intrinsic_value_gbp": 1.0,
        "lsmc_total_value_gbp": 1.0, "extrinsic_rolling_intrinsic_gbp": 0.0,
        "extrinsic_lsmc_gbp": 0.0, "extrinsic_value_gbp": 0.0, "total_value_gbp": 1.0,
        "extrinsic_share_pct": 0.0, "path_value_p10_gbp": 1.0, "path_value_p50_gbp": 1.0,
        "path_value_p90_gbp": 1.0, "lsmc_paths": 16, "rolling_intrinsic_paths": 2,
        "inventory_grid_points": 5, "solve_ms": 1.0,
    }
    assert StorageExtrinsicResultDTO.model_validate(payload).headline_method is None


# ------------------------------------------- item 4: a rolling-intrinsic re-solve without a plan


def test_a_rolling_intrinsic_resolve_without_a_plan_is_a_named_error(monkeypatch) -> None:
    real = extrinsic_module.optimize_storage_dispatch
    calls = {"n": 0}

    def flaky(facility, periods, **kwargs):
        calls["n"] += 1
        if calls["n"] <= 2:  # the intrinsic solve and the rolling base solve
            return real(facility, periods, **kwargs)
        return StorageDispatchResult(
            status="time_limit_reached", objective_value_gbp=None, decisions=(),
            terminal_inventory_mwh=None,
            warnings=("SOLVER_TIME_LIMIT_REACHED",),
        )

    monkeypatch.setattr(extrinsic_module, "optimize_storage_dispatch", flaky)
    store = StorageFacility(0, 0, 100, 20, 20)
    with pytest.raises(StorageSolveNotOptimal) as caught:
        value_storage_extrinsic(
            store, _periods([20, 22, 25, 30]),
            curve_params=TwoFactorCurveParams(), lsmc_paths=16, rolling_intrinsic_paths=2,
        )
    assert caught.value.status == "time_limit_reached"
    assert caught.value.stage == "rolling_intrinsic"
    assert (caught.value.path, caught.value.step) == (0, 1)
    assert isinstance(caught.value, ValueError)


# ------------------------------------------------------- item 6: concave ratchet curves only


@pytest.mark.parametrize(
    ("segments", "rate"),
    [
        # Injection falls slowly, then fast, then rises again: bends upward at 80.
        ((StorageRatchetSegment(0, 20, 10), StorageRatchetSegment(50, 18, 10),
          StorageRatchetSegment(80, 6, 10), StorageRatchetSegment(100, 12, 10)),
         "max_injection_mwh"),
        # Withdrawal rises slowly from the cushion, then fast: convex.
        ((StorageRatchetSegment(0, 20, 2), StorageRatchetSegment(50, 20, 5),
          StorageRatchetSegment(100, 20, 25)), "max_withdrawal_mwh"),
    ],
)
def test_a_non_concave_ratchet_curve_is_refused_at_input(segments, rate) -> None:
    facility = replace(LOSSY, ratchet_segments=segments)
    with pytest.raises(ValueError, match=f"{rate} must be concave"):
        optimize_storage_dispatch(facility, _periods([10, 20]), solver="highs")


def test_concave_and_straight_ratchet_curves_are_accepted() -> None:
    straight = (StorageRatchetSegment(0, 20, 5), StorageRatchetSegment(50, 15, 15),
                StorageRatchetSegment(100, 10, 25))
    concave = (StorageRatchetSegment(0, 20, 10), StorageRatchetSegment(50, 20, 25),
               StorageRatchetSegment(100, 8, 25))
    for segments in (straight, concave):
        result = optimize_storage_dispatch(
            replace(LOSSY, ratchet_segments=segments), _periods([10, 20]), solver="highs"
        )
        assert result.status == "optimal"


def test_the_route_refuses_a_non_concave_ratchet_curve_with_a_422() -> None:
    from fastapi.testclient import TestClient

    from eurogas_nexus.api.app import create_app
    from eurogas_nexus.core.config import Settings

    response = TestClient(create_app(Settings(api_profile="development"))).post(
        "/api/optimization/storage-dispatch",
        json={
            "facility": {
                "initial_inventory_mwh": 0, "minimum_inventory_mwh": 0,
                "maximum_inventory_mwh": 100, "maximum_injection_mwh": 20,
                "maximum_withdrawal_mwh": 25,
                "ratchet_segments": [
                    {"inventory_mwh": 0, "max_injection_mwh": 20, "max_withdrawal_mwh": 2},
                    {"inventory_mwh": 50, "max_injection_mwh": 20, "max_withdrawal_mwh": 5},
                    {"inventory_mwh": 100, "max_injection_mwh": 20, "max_withdrawal_mwh": 25},
                ],
            },
            "periods": [{"period_id": "p1", "market_price_gbp_mwh": 10}],
        },
    )
    assert response.status_code == 422
    assert "must be concave" in response.json()["detail"]["message"]


# ----------------------------------- brute force: every direction per period, each its own LP


def _fixed_direction_lp(facility: StorageFacility, prices: list[float], modes) -> float | None:
    """The best cashflow with each period's direction fixed (1 inject only, 0 withdraw only).

    Written apart from the engine: gas bought ``x_t`` and sold ``y_t`` with inventory
    ``S_t = S_{t-1} + eta_in x_t - y_t / eta_out``; each rate capped at the ratchet curve read
    at the period's opening inventory (every segment's line, the curve being concave).
    """

    n = len(prices)
    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    h.setOptionValue("threads", 1)
    inf = highspy.kHighsInf
    cost, lower, upper = [], [], []
    for t, price in enumerate(prices):
        cost.append(-(price + facility.injection_cost_gbp_mwh))
        lower.append(0.0)
        upper.append(facility.maximum_injection_mwh if modes[t] else 0.0)
    for t, price in enumerate(prices):
        cost.append(price - facility.withdrawal_cost_gbp_mwh)
        lower.append(0.0)
        upper.append(0.0 if modes[t] else facility.maximum_withdrawal_mwh)
    for t in range(n):
        cost.append(0.0)
        if t == n - 1 and facility.terminal_inventory_mwh is not None:
            lower.append(facility.terminal_inventory_mwh)
            upper.append(facility.terminal_inventory_mwh)
        else:
            lower.append(facility.minimum_inventory_mwh)
            upper.append(facility.maximum_inventory_mwh)
    h.addCols(3 * n, cost, lower, upper, 0, [], [], [])
    h.changeObjectiveSense(highspy.ObjSense.kMaximize)
    segs = facility.ratchet_segments
    for t in range(n):
        idx = [2 * n + t, t, n + t]
        val = [1.0, -facility.injection_efficiency, 1.0 / facility.withdrawal_efficiency]
        rhs = facility.initial_inventory_mwh
        if t:
            idx.append(2 * n + t - 1)
            val.append(-1.0)
            rhs = 0.0
        h.addRow(rhs, rhs, len(idx), np.array(idx, dtype=np.int32), np.array(val))
        for a, b in zip(segs, segs[1:], strict=False):
            for col, ra, rb in (
                (t, a.max_injection_mwh, b.max_injection_mwh),
                (n + t, a.max_withdrawal_mwh, b.max_withdrawal_mwh),
            ):
                slope = (rb - ra) / (b.inventory_mwh - a.inventory_mwh)
                intercept = ra - slope * a.inventory_mwh
                if t == 0:
                    cap = max(0.0, intercept + slope * facility.initial_inventory_mwh)
                    h.addRow(-inf, cap, 1, np.array([col], dtype=np.int32), np.array([1.0]))
                else:
                    h.addRow(-inf, intercept, 2, np.array([col, 2 * n + t - 1], dtype=np.int32),
                             np.array([1.0, -slope]))
    h.run()
    if h.getModelStatus() != highspy.HighsModelStatus.kOptimal:
        return None
    return h.getInfo().objective_function_value


def _brute_force(facility: StorageFacility, prices: list[float]) -> float | None:
    values = [
        _fixed_direction_lp(facility, prices, modes)
        for modes in itertools.product((0, 1), repeat=len(prices))
    ]
    feasible = [value for value in values if value is not None]
    return max(feasible) if feasible else None


def test_ratchet_dispatch_matches_a_brute_force_over_directions() -> None:
    rng = random.Random(20261228)
    for _case in range(30):
        vmax = rng.choice([8.0, 10.0, 100.0])
        initial = rng.choice([0.0, vmax, vmax / 2, round(rng.uniform(0, vmax), 3)])
        terminal = rng.choice([None, 0.0, vmax / 2, initial])
        segments = (
            StorageRatchetSegment(0.0, vmax * 0.4, vmax * 0.1),
            StorageRatchetSegment(vmax * 0.5, vmax * 0.4, vmax * 0.4),
            StorageRatchetSegment(vmax, vmax * 0.1, vmax * 0.4),
        )
        facility = StorageFacility(
            initial, 0.0, vmax,
            vmax * rng.choice([0.25, 0.4, 1.0]), vmax * rng.choice([0.25, 0.5, 1.0]),
            rng.choice([1.0, 0.9, 0.5]), rng.choice([1.0, 0.99, 0.5]),
            rng.choice([0.0, 1.0]), rng.choice([0.0, 2.0]),
            terminal, segments,
        )
        prices = [
            float(rng.choice([-100, -50, -5, -1, 0, 1, 5, 20, 30]))
            for _ in range(rng.randint(1, 6))
        ]
        result = optimize_storage_dispatch(facility, _periods(prices), solver="highs")
        brute = _brute_force(facility, prices)
        engine = result.objective_value_gbp if result.status == "optimal" else None
        assert (engine is None) == (brute is None), (facility, prices, result.status)
        if engine is not None:
            assert engine == pytest.approx(brute, abs=1e-5 * max(1.0, abs(brute)))
        for step in result.decisions:
            assert not (step.injection_mwh > 1e-7 and step.withdrawal_mwh > 1e-7)
