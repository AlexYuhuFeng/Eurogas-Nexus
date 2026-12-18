"""The LNG fleet MILP answers the largest request the API accepts within a stated time.

Desk review 2026-12-03, test 8 (MILP half). ``POST /api/lng/milp/optimize`` accepts up to the
sizes in its request model (read from the model here, not copied): 30 cargoes, 20 terminals,
500 voyage options, a 120-day horizon and 30 days' anchorage wait, about 15,500 binaries. Before
``MILP_TIME_LIMIT_SECONDS`` was set, the tight instance below (small tanks and send-out) held
the request in HiGHS for 171.5 s before proving its optimum, and another of the same shape was
still unsolved after 600 s (2026-12-03, one machine); with the limit it stops at 10.1 s.

Stated bound: one request finishes within ``MILP_TIME_LIMIT_SECONDS`` plus
:data:`OVERHEAD_SECONDS` (model building in Python, the switching-price frontier, serialisation
and a loaded CI runner). A solve stopped by the limit says so (``status="time_limit_reached"``,
``feasible=False``, no schedule), never a partial plan. A request above the sizes is refused.
"""

from __future__ import annotations

import random
import time

import pytest
from fastapi.testclient import TestClient

from eurogas_nexus.api.routes.public.lng import LngMilpOptimizeBody
from eurogas_quant.lng import milp_optimizer
from eurogas_quant.lng.milp_optimizer import (
    MILP_TIME_LIMIT_SECONDS,
    TIME_LIMIT_STATUS,
    LngCargoInput,
    LngTerminalInput,
    VoyageSpeedOption,
    optimize_lng_fleet_milp,
)

#: Time allowed beyond the solver's own limit for one maximum-size request.
OVERHEAD_SECONDS = 10.0
ROUTE = "/api/lng/milp/optimize"


def _limits() -> dict[str, int]:
    props = LngMilpOptimizeBody.model_json_schema()["properties"]
    return {
        "cargoes": props["cargoes"]["maxItems"],
        "terminals": props["terminals"]["maxItems"],
        "voyage_options": props["voyage_options"]["maxItems"],
        "horizon_days": props["horizon_days"]["maximum"],
        "max_anchorage_wait_days": props["max_anchorage_wait_days"]["maximum"],
    }


def _max_body(*, tight: bool, seed: int = 0, extra: str | None = None) -> dict:
    """A request at every size limit, with invented values (``extra`` adds one item more)."""

    limits = _limits()
    rng = random.Random(seed)
    n_cargoes = limits["cargoes"] + (extra == "cargoes")
    n_terminals = limits["terminals"] + (extra == "terminals")
    n_options = limits["voyage_options"] + (extra == "voyage_options")
    cargoes = [
        {
            "cargo_id": f"C{i:02d}",
            "loaded_energy_mwh": round(rng.uniform(800_000, 1_100_000), 1),
            "laytime_days": rng.randint(0, 3),
            "fob_cost_eur_mwh": round(rng.uniform(20, 30), 2),
        }
        for i in range(n_cargoes)
    ]
    terminals = [
        {
            "terminal_id": f"T{j:02d}",
            "hub": rng.choice(["TTF", "THE", "PEG", "ZTP", "NBP"]),
            "hub_price_eur_mwh": round(rng.uniform(28, 40), 2),
            "regas_tariff_eur_mwh": round(rng.uniform(0.5, 3), 2),
            "tank_capacity_mwh": round(
                rng.uniform(1_000_000, 2_500_000) if tight else rng.uniform(2_000_000, 5_000_000)
            ),
            "initial_tank_mwh": 0.0,
            "max_sendout_mwh_per_day": round(
                rng.uniform(40_000, 150_000) if tight else rng.uniform(100_000, 400_000)
            ),
            "berth_turnaround_days": rng.randint(1, 4),
        }
        for j in range(n_terminals)
    ]
    options: list[dict] = []
    seen: set[tuple] = set()
    while len(options) < n_options:
        key = (
            rng.randrange(n_cargoes),
            rng.randrange(n_terminals),
            rng.choice(["eco", "normal", "fast"]),
            rng.randint(5, 60),
        )
        if key in seen:
            continue
        seen.add(key)
        options.append(
            {
                "cargo_id": f"C{key[0]:02d}",
                "terminal_id": f"T{key[1]:02d}",
                "speed_mode": key[2],
                "voyage_days": key[3],
                "voyage_cost_eur": round(rng.uniform(300_000, 2_000_000)),
            }
        )
    return {
        "cargoes": cargoes,
        "terminals": terminals,
        "voyage_options": options,
        "horizon_days": limits["horizon_days"] + (extra == "horizon_days"),
        "max_anchorage_wait_days": limits["max_anchorage_wait_days"]
        + (extra == "max_anchorage_wait_days"),
        "must_deliver_all": True,
    }


