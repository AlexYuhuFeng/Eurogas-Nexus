"""Rust declared-license gate contracts (desktop crate graph).

These tests prove the bounded ``--cargo-lock`` mode added to
``scripts/ci/audit_dependencies.py``. The gate reuses the shared structured
``Cargo.lock`` reader from ``scripts/release/generate_sboms.py`` for the
third-party inventory and the shared restricted/license-value checks, and it
matches ``cargo metadata`` output to that inventory by exact
name/version/source identity. The only package the gate may exclude is the
audited root, verified from the sibling ``Cargo.toml`` ``[package]`` identity
read structurally with ``tomllib``, exactly one metadata entry whose
``manifest_path`` resolves to that exact manifest with a null source, and
exactly one matching ``Cargo.lock`` disclosure -- ``workspace_members`` is
never trusted and every other project name or same-name path is a reported
gap. ``cargo`` is not installed in this environment and no live ``cargo
metadata`` result is claimed here: every test drives the subprocess/JSON
boundary with fixtures and a fake ``subprocess.run``, and the workflow wiring
tests pin that the real gate runs in the release runner. The live ``cargo
metadata`` acceptance therefore remains explicitly pending.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.ci import audit_dependencies
from scripts.ci.audit_dependencies import CARGO_LOCK_FLAG, audit_cargo_lock, main

ROOT = Path(__file__).resolve().parents[2]

INDEX = "registry+https://github.com/rust-lang/crates.io-index"
GIT_SOURCE = "git+https://example.invalid/org/dep?rev=deadbeef#deadbeefcafefeed"

#: The kernel crate is read from the pinned Eurogas Quant sdist, unpacked by the fetch script.
KERNEL_SOURCE_DIR = "build/compute-kernel-source"
FETCH_COMMAND = f"python scripts/ci/fetch_compute_kernel_source.py --dest {KERNEL_SOURCE_DIR}"
CARGO_LOCK_COMMAND = (
    f"python scripts/ci/audit_dependencies.py --cargo-lock {KERNEL_SOURCE_DIR}"
    "/crates/eurogas-compute/Cargo.lock"
)
JOB_HEADER_RE = re.compile(r"^  ([a-z0-9][a-z0-9-]*):$", re.MULTILINE)

ROOT_NAME = "eurogas-nexus-desktop"
ROOT_VERSION = "0.5.0"

#: Sentinels for the sanitized-failure regression: raw cargo stderr and
#: exception payloads can carry private registry URLs and credentials and must
#: never appear in the audit output.
SENTINEL = "SENTINEL-DO-NOT-LEAK"
SECRET_URL = "https://ci-user:s3cr3t-token@packages.private.invalid/index"


def write_cargo_lock(path: Path, entries: list[dict[str, Any]]) -> Path:
    blocks = []
    for entry in entries:
        lines = ["[[package]]"]
        for key, value in entry.items():
            lines.append(f"{key} = {json.dumps(value)}")
        blocks.append("\n".join(lines))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("version = 4\n\n" + "\n\n".join(blocks) + "\n", encoding="utf-8")
    return path


def fixture_tree(root: Path, entries: list[dict[str, Any]]) -> Path:
    """Write a fixture ``Cargo.lock`` plus the sibling manifest cargo would read."""

    lock = write_cargo_lock(root / "src-tauri" / "Cargo.lock", entries)
    (lock.parent / "Cargo.toml").write_text(
        f'[package]\nname = "{ROOT_NAME}"\nversion = "{ROOT_VERSION}"\n', encoding="utf-8"
    )
    return lock


def project_entry(version: str = ROOT_VERSION) -> dict[str, Any]:
    return {"name": ROOT_NAME, "version": version}


def registry_entry(name: str, version: str = "1.0.0") -> dict[str, Any]:
    return {"name": name, "version": version, "source": INDEX, "checksum": "a" * 64}


def package(
    name: str,
    version: str = "1.0.0",
    *,
    source: Any = INDEX,
    license: Any = "MIT",
    license_file: Any = None,
    manifest_path: Any = None,
    **fields: Any,
) -> dict[str, Any]:
    if manifest_path is None:
        if source is None:
            # Fixture honesty: a source-less package is a path crate (or the
            # root) whose real manifest location must be stated explicitly.
            raise ValueError("source-less metadata packages require an explicit manifest_path")
        manifest_path = f"/cargo/registry/src/index.invalid/{name}-{version}/Cargo.toml"
    entry: dict[str, Any] = {
        "name": name,
        "version": version,
        "source": source,
        "license": license,
        "license_file": license_file,
        "manifest_path": manifest_path,
    }
    entry.update(fields)
    return entry


def root_package(
    lock: Path,
    *,
    name: str = ROOT_NAME,
    version: str = ROOT_VERSION,
    license: Any = "Proprietary",
    manifest_path: str | None = None,
    **fields: Any,
) -> dict[str, Any]:
    """Metadata entry for the audited root, tied to the fixture's real manifest."""

    return package(
        name,
        version,
        source=None,
        license=license,
        manifest_path=manifest_path
        if manifest_path is not None
        else str(lock.parent / "Cargo.toml"),
        **fields,
    )


def cargo_metadata(packages: list[Any], *, extra: dict[str, Any] | None = None) -> str:
    root_reference = f"path+file:///fixture#{ROOT_NAME}@{ROOT_VERSION}"
    payload: dict[str, Any] = {
        "packages": packages,
        "workspace_members": [root_reference],
        "workspace_default_members": [root_reference],
        "resolve": None,
        "target_directory": "/fixture/target",
        "version": 1,
    }
    if extra is not None:
        payload.update(extra)
    return json.dumps(payload)


class FakeCargo:
    """Record the argv/kwargs of the fake ``subprocess.run`` and reply."""

    def __init__(
        self,
        *,
        stdout: str = "",
        stderr: str = "",
        returncode: int = 0,
        error: BaseException | None = None,
    ) -> None:
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode
        self.error = error
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess:
        self.calls.append((argv, kwargs))
        if self.error is not None:
            raise self.error
        return subprocess.CompletedProcess(
            argv, self.returncode, stdout=self.stdout, stderr=self.stderr
        )

    @property
    def argv(self) -> list[str]:
        assert self.calls, "cargo was never invoked"
        return self.calls[-1][0]


def install(monkeypatch: pytest.MonkeyPatch, fake: FakeCargo) -> FakeCargo:
    monkeypatch.setattr(audit_dependencies.subprocess, "run", fake)
    return fake


def _unexpected_run(*args: Any, **kwargs: Any) -> None:
    raise AssertionError("cargo must not be invoked for this input")


