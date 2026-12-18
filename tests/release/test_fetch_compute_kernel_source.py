"""``scripts/ci/fetch_compute_kernel_source.py`` verifies and unpacks the kernel sdist.

A local archive stands in for the release download: tests never use the network.
"""

from __future__ import annotations

import hashlib
import io
import json
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
import fetch_compute_kernel_source as fetch  # noqa: E402

ROOT_DIR = "eurogas_quant-9.9.9"
CRATE = "crates/eurogas-compute"


def _sdist(path: Path, *, toolchain: str = "1.94.0", extra: list[tarfile.TarInfo] | None = None,
           omit: str | None = None) -> str:
    files = {
        f"{ROOT_DIR}/rust-toolchain.toml": f'[toolchain]\nchannel = "{toolchain}"\n',
        f"{ROOT_DIR}/{CRATE}/Cargo.toml": '[package]\nname = "eurogas-compute"\n',
        f"{ROOT_DIR}/{CRATE}/Cargo.lock": "version = 4\n",
        f"{ROOT_DIR}/{CRATE}/src/lib.rs": "// kernel\n",
    }
    with tarfile.open(path, "w:gz") as archive:
        for name, content in files.items():
            if omit and name.endswith(omit):
                continue
            data = content.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        for info in extra or []:
            archive.addfile(info)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _pin(sha: str) -> dict[str, str]:
    return {
        "package": "eurogas-quant", "version": "9.9.9", "url": "unused", "sha256": sha,
        "archive_root": ROOT_DIR, "crate_dir": CRATE, "rust_toolchain": "1.94.0",
    }


def test_a_verified_archive_is_unpacked_with_its_top_directory_stripped(tmp_path: Path) -> None:
    archive = tmp_path / "a.tar.gz"
    sha = _sdist(archive)
    crate = fetch.fetch_and_extract(_pin(sha), tmp_path / "out", url=archive.as_uri())
    assert crate == tmp_path / "out" / CRATE
    assert (crate / "Cargo.lock").is_file() and (crate / "src" / "lib.rs").is_file()
    assert (tmp_path / "out" / "rust-toolchain.toml").is_file()


def test_a_checksum_mismatch_fails_and_leaves_nothing_behind(tmp_path: Path) -> None:
    archive = tmp_path / "a.tar.gz"
    _sdist(archive)
    with pytest.raises(fetch.KernelSourceError, match="SHA-256 mismatch"):
        fetch.fetch_and_extract(_pin("0" * 64), tmp_path / "out", url=archive.as_uri())
    assert not (tmp_path / "out").exists()


def test_a_toolchain_that_differs_from_the_pin_fails(tmp_path: Path) -> None:
    archive = tmp_path / "a.tar.gz"
    sha = _sdist(archive, toolchain="1.95.0")
    with pytest.raises(fetch.KernelSourceError, match="pins Rust"):
        fetch.fetch_and_extract(_pin(sha), tmp_path / "out", url=archive.as_uri())


def test_a_missing_crate_file_fails(tmp_path: Path) -> None:
    archive = tmp_path / "a.tar.gz"
    sha = _sdist(archive, omit="Cargo.lock")
    with pytest.raises(fetch.KernelSourceError, match="lacks"):
        fetch.fetch_and_extract(_pin(sha), tmp_path / "out", url=archive.as_uri())


@pytest.mark.parametrize("name", ["../escape.txt", "/abs.txt", "other_root/x"])
def test_members_outside_the_archive_root_are_refused(tmp_path: Path, name: str) -> None:
    archive = tmp_path / "a.tar.gz"
    info = tarfile.TarInfo(name)
    sha = _sdist(archive, extra=[info])
    with pytest.raises(fetch.KernelSourceError, match="outside"):
        fetch.fetch_and_extract(_pin(sha), tmp_path / "out", url=archive.as_uri())
    assert not (tmp_path / "escape.txt").exists()


def test_links_are_refused(tmp_path: Path) -> None:
    archive = tmp_path / "a.tar.gz"
    link = tarfile.TarInfo(f"{ROOT_DIR}/link")
    link.type = tarfile.SYMTYPE
    link.linkname = "/etc/passwd"
    sha = _sdist(archive, extra=[link])
    with pytest.raises(fetch.KernelSourceError, match="not a plain file"):
        fetch.fetch_and_extract(_pin(sha), tmp_path / "out", url=archive.as_uri())


def test_the_committed_pin_loads_and_a_foreign_url_is_refused(tmp_path: Path) -> None:
    pin = fetch.load_pin()
    assert pin["url"].startswith(fetch.RELEASE_URL_PREFIX)
    foreign = tmp_path / "pin.json"
    foreign.write_text(json.dumps({**pin, "url": "https://example.invalid/x.tar.gz"}), "utf-8")
    with pytest.raises(fetch.KernelSourceError, match="release asset"):
        fetch.load_pin(foreign)
    assert fetch.main(["--pin", str(foreign), "--dest", str(tmp_path / "o")]) == 1
