"""The Cargo board's MILP panel sends a request the API accepts (it was a 422 on every run).

The panel's request is built by ``clients/web/src/app/model/lngMilpRequest.ts`` and pinned in
``clients/web/tests/fixtures/lngMilpPanelRequest.json``; the web test ``lngMilpRequest.test.ts``
checks the builder against that file, and this test posts the same file to the route.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from eurogas_nexus.api.app import create_app
from eurogas_nexus.core.config import Settings

_TOKEN = "lng-milp-panel-contract-token"
_FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "clients"
    / "web"
    / "tests"
    / "fixtures"
    / "lngMilpPanelRequest.json"
)


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("EUROGAS_NEXUS_PUBLIC_API_TOKEN", _TOKEN)
        yield TestClient(create_app(Settings(api_profile="development")))


def test_the_request_the_milp_panel_builds_is_accepted_by_the_route(client: TestClient) -> None:
    body = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    response = client.post(
        "/api/lng/milp/optimize", json=body, headers={"Authorization": f"Bearer {_TOKEN}"}
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["assignments"], "the panel's request should route its cargo"
    # The result states what the trader typed or overrode (AGENTS.md rule 19), exactly as sent.
    assert body["hand_entered"], "the pinned request names its hand-entered inputs"
    assert data["inputs_entered_by_hand"] == body["hand_entered"]
