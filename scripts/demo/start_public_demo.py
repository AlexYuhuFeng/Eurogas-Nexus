#!/usr/bin/env python
"""Start the hosted test/demo server (the root ``Dockerfile`` image). Never a customer runtime.

One container, one port: this prepares the database and then replaces itself with one
uvicorn process that serves the API and the built web client from the same origin.
See ``docs/deployment/SELF_HOSTED_DEMO.md`` for the operator guide.

``serve`` (default), in order, failing loudly at the first problem:

1. read the configuration from the environment and refuse to start without the
   database URL, ``EUROGAS_NEXUS_SECRET_KEY`` or a tester password of 12+ characters;
   a platform URI (``postgres://``/``postgresql://`` with ``sslmode``) is mapped to the
   pg8000 URL the product uses;
2. wait for PostgreSQL (up to ``DEMO_DB_WAIT_SECONDS``, default 90);
3. the database upgrade at start (``scripts/ops/upgrade_database.py on-start``: forward only,
   with lock and statement timeouts, audited as ``auto-migrate``; a failure stops this
   version from serving);
4. load the shipped reference network bundle (idempotent, no network);
5. seed the fictional demo desk once, on an empty store. Later starts keep what testers
   changed, unless ``EUROGAS_NEXUS_DEMO_RESET_TOKEN`` differs from the value recorded at the
   last seed (an audit event ``demo.seed``), which re-seeds the demo rows (a re-seed that
   fails on a store holding data is recorded as ``demo.seed_failed`` and the server starts on
   the existing data with a warning; the same token is not retried). A start that does
   not seed rolls the simulated series forward to the current gas day (after a pause),
   appending only what is missing;
6. create the tester identities that do not exist yet (all re-applied on a reset), and the
   demo test accounts ``EUROGAS_NEXUS_DEMO_TEST_ACCOUNTS`` lists (local accounts with their
   own, possibly weak, password; created through the product's local-account code path,
   re-applied on a reset, disabled when no longer listed; logged loudly);
7. start the demo exchange feed (``scripts/demo/exchange_feed.py --continuous``: a simulated
   live screen of every demo hub, quotes every few seconds, prints and session statistics
   through the tick ingestion, in a demo-only 24-hour session by default
   (``EUROGAS_NEXUS_DEMO_FEED_SESSION``); off with ``EUROGAS_NEXUS_DEMO_EXCHANGE_FEED=off``);
8. when live public sources are on (``EUROGAS_NEXUS_DEMO_LIVE_SOURCES``: ``auto`` turns them
   on when a public-source key is set), start a low-priority background process that waits
   until the server answers, catches up the gap since the last successful round (at most
   ``EUROGAS_NEXUS_DEMO_CATCH_UP_MAX_DAYS``, default 45) and then starts the product's
   scheduler (``scripts/ops/run_dataops_scheduler.py``, the same process the runtime runs,
   with its lock and heartbeat), which reads each source on its own schedule; every
   ``EUROGAS_NEXUS_DEMO_REFRESH_HOURS`` (default 6) it renews the public-source approvals
   and retires the simulated series real data covers. ``EUROGAS_NEXUS_DEMO_SCHEDULER=off``
   keeps the earlier behaviour (a catch-up round every refresh interval, no scheduler, so
   the Runtime page says no scheduler runs). It never blocks the health check;
9. start the demo housekeeping loop (``scripts/demo/demo_housekeeping.py``): once after the
   seed and the first catch-up round, then every six hours, so the demo's small disk cannot
   fill. It refuses outside the demo profile, writes one audit event per run, and a failure
   is logged without stopping the demo (``docs/deployment/SELF_HOSTED_DEMO.md``);
10. exec ``uvicorn`` with one worker on ``$PORT`` (default 8080).

``run -- <command>`` runs an operator tool (``docker compose exec demo python
scripts/demo/start_public_demo.py run -- python scripts/ops/...``) with the same database-URL
mapping and defaults as the server.

``catch-up`` runs one such round in the foreground and exits (by hand: ``docker compose
exec demo python scripts/demo/start_public_demo.py catch-up``). A round first performs the
product's public-source approval for ENTSOG and GIE when none is in force
(``scripts/ops/approve_public_source.py`` as the demo actor ``demo-start``,
with the demo reason and an audit event ``demo.certify``), then runs the ingestion commands
the product's scheduler runs on a real store (``catch_up_steps``): ECB, ENTSOG reference,
flows and capacity, GIE storage and LNG, National Gas GB supply and demand, Elexon, ENTSO-E,
EIA, the SONIA/€STR/SOFR fixings and the GIE and ENTSOG REMIT outages, keyed sources only with
their key; then it removes the simulated demo series that real rows now cover
(``seed_demo_desk.py --retire-simulated``). Each step logs one line, a failed step does not
stop the others and reads its own gap again at the next round.

No secret value is ever printed.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[2]
SEED_ACTION = "demo.seed"
#: Audit action of a re-seed that failed; its token is not retried (a new token is).
SEED_FAILED_ACTION = "demo.seed_failed"
CATCH_UP_ACTION = "demo.catch_up"
CERTIFY_ACTION = "demo.certify"
#: The actor recorded on certifications the demo start-up performs (never a person).
DEMO_CERTIFY_ACTOR = "demo-start"
MIN_PASSWORD_LENGTH = 12
PUBLIC_SOURCE_KEYS = ("GIE_API_KEY", "GIE_API_KEY_FILE", "EIA_API_KEY", "ENTSOE_SECURITY_TOKEN")

# The tester identities (one per role and job function, plus one holding them all). They all
# sign in with the one operator-set password; nothing here is a credential.
# (name, display name, primary role, roles, job functions, office)
TESTERS: tuple[tuple[str, str, str, tuple[str, ...], tuple[str, ...], str], ...] = (
    (
        "tester",
        "Tester (all roles)",
        "ADMIN",
        ("ADMIN", "ANALYST", "OPERATOR", "RESEARCHER", "REVIEWER"),
        (
            "TRADER",
            "HQ_BUSINESS_ANALYST",
            "QUANT_RESEARCHER",
            "RISK_MANAGER",
            "REVIEWER_MANAGEMENT",
            "MANAGEMENT",
            "FINANCE_SETTLEMENT",
            "LEGAL_COMPLIANCE",
            "DATA_OPERATOR",
            "PLATFORM_ADMINISTRATOR",
        ),
        "UK",
    ),
    ("demo.trader", "Trader 1 (European Gas & LNG)", "ANALYST", ("ANALYST",), ("TRADER",), "EU"),
    ("demo.nl.trader", "Trader 2 (European Gas & LNG)", "ANALYST", ("ANALYST",), ("TRADER",), "EU"),
    (
        "demo.analyst",
        "Analyst / quant",
        "RESEARCHER",
        ("RESEARCHER",),
        ("HQ_BUSINESS_ANALYST", "QUANT_RESEARCHER"),
        "UK",
    ),
    ("demo.risk", "Risk manager", "REVIEWER", ("REVIEWER",), ("RISK_MANAGER",), "UK"),
    (
        "demo.manager",
        "Trader lead / Management",
        "RESEARCHER",
        ("REVIEWER", "RESEARCHER"),
        ("MANAGEMENT", "REVIEWER_MANAGEMENT"),
        "EU",
    ),
    ("demo.finance", "Finance", "VIEWER", ("VIEWER",), ("FINANCE_SETTLEMENT",), "UK"),
    ("demo.compliance", "Compliance", "REVIEWER", ("REVIEWER",), ("LEGAL_COMPLIANCE",), "UK"),
    ("demo.ops", "Data operations", "OPERATOR", ("OPERATOR",), ("DATA_OPERATOR",), "UK"),
    ("demo.originator", "Originator", "ANALYST", ("ANALYST",), ("ORIGINATOR",), "UK"),
    ("demo.operations", "Scheduler", "SCHEDULER", ("SCHEDULER",), ("OPERATIONS",), "UK"),
    (
        "demo.admin",
        "Platform administrator",
        "ADMIN",
        ("ADMIN",),
        ("PLATFORM_ADMINISTRATOR",),
        "UK",
    ),
)
TESTER_NAMES = tuple(row[0] for row in TESTERS)
#: What each tester sees, for the sign-in table of docs/deployment/SELF_HOSTED_DEMO.md
#: (generated by scripts/docs/generate_doc_tables.py).
TESTER_SHOWS: dict[str, str] = {
    "tester": "everything",
    "demo.trader": "desk, deals, European pipe & LNG books",
    "demo.nl.trader": "desk, deals, European pipe & LNG books",
    "demo.analyst": "research, spreads, models, reports (read/compute-only; no deal/contract "
    "writes)",
    "demo.risk": "limits, review; can change credit lines",
    "demo.manager": "overview, review, what-if scenarios, all books (no deal/contract writes)",
    "demo.finance": "read-only book views",
    "demo.compliance": "review, decision record, read-only audit log (`PERM:audit.read`); "
    "cannot change credit lines",
    "demo.ops": "Source centre, ingestion runs",
    "demo.originator": "deals: evaluate, routes and cargo bids, contracts",
    "demo.operations": "delivery, nomination/storage planning (`scheduling.optimize`), outages; "
    "records nomination and terminal-step status (nothing is sent)",
    "demo.admin": "users, keys, audit; no commercial data, by design",
}
TESTER_BY_NAME = {row[0]: row for row in TESTERS}

#: The source families the demo's data carries (simulated exchange, ETRM and demo marks
#: map to these families), so each tester reads the demo's prices without the ``*`` scope.
DEMO_SOURCE_FAMILIES = ("DEMO", "ETRM", "EEX", "ICE_OCM", "TRAYPORT")
#: Book scope per tester (security review H1: book isolation is on by default). In a European gas
#: trading house, desk traders (Trader 1 / Trader 2) work across European pipeline and LNG books
#: overseen by the trader lead / management, rather than being artificially siloed into UK-only
#: vs NL-only accounts; enterprise legal-entity barriers (``BOOKS:ENTITY:...``) remain enforced
#: by ``portfolio_scope`` whenever configured. Operations read no books and platform admin nothing
#: commercial; the all-roles tester keeps ``*``.
_ALL_BOOKS = ("BOOKS:*",)
_EUROPE_BOOKS = ("BOOKS:REGION:europe",)
TESTER_SCOPES: dict[str, tuple[str, ...]] = {
    "tester": ("*",),
    "demo.trader": (*DEMO_SOURCE_FAMILIES, *_EUROPE_BOOKS),
    "demo.nl.trader": (*DEMO_SOURCE_FAMILIES, *_EUROPE_BOOKS),
    "demo.analyst": (*DEMO_SOURCE_FAMILIES, *_ALL_BOOKS),
    "demo.risk": (*DEMO_SOURCE_FAMILIES, *_ALL_BOOKS),
    "demo.manager": (*DEMO_SOURCE_FAMILIES, *_ALL_BOOKS),
    "demo.finance": (*DEMO_SOURCE_FAMILIES, *_ALL_BOOKS),
    "demo.compliance": (*DEMO_SOURCE_FAMILIES, *_ALL_BOOKS, "PERM:audit.read"),
    "demo.ops": DEMO_SOURCE_FAMILIES,
    "demo.originator": (*DEMO_SOURCE_FAMILIES, *_ALL_BOOKS),
    "demo.operations": (*DEMO_SOURCE_FAMILIES, *_ALL_BOOKS),
    "demo.admin": (),
}


class StartupError(RuntimeError):
    """A start-up step failed; the message is what the operator reads in the log."""


def log(message: str) -> None:
    print(f"[demo-start] {message}", flush=True)


def configure_environment(environ: dict[str, str] | os._Environ) -> list[str]:
    """Validate and complete the process environment for the demo server.

    Returns the names of the settings this function filled in. Raises
    :class:`StartupError` naming every missing or unusable required variable.
    """

    from eurogas_nexus.db.connection_url import DatabaseUrlError, normalize_database_url

    filled: list[str] = []
    problems: list[str] = []

    raw_url = next(
        (
            environ[name].strip()
            for name in ("RUNTIME_STORE_DATABASE_URL", "DATABASE_URL", "POSTGRES_URI")
            if (environ.get(name) or "").strip()
        ),
        "",
    )
    if not raw_url:
        problems.append(
            "DATABASE_URL (or POSTGRES_URI) is not set: set it to the PostgreSQL "
            "connection URI"
        )
    else:
        try:
            environ["RUNTIME_STORE_DATABASE_URL"] = normalize_database_url(raw_url)
        except DatabaseUrlError as exc:
            problems.append(f"the database URL is unusable: {exc}")

    if not (environ.get("EUROGAS_NEXUS_SECRET_KEY") or "").strip():
        problems.append(
            "EUROGAS_NEXUS_SECRET_KEY is not set: generate one with "
            "python -c \"import base64,os;"
            "print(base64.urlsafe_b64encode(os.urandom(32)).decode())\""
            " and keep it stable (stored provider keys are encrypted with it)"
        )
    password = (environ.get("EUROGAS_NEXUS_DEV_LOGIN_PASSWORD") or "").strip()
    if len(password) < MIN_PASSWORD_LENGTH:
        problems.append(
            "EUROGAS_NEXUS_DEV_LOGIN_PASSWORD (the tester password) is unset or shorter than "
            f"{MIN_PASSWORD_LENGTH} characters: set a random one as a secret"
        )

    environment = (environ.get("EUROGAS_NEXUS_ENV") or "development").strip().lower()
    if environment not in {"development", "test"}:
        problems.append(
            f"EUROGAS_NEXUS_ENV={environment!r}: the demo image runs only as development "
            "(simulated demo data is refused in trial and release)"
        )
    profile = (environ.get("EUROGAS_NEXUS_API_PROFILE") or "demo").strip().lower()
    if profile != "demo":
        problems.append(
            f"EUROGAS_NEXUS_API_PROFILE={profile!r}: the demo image serves the demo profile only"
        )
    try:
        demo_accounts = parse_test_accounts(environ)
    except ValueError as exc:
        problems.append(str(exc))
    else:
        for spec in demo_accounts:
            template = TESTER_BY_NAME.get(spec.template)
            if template is None:
                problems.append(
                    f"EUROGAS_NEXUS_DEMO_TEST_ACCOUNTS: {spec.username} copies unknown tester "
                    f"{spec.template!r}"
                )
            elif "ADMIN" in template[3] and not spec.allow_admin:
                problems.append(
                    f"EUROGAS_NEXUS_DEMO_TEST_ACCOUNTS: {spec.username} would hold the ADMIN "
                    "role; mark it explicitly (name:password:admin)"
                )
    if problems:
        raise StartupError("refusing to start:\n  - " + "\n  - ".join(problems))

    llm_key = any(
        (environ.get(name) or "").strip()
        for name in ("EUROGAS_NEXUS_LLM_API_KEY", "DEEPSEEK_API_KEY")
    )
    defaults = {
        "EUROGAS_NEXUS_ENV": "development",
        "EUROGAS_NEXUS_API_PROFILE": "demo",
        "EUROGAS_NEXUS_DEV_LOGIN_USERNAME": ",".join(TESTER_NAMES),
        # Demo prices value the demo book; every valued response says they are demo prices.
        "EUROGAS_NEXUS_DEMO_MARKS": "true",
        # The simulated intraday exchange feed: "on" (default) or "off", one meaning for the
        # start-up, the feed and the roll-forward. While it quotes it owns today's WD/DA quotes
        # of every hub it quotes (every demo hub) and the hourly roll-forward writes the
        # rest; outside its session, or when off, the roll-forward writes them all
        # (scripts/demo/seed_demo_desk.py, demo_exchange_feed_running).
        "EUROGAS_NEXUS_DEMO_EXCHANGE_FEED": "on",
        # The feed's session on the hosted demo: "24h", a demo-only session that never closes,
        # so the screens move whatever the hour a tester opens them (scripts/demo/
        # exchange_feed.py; real ICE Endex and EEX sessions differ). "exchange" keeps the
        # feed's own default, simulated trading hours 07:00-19:00 CET/CEST.
        "EUROGAS_NEXUS_DEMO_FEED_SESSION": "24h",
        # AI only when the operator supplied a model key.
        "EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED": "true" if llm_key else "false",
        # There is no default model provider (security review M10): the demo names DeepSeek,
        # the provider its operator supplies a key for, and gives WAN reasoning calls room
        # beyond the 3 s on-prem default unless the operator overrides it.
        **(
            {
                "EUROGAS_NEXUS_LLM_BASE_URL": "https://api.deepseek.com",
                "EUROGAS_NEXUS_LLM_PROVIDER_NAME": "DEEPSEEK",
                "EUROGAS_NEXUS_AI_TIMEOUT_SECONDS": "25",
            }
            if llm_key
            else {}
        ),
        "EUROGAS_NEXUS_WEB_CLIENT_DIR": str(ROOT / "web"),
        "EUROGAS_NEXUS_RESEARCH_ARTIFACT_ROOT": "/tmp/eurogas-nexus-snapshots",
        # Default fits a 20-connection managed plan (test_start_public_demo asserts 10..16),
        # while self-hosted Docker Compose overrides this to 16+16 in deploy/demo/compose.yaml.
        "EUROGAS_NEXUS_DB_POOL_SIZE": "10",
        "EUROGAS_NEXUS_DB_MAX_OVERFLOW": "6",
        "EUROGAS_NEXUS_DB_POOL_TIMEOUT": "15",
        # The deployment-token path stays closed in the demo (random token generated below);
        # keep it in service mode so the API starts without a legacy_operator deprecation warning.
        "EUROGAS_NEXUS_PUBLIC_API_TOKEN_MODE": "service",
        # Testers share accounts (several people on demo.trader, each with a few tabs), and the
        # live-stream cap counts per account: one stream per tab, at most 40 per account here.
        # The product default (8) is one person's tabs. Demo profile only.
        "EUROGAS_NEXUS_MAX_STREAMS_PER_PRINCIPAL": "40",
    }
    for name, value in defaults.items():
        if not (environ.get(name) or "").strip():
            environ[name] = value
            filled.append(name)
    if not (environ.get("EUROGAS_NEXUS_PUBLIC_API_TOKEN") or "").strip():
        # The deployment-token path (SDK/CLI) stays closed: a random value no one knows,
        # regenerated at every start and never printed. Browsers sign in instead.
        environ["EUROGAS_NEXUS_PUBLIC_API_TOKEN"] = secrets.token_urlsafe(32)
        filled.append("EUROGAS_NEXUS_PUBLIC_API_TOKEN (random, not shown)")
    return filled


def wait_for_database(timeout_seconds: float) -> None:
    from sqlalchemy import text

    from eurogas_nexus.db.session import get_engine, redact_database_url, resolve_database_url

    url = resolve_database_url()
    engine = get_engine(url, pool_size=1, max_overflow=0)
    deadline = time.monotonic() + timeout_seconds
    last_error = ""
    try:
        while True:
            try:
                with engine.connect() as connection:
                    connection.execute(text("SELECT 1"))
                log(f"database reachable at {redact_database_url(url)}")
                return
            except Exception as exc:  # noqa: BLE001 - reported, then retried
                last_error = f"{exc.__class__.__name__}: {str(exc).splitlines()[0][:200]}"
                if time.monotonic() >= deadline:
                    raise StartupError(
                        f"database not reachable after {timeout_seconds:.0f}s at "
                        f"{redact_database_url(url)} ({last_error})"
                    ) from exc
                time.sleep(2)
    finally:
        engine.dispose()


def run_step(name: str, command: list[str]) -> None:
    """Run one start-up step in its own process, so its memory is returned before serving."""

    started = time.monotonic()
    result = subprocess.run(command, cwd=ROOT, check=False)
    elapsed = time.monotonic() - started
    if result.returncode != 0:
        raise StartupError(f"{name} failed (exit {result.returncode}); see the lines above")
    log(f"{name} done in {elapsed:.1f}s")


def last_seed_token(session) -> str | None:
    """Return the reset token recorded at the last demo seed, or ``None`` if never seeded."""

    from eurogas_nexus.db.models import TradingBookRecord
    from eurogas_nexus.db.models.observation import AuditEventRecord

    row = (
        session.query(AuditEventRecord)
        .filter(AuditEventRecord.action == SEED_ACTION)
        .order_by(AuditEventRecord.event_ts_utc.desc())
        .first()
    )
    if row is not None:
        return row.detail.partition("reset_token=")[2]
    # Seeded before this script recorded its marker (e.g. by hand): treat as seeded.
    if session.get(TradingBookRecord, "demo-uk-nbp") is not None:
        return ""
    return None


def last_failed_token(session) -> str | None:
    """The reset token of the newest seed that failed, or ``None`` if none did.

    A failed re-seed is recorded so that a restart with the same token serves instead of
    seeding (and failing) again; a new token is a new request and retries.
    """

    from eurogas_nexus.db.models.observation import AuditEventRecord

    row = (
        session.query(AuditEventRecord)
        .filter(AuditEventRecord.action == SEED_FAILED_ACTION)
        .order_by(AuditEventRecord.event_ts_utc.desc())
        .first()
    )
    return None if row is None else row.detail.partition("reset_token=")[2].partition(";")[0]


def record_seed_failure(session, token: str, reason: str) -> None:
    from eurogas_nexus.db.models.observation import AuditEventRecord

    session.add(
        AuditEventRecord(
            event_id=f"demo-seed-failed-{secrets.token_hex(8)}",
            event_type="governance.demo",
            severity="error",
            principal="demo-seed",
            action=SEED_FAILED_ACTION,
            resource="demo_desk",
            outcome="failure",
            detail=f"reset_token={token}; reason={reason}",
            event_ts_utc=datetime.now(UTC),
            source_system="demo-start",
            human_review_required=True,
        )
    )


def record_seed(session, token: str, reason: str) -> None:
    from eurogas_nexus.db.models.observation import AuditEventRecord

    session.add(
        AuditEventRecord(
            event_id=f"demo-seed-{secrets.token_hex(8)}",
            event_type="governance.demo",
            severity="info",
            principal="demo-seed",
            action=SEED_ACTION,
            resource="demo_desk",
            outcome="success",
            detail=f"reason={reason}; reset_token={token}",
            event_ts_utc=datetime.now(UTC),
            source_system="demo-start",
            human_review_required=False,
        )
    )


def ensure_testers(session, *, reapply: bool) -> tuple[int, int]:
    """Create missing tester identities; on a reset, restore every tester's definition."""

    from eurogas_nexus.db.models import IdentityPrincipalRecord
    from eurogas_nexus.db.repositories.identity import create_identity_principal

    created = restored = 0
    now = datetime.now(UTC)
    for name, display, role, roles, functions, office in TESTERS:
        row = (
            session.query(IdentityPrincipalRecord)
            .filter(IdentityPrincipalRecord.name == name)
            .one_or_none()
        )
        scopes = sorted(TESTER_SCOPES[name])
        if row is None:
            row = create_identity_principal(
                session, name=name, display_name=display, role=role, data_scopes=scopes,
                now_utc=now,
            )
            created += 1
        elif reapply:
            restored += 1
        else:
            # Data scopes follow the code on every start (security review H1).
            if sorted(row.data_scopes or []) != scopes:
                row.data_scopes = scopes
                row.updated_at_utc = now
            continue
        row.display_name = display
        row.role = role
        row.roles = list(roles)
        row.job_functions = list(functions)
        row.office = office
        row.status = "ACTIVE"
        row.data_scopes = scopes
        row.updated_at_utc = now
    session.flush()
    return created, restored


