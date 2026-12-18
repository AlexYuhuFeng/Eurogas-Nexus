"""The API image ships the native compute kernel and refuses to build without it.

Owner decision, 2026-12-17.

The kernel (ADR Decision 43; its source is the pinned Eurogas Quant sdist, see
``deploy/runtime/compute-kernel-source.json``) runs the hot numerical loops; without it the same
code falls back to NumPy, silently and 2-3 times slower. ``deploy/runtime/Dockerfile.api``
builds it in a ``kernel`` stage from the checksum-verified sdist, copies it into
the runtime stage, points ``EUROGAS_COMPUTE_LIB`` at it and fails the build unless the package
loads it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = ROOT / "deploy" / "runtime" / "Dockerfile.api"
LIBRARY = "/usr/local/lib/eurogas-nexus/libeurogas_compute.so"


def _stages() -> list[str]:
    return re.split(r"\n(?=FROM )", DOCKERFILE.read_text(encoding="utf-8"))


def test_the_kernel_stage_uses_the_pinned_toolchain_and_builds_offline_from_the_lock() -> None:
    pin = json.loads(
        (ROOT / "deploy" / "runtime" / "compute-kernel-source.json").read_text(encoding="utf-8")
    )
    channel = pin["rust_toolchain"]
    (stage,) = [s for s in _stages() if re.search(r"^FROM \S+ AS kernel$", s, re.M)]
    assert re.search(
        rf"^FROM rust:{re.escape(channel)}-alpine@sha256:[0-9a-f]{{64}} AS kernel$", stage, re.M
    )
    assert "cargo build --release --locked --offline" in stage
    assert "-C target-feature=-crt-static" in stage


def test_the_kernel_stage_builds_the_checksum_verified_pinned_sdist() -> None:
    pin = json.loads(
        (ROOT / "deploy" / "runtime" / "compute-kernel-source.json").read_text(encoding="utf-8")
    )
    (stage,) = [s for s in _stages() if re.search(r"^FROM \S+ AS kernel$", s, re.M)]
    # BuildKit refuses the build unless the download has exactly the pinned SHA-256.
    assert f"ADD --checksum=sha256:{pin['sha256']} {pin['url']} /build/quant.tar.gz" in stage
    assert "COPY crates" not in stage, "the kernel is built from the sdist, not a repository copy"
    # Built in the unpacked crate directory, then shipped from there.
    assert "WORKDIR /build/quant/crates/eurogas-compute" in stage
    assert stage.index("ADD --checksum") < stage.index("tar -xzf") < stage.index("cargo build")


def test_the_runtime_stage_ships_the_kernel_and_fails_the_build_without_it() -> None:
    runtime = _stages()[-1]
    built = "/build/quant/crates/eurogas-compute/target/release/libeurogas_compute.so"
    assert f"COPY --from=kernel {built} {LIBRARY}" in runtime
    assert f"ENV EUROGAS_COMPUTE_LIB={LIBRARY}" in runtime
    assert "apk add --no-cache libgcc" in runtime
    check = "assert b == 'rust_cdylib', b"
    assert check in runtime
    # Copied, pointed at and checked before the image switches to its runtime user.
    assert runtime.index(LIBRARY) < runtime.index(check) < runtime.index("USER eurogas")
