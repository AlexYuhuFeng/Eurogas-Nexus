"""API tests for phase-two optimization routes."""

from __future__ import annotations

from fastapi.testclient import TestClient

from eurogas_nexus.api.app import create_app
from eurogas_nexus.core.config import Settings


def _client() -> TestClient:
    return TestClient(create_app(Settings(api_profile="development")))


def test_route_optimization_endpoint() -> None:
    response = _client().post(
        "/api/optimization/route",
        json={
            "source": "A",
            "target": "C",
            "required_capacity_mwh": 50,
            "accessible_tsos": ["TSO-1", "TSO-2"],
            "edges": [
                {
                    "edge_id": "direct",
                    "source": "A",
                    "target": "C",
                    "tariff_gbp_mwh": 4,
                    "available_capacity_mwh": 100,
                    "tso": "TSO-1",
                },
                {
                    "edge_id": "ab",
                    "source": "A",
                    "target": "B",
                    "tariff_gbp_mwh": 1,
                    "available_capacity_mwh": 100,
                    "tso": "TSO-1",
                },
                {
                    "edge_id": "bc",
                    "source": "B",
                    "target": "C",
                    "tariff_gbp_mwh": 1.5,
                    "available_capacity_mwh": 80,
                    "tso": "TSO-2",
                },
            ],
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["data"]["status"] == "optimal"
    assert payload["data"]["edge_ids"] == ["ab", "bc"]
    assert payload["data"]["human_review_required"] is True
    assert payload["meta"]["research_only"] is True
    assert payload["meta"]["human_review_required"] is True
    assert payload["meta"]["source_references"] == ["operator-input"]
    assert payload["meta"]["warnings"] == []
    # No runtime DB in this test: no run was persisted.
    assert payload["meta"]["run_id"] is None
    assert payload["meta"]["decision_context"] == "SANDBOX_SCENARIO"


def test_resource_pool_optimization_endpoint() -> None:
    response = _client().post(
        "/api/optimization/resource-pool",
        json={
            "resources": [
                {
                    "resource_id": "supply",
                    "available_mwh": 100,
                    "unit_cost_gbp_mwh": 20,
                    "minimum_take_mwh": 20,
                }
            ],
            "sale_options": [
                {
                    "option_id": "nbp",
                    "destination_node": "NBP",
                    "sale_price_gbp_mwh": 35,
                    "capacity_mwh": 80,
                    "variable_cost_gbp_mwh": 2,
                }
            ],
        },
    )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["status"] == "optimal"
    assert payload["objective_value_gbp"] == 1040
    assert payload["unsold_volume_mwh"] == 20


def test_capacity_optimization_endpoint() -> None:
    response = _client().post(
        "/api/optimization/capacity",
        json={
            "required_capacity_mwh": 90,
            "expected_throughput_mwh": 20,
            "products": [
                {"product_id": "small", "capacity_mwh": 40, "fixed_cost_gbp": 100},
                {"product_id": "medium", "capacity_mwh": 70, "fixed_cost_gbp": 180},
                {
                    "product_id": "monthly",
                    "capacity_mwh": 30,
                    "fixed_cost_gbp": 40,
                    "variable_cost_gbp_mwh": 1,
                },
            ],
        },
    )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["selected_product_ids"] == ["medium", "monthly"]
    # 180 + 40 fixed; the 20 MWh throughput flows on "medium" (no variable charge).
    assert payload["total_cost_gbp"] == 220


def test_contract_optimization_endpoint() -> None:
    response = _client().post(
        "/api/optimization/contracts",
        json={
            "market_price_gbp_mwh": 30,
            "demand_limit_mwh": 40,
            "resources": [
                {
                    "resource_id": "contract",
                    "available_mwh": 100,
                    "unit_cost_gbp_mwh": 20,
                    "minimum_take_mwh": 10,
                }
            ],
        },
    )

    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["status"] == "optimal"
    assert payload["dispatches"][0]["quantity_mwh"] == 40
    assert payload["objective_value_gbp"] == 400


def test_optimization_domain_validation_returns_structured_422() -> None:
    response = _client().post(
        "/api/optimization/resource-pool",
        json={
            "resources": [
                {
                    "resource_id": "invalid",
                    "available_mwh": 10,
                    "unit_cost_gbp_mwh": 20,
                    "minimum_take_mwh": 8,
                    "maximum_take_mwh": 5,
                }
            ],
            "sale_options": [],
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "optimization_input_invalid"


def test_capacity_optimization_refuses_more_products_than_it_can_enumerate() -> None:
    from eurogas_quant.optimization.capacity import MAX_CAPACITY_PRODUCTS

    response = _client().post(
        "/api/optimization/capacity",
        json={
            "required_capacity_mwh": 5,
            "products": [
                {"product_id": f"p{i}", "capacity_mwh": 1, "fixed_cost_gbp": i}
                for i in range(MAX_CAPACITY_PRODUCTS + 1)
            ],
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "optimization_input_invalid"
