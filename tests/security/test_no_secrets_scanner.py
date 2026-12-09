"""The repository secret scan (scripts/ci/check_no_secrets.py, AGENTS rule 12)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "check_no_secrets.py"

_spec = importlib.util.spec_from_file_location("check_no_secrets", SCRIPT)
assert _spec and _spec.loader
scanner = importlib.util.module_from_spec(_spec)
sys.modules["check_no_secrets"] = scanner
_spec.loader.exec_module(scanner)

# Fake values, assembled so the literal text of this file holds none of them whole.
FAKE_DEEPSEEK = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6"
FAKE_AWS = "AKIA" + "Q7XZ2M4N6P8R0T3V"
FAKE_GITHUB = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
FAKE_HEADER = "-----BEGIN " + "RSA PRIVATE KEY-----"


def test_known_prefixes_and_private_keys_are_found() -> None:
    assert list(scanner.findings_in_line(f'DEEPSEEK = "{FAKE_DEEPSEEK}"'))
    assert list(scanner.findings_in_line(f"aws_access_key_id = {FAKE_AWS}"))
    assert list(scanner.findings_in_line(f"token: {FAKE_GITHUB}"))
    assert list(scanner.findings_in_line(FAKE_HEADER))


def test_a_high_entropy_value_assigned_to_a_secret_name_is_found() -> None:
    line = 'EUROGAS_NEXUS_SECRET_KEY = "' + "Zq8vR2kLm9Tx4Wp7Hs1Nd6Bf3Gj0Yc5Ae" + '"'
    assert list(scanner.findings_in_line(line)) == [
        "high-entropy value assigned to EUROGAS_NEXUS_SECRET_KEY"
    ]
    unquoted = "DEEPSEEK_API_KEY=" + "Zq8vR2kLm9Tx4Wp7Hs1Nd6Bf3Gj0Yc5AeQ"
    assert list(scanner.findings_in_line(unquoted)) == [
        "high-entropy value assigned to DEEPSEEK_API_KEY"
    ]


def test_readable_and_placeholder_values_pass() -> None:
    for line in (
        'PUBLIC_API_TOKEN = "fixture-public-api-token"',
        'API_KEY = "your-api-key-goes-here-please"',
        'DEEPSEEK_API_KEY = "${DEEPSEEK_API_KEY:-unset-in-this-shell}"',
        'password = os.environ["EUROGAS_NEXUS_DB_PASSWORD_FROM_ENV"]',
        f'DEEPSEEK = "{FAKE_DEEPSEEK}"  # secret-scan: allow',
    ):
        assert list(scanner.findings_in_line(line)) == [], line


#: Lines an independent review found the scan let through (2026-12-05). Each is assembled so this
#: file's own text holds none of them whole.
MISSED_BEFORE = {
    "DATABASE_URL=postgresql://nexus:" + "S3cr3tPassw0rd2026" + "@db.internal:5432/nexus":
        "credentials in a URL",
    'EUROGAS_NEXUS_DB_PASSWORD: "' + "Kx7#pQ2!mZ9w" + '"':
        "password literal assigned to EUROGAS_NEXUS_DB_PASSWORD",
    'password="' + "hunter2hunter2" + '"': "password literal assigned to password",
    "DB_PASSWORD=" + "correcthorsebattery": "password literal assigned to DB_PASSWORD",
}


def test_url_credentials_and_short_passwords_are_found() -> None:
    for line, finding in MISSED_BEFORE.items():
        assert list(scanner.findings_in_line(line)) == [finding], line


def test_loopback_reserved_and_placeholder_urls_and_code_pass() -> None:
    for line in (
        "postgresql+pg8000://eurogas:" + "eurogas_dev" + "@localhost:5432/eurogas_nexus",
        "postgresql://nexus:" + "S3cr3tPassw0rd2026" + "@127.0.0.1/nexus",
        "postgresql://operator:" + "S3cr3tPassw0rd2026" + "@db.example.invalid/nexus",
        "postgres://USER:PASSWORD@HOST:PORT/defaultdb?sslmode=require",
        "postgresql+pg8000://user:password@host:5432/eurogas_nexus",
        'f"postgresql://ops:{OTHER_PASSWORD}@db.internal/eurogas"',
        "postgresql://u:p@db:5432/demo",
        'json={"username": username, "password": password}',
        "expected_username, expected_password = credentials",
        '"auth.dev_password": "Password",',
        "DB_PASSWORD=${EUROGAS_NEXUS_DB_PASSWORD}",
    ):
        assert list(scanner.findings_in_line(line)) == [], line


def test_every_allowlisted_path_is_still_needed(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    assert scanner.stale_allowed_paths() == []
    monkeypatch.setitem(scanner.ALLOWED_PATHS, "README.md", "a file with nothing to allow")
    monkeypatch.setitem(scanner.ALLOWED_PATHS, "no/such/file.env", "gone")
    assert scanner.stale_allowed_paths() == [
        "README.md: the scan reports nothing here; remove it from ALLOWED_PATHS",
        "no/such/file.env: no such file",
    ]


def test_scan_lines_names_the_file_and_line() -> None:
    assert scanner.scan_lines("a.env", [(3, f"KEY={FAKE_AWS}")]) == [
        "a.env:3: AWS access key"
    ]


def test_the_tracked_tree_is_clean() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT)], cwd=ROOT, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
