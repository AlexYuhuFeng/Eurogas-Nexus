"""FastAPI dependency that resolves the authenticated R32 identity.

Installed in every route profile (finding C5 / owner decision D1): a profile no longer decides
whether callers are identified. ``X-Eurogas-Identity`` carries a DB-backed bearer key, and a
presented OIDC access token or backend session cookie is validated the same way.

What a caller that presents *nothing* gets is the one thing that changed, and it is a deployment
statement rather than a code default:

* a **verified deployment token** (``require_public_api_auth``) still resolves to the legacy
  single-trust-domain service principal, because that is the documented SDK/CLI caller, and the
  request is marked ``request.state.identity_authenticated = False`` - attaching a compatibility
  principal is not the same thing as authenticating a caller;
* a deployment that has explicitly said it trusts its network
  (``EUROGAS_NEXUS_ALLOW_ANONYMOUS_CALLERS``) gets the same compatibility principal, so the old
  posture remains available and is now opt-in;
* otherwise the request is **refused** with 401 ``authentication_required``. The authentication
  routes and the health probes are exempt, because the login that would supply a credential cannot
  itself require one.

An identity already resolved by an outer layer is never replaced: overwriting it would silently
re-authorise a decision another layer already made, which is exactly the entitlement widening the
first attempt at this change produced.

The resolved principal is attached to ``request.state.identity`` for route-permission and
row-entitlement enforcement.
"""

from __future__ import annotations

import functools
import weakref

import anyio.to_thread
from fastapi import HTTPException, Request

from eurogas_nexus.api.dependencies.exempt_paths import (
    CREDENTIAL_EXEMPT_PREFIXES,
    is_credential_exempt,
)
from eurogas_nexus.security.identity import (
    IDENTITY_HEADER,
    AuthenticatedPrincipal,
    IdentityAuthError,
    legacy_public_token_principal,
)
from eurogas_nexus.security.oidc import (
    OidcValidationError,
    oidc_configured,
    validate_oidc_access_token,
)

OIDC_ACCESS_TOKEN_HEADER = "X-Eurogas-Oidc-Access-Token"
SESSION_COOKIE = "eurogas_session"
#: A script or service that is not a browser (``scripts/demo/exchange_feed.py``) signs in with
#: ``client: "desktop"``, holds the same opaque backend session in memory and presents it in
#: this header (no ambient credential, so no CSRF exposure). The Tauri desktop client that
#: introduced the header is retired; the header stays for these callers.
SESSION_HEADER = "X-Eurogas-Session"
# Set by ``require_public_api_auth`` once the static deployment token verified.
PUBLIC_TOKEN_VERIFIED_FLAG = "public_api_token_verified"
IDENTITY_AUTHENTICATED_FLAG = "identity_authenticated"

#: Paths that must answer without a credential. Declared once, in ``exempt_paths``, because the
#: public-token gate needs the same list; re-exported here for the readers of this dependency.
IDENTITY_EXEMPT_PREFIXES = CREDENTIAL_EXEMPT_PREFIXES

#: Threads that resolve credentials at once, beside the request threads (``db/session.py``
#: counts their connections). Their own limit: a sign-in, a session check or a live stream's
#: opening never queues behind request threads busy with a long computation.
IDENTITY_THREADS = 4
_IDENTITY_LIMITERS: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()

# Short in-process PostgreSQL session-authentication cache (10 s TTL).
# Eliminates 2 redundant SQL queries per authenticated GET while staying fail-closed on
# logout / principal revocation (explicitly invalidated via ``invalidate_session_auth_cache``
# and skipped on SQLite unit/API tests).
_SESSION_AUTH_CACHE_TTL_SECONDS = 10.0
_SESSION_AUTH_CACHE_MAX = 256
_SESSION_AUTH_CACHE_LOCK = __import__("threading").Lock()
# Maps (db_url, token_hash) -> (cached_mono, principal, expires_at_utc, last_seen_at_utc)
_SESSION_AUTH_CACHE: dict[
    tuple[str, str], tuple[float, AuthenticatedPrincipal, object, object]
] = {}


