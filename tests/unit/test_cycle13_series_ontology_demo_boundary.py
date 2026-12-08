"""Cycle 13 (Wave 4): typed /api/series/query, SDK .series, Kpler & GRM ontology fixes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from eurogas_nexus_sdk.client import NexusClient
from fastapi.testclient import TestClient

from eurogas_nexus.domain.connectors.builtin.kpler import MANIFEST as KPLER_MANIFEST
from eurogas_nexus.domain.ontology.grm_turtle import render_grm_ttl
from eurogas_nexus.domain.research.nowcast import (
    EuropeanGasNowcastInput,
    compute_european_gas_nowcast,
)

ROOT = Path(__file__).resolve().parents[2]


def test_grm_ontology_decision_support_output_not_commodity() -> None:
    """DecisionSupportOutput must be a subclass of owl:Thing, never saref:Commodity."""
    ttl_generated = render_grm_ttl()
    ttl_doc = (ROOT / "docs/ontology/eurogas-nexus-grm.ttl").read_text(encoding="utf-8")
    assert ":DecisionSupportOutput a owl:Class ;\n    rdfs:subClassOf owl:Thing ." in ttl_generated
    block = ttl_doc[
        ttl_doc.index(":DecisionSupportOutput") : ttl_doc.index(":hasHumanReviewRequirement")
    ]
    assert "rdfs:subClassOf owl:Thing ;" in block
    assert "saref:Commodity" not in block


def test_kpler_connector_categorized_as_infrastructure_lng() -> None:
    """Kpler is an LNG cargo/flow infrastructure provider, not an exchange price feed."""
    manifest = KPLER_MANIFEST
    assert manifest.category == "infrastructure"
    assert "cargo-tracking" in manifest.datasets
    assert "lng-flows" in manifest.datasets


def test_european_gas_nowcast_native_mwh_d() -> None:
    """European gas nowcast computes MWh/d and GWh/d natively."""
    out = compute_european_gas_nowcast(
        EuropeanGasNowcastInput(
            market="TTF",
            period_start_utc="2026-12-09T06:00:00Z",
            period_end_utc="2026-12-10T06:00:00Z",
            base_demand_mwh_d=1_200_000.0,
            hdd=8.0,
            cdd=0.0,
            hdd_sensitivity_mwh_per_deg=100_000.0,
        )
    )
    assert out.unit == "MWh/d"
    assert out.adjusted_demand_mwh_d == 2_000_000.0
    assert out.adjusted_demand_gwh_d == 2000.0
    assert out.missing_inputs == []


def test_series_query_typed_openapi_and_bitemporal_cutoff(monkeypatch, tmp_path) -> None:
    """POST /api/series/query exposes typed OpenAPI schema and enforces as_of_utc."""
    from apps.api.main import app
    from eurogas_nexus.db.models import Base, MarketObservationRecord
    from eurogas_nexus.db.session import (
        dispose_cached_engines,
        get_engine,
        get_session_factory,
    )

    db_url = f"sqlite:///{tmp_path / 'series_v1.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("EUROGAS_NEXUS_PUBLIC_API_TOKEN", "test-series-token-32-chars-minimum")
    dispose_cached_engines()
    Base.metadata.create_all(bind=get_engine())

    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=4)
    with get_session_factory()() as session:
        session.add_all(
            [
                MarketObservationRecord(
                    observation_id="obs-early",
                    market_venue="TTF",
                    product="TTF_FM",
                    price=34.5,
                    currency="EUR",
                    unit="EUR/MWh",
                    source_system="DEMO_Sim",
                    source_reference="test",
                    freshness="intraday",
                    quality_score=1.0,
                    research_only=True,
                    period_start_utc=t0.replace(tzinfo=None),
                    period_end_utc=(t0 + timedelta(days=1)).replace(tzinfo=None),
                    observed_at_utc=t0.replace(tzinfo=None),
                    metadata_json={"hub": "TTF"},
                ),
                MarketObservationRecord(
                    observation_id="obs-late",
                    market_venue="TTF",
                    product="TTF_FM",
                    price=36.0,
                    currency="EUR",
                    unit="EUR/MWh",
                    source_system="DEMO_Sim",
                    source_reference="test",
                    freshness="intraday",
                    quality_score=1.0,
                    research_only=True,
                    period_start_utc=t1.replace(tzinfo=None),
                    period_end_utc=(t1 + timedelta(days=1)).replace(tzinfo=None),
                    observed_at_utc=t1.replace(tzinfo=None),
                    metadata_json={"hub": "TTF"},
                ),
            ]
        )
        session.commit()

    schema = app.openapi()
    post_spec = schema["paths"]["/api/series/query"]["post"]
    ref = post_spec["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    assert ref.endswith("/SeriesQueryResponse")

    client = TestClient(app)
    headers = {"X-API-Key": "test-series-token-32-chars-minimum"}

    resp = client.post(
        "/api/series/query",
        headers=headers,
        json={
            "dataset": "market",
            "entity": "TTF_FM",
            "as_of_utc": (t0 + timedelta(hours=1)).isoformat(),
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["data"]["count"] == 1
    assert body["data"]["points"][0]["observation_id"] == "obs-early"
    assert body["data"]["points"][0]["value"] == 34.5

    bad = client.post("/api/series/query", headers=headers, json={"dataset": "invalid_ds"})
    assert bad.status_code == 422

    def _handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/series/query"
        return httpx.Response(200, json=body)

    with NexusClient(
        "http://test.local",
        api_token="test-token",
        transport=httpx.MockTransport(_handler),
    ) as sdk:
        res = sdk.series.query(dataset="market", entity="TTF_FM", limit=10)
        assert res.data["count"] == 1
        assert res.data["points"][0]["observation_id"] == "obs-early"
