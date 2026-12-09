"""Validation command consistency contract tests."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXPECTED_PYTEST = "pytest -q tests"


def test_validation_script_contains_expected_commands() -> None:
    text = (ROOT / "scripts" / "ops" / "validate_repo.sh").read_text(encoding="utf-8")
    assert "ruff check ." in text
    assert EXPECTED_PYTEST in text
    assert 'from apps.api.main import app' in text
