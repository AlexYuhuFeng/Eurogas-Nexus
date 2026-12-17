"""The pre-push checks never act on the pushing repository through git's hook environment.

Git exports repository-local variables (``GIT_DIR``, ``GIT_INDEX_FILE``, ...) to the hooks it
runs. Pushed from a linked worktree, ``GIT_DIR`` names ``.git/worktrees/<name>``, and a test's
scratch ``git init`` in ``tmp_path`` then rewrote the repository's shared config as bare (twice,
the second time through ``tests/contract/test_dead_references.py``). The hook clears them, and so
does ``tests/conftest.py`` for any other way the suite is started.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from tests.conftest import GIT_LOCAL_ENV_VARS

ROOT = Path(__file__).resolve().parents[2]


def _git_local_env_vars() -> set[str]:
    out = subprocess.run(
        ["git", "rev-parse", "--local-env-vars"], capture_output=True, text=True, check=True
    )
    return set(out.stdout.split())


def test_the_suite_clears_every_variable_git_calls_repository_local() -> None:
    missing = _git_local_env_vars() - set(GIT_LOCAL_ENV_VARS)
    assert not missing, f"tests/conftest.py GIT_LOCAL_ENV_VARS lacks {sorted(missing)}"
    assert not [name for name in GIT_LOCAL_ENV_VARS if name in os.environ]


def test_the_pre_push_hook_clears_them_before_any_check_runs() -> None:
    script = (ROOT / "scripts" / "ci" / "pre_push_check.sh").read_text(encoding="utf-8")
    clear = 'for name in $(git rev-parse --local-env-vars); do unset "$name"; done'
    assert clear in script
    assert script.index(clear) < script.index("python scripts/ci/check_no_secrets.py")


def test_a_scratch_init_under_a_worktree_git_dir_is_what_the_clearing_prevents(
    tmp_path: Path,
) -> None:
    """The failure itself, on a scratch repository: why the variables must not reach a test."""

    git = ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t"]
    main = tmp_path / "main"
    subprocess.run(["git", "init", "-q", str(main)], check=True)
    subprocess.run([*git, "-C", str(main), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    subprocess.run(
        ["git", "-C", str(main), "worktree", "add", "-q", str(tmp_path / "wt"), "-b", "t"],
        check=True,
    )
    worktree_git_dir = subprocess.run(
        ["git", "-C", str(tmp_path / "wt"), "rev-parse", "--absolute-git-dir"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    scratch = tmp_path / "scratch"
    scratch.mkdir()

    def bare() -> str:
        return subprocess.run(
            ["git", "config", "--file", str(main / ".git" / "config"), "core.bare"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    subprocess.run(["git", "init", "-q"], cwd=scratch, check=True)
    assert bare() == "false"
    subprocess.run(
        ["git", "init", "-q"],
        cwd=scratch,
        check=True,
        env={**os.environ, "GIT_DIR": worktree_git_dir},
    )
    assert bare() == "true"
