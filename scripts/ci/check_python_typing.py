"""Zero-dependency Python static typing completeness & ratchet gate (AGENTS.md Rule 2).

Enforces:
1. 100% explicit return-type annotations across all pure Eurogas Quant modules
   (``PURE_QUANT_MODULES``) and core compute/observability modules.
2. Global burn-down ceiling on unannotated functions across ``src/eurogas_nexus/``
   so return-type coverage (>=94.2%) can only rise toward 100%.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from eurogas_nexus.domain.contracts.pillar_boundary import PURE_QUANT_MODULES

ROOT = Path(__file__).resolve().parents[2]
PY_SRC = ROOT / "src" / "eurogas_nexus"

#: Additional core runtime & observability modules held to 100% return-type coverage.
STRICT_EXTRA_MODULES: tuple[str, ...] = (
    "src/eurogas_nexus/compute_kernel.py",
    "src/eurogas_nexus/core/tracing.py",
    "src/eurogas_nexus/application/quant_bulkhead.py",
    "src/eurogas_nexus/application/whole_book_cache.py",
    "src/eurogas_nexus/application/whole_book_compose.py",
)

#: Burn-down ceiling on unannotated functions across the rest of src/eurogas_nexus/.
GLOBAL_UNANNOTATED_RETURN_CEILING = 542


@dataclass(frozen=True)
class TypingReport:
    total_functions: int
    unannotated_total: int
    strict_violations: tuple[str, ...]

    @property
    def coverage_pct(self) -> float:
        if self.total_functions == 0:
            return 100.0
        return 100.0 * (self.total_functions - self.unannotated_total) / self.total_functions

    @property
    def ok(self) -> bool:
        return (
            not self.strict_violations
            and self.unannotated_total <= GLOBAL_UNANNOTATED_RETURN_CEILING
        )


def _expand_strict_files() -> list[Path]:
    files: list[Path] = []
    seen: set[Path] = set()
    for entry in (*PURE_QUANT_MODULES, *STRICT_EXTRA_MODULES):
        target = ROOT / entry
        candidates = sorted(target.rglob("*.py")) if target.is_dir() else [target]
        for path in candidates:
            if path.is_file() and path not in seen:
                seen.add(path)
                files.append(path)
    return files


def check_python_typing() -> TypingReport:
    strict_set = set(_expand_strict_files())
    total = 0
    unannotated = 0
    strict_violations: list[str] = []

    for path in sorted(PY_SRC.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                total += 1
                if node.returns is None:
                    unannotated += 1
                    if path in strict_set:
                        strict_violations.append(f"{rel}:{node.lineno}: {node.name}()")

    return TypingReport(
        total_functions=total,
        unannotated_total=unannotated,
        strict_violations=tuple(strict_violations),
    )


def main() -> int:
    report = check_python_typing()
    print(
        f"Python typing ratchet: {report.total_functions - report.unannotated_total}/"
        f"{report.total_functions} functions return-annotated ({report.coverage_pct:.2f}%), "
        f"unannotated={report.unannotated_total} (ceiling={GLOBAL_UNANNOTATED_RETURN_CEILING})"
    )
    if report.strict_violations:
        print("Missing return annotations in strict Quant/Core modules:")
        for item in report.strict_violations:
            print(f"  - {item}")
    if report.unannotated_total > GLOBAL_UNANNOTATED_RETURN_CEILING:
        print(
            f"Global unannotated function count regressed: {report.unannotated_total} > "
            f"{GLOBAL_UNANNOTATED_RETURN_CEILING}"
        )
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
