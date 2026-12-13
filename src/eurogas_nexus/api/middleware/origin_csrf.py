"""Origin/CSRF guard for cookie-authenticated browser requests.

API-key/bearer clients have no ambient cookie authority and are not subject to
this guard. Cookie-authenticated mutations require:

1. an Origin header;
2. origin allowed for the deployment (same-origin or explicit CORS list);
3. ``X-Eurogas-CSRF`` matching the session-bound token returned by /api/me.

GET/HEAD/OPTIONS and the login entry points (the OIDC flow under
``/api/auth/oidc/``, ``/api/auth/login``, ``/api/auth/password-change`` and the development
``/api/dev/auth/login``) are exempt from the CSRF header but not from
authentication and entitlement checks: a browser arriving at a login form with
a stale or foreign session cookie must still be able to sign in. Every other
mutating route stays guarded.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from collections.abc import Awaitable, Callable
from typing import Any

SESSION_COOKIE = "eurogas_session"
CSRF_HEADER = "x-eurogas-csrf"
ALLOWED_ORIGINS_ENV = "EUROGAS_NEXUS_CORS_ORIGINS"

# Login entry points that must accept a POST even when the browser still holds
# a stale session cookie. Logout and every other mutation keep the guard.
CSRF_EXEMPT_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
CSRF_EXEMPT_PATH_PREFIXES = ("/api/auth/oidc/",)
#: ``/api/auth/password-change`` carries its own single-use change token (the authority a
#: forged request could not know); these handlers refuse a foreign Origin themselves.
CSRF_EXEMPT_PATHS = frozenset(
    {
        "/api/auth/login",
        "/api/auth/password-change",
        # The code step carries its own single-use mfa_token and refuses a foreign Origin.
        "/api/auth/mfa/verify",
        "/api/dev/auth/login",
    }
)

#: Local origins: a developer's own web server. In trial and release any local process on a
#: user's PC could otherwise send credentialed requests (security review M6), so they are
#: allowed only in development and test.
LOCAL_ORIGINS = frozenset({"http://localhost", "http://127.0.0.1"})
_ALLOWED_ORIGINS = set(LOCAL_ORIGINS)


def _development() -> bool:
    from eurogas_nexus.core.config import runtime_environment

    return runtime_environment() in {"development", "test"}


def cors_origins() -> list[str]:
    """Origins allowed to call the API from a browser (security review M6)."""

    configured = [
        value.strip().rstrip("/")
        for value in os.environ.get(ALLOWED_ORIGINS_ENV, "").split(",")
        if value.strip()
    ]
    local = sorted(LOCAL_ORIGINS) if _development() else []
    return [*local, *configured]


def csrf_for_session(token: str) -> str:
    """The CSRF token of a cookie session (security review L2).

    It used to be a prefix of the stored session hash, so anyone with read access to the
    database could compute it. It is now domain-separated and keyed with the deployment key
    when one is set; neither form can be derived from the stored hash.
    """

    key = ("eurogas-nexus-csrf|" + os.environ.get("EUROGAS_NEXUS_SECRET_KEY", "")).encode()
    return hmac.new(key, token.encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def _allowed_origins() -> set[str]:
    configured = {
        value.strip().rstrip("/")
        for value in os.environ.get(ALLOWED_ORIGINS_ENV, "").split(",")
        if value.strip()
    }
    # Cookie (CSRF) origins: the local ones in development only (M6).
    return configured | (set(_ALLOWED_ORIGINS) if _development() else set())


def _csrf_exempt(method: str, path: str) -> bool:
    """Whether this method/path pair skips the cookie origin+CSRF check."""

    if method in CSRF_EXEMPT_METHODS:
        return True
    if path.startswith(CSRF_EXEMPT_PATH_PREFIXES):
        return True
    return (path.rstrip("/") or "/") in CSRF_EXEMPT_PATHS


def _csrf_for_session(token: str) -> str:
    return csrf_for_session(token)


class OriginCsrfGuardMiddleware:
    """ASGI middleware enforcing origin+CSRF for cookie sessions."""

    def __init__(self, app: Callable[..., Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", ""))
        headers = {
            key.lower(): value for key, value in scope.get("headers", []) if isinstance(key, bytes)
        }
        cookies = headers.get(b"cookie", b"").decode("latin-1", errors="ignore")
        session_token = _cookie_value(cookies, SESSION_COOKIE)
        is_safe = _csrf_exempt(method, path)
        if not session_token or is_safe:
            await self.app(scope, receive, send)
            return

        origin = headers.get(b"origin", b"").decode("latin-1", errors="ignore")
        if not origin or not _origin_allowed(origin, headers):
            await _reject(send, status=403, code="origin_not_allowed")
            return
        csrf = headers.get(CSRF_HEADER.encode(), b"").decode("latin-1", errors="ignore")
        if csrf != _csrf_for_session(session_token):
            await _reject(send, status=403, code="csrf_invalid")
            return
        await self.app(scope, receive, send)


def _origin_allowed(origin: str, headers: dict[bytes, bytes]) -> bool:
    normalized = origin.rstrip("/")
    if normalized in _allowed_origins():
        return True
    host = headers.get(b"host", b"").decode("latin-1", errors="ignore")
    forwarded_proto = headers.get(b"x-forwarded-proto", b"http").decode("latin-1", errors="ignore")
    scheme = "https" if forwarded_proto == "https" else "http"
    expected = f"{scheme}://{host}"
    return normalized == expected


def _cookie_value(cookies: str, name: str) -> str:
    for part in cookies.split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value
    return ""


async def _reject(send: Any, *, status: int, code: str) -> None:
    """Refuse a cookie-authenticated request in the product's error shape.

    This middleware sits outside `RequestIdMiddleware`, so a rejection here never reached
    the layer that stamps a correlation id - and it used to answer with a bare
    `{"error", "message"}` body, which meant a client could not classify the refusal
    (family, severity, recoverability) and a user had no id to quote. It now builds the
    same envelope the API's error handler does: the taxonomy fields from
    `error_payload()`, a correlation id generated here when the request never got one, and
    that id echoed on `X-Request-Id` exactly as the unhandled-failure path does.
    """

    from uuid import uuid4

    from eurogas_nexus.api.error_handlers import error_body

    correlation_id = uuid4().hex
    message = "Cookie-authenticated request blocked."
    payload = error_body(
        status, {"error": code, "message": message}, correlation_id=correlation_id
    )
    payload["message"] = message
    body = json.dumps(payload).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"x-request-id", correlation_id.encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
