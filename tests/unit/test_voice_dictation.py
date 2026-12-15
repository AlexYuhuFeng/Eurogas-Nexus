"""Dictation into the search bar: speech to text through the one call path, offline.

This module is also the evaluation set of the AI use ``voice_dictation`` (``scorer`` pytest):
every case must pass. No request leaves: providers are fakes, and the adapter's transport is
replaced. 语音听写：经唯一调用路径的语音转文字（离线测试）。
"""

from __future__ import annotations

import logging

import httpx
import pytest

from eurogas_nexus.application import ai_call, ai_controls
from eurogas_nexus.application.ai_call import (
    CIRCUIT,
    MAX_AUDIO_BYTES,
    dictation_state,
    transcribe_speech,
    transcription_preflight,
)
from eurogas_nexus.core.config import get_settings
from eurogas_nexus.core.shared_cache import MemoryCache, use_cache
from eurogas_nexus.llm.transcription import TranscriptionCallResult

CLIP = b"\x1aE\xdf\xa3" + b"\x00" * 4000  # a WebM header and silence: what a browser sends
HEARD = "TTF 十二月 合约 price please"
SPEECH_ENV = (
    "EUROGAS_NEXUS_LLM_SPEECH_BASE_URL", "EUROGAS_NEXUS_LLM_SPEECH_MODEL",
    "EUROGAS_NEXUS_LLM_SPEECH_PROVIDER_NAME", "EUROGAS_NEXUS_LLM_SPEECH_API_KEY",
    "EUROGAS_NEXUS_LLM_TRANSCRIPTION_MODEL", "EUROGAS_NEXUS_LLM_FALLBACK_TRANSCRIPTION_MODEL",
    "EUROGAS_NEXUS_LLM_FALLBACK_BASE_URL", "EUROGAS_NEXUS_LLM_FALLBACK_MODEL",
    "EUROGAS_NEXUS_LLM_FALLBACK_API_KEY", "EUROGAS_NEXUS_AI_PROVIDER_ORDER",
    "EUROGAS_NEXUS_AI_PROVIDER_DATA", "EUROGAS_NEXUS_AI_FEATURE_SETTINGS",
    "EUROGAS_NEXUS_AI_PRICES", "EUROGAS_NEXUS_AI_SPEECH_MAX_SECONDS",
    "EUROGAS_NEXUS_AI_SPEECH_TIMEOUT_SECONDS", "RUNTIME_STORE_DATABASE_URL",
    "EUROGAS_NEXUS_RUNTIME_DATABASE_URL", "DATABASE_URL",
)


@pytest.fixture(autouse=True)
def _installation(monkeypatch):
    monkeypatch.setenv("EUROGAS_NEXUS_ENV", "development")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED", "true")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_BASE_URL", "https://models.example.test/v1")
    for name in SPEECH_ENV:
        monkeypatch.delenv(name, raising=False)
    # The speech endpoint on the firm's own network: no key, names may be heard.
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_BASE_URL", "http://10.0.0.20:8000/v1")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_MODEL", "speech-model-id")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_PROVIDER_NAME", "LOCALSPEECH")
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PROVIDER_DATA", "primary=*;speech=public,book")
    monkeypatch.setattr(ai_controls, "ai_use_enabled", lambda use, session=None: True)
    monkeypatch.setattr(ai_call, "_sleep", lambda _seconds: None)
    get_settings.cache_clear()
    CIRCUIT.reset()
    use_cache(MemoryCache())
    yield
    use_cache(None)
    CIRCUIT.reset()
    get_settings.cache_clear()


@pytest.fixture()
def rows(monkeypatch):
    held: list[dict] = []
    monkeypatch.setattr(ai_call, "_store", held.append)
    return held


class Fake:
    def __init__(self, *replies: TranscriptionCallResult):
        self.replies = list(replies)
        self.requests: list[dict] = []

    def __call__(self, **kwargs):
        self.requests.append(kwargs)
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


OK = TranscriptionCallResult(status="success", content=f"  {HEARD}\n", seconds=4.2,
                             language="zh")


def _say(calls, **kwargs):
    kwargs.setdefault("key_loader", lambda _provider: "test-key")
    kwargs.setdefault("content_type", "audio/webm;codecs=opus")
    kwargs.setdefault("seconds", 4.0)
    return transcribe_speech("voice_dictation", kwargs.pop("audio", CLIP), calls=calls, **kwargs)


