"""The firm's private names never appear in the repository (AGENTS.md Rule 20).

The firm's own ETRM product and its counterparties are never named in code, tests, docs or
samples; samples use invented names. A list of the names would itself name them, so this
check holds only the SHA-256 of each forbidden word (lower case) and compares it with the
hash of every word in every tracked text file. To forbid another name, add the hash of each of
its words: ``python -c "import hashlib; print(hashlib.sha256(b'word').hexdigest())"``.

Found on 2026-12-18: the firm's ETRM product named in two module docstrings here and across
the Eurogas-ETRM repository.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

#: SHA-256 of each forbidden word, lower case. Never write the word itself here.
FORBIDDEN_WORD_HASHES: frozenset[str] = frozenset(
    {
        # The firm's ETRM product (two words of its name).
        "1a795a0dd95e1b2c62d10806ca3bf1d8a57fdd7e0a63a8970ef89d2567e0735f",
        "c8a6730eac2369d5596595169b9c886ce7f54fb64e7db092a5267982dfc47880",
        # The product's short name, also written with a hyphen.
        "f4b0ba0e33bceaf650ea1b4afb6a0065aaa9f4b0609f730231d963c769dfb958",
    }
)
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9]{2,}")
#: A hyphenated compound ("X-Name") is also checked with its hyphens removed.
_COMPOUND = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)+")
_TEXT_SUFFIXES = frozenset(
    {
        ".py",
        ".ts",
        ".tsx",
        ".js",
        ".mjs",
        ".json",
        ".md",
        ".yml",
        ".yaml",
        ".toml",
        ".css",
        ".html",
        ".txt",
        ".csv",
        ".sh",
        ".ini",
        ".cfg",
        ".sql",
        ".rs",
    }
)


def _tracked_text_files() -> list[Path]:
    names = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    return [ROOT / name for name in names if Path(name).suffix in _TEXT_SUFFIXES]


def _hash(word: str) -> str:
    return hashlib.sha256(word.lower().encode()).hexdigest()


def test_no_tracked_file_names_a_private_name() -> None:
    found: list[str] = []
    for path in _tracked_text_files():
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            words = _WORD.findall(line) + [
                compound.replace("-", "") for compound in _COMPOUND.findall(line)
            ]
            if any(_hash(word) in FORBIDDEN_WORD_HASHES for word in words):
                found.append(f"{path.relative_to(ROOT)}:{number}")
    assert not found, (
        "AGENTS.md Rule 20: these lines name the firm's ETRM product or a counterparty; "
        f'use a generic term ("the firm\'s ETRM") or an invented sample name: {found}'
    )


def test_the_check_finds_a_forbidden_word_in_any_case() -> None:
    # The hashes match the lower-cased word, so the check is blind to letter case.
    assert _hash("Example") == _hash("EXAMPLE") == _hash("example")
    assert all(re.fullmatch(r"[0-9a-f]{64}", entry) for entry in FORBIDDEN_WORD_HASHES)


def test_a_hyphenated_spelling_is_caught() -> None:
    # "Ab-Cdef" is checked as "abcdef": a name split by a hyphen is still one name.
    compound = _COMPOUND.findall("see Ab-Cdef here")
    assert [word.replace("-", "") for word in compound] == ["AbCdef"]
