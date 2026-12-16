"""Machine-enforced code-health ratchets for Python and Web TypeScript (AGENTS.md Rule 2).

Prevents monolith creep and typing regressions without requiring a big-bang rewrite
(AGENTS.md Rule 4). Existing oversized files and functions are grandfathered at their
measured ceilings so they can only stay flat or shrink; newly introduced files and
functions must stay below the default thresholds.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY_SRC = ROOT / "src" / "eurogas_nexus"
WEB_SRC = ROOT / "clients" / "web" / "src"

PYTHON_FILE_LINE_LIMIT = 1500
PYTHON_FUNC_LINE_LIMIT = 300
WEB_FILE_LINE_LIMIT = 1000
WEB_EXPLICIT_ANY_CEILING = 1
WEB_TS_SUPPRESSION_CEILING = 0

#: Grandfathered Python source files above PYTHON_FILE_LINE_LIMIT (burn-down ceilings).
_PYTHON_FILE_CEILINGS: dict[str, int] = {
    "src/eurogas_nexus/api/routes/public/access.py": 1585,
    "src/eurogas_nexus/api/routes/public/optimization.py": 2026,
    "src/eurogas_nexus/api/routes/public/research.py": 1850,
    "src/eurogas_nexus/api/routes/public/research_data.py": 1678,
    "src/eurogas_nexus/api/routes/public/route_cost.py": 1722,
    "src/eurogas_nexus/application/agents/capability_handlers.py": 1580,
    "src/eurogas_nexus/application/deal_capture.py": 1539,
    "src/eurogas_nexus/application/desk_today.py": 1974,
    "src/eurogas_nexus/application/import_contracts.py": 2065,
    "src/eurogas_nexus/application/lng_cargo_economics.py": 1509,
    "src/eurogas_nexus/application/lng_disruption.py": 1754,
    "src/eurogas_nexus/application/monitoring_service.py": 1554,
    "src/eurogas_nexus/application/position_inputs.py": 1564,
    "src/eurogas_nexus/application/publication_watch.py": 1538,
    "src/eurogas_nexus/application/regas_auction.py": 2448,
    "src/eurogas_nexus/application/reports/sections.py": 1756,
    "src/eurogas_nexus/application/research/weather_demand_inputs.py": 1518,
    "src/eurogas_nexus/application/tariff_book.py": 1833,
    "src/eurogas_nexus/application/whole_book_run.py": 3883,
    "src/eurogas_nexus/core/config_contract.py": 2272,
    "src/eurogas_nexus/db/repositories/ecmwf_forecasts.py": 2320,
    "src/eurogas_nexus/db/repositories/route_cost.py": 1849,
    "src/eurogas_nexus/domain/lng/disruption.py": 3624,
    "src/eurogas_nexus/domain/research/lng_cargo_economics.py": 1726,
    "src/eurogas_nexus/domain/research/weather_demand.py": 3803,
    "src/eurogas_nexus/ingestion/gie_transport.py": 1701,
    "src/eurogas_nexus/optimization/storage_extrinsic.py": 1641,
    "src/eurogas_nexus/optimization/whole_book.py": 3204,
}

#: Grandfathered Python functions/methods above PYTHON_FUNC_LINE_LIMIT (burn-down ceilings).
_PYTHON_FUNC_CEILINGS: dict[str, int] = {
    "src/eurogas_nexus/api/routes/public/fundamentals.py::_compute_nwe_balance": 302,
    (
        "src/eurogas_nexus/application/agents/capability_handlers.py"
        "::_register_analytics_capabilities"
    ): 304,
    (
        "src/eurogas_nexus/application/agents/research_handlers.py"
        "::_register_dataset_capabilities"
    ): 370,
    "src/eurogas_nexus/application/map_book.py::build_book_relevance": 416,
    "src/eurogas_nexus/application/map_situation.py::build_map_situation": 554,
    "src/eurogas_nexus/application/position_inputs.py::ladder_inputs": 445,
    (
        "src/eurogas_nexus/application/research/weather_demand_inputs.py"
        "::project_forecast_observation_record"
    ): 381,
    (
        "src/eurogas_nexus/application/research/weather_demand_runtime.py"
        "::run_weather_demand_runtime"
    ): 343,
    "src/eurogas_nexus/application/whole_book_add_cargo.py::resolve": 456,
    "src/eurogas_nexus/application/whole_book_run.py::_compose": 947,
    "src/eurogas_nexus/db/repositories/ecmwf_forecasts.py::_validate_archive_evidence": 404,
    "src/eurogas_nexus/domain/glossary.py::baseline_glossary_terms": 326,
    "src/eurogas_nexus/domain/glossary_desk.py::desk_glossary_terms": 507,
    "src/eurogas_nexus/domain/lng/milp_optimizer.py::optimize_lng_fleet_milp": 366,
    "src/eurogas_nexus/domain/opportunities/locational.py::price": 340,
    "src/eurogas_nexus/domain/risk/curve_var.py::compute_full_curve_var": 453,
    "src/eurogas_nexus/domain/route_cost/portfolio_network.py::compose_portfolio_network": 341,
    "src/eurogas_nexus/optimization/whole_book.py::_arcs": 436,
}

#: Grandfathered Web TS/TSX files above WEB_FILE_LINE_LIMIT (burn-down ceilings).
_WEB_FILE_CEILINGS: dict[str, int] = {
    "clients/web/src/api/client.ts": 2917,
    "clients/web/src/api/types/lng.ts": 1443,
    "clients/web/src/api/types/portfolio.ts": 2009,
    "clients/web/src/app/model/tickerItems.ts": 1317,
    "clients/web/src/components/GasNetworkMap.tsx": 1560,
    "clients/web/src/components/MarketTerminal.tsx": 1261,
    "clients/web/src/components/NetworkWorkspace.tsx": 1244,
    "clients/web/src/components/SourceCenter.tsx": 1012,
    "clients/web/src/components/operations/OperationsScreen.tsx": 1654,
    "clients/web/src/components/opportunities/OpportunitiesScreen.tsx": 1296,
    "clients/web/src/components/research/CargoStudy.tsx": 1258,
    "clients/web/src/components/ui/charts/Chart.tsx": 1111,
    "clients/web/src/stores/api.ts": 2827,
}

_WEB_ANY_RE = re.compile(r"(?::\s*any\b|\bas\s+any\b|<any>)")
_WEB_TS_SUPPRESS_RE = re.compile(r"@ts-(?:ignore|expect-error|nocheck)")


def test_python_file_size_ratchet() -> None:
    """No Python source file may cross 1,500 lines or grow above its burn-down ceiling."""

    violations: list[str] = []
    seen_over: set[str] = set()
    for path in sorted(PY_SRC.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        lines = len(path.read_text(encoding="utf-8").splitlines())
        limit = _PYTHON_FILE_CEILINGS.get(rel, PYTHON_FILE_LINE_LIMIT)
        if lines > PYTHON_FILE_LINE_LIMIT:
            seen_over.add(rel)
        if lines > limit:
            violations.append(f"{rel}: {lines} lines > ceiling {limit}")

    stale = sorted(set(_PYTHON_FILE_CEILINGS) - seen_over)
    assert violations == [], (
        "Python file size ratchet violated (AGENTS.md Rule 2). Extract cohesive modules "
        "instead of growing monoliths:\n" + "\n".join(violations)
    )
    assert stale == [], (
        "Grandfathered Python files dropped below the default 1,500-line limit; remove them "
        f"from _PYTHON_FILE_CEILINGS to lock in the improvement: {stale}"
    )


def test_python_function_length_ratchet() -> None:
    """No Python function/method may cross 300 lines or grow above its burn-down ceiling."""

    violations: list[str] = []
    seen_over: set[str] = set()
    for path in sorted(PY_SRC.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        longest_by_name: dict[str, int] = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.end_lineno:
                length = node.end_lineno - node.lineno + 1
                key = f"{rel}::{node.name}"
                longest_by_name[key] = max(longest_by_name.get(key, 0), length)
        for key, length in longest_by_name.items():
            limit = _PYTHON_FUNC_CEILINGS.get(key, PYTHON_FUNC_LINE_LIMIT)
            if length > PYTHON_FUNC_LINE_LIMIT:
                seen_over.add(key)
            if length > limit:
                violations.append(f"{key}: {length} lines > ceiling {limit}")

    stale = sorted(set(_PYTHON_FUNC_CEILINGS) - seen_over)
    assert violations == [], (
        "Python function length ratchet violated (AGENTS.md Rule 2). Decompose long "
        "functions into focused helpers:\n" + "\n".join(violations)
    )
    assert stale == [], (
        "Grandfathered Python functions dropped below the default 300-line limit; remove "
        f"them from _PYTHON_FUNC_CEILINGS to lock in the improvement: {stale}"
    )


def test_web_file_size_and_typing_ratchet() -> None:
    """Web TS/TSX files respect the 1,000-line burn-down ceiling and zero-regression typing."""

    violations: list[str] = []
    seen_over: set[str] = set()
    any_count = 0
    ts_suppress_count = 0

    for path in sorted(WEB_SRC.rglob("*")):
        if path.suffix not in {".ts", ".tsx"} or not path.is_file():
            continue
        rel = path.relative_to(ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        lines = len(text.splitlines())
        limit = _WEB_FILE_CEILINGS.get(rel, WEB_FILE_LINE_LIMIT)
        if lines > WEB_FILE_LINE_LIMIT:
            seen_over.add(rel)
        if lines > limit:
            violations.append(f"{rel}: {lines} lines > ceiling {limit}")
        any_count += len(_WEB_ANY_RE.findall(text))
        ts_suppress_count += len(_WEB_TS_SUPPRESS_RE.findall(text))

    stale = sorted(set(_WEB_FILE_CEILINGS) - seen_over)
    assert violations == [], (
        "Web TypeScript file size ratchet violated (AGENTS.md Rule 2). Split oversized "
        "modules instead of growing monoliths:\n" + "\n".join(violations)
    )
    assert stale == [], (
        "Grandfathered Web files dropped below the default 1,000-line limit; remove them "
        f"from _WEB_FILE_CEILINGS to lock in the improvement: {stale}"
    )
    assert any_count <= WEB_EXPLICIT_ANY_CEILING, (
        f"Web explicit `any` count regressed: {any_count} > {WEB_EXPLICIT_ANY_CEILING}"
    )
    assert ts_suppress_count <= WEB_TS_SUPPRESSION_CEILING, (
        f"Web @ts-ignore/@ts-expect-error/@ts-nocheck count regressed: "
        f"{ts_suppress_count} > {WEB_TS_SUPPRESSION_CEILING}"
    )
