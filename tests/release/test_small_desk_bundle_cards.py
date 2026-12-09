"""The small-desk bundle refuses to build without one of its cards.

The install guide, helpdesk card and fallback cards are what an operator at a desk without IT
reads; a bundle that silently left one out shipped without it.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "release" / "package_small_desk_bundle.py"

_spec = importlib.util.spec_from_file_location("package_small_desk_bundle", SCRIPT)
assert _spec and _spec.loader
bundle = importlib.util.module_from_spec(_spec)
sys.modules["package_small_desk_bundle"] = bundle
_spec.loader.exec_module(bundle)


def _web_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html>", encoding="utf-8")
    return dist


def test_every_card_is_in_the_bundle(tmp_path: Path) -> None:
    target = bundle.build(
        version="0.0.0-test", api_image="ghcr.io/example/api@sha256:" + "a" * 64,
        out=tmp_path / "out", web_dist=_web_dist(tmp_path),
    )
    shipped = {path.name for path in (target / "docs").iterdir()}
    assert shipped == {Path(doc).name for doc in bundle.DOCS}


#: Built so the dead-reference check does not read it as a real document path.
MISSING_CARD = "docs/operations/" + "NO_SUCH_CARD.md"


def test_a_missing_card_fails_the_build(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(bundle, "DOCS", (*bundle.DOCS, MISSING_CARD))
    with pytest.raises(SystemExit) as refused:
        bundle.build(
            version="0.0.0-test", api_image="ghcr.io/example/api@sha256:" + "a" * 64,
            out=tmp_path / "out", web_dist=_web_dist(tmp_path),
        )
    assert MISSING_CARD in str(refused.value)
    assert not (tmp_path / "out").exists() or not any((tmp_path / "out").iterdir())
