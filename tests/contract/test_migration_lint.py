"""Alembic migration lint: one head, a downgrade everywhere, and guarded destruction.

1. The revisions form one linear chain with a single head (two heads mean two branches that
   were never merged, and ``alembic upgrade head`` refuses).
2. Every migration defines ``downgrade()``. A downgrade that does nothing is declared
   ``no-op``; one that cannot undo is declared ``irreversible`` and raises.
3. A migration that drops a table or column in ``upgrade()`` destroys records: it is declared
   ``irreversible`` or ``conditional`` and its downgrade raises. Destructive means ``drop_table``
   or ``drop_column``, or an ``execute(...)`` whose SQL holds DROP TABLE, DROP COLUMN, TRUNCATE
   or DELETE FROM.
4. From ``GUARD_FROM_REVISION`` on, a downgrade that drops a table or column refuses while it
   holds rows (it raises, as the 0101/0102 guards do): user records are decision evidence and
   a downgrade must not delete them silently. Older migrations are not rewritten; their
   unguarded downgrades are counted below.

A guard is a ``raise`` statement in the function itself that can run: one inside a nested
function, or in a branch that a constant condition makes dead (``if False:``, ``if 0:``, the
``else`` of ``if True:``, ``while False:``), does not count. A helper that only returns a reason
(``_refusal``) is not a guard until the function raises with it.

Reversibility declarations themselves are checked by ``test_migration_reversibility.py``.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "alembic" / "versions"
MIGRATIONS = sorted(VERSIONS.glob("*.py"))

GUARD_FROM_REVISION = "0101_regas_auction_cases"

#: Older downgrades that drop tables or columns without a guard (they predate the rule).
UNGUARDED_BEFORE_THE_RULE = 82

#: Upgrades that destroy rows although declared reversible. revision -> reason.
UPGRADE_DROP_EXCEPTIONS: dict[str, str] = {
    "0016_drop_business_ontology_terms": "the dropped table held seeded reference terms, not "
    "user records; the downgrade recreates it empty",
    "0091_hub_one_identity": "DELETE FROM removes only simulated (demo) rows under the retired "
    "GTF name, which the demo writes again on its next roll-forward; user rows are moved to the "
    "registry code, not deleted",
}

DROP = re.compile(r"\b(?:op|batch_op|batch)\.(drop_table|drop_column)\(")
DESTRUCTIVE_SQL = re.compile(
    r"(?i)\bdrop\s+table\b|\bdrop\s+column\b|\btruncate\b|\bdelete\s+from\b"
)


def _module(path: Path) -> tuple[str, ast.Module, dict[str, object]]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    values: dict[str, object] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            target, value = node.targets[0].id, node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
            target, value = node.target.id, node.value
        else:
            continue
        try:
            values[target] = ast.literal_eval(value)
        except ValueError:
            values[target] = None
    return source, tree, values


def _function(tree: ast.Module, name: str) -> ast.FunctionDef | None:
    return next(
        (node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name),
        None,
    )


def _destroys(source: str, function: ast.FunctionDef) -> bool:
    """The function drops a table or column, or executes SQL that deletes records."""

    if DROP.search(ast.get_source_segment(source, function) or ""):
        return True
    for node in ast.walk(function):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "execute"
        ):
            for inner in ast.walk(node):
                if (
                    isinstance(inner, ast.Constant)
                    and isinstance(inner.value, str)
                    and DESTRUCTIVE_SQL.search(inner.value)
                ):
                    return True
    return False


def _constant_truth(test: ast.expr) -> bool | None:
    return bool(test.value) if isinstance(test, ast.Constant) else None


def _live_statements(body: list[ast.stmt]) -> list[ast.stmt]:
    """Statements that can run: dead constant branches and nested definitions are left out."""

    live: list[ast.stmt] = []
    for node in body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            continue
        live.append(node)
        if isinstance(node, ast.If | ast.While):
            truth = _constant_truth(node.test)
            if truth is not False:
                live.extend(_live_statements(node.body))
            if truth is not True:
                live.extend(_live_statements(node.orelse))
        elif isinstance(node, ast.For | ast.AsyncFor | ast.With | ast.AsyncWith):
            live.extend(_live_statements(node.body))
            live.extend(_live_statements(getattr(node, "orelse", [])))
        elif isinstance(node, ast.Try):
            for block in (node.body, node.orelse, node.finalbody):
                live.extend(_live_statements(block))
            for handler in node.handlers:
                live.extend(_live_statements(handler.body))
        elif isinstance(node, ast.Match):
            for case in node.cases:
                live.extend(_live_statements(case.body))
    return live


def _guarded(source: str, function: ast.FunctionDef) -> bool:
    """The function itself has a ``raise`` that can run."""

    return any(isinstance(node, ast.Raise) for node in _live_statements(function.body))


def test_the_revisions_form_one_chain_with_a_single_head() -> None:
    revisions: dict[str, object] = {}
    for path in MIGRATIONS:
        _source, _tree, values = _module(path)
        assert isinstance(values.get("revision"), str), f"{path.name}: no revision id"
        revisions[values["revision"]] = values.get("down_revision")
    roots = [rev for rev, down in revisions.items() if down is None]
    assert len(roots) == 1, f"more than one base revision: {roots}"
    parents = [down for down in revisions.values() if down is not None]
    assert all(isinstance(down, str) for down in parents), "a merge revision needs review"
    missing = sorted(down for down in parents if down not in revisions)
    assert not missing, f"down_revision names a revision that does not exist: {missing}"
    heads = sorted(set(revisions) - set(parents))
    assert len(heads) == 1, (
        f"Alembic has {len(heads)} heads {heads}: two migrations name the same parent; chain "
        "the newer one after the other"
    )
    assert len(parents) == len(set(parents)), "two migrations share a parent"


def test_every_migration_has_a_downgrade_or_an_explicit_refusal() -> None:
    problems: list[str] = []
    for path in MIGRATIONS:
        source, tree, values = _module(path)
        downgrade = _function(tree, "downgrade")
        if downgrade is None:
            problems.append(f"{path.name}: no downgrade()")
            continue
        body = [
            node
            for node in downgrade.body
            if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))
        ]
        empty = all(isinstance(node, ast.Pass) for node in body)
        declared = values.get("reversibility")
        if empty and declared != "no-op":
            problems.append(f"{path.name}: downgrade() does nothing but is declared {declared}")
        if declared == "irreversible" and not _guarded(source, downgrade):
            problems.append(f"{path.name}: declared irreversible but downgrade() does not refuse")
    assert not problems, problems


def test_an_upgrade_that_drops_records_is_declared_and_refuses_to_go_back() -> None:
    problems: list[str] = []
    excepted: set[str] = set()
    for path in MIGRATIONS:
        source, tree, values = _module(path)
        upgrade = _function(tree, "upgrade")
        downgrade = _function(tree, "downgrade")
        assert upgrade is not None and downgrade is not None, path.name
        if not _destroys(source, upgrade):
            continue
        if path.stem in UPGRADE_DROP_EXCEPTIONS:
            excepted.add(path.stem)
            continue
        if values.get("reversibility") not in {"irreversible", "conditional"}:
            problems.append(f"{path.name}: drops in upgrade() but is declared reversible")
        if not _guarded(source, downgrade):
            problems.append(f"{path.name}: drops in upgrade() but downgrade() does not refuse")
    assert not problems, problems
    stale = sorted(set(UPGRADE_DROP_EXCEPTIONS) - excepted)
    assert not stale, f"UPGRADE_DROP_EXCEPTIONS entries no longer destroy anything: {stale}"


def test_a_downgrade_that_drops_user_records_refuses_while_rows_are_held() -> None:
    unguarded_old = 0
    problems: list[str] = []
    for path in MIGRATIONS:
        source, tree, _values = _module(path)
        downgrade = _function(tree, "downgrade")
        assert downgrade is not None, path.name
        if not _destroys(source, downgrade):
            continue
        if _guarded(source, downgrade):
            continue
        if path.stem < GUARD_FROM_REVISION:
            unguarded_old += 1
        else:
            problems.append(path.name)
    assert not problems, (
        "A downgrade that drops a table or column deletes the records in it: it refuses while "
        "rows are held (raise, as 0101/0102 do), so going back means restoring a backup. "
        f"Unguarded: {problems}"
    )
    assert unguarded_old == UNGUARDED_BEFORE_THE_RULE, (
        f"{unguarded_old} unguarded downgrades before {GUARD_FROM_REVISION}; old migrations are "
        "not rewritten, so the count only changes when one is removed: update it"
    )
