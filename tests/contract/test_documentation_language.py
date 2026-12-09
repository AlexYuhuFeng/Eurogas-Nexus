"""Documentation language: canonical documents are English; Chinese companions are named -CN.md."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CJK = re.compile(r"[一-鿿]")

#: Dated records keep their original language (with an English abstract on top).
RECORDS = re.compile(r"^docs/release/acceptance/")
#: Terminology tables whose English/Chinese pairs are the content.
TERMINOLOGY_TABLES: set[str] = set()
#: Above this share of CJK characters a canonical file is "mainly Chinese".
THRESHOLD = 0.02


def _markdown_files() -> list[str]:
    output = subprocess.run(
        ["git", "ls-files", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    return [line for line in output.splitlines() if line]


def _cjk_share(path: str) -> float:
    text = (ROOT / path).read_text(encoding="utf-8")
    return len(CJK.findall(text)) / max(1, len(text))


def test_every_chinese_companion_has_an_english_source():
    orphans = []
    for path in _markdown_files():
        if not path.endswith("-CN.md"):
            continue
        base = path[: -len("-CN.md")]
        if not ((ROOT / f"{base}.md").exists() or (ROOT / f"{base}-EN.md").exists()):
            orphans.append(path)
    assert orphans == []


def test_canonical_documents_are_in_english():
    offenders = sorted(
        path
        for path in _markdown_files()
        if not path.endswith("-CN.md")
        and not path.endswith("README-CN.md")
        and not RECORDS.match(path)
        and path not in TERMINOLOGY_TABLES
        and _cjk_share(path) > THRESHOLD
    )
    assert offenders == [], f"write these in English with a -CN companion: {offenders}"


def test_records_carry_an_english_abstract():
    for path in _markdown_files():
        if RECORDS.match(path) and _cjk_share(path) > THRESHOLD:
            head = (ROOT / path).read_text(encoding="utf-8")[:1500]
            assert "English abstract" in head, path


#: GBK-decoded UTF-8 shows up as these characters; none of them occurs in our Chinese text.
MOJIBAKE_MARKERS = ("涓", "鍐", "鏁", "鐢", "鏃", "绠", "璺", "銆")


def test_chinese_documents_are_readable_not_mojibake():
    """A Chinese document saved through the wrong code page is unreadable to its reader."""
    offenders = []
    for path in _markdown_files():
        if _cjk_share(path) <= THRESHOLD:
            continue
        text = (ROOT / path).read_text(encoding="utf-8")
        if (
            "\ufffd" in text
            or any("\ue000" <= char <= "\uf8ff" for char in text)
            or any(marker in text for marker in MOJIBAKE_MARKERS)
        ):
            offenders.append(path)
    assert offenders == [], f"re-save these as UTF-8 (mojibake characters found): {offenders}"
