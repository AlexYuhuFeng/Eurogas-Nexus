"""Governed speech-to-text adapter: the OpenAI-compatible audio transcription API, and DeepSeek's.

Two dialects, chosen by configuration (``core/llm_endpoint.SPEECH_DIALECTS``), never by the
host name. ``openai`` is described below. ``deepseek_asr``: ``POST <host>/v1/tools/asr``
(``deepseek_asr_url``) with ``Authorization: Bearer`` and ONE multipart field ``file`` (no
model, no language: it is detected; 16-bit PCM WAV or Ogg Opus only, at most 8 MiB and 120 s),
reply ``{"request_id", "text", "duration_ms"}``; 400 (bad format) and 413 are refusals that
are not retried, 408/429/503/504 are transient. Checked against api-docs.deepseek.com
(guides/asr, api/asr) on 2026-12-15.

``POST {base_url}/audio/transcriptions`` as ``multipart/form-data`` with ``file`` (the clip,
with a file name and its content type), ``model``, ``response_format=json`` and, only when the
caller names one, ``language`` (ISO-639-1); without it the model detects the language, which
is what mixed English and Chinese speech needs. The reply is ``{"text": "..."}``, optionally
with ``usage`` (``{"type": "duration", "seconds": n}`` or token counts); a provider that
answers ``text/plain`` is read as the text itself. Checked against the provider's public API
reference on 2026-12-15.

The same rules hold here as in the chat adapter (``llm/deepseek.py``), before any connection
is opened: the installation switch and the administrator's master switch (``_blocked``), a key
unless the endpoint is on the firm's own network, the endpoint's HTTPS/private-host rule
(``core/llm_endpoint``), and one hard time limit for the whole call. Only
``application/ai_call.transcribe_speech`` calls this (``tests/contract/test_ai_one_call_path``).
The audio and the text are never logged here.
"""

from __future__ import annotations

from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Any

import httpx

from eurogas_nexus.core.llm_endpoint import DEEPSEEK_ASR
from eurogas_nexus.llm.deepseek import _POOL, _blocked
from eurogas_nexus.llm.provider import (
    SPEECH,
    LlmEndpointError,
    call_timeout_seconds,
    deepseek_asr_url,
    transcription_dialect,
    transcription_endpoint,
)

#: The file name sent with each content type (the API reads the format from it).
FILE_NAMES = {
    "audio/webm": "speech.webm",
    "audio/ogg": "speech.ogg",
    "audio/mp4": "speech.m4a",
    "audio/mpeg": "speech.mp3",
    "audio/wav": "speech.wav",
}


@dataclass(frozen=True)
class TranscriptionCallResult:
    """What one transcription call came to; never holds the credential."""

    status: str
    #: The text heard (may be empty: silence).
    content: str | None = None
    error_code: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    #: Seconds of audio the provider says it transcribed (``usage.seconds``), if it said.
    seconds: float | None = None
    #: The language the provider says it heard, if it said.
    language: str | None = None


def transcription_form(*, model: str, language: str | None = None) -> dict[str, str]:
    """The form fields sent beside the file (no language: the model detects it)."""

    fields = {"model": model, "response_format": "json"}
    if language:
        fields["language"] = language
    return fields


