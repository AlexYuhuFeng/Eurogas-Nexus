"""API path normalization policy tests."""

import pytest
from fastapi.testclient import TestClient

from eurogas_nexus.api.app import create_app
from eurogas_nexus.core.config import Settings

AUTH_HEADERS = {"X-Eurogas-Api-Key": "test-public-api-token"}


def test_public_health_path_uses_unversioned_api_prefix() -> None:
    client = TestClient(create_app(Settings(api_profile="release")))

    assert client.get("/api/health", headers=AUTH_HEADERS).status_code == 200


def test_versioned_api_alias_is_not_exposed() -> None:
    client = TestClient(create_app(Settings(api_profile="release")))

    response = client.get("/api/v1/health")

    assert response.status_code == 404


def test_internal_and_dev_paths_use_api_prefixes() -> None:
    internal_client = TestClient(create_app(Settings(api_profile="internal")))
    dev_client = TestClient(create_app(Settings(api_profile="development")))

    assert internal_client.get("/api/internal/health").status_code == 200
    assert internal_client.get("/internal/health").status_code == 404
    assert dev_client.get("/api/dev/health").status_code == 200
    assert dev_client.get("/dev/health").status_code == 404


def test_bootstrap_health_alias_is_not_exposed() -> None:
    client = TestClient(create_app(Settings(api_profile="release")))

    response = client.get("/v1/health")

    assert response.status_code == 404


@pytest.mark.parametrize("origin", ["http://tauri.localhost", "tauri://localhost"])
def test_retired_desktop_origins_are_refused_by_cors(origin: str, monkeypatch) -> None:
    """The Tauri desktop client is retired: its webview origins are no CORS origins at all."""

    monkeypatch.delenv("EUROGAS_NEXUS_CORS_ORIGINS", raising=False)
    monkeypatch.delenv("EUROGAS_NEXUS_DESKTOP_CLIENTS", raising=False)
    client = TestClient(create_app(Settings(api_profile="release")))

    response = client.options(
        "/api/route-cost/recommend",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )

    assert "access-control-allow-origin" not in response.headers
    assert response.status_code == 400  # Starlette refuses a preflight from a foreign origin
