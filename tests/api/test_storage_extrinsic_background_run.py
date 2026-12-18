"""Storage extrinsic valuation as a background functional run (kind ``STORAGE_EXTRINSIC``).

The live route values in the request thread and refuses more than 4,096 rolling-intrinsic
solves (PR #92). The same request runs through the existing functional run system with a larger
budget (15,104 solves: 256 paths over 60 periods, the old route maximum). These tests drive the
real app over authenticated HTTP against a SQLite run store: submission validation, the same
numbers as the live route, a request refused live but run in the background, failures stated
with their reason, the deadline, the thread setting and the permission the live route needs.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from eurogas_nexus.api.app import create_app
from eurogas_nexus.application import functional_runs
from eurogas_nexus.core.config import Settings
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models.functional import FunctionalRunRecord
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)
from eurogas_nexus.security.permissions import Permission, permission_for_path
from eurogas_nexus.security.public_surface import REVIEWED_PUBLIC_PATHS
from eurogas_quant.core import numeric_threads
from eurogas_quant.optimization.storage_extrinsic import (
    MAX_BACKGROUND_ROLLING_INTRINSIC_SOLVES,
    MAX_ROLLING_INTRINSIC_SOLVES,
    STORAGE_EXTRINSIC_METHOD,
    rolling_intrinsic_solves,
)
from eurogas_quant.optimization.storage_extrinsic_request import StorageExtrinsicRunInputs

ROOT = Path(__file__).resolve().parents[2]
LIVE = "/api/optimization/storage-extrinsic"
RUNS = "/api/optimization/storage-extrinsic/runs"

#: Invented facility: 1,000 MWh working range, 100 MWh a period each way, empty at both ends.
FACILITY = {
    "initial_inventory_mwh": 0,
    "minimum_inventory_mwh": 0,
    "maximum_inventory_mwh": 1000,
    "maximum_injection_mwh": 100,
    "maximum_withdrawal_mwh": 100,
    "terminal_inventory_mwh": 0,
}

PEOPLE = {
    "alice": "ANALYST",
    "bob": "ANALYST",
    "sam": "SCHEDULER",
    "rita": "REVIEWER",
    "olly": "OPERATOR",
    "vera": "VIEWER",
}


def valuation(periods: int = 6, paths: int = 8, **extra: object) -> dict:
    body = {
        "facility": dict(FACILITY),
        "periods": [
            {"period_id": f"p{i:02d}", "market_price_gbp_mwh": 30 + (i % 4) + 5 * ((i // 6) % 2)}
            for i in range(periods)
        ],
        "rolling_intrinsic_paths": paths,
        "lsmc_paths": 64,
        "inventory_grid_points": 11,
        "seed": 7,
    }
    body.update(extra)
    return body


@pytest.fixture
def desk(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'storage_runs.sqlite').as_posix()}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    clients = {}
    with Session(engine) as session:
        for name, role in PEOPLE.items():
            owner = create_identity_principal(
                session, name=name, display_name=name, role=role, data_scopes=["*"]
            )
            _, bearer = create_identity_api_key(session, owner.principal_id, scopes=["*"])
            clients[name] = TestClient(
                create_app(Settings(api_profile="release")),
                headers={
                    "X-Eurogas-Api-Key": "test-public-api-token",
                    "X-Eurogas-Identity": bearer,
                },
            )
        session.commit()
    yield clients, sessionmaker(engine)
    for client in clients.values():
        client.close()
    engine.dispose()


def submit(client, body: dict, key: str = "one", **extra: object):
    return client.post(RUNS, json={**body, "idempotency_key": key, **extra})


def run_count(factory) -> int:
    with factory() as session:
        return session.scalar(select(func.count()).select_from(FunctionalRunRecord))


def without_timing(result: dict) -> dict:
    return {key: value for key, value in result.items() if key != "solve_ms"}


# --- the budget ---


def test_the_background_budget_is_the_old_route_maximum_and_above_the_live_bound() -> None:
    assert rolling_intrinsic_solves(60, 256) == 256 * 59 == 15_104
    assert MAX_BACKGROUND_ROLLING_INTRINSIC_SOLVES == 15_104
    assert MAX_BACKGROUND_ROLLING_INTRINSIC_SOLVES > MAX_ROLLING_INTRINSIC_SOLVES
    # The largest request the field limits accept is exactly the background budget.
    assert StorageExtrinsicRunInputs(**valuation(60, 256)).rolling_intrinsic_paths == 256
    # The run's engine version is the engine's method id (a method change refuses old replays).
    assert functional_runs.ENGINES["STORAGE_EXTRINSIC"] == (
        f"storage-extrinsic/{STORAGE_EXTRINSIC_METHOD}"
    )
    assert functional_runs.JOB_KINDS["STORAGE_EXTRINSIC"] == "OPTIMISATION"


# --- submission validation ---


def test_a_request_above_the_background_budget_is_refused_at_submission_with_its_count(
    desk, monkeypatch
):
    clients, factory = desk
    # Every request the field limits accept is inside the 15,104-solve budget, so the check is
    # exercised with a lower budget: it is the same validator, and it runs before any job exists.
    monkeypatch.setattr(StorageExtrinsicRunInputs, "ROLLING_INTRINSIC_BUDGET", 10_000)
    response = submit(clients["alice"], valuation(60, 256))
    assert response.status_code == 422, response.text
    assert "15104 dispatch solves; at most 10000 are run in one background run" in response.text
    generic = clients["alice"].post(
        "/api/functional-runs",
        json={"kind": "STORAGE_EXTRINSIC", "inputs": valuation(60, 256), "idempotency_key": "g"},
    )
    assert generic.status_code == 422, generic.text
    assert "15104 dispatch solves" in generic.text
    assert run_count(factory) == 0


@pytest.mark.parametrize(
    ("body", "fragment"),
    [
        (valuation(61, 2), "periods"),
        (valuation(6, 257), "rolling_intrinsic_paths"),
        (valuation(6, 8, lsmc_paths=4097), "lsmc_paths"),
        (valuation(6, 8, inventory_grid_points=52), "inventory_grid_points"),
        (valuation(6, 8, decision_context="RUNTIME_DECISION"), "RUNTIME_DECISION"),
        (valuation(6, 8, unexpected=1), "unexpected"),
        ({"periods": valuation()["periods"]}, "facility"),
    ],
)
def test_bad_input_is_refused_at_submission_and_queues_nothing(desk, body, fragment):
    clients, factory = desk
    response = submit(clients["alice"], body)
    assert response.status_code == 422, response.text
    assert fragment in response.text
    assert run_count(factory) == 0


def test_bad_input_through_the_generic_functional_route_is_refused_too(desk):
    clients, factory = desk
    response = clients["alice"].post(
        "/api/functional-runs",
        json={"kind": "STORAGE_EXTRINSIC", "inputs": valuation(61, 2), "idempotency_key": "g"},
    )
    assert response.status_code == 422, response.text
    assert run_count(factory) == 0


def test_the_deadline_and_key_follow_the_functional_run_limits(desk):
    clients, factory = desk
    assert submit(clients["alice"], valuation(), deadline_seconds=121).status_code == 422
    assert submit(clients["alice"], valuation(), key="").status_code == 422
    assert run_count(factory) == 0


# --- the same numbers as the live route ---


def test_a_run_returns_the_live_routes_result_for_the_same_input(desk):
    clients, _ = desk
    alice = clients["alice"]
    body = valuation()
    live = alice.post(LIVE, json=body)
    assert live.status_code == 200, live.text
    queued = submit(alice, body)
    assert queued.status_code == 202, queued.text
    assert queued.json()["data"]["kind"] == "STORAGE_EXTRINSIC"
    run = alice.get(f"{RUNS}/{queued.json()['data']['run_id']}")
    assert run.status_code == 200, run.text
    data = run.json()["data"]
    assert data["status"] == "SUCCEEDED", data
    assert data["error_code"] in ("", None) and data["error_message"] is None
    # Same field names and values; only the wall-clock time differs.
    assert set(data["result"]) == set(live.json()["data"])
    assert without_timing(data["result"]) == without_timing(live.json()["data"])
    assert run.json()["meta"]["warnings"] == live.json()["meta"]["warnings"]
    # The SDK's run DTO reads only fields the server sends.
    from eurogas_nexus_sdk.optimization import StorageExtrinsicRunDTO

    assert set(StorageExtrinsicRunDTO.model_fields) <= set(data)
    # The generic read shows the same run.
    generic = alice.get(f"/api/functional-runs/{data['run_id']}").json()
    assert generic["data"]["result"] == data["result"]
    assert generic["meta"]["warnings"] == run.json()["meta"]["warnings"]


def test_the_run_is_deterministic_for_a_seed_and_a_replay_is_the_same_result(desk):
    clients, _ = desk
    alice = clients["alice"]
    first = submit(alice, valuation(seed=11), key="first").json()["data"]
    second = submit(alice, valuation(seed=11), key="second").json()["data"]
    other_seed = submit(alice, valuation(seed=12), key="third").json()["data"]
    read = {
        run["run_id"]: alice.get(f"{RUNS}/{run['run_id']}").json()["data"]["result"]
        for run in (first, second, other_seed)
    }
    assert without_timing(read[first["run_id"]]) == without_timing(read[second["run_id"]])
    assert without_timing(read[first["run_id"]]) != without_timing(read[other_seed["run_id"]])
    compared = alice.post(
        f"/api/functional-runs/{first['run_id']}/compare",
        json={"other_run_id": second["run_id"]},
    ).json()["data"]
    assert compared["same_result"] is True and compared["same_inputs"] is True
    replay = alice.post(
        f"/api/functional-runs/{first['run_id']}/replay", json={"idempotency_key": "replay"}
    )
    assert replay.status_code == 202, replay.text
    replayed = alice.get(f"{RUNS}/{replay.json()['data']['run_id']}").json()["data"]
    assert without_timing(replayed["result"]) == without_timing(read[first["run_id"]])
    # The same key and input is the same run; the same key with another input is a conflict.
    assert submit(alice, valuation(seed=11), key="first").json()["data"]["run_id"] == (
        first["run_id"]
    )
    assert submit(alice, valuation(seed=99), key="first").status_code == 409


def test_a_ratchet_run_carries_the_live_routes_lsmc_warning(desk):
    clients, _ = desk
    alice = clients["alice"]
    facility = dict(
        FACILITY,
        ratchet_segments=[
            {"inventory_mwh": 0, "max_injection_mwh": 100, "max_withdrawal_mwh": 40},
            {"inventory_mwh": 500, "max_injection_mwh": 100, "max_withdrawal_mwh": 100},
            {"inventory_mwh": 1000, "max_injection_mwh": 40, "max_withdrawal_mwh": 100},
        ],
    )
    body = valuation(12, 4, facility=facility, lsmc_paths=32, inventory_grid_points=5)
    live = alice.post(LIVE, json=body)
    assert live.status_code == 200, live.text
    run_id = submit(alice, body).json()["data"]["run_id"]
    run = alice.get(f"{RUNS}/{run_id}").json()
    assert run["data"]["result"]["lsmc_converged"] is False
    assert run["meta"]["warnings"] == live.json()["meta"]["warnings"] == ["LSMC_NOT_CONVERGED"]
    assert without_timing(run["data"]["result"]) == without_timing(live.json()["data"])


# --- larger than the live route takes ---


def test_a_request_refused_live_is_accepted_and_completed_as_a_run(desk):
    clients, _ = desk
    alice = clients["alice"]
    # 256 paths over 18 periods: 4,352 solves, above the live bound of 4,096.
    body = valuation(18, 256, lsmc_paths=16, inventory_grid_points=5)
    assert rolling_intrinsic_solves(18, 256) == 4352 > MAX_ROLLING_INTRINSIC_SOLVES
    live = alice.post(LIVE, json=body)
    assert live.status_code == 422
    assert "4352 dispatch solves; at most 4096 are run in one request" in live.text
    assert f"POST {RUNS}" in live.text
    queued = submit(alice, body)
    assert queued.status_code == 202, queued.text
    data = alice.get(f"{RUNS}/{queued.json()['data']['run_id']}").json()["data"]
    assert data["status"] == "SUCCEEDED", data
    assert data["result"]["rolling_intrinsic_paths"] == 256
    assert data["result"]["headline_method"] == "rolling_intrinsic"


def test_the_old_route_maximum_is_accepted_as_a_run(desk, monkeypatch):
    clients, factory = desk
    alice = clients["alice"]
    body = valuation(60, 256, lsmc_paths=4096, inventory_grid_points=51)
    assert alice.post(LIVE, json=body).status_code == 422
    # Queued only: the valuation itself (11-22 s on one thread) is timed in the module docstring
    # of eurogas_quant/optimization/storage_extrinsic.py, not in the test suite.
    monkeypatch.setattr(functional_runs, "execute", lambda *args: None)
    queued = submit(alice, body)
    assert queued.status_code == 202, queued.text
    assert queued.json()["data"]["status"] == "QUEUED"
    assert run_count(factory) == 1


# --- failures, deadline, threads ---


def test_an_unsolvable_dispatch_fails_the_run_with_its_reason(desk):
    clients, _ = desk
    alice = clients["alice"]
    # The store cannot fill 1,000 MWh in three periods of 100 MWh: the intrinsic dispatch is
    # infeasible. The live route answers 422 optimization_not_solved; the run fails saying so.
    body = valuation(3, 2, facility=dict(FACILITY, terminal_inventory_mwh=1000))
    live = alice.post(LIVE, json=body)
    assert live.status_code == 422
    assert live.json()["detail"]["code"] == "optimization_not_solved"
    run_id = submit(alice, body).json()["data"]["run_id"]
    data = alice.get(f"{RUNS}/{run_id}").json()["data"]
    assert data["status"] == "FAILED"
    assert data["result"] is None
    assert data["error_code"] == "FUNCTIONAL_NOT_SOLVED"
    assert data["error_message"] == live.json()["detail"]["message"]
    assert data["error_message"] == (
        "storage dispatch not solved (infeasible) in the intrinsic valuation; no value is given"
    )


def test_a_run_past_its_deadline_stops_there_and_says_so(desk, monkeypatch):
    clients, _ = desk
    solves = []
    real = numeric_threads.highs_threads

    def counting() -> int:
        solves.append(1)
        return real()

    monkeypatch.setattr(numeric_threads, "highs_threads", counting)
    body = valuation(60, 256, lsmc_paths=16, inventory_grid_points=5)
    started = time.monotonic()
    run_id = submit(clients["alice"], body, deadline_seconds=1).json()["data"]["run_id"]
    elapsed = time.monotonic() - started
    data = clients["alice"].get(f"{RUNS}/{run_id}").json()["data"]
    assert data["status"] == "FAILED"
    assert data["error_code"] == "FUNCTIONAL_TIMEOUT"
    assert data["error_message"] == "the run did not finish within its deadline of 1 s"
    # The engine's checkpoint stopped the valuation part-way: far fewer than its 15,104 solves
    # (about 7 s of work at the fastest measured rate). Counted in work, not wall-clock time, so
    # a slow runner cannot fail it.
    assert len(solves) < rolling_intrinsic_solves(60, 256) / 2
    # And not before its deadline: the run had its full second.
    assert elapsed >= 1


def test_an_unexpected_error_is_named_by_its_class_only(desk, monkeypatch):
    clients, _ = desk

    def broken(*args):
        raise KeyError("internal/path/detail")

    monkeypatch.setattr(functional_runs, "compute", broken)
    run_id = submit(clients["alice"], valuation()).json()["data"]["run_id"]
    data = clients["alice"].get(f"{RUNS}/{run_id}").json()["data"]
    assert (data["status"], data["error_code"], data["error_message"]) == (
        "FAILED",
        "FUNCTIONAL_COMPUTE_FAILED",
        "KeyError",
    )


def test_every_highs_model_of_a_run_asks_the_thread_setting(desk, monkeypatch):
    clients, _ = desk
    asked = []

    def setting() -> int:
        asked.append(1)
        return numeric_threads.DEFAULT_NUMERIC_THREADS

    import highspy

    built = []
    real_highs = highspy.Highs

    def counted_highs(*args, **kwargs):
        built.append(1)
        return real_highs(*args, **kwargs)

    monkeypatch.setattr(numeric_threads, "highs_threads", setting)
    monkeypatch.setattr(highspy, "Highs", counted_highs)
    run_id = submit(clients["alice"], valuation(6, 8)).json()["data"]["run_id"]
    assert clients["alice"].get(f"{RUNS}/{run_id}").json()["data"]["status"] == "SUCCEEDED"
    # Every HiGHS model the run builds asks the setting once: the intrinsic solve, the
    # rolling-intrinsic base solve, and the warm-started model the paths re-solve (one per
    # path and period when the warm model is not in use).
    assert built and len(asked) == len(built) >= 3


_RUN_IN_A_WORKER = """
import json, os
from eurogas_nexus.application import functional_runs
from eurogas_quant.core.numeric_threads import highs_threads
inputs = json.loads(os.environ["RUN_INPUTS"])
result = functional_runs.compute("STORAGE_EXTRINSIC", inputs)
result.pop("solve_ms")
print(json.dumps({"highs_threads": highs_threads(),
                  "openblas": os.environ.get("OPENBLAS_NUM_THREADS"),
                  "result": result}))