def parse_test_accounts(environ) -> list:
    """The demo test accounts the setting lists (none when unset); ValueError when malformed."""

    from eurogas_nexus.application.local_accounts import DEMO_TEST_ACCOUNTS_ENV, parse_demo_accounts

    return parse_demo_accounts(environ.get(DEMO_TEST_ACCOUNTS_ENV) or "")


def ensure_test_accounts(session, *, reapply: bool) -> tuple[list[str], list[str]]:
    """Create or refresh the listed demo test accounts; disable those no longer listed.

    Each copies the roles, job functions and office of the demo tester it names (test_trader
    -> demo.trader, ...). Returns (listed names, disabled names).
    """

    from eurogas_nexus.application import local_accounts

    specs = parse_test_accounts(os.environ)
    for spec in specs:
        _name, display, _role, roles, functions, office = TESTER_BY_NAME[spec.template]
        local_accounts.ensure_demo_account(
            session,
            spec,
            display_name=f"Test {display[:1].lower()}{display[1:]}",
            grants=local_accounts.AccountGrants(
                roles=tuple(roles),
                data_scopes=TESTER_SCOPES[spec.template],
                job_functions=tuple(functions),
                office=office,
            ),
            reapply=reapply,
        )
    disabled = local_accounts.disable_unlisted_demo_accounts(
        session, {spec.username for spec in specs}
    )
    return [spec.username for spec in specs], disabled


