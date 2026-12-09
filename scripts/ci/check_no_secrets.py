#!/usr/bin/env python3
"""Refuse secrets in the repository (AGENTS rule 12).

Scans every tracked file (default), or only the lines added by a range of commits
(``--range BASE..HEAD``, what the pre-push hook passes for the commits being pushed). It looks
for private-key headers, well-known provider key prefixes, and high-entropy values assigned to
a name that ends in KEY, TOKEN, SECRET or PASSWORD (for a PASSWORD or PASSWD name, any literal of
eight characters or more: passwords are short and low in entropy), and credentials written into a
URL (``scheme://user:password@host``) unless the host is loopback or the password a placeholder.
A line holding a made-up fixture value carries ``secret-scan: allow``; the few files that cannot
carry a marker are in ``ALLOWED_PATHS`` with a reason, and each entry must still be needed.

Exit status: 0 when nothing is found, 1 with one line per finding otherwise.
"""

from __future__ import annotations

import argparse
import math
import re
import subprocess
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

PRIVATE_KEY = re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRIVATE KEY-----")

#: Provider key formats that are unambiguous on their own.
KNOWN_PREFIXES = {
    "AWS access key": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "GitHub token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,})\b"),
    "GitLab token": re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b"),
    "Slack token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    "Google API key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "Anthropic key": re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    "OpenAI-style key (OpenAI, DeepSeek)": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}\b"),
    "Stripe live key": re.compile(r"\b[rs]k_live_[A-Za-z0-9]{20,}\b"),
}

ASSIGNMENT = re.compile(
    r"""(?ix)
    \b([A-Z0-9_]*(?:API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|SECRET(?:_?KEY)?|TOKEN|PASSWORD|PASSWD))\b
    ["']?\s*(?::=|=|:)\s*
    (?:[A-Za-z_]+\()?          # an optional constructor, e.g. SecretStr(
    (?:["']([^"'\s]{8,})["']|([A-Za-z0-9+/_=-]{8,})(?=\s|$|[;,\]}]))
    """
)

#: Minimum length of a value that counts, by kind of name.
MIN_SECRET_LENGTH = 20
MIN_PASSWORD_LENGTH = 8
PASSWORD_NAME = re.compile(r"(?i)PASSWORD|PASSWD")

#: ``scheme://user:password@host``: a credential written into a connection string.
URL_CREDENTIALS = re.compile(
    r"\b[a-z][a-z0-9+.-]*://([^\s:/@\"'`]+):([^\s@/\"'`]+)@([^\s/:\"'`?#]+)", re.IGNORECASE
)
#: Hosts that never reach another machine's database: loopback and Docker's host alias.
LOOPBACK_HOSTS = frozenset(
    {"localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0", "host.docker.internal"}
)
#: Names reserved for documentation and tests (RFC 2606, RFC 6761): no real service answers.
RESERVED_HOST = re.compile(
    r"(?i)(?:^|\.)(?:example\.(?:com|net|org)|[a-z0-9-]+\.(?:invalid|test|example|localhost))$|"
    r"^(?:example|invalid|test)$"
)
#: Passwords that are only the word for a password.
PLACEHOLDER_PASSWORDS = frozenset(
    {"p", "pw", "pwd", "pass", "passwd", "password", "secret", "changeme", "x", "xxx"}
)

#: Values that are obviously not a secret, even when long.
PLACEHOLDER = re.compile(
    r"(?i)example|placeholder|changeme|change-me|dummy|fake|test|sample|redacted|xxxx|\*\*\*|"
    r"\$\{|\{\{|<[a-z_-]+>|your[-_]|replace[-_]?me|not[-_]a[-_]secret"
)

ENTROPY_THRESHOLD = 3.5

#: Lower-case words joined by hyphens or underscores ("ci-integration-public-api-token"): a
#: readable fixture value, not a generated key.
WORDS = re.compile(r"^[a-z]+(?:[-_.][a-z0-9]+)+$")

#: Files whose made-up values cannot carry an inline marker. Path -> reason. Each entry must
#: still hold a finding (``stale_allowed_paths``), so a cleaned file leaves the list.
ALLOWED_PATHS: dict[str, str] = {
    "scripts/ci/fixtures/release.env": "a CI-only key derived from a fixed string that protects "
    "nothing (said in the file); an env file read by compose cannot carry a trailing comment",
}

INLINE_ALLOW = "secret-scan: allow"

BINARY_SUFFIXES = frozenset(
    {".png", ".jpg", ".jpeg", ".gif", ".ico", ".icns", ".pdf", ".woff", ".woff2", ".ttf",
     ".otf", ".zip", ".gz", ".xlsx", ".docx", ".pptx", ".parquet", ".pyc", ".wasm", ".bin",
     ".webp", ".mp4", ".pbf", ".mbtiles", ".sqlite", ".db"}
)


