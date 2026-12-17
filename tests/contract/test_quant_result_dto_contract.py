"""The web's Quant result types match what the routes return (AGENTS.md Rule 2).

The Quant routes return ``{"data": result.as_dict(), "meta": ...}`` without a response model, so
OpenAPI states nothing about the result and ``check_openapi_ts_drift`` cannot compare it. This
test posts a small invented request to each route and compares the keys of ``data`` (and of its
nested rows) with the fields of the TypeScript interface in ``clients/web/src/api/quantApi.ts``
that the web reads it as. Before this test those interfaces had drifted so far that four panels
showed blanks (Wave 21B).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from eurogas_nexus.api.app import create_app
from eurogas_nexus.core.config import Settings
from scripts.ci.check_openapi_ts_drift import WEB_API_DIR, _extract_ts_interface_fields

_TOKEN = "quant-dto-contract-token"

_STORAGE_BODY = {
    "facility": {
        "initial_inventory_mwh": 0,
        "minimum_inventory_mwh": 0,
        "maximum_inventory_mwh": 1000,
        "maximum_injection_mwh": 100,
        "maximum_withdrawal_mwh": 100,
        "terminal_inventory_mwh": 0,
    },
    "periods": [{"period_id": f"p{i:02d}", "market_price_gbp_mwh": 30 + (i % 4)} for i in range(6)],
    "rolling_intrinsic_paths": 8,
    "lsmc_paths": 16,
    "inventory_grid_points": 5,
}

_LNG_BODY = {
    "cargoes": [
        {"cargo_id": "C1", "loaded_energy_mwh": 900_000, "laytime_days": 1, "fob_cost_eur_mwh": 25}
    ],
    "terminals": [
        {
            "terminal_id": terminal_id,
            "hub": hub,
            "hub_price_eur_mwh": price,
            "regas_tariff_eur_mwh": 1,
            "tank_capacity_mwh": 3_000_000,
            "initial_tank_mwh": 0,
            "max_sendout_mwh_per_day": 200_000,
            "berth_turnaround_days": 2,
        }
        for terminal_id, hub, price in (("T1", "TTF", 35), ("T2", "NBP", 34))
    ],
    "voyage_options": [
        {
            "cargo_id": "C1",
            "terminal_id": terminal_id,
            "speed_mode": "normal",
            "voyage_days": days,
            "voyage_cost_eur": 500_000,
        }
        for terminal_id, days in (("T1", 10), ("T2", 12))
    ],
    "horizon_days": 30,
    "max_anchorage_wait_days": 5,
    "must_deliver_all": True,
}

_PNL_BODY = {
    "reporting_currency": "EUR",
    "prior_positions": [{"hub": "TTF", "tenor": "2026-12", "net_mwh": 1000, "currency": "EUR"}],
    "prior_prices": {"TTF:2026-12": 34.0},
    "today_prices": {"TTF:2026-12": 35.0},
}

_MARGIN_BODY = {
    "reporting_currency": "EUR",
    "positions": [
        {
            "ccp": "ICE_CLEAR_EUROPE",
            "hub": "TTF",
            "tenor": "2026-12",
            "net_mwh": -10_000,
            "mark_price": 35.0,
        }
    ],
    "posted_collateral": 50_000,
    "available_liquidity": 200_000,
}

_ITP_CHANNELS = (("P1", "O1", "exit"), ("P1", "O2", "entry"))
_ITP_BODY = {
    "edges": [
        {
            "edge_id": "E1",
            "from_zone": "A",
            "to_zone": "B",
            "channels": [
                {"point_key": p, "operator_key": o, "direction_key": d} for p, o, d in _ITP_CHANNELS
            ],
        }
    ],
    "records": [
        {
            "point_key": p,
            "operator_key": o,
            "direction_key": d,
            "gas_day": "2026-01-01",
            "value_gwh_d": value,
        }
        for (p, o, d), value in zip(_ITP_CHANNELS, (100, 98), strict=True)
    ],
}

#: (route, request body, TS interface of ``data``, {nested key: TS interface of each row}).
#: A nested key names a list of rows, or ``key.*`` a mapping whose values are rows.
CONTRACTS: tuple[tuple[str, dict[str, Any], str, dict[str, str]], ...] = (
    (
        "/api/optimization/storage-extrinsic",
        _STORAGE_BODY,
        "StorageExtrinsicResultDTO",
        {"delta_hedge_mwh": "StorageExtrinsicDeltaHedgeDTO"},
    ),
    (
        "/api/lng/milp/optimize",
        _LNG_BODY,
        "LngMilpOptimizeResultDTO",
        {
            "assignments": "LngMilpAssignmentDTO",
            "switching_prices": "LngMilpSwitchingPriceDTO",
            "terminal_schedules": "LngMilpTerminalScheduleDTO",
        },
    ),
    (
        "/api/portfolio/pnl-explain",
        _PNL_BODY,
        "PnlExplainResultDTO",
        {"by_hub.*": "PnlExplainHubDTO"},
    ),
    (
        "/api/portfolio/margin-stress",
        _MARGIN_BODY,
        "MarginStressResultDTO",
        {"scenarios": "MarginStressScenarioDTO"},
    ),
    (
        "/api/fundamentals/itp-reconcile",
        _ITP_BODY,
        "ItpReconcileResultDTO",
        {"rows": "ItpReconciledEdgeDayDTO"},
    ),
)


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("EUROGAS_NEXUS_PUBLIC_API_TOKEN", _TOKEN)
        yield TestClient(create_app(Settings(api_profile="development")))


def _drift(where: str, keys: set[str], interface: str, source: str) -> list[str]:
    fields = _extract_ts_interface_fields(source, interface)
    missing, extra = sorted(keys - fields), sorted(fields - keys)
    if not missing and not extra:
        return []
    return [f"{where} vs {interface}: missing_in_ts={missing}, extra_in_ts={extra}"]


@pytest.mark.parametrize(
    ("route", "body", "interface", "nested"), CONTRACTS, ids=[c[0] for c in CONTRACTS]
)
def test_the_web_reads_each_quant_result_with_the_fields_the_route_returns(
    client: TestClient, route: str, body: dict[str, Any], interface: str, nested: dict[str, str]
) -> None:
    response = client.post(route, json=body, headers={"Authorization": f"Bearer {_TOKEN}"})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    source = (WEB_API_DIR / "quantApi.ts").read_text(encoding="utf-8")

    problems = _drift(route, set(data), interface, source)
    for key, row_interface in nested.items():
        if key.endswith(".*"):
            rows = list(data[key[:-2]].values())
        else:
            rows = data[key]
        assert rows, f"{route}: the sample request gives no {key} rows to compare"
        row_keys = set().union(*(set(row) for row in rows))
        problems += _drift(f"{route} {key}", row_keys, row_interface, source)

    assert not problems, (
        "The web's Quant result types drifted from the route's result; update "
        "clients/web/src/api/quantApi.ts and the panels that read it:\n" + "\n".join(problems)
    )