def mark_setup_configured(session) -> None:
    """The demo profile configures the open-data steps from its environment: say so once.

    The first-run setup flow is then not shown at sign-in; Admin -> Access -> Setup still
    opens it. An administrator's own later choice (completed, dismissed) is kept.
    """

    from eurogas_nexus.application import first_run_setup

    if first_run_setup.setup_state(session)["status"] in {"completed", "dismissed"}:
        return
    first_run_setup.update_setup_state(
        session, status="completed", step=None, actor="demo-start", configured_by="demo_profile"
    )
    log("first-run setup: configured by the demo profile")


def prepare_database() -> None:
    from eurogas_nexus.db.session import get_session_factory

    python = sys.executable
    # The demo upgrades at start (EUROGAS_NEXUS_AUTO_MIGRATE, on outside trial and release)
    # through the same gated command as production: timeouts set, audited as auto-migrate.
    run_step(
        "database upgrade (auto-migrate)",
        [python, "scripts/ops/upgrade_database.py", "on-start"],
    )
    run_step(
        "reference network bundle",
        [python, "scripts/ops/seed_reference_network.py"],
    )

    token = (os.environ.get("EUROGAS_NEXUS_DEMO_RESET_TOKEN") or "").strip()
    factory = get_session_factory()
    with factory() as session:
        previous = last_seed_token(session)
    if previous is None:
        reason = "empty store"
    elif token and token != previous:
        reason = "reset token changed"
    else:
        reason = ""
    if reason == "reset token changed":
        with factory() as session:
            failed = last_failed_token(session)
        if failed is not None and failed == token:
            log("WARNING: the re-seed requested by this EUROGAS_NEXUS_DEMO_RESET_TOKEN already "
                "failed and is NOT retried; serving the existing data. Fix the cause shown in "
                "the earlier log, then change the token to retry.")
            reason = ""
    if reason:
        log(f"seeding the demo desk ({reason})")
        # The marker below is written only after the seed succeeds. On an EMPTY store a failed
        # seed is FATAL before uvicorn is exec'd (nothing to serve; the next start seeds
        # again). On a store that already holds data a failed re-seed is terminal but serving:
        # see the handler below.
        try:
            run_step("demo desk seed", [python, "scripts/demo/seed_demo_desk.py"])
        except StartupError as exc:
            if previous is None:
                raise  # an empty store has nothing to serve; a restart seeds again
            # Serving the previous data beats a restart loop that takes the whole demo down
            # (2026-12-14): the seed rolled back its rewrite, so the store is what it was
            # (the batched series clear may have emptied the simulated series; the
            # roll-forward below writes them again). The failure is recorded under this
            # token, so a restart serves instead of repeating it.
            log(f"WARNING: {'=' * 60}")
            log(f"WARNING: THE DEMO RE-SEED DID NOT HAPPEN ({exc}).")
            log("WARNING: serving the EXISTING demo data. Read the seed error above (it names "
                "the blocking constraint and table), fix it, then change "
                "EUROGAS_NEXUS_DEMO_RESET_TOKEN to retry.")
            log(f"WARNING: {'=' * 60}")
            with factory() as session:
                record_seed_failure(session, token, reason)
                session.commit()
            reason = ""
            run_step(
                "demo series roll-forward",
                [python, "scripts/demo/seed_demo_desk.py", "--roll-forward"],
            )
    else:
        log("demo desk already seeded; testers' changes kept (change "
            "EUROGAS_NEXUS_DEMO_RESET_TOKEN to re-seed)")
        run_step(
            "demo series roll-forward",
            [python, "scripts/demo/seed_demo_desk.py", "--roll-forward"],
        )
    with factory() as session:
        created, restored = ensure_testers(session, reapply=bool(reason))
        if reason:
            record_seed(session, token, reason)
        session.commit()
    log(
        f"tester identities: {created} created, {restored} restored, "
        f"{len(TESTERS) - created - restored} kept ({', '.join(TESTER_NAMES)})"
    )
    with factory() as session:
        listed, disabled = ensure_test_accounts(session, reapply=bool(reason))
        session.commit()
    with factory() as session:
        mark_setup_configured(session)
        session.commit()
    if listed:
        log(
            "WARNING: demo test accounts with a weak shared password are enabled: "
            f"{', '.join(listed)} (EUROGAS_NEXUS_DEMO_TEST_ACCOUNTS; a demo server only)"
        )
    if disabled:
        log(f"demo test accounts no longer listed, disabled: {', '.join(disabled)}")


