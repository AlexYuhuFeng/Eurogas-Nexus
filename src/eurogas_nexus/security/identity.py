"""Import-safe R32 identity and authorization primitives.

The supported production identity model is a local PostgreSQL principal
(``USER`` or ``SERVICE``) authenticated by a hashed bearer API key. Company
SSO/OIDC remains deferred to a separately reviewed R32A; no identity-provider
call or OIDC dependency is introduced here.

Roles and data scopes are the authorization inputs consumed by the FastAPI
permission dependency.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

PUBLIC_BASELINE_SOURCE_FAMILIES = frozenset(
    {
        "operator-input",
        "ENTSOG",
        "GIE",
        "ECB",
        "Weather",
        # Benchmark-rate administrators (SONIA, SOFR): free public fixings.
        "BOE",
        "NYFED",
        # ENTSO-E Transparency: free power-system data (token required, attribution).
        "ENTSOE",
        # Elexon BMRS: Great Britain power-system data, open licence with attribution.
        "ELEXON",
        # National Gas data portal: GB gas-system open data (attribution).
        "NATIONAL_GAS",
        # The same portal's GB NTS demand (src-national-gas-demand), its own source system.
        "NATIONAL_GAS_DEMAND",
        # REMIT urgent market messages: inside information operators must publish.
        "REMIT",
        # US Energy Information Administration: public-domain government data.
        "EIA",
        # Gassco (Norwegian Continental Shelf): public real-time flows & UMMs.
        "GASSCO",
        # EU legal acts (EUR-Lex, reusable with acknowledgement): the CAM network code's
        # standard auction calendar, derived from the regulation's own rule (TAR-1).
        "EU_REGULATION",
    }
)

LEGACY_PUBLIC_TOKEN_PRINCIPAL_ID = "service:public-api"
IDENTITY_HEADER = "X-Eurogas-Identity"
IDENTITY_BEARER_PREFIX = "nexus_"


class Role(StrEnum):
    """Local identity roles, least-privilege ordered.

    REVIEWER can record analytical human-review decisions but has no
    research-edit or operator rights. SCHEDULER reads what a viewer reads, records the
    status of gas-day nominations and terminal steps, and runs scheduling/storage
    planning assessments (nothing is sent). RESEARCHER runs research, spreads, scenarios
    and optimization without commercial write rights (portfolio.write / gas_day.record),
    separating research/quant staff from front-office traders/originators (ANALYST).
    No execution-oriented roles exist.
    """

    VIEWER = "VIEWER"
    SCHEDULER = "SCHEDULER"
    REVIEWER = "REVIEWER"
    RESEARCHER = "RESEARCHER"
    ANALYST = "ANALYST"
    OPERATOR = "OPERATOR"
    ADMIN = "ADMIN"


ROLE_RANK: dict[Role, int] = {
    Role.VIEWER: 0,
    Role.SCHEDULER: 1,
    Role.REVIEWER: 2,
    Role.RESEARCHER: 3,
    Role.ANALYST: 4,
    Role.OPERATOR: 5,
    Role.ADMIN: 6,
}


def primary_role(roles: list[str] | tuple[str, ...]) -> str:
    """The highest-ranked of ``roles`` (unknown names rank lowest), for the primary role column."""

    def rank(value: str) -> int:
        try:
            return ROLE_RANK[Role(str(value).upper())]
        except ValueError:
            return -1

    return max(roles, key=rank)


@dataclass(frozen=True)
class IdentityAuthError(Exception):
    """Safe identity authentication error; never carries key material."""

    code: str
    status_code: int
    message: str

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


@dataclass(frozen=True, slots=True)
class AuthenticatedPrincipal:
    """Typed authenticated identity attached to ``request.state.identity``."""

    principal_id: str
    name: str
    principal_type: str
    role: str
    status: str
    data_scopes: tuple[str, ...] = ()
    roles: tuple[str, ...] = ()
    email: str | None = None
    identity_source: str = "LOCAL"
    auth_method: str = "identity_key"
    # Declared job functions and home office: experience composition only, never a grant.
    job_functions: tuple[str, ...] = ()
    office: str | None = None


@dataclass(frozen=True, slots=True)
class NewApiKey:
    """A newly generated API key returned exactly once."""

    key_id: str
    bearer: str
    key_prefix: str
    key_hash: str
    display_name: str
    created_at_utc: datetime = field(default_factory=lambda: datetime.now(UTC))


def role_value(value: str | None) -> Role:
    """Normalize a role string to the Role enum or fail closed."""

    normalized = (value or "").strip().upper()
    try:
        return Role(normalized)
    except ValueError as exc:
        raise IdentityAuthError(
            code="identity_role_invalid",
            status_code=422,
            message=(
                f"Unsupported role {value!r}; expected one of "
                f"{[item.value for item in Role]}."
            ),
        ) from exc


def role_allows(actual: str | Role, required: str | Role) -> bool:
    """Return whether ``actual`` satisfies ``required`` (ADMIN is superuser)."""

    try:
        actual_role = actual if isinstance(actual, Role) else Role(str(actual).upper())
        required_role = required if isinstance(required, Role) else Role(str(required).upper())
    except ValueError:
        return False
    return ROLE_RANK[actual_role] >= ROLE_RANK[required_role]


def legacy_public_token_principal() -> AuthenticatedPrincipal:
    """The principal of the static deployment API token (security review H3).

    In ``service`` mode (the default in trial and release) a service principal with the
    configured role and data scopes; in the deprecated ``legacy_operator`` mode the historical
    single-trust-domain OPERATOR with ``*`` (see ``security/deployment_token.py``).
    """

    from eurogas_nexus.security.deployment_token import (
        SERVICE,
        service_role,
        service_scopes,
        token_mode,
    )

    if token_mode() == SERVICE:
        role = service_role()
        return AuthenticatedPrincipal(
            principal_id=LEGACY_PUBLIC_TOKEN_PRINCIPAL_ID,
            name="public-api",
            principal_type="SERVICE",
            role=role,
            status="ACTIVE",
            data_scopes=service_scopes(),
            roles=(role,),
            identity_source="LOCAL",
            auth_method="legacy_public_token",
        )
    return AuthenticatedPrincipal(
        principal_id=LEGACY_PUBLIC_TOKEN_PRINCIPAL_ID,
        name="public-api",
        principal_type="SERVICE",
        role=Role.OPERATOR.value,
        status="ACTIVE",
        # OPERATOR no longer reads positions or limits by role (security review H1); the
        # compatibility caller keeps its historical reach through explicit grants.
        data_scopes=("*", "PERM:portfolio.read", "PERM:risk.limits.read"),
        roles=(Role.OPERATOR.value,),
        identity_source="LOCAL",
        auth_method="legacy_public_token",
    )


def generate_api_key(*, key_id: str, display_name: str) -> NewApiKey:
    """Generate a bearer key and return its hash plus one-time plaintext."""

    secret = secrets.token_urlsafe(32)
    bearer = f"{IDENTITY_BEARER_PREFIX}{key_id}_{secret}"
    return NewApiKey(
        key_id=key_id,
        bearer=bearer,
        key_prefix=bearer[:16],
        key_hash=hash_key_secret(secret),
        display_name=display_name,
    )


def hash_key_secret(secret: str) -> str:
    """Return the non-reversible digest for a key secret.

    When ``EUROGAS_NEXUS_SECRET_KEY`` is configured, new keys use a keyed
    HMAC-SHA256 digest (``hmac:...``). Unkeyed deployments retain the legacy
    SHA-256 format for compatibility; both formats verify.
    """

    import os

    raw_key = os.environ.get("EUROGAS_NEXUS_SECRET_KEY", "").strip()
    if raw_key:
        digest = hmac.new(
            raw_key.encode("utf-8"),
            secret.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return f"hmac:{digest}"
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def verify_key_hash(secret: str, expected_hash: str) -> bool:
    """Constant-time compare a provided key secret against its stored hash."""

    expected = expected_hash or ""
    if expected.startswith("hmac:"):
        import os

        # The current key and, during a rotation, the previous ones (security review M9).
        keys = [os.environ.get("EUROGAS_NEXUS_SECRET_KEY", "").strip()] + [
            item.strip()
            for item in os.environ.get("EUROGAS_NEXUS_SECRET_KEY_PREVIOUS", "").split(",")
        ]
        matched = False
        for raw_key in (key for key in keys if key):
            digest = hmac.new(
                raw_key.encode("utf-8"),
                secret.encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            matched = hmac.compare_digest(digest, expected.removeprefix("hmac:")) or matched
        return matched
    return hmac.compare_digest(hash_key_secret(secret), expected)


def parse_identity_bearer(value: str | None) -> tuple[str, str] | None:
    """Parse ``nexus_<key_id>_<secret>`` without exposing secrets in errors."""

    token = (value or "").strip()
    if not token.startswith(IDENTITY_BEARER_PREFIX):
        return None
    parts = token.split("_", 2)
    if len(parts) != 3 or not parts[1] or not parts[2]:
        return None
    return parts[1], parts[2]


def normalize_data_scope(value: str) -> str:
    """Normalize one data-scope family for storage/compare."""

    return (value or "").strip()


def source_family_for_entitlement(source_system: str) -> str:
    """Map a source system to its commercial entitlement family."""

    value = (source_system or "").strip()
    return value.removesuffix("_Sim") if value.endswith("_Sim") else value


#: The identity source of a caller that presented nothing, on a deployment that trusts its
#: network (``EUROGAS_NEXUS_ALLOW_ANONYMOUS_CALLERS``): it reads as the deployment's
#: compatibility principal, but is nobody the firm has identified.
ANONYMOUS_IDENTITY_SOURCE = "ANONYMOUS"


def is_anonymous(principal: AuthenticatedPrincipal | None) -> bool:
    """Whether the caller presented no credential at all (see above)."""

    return principal is None or principal.identity_source == ANONYMOUS_IDENTITY_SOURCE


def is_consented_family(source_system: str | None) -> bool:
    """A source fetched under a publisher's written consent (owner, 2026-11-28).

    Its scope is the firm's own use: every identified user of the firm reads it, an anonymous
    caller never does, and no export meant for outside the firm carries it
    (``domain/publications/consents``).
    """

    from eurogas_nexus.domain.publications.consents import consented_source_families

    return source_family_for_entitlement(source_system or "") in consented_source_families()


def consented_row_allowed(principal: AuthenticatedPrincipal | None, source_system: str | None
                          ) -> bool:
    """False only for a consented family's row asked for by an anonymous caller."""

    return not (is_consented_family(source_system) and is_anonymous(principal))