def entropy(value: str) -> float:
    counts = {char: value.count(char) for char in set(value)}
    return -sum(n / len(value) * math.log2(n / len(value)) for n in counts.values())


def findings_in_line(line: str) -> Iterator[str]:
    if INLINE_ALLOW in line:
        return
    if PRIVATE_KEY.search(line):
        yield "private key header"
    for name, pattern in KNOWN_PREFIXES.items():
        match = pattern.search(line)
        if match and not PLACEHOLDER.search(match.group(0)):
            yield name
    for match in URL_CREDENTIALS.finditer(line):
        password, host = match.group(2), match.group(3).lower()
        if host in LOOPBACK_HOSTS or RESERVED_HOST.search(host):
            continue
        if (
            password.lower() in PLACEHOLDER_PASSWORDS
            or re.fullmatch(r"[A-Z_]+", password)  # USER:PASSWORD, written as a template
            or "{" in password  # an interpolated value, f"{password}"
            or len(password) < MIN_PASSWORD_LENGTH
            or WORDS.match(password)
            or _reference_or_placeholder(password)
        ):
            continue
        yield "credentials in a URL"
    for match in ASSIGNMENT.finditer(line):
        name, value = match.group(1), match.group(2) or match.group(3)
        if _reference_or_placeholder(value):
            continue
        if PASSWORD_NAME.search(name):
            # An unquoted password counts only in shell or env-file form (NAME=value); with
            # spaces or a colon it is code naming another variable (password: password).
            if match.group(3) and not re.search(r"[A-Za-z0-9_]=" + re.escape(value), line):
                continue
            if (
                len(value) < MIN_PASSWORD_LENGTH
                or WORDS.match(value)
                or value.lower() in PLACEHOLDER_PASSWORDS
            ):
                continue
            yield f"password literal assigned to {name}"
            continue
        if (
            len(value) < MIN_SECRET_LENGTH
            or WORDS.match(value)
            or entropy(value) < ENTROPY_THRESHOLD
        ):
            continue
        yield f"high-entropy value assigned to {name}"


def _reference_or_placeholder(value: str) -> bool:
    """A placeholder, or a reference to another variable, a path, a URL or a dotted name."""
    return bool(
        PLACEHOLDER.search(value)
        or value.startswith(("$", "%", "os.", "env.", "process.", "http", "/", "./"))
        or value.count(".") > 2
    )


def _allowed(path: str) -> bool:
    return path in ALLOWED_PATHS


def stale_allowed_paths() -> list[str]:
    """Allowlisted files that are gone or would pass without the allowlist."""
    stale: list[str] = []
    for path in ALLOWED_PATHS:
        file = ROOT / path
        if not file.is_file():
            stale.append(f"{path}: no such file")
            continue
        lines = enumerate(file.read_text(encoding="utf-8").splitlines(), start=1)
        if not scan_lines(path, lines):
            stale.append(f"{path}: the scan reports nothing here; remove it from ALLOWED_PATHS")
    return stale


def _scannable(path: str) -> bool:
    return Path(path).suffix.lower() not in BINARY_SUFFIXES and not _allowed(path)


def scan_lines(path: str, lines: Iterable[tuple[int, str]]) -> list[str]:
    out: list[str] = []
    for number, line in lines:
        for finding in findings_in_line(line):
            out.append(f"{path}:{number}: {finding}")
    return out


def scan_tracked() -> list[str]:
    paths = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
    ).stdout.decode().split("\0")
    out: list[str] = []
    for path in filter(None, paths):
        if not _scannable(path):
            continue
        file = ROOT / path
        if not file.is_file() or file.stat().st_size > 5_000_000:
            continue
        try:
            text = file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        out.extend(scan_lines(path, enumerate(text.splitlines(), start=1)))
    return out


def scan_range(revision_range: str) -> list[str]:
    diff = subprocess.run(
        ["git", "log", "-p", "--no-color", "--unified=0", "--format=", revision_range],
        cwd=ROOT, capture_output=True, check=True,
    ).stdout.decode("utf-8", errors="replace")
    out: list[str] = []
    path = ""
    number = 0
    for line in diff.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else ""
        elif line.startswith("@@"):
            match = re.search(r"\+(\d+)", line)
            number = int(match.group(1)) if match else 0
        elif line.startswith("+") and path and _scannable(path):
            out.extend(scan_lines(path, [(number, line[1:])]))
            number += 1
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--range", help="scan only the lines added by BASE..HEAD")
    args = parser.parse_args(argv)
    found = scan_range(args.range) if args.range else scan_tracked() + stale_allowed_paths()
    for line in found:
        print(line)
    if found:
        print(
            "Secrets must never be committed (AGENTS rule 12): keep keys in the environment or a "
            "secret store. A made-up fixture value's line carries "
            f"'{INLINE_ALLOW}'; only a file that cannot carry it goes in ALLOWED_PATHS.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
