"""Zero-dependency OpenAPI <-> Web TypeScript API contract drift checker.

Verifies two deterministic invariants against the live FastAPI OpenAPI schema
(``apps.api.main.app.openapi()``):

1. Every HTTP route literal called by ``clients/web/src/api/*.ts`` matches a
   declared OpenAPI path + method in the backend (no stale or misspelled URLs).
2. Every Pydantic request/response schema backing the standalone Quant &
   advisory endpoints stays field-for-field aligned with its TypeScript DTO
   interface in ``clients/web/src/api/quantApi.ts``, including nested objects and arrays of
   objects (a nested ``$ref`` model against the TS interface or inline ``{...}`` type it names).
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


def _strip_ts_comments(source: str) -> str:
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    return re.sub(r"(?m)(^|\s)//[^\n]*", "", source)


def _balanced_body(source: str, open_at: int) -> tuple[str, int]:
    """Text between the ``{`` at ``open_at`` and its matching ``}``, and the index after it."""

    depth = 0
    for pos in range(open_at, len(source)):
        if source[pos] == "{":
            depth += 1
        elif source[pos] == "}":
            depth -= 1
            if depth == 0:
                return source[open_at + 1 : pos], pos + 1
    raise ValueError("unbalanced braces in TypeScript source")


def _split_members(body: str) -> list[tuple[str, str]]:
    """Split an object-type body into ``(name, type text)`` members (depth-0 newline/;/,)."""

    chunks: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in body:
        if ch in "{<[(":
            depth += 1
        elif ch in "}>])":
            depth -= 1
        if depth == 0 and ch in "\n;,":
            chunks.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    chunks.append("".join(buf))
    members: list[tuple[str, str]] = []
    for chunk in chunks:
        text = chunk.strip()
        if not text:
            continue
        prop = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\??\s*:\s*(.*)$", text, flags=re.DOTALL)
        if prop:
            members.append((prop.group(1), prop.group(2).strip()))
        elif members:  # continuation of a multi-line union such as ``| "a"``
            members[-1] = (members[-1][0], f"{members[-1][1]} {text}")
    return members


def _ts_type_tree(type_text: str, source: str, seen: frozenset[str]) -> dict[str, Any] | None:
    """Nested field tree of a TS property type, or ``None`` when it is not an object type.

    Understands ``Name``, ``Name[]``, ``Array<Name>``, inline ``{...}`` / ``Array<{...}>``,
    each optionally ``| null`` / ``| undefined``. ``Record<...>`` and primitives are leaves.
    """

    text = re.sub(r"\s*\|\s*(null|undefined)\b", "", type_text).strip()
    array = re.match(r"^Array<(.*)>$", text, flags=re.DOTALL)
    if array:
        text = array.group(1).strip()
    elif text.endswith("[]"):
        text = text[:-2].strip()
    if text.startswith("{"):
        body, _ = _balanced_body(text, 0)
        return _tree_of_members(_split_members(body), source, seen)
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", text) and text not in seen:
        header = re.search(rf"export\s+interface\s+{re.escape(text)}\s*\{{", source)
        if header:
            body, _ = _balanced_body(source, header.end() - 1)
            return _tree_of_members(_split_members(body), source, seen | {text})
    return None


def _tree_of_members(
    members: list[tuple[str, str]], source: str, seen: frozenset[str]
) -> dict[str, Any]:
    return {name: _ts_type_tree(type_text, source, seen) for name, type_text in members}


def _ts_interface_tree(source: str, interface_name: str) -> dict[str, Any]:
    tree = _ts_type_tree(interface_name, _strip_ts_comments(source), frozenset())
    if tree is None:
        raise ValueError(f"TypeScript interface {interface_name!r} not found")
    return tree


def _openapi_object(schema: dict[str, Any], components: dict[str, Any]) -> dict[str, Any] | None:
    """The object schema behind a property: through ``$ref``, ``anyOf`` null and array items."""

    for _ in range(8):
        if "$ref" in schema:
            schema = _resolve_schema(schema, components)
        elif "anyOf" in schema or "oneOf" in schema:
            options = [
                option
                for option in schema.get("anyOf", schema.get("oneOf", []))
                if option.get("type") != "null"
            ]
            if len(options) != 1:
                return None
            schema = options[0]
        elif schema.get("type") == "array":
            schema = schema.get("items", {})
        else:
            break
    return schema if schema.get("properties") else None


def _compare_trees(
    where: str,
    schema: dict[str, Any],
    ts_tree: dict[str, Any],
    components: dict[str, Any],
    out: list[str],
) -> None:
    """Field-for-field comparison, recursing into nested object / array-of-object properties."""

    properties = schema.get("properties", {})
    missing_in_ts = sorted(set(properties) - set(ts_tree))
    extra_in_ts = sorted(set(ts_tree) - set(properties))
    if missing_in_ts or extra_in_ts:
        out.append(f"{where}: missing_in_ts={missing_in_ts}, extra_in_ts={extra_in_ts}")
    for name in sorted(set(properties) & set(ts_tree)):
        nested = _openapi_object(properties[name], components)
        sub_tree = ts_tree[name]
        if nested is None:
            continue  # free-form on the backend (e.g. ``list[dict]``): nothing to compare against
        if sub_tree is None:
            out.append(f"{where}.{name}: OpenAPI declares an object, TypeScript declares none")
            continue
        _compare_trees(f"{where}.{name}", nested, sub_tree, components, out)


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
        problems: list[str] = []
        _compare_trees(
            f"{ts_name} <-> {method.upper()} {path}",
            resolved,
            _ts_interface_tree(quant_ts, ts_name),
            components,
            problems,
        )
        dto_mismatches.extend(problems)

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
