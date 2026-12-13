"""Optimisation requests may state ``currency``; every result says what currency its money is in.

The engines are currency-agnostic: money comes back in the currency of the prices supplied, in
fields named ``*_gbp`` for history's sake. These tests pin the label (lead's decision,
2026-12-04; ``optimization/run_currency.py``) on every ``/api/optimization`` route and
functional-run kind whose request carries prices or whose result carries money:

* a stated currency is echoed, even when it differs from a named hub's registry currency;
* with none stated, the hub registry's currency when every hub the request names agrees
  (TTF -> EUR, NBP -> GBP), else ``null`` with a note;
* RUNTIME_DECISION runs are GBP (their composition translates to GBP) and refuse another;
* an unknown or mis-spelt code (``XYZ``, ``GBp``, ``eur``) is a 422;
* no number changes: the result with the field equals the result without it, and both equal
  the figures the branch base returns for the same request (pinned below).

All fixtures are invented values.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from eurogas_nexus.api.app import create_app
from eurogas_nexus.application.functional_comparison import JointComparison, attribute_joint
from eurogas_nexus.core.config import Settings
from eurogas_nexus.domain.ontology.currency import CURRENCIES
from eurogas_nexus.domain.ontology.markets import Commodity, MarketStatus, markets
from eurogas_nexus.optimization.joint import JointRequest, optimize_joint
from eurogas_nexus.optimization.run_currency import (
    NO_CURRENCY_NOTE,
    RUNTIME_CURRENCY_NOTE,
    label_run_currency,
)

LABEL = ("currency", "currency_note")


def _client() -> TestClient:
    return TestClient(create_app(Settings(api_profile="development")))


def _numbers(data: dict) -> dict:
    """The result without its currency label and its wall-clock time."""

    return {k: v for k, v in data.items() if k not in (*LABEL, "solve_ms")}


# --- request bodies (invented) ---


def route_body(source: str = "A", middle: str = "B", target: str = "C") -> dict:
    return {
        "source": source,
        "target": target,
        "required_capacity_mwh": 50,
        "accessible_tsos": ["TSO-1", "TSO-2"],
        "edges": [
            {"edge_id": "direct", "source": source, "target": target, "tariff_gbp_mwh": 4,
             "available_capacity_mwh": 100, "tso": "TSO-1"},
            {"edge_id": "ab", "source": source, "target": middle, "tariff_gbp_mwh": 1,
             "available_capacity_mwh": 100, "tso": "TSO-1"},
            {"edge_id": "bc", "source": middle, "target": target, "tariff_gbp_mwh": 1.5,
             "available_capacity_mwh": 80, "tso": "TSO-2"},
        ],
    }


def pool_body(destination: str = "X") -> dict:
    return {
        "resources": [
            {"resource_id": "supply", "available_mwh": 100, "unit_cost_gbp_mwh": 20,
             "minimum_take_mwh": 20, "source_node": "FIELD"}
        ],
        "sale_options": [
            {"option_id": "sale", "destination_node": destination, "sale_price_gbp_mwh": 25,
             "capacity_mwh": 60, "variable_cost_gbp_mwh": 1}
        ],
    }


def capacity_body() -> dict:
    return {
        "products": [
            {"product_id": "firm", "capacity_mwh": 60, "fixed_cost_gbp": 100,
             "variable_cost_gbp_mwh": 0.5},
            {"product_id": "flex", "capacity_mwh": 40, "fixed_cost_gbp": 30,
             "variable_cost_gbp_mwh": 1.0, "firmness": "interruptible"},
        ],
        "required_capacity_mwh": 90,
        "expected_throughput_mwh": 80,
    }


def contracts_body() -> dict:
    return {
        "resources": [
            {"resource_id": "cheap", "available_mwh": 50, "unit_cost_gbp_mwh": 18,
             "minimum_take_mwh": 10},
            {"resource_id": "dear", "available_mwh": 50, "unit_cost_gbp_mwh": 26,
             "minimum_take_mwh": 5},
        ],
        "market_price_gbp_mwh": 24,
        "demand_limit_mwh": 80,
    }


FACILITY = {
    "initial_inventory_mwh": 0,
    "minimum_inventory_mwh": 0,
    "maximum_inventory_mwh": 1000,
    "maximum_injection_mwh": 100,
    "maximum_withdrawal_mwh": 100,
    "terminal_inventory_mwh": 0,
}


def dispatch_body() -> dict:
    prices = [20, 22, 30, 35]
    return {
        "facility": {**FACILITY, "injection_cost_gbp_mwh": 0.5, "withdrawal_cost_gbp_mwh": 0.5},
        "periods": [
            {"period_id": f"p{i}", "market_price_gbp_mwh": price}
            for i, price in enumerate(prices)
        ],
        "inventory_step_mwh": 50,
    }


def extrinsic_body() -> dict:
    return {
        "facility": dict(FACILITY),
        "periods": [
            {"period_id": f"p{i:02d}", "market_price_gbp_mwh": 30 + (i % 4) + 5 * ((i // 6) % 2)}
            for i in range(6)
        ],
        "rolling_intrinsic_paths": 8,
        "lsmc_paths": 64,
        "inventory_grid_points": 11,
        "seed": 7,
    }


#: Every sandbox route whose request takes prices, its body, and whether it names hubs.
SANDBOX = {
    "route": (route_body, True),
    "resource-pool": (pool_body, True),
    "capacity": (capacity_body, False),
    "contracts": (contracts_body, False),
    "storage-dispatch": (dispatch_body, False),
    "storage-extrinsic": (extrinsic_body, False),
}

#: Figures the branch base (``arch/extjob``, before this change) returns for the bodies above,
#: recorded by running the same requests there, each checked by hand. The label must not move
#: any of them.
BASE_FIGURES = {
    # A-B-C at 1 + 1.5 beats the direct 4; B-C caps it at 80 MWh.
    "route": {"total_cost_gbp_mwh": 2.5, "bottleneck_capacity_mwh": 80.0},
    # 60 MWh sold at 25 - 1 - 20 = 4 a MWh.
    "resource-pool": {"objective_value_gbp": 240.0},
    # Both products (100 + 30 fixed) and 80 MWh used: 60 x 0.5 + 20 x 1.0 variable.
    "capacity": {"total_cost_gbp": 180.0},
    # 50 MWh at 24 - 18 = 6, and the dear contract's 5 MWh minimum at 24 - 26 = -2.
    "contracts": {"objective_value_gbp": 290.0},
    # Inject 100 at 20.5 and 22.5, withdraw 100 at 29.5 and 34.5.
    "storage-dispatch": {"objective_value_gbp": 2100.0},
    # Intrinsic 100 MWh x ((32 + 33 + 31) - (30 + 31 + 30)) = 500; rolling intrinsic 591.52.
    "storage-extrinsic": {"intrinsic_value_gbp": 500.0, "total_value_gbp": 591.52},
}


def post(path: str, body: dict, client: TestClient | None = None):
    return (client or _client()).post(f"/api/optimization/{path}", json=body)


# --- the vocabulary ---


def test_every_gas_hub_currency_in_the_registry_is_an_allowed_code() -> None:
    hubs = markets(commodity=Commodity.NATURAL_GAS, include=tuple(MarketStatus))
    assert hubs
    assert {hub.currency for hub in hubs} <= set(CURRENCIES)


def test_the_label_rule() -> None:
    assert label_run_currency(None, ["TTF"]).currency == "EUR"
    assert label_run_currency(None, ["NBP"]).currency == "GBP"
    # An alias names its hub (VTP is CEGH); free text that only contains a hub names none.
    assert label_run_currency(None, ["VTP"]).currency == "EUR"
    assert label_run_currency(None, ["TTF entry"]).as_dict() == {
        "currency": None, "currency_note": NO_CURRENCY_NOTE
    }
    # All the hubs share one currency: that one.
    assert label_run_currency(None, ["TTF", "THE", "Bacton"]).currency == "EUR"
    # Hubs of two currencies: none.
    assert label_run_currency(None, ["NBP", "TTF"]).as_dict() == {
        "currency": None, "currency_note": NO_CURRENCY_NOTE
    }
    # A stated currency is kept as stated, also against the registry; the note says so.
    stated = label_run_currency("EUR", ["NBP"])
    assert stated.currency == "EUR"
    assert "NBP quotes in GBP" in stated.currency_note
    agreeing = label_run_currency("EUR", ["TTF"])
    assert agreeing.as_dict() == {"currency": "EUR", "currency_note": None}
    # A power zone or an LNG marker is not a gas hub.
    assert label_run_currency(None, ["JKM"]).currency is None


# --- every sandbox route ---


@pytest.mark.parametrize("path", sorted(SANDBOX))
def test_without_currency_and_without_a_hub_the_currency_is_null_with_a_note(path) -> None:
    body, _ = SANDBOX[path]
    response = post(path, body())
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["currency"] is None
    assert data["currency_note"] == NO_CURRENCY_NOTE


@pytest.mark.parametrize("path", sorted(SANDBOX))
@pytest.mark.parametrize("code", ["EUR", "GBP", "USD"])
def test_a_stated_currency_is_echoed_and_moves_no_number(path, code) -> None:
    body, _ = SANDBOX[path]
    client = _client()
    without = post(path, body(), client)
    stated = post(path, {**body(), "currency": code}, client)
    assert without.status_code == stated.status_code == 200, stated.text
    assert stated.json()["data"]["currency"] == code
    assert stated.json()["data"]["currency_note"] is None
    assert _numbers(stated.json()["data"]) == _numbers(without.json()["data"])
    assert stated.json()["meta"]["warnings"] == without.json()["meta"]["warnings"]


@pytest.mark.parametrize("path", sorted(BASE_FIGURES))
def test_the_figures_are_the_branch_bases(path) -> None:
    body, _ = SANDBOX[path]
    for extra in ({}, {"currency": "EUR"}):
        data = post(path, {**body(), **extra}).json()["data"]
        for field, value in BASE_FIGURES[path].items():
            assert data[field] == pytest.approx(value, abs=1e-9), (path, field, extra)


@pytest.mark.parametrize("path", sorted(SANDBOX))
@pytest.mark.parametrize("code", ["XYZ", "GBp", "eur", "EURO", "", 978])
def test_an_unknown_or_misspelt_code_is_refused(path, code) -> None:
    body, _ = SANDBOX[path]
    response = post(path, {**body(), "currency": code})
    assert response.status_code == 422, response.text
    assert "currency" in response.text


@pytest.mark.parametrize(
    ("path", "hubbed", "expected"),
    [
        ("route", lambda: route_body("TTF", "B", "THE"), "EUR"),
        ("route", lambda: route_body("NBP", "Bacton", "NBP-exit"), "GBP"),
        ("resource-pool", lambda: pool_body("TTF"), "EUR"),
        ("resource-pool", lambda: pool_body("NBP"), "GBP"),
    ],
)
def test_without_currency_a_route_naming_hubs_takes_the_registry_currency(
    path, hubbed, expected
) -> None:
    client = _client()
    response = post(path, hubbed(), client)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["currency"] == expected
    assert "hub registry" in data["currency_note"]
    # The same figures as the unhubbed request with the same prices.
    plain = post(path, SANDBOX[path][0](), client).json()["data"]
    for field, value in BASE_FIGURES[path].items():
        assert data[field] == plain[field] == pytest.approx(value)


def test_a_route_across_hubs_of_two_currencies_says_so() -> None:
    data = post("route", route_body("NBP", "Bacton", "TTF")).json()["data"]
    assert data["currency"] is None
    assert data["currency_note"] == NO_CURRENCY_NOTE


def test_a_stated_currency_that_contradicts_the_hub_is_kept_not_refused() -> None:
    response = post("resource-pool", {**pool_body("NBP"), "currency": "EUR"})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["currency"] == "EUR"
    assert "NBP quotes in GBP" in data["currency_note"]
    assert data["objective_value_gbp"] == pytest.approx(BASE_FIGURES["resource-pool"][
        "objective_value_gbp"])


def test_nomination_window_carries_no_money_and_no_label() -> None:
    response = post(
        "nomination-window",
        {"initial_quantity_mwh": 100, "instructions": [], "windows": []},
    )
    assert response.status_code == 200, response.text
    assert "currency" not in response.json()["data"]


# --- persisted evidence ---


def test_the_persisted_run_keeps_the_label(tmp_path, monkeypatch) -> None:
    from sqlalchemy import create_engine

    from eurogas_nexus.db.base import Base

    url = f"sqlite+pysqlite:///{(tmp_path / 'runs.sqlite').as_posix()}"
    Base.metadata.create_all(create_engine(url))
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DB_DSN", raising=False)
    client = _client()
    response = post("route", {**route_body(), "currency": "EUR"}, client)
    run_id = response.json()["meta"]["run_id"]
    assert run_id
    run = client.get(f"/api/optimization/runs/{run_id}").json()["data"]
    assert run["input_snapshot"]["currency"] == "EUR"
    assert run["output_snapshot"]["currency"] == "EUR"


# --- RUNTIME_DECISION: priced in GBP by the composition ---


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("resource-pool", {"portfolio_id": "p1"}),
        ("storage-dispatch", {"facility_id": "fac-runtime", "gas_day": "2026-01-01"}),
    ],
)
def test_runtime_refuses_a_currency_other_than_gbp(path, body) -> None:
    response = post(path, {**body, "decision_context": "RUNTIME_DECISION", "currency": "EUR"})
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "runtime_decision_currency_mismatch"


def test_runtime_storage_dispatch_is_gbp(tmp_path, monkeypatch) -> None:
    from tests.api.test_storage_nomination_runtime_api import GAS_DAY, _configure

    _configure(tmp_path, monkeypatch)
    client = _client()
    body = {
        "decision_context": "RUNTIME_DECISION",
        "facility_id": "fac-runtime",
        "gas_day": GAS_DAY,
        "max_periods": 2,
        "inventory_step_mwh": 25,
    }
    plain = post("storage-dispatch", body, client)
    stated = post("storage-dispatch", {**body, "currency": "GBP"}, client)
    assert plain.status_code == stated.status_code == 200, plain.text
    assert plain.json()["data"]["currency"] == "GBP"
    assert plain.json()["data"]["currency_note"] == RUNTIME_CURRENCY_NOTE
    assert stated.json()["data"]["currency"] == "GBP"
    assert stated.json()["data"]["currency_note"] is None
    assert _numbers(plain.json()["data"]) == _numbers(stated.json()["data"])


def test_runtime_resource_pool_and_portfolio_network_are_gbp(tmp_path, monkeypatch) -> None:
    from tests.api.test_portfolio_network_api import _configured_client, _post

    client, _, _ = _configured_client(tmp_path, monkeypatch)
    network = _post(client)
    assert network.status_code == 200, network.text
    assert network.json()["data"]["currency"] == "GBP"
    assert network.json()["data"]["currency_note"] == RUNTIME_CURRENCY_NOTE
    # It takes no prices and no currency (its request forbids extra fields, as before).
    assert _post(client, currency="GBP").status_code == 422

    body = {"portfolio_id": "portfolio-runtime", "decision_context": "RUNTIME_DECISION",
            "gas_day": "2026-01-01"}
    pool = post("resource-pool", body, client)
    assert pool.status_code == 200, pool.text
    assert pool.json()["data"]["currency"] == "GBP"
    stated = post("resource-pool", {**body, "currency": "GBP"}, client)
    assert stated.json()["data"]["currency"] == "GBP"
    assert _numbers(stated.json()["data"]) == _numbers(pool.json()["data"])


# --- joint optimisation and its attribution (functional runs) ---


def joint_payload(node: str = "N", **extra) -> dict:
    return {
        "days": ["2026-01-01"],
        "supplies": [{"supply_id": "s", "node": node, "day": "2026-01-01", "maximum_mwh": 10,
                      "cost_gbp_mwh": 20, "annual_financing_rate_pct": 0, "funding_days": 0,
                      "day_count": "ACT/365F"}],
        "sales": [{"sale_id": "d", "node": node, "day": "2026-01-01", "maximum_mwh": 10,
                   "value_gbp_mwh": 25}],
        **extra,
    }


def test_joint_result_states_its_currency_and_keeps_its_numbers() -> None:
    plain = optimize_joint(JointRequest.model_validate(joint_payload()))
    assert plain["currency"] is None and plain["currency_note"] == NO_CURRENCY_NOTE
    assert plain["net_value_gbp"] == pytest.approx(50.0)  # 10 MWh x (25 - 20), by hand
    hub = optimize_joint(JointRequest.model_validate(joint_payload("TTF")))
    assert hub["currency"] == "EUR"
    stated = optimize_joint(JointRequest.model_validate(joint_payload(currency="GBP")))
    assert stated["currency"] == "GBP" and stated["currency_note"] is None
    assert _numbers(stated) == _numbers(plain)
    with pytest.raises(ValidationError):
        JointRequest.model_validate(joint_payload(currency="GBp"))


def test_joint_attribution_states_the_common_currency_or_none() -> None:
    same = attribute_joint(JointComparison(
        left=joint_payload(currency="EUR"), right=joint_payload(currency="EUR")
    ))
    assert same["status"] == "COMPLETE" and same["currency"] == "EUR"
    mixed = attribute_joint(JointComparison(
        left=joint_payload(currency="EUR"), right=joint_payload("NBP")
    ))
    assert mixed["currency"] is None
    assert "left EUR, right GBP" in mixed["currency_note"]
    assert mixed["total_change_gbp"] == same["total_change_gbp"]


# --- SDK ---


def test_the_sdk_sends_and_reads_the_currency(monkeypatch) -> None:
    from eurogas_nexus_sdk.optimization import (
        optimize_capacity,
        optimize_contracts,
        optimize_resource_pool,
        optimize_route,
        optimize_storage_dispatch,
        optimize_storage_extrinsic,
    )

    server = _client()
    sent: list[dict] = []

    def fake_post(url, *, json, timeout, **kwargs):
        sent.append(json)
        response = server.post(httpx.URL(url).path, json=json)
        return httpx.Response(response.status_code, content=response.content,
                              request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    base = "http://nexus.test"
    route = route_body("TTF", "B", "THE")
    calls = [
        lambda c: optimize_route(base, source=route["source"], target=route["target"],
                                 required_capacity_mwh=50, edges=route["edges"],
                                 accessible_tsos=route["accessible_tsos"], currency=c),
        lambda c: optimize_resource_pool(base, **pool_body(), currency=c),
        lambda c: optimize_capacity(base, **capacity_body(), currency=c),
        lambda c: optimize_contracts(base, **contracts_body(), currency=c),
        lambda c: optimize_storage_dispatch(base, **dispatch_body(), currency=c),
        lambda c: optimize_storage_extrinsic(base, **extrinsic_body(), currency=c),
    ]
    for call in calls:
        stated = call("USD")
        assert sent[-1]["currency"] == "USD"
        # Kept as stated (on the TTF-THE route the note says the hubs quote in EUR).
        assert stated.data.currency == "USD"
        unstated = call(None)
        # Not stated: not sent, so the request is the one an older SDK sends.
        assert "currency" not in sent[-1]
        assert unstated.data.currency in (None, "EUR")
        assert unstated.data.currency_note
        assert _numbers(stated.data.model_dump()) == _numbers(unstated.data.model_dump())
    # An older server's result (no label) still reads.
    from eurogas_nexus_sdk.optimization import RouteResultDTO

    assert RouteResultDTO.model_validate({"status": "optimal"}).currency is None


# --- the background storage-extrinsic run (functional-run kind STORAGE_EXTRINSIC) ---

from tests.api.test_storage_extrinsic_background_run import (  # noqa: E402
    LIVE,
    RUNS,
    desk,  # noqa: F401  (fixture)
    submit,
    valuation,
    without_timing,
)


def test_the_run_carries_the_currency_and_a_replay_keeps_it(desk):  # noqa: F811
    clients, _ = desk
    alice = clients["alice"]
    body = valuation(currency="EUR")
    live = alice.post(LIVE, json=body).json()["data"]
    queued = submit(alice, body, key="eur")
    assert queued.status_code == 202, queued.text
    run_id = queued.json()["data"]["run_id"]
    run = alice.get(f"{RUNS}/{run_id}").json()["data"]
    assert run["inputs"]["currency"] == "EUR"
    assert run["result"]["currency"] == "EUR" and run["result"]["currency_note"] is None
    assert without_timing(run["result"]) == without_timing(live)
    replay = alice.post(
        f"/api/functional-runs/{run_id}/replay", json={"idempotency_key": "eur-replay"}
    )
    assert replay.status_code == 202, replay.text
    replayed = alice.get(f"{RUNS}/{replay.json()['data']['run_id']}").json()["data"]
    assert replayed["result"]["currency"] == "EUR"
    assert without_timing(replayed["result"]) == without_timing(run["result"])
    # Without the field: null with the note, and the same numbers.
    plain = alice.get(
        f"{RUNS}/{submit(alice, valuation(), key='plain').json()['data']['run_id']}"
    ).json()["data"]["result"]
    assert plain["currency"] is None and plain["currency_note"] == NO_CURRENCY_NOTE
    assert _numbers(plain) == _numbers(run["result"])


@pytest.mark.parametrize("code", ["XYZ", "GBp"])
def test_the_run_refuses_an_unknown_currency_at_submission(desk, code):  # noqa: F811
    clients, _ = desk
    response = submit(clients["alice"], valuation(currency=code))
    assert response.status_code == 422, response.text
    generic = clients["alice"].post(
        "/api/functional-runs",
        json={"kind": "STORAGE_EXTRINSIC", "inputs": valuation(currency=code),
              "idempotency_key": "g"},
    )
    assert generic.status_code == 422, generic.text


def test_a_joint_run_carries_the_currency(desk):  # noqa: F811
    clients, _ = desk
    alice = clients["alice"]
    queued = alice.post(
        "/api/functional-runs",
        json={"kind": "JOINT_OPTIMIZATION", "inputs": joint_payload("NBP"),
              "idempotency_key": "joint"},
    )
    assert queued.status_code == 202, queued.text
    run = alice.get(f"/api/functional-runs/{queued.json()['data']['run_id']}").json()["data"]
    assert run["result"]["currency"] == "GBP"
    refused = alice.post(
        "/api/functional-runs",
        json={"kind": "JOINT_OPTIMIZATION", "inputs": joint_payload(currency="eur"),
              "idempotency_key": "joint-bad"},
    )
    assert refused.status_code == 422, refused.text


def test_the_sdk_client_submits_the_run_with_its_currency(desk):  # noqa: F811
    from eurogas_nexus_sdk import NexusClient

    clients, _ = desk
    server = clients["alice"]

    def forward(request: httpx.Request) -> httpx.Response:
        response = server.request(
            request.method, request.url.path, content=request.content,
            headers={"content-type": "application/json"},
        )
        return httpx.Response(response.status_code, content=response.content, request=request)

    body = valuation()
    with NexusClient(
        "https://nexus.test", fallback_to_env=False, transport=httpx.MockTransport(forward)
    ) as client:
        common = {k: body[k] for k in ("facility", "periods", "lsmc_paths",
                                       "rolling_intrinsic_paths", "inventory_grid_points",
                                       "seed")}
        live = client.optimization.storage_extrinsic(**common, currency="GBP")
        assert live.data.currency == "GBP"
        queued = client.optimization.submit_storage_extrinsic_run(
            **common, idempotency_key="sdk-gbp", currency="GBP"
        )
        read = client.optimization.get_storage_extrinsic_run(queued.data.run_id)
    assert read.data.result is not None and read.data.result.currency == "GBP"
    assert read.data.inputs["currency"] == "GBP"