def live_sources_enabled() -> bool:
    """``on``/``off`` as set; ``auto`` (default) is on when a public-source key is present."""

    setting = (os.environ.get("EUROGAS_NEXUS_DEMO_LIVE_SOURCES") or "auto").strip().lower()
    if setting in {"on", "true", "1", "yes"}:
        return True
    if setting in {"off", "false", "0", "no"}:
        return False
    return any((os.environ.get(name) or "").strip() for name in PUBLIC_SOURCE_KEYS)


def _int_setting(name: str, default: int, *, low: int, high: int) -> int:
    try:
        value = int((os.environ.get(name) or "").strip() or default)
    except ValueError:
        value = default
    return max(low, min(high, value))


def start_background_refresh() -> None:
    """Spawn the live-source refresher; it outlives this process image (exec keeps the PID)."""

    subprocess.Popen(  # noqa: S603 - fixed command, this interpreter and this script
        [sys.executable, str(Path(__file__).resolve()), "refresh-loop"],
        cwd=ROOT,
        start_new_session=True,
    )
    log("live public sources on: catch-up starts in the background once the server answers")


#: The demo's own events (the fictional outages, the alerts they and the demo book raise) are
#: refreshed hourly: an item is news on the situational strip for six hours after it happens.
DEMO_EVENTS_INTERVAL_SECONDS = 3600


def monitoring_command() -> list[str]:
    """One monitoring scan, as the production worker runs it; no model call unless AI is on.

    Enrichment runs only under a named service identity (owner decision D7). The demo turns
    the model provider on by default but provisions no ``EUROGAS_NEXUS_WORKER_PRINCIPAL``,
    so every hourly scan printed ``degraded ... service_principal_not_configured`` (demo log,
    2026-11-26): a configuration the demo itself chose, reported as a fault. Enrichment is
    asked for only when both are set.
    """

    command = [sys.executable, "scripts/ops/run_monitoring_worker.py", "--once"]
    provider_on = (
        (os.environ.get("EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED") or "").lower() == "true"
    )
    if not provider_on or not (os.environ.get("EUROGAS_NEXUS_WORKER_PRINCIPAL") or "").strip():
        command.append("--no-llm")
    return command


def scan_alerts() -> None:
    """Raise the alerts the demo desk warrants (outages, limits); a failure never stops start-up."""

    started = time.monotonic()
    result = subprocess.run(monitoring_command(), cwd=ROOT, check=False)  # noqa: S603
    outcome = "done" if result.returncode == 0 else f"failed (exit {result.returncode})"
    log(f"monitoring scan {outcome} in {time.monotonic() - started:.1f}s")


def start_demo_events() -> None:
    """Spawn the hourly demo-events loop (roll the demo events forward, then scan for alerts)."""

    subprocess.Popen(  # noqa: S603 - fixed command, this interpreter and this script
        [sys.executable, str(Path(__file__).resolve()), "demo-events"],
        cwd=ROOT,
        start_new_session=True,
    )
    log("demo events: rolled forward and scanned for alerts every hour")


def start_exchange_feed() -> None:
    """Spawn the demo exchange feed (a simulated live screen: quotes, prints, session statistics).

    Every demo hub the tick intake accepts, WD, DA, WE and the front month, quarter and season
    every 1-5 seconds and the rest of the curve with them, written through the tick ingestion a
    licensed feed adapter uses, in the session ``EUROGAS_NEXUS_DEMO_FEED_SESSION`` names
    (``24h`` here by default, a demo-only session; ``exchange``: 07:00-19:00 CET/CEST). It keeps
    every quote of the last hour, one per instrument per ten minutes for 48 hours, and holds an
    advisory lock so a second start never runs two. ``EUROGAS_NEXUS_DEMO_EXCHANGE_FEED=off``
    disables it (the roll-forward then writes the day's prompt snapshot). Demo image only.
    """

    if (os.environ.get("EUROGAS_NEXUS_DEMO_EXCHANGE_FEED") or "on").strip().lower() in {
        "off", "false", "0", "no"}:
        log("demo exchange feed: off (EUROGAS_NEXUS_DEMO_EXCHANGE_FEED)")
        return
    subprocess.Popen(  # noqa: S603 - fixed command, this interpreter and this script
        [sys.executable, "scripts/demo/exchange_feed.py", "--continuous"],
        cwd=ROOT,
        start_new_session=True,
    )
    session = (os.environ.get("EUROGAS_NEXUS_DEMO_FEED_SESSION") or "exchange").strip().lower()
    hours = ("24-hour demo session (real ICE Endex/EEX sessions differ)"
             if session in {"24h", "24", "24-hour", "always", "continuous"}
             else "07:00-19:00 CET/CEST")
    log(f"demo exchange feed: simulated live screen of every demo hub, {hours}, 48 h kept")


def start_market_events() -> None:
    """Spawn the demo's own market-event loop: capture, deliver, re-plan, every few seconds.

    The scheduler delivers market events only at the end of an iteration, behind source
    ingestion and back-fills that can take hours; without this loop the plan the desk reads
    (``/api/desk/whole-book``) would stay as old as the last finished iteration.
    """

    subprocess.Popen(  # noqa: S603 - fixed command, this interpreter and this script
        [sys.executable, str(Path(__file__).resolve()), "market-events-loop"],
        cwd=ROOT,
        start_new_session=True,
    )
    log("market events: captured, delivered and the book re-planned every few seconds")


