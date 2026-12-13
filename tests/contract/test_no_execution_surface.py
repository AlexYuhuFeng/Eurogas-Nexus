"""No execution surface (AGENTS rule 8).

The product never submits an order, executes a trade, sends a nomination or settles anything:
a trader confirms every order in the firm's own execution tool. These checks fail when an API
write route, an outbound URL or a dependency looks like it could do one of those things.

What is checkable and what is not: the API surface (every write route in every route profile,
with the deferred capabilities on and off) and the literal URLs and libraries the code ships are
checked. A request built from an operator-configured URL is not checkable statically; the
connectors that take one are read-only market-data shells (``ingestion/connectors``).
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from eurogas_nexus.api.app import create_app
from eurogas_nexus.api.route_profiles import ApiProfileName
from eurogas_nexus.api.route_registration import DEFERRED_CAPABILITIES_ENV
from eurogas_nexus.core.config import Settings

ROOT = Path(__file__).resolve().parents[2]

WRITE_METHODS = frozenset({"post", "put", "patch", "delete"})

#: Words in a write route's path or operationId that suggest the product acts in the market.
#: "trade", "trading" and "place" are not here: deal capture records a trade the desk already
#: did, and would be flagged for nothing. Sending, transmitting and naming a venue are.
EXECUTION_WORDS = frozenset(
    {
        "order",
        "orders",
        "execute",
        "executes",
        "execution",
        "executions",
        "nominate",
        "nomination",
        "nominations",
        "settle",
        "settles",
        "settlement",
        "settlements",
        "autotrade",
        "autotrading",
        "submit",
        "submission",
        "send",
        "sends",
        "transmit",
        "transmission",
        "venue",
        "venues",
    }
)

#: Reviewed exceptions: (method, path) -> why it is not an execution surface. Rule 8 allows the
#: product to pre-fill an order in the firm's own execution tool, where a trader confirms it;
#: when that pre-fill route exists it is added here with its reason, and nothing that sends an
#: order by itself ever is.
ALLOWED_WRITE_ROUTES: dict[tuple[str, str], str] = {
    (
        "POST",
        "/api/optimization/nomination-window",
    ): "Calculates a suggested nomination window for the desk to review; it sends nothing to a "
    "TSO or scheduling agent.",
    (
        "POST",
        "/api/functional-runs",
    ): "'submit' is a calculation run being queued in the product (operationId submit_run), "
    "not an order.",
    (
        "POST",
        "/api/desk/deals/pack/send",
    ): "Queues the daily management and risk packs for e-mail to the firm's own configured "
    "recipient lists; it sends a report, never an instruction to a venue or counterparty.",
    (
        "POST",
        "/api/desk/beach/{contract_id}/nominations",
    ): "Records the nomination an upstream seller sent the desk for a gas day, as received; "
    "it sends nothing to the seller, a TSO or the scheduling agent.",
}

#: Python libraries that speak an order-entry protocol (FIX) or route orders to a venue.
EXECUTION_LIBRARIES = frozenset(
    {
        "quickfix",
        "quickfix-py",
        "simplefix",
        "pyfixmsg",
        "ib-insync",
        "ib_insync",
        "ibapi",
        "ccxt",
        "alpaca-trade-api",
        "alpaca-py",
    }
)

#: URL path words that name an order-entry or execution endpoint.
URL_EXECUTION_WORDS = frozenset(
    {
        "order",
        "orders",
        "order-entry",
        "orderentry",
        "execution",
        "executions",
        "execute",
        "submit",
        "settlement",
        "settlements",
    }
)

URL_PATTERN = re.compile(r"https?://[A-Za-z0-9._~:/?#@!$&'()*+,;=%{}-]+")


def _words(text: str) -> set[str]:
    return {word for word in re.split(r"[^a-z0-9]+", text.lower()) if word}


def _write_routes_in_every_profile() -> dict[tuple[str, str], str]:
    routes: dict[tuple[str, str], str] = {}
    monkeypatch = pytest.MonkeyPatch()
    try:
        for deferred in ("off", "on"):
            monkeypatch.setenv(DEFERRED_CAPABILITIES_ENV, deferred)
            for profile in ApiProfileName:
                app = create_app(Settings(api_profile=profile.value))
                for path, operations in app.openapi()["paths"].items():
                    for method, operation in operations.items():
                        if method in WRITE_METHODS:
                            routes[(method.upper(), path)] = operation.get("operationId") or ""
    finally:
        monkeypatch.undo()
    return routes


def test_no_write_route_submits_executes_nominates_or_settles() -> None:
    routes = _write_routes_in_every_profile()
    assert len(routes) > 50, "the app built too few write routes to be the real surface"

    suspicious = {
        key: operation_id
        for key, operation_id in routes.items()
        if (_words(key[1]) | _words(operation_id)) & EXECUTION_WORDS
    }
    unreviewed = sorted(set(suspicious) - set(ALLOWED_WRITE_ROUTES))
    assert not unreviewed, (
        "AGENTS rule 8: the product never submits an order, executes, nominates or settles; a "
        "trader confirms every order in the firm's own tool. These write routes look like an "
        f"execution surface; rename them or add a reviewed reason to ALLOWED_WRITE_ROUTES: "
        f"{unreviewed}"
    )
    stale = sorted(set(ALLOWED_WRITE_ROUTES) - set(suspicious))
    assert not stale, f"ALLOWED_WRITE_ROUTES entries no longer match any route: {stale}"


def _shipped_source_files() -> list[Path]:
    files: list[Path] = []
    for base, suffixes in (
        (ROOT / "src", (".py",)),
        (ROOT / "apps", (".py",)),
        (ROOT / "packages" / "python-sdk" / "src", (".py",)),
        (ROOT / "clients" / "web" / "src", (".ts", ".tsx")),
        (ROOT / "clients" / "desktop" / "src-tauri" / "src", (".rs",)),
    ):
        files.extend(
            path
            for path in base.rglob("*")
            if path.suffix in suffixes and "__pycache__" not in path.parts
        )
    return files


def test_no_shipped_url_targets_an_order_or_execution_endpoint() -> None:
    offenders: list[str] = []
    for path in _shipped_source_files():
        for url in URL_PATTERN.findall(path.read_text(encoding="utf-8", errors="replace")):
            url_path = url.split("://", 1)[1].partition("/")[2]
            segments = {segment.lower() for segment in re.split(r"[/?#&=.]", url_path)}
            if segments & URL_EXECUTION_WORDS:
                offenders.append(f"{path.relative_to(ROOT)}: {url}")
    assert not offenders, (
        "AGENTS rule 8: no outbound call may target an order-entry, execution or settlement "
        f"endpoint: {offenders}"
    )


def _declared_python_packages() -> set[str]:
    names: set[str] = set()
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = pyproject.get("project", {})
    requirements = list(project.get("dependencies", []))
    for extra in project.get("optional-dependencies", {}).values():
        requirements.extend(extra)
    for lock in ROOT.glob("requirements*.lock"):
        requirements.extend(lock.read_text(encoding="utf-8").splitlines())
    for requirement in requirements:
        match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)", requirement)
        if match:
            names.add(match.group(1).lower().replace("_", "-"))
    return names


def test_no_order_routing_library_is_a_dependency() -> None:
    declared = _declared_python_packages()
    banned = {name.replace("_", "-") for name in EXECUTION_LIBRARIES}
    found = sorted(declared & banned)
    assert not found, (
        "AGENTS rule 8: an order-entry (FIX) or venue order-routing library is a dependency: "
        f"{found}"
    )
    imported: list[str] = []
    module_names = {name.replace("-", "_") for name in EXECUTION_LIBRARIES}
    for path in _shipped_source_files():
        if path.suffix != ".py":
            continue
        for match in re.finditer(
            r"^\s*(?:from|import)\s+([A-Za-z_][A-Za-z0-9_]*)",
            path.read_text(encoding="utf-8"),
            re.MULTILINE,
        ):
            if match.group(1) in module_names:
                imported.append(f"{path.relative_to(ROOT)}: {match.group(1)}")
    assert not imported, f"AGENTS rule 8: order-routing library imported: {imported}"
