"""Contract test enforcing 100% Quant return typing and global return-annotation ratchet."""

from __future__ import annotations

from scripts.ci.check_python_typing import (
    GLOBAL_UNANNOTATED_RETURN_CEILING,
    check_python_typing,
)


def test_python_return_annotation_completeness_and_ratchet() -> None:
    report = check_python_typing()
    assert report.strict_violations == (), (
        "Pure Quant / Core modules must maintain 100% return-type annotations:\n"
        + "\n".join(report.strict_violations)
    )
    assert report.unannotated_total <= GLOBAL_UNANNOTATED_RETURN_CEILING, (
        f"Unannotated Python functions regressed: {report.unannotated_total} > "
        f"{GLOBAL_UNANNOTATED_RETURN_CEILING} (AGENTS.md Rule 2)"
    )