# ------------------------------------------------------------------------ the adapter


def _adapter_env(monkeypatch, *, key: str | None = None):
    if key:
        monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_API_KEY", key)
    monkeypatch.setattr(ai_controls, "ai_enabled", lambda session=None: True)


def test_the_request_is_a_multipart_form_with_file_model_and_no_language(monkeypatch):
    from eurogas_nexus.llm.transcription import invoke_transcription

    _adapter_env(monkeypatch)
    seen: list[httpx.Request] = []

    def post(url, headers, data, files, timeout):
        request = httpx.Request("POST", url, headers=headers, data=data, files=files)
        request.read()
        seen.append(request)
        return httpx.Response(200, request=request, json={
            "text": HEARD, "usage": {"type": "duration", "seconds": 4.2}})

    monkeypatch.setattr(httpx, "post", post)
    result = invoke_transcription(api_key=None, audio=CLIP, content_type="audio/webm;codecs=opus",
                                  timeout_seconds=5)
    assert (result.status, result.content, result.seconds) == ("success", HEARD, 4.2)
    request = seen[0]
    assert str(request.url) == "http://10.0.0.20:8000/v1/audio/transcriptions"
    assert request.headers["content-type"].startswith("multipart/form-data; boundary=")
    body = request.content
    assert b'name="file"; filename="speech.webm"' in body
    assert b"Content-Type: audio/webm" in body and CLIP in body
    assert b'name="model"\r\n\r\nspeech-model-id' in body
    assert b'name="response_format"\r\n\r\njson' in body
    # No language: the model detects it, so mixed English and Chinese works.
    assert b'name="language"' not in body
    # A model on the firm's network without a key: no Authorization header at all.
    assert "authorization" not in request.headers


def test_a_named_language_and_a_key_are_sent(monkeypatch):
    from eurogas_nexus.llm.transcription import invoke_transcription

    _adapter_env(monkeypatch, key="speech-key")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_BASE_URL", "https://speech.example.test/v1")
    seen = []

    def post(url, headers, data, files, timeout):
        seen.append((headers, data))
        return httpx.Response(200, request=httpx.Request("POST", url), json={"text": "hi"})

    monkeypatch.setattr(httpx, "post", post)
    result = invoke_transcription(api_key="speech-key", audio=CLIP, content_type="audio/ogg",
                                  language="zh", timeout_seconds=5)
    assert result.status == "success"
    headers, data = seen[0]
    assert headers["Authorization"] == "Bearer speech-key" and data["language"] == "zh"
    # A hosted speech endpoint with no key sends nothing.
    assert invoke_transcription(api_key=None, audio=CLIP, content_type="audio/ogg",
                                timeout_seconds=5).status == "credential_missing"
    assert len(seen) == 1


def test_a_plain_text_reply_is_read_as_the_text():
    from eurogas_nexus.llm.transcription import read_reply

    assert read_reply("text/plain; charset=utf-8", " TTF day-ahead \n").content == "TTF day-ahead"
    assert read_reply("application/json", '{"text": "NBP"}').content == "NBP"
    with pytest.raises(KeyError):
        read_reply("application/json", '{"words": []}')


def test_switches_off_open_no_connection(monkeypatch):
    from eurogas_nexus.llm.transcription import invoke_transcription

    def post(*_args, **_kwargs):  # pragma: no cover - must not be reached
        raise AssertionError("a request left while AI was off")

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(ai_controls, "ai_enabled", lambda session=None: False)
    assert invoke_transcription(api_key="k", audio=CLIP, content_type="audio/webm").status == (
        "ai_off")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED", "false")
    get_settings.cache_clear()
    assert invoke_transcription(api_key="k", audio=CLIP, content_type="audio/webm").status == (
        "provider_disabled")


# --------------------------------------------------------------------- configuration


def test_no_speech_model_anywhere_means_dictation_is_off(monkeypatch):
    from eurogas_nexus.llm.providers import transcription_order

    monkeypatch.delenv("EUROGAS_NEXUS_LLM_SPEECH_BASE_URL")
    assert transcription_order() == ()
    assert transcription_preflight(key_loader=lambda _p: "k").reason == "not_configured"
    state = dictation_state(key_loader=lambda _p: "k")
    assert (state["available"], state["reason"]) == (False, "not_configured")


