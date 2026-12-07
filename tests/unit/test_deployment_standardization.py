"""Tests for deployment standardization: TimescaleDB overlays, Compose env forwarding, DB probes."""

from __future__ import annotations

from pathlib import Path

import yaml
from sqlalchemy import create_engine, text

from eurogas_nexus.db import health as db_health

ROOT = Path(__file__).resolve().parents[2]


def test_db_health_helpers_use_one_off_engines_and_reuse_supplied_engine(
    tmp_path, monkeypatch
) -> None:
    """Health probes must pass one_off=True and allow reusing a caller-owned engine."""

    db_file = tmp_path / "health_probe.sqlite"
    url = f"sqlite+pysqlite:///{db_file.as_posix()}"
    seed_engine = create_engine(url, future=True)
    try:
        with seed_engine.begin() as conn:
            conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(64) NOT NULL)"))
            conn.execute(text("INSERT INTO alembic_version (version_num) VALUES ('0102_test')"))

        calls: list[dict[str, object]] = []
        real_get_engine = db_health.get_engine

        def spy_get_engine(database_url=None, **kwargs):
            calls.append({"database_url": database_url, **kwargs})
            return real_get_engine(database_url, **kwargs)

        monkeypatch.setattr(db_health, "get_engine", spy_get_engine)

        status = db_health.check_db_connectivity(url)
        assert status.ok is True
        assert db_health.get_alembic_revision(url) == "0102_test"
        assert len(calls) == 2
        assert all(call.get("one_off") is True for call in calls)

        # Reusing an existing engine must not call get_engine or dispose the caller's engine.
        disposed = {"called": False}
        original_dispose = seed_engine.dispose
        monkeypatch.setattr(
            seed_engine, "dispose", lambda *a, **k: disposed.__setitem__("called", True)
        )
        assert db_health.get_alembic_revision(url, engine=seed_engine) == "0102_test"
        assert len(calls) == 2
        assert disposed["called"] is False
        monkeypatch.setattr(seed_engine, "dispose", original_dispose)
    finally:
        seed_engine.dispose()


def test_compose_files_forward_timescale_and_ship_timescale_overlays() -> None:
    """All primary Compose stacks forward EUROGAS_NEXUS_TIMESCALE and ship TimescaleDB overlays."""

    runtime = yaml.safe_load((ROOT / "deploy/runtime/compose.yaml").read_text(encoding="utf-8"))
    for service in ("migrate", "api", "config-check"):
        assert "EUROGAS_NEXUS_TIMESCALE" in runtime["services"][service]["environment"]

    runtime_ts = yaml.safe_load(
        (ROOT / "deploy/runtime/compose.timescale.yaml").read_text(encoding="utf-8")
    )
    assert "timescale/timescaledb:" in runtime_ts["services"]["postgres"]["image"]
    for service in ("config-check", "migrate", "api"):
        assert "EUROGAS_NEXUS_TIMESCALE" in runtime_ts["services"][service]["environment"]

    demo = yaml.safe_load((ROOT / "deploy/demo/compose.yaml").read_text(encoding="utf-8"))
    demo_env = demo["services"]["demo"]["environment"]
    for key in (
        "EUROGAS_NEXUS_TIMESCALE",
        "EUROGAS_NEXUS_LLM_API_KEY",
        "DEEPSEEK_API_KEY",
        "EUROGAS_NEXUS_LLM_BASE_URL",
        "EUROGAS_NEXUS_LLM_MODEL",
        "EUROGAS_NEXUS_LLM_PROVIDER_NAME",
        "EUROGAS_NEXUS_AI_TIMEOUT_SECONDS",
        "EUROGAS_NEXUS_AI_DRAFT_TIMEOUT_SECONDS",
    ):
        assert key in demo_env, f"{key} missing from deploy/demo/compose.yaml"

    for key in ("EUROGAS_NEXUS_AI_TIMEOUT_SECONDS", "EUROGAS_NEXUS_AI_DRAFT_TIMEOUT_SECONDS"):
        assert key in runtime["services"]["api"]["environment"]

    demo_ts = yaml.safe_load(
        (ROOT / "deploy/demo/compose.timescale.yaml").read_text(encoding="utf-8")
    )
    assert "timescale/timescaledb:" in demo_ts["services"]["postgres"]["image"]
    assert "EUROGAS_NEXUS_TIMESCALE" in demo_ts["services"]["demo"]["environment"]

    small_desk = yaml.safe_load(
        (ROOT / "deploy/small-desk/compose.yaml").read_text(encoding="utf-8")
    )
    for service in ("migrate", "api", "config-check"):
        assert "EUROGAS_NEXUS_TIMESCALE" in small_desk["services"][service]["environment"]
    for key in ("EUROGAS_NEXUS_AI_TIMEOUT_SECONDS", "EUROGAS_NEXUS_AI_DRAFT_TIMEOUT_SECONDS"):
        assert key in small_desk["services"]["api"]["environment"]


