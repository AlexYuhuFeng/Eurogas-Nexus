"""The desk's Chinese terms hold in every Chinese string the server produces.

The terms live in ``clients/web/src/deskGlossaryZh.json`` (shared with the web client's
``tests/zhGlossary.test.ts``). Every string literal under ``src/`` that holds Chinese text,
docstrings excepted, must not contain an avoided pattern: reports, alerts, glossary entries
and reason strings reach the trader in Chinese.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GLOSSARY = ROOT / "clients" / "web" / "src" / "deskGlossaryZh.json"
CJK = re.compile("[一-鿿]")

#: Code that recognises what a user types or writes accepts the words a trader may use, the
#: avoided ones included, and never shows them. (path, avoided word) -> reason.
INPUT_RECOGNISERS: dict[tuple[str, str], str] = {
    ("src/eurogas_nexus/application/desk_ask.py", "盈亏"): "topic words a question may contain",
    ("src/eurogas_nexus/application/desk_ask.py", "货船"): "cargo topic words: a trader may type "
    "货船; the answer says 船货",
    ("src/eurogas_nexus/application/reports/catalogue.py", "气化"): "section keywords a "
    "question may contain (气化窗口)",
    ("src/eurogas_nexus/application/reports/editor.py", "PnL"): "BOOK_WORDS: catches book talk "
    "in a report for distribution",
    ("src/eurogas_nexus/application/reports/editor.py", "P&L"): "BOOK_WORDS, as above",
    ("src/eurogas_nexus/application/reports/joins.py", "气化外输"): "LNG_WORDS matched against "
    "the question",
    ("src/eurogas_nexus/application/reports/joins.py", "气化"): "LNG_WORDS, as above",
    ("src/eurogas_nexus/domain/research/strategy_text.py", "亨利港"): "HUB_WORDS: names a desk "
    "may write for Henry Hub",
    ("src/eurogas_nexus/domain/research/strategy_text.py", "亨利中心"): "HUB_WORDS, as above",
    ("src/eurogas_nexus/application/grounding.py", "撒姆"): "Chinese unit spellings read as "
    "their codes (便士/撒姆 -> p/th)",
}


def _avoided() -> list[tuple[re.Pattern[str], str]]:
    terms = json.loads(GLOSSARY.read_text(encoding="utf-8"))["terms"]
    return [(re.compile(pattern), term["zh"]) for term in terms for pattern in term["avoid"]]


def _docstrings(tree: ast.Module) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(
            node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
        ) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def _server_violations() -> list[tuple[str, str, str]]:
    avoided = _avoided()
    found: list[tuple[str, str, str]] = []
    for path in sorted((ROOT / "src").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        docstrings = _docstrings(tree)
        relative = path.relative_to(ROOT).as_posix()
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docstrings
                and CJK.search(node.value)
            ):
                continue
            for pattern, say in avoided:
                for match in pattern.finditer(node.value):
                    found.append((relative, match.group(0), f"line {node.lineno}, say {say}"))
    return found


def test_the_glossary_patterns_compile_and_catch_what_they_name() -> None:
    avoided = _avoided()
    assert len(avoided) >= 15
    hits = lambda text: [p.pattern for p, _ in avoided if p.search(text)]  # noqa: E731
    assert hits("在途货物")
    assert hits("气日 1") and not hits("燃气日 1")
    assert hits("LNG 气化外输") and not hits("LNG 再气化外输")
    assert hits("未实现盈亏") and not hits("盈亏平衡价")
    assert hits("NBP 撇姆/日") and hits("便士/撒姆") and not hits("便士/色姆")


def test_every_server_chinese_string_uses_the_desks_terms() -> None:
    violations = _server_violations()
    offenders = sorted(
        f"{path}: {word} ({where})"
        for path, word, where in violations
        if (path, word) not in INPUT_RECOGNISERS
    )
    assert not offenders, (
        "Chinese server strings use the desk's terms in clients/web/src/deskGlossaryZh.json "
        f"(船货, 再气化, 燃气日, Henry Hub in Latin): {offenders}"
    )
    stale = sorted(set(INPUT_RECOGNISERS) - {(path, word) for path, word, _ in violations})
    assert not stale, f"INPUT_RECOGNISERS entries that no longer match anything: {stale}"