def test_a_chat_endpoint_offers_speech_only_with_its_speech_model(monkeypatch):
    from eurogas_nexus.llm.provider import transcription_endpoint
    from eurogas_nexus.llm.providers import transcription_order

    monkeypatch.setenv("EUROGAS_NEXUS_LLM_TRANSCRIPTION_MODEL", "primary-speech-id")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_FALLBACK_BASE_URL", "https://fallback.example.test/v1")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_FALLBACK_MODEL", "fallback-model-id")
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PROVIDER_ORDER", "primary,fallback")
    # The dedicated endpoint first, then the chat endpoints that name a speech model.
    assert transcription_order() == ("speech", "primary")
    endpoint = transcription_endpoint(slot="primary")
    assert (endpoint.base_url, endpoint.model) == ("https://models.example.test/v1",
                                                   "primary-speech-id")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_FALLBACK_TRANSCRIPTION_MODEL", "fallback-speech-id")
    assert transcription_order() == ("speech", "primary", "fallback")


def test_the_speech_endpoint_follows_the_endpoint_rules(monkeypatch):
    from eurogas_nexus.llm.provider import key_required
    from eurogas_nexus.llm.providers import PROVIDERS, transcription_order

    # Never a chat provider.
    assert "speech" not in PROVIDERS
    assert key_required(slot="speech") is False  # private host: no key needed
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_BASE_URL", "http://speech.example.test/v1")
    assert transcription_order() == ()  # plain HTTP to a public host is refused
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_BASE_URL", "https://speech.example.test/v1")
    assert key_required(slot="speech") is True
    assert transcription_preflight(key_loader=lambda _p: "k").reason == "counterparty_names"


def test_the_speech_settings_table_and_the_written_out_names_agree():
    from eurogas_nexus.llm.provider import (
        SPEECH_ENDPOINT_SPEC,
        SPEECH_ENV_VARS,
        TRANSCRIPTION_MODEL_ENVS,
    )

    spec = SPEECH_ENDPOINT_SPEC
    assert set(SPEECH_ENV_VARS) == {
        spec.base_url_env, spec.model_env, spec.provider_name_env, spec.api_key_env,
        *TRANSCRIPTION_MODEL_ENVS.values(),
    }


def test_the_speech_timeout_and_clip_cap_are_bounded(monkeypatch):
    from eurogas_nexus.llm.provider import call_timeout_seconds

    assert call_timeout_seconds("speech") == 20.0
    monkeypatch.setenv("EUROGAS_NEXUS_AI_SPEECH_TIMEOUT_SECONDS", "45")
    assert call_timeout_seconds("speech") == 45.0
    monkeypatch.setenv("EUROGAS_NEXUS_AI_SPEECH_TIMEOUT_SECONDS", "600")
    assert call_timeout_seconds("speech") == 20.0
    assert ai_call.speech_max_seconds() == 30.0
    monkeypatch.setenv("EUROGAS_NEXUS_AI_SPEECH_MAX_SECONDS", "15")
    assert ai_call.speech_max_seconds() == 15.0
    monkeypatch.setenv("EUROGAS_NEXUS_AI_SPEECH_MAX_SECONDS", "3600")
    assert ai_call.speech_max_seconds() == 30.0


# ------------------------------------------------------------------- the call path


def test_a_clip_becomes_text_with_provider_seconds_and_provenance(rows):
    fake = Fake(OK)
    result = _say({"speech": fake})
    assert (result.outcome, result.text) == ("answered", HEARD)
    assert (result.provider, result.provider_name, result.model) == (
        "LOCALSPEECH", "speech", "speech-model-id")
    assert (result.audio_seconds, result.audio_bytes, result.language) == (4.2, len(CLIP), "zh")
    request = fake.requests[0]
    assert request["audio"] == CLIP and request["content_type"] == "audio/webm"
    assert request["language"] is None and request["timeout_seconds"] <= 20.0
    assert request["api_key"] == ""  # the endpoint on the firm's network runs without a key
    assert result.provenance["use"] == "voice_dictation"
    assert HEARD not in str(result.provenance) and CLIP.hex() not in str(result.provenance)
    (row,) = rows
    assert row["feature"] == "voice_dictation" and row["outcome"] == "answered"
    assert float(row["audio_seconds"]) == 4.2 and row["audio_bytes"] == len(CLIP)
    assert row["input_tokens"] is None and row["cost"] is None  # no price declared
    assert HEARD not in str(row)


