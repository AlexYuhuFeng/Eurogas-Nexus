#!/usr/bin/env python
"""Write the tables that human documents quote from code, between generated markers.

A compliance officer reads the retention schedule and an operator reads the demo's sign-in
names; both tables restate code, so they are written from it here instead of by hand:

- ``docs/compliance/RETENTION_SCHEDULE.md``: ``eurogas_nexus.application.retention.DATA_CLASSES``;
- ``docs/deployment/SELF_HOSTED_DEMO.md``: ``TESTERS``/``TESTER_SHOWS`` in
  ``scripts/demo/start_public_demo.py`` and the test accounts in ``deploy/demo/.env.example``.

Usage (from the repository root):

    python scripts/docs/generate_doc_tables.py           # rewrite the blocks in place
    python scripts/docs/generate_doc_tables.py --check   # exit 1 when a block is stale
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT / "src", ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


def _begin(name: str) -> str:
    return f"<!-- generated:{name}:begin (scripts/docs/generate_doc_tables.py; do not edit) -->"


def _end(name: str) -> str:
    return f"<!-- generated:{name}:end -->"


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _days(days: int | None) -> str:
    from eurogas_nexus.application import retention

    if days is None:
        return "none (kept)"
    if days == retention.SEVEN_YEARS_DAYS:
        return "7 years"
    return f"{days} days"


def retention_schedule() -> str:
    from eurogas_nexus.application import retention

    then = {
        retention.KEEP: "Never removed by the product",
        retention.THIN_THEN_ARCHIVE: "Each UTC day is copied in full to object storage and "
        "checked, then the database keeps the last quote of each minute (one-minute bars)",
        retention.OFFLOAD: "Moves to object storage; the receipt and the digest stay in the "
        "database and the page is read back on demand",
        retention.ARCHIVE_THEN_DELETE: "Each UTC day is copied in full to object storage and "
        "checked, then removed from the database",
    }
    rows = [
        "| Data class | What it is | Tables | Kept in the database | Then | Floor | Why |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for data_class in retention.DATA_CLASSES:
        hot = "Always" if data_class.default_hot_days is None else (
            f"{data_class.default_hot_days} days"
        )
        rows.append(
            "| "
            + " | ".join(
                [
                    f"`{data_class.name}`",
                    _cell(data_class.title),
                    ", ".join(f"`{table}`" for table in data_class.tables),
                    hot,
                    then[data_class.action],
                    _days(data_class.floor_days),
                    _cell(data_class.legal_basis),
                ]
            )
            + " |"
        )
    return "\n".join(rows)


def _demo_start():
    spec = importlib.util.spec_from_file_location(
        "start_public_demo", ROOT / "scripts" / "demo" / "start_public_demo.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def demo_testers() -> str:
    start = _demo_start()
    missing = set(start.TESTER_NAMES) ^ set(start.TESTER_SHOWS)
    if missing:
        raise SystemExit(f"TESTER_SHOWS and TESTERS name different testers: {sorted(missing)}")
    rows = ["| User name | Role | Shown as | Shows |", "|---|---|---|---|"]
    for name, display, _primary, roles, _functions, _office in start.TESTERS:
        rows.append(
            f"| `{name}` | {', '.join(sorted(roles))} | {_cell(display)} | "
            f"{_cell(start.TESTER_SHOWS[name])} |"
        )
    return "\n".join(rows)


def demo_test_accounts() -> str:
    from eurogas_nexus.application.local_accounts import parse_demo_accounts

    start = _demo_start()
    example = (ROOT / "deploy" / "demo" / ".env.example").read_text(encoding="utf-8")
    line = next(
        row for row in example.splitlines() if row.startswith("# EUROGAS_NEXUS_DEMO_TEST_ACCOUNTS=")
    )
    rows = ["| Name | Copies | Role |", "|---|---|---|"]
    for spec in parse_demo_accounts(line.split("=", 1)[1]):
        roles = ", ".join(sorted(start.TESTER_BY_NAME[spec.template][3]))
        if "ADMIN" in roles:
            roles += " (only because the entry says `:admin`)"
        rows.append(f"| `{spec.username}` | `{spec.template}` | {roles} |")
    return "\n".join(rows)


#: (document, block name, renderer)
BLOCKS: tuple[tuple[str, str, Callable[[], str]], ...] = (
    ("docs/compliance/RETENTION_SCHEDULE.md", "retention-schedule", retention_schedule),
    ("docs/deployment/SELF_HOSTED_DEMO.md", "demo-testers", demo_testers),
    ("docs/deployment/SELF_HOSTED_DEMO.md", "demo-test-accounts", demo_test_accounts),
)


def render(text: str, name: str, body: str) -> str:
    pattern = re.compile(
        re.escape(_begin(name)) + r"\n.*?\n" + re.escape(_end(name)), flags=re.DOTALL
    )
    if not pattern.search(text):
        raise SystemExit(f"the generated block {name!r} has no begin/end markers")
    return pattern.sub(lambda _m: f"{_begin(name)}\n{body}\n{_end(name)}", text, count=1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 when a block is stale")
    args = parser.parse_args(argv)
    stale: list[str] = []
    documents: dict[str, str] = {}
    for document, name, renderer in BLOCKS:
        current = documents.get(document) or (ROOT / document).read_text(encoding="utf-8")
        updated = render(current, name, renderer())
        if updated != current:
            stale.append(f"{document} ({name})")
        documents[document] = updated
    if args.check:
        if stale:
            print(
                "These tables no longer match the code they quote; run "
                "`python scripts/docs/generate_doc_tables.py`: " + ", ".join(stale)
            )
            return 1
        return 0
    for document, text in documents.items():
        (ROOT / document).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
