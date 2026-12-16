"""The hub registry is the one hand-written list of European gas hubs in ``src/``.

``src/eurogas_nexus/domain/ontology/markets.py`` defines every hub once: its code, aliases,
country, currency and status. A second hand-written hub list drifts from it: a hub added to
the registry is missing from the copy, an alias is not resolved, a country map lacks a hub.

This test walks every module under ``src/eurogas_nexus`` and fails on a new literal list,
tuple, set, or dict's keys or values that hold three or more European gas hub codes (or
their aliases, superseded hubs included) and nothing but registry market codes. Lists that
deliberately differ from the registry (a display subset, a publisher's own coverage, a
vocabulary of other names) are listed in :data:`ALLOWED` with the reason they differ.

Only codes written in capitals count: ``"the"`` in lower case is an English word, and a
lower-case vocabulary of words is not a hub list.
"""

from __future__ import annotations

import ast
from pathlib import Path

from eurogas_nexus.domain.ontology.markets import (
    Commodity,
    Region,
    canonical_hub,
    find_market,
)

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src" / "eurogas_nexus"
MIN_HUBS = 3
_IN_FLIGHT = "owned by in-flight work (out of scope of this change)"

#: (module path under src/eurogas_nexus, enclosing function/class/assignment) -> reason the
#: literal there deliberately differs from the registry. Every entry needs a reason.
ALLOWED: dict[tuple[str, str], str] = {
    ("db/hub_identity.py", "RENAMED"):
        "other names to registry codes, frozen as the 2026-11-26 data correction applied them",
    ("application/spreads_board.py", "MAJOR_HUBS"):
        "display subset: the majors the spreads board always shows",
    ("application/reports/sections.py", "ZONE_EIC_HUBS"):
        "REMIT EIC codes to hubs; the registry holds no EIC codes",
    ("application/surveillance.py", "NORWAY_LANDING_HUBS"):
        "the markets Norwegian pipeline gas lands into (Norway has no hub)",
    ("domain/publications/registry.py", "HUBS"):
        "the hubs the watched publishers' documents cover",
    ("domain/publications/registry.py", "WATCHED_PUBLICATIONS"):
        "each entry's hubs= is the hubs that publisher's document covers",
    ("application/contract_intake.py", "_HUBS"):
        "the spellings contract PDFs use (ZEE, VTP Austria, typographic apostrophes), "
        "wider than the registry's names and aliases",
    ("ingestion/simulated_market_prices.py", "HUB_PRICE_BASE_EUR_MWH"):
        "the simulator's seeded hubs and base prices (a demo subset)",
    ("ingestion/simulated_market_prices.py", "HUB_REGIONS"):
        "the simulator's seeded hubs and the region names its rows carry",
    ("domain/ontology/identity.py", "DELIVERY_POINT_HUBS"):
        "physical delivery points to their hub's zone; the registry holds no delivery points",
    ("domain/research/strategy_text.py", "HUB_WORDS"):
        "a vocabulary of desk words (countries, Chinese names) to hub codes",
    ("domain/risk/margin_stress.py", "DEFAULT_IM_SCAN_PCT_BY_HUB"):
        "cleared exchange CCP IM scanning percentages for major gas benchmarks (incl. JKM/HH)",
    ("domain/market/intraday_balancing.py", "TsoRegime"):
        "the three TSO intraday balancing rulebooks modelled here (THE WDO, TTF GTS, NBP OCM)",
    ("application/lng_cargo_netback.py", "_KNOWN_HUB_CODES"): _IN_FLIGHT,
}


def _european_gas_hub(text: str) -> bool:
    found = find_market(text)
    return (
        found is not None
        and found.commodity is Commodity.NATURAL_GAS
        and found.region is Region.EUROPE
    )


def _registry_code(text: str) -> bool:
    """A registry market code or alias, written in capitals as a code is."""

    return text == text.upper() and find_market(text) is not None


