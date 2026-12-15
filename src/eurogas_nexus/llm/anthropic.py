"""Anthropic Claude Messages API adapter: the second provider (owner, 2026-12-15).

Plain HTTPS through ``httpx``, as ``llm/deepseek.py`` does; no SDK is added. The same three
rules hold here as there, whatever the caller checked before:

* **AI off means no request.** ``deepseek._blocked`` (the installation switch and the
  administrator's ``ai_enabled``) runs before any connection; a hosted provider always needs
  its key, so a missing key returns ``credential_missing`` and nothing leaves.
* **A hard time limit**: the call runs on the adapter pool shared with ``deepseek.py`` and the
  caller waits at most ``timeout_seconds`` in total.
* **The provider's own stop reasons are answers, not text**: ``refusal`` returns
  ``content_refused`` and ``max_tokens`` returns ``truncated``; neither carries content, so a
  declined or cut-off text is never shown or cached.

Request: ``POST {base}/v1/messages`` with ``x-api-key``, ``anthropic-version: 2023-06-01`` and
``{model, max_tokens, system, messages, output_config: {effort: "low"}}``. No sampling
parameter is sent (current Claude models refuse a non-default temperature). Response: the
``text`` blocks of ``content`` joined, ``usage.input_tokens`` / ``usage.output_tokens``,
``stop_reason``. Untested against the live API in this repository (tests use a fake transport).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from concurrent.futures import TimeoutError as FutureTimeout
from typing import Any

import httpx

from eurogas_nexus.llm.deepseek import _POOL, ModelCallResult, _blocked, _count
from eurogas_nexus.llm.provider import call_timeout_seconds

ANTHROPIC_BASE_URL = "https://api.anthropic.com"
ANTHROPIC_VERSION = "2023-06-01"
#: The key variable; absent means the provider is not available (never a start-up error).
API_KEY_ENV = "EUROGAS_NEXUS_ANTHROPIC_API_KEY"
#: Default models by a use's tier (``domain/ai/register.AiUse.model_tier``); configurable.
DEFAULT_MODELS = {"cheap": "claude-haiku-5-5", "standard": "claude-sonnet-5-5"}


def anthropic_api_key(environ: Mapping[str, str] | None = None) -> str | None:
    """The configured key, or ``None``. Never logged or returned to a client."""

    env = os.environ if environ is None else environ
    value = str(env.get(API_KEY_ENV) or "").strip()
    return value or None


def split_messages(messages: list[dict[str, str]]) -> tuple[str, list[dict[str, str]]]:
    """Chat-completions messages as the Messages API takes them: one ``system`` text, the
    rest in order (system messages joined; roles other than user/assistant read as user)."""

    system = "\n\n".join(
        str(item.get("content") or "") for item in messages if item.get("role") == "system"
    )
    rest = [
        {
            "role": item.get("role") if item.get("role") in {"user", "assistant"} else "user",
            "content": str(item.get("content") or ""),
        }
        for item in messages
        if item.get("role") != "system"
    ]
    return system, rest


def invoke_anthropic(
    *,
    api_key: str | None,
    messages: list[dict[str, str]],
    model: str,
    max_tokens: int = 1600,
    timeout_seconds: float | None = None,
    **_ignored: Any,
) -> ModelCallResult:
    """One Messages API call with bounded output and a hard deadline.

    ``_ignored`` takes the budget keys this API does not use (``temperature``)."""

    blocked = _blocked(api_key, key_needed=True)
    if blocked is not None:
        return blocked
    deadline = timeout_seconds if timeout_seconds is not None else call_timeout_seconds()
    system, rest = split_messages(messages)
    body: dict[str, Any] = {
        "model": model,
        "max_tokens": int(max_tokens),
        "messages": rest,
        "output_config": {"effort": "low"},
    }
    if system:
        body["system"] = system
    headers = {
        "content-type": "application/json",
        "x-api-key": str(api_key),
        "anthropic-version": ANTHROPIC_VERSION,
    }

    def post() -> httpx.Response:
        return httpx.post(
            f"{ANTHROPIC_BASE_URL}/v1/messages", headers=headers, json=body, timeout=deadline
        )

    future = _POOL.submit(post)
    try:
        response = future.result(timeout=deadline)
    except FutureTimeout:
        future.cancel()
        return ModelCallResult(status="timeout", error_code="ai_deadline_exceeded")
    except httpx.TimeoutException:
        return ModelCallResult(status="timeout", error_code="ai_deadline_exceeded")
    except httpx.HTTPError as exc:
        return ModelCallResult(status="provider_call_failed", error_code=exc.__class__.__name__)
    try:
        response.raise_for_status()
        payload: dict[str, Any] = response.json()
    except httpx.HTTPStatusError as exc:
        return ModelCallResult(
            status="provider_http_error", error_code=f"http_{exc.response.status_code}"
        )
    except (httpx.HTTPError, TypeError, ValueError) as exc:
        return ModelCallResult(status="provider_call_failed", error_code=exc.__class__.__name__)
    return read_response(payload)


def read_response(payload: Any) -> ModelCallResult:
    """A Messages API reply as a result: text blocks joined, usage, stop reason handled."""

    if not isinstance(payload, dict):
        return ModelCallResult(status="provider_call_failed", error_code="ValueError")
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    tokens = {
        "input_tokens": _count(usage.get("input_tokens")),
        "output_tokens": _count(usage.get("output_tokens")),
    }
    stop = payload.get("stop_reason")
    if stop == "refusal":
        return ModelCallResult(status="content_refused", error_code="stop_reason_refusal", **tokens)
    if stop == "max_tokens":
        return ModelCallResult(status="truncated", error_code="stop_reason_max_tokens", **tokens)
    blocks = payload.get("content")
    if not isinstance(blocks, list):
        return ModelCallResult(status="provider_call_failed", error_code="KeyError", **tokens)
    text = "".join(
        str(block.get("text") or "")
        for block in blocks
        if isinstance(block, dict) and block.get("type") == "text"
    )
    if not text.strip():
        return ModelCallResult(status="provider_call_failed", error_code="empty_reply", **tokens)
    return ModelCallResult(status="success", content=text, **tokens)


__all__ = [
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_VERSION",
    "API_KEY_ENV",
    "DEFAULT_MODELS",
    "anthropic_api_key",
    "invoke_anthropic",
    "read_response",
    "split_messages",
]
