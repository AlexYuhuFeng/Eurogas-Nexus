"""Industrial demo vs customer runtime isolation boundary tests (Wave 4 / Cycle 13)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from eurogas_nexus.application.market_ticks import check_source
from eurogas_nexus.domain.market.feed import FeedError

ROOT = Path(__file__).resolve().parents[2]


def test_release_and_trial_always_refuse_simulated_market_tick_sources(monkeypatch) -> None:
    """Customer profiles (trial/release) must reject DEMO_Sim and EEX_Sim unconditionally."""
    for env_name in ("trial", "release"):
        monkeypatch.setenv("EUROGAS_NEXUS_ENV", env_name)
        for sim_source in ("DEMO_Sim", "EEX_Sim"):
            with pytest.raises(FeedError, match="simulated feeds are accepted only in the demo"):
                check_source(sim_source, simulated_allowed=True)

    # Evaluation demo sandbox accepts simulated feeds only when simulated_allowed=True.
    monkeypatch.setenv("EUROGAS_NEXUS_ENV", "demo")
    assert check_source("DEMO_Sim", simulated_allowed=True) is True
    with pytest.raises(FeedError):
        check_source("DEMO_Sim", simulated_allowed=False)


def test_customer_runtime_deploy_artifacts_contain_no_demo_leaks() -> None:
    """deploy/runtime/ compose and Dockerfiles must never wire demo startup or simulated feeds."""
    runtime_dir = ROOT / "deploy" / "runtime"
    assert runtime_dir.is_dir()
    forbidden = ("start_public_demo", "DEMO_Sim", "EEX_Sim", "/api/dev/auth/login", "exchange_feed")
    for path in sorted(runtime_dir.rglob("*")):
        if not path.is_file() or path.name.endswith(".example"):
            continue
        active_lines = [
            line
            for line in path.read_text(encoding="utf-8", errors="ignore").splitlines()
            if not line.lstrip().startswith("#")
        ]
        body = "\n".join(active_lines)
        for token in forbidden:
            assert token not in body, f"Forbidden demo token {token!r} found in {path}"


def test_release_profile_refuses_dev_auth_login(monkeypatch) -> None:
    """In release profile, /api/dev/auth/login must never issue a session."""
    from apps.api.main import app

    monkeypatch.setenv("EUROGAS_NEXUS_ENV", "release")
    monkeypatch.setenv("EUROGAS_NEXUS_PUBLIC_API_TOKEN", "test-release-token-32-chars-minimum")
    client = TestClient(app)
    resp = client.post("/api/dev/auth/login", json={"username": "trader", "password": "any"})
    assert resp.status_code in (403, 404, 405, 503), resp.text
