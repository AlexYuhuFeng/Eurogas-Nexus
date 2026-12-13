"""Compress large read responses (GET /api/...), never anything carrying a secret.

A desk page loads some 28 reads at once; several are 0.6-1.4 MB of JSON (market context,
TSO access, normalized markets), which on a small demo host or a slow link pushed reads past
the client's 10 s timeout. JSON compresses roughly tenfold. Responses that can carry a
session secret (``/api/me``: the CSRF token; ``/api/auth/*``, ``/api/dev/*``: sign-in) and
event streams are never compressed (no BREACH-style oracle, no buffered stream).
"""

from __future__ import annotations

from starlette.datastructures import MutableHeaders
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES, GZipMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

#: Paths never compressed: they carry session secrets, or are streams.
_EXCLUDED_PREFIXES = ("/api/me", "/api/auth", "/api/dev", "/api/stream", "/api/credentials")
_EXCLUDED_MEDIA_TYPES = frozenset(
    ct.partition(";")[0].strip().lower() for ct in DEFAULT_EXCLUDED_CONTENT_TYPES
)

#: Internal ASGI scope key used by ``ConditionalReadMiddleware`` to tell an outer
#: ``ApiReadCompressionMiddleware`` the uncompressed byte length of the selected
#: representation when returning 304 Not Modified (so RFC 9110 §15.4.5 ``Vary``
#: matches the equivalent 200 response).
CONDITIONAL_REPRESENTATION_SIZE_SCOPE_KEY = "eurogas_nexus.conditional_representation_size"


def add_vary_header_unique(headers: MutableHeaders, dimension: str) -> None:
    """Append ``dimension`` to ``Vary`` only if not already present (case-insensitive)."""

    existing_values = headers.getlist("vary")
    if not existing_values:
        headers["vary"] = dimension
        return
    tokens: list[str] = []
    seen: set[str] = set()
    for value in existing_values:
        for token in value.split(","):
            stripped = token.strip()
            if stripped and stripped.lower() not in seen:
                seen.add(stripped.lower())
                tokens.append(stripped)
    if dimension.lower() not in seen:
        tokens.append(dimension)
    headers["vary"] = ", ".join(tokens)


class ApiReadCompressionMiddleware:
    """gzip for GET reads under ``/api/`` above ``minimum_size`` bytes (client must accept it)."""

    def __init__(self, app: ASGIApp, minimum_size: int = 2048) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.gzip = GZipMiddleware(app, minimum_size=minimum_size, compresslevel=1)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if not (
            scope["type"] == "http"
            and scope.get("method") == "GET"
            and path.startswith("/api/")
            and not path.startswith(_EXCLUDED_PREFIXES)
        ):
            await self.app(scope, receive, send)
            return

        async def send_with_304_vary(message: Message) -> None:
            if message["type"] == "http.response.start" and message.get("status") == 304:
                headers = MutableHeaders(raw=list(message.get("headers", [])))
                rep_size = scope.get(CONDITIONAL_REPRESENTATION_SIZE_SCOPE_KEY)
                content_type = headers.get("content-type", "").partition(";")[0].strip().lower()
                media_types = (
                    {content_type, content_type.partition("/")[0] + "/*"} if content_type else set()
                )
                if (
                    isinstance(rep_size, int)
                    and rep_size >= self.minimum_size
                    and "content-encoding" not in headers
                    and media_types.isdisjoint(_EXCLUDED_MEDIA_TYPES)
                ):
                    add_vary_header_unique(headers, "Accept-Encoding")
                    message = {**message, "headers": headers.raw}
            await send(message)

        await self.gzip(scope, receive, send_with_304_vary)