def test_cargo_metadata_argv_is_locked_all_features_and_full_graph() -> None:
    manifest = Path("clients/desktop/src-tauri/Cargo.toml")

    argv = audit_dependencies._cargo_metadata_argv(manifest)

    assert argv[0:2] == ["cargo", "metadata"]
    # --locked refuses an implicit Cargo.lock rewrite, --all-features widens
    # feature coverage and --no-deps is deliberately absent.
    assert "--locked" in argv
    assert "--all-features" in argv
    assert argv[argv.index("--format-version") + 1] == "1"
    assert argv[argv.index("--manifest-path") + 1] == str(manifest)
    assert "--no-deps" not in argv
    assert all(isinstance(part, str) for part in argv)


def test_cargo_audit_passes_matching_registry_declarations(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = fixture_tree(
        tmp_path,
        [
            project_entry(),
            registry_entry("serde"),
            registry_entry("serde_json"),
            registry_entry("tauri", "2.8.0"),
        ],
    )
    install(
        monkeypatch,
        FakeCargo(
            stdout=cargo_metadata(
                [
                    root_package(lock),
                    package("serde", license="MIT OR Apache-2.0"),
                    package("serde_json", license="MIT"),
                    package("tauri", "2.8.0", license="Apache-2.0 OR MIT"),
                ]
            )
        ),
    )

    assert audit_cargo_lock(lock) == 0
    output = capsys.readouterr().out
    assert "Audited 3 third-party crate entries" in output
    assert "3 registry entries passed the declared-license check" in output
    assert f"structural [package] identity {ROOT_NAME} {ROOT_VERSION}" in output
    assert "Excluded 1 non-third-party Cargo.lock entries" in output
    assert (
        "the only exemption this audit grants is the verified root package "
        f"({ROOT_NAME} {ROOT_VERSION})" in output
    )
    assert "cargo declared-license policy: OK" in output
    # Conservative full-graph coverage is labelled as such, not shipped-artifact proof.
    assert "conservative full-graph coverage" in output
    assert "over-includes build, dev and inactive-feature packages" in output
    assert "not shipped-artifact proof" in output
    assert "no SPDX legal interpretation of OR/WITH" in output
    assert "not a commercial or redistribution clearance" in output


def test_cargo_audit_passes_explicit_timeout_and_argv_without_a_shell(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = fixture_tree(tmp_path, [project_entry(), registry_entry("serde")])
    fake = install(
        monkeypatch, FakeCargo(stdout=cargo_metadata([root_package(lock), package("serde")]))
    )

    assert audit_cargo_lock(lock) == 0
    argv, kwargs = fake.calls[-1]
    assert isinstance(argv, list)
    assert kwargs.get("shell") in (None, False)
    assert kwargs.get("capture_output") is True
    assert kwargs.get("timeout") == audit_dependencies.CARGO_METADATA_TIMEOUT_SECONDS
    # The manifest defaults to the sibling Cargo.toml of the audited lock.
    assert argv[argv.index("--manifest-path") + 1] == str(lock.parent / "Cargo.toml")
    capsys.readouterr()

    fake = install(
        monkeypatch, FakeCargo(stdout=cargo_metadata([root_package(lock), package("serde")]))
    )
    assert audit_cargo_lock(lock, timeout=5.0) == 0
    assert fake.calls[-1][1].get("timeout") == 5.0


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (FileNotFoundError(f"cargo {SENTINEL} {SECRET_URL}"), "cargo executable not found"),
        (
            subprocess.TimeoutExpired(
                ["cargo", "metadata"], 300.0, stderr=f"{SENTINEL} {SECRET_URL}"
            ),
            "timed out after",
        ),
        (PermissionError(f"{SENTINEL} {SECRET_URL}"), "could not be executed (PermissionError)"),
    ],
)
def test_cargo_audit_fails_closed_when_cargo_cannot_run(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    error: BaseException,
    expected: str,
) -> None:
    lock = fixture_tree(tmp_path, [registry_entry("serde")])
    install(monkeypatch, FakeCargo(error=error))

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "CARGO GATE PROBLEMS" in output
    assert expected in output
    # An unavailable toolchain must not be reported as a lock/metadata mismatch.
    assert "omitted from cargo metadata output" not in output
    assert "cargo declared-license policy: OK" not in output
    # Raw exception payloads can embed private registry URLs or credentials.
    assert SENTINEL not in output
    assert SECRET_URL not in output


def test_cargo_audit_fails_closed_on_nonzero_exit_without_echoing_cargo_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = fixture_tree(tmp_path, [project_entry(), registry_entry("serde")])
    install(
        monkeypatch,
        FakeCargo(
            returncode=101,
            stderr=(
                f"error: failed to fetch {SECRET_URL}\n"
                f"{SENTINEL}\n"
                "error: the lock file needs to be updated but --locked was passed\n"
            ),
        ),
    )

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "exit code 101" in output
    assert "not echoed" in output
    # Raw cargo stderr can carry private registry URLs or credentials.
    assert SENTINEL not in output
    assert SECRET_URL not in output
    assert "the lock file needs to be updated" not in output
    assert "omitted from cargo metadata output" not in output
    assert "cargo declared-license policy: OK" not in output


@pytest.mark.parametrize(
    "stdout",
    [
        "",
        "{not json",
        "[]",
        '"text"',
        "{}",
        '{"packages": {}}',
        '{"packages": []}',
        '{"packages": [1, 2]}',
    ],
)
def test_cargo_audit_rejects_malformed_or_empty_metadata(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    stdout: str,
) -> None:
    lock = fixture_tree(tmp_path, [registry_entry("serde")])
    install(monkeypatch, FakeCargo(stdout=stdout))

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "CARGO GATE PROBLEMS" in output
    assert "omitted from cargo metadata output" not in output
    assert "cargo declared-license policy: OK" not in output


@pytest.mark.parametrize(
    "broken",
    [
        "not-an-object",
        {"version": "1.0.0", "source": INDEX, "license": "MIT"},
        {"name": "   ", "version": "1.0.0", "source": INDEX, "license": "MIT"},
        {"name": "crate", "source": INDEX, "license": "MIT"},
        {"name": "crate", "version": 1, "source": INDEX, "license": "MIT"},
        {"name": "crate", "version": "", "source": INDEX, "license": "MIT"},
        {"name": "crate", "version": "1.0.0", "source": 42, "license": "MIT"},
        {"name": "crate", "version": "1.0.0", "source": "", "license": "MIT"},
        {"name": "crate", "version": "1.0.0", "source": INDEX, "license": "MIT", "license_file": 7},
        {"name": "crate", "version": "1.0.0", "source": INDEX, "license": "MIT"},
        {
            "name": "crate",
            "version": "1.0.0",
            "source": INDEX,
            "license": "MIT",
            "manifest_path": 7,
        },
        {
            "name": "crate",
            "version": "1.0.0",
            "source": INDEX,
            "license": "MIT",
            "manifest_path": "   ",
        },
    ],
)
def test_cargo_audit_rejects_malformed_metadata_fields(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    broken: Any,
) -> None:
    lock = fixture_tree(tmp_path, [registry_entry("crate")])
    install(monkeypatch, FakeCargo(stdout=cargo_metadata([broken])))

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "CARGO GATE PROBLEMS" in output
    assert "omitted from cargo metadata output" not in output
    assert "cargo declared-license policy: OK" not in output


