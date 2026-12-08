"""Regression tests for Cycle 6: single-header API keys, last_login_at, dataset download & SDK."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from eurogas_nexus_sdk import NexusClient, ResponseMeta, SdkResult
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.application.enterprise_auth import create_principal_session
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.repositories.identity import (
    create_identity_api_key,
    create_identity_principal,
)
from eurogas_nexus.db.session import dispose_cached_engines
from eurogas_nexus.domain.research.datasets import (
    DatasetEvidenceRecord,
    DatasetSpec,
    _as_of_candidates,
    _RecordIndex,
)
from eurogas_nexus.domain.research.temporal import (
    DatasetMode,
    ObservationKind,
    TemporalIntegrityState,
)


def test_create_principal_session_records_last_login_at_utc() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    now = datetime(2026, 12, 8, 2, 0, tzinfo=UTC)
    with Session(engine) as session:
        principal = create_identity_principal(
            session,
            name="desk.trader",
            display_name="Desk Trader",
            role="ANALYST",
            principal_type="USER",
            data_scopes=["BOOKS:*"],
        )
        assert principal.last_login_at_utc is None
        create_principal_session(session, principal=principal, now_utc=now)
        session.commit()
        assert principal.last_login_at_utc is not None
        assert principal.last_login_at_utc.replace(tzinfo=UTC) == now


def test_single_header_nexus_bearer_authenticates_in_release_profile(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("EUROGAS_NEXUS_SECRET_KEY", "test-secret-key-for-single-header-auth-check")
    db_path = tmp_path / "single_header.sqlite"
    db_url = f"sqlite+pysqlite:///{db_path.as_posix()}"
    engine = create_engine(db_url)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        principal = create_identity_principal(
            session,
            name="quant.api",
            display_name="Quant API",
            role="ANALYST",
            principal_type="SERVICE",
            data_scopes=["BOOKS:*"],
        )
        _, bearer = create_identity_api_key(
            session,
            principal_id=principal.principal_id,
            display_name="quant-key",
        )
        session.commit()
    engine.dispose()

    from eurogas_nexus.core.config import get_settings

    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", db_url)
    monkeypatch.setenv("EUROGAS_NEXUS_API_PROFILE", "release")
    monkeypatch.setenv("EUROGAS_NEXUS_ENV", "release")
    monkeypatch.setenv("EUROGAS_NEXUS_PUBLIC_API_TOKEN", "separate-static-deployment-token-123456")
    monkeypatch.setenv("EUROGAS_NEXUS_LOCAL_ACCOUNTS", "on")
    get_settings.cache_clear()
    dispose_cached_engines()
    try:
        with TestClient(create_app()) as client:
            # Valid personal/service nexus_ key in Authorization: Bearer alone succeeds
            ok_resp = client.get("/api/me", headers={"Authorization": f"Bearer {bearer}"})
            assert ok_resp.status_code == 200, ok_resp.text
            assert ok_resp.json()["data"]["name"] == "quant.api"

            # Invalid nexus_ key in Authorization: Bearer still fails closed (403)
            bad_resp = client.get(
                "/api/me",
                headers={"Authorization": "Bearer nexus_invalidid_invalidsecret"},
            )
            assert bad_resp.status_code == 403
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        dispose_cached_engines()


def test_record_index_matches_unindexed_as_of_candidates() -> None:
    t0 = datetime(2026, 12, 1, 6, 0, tzinfo=UTC)
    records = [
        DatasetEvidenceRecord(
            record_id=f"r-{i}",
            series_id="market.price.TTF.DAY_AHEAD",
            observed_at=t0 + timedelta(hours=i),
            available_at=t0 + timedelta(hours=i),
            value=40.0 + i,
            unit="EUR/MWh",
            source_reference=f"ref-{i}",
            observation_kind=ObservationKind.ACTUAL,
            temporal_integrity=TemporalIntegrityState.TEMPORAL_VERIFIED,
        )
        for i in range(6)
    ]
    # Add a later revision for hour 2
    records.append(
        DatasetEvidenceRecord(
            record_id="r-2-rev",
            series_id="market.price.TTF.DAY_AHEAD",
            observed_at=t0 + timedelta(hours=2),
            available_at=t0 + timedelta(hours=3),
            value=42.75,
            unit="EUR/MWh",
            source_reference="ref-2-rev",
            observation_kind=ObservationKind.ACTUAL,
            temporal_integrity=TemporalIntegrityState.TEMPORAL_VERIFIED,
        )
    )
    spec = DatasetSpec(
        dataset_spec_id="spec-idx-check",
        name="Index equivalence",
        description="Verify O(log N) index matches legacy scan",
        feature_ids=["F1"],
        target_ids=[],
        entity_ids=["TTF"],
        start=t0,
        end=t0 + timedelta(hours=5),
        forecast_origin_frequency="1h",
        point_in_time_policy={
            "policy_id": "pit/v1",
            "cutoff_semantics": "available_at_lt_or_eq_cutoff",
            "allow_forecast_vintages": True,
            "allow_simulated": False,
            "mode": DatasetMode.STRICT.value,
        },
        resampling_policy_id="resampling/v1",
    )
    index = _RecordIndex(records, allow_simulated=False)
    for h in range(6):
        origin = t0 + timedelta(hours=h)
        indexed = _as_of_candidates(records, origin, spec=spec, index=index)
        legacy = _as_of_candidates(records, origin, spec=spec, index=None)
        assert sorted(r.record_id for r in indexed.get("market.price.TTF.DAY_AHEAD", [])) == sorted(
            r.record_id for r in legacy.get("market.price.TTF.DAY_AHEAD", [])
        )


def test_sdk_datasets_stream_and_optional_dataframe_helpers() -> None:
    sse_payload = (
        b"id: 2026-12-08T00:00:00Z|q1\n"
        b"event: quote\n"
        b'data: {"hub": "TTF", "price": 42.5}\n\n'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/research/datasets":
            return httpx.Response(
                200,
                json={"data": [{"dataset_snapshot_id": "snap-1"}], "meta": {}},
            )
        if request.url.path == "/api/research/datasets/snap-1/download":
            assert request.url.params.get("format") == "csv"
            return httpx.Response(
                200,
                content=b"forecast_origin,value\n2026-12-08T00:00:00Z,42.5\n",
                headers={"Content-Type": "text/csv", "X-Content-SHA256": "abc123"},
            )
        if request.url.path == "/api/stream/quotes":
            return httpx.Response(
                200,
                content=sse_payload,
                headers={"Content-Type": "text/event-stream"},
            )
        return httpx.Response(404)

    with NexusClient(
        "http://testserver",
        api_token="nexus_test_secret",
        fallback_to_env=False,
        transport=httpx.MockTransport(handler),
    ) as client:
        ds_list = client.datasets.list()
        assert ds_list.data == [{"dataset_snapshot_id": "snap-1"}]
        raw_csv = client.datasets.download("snap-1", format="csv")
        assert b"42.5" in raw_csv
        events = list(client.stream.quotes(max_events=1))
        assert len(events) == 1
        assert events[0]["id"] == "2026-12-08T00:00:00Z|q1"
        assert events[0]["data"] == {"hub": "TTF", "price": 42.5}

    res = SdkResult(data=[{"hub": "TTF", "price": 42.5}], meta=ResponseMeta())
    assert json.loads(json.dumps(res.to_records())) == [{"hub": "TTF", "price": 42.5}]
    for method in ("to_dataframe", "to_polars", "to_arrow"):
        try:
            getattr(res, method)()
        except ImportError as exc:
            assert "is required" in str(exc)
        else:
            pass
    assert pytest is not None
