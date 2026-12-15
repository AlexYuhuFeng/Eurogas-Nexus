"""The providers an installation may call, in its order, and what each may receive.

Provider configuration only; the decision to call is ``application/ai_call.ask_model``'s.

* ``openai_compatible``: the endpoint of ``llm/provider.py`` (DeepSeek, OpenAI, Mistral, Qwen,
  a self-hosted model), called through ``llm/deepseek.invoke_deepseek``.
* ``anthropic``: the Claude Messages API (``llm/anthropic.py``), available only when
  ``EUROGAS_NEXUS_ANTHROPIC_API_KEY`` is set (absent: not available, never a start-up error).

``EUROGAS_NEXUS_AI_PROVIDER_ORDER`` lists the providers to try, first is primary (default
``openai_compatible``: what every installation did before). ``EUROGAS_NEXUS_AI_PROVIDER_DATA``
says which data classes (``domain/ai/register.DATA_CLASSES``) each may receive, as
``name=class,class;name=*``. ``openai_compatible`` receives every class unless the setting
names it (as before); any other provider receives nothing until the setting names it.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from typing import Any

PROVIDER_ORDER_ENV = "EUROGAS_NEXUS_AI_PROVIDER_ORDER"
PROVIDER_DATA_ENV = "EUROGAS_NEXUS_AI_PROVIDER_DATA"
OPENAI_COMPATIBLE = "openai_compatible"
ANTHROPIC = "anthropic"
#: Every provider this build can call.
PROVIDERS: tuple[str, ...] = (OPENAI_COMPATIBLE, ANTHROPIC)
DEFAULT_ORDER: tuple[str, ...] = (OPENAI_COMPATIBLE,)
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
    return frozenset({ALL_CLASSES}) if name == OPENAI_COMPATIBLE else frozenset()


def may_receive(name: str, classes: frozenset[str] | set[str],
                environ: Mapping[str, str] | None = None) -> bool:
    """Whether ``name`` may receive a payload holding every class in ``classes``."""

    allowed = provider_data_classes(name, environ)
    return ALL_CLASSES in allowed or set(classes) <= allowed


def provider_label(name: str) -> str:
    """The name recorded on a call (the configured endpoint's label for the first)."""

    from eurogas_nexus.llm.provider import LlmEndpointError, configured_endpoint

    if name == ANTHROPIC:
        return "ANTHROPIC"
    try:
        return configured_endpoint().provider_name
    except LlmEndpointError:
        return "CONFIGURED"


def provider_configured(name: str) -> bool:
    """Whether the installation set the provider up (endpoint named); not whether it is up."""

    from eurogas_nexus.llm.provider import LlmEndpointError, configured_endpoint

    if name == ANTHROPIC:
        from eurogas_nexus.llm.anthropic import anthropic_api_key

        return anthropic_api_key() is not None
    try:
        configured_endpoint()
    except LlmEndpointError:
        return False
    return True


def provider_on_premises(name: str) -> bool:
    """Whether the provider is a model on the firm's own network (data stays in the firm)."""

    from eurogas_nexus.llm.provider import LlmEndpointError, configured_endpoint, private_endpoint

    if name != OPENAI_COMPATIBLE:
        return False
    try:
        return private_endpoint(configured_endpoint().base_url)
    except LlmEndpointError:
        return False


def default_model(name: str, tier: str) -> str:
    """The model a use of this tier gets unless the installation chose one per feature."""

    from eurogas_nexus.llm.provider import LlmEndpointError, configured_endpoint

    if name == ANTHROPIC:
        from eurogas_nexus.llm.anthropic import DEFAULT_MODELS

        return DEFAULT_MODELS.get(tier, DEFAULT_MODELS["standard"])
    try:
        return configured_endpoint().model
    except LlmEndpointError:
        return "unconfigured"


def provider_call(name: str) -> Callable[..., Any]:
    """The adapter function of ``name``, looked up when called (so tests can replace it).

    Called as ``call(api_key=, messages=, model=, max_tokens=, temperature=,
    timeout_seconds=)``; returns ``llm.deepseek.ModelCallResult``.
    """

    def openai_compatible(*, model: str | None = None, **kwargs: Any) -> Any:
        import eurogas_nexus.llm as llm

        return llm.invoke_deepseek(installation_model=model, **kwargs)

    def anthropic(*, model: str | None = None, **kwargs: Any) -> Any:
        from eurogas_nexus.llm import anthropic as adapter

        return adapter.invoke_anthropic(
            model=model or default_model(ANTHROPIC, "standard"), **kwargs)

    return anthropic if name == ANTHROPIC else openai_compatible


def provider_key(name: str) -> str | None:
    """The key of a provider that keeps its own (``anthropic``); ``None`` when not set."""

    if name == ANTHROPIC:
        from eurogas_nexus.llm.anthropic import anthropic_api_key

        return anthropic_api_key()
    return None


__all__ = [
    "ALL_CLASSES",
    "ANTHROPIC",
    "DEFAULT_ORDER",
    "OPENAI_COMPATIBLE",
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
]
