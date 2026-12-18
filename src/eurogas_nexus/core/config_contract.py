"""Authoritative configuration contract for deployment environment variables.

Why this module exists
----------------------
The delivered ``.env.example`` used to document a handful of variables while the
code read far more, including deployment-critical ones (the runtime DB URL, the
credential-encryption key, the internal API token and the whole OIDC block). An
operator could therefore not configure a deployment from the shipped template,
and a variable that nothing reads could be documented as a working control.

This module is the single source of truth:

* :data:`CONFIG_VARS` declares every environment variable the product reads,
  with its default, sensitivity, applicability and whether it is operator-facing;
* ``scripts/ci/check_config_contract.py`` fails the build when a declaration and
  the code disagree in either direction -- an undeclared read, or a declaration
  with no read site (dead configuration);
* ``scripts/ci/generate_env_template.py`` renders the operator-facing declarations
  into the shipped templates, so a template can no longer drift from the code.

Scopes
------
``OPERATOR``
    A deployment setting an operator must be able to see and set. Rendered into
    ``.env.example``.
``BUILD_METADATA``
    Stamped by CI/release tooling to identify a build. Not operator-set, so it is
    declared (to keep the completeness gate meaningful) but not rendered.
``TOOLING``
    Read by a maintenance or release script rather than the running service.
``TEST_ONLY``
    Read only by the test suite.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from eurogas_nexus.version import APPLICATION_VERSION

ConfigScope = Literal["OPERATOR", "BUILD_METADATA", "TOOLING", "TEST_ONLY"]
Sensitivity = Literal["public", "internal", "secret"]


@dataclass(frozen=True)
class ConfigVar:
    """One environment variable the product reads.

    Attributes:
        name: Exact variable name.
        scope: Who is expected to set it (see the module docstring).
        purpose: One line stating what it controls.
        default: Rendered default, or ``None`` when unset means "feature off".
        sensitivity: ``secret`` values must never be printed, logged or committed.
        required_when: Human-readable condition under which the deployment cannot
            start or cannot serve correctly without it.
        profiles: Environments the variable applies to.
        example: Non-secret example value safe to publish in a template.
        aliases: Other names accepted for the same setting, in precedence order.
        notes: Extra operator guidance.
        emitted_only: True when the name is not read by this product but is
            written into a generated artifact, so it must still be declared (to
            keep the completeness gate honest) without being reported as dead
            configuration.
        external_reader: Name of the component outside this repository's Python
            that reads the variable (for example ``uvicorn`` or ``compose``), so
            the dead-configuration gate does not require an in-repo read site.
    """

    name: str
    scope: ConfigScope
    purpose: str
    default: str | None = None
    sensitivity: Sensitivity = "public"
    required_when: str | None = None
    profiles: tuple[str, ...] = ("development", "test", "trial", "release")
    example: str | None = None
    aliases: tuple[str, ...] = field(default_factory=tuple)
    notes: tuple[str, ...] = field(default_factory=tuple)
    emitted_only: bool = False
    external_reader: str | None = None

    def template_line(self) -> str:
        """Render this declaration as one commented template entry."""

        lines = [f"# {self.purpose}"]
        if self.required_when:
            lines.append(f"# Required: {self.required_when}")
        lines.append(f"# Applies to: {', '.join(self.profiles)}")
        if self.aliases:
            lines.append(f"# Accepted aliases: {', '.join(self.aliases)}")
        for note in self.notes:
            lines.append(f"# {note}")
        if self.sensitivity == "secret":
            lines.append("# Secret: never commit a real value; inject it at deploy time.")
            lines.append(f"# {self.name}=")
        else:
            value = self.example if self.example is not None else (self.default or "")
            lines.append(f"# {self.name}={value}")
        return "\n".join(lines)


_ALL_PROFILES = ("development", "test", "trial", "release")
_SERVED = ("development", "internal", "release")

CONFIG_VARS: tuple[ConfigVar, ...] = (
    # --- Deployment identity and profile ------------------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_ENV",
        scope="OPERATOR",
        purpose="Runtime environment. Selects fail-closed behaviour (trial/release).",
        default="development",
        example="development",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_API_PROFILE",
        scope="OPERATOR",
        purpose="Route profile: which API surfaces are mounted.",
        default="development",
        example="development",
        notes=(
            "release hides /docs and /openapi.json and mounts no development routes",
            "demo is a hosted test/demo server: release surface plus the tester "
            "credential sign-in; refused in trial and release environments "
            "(docs/deployment/SELF_HOSTED_DEMO.md)",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_VERSION",
        scope="OPERATOR",
        purpose="Application version reported by the runtime and release endpoints.",
        example=APPLICATION_VERSION,
        notes=(
            "Normally stamped by the release tooling; do not hand-edit in a release",
            "Must match the packaged version or the version-consistency gate fails",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_RELEASE_CHANNEL",
        scope="OPERATOR",
        purpose="Release channel: preview, beta, rc or stable.",
        default="preview",
    ),
    # --- Runtime store ------------------------------------------------------
    ConfigVar(
        name="RUNTIME_STORE_DATABASE_URL",
        scope="OPERATOR",
        purpose="PostgreSQL DSN for the runtime store (the source of truth).",
        sensitivity="secret",
        required_when="any DB-backed workflow is used",
        example="postgresql+pg8000://user:password@host:5432/eurogas_nexus",
        aliases=("DATABASE_URL", "EUROGAS_NEXUS_DB_DSN"),
        notes=(
            "Accepted aliases are read in the order shown; the first non-blank wins.",
            "Without it the API still starts, but every DB-backed read reports a "
            "diagnostic state instead of data.",
        ),
    ),
    ConfigVar(
        name="DATABASE_URL",
        scope="OPERATOR",
        purpose="Alias for RUNTIME_STORE_DATABASE_URL (lower precedence).",
        sensitivity="secret",
        example="postgresql+pg8000://user:password@host:5432/eurogas_nexus",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DB_DSN",
        scope="OPERATOR",
        purpose="Alias for RUNTIME_STORE_DATABASE_URL (lowest precedence).",
        sensitivity="secret",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_CENTRAL_PLATFORM_URL",
        scope="OPERATOR",
        purpose="Read-only SQLAlchemy URL of the firm's central data platform.",
        sensitivity="secret",
        required_when="scripts/ops/sync_central_platform.py subscribes to platform feeds",
        example="postgresql+pg8000://egn_reader:password@platform-host:5432/central",
        notes=(
            "Use a login that can only SELECT the published egn_* views.",
            "May be the runtime store's own server (another schema) or a separate one.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DB_ECHO",
        scope="OPERATOR",
        purpose="Echo SQL to the log. Development diagnosis only.",
        default="false",
        notes=("Never enable in a delivery: statements can carry business values",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DB_POOL_PRE_PING",
        scope="OPERATOR",
        purpose="Verify pooled connections before use.",
        default="true",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_PG_DRIVER",
        scope="OPERATOR",
        purpose=(
            "PostgreSQL SQLAlchemy driver override when DATABASE_URL omits a dialect driver "
            "(pg8000 default, or psycopg for psycopg3 + native COPY bulk loading)."
        ),
        default="pg8000",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_TIMESCALE",
        scope="OPERATOR",
        purpose=(
            "Use the optional TimescaleDB Community Edition extension for the high-volume "
            "time-series tables: off, auto or require."
        ),
        default="off",
        notes=(
            "Read by migration 0093 and scripts/ops/timescale.py. off (default): plain "
            "PostgreSQL. auto: convert where the server has the Community Edition. require: "
            "stop if it does not. See docs/deployment/TIMESCALEDB.md (ADR Decision 39).",
            "A conversion is not reversed by a downgrade.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_TIMESCALE_COMPRESS_AFTER_QUOTES",
        scope="OPERATOR",
        purpose=(
            "Override the TimescaleDB columnstore compression delay interval on market_quotes "
            "(for example '1 day' instead of the default '7 days')."
        ),
        default="7 days",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DB_SSL_ROOT_CERT",
        scope="OPERATOR",
        purpose="CA certificate for a verified PostgreSQL TLS connection: a path or the PEM text.",
        sensitivity="internal",
        notes=(
            "Used with sslmode=verify-ca or verify-full in the database URL (a managed "
            "service's project CA, for example). With sslmode=require it upgrades the "
            "connection to verify-ca, as libpq does.",
            "The libpq sslrootcert URL parameter is accepted too.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DB_POOL_SIZE",
        scope="OPERATOR",
        purpose="SQLAlchemy pool size for the runtime store.",
        default="10",
        notes=("Size against the PostgreSQL connection limit shared by every worker",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DB_FAILOVER_HOSTS",
        scope="OPERATOR",
        purpose="Other database nodes (host:port, comma-separated) a new connection may use; "
        "only a node that accepts writes is kept (db/resilience.py).",
        default=None,
        example="pg-node2:5432",
        notes=("Set with the primary-and-standby tier (deploy/ha); empty on one database",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DB_STARTUP_WAIT_SECONDS",
        scope="OPERATOR",
        purpose="Seconds a starting process retries the database with backoff before going on.",
        default="0",
        example="60",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OBJECT_STORE_URL",
        scope="OPERATOR",
        purpose="Object storage for retention archives and offloaded raw pages: "
        "s3://bucket[/prefix] or file:///path.",
        default=None,
        example="s3://nexus-archive/site-a",
        notes=("Unset: the retention pass archives and removes nothing",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OBJECT_STORE_ENDPOINT",
        scope="OPERATOR",
        purpose="https://host:port of an S3-compatible store; empty for AWS.",
        default=None,
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OBJECT_STORE_REGION",
        scope="OPERATOR",
        purpose="Signing region of the S3-compatible store.",
        default="us-east-1",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OBJECT_STORE_ACCESS_KEY_ID",
        scope="OPERATOR",
        purpose="Access key of the object store.",
        default=None,
        sensitivity="secret",
        aliases=("AWS_ACCESS_KEY_ID",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OBJECT_STORE_SECRET_ACCESS_KEY",
        scope="OPERATOR",
        purpose="Secret key of the object store.",
        default=None,
        sensitivity="secret",
        aliases=("AWS_SECRET_ACCESS_KEY",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OBJECT_STORE_CA_FILE",
        scope="OPERATOR",
        purpose="CA bundle that signed an on-premises object store's TLS certificate.",
        default=None,
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OBJECT_STORE_URI_STYLE",
        scope="OPERATOR",
        purpose="S3 addressing: path (default with an endpoint) or host.",
        default=None,
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_RETENTION_MODE",
        scope="OPERATOR",
        purpose="Daily retention pass: enforce, dry_run (report only) or off.",
        default="enforce",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_RETENTION_HOUR_UTC",
        scope="OPERATOR",
        purpose="UTC hour after which the daily retention pass runs.",
        default="2",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DB_MAX_OVERFLOW",
        scope="OPERATOR",
        purpose="Extra connections permitted above the pool size.",
        default="20",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DB_POOL_TIMEOUT",
        scope="OPERATOR",
        purpose="Seconds to wait for a pooled connection before failing.",
        default="5.0",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DB_POOL_RECYCLE",
        scope="OPERATOR",
        purpose="Seconds after which a pooled connection is recycled.",
        default="1800",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DB_STATEMENT_TIMEOUT_MS",
        scope="OPERATOR",
        purpose=(
            "Milliseconds after which PostgreSQL cancels one statement of the API "
            "(0: no limit)."
        ),
        default="30000",
        notes=(
            "Applies to the API processes only; workers and migrations keep PostgreSQL's own "
            "setting",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_API_THREADS",
        scope="OPERATOR",
        purpose="Request threads per API process (default: pool size + overflow - 5).",
        default=None,
        notes=(
            "Keep it at or below the pool's connections less 5 (the live-update poller, two "
            "warm-view refreshes and two identity threads), so requests queue for a thread, "
            "not for a connection",
        ),
    ),
    # --- Several API processes ------------------------------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_SHARED_CACHE_URL",
        scope="OPERATOR",
        purpose=(
            "Valkey server shared by every API process (rate limits, warm-view "
            "invalidation, revocation notes); unset: each process keeps its own."
        ),
        default=None,
        sensitivity="secret",
        required_when="the API runs as more than one process",
        profiles=("trial", "release"),
        example="valkey://valkey:6379/0",
        notes=(
            "valkey://, valkeys:// (TLS), redis:// or rediss://; Valkey or Redis 7.2 or "
            "earlier (later Redis licences are refused). A password belongs in the URL, kept "
            "outside the repository",
        ),
    ),
    ConfigVar(
        name="EUROGAS_COMPUTE_LIB",
        scope="OPERATOR",
        purpose=(
            "Optional path to the compiled native Rust compute kernel shared library "
            "(from the pinned Eurogas Quant sdist); unset probes target/release, then NumPy."
        ),
        default=None,
        sensitivity="public",
        required_when="never (optional native acceleration; ADR Decision 43)",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_NUMERIC_THREADS",
        scope="OPERATOR",
        purpose=(
            "Threads each process lets NumPy's BLAS, OpenMP and the HiGHS solver use "
            "(a whole number, at least 1)."
        ),
        default="1",
        sensitivity="public",
        example="1",
        notes=(
            "Sets OPENBLAS_NUM_THREADS, OMP_NUM_THREADS, MKL_NUM_THREADS, NUMEXPR_NUM_THREADS "
            "and VECLIB_MAXIMUM_THREADS at package import unless they are set, and the HiGHS "
            "threads option; an invalid value falls back to 1 with a warning",
            "1 on the desk's one PC: with several threads per operation a risk read stalls "
            "under load (docs/operations/API_SERVING_AND_SHARED_CACHE.md, Numerical threads)",
        ),
    ),
    ConfigVar(
        name="OPENBLAS_NUM_THREADS",
        scope="OPERATOR",
        purpose="Threads of NumPy's BLAS (OpenBLAS), read once when NumPy loads.",
        example="",
        emitted_only=True,
        notes=(
            "Leave blank: the package sets it from EUROGAS_NEXUS_NUMERIC_THREADS at import (a "
            "blank value counts as unset); set it only to give BLAS a different count",
            "The images and the small-desk compose do not set it, so "
            "EUROGAS_NEXUS_NUMERIC_THREADS alone decides",
        ),
    ),
    ConfigVar(
        name="OMP_NUM_THREADS",
        scope="OPERATOR",
        purpose="Threads of OpenMP-parallel native code, read once when it loads.",
        example="",
        emitted_only=True,
        notes=(
            "Leave blank: the package sets it from EUROGAS_NEXUS_NUMERIC_THREADS at import (a "
            "blank value counts as unset); the images and the small-desk compose do not set it",
        ),
    ),
    ConfigVar(
        name="UVICORN_WORKERS",
        scope="OPERATOR",
        purpose="API processes per server (read by uvicorn); more than one needs the shared cache.",
        default="1",
        external_reader="uvicorn",
        notes=(
            "deploy/runtime/compose.scale.yaml runs 4 with a Valkey; size each process's pool "
            "with docs/operations/API_SERVING_AND_SHARED_CACHE.md",
        ),
    ),
    # --- Caller identity ----------------------------------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_PUBLIC_API_TOKEN",
        scope="OPERATOR",
        purpose="Deployment token presented by SDK, CLI and service callers.",
        sensitivity="secret",
        required_when="any non-health route is served (otherwise the API refuses with 503)",
        notes=(
            "Every route profile identifies its callers, so an unconfigured token "
            "fails closed rather than serving unauthenticated callers.",
        ),
    ),
    # --- Security review 2026-11 ---
    ConfigVar(
        name="EUROGAS_NEXUS_AUDIT_RETENTION_DAYS",
        scope="OPERATOR",
        purpose=(
            "Audit retention in days: nothing younger is ever pruned, and a prune needs a "
            "second administrator (2557-3650: seven years is the floor and the default; "
            "a lower value is raised to it)."
        ),
        default="2557",
        example="2557",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_AUDIT_SINK",
        scope="OPERATOR",
        purpose=(
            "Forward each sealed audit row as a JSON line to the firm's SIEM: stdout, "
            "file:/path, syslog://host:port (UDP) or an https:// webhook. Unset: no forwarding."
        ),
        example="syslog://siem.example.internal:514",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DUAL_CONTROL",
        scope="OPERATOR",
        purpose=(
            "Second-administrator approval of grants, privileged accounts, password and "
            "second-factor resets, four-eyes switches, AI uses, alert recipients and audit "
            "prunes: on or off (off refused in trial and release)."
        ),
        default="on in trial/release, off in development/test",
        example="on",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DUAL_CONTROL_COOLING_DAYS",
        scope="OPERATOR",
        purpose=(
            "Days during which an approver whose account or grants the requester created may "
            "not approve the requester's changes."
        ),
        default="7",
        example="7",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_BREAK_GLASS",
        scope="OPERATOR",
        purpose=(
            "Whether a single administrator may apply a security-relevant change at once with "
            "a stated reason (audited at critical severity): on or off."
        ),
        default="on",
        example="on",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_MFA_REQUIRED",
        scope="OPERATOR",
        purpose=(
            "Second factor for local accounts: all, privileged (every role above VIEWER and "
            "SCHEDULER) or off."
        ),
        default="privileged in trial/release, off in development/test",
        example="privileged",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_SESSION_IDLE_MINUTES",
        scope="OPERATOR",
        purpose="Minutes of inactivity after which a session ends (5-1440).",
        default="30 in trial/release, 720 in development/test",
        example="30",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_SESSION_ABSOLUTE_HOURS",
        scope="OPERATOR",
        purpose="Hours after sign-in at which a session ends whatever its use (1-168).",
        default="10 in trial/release, 24 in development/test",
        example="10",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_SECRET_KEY_PREVIOUS",
        scope="OPERATOR",
        purpose=(
            "Earlier deployment keys, comma-separated, still accepted for decryption and API "
            "key checks during a rotation (scripts/ops/rotate_secret_key.py)."
        ),
        sensitivity="secret",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_ALERT_EMAIL_DOMAINS",
        scope="OPERATOR",
        purpose=(
            "Mail domains alert e-mails may go to (comma-separated); required in trial and "
            "release before an alert channel can be set."
        ),
        example="example.com",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_CSP_EXTRA_HOSTS",
        scope="OPERATOR",
        purpose=(
            "Extra https:// hosts the web client may load map tiles or images from and connect "
            "to (a firm's own tile server), comma-separated."
        ),
        example="",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_RATE_LIMIT_HEAVY_PER_MINUTE",
        scope="OPERATOR",
        purpose=(
            "Heavy computations (solvers, backtests, reports, model calls) per person per "
            "minute; 0 for none."
        ),
        default="30 in trial/release, none in development/test",
        example="30",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_RATE_LIMIT_WRITES_PER_MINUTE",
        scope="OPERATOR",
        purpose="Changes per person per minute; 0 for none.",
        default="300 in trial/release, none in development/test",
        example="300",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_MAX_STREAMS_PER_PRINCIPAL",
        scope="OPERATOR",
        purpose=(
            "Live streams one person may hold open at once; 0 for none. The web client holds one "
            "per browser tab, so this is tabs and windows per person. Counted across every API "
            "process through the shared cache when one is configured, per process otherwise."
        ),
        default="8",
        example="8",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_PUBLIC_API_TOKEN_PREVIOUS",
        scope="OPERATOR",
        purpose=(
            "The previous deployment token, still accepted while clients move to a new one "
            "(rotation window; clear it once every client uses the new token)."
        ),
        sensitivity="secret",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_PUBLIC_API_TOKEN_MODE",
        scope="OPERATOR",
        purpose=(
            "What the deployment token is: service (a service principal with the configured "
            "role and scopes; X-Eurogas-Principal ignored) or legacy_operator (deprecated: "
            "OPERATOR over every book and dataset, claimed actor names)."
        ),
        default="service in trial/release, legacy_operator in development/test",
        example="service",
        notes=("legacy_operator logs a deprecation warning on every start",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_PUBLIC_API_TOKEN_ROLE",
        scope="OPERATOR",
        purpose="Role of the deployment token in service mode (never ADMIN).",
        default="VIEWER",
        example="VIEWER",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_PUBLIC_API_TOKEN_SCOPES",
        scope="OPERATOR",
        purpose=(
            "Comma-separated data scopes of the deployment token in service mode (source "
            "families, BOOKS: scopes); '*' is refused. Empty: public sources only."
        ),
        default="",
        example="",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_APP_DB_USER",
        scope="OPERATOR",
        purpose=(
            "PostgreSQL role the services connect as (no UPDATE/DELETE on the audit trail); "
            "see docs/security/DATABASE_ROLES.md. Defaults to POSTGRES_USER."
        ),
        external_reader="compose",
        example="eurogas_app",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_APP_DB_PASSWORD",
        scope="OPERATOR",
        purpose="Password of EUROGAS_NEXUS_APP_DB_USER.",
        sensitivity="secret",
        external_reader="compose",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OWNER_DB_USER",
        scope="OPERATOR",
        purpose="PostgreSQL schema-owner role that runs migrations. Defaults to POSTGRES_USER.",
        external_reader="compose",
        example="eurogas_owner",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OWNER_DB_PASSWORD",
        scope="OPERATOR",
        purpose="Password of EUROGAS_NEXUS_OWNER_DB_USER.",
        sensitivity="secret",
        external_reader="compose",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_INTERNAL_API_TOKEN",
        scope="OPERATOR",
        purpose="Token for the internal route profile (operator and tooling actions).",
        sensitivity="secret",
        required_when="the internal profile is mounted",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_ALLOW_ANONYMOUS_CALLERS",
        scope="OPERATOR",
        purpose="Permit callers that present no credential (pre-D1 posture).",
        default="0",
        notes=(
            "Set to 1 only when the deployment really does trust its network; the "
            "health payload then reports authentication=anonymous_allowed.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_SECRET_KEY",
        scope="OPERATOR",
        purpose="Master key encrypting provider credentials at rest and keying identity digests.",
        sensitivity="secret",
        required_when="any provider credential is stored",
        notes=(
            "A 32-byte urlsafe-base64 Fernet key is used as given; any other value "
            "is hashed to derive the key.",
            "Rotating it makes previously stored provider credentials undecryptable: "
            "re-enter them after a rotation.",
        ),
    ),
    # --- Enterprise SSO (OIDC) ---------------------------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_HANDOFF_SIGNING_KEY",
        scope="OPERATOR",
        purpose=(
            "Key that signs decision hand-offs (HMAC-SHA256) read by ERP/ETRM middleware; "
            "the receiver holds the same key to verify them."
        ),
        sensitivity="secret",
        required_when="decision hand-offs are used (docs/integration/ERP_ETRM_INTEGRATION.md)",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_GATEWAY_AUTH_ENABLED",
        scope="OPERATOR",
        purpose=(
            "Accept the user and groups asserted by an authenticating reverse proxy (SAML, "
            "Kerberos/SPNEGO or a vendor SSO agent) in a dedicated network."
        ),
        example="false",
        notes=("Requires EUROGAS_NEXUS_GATEWAY_SECRET; see docs/operations/ENTERPRISE_SSO.md",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_GATEWAY_SECRET",
        scope="OPERATOR",
        purpose="Shared secret the gateway sends in X-Eurogas-Gateway-Secret (32+ characters).",
        sensitivity="secret",
        required_when="EUROGAS_NEXUS_GATEWAY_AUTH_ENABLED is true",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_GATEWAY_TRUSTED_PROXIES",
        scope="OPERATOR",
        purpose="Comma-separated CIDRs the gateway connects from; requests from elsewhere fail.",
        example="10.20.0.0/24",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_GATEWAY_USER_HEADER",
        scope="OPERATOR",
        purpose="Header carrying the authenticated user name.",
        example="X-Remote-User",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_GATEWAY_GROUPS_HEADER",
        scope="OPERATOR",
        purpose="Header carrying the user's groups, comma or semicolon separated.",
        example="X-Remote-Groups",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_GATEWAY_OFFICE_HEADER",
        scope="OPERATOR",
        purpose="Header carrying the user's office code (directory mode sets the profile office).",
        example="X-Remote-Office",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_SSO_OFFICE_CLAIM",
        scope="OPERATOR",
        purpose="OIDC claim carrying the user's office code (directory provisioning mode).",
        example="office",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_REMIT_OWN_PARTICIPANTS",
        scope="OPERATOR",
        purpose=(
            "The firm's REMIT market participant names or ACER codes as they appear in UMMs "
            "(comma-separated), so surveillance recognises outages at the firm's own assets."
        ),
        example="Example Energy Trading Ltd,A0001234X.GB",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_SMTP_HOST",
        scope="OPERATOR",
        purpose="The firm's SMTP relay for email notifications (alerts, IT desk reports).",
        example="smtp.example-energy.internal",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_SMTP_PORT",
        scope="OPERATOR",
        purpose="SMTP relay port (default 587).",
        example="587",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_SMTP_USERNAME",
        scope="OPERATOR",
        purpose="SMTP login, when the relay requires one.",
        example="eurogas-nexus",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_SMTP_PASSWORD",
        scope="OPERATOR",
        purpose="SMTP password, when the relay requires one.",
        sensitivity="secret",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_SMTP_FROM",
        scope="OPERATOR",
        purpose="Sender address for notification emails.",
        example="eurogas-nexus@example-energy.com",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEAL_FORMATS_DIR",
        scope="OPERATOR",
        purpose="Folder of the desk's own deal-file formats and ETRM entry sheet layout (TOML); "
        "a file there replaces the built-in one of the same name.",
        example="/srv/eurogas-nexus/deal-formats",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEAL_DROP_DIR",
        scope="OPERATOR",
        purpose="Watched folder for exchange trade exports: one subfolder per book id; the "
        "monitoring worker imports each file dropped there and moves it to imported/ or "
        "refused/ with a result note.",
        example="/srv/eurogas-nexus/deal-drop",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_SMTP_STARTTLS",
        scope="OPERATOR",
        purpose="Upgrade the SMTP connection with STARTTLS (default true).",
        example="true",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OWN_LEGAL_NAMES",
        scope="OPERATOR",
        purpose=(
            "The firm's own legal entity names as they appear in contracts (comma-separated), "
            "so contract intake picks the other party as the counterparty."
        ),
        example="Example Energy Trading Ltd,Example Gas Supply BV",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEPLOYMENT_REGION",
        scope="OPERATOR",
        purpose="Where this installation serves users: global (default) or china.",
        example="global",
        notes=("Selects region-appropriate defaults such as the basemap",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_MAP_DEFAULT_PROVIDER",
        scope="OPERATOR",
        purpose=(
            "Basemap for this installation: openfreemap (OpenStreetMap data through "
            "OpenFreeMap, ODbL, commercial use allowed; global default) or outline (bundled "
            "Natural Earth coastlines served by the application; China default, or an "
            "air-gapped site). The client also draws the outline when OpenFreeMap is unreachable."
        ),
        example="openfreemap",
        notes=("Use outline in networks without internet access",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_PORTFOLIO_ISOLATION",
        scope="OPERATOR",
        purpose=(
            "Restrict contracts, trades, books, credit lines, mandates, decision cases and "
            "snapshots to the books named by each person's BOOKS: data scopes (head office "
            "BOOKS:*, regional heads their entity or region). On by default."
        ),
        default="true",
        example="true",
        notes=(
            "false is refused in trial and release unless EUROGAS_NEXUS_SINGLE_BOOK_FIRM=true",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_SINGLE_BOOK_FIRM",
        scope="OPERATOR",
        purpose=(
            "Declares a single-office installation with no information barrier to enforce, "
            "so book isolation may be switched off in trial and release."
        ),
        default="false",
        example="false",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_GATEWAY_EMAIL_HEADER",
        scope="OPERATOR",
        purpose="Header carrying the user's e-mail address (optional).",
        example="X-Remote-Email",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OIDC_ISSUER",
        scope="OPERATOR",
        purpose="OIDC issuer URL for interactive SSO login.",
        required_when="interactive SSO is offered",
        example="https://idp.example.com/realms/trading",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OIDC_CLIENT_ID",
        scope="OPERATOR",
        purpose="OIDC client id registered for this deployment.",
        required_when="interactive SSO is offered",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OIDC_CLIENT_SECRET",
        scope="OPERATOR",
        purpose="OIDC client secret for the authorization-code exchange.",
        sensitivity="secret",
        required_when="the identity provider requires a confidential client",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OIDC_REDIRECT_URI",
        scope="OPERATOR",
        purpose="Redirect URI registered with the identity provider.",
        required_when="interactive SSO is offered",
        example="https://nexus.example.com/api/auth/oidc/callback",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OIDC_AUDIENCE",
        scope="OPERATOR",
        purpose="Expected token audience (defaults to the client id).",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OIDC_ROLE_CLAIM",
        scope="OPERATOR",
        purpose=(
            "Token claim whose values are looked up in EUROGAS_NEXUS_OIDC_GROUPS_ROLE_MAP "
            "(with realm_access.roles and groups); generic role names are never trusted."
        ),
        default="roles",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OIDC_SCOPE_CLAIM",
        scope="OPERATOR",
        purpose=(
            "Token claim carrying commercial data scopes; unset reads none (scopes then come "
            "from EUROGAS_NEXUS_OIDC_GROUPS_SCOPE_MAP). '*' and PERM: values are never taken "
            "from a token."
        ),
        default="",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OIDC_PROVISIONING_MODE",
        scope="OPERATOR",
        purpose=(
            "How SSO identities become users: preprovisioned, approved_domain (registered "
            "PENDING), or directory (created active; roles, scopes and office follow "
            "directory groups at every sign-in)."
        ),
        default="preprovisioned",
        notes=(
            "approved_domain registers a PENDING identity and still refuses access "
            "until an administrator activates it.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OIDC_APPROVED_DOMAINS",
        scope="OPERATOR",
        purpose="Comma-separated email domains eligible for just-in-time registration.",
        example="example.com,trading.example.com",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OIDC_GROUPS_ROLE_MAP",
        scope="OPERATOR",
        purpose="Mapping from identity-provider groups to roles.",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OIDC_GROUPS_SCOPE_MAP",
        scope="OPERATOR",
        purpose="Mapping from identity-provider groups to commercial data scopes.",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OIDC_ALLOW_HTTP",
        scope="OPERATOR",
        purpose="Permit a plain-HTTP issuer. Development only.",
        default="0",
        notes=("Never enable in a delivery: token validation would cross cleartext",),
    ),
    # --- Browser and gateway posture ---------------------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_CORS_ORIGINS",
        scope="OPERATOR",
        purpose="Extra browser origins allowed for cookie-authenticated requests.",
        required_when=(
            "the web client is served from an origin the middleware cannot derive, "
            "including any development install using the Vite dev server"
        ),
        example="https://nexus.example.com",
        notes=(
            "The origin guard also accepts a same-origin request derived from the "
            "Host header plus X-Forwarded-Proto, so a production deployment that "
            "serves the client and the API from one host needs nothing here.",
            "A development install does: the Vite dev server runs on its own port "
            "(3000 by default) while the API listens on another, so the browser's "
            "Origin names the dev-server port and the derived value does not match. "
            "Without this value every cookie-authenticated mutation is refused with "
            "origin_not_allowed, and the browser console shows the refusal without "
            "naming its cause. Set it to the origin the browser loads, for example "
            "http://127.0.0.1:3000.",
        ),
    ),
    ConfigVar(
        name="FORWARDED_ALLOW_IPS",
        scope="OPERATOR",
        purpose="Proxy addresses whose X-Forwarded-* headers are trusted (read by uvicorn).",
        required_when="the API runs behind a reverse proxy that terminates TLS",
        example="172.16.0.0/12",
        external_reader="uvicorn",
        notes=(
            "uvicorn defaults to 127.0.0.1,::1, which excludes a sidecar proxy on a "
            "container network: without this the request scheme stays http and the "
            "session cookie is issued without the Secure attribute.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEPLOYMENT_POSTURE",
        scope="OPERATOR",
        purpose="Deployment network posture: private_network_preview or security_accepted.",
        default="private_network_preview",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_SECURITY_ACCEPTANCE_EVIDENCE",
        scope="OPERATOR",
        purpose="Path to the operator-reviewed security-acceptance evidence file.",
        required_when="deployment posture is security_accepted",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_RESEARCH_ARTIFACT_ROOT",
        scope="OPERATOR",
        purpose="Filesystem root for materialized research dataset artifacts.",
        example="data/snapshots",
        notes=("Defaults to the git-ignored data/snapshots directory of the deployment checkout",),
    ),
    # --- Observability: metrics, logs, traces (P1-C) ------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_METRICS_SCRAPE_TOKEN",
        scope="OPERATOR",
        purpose="Bearer token Prometheus sends to GET /metrics (unset: no token rule).",
        sensitivity="secret",
        profiles=_SERVED,
        notes=(
            "GET /metrics exists only when this or EUROGAS_NEXUS_METRICS_ALLOWED_NETWORKS "
            "is set; with both, a scrape needs both (docs/operations/MONITORING.md)",
            "At least 24 random characters; Prometheus reads it from a credentials file",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_METRICS_ALLOWED_NETWORKS",
        scope="OPERATOR",
        purpose="Comma-separated addresses or CIDR ranges allowed to scrape GET /metrics.",
        profiles=_SERVED,
        example="10.20.0.0/24",
        notes=(
            "Behind a proxy the address is the one uvicorn resolved from the trusted "
            "proxy (FORWARDED_ALLOW_IPS); block /metrics at the public gateway either way",
        ),
    ),
    ConfigVar(
        name="PROMETHEUS_MULTIPROC_DIR",
        scope="OPERATOR",
        purpose="Empty directory the API workers share for metric files (multi-worker).",
        required_when="the API runs more than one worker process",
        profiles=_SERVED,
        example="/run/eurogas-metrics",
        external_reader="prometheus_client",
        notes=(
            "Mount an empty tmpfs there so a restart starts from clean files; unset, each "
            "process keeps its own metrics (correct only with one worker)",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LOG_FORMAT",
        scope="OPERATOR",
        purpose="Log line format: json (one object per line) or text.",
        default="json in trial and release, text elsewhere",
        example="json",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LOG_LEVEL",
        scope="OPERATOR",
        purpose="Minimum log level (DEBUG, INFO, WARNING, ERROR).",
        default="INFO",
        example="INFO",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_OTEL_ENABLED",
        scope="OPERATOR",
        purpose="Send OpenTelemetry traces (needs the OpenTelemetry packages in the image).",
        default="0",
        example="0",
        notes=(
            "The exporter reads the standard OTEL_EXPORTER_OTLP_ENDPOINT and "
            "OTEL_SERVICE_NAME; see docs/operations/MONITORING.md, Tracing",
        ),
    ),
    # --- Gated database upgrades (P1-C) -------------------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_AUTO_MIGRATE",
        scope="OPERATOR",
        purpose="Upgrade the database at start (development and demo only).",
        default="on outside trial and release",
        profiles=("development",),
        example="0",
        notes=(
            "Ignored in trial and release: there the upgrade is the gated operator step "
            "(scripts/ops/upgrade_database.py upgrade; docs/operations/DATABASE_UPGRADE.md)",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_MIGRATION_LOCK_TIMEOUT",
        scope="OPERATOR",
        purpose="Longest a migration statement waits for a lock before failing and rolling "
        "back (PostgreSQL duration).",
        default="10s",
        example="10s",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_MIGRATION_STATEMENT_TIMEOUT",
        scope="OPERATOR",
        purpose="Longest one migration statement may run (PostgreSQL duration).",
        default="1h",
        example="1h",
    ),
    # --- Model and source behaviour ----------------------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED",
        scope="OPERATOR",
        purpose="Permit calls to an external LLM provider.",
        default="true (forced false in trial and release)",
        notes=(
            "Trial and release force this off; the override is ignored there.",
            "Enabling it in development sends the request payload to the provider.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_CONNECTOR_PLUGINS",
        scope="OPERATOR",
        purpose=(
            "Connector plugins an administrator has enabled: comma-separated entry-point "
            "names of installed eurogas_nexus.connectors plugins."
        ),
        default="",
        example="",
        notes=(
            "Empty: no plugin runs. Example: kpler_cargo,acme_curves",
            "An installed plugin that is not listed appears as available and never runs.",
            "Enabling a plugin grants no data scope, licence or certification.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_REMIT_IIP_INTERVAL_SECONDS",
        scope="OPERATOR",
        purpose=(
            "Polling interval for GIE IIP REMIT urgent market messages (source "
            "src-remit-umm); unset keeps the connector's 30-minute default."
        ),
        default="1800",
        example="1800",
        notes=(
            "The connector manifest allows 6 requests an hour; 600 s (10 minutes) is the "
            "fastest interval that stays within it. The small-desk profile sets 600.",
            "The read is incremental: it pages newest-first and stops at the window bound.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_REMIT_ENTSOG_INTERVAL_SECONDS",
        scope="OPERATOR",
        purpose=(
            "Polling interval for ENTSOG transmission REMIT urgent market messages (source "
            "src-entsog-umm); unset keeps the connector's hourly default."
        ),
        default="3600",
        example="3600",
        notes=(
            "The connector manifest allows 6 requests an hour; 600 s (10 minutes) is the "
            "fastest interval that stays within it. The small-desk profile sets 600.",
            "The whole dataset is small and is read each run.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_ENABLE_SIMULATED_SOURCES",
        scope="OPERATOR",
        purpose="Permit simulated market price sources.",
        default="true (forced false in trial and release)",
        notes=("Simulated rows are labelled and are never provider acceptance",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_MARKS",
        scope="OPERATOR",
        purpose="Let positions, credit and mandates value against simulated demo prices.",
        default="false (forced false in trial and release)",
        notes=(
            "For sales demos and training on scripts/demo/seed_demo_desk.py data only.",
            "Every valued response then carries a warning that marks are demo prices.",
        ),
    ),
    # --- Development-only credential login ---------------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_DEV_LOGIN_USERNAME",
        scope="OPERATOR",
        purpose="Development-only credential login username.",
        sensitivity="secret",
        profiles=("development",),
        notes=(
            "Mounted by the development and demo route profiles only; never set in trial or "
            "release, and never reuse a real user password.",
            "May list several principal names separated by commas; each still has to be an "
            "ACTIVE local identity.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEV_LOGIN_PASSWORD",
        scope="OPERATOR",
        purpose="Development-only credential login password.",
        sensitivity="secret",
        profiles=("development",),
        notes=(
            "The demo profile requires at least 12 characters (the tester password of a "
            "hosted test/demo server).",
        ),
    ),
    # --- Local accounts (firms without company SSO) -------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_LOCAL_ACCOUNTS",
        scope="OPERATOR",
        purpose=(
            "User-name-and-password accounts managed in Admin -> Users: auto, on or off."
        ),
        default="auto",
        example="auto",
        notes=(
            "auto (default): on only when no company SSO is configured, so a firm without "
            "SSO can run the product; off when SSO is configured.",
            "on keeps local accounts next to SSO (e.g. a break-glass administrator); off "
            "refuses local sign-in and creation.",
            "Passwords are stored as salted scrypt; first administrator: "
            "python -m eurogas_nexus.cli.accounts create --admin (docs/deployment).",
        ),
    ),
    # --- Hosted test/demo server (root Dockerfile) -------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_WEB_CLIENT_DIR",
        scope="OPERATOR",
        purpose="Serve the built web client from the API process at this directory.",
        notes=(
            "Single-origin hosting for a one-container test/demo server; unset in a "
            "customer deployment, where the API serves no pages.",
            "/api is never answered by the client; other paths fall back to index.html.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_LIVE_SOURCES",
        scope="OPERATOR",
        purpose="Live public-source refresh on the hosted test/demo server: auto, on or off.",
        default="auto",
        profiles=("development",),
        notes=(
            "auto turns it on when a public-source key (GIE, EIA, ENTSO-E) is set. A "
            "background process catches up after a pause, then repeats; ENTSOG and GIE "
            "still need their certification record.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_EXCHANGE_FEED",
        scope="OPERATOR",
        purpose="The demo server's simulated intraday exchange feed: on or off.",
        default="on (the hosted demo, scripts/demo/start_public_demo.py, sets it; unset reads "
        "as on)",
        example="on",
        profiles=("development",),
        notes=(
            "Demo image only (scripts/demo/exchange_feed.py --continuous): a simulated live "
            "screen of every demo hub (WD, DA, WE and the front month, quarter and season every "
            "1-5 seconds, the rest of the curve with them). Every row is simulated; every quote "
            "of the last hour is kept, then one per instrument per ten minutes, for 48 hours. "
            "With it off the roll-forward's daily prompt snapshot stands alone.",
            "on/true: the feed writes today's WD and DA quotes of the hubs it quotes and the "
            "hourly roll-forward leaves them to it (seed_demo_desk.py).",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_FEED_SESSION",
        scope="OPERATOR",
        purpose="When the demo exchange feed quotes: exchange (07:00-19:00 CET/CEST) or 24h.",
        default="24h on the hosted demo (scripts/demo/start_public_demo.py); unset reads as "
        "exchange",
        example="24h",
        profiles=("development",),
        notes=(
            "Demo image only. 24h is a demo-only session that never closes, so a demo opened "
            "at any hour shows moving prices; it is not a venue's timetable (real ICE Endex "
            "and EEX gas sessions differ) and the feed's status line says so.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_CATCH_UP_MAX_DAYS",
        scope="OPERATOR",
        purpose="Longest gap, in days, one catch-up round reads after a pause.",
        default="45",
        profiles=("development",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_REFRESH_HOURS",
        scope="OPERATOR",
        purpose="Hours between live public-source refresh rounds on the demo server.",
        default="6",
        profiles=("development",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_MARKET_EVENTS_SECONDS",
        scope="OPERATOR",
        purpose="Seconds between the demo server's own market-event passes (capture, deliver, "
        "re-plan the whole book), independent of how long source ingestion takes (5 to 300).",
        default="15",
        profiles=("development",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_SCHEDULER",
        scope="OPERATOR",
        purpose="Run the product's data-operations scheduler on the demo server after the "
        "first catch-up round (on) or repeat catch-up rounds without one (off).",
        default="on",
        profiles=("development",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEFERRED_CAPABILITIES",
        scope="OPERATOR",
        purpose="Serve the deferred capabilities' routes (dataset builder, agents workspace); "
        "off by default.",
        default="off",
        notes=(
            "Design basis 2, I.3 and decision L4: the backends are kept, dormant, until a desk "
            "use is proven; read by api/route_registration.py.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_CATCH_UP_STATUS",
        scope="OPERATOR",
        purpose="Demo server: file where the live-data catch-up writes its progress.",
        default="/tmp/eurogas-nexus-catch-up.json",
        profiles=("development",),
        notes=(
            "Written by scripts/demo/start_public_demo.py and read by GET /api/sources to "
            "tell administrators how far the catch-up has got.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_RESET_TOKEN",
        scope="OPERATOR",
        purpose="Change this value to re-seed the demo desk and tester identities at next start.",
        profiles=("development",),
        notes=(
            "Read by scripts/demo/start_public_demo.py. The seed runs once on an empty "
            "store; later starts keep testers' changes unless this value differs from the "
            "one recorded at the last seed.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_TEST_ACCOUNTS",
        scope="OPERATOR",
        purpose=(
            "Demo server only: extra local test accounts, each with its own password, "
            "which may be shorter than the password policy."
        ),
        sensitivity="secret",
        profiles=("development",),
        notes=(
            "CSV name:password[:admin] or JSON [{username, password, as, allow_admin}]; "
            "e.g. test_trader:12345678,test_risk:12345678.",
            "Refused outside the demo profile: the API will not start with it set "
            "(customer runtime). An account with the ADMIN role must be marked :admin.",
            "Anyone who reads the password can sign in: use only on a demo server.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_KEEP_SIMULATED_HOURS",
        scope="OPERATOR",
        purpose="Demo server: hours the simulated feed's quotes, prints and status runs are "
        "kept before housekeeping removes them.",
        default="48",
        profiles=("development", "test"),
        notes=(
            "Read by scripts/demo/demo_housekeeping.py; matches the feed's own 48-hour "
            "retention (scripts/demo/exchange_feed.py RETENTION). The low-disk floor is 24.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_KEEP_PUBLIC_DAYS",
        scope="OPERATOR",
        purpose="Demo server: rolling window, in days, for public-source observations the demo "
        "ingests live (ENTSOG, GIE, REMIT, ECB/EIA, demand, power, news).",
        default="120",
        profiles=("development", "test"),
        notes=(
            "Read by scripts/demo/demo_housekeeping.py. Simulated history is never removed by "
            "this window; the low-disk floor is 30 days.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_KEEP_INGESTION_DAYS",
        scope="OPERATOR",
        purpose="Demo server: days finished ingestion runs and their issues are kept.",
        default="14",
        profiles=("development", "test"),
        notes=(
            "A queued or running run is never removed (scripts/demo/demo_housekeeping.py). "
            "The low-disk floor is 7 days.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_KEEP_RAW_PAGE_DAYS",
        scope="OPERATOR",
        purpose="Demo server: days raw source page bytes are kept before housekeeping removes "
        "them outright (the demo has no object store).",
        default="14",
        profiles=("development", "test"),
        notes=(
            "The digest receipt stays so lineage rows keep their SHA-256; the low-disk floor "
            "is 7 days.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_KEEP_ALERT_DAYS",
        scope="OPERATOR",
        purpose="Demo server: days acknowledged or resolved monitoring alerts are kept.",
        default="30",
        profiles=("development", "test"),
        notes=("Open alerts are never removed; the low-disk floor is 14 days.",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_KEEP_JOB_DAYS",
        scope="OPERATOR",
        purpose="Demo server: days terminal background job records are kept.",
        default="14",
        profiles=("development", "test"),
        notes=(
            "The product's job-retention path removes them; a job that has not finished is "
            "never touched. The low-disk floor is 7 days.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_KEEP_SESSION_DAYS",
        scope="OPERATOR",
        purpose="Demo server: days a revoked session or consumed OIDC state is kept after it "
        "ends.",
        default="0",
        profiles=("development", "test"),
        notes=(
            "Expired sessions go at the next run; zero removes a revoked or consumed row "
            "immediately.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_KEEP_OUTBOX_DAYS",
        scope="OPERATOR",
        purpose="Demo server: days delivered notification and market-event outbox rows are "
        "kept.",
        default="14",
        profiles=("development", "test"),
        notes=(
            "Only dispatched notifications and terminal deliveries are removed; an "
            "undelivered event keeps its row. The low-disk floor is 7 days.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_KEEP_METER_DAYS",
        scope="OPERATOR",
        purpose="Demo server: days licensed-data use meter rows are kept.",
        default="90",
        profiles=("development", "test"),
        notes=("The low-disk floor is 30 days.",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_DISK_MIN_FREE_PCT",
        scope="OPERATOR",
        purpose="Demo server: free-space percentage below which housekeeping halves every "
        "window (down to a floor per window).",
        default="20",
        profiles=("development", "test"),
        notes=(
            "Read by scripts/demo/demo_housekeeping.py; an unreadable disk path is reported "
            "as not visible, never guessed.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_DISK_DATABASE_PATH",
        scope="OPERATOR",
        purpose="Demo server: filesystem path whose free space is the database volume's "
        "(default: the local PostgreSQL data directory).",
        default="/var/lib/postgresql/data",
        profiles=("development", "test"),
        notes=(
            "Inside the demo container the PostgreSQL volume is not mounted, so the guard "
            "reports it as not visible; point it at a path the container sees when the "
            "database is local.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_DEMO_DISK_SYSTEM_PATH",
        scope="OPERATOR",
        purpose="Demo server: filesystem path whose free space is the system disk's.",
        default="/",
        profiles=("development", "test"),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_UAT_FIXTURE_ALLOWED",
        scope="TOOLING",
        purpose="Acknowledge that a UAT fixture seed may write to the runtime store.",
        sensitivity="internal",
        profiles=("development",),
        notes=("The fixture gate refuses to run in trial or release regardless",),
    ),
    # --- Worker and agent identities ---------------------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_WORKER_PRINCIPAL",
        scope="OPERATOR",
        purpose="Persisted SERVICE principal the headless monitoring worker acts as.",
        required_when="the monitoring worker runs with provider enrichment",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_AGENT_PRINCIPAL",
        scope="TOOLING",
        purpose="Principal id used by the stdio MCP server.",
        default="service:mcp",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_AGENT_ROLE",
        scope="TOOLING",
        purpose="Role used by the stdio MCP server.",
        default="ANALYST",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_AGENT_DATA_SCOPES",
        scope="TOOLING",
        purpose="Comma-separated data scopes used by the stdio MCP server.",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_API_BASE_URL",
        scope="TOOLING",
        purpose="Backend base URL the stdio MCP server calls.",
        default="http://127.0.0.1:8000/api",
    ),
    # --- Public and licensed source access ---------------------------------
    ConfigVar(
        name="GIE_API_KEY",
        scope="OPERATOR",
        purpose="API key for GIE AGSI/ALSI storage and LNG transparency data.",
        sensitivity="secret",
        required_when="GIE storage or LNG ingestion is enabled",
    ),
    ConfigVar(
        name="GIE_API_KEY_FILE",
        scope="OPERATOR",
        purpose="Path to a file holding the GIE API key, read at ingest time.",
        sensitivity="internal",
        required_when=(
            "GIE ingestion is enabled and GIE_API_KEY or the encrypted credential "
            "store does not hold the key"
        ),
        example="",
        notes=(
            "Precedence: GIE_API_KEY, then GIE_API_KEY_FILE, then the encrypted "
            "provider credential store.",
            "Keep the key file outside the repository and readable only by the "
            "runtime account; the file content is never logged.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_BASE_URL",
        scope="OPERATOR",
        purpose=(
            "OpenAI-compatible chat-completions base URL of the model this installation "
            "uses (DeepSeek, OpenAI, Azure OpenAI, Mistral, Qwen, or a self-hosted "
            "vLLM/Ollama)."
        ),
        default="https://api.deepseek.com",
        notes=(
            "HTTPS required; plain HTTP only for a model on a private network. External LLM "
            "calls stay off in trial/release unless EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED "
            "allows them.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_MODEL",
        scope="OPERATOR",
        purpose=("Model name sent to the LLM endpoint."),
        default="deepseek-v4-flash",
        notes=(
            "HTTPS required; plain HTTP only for a model on a private network. External LLM "
            "calls stay off in trial/release unless EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED "
            "allows them.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_PROVIDER_NAME",
        scope="OPERATOR",
        purpose=("Provider label recorded in audit events and shown with LLM answers."),
        default="DEEPSEEK",
        notes=(
            "HTTPS required; plain HTTP only for a model on a private network. External LLM "
            "calls stay off in trial/release unless EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED "
            "allows them.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_API_KEY",
        scope="OPERATOR",
        purpose="API key for the configured model endpoint (DeepSeek or any OpenAI-compatible).",
        sensitivity="secret",
        required_when=(
            "A model endpoint outside the firm's network is enabled and no key is in the "
            "credential store (a self-hosted model on a private address may run without one)"
        ),
        notes=(
            "Overrides the encrypted credential store unless an administrator disabled the "
            "provider. Setting it does not permit external calls: "
            "EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED still decides.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_AI_TIMEOUT_SECONDS",
        scope="OPERATOR",
        purpose=(
            "Hard time limit of one interactive AI call (Why?, Ask, the brief's lead, a "
            "question about an alert); after it the screen carries on without the AI part."
        ),
        default="3",
        example="3",
        notes=("Accepted from 0.5 to 60 seconds; any other value uses the default.",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_AI_DRAFT_TIMEOUT_SECONDS",
        scope="OPERATOR",
        purpose=(
            "Hard time limit of one AI call that drafts text read later (the market report "
            "editor, the background note on a new alert)."
        ),
        default="240",
        example="240",
        notes=("Accepted from 1 to 900 seconds; any other value uses the default.",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_FALLBACK_BASE_URL",
        scope="OPERATOR",
        purpose=(
            "OpenAI-compatible chat-completions base URL of the second (fallback) model "
            "endpoint, tried after the primary on a timeout, a transient error or an open "
            "circuit."
        ),
        example="https://llm-fallback.example.invalid/v1",
        notes=(
            "Absent means one provider, not an error. Same rules as EUROGAS_NEXUS_LLM_BASE_URL: "
            "HTTPS, or plain HTTP only for a model on a private network. It is used only when "
            "EUROGAS_NEXUS_AI_PROVIDER_ORDER names fallback, and it receives nothing until "
            "EUROGAS_NEXUS_AI_PROVIDER_DATA names the data classes it may receive.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_FALLBACK_MODEL",
        scope="OPERATOR",
        purpose="Model name sent to the fallback endpoint.",
        required_when="EUROGAS_NEXUS_LLM_FALLBACK_BASE_URL is set",
        example="fallback-model-id",
        notes=(
            "No default: the model depends on the endpoint. A per-use choice in "
            "EUROGAS_NEXUS_AI_FEATURE_SETTINGS (<use>.model.fallback) overrides it.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_FALLBACK_PROVIDER_NAME",
        scope="OPERATOR",
        purpose="Provider label of the fallback endpoint, recorded on every call it answers.",
        default="CONFIGURED",
        example="FALLBACKCO",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_FALLBACK_API_KEY",
        scope="OPERATOR",
        purpose="API key for the fallback model endpoint.",
        sensitivity="secret",
        required_when=(
            "The fallback endpoint is outside the firm's network (one on a private address may "
            "run without a key)"
        ),
        notes=(
            "A hosted fallback without a key is unavailable, not a start-up error. "
            "EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED and the administrator's AI switches "
            "still decide whether any request leaves.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_TRANSCRIPTION_MODEL",
        scope="OPERATOR",
        purpose=(
            "Speech model the primary endpoint runs for dictation into the search bar "
            "(OpenAI-compatible POST <base>/audio/transcriptions)."
        ),
        notes=(
            "Unset: the primary endpoint offers no speech to text (many chat providers have no "
            "audio API). With no speech model anywhere dictation is off and the microphone is "
            "hidden; nothing fails at start-up. The AI use voice_dictation stays off until an "
            "administrator switches it on. Example: a chat provider with audio, "
            "EUROGAS_NEXUS_LLM_TRANSCRIPTION_MODEL=speech-model-id beside "
            "EUROGAS_NEXUS_LLM_BASE_URL=https://llm.example.invalid/v1.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_FALLBACK_TRANSCRIPTION_MODEL",
        scope="OPERATOR",
        purpose="Speech model the fallback endpoint runs for dictation.",
        notes=(
            "Unset: the fallback endpoint offers no speech to text. Tried after the dedicated "
            "speech endpoint and the primary, on a timeout or a transient error only.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_TRANSCRIPTION_API",
        scope="OPERATOR",
        purpose=(
            "Which speech API the primary endpoint speaks for dictation: openai "
            "(POST <base>/audio/transcriptions, a speech model named) or deepseek_asr "
            "(DeepSeek's POST <host>/v1/tools/asr)."
        ),
        default="openai",
        example="deepseek_asr",
        notes=(
            "Chosen by this setting, never read from the host name. deepseek_asr sends one "
            "multipart field file (no model, no language: DeepSeek detects it), reads text and "
            "duration_ms, and needs no speech model: the endpoint counts as speech-capable "
            "with this setting alone and is recorded as model deepseek-asr (price it as "
            "speech:deepseek-asr=<price>/hour). It takes 16-bit PCM WAV or Ogg Opus only, at "
            "most 120 s and 8 MiB; a clip in another format skips this endpoint before any "
            "connection and goes to the next endpoint that takes it. The base URL is the one "
            "used for DeepSeek chat (https://api.deepseek.com or https://api.deepseek.com/v1).",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_FALLBACK_TRANSCRIPTION_API",
        scope="OPERATOR",
        purpose=(
            "Which speech API the fallback endpoint speaks for dictation: openai "
            "(POST <base>/audio/transcriptions, a speech model named) or deepseek_asr "
            "(DeepSeek's POST <host>/v1/tools/asr)."
        ),
        default="openai",
        example="deepseek_asr",
        notes=(
            "Chosen by this setting, never read from the host name. deepseek_asr sends one "
            "multipart field file (no model, no language: DeepSeek detects it), reads text and "
            "duration_ms, and needs no speech model: the endpoint counts as speech-capable "
            "with this setting alone and is recorded as model deepseek-asr (price it as "
            "speech:deepseek-asr=<price>/hour). It takes 16-bit PCM WAV or Ogg Opus only, at "
            "most 120 s and 8 MiB; a clip in another format skips this endpoint before any "
            "connection and goes to the next endpoint that takes it. The base URL is the one "
            "used for DeepSeek chat (https://api.deepseek.com or https://api.deepseek.com/v1).",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_SPEECH_API",
        scope="OPERATOR",
        purpose=(
            "Which speech API the dedicated speech endpoint speaks for dictation: openai "
            "(POST <base>/audio/transcriptions, a speech model named) or deepseek_asr "
            "(DeepSeek's POST <host>/v1/tools/asr)."
        ),
        default="openai",
        example="deepseek_asr",
        notes=(
            "Chosen by this setting, never read from the host name. deepseek_asr sends one "
            "multipart field file (no model, no language: DeepSeek detects it), reads text and "
            "duration_ms, and needs no speech model: the endpoint counts as speech-capable "
            "with this setting alone and is recorded as model deepseek-asr (price it as "
            "speech:deepseek-asr=<price>/hour). It takes 16-bit PCM WAV or Ogg Opus only, at "
            "most 120 s and 8 MiB; a clip in another format skips this endpoint before any "
            "connection and goes to the next endpoint that takes it. The base URL is the one "
            "used for DeepSeek chat (https://api.deepseek.com or https://api.deepseek.com/v1).",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_SPEECH_BASE_URL",
        scope="OPERATOR",
        purpose=(
            "OpenAI-compatible base URL of a dedicated speech-to-text endpoint for dictation, "
            "for a chat provider with no audio API or a Whisper-compatible server on the "
            "firm's own network."
        ),
        notes=(
            "Absent means no dedicated speech endpoint, not an error. Same rules as "
            "EUROGAS_NEXUS_LLM_BASE_URL: HTTPS, or plain HTTP only on a private network (then "
            "no key is needed), e.g. http://10.0.0.20:8000/v1 for a local Whisper-compatible "
            "server. It only transcribes, never answers a chat call; it is tried first for "
            "dictation and receives nothing until EUROGAS_NEXUS_AI_PROVIDER_DATA names it "
            "(speech=public,book).",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_SPEECH_MODEL",
        scope="OPERATOR",
        purpose="Speech model sent to the dedicated speech endpoint.",
        required_when="EUROGAS_NEXUS_LLM_SPEECH_BASE_URL is set",
        notes=("No default: the model depends on the endpoint (e.g. speech-model-id).",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_SPEECH_PROVIDER_NAME",
        scope="OPERATOR",
        purpose="Provider label of the speech endpoint, recorded on every call it answers.",
        default="CONFIGURED",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_LLM_SPEECH_API_KEY",
        scope="OPERATOR",
        purpose="API key for the dedicated speech endpoint.",
        sensitivity="secret",
        required_when=(
            "The speech endpoint is outside the firm's network (one on a private address may "
            "run without a key)"
        ),
        notes=(
            "A hosted speech endpoint without a key is unavailable, not a start-up error.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_AI_SPEECH_TIMEOUT_SECONDS",
        scope="OPERATOR",
        purpose=(
            "Hard time limit of one dictation call (upload and transcription of a spoken "
            "question) while the person waits."
        ),
        default="20",
        example="20",
        notes=("Accepted from 2 to 60 seconds; any other value uses the default.",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_AI_SPEECH_MAX_SECONDS",
        scope="OPERATOR",
        purpose="Longest clip dictation accepts, in seconds (the browser stops recording there).",
        default="30",
        example="30",
        notes=(
            "Accepted from 5 to 60 seconds; any other value uses the default. A clip is also "
            "refused above 2 MB, whatever its length.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_AI_PROVIDER_ORDER",
        scope="OPERATOR",
        purpose=(
            "Model providers to try, first is the first choice, comma separated: primary (the "
            "endpoint of EUROGAS_NEXUS_LLM_BASE_URL) and fallback (the endpoint of "
            "EUROGAS_NEXUS_LLM_FALLBACK_BASE_URL)."
        ),
        default="primary",
        example="primary,fallback",
        notes=(
            "The next provider is asked only after a timeout, a transient error or an open "
            "circuit on the one before, with the same payload and the same checks; never after "
            "a refusal. Zero, one or two providers may be configured.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_AI_PROVIDER_DATA",
        scope="OPERATOR",
        purpose=(
            "Which data classes each provider may receive: <provider>=<class>,<class>;... with "
            "classes public, market, book, document, deal_level, counterparty_names, or *."
        ),
        default="primary=*",
        example="primary=*;fallback=public,market",
        notes=(
            "A provider not named receives nothing, except primary, which receives "
            "every class the administrator's AI data sharing allows (as before). Licensed "
            "market data also needs its licence to allow it (application/ai_licence.py).",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_AI_FEATURE_SETTINGS",
        scope="OPERATOR",
        purpose=(
            "Per AI use: <use>.ttl, .daily_calls, .max_tokens, .timeout or .model.<provider>, "
            "as <use>.<key>=<value>;... (uses are listed in domain/ai/register.py)."
        ),
        example=(
            "news_note.ttl=900;answer.model.primary=primary-model-id;"
            "answer.model.fallback=fallback-model-id"
        ),
        notes=(
            "max_tokens and timeout can only lower what the use has. A model not evaluated for "
            "the use's prompt version is recorded as such on every call.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_AI_PRICES",
        scope="OPERATOR",
        purpose=(
            "Declared model prices per million tokens for the AI cost record: "
            "<provider>:<model>=<input>/<output>[ <currency>];... where provider is primary or "
            "fallback and model is the id the endpoint runs (currency USD if omitted)."
        ),
        # Speech models are priced per minute or second of audio: speech:<model>=0.006/min.
        example="primary:primary-model-id=0.30/1.20 USD;fallback:fallback-model-id=0.10/0.50 USD",
        notes=(
            "A model with no declared price is recorded with no cost; no price is guessed. "
            "Check the provider's current price list before declaring one.",
            "A speech model is priced per minute or second of audio: "
            "<provider>:<model>=<price>/hour, /min or /s[ <currency>], provider speech, primary or "
            "fallback.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_WHOLE_BOOK_REPLAN_BUDGET_SECONDS",
        scope="OPERATOR",
        purpose=(
            "The wall-clock time one live whole-book re-plan may take in all: reading the "
            "book, the best plan, then the contract endings and the steps' worth in what is "
            "left."
        ),
        default="120",
        notes=(
            "Accepted from 10 to 1800 seconds. Each solve runs for at most what is left (and "
            "never more than 10 s). What was not worked out in time is marked so in the stored "
            "plan; a best plan not solved in time is a failed re-plan and the plan in force "
            "stays the last good one.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_WHOLE_BOOK_WHAT_IF_BUDGET_SECONDS",
        scope="OPERATOR",
        purpose="The time one whole-book what-if may spend solving, every plan of it together.",
        default="60",
        notes=(
            "Accepted from 5 to 600 seconds. A what-if that finishes in time is unchanged; a "
            "step not costed in time is marked so.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_WHOLE_BOOK_STALE_ALERT_MINUTES",
        scope="OPERATOR",
        purpose=(
            "How long the whole-book plan may go without a good re-plan (each attempt since "
            "it failed) before the desk is alerted once."
        ),
        default="15",
        notes=(
            "Accepted from 1 to 1440 minutes. The plan in force stays the last good one and "
            "the plan panel says when re-planning failed and why from the first failure.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_STREAM_POLL_SECONDS",
        scope="OPERATOR",
        purpose=(
            "How often the live-update poller reads new prices, trades and alerts for every "
            "open stream: the bound from a price arriving at the server to its notice on the "
            "stream."
        ),
        default="1.5",
        example="0.15",
        notes=(
            "Accepted from 0.1 to 10 seconds. The small desk's 200 ms target needs about 0.15; "
            "each poll is one shared read per source for all streams of the process.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_NTP_SERVER",
        scope="OPERATOR",
        purpose=(
            "NTP server the clock check measures the server's offset against "
            "(health, /metrics, the Runtime page); 'off' skips the measurement."
        ),
        default="pool.ntp.org",
        example="pool.ntp.org",
        notes=(
            "The synchronisation state is read from the kernel either way; without an NTP "
            "answer the kernel's own error estimate is reported.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_PUBLICATION_WATCH",
        scope="OPERATOR",
        purpose=(
            "The scheduler's publication watch (public calendars the terms allow fetching, "
            "such as ENTSOG's auction calendar); 'off' stops it."
        ),
        default="on",
        example="off",
        notes=(
            "Each publication keeps its own interval (ENTSOG's calendar: daily); robots.txt is "
            "read first. An installation without outbound network can switch it off.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_NEWS_POLL",
        scope="OPERATOR",
        purpose=(
            "The scheduler's news poll (the public feeds whose terms allow storing a "
            "headline or summary, and the REMIT messages already held); 'off' stops it."
        ),
        default="on",
        example="on",
        notes=(
            "Each source keeps its own interval and its host's robots.txt is read first; no "
            "source needs a key. An installation without outbound network can switch it off.",
        ),
    ),
    ConfigVar(
        name="DEEPSEEK_API_KEY",
        scope="OPERATOR",
        purpose="Accepted alias of EUROGAS_NEXUS_LLM_API_KEY for the DeepSeek provider.",
        sensitivity="secret",
        notes=("Prefer EUROGAS_NEXUS_LLM_API_KEY; when both are set the canonical name wins.",),
    ),
    ConfigVar(
        name="EIA_API_KEY",
        scope="OPERATOR",
        purpose="API key for the US EIA open-data API (Henry Hub daily spot price).",
        sensitivity="secret",
        required_when="Henry Hub ingestion (scripts/ops/ingest_eia.py) fetches from EIA",
        notes=(
            "Free on registration at eia.gov/opendata; EIA data is public domain. The key "
            "is sent as a query parameter and never logged.",
        ),
    ),
    ConfigVar(
        name="ENTSOE_SECURITY_TOKEN",
        scope="OPERATOR",
        purpose=(
            "Security token for the ENTSO-E Transparency Platform (day-ahead power prices, "
            "load, wind, solar and gas-fired generation)."
        ),
        sensitivity="secret",
        required_when="power ingestion (scripts/ops/ingest_power.py) fetches from ENTSO-E",
        notes=(
            "Free after registering on transparency.entsoe.eu and requesting API access; "
            "the token is sent as a query parameter and never logged.",
        ),
    ),
    # --- The firm's own bank (TAR-2): Societe Generale rate connector -------
    ConfigVar(
        name="EUROGAS_NEXUS_SOCGEN_API_CONFIG_FILE",
        scope="OPERATOR",
        purpose=(
            "Path to the JSON endpoint configuration of the firm's Societe Generale rate API "
            "(base URL, auth scheme, token URL, client id, paths, field mapping)."
        ),
        sensitivity="internal",
        required_when=(
            "the SOCGEN institution is configured with access api and the src-bank-socgen "
            "feed is to fetch"
        ),
        example="",
        notes=(
            "Unset: the connector makes no network call and reports not connected.",
            "Every value in it comes from the firm's agreement with the bank; it holds no "
            "secret (a secret key in it is refused). Keep it outside the repository.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_SOCGEN_API_SECRET",
        scope="OPERATOR",
        purpose=(
            "The firm's own Societe Generale API secret: the OAuth client secret or the API "
            "key, as the endpoint configuration's auth scheme says."
        ),
        sensitivity="secret",
        required_when="the src-bank-socgen feed is to fetch and no key file or stored key is set",
        notes=(
            "Precedence: this variable, then EUROGAS_NEXUS_SOCGEN_API_SECRET_FILE, then the "
            "encrypted provider credential store (provider SOCGEN).",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_SOCGEN_API_SECRET_FILE",
        scope="OPERATOR",
        purpose="Path to a file holding the firm's Societe Generale API secret.",
        sensitivity="internal",
        example="",
        notes=(
            "Keep the file outside the repository and readable only by the runtime account; "
            "its content is never logged.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_COST_SOURCE_URL",
        scope="TOOLING",
        purpose="Endpoint the cost-observation refresh reads.",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_COST_SOURCE_SYSTEM",
        scope="TOOLING",
        purpose="Source-system label applied by the cost-observation refresh.",
        default="TSO_TARIFFS",
    ),
    # --- Release and supply-chain tooling ----------------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_RELEASE_BASE_URL",
        scope="TOOLING",
        purpose="Base URL the release smoke test calls.",
        default="http://127.0.0.1:8000/api",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_SIGNTOOL_PATH",
        scope="TOOLING",
        purpose="Path to signtool.exe for Windows Authenticode signing.",
        required_when="signed Windows artifacts are produced",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_GPG_SIGNING_KEY_ID",
        scope="TOOLING",
        purpose="GPG key id used to sign release artifacts.",
        required_when="GPG-signed release artifacts are produced",
    ),
    ConfigVar(
        name="WINDOWS_SIGNING_CERT_PATH",
        scope="TOOLING",
        purpose="Path to the Windows code-signing certificate.",
        sensitivity="secret",
        required_when="signed Windows artifacts are produced",
    ),
    ConfigVar(
        name="WINDOWS_SIGNING_PASSWORD",
        scope="TOOLING",
        purpose="Password for the Windows code-signing certificate.",
        sensitivity="secret",
        required_when="signed Windows artifacts are produced",
    ),
    ConfigVar(
        name="WINDOWS_SIGNING_TIMESTAMP_URL",
        scope="TOOLING",
        purpose="RFC 3161 timestamp authority used when signing.",
        default="http://timestamp.digicert.com",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_WINDOWS_CODE_SIGNING_ENABLED",
        scope="TOOLING",
        purpose="Optionally sign the Windows artifacts with a configured certificate.",
        default="0",
        notes=("Optional; signing is not a release requirement",),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_GPG_SIGNING_ENABLED",
        scope="TOOLING",
        purpose="Request GPG signing of the release artifacts.",
        default="0",
    ),
    # --- Deployment bundle identity ----------------------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_API_IMAGE",
        scope="OPERATOR",
        purpose="Container image reference the deployment compose file runs.",
        required_when="deploying with deploy/runtime/compose.yaml",
        example="registry.example.com/eurogas-nexus-api@sha256:0000...",
        external_reader="compose",
        notes=(
            "Pin by digest rather than tag so a rollback names an immutable image",
            "The operator ZIP writes this into the bundle's environment file",
        ),
    ),
    ConfigVar(
        name="EUROGAS_G8_SELECTION_EVIDENCE",
        scope="TOOLING",
        purpose="Path the security-acceptance runner reports its evidence into.",
        sensitivity="internal",
        emitted_only=True,
        notes=(
            "Read by the runner snippet this product writes into an evidence file, "
            "not by the product's own process",
        ),
    ),
    # --- SDK and CLI client-side identity ----------------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_API_TOKEN",
        scope="OPERATOR",
        purpose="Alias for EUROGAS_NEXUS_PUBLIC_API_TOKEN accepted by the SDK and CLI.",
        sensitivity="secret",
        aliases=("EUROGAS_NEXUS_PUBLIC_API_TOKEN",),
        notes=(
            "The SDK reads EUROGAS_NEXUS_PUBLIC_API_TOKEN first and falls back to "
            "this older client-side name, so an existing SDK environment keeps working",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_PRINCIPAL",
        scope="OPERATOR",
        purpose="Principal name the SDK/CLI attributes its requests to.",
        sensitivity="internal",
        notes=(
            "Sent as X-Eurogas-Principal. It is an attribution label, not a "
            "credential: the deployment token is what authenticates the caller",
        ),
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_IDENTITY_BEARER",
        scope="OPERATOR",
        purpose="Identity key the SDK/CLI presents as X-Eurogas-Identity.",
        sensitivity="secret",
        notes=(
            "Prefer a per-caller identity key over the shared deployment token so "
            "role floors and data scopes are actually enforced",
        ),
    ),
    # --- UAT SDK acceptance example ----------------------------------------
    ConfigVar(
        name="EUROGAS_UAT_API_BASE_URL",
        scope="TOOLING",
        purpose="Explicit API origin the UAT SDK economics example calls.",
        sensitivity="public",
        required_when="running scripts/examples/lng_capacity_economics.py",
        example="http://127.0.0.1:8000",
        notes=(
            "No implicit default: the example refuses to run without an explicit origin.",
            "Must be an http(s) origin only, with no path, query, fragment or credentials.",
            "Loopback origins (127.0.0.1, localhost, ::1) need no further opt-in.",
        ),
    ),
    ConfigVar(
        name="EUROGAS_UAT_ALLOW_NON_LOOPBACK",
        scope="TOOLING",
        purpose="Opt in to an explicit non-loopback UAT API for the SDK economics example.",
        sensitivity="public",
        notes=(
            "Unset or empty keeps the example loopback-only; exactly '1' opts in.",
            "Any other value is refused.",
            "An opted-in non-loopback API origin must use HTTPS.",
        ),
    ),
    # --- Build metadata (stamped, not operator-set) ------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_BUILD_GIT_SHA",
        scope="BUILD_METADATA",
        purpose="Commit SHA stamped into the build.",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_BUILD_GIT_REF",
        scope="BUILD_METADATA",
        purpose="Git ref stamped into the build.",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_BUILD_RUN_ID",
        scope="BUILD_METADATA",
        purpose="CI run identity stamped into the build.",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_BUILD_TIMESTAMP",
        scope="BUILD_METADATA",
        purpose="Build timestamp stamped into the build.",
    ),
    # --- Test-only ----------------------------------------------------------
    ConfigVar(
        name="EUROGAS_NEXUS_TEST_TMP_ROOT",
        scope="TEST_ONLY",
        purpose="Temporary root the test suite writes into.",
        default=".tmp_work",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_TEST_ANONYMOUS",
        scope="TEST_ONLY",
        purpose="Opt a test out of the suite's automatic deployment-token header.",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_ACK_INTEGRATION_TEST",
        scope="TEST_ONLY",
        purpose="Acknowledge the PostgreSQL acknowledgement integration test.",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_CONTRACT_REVISION_INTEGRATION_TEST",
        scope="TEST_ONLY",
        purpose="Acknowledge the contract-revision PostgreSQL integration test.",
    ),
    ConfigVar(
        name="EUROGAS_NEXUS_PAYMENT_TERMS_INTEGRATION_TEST",
        scope="TEST_ONLY",
        purpose="Acknowledge the payment-terms PostgreSQL integration test.",
    ),
    ConfigVar(
        name="EUROGAS_EXPECT_RUST_KERNEL",
        scope="TEST_ONLY",
        purpose=(
            "Set to 1 by the CI job that builds the pinned compute kernel: a kernel parity "
            "test then fails unless the Rust library is the loaded backend "
            "(tests/support/rust_kernel.py)."
        ),
    ),
)

CONFIG_VARS_BY_NAME: dict[str, ConfigVar] = {var.name: var for var in CONFIG_VARS}

OPERATOR_CONFIG_VARS: tuple[ConfigVar, ...] = tuple(
    var for var in CONFIG_VARS if var.scope == "OPERATOR"
)

SECRET_CONFIG_VARS: tuple[ConfigVar, ...] = tuple(
    var for var in CONFIG_VARS if var.sensitivity == "secret"
)
