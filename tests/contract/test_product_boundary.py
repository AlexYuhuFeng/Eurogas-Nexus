"""Product boundary contract tests."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


EXPECTED_DIRECTORIES = [
    "apps/api",
    "src/eurogas_nexus/core",
    "src/eurogas_nexus/db",
    "src/eurogas_nexus/runtime_store",
    "src/eurogas_nexus/api/routes/public",
    "src/eurogas_nexus/domain/market",
    "src/eurogas_nexus/application/workflows",
    "src/eurogas_nexus/ingestion/normalization",
    "src/eurogas_nexus/data_quality",
    "src/eurogas_nexus/streaming",
    "src/eurogas_nexus/governance",
    "packages/python-sdk/src/eurogas_nexus_sdk",
    "src/eurogas_nexus/cli",
    "clients/web",
    "dist/releases",
    "tests/release",
    "scripts/release",
    "data/test_fixtures",
    "alembic",
]

FORBIDDEN_DEPENDENCY_TOKENS = [
    "redis",
    "celery",
    "kafka",
    "confluent-kafka",
    "react",
    "tauri",
    "electron",
]


def test_expected_product_directories_exist() -> None:
    missing = [path for path in EXPECTED_DIRECTORIES if not (ROOT / path).is_dir()]

    assert missing == []


def test_pyproject_excludes_deferred_heavy_dependencies() -> None:
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8").lower()
    forbidden = [token for token in FORBIDDEN_DEPENDENCY_TOKENS if token in pyproject]

    assert forbidden == []


def test_api_import_does_not_load_database_layer() -> None:
    script = (
        "from apps.api.main import app; import sys; "
        "from fastapi.testclient import TestClient; "
        "print(TestClient(app).get('/api/health').status_code == 200); "
        "print('eurogas_nexus.db' in sys.modules); "
        "print('sqlalchemy' in sys.modules)"
    )

    result = subprocess.run(
        [sys.executable, "-c", script],
        check=True,
        capture_output=True,
        text=True,
    )

    assert result.stdout.splitlines() == ["True", "False", "False"]