def invalidate_session_auth_cache(
    *, session_hash: str | None = None, principal_id: str | None = None
) -> None:
    """Evict cached session-authentication entries on logout or principal revocation."""

    with _SESSION_AUTH_CACHE_LOCK:
        if session_hash is None and principal_id is None:
            _SESSION_AUTH_CACHE.clear()
            return
        to_drop = [
            key
            for key, value in _SESSION_AUTH_CACHE.items()
            if (session_hash is not None and key[1] == session_hash)
            or (principal_id is not None and value[1].principal_id == principal_id)
        ]
        for key in to_drop:
            _SESSION_AUTH_CACHE.pop(key, None)


def _on_revocation(session_hash: str | None, principal_id: str | None) -> None:
    invalidate_session_auth_cache(session_hash=session_hash, principal_id=principal_id)


from eurogas_nexus.security.session_revocation import (  # noqa: E402
    register_revocation_listener as _register_revocation_listener,
)

_register_revocation_listener(_on_revocation)


async def run_in_threadpool(function, *args):
    """Run a credential check in a thread, under the identity threads' own limit."""

    import asyncio

    loop = asyncio.get_running_loop()
    limiter = _IDENTITY_LIMITERS.get(loop)
    if limiter is None:
        limiter = _IDENTITY_LIMITERS[loop] = anyio.CapacityLimiter(IDENTITY_THREADS)
    return await anyio.to_thread.run_sync(functools.partial(function, *args), limiter=limiter)


def _allow_anonymous(request: Request) -> bool:
    """Whether this deployment explicitly permits callers that present no credential."""

    settings = getattr(request.app.state, "settings", None)
    if settings is None:
        from eurogas_nexus.core.config import get_settings

        settings = get_settings()
    return bool(getattr(settings, "allow_anonymous_callers", False))


async def require_identity(request: Request) -> None:
    """Resolve the principal, then fix the books it may see for this request.

    The book scope (``security.portfolio_scope``) is derived here, once, so every read of
    contracts, trades and books in this request is restricted the same way.
    """

    from eurogas_nexus.security.portfolio_scope import deny_request_scope, set_request_scope

    # Fail closed: until the caller is identified no book is visible, so a request that
    # leaves this dependency by an exception or an exempt path never reads another's books.
    deny_request_scope()
    await _resolve_identity(request)
    from eurogas_nexus.application.alert_scope import set_request_principal

    principal = getattr(request.state, "identity", None)
    if principal is not None:
        set_request_scope(principal.data_scopes, principal.principal_id, principal.name)
    # Price-bearing alerts are shown by the reader's source entitlement (alert_scope).
    set_request_principal(principal)


