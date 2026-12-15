"""``POST /api/analysis/transcribe``: dictation into the answer bar, through the HTTP surface.

The provider is a fake behind the one call path; no request leaves. 语音听写接口（离线）。
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import eurogas_nexus.db.models  # noqa: F401  (registers every table)
from eurogas_nexus.application import ai_call, ai_controls
from eurogas_nexus.core.config import get_settings
from eurogas_nexus.db.base import Base
from eurogas_nexus.llm import providers
from eurogas_nexus.llm.transcription import TranscriptionCallResult

CLIP = b"\x1aE\xdf\xa3" + b"\x00" * 2000
HEARD = "NBP 一月 bid offer"


@pytest.fixture
def store(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{tmp_path / 'dictation.sqlite'}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    for name in ("DATABASE_URL", "EUROGAS_NEXUS_DB_DSN", "EUROGAS_NEXUS_AI_FEATURE_SETTINGS",
                 "EUROGAS_NEXUS_AI_PROVIDER_ORDER", "EUROGAS_NEXUS_LLM_TRANSCRIPTION_MODEL",
                 "EUROGAS_NEXUS_LLM_SPEECH_API_KEY", "EUROGAS_NEXUS_AI_SPEECH_MAX_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_EXTERNAL_PROVIDER_ENABLED", "true")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_BASE_URL", "https://model.example/v1")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_BASE_URL", "http://10.0.0.20:8000/v1")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_MODEL", "speech-model-id")
    monkeypatch.setenv("EUROGAS_NEXUS_LLM_SPEECH_PROVIDER_NAME", "LOCALSPEECH")
    monkeypatch.setenv("EUROGAS_NEXUS_AI_PROVIDER_DATA", "primary=*;speech=public,book")
    monkeypatch.setattr(ai_call, "_sleep", lambda _seconds: None)
    get_settings.cache_clear()
    ai_call.CIRCUIT.reset()
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    yield engine
    ai_call.CIRCUIT.reset()
    get_settings.cache_clear()


@pytest.fixture
def heard(monkeypatch):
    """The speech endpoint, faked behind the one call path; records what reached it."""

    requests: list[dict] = []

    def fake(name):
        def call(**kwargs):
            requests.append({"endpoint": name, **kwargs})
            return TranscriptionCallResult(status="success", content=HEARD, seconds=3.5)

        return call

    monkeypatch.setattr(providers, "transcription_call", fake)
    return requests


def _switch_on(monkeypatch):
    """As an administrator's switch would (that write is four-eyed and tested elsewhere)."""

    monkeypatch.setattr(ai_controls, "ai_use_enabled", lambda use, session=None: True)


def _client() -> TestClient:
    from eurogas_nexus.api.app import create_app

    return TestClient(create_app())


def _post(client, body=CLIP, content_type="audio/webm;codecs=opus", **params):
    return client.post("/api/analysis/transcribe", content=body, params=params,
                       headers={"Content-Type": content_type})


def test_a_clip_comes_back_as_text_with_provider_and_seconds(store, heard, monkeypatch, caplog):
    _switch_on(monkeypatch)
    caplog.set_level(logging.DEBUG)
    response = _post(_client(), seconds=3.4)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data == {"outcome": "answered", "reason": "", "text": HEARD, "language": None,
                    "provider": "LOCALSPEECH", "model": "speech-model-id", "seconds": 3.5}
    (request,) = heard
    assert request["endpoint"] == "speech" and request["audio"] == CLIP
    assert request["content_type"] == "audio/webm" and request["language"] is None
    # Nothing of the clip or the text in the logs; one call record with the audio figures.
    logged = " ".join(record.getMessage() for record in caplog.records)
    assert HEARD not in logged and "一月" not in logged
    from eurogas_nexus.db.models import AiCallRecord

    with Session(store) as session:
        (row,) = session.query(AiCallRecord).all()
        assert (row.feature, row.outcome, row.provider) == ("voice_dictation", "answered",
                                                            "LOCALSPEECH")
        assert float(row.audio_seconds) == 3.5 and row.audio_bytes == len(CLIP)
        assert row.input_tokens is None


def test_the_use_is_off_by_default_and_nothing_is_sent(store, heard):
    response = _post(_client())
    assert response.status_code == 200, response.text
    assert response.json()["data"]["outcome"] == "skipped"
    assert response.json()["data"]["reason"] == "switched_off"
    assert heard == []


@pytest.mark.parametrize(
    ("kwargs", "status", "code"),
    [
        ({"content_type": "video/mp4"}, 415, "audio_type_unsupported"),
        ({"content_type": "application/json"}, 415, "audio_type_unsupported"),
        ({"body": b""}, 422, "audio_required"),
        ({"body": b"\x00" * (ai_call.MAX_AUDIO_BYTES + 1)}, 413, "audio_too_large"),
        ({"seconds": 45}, 422, "audio_too_long"),
        ({"language": "chinese"}, 422, None),
    ],
)
def test_clips_outside_the_limits_are_refused(store, heard, monkeypatch, kwargs, status, code):
    _switch_on(monkeypatch)
    response = _post(_client(), **kwargs)
    assert response.status_code == status, response.text
    if code:
        assert code in response.text
    assert heard == []


def test_a_caller_without_ai_authority_is_not_heard(store, heard, monkeypatch):
    from eurogas_nexus.api.routes.public import explain

    _switch_on(monkeypatch)
    monkeypatch.setattr(explain, "ai_authority_denial", lambda _principal: "analysis.query")
    response = _post(_client())
    assert response.json()["data"]["outcome"] == "skipped"
    assert response.json()["data"]["reason"] == "role"
    assert heard == []


def test_me_says_whether_dictation_can_be_used_and_who_hears_it(store, monkeypatch):
    from eurogas_nexus.api.routes.public.auth import _ai_state
    from eurogas_nexus.security.identity import legacy_public_token_principal

    state = _ai_state(legacy_public_token_principal())["dictation"]
    assert (state["available"], state["reason"]) == (False, "switched_off")
    _switch_on(monkeypatch)
    state = _ai_state(legacy_public_token_principal())["dictation"]
    assert state == {"available": True, "reason": "on", "provider": "LOCALSPEECH",
                     "max_seconds": 30.0}
    monkeypatch.delenv("EUROGAS_NEXUS_LLM_SPEECH_BASE_URL")
    state = _ai_state(legacy_public_token_principal())["dictation"]
    assert (state["available"], state["reason"]) == (False, "not_configured")


def test_the_usage_table_counts_seconds_where_tokens_would_be(store, heard, monkeypatch):
    from eurogas_nexus.application.ai_usage import usage_summary

    _switch_on(monkeypatch)
    client = _client()
    for _ in range(2):
        assert _post(client).status_code == 200
    with Session(store) as session:
        summary = usage_summary(session, days=1, now=datetime.now(UTC))
    (row,) = [row for row in summary["rows"] if row["feature"] == "voice_dictation"]
    assert row["calls"] == 2 and row["audio_seconds"] == "7.0"
    assert row["input_tokens"] == 0 and summary["total"]["audio_seconds"] == "7.0"


def test_the_route_is_declared_and_rate_limited_as_the_ask():
    from eurogas_nexus.security.public_surface import REVIEWED_PUBLIC_PATHS
    from eurogas_nexus.security.rate_limit import HEAVY_PREFIXES

    assert "/api/analysis/transcribe" in REVIEWED_PUBLIC_PATHS
    assert "/api/analysis/transcribe".startswith(HEAVY_PREFIXES)
