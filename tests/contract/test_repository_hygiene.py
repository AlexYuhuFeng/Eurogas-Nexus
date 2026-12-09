"""Repository hygiene: no legacy agent hand-off files or text."""

import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_repository_has_no_legacy_handoff_surface() -> None:
    legacy_prefix = "CLAU" + "DE_CODE"
    forbidden_names = [
        f"{legacy_prefix}_START_HERE.md",
        f"{legacy_prefix}_DELIVERY_BRIEF.md",
        f"{legacy_prefix}_EXECUTION_PLAYBOOK.md",
        f"{legacy_prefix}_GOAL_MODE.md",
        f"{legacy_prefix}_IMPLEMENTATION_DIRECTIVES.md",
        f"{legacy_prefix}_MASTER_EXECUTION_INDEX.md",
        f"{legacy_prefix}_START_PROMPTS.md",
        "OFFLINE_" + legacy_prefix + "_GUIDE.md",
        "WORKTREE" + "_HANDOFF.md",
    ]

    # One walk that skips scratch and vendored trees. ``ROOT.rglob`` also descended into
    # ``.tmp_work``, where parallel tests create and delete directories, and failed with
    # FileNotFoundError when one vanished mid-walk (twice in the pre-push gate, 2026-12-03).
    skipped = {".git", ".tmp_work", "node_modules", "target", "dist", "__pycache__"}
    found: list[str] = []
    for _directory, subdirectories, files in os.walk(ROOT):
        subdirectories[:] = [name for name in subdirectories if name not in skipped]
        found.extend(name for name in files if name in forbidden_names)
    assert not found

    searchable = [ROOT / "README.md", ROOT / "docs", ROOT / "data"]
    matches: list[str] = []
    for target in searchable:
        if not target.exists():
            continue
        files = [target] if target.is_file() else target.rglob("*.md")
        for file_path in files:
            if "node_modules" in file_path.parts:
                continue
            content = file_path.read_text(encoding="utf-8")
            lowered = content.lower()
            if "clau" + "de code" in lowered or legacy_prefix in content:
                matches.append(str(file_path.relative_to(ROOT)))

    assert matches == []


#: AGENTS rule 1: no hand-off, entry-point, plan, status or execution-log document. A tracked
#: Markdown file whose name holds one of these words is one, unless listed below with a reason.
PROCESS_DOCUMENT_NAME = re.compile(
    r"HANDOFF|HAND_OFF|ENTRYPOINT|EXECUTION_STATE|EXECPLAN|_PLAN|STATUS|CHECKPOINT|WORKLOG|"
    r"SESSION_NOTES",
    re.IGNORECASE,
)
PROCESS_NAME_EXCEPTIONS: dict[str, str] = {
    "docs/user/DATA_STATUS_AND_PROVENANCE.md": "the user guide page 'Data, units and calculation "
    "basis': how a figure's source, data status and unit read; not a work status",
    "docs/user/DATA_STATUS_AND_PROVENANCE-CN.md": "its Chinese edition",
}

#: AGENTS.md at the root is the only instruction file for agents (rule 1).
SECOND_INSTRUCTION_FILE = re.compile(
    r"(?:^|/)(?:CLAUDE\.md|GEMINI\.md|copilot-instructions\.md|\.cursorrules|\.windsurfrules)$"
    r"|(?:^|/)\.cursor/|(?:^|/)\.github/instructions/|.+/AGENTS\.md$",
    re.IGNORECASE,
)


def _tracked_files() -> list[str]:
    return subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()


def test_no_hand_off_plan_status_or_log_document_is_tracked() -> None:
    named = {
        path
        for path in _tracked_files()
        if path.lower().endswith(".md") and PROCESS_DOCUMENT_NAME.search(Path(path).name)
    }
    unexplained = sorted(named - set(PROCESS_NAME_EXCEPTIONS))
    assert not unexplained, (
        "AGENTS rule 1: no hand-off, entry-point, plan, status or execution-log documents in the "
        "repository; work items go to GitHub issues, history is git, decisions are one line in "
        f"docs/DECISIONS.md, and a hand-off note is written outside the repository: {unexplained}"
    )
    stale = sorted(set(PROCESS_NAME_EXCEPTIONS) - named)
    assert not stale, f"PROCESS_NAME_EXCEPTIONS entries that no longer exist: {stale}"


def test_agents_md_is_the_only_instruction_file() -> None:
    tracked = _tracked_files()
    assert "AGENTS.md" in tracked
    second = sorted(path for path in tracked if SECOND_INSTRUCTION_FILE.search(path))
    assert not second, (
        f"AGENTS rule 1: AGENTS.md is the only instruction file for agents; remove {second} and "
        "put any rule a machine can check in a test"
    )