def invoke_transcription(
    *,
    api_key: str | None,
    audio: bytes,
    content_type: str,
    endpoint: str = SPEECH,
    model: str | None = None,
    language: str | None = None,
    timeout_seconds: float | None = None,
) -> TranscriptionCallResult:
    """Send one clip to the transcription endpoint of ``endpoint`` within a hard deadline.

    ``model`` is the installation's per-use choice (never a request's); by default the
    endpoint's configured speech model.
    """

    blocked = _blocked(api_key, slot=endpoint)
    if blocked is not None:
        return TranscriptionCallResult(status=blocked.status, error_code=blocked.error_code)
    try:
        target = transcription_endpoint(slot=endpoint)
    except LlmEndpointError:
        return TranscriptionCallResult(status="provider_misconfigured",
                                       error_code="llm_endpoint_invalid")
    try:
        dialect = transcription_dialect(slot=endpoint)
    except LlmEndpointError:
        return TranscriptionCallResult(status="provider_misconfigured",
                                       error_code="llm_endpoint_invalid")
    asr = dialect.name == DEEPSEEK_ASR
    base_type = content_type.partition(";")[0].strip().lower()
    deadline = timeout_seconds if timeout_seconds is not None else call_timeout_seconds("speech")
    fields = {} if asr else transcription_form(
        model=(model or "").strip()[:128] or target.model, language=language)
    url = deepseek_asr_url(target.base_url) if asr else f"{target.base_url}/audio/transcriptions"
    headers = {"Authorization": f"Bearer {api_key}"} if (api_key or "").strip() else {}

    def post() -> httpx.Response:
        return httpx.post(
            url,
            headers=headers,
            data=fields,
            files={"file": (FILE_NAMES.get(base_type, "speech.webm"), audio, base_type)},
            timeout=deadline,
        )

    future = _POOL.submit(post)
    try:
        response = future.result(timeout=deadline)
    except FutureTimeout:
        future.cancel()
        return TranscriptionCallResult(status="timeout", error_code="ai_deadline_exceeded")
    except httpx.TimeoutException:
        return TranscriptionCallResult(status="timeout", error_code="ai_deadline_exceeded")
    except httpx.HTTPError as exc:
        return TranscriptionCallResult(status="provider_call_failed",
                                       error_code=exc.__class__.__name__)
    try:
        response.raise_for_status()
        if asr:
            return read_asr_reply(response.text)
        return read_reply(response.headers.get("content-type", ""), response.text)
    except httpx.HTTPStatusError as exc:
        code = exc.response.status_code
        if asr and code in ASR_REFUSALS:
            # A clip the recogniser cannot read or is too large for: the same everywhere, so
            # it is not retried (``ai_call.transient``) and says why.
            return TranscriptionCallResult(status="provider_http_error",
                                           error_code=ASR_REFUSALS[code])
        return TranscriptionCallResult(status="provider_http_error", error_code=f"http_{code}")
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        return TranscriptionCallResult(status="provider_call_failed",
                                       error_code=exc.__class__.__name__)


#: DeepSeek's non-retryable answers, as the reason recorded (anything else keeps ``http_<n>``;
#: 408, 429, 503 and 504 are transient by number).
ASR_REFUSALS = {400: "asr_bad_audio", 413: "asr_too_large"}


def read_asr_reply(body: str) -> TranscriptionCallResult:
    """``{"text", "duration_ms"}`` of DeepSeek's recogniser; ``duration_ms`` becomes seconds.

    Raises:
        ValueError, KeyError, TypeError: a reply without a text.
    """

    import json

    payload: Any = json.loads(body)
    text = payload["text"]
    if not isinstance(text, str):
        raise TypeError("text")
    millis = payload.get("duration_ms")
    ok = isinstance(millis, int | float) and not isinstance(millis, bool) and millis >= 0
    return TranscriptionCallResult(status="success", content=text.strip(),
                                   seconds=millis / 1000.0 if ok else None)


def read_reply(content_type: str, body: str) -> TranscriptionCallResult:
    """The text of a reply: ``{"text": ...}`` (JSON) or the body itself (``text/plain``).

    Raises:
        ValueError, KeyError, TypeError: a JSON reply without a text.
    """

    import json

    stripped = body.strip()
    if "json" not in content_type.lower() and not stripped.startswith("{"):
        return TranscriptionCallResult(status="success", content=stripped)
    payload: Any = json.loads(stripped)
    text = payload["text"]
    if not isinstance(text, str):
        raise TypeError("text")
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    seconds = usage.get("seconds")
    language = payload.get("language")
    return TranscriptionCallResult(
        status="success",
        content=text.strip(),
        input_tokens=_count(usage.get("input_tokens")),
        output_tokens=_count(usage.get("output_tokens")),
        seconds=float(seconds) if isinstance(seconds, int | float) and seconds >= 0 else None,
        language=language[:16] if isinstance(language, str) and language else None,
    )


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


__all__ = [
    "FILE_NAMES",
    "TranscriptionCallResult",
    "invoke_transcription",
    "ASR_REFUSALS",
    "read_asr_reply",
    "read_reply",
    "transcription_form",
]
