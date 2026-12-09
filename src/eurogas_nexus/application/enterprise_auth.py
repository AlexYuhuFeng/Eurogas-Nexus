"""Enterprise authentication application service (OIDC + sessions).

Authorization-code + PKCE login resolves issuer+subject to a local principal,
creates a backend session, and never returns OIDC tokens to the browser. The
desktop flow returns one short-lived opaque session token for in-memory use.

Deliberate fail-closed behaviour change (authentication-first entry):
just-in-time provisioning under ``approved_domain`` mode no longer grants
access. A first SSO login for an unknown, approved-domain identity registers
the issuer+subject mapping and a principal whose status is ``PENDING``
(``PENDING_IDENTITY_STATUS``), and ``_principal_for_identity`` then rejects the
login with ``identity_pending_approval``. Only an administrator activating that
principal can complete the login. Pre-provisioned identities that are already
``ACTIVE`` are unaffected.

The same session-creation path (``create_principal_session``) is shared by the
OIDC flows and the development-only credential login, so every interactive
login issues an equivalent opaque backend session.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from eurogas_nexus.db.models import IdentityPrincipalRecord
from eurogas_nexus.db.repositories import identity as identity_repository
from eurogas_nexus.db.repositories.security import (
    consume_oidc_authorization_state,
    create_external_identity,
    create_oidc_authorization_state,
    create_session,
    find_external_identity,
    hash_code_verifier,
)
from eurogas_nexus.domain.dataops.contracts import as_utc
from eurogas_nexus.security.authorization import (
    permissions_for_principal,
)
from eurogas_nexus.security.identity import (
    AuthenticatedPrincipal,
    Role,
    primary_role,
    role_value,
)
from eurogas_nexus.security.oidc import (
    OidcValidationError,
    approved_domains,
    exchange_authorization_code,
    groups_role_map,
    groups_scope_map,
    oidc_authorization_url,
    provisioning_mode,
    validate_oidc_access_token,
)

SESSION_COOKIE = "eurogas_session"
OIDC_VERIFIER_COOKIE = "eurogas_oidc_verifier"
# Status of a principal created by just-in-time provisioning: registered but
# not approved. It never authenticates until an administrator activates it.
PENDING_IDENTITY_STATUS = "PENDING"


class LoginStart:
    """Login-start result: state, verifier and provider URL."""

    def __init__(self, state: str, verifier: str, url: str) -> None:
        self.state = state
        self.verifier = verifier
        self.url = url


class LoginResult:
    """Completed login: principal id and one-time session token."""

    def __init__(self, principal_id: str, session_token: str, principal_name: str) -> None:
        self.principal_id = principal_id
        self.session_token = session_token
        self.principal_name = principal_name


def pkce_pair() -> tuple[str, str]:
    """Return ``(verifier, S256 challenge)`` for one login.

    RFC 7636 section 4.2 defines the S256 challenge as
    ``BASE64URL-ENCODE(SHA256(ASCII(code_verifier)))`` with the padding removed.
    A conformant authorization server recomputes that value from the verifier
    sent to the token endpoint and rejects the exchange with ``invalid_grant``
    when the two differ, so a hex digest here fails every login against a
    compliant provider. RFC 7636 section 4.1 also requires the verifier to be a
    high-entropy string of unreserved characters, which ``token_urlsafe`` gives.
    """

    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    return verifier, challenge


def start_browser_login(
    session: Session,
    *,
    redirect_uri: str,
    http_get: Callable[..., Any] | None = None,
    now_utc: datetime | None = None,
) -> LoginStart:
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    verifier, challenge = pkce_pair()
    now = as_utc(now_utc or datetime.now(UTC))
    create_oidc_authorization_state(
        session,
        state=state,
        code_challenge=challenge,
        code_challenge_method="S256",
        code_verifier=verifier,
        nonce=nonce,
        redirect_uri=redirect_uri,
        flow_type="browser",
        client_type="browser",
        now_utc=now,
    )
    url = oidc_authorization_url(
        state=state,
        code_challenge=challenge,
        redirect_uri=redirect_uri,
        nonce=nonce,
        http_get=http_get,
    )
    return LoginStart(state=state, verifier=verifier, url=url)


def _validate_desktop_redirect_uri(redirect_uri: str) -> str:
    """Validate that a desktop OIDC redirect_uri targets a loopback HTTP callback."""

    from urllib.parse import urlsplit

    uri = (redirect_uri or "").strip()
    try:
        parts = urlsplit(uri)
        port = parts.port
    except ValueError as exc:
        raise OidcValidationError(
            code="oidc_redirect_invalid",
            status_code=422,
            message="Desktop redirect_uri must be a valid loopback http URI.",
        ) from exc
    host = (parts.hostname or "").lower()
    if (
        parts.scheme.lower() != "http"
        or host not in {"127.0.0.1", "localhost", "::1"}
        or port is None
        or not (1 <= port <= 65535)
        or parts.username is not None
        or parts.password is not None
        or parts.fragment
    ):
        raise OidcValidationError(
            code="oidc_redirect_invalid",
            status_code=422,
            message=(
                "Desktop redirect_uri must use http on 127.0.0.1, localhost, or ::1 "
                "with an explicit port and no userinfo or fragment."
            ),
        )
    return uri


def start_desktop_login(
    session: Session,
    *,
    code_challenge: str,
    code_verifier: str,
    redirect_uri: str,
    http_get: Callable[..., Any] | None = None,
    now_utc: datetime | None = None,
) -> LoginStart:
    """Register a desktop PKCE authorization request and return provider URL."""

    redirect_uri = _validate_desktop_redirect_uri(redirect_uri)
    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    now = as_utc(now_utc or datetime.now(UTC))
    create_oidc_authorization_state(
        session,
        state=state,
        code_challenge=code_challenge,
        code_challenge_method="S256",
        code_verifier=code_verifier,
        nonce=nonce,
        redirect_uri=redirect_uri,
        flow_type="desktop",
        client_type="desktop",
        now_utc=now,
    )
    url = oidc_authorization_url(
        state=state,
        code_challenge=code_challenge,
        redirect_uri=redirect_uri,
        nonce=nonce,
        http_get=http_get,
    )
    return LoginStart(state=state, verifier=code_verifier, url=url)


def create_principal_session(
    session: Session,
    *,
    principal: IdentityPrincipalRecord,
    client_type: str = "browser",
    client_label: str | None = None,
    now_utc: datetime | None = None,
) -> LoginResult:
    """Issue one backend session for an already-resolved principal.

    Shared by the OIDC browser/desktop flows and the development credential
    login so every interactive login produces the same opaque session record
    and the same cookie contract (``SESSION_COOKIE``).
    """

    now = as_utc(now_utc or datetime.now(UTC))
    token = secrets.token_urlsafe(32)
    create_session(
        session,
        principal_id=principal.principal_id,
        token=token,
        client_type=client_type,
        client_label=client_label,
        now_utc=now,
    )
    principal.last_login_at_utc = now
    return LoginResult(
        principal_id=principal.principal_id,
        session_token=token,
        principal_name=principal.name,
    )


def complete_browser_login(
    session: Session,
    *,
    code: str,
    state: str,
    verifier: str,
    redirect_uri: str,
    http_get: Callable[..., Any] | None = None,
    http_post: Callable[..., Any] | None = None,
    now_utc: datetime | None = None,
) -> LoginResult:
    identity = _exchange_and_validate(
        session,
        code=code,
        state=state,
        verifier=verifier,
        redirect_uri=redirect_uri,
        http_get=http_get,
        http_post=http_post,
        now_utc=now_utc,
    )
    principal = _principal_for_identity(session, identity, now_utc=now_utc)
    return create_principal_session(
        session,
        principal=principal,
        client_type="browser",
        now_utc=now_utc,
    )


def complete_desktop_login(
    session: Session,
    *,
    code: str,
    state: str,
    verifier: str,
    redirect_uri: str,
    http_get: Callable[..., Any] | None = None,
    http_post: Callable[..., Any] | None = None,
    now_utc: datetime | None = None,
) -> LoginResult:
    identity = _exchange_and_validate(
        session,
        code=code,
        state=state,
        verifier=verifier,
        redirect_uri=redirect_uri,
        http_get=http_get,
        http_post=http_post,
        now_utc=now_utc,
    )
    principal = _principal_for_identity(session, identity, now_utc=now_utc)
    return create_principal_session(
        session,
        principal=principal,
        client_type="desktop",
        now_utc=now_utc,
    )


def _exchange_and_validate(
    session: Session,
    *,
    code: str,
    state: str,
    verifier: str,
    redirect_uri: str,
    http_get: Callable[..., Any] | None,
    http_post: Callable[..., Any] | None,
    now_utc: datetime | None,
) -> Any:
    now = as_utc(now_utc or datetime.now(UTC))
    auth_state = consume_oidc_authorization_state(session, state, now_utc=now)
    if auth_state is None:
        raise OidcValidationError(
            code="oidc_state_invalid",
            status_code=403,
            message="OIDC authorization state is invalid or expired.",
        )
    if auth_state.redirect_uri != redirect_uri:
        raise OidcValidationError(
            code="oidc_redirect_invalid",
            status_code=403,
            message="OIDC redirect URI does not match the authorization request.",
        )
    if auth_state.code_verifier_hash != hash_code_verifier(verifier):
        raise OidcValidationError(
            code="oidc_pkce_invalid",
            status_code=403,
            message="PKCE verifier does not match the authorization request.",
        )
    token_response = exchange_authorization_code(
        code=code,
        code_verifier=verifier,
        redirect_uri=redirect_uri,
        http_get=http_get,
        http_post=http_post,
    )
    id_token = token_response.get("id_token")
    if not isinstance(id_token, str) or not id_token:
        raise OidcValidationError(
            code="oidc_id_token_missing",
            status_code=503,
            message="OIDC token response did not include an id_token.",
        )
    return validate_oidc_access_token(
        id_token,
        http_get=http_get,
        now_utc=now,
        expected_nonce=auth_state.nonce,
    )


def _principal_for_identity(
    session: Session,
    identity,
    *,
    now_utc: datetime | None,
) -> IdentityPrincipalRecord:
    now = as_utc(now_utc or datetime.now(UTC))
    from eurogas_nexus.application.local_accounts import activate_invite, claim_sso_invite

    # A person an administrator pre-provisioned (Admin -> Users -> Add user) is linked by
    # the e-mail address the provider asserts and activated by this first sign-in.
    if find_external_identity(session, identity.issuer, identity.subject) is None:
        claim_sso_invite(session, identity, now_utc=now)
    if provisioning_mode() == "directory":
        # The company directory owns access: create or re-sync from groups, active at once.
        from eurogas_nexus.application.directory_sync import (
            DirectoryAccessRefused,
            access_from_groups,
            sync_directory_principal,
        )

        roles, scopes = access_from_groups(identity.groups, groups_role_map(), groups_scope_map())
        try:
            return sync_directory_principal(
                session,
                issuer=identity.issuer,
                subject=identity.subject,
                display_name=identity.name,
                email=_email_from(identity),
                roles=roles,
                scopes=scopes,
                office=getattr(identity, "office", None),
                source="OIDC",
                now_utc=now,
            )
        except DirectoryAccessRefused as exc:
            raise OidcValidationError(
                code="identity_principal_not_active", status_code=403, message=str(exc)
            ) from exc
    external = find_external_identity(session, identity.issuer, identity.subject)
    if external is None:
        principal = _provision_identity(session, identity, now_utc=now)
        # Register issuer+subject before the activation check: a rejected first
        # login must stay bound to exactly the principal that was registered,
        # so an administrator can activate it instead of the next attempt
        # silently registering a second principal.
        create_external_identity(
            session,
            principal_id=principal.principal_id,
            issuer=identity.issuer,
            subject=identity.subject,
            provider_id="oidc",
            email=_email_from(identity),
            display_name=identity.name,
            now_utc=now,
        )
    else:
        principal = session.get(IdentityPrincipalRecord, external.principal_id)
        if principal is not None:
            # Pre-provisioned under this exact subject: the first sign-in activates it.
            activate_invite(session, principal, now_utc=now)
    _require_active_principal(principal)
    principal.last_login_at_utc = now
    principal.updated_at_utc = now
    from eurogas_nexus.db.repositories.audit import record_audit_event

    record_audit_event(
        session,
        event_type="governance.auth",
        principal=principal.principal_id,
        action="auth.oidc.login",
        resource=f"identity_principal:{principal.principal_id}",
        outcome="success",
        severity="info",
        detail=f"issuer={identity.issuer}; subject={identity.subject[:32]}",
        source_system="oidc-auth",
        now_utc=now,
        client_type="oidc",
        correlation_id=None,
    )
    session.flush()
    return principal


def _require_active_principal(principal: IdentityPrincipalRecord | None) -> None:
    """Fail closed unless the resolved local principal is ACTIVE.

    A JIT-provisioned principal is registered as ``PENDING`` (never ``ACTIVE``),
    so first SSO login cannot grant terminal access: it is rejected with
    ``identity_pending_approval`` until an administrator activates it.
    """

    if principal is not None and principal.status == "ACTIVE":
        return
    if principal is not None and principal.status == PENDING_IDENTITY_STATUS:
        raise OidcValidationError(
            code="identity_pending_approval",
            status_code=403,
            message=(
                "Local identity is registered but pending administrator "
                "approval; just-in-time provisioning never auto-approves access."
            ),
        )
    raise OidcValidationError(
        code="identity_principal_not_active",
        status_code=403,
        message="Local identity is missing or not active.",
    )


def _provision_identity(
    session: Session,
    identity,
    *,
    now_utc: datetime,
) -> IdentityPrincipalRecord:
    now = as_utc(now_utc or datetime.now(UTC))
    mode = provisioning_mode()
    if mode != "approved_domain":
        raise OidcValidationError(
            code="external_identity_not_provisioned",
            status_code=403,
            message=(
                "External identity is not pre-provisioned. An administrator "
                "must link issuer+subject to a local principal."
            ),
        )
    email = _email_from(identity) or ""
    domain = email.partition("@")[2].lower()
    if domain not in approved_domains():
        raise OidcValidationError(
            code="external_identity_domain_not_approved",
            status_code=403,
            message="External identity email domain is not approved for JIT provisioning.",
        )
    role_by_group = groups_role_map()
    scope_by_group = groups_scope_map()
    roles = [role_by_group.get(group, "VIEWER") for group in identity.groups] or ["VIEWER"]
    scopes = sorted(
        {
            str(scope).upper()
            for group in identity.groups
            for scope in scope_by_group.get(group, [])
            if str(scope).strip()
        }
    )
    principal = identity_repository.create_identity_principal(
        session,
        name=f"oidc-{_safe_name(identity.subject)}",
        display_name=identity.name,
        role="VIEWER",
        principal_type="USER",
        data_scopes=scopes,
        now_utc=now,
    )
    principal.roles = sorted(set(roles)) or ["VIEWER"]
    principal.role = primary_role(principal.roles)
    principal.email = email or None
    principal.identity_source = "OIDC"
    # Registration is not approval: the principal stays PENDING and cannot
    # authenticate until an administrator activates it.
    principal.status = PENDING_IDENTITY_STATUS
    principal.updated_at_utc = now
    session.flush()
    return principal


def _email_from(identity) -> str | None:
    return getattr(identity, "email", None) or None


def _safe_name(subject: str) -> str:
    cleaned = "".join(ch for ch in subject if ch.isalnum() or ch in "._@-")[:40]
    return cleaned or "oidc-user"


def principal_payload(session: Session, principal: IdentityPrincipalRecord) -> dict:
    permissions = sorted(
        permission.value
        for permission in permissions_for_principal(
            AuthenticatedPrincipal(
                principal_id=principal.principal_id,
                name=principal.name,
                principal_type=principal.principal_type,
                role=principal.role,
                status=principal.status,
                data_scopes=tuple(principal.data_scopes or []),
                roles=tuple(principal.roles or [principal.role]),
                email=principal.email,
                identity_source=principal.identity_source or "LOCAL",
                auth_method="session",
                job_functions=tuple(principal.job_functions or ()),
                office=principal.office,
            )
        )
    )
    return {
        "principal_id": principal.principal_id,
        "principal_type": principal.principal_type,
        "name": principal.name,
        "display_name": principal.display_name,
        "email": principal.email,
        "identity_source": principal.identity_source or "LOCAL",
        "status": principal.status,
        "role": principal.role,
        "roles": list(principal.roles or [principal.role]),
        "data_scopes": list(principal.data_scopes or []),
        "job_functions": list(principal.job_functions or []),
        "office": principal.office,
        "permissions": permissions,
        "last_login_at_utc": (
            principal.last_login_at_utc.isoformat() if principal.last_login_at_utc else None
        ),
    }


def assign_access(
    session: Session,
    *,
    principal: IdentityPrincipalRecord,
    roles: list[str],
    data_scopes: list[str],
    actor: str,
    now_utc: datetime | None = None,
) -> IdentityPrincipalRecord:
    normalized_roles = [role_value(value).value for value in roles]
    if not normalized_roles:
        normalized_roles = [Role.VIEWER.value]
    principal.roles = normalized_roles
    principal.role = primary_role(normalized_roles)
    principal.data_scopes = [
        str(scope).strip().upper() for scope in data_scopes if str(scope).strip()
    ]
    principal.updated_at_utc = as_utc(now_utc or datetime.now(UTC))
    session.flush()
    return principal
