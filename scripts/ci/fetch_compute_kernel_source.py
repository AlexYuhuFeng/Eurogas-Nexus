#!/usr/bin/env python
"""Fetch, verify and unpack the pinned Eurogas Quant sdist that holds the compute kernel source.

The native compute kernel (ADR Decision 43) is built from the crate inside the released
Eurogas Quant sdist, not from a copy in this repository. The pin is
``deploy/runtime/compute-kernel-source.json`` (URL, version, SHA-256, toolchain). CI, the release
workflow and the Rust audit tooling all call this script, so each one reads the same verified
bytes the API image ships.

The archive is unpacked with its top directory stripped, so the crate is always at
``<dest>/crates/eurogas-compute`` and the toolchain pin at ``<dest>/rust-toolchain.toml``.
The script fails closed: a hash mismatch, an unsafe archive member, a missing crate file, or a
toolchain that differs from the pin is an error and leaves no unpacked tree behind.

Standard library only. Exit codes: 0 fetched and verified, 1 a verification failure.

    python scripts/ci/fetch_compute_kernel_source.py --dest build/compute-kernel-source
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import tarfile
import tempfile
import tomllib
import urllib.request
from collections.abc import Iterator
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PIN = REPO_ROOT / "deploy" / "runtime" / "compute-kernel-source.json"
DEFAULT_DEST = REPO_ROOT / "build" / "compute-kernel-source"
RELEASE_URL_PREFIX = "https://github.com/AlexYuhuFeng/Eurogas-Quant/releases/download/"
REQUIRED_CRATE_FILES = ("Cargo.toml", "Cargo.lock", "src/lib.rs")


class KernelSourceError(Exception):
    """The pinned kernel source cannot be fetched or does not verify."""


def load_pin(path: Path = DEFAULT_PIN) -> dict[str, str]:
    """Read the pin and check its shape; the URL must be an Eurogas Quant release asset."""

    try:
        pin = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise KernelSourceError(f"{path}: unreadable pin ({error})") from error
    required = (
        "package", "version", "url", "sha256", "archive_root", "crate_dir", "rust_toolchain",
    )
    for key in required:
        if not isinstance(pin.get(key), str) or not pin[key]:
            raise KernelSourceError(f"{path}: pin field {key!r} is missing")
    if re.fullmatch(r"[0-9a-f]{64}", pin["sha256"]) is None:
        raise KernelSourceError(f"{path}: sha256 must be 64 lowercase hex digits")
    if not pin["url"].startswith(RELEASE_URL_PREFIX):
        raise KernelSourceError(f"{path}: url must be an Eurogas Quant release asset")
    return pin


def load_pin_crate_dir(path: Path = DEFAULT_PIN) -> str:
    """The crate directory inside the unpacked source, relative to the unpack directory."""

    return load_pin(path)["crate_dir"]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def download(url: str, target: Path) -> None:
    """Download ``url`` (https, or a local file:// URL for tests) to ``target``."""

    try:
        with urllib.request.urlopen(url, timeout=120) as response, target.open("wb") as out:  # noqa: S310
            shutil.copyfileobj(response, out)
    except OSError as error:
        raise KernelSourceError(f"download of {url} failed: {error}") from error


def _stripped_members(archive: tarfile.TarFile, root: str) -> Iterator[tarfile.TarInfo]:
    prefix = root + "/"
    for member in archive.getmembers():
        if not (member.isreg() or member.isdir()):
            raise KernelSourceError(f"archive member {member.name!r} is not a plain file")
        name = member.name
        if name == root:
            continue
        if not name.startswith(prefix) or ".." in Path(name).parts or name.startswith("/"):
            raise KernelSourceError(f"archive member {name!r} is outside {root!r}")
        member.name = name[len(prefix) :]
        yield member


def fetch_and_extract(pin: dict[str, str], dest: Path, *, url: str | None = None) -> Path:
    """Download the pinned sdist, verify its SHA-256 and unpack it into ``dest``.

    Returns the crate directory. ``url`` replaces the pinned URL only to let a test read a local
    file; the SHA-256 is verified either way.
    """

    with tempfile.TemporaryDirectory(prefix="egn-kernel-src-") as work_name:
        work = Path(work_name)
        archive_path = work / "source.tar.gz"
        download(url or pin["url"], archive_path)
        actual = _sha256(archive_path)
        if actual != pin["sha256"]:
            raise KernelSourceError(
                "SHA-256 mismatch for the compute kernel sdist: "
                f"pinned {pin['sha256']}, got {actual}"
            )
        staged = work / "tree"
        try:
            with tarfile.open(archive_path, "r:gz") as archive:
                members = _stripped_members(archive, pin["archive_root"])
                archive.extractall(staged, members=members, filter="data")
        except tarfile.TarError as error:
            raise KernelSourceError(f"cannot unpack the compute kernel sdist: {error}") from error
        crate = staged / pin["crate_dir"]
        missing = [name for name in REQUIRED_CRATE_FILES if not (crate / name).is_file()]
        if missing or not (staged / "rust-toolchain.toml").is_file():
            raise KernelSourceError(f"the sdist lacks {missing or ['rust-toolchain.toml']}")
        channel = tomllib.loads((staged / "rust-toolchain.toml").read_text(encoding="utf-8"))
        shipped = channel.get("toolchain", {}).get("channel")
        if shipped != pin["rust_toolchain"]:
            raise KernelSourceError(
                f"the sdist pins Rust {shipped!r} but the pin file says {pin['rust_toolchain']!r}"
            )
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(staged), str(dest))
    return dest / pin["crate_dir"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--pin", type=Path, default=DEFAULT_PIN)
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    args = parser.parse_args(argv)
    try:
        pin = load_pin(args.pin)
        crate = fetch_and_extract(pin, args.dest)
    except KernelSourceError as error:
        print(f"compute kernel source: FAILED: {error}", file=sys.stderr)
        return 1
    print(
        f"compute kernel source: {pin['package']} {pin['version']} sdist verified "
        f"(sha256 {pin['sha256']})"
    )
    print(f"crate: {crate}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
