"""Runtime PostgreSQL backup helper (pg_dump wrapper).

Produces timestamped custom-format dumps under ``backups/`` and prints the
matching restore command. Restore drills are an operator procedure documented
in ``docs/operations/BACKUP_RESTORE.md``.

Usage:
    python scripts/ops/backup_runtime.py [output_dir]
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote, urlparse

from eurogas_nexus.db.session import resolve_database_url


def pg_dump_env(
    database_url: str, environ: Mapping[str, str] | None = None
) -> dict[str, str]:
    """Build subprocess environment for ``pg_dump`` without leaking passwords into argv."""

    env = dict(os.environ if environ is None else environ)
    parsed = urlparse(database_url)
    if parsed.password is not None:
        env["PGPASSWORD"] = unquote(parsed.password)
    return env


def pg_dump_args(database_url: str, output_path: Path) -> list[str]:
    """Build a pg_dump argument list for a DSN (postgresql+driver://...)."""

    parsed = urlparse(database_url)
    if not (parsed.scheme.startswith("postgresql") or parsed.scheme == "postgres"):
        raise ValueError(
            f"backup requires a PostgreSQL URL, got scheme {parsed.scheme!r}"
        )
    host = parsed.hostname or "localhost"
    port = parsed.port or 5432
    args = [
        "pg_dump",
        "--format=custom",
        "--no-owner",
        f"--host={host}",
        f"--port={port}",
        f"--username={unquote(parsed.username)}" if parsed.username else "--username=postgres",
        f"--file={output_path}",
    ]
    if parsed.path and parsed.path.strip("/"):
        args.append(parsed.path.strip("/"))
    else:
        args.append("postgres")
    return args


def build_backup_command(database_url: str, output_dir: Path) -> tuple[list[str], Path]:
    """Return (pg_dump argv, output path) for one timestamped backup."""

    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    output_path = output_dir / f"nexus-runtime-{stamp}.dump"
    return pg_dump_args(database_url, output_path), output_path


def main(argv: list[str] | None = None) -> int:
    """    Back up the runtime store to the output directory."""
    args = list(argv) if argv is not None else sys.argv[1:]
    output_dir = Path(args[0]) if args else Path("backups")
    database_url = resolve_database_url()
    if not database_url:
        print("Runtime DB URL missing. Set RUNTIME_STORE_DATABASE_URL or DATABASE_URL.")
        return 2
    try:
        command, output_path = build_backup_command(database_url, output_dir)
    except ValueError as exc:
        print(f"backup refused: {exc}")
        return 2

    print("Running: " + " ".join(command))
    result = subprocess.run(command, env=pg_dump_env(database_url), check=False)
    if result.returncode != 0:
        print(f"pg_dump failed with exit code {result.returncode}")
        return 1
    print(f"Backup written: {output_path}")
    _record_marker(output_path)
    if _timescaledb_active(database_url):
        print(
            "Restore (TimescaleDB active — see docs/operations/BACKUP_RESTORE.md#timescaledb): "
            "run `CREATE EXTENSION IF NOT EXISTS timescaledb; SELECT timescaledb_pre_restore();` "
            f"before `pg_restore --no-owner --dbname=<target> {output_path.name}` and "
            "`SELECT timescaledb_post_restore();` after."
        )
    else:
        print(
            "Restore (see docs/operations/BACKUP_RESTORE.md): "
            f"pg_restore --clean --if-exists --dbname=<target> {output_path.name}"
        )
    return 0


def _timescaledb_active(database_url: str) -> bool:
    """Best-effort check whether TimescaleDB hypertables are active on the backed-up DB."""

    try:
        from eurogas_nexus.db.session import get_engine
        from eurogas_nexus.db.timescale import engine_state

        engine = get_engine(database_url, one_off=True)
        try:
            return engine_state(engine) == "active"
        finally:
            engine.dispose()
    except Exception:  # noqa: BLE001 - best-effort operator hint only
        return False


def _record_marker(output_path: Path) -> None:
    """Record the dump in the audit trail, where the gated upgrade looks for a recent backup.

    Best effort: a dump that was written stays valid when the marker cannot be recorded; the
    operator can record it with ``upgrade_database.py record-backup``.
    """

    import hashlib

    digest = hashlib.sha256()
    with output_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    reference = f"{output_path.name} sha256:{digest.hexdigest()[:16]}"
    try:
        from eurogas_nexus.application.database_upgrade import record_backup
        from eurogas_nexus.db.session import get_session_factory

        with get_session_factory()() as session:
            record_backup(session, operator="backup-runtime", reference=reference, kind="pg_dump")
            session.commit()
        print(f"Backup recorded for the gated upgrade: {reference}")
    except Exception as exc:  # noqa: BLE001 - the dump itself succeeded
        print(
            f"warning: backup not recorded ({exc.__class__.__name__}); record it with "
            f"`python scripts/ops/upgrade_database.py record-backup --reference "
            f"'{reference}' --kind pg_dump --operator <you>`"
        )


if __name__ == "__main__":
    raise SystemExit(main())
