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
    ):
        assert key in demo_env, f"{key} missing from deploy/demo/compose.yaml"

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
