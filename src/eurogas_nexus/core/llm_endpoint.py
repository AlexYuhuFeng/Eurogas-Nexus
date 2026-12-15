"""Where the model endpoints are configured and how an endpoint is validated.

Pure configuration: no request leaves from here. It lives in ``core`` so the start-up
preflight can describe the endpoints without importing ``llm``; ``llm/provider.py`` re-exports
every name for the code that calls a model.

Two endpoints may be configured, ``primary`` (``EUROGAS_NEXUS_LLM_*``) and ``fallback``
(``EUROGAS_NEXUS_LLM_FALLBACK_*``), both OpenAI-compatible chat-completions endpoints under the
same rules: the base URL must be HTTPS, or plain HTTP for a host on the firm's own network
(``localhost``, loopback or RFC 1918 addresses), and a model on that network may run without a
key (:func:`key_required`). A third endpoint is one more row of :data:`ENDPOINT_SPECS`.
"""

from __future__ import annotations

import ipaddress
import os
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

DEFAULT_PROVIDER_NAME = "CONFIGURED"
DEFAULT_MODEL = "deepseek-v4-flash"


class LlmEndpointError(ValueError):
    """An endpoint configuration the installation must not use."""


@dataclass(frozen=True)
class LlmEndpoint:
    provider_name: str
    base_url: str
    model: str


@dataclass(frozen=True)
class EndpointSpec:
    """The settings of one endpoint: a third endpoint is one more row of ``ENDPOINT_SPECS``."""

    slot: str
    base_url_env: str
    model_env: str
    provider_name_env: str
    api_key_env: str
    #: The model when the installation names none; ``None``: it must name one.
    default_model: str | None


PRIMARY = "primary"
FALLBACK = "fallback"
#: The endpoints an installation may configure, in the names the order setting uses.
ENDPOINT_SPECS: dict[str, EndpointSpec] = {
    PRIMARY: EndpointSpec(
        PRIMARY, "EUROGAS_NEXUS_LLM_BASE_URL", "EUROGAS_NEXUS_LLM_MODEL",
        "EUROGAS_NEXUS_LLM_PROVIDER_NAME", "EUROGAS_NEXUS_LLM_API_KEY", DEFAULT_MODEL),
    FALLBACK: EndpointSpec(
        FALLBACK, "EUROGAS_NEXUS_LLM_FALLBACK_BASE_URL", "EUROGAS_NEXUS_LLM_FALLBACK_MODEL",
        "EUROGAS_NEXUS_LLM_FALLBACK_PROVIDER_NAME", "EUROGAS_NEXUS_LLM_FALLBACK_API_KEY", None),
}

#: Every setting of every endpoint, by name, written out so the configuration contract check
#: finds the reads (a test keeps it equal to ``ENDPOINT_SPECS``).
ENDPOINT_ENV_VARS = (
    "EUROGAS_NEXUS_LLM_BASE_URL",
    "EUROGAS_NEXUS_LLM_MODEL",
    "EUROGAS_NEXUS_LLM_PROVIDER_NAME",
    "EUROGAS_NEXUS_LLM_API_KEY",
    "EUROGAS_NEXUS_LLM_FALLBACK_BASE_URL",
    "EUROGAS_NEXUS_LLM_FALLBACK_MODEL",
    "EUROGAS_NEXUS_LLM_FALLBACK_PROVIDER_NAME",
    "EUROGAS_NEXUS_LLM_FALLBACK_API_KEY",
)


def _settings(environ: Mapping[str, str] | None) -> dict[str, str]:
    """The endpoint settings that are set, stripped."""

    env = os.environ if environ is None else environ
    found: dict[str, str] = {}
    for variable in ENDPOINT_ENV_VARS:
        value = str(env.get(variable) or "").strip()
        if value:
            found[variable] = value
    return found


def _private_host(host: str) -> bool:
    if host in {"localhost"} or host.endswith(".local") or host.endswith(".internal"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private


def validate_base_url(base_url: str) -> str:
    """Return the normalised base URL or raise for an unsafe one."""

    parts = urlsplit(base_url.strip())
    if parts.scheme not in {"https", "http"} or not parts.hostname:
        raise LlmEndpointError("LLM base URL must be an http(s) URL with a host")
    if parts.username or parts.password:
        raise LlmEndpointError("LLM base URL must not carry credentials")
    if parts.scheme == "http" and not _private_host(parts.hostname):
        raise LlmEndpointError("plain HTTP is allowed only for a model on a private network")
    return base_url.strip().rstrip("/")


def private_endpoint(base_url: str) -> bool:
    """Whether the endpoint is a model on the firm's own network (on-premises)."""

    host = urlsplit(base_url.strip()).hostname or ""
    return _private_host(host)


def key_required(environ: Mapping[str, str] | None = None, slot: str = PRIMARY) -> bool:
    """Whether a call needs an API key: yes, unless the model is on the firm's own network.

    A self-hosted endpoint (``private_endpoint``) is called without an ``Authorization``
    header when no key is stored; one that does need a key answers 401 and the caller carries
    on without the model, as for any failed call.
    """

    try:
        endpoint = configured_endpoint(environ, slot)
    except LlmEndpointError:
        return True
    return not private_endpoint(endpoint.base_url)


def endpoint_api_key(slot: str, environ: Mapping[str, str] | None = None) -> str | None:
    """The key an endpoint other than the primary keeps in its environment (never logged).

    ``None`` when none is set. The primary's key is the stored provider credential
    (``application/ai_controls.provider_key``).
    """

    return _settings(environ).get(ENDPOINT_SPECS[slot].api_key_env)


def configured_endpoint(
    environ: Mapping[str, str] | None = None, slot: str = PRIMARY
) -> LlmEndpoint:
    """The installation's endpoint of ``slot`` from ``EUROGAS_NEXUS_LLM_*`` (primary) or
    ``EUROGAS_NEXUS_LLM_FALLBACK_*``; every endpoint is checked by the same rules.

    Raises:
        LlmEndpointError: no endpoint is configured (there is no default provider), or the
            configured one is unsafe.
    """

    spec = ENDPOINT_SPECS[slot]
    settings = _settings(environ)
    base_url = settings.get(spec.base_url_env, "")
    if not base_url:
        raise LlmEndpointError(
            "no model provider is configured: set "
            f"{spec.base_url_env} to the endpoint this installation has chosen"
        )
    model = settings.get(spec.model_env) or spec.default_model
    if not model:
        raise LlmEndpointError(f"set {spec.model_env}: this endpoint has no default model")
    name = settings.get(spec.provider_name_env) or DEFAULT_PROVIDER_NAME
    return LlmEndpoint(
        provider_name=name.upper()[:32],
        base_url=validate_base_url(base_url),
        model=model[:128],
    )
