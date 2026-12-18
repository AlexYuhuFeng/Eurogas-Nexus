"""Cycle 8 regression tests: batched ENTSO-E power upserts, SoD MANAGEMENT blocking,
ontology GasYearRef CEST & historical supersession, and external forecast ingestion contract.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from eurogas_nexus.api.app import create_app
from eurogas_nexus.core.config import get_settings
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import ObservationRevisionRecord, PowerObservationRecord
from eurogas_nexus.db.repositories.power import upsert_power_observations
from eurogas_nexus.db.session import dispose_cached_engines
from eurogas_nexus.domain.connectors.executable import (
    ExecutableConnector,
    ExternalForecastBatch,
    ExternalForecastPoint,
    PortfolioSyncAdapter,
)
from eurogas_nexus.domain.ontology.semantic_kernel import GasYearRef, applicable_instrument
from eurogas_nexus.ingestion.entsoe_transparency import PowerObservation
from eurogas_nexus.security.segregation import risk_function_refusal


def _power_obs(idx: int, *, value: float = 11_000.0) -> PowerObservation:
    start = datetime(2026, 12, 1, 0, 0, tzinfo=UTC) + timedelta(hours=idx)
    end = start + timedelta(hours=1)
    return PowerObservation(
        zone="NL",
        metric="load_actual",
        process_type="A16",
        period_start_utc=start,
        period_end_utc=end,
        value=value,
        unit="MW",
        source_reference="entsoe:A65:NL:batch",
        published_at_utc=end + timedelta(hours=1),
    )


def test_upsert_power_observations_batches_prefetch_into_single_select() -> None:
    engine = create_engine("sqlite://")
    PowerObservationRecord.__table__.create(engine)
    ObservationRevisionRecord.__table__.create(engine)

    batch = [_power_obs(i) for i in range(80)]
    t1 = datetime(2026, 12, 10, 2, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 10, 3, 0, tzinfo=UTC)

    with Session(engine) as session:
        first = upsert_power_observations(session, batch, now=t1)
        session.commit()
        assert first == {"inserted": 80, "updated": 0, "unchanged": 0, "revised": 0}

        selects = 0

        @event.listens_for(engine, "before_cursor_execute")
        def _count(_conn, _cursor, statement, _params, _ctx, _many):
            nonlocal selects
            if statement.lstrip().upper().startswith("SELECT"):
                selects += 1

        try:
            second = upsert_power_observations(session, batch, now=t2)
            session.commit()
        finally:
            event.remove(engine, "before_cursor_execute", _count)

        assert second == {"inserted": 0, "updated": 0, "unchanged": 80, "revised": 0}
        assert selects == 1

        revised = list(batch)
        revised[5] = _power_obs(5, value=11_420.5)
        third = upsert_power_observations(session, revised, now=t2)
        session.commit()
        assert third == {"inserted": 0, "updated": 1, "unchanged": 79, "revised": 1}
        assert session.query(ObservationRevisionRecord).count() == 1


def test_segregation_blocks_management_from_mutating_risk_limits() -> None:
    manager = SimpleNamespace(
        role="REVIEWER",
        roles=("REVIEWER", "RESEARCHER"),
        job_functions=("MANAGEMENT", "REVIEWER_MANAGEMENT"),
    )
    refusal = risk_function_refusal(manager, what="Credit lines")
    assert refusal is not None
    assert refusal["code"] == "segregation_of_duties"

    risk_officer = SimpleNamespace(
        role="REVIEWER",
        roles=("REVIEWER",),
        job_functions=("RISK_MANAGER",),
    )
    assert risk_function_refusal(risk_officer, what="Credit lines") is None


def test_gas_year_cest_boundary_and_historical_regulation_lookup() -> None:
    # 03:59 UTC on Oct 1 (05:59 CEST) belongs to the prior gas year; 04:00 UTC starts the new one.
    before = GasYearRef.containing(datetime(2026, 10, 1, 3, 59, tzinfo=UTC))
    at_start = GasYearRef.containing(datetime(2026, 10, 1, 4, 0, tzinfo=UTC))
    assert before.year == 2025
    assert at_start.year == 2026
    assert at_start.start_utc == datetime(2026, 10, 1, 4, 0, tzinfo=UTC)

    hist = applicable_instrument("REG-2009-715", date(2020, 6, 1))
    assert hist is not None and hist.instrument_id == "REG-2009-715"
    current = applicable_instrument("REG-2009-715", date(2025, 6, 1))
    assert current is not None and current.instrument_id == "REG-2024-1789"


def test_external_forecast_publish_and_list_roundtrip(tmp_path, monkeypatch) -> None:
    db_url = f"sqlite+pysqlite:///{(tmp_path / 'ext_fc.sqlite').as_posix()}"
    engine = create_engine(db_url)
    Base.metadata.create_all(engine)
    engine.dispose()

    monkeypatch.setenv("RUNTIME_STORE_DATABASE_URL", db_url)
    monkeypatch.setenv("EUROGAS_NEXUS_API_PROFILE", "development")
    monkeypatch.setenv("EUROGAS_NEXUS_ENV", "development")
    monkeypatch.setenv("EUROGAS_NEXUS_DEFERRED_CAPABILITIES", "true")
    get_settings.cache_clear()
    dispose_cached_engines()
    try:
        with TestClient(create_app()) as client:
            payload = {
                "model_provider": "eurogas-data-workbench",
                "model_version": "lgbm-demand-v1.0",
                "dataset_snapshot_id": "snap-2026-12-08",
                "points": [
                    {
                        "series_id": "demand.nwe.gas",
                        "entity_id": "ent:market_area:NWE",
                        "forecast_issued_at": "2026-12-08T06:00:00Z",
                        "forecast_valid_start": "2026-12-09T05:00:00Z",
                        "forecast_valid_end": "2026-12-10T05:00:00Z",
                        "horizon": "D+1",
                        "p10": 410.2,
                        "p50": 438.5,
                        "p90": 469.1,
                        "unit": "GWh/d",
                        "provenance": {"crps": 4.21},
                    }
                ],
            }
            pub1 = client.post("/api/research/forecasts/external", json=payload)
            assert pub1.status_code == 200, pub1.text
            assert pub1.json()["data"]["inserted"] == 1

            # Idempotent update on identical natural key
            payload["points"][0]["p50"] = 440.0
            pub2 = client.post("/api/research/forecasts/external", json=payload)
            assert pub2.status_code == 200, pub2.text
            assert pub2.json()["data"]["updated"] == 1

            listed = client.get(
                "/api/research/forecasts/external",
                params={"model_provider": "eurogas-data-workbench", "series_id": "demand.nwe.gas"},
            )
            assert listed.status_code == 200, listed.text
            rows = listed.json()["data"]
            assert len(rows) == 1
            assert rows[0]["p50"] == pytest.approx(440.0)
            assert rows[0]["p10"] == pytest.approx(410.2)
            assert rows[0]["p90"] == pytest.approx(469.1)
            assert rows[0]["model_version"] == "lgbm-demand-v1.0"
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        dispose_cached_engines()


def test_plugin_protocol_dataclasses_construct_cleanly() -> None:
    pt = ExternalForecastPoint(
        series_id="demand.nwe.gas",
        entity_id="ent:market_area:NWE",
        forecast_issued_at=datetime(2026, 12, 8, 6, 0, tzinfo=UTC),
        forecast_valid_start=datetime(2026, 12, 9, 5, 0, tzinfo=UTC),
        forecast_valid_end=datetime(2026, 12, 10, 5, 0, tzinfo=UTC),
        horizon="D+1",
        p50=438.5,
        unit="GWh/d",
        p10=410.0,
        p90=468.0,
    )
    batch = ExternalForecastBatch(
        model_provider="eurogas-data-workbench",
        model_version="v1",
        points=(pt,),
    )
    assert len(batch.points) == 1
    assert ExecutableConnector is not None
    assert PortfolioSyncAdapter is not None
