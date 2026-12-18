"""Every name read through the whole-book facades resolves.

``eurogas_quant/optimization/whole_book.py`` and ``application/whole_book_run.py`` are the
facades of the whole-book engine and run, which are split across sibling modules.
Each facade imports what it uses and re-exports only what its callers read through it, so a
move that drops a name a caller still reads must fail here, not at run time in a lazily
imported code path.
Checked: every ``from ... import`` of a facade (absolute or relative, at any depth, lazy
imports inside functions included) and every ``alias.name`` read on a module alias of one.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FACADES = (
    "eurogas_quant.optimization.whole_book",
    "eurogas_nexus.application.whole_book_run",
)
SCANNED = ("src", "tests", "scripts", "apps")


def _package(path: Path) -> str | None:
    relative = path.relative_to(ROOT)
    if relative.parts[0] != "src":
        return None
    return ".".join(relative.with_suffix("").parts[1:-1])


def _absolute(node: ast.ImportFrom, package: str | None) -> str | None:
    if not node.level:
        return node.module
    if package is None:
        return None
    base = package.split(".")[: len(package.split(".")) - node.level + 1]
    return ".".join([*base, *([node.module] if node.module else [])])


def test_every_name_read_through_a_facade_resolves() -> None:
    modules = {name: importlib.import_module(name) for name in FACADES}
    unresolved: list[str] = []
    for top in SCANNED:
        for path in sorted((ROOT / top).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            package = _package(path)
            aliases: dict[str, str] = {}
            for node in ast.walk(tree):
                if not isinstance(node, ast.ImportFrom):
                    continue
                source = _absolute(node, package)
                for alias in node.names:
                    if source in modules and not hasattr(modules[source], alias.name):
                        unresolved.append(f"{path.relative_to(ROOT)}: {source}.{alias.name}")
                    full = f"{source}.{alias.name}"
                    if full in modules:
                        aliases[alias.asname or alias.name] = full
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id in aliases
                    and isinstance(node.ctx, ast.Load)
                    and not hasattr(modules[aliases[node.value.id]], node.attr)
                ):
                    unresolved.append(
                        f"{path.relative_to(ROOT)}: {aliases[node.value.id]}.{node.attr}"
                    )
    assert not unresolved, (
        "a whole-book facade no longer provides a name its callers read; import it from the "
        "module that defines it, or re-export it on the facade:\n" + "\n".join(unresolved)
    )