def principal_allows_source_family(
    principal: AuthenticatedPrincipal,
    source_system: str,
) -> bool:
    """Fail-closed row-level commercial-data entitlement check.

    Public baseline families are available to every active authenticated
    principal. A family fetched under a publisher's written consent is available to every
    identified principal of the firm (its scope is the firm's own use) and never to an
    anonymous caller. Commercial families (EEX, Trayport, ICE_OCM, etc.) require an
    explicit ``*`` or family grant in ``data_scopes``; unknown families always
    return False.
    """

    allowed, noted = source_family_decision(principal, source_system)
    if noted:
        from eurogas_nexus.governance.usage import note_licensed_read

        note_licensed_read(noted)
    return allowed


def source_family_decision(
    principal: AuthenticatedPrincipal,
    source_system: str,
) -> tuple[bool, str | None]:
    """The decision :func:`principal_allows_source_family` makes, without noting anything.

    Returns whether the row may be read and the family that one such read notes as licensed use
    (``None`` when it notes nothing). The decision depends only on the principal and the source
    system, so a filter over many rows may decide once per source; the note is a record of each
    read, so it is made once per row read, exactly as the per-row check makes it.
    """

    family = source_family_for_entitlement(source_system)
    if not family:
        return False, None
    if family in PUBLIC_BASELINE_SOURCE_FAMILIES:
        return True, None
    if is_consented_family(family):
        if is_anonymous(principal):
            return False, None
        # Noted like a licensed read, so a file built from it is decided "internal use only".
        return True, family
    scopes = {normalize_data_scope(scope).casefold() for scope in principal.data_scopes}
    allowed = "*" in scopes or family.casefold() in scopes
    # GOV-1 (P6): a licensed family read in a request is recorded as usage.
    return allowed, (family if allowed else None)