"""


def _worker(threads: str, inputs: dict) -> dict:
    env = {
        name: value
        for name, value in os.environ.items()
        if name not in numeric_threads.LIBRARY_THREAD_VARIABLES
        and name != numeric_threads.NUMERIC_THREADS_ENV
    }
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT / "src"), str(ROOT / "packages" / "python-sdk" / "src"), str(ROOT)]
    )
    env[numeric_threads.NUMERIC_THREADS_ENV] = threads
    env["RUN_INPUTS"] = json.dumps(inputs)
    completed = subprocess.run(
        [sys.executable, "-c", _RUN_IN_A_WORKER],
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout.strip().splitlines()[-1])


def test_a_worker_process_runs_on_the_configured_threads_with_the_same_result() -> None:
    inputs = StorageExtrinsicRunInputs(**valuation(8, 16)).model_dump(mode="json")
    one, two = _worker("1", inputs), _worker("2", inputs)
    assert (one["highs_threads"], one["openblas"]) == (1, "1")
    assert (two["highs_threads"], two["openblas"]) == (2, "2")
    assert one["result"] == two["result"]


# --- permissions ---


def test_the_run_routes_are_declared_at_the_live_routes_floor() -> None:
    live = permission_for_path(LIVE, "POST")
    assert live is Permission.WRITE
    assert permission_for_path(RUNS, "POST") is live
    assert permission_for_path(f"{RUNS}/frun-x", "GET") is live
    assert {RUNS, f"{RUNS}/{{run_id}}", LIVE} <= REVIEWED_PUBLIC_PATHS


def test_a_scheduler_who_may_run_the_live_route_may_run_and_read_the_background_run(desk):
    clients, _ = desk
    sam = clients["sam"]
    assert sam.post(LIVE, json=valuation()).status_code == 200
    queued = submit(sam, valuation())
    assert queued.status_code == 202, queued.text
    read = sam.get(f"{RUNS}/{queued.json()['data']['run_id']}")
    assert read.status_code == 200
    assert read.json()["data"]["status"] == "SUCCEEDED"


@pytest.mark.parametrize("person", ["rita", "olly"])
def test_without_scheduling_optimize_the_run_is_refused_as_the_live_route_is(desk, person):
    clients, factory = desk
    client = clients[person]
    live = client.post(LIVE, json=valuation())
    run = submit(client, valuation())
    assert live.status_code == run.status_code == 403
    assert live.json()["detail"] == run.json()["detail"] == {
        "code": "permission_denied",
        "permission": "scheduling.optimize",
    }
    assert client.get(f"{RUNS}/frun-anything").status_code == 403
    assert run_count(factory) == 0


def test_the_generic_route_and_replay_need_scheduling_optimize_for_this_kind(desk):
    clients, factory = desk
    body = {"kind": "STORAGE_EXTRINSIC", "inputs": valuation(), "idempotency_key": "g"}
    # The operator passes the functional routes' floor but holds no scheduling.optimize.
    refused = clients["olly"].post("/api/functional-runs", json=body)
    assert refused.status_code == 403
    assert refused.json()["detail"]["permission"] == "scheduling.optimize"
    assert run_count(factory) == 0
    accepted = clients["alice"].post("/api/functional-runs", json=body)
    assert accepted.status_code == 202, accepted.text
    with factory() as session:
        from eurogas_nexus.db.models.identity import IdentityPrincipalRecord

        alice = session.scalar(
            select(IdentityPrincipalRecord).where(IdentityPrincipalRecord.name == "alice")
        )
        # Above the functional routes' floor, without scheduling.optimize.
        alice.role, alice.roles = "OPERATOR", ["OPERATOR"]
        session.commit()
    replay = clients["alice"].post(
        f"/api/functional-runs/{accepted.json()['data']['run_id']}/replay",
        json={"idempotency_key": "again"},
    )
    assert replay.status_code == 403
    assert replay.json()["detail"]["permission"] == "scheduling.optimize"
    assert run_count(factory) == 1


def test_a_viewer_is_stopped_at_the_floor(desk):
    clients, _ = desk
    assert clients["vera"].post(LIVE, json=valuation()).status_code == 403
    assert submit(clients["vera"], valuation()).status_code == 403


def test_a_run_is_read_only_by_its_owner_and_only_as_its_kind(desk):
    clients, _ = desk
    run_id = submit(clients["alice"], valuation()).json()["data"]["run_id"]
    assert clients["bob"].get(f"{RUNS}/{run_id}").status_code == 404
    from tests.api.test_nwe_balance_scenario import scenario

    other = clients["alice"].post(
        "/api/functional-runs",
        json={"kind": "NWE_BALANCE", "inputs": scenario(), "idempotency_key": "nwe"},
    )
    assert other.status_code == 202, other.text
    assert clients["alice"].get(f"{RUNS}/{other.json()['data']['run_id']}").status_code == 404


# --- SDK ---


def test_the_sdk_submits_and_reads_the_run(desk, monkeypatch):
    from eurogas_nexus_sdk import NexusClient
    from eurogas_nexus_sdk.optimization import (
        StorageExtrinsicRunDTO,
        fetch_storage_extrinsic_run,
        submit_storage_extrinsic_run,
    )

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
        queued = client.optimization.submit_storage_extrinsic_run(
            facility=body["facility"],
            periods=body["periods"],
            idempotency_key="sdk",
            lsmc_paths=body["lsmc_paths"],
            rolling_intrinsic_paths=body["rolling_intrinsic_paths"],
            inventory_grid_points=body["inventory_grid_points"],
            seed=body["seed"],
        )
        assert isinstance(queued.data, StorageExtrinsicRunDTO)
        read = client.optimization.get_storage_extrinsic_run(queued.data.run_id)
    assert read.data.status == "SUCCEEDED"
    assert read.data.result is not None and read.data.result.headline_method == "rolling_intrinsic"

    def post(url, **kwargs):
        return forward(httpx.Request("POST", url, json=kwargs["json"]))

    def get(url, **kwargs):
        return forward(httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(httpx, "get", get)
    module_level = submit_storage_extrinsic_run(
        "https://nexus.test",
        facility=body["facility"],
        periods=body["periods"],
        idempotency_key="sdk",
        lsmc_paths=body["lsmc_paths"],
        rolling_intrinsic_paths=body["rolling_intrinsic_paths"],
        inventory_grid_points=body["inventory_grid_points"],
        seed=body["seed"],
    )
    assert module_level.data.run_id == queued.data.run_id
    fetched = fetch_storage_extrinsic_run("https://nexus.test", queued.data.run_id)
    assert fetched.data.result == read.data.result