def market_events_tick(session_factory, now: datetime) -> dict:
    """One pass: capture price, FX, outage and desk changes, deliver them, and build the
    whole-book plan if none is stored. Never raises (the loop keeps running)."""

    from eurogas_nexus.application import market_event_capture, market_events

    report: dict = {}
    try:
        with session_factory() as session:
            report["captured"] = market_event_capture.capture(session, now_utc=now)["published"]
            session.commit()
        batches = market_events.drain(session_factory, now_utc=now)
        report["processed"] = sum(batch.get("processed", 0) for batch in batches)
        with session_factory() as session:
            from eurogas_nexus.application import whole_book_run

            if whole_book_run.latest(session) is None:
                report["first_plan"] = whole_book_run.rerun(
                    session, trigger="demo start", now=now
                )
                session.commit()
    except Exception as exc:  # noqa: BLE001 - the loop keeps running; the next tick retries
        report["failed"] = exc.__class__.__name__
    return report


def sleep_wall(seconds: float, *, clock=lambda: datetime.now(UTC), nap=time.sleep,
               slice_seconds: float = 60.0) -> None:
    """Sleep ``seconds`` of wall-clock time, in slices, and return as soon as the wall clock
    says the time is up.

    The hosted sandbox suspends the machine when idle and resumes it later; a plain
    ``time.sleep`` counts monotonic time, which a suspend may or may not have advanced, so a
    six-hour loop could wake late by the length of the pause (or a day-long pause could leave
    the next hourly roll hours away). Measured on the wall clock, a loop due during the pause
    runs within one slice of the resume.
    """

    end = clock() + timedelta(seconds=seconds)
    while True:
        left = (end - clock()).total_seconds()
        if left <= 0:
            return
        nap(min(left, slice_seconds))


def market_events_loop(*, iterations: int | None = None, sleeper=time.sleep,
                       clock=lambda: datetime.now(UTC)) -> int:
    """Background: deliver market events every ``EUROGAS_NEXUS_DEMO_MARKET_EVENTS_SECONDS``
    (15 s; the outbox claims deliveries with SKIP LOCKED, so the scheduler's own drain and this
    one never take the same delivery).

    Each pass reads the wall clock afresh: after a suspend the first pass is stamped now (one
    pass, never a replay of the missed ones), and the book's digest, which holds the cut-offs
    the clock has passed (``whole_book_run.book_event``), re-plans the book if a gas day closed
    during the pause."""

    try:
        os.nice(5)
    except OSError:
        pass
    from eurogas_nexus.db.session import get_session_factory

    interval = _int_setting("EUROGAS_NEXUS_DEMO_MARKET_EVENTS_SECONDS", 15, low=5, high=300)
    session_factory = get_session_factory()
    done = 0
    while iterations is None or done < iterations:
        started = time.monotonic()
        report = market_events_tick(session_factory, clock())
        if report.get("failed") or report.get("first_plan"):
            log(f"market events: {report}")
        done += 1
        if iterations is None or done < iterations:
            sleeper(max(1.0, interval - (time.monotonic() - started)))
    return 0


def demo_events_loop() -> int:
    """Background: keep the demo's events current so a demo opened any day shows live items."""

    try:
        os.nice(10)
    except OSError:
        pass
    while True:
        sleep_wall(DEMO_EVENTS_INTERVAL_SECONDS)
        demo_events_round()


def demo_events_round() -> bool:
    """One hourly round: roll the demo forward (the daily closes of every gas day that has
    ended, the book, the board), say what it wrote, then scan for alerts.

    The roll's own summary is logged (closes written, book changes), and a failed roll its
    last error lines, so a demo whose price history stops growing says why (live demo,
    14 Dec 2026: no close after the start, and the log held only an exit code).
    """

    roll = subprocess.run(  # noqa: S603 - fixed command
        [sys.executable, "scripts/demo/seed_demo_desk.py", "--roll-forward"], cwd=ROOT,
        check=False, capture_output=True, text=True,
    )
    lines = [line for line in (roll.stdout or "").splitlines() if line.strip()]
    if roll.returncode != 0:
        tail = " | ".join((roll.stderr or "").strip().splitlines()[-3:])[:600]
        log(f"demo roll-forward failed (exit {roll.returncode}); retried in an hour: {tail}")
    else:
        summary = next((line for line in lines if line.startswith("Demo desk rolled forward")),
                       "demo roll-forward done")
        log(summary[:600])
    scan_alerts()
    return roll.returncode == 0


def start_housekeeping() -> None:
    """Spawn the demo's disk housekeeping loop (it never stops the demo if it fails)."""

    subprocess.Popen(  # noqa: S603 - fixed command, this interpreter and this script
        [sys.executable, str(Path(__file__).resolve()), "housekeeping-loop"],
        cwd=ROOT,
        start_new_session=True,
    )
    log("housekeeping: after the seed and first catch-up, then every 6 hours")


#: The demo's own clean-up cadence (``scripts/demo/demo_housekeeping.py``).
DEMO_HOUSEKEEPING_INTERVAL_SECONDS = 6 * 3600
#: How long the first run waits for the first public-source catch-up round to finish.
DEMO_HOUSEKEEPING_CATCH_UP_WAIT_SECONDS = 3600


def _catch_up_round_seen(within_seconds: float = 7200.0) -> bool:
    """Whether a catch-up round finished recently (its audit event is written at the end)."""

    from eurogas_nexus.db.models.observation import AuditEventRecord
    from eurogas_nexus.db.session import get_session_factory

    since = datetime.now(UTC) - timedelta(seconds=within_seconds)
    with get_session_factory()() as session:
        return (
            session.query(AuditEventRecord)
            .filter(
                AuditEventRecord.action == CATCH_UP_ACTION,
                AuditEventRecord.event_ts_utc >= since,
            )
            .first()
            is not None
        )


def housekeeping_loop() -> int:
    """Background: run the demo clean-up after start-up, then every six hours."""

    try:
        os.nice(10)  # the API keeps the CPU first on a small instance
    except OSError:
        pass
    port = (os.environ.get("PORT") or "8080").strip()
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(  # noqa: S310 - loopback health probe
                f"http://127.0.0.1:{port}/api/health/live", timeout=3
            ):
                break
        except OSError:
            time.sleep(5)
    if live_sources_enabled():
        # The seed has run; wait for the first catch-up so the job does not compete with it.
        wait_until = time.monotonic() + DEMO_HOUSEKEEPING_CATCH_UP_WAIT_SECONDS
        seen = False
        while time.monotonic() < wait_until:
            try:
                seen = _catch_up_round_seen()
            except Exception as exc:  # noqa: BLE001 - a failed check never stops the loop
                log(f"housekeeping: catch-up check failed ({exc.__class__.__name__})")
            if seen:
                break
            time.sleep(30)
        if not seen:
            log(
                "housekeeping: no catch-up round finished within "
                f"{DEMO_HOUSEKEEPING_CATCH_UP_WAIT_SECONDS // 60} minutes; running now"
            )
    while True:
        try:
            result = subprocess.run(  # noqa: S603 - fixed command
                [sys.executable, "scripts/demo/demo_housekeeping.py"], cwd=ROOT, check=False
            )
            if result.returncode == 0:
                outcome = "done"
            elif result.returncode == 3:
                outcome = "skipped (another run holds the lock)"
            else:
                outcome = f"failed (exit {result.returncode})"
        except Exception as exc:  # noqa: BLE001 - housekeeping never stops the demo
            outcome = f"failed ({exc.__class__.__name__})"
        log(f"housekeeping {outcome}; next run in {DEMO_HOUSEKEEPING_INTERVAL_SECONDS // 3600}h")
        sleep_wall(DEMO_HOUSEKEEPING_INTERVAL_SECONDS)


def serve() -> int:
    started = time.monotonic()
    filled = configure_environment(os.environ)
    if filled:
        log("defaults applied: " + ", ".join(filled))
    wait_for_database(float(os.environ.get("DEMO_DB_WAIT_SECONDS") or 90))
    prepare_database()
    # After the seed (prepare_database) and, when live sources are on, after the first catch-up
    # round; the loop waits for that itself. A failure is logged and never stops the demo.
    start_housekeeping()
    scan_alerts()
    start_demo_events()
    start_exchange_feed()
    start_market_events()
    port = (os.environ.get("PORT") or "8080").strip()
    if live_sources_enabled():
        start_background_refresh()
    else:
        log("live public sources off (no public-source key set); demo data only")
    log(f"start-up steps finished in {time.monotonic() - started:.1f}s; serving on port {port}")
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "apps.api.main:app",
        "--host",
        "0.0.0.0",
        "--port",
        port,
        "--workers",
        "1",
        "--no-server-header",
    ]
    os.chdir(ROOT)
    os.execv(sys.executable, command)
    return 0  # pragma: no cover - execv does not return


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _succeeded_keys(detail: str) -> set[str]:
    """Step keys a round's audit detail lists as succeeded (``ok=ecb,entsog``)."""

    match = re.search(r"(?:^|; )ok=([^;]*)", detail or "")
    return {key for key in (match.group(1).split(",") if match else ()) if key}