def _domain_inputs(body: dict):
    return (
        [LngCargoInput(**c) for c in body["cargoes"]],
        [LngTerminalInput(**t) for t in body["terminals"]],
        [VoyageSpeedOption(**v) for v in body["voyage_options"]],
    )


@pytest.fixture()
def client() -> TestClient:
    # Function scope: the suite's autouse fixture gives each test's client the deployment token.
    from apps.api.main import app

    return TestClient(app)


def test_the_solver_limit_is_bounded() -> None:
    assert 0.0 < MILP_TIME_LIMIT_SECONDS <= 30.0
    assert _limits() == {
        "cargoes": 30,
        "terminals": 20,
        "voyage_options": 500,
        "horizon_days": 120,
        "max_anchorage_wait_days": 30,
    }


@pytest.mark.parametrize("tight", [False, True], ids=["roomy-tanks", "tight-tanks"])
def test_the_largest_accepted_request_finishes_within_the_stated_time(
    client: TestClient, tight: bool
) -> None:
    body = _max_body(tight=tight)
    LngMilpOptimizeBody.model_validate(body)  # accepted as it stands

    started = time.perf_counter()
    response = client.post(ROUTE, json=body)
    elapsed = time.perf_counter() - started

    assert response.status_code == 200, response.text
    assert elapsed < MILP_TIME_LIMIT_SECONDS + OVERHEAD_SECONDS, elapsed
    result = response.json()["data"]
    if result["status"] == "optimal":
        assert result["feasible"] is True
        assert len(result["assignments"]) == len(body["cargoes"])
    else:
        # Stopped by the limit: said so, and no schedule is offered as the plan.
        assert result["status"] == TIME_LIMIT_STATUS
        assert result["feasible"] is False
        assert result["assignments"] == [] and result["terminal_schedules"] == []
    if not tight:
        # Measured 0.6-6.6 s on 2026-12-03 for this roomy instance: it is solved, not cut off.
        assert result["status"] == "optimal"


def test_a_solve_stopped_by_the_time_limit_says_so_and_offers_no_plan(monkeypatch) -> None:
    # The tight maximum instance does not finish in HiGHS within minutes; half a second
    # always stops it, so the limit path is exercised without waiting the shipped ten seconds.
    monkeypatch.setattr(milp_optimizer, "MILP_TIME_LIMIT_SECONDS", 0.5)
    body = _max_body(tight=True)
    cargoes, terminals, options = _domain_inputs(body)

    started = time.perf_counter()
    result = optimize_lng_fleet_milp(
        cargoes,
        terminals,
        options,
        horizon_days=body["horizon_days"],
        max_anchorage_wait_days=body["max_anchorage_wait_days"],
    )
    elapsed = time.perf_counter() - started

    assert elapsed < 0.5 + OVERHEAD_SECONDS
    assert result.status == TIME_LIMIT_STATUS
    assert result.feasible is False
    assert result.assignments == () and result.terminal_schedules == ()
    assert result.switching_prices == ()
    assert result.total_portfolio_margin_eur == 0.0


@pytest.mark.parametrize(
    "extra",
    ["cargoes", "terminals", "voyage_options", "horizon_days", "max_anchorage_wait_days"],
)
def test_a_request_above_the_sizes_is_refused_before_solving(
    client: TestClient, extra: str, monkeypatch
) -> None:
    def must_not_solve(*_a, **_k):
        raise AssertionError("an oversized request reached the solver")

    monkeypatch.setattr(milp_optimizer, "optimize_lng_fleet_milp", must_not_solve)
    response = client.post(ROUTE, json=_max_body(tight=False, extra=extra))
    assert response.status_code == 422, response.text
