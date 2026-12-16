"""Zero-dependency OpenAPI <-> Web TypeScript API contract drift checker.

Verifies two deterministic invariants against the live FastAPI OpenAPI schema
(``apps.api.main.app.openapi()``):

1. Every HTTP route literal called by ``clients/web/src/api/*.ts`` matches a
   declared OpenAPI path + method in the backend (no stale or misspelled URLs).
2. Every Pydantic request/response schema backing the standalone Quant &
   advisory endpoints stays field-for-field aligned with its TypeScript DTO
   interface in ``clients/web/src/api/quantApi.ts``.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
WEB_API_DIR = ROOT / "clients" / "web" / "src" / "api"

#: Matches `get<...>( "/path" | `/path/${id}` )` etc. in web API client modules.
_TS_CALL_RE = re.compile(
    r"\b(?P<verb>get|post|put|patch|del)\s*(?:<[^()]*?>)?\s*\(\s*"
    r"(?P<quote>['\"`])(?P<raw>/[^'\"`]+)(?P=quote)",
    re.DOTALL,
)

_VERB_TO_METHOD = {
    "get": "get",
    "post": "post",
    "put": "put",
    "patch": "patch",
    "del": "delete",
}

#: Mapping from (OpenAPI path, HTTP method, "request"|"response") -> TS interface in quantApi.ts.
QUANT_DTO_CONTRACTS: tuple[tuple[str, str, str, str], ...] = (
    ("/api/lng/milp/optimize", "post", "request", "LngMilpOptimizeRequestDTO"),
    ("/api/optimization/storage-extrinsic", "post", "request", "StorageExtrinsicRequestDTO"),
    ("/api/portfolio/pnl-explain", "post", "request", "PnlExplainRequestDTO"),
    ("/api/portfolio/margin-stress", "post", "request", "MarginStressRequestDTO"),
    ("/api/fundamentals/itp-reconcile", "post", "request", "ItpReconcileRequestDTO"),
)


@dataclass(frozen=True)
class DriftReport:
    checked_calls: int
    missing_routes: tuple[str, ...]
    checked_dtos: int
    dto_mismatches: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.missing_routes and not self.dto_mismatches


def _normalize_openapi_path(path: str) -> str:
    """Replace FastAPI `{param}` segments with a canonical placeholder `{}`."""

    cleaned = path.split("?", 1)[0].rstrip("/") or "/"
    return re.sub(r"\{[^/}]+\}", "{}", cleaned)


def _normalize_ts_path(raw: str) -> str:
    """Normalize a TS route literal (with `${...}` templates and optional `/api` prefix)."""

    cleaned = raw.split("?", 1)[0]
    cleaned = re.sub(r"\$\{[^}]+\}", "{}", cleaned)
    cleaned = cleaned.rstrip("/") or "/"
    if not cleaned.startswith("/api/") and cleaned not in {"/api", "/health", "/metrics"}:
        cleaned = f"/api{cleaned}"
    return cleaned


def _extract_ts_interface_fields(source: str, interface_name: str) -> set[str]:
    """Extract top-level property names of a TypeScript `export interface <Name> { ... }`."""

    header = re.search(
        rf"export\s+interface\s+{re.escape(interface_name)}\s*\{{",
        source,
    )
    if not header:
        raise ValueError(f"TypeScript interface {interface_name!r} not found")

    fields: set[str] = set()
    depth = 1
    pos = header.end()
    line_buf: list[str] = []
    while pos < len(source) and depth > 0:
        ch = source[pos]
        if ch == "{":
            if depth == 1:
                line = "".join(line_buf).strip()
                prop = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\??\s*:", line)
                if prop:
                    fields.add(prop.group(1))
                line_buf.clear()
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                break
        elif ch == "\n":
            if depth == 1:
                line = "".join(line_buf).strip()
                if line and not line.startswith(("//", "/*", "*")):
                    prop = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\??\s*:", line)
                    if prop:
                        fields.add(prop.group(1))
            line_buf.clear()
        else:
            if depth == 1:
                line_buf.append(ch)
        pos += 1
    return fields


def _resolve_schema(schema: dict[str, Any], components: dict[str, Any]) -> dict[str, Any]:
    if "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[-1]
        return components.get("schemas", {}).get(name, {})
    return schema


def _route_matches(method: str, norm_path: str, declared: set[tuple[str, str]]) -> bool:
    if (method, norm_path) in declared:
        return True
    # Allow template segment literals such as `/api/route-cost/upstream-contracts/{}/{}`
    # where the final `${action}` interpolates concrete verbs (`/retire`, `/reinstate`).
    if "{}" in norm_path:
        pattern = "^" + re.escape(norm_path).replace(r"\{\}", r"[^/]+") + "$"
        compiled = re.compile(pattern)
        return any(m == method and compiled.match(p) for m, p in declared)
    return False


def _collect_openapi() -> dict[str, Any]:
    import os

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from fastapi import FastAPI

    from apps.api.main import app
    from eurogas_nexus.api.route_registration import (
        DEFERRED_CAPABILITIES_ENV,
        register_routes,
    )

    schema = app.openapi()
    # Include deferred-capability routes (e.g. `/api/capabilities`, `/api/research/datasets`)
    # so client methods targeting optional capability routers verify against live declarations.
    prev = os.environ.get(DEFERRED_CAPABILITIES_ENV)
    os.environ[DEFERRED_CAPABILITIES_ENV] = "1"
    try:
        probe = FastAPI()
        register_routes(probe, profile="development")
        deferred_paths = probe.openapi().get("paths", {})
    finally:
        if prev is None:
            os.environ.pop(DEFERRED_CAPABILITIES_ENV, None)
        else:
            os.environ[DEFERRED_CAPABILITIES_ENV] = prev

    merged_paths = dict(deferred_paths)
    merged_paths.update(schema.get("paths", {}))
    return {**schema, "paths": merged_paths}


def check_drift(openapi: dict[str, Any] | None = None) -> DriftReport:
    """Compare live FastAPI OpenAPI paths & Quant request schemas against Web TS API modules."""

    if openapi is None:
        openapi = _collect_openapi()

    paths = openapi.get("paths", {})
    components = openapi.get("components", {})

    declared_routes: set[tuple[str, str]] = set()
    for raw_path, operations in paths.items():
        norm_path = _normalize_openapi_path(raw_path)
        for method in operations:
            declared_routes.add((method.lower(), norm_path))

    missing_routes: list[str] = []
    checked_calls = 0
    for ts_file in sorted(WEB_API_DIR.glob("*.ts")):
        rel = ts_file.relative_to(ROOT).as_posix()
        text = ts_file.read_text(encoding="utf-8")
        for match in _TS_CALL_RE.finditer(text):
            verb = match.group("verb")
            raw = match.group("raw")
            if raw.startswith("/${") or "${" in raw.split("/", 2)[1:2]:
                continue
            method = _VERB_TO_METHOD[verb]
            norm_path = _normalize_ts_path(raw)
            checked_calls += 1
            if not _route_matches(method, norm_path, declared_routes):
                missing_routes.append(f"{rel}: {method.upper()} {raw} (normalized: {norm_path})")

    quant_ts = (WEB_API_DIR / "quantApi.ts").read_text(encoding="utf-8")
    dto_mismatches: list[str] = []
    checked_dtos = 0
    for path, method, side, ts_name in QUANT_DTO_CONTRACTS:
        checked_dtos += 1
        op = paths.get(path, {}).get(method)
        if not op:
            dto_mismatches.append(f"{method.upper()} {path}: missing from OpenAPI")
            continue
        if side == "request":
            raw_schema = (
                op.get("requestBody", {})
                .get("content", {})
                .get("application/json", {})
                .get("schema", {})
            )
        else:
            raw_schema = (
                op.get("responses", {})
                .get("200", {})
                .get("content", {})
                .get("application/json", {})
                .get("schema", {})
            )
        resolved = _resolve_schema(raw_schema, components)
        backend_fields = set(resolved.get("properties", {}).keys())
        ts_fields = _extract_ts_interface_fields(quant_ts, ts_name)
        missing_in_ts = sorted(backend_fields - ts_fields)
        extra_in_ts = sorted(ts_fields - backend_fields)
        if missing_in_ts or extra_in_ts:
            dto_mismatches.append(
                f"{ts_name} <-> {method.upper()} {path}: "
                f"missing_in_ts={missing_in_ts}, extra_in_ts={extra_in_ts}"
            )

    return DriftReport(
        checked_calls=checked_calls,
        missing_routes=tuple(sorted(set(missing_routes))),
        checked_dtos=checked_dtos,
        dto_mismatches=tuple(dto_mismatches),
    )


def main() -> int:
    report = check_drift()
    print(
        f"OpenAPI <-> TS check: {report.checked_calls} route calls, "
        f"{report.checked_dtos} Quant DTO schemas"
    )
    if report.missing_routes:
        print("Missing OpenAPI routes referenced by Web client:")
        for item in report.missing_routes:
            print(f"  - {item}")
    if report.dto_mismatches:
        print("DTO schema drift between FastAPI Pydantic and Web TypeScript:")
        for item in report.dto_mismatches:
            print(f"  - {item}")
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