def test_the_use_is_off_until_an_administrator_switches_it_on(monkeypatch, rows):
    from eurogas_nexus.domain.ai.register import AI_USES_BY_NAME

    monkeypatch.undo()  # the real switch: nothing stored
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED", "true")
    for name in ("RUNTIME_STORE_DATABASE_URL", "EUROGAS_NEXUS_RUNTIME_DATABASE_URL",
                 "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    assert AI_USES_BY_NAME["voice_dictation"].default_on is False
    assert ai_controls.ai_switches()["voice_dictation"] is False
    assert ai_controls.ai_switches()["explain"] is True  # the other uses keep their default


def test_switches_off_skip_without_a_request(monkeypatch, rows):
    fake = Fake(OK)
    monkeypatch.setattr(ai_controls, "ai_use_enabled", lambda use, session=None: False)
    assert (_say({"speech": fake}).outcome, _say({"speech": fake}).reason) == (
        "skipped", "switched_off")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED", "false")
    get_settings.cache_clear()
    assert _say({"speech": fake}).reason == "provider_disabled"
    assert fake.requests == []
    assert {row["outcome"] for row in rows} == {"skipped"}


def test_an_endpoint_off_the_firms_network_needs_counterparty_names_allowed(monkeypatch, rows):
    """Audio cannot have names replaced by aliases: it stays on the firm's network unless the
    administrator allows counterparty names to be sent."""

    monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_BASE_URL", "https://speech.example.test/v1")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_API_KEY", "speech-key")
    fake = Fake(OK)
    sharing = {"counterparty_names": False, "deal_level": False}
    monkeypatch.setattr(ai_controls, "ai_sharing", lambda session=None: dict(sharing))
    result = _say({"speech": fake})
    assert (result.outcome, result.reason) == ("skipped", "counterparty_names")
    assert fake.requests == []
    sharing["counterparty_names"] = True
    # Allowed names widen what the clip holds: the endpoint must be named for them too.
    assert _say({"speech": fake}).reason == "data_class"
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PROVIDER_DATA",
                       "primary=*;speech=public,book,counterparty_names")
    assert _say({"speech": fake}).outcome == "answered"
    assert fake.requests[0]["api_key"] == "speech-key"


def test_an_endpoint_not_allowed_the_data_classes_is_not_asked(monkeypatch, rows):
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PROVIDER_DATA", "primary=*")
    fake = Fake(OK)
    assert _say({"speech": fake}).reason == "data_class"
    assert fake.requests == []


def _names_allowed(monkeypatch):
    """The administrator allows counterparty names, and the endpoints may receive them."""

    monkeypatch.setattr(ai_controls, "ai_sharing",
                        lambda session=None: {"counterparty_names": True, "deal_level": False})
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PROVIDER_DATA",
                       "primary=*;speech=public,book,counterparty_names")


def test_a_transient_failure_falls_back_to_the_next_speech_endpoint(monkeypatch, rows):
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_TRANSCRIPTION_MODEL", "primary-speech-id")
    _names_allowed(monkeypatch)
    down = Fake(TranscriptionCallResult(status="provider_http_error", error_code="http_503"))
    primary = Fake(OK)
    result = _say({"speech": down, "primary": primary})
    assert result.outcome == "answered" and result.fallback is True
    assert result.provider_name == "primary" and result.model == "primary-speech-id"
    assert len(down.requests) == 2  # the first call and one retry
    assert primary.requests[0]["api_key"] == "test-key"  # the primary's stored key


def test_a_failure_that_is_not_transient_is_not_sent_elsewhere(monkeypatch, rows):
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_TRANSCRIPTION_MODEL", "primary-speech-id")
    _names_allowed(monkeypatch)
    bad = Fake(TranscriptionCallResult(status="provider_http_error", error_code="http_400"))
    primary = Fake(OK)
    result = _say({"speech": bad, "primary": primary})
    assert (result.outcome, result.reason) == ("failed", "http_400")
    assert len(bad.requests) == 1 and primary.requests == []


