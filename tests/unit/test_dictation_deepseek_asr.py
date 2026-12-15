"""Dictation against DeepSeek's recogniser (``deepseek_asr`` dialect), offline.

The request shape, the URL built from the configured base, the limits and formats of the
dialect, and the loop moving on when an endpoint cannot take a clip. No request leaves: the
transport (``httpx.post``) is replaced. 听写：DeepSeek 语音识别方言（离线测试）。
"""

from __future__ import annotations

from decimal import Decimal

import httpx
import pytest

from eurogas_nexus.application import ai_call, ai_controls
from eurogas_nexus.application.ai_call import CIRCUIT, transcribe_speech
from eurogas_nexus.core.config import get_settings
from eurogas_nexus.core.llm_endpoint import (
    DEEPSEEK_ASR_MODEL_LABEL,
    deepseek_asr_url,
    transcription_dialect,
    transcription_endpoint,
    transcription_slots,
)
from eurogas_nexus.core.shared_cache import MemoryCache, use_cache

HEARD = "TTF 十二月 合约"
WEBM = b"\x1aE\xdf\xa3" + b"\x00" * 4000


def wav(seconds: float = 2.0, *, rate: int = 16_000, bits: int = 16, fmt: int = 1,
        channels: int = 1) -> bytes:
    per_second = rate * channels * bits // 8
    body = b"\x00" * int(per_second * seconds)
    return (b"RIFF" + (36 + len(body)).to_bytes(4, "little") + b"WAVEfmt "
            + (16).to_bytes(4, "little") + fmt.to_bytes(2, "little")
            + channels.to_bytes(2, "little") + rate.to_bytes(4, "little")
            + per_second.to_bytes(4, "little") + (channels * bits // 8).to_bytes(2, "little")
            + bits.to_bytes(2, "little") + b"data" + len(body).to_bytes(4, "little") + body)


def ogg(head: bytes = b"OpusHead") -> bytes:
    return b"OggS" + b"\x00" * 24 + head + b"\x00" * 100


ENV = (
    "EUROGAS_NEXUS_LLM_SPEECH_BASE_URL", "EUROGAS_NEXUS_LLM_SPEECH_MODEL",
    "EUROGAS_NEXUS_LLM_SPEECH_PROVIDER_NAME", "EUROGAS_NEXUS_LLM_SPEECH_API_KEY",
    "EUROGAS_NEXUS_LLM_SPEECH_API", "EUROGAS_NEXUS_LLM_TRANSCRIPTION_MODEL",
    "EUROGAS_NEXUS_LLM_TRANSCRIPTION_API", "EUROGAS_NEXUS_LLM_FALLBACK_TRANSCRIPTION_MODEL",
    "EUROGAS_NEXUS_LLM_FALLBACK_TRANSCRIPTION_API", "EUROGAS_NEXUS_LLM_FALLBACK_BASE_URL",
    "EUROGAS_NEXUS_LLM_FALLBACK_MODEL", "EUROGAS_NEXUS_LLM_FALLBACK_API_KEY",
    "EUROGAS_NEXUS_AI_PROVIDER_ORDER", "EUROGAS_NEXUS_AI_PROVIDER_DATA",
    "EUROGAS_NEXUS_AI_FEATURE_SETTINGS", "EUROGAS_NEXUS_AI_PRICES",
    "EUROGAS_NEXUS_AI_SPEECH_MAX_SECONDS", "EUROGAS_NEXUS_AI_SPEECH_TIMEOUT_SECONDS",
    "RUNTIME_STORE_DATABASE_URL", "EUROGAS_NEXUS_RUNTIME_DATABASE_URL", "DATABASE_URL",
)


@pytest.fixture(autouse=True)
def _installation(monkeypatch):
    monkeypatch.setenv("EUROGAS_NEXUS_ENV", "development")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED", "true")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_BASE_URL", "https://api.deepseek.com")
    for name in ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_API", "deepseek_asr")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_API_KEY", "test-key")
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PROVIDER_DATA",
                       "primary=*;speech=public,book,counterparty_names")
    monkeypatch.setattr(ai_controls, "ai_use_enabled", lambda use, session=None: True)
    monkeypatch.setattr(ai_controls, "ai_sharing",
                        lambda session=None: {"counterparty_names": True, "deal_level": False})
    monkeypatch.setattr(ai_controls, "ai_enabled", lambda session=None: True)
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


