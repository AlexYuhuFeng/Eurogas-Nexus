"""The storage-extrinsic route bounds its rolling-intrinsic work (engine review 2026-12-03).

Rolling intrinsic re-solves the dispatch once per path for each period after the first. At
the old request maximum (256 paths over 60 periods, 15,104 solves) the route took 11-15 s on
one thread; the bound keeps a request to a few seconds and refuses the rest with a 422.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from eurogas_nexus.api.app import create_app
from eurogas_nexus.api.routes.public.optimization import StorageExtrinsicRequest
from eurogas_nexus.core.config import Settings
from eurogas_quant.optimization.storage_extrinsic import (
    MAX_ROLLING_INTRINSIC_SOLVES,
    rolling_intrinsic_solves,
)

FACILITY = {
    "initial_inventory_mwh": 0,
    "minimum_inventory_mwh": 0,
    "maximum_inventory_mwh": 1000,
    "maximum_injection_mwh": 100,
    "maximum_withdrawal_mwh": 100,
    "terminal_inventory_mwh": 0,
}


def _body(periods: int, paths: int) -> dict:
    return {
        "facility": FACILITY,
        "periods": [
            {"period_id": f"p{i:02d}", "market_price_gbp_mwh": 30 + (i % 4)}
            for i in range(periods)
        ],
        "rolling_intrinsic_paths": paths,
        "lsmc_paths": 16,
        "inventory_grid_points": 5,
    }


def test_the_solve_count_is_paths_times_the_periods_after_the_first() -> None:
    assert rolling_intrinsic_solves(60, 64) == 64 * 59 == 3776
    assert rolling_intrinsic_solves(2, 256) == 256
    assert MAX_ROLLING_INTRINSIC_SOLVES == 4096


def test_the_default_paths_over_the_most_periods_stay_inside_the_bound() -> None:
    request = StorageExtrinsicRequest(**_body(60, 64))
    assert request.rolling_intrinsic_paths == 64


def test_the_bound_itself_is_accepted_and_one_more_path_is_refused() -> None:
    # 4096 / 16 periods after the first = 256 paths exactly at 17 periods.
    StorageExtrinsicRequest(**_body(17, 256))
    with pytest.raises(ValidationError, match="at most 4096"):
        StorageExtrinsicRequest(**_body(18, 256))


def test_the_route_refuses_the_old_maximum_with_a_422() -> None:
    client = TestClient(create_app(Settings(api_profile="development")))
    response = client.post("/api/optimization/storage-extrinsic", json=_body(60, 256))
    assert response.status_code == 422
    assert "15104 dispatch solves" in response.text