async def _resolve_identity(request: Request) -> None:
    """Resolve and attach the authenticated principal for this request.

    ``request.state.identity_authenticated`` records whether a *real* credential (DB identity key,
    OIDC access token, or backend session cookie) was presented and validated. It stays ``False``
    for the two compatibility callers above, whose principal is attached but not authenticated.

    Args:
        request: The incoming request.

    Returns:
        None. The principal is attached to ``request.state``.

    Raises:
        HTTPException: 401 ``authentication_required`` when the caller presented no credential and
            the deployment has not opted into trusting its network.
    """

    if getattr(request.state, "identity", None) is not None:
        # Resolved earlier in the chain, and that decision is authoritative.
        return

    # Every credential check reads or writes the identity store (or, for OIDC, may fetch the
    # issuer's keys): it runs in the thread pool, never on the event loop, which serves every
    # other request and every live-update stream of this process. The request-scoped context
    # (book scope, reader) is set by ``require_identity`` on the loop, after this returns.

    bearer = request.headers.get(IDENTITY_HEADER)
    if not (bearer or "").strip():
        auth_header = request.headers.get("authorization", "")
        scheme, _, auth_val = auth_header.partition(" ")
        candidate = (
            auth_val.strip()
            if scheme.lower() == "bearer"
            else (request.headers.get("x-eurogas-api-key") or "").strip()
        )
        if candidate.startswith("nexus_"):
            bearer = candidate
    oidc_token = request.headers.get(OIDC_ACCESS_TOKEN_HEADER)
    session_cookie = request.cookies.get(SESSION_COOKIE, "")
    session_header = (request.headers.get(SESSION_HEADER) or "").strip()

    if (bearer or "").strip():
        request.state.identity = await run_in_threadpool(_authenticate_identity_key, bearer)
        request.state.identity_authenticated = True
        return

    if (oidc_token or "").strip():
        request.state.identity = await run_in_threadpool(_authenticate_oidc, oidc_token)
        request.state.identity_authenticated = True
        return

    if session_header:
        # Same session store, expiry and revocation as the cookie.
        request.state.identity = await run_in_threadpool(
            _authenticate_session_cookie, request, session_header
        )
        request.state.identity_authenticated = True
        return

    if session_cookie:
        request.state.identity = await run_in_threadpool(
            _authenticate_session_cookie, request, session_cookie
        )
        request.state.identity_authenticated = True
        return

    # Only a deployment with an authenticating gateway reads it (and may write the directory);
    # a request without a credential otherwise answers on the loop, so a load balancer's
    # health check never queues behind busy request threads.
    gateway = (
        await run_in_threadpool(_authenticate_gateway, request) if _gateway_enabled() else None
    )
    if gateway is not None:
        request.state.identity = gateway
        request.state.identity_authenticated = True
        return

    verified_token = bool(getattr(request.state, PUBLIC_TOKEN_VERIFIED_FLAG, False))
    if verified_token or _allow_anonymous(request):
        principal = legacy_public_token_principal()
        if not verified_token:
            # Nothing was presented: the compatibility principal's reach, but marked as nobody
            # the firm identified (data fetched under a publisher's consent is not served).
            from dataclasses import replace

            from eurogas_nexus.security.identity import ANONYMOUS_IDENTITY_SOURCE

            principal = replace(principal, identity_source=ANONYMOUS_IDENTITY_SOURCE)
        request.state.identity = principal
        request.state.identity_authenticated = False
        return

    if is_credential_exempt(request.url.path):
        # No principal is attached: an exempt route is reachable without one, and inventing a
        # compatibility caller here would report an identity the request never presented.
        return

    raise HTTPException(
        status_code=401,
        detail={
            "error": "authentication_required",
            "message": (
                "This deployment identifies its callers: present a session, an identity key, an "
                "OIDC access token, or the deployment API token."
            ),
        },
    )


async def require_identity_for_route(request: Request) -> None:
    """Resolve a presented credential for one route that needs the distinction.

    Kept for routes that must tell "authenticated" from "not" independently of the app-wide
    dependency (``GET /api/me``): it is a no-op once an identity is attached, and otherwise runs
    the same resolution - including the refusal of a caller that presented nothing.
    """

    if getattr(request.state, "identity", None) is not None:
        return
    await require_identity(request)


def _authenticate_identity_key(bearer: str) -> AuthenticatedPrincipal:
    if not _db_is_configured():
        raise HTTPException(
            status_code=503,
            detail={
                "error": "identity_store_not_configured",
                "message": ("X-Eurogas-Identity authentication requires the runtime DB."),
            },
        )
    try:
        from eurogas_nexus.db.repositories.identity import authenticate_identity_bearer
        from eurogas_nexus.db.session import get_session_factory

        with get_session_factory()() as session:
            principal = authenticate_identity_bearer(session, bearer)
            if session.info.pop("_identity_dirty", False) or session.dirty:
                session.commit()
    except IdentityAuthError as exc:
        _audit_auth_failure(exc.code)
        raise HTTPException(
            status_code=exc.status_code,
            detail={"error": exc.code, "message": exc.message},
        ) from exc
    except _sqlalchemy_error_type() as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "error": "identity_store_unavailable",
                "message": "Identity store is configured but unavailable.",
            },
        ) from exc
    return principal


