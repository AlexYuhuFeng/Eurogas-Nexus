"""The compute kernel the image ships is built from one pinned Eurogas Quant sdist.

The crate lives in the released Eurogas Quant sdist (ADR Decision 43), not in this repository.
``deploy/runtime/compute-kernel-source.json`` is the one pin (URL, version, SHA-256, Rust
toolchain). The API image, the ``rust-compute-kernel`` CI job and the Rust licence, advisory and
SBOM checks all read it, so the library in the image can never come from a different release than
the Python bridge (``eurogas_quant.compute_kernel``) that loads it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PIN_PATH = ROOT / "deploy" / "runtime" / "compute-kernel-source.json"
DOCKERFILE = ROOT / "deploy" / "runtime" / "Dockerfile.api"
RELEASE_PREFIX = "https://github.com/AlexYuhuFeng/Eurogas-Quant/releases/download/"
WHEEL_REQUIREMENT = re.compile(
    r"eurogas-quant @ (?P<url>https://\S+/releases/download/v(?P<tag>[^/]+)/"
    r"eurogas_quant-(?P<version>[^-]+)-py3-none-any\.whl)"
)


def _pin() -> dict[str, str]:
    return json.loads(PIN_PATH.read_text(encoding="utf-8"))


def _wheel_pins() -> dict[str, re.Match[str]]:
    files = ("pyproject.toml", "requirements.lock", "requirements-runtime.lock")
    pins = {}
    for name in files:
        match = WHEEL_REQUIREMENT.search((ROOT / name).read_text(encoding="utf-8"))
        assert match, f"{name} no longer pins the eurogas-quant release wheel by URL"
        pins[name] = match
    return pins


def test_the_pin_is_an_eurogas_quant_release_sdist_with_a_sha256() -> None:
    pin = _pin()
    assert pin["package"] == "eurogas-quant"
    assert pin["url"] == (
        f"{RELEASE_PREFIX}v{pin['version']}/eurogas_quant-{pin['version']}.tar.gz"
    )
    assert re.fullmatch(r"[0-9a-f]{64}", pin["sha256"])
    assert pin["archive_root"] == f"eurogas_quant-{pin['version']}"
    assert pin["crate_dir"] == "crates/eurogas-compute"


def test_the_kernel_source_version_equals_the_python_bridge_version_everywhere() -> None:
    version = _pin()["version"]
    for name, match in _wheel_pins().items():
        assert match["version"] == version, (
            f"{name} pins eurogas-quant {match['version']} but the compute kernel source pin is "
            f"{version}: the image's kernel must come from the release the Python bridge does"
        )
        assert match["tag"] == version, name
        assert match["url"].startswith(RELEASE_PREFIX), name


def test_the_dockerfile_kernel_stage_fetches_exactly_the_pinned_sdist_checksummed() -> None:
    pin = _pin()
    text = DOCKERFILE.read_text(encoding="utf-8")
    add = re.search(
        r"^ADD --checksum=sha256:([0-9a-f]{64}) (\S+) /build/quant\.tar\.gz$", text, re.M
    )
    assert add, "the kernel stage must ADD the sdist with --checksum=sha256:<digest>"
    assert (add[1], add[2]) == (pin["sha256"], pin["url"])
    channel = pin["rust_toolchain"]
    assert f"FROM rust:{channel}-alpine@sha256:" in text
    assert f"""grep -q 'channel = "{channel}"' /build/quant/rust-toolchain.toml""" in text, (
        "the image must refuse a sdist whose own rust-toolchain.toml differs from the pin"
    )


def test_the_nexus_copy_of_the_crate_is_gone() -> None:
    assert not (ROOT / "crates" / "eurogas-compute").exists()
    assert not (ROOT / "rust-toolchain.toml").exists()