def catch_up_window_days(session, now: datetime, max_days: int, key: str | None = None) -> int:
    """Days to read: since the last successful round, at least 1, at most ``max_days``.

    With ``key``, a round counts as successful for that step when the step succeeded in it,
    so a step that failed for an upstream reason (rate limit, reset, outage) reads its whole
    gap again at the next refresh while the steps that worked read only theirs.
    """

    from eurogas_nexus.db.models.observation import AuditEventRecord

    query = (
        session.query(AuditEventRecord)
        .filter(AuditEventRecord.action == CATCH_UP_ACTION)
        .order_by(AuditEventRecord.event_ts_utc.desc())
    )
    last = None
    for row in query.limit(500):
        if row.outcome == "success" or (key is not None and key in _succeeded_keys(row.detail)):
            last = _aware(row.event_ts_utc)
            break
    if last is None:
        return max_days
    gap = (now - last) / timedelta(days=1)
    return max(1, min(max_days, int(gap) + 1))


class CatchUpStep(NamedTuple):
    """One ingestion command of a round: ``key`` tracks its own last success."""

    key: str
    name: str
    command: list[str]


#: Per-step reading window in days: (at least, at most). The lower bound is the window the
#: product's own scheduler reads for that source (``scripts/ops/run_dataops_scheduler.py``,
#: docs/operations/PRODUCTION_SOURCE_OPERATIONS.md), so a 6-hourly demo round re-reads the
#: same revisions the scheduler would; the upper bound is the script's own limit or what a
#: round can read in a few minutes.
STEP_WINDOWS: dict[str, tuple[int, int]] = {
    "gie": (30, 365),  # newest N gas days per product and country (--limit)
    "national-gas-supply": (5, 30),  # script limit 1..30
    "national-gas-demand": (8, 31),  # provider window limit 31
    "elexon": (2, 7),  # three requests a settlement day
    # Four zones, three documents, one request each: a month-long document timed out (30 s
    # read timeout) through a slow link, a week took about 4 minutes in all.
    "entsoe": (7, 7),
    "eia": (14, 365),
    "rates": (10, 365),
    "remit-iip": (2, 30),  # page bound: about one page of 50 per day
    "entsog-umm": (7, 365),  # the whole dataset is read; the window selects publications
}
#: ENTSOG reads in windows of at most a week, the scheduler's measured complete read
#: (flows about 6,800 records, capacity about 12,200, within the transport's 50 x 1,000).
#: The newest week carries flows, capacity and the reference refresh (at most daily);
#: older weeks of a catch-up carry flows only.
ENTSOG_WEEK = 7
ENTSOG_BOUNDS = (
    "--limit", "50000", "--entsog-page-size", "1000", "--entsog-max-pages", "50",
)


def _window(key: str, days: int) -> int:
    low, high = STEP_WINDOWS[key]
    return max(low, min(high, days))


def _has(environ, *names: str) -> bool:
    return any((environ.get(name) or "").strip() for name in names)


def catch_up_steps(
    days: int, now: datetime, environ=os.environ, windows: dict[str, int] | None = None
) -> list[CatchUpStep]:
    """The ingestion commands of one round, each through the source's own window option.

    ``days`` is the round's gap; ``windows`` may give a step key its own gap (a step that
    failed last round). Keyed sources run only with their key. The commands and read bounds
    are the ones the product's scheduler runs on a real store.
    """

    python = sys.executable
    ingest = [python, "scripts/ops/ingest_public_sources.py", "--json"]

    def gap(key: str) -> int:
        return (windows or {}).get(key, days)

    def script(name: str, *args: str) -> list[str]:
        return [python, f"scripts/ops/{name}", *args]

    anchor = now.replace(microsecond=0).isoformat()
    steps = [
        CatchUpStep("ecb", "ECB reference rates", [*ingest, "--source", "ecb", "--ecb-history"]),
        CatchUpStep(
            "entsog",
            f"ENTSOG reference, tariffs, flows and capacity ({ENTSOG_WEEK} gas days)",
            [*ingest, *ENTSOG_BOUNDS, "--source", "entsog-reference", "--source", "entsog",
             "--source", "entsog-capacity", "--entsog-reference-max-age-hours", "24",
             "--source", "entsog-tariffs", "--entsog-tariffs-max-age-hours", "24",
             "--entsog-lookback-gas-days", str(ENTSOG_WEEK), "--entsog-window-anchor", anchor],
        ),
    ]
    # GIE's outage platform first: it shares the GIE key's rate limit with AGSI/ALSI, and a
    # storage catch-up of many gas days just before it left the outage read refused (demo,
    # 2026-11-26: 7 pages read, the 8th refused for 15 minutes).
    if _has(environ, "GIE_API_KEY", "GIE_API_KEY_FILE"):
        window = _window("remit-iip", gap("remit-iip"))
        steps.append(CatchUpStep("remit-iip", f"GIE REMIT storage and LNG outages ({window} days)",
                                 script("ingest_remit_iip.py", "--commit", "--json",
                                        "--days", str(window))))
    if _has(environ, "GIE_API_KEY", "GIE_API_KEY_FILE"):
        limit = _window("gie", gap("gie"))
        steps.append(CatchUpStep(
            "gie", f"GIE AGSI storage and ALSI LNG ({limit} gas days)",
            [*ingest, "--source", "gie-agsi", "--source", "gie-alsi", "--limit", str(limit),
             "--gie-country", "nwe"],
        ))
    for key, name, command in (
        ("national-gas-supply", "National Gas GB storage and LNG",
         ("ingest_national_gas_supply.py", "--commit", "--json")),
        ("national-gas-demand", "National Gas GB demand",
         ("ingest_national_gas_demand.py", "--json")),
        ("elexon", "Elexon GB power", ("ingest_power_gb.py", "--commit", "--json")),
    ):
        window = _window(key, gap(key))
        steps.append(CatchUpStep(key, f"{name} ({window} days)",
                                 script(*command, "--days", str(window))))
    if _has(environ, "ENTSOE_SECURITY_TOKEN"):
        window = _window("entsoe", gap("entsoe"))
        steps.append(CatchUpStep("entsoe", f"ENTSO-E power ({window} days)",
                                 script("ingest_power.py", "--commit", "--json",
                                        "--days", str(window))))
    if _has(environ, "EIA_API_KEY"):
        window = _window("eia", gap("eia"))
        steps.append(CatchUpStep("eia", f"EIA Henry Hub ({window} days)",
                                 script("ingest_eia.py", "--json", "--days", str(window))))
    for benchmark in ("SONIA", "ESTR", "SOFR"):
        key = f"rates-{benchmark.lower()}"
        window = _window("rates", gap(key))
        steps.append(CatchUpStep(
            key, f"{benchmark} benchmark rate ({window} days)",
            script("ingest_interest_rates.py", "--json", "--benchmark", benchmark,
                   "--days", str(window)),
        ))
    window = _window("entsog-umm", gap("entsog-umm"))
    steps.append(CatchUpStep("entsog-umm", f"ENTSOG REMIT transmission outages ({window} days)",
                             script("ingest_remit_entsog.py", "--commit", "--json",
                                    "--days", str(window))))
    # The simulated fundamentals a real source now covers go, so no series mixes the two.
    steps.append(CatchUpStep(
        "replace-simulated", "simulated series now covered by real data (rows removed)",
        [python, "scripts/demo/seed_demo_desk.py", "--retire-simulated"],
    ))
    # Older ENTSOG weeks last: the longest reads, and the pages above do not wait for them.
    history = gap("entsog-history")
    if history > ENTSOG_WEEK:
        current = now.astimezone(UTC).date()
        end = current - timedelta(days=ENTSOG_WEEK)
        first = current - timedelta(days=history)
        while end > first:
            start = max(first, end - timedelta(days=ENTSOG_WEEK))
            steps.append(CatchUpStep(
                "entsog-history", f"ENTSOG flows {start.isoformat()} to {end.isoformat()}",
                [*ingest, *ENTSOG_BOUNDS, "--source", "entsog",
                 "--entsog-from", start.isoformat(), "--entsog-to", end.isoformat()],
            ))
            end = start
    return steps


