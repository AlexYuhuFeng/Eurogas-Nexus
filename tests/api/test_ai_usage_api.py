"""``GET /api/settings/ai/usage``: AI calls by use, provider and day, summed on the server."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import eurogas_nexus.db.models  # noqa: F401  (registers every table)
from eurogas_nexus.core.config import get_settings
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import AiCallRecord


@pytest.fixture
def engine(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{tmp_path / 'usage.sqlite'}"
    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", url)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    get_settings.cache_clear()
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    yield engine
    get_settings.cache_clear()


def _row(n: int, when: datetime, **values) -> AiCallRecord:
    base = {
        "record_id": f"aicall-{n}", "created_at_utc": when, "feature": "news_note",
        "outcome": "answered", "reason": "", "provider": "DEEPSEEK",
        "model": "deepseek-v4-flash", "cache": "miss", "fallback": False, "attempts": 1,
        "input_tokens": 1000, "output_tokens": 100, "cost": Decimal("0.000380"),
        "cost_currency": "USD", "latency_ms": 900, "principal_id": "trader-1",
        "correlation_id": None, "prompt_version": "news-note-2026.11.25",
    }
    base.update(values)
    return AiCallRecord(**base)


def _client(engine, role: str) -> TestClient:
    from eurogas_nexus.api.app import create_app
    from eurogas_nexus.db.repositories.identity import (
        create_identity_api_key,
        create_identity_principal,
    )

    with Session(engine) as session:
        principal = create_identity_principal(
            session, name=role.lower(), display_name=role, role=role, data_scopes=["*"]
        )
        _, bearer = create_identity_api_key(session, principal.principal_id, scopes=["*"])
        session.commit()
    return TestClient(
        create_app(),
        headers={"X-Eurogas-Api-Key": "test-public-api-token", "X-Eurogas-Identity": bearer},
    )


def test_usage_is_summed_by_use_provider_and_day(engine):
    now = datetime.now(UTC)
    with Session(engine) as session:
        session.add_all([
            _row(1, now),
            _row(2, now, cache="hit", input_tokens=None, output_tokens=None,
                 cost=Decimal(0), cost_currency=None, latency_ms=3),
            _row(3, now, provider="FALLBACKCO", model="fallback-model-id", fallback=True,
                 cost=None, cost_currency=None),
            _row(4, now, outcome="refused", reason="licence:EEX", input_tokens=None,
                 output_tokens=None, cost=None, cost_currency=None, attempts=0),
            _row(5, now - timedelta(days=1), feature="answer"),
            _row(6, now - timedelta(days=200), feature="answer"),
        ])
        session.commit()
    response = _client(engine, "ADMIN").get("/api/settings/ai/usage?days=7")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    rows = {(row["day"], row["feature"], row["provider"]): row for row in data["rows"]}
    today = now.date().isoformat()
    news = rows[(today, "news_note", "DEEPSEEK")]
    assert news["calls"] == 3 and news["cache_hits"] == 1
    assert news["outcomes"]["answered"] == 2 and news["outcomes"]["refused"] == 1
    assert news["cost"] == {"USD": "0.000380"}
    assert news["unpriced_calls"] == 1  # the refused call had no price; the hit cost nothing
    second = rows[(today, "news_note", "FALLBACKCO")]
    assert second["fallbacks"] == 1 and second["cost"] == {} and second["unpriced_calls"] == 1
    assert data["total"]["calls"] == 5  # the 200-day-old call is outside the window
    assert data["total"]["cost"] == {"USD": "0.000760"}


def test_only_administrators_read_usage(engine):
    response = _client(engine, "ANALYST").get("/api/settings/ai/usage")
    assert response.status_code == 403
