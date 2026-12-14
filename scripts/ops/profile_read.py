"""Profile one API read in-process, against the configured runtime database, as one user.

A read-only ops tool for the question "where do the seconds of this read go?" on a running
deployment, without a browser: it builds the API application in this process (no server, no
lifespan, no scheduler), resolves the named principal from the identity store, and sends the
read through the whole stack - the sign-in dependencies, the route, FastAPI's serialisation and
every middleware (conditional ETag, compression) - as that user. For each repetition it prints
the wall time split into:

- ``sql``: statements executed (count) and the time spent in the driver, via SQLAlchemy's
  ``before/after_cursor_execute`` events, split by phase (route handler / everything else);
- ``handler_python``: the route function's own time without its SQL (row building, filtering,
  freshness, annotation);
- ``serialise``: FastAPI's response serialisation (validation and JSON encoding);
- ``etag``: the conditional-read middleware's content hash;
- ``rest``: dependencies, the other middleware and compression;
- the response's status, uncompressed bytes and bytes on the wire (gzip), and its ETag.

With ``--profile`` the top cumulative functions (cProfile) of the repetitions are printed.
Everything runs in one thread (thread-pool hand-offs are run inline), so the profile covers the
handler, the serialisation and the middleware together; ``--concurrent N`` instead sends N
copies of the read at once through the real thread pool, to show queueing on one process.

It never writes:

- every database connection it opens is read-only (PostgreSQL ``SET SESSION CHARACTERISTICS
  AS TRANSACTION READ ONLY``; SQLite ``PRAGMA query_only``), so a read that tries to write fails
  and is reported, rather than writing;
- the licensed-use meter's write is replaced by a count (a profile is not a use of the data);
- only ``GET`` is sent, and never to a stream;
- the DSN is never printed.

Warm views (``application/warm_views.py``) are off by default, so each repetition computes the
read; ``--warm-views on`` keeps them as the deployment configures them, to see what a repeat
read costs when kept. The switch is in this process only: no setting is read or changed.

Usage (inside the API container, with the deployment's environment; each one line):

    P=/api/projections/market-context
    python scripts/ops/profile_read.py --path $P --principal demo.trader --repeat 5 --profile
    python scripts/ops/profile_read.py --path /api/sources --principal demo.trader --json
    python scripts/ops/profile_read.py --path $P --principal demo.trader --concurrent 6
"""

from __future__ import annotations

import argparse
import asyncio
import cProfile
import io
import json
import pstats
import re
import statistics
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

_SRC_PATH = Path(__file__).resolve().parents[2] / "src"
if str(_SRC_PATH) not in sys.path:
    sys.path.insert(0, str(_SRC_PATH))

#: Paths this tool refuses: live streams never end, and session reads carry secrets.
REFUSED_PREFIXES = ("/api/stream", "/api/auth", "/api/dev", "/api/credentials")
PHASE_HANDLER = "handler"
PHASE_OTHER = "other"


class ProfileError(RuntimeError):
    """The tool cannot run as asked (no database, unknown principal, refused path)."""


# --------------------------------------------------------------------------- measurement


class Meter:
    """Accumulates one request's SQL, handler, serialisation and ETag time."""

    def __init__(self) -> None:
        self.phase = PHASE_OTHER
        self.reset()

    def reset(self) -> None:
        self.sql_count: Counter[str] = Counter()
        self.sql_seconds: defaultdict[str, float] = defaultdict(float)
        self.statements: defaultdict[str, list[float]] = defaultdict(list)
        self.handler_seconds = 0.0
        self.serialise_seconds = 0.0
        self.etag_seconds = 0.0
        self.licensed_families: set[str] = set()


_STATEMENT_SPACE = re.compile(r"\s+")


def _statement_key(statement: str) -> str:
    text = _STATEMENT_SPACE.sub(" ", statement).strip()
    return text[:160]