def _hub_list(nodes: list[ast.expr]) -> list[str] | None:
    """The hub codes ``nodes`` hold, if they make a hard-coded hub list."""

    texts = [n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    hubs = {t for t in texts if _registry_code(t) and _european_gas_hub(t)}
    if len(hubs) >= MIN_HUBS and all(_registry_code(t) for t in texts):
        return texts
    return None


class _Finder(ast.NodeVisitor):
    def __init__(self, module: str) -> None:
        self.module = module
        self.scope: list[str] = []
        self.found: list[tuple[str, str, int, list[str]]] = []

    def _within(self, name: str, node: ast.AST) -> None:
        self.scope.append(name)
        self.generic_visit(node)
        self.scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._within(node.name, node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._within(node.name, node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._within(node.name, node)

    def visit_Assign(self, node: ast.Assign) -> None:
        self._within(ast.unparse(node.targets[0]), node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._within(ast.unparse(node.target), node)

    def _check(self, node: ast.expr, nodes: list[ast.expr]) -> None:
        hubs = _hub_list(nodes)
        if hubs is not None:
            self.found.append((self.module, ".".join(self.scope) or "<module>", node.lineno, hubs))

    def visit_List(self, node: ast.List) -> None:
        self._check(node, node.elts)
        self.generic_visit(node)

    def visit_Tuple(self, node: ast.Tuple) -> None:
        self._check(node, node.elts)
        self.generic_visit(node)

    def visit_Set(self, node: ast.Set) -> None:
        self._check(node, node.elts)
        self.generic_visit(node)

    def visit_Dict(self, node: ast.Dict) -> None:
        self._check(node, [k for k in node.keys if k is not None])
        self._check(node, node.values)
        self.generic_visit(node)


def _hard_coded_hub_lists() -> list[tuple[str, str, int, list[str]]]:
    found = []
    for path in sorted(PACKAGE.rglob("*.py")):
        finder = _Finder(path.relative_to(PACKAGE).as_posix())
        finder.visit(ast.parse(path.read_text(encoding="utf-8"), str(path)))
        found += finder.found
    return found


def test_no_new_hard_coded_hub_list_in_src() -> None:
    unexplained = [
        f"  src/eurogas_nexus/{module}:{line} in {scope}: {hubs}"
        for module, scope, line, hubs in _hard_coded_hub_lists()
        if (module, scope) not in ALLOWED
    ]
    assert not unexplained, (
        "Hard-coded European gas hub list(s) found:\n" + "\n".join(unexplained) + "\n"
        "Read the hubs from the registry, src/eurogas_nexus/domain/ontology/markets.py "
        "(european_gas_hubs(), markets(...), market(code).country / .currency, "
        "canonical_hub(code)). If the list deliberately differs from the registry (a display "
        "subset, a publisher's coverage, a vocabulary of other names), say why in a comment "
        "beside it and add (module, scope) to ALLOWED in "
        "tests/contract/test_hub_registry_single_source.py with a one-line reason."
    )


def test_every_allowance_has_a_reason_and_is_still_used() -> None:
    assert all(reason.strip() for reason in ALLOWED.values()), "every ALLOWED entry needs a reason"
    present = {(module, scope) for module, scope, _, _ in _hard_coded_hub_lists()}
    stale = sorted(set(ALLOWED) - present)
    assert not stale, f"ALLOWED entries with no hub list any more, remove them: {stale}"


def test_the_scan_finds_a_hard_coded_hub_list() -> None:
    source = (
        'HUBS = ("TTF", "NBP", "THE")\n'
        'MIXED = ("TTF", "NBP", "PSV", "HH", "JKM")\n'
        'ALIASES = ["GTF", "VTP", "TRF"]\n'
        'BY_COUNTRY = {"NL": "TTF", "GB": "NBP", "DE": "THE"}\n'
        'WORDS = ("ttf", "the", "ncg")\n'  # lower-case words: not a hub list
        'TWO = ("TTF", "NBP")\n'
        'PROSE = ("TTF", "NBP", "THE", "front month")\n'
    )
    finder = _Finder("example.py")
    finder.visit(ast.parse(source))
    assert [scope for _, scope, _, _ in finder.found] == ["HUBS", "MIXED", "ALIASES", "BY_COUNTRY"]


def test_registry_resolves_the_aliases_of_the_danish_austrian_and_french_hubs() -> None:
    assert canonical_hub("GTF") == "ETF"
    assert canonical_hub("VTP") == "CEGH"
    assert canonical_hub("TRF") == "PEG"
    assert canonical_hub("gtf") == "ETF"  # any case
    assert canonical_hub("NCG") == "NCG"  # a superseded hub keeps its own code
