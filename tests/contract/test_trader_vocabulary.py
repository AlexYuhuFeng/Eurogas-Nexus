"""Trader vocabulary in server-produced text (twin of clients/web/tests/traderVocabulary.test.ts).

A netback or target-margin price is a reference for the desk, never a limit or a trade
recommendation. Server text that reaches a user (glossary terms, report and export labels,
reason strings) is every non-docstring string literal under ``src/``: docstrings are for
developers and are not scanned.

The second check is structural (audit EN-06): a figure named ``net_mwh`` in a payload is a net
per hub and delivery month, or it carries the legs it nets or the gross beside it, so no total
reads as "Net" across hubs and months with nothing to show what it netted.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

BANNED_EN = re.compile(
    r"\bmax(?:imum)?\.?\s+(?:[A-Z]{2,4}\s+)?bids?\b|\bbid\s+at\s+most\b|\bbid\s+up\s+to\b"
    r"|\brecommended\s+(?:bids?|trades?|hedges?)\b",
    re.IGNORECASE,
)
#: 交易台 is the desk: 建议交易台… ("the desk should…") is not a recommended trade.
BANNED_ZH = re.compile(
    "最高出价|出价上限|出价不超过|最多出价|建议出价|推荐出价|建议交易(?!台)|推荐交易(?!台)"
    "|建议对冲|推荐对冲|建议套保|推荐套保"
)

#: Keys that say what a ``net_mwh`` nets, or where it applies.
NET_COMPANIONS = (
    frozenset({"hub", "month"}),
    frozenset({"physical_mwh", "financial_mwh"}),
    frozenset({"buy_mwh", "sell_mwh"}),
    frozenset({"long_mwh", "short_mwh"}),
    frozenset({"gross_mwh"}),
)


def _python_sources() -> Iterator[tuple[Path, ast.Module]]:
    for path in sorted(SRC.rglob("*.py")):
        yield path, ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _docstring_nodes(tree: ast.Module) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(
            node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
        ) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def violations(text: str) -> list[str]:
    return [match.group(0) for pattern in (BANNED_EN, BANNED_ZH) if (match := pattern.search(text))]


def test_the_banned_phrases_are_recognised() -> None:
    assert violations("Maximum DES bid") == ["Maximum DES bid"]
    assert violations("recommended hedges below") == ["recommended hedges"]
    assert violations("DES 最高出价") == ["最高出价"]
    assert violations("Price at target margin") == []
    assert violations("max_bid_quoted") == []
    assert violations("建议交易：买入 20 MW") == ["建议交易"]
    assert violations("推荐交易 TTF 一月") == ["推荐交易"]
    assert violations("建议交易台复核该价位") == []
    assert violations("推荐交易台使用目标利润价位") == []


def test_no_server_text_calls_a_reference_price_a_limit_or_a_recommendation() -> None:
    offenders: list[str] = []
    for path, tree in _python_sources():
        docstrings = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docstrings
                and (found := violations(node.value))
            ):
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: {found}")
    assert not offenders, (
        "A target-margin or netback price is a reference for the desk, never a limit or a "
        "trade recommendation: say 'price at target margin', not 'maximum bid'. "
        f"{offenders}"
    )


def test_a_net_position_figure_says_what_it_nets() -> None:
    offenders: list[str] = []
    for path, tree in _python_sources():
        for node in ast.walk(tree):
            if not isinstance(node, ast.Dict):
                continue
            keys = {
                key.value
                for key in node.keys
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            }
            if "net_mwh" in keys and not any(group <= keys for group in NET_COMPANIONS):
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: {sorted(keys)}")
    assert not offenders, (
        "Audit EN-06: a 'net_mwh' figure is per hub and delivery month, or carries the legs it "
        "nets (physical/financial, buy/sell) or the gross beside it; a net across hubs and "
        f"months is not a position. {offenders}"
    )