def test_dual_control_reexports_cooling_days() -> None:
    """GET /api/access/privileged-changes relies on eurogas_nexus.api.dual_control.cooling_days."""

    from eurogas_nexus.api import dual_control

    assert callable(dual_control.cooling_days)
    assert isinstance(dual_control.cooling_days(), int)


def test_entsog_live_validation_excludes_unplaced_zero_zero_connectionpoints(monkeypatch) -> None:
    """Unplaced (0, 0) ENTSOG points are intentionally skipped and must not fail certification."""

    from datetime import UTC, datetime

    from eurogas_nexus.application.public_source_approval import check_entsog, decide
    from eurogas_nexus.ingestion import entsog_transport
    from tests.fixtures.entsog_protocol import connectionpoint, observation, query_result

    placed = [
        {**connectionpoint(f"ITP-000{i}"), "pointLabel": f"Point {i}"} for i in range(1, 5)
    ]
    unplaced = [
        {**connectionpoint(f"DIS-000{i}"), "pointLabel": f"Unplaced {i}", "tpMapX": 0, "tpMapY": 0}
        for i in range(1, 15)
    ]

    def fake_fetch(client, dataset, **kwargs):
        if dataset == "connectionpoints":
            return query_result("connectionpoints", placed + unplaced)
        return query_result("operationaldatas", [observation()])

    monkeypatch.setattr(entsog_transport, "fetch_entsog_dataset", fake_fetch)

    checks = check_entsog(client=object(), now=datetime(2026, 12, 7, 15, 0, tzinfo=UTC))
    cp_check = next(c for c in checks if c.dataset == "entsog:connectionpoints")
    assert cp_check.records == len(placed)
    assert cp_check.normalised == len(placed)
    assert cp_check.shape_ok is True
    assert cp_check.sample_ok is True
    stage, passed = decide(checks, credential_checked=False)
    assert stage == "live_validated"
    assert "live_sample_validation" in passed


def test_interest_rate_fetch_retries_transient_503_and_succeeds() -> None:
    """Transient 503 responses from ECB/BoE/NYFed should retry with bounded backoff."""

    from datetime import date

    import httpx

    from scripts.ops import ingest_interest_rates as rates

    csv_body = (
        "KEY,FREQ,BENCHMARK_ITEM,TIME_PERIOD,OBS_VALUE\n"
        "EST.B.EU000A2X2A25.WT,B,WT,2026-12-04,2.915\n"
    )
    calls = {"count": 0}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] < 3:
            return httpx.Response(503, headers={"Retry-After": "0.5"}, request=request)
        return httpx.Response(200, text=csv_body, request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        fixings = rates.fetch(
            client,
            "ESTR",
            date(2026, 12, 1),
            date(2026, 12, 7),
            max_attempts=3,
            sleep=sleeps.append,
        )

    assert calls["count"] == 3
    assert sleeps == [0.5, 0.5]
    assert len(fixings) == 1
    assert fixings[0].benchmark_id == "ESTR"


def test_server_env_template_uses_release_defaults_without_prose_values() -> None:
    """deploy/runtime/env.server.example must emit valid release KEY=VALUE assignments."""

    text = (ROOT / "deploy/runtime/env.server.example").read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if line and not line.startswith("#")]
    values = dict(line.split("=", 1) for line in lines if "=" in line)
    assert values["EUROGAS_NEXUS_ENV"] == "release"
    assert values["EUROGAS_NEXUS_API_PROFILE"] == "release"
    assert values["EUROGAS_NEXUS_DEMO_MARKS"] == "false"
    assert values["EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED"] == "false"
    assert values["EUROGAS_NEXUS_ENABLE_SIMULATED_SOURCES"] == "false"
    for key, val in values.items():
        assert "(forced false" not in val, f"{key} contains prose in value: {val!r}"


def test_public_source_ingestion_commits_between_sources_to_release_audit_lock() -> None:
    """ingest_public_sources.py must commit after each source so SEAL_LOCK_KEY never spans HTTP."""

    text = (ROOT / "scripts/ops/ingest_public_sources.py").read_text(encoding="utf-8")
    loop_block = text.split('for entsog_route in (', 1)[1].split('if selected & {"gie-agsi"', 1)[0]
    assert "_ingest_entsog_source(" in loop_block
    assert "session.commit()" in loop_block
    gie_block = text.split('for gie_route, gie_product, source_name in _gie_plan(', 1)[1].split(
        'if "eex-ngp" in selected:', 1
    )[0]
    assert gie_block.count("session.commit()") >= 3