def _report_summary(stdout: str) -> tuple[bool | None, str]:
    """``(ok, one-line counts)`` from a step's JSON report (the scheduler's report shape)."""

    # The whole output (an indented report), else the last line that is a JSON object (a
    # one-line report after progress lines).
    candidates = [(stdout or "").strip(), *reversed((stdout or "").strip().splitlines())]
    report = None
    for text in candidates:
        try:
            value = json.loads(text)
        except ValueError:
            continue
        if isinstance(value, dict):
            report = value
            break
    if report is None:
        return None, ""
    sources = report.get("sources") if isinstance(report.get("sources"), dict) else {}
    totals = {"records": 0, "inserted": 0, "updated": 0, "revised": 0}
    notes = []
    for name, detail in sources.items():
        if not isinstance(detail, dict):
            continue
        for field in totals:
            value = detail.get(field)
            if isinstance(value, int) and not isinstance(value, bool):
                totals[field] += value
        if detail.get("status") == "skipped_fresh":
            notes.append(f"{name} fresh, not re-read")
    codes = sorted({
        str(failure.get("code"))
        for failure in report.get("failures") or []
        if isinstance(failure, dict) and failure.get("code")
    })
    text = ", ".join(f"{field} {value}" for field, value in totals.items() if value or
                     field == "records")
    if notes:
        text += "; " + "; ".join(notes)
    if codes:
        text += "; failures: " + ",".join(codes)
    return report.get("ok") is not False and not codes, text


def _partial_read(stdout: str) -> str | None:
    """For a step that stopped early but kept the newest rows (``failures[].partial`` with
    rows stored): how far back it read, else ``None``."""

    for text in [(stdout or "").strip(), *reversed((stdout or "").strip().splitlines())]:
        try:
            report = json.loads(text)
        except ValueError:
            continue
        if not isinstance(report, dict):
            continue
        sources = report.get("sources") if isinstance(report.get("sources"), dict) else {}
        stored = sum(
            int(detail.get("inserted") or 0) + int(detail.get("updated") or 0)
            + int(detail.get("unchanged") or 0)
            for detail in sources.values() if isinstance(detail, dict)
        )
        for failure in report.get("failures") or []:
            if isinstance(failure, dict) and failure.get("partial") and stored:
                return str(failure.get("read_back_to") or "unknown")
        return None
    return None


def run_catch_up_step(step: CatchUpStep) -> bool | str:
    """Run one step in its own process and log one line: what it stored, or why it failed.

    Returns True, False, or ``"partial"`` for a read that stopped early (a rate limit) after
    storing the newest rows. A partial read counts as the step's good round, so the next
    round reads only the gap since it: counting it as failed kept the window at its maximum
    and every round re-read the same newest pages into the same limit (GIE IIP on the demo,
    2026-11-26: 30 days, 7 pages, refused, 1,841 s, every round). What it did not read is
    logged once, never passed off as covered.
    """

    started = time.monotonic()
    result = subprocess.run(step.command, cwd=ROOT, check=False, capture_output=True, text=True)
    elapsed = time.monotonic() - started
    ok, summary = _report_summary(result.stdout)
    succeeded = result.returncode == 0 and ok is not False
    read_back_to = None if succeeded else _partial_read(result.stdout)
    if read_back_to is not None:
        log(f"catch-up {step.name}: partial in {elapsed:.0f}s ({summary}); newest kept, "
            f"submissions before {read_back_to} in the window were not read")
        return "partial"
    if succeeded:
        log(f"catch-up {step.name}: ok in {elapsed:.0f}s ({summary or 'no report'})")
    else:
        # The counts, and the first reason the step itself printed (never a secret: the
        # ingest scripts report references, not URLs with keys).
        reasons = [
            line.strip() for line in (result.stderr or "").splitlines()
            if "Error" in line or "error" in line
        ]
        tail = (reasons or (result.stderr or "").strip().splitlines()[-1:] or [""])[0][:200]
        why = "; ".join(part for part in (summary, tail) if part) or "no output"
        log(f"catch-up {step.name}: failed (exit {result.returncode}) in {elapsed:.0f}s ({why})")
    return succeeded


#: Certification-gated public sources: (system, certify --source, credential variables).
CERTIFIED_SOURCES = (("ENTSOG", "entsog", ()), ("GIE", "gie", ("GIE_API_KEY", "GIE_API_KEY_FILE")))
#: Renew a demo certification this long before it expires (the record is valid 90 days).
CERTIFICATION_RENEW_DAYS = 7
CERTIFICATION_REASON = (
    "demo profile: approved by the demo start-up because the operator turned live public "
    "sources on for this demo (EUROGAS_NEXUS_API_PROFILE=demo)"
)


def certification_due(session, system: str, now: datetime) -> str | None:
    """Why ``system`` needs a (re)certification now, or ``None`` when its record is current."""

    from eurogas_nexus.db.repositories.certification import latest_certification
    from eurogas_nexus.domain.ingestion.certification import certification_gate

    record = latest_certification(session, system)
    if record is None:
        return "no certification record"
    gate = certification_gate(system, stage=record.get("stage", ""), checks=record.get("checks"))
    if not gate.allows_live:
        return f"gate {gate.reason}"
    expires = record.get("expires_at_utc")
    if expires and _aware(datetime.fromisoformat(expires)) - now < timedelta(
        days=CERTIFICATION_RENEW_DAYS
    ):
        return f"expires {expires[:10]}"
    return None


def certify_public_sources(factory, now: datetime, environ=os.environ) -> None:
    """The product's public-source approval, run as a demo-profile action.

    ENTSOG and GIE are read only after an administrator approved them (the fail-closed
    ingestion gate). A customer administrator approves on Admin -> Connectors or with
    ``scripts/ops/approve_public_source.py``; the demo runs that same command at start-up,
    because the operator who turned live sources on for the demo (a key in ``.env`` or
    ``EUROGAS_NEXUS_DEMO_LIVE_SOURCES=on``) asked for them. It is recorded as the demo actor
    ``demo-start`` with the demo reason, audited (``source.approval`` from the product and
    ``demo.certify`` from the demo), and runs the same bounded live validation. The gate is
    not changed, and nothing here is in the customer image.
    """

    from eurogas_nexus.db.models.observation import AuditEventRecord

    for system, source, keys in CERTIFIED_SOURCES:
        if keys and not _has(environ, *keys):
            continue
        with factory() as session:
            reason = certification_due(session, system, now)
        if reason is None:
            log(f"catch-up {system} approval: in force, not repeated")
            continue
        started = time.monotonic()
        result = subprocess.run(
            [sys.executable, "scripts/ops/approve_public_source.py", "--source", source,
             "--operator", DEMO_CERTIFY_ACTOR, "--reason", CERTIFICATION_REASON,
             "--accept-terms", "--json"],
            cwd=ROOT, check=False, capture_output=True, text=True,
        )
        failure_detail = ""
        try:
            payload = json.loads(result.stdout)
            entry = (payload.get("results") or [{}])[0]
            state = entry.get("state", "unknown")
            failure_detail = str(entry.get("failure") or "").strip()
        except (ValueError, AttributeError):
            state = "not recorded"
        if result.returncode != 0 and not failure_detail:
            stderr_lines = (result.stderr or "").strip().splitlines()
            failure_detail = stderr_lines[-1] if stderr_lines else f"exit {result.returncode}"
        outcome = "success" if result.returncode == 0 else "failed"
        log(
            f"catch-up {system} approval ({reason}): {state} in "
            f"{time.monotonic() - started:.0f}s"
            + ("" if result.returncode == 0 else f" ({failure_detail[:200]})")
        )
        with factory() as session:
            session.add(
                AuditEventRecord(
                    event_id=f"demo-certify-{secrets.token_hex(8)}",
                    event_type="governance.demo",
                    severity="info" if outcome == "success" else "warning",
                    principal=DEMO_CERTIFY_ACTOR,
                    action=CERTIFY_ACTION,
                    resource=f"provider_certification:{system}",
                    outcome=outcome,
                    detail=(
                        f"source={system}; state={state}; due={reason}; "
                        f"reason={CERTIFICATION_REASON}"
                        + (f"; failure={failure_detail[:200]}" if failure_detail else "")
                    ),
                    event_ts_utc=datetime.now(UTC),
                    source_system="demo-start",
                    human_review_required=False,
                )
            )
            session.commit()


#: Where a catch-up round states its progress for the API (same container, the server reads
#: it and shows administrators "Live data is catching up - N of M sources done").
CATCH_UP_STATUS_FILE = Path(
    os.environ.get("EUROGAS_NEXUS_DEMO_CATCH_UP_STATUS") or "/tmp/eurogas-nexus-catch-up.json"
)


def write_catch_up_status(*, running: bool, done: int, total: int, step: str = "") -> None:
    """Record the round's progress; never fails the round."""

    try:
        CATCH_UP_STATUS_FILE.write_text(
            json.dumps({
                "running": running, "done": done, "total": total, "step": step,
                "updated_at_utc": datetime.now(UTC).isoformat(),
            }),
            encoding="utf-8",
        )
    except OSError:
        pass