@contextmanager
def instrumented(meter: Meter, *, inline_threads: bool):
    """Install the SQL events and timing wrappers for the duration of the block."""

    import anyio.to_thread
    import fastapi.routing
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    from eurogas_nexus.api.middleware import conditional, licensed_use

    def before(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        conn.info.setdefault("_profile_started", []).append(time.perf_counter())

    def after(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        started = conn.info.get("_profile_started") or [time.perf_counter()]
        elapsed = time.perf_counter() - started.pop()
        meter.sql_count[meter.phase] += 1
        meter.sql_seconds[meter.phase] += elapsed
        meter.statements[_statement_key(statement)].append(elapsed)

    event.listen(Engine, "before_cursor_execute", before)
    event.listen(Engine, "after_cursor_execute", after)

    original_run = fastapi.routing.run_endpoint_function
    original_serialise = fastapi.routing.serialize_response
    original_etag = conditional.content_etag
    original_record = licensed_use.record_request_use
    original_to_thread = anyio.to_thread.run_sync

    async def run_endpoint_function(**kwargs: Any) -> Any:
        meter.phase = PHASE_HANDLER
        started = time.perf_counter()
        try:
            return await original_run(**kwargs)
        finally:
            meter.handler_seconds += time.perf_counter() - started
            meter.phase = PHASE_OTHER

    async def serialize_response(**kwargs: Any) -> Any:
        started = time.perf_counter()
        try:
            return await original_serialise(**kwargs)
        finally:
            meter.serialise_seconds += time.perf_counter() - started

    def content_etag(body: bytes) -> str:
        started = time.perf_counter()
        try:
            return original_etag(body)
        finally:
            meter.etag_seconds += time.perf_counter() - started

    def record_request_use(meter_arg: Any, **_: Any) -> None:
        # A profile is not a use of the data: nothing is written, the families are counted.
        meter.licensed_families.update(getattr(meter_arg, "families", ()) or ())

    async def run_inline(func: Callable[..., Any], *args: Any, **_: Any) -> Any:
        return func(*args)

    fastapi.routing.run_endpoint_function = run_endpoint_function
    fastapi.routing.serialize_response = serialize_response
    conditional.content_etag = content_etag
    licensed_use.record_request_use = record_request_use
    if inline_threads:
        anyio.to_thread.run_sync = run_inline
    try:
        yield
    finally:
        fastapi.routing.run_endpoint_function = original_run
        fastapi.routing.serialize_response = original_serialise
        conditional.content_etag = original_etag
        licensed_use.record_request_use = original_record
        anyio.to_thread.run_sync = original_to_thread
        event.remove(Engine, "before_cursor_execute", before)
        event.remove(Engine, "after_cursor_execute", after)


@contextmanager
def read_only_connections():
    """Every connection opened inside the block is read-only (and the hook is removed after)."""

    from sqlalchemy import event
    from sqlalchemy.pool import Pool

    def on_connect(dbapi_connection, connection_record):  # noqa: ANN001
        module = type(dbapi_connection).__module__
        cursor = dbapi_connection.cursor()
        try:
            if "sqlite" in module:
                cursor.execute("PRAGMA query_only = ON")
            else:
                cursor.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
        finally:
            cursor.close()
        if "sqlite" not in module:
            dbapi_connection.commit()

    event.listen(Pool, "connect", on_connect)
    try:
        yield
    finally:
        event.remove(Pool, "connect", on_connect)


# --------------------------------------------------------------------------- principal / app


def resolve_principal(name_or_id: str):
    """The named (or id'd) active principal, as a browser sign-in would present it."""

    from sqlalchemy import or_, select

    from eurogas_nexus.db.models import IdentityPrincipalRecord
    from eurogas_nexus.db.session import get_session_factory
    from eurogas_nexus.security.identity import AuthenticatedPrincipal

    with get_session_factory()() as session:
        record = session.execute(
            select(IdentityPrincipalRecord).where(
                or_(
                    IdentityPrincipalRecord.name == name_or_id,
                    IdentityPrincipalRecord.principal_id == name_or_id,
                )
            )
        ).scalars().first()
        if record is None:
            raise ProfileError(f"no principal named {name_or_id!r}")
        if record.status != "ACTIVE":
            raise ProfileError(f"principal {name_or_id!r} is not active")
        return AuthenticatedPrincipal(
            principal_id=record.principal_id,
            name=record.name,
            principal_type=record.principal_type,
            role=record.role,
            status=record.status,
            data_scopes=tuple(record.data_scopes or []),
            roles=tuple(record.roles or [record.role]),
            email=record.email,
            identity_source=record.identity_source or "LOCAL",
            auth_method="session",
            job_functions=tuple(record.job_functions or ()),
            office=record.office,
        )


def build_app(principal) -> Any:
    """The deployment's application, with the request's principal attached as sign-in does."""

    from eurogas_nexus.api.app import create_app
    from eurogas_nexus.api.dependencies.public_auth import require_public_api_auth

    app = create_app()

    async def signed_in() -> None:
        # The browser's session cookie is what passes this gate; the principal is attached below.
        return None

    app.dependency_overrides[require_public_api_auth] = signed_in

    async def asgi(scope, receive, send):  # noqa: ANN001
        if scope["type"] == "http":
            state = scope.setdefault("state", {})
            state["identity"] = principal
            state["identity_authenticated"] = True
        await app(scope, receive, send)

    return asgi


# --------------------------------------------------------------------------- one read


def _check_path(path: str) -> str:
    if not path.startswith("/api/"):
        raise ProfileError(f"{path!r}: only /api/ reads are profiled")
    if path.split("?", 1)[0].startswith(REFUSED_PREFIXES):
        raise ProfileError(f"{path!r}: streams and session reads are not profiled")
    return path


async def _get(client, path: str, headers: dict[str, str]):
    return await client.get(path, headers=headers)


def measure(
    asgi: Any,
    path: str,
    *,
    repeat: int,
    profile: bool,
    revalidate: bool,
    top: int,
    sort: str = "cumulative",
    dump: str | None = None,
) -> dict[str, Any]:
    """Send ``path`` ``repeat`` times, one after another; the per-run split and the profile."""

    import httpx

    meter = Meter()
    runs: list[dict[str, Any]] = []
    profiler = cProfile.Profile() if profile else None
    statements: defaultdict[str, list[float]] = defaultdict(list)
    families: set[str] = set()

    async def main() -> None:
        transport = httpx.ASGITransport(app=asgi)
        async with httpx.AsyncClient(transport=transport, base_url="http://profile") as client:
            etag = None
            for index in range(repeat):
                meter.reset()
                headers = {"Accept-Encoding": "gzip"}
                if revalidate and etag:
                    headers["If-None-Match"] = etag
                if profiler is not None:
                    profiler.enable()
                started = time.perf_counter()
                response = await _get(client, path, headers)
                wall = time.perf_counter() - started
                if profiler is not None:
                    profiler.disable()
                etag = response.headers.get("etag") or etag
                runs.append(_run_record(index, wall, meter, response))
                for key, values in meter.statements.items():
                    statements[key].extend(values)
                families.update(meter.licensed_families)

    with instrumented(meter, inline_threads=True):
        asyncio.run(main())
    result: dict[str, Any] = {
        "path": path,
        "repeat": repeat,
        "runs": runs,
        "summary": _summary(runs),
        "top_statements": _top_statements(statements, 10),
        "licensed_families_noted": sorted(families),
    }
    if profiler is not None:
        result["profile"] = _profile_lines(profiler, top, sort)
        if dump:
            profiler.dump_stats(dump)
            result["profile_dump"] = dump
    return result


def concurrent(asgi: Any, path: str, *, copies: int) -> dict[str, Any]:
    """Send ``copies`` of ``path`` at once through the real thread pool (no profile)."""

    import httpx

    walls: list[float] = []

    async def one(client) -> None:  # noqa: ANN001
        started = time.perf_counter()
        response = await client.get(path, headers={"Accept-Encoding": "gzip"})
        walls.append(time.perf_counter() - started)
        if response.status_code >= 400:
            raise ProfileError(f"{path}: status {response.status_code}")

    async def main() -> float:
        transport = httpx.ASGITransport(app=asgi)
        async with httpx.AsyncClient(transport=transport, base_url="http://profile") as client:
            started = time.perf_counter()
            await asyncio.gather(*(one(client) for _ in range(copies)))
            return time.perf_counter() - started

    meter = Meter()
    with instrumented(meter, inline_threads=False):
        total = asyncio.run(main())
    return {
        "path": path,
        "concurrent": copies,
        "total_seconds": round(total, 4),
        "per_request_seconds": sorted(round(value, 4) for value in walls),
        "sql_statements": sum(meter.sql_count.values()),
    }


def _run_record(index: int, wall: float, meter: Meter, response: Any) -> dict[str, Any]:
    sql_handler = meter.sql_seconds.get(PHASE_HANDLER, 0.0)
    sql_total = sum(meter.sql_seconds.values())
    handler_python = max(meter.handler_seconds - sql_handler, 0.0)
    rest = max(wall - meter.handler_seconds - meter.serialise_seconds - meter.etag_seconds
               - meter.sql_seconds.get(PHASE_OTHER, 0.0), 0.0)
    body = response.content
    return {
        "run": index + 1,
        "status": response.status_code,
        "wall_seconds": round(wall, 4),
        "sql_statements": sum(meter.sql_count.values()),
        "sql_statements_in_handler": meter.sql_count.get(PHASE_HANDLER, 0),
        "sql_seconds": round(sql_total, 4),
        "sql_seconds_in_handler": round(sql_handler, 4),
        "handler_seconds": round(meter.handler_seconds, 4),
        "handler_python_seconds": round(handler_python, 4),
        "serialise_seconds": round(meter.serialise_seconds, 4),
        "etag_seconds": round(meter.etag_seconds, 4),
        "rest_seconds": round(rest, 4),
        "response_bytes": len(body),
        "wire_bytes": int(getattr(response, "num_bytes_downloaded", 0) or 0),
        "content_encoding": response.headers.get("content-encoding"),
        "etag": response.headers.get("etag"),
        "view_state": _view_state(body),
    }


def _view_state(body: bytes) -> str | None:
    if b'"view"' not in body:
        return None
    try:
        view = (json.loads(body).get("meta") or {}).get("view") or {}
    except (ValueError, AttributeError):
        return None
    return view.get("state") if isinstance(view, dict) else None


_SUMMED = (
    "wall_seconds",
    "sql_seconds",
    "handler_python_seconds",
    "serialise_seconds",
    "etag_seconds",
    "rest_seconds",
)


def _summary(runs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    ok = [run for run in runs if run["status"] < 400]
    if not ok:
        return {"ok_runs": 0}
    summary: dict[str, Any] = {"ok_runs": len(ok)}
    for key in _SUMMED:
        values = [run[key] for run in ok]
        summary[key] = {
            "median": round(statistics.median(values), 4),
            "min": round(min(values), 4),
            "max": round(max(values), 4),
        }
    summary["sql_statements_median"] = statistics.median(run["sql_statements"] for run in ok)
    summary["response_bytes_median"] = statistics.median(run["response_bytes"] for run in ok)
    return summary


def _top_statements(statements: dict[str, list[float]], limit: int) -> list[dict[str, Any]]:
    ranked = sorted(statements.items(), key=lambda item: sum(item[1]), reverse=True)[:limit]
    return [
        {"count": len(values), "total_seconds": round(sum(values), 4), "statement": key}
        for key, values in ranked
    ]


def _profile_lines(profiler: cProfile.Profile, top: int, sort: str = "cumulative") -> list[str]:
    out = io.StringIO()
    stats = pstats.Stats(profiler, stream=out)
    stats.strip_dirs().sort_stats(sort).print_stats(top)
    lines = [line.rstrip() for line in out.getvalue().splitlines()]
    start = next((i for i, line in enumerate(lines) if "ncalls" in line), 0)
    return [line for line in lines[start:] if line.strip()]


# --------------------------------------------------------------------------- output


def _print_text(result: dict[str, Any]) -> None:
    if "concurrent" in result:
        print(f"\n== {result['path']} x{result['concurrent']} at once")
        print(f"   all answered after {result['total_seconds']} s; each: "
              f"{', '.join(str(v) for v in result['per_request_seconds'])}")
        return
    print(f"\n== {result['path']} ({result['repeat']} run(s), one at a time)")
    print("   run status   wall    sql(n)   sql s  handler-py  serialise   etag    rest"
          "     bytes      wire  view")
    for run in result["runs"]:
        print(
            f"   {run['run']:>3} {run['status']:>6} {run['wall_seconds']:>7.3f} "
            f"{run['sql_statements']:>7} {run['sql_seconds']:>7.3f} "
            f"{run['handler_python_seconds']:>11.3f} {run['serialise_seconds']:>10.3f} "
            f"{run['etag_seconds']:>6.3f} {run['rest_seconds']:>7.3f} "
            f"{run['response_bytes']:>9} {run['wire_bytes']:>9}  {run['view_state'] or '-'}"
        )
    if result["top_statements"]:
        print("   top statements by time (count, seconds, text):")
        for item in result["top_statements"]:
            print(f"     {item['count']:>4} {item['total_seconds']:>7.3f}  {item['statement']}")
    if result.get("licensed_families_noted"):
        print(f"   licensed families noted (not recorded): "
              f"{', '.join(result['licensed_families_noted'])}")
    for line in result.get("profile", []):
        print(f"   {line}")


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--path", action="append", required=True,
                        help="the read, with its query string (repeatable)")
    parser.add_argument("--principal", required=True, help="principal name or id")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--profile", action="store_true", help="print the top functions")
    parser.add_argument("--top", type=int, default=25)
    parser.add_argument("--sort", choices=("cumulative", "tottime"), default="cumulative",
                        help="the profile's order (tottime: the functions' own time)")
    parser.add_argument("--dump", default=None,
                        help="with --profile and one --path: write the pstats file here")
    parser.add_argument("--revalidate", action="store_true",
                        help="send each repeat with the previous ETag (If-None-Match)")
    parser.add_argument("--concurrent", type=int, default=0,
                        help="also send N copies at once through the thread pool")
    parser.add_argument("--warm-views", choices=("off", "on"), default="off")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if not 1 <= args.repeat <= 50:
        parser.error("--repeat must be 1..50")
    if not 0 <= args.concurrent <= 32:
        parser.error("--concurrent must be 0..32")
    if args.dump and (not args.profile or len(args.path) != 1):
        parser.error("--dump needs --profile and exactly one --path")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    from eurogas_nexus.application import warm_views

    held_enabled = warm_views.enabled
    if args.warm_views == "off":
        # Every repetition computes the read (``serve_view`` asks ``enabled()`` per request).
        warm_views.enabled = lambda environ=None: False
    try:
        paths = [_check_path(path) for path in args.path]
        from eurogas_nexus.db.session import resolve_database_url

        if resolve_database_url() is None:
            raise ProfileError("no runtime database is configured (RUNTIME_STORE_DATABASE_URL)")
        with read_only_connections():
            principal = resolve_principal(args.principal)
            asgi = build_app(principal)
            results: list[dict[str, Any]] = []
            for path in paths:
                results.append(measure(asgi, path, repeat=args.repeat, profile=args.profile,
                                       revalidate=args.revalidate, top=args.top,
                                       sort=args.sort, dump=args.dump))
                if args.concurrent:
                    results.append(concurrent(asgi, path, copies=args.concurrent))
    except ProfileError as exc:
        print(f"profile_read: {exc}", file=sys.stderr)
        return 2
    finally:
        warm_views.enabled = held_enabled
    if args.json:
        print(json.dumps({"principal": principal.name, "results": results}, indent=2))
    else:
        print(f"principal: {principal.name} (roles {', '.join(principal.roles)})")
        for result in results:
            _print_text(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
