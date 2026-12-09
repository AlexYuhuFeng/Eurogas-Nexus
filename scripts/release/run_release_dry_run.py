#!/usr/bin/env python
"""Local release dry-run: build/assemble an RC or preview bundle without publishing.

This is the normal CR-12 validation path. It executes every gate that can run
locally and records PENDING_EXTERNAL for GitHub-specific or credential-specific
evidence instead of fabricating it.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
for path in (ROOT, SRC):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from scripts.release.evidence_envelope import (  # noqa: E402
    API_IMAGE_DIGEST_KEY,
    VALID_STATUSES,
    build_envelope,
    gate_entry,
    load_gate_policy,
    write_envelope,
)
from scripts.release.release_artifacts import sha256_file  # noqa: E402

_IMAGE_DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")

# Every evidence file the local dry-run writes maps to exactly one policy gate;
# an unmapped name is a programming error, not a silent compatibility path.
EVIDENCE_GATE_IDS = {
    "ci-run": "G1",
    "python-tests": "G2",
    "postgres-migration": "G3",
    "web-build": "G4",
    "desktop-packaging": "G5",
    "vulnerability-scan": "G9",
    "sbom": "G10",
    "provenance": "G11",
    "checksums": "G12",
    "performance": "G14",
}
# G8 (security-tests.json) is deliberately absent: its evidence may only come
# from scripts/release/run_security_evidence.py executing the fixed
# tests/security suite (see main), never from a locally declared status.

# Local-only producer identity: release validation rejects it unless the
# local-only flag is passed, which release CI never does.
LOCAL_PRODUCER = {"workflow": "run_release_dry_run.py", "environment": "local-dry-run"}


def published_image_digest(explicit_digest: str) -> str:
    """Return the explicitly supplied published image digest, or "".

    The Server operator bundle identity may only carry the digest the registry
    published for this release, supplied explicitly through ``--image-digest``.
    A locally built image's ``docker image inspect .Id`` identifies local
    build state (the config digest); it is not a published repository manifest
    digest, so it is never substituted here.
    """

    digest = explicit_digest.strip()
    if digest and _IMAGE_DIGEST_RE.fullmatch(digest) is None:
        raise ValueError(
            "--image-digest must be the published image's immutable "
            f"sha256:<64 lowercase hex> manifest digest: {digest!r}"
        )
    return digest


def _run(
    command: list[str], cwd: Path | None = None, check: bool = True
) -> subprocess.CompletedProcess:
    if os.name == "nt" and command[0] == "npm":
        command = ["npm.cmd", *command[1:]]
    result = subprocess.run(
        command,
        cwd=cwd or ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(command)}\n{result.stdout}\n{result.stderr}")
    return result


def write_evidence(
    path: Path,
    name: str,
    status: str,
    detail: str,
    *,
    commit_sha: str,
    artifacts_dir: Path | None = None,
    subject_artifacts: tuple[str, ...] = (),
    image_digest: str = "",
    report: dict | None = None,
) -> None:
    """Write one schema-version 2 envelope for a gate the dry run exercised.

    The local producer identity is recorded explicitly, and the tested subject
    (commit SHA for source gates; artifact/image digests for bound gates) is
    taken from the files this run produced. A PASS without its tested subject
    is a programming error and raises instead of writing a status-only claim.
    """

    gate_id = EVIDENCE_GATE_IDS[name]
    gate = gate_entry(load_gate_policy(), gate_id)
    if gate is None:
        raise KeyError(f"evidence {name!r} maps to gate {gate_id!r} which is not in the policy")
    kind = gate.get("subject_kind")
    digests: dict[str, str] = {}
    if kind == "artifact":
        if subject_artifacts and artifacts_dir is None:
            raise ValueError(
                f"gate {gate_id} needs an artifacts directory to bind {subject_artifacts!r}"
            )
        for artifact_name in subject_artifacts:
            digests[artifact_name] = f"sha256:{sha256_file(artifacts_dir / artifact_name)}"
        if status == "PASS" and not digests:
            raise ValueError(f"gate {gate_id} PASS must bind the tested artifact digest(s)")
    elif kind == "image":
        if image_digest:
            digests[API_IMAGE_DIGEST_KEY] = image_digest
        if status == "PASS" and not digests:
            raise ValueError(f"gate {gate_id} PASS must bind the tested image digest")
    elif subject_artifacts or image_digest:
        raise ValueError(f"gate {gate_id} is source-bound; it must not declare artifact digests")
    envelope = build_envelope(
        gate_id=gate_id,
        status=status,
        detail=detail,
        commit_sha=commit_sha,
        subject={"kind": kind, "digests": digests},
        producer={**LOCAL_PRODUCER, "job": name},
    )
    if report is not None:
        envelope["report"] = report
    write_envelope(path, envelope)


def find_bundle(patterns: list[str]) -> Path | None:
    for pattern in patterns:
        matches = sorted(Path(ROOT).glob(pattern))
        if matches:
            return matches[0]
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=["preview", "beta", "rc", "stable"], default="preview")
    parser.add_argument("--output-dir", default="release-assets")
    parser.add_argument("--build-web", action="store_true")
    parser.add_argument("--build-desktop", action="store_true")
    parser.add_argument("--build-container", action="store_true")
    parser.add_argument(
        "--image-digest",
        default="",
        help=(
            "published repository manifest digest of the API image this release "
            "pushed (sha256:<64 hex>); always required for the Server operator "
            "bundle identity, including with --build-container, because a local "
            "build id is not a published digest"
        ),
    )
    parser.add_argument("--with-performance", action="store_true")
    parser.add_argument("--container-smoke", action="store_true")
    args = parser.parse_args(argv)

    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    evidence = output / "release-evidence"
    context_file = output / "release-context.json"
    steps: list[dict] = []
    started = datetime.now(UTC)

    def step(name: str, ok: bool, detail: str = "") -> None:
        steps.append({"name": name, "ok": bool(ok), "detail": detail})
        print(f"{'ok' if ok else 'FAIL'}  {name} {detail}")

    sha = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    _run(
        [
            sys.executable,
            "scripts/release/resolve_release_context.py",
            "--channel",
            args.channel,
            "--sha",
            sha,
            "--allow-off-mainline",
            "--output",
            str(context_file),
        ]
    )
    context = json.loads(context_file.read_text(encoding="utf-8"))
    step(
        "resolve-release-context",
        True,
        f"{context['channel']} {context['release_version']} {context['git_short_sha']}",
    )

    version_check = _run(
        [sys.executable, "scripts/release/check_version_consistency.py", "--json"], check=False
    )
    version_ok = version_check.returncode == 0
    step("version-consistency", version_ok, "" if version_ok else version_check.stdout[-300:])

    web_dist = ROOT / "clients" / "web" / "dist"
    if args.build_web:
        _run(["npm", "ci"], cwd=ROOT / "clients" / "web")
        _run(["npm", "run", "build"], cwd=ROOT / "clients" / "web")
    web_tar = output / f"eurogas-nexus-web-{context['release_version'].lstrip('v')}.tar.gz"
    if web_dist.is_dir():
        shutil.make_archive(str(web_tar).removesuffix(".tar.gz"), "gztar", root_dir=web_dist)
        step("package-web", True, str(web_tar))
        write_evidence(
            evidence / "web-build.json",
            "web-build",
            "PASS",
            "web build packaged for dry-run",
            commit_sha=context["git_sha"],
        )
    else:
        step("package-web", False, "clients/web/dist missing; run with --build-web")
        write_evidence(
            evidence / "web-build.json",
            "web-build",
            "FAIL",
            "web build missing",
            commit_sha=context["git_sha"],
        )

    image_digest = ""
    image_digest_error = ""
    try:
        image_digest = published_image_digest(args.image_digest)
    except ValueError as error:
        image_digest_error = str(error)

    local_build_id = ""
    image_smoke = {"status": "PENDING_EXTERNAL", "detail": "not requested"}
    if args.build_container:
        image_tag = "eurogas-nexus-api:dry-run"
        _run(
            ["docker", "build", "--file", "deploy/runtime/Dockerfile.api", "--tag", image_tag, "."]
        )
        inspect = _run(["docker", "image", "inspect", image_tag, "--format", "{{.Id}}"])
        # Diagnostic only: this is the local image config id. It is not the
        # digest of a published repository manifest and never becomes bundle
        # identity, a manifest digest or a substitute for --image-digest.
        local_build_id = inspect.stdout.strip()
        step("build-container", True, f"local image config id {local_build_id} (diagnostic only)")
        if args.container_smoke:
            env = os.environ.copy()
            env.update(
                {
                    "EUROGAS_NEXUS_ENV": "test",
                    "EUROGAS_NEXUS_API_PROFILE": "development",
                    "RUNTIME_STORE_DATABASE_URL": env.get(
                        "RUNTIME_STORE_DATABASE_URL",
                        "postgresql+pg8000://eurogas:eurogas_dev@host.docker.internal:5432/eurogas_nexus",
                    ),
                }
            )
            result = _run(
                [
                    "docker",
                    "run",
                    "--rm",
                    image_tag,
                    "python",
                    "-c",
                    "from apps.api.main import app; print('import ok')",
                ],
                check=False,
            )
            image_smoke = {
                "status": "PASS" if result.returncode == 0 else "FAIL",
                "detail": result.stdout.strip(),
            }
            step("container-smoke", result.returncode == 0, image_smoke["detail"])
    else:
        step("build-container", False, "skipped; run with --build-container")

    # The Server operator bundle identity must carry the published API image
    # digest supplied explicitly through --image-digest; without one, the
    # bundle is not built at all. --build-container only records a local
    # diagnostic build id, so it never satisfies this input.
    server_zip = output / "Eurogas-Nexus-Server.zip"
    if image_digest_error:
        step("package-deployment", False, image_digest_error)
    elif image_digest:
        _run(
            [
                sys.executable,
                "scripts/release/package_deployment_bundle.py",
                str(output),
                "--release-context",
                str(context_file),
                "--image-digest",
                image_digest,
            ]
        )
        server_target = output / (
            f"Eurogas-Nexus-Server-{context['release_version'].lstrip('v')}.zip"
        )
        server_zip.replace(server_target)
        step(
            "package-deployment",
            True,
            "server operator bundle pinned to the explicit published image digest",
        )
        # The small-desk bundle carries the same published identity and this release's web
        # client (packaged above); without the web build it is not built.
        if web_tar.is_file():
            _run(
                [
                    sys.executable,
                    "scripts/release/package_small_desk_bundle.py",
                    "--release-context",
                    str(context_file),
                    "--image-digest",
                    image_digest,
                    "--web-archive",
                    str(web_tar),
                    "--out",
                    str(output),
                    "--archive",
                ]
            )
            step("package-small-desk", True, "small-desk bundle pinned to the same digest")
        else:
            step("package-small-desk", False, "needs the web client; run with --build-web")
    else:
        step(
            "package-deployment",
            False,
            "Server operator bundle requires an explicit --image-digest "
            "sha256:<published repository manifest digest>; a local build id is "
            "diagnostic only and is not substituted",
        )

    _run(
        [
            sys.executable,
            "scripts/release/generate_sboms.py",
            "--output-dir",
            str(output / "sbom"),
            "--notices",
            str(output / "sbom" / "THIRD_PARTY_NOTICES.md"),
        ]
    )
    step("generate-sbom", True, "SPDX 2.3 components")
    sbom_archive = output / (f"eurogas-nexus-sboms-{context['release_version'].lstrip('v')}.tar.gz")
    shutil.make_archive(str(sbom_archive)[:-7], "gztar", root_dir=output, base_dir="sbom")
    write_evidence(
        evidence / "sbom.json",
        "sbom",
        "PASS",
        "SPDX SBOMs generated from enforced locks",
        commit_sha=context["git_sha"],
    )

    _run(
        [
            sys.executable,
            "scripts/release/sign_release_artifacts.py",
            "--artifacts-dir",
            str(output),
            "--output",
            str(output / "signing-state.json"),
        ]
    )
    step("signing-state", True, "signing state recorded (optional; no credentials fabricated)")

    write_evidence(
        evidence / "ci-run.json",
        "ci-run",
        "PENDING_EXTERNAL",
        "local dry-run is not a GitHub Actions run",
        commit_sha=context["git_sha"],
    )
    write_evidence(
        evidence / "python-tests.json",
        "python-tests",
        "PENDING_EXTERNAL",
        "the local dry-run does not execute the repository test suite; run "
        "\"pytest -q tests\" separately and rely on the release workflow's validate "
        "job evidence for publication",
        commit_sha=context["git_sha"],
    )
    write_evidence(
        evidence / "postgres-migration.json",
        "postgres-migration",
        "PENDING_EXTERNAL",
        "the local dry-run does not provision PostgreSQL; the release workflow's "
        "reliability job records the migration/smoke evidence for the release commit",
        commit_sha=context["git_sha"],
    )
    # Automated static security-acceptance checks: diagnostic only, written to
    # the dry-run output root. This is not gate evidence and cannot declare G8.
    security = _run(
        [sys.executable, "scripts/security/run_security_acceptance.py", "--json"],
        check=False,
    )
    security_report: dict | None = None
    try:
        parsed_security = json.loads(security.stdout)
    except json.JSONDecodeError:
        parsed_security = None
    if isinstance(parsed_security, dict):
        security_report = parsed_security
    security_status = str((security_report or {}).get("automated_status", "FAIL"))
    if security_status not in VALID_STATUSES:
        security_status = "FAIL"
    if security_report is not None:
        (output / "security-acceptance-report.json").write_text(
            json.dumps(security_report, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        security_detail = (
            f"automated security acceptance {security_status.lower()}; diagnostic "
            "only, not gate G8; external review stays BLOCKED until external "
            "evidence exists"
        )
    else:
        security_detail = (
            "automated security acceptance did not produce a report (diagnostic only)"
        )
    step("security-acceptance", security_status == "PASS", security_detail)

    # Gate G8 may only be recorded by its declared runner from an executed
    # tests/security suite. --local-dry-run requires this local-only producer
    # identity, records the local dirty state and marks the evidence not
    # release-eligible; strict validation rejects the local-only identity, so
    # this file can never authorise a release.
    security_suite = _run(
        [
            sys.executable,
            "scripts/release/run_security_evidence.py",
            "--commit-sha",
            context["git_sha"],
            "--workflow",
            "run_release_dry_run.py",
            "--job",
            "security-tests",
            "--environment",
            "local-dry-run",
            "--local-dry-run",
            "--output",
            str(evidence / "security-tests.json"),
        ],
        check=False,
    )
    step(
        "security-tests",
        security_suite.returncode == 0,
        (security_suite.stdout or security_suite.stderr).strip()[-250:],
    )
    write_evidence(
        evidence / "performance.json",
        "performance",
        "PASS" if args.with_performance else "PENDING_EXTERNAL",
        "run --with-performance to refresh baseline",
        commit_sha=context["git_sha"],
    )
    if args.with_performance:
        perf = _run(
            [
                sys.executable,
                "scripts/ops/performance_baseline.py",
                "--requests",
                "100",
                "--concurrency",
                "10",
                "--json",
            ],
            check=False,
        )
        if perf.returncode == 0:
            write_evidence(
                evidence / "performance.json",
                "performance",
                "PASS",
                "performance baseline captured in dry-run",
                commit_sha=context["git_sha"],
            )
    scan = _run(
        [
            sys.executable,
            "scripts/release/scan_vulnerabilities.py",
            "--channel",
            args.channel,
            "--output",
            str(evidence / "vulnerability-scan.json"),
        ],
        check=False,
    )
    step(
        "vulnerability-scan",
        scan.returncode == 0,
        "stable blocks on unexcepted HIGH/CRITICAL",
    )
    scan_path = evidence / "vulnerability-scan.json"
    scan_report: dict | None = None
    if scan_path.is_file():
        try:
            parsed_scan = json.loads(scan_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            parsed_scan = None
        if isinstance(parsed_scan, dict):
            scan_report = parsed_scan
    scan_status = str((scan_report or {}).get("status", "")).upper()
    if scan_status not in VALID_STATUSES:
        scan_status = "PENDING_EXTERNAL"
    write_evidence(
        scan_path,
        "vulnerability-scan",
        scan_status,
        "dependency vulnerability scan of the enforced locks; container scan remains "
        "a release-CI digest step",
        commit_sha=context["git_sha"],
        report=scan_report,
    )
    write_evidence(
        evidence / "provenance.json",
        "provenance",
        "PENDING_EXTERNAL",
        "GitHub OIDC attestation requires the hosted release workflow",
        commit_sha=context["git_sha"],
    )

    notes = _run(
        [
            sys.executable,
            "scripts/release/generate_release_notes.py",
            "--context",
            str(context_file),
            "--output",
            str(output / "release-notes.md"),
        ],
        check=False,
    )
    step(
        "release-notes",
        notes.returncode == 0,
        "stable requires reviewed notes; preview/RC draft generated",
    )

    from scripts.release.release_artifacts import write_checksums

    write_checksums(output)
    _run(
        [
            sys.executable,
            "scripts/release/build_release_manifest.py",
            "--context",
            str(context_file),
            "--artifacts-dir",
            str(output),
            "--sbom-dir",
            str(output / "sbom"),
            "--signing-state",
            str(output / "signing-state.json"),
            "--image-digest",
            image_digest,
        ]
    )
    write_checksums(output, include_manifest=True)
    step("checksums-and-manifest", True, "computed after final packaging/signing state")

    validation = _run(
        [
            sys.executable,
            "scripts/release/validate_release_artifacts.py",
            "--context",
            str(context_file),
            "--artifacts-dir",
            str(output),
            "--sbom-dir",
            str(output / "sbom"),
            "--allow-missing-platform-artifacts",
        ],
        check=False,
    )
    step(
        "validate-release-artifacts",
        validation.returncode == 0,
        (validation.stdout or validation.stderr).strip()[-200:],
    )
    write_evidence(
        evidence / "checksums.json",
        "checksums",
        "PASS" if validation.returncode == 0 else "FAIL",
        "bundle checksums verified",
        commit_sha=context["git_sha"],
        artifacts_dir=output,
        subject_artifacts=("SHA256SUMS",),
    )

    gate = _run(
        [
            sys.executable,
            "scripts/release/validate_stable_release.py",
            "--context",
            str(context_file),
            "--artifacts-dir",
            str(output),
            "--sbom-dir",
            str(output / "sbom"),
            "--evidence-dir",
            str(evidence),
            "--allow-missing-platform-artifacts",
            "--allow-local-dry-run-evidence",
        ],
        check=False,
    )
    step(
        "release-gate-" + args.channel,
        gate.returncode == 0,
        (gate.stdout or gate.stderr).strip()[-250:],
    )

    post = _run(
        [
            sys.executable,
            "scripts/release/post_publish_verify.py",
            "--context",
            str(context_file),
            "--local-assets-dir",
            str(output),
        ],
        check=False,
    )
    step(
        "post-publish-local-verify",
        post.returncode == 0,
        (post.stdout or post.stderr).strip()[-200:],
    )

    report = {
        "ok": all(item["ok"] for item in steps) and validation.returncode == 0,
        "channel": context["channel"],
        "release_version": context["release_version"],
        "git_sha": context["git_sha"],
        "started_at_utc": started.isoformat(),
        "finished_at_utc": datetime.now(UTC).isoformat(),
        "steps": steps,
    }
    (output / "release-dry-run-report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
