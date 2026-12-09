"""The implementer launchers refuse a second agent on one working tree and cannot push.

AGENTS rules 13 and 14. The shell test starts each launcher with a stub ``claude`` (no real
agent runs): a second start must refuse, ``git push`` inside the child must fail, and the deny
rules must be on the child's command line. The child must also have none of the caller's
credentials (HOME, ~/.git-credentials, ~/.ssh, SSH agent), so a push fails even with the push
rewrite undone.

The launchers lock the tree with ``flock`` (util-linux), which macOS does not ship; there the test
is skipped and says so, and the launchers themselves refuse to start.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(
    shutil.which("flock") is None,
    reason="flock (util-linux) is not installed here (macOS); the implementer launchers need it "
    "to lock the working tree and run on Linux only",
)
def test_implementer_launchers_lock_the_tree_and_cannot_push() -> None:
    result = subprocess.run(
        ["bash", str(ROOT / "scripts" / "dev" / "test_implementer_guard.sh")],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ok: deepseek_implementer.sh" in result.stdout
    assert "ok: claude_implementer.sh" in result.stdout
