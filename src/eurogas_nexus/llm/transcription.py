"""Governed speech-to-text adapter: the OpenAI-compatible audio transcription API.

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

from eurogas_nexus.llm.deepseek import _POOL, _blocked
from eurogas_nexus.llm.provider import (
    SPEECH,
    LlmEndpointError,
    call_timeout_seconds,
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
    base_type = content_type.partition(";")[0].strip().lower()
    deadline = timeout_seconds if timeout_seconds is not None else call_timeout_seconds("speech")
    fields = transcription_form(model=(model or "").strip()[:128] or target.model,
                                language=language)
    headers = {"Authorization": f"Bearer {api_key}"} if (api_key or "").strip() else {}

    def post() -> httpx.Response:
        return httpx.post(
            f"{target.base_url}/audio/transcriptions",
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
        return read_reply(response.headers.get("content-type", ""), response.text)
    except httpx.HTTPStatusError as exc:
        return TranscriptionCallResult(status="provider_http_error",
                                       error_code=f"http_{exc.response.status_code}")
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        return TranscriptionCallResult(status="provider_call_failed",
                                       error_code=exc.__class__.__name__)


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
    "read_reply",
    "transcription_form",
]
