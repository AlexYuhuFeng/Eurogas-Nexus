"""The runtime image carries no package installer (security hardening, 2026-12-18).

A running server installs nothing, so ``pip``, ``setuptools`` and ``wheel`` leave the API image
with their last use; ``pip``'s vendored packages were the image scanner's only findings in the
Python tree. Nothing after that step may need them, and nothing may bring them back.
"""

from __future__ import annotations

import re
from pathlib import Path

DOCKERFILE = Path(__file__).resolve().parents[2] / "deploy" / "runtime" / "Dockerfile.api"


def _runtime_stage() -> str:
    return re.split(r"\n(?=FROM )", DOCKERFILE.read_text(encoding="utf-8"))[-1]


def test_the_runtime_stage_uninstalls_the_installers_at_their_last_use() -> None:
    runtime = _runtime_stage()
    command = "python -m pip uninstall --yes setuptools wheel pip"
    # The uninstall is the last pip command, and no later step installs or bootstraps one.
    later = runtime[runtime.index(command) + len(command) :]
    assert "pip " not in later.replace("PIP_CERT", "")
    assert "ensurepip" not in runtime
    assert "get-pip" not in runtime
