"""The parallel validate job still runs every check the single job ran, exactly once.

``validate`` in ``.github/workflows/ci.yml`` used to be one job running ruff, the repository
checks, ``pytest -q tests`` and the smokes in sequence (40-53 minutes). It is now the non-test
checks in one job, the suite in shards with parallel workers, and a ``validate`` job that keeps
the required check's name and passes only when every part passed. These tests keep that split
from losing a test directory, a check, or the meaning of the required check.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"


def _ci() -> dict:
    return yaml.safe_load((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))


def test_the_test_shards_together_run_the_whole_suite() -> None:
    from scripts.ci.select_test_shard import select_shard_files

    job = _ci()["jobs"]["validate-tests"]
    matrix = job["strategy"]["matrix"]["include"]
    assert job["strategy"]["fail-fast"] is False

    named_entries = [entry for entry in matrix if entry.get("shard_root") != "tests"]
    rest_entries = [entry for entry in matrix if entry.get("shard_root") == "tests"]
    assert len(rest_entries) >= 1, "Expected catch-all shard(s) rooted at 'tests'"

    named_paths: set[str] = set()
    sharded_roots: dict[str, list[tuple[int, int, tuple[str, ...]]]] = {}
    covered_all: list[str] = []

    for entry in named_entries:
        shard_root = str(entry.get("shard_root") or "").strip()
        ignores = tuple(shlex.split(str(entry.get("shard_ignores") or "")))
        if shard_root:
            sharded_roots.setdefault(shard_root, []).append(
                (int(entry["shard_index"]), int(entry["shard_count"]), ignores)
            )
            named_paths.add(shard_root)
        else:
            for path in shlex.split(entry["paths"]):
                named_paths.add(path)
                covered_all.extend(
                    p.relative_to(ROOT).as_posix()
                    for p in sorted((ROOT / path).rglob("test_*.py"))
                    if p.is_file()
                )

    for entry in rest_entries:
        ignores = tuple(shlex.split(str(entry.get("shard_ignores") or "")))
        assert set(ignores) == named_paths, (entry, named_paths)
        sharded_roots.setdefault("tests", []).append(
            (int(entry["shard_index"]), int(entry["shard_count"]), ignores)
        )

    for path in named_paths:
        assert path.startswith("tests/") and (ROOT / path).is_dir(), path

    # Every sharded root (including the catch-all `tests` rest shards) must cover 0..N-1
    # completely and disjointly.
    for shard_root, specs in sharded_roots.items():
        counts = {count for _, count, _ in specs}
        assert len(counts) == 1, (shard_root, specs)
        ignore_sets = {ignores for _, _, ignores in specs}
        assert len(ignore_sets) == 1, (shard_root, specs)
        total = next(iter(counts))
        ignores = next(iter(ignore_sets))
        assert sorted(idx for idx, _, _ in specs) == list(range(total))
        for idx in range(total):
            covered_all.extend(
                Path(p).relative_to(ROOT).as_posix()
                for p in select_shard_files(
                    ROOT / shard_root,
                    shard_index=idx,
                    shard_count=total,
                    ignore=tuple(ROOT / ig for ig in ignores),
                )
            )

    all_suite_files = sorted(
        p.relative_to(ROOT).as_posix()
        for p in (ROOT / "tests").rglob("test_*.py")
        if p.is_file()
    )
    assert sorted(covered_all) == all_suite_files
    assert len(covered_all) == len(set(covered_all))

    tests_step = next(step for step in job["steps"] if step.get("name") == "Tests")
    assert "pytest -q -n auto" in tests_step["run"]
    assert "scripts/ci/select_test_shard.py" in tests_step["run"]
    assert tests_step["env"] == {
        "SHARD_ROOT": "${{ matrix.shard_root }}",
        "SHARD_INDEX": "${{ matrix.shard_index }}",
        "SHARD_COUNT": "${{ matrix.shard_count }}",
        "SHARD_IGNORES": "${{ matrix.shard_ignores }}",
        "SHARD_PATHS": "${{ matrix.paths }}",
    }


def test_every_non_test_check_runs_exactly_once() -> None:
    text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    checks_job = _ci()["jobs"]["validate-checks"]
    runs = [str(step.get("run", "")) for step in checks_job["steps"]]
    for command in (
        "ruff check .",
        "python scripts/ci/check_markdown_links.py",
        "python scripts/ci/check_config_contract.py",
        "python scripts/ci/generate_env_template.py --check",
        "python scripts/ci/check_toolchain_versions.py",
        "python scripts/ops/check_config.py --env-file scripts/ci/fixtures/release.env --strict",
        "python scripts/ops/load_smoke.py --requests 200 --concurrency 8 --p95-threshold-ms 1000",
        "bash scripts/ops/run_served_load_smoke.sh",
        "python -m eurogas_nexus.mcp.server",
        "from apps.api.main import app",
    ):
        assert sum(command in run for run in runs) == 1, command
        assert text.count(command) == 1, command
    # The checks run on docs-only changes too: the markdown link check above all.
    assert "if" not in checks_job


def test_validate_keeps_its_name_and_passes_only_when_every_part_passed() -> None:
    jobs = _ci()["jobs"]
    gate = jobs["validate"]
    assert gate["name"] == "validate"
    assert gate["if"] == "always()"
    assert set(gate["needs"]) == {
        "changes",
        "validate-checks",
        "validate-tests",
        "validate-docs-tests",
        "rust-compute-kernel",
    }
    check = gate["steps"][0]["run"]
    assert 'test "$CHECKS" = "success"' in check
    assert 'test "$TESTS" = "success"' in check
    assert 'test "$CHANGES" = "success"' in check
    # The Rust kernel part is required too: success on a code change, skipped on docs only.
    assert gate["steps"][0]["env"]["RUST_KERNEL"] == "${{ needs.rust-compute-kernel.result }}"
    assert 'test "$RUST_KERNEL" = "success"' in check
    assert 'test "$RUST_KERNEL" = "skipped"' in check
    assert "|| true" not in check


def test_only_a_docs_only_pull_request_skips_the_heavy_jobs() -> None:
    jobs = _ci()["jobs"]
    scope = next(step for step in jobs["changes"]["steps"] if step.get("id") == "scope")
    assert 'test "$GITHUB_EVENT_NAME" = "pull_request"' in scope["run"]
    assert "git diff --name-only HEAD^1 HEAD" in scope["run"]
    assert "'^docs/|\\.md$'" in scope["run"]
    assert "run_client_heavy=" in scope["run"]
    skipped = {
        name
        for name, job in jobs.items()
        if job.get("if") == "needs.changes.outputs.docs_only != 'true'"
    }
    assert skipped == {
        "validate-tests",
        "rust-compute-kernel",
        "dependency-audit",
        "integration-postgres",
        "web-client-build",
    }
    client_heavy = {
        name
        for name, job in jobs.items()
        if "needs.changes.outputs.run_client_heavy == 'true'" in str(job.get("if", ""))
    }
    assert client_heavy == {
        "browser-acceptance-build",
        "browser-acceptance-shard",
    }
    assert jobs["validate-docs-tests"]["if"] == "needs.changes.outputs.docs_only == 'true'"


def test_main_runs_are_never_cancelled_and_others_are_superseded() -> None:
    concurrency = _ci()["concurrency"]
    assert "github.ref" in concurrency["group"]
    assert concurrency["cancel-in-progress"] is True


def test_every_action_is_pinned_by_commit() -> None:
    for workflow in WORKFLOWS.glob("*.yml"):
        for line in workflow.read_text(encoding="utf-8").splitlines():
            match = re.search(r"uses:\s*([^\s#]+)", line)
            if not match or match.group(1).startswith("./"):
                continue
            assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", match.group(1)), (
                workflow.name,
                line,
            )


def test_release_validate_and_the_pre_push_gate_run_in_parallel_workers() -> None:
    release = yaml.safe_load((WORKFLOWS / "release.yml").read_text(encoding="utf-8"))
    tests_step = next(
        step for step in release["jobs"]["validate"]["steps"] if step.get("name") == "Tests"
    )
    assert tests_step["run"] == "pytest -q -n auto tests"

    gate = (ROOT / "scripts" / "ci" / "pre_push_check.sh").read_text(encoding="utf-8")
    assert "python -m pytest -q -x -n auto -p no:cacheprovider tests/contract" in gate

    lock = (ROOT / "requirements.lock").read_text(encoding="utf-8")
    assert re.search(r"^pytest-xdist==\d", lock, re.MULTILINE)
    assert re.search(r"^execnet==\d", lock, re.MULTILINE)


def test_the_rust_compute_kernel_is_built_locked_and_its_parity_tests_require_it() -> None:
    # Desk review 2026-12-03, test 7: without a built library the parity test compared NumPy
    # with NumPy. The job builds the crate from its committed lock file and runs the parity
    # tests with the expectation variable that makes a missing library a failure.
    ci = _ci()
    job = ci["jobs"]["rust-compute-kernel"]
    assert job["needs"] == "changes"
    assert not (ROOT / "crates" / "eurogas-compute").exists()

    steps = job["steps"]
    rust = next(step for step in steps if "dtolnay/rust-toolchain@" in step.get("uses", ""))
    assert rust["with"]["toolchain"] == "${{ env.RUST_TOOLCHAIN }}"
    python = next(step for step in steps if "actions/setup-python@" in step.get("uses", ""))
    assert python["with"]["python-version"] == "${{ env.PYTHON_VERSION }}"
    install = next(step for step in steps if "--require-hashes" in str(step.get("run", "")))
    assert "-r requirements-build.lock -r requirements.lock" in install["run"]

    runs = [(step.get("working-directory"), str(step.get("run", ""))) for step in steps]
    source = "build/compute-kernel-source"
    crate = f"{source}/crates/eurogas-compute"
    # The crate is the pinned Eurogas Quant sdist's, fetched and SHA-256 verified first.
    fetch_index = next(
        i
        for i, (_wd, run) in enumerate(runs)
        if run == f"python scripts/ci/fetch_compute_kernel_source.py --dest {source}"
    )
    assert (crate, "cargo build --release --locked") in runs
    assert (crate, "cargo test --locked") in runs
    build_index = next(i for i, (_wd, run) in enumerate(runs) if run.startswith("cargo build"))
    parity_index, parity = next(
        (i, step) for i, step in enumerate(steps) if "pytest" in str(step.get("run", ""))
    )
    assert fetch_index < build_index < parity_index
    # The bridge is Eurogas Quant's installed module, so the job points it at the library it
    # built; the strict variable then makes a missing library fail instead of skip.
    assert parity["env"] == {
        "EUROGAS_COMPUTE_LIB": (
            f"${{{{ github.workspace }}}}/{crate}/target/release/libeurogas_compute.so"
        ),
        "EUROGAS_EXPECT_RUST_KERNEL": "1",
    }
    assert "tests/optimization/test_rust_compute_kernel_parity.py" in parity["run"]
    assert "test_rust_compute_kernel_bit_parity_with_numpy_fallback" in parity["run"]
    # The variable that makes the tests strict is the one the test support reads.
    support = (ROOT / "tests" / "support" / "rust_kernel.py").read_text(encoding="utf-8")
    assert 'EXPECT_RUST_KERNEL_ENV = "EUROGAS_EXPECT_RUST_KERNEL"' in support