class Transport:
    """A replacement for ``httpx.post`` that answers from a script and keeps the requests."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, url, headers, data, files, timeout):
        request = httpx.Request("POST", url, headers=headers, data=data, files=files)
        request.read()
        self.requests.append(request)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, int):
            return httpx.Response(answer, request=request, json={"error": "x"})
        return httpx.Response(200, request=request, json=answer)


GOOD = {"request_id": "r1", "text": f" {HEARD}\n", "duration_ms": 4200}


def _say(audio=None, **kwargs):
    kwargs.setdefault("key_loader", lambda _provider: "test-key")
    kwargs.setdefault("content_type", "audio/wav")
    return transcribe_speech("voice_dictation", audio if audio is not None else wav(),
                             **kwargs)


# ------------------------------------------------------------------ configuration


@pytest.mark.parametrize(("base", "url"), [
    ("https://api.deepseek.com", "https://api.deepseek.com/v1/tools/asr"),
    ("https://api.deepseek.com/", "https://api.deepseek.com/v1/tools/asr"),
    ("https://api.deepseek.com/v1", "https://api.deepseek.com/v1/tools/asr"),
    ("https://asr.example.test/gateway", "https://asr.example.test/gateway/v1/tools/asr"),
])
def test_the_documented_url_comes_from_the_base_a_deepseek_chat_installation_uses(base, url):
    assert deepseek_asr_url(base) == url


def test_no_model_is_needed_when_the_dialect_is_deepseek_asr(monkeypatch):
    assert transcription_slots(order=()) == ("speech",)
    assert transcription_endpoint(slot="speech").model == DEEPSEEK_ASR_MODEL_LABEL
    monkeypatch.delenv("EUROGAS_NEXUS_LLM_SPEECH_API")
    assert transcription_slots(order=()) == ()  # the openai dialect needs a model named
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_TRANSCRIPTION_API", "deepseek_asr")
    assert transcription_slots(order=("primary",)) == ("primary",)
    assert transcription_endpoint(slot="primary").model == "deepseek-asr"


def test_an_unknown_dialect_is_not_a_speech_endpoint(monkeypatch):
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_API", "whisper")
    assert transcription_slots(order=()) == ()
    with pytest.raises(ValueError):
        transcription_dialect(slot="speech")


def test_the_dialect_limits_are_declared():
    dialect = transcription_dialect(slot="speech")
    assert dialect.content_types == {"audio/wav", "audio/ogg"}
    assert (dialect.max_seconds, dialect.max_bytes) == (120.0, 8 * 1024 * 1024)


def test_the_preflight_lists_each_speech_endpoint_with_its_dialect(monkeypatch):
    from eurogas_nexus.core.preflight import _dictation_findings

    found = _dictation_findings(dict(__import__("os").environ), ("primary",))
    assert "speech=CONFIGURED deepseek-asr (deepseek_asr)" in found[0].message
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_API", "nope")
    codes = [item.code for item in _dictation_findings(dict(__import__("os").environ), ())]
    assert "ai_speech_dialect_invalid" in codes


# ---------------------------------------------------------------------- the request


def test_the_request_is_a_multipart_with_only_a_file_and_the_bearer_key(monkeypatch, rows):
    transport = Transport(GOOD)
    monkeypatch.setattr(httpx, "post", transport)
    result = _say(language="en")  # a language is never sent: DeepSeek detects it
    assert (result.outcome, result.reason, result.text) == ("answered", "", HEARD)
    request = transport.requests[0]
    assert str(request.url) == "https://api.deepseek.com/v1/tools/asr"
    assert request.headers["authorization"] == "Bearer test-key"
    body = request.content
    assert request.headers["content-type"].startswith("multipart/form-data")
    assert body.count(b"Content-Disposition: form-data") == 1
    assert b'name="file"; filename="speech.wav"' in body
    for absent in (b'name="model"', b'name="language"', b'name="response_format"'):
        assert absent not in body


def test_text_and_duration_are_read_and_recorded_with_the_label(monkeypatch, rows):
    monkeypatch.setattr(httpx, "post", Transport(GOOD))
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PRICES", "speech:deepseek-asr=1.80/hour USD")
    result = _say()
    assert result.audio_seconds == 4.2 and result.model == "deepseek-asr"
    assert rows[-1]["model"] == "deepseek-asr"
    assert rows[-1]["cost"] == Decimal("1.80") / 3600 * Decimal("4.2")
    assert rows[-1]["cost_currency"] == "USD"


def test_a_per_model_setting_is_not_sent_to_a_dialect_without_a_model(monkeypatch, rows):
    monkeypatch.setenv("EUROGAS_NEXUS_AI_FEATURE_SETTINGS",
                       '{"voice_dictation": {"models": {"speech": "other"}}}')
    monkeypatch.setattr(httpx, "post", Transport(GOOD))
    assert _say().model == "deepseek-asr"


def test_the_ogg_opus_clip_is_sent_as_it_is(monkeypatch, rows):
    transport = Transport(GOOD)
    monkeypatch.setattr(httpx, "post", transport)
    assert _say(ogg(), content_type="audio/ogg;codecs=opus").outcome == "answered"
    assert b'filename="speech.ogg"' in transport.requests[0].content


# ------------------------------------------------------------------------- errors


@pytest.mark.parametrize(("status", "reason"), [(400, "asr_bad_audio"), (413, "asr_too_large")])
def test_a_refused_clip_is_not_retried_nor_sent_elsewhere_nor_counted_as_down(
        monkeypatch, rows, status, reason):
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_TRANSCRIPTION_MODEL", "other-speech")
    transport = Transport(status)
    monkeypatch.setattr(httpx, "post", transport)
    result = _say()
    assert (result.outcome, result.reason) == ("failed", reason)
    assert len(transport.requests) == 1
    assert not CIRCUIT.is_open("speech:speech")


@pytest.mark.parametrize("status", [429, 503, 504, 408])
def test_a_busy_or_down_recogniser_is_retried_then_the_next_endpoint_is_tried(
        monkeypatch, rows, status):
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_TRANSCRIPTION_MODEL", "other-speech")
    calls = []

    def other(**kwargs):
        from eurogas_nexus.llm.transcription import TranscriptionCallResult

        calls.append(kwargs)
        return TranscriptionCallResult(status="success", content="ok", seconds=1.0)

    transport = Transport(status)
    monkeypatch.setattr(httpx, "post", transport)
    result = _say(calls={"primary": other})
    assert result.outcome == "answered" and result.fallback is True
    assert result.provider_name == "primary"
    assert len(transport.requests) == 2  # the call and one retry


# --------------------------------------------------------- capability, not refusal


def test_webm_is_refused_before_any_connection_when_no_endpoint_takes_it(monkeypatch, rows):
    transport = Transport(GOOD)
    monkeypatch.setattr(httpx, "post", transport)
    result = _say(WEBM, content_type="audio/webm;codecs=opus", seconds=3.0)
    assert (result.outcome, result.reason) == ("refused", "audio_format_unsupported")
    assert transport.requests == [] and rows[-1]["outcome"] == "refused"


def test_webm_moves_on_to_the_endpoint_whose_dialect_accepts_it(monkeypatch, rows):
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_TRANSCRIPTION_MODEL", "other-speech")
    transport = Transport(GOOD)
    monkeypatch.setattr(httpx, "post", transport)
    seen = []

    def other(**kwargs):
        from eurogas_nexus.llm.transcription import TranscriptionCallResult

        seen.append(kwargs)
        return TranscriptionCallResult(status="success", content="ok", seconds=1.0)

    result = _say(WEBM, content_type="audio/webm", seconds=3.0, calls={"primary": other})
    assert (result.outcome, result.provider_name) == ("answered", "primary")
    assert transport.requests == [] and len(seen) == 1
    assert result.model == "other-speech"


@pytest.mark.parametrize("audio", [
    wav(rate=11025), wav(bits=8), wav(fmt=3, bits=32), ogg(b"vorbis!!!"), b"RIFFxxxx",
])
def test_a_wav_or_ogg_that_is_not_pcm16_or_opus_is_refused_before_connection(
        monkeypatch, rows, audio):
    transport = Transport(GOOD)
    monkeypatch.setattr(httpx, "post", transport)
    kind = "audio/ogg" if audio[:4] == b"OggS" else "audio/wav"
    result = _say(audio, content_type=kind)
    assert result.outcome == "refused" and result.reason in {
        "audio_format_unsupported", "audio_invalid"}
    assert transport.requests == []


def test_the_wav_header_is_the_authority_for_the_length(monkeypatch, rows):
    transport = Transport(GOOD)
    monkeypatch.setattr(httpx, "post", transport)
    monkeypatch.setenv("EUROGAS_NEXUS_AI_SPEECH_MAX_SECONDS", "10")
    long = wav(20.0)
    assert _say(long, seconds=3.0).reason == "audio_too_long"  # the browser's figure is ignored
    assert _say(wav(8.0), seconds=99.0).outcome == "answered"
    assert transport.requests and len(transport.requests) == 1


def test_the_dialect_cap_of_120_seconds_applies_above_the_installation_cap(monkeypatch, rows):
    from eurogas_nexus.application.ai_call import _Slot, _slots_accepting

    slot = _Slot("speech", "X", "deepseek-asr", "k", lambda **_: None, dialect="deepseek_asr")
    assert _slots_accepting([slot], "audio/wav", wav(1.0), 121.5)[1] == "audio_too_long"
    assert _slots_accepting([slot], "audio/wav", wav(1.0), 119.0)[1] is None
