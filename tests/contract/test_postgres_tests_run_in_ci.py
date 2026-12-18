"""Every PostgreSQL test runs in CI, or says why it cannot (AGENTS.md Rule 2).

A test that needs PostgreSQL skips everywhere else, so one left out of the hosted PostgreSQL
job (``scripts/ci/run_postgres_ci.sh``) never runs at all. On 2026-12-18, 22 such files had
been left out; running them found a quote upsert that would fail on every TimescaleDB server,
a solver banner breaking the market-events worker's JSON lines, and stale expectations nobody
had seen fail. A PostgreSQL test file is now either in the job or in ``NOT_IN_CI`` with the
infrastructure it needs that the job does not have.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci" / "run_postgres_ci.sh"

#: PostgreSQL test files the hosted job cannot run, with what each needs.
NOT_IN_CI: dict[str, str] = {
    "tests/integration/test_timescale_present_postgres.py": (
        "a PostgreSQL server with the TimescaleDB extension (EUROGAS_NEXUS_TEST_TIMESCALE_URL)"
    ),
    "tests/integration/test_db_failover_resilience_postgres.py": (
        "Docker, to stop and start a scratch PostgreSQL (EUROGAS_NEXUS_DOCKER_TESTS=1)"
    ),
}
#: Variables a test reads to find its PostgreSQL server; the job sets each of them.
_POSTGRES_GATES = ("EUROGAS_NEXUS_TEST_POSTGRES_URL", "EUROGAS_NEXUS_SCRATCH_PG_URL")


def _postgres_test_files() -> set[str]:
    tracked = subprocess.run(
        ["git", "ls-files", "tests"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    found: set[str] = set()
    for path in tracked:
        name = Path(path).name
        if not (name.startswith("test_") and name.endswith(".py")) or name == Path(__file__).name:
            continue  # not a test, or this check itself (it names the gates, it does not use them)
        text = (ROOT / path).read_text(encoding="utf-8")
        if "postgres" in name or any(gate in text for gate in _POSTGRES_GATES):
            found.add(path)
    return found


def test_every_postgres_test_file_runs_in_the_postgres_job_or_says_why_not() -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    in_job = set(re.findall(r"\b(tests/\S+\.py)\b", script))
    missing = sorted(_postgres_test_files() - in_job - set(NOT_IN_CI))
    assert not missing, (
        "These PostgreSQL tests never run in CI: add them to scripts/ci/run_postgres_ci.sh, "
        f"or to NOT_IN_CI here with the infrastructure they need: {missing}"
    )


def test_the_exclusions_name_real_files_that_are_not_also_in_the_job() -> None:
    in_job = set(re.findall(r"\b(tests/\S+\.py)\b", SCRIPT.read_text(encoding="utf-8")))
    for path in NOT_IN_CI:
        assert (ROOT / path).is_file(), path
        assert path not in in_job, path