def test_cargo_audit_requires_exact_name_version_source_identity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = fixture_tree(
        tmp_path, [project_entry(), registry_entry("alpha"), registry_entry("beta")]
    )
    install(
        monkeypatch,
        FakeCargo(
            stdout=cargo_metadata(
                [
                    root_package(lock),
                    # Same name and version, different source: contradictory.
                    package("alpha", source=GIT_SOURCE),
                    # Same name, different version: omitted coverage.
                    package("beta", version="2.0.0"),
                ]
            )
        ),
    )

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "alpha@1.0.0" in output
    assert "identities must match exactly" in output
    assert "beta@1.0.0" in output
    assert "omitted from cargo metadata output" in output
    assert "metadata carries version(s): 2.0.0" in output
    assert "cargo declared-license policy: OK" not in output


def test_cargo_audit_rejects_duplicate_metadata_identities(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = fixture_tree(tmp_path, [project_entry(), registry_entry("dup")])
    install(
        monkeypatch,
        FakeCargo(stdout=cargo_metadata([root_package(lock), package("dup"), package("dup")])),
    )

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "duplicate cargo metadata entries for dup@1.0.0" in output
    assert "cargo declared-license policy: OK" not in output


def test_cargo_audit_rejects_metadata_packages_outside_the_lock_inventory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = fixture_tree(tmp_path, [project_entry(), registry_entry("knowngood")])
    install(
        monkeypatch,
        FakeCargo(
            stdout=cargo_metadata(
                [root_package(lock), package("knowngood"), package("sneaky", "0.1.0")]
            )
        ),
    )

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "sneaky@0.1.0" in output
    assert "not covered by the Cargo.lock inventory" in output
    assert "cargo declared-license policy: OK" not in output


def test_cargo_audit_never_excludes_by_project_name_without_matching_identity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = fixture_tree(tmp_path, [project_entry(), registry_entry("serde")])
    install(
        monkeypatch,
        FakeCargo(
            stdout=cargo_metadata(
                [
                    root_package(lock),
                    # A registry crate reusing the project name is not the
                    # project package and must not be excluded by name alone.
                    package(ROOT_NAME, ROOT_VERSION, license="GPL-3.0-only"),
                    package("serde"),
                ]
            )
        ),
    )

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "not covered by the Cargo.lock inventory" in output
    assert f"{ROOT_NAME}@{ROOT_VERSION}" in output
    assert "cargo declared-license policy: OK" not in output


def test_cargo_audit_requires_a_metadata_manifest_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = fixture_tree(tmp_path, [project_entry(), registry_entry("crate")])
    install(
        monkeypatch,
        FakeCargo(
            stdout=cargo_metadata(
                [
                    root_package(lock),
                    {"name": "crate", "version": "1.0.0", "source": INDEX, "license": "MIT"},
                ]
            )
        ),
    )

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "no non-blank string 'manifest_path'" in output
    assert "cargo declared-license policy: OK" not in output


@pytest.mark.parametrize(
    ("manifest", "expected"),
    [
        (None, "audited root manifest is missing"),
        ("[[package]\nname = ", "not valid TOML"),
        ('version = "0.5.0"\n', "no [package] table"),
        ('package = "not a table"\n', "no [package] table"),
        ('[package]\nversion = "0.5.0"\n', "no non-blank string 'name'"),
        (f'[package]\nname = "{ROOT_NAME}"\n', "no non-blank string 'version'"),
        ('[package]\nname = "   "\nversion = "0.5.0"\n', "no non-blank string 'name'"),
        (f'[package]\nname = "{ROOT_NAME}"\nversion = 5\n', "no non-blank string 'version'"),
    ],
)
def test_cargo_audit_fails_closed_without_a_verifiable_root_manifest(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    manifest: str | None,
    expected: str,
) -> None:
    # The root Cargo.toml is read structurally with tomllib and must identify
    # the root [package]: a missing, malformed or identity-less manifest fails
    # closed instead of silently excluding anything.
    lock = write_cargo_lock(
        tmp_path / "src-tauri" / "Cargo.lock", [project_entry(), registry_entry("serde")]
    )
    if manifest is not None:
        (lock.parent / "Cargo.toml").write_text(manifest, encoding="utf-8")
    monkeypatch.setattr(audit_dependencies.subprocess, "run", _unexpected_run)

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "CARGO GATE PROBLEMS" in output
    assert expected in output
    assert "nothing is excluded" in output
    assert "cargo declared-license policy: OK" not in output


def test_cargo_audit_rejects_a_metadata_root_that_does_not_match_the_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = fixture_tree(tmp_path, [project_entry(), registry_entry("serde")])
    install(
        monkeypatch,
        FakeCargo(stdout=cargo_metadata([root_package(lock, version="0.4.9"), package("serde")])),
    )

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert f"does not match the audited Cargo.toml [package] {ROOT_NAME} {ROOT_VERSION}" in output
    assert "refusing to exclude it" in output
    assert "cargo declared-license policy: OK" not in output


def test_cargo_audit_rejects_a_metadata_root_with_a_non_null_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = fixture_tree(tmp_path, [project_entry(), registry_entry("serde")])
    install(
        monkeypatch,
        FakeCargo(
            stdout=cargo_metadata(
                [
                    package(
                        ROOT_NAME,
                        ROOT_VERSION,
                        source=INDEX,
                        license="Proprietary",
                        manifest_path=str(lock.parent / "Cargo.toml"),
                    ),
                    package("serde"),
                ]
            )
        ),
    )

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "must have a null source to be this repository's own root" in output
    assert "cargo declared-license policy: OK" not in output


def test_cargo_audit_refuses_a_root_name_spoofed_at_another_manifest_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Same name/version/source as the root, but its manifest_path resolves to a
    # different manifest: it must not inherit the root exemption.
    lock = fixture_tree(tmp_path, [project_entry(), registry_entry("serde")])
    spoof = tmp_path / "elsewhere" / "Cargo.toml"
    spoof.parent.mkdir(parents=True)
    spoof.write_text(
        f'[package]\nname = "{ROOT_NAME}"\nversion = "{ROOT_VERSION}"\n', encoding="utf-8"
    )
    install(
        monkeypatch,
        FakeCargo(
            stdout=cargo_metadata(
                [
                    package(
                        ROOT_NAME,
                        ROOT_VERSION,
                        source=None,
                        license="Proprietary",
                        manifest_path=str(spoof),
                    ),
                    package("serde"),
                ]
            )
        ),
    )

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert (
        "carries 0 package(s) whose 'manifest_path' resolves to the audited root manifest" in output
    )
    assert "workspace_members are not trusted" in output
    assert "not covered by the Cargo.lock inventory" in output
    assert "cargo declared-license policy: OK" not in output


def test_cargo_audit_rejects_duplicate_root_identity_at_two_manifest_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = fixture_tree(tmp_path, [project_entry(), registry_entry("serde")])
    other = tmp_path / "shadow" / "Cargo.toml"
    other.parent.mkdir(parents=True)
    other.write_text(
        f'[package]\nname = "{ROOT_NAME}"\nversion = "{ROOT_VERSION}"\n', encoding="utf-8"
    )
    install(
        monkeypatch,
        FakeCargo(
            stdout=cargo_metadata(
                [
                    root_package(lock),
                    package(
                        ROOT_NAME,
                        ROOT_VERSION,
                        source=None,
                        license="Proprietary",
                        manifest_path=str(other),
                    ),
                    package("serde"),
                ]
            )
        ),
    )

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert f"duplicate cargo metadata entries for {ROOT_NAME}@{ROOT_VERSION}" in output
    assert "cargo declared-license policy: OK" not in output


def test_cargo_audit_requires_exactly_one_metadata_package_for_the_root_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = fixture_tree(tmp_path, [project_entry(), registry_entry("serde")])
    install(
        monkeypatch,
        FakeCargo(
            stdout=cargo_metadata(
                [
                    root_package(lock),
                    package(
                        ROOT_NAME,
                        "0.5.1",
                        source=None,
                        license="Proprietary",
                        manifest_path=str(lock.parent / "Cargo.toml"),
                    ),
                    package("serde"),
                ]
            )
        ),
    )

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert (
        "carries 2 package(s) whose 'manifest_path' resolves to the audited root manifest" in output
    )
    assert "exactly one verified root package is required" in output
    assert "cargo declared-license policy: OK" not in output


def test_cargo_audit_refuses_other_project_package_exclusions_from_the_lock(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Other known project names dropped by the shared reader must not inherit
    # the root exemption: each is reported as an unaudited gap.
    lock = fixture_tree(
        tmp_path,
        [
            project_entry(),
            {"name": "eurogas-nexus-web", "version": "0.5.0"},
            {"name": "eurogas-nexus", "version": "0.5.0"},
            registry_entry("serde"),
        ],
    )
    install(
        monkeypatch,
        FakeCargo(
            stdout=cargo_metadata(
                [
                    root_package(lock),
                    package(
                        "eurogas-nexus-web",
                        "0.5.0",
                        source=None,
                        license="MIT",
                        manifest_path=str(tmp_path / "web" / "Cargo.toml"),
                    ),
                    package(
                        "eurogas-nexus",
                        "0.5.0",
                        source=None,
                        license="MIT",
                        manifest_path=str(tmp_path / "python" / "Cargo.toml"),
                    ),
                    package("serde"),
                ]
            )
        ),
    )

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "'eurogas-nexus-web 0.5.0' which is not the verified audited root package" in output
    assert "'eurogas-nexus 0.5.0' which is not the verified audited root package" in output
    assert "not covered by the Cargo.lock inventory" in output
    assert "cargo declared-license policy: OK" not in output


def test_cargo_audit_refuses_a_root_metadata_entry_the_lock_does_not_disclose(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = fixture_tree(tmp_path, [registry_entry("serde")])
    install(
        monkeypatch,
        FakeCargo(stdout=cargo_metadata([root_package(lock), package("serde")])),
    )

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert f"does not disclose the audited root package '{ROOT_NAME} {ROOT_VERSION}'" in output
    assert "not covered by the Cargo.lock inventory" in output
    assert "cargo declared-license policy: OK" not in output


def test_cargo_audit_never_trusts_workspace_members_for_the_root(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = fixture_tree(tmp_path, [project_entry(), registry_entry("serde")])
    # workspace_members naming the root never exempts a metadata graph that
    # does not carry the verified root package itself.
    stdout = cargo_metadata(
        [package("serde")],
        extra={"workspace_members": [f"path+file:///fixture#{ROOT_NAME}@{ROOT_VERSION}"]},
    )
    install(monkeypatch, FakeCargo(stdout=stdout))
    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "carries 0 package(s)" in output
    assert "workspace_members are not trusted" in output

    # ...and an empty workspace_members list never blocks a verified root.
    stdout = cargo_metadata([root_package(lock), package("serde")], extra={"workspace_members": []})
    install(monkeypatch, FakeCargo(stdout=stdout))
    assert audit_cargo_lock(lock) == 0
    capsys.readouterr()


def test_cargo_audit_workspace_members_never_exclude_third_party_path_crates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A vendored path crate that cargo reports as a workspace member is still
    # third-party: it stays in the inventory and fails its restricted term.
    lock = fixture_tree(
        tmp_path, [project_entry(), {"name": "vendored-widget", "version": "0.1.0"}]
    )
    stdout = cargo_metadata(
        [
            root_package(lock),
            package(
                "vendored-widget",
                "0.1.0",
                source=None,
                license="GPL-3.0-only",
                manifest_path=str(
                    tmp_path / "src-tauri" / "vendor" / "vendored-widget" / "Cargo.toml"
                ),
            ),
        ],
        extra={
            "workspace_members": [
                "path+file:///fixture#vendored-widget@0.1.0",
                "path+file:///fixture#eurogas-nexus-desktop@0.5.0",
            ]
        },
    )
    install(monkeypatch, FakeCargo(stdout=stdout))

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "vendored-widget@0.1.0 [path]" in output
    assert "restricted term 'gpl'" in output
    assert "cargo declared-license policy: OK" not in output


def test_cargo_audit_lists_git_and_path_packages_for_provenance_review(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = fixture_tree(
        tmp_path,
        [
            project_entry(),
            registry_entry("serde"),
            {"name": "git-dep", "version": "0.2.0", "source": GIT_SOURCE},
            {"name": "path-dep", "version": "0.1.0"},
        ],
    )
    install(
        monkeypatch,
        FakeCargo(
            stdout=cargo_metadata(
                [
                    root_package(lock),
                    package("serde"),
                    package("git-dep", "0.2.0", source=GIT_SOURCE, license="MIT"),
                    package(
                        "path-dep",
                        "0.1.0",
                        source=None,
                        license="Apache-2.0",
                        manifest_path=str(tmp_path / "src-tauri" / "path-dep" / "Cargo.toml"),
                    ),
                ]
            )
        ),
    )

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    # Unreviewed provenance blocks the gate rather than becoming a warning-only pass.
    assert "1 registry entries passed the declared-license check" in output
    assert "2 git/path/alternate-registry entries are listed for provenance review" in output
    assert "PROVENANCE REVIEW (not auto-approved" in output
    assert "git-dep@0.2.0 [git]" in output
    assert "path-dep@0.1.0 [path]" in output
    assert "cargo declared-license policy: OK" not in output


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"license": "GPL-3.0-only"}, "restricted term 'gpl'"),
        ({"license": "MIT OR GPL-3.0-only"}, "restricted term 'gpl'"),
        ({"license": "AGPL-3.0-or-later"}, "restricted term 'gpl' in 'AGPL-3.0-or-later'"),
        ({"license": "Elastic-2.0"}, "restricted term 'elastic'"),
        ({"license": "UNKNOWN"}, "unreviewed license placeholder"),
        ({"license": "NOASSERTION"}, "unreviewed license placeholder"),
        ({"license": "LicenseRef-Custom"}, "custom license reference"),
        ({"license": "UNLICENSED"}, "explicit UNLICENSED"),
        ({"license": "SEE LICENSE IN LICENSE.txt"}, "file-only license reference"),
        ({"license": "LICENSE.md"}, "file-only license reference"),
        ({"license": 42}, "non-string 'license' value (int)"),
        ({"license": None}, "missing 'license' value"),
        ({}, "missing 'license' value"),
        (
            {"license": None, "license_file": "/registry/guarded-1.0.0/LICENSE"},
            "file-only references are not auto-approved",
        ),
    ],
)
def test_cargo_audit_applies_the_shared_declared_license_gate(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    fields: dict[str, Any],
    expected: str,
) -> None:
    lock = fixture_tree(tmp_path, [project_entry(), registry_entry("guarded")])
    metadata_package = {
        "name": "guarded",
        "version": "1.0.0",
        "source": INDEX,
        "manifest_path": "/cargo/registry/src/index.invalid/guarded-1.0.0/Cargo.toml",
        **fields,
    }
    install(
        monkeypatch,
        FakeCargo(stdout=cargo_metadata([root_package(lock), metadata_package])),
    )

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "RUST LICENSE PROBLEMS" in output
    assert "guarded@1.0.0 [registry]" in output
    assert expected in output
    assert "cargo declared-license policy: OK" not in output


def test_declared_license_check_is_shared_between_npm_and_cargo_modes() -> None:
    # The npm gate no longer owns a private copy of the restricted/placeholder/
    # file-only rules: both modes call the same shared checker.
    assert not hasattr(audit_dependencies, "_npm_license_problem")
    assert audit_dependencies._declared_license_problem("GPL-3.0-only") == (
        "restricted term 'gpl' in 'GPL-3.0-only'"
    )
    assert audit_dependencies._declared_license_problem("MIT OR Apache-2.0") is None


def test_cargo_audit_fails_closed_when_the_lock_cannot_be_inventoried(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A lock the shared reader rejects fails before cargo is even invoked.
    monkeypatch.setattr(audit_dependencies.subprocess, "run", _unexpected_run)

    missing = tmp_path / "src-tauri" / "Cargo.lock"
    assert audit_cargo_lock(missing) == 1
    output = capsys.readouterr().out
    assert "CARGO GATE PROBLEMS" in output
    assert "required lock input missing" in output

    malformed = tmp_path / "malformed" / "Cargo.lock"
    malformed.parent.mkdir(parents=True)
    malformed.write_text("[[package]\nname = ", encoding="utf-8")
    assert audit_cargo_lock(malformed) == 1
    assert "invalid TOML" in capsys.readouterr().out

    # No packages at all (an empty lock) is still an unreadable inventory, not "no crates".
    empty = fixture_tree(tmp_path / "empty", [])
    assert audit_cargo_lock(empty) == 1
    assert "CARGO GATE PROBLEMS" in capsys.readouterr().out


def test_cargo_audit_passes_a_lock_with_only_the_local_root_package(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The shipped state: one crate, no dependencies. Nothing third-party to audit, so cargo
    # is not needed (and not run): the result is the same with or without a toolchain.
    monkeypatch.setattr(audit_dependencies.subprocess, "run", _unexpected_run)
    root_only = fixture_tree(tmp_path / "root-only", [project_entry()])
    assert audit_cargo_lock(root_only) == 0
    output = capsys.readouterr().out
    assert "no third-party crates: nothing to audit" in output
    assert "CARGO GATE PROBLEMS" not in output
    assert main([CARGO_LOCK_FLAG, str(root_only)]) == 0
    capsys.readouterr()

    # The shipped lock (the pinned Eurogas Quant sdist's) is exactly this case. The sdist is
    # fetched over the network, which tests never do: the CI and release audit steps run this
    # same audit on it live, after the verified fetch; here it is checked when already unpacked.
    shipped = ROOT / KERNEL_SOURCE_DIR / "crates" / "eurogas-compute" / "Cargo.lock"
    if not shipped.is_file():
        pytest.skip(
            f"the pinned kernel sdist is not unpacked at {KERNEL_SOURCE_DIR}; the CI and release "
            "audit steps audit it live (fetch it with scripts/ci/fetch_compute_kernel_source.py)"
        )
    assert audit_cargo_lock(shipped) == 0
    assert "no third-party crates" in capsys.readouterr().out


@pytest.mark.parametrize(
    "mutate",
    [
        "foreign-local-package",
        "version-mismatch",
        "root-with-registry-source",
        "manifest-declares-dependencies",
        "manifest-declares-target-dependencies",
        "manifest-missing",
        "invalid-lock",
    ],
)
def test_cargo_audit_keeps_failing_closed_for_a_suspicious_local_only_lock(
    mutate: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(audit_dependencies.subprocess, "run", _unexpected_run)
    entries = [project_entry()]
    if mutate == "foreign-local-package":
        entries = [project_entry(), {"name": "eurogas-nexus", "version": "0.5.0"}]
    elif mutate == "version-mismatch":
        entries = [project_entry("9.9.9")]
    elif mutate == "root-with-registry-source":
        entries = [{**project_entry(), "source": INDEX, "checksum": "a" * 64}]
    lock = fixture_tree(tmp_path, entries)
    manifest = lock.parent / "Cargo.toml"
    if mutate == "manifest-declares-dependencies":
        manifest.write_text(
            manifest.read_text(encoding="utf-8") + '\n[dependencies]\nserde = "1"\n',
            encoding="utf-8",
        )
    elif mutate == "manifest-declares-target-dependencies":
        manifest.write_text(
            manifest.read_text(encoding="utf-8")
            + '\n[target.\'cfg(unix)\'.dependencies]\nlibc = "0.2"\n',
            encoding="utf-8",
        )
    elif mutate == "manifest-missing":
        manifest.unlink()
    elif mutate == "invalid-lock":
        lock.write_text("[[package]\nname = ", encoding="utf-8")

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "CARGO GATE PROBLEMS" in output
    assert "no third-party crates: nothing to audit" not in output


def test_cargo_audit_with_a_third_party_crate_still_runs_the_cargo_gate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The local-only shortcut never applies once a lock carries a registry crate: cargo
    # metadata is required, and without it the gate fails closed.
    lock = fixture_tree(tmp_path, [project_entry(), registry_entry("serde")])
    install(monkeypatch, FakeCargo(error=FileNotFoundError("cargo")))
    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "cargo executable not found" in output
    assert "no third-party crates" not in output


def test_main_cargo_mode_and_mode_exclusivity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = fixture_tree(tmp_path, [project_entry(), registry_entry("serde")])
    install(monkeypatch, FakeCargo(stdout=cargo_metadata([root_package(lock), package("serde")])))

    assert main([CARGO_LOCK_FLAG, str(lock)]) == 0
    assert "cargo declared-license policy: OK" in capsys.readouterr().out
    assert main([f"{CARGO_LOCK_FLAG}={lock}"]) == 0
    capsys.readouterr()

    assert main([CARGO_LOCK_FLAG]) == 2
    assert "requires a lock path argument" in capsys.readouterr().out

    second = fixture_tree(tmp_path / "second", [project_entry(), registry_entry("serde")])
    assert main([CARGO_LOCK_FLAG, str(lock), CARGO_LOCK_FLAG, str(second)]) == 2
    assert "accepts exactly one" in capsys.readouterr().out

    npm_lock = tmp_path / "package-lock.json"
    npm_lock.write_text(
        json.dumps(
            {
                "lockfileVersion": 3,
                "packages": {
                    "": {"name": "eurogas-nexus-web", "version": "0.5.0"},
                    "node_modules/left-pad": {"version": "1.3.0", "license": "MIT"},
                },
            }
        ),
        encoding="utf-8",
    )
    assert main([CARGO_LOCK_FLAG, str(lock), "--npm-lock", str(npm_lock)]) == 2
    assert "not both" in capsys.readouterr().out


def _job_section(workflow: str, job: str) -> str:
    text = (ROOT / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
    headers = list(JOB_HEADER_RE.finditer(text))
    for index, header in enumerate(headers):
        if header.group(1) == job:
            end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
            return text[header.start() : end]
    raise AssertionError(f"job {job!r} not found in {workflow}")


def test_release_cargo_license_gate_is_wired_after_rust_setup_and_before_evidence() -> None:
    section = _job_section("release.yml", "dependency-scan")

    assert section.count("Rust license policy audit") == 1
    assert section.count(CARGO_LOCK_COMMAND) == 1
    assert section.count(FETCH_COMMAND) == 1
    assert not (ROOT / "crates" / "eurogas-compute").exists()
    rust_setup = section.index("Set up Rust")
    # The audited lock is the verified pinned sdist's: fetched before the audit and before
    # cargo audit runs on the same directory.
    assert section.index(FETCH_COMMAND) < section.index(CARGO_LOCK_COMMAND)
    assert section.index(FETCH_COMMAND) < section.index("working-directory: " + KERNEL_SOURCE_DIR)
    assert section.count("working-directory: " + KERNEL_SOURCE_DIR + "/crates/eurogas-compute") == 1
    audit_at = section.index(CARGO_LOCK_COMMAND)
    wrap_at = section.index("Wrap scan evidence in a bound envelope")
    upload_at = section.index("Upload scan evidence")
    assert rust_setup < audit_at < wrap_at < upload_at


def test_ci_runs_the_live_locked_rust_audit_after_toolchain_setup() -> None:
    section = _job_section("ci.yml", "dependency-audit")
    assert section.count(CARGO_LOCK_COMMAND) == 1
    assert section.count(FETCH_COMMAND) == 1
    assert "dtolnay/rust-toolchain@6c977a6ca4077a0ceb28ffbe03f59d46e9ac8772" in section
    assert section.index("Set up Rust") < section.index(CARGO_LOCK_COMMAND)
    assert section.index(FETCH_COMMAND) < section.index(CARGO_LOCK_COMMAND)
    assert "continue-on-error" not in section


WORKFLOW_DIR = ROOT / ".github" / "workflows"
RUST_SETUP_ACTION = "dtolnay/rust-toolchain@6c977a6ca4077a0ceb28ffbe03f59d46e9ac8772"
RUST_TOOLCHAIN_EXPRESSION = "${{ env.RUST_TOOLCHAIN }}"


def _workflow_payload(name: str) -> dict[str, Any]:
    payload = yaml.safe_load((WORKFLOW_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(payload, dict), name
    return payload


def _rust_setup_steps(payload: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    setups: list[tuple[str, dict[str, Any]]] = []
    for job_id, job in payload["jobs"].items():
        for step in job.get("steps", []):
            if isinstance(step, dict) and str(step.get("uses", "")).startswith(
                "dtolnay/rust-toolchain@"
            ):
                setups.append((job_id, step))
    return setups


def test_workflows_remain_valid_yaml() -> None:
    for workflow in (
        "ci.yml",
        "release.yml",
        "sdk-acceptance.yml",
    ):
        payload = _workflow_payload(workflow)
        assert "jobs" in payload, workflow


def test_all_rust_setup_actions_supply_the_repository_toolchain_pin() -> None:
    pin = json.loads(
        (ROOT / "deploy" / "runtime" / "compute-kernel-source.json").read_text(encoding="utf-8")
    )["rust_toolchain"]
    counts: dict[str, int] = {}
    setup_jobs: dict[str, set[str]] = {}
    for path in sorted(WORKFLOW_DIR.glob("*.yml")) + sorted(WORKFLOW_DIR.glob("*.yaml")):
        payload = _workflow_payload(path.name)
        setups = _rust_setup_steps(payload)
        counts[path.name] = len(setups)
        setup_jobs[path.name] = {job_id for job_id, _ in setups}
        if setups:
            assert (payload.get("env") or {}).get("RUST_TOOLCHAIN") == pin, path.name
        for job_id, step in setups:
            assert step["uses"] == RUST_SETUP_ACTION, (path.name, job_id)
            assert (step.get("with") or {}).get("toolchain") == RUST_TOOLCHAIN_EXPRESSION, (
                path.name,
                job_id,
            )

    # CI has two Rust steps: dependency-audit and rust-compute-kernel (the pinned sdist's crate).
    ci = _workflow_payload("ci.yml")
    assert "desktop-client-build" not in ci["jobs"]
    assert counts.get("ci.yml") == 2
    assert setup_jobs.get("ci.yml") == {"dependency-audit", "rust-compute-kernel"}

    # release.yml: dependency-scan only (desktop native builds retired).
    assert counts.get("release.yml") == 1
    assert setup_jobs.get("release.yml") == {"dependency-scan"}

    # The SDK workflow has no Rust action, so no RUST_TOOLCHAIN env is required.
    assert counts.get("sdk-acceptance.yml") == 0


# --- Reviewed Cargo license-choice records (RFC-0002) -----------------------

REAL_RECORDS_PATH = ROOT / "docs/policies/reviewed-cargo-license-choices.json"


@pytest.fixture(autouse=True)
def _isolate_reviewed_choice_records(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Keep the fixed record file out of unrelated fixture graphs.

    Production always resolves ``REPOSITORY_ROOT`` from this source file. The
    tests point it at the per-test tree so a repository record set cannot make
    an unrelated fixture look stale; tests for the real records opt back in.
    """

    monkeypatch.setattr(audit_dependencies, "REPOSITORY_ROOT", tmp_path)


def real_payload() -> dict[str, Any]:
    return json.loads(REAL_RECORDS_PATH.read_text(encoding="utf-8"))


def write_record_payload(root: Path, payload: dict[str, Any]) -> None:
    for record in real_payload()["records"]:
        relative = record["license_text"]["repo_path"]
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / relative).read_bytes())
    path = root / "docs/policies/reviewed-cargo-license-choices.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def package_authors_fixture(
    tmp_path: Path,
    record: dict[str, Any],
    *,
    write_authors: bool = True,
    authors_bytes: bytes | None = None,
) -> str:
    package_data = record["package"]
    package_dir = (
        tmp_path / "cargo-registry" / f"{package_data['name']}-{package_data['version']}"
    )
    package_dir.mkdir(parents=True, exist_ok=True)
    manifest = package_dir / "Cargo.toml"
    manifest.write_text(
        f"[package]\nname = \"{package_data['name']}\"\nversion = "
        f"\"{package_data['version']}\"\n",
        encoding="utf-8",
    )
    if write_authors:
        retained = (ROOT / record["license_text"]["repo_path"]).read_bytes()
        (package_dir / "AUTHORS").write_bytes(
            retained if authors_bytes is None else authors_bytes
        )
    return str(manifest)


def reviewed_cargo_fixture(
    tmp_path: Path,
    records: list[dict[str, Any]],
    *,
    missing_authors: tuple[str, ...] = (),
    authors_overrides: dict[str, bytes] | None = None,
) -> tuple[Path, list[dict[str, Any]]]:
    lock_entries: list[dict[str, Any]] = [project_entry()]
    metadata_packages: list[dict[str, Any]] = []
    for record in records:
        package_data = record["package"]
        lock_entries.append(
            {
                "name": package_data["name"],
                "version": package_data["version"],
                "source": package_data["source"],
                "checksum": package_data["checksum_sha256"],
            }
        )
        version = package_data["version"]
        manifest_path = package_authors_fixture(
            tmp_path,
            record,
            write_authors=version not in missing_authors,
            authors_bytes=(authors_overrides or {}).get(version),
        )
        metadata_packages.append(
            package(
                package_data["name"],
                version,
                license=record["declared_expression"],
                manifest_path=manifest_path,
            )
        )
    lock = fixture_tree(tmp_path, lock_entries)
    return lock, metadata_packages


def set_path(payload: dict[str, Any], keys: tuple[Any, ...], value: Any) -> None:
    target: Any = payload
    for key in keys[:-1]:
        target = target[key]
    target[keys[-1]] = value


def test_actual_approved_records_accept_both_r_efi_versions(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Use the real, fixed repository record file and the real retained AUTHORS
    # bytes; only the Cargo-resolved package directories are staged in tmp.
    monkeypatch.setattr(audit_dependencies, "REPOSITORY_ROOT", ROOT)
    lock, metadata_packages = reviewed_cargo_fixture(tmp_path, real_payload()["records"])
    install(
        monkeypatch,
        FakeCargo(stdout=cargo_metadata([root_package(lock), *metadata_packages])),
    )

    assert audit_cargo_lock(lock) == 0
    output = capsys.readouterr().out
    assert "2 exact reviewed Cargo license choices applied" in output
    assert "REVIEWED LICENSE CHOICES" in output
    assert "RCLC-0001" in output
    assert "RCLC-0002" in output
    assert "declared 'MIT OR Apache-2.0 OR LGPL-2.1-or-later'" in output
    assert "selected MIT" in output
    assert "the non-MIT branches of those expressions remain unapproved" in output
    assert "cargo declared-license policy: OK" in output


@pytest.mark.parametrize(
    ("keys", "value", "expected"),
    [
        (
            ("records", 0, "package", "name"),
            "not-r-efi",
            "stale reviewed license-choice record RCLC-0001",
        ),
        (
            ("records", 0, "package", "version"),
            "5.3.1",
            "stale reviewed license-choice record RCLC-0001",
        ),
        (
            ("records", 0, "package", "source"),
            "registry+https://mirror.invalid/crates.io-index",
            "exact canonical crates.io source",
        ),
        (
            ("records", 0, "package", "checksum_sha256"),
            "0" * 64,
            "Cargo.lock checksum",
        ),
        (
            ("records", 0, "declared_expression"),
            "MIT OR Apache-2.0",
            "expression_terms",
        ),
        (
            ("records", 0, "expression_terms"),
            ["Apache-2.0", "MIT", "LGPL-2.1-or-later"],
            "expression_terms",
        ),
        (("records", 0, "chosen_license"), "Apache-2.0", "chosen_license"),
        (
            ("records", 0, "license_text", "sha256"),
            "0" * 64,
            "SHA-256 mismatch",
        ),
        (
            ("records", 0, "license_text", "repo_path"),
            "../outside.txt",
            "under docs/policies/licenses",
        ),
        (
            ("records", 0, "review", "approved_on"),
            "not-a-date",
            "ISO date",
        ),
    ],
)
def test_reviewed_record_field_mutations_fail_closed(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    keys: tuple[Any, ...],
    value: Any,
    expected: str,
) -> None:
    payload = real_payload()
    set_path(payload, keys, value)
    write_record_payload(tmp_path, payload)
    # The audited graph still uses the real lock identities so name/version/
    # checksum drift is exercised against the exact approved packages.
    lock, metadata_packages = reviewed_cargo_fixture(tmp_path, real_payload()["records"])
    install(
        monkeypatch,
        FakeCargo(stdout=cargo_metadata([root_package(lock), *metadata_packages])),
    )

    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert expected in output
    assert "cargo declared-license policy: OK" not in output


def test_reviewed_record_duplicate_ids_and_identities_fail_closed(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    duplicate_id = real_payload()
    duplicate_id["records"].append(json.loads(json.dumps(duplicate_id["records"][0])))
    write_record_payload(tmp_path, duplicate_id)
    lock, metadata_packages = reviewed_cargo_fixture(tmp_path, real_payload()["records"])
    install(
        monkeypatch,
        FakeCargo(stdout=cargo_metadata([root_package(lock), *metadata_packages])),
    )
    assert audit_cargo_lock(lock) == 1
    assert "duplicate reviewed-choice record id" in capsys.readouterr().out

    duplicate_identity = real_payload()
    extra = json.loads(json.dumps(duplicate_identity["records"][0]))
    extra["id"] = "RCLC-9999"
    duplicate_identity["records"].append(extra)
    write_record_payload(tmp_path, duplicate_identity)
    install(
        monkeypatch,
        FakeCargo(stdout=cargo_metadata([root_package(lock), *metadata_packages])),
    )
    assert audit_cargo_lock(lock) == 1
    assert "duplicate reviewed-choice identity" in capsys.readouterr().out


def test_reviewed_record_unknown_field_and_malformed_json_fail_closed(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = real_payload()
    payload["records"][0]["unexpected"] = True
    write_record_payload(tmp_path, payload)
    lock, metadata_packages = reviewed_cargo_fixture(tmp_path, real_payload()["records"])
    install(
        monkeypatch,
        FakeCargo(stdout=cargo_metadata([root_package(lock), *metadata_packages])),
    )
    assert audit_cargo_lock(lock) == 1
    assert "unknown field" in capsys.readouterr().out

    record_path = tmp_path / "docs/policies/reviewed-cargo-license-choices.json"
    record_path.write_text("{not json", encoding="utf-8")
    install(
        monkeypatch,
        FakeCargo(stdout=cargo_metadata([root_package(lock), *metadata_packages])),
    )
    assert audit_cargo_lock(lock) == 1
    assert "not valid JSON" in capsys.readouterr().out


def test_reviewed_record_missing_retained_text_fails_closed(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = real_payload()
    write_record_payload(tmp_path, payload)
    missing = tmp_path / payload["records"][0]["license_text"]["repo_path"]
    missing.unlink()
    lock, metadata_packages = reviewed_cargo_fixture(tmp_path, real_payload()["records"])
    install(
        monkeypatch,
        FakeCargo(stdout=cargo_metadata([root_package(lock), *metadata_packages])),
    )
    assert audit_cargo_lock(lock) == 1
    assert "retained text is missing" in capsys.readouterr().out


def test_reviewed_record_unknown_approved_identity_is_stale(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = real_payload()
    unknown = json.loads(json.dumps(payload["records"][0]))
    unknown["id"] = "RCLC-9999"
    unknown["package"]["version"] = "9.9.9"
    unknown["package"]["checksum_sha256"] = "a" * 64
    payload["records"].append(unknown)
    write_record_payload(tmp_path, payload)
    lock, metadata_packages = reviewed_cargo_fixture(tmp_path, real_payload()["records"])
    install(
        monkeypatch,
        FakeCargo(stdout=cargo_metadata([root_package(lock), *metadata_packages])),
    )
    assert audit_cargo_lock(lock) == 1
    assert "stale reviewed license-choice record RCLC-9999" in capsys.readouterr().out


def test_proposed_record_does_not_exempt_the_restricted_expression(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = real_payload()
    payload["records"][0]["state"] = "proposed"
    payload["records"][0]["license_text"]["sha256"] = None
    payload["records"][0]["review"] = {
        "approved_by": [],
        "approved_on": None,
        "reference": None,
    }
    write_record_payload(tmp_path, payload)
    lock, metadata_packages = reviewed_cargo_fixture(tmp_path, real_payload()["records"])
    install(
        monkeypatch,
        FakeCargo(stdout=cargo_metadata([root_package(lock), *metadata_packages])),
    )
    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "restricted term 'gpl' in 'MIT OR Apache-2.0 OR LGPL-2.1-or-later'" in output
    assert "cargo declared-license policy: OK" not in output


def test_actual_cargo_resolved_authors_missing_and_tampered_fail_closed(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(audit_dependencies, "REPOSITORY_ROOT", ROOT)
    lock, metadata_packages = reviewed_cargo_fixture(
        tmp_path, real_payload()["records"], missing_authors=("5.3.0",)
    )
    install(
        monkeypatch,
        FakeCargo(stdout=cargo_metadata([root_package(lock), *metadata_packages])),
    )
    assert audit_cargo_lock(lock) == 1
    assert "Cargo-resolved AUTHORS" in capsys.readouterr().out

    lock, metadata_packages = reviewed_cargo_fixture(
        tmp_path / "tampered",
        real_payload()["records"],
        authors_overrides={"5.3.0": b"tampered AUTHORS\n"},
    )
    install(
        monkeypatch,
        FakeCargo(stdout=cargo_metadata([root_package(lock), *metadata_packages])),
    )
    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "Cargo-resolved AUTHORS" in output
    assert "SHA-256 mismatch" in output


@pytest.mark.parametrize(
    "license_value",
    [
        "MIT OR GPL-3.0-only",
        "MIT AND BUSL-1.1",
        "MIT WITH GPL-3.0-only",
        "GPL-3.0-only OR MIT",
    ],
)
def test_unrecorded_restricted_combinations_still_fail_the_generic_gate(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    license_value: str,
) -> None:
    # No record file exists in the isolated per-test root, so this is exactly
    # the pre-RFC generic path: a permissive branch never approves the rest.
    lock = fixture_tree(tmp_path, [project_entry(), registry_entry("unrelated")])
    install(
        monkeypatch,
        FakeCargo(
            stdout=cargo_metadata(
                [root_package(lock), package("unrelated", license=license_value)]
            )
        ),
    )
    assert audit_cargo_lock(lock) == 1
    output = capsys.readouterr().out
    assert "RUST LICENSE PROBLEMS" in output
    assert "restricted term" in output
    assert "cargo declared-license policy: OK" not in output