def catch_up() -> int:
    """One round of public-source ingestion over the gap since the last successful round."""

    from eurogas_nexus.db.session import get_session_factory

    configure_environment(os.environ)
    wait_for_database(float(os.environ.get("DEMO_DB_WAIT_SECONDS") or 90))
    started = time.monotonic()
    now = datetime.now(UTC)
    max_days = _int_setting("EUROGAS_NEXUS_DEMO_CATCH_UP_MAX_DAYS", 45, low=1, high=365)
    factory = get_session_factory()
    with factory() as session:
        keys = {step.key for step in catch_up_steps(max_days, now)}
        windows = {key: catch_up_window_days(session, now, max_days, key) for key in keys}
    # Each step reads the gap since its own last success (a failed step reads its whole gap).
    days = max(windows.values())
    shortest = min(windows.values())
    log(f"catch-up: reading the gap since each source's last good round "
        f"({shortest if shortest == days else f'{shortest} to {days}'} day(s))")
    certify_public_sources(factory, now)
    ok: list[str] = []
    failed: list[str] = []
    partial: list[str] = []
    steps = catch_up_steps(days, now, windows=windows)
    from concurrent.futures import ThreadPoolExecutor, as_completed

    # Parallelize independent public-source catch-up steps (bounded to 4 workers to keep
    # memory & DB connections calm while cutting cold catch-up time by ~3x).
    done_count = 0
    write_catch_up_status(running=True, done=0, total=len(steps), step="parallel-catch-up")
    with ThreadPoolExecutor(max_workers=min(4, max(1, len(steps)))) as pool:
        future_map = {pool.submit(run_catch_up_step, step): step for step in steps}
        for fut in as_completed(future_map):
            step = future_map[fut]
            try:
                outcome = fut.result()
            except Exception as exc:  # noqa: BLE001
                log(f"catch-up step {step.name} crashed ({exc.__class__.__name__})")
                outcome = False
            if outcome == "partial":
                partial.append(step.key)
            (ok if outcome else failed).append(step.key)
            done_count += 1
            write_catch_up_status(running=True, done=done_count, total=len(steps), step=step.name)
    write_catch_up_status(running=False, done=len(steps), total=len(steps))
    succeeded = sorted(set(ok) - set(failed))
    failed_keys = sorted(set(failed))
    with factory() as session:
        from eurogas_nexus.db.models.observation import AuditEventRecord

        session.add(
            AuditEventRecord(
                event_id=f"demo-catch-up-{secrets.token_hex(8)}",
                event_type="governance.demo",
                severity="warning" if failed_keys else "info",
                principal="demo-refresh",
                action=CATCH_UP_ACTION,
                resource="public_sources",
                outcome="partial" if failed_keys else "success",
                detail=f"days={days}; ok={','.join(succeeded)}; "
                       f"failed={','.join(failed_keys) or 'none'}; "
                       f"partial={','.join(sorted(set(partial))) or 'none'}",
                event_ts_utc=now,
                source_system="demo-start",
                human_review_required=False,
            )
        )
        session.commit()
    log(f"catch-up round finished in {time.monotonic() - started:.0f}s: "
        f"{len(succeeded)} sources ok, {len(failed_keys)} failed"
        + (f" ({', '.join(failed_keys)}; retried at the next refresh)" if failed_keys else ""))
    return 1 if failed_keys else 0


def refresh_loop() -> int:
    """Background: wait for the server, then catch up and repeat at the refresh interval."""

    try:
        os.nice(10)  # the API keeps the CPU first on a small instance
    except OSError:
        pass
    port = (os.environ.get("PORT") or "8080").strip()
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(  # noqa: S310 - loopback health probe
                f"http://127.0.0.1:{port}/api/health/live", timeout=3
            ):
                break
        except OSError:
            time.sleep(5)
    hours = _int_setting("EUROGAS_NEXUS_DEMO_REFRESH_HOURS", 6, low=1, high=168)
    if not demo_scheduler_enabled():
        while True:
            result = subprocess.run(  # noqa: S603 - fixed command
                [sys.executable, str(Path(__file__).resolve()), "catch-up"],
                cwd=ROOT,
                check=False,
            )
            log(f"next catch-up round in {hours}h (exit {result.returncode})")
            sleep_wall(hours * 3600)
    # One catch-up round for the gap since the last round, then the product's scheduler reads
    # every source on its own schedule, under its lock and with its heartbeat (the demo had
    # neither: the Runtime page showed "no heartbeat, 0/42 scheduled", P1-C). Catch-up rounds
    # do not repeat while it runs: both reading the same sources would read them twice.
    result = subprocess.run(  # noqa: S603 - fixed command
        [sys.executable, str(Path(__file__).resolve()), "catch-up"], cwd=ROOT, check=False
    )
    log(f"catch-up round finished (exit {result.returncode}); starting the scheduler")
    scheduler: subprocess.Popen | None = None
    while True:
        if scheduler is None or scheduler.poll() is not None:
            if scheduler is not None:
                log(f"scheduler exited ({scheduler.returncode}); starting it again")
            scheduler = subprocess.Popen(  # noqa: S603 - fixed command, this interpreter
                scheduler_command(), cwd=ROOT
            )
        sleep_wall(min(hours * 3600, 300))
        if _maintenance_due(hours):
            subprocess.run(  # noqa: S603 - fixed command
                [sys.executable, str(Path(__file__).resolve()), "maintain"],
                cwd=ROOT,
                check=False,
            )


_LAST_MAINTENANCE = {"at": datetime.now(UTC)}


def _maintenance_due(hours: int, now: datetime | None = None) -> bool:
    """Wall-clock interval (a suspended sandbox's monotonic clock may not have run)."""

    now = now or datetime.now(UTC)
    if now - _LAST_MAINTENANCE["at"] < timedelta(hours=hours):
        return False
    _LAST_MAINTENANCE["at"] = now
    return True


def demo_scheduler_enabled(environ=None) -> bool:
    """``EUROGAS_NEXUS_DEMO_SCHEDULER``: ``on`` (default) runs the product's scheduler."""

    raw = (
        os.environ.get("EUROGAS_NEXUS_DEMO_SCHEDULER")
        if environ is None
        else environ.get("EUROGAS_NEXUS_DEMO_SCHEDULER")
    )
    setting = (raw or "on").strip().lower()
    return setting not in {"off", "false", "0", "no"}


def scheduler_command() -> list[str]:
    """The product's scheduler as the runtime compose file runs it (a week of ENTSOG)."""

    return [
        sys.executable,
        "scripts/ops/run_dataops_scheduler.py",
        "--interval-seconds",
        "60",
        "--entsog-lookback-gas-days",
        str(ENTSOG_WEEK),
    ]


def maintain() -> int:
    """While the scheduler runs: renew the public-source approvals, retire covered series."""

    from eurogas_nexus.db.session import get_session_factory

    configure_environment(os.environ)
    certify_public_sources(get_session_factory(), datetime.now(UTC))
    ok = run_catch_up_step(
        CatchUpStep(
            "replace-simulated",
            "simulated series now covered by real data (rows removed)",
            [sys.executable, "scripts/demo/seed_demo_desk.py", "--retire-simulated"],
        )
    )
    return 0 if ok else 1


def run_command(command: list[str]) -> int:
    """Run an operator tool with the demo's resolved configuration (``run -- <command>``).

    ``docker compose exec`` starts a fresh process that never went through ``serve``, so a
    platform URI (``postgres://...?sslmode=...``) in its environment would not be mapped to
    the driver URL. This applies the same mapping and defaults, then becomes the command.
    """

    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        raise StartupError("run needs a command, e.g. run -- python scripts/ops/check_config.py")
    configure_environment(os.environ)
    os.chdir(ROOT)
    os.execvp(command[0], command)
    return 0  # pragma: no cover - execvp does not return


def main(argv: list[str]) -> int:
    mode = argv[1] if len(argv) > 1 else "serve"
    try:
        if mode == "run":
            return run_command(argv[2:])
        if mode == "serve":
            return serve()
        if mode == "catch-up":
            return catch_up()
        if mode == "refresh-loop":
            return refresh_loop()
        if mode == "maintain":
            return maintain()
        if mode == "demo-events":
            return demo_events_loop()
        if mode == "market-events-loop":
            return market_events_loop()
        if mode == "housekeeping-loop":
            return housekeeping_loop()
    except StartupError as exc:
        log(f"FATAL: {exc}")
        return 1
    log(
        f"unknown mode {mode!r}; "
        "expected serve, catch-up, maintain, demo-events, market-events-loop, housekeeping-loop "
        "or run -- <command>"
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
