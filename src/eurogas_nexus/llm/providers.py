"""The model endpoints an installation may call, in its order, and what each may receive.

Provider configuration only; the decision to call is ``application/ai_call.ask_model``'s.

Every provider is an OpenAI-compatible chat-completions endpoint, served by the one adapter
``llm/deepseek.invoke_deepseek``. They differ only in configuration, kept in
``llm/provider.ENDPOINT_SPECS``: ``primary`` (``EUROGAS_NEXUS_LLM_*``) and ``fallback``
(``EUROGAS_NEXUS_LLM_FALLBACK_*``, available only when its base URL is set: absent is one
provider, never a start-up error). Which model runs is configuration (the endpoint's model,
``EUROGAS_NEXUS_AI_FEATURE_SETTINGS`` per use and provider): no model id is fixed here.

``EUROGAS_NEXUS_AI_PROVIDER_ORDER`` lists the providers to try, first is the first choice
(default ``primary``). ``EUROGAS_NEXUS_AI_PROVIDER_DATA`` says which data classes
(``domain/ai/register.DATA_CLASSES``) each may receive, as ``name=class,class;name=*``.
``primary`` receives every class unless the setting names it (as before); any other provider
receives nothing until the setting names it.

Speech to text (dictation) is tried on :func:`transcription_order`: the dedicated ``speech``
endpoint first (``EUROGAS_NEXUS_LLM_SPEECH_*``), then the chat providers of the order that name
a speech model (``*_TRANSCRIPTION_MODEL``), each served by ``llm/transcription``. ``speech``
follows the same data rule as ``fallback``: it receives nothing until
``EUROGAS_NEXUS_AI_PROVIDER_DATA`` names it.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from typing import Any

from eurogas_nexus.llm.provider import ENDPOINT_SPECS, PRIMARY

PROVIDER_ORDER_ENV = "EUROGAS_NEXUS_AI_PROVIDER_ORDER"
PROVIDER_DATA_ENV = "EUROGAS_NEXUS_AI_PROVIDER_DATA"
#: Every provider this build can call: the configurable endpoints.
PROVIDERS: tuple[str, ...] = tuple(ENDPOINT_SPECS)
DEFAULT_ORDER: tuple[str, ...] = (PRIMARY,)
ALL_CLASSES = "*"


def provider_order(environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """The configured order; unknown names are dropped, a name is kept once."""

    env = os.environ if environ is None else environ
    raw = str(env.get(PROVIDER_ORDER_ENV) or "").strip()
    if not raw:
        return DEFAULT_ORDER
    names = [part.strip().lower() for part in raw.split(",")]
    return tuple(dict.fromkeys(name for name in names if name in PROVIDERS))


def provider_data_classes(
    name: str, environ: Mapping[str, str] | None = None
) -> frozenset[str]:
    """The data classes ``name`` may receive; ``{"*"}`` for every class."""

    env = os.environ if environ is None else environ
    raw = str(env.get(PROVIDER_DATA_ENV) or "").strip()
    for entry in raw.split(";"):
        key, _, value = entry.partition("=")
        if key.strip().lower() == name:
            return frozenset(part.strip() for part in value.split(",") if part.strip())
    return frozenset({ALL_CLASSES}) if name == PRIMARY else frozenset()


def may_receive(name: str, classes: frozenset[str] | set[str],
                environ: Mapping[str, str] | None = None) -> bool:
    """Whether ``name`` may receive a payload holding every class in ``classes``."""

    allowed = provider_data_classes(name, environ)
    return ALL_CLASSES in allowed or set(classes) <= allowed


def provider_label(name: str) -> str:
    """The name recorded on a call: the endpoint's configured provider name."""

    from eurogas_nexus.llm.provider import LlmEndpointError, configured_endpoint

    try:
        return configured_endpoint(slot=name).provider_name
    except LlmEndpointError:
        return "CONFIGURED"


def provider_configured(name: str) -> bool:
    """Whether the installation set the provider up (endpoint named); not whether it is up."""

    from eurogas_nexus.llm.provider import LlmEndpointError, configured_endpoint

    try:
        configured_endpoint(slot=name)
    except LlmEndpointError:
        return False
    return True


def provider_on_premises(name: str) -> bool:
    """Whether the provider is a model on the firm's own network (data stays in the firm)."""

    from eurogas_nexus.llm.provider import LlmEndpointError, configured_endpoint, private_endpoint

    try:
        return private_endpoint(configured_endpoint(slot=name).base_url)
    except LlmEndpointError:
        return False


def default_model(name: str) -> str:
    """The model the provider's endpoint runs unless the installation chose one per feature."""

    from eurogas_nexus.llm.provider import LlmEndpointError, configured_endpoint

    try:
        return configured_endpoint(slot=name).model
    except LlmEndpointError:
        return "unconfigured"


def provider_call(name: str) -> Callable[..., Any]:
    """The adapter function of ``name``, looked up when called (so tests can replace it).

    Called as ``call(api_key=, messages=, model=, max_tokens=, temperature=,
    timeout_seconds=)``; returns ``llm.deepseek.ModelCallResult``.
    """

    def call(*, model: str | None = None, **kwargs: Any) -> Any:
        import eurogas_nexus.llm as llm

        if name != PRIMARY:
            kwargs["endpoint"] = name
        return llm.invoke_deepseek(installation_model=model, **kwargs)

    return call


def transcription_order(environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """The endpoints that can transcribe audio, in the order tried; empty: dictation off."""

    from eurogas_nexus.llm.provider import transcription_slots

    return transcription_slots(environ, provider_order(environ))


def transcription_model(name: str) -> str:
    """The speech model ``name`` runs for dictation."""

    from eurogas_nexus.llm.provider import LlmEndpointError, transcription_endpoint

    try:
        return transcription_endpoint(slot=name).model
    except LlmEndpointError:
        return "unconfigured"


def transcription_dialect(name: str) -> Any:
    """The speech dialect of ``name`` (``llm/provider.SPEECH_DIALECTS``); ``openai`` if unset."""

    from eurogas_nexus.llm.provider import LlmEndpointError, transcription_dialect

    try:
        return transcription_dialect(slot=name)
    except LlmEndpointError:
        return transcription_dialect(environ={}, slot=name)


def transcription_call(name: str) -> Callable[..., Any]:
    """The transcription adapter of ``name``, looked up when called (tests replace it).

    Called as ``call(api_key=, audio=, content_type=, language=, timeout_seconds=)``; returns
    ``llm.transcription.TranscriptionCallResult``.
    """

    def call(*, model: str | None = None, **kwargs: Any) -> Any:
        from eurogas_nexus.llm import transcription

        return transcription.invoke_transcription(endpoint=name, model=model, **kwargs)

    return call


def provider_key(name: str) -> str | None:
    """The key a provider keeps in its environment (not the primary: its stored credential)."""

    from eurogas_nexus.llm.provider import endpoint_api_key

    return endpoint_api_key(name)


__all__ = [
    "ALL_CLASSES",
    "DEFAULT_ORDER",
    "PRIMARY",
    "PROVIDERS",
    "PROVIDER_DATA_ENV",
    "PROVIDER_ORDER_ENV",
    "default_model",
    "may_receive",
    "provider_call",
    "provider_configured",
    "provider_data_classes",
    "provider_label",
    "provider_key",
    "provider_on_premises",
    "provider_order",
    "transcription_call",
    "transcription_dialect",
    "transcription_model",
    "transcription_order",
]