def _authenticate_session_cookie(request: Request, token: str) -> AuthenticatedPrincipal:
    if not _db_is_configured():
        raise HTTPException(status_code=503, detail={"error": "identity_store_not_configured"})
    import time as _time
    from datetime import UTC, datetime

    from eurogas_nexus.db.repositories.security import hash_session_token
    from eurogas_nexus.db.session import resolve_database_url
    from eurogas_nexus.domain.dataops.contracts import as_utc

    db_url = resolve_database_url() or ""
    token_hash = hash_session_token(token)
    cacheable = db_url.startswith("postgresql")
    if cacheable:
        cache_key = (db_url, token_hash)
        now_mono = _time.monotonic()
        with _SESSION_AUTH_CACHE_LOCK:
            cached = _SESSION_AUTH_CACHE.get(cache_key)
        if cached is not None and (now_mono - cached[0]) < _SESSION_AUTH_CACHE_TTL_SECONDS:
            cached_principal, cached_expires, cached_last_seen = cached[1], cached[2], cached[3]
            now_utc = datetime.now(UTC)
            if (
                as_utc(cached_expires) > now_utc
                and (now_utc - as_utc(cached_last_seen)).total_seconds() < 55
            ):
                # Honor cross-worker revocation notes from shared cache when configured.
                from eurogas_nexus.security.session_revocation import revoked_streams

                flags = revoked_streams(
                    [(token_hash, cached_principal.principal_id, cached_last_seen)]
                )
                if flags == [False]:
                    request.state.session_token_hash = token_hash
                    return cached_principal
                invalidate_session_auth_cache(
                    session_hash=token_hash, principal_id=cached_principal.principal_id
                )

    try:
        from eurogas_nexus.db.models import IdentityPrincipalRecord
        from eurogas_nexus.db.repositories.security import (
            get_active_session_by_token,
            touch_session,
        )
        from eurogas_nexus.db.session import get_session_factory

        with get_session_factory()() as session:
            session_row = get_active_session_by_token(session, token)
            if session_row is None:
                _audit_auth_failure("session_invalid")
                raise HTTPException(
                    status_code=401,
                    detail={
                        "error": "session_invalid",
                        "message": "Session is invalid or expired.",
                    },
                )
            principal = session.get(IdentityPrincipalRecord, session_row.principal_id)
            if principal is None or principal.status != "ACTIVE":
                _audit_auth_failure("session_principal_inactive")
                raise HTTPException(
                    status_code=403,
                    detail={"error": "session_principal_inactive"},
                )
            if session_row.client_type == "mfa_enrolment" and not _enrolment_path(
                request.url.path
            ):
                # The policy requires a second factor this person has not set up (H6).
                raise HTTPException(
                    status_code=403,
                    detail={
                        "error": "mfa_enrolment_required",
                        "message": "Set up your second factor before you continue.",
                    },
                )
            touch_session(session, session_row)
            # An open live-update stream checks this session's revocation for as long as it
            # lives (``security/session_revocation.py``); it keeps the digest, never the token.
            request.state.session_token_hash = session_row.session_token_hash
            resolved = AuthenticatedPrincipal(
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
            expires_at = session_row.expires_at_utc
            last_seen_at = session_row.last_seen_at_utc
            client_type = session_row.client_type
            revoked_at = session_row.revoked_at_utc
            if session.info.pop("_identity_dirty", False) or session.dirty:
                session.commit()
            if cacheable and client_type != "mfa_enrolment" and revoked_at is None:
                with _SESSION_AUTH_CACHE_LOCK:
                    _SESSION_AUTH_CACHE[(db_url, token_hash)] = (
                        _time.monotonic(),
                        resolved,
                        expires_at,
                        last_seen_at,
                    )
                    if len(_SESSION_AUTH_CACHE) > _SESSION_AUTH_CACHE_MAX:
                        _SESSION_AUTH_CACHE.pop(next(iter(_SESSION_AUTH_CACHE)), None)
    except HTTPException:
        raise
    except _sqlalchemy_error_type() as exc:
        raise HTTPException(
            status_code=503,
            detail={"error": "identity_store_unavailable"},
        ) from exc
    return resolved


#: What an enrolment-only session may reach: its own status, the enrolment and sign-out.
ENROLMENT_PATHS = ("/api/me/mfa", "/api/auth/logout", "/api/auth/status", "/api/health")


def _enrolment_path(path: str) -> bool:
    return path == "/api/me" or path.startswith(ENROLMENT_PATHS)


def _authenticate_oidc(token: str) -> AuthenticatedPrincipal:
    """Validate an OIDC access token and map its claims to a principal."""

    if not oidc_configured():
        _audit_auth_failure("oidc_not_configured")
        raise HTTPException(
            status_code=503,
            detail={
                "error": "oidc_not_configured",
                "message": (
                    "OIDC access-token authentication requires "
                    "EUROGAS_NEXUS_OIDC_ISSUER and EUROGAS_NEXUS_OIDC_CLIENT_ID."
                ),
            },
        )
    try:
        identity = validate_oidc_access_token(token)
    except OidcValidationError as exc:
        _audit_auth_failure(exc.code)
        raise HTTPException(
            status_code=exc.status_code,
            detail={"error": exc.code, "message": exc.message},
        ) from exc
    return AuthenticatedPrincipal(
        principal_id=f"oidc:{identity.subject}",
        name=identity.name,
        principal_type="USER",
        role=identity.role,
        status="ACTIVE",
        data_scopes=identity.data_scopes,
        roles=(identity.role,),
        email=identity.email,
        identity_source="OIDC",
        auth_method="oidc_access_token",
    )


def _gateway_enabled() -> bool:
    from eurogas_nexus.security.gateway_auth import GatewayConfig

    return GatewayConfig.from_env().enabled


def _authenticate_gateway(request: Request) -> AuthenticatedPrincipal | None:
    """A principal asserted by the deployment's authenticating gateway (SAML, Kerberos, ...)."""

    from eurogas_nexus.security.gateway_auth import (
        GatewayAuthError,
        GatewayConfig,
        gateway_principal,
    )
    from eurogas_nexus.security.oidc import groups_role_map, groups_scope_map

    config = GatewayConfig.from_env()
    if not config.enabled:
        return None
    try:
        asserted = gateway_principal(
            dict(request.headers),
            request.client.host if request.client else None,
            config=config,
            groups_role_map=groups_role_map(),
            groups_scope_map=groups_scope_map(),
        )
    except GatewayAuthError as exc:
        _audit_auth_failure(exc.code)
        raise HTTPException(
            status_code=401, detail={"error": exc.code, "message": exc.message}
        ) from exc
    from eurogas_nexus.security.oidc import provisioning_mode

    if asserted is None or provisioning_mode() != "directory" or not _db_is_configured():
        return asserted
    return _directory_principal(asserted)


def _directory_principal(asserted: AuthenticatedPrincipal) -> AuthenticatedPrincipal:
    """Persist a gateway identity as a directory-managed principal and return it."""

    from eurogas_nexus.application.directory_sync import (
        DirectoryAccessRefused,
        sync_directory_principal,
    )
    from eurogas_nexus.db.session import get_session_factory

    subject = asserted.principal_id.removeprefix("sso:")
    try:
        with get_session_factory()() as session:
            principal = sync_directory_principal(
                session,
                issuer="gateway",
                subject=subject,
                display_name=asserted.name,
                email=asserted.email,
                roles=list(asserted.roles or (asserted.role,)),
                scopes=list(asserted.data_scopes),
                office=asserted.office,
                source="GATEWAY",
            )
            resolved = AuthenticatedPrincipal(
                principal_id=principal.principal_id,
                name=principal.name,
                principal_type=principal.principal_type,
                role=principal.role,
                status=principal.status,
                data_scopes=tuple(principal.data_scopes or []),
                roles=tuple(principal.roles or [principal.role]),
                email=principal.email,
                identity_source="GATEWAY",
                auth_method="gateway_header",
                job_functions=tuple(principal.job_functions or ()),
                office=principal.office,
            )
            session.commit()
    except DirectoryAccessRefused as exc:
        _audit_auth_failure("directory_principal_disabled")
        raise HTTPException(
            status_code=403, detail={"error": "identity_principal_not_active", "message": str(exc)}
        ) from exc
    return resolved


def _audit_auth_failure(code: str) -> None:
    """Best-effort audit a failed identity-key authentication."""

    try:
        from eurogas_nexus.application.audit_service import record_audit_event

        record_audit_event(
            event_type="governance.identity",
            action="identity.authentication.denied",
            resource="identity_api_keys",
            principal="anonymous",
            outcome="denied",
            severity="warning",
            detail=f"reason={code}",
            source_system="identity",
        )
    except Exception:
        return


def _db_is_configured() -> bool:
    from eurogas_nexus.db.session import resolve_database_url

    return resolve_database_url() is not None


def _sqlalchemy_error_type() -> type[Exception]:
    from sqlalchemy.exc import SQLAlchemyError

    return SQLAlchemyError
