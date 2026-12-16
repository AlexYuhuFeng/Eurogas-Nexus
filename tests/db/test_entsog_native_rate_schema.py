"""Real SQLite and optional PostgreSQL checks for ENTSOG native-rate evidence."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models.observation import (
    CapacityObservationRecord,
    FlowObservationRecord,
)

ROOT = Path(__file__).resolve().parents[2]
OBSERVED = datetime(2026, 10, 29, 12, 0, tzinfo=UTC)
NATIVE_VERSION = "entsog-native-units-v1"
NATIVE_PAYLOAD = {
    "value": "1000000",
    "unit": "kWh/d",
    "rate": "0.000024",
    "quantity_kind": "energy",
    "basis": "day",
    "normalizer_version": NATIVE_VERSION,
}

_POSTGRES_DSN_ENV = (
    "EUROGAS_NEXUS_TEST_POSTGRES_URL",
    "EUROGAS_NEXUS_TEST_DATABASE_URL",
    "EUROGAS_NEXUS_POSTGRES_URL",
    "TEST_POSTGRES_URL",
    "TEST_DATABASE_URL",
    "POSTGRES_URL",
    "DATABASE_URL",
    "EUROGAS_NEXUS_DB_DSN",
)


def _configured_postgres_url() -> URL | None:
    for name in _POSTGRES_DSN_ENV:
        raw = os.environ.get(name)
        if not raw:
            continue
        try:
            url = make_url(raw)
        except ValueError:
            continue
        if url.get_backend_name() == "postgresql":
            return url
    return None


POSTGRES_URL = _configured_postgres_url()


def _flow_values(key: str = "one", **overrides):
    values = {
        "observation_id": f"flow-{key}",
        "point_id": "DE-TSO-0001",
        "point_name": "Example entry point",
        "direction": "entry",
        "kind": "actual",
        "flow_mcm_d": 12.5,
        "original_value": 12.5,
        "original_unit": "mcm/d",
        "period_start_utc": datetime(2026, 10, 28, 4, 0, tzinfo=UTC),
        "period_end_utc": datetime(2026, 10, 29, 4, 0, tzinfo=UTC),
        "observed_at_utc": OBSERVED,
        "source_system": "entsog",
        "source_reference": f"flow-{key}",
        "source_record_id": f"flow-{key}",
        "freshness": "confirmed",
        "research_only": True,
        "metadata_json": {"provider": "entsog"},
    }
    values.update(overrides)
    return values


def _capacity_values(key: str = "one", **overrides):
    values = {
        "observation_id": f"capacity-{key}",
        "point_id": "DE-TSO-0001",
        "point_name": "Example entry point",
        "direction": "entry",
        "capacity_type": "technical",
        "capacity_mcm_d": 25.0,
        "original_value": 25.0,
        "original_unit": "mcm/d",
        "period_start_utc": datetime(2026, 10, 28, 4, 0, tzinfo=UTC),
        "period_end_utc": datetime(2026, 10, 29, 4, 0, tzinfo=UTC),
        "observed_at_utc": OBSERVED,
        "source_system": "entsog",
        "source_reference": f"capacity-{key}",
        "source_record_id": f"capacity-{key}",
        "freshness": "confirmed",
        "research_only": True,
        "metadata_json": {"provider": "entsog"},
    }
    values.update(overrides)
    return values


@pytest.fixture
def engine() -> Iterator[sa.Engine]:
    active = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(
        active,
        tables=[
            FlowObservationRecord.__table__,
            CapacityObservationRecord.__table__,
        ],
    )
    try:
        yield active
    finally:
        active.dispose()


@pytest.fixture
def session(engine: sa.Engine) -> Iterator[Session]:
    with Session(engine) as active:
        yield active


def _reject(session: Session, model, key: str, **overrides) -> None:
    if model is FlowObservationRecord:
        values = _flow_values(key, **overrides)
    else:
        values = _capacity_values(key, **overrides)
    session.add(model(**values))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_legacy_and_native_rows_are_accepted_with_exact_payload(session: Session):
    legacy_flow = FlowObservationRecord(**_flow_values("legacy-flow"))
    legacy_capacity = CapacityObservationRecord(**_capacity_values("legacy-capacity"))
    native_flow = FlowObservationRecord(
        **_flow_values(
            "native-flow",
            flow_mcm_d=None,
            normalizer_version=NATIVE_VERSION,
            native_rate_json=NATIVE_PAYLOAD,
        )
    )
    native_capacity = CapacityObservationRecord(
        **_capacity_values(
            "native-capacity",
            capacity_mcm_d=None,
            normalizer_version=NATIVE_VERSION,
            native_rate_json=NATIVE_PAYLOAD,
        )
    )
    session.add_all([legacy_flow, legacy_capacity, native_flow, native_capacity])
    session.commit()

    for row in (legacy_flow, legacy_capacity):
        session.refresh(row)
        assert row.normalizer_version is None
        assert row.native_rate_json is None
    for row in (native_flow, native_capacity):
        session.refresh(row)
        assert row.normalizer_version == NATIVE_VERSION
        assert row.native_rate_json == NATIVE_PAYLOAD


@pytest.mark.parametrize("model", [FlowObservationRecord, CapacityObservationRecord])
def test_partial_and_unknown_native_versions_are_rejected(session: Session, model):
    volume_override = (
        {"flow_mcm_d": None}
        if model is FlowObservationRecord
        else {"capacity_mcm_d": None}
    )
    _reject(session, model, "null-volume", **volume_override)
    _reject(session, model, "payload-only", native_rate_json=NATIVE_PAYLOAD)
    _reject(
        session,
        model,
        "version-only",
        normalizer_version=NATIVE_VERSION,
    )
    _reject(
        session,
        model,
        "unknown",
        normalizer_version="entsog-native-units-v2",
        native_rate_json=NATIVE_PAYLOAD,
    )
    _reject(
        session,
        model,
        "unknown-null",
        **(
            {"flow_mcm_d": None}
            if model is FlowObservationRecord
            else {"capacity_mcm_d": None}
        ),
        normalizer_version="entsog-native-units-v2",
        native_rate_json=NATIVE_PAYLOAD,
    )
