"""The Claude Messages API adapter against a fake transport (no request leaves the test)."""

from __future__ import annotations

import httpx
import pytest

from eurogas_nexus.core.config import get_settings
from eurogas_nexus.llm import anthropic


@pytest.fixture(autouse=True)
def _enabled(monkeypatch):
    monkeypatch.setenv("EUROGAS_NEXUS_ENV", "development")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED", "true")
    for name in ("RUNTIME_STORE_DATABASE_URL", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _reply(monkeypatch, status: int, body: dict, seen: list | None = None):
    def post(url, headers, json, timeout):
        if seen is not None:
            seen.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return httpx.Response(status, request=httpx.Request("POST", url), json=body)

    monkeypatch.setattr(httpx, "post", post)


MESSAGES = [{"role": "system", "content": "Rules."}, {"role": "user", "content": "Facts."}]


def test_the_request_has_the_messages_api_shape(monkeypatch):
    seen: list = []
    _reply(monkeypatch, 200, {
        "content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": "Note."}],
        "stop_reason": "end_turn", "usage": {"input_tokens": 40, "output_tokens": 5},
    }, seen)
    result = anthropic.invoke_anthropic(api_key="test-only", messages=MESSAGES,
                                        model="claude-haiku-5-5", max_tokens=300,
                                        temperature=0.1, timeout_seconds=2.0)
    assert (result.status, result.content) == ("success", "Note.")
    assert (result.input_tokens, result.output_tokens) == (40, 5)
    request = seen[0]
    assert request["url"] == "https://api.anthropic.com/v1/messages"
    assert request["headers"]["x-api-key"] == "test-only"
    assert request["headers"]["anthropic-version"] == "2023-06-01"
    body = request["json"]
    assert body["model"] == "claude-haiku-5-5" and body["max_tokens"] == 300
    assert body["system"] == "Rules."
    assert body["messages"] == [{"role": "user", "content": "Facts."}]
    assert "temperature" not in body


@pytest.mark.parametrize(("stop", "status"), [("refusal", "content_refused"),
                                              ("max_tokens", "truncated")])
def test_refusal_and_cut_off_carry_no_text(monkeypatch, stop, status):
    _reply(monkeypatch, 200, {"content": [{"type": "text", "text": "partial"}],
                              "stop_reason": stop, "usage": {}})
    result = anthropic.invoke_anthropic(api_key="k", messages=MESSAGES, model="m")
    assert (result.status, result.content) == (status, None)


def test_http_errors_keep_their_code(monkeypatch):
    _reply(monkeypatch, 529, {"type": "error"})
    result = anthropic.invoke_anthropic(api_key="k", messages=MESSAGES, model="m")
    assert (result.status, result.error_code) == ("provider_http_error", "http_529")


def test_no_key_or_ai_off_sends_nothing(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("a request left"))
    assert anthropic.invoke_anthropic(api_key=None, messages=MESSAGES,
                                      model="m").status == "credential_missing"
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED", "false")
    get_settings.cache_clear()
    assert anthropic.invoke_anthropic(api_key="k", messages=MESSAGES,
                                      model="m").status == "provider_disabled"


def test_the_key_comes_from_its_variable_only(monkeypatch):
    monkeypatch.delenv(anthropic.API_KEY_ENV, raising=False)
    assert anthropic.anthropic_api_key() is None
    assert anthropic.anthropic_api_key({anthropic.API_KEY_ENV: "  k  "}) == "k"