def test_a_timeout_fails_plainly_and_is_recorded(rows):
    fake = Fake(TranscriptionCallResult(status="timeout", error_code="ai_deadline_exceeded"))
    result = _say({"speech": fake})
    assert (result.outcome, result.reason) == ("failed", "ai_deadline_exceeded")
    assert rows[-1]["outcome"] == "failed"


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"content_type": "video/webm"}, "audio_type"),
        ({"content_type": "application/octet-stream"}, "audio_type"),
        ({"audio": b""}, "audio_empty"),
        ({"audio": b"\x00" * (MAX_AUDIO_BYTES + 1)}, "audio_too_large"),
        ({"seconds": 95.0}, "audio_too_long"),
        ({"language": "chinese"}, "language_invalid"),
    ],
)
def test_clips_outside_the_limits_are_refused_without_a_request(kwargs, reason, rows):
    fake = Fake(OK)
    result = _say({"speech": fake}, **kwargs)
    assert (result.outcome, result.reason) == ("refused", reason)
    assert fake.requests == []


def test_a_wav_clip_is_measured_from_its_header(rows):
    rate = 16_000 * 2  # 16 kHz, 16-bit mono: bytes per second
    header = (b"RIFF" + (36 + rate * 40).to_bytes(4, "little") + b"WAVEfmt "
              + (16).to_bytes(4, "little") + (1).to_bytes(2, "little") + (1).to_bytes(2, "little")
              + (16_000).to_bytes(4, "little") + rate.to_bytes(4, "little")
              + (2).to_bytes(2, "little") + (16).to_bytes(2, "little") + b"data"
              + (rate * 40).to_bytes(4, "little"))
    fake = Fake(OK)
    # 40 s of audio claimed to be 5 s: the header wins.
    result = _say({"speech": fake}, audio=header + b"\x00" * (rate * 40), content_type="audio/wav",
                  seconds=5.0)
    assert (result.outcome, result.reason) == ("refused", "audio_too_long")


def test_the_daily_limit_holds_for_dictation(monkeypatch, rows):
    monkeypatch.setenv("EUROGAS_NEXUS_AI_FEATURE_SETTINGS", "voice_dictation.daily_calls=1")
    fake = Fake(OK)
    assert _say({"speech": fake}).outcome == "answered"
    assert _say({"speech": fake}).reason == "budget_spent"
    assert len(fake.requests) == 1


def test_nothing_is_cached(rows):
    fake = Fake(OK)
    _say({"speech": fake})
    _say({"speech": fake})
    assert len(fake.requests) == 2


def test_cost_from_a_per_minute_price_or_none(monkeypatch, rows):
    from decimal import Decimal

    monkeypatch.setenv("EUROGAS_NEXUS_AI_PRICES", "speech:speech-model-id=0.006/min USD")
    _say({"speech": Fake(OK)})
    assert rows[-1]["cost"] == Decimal("0.000420") and rows[-1]["cost_currency"] == "USD"
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PRICES", "speech:speech-model-id=0.0001/s")
    _say({"speech": Fake(OK)})
    assert rows[-1]["cost"] == Decimal("0.000420")
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PRICES", "speech:speech-model-id=0.30/1.20")
    _say({"speech": Fake(OK)})
    assert rows[-1]["cost"] is None  # a token price says nothing about seconds


def test_neither_the_audio_nor_the_text_is_logged(caplog, rows):
    caplog.set_level(logging.DEBUG)
    _say({"speech": Fake(OK)})
    logged = " ".join(record.getMessage() for record in caplog.records)
    assert HEARD not in logged and "十二月" not in logged


def test_the_circuit_for_speech_is_its_own():
    CIRCUIT.reset()
    for _ in range(CIRCUIT.failures):
        CIRCUIT.failed("speech:primary")
    assert CIRCUIT.is_open("speech:primary") and not CIRCUIT.is_open("primary")


def test_dictation_state_names_the_provider_for_the_privacy_line(monkeypatch):
    state = dictation_state(key_loader=lambda _p: "k")
    assert state == {"available": True, "reason": "on", "provider": "LOCALSPEECH",
                     "on_premises": True, "max_seconds": 30.0}
    assert dictation_state(role_denied=True, key_loader=lambda _p: "k")["reason"] == "role"
