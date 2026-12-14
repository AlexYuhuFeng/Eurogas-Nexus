"""The demo seed and its roll-forward on real PostgreSQL.

Two faults stopped the demo starting on its own PostgreSQL store (2026-11-18) and passed the
SQLite unit tests: a ``SELECT DISTINCT`` over a ``json`` column (PostgreSQL has no equality
operator for ``json``) and a demo benchmark fixing written for a day a real source had already
stored (unique on benchmark and day across sources). This module runs the seed, a real
public source's rows, and the roll-forward against PostgreSQL in a disposable schema.

Skipped unless an explicit PostgreSQL URL is configured (``EUROGAS_NEXUS_TEST_POSTGRES_URL`` or
``RUNTIME_STORE_DATABASE_URL``); ``scripts/ci/run_postgres_ci.sh`` runs it in CI.
"""

from __future__ import annotations

import importlib.util
import os
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import func, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

import eurogas_nexus.db.models  # noqa: F401  (registers every table)
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.models import InterestRateObservationRecord, MarketObservationRecord

_POSTGRES_URL = os.environ.get("EUROGAS_NEXUS_TEST_POSTGRES_URL") or os.environ.get(
    "RUNTIME_STORE_DATABASE_URL", ""
)
pytestmark = pytest.mark.skipif(
    not _POSTGRES_URL.startswith("postgresql"),
    reason="Explicit PostgreSQL test URL required; the test uses a disposable schema.",
)

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "demo" / "seed_demo_desk.py"


def _seed_module():
    spec = importlib.util.spec_from_file_location("seed_demo_desk_pg", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@contextmanager
def _session():
    url = make_url(_POSTGRES_URL)
    from eurogas_nexus.db.session import get_engine

    # The runtime's settings: a bounded connect and keepalives, not a socket
    # timeout that would cut every statement off (db/session.py).
    engine = get_engine(url.render_as_string(hide_password=False), statement_timeout=None)
    schema = f"demoseedtest_{uuid4().hex}"
    try:
        with engine.connect() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.commit()
        with engine.connect() as connection:
            connection.execute(text(f'SET search_path TO "{schema}"'))
            Base.metadata.create_all(connection)
            connection.commit()
            with Session(bind=connection) as session:
                yield session
    finally:
        with engine.connect() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            connection.commit()
        engine.dispose()


def test_seed_then_real_rows_then_roll_forward_on_postgresql():
    seed = _seed_module()
    seeded_at = datetime(2026, 11, 2, 9, tzinfo=UTC)
    later = seeded_at + timedelta(days=16)
    with _session() as session:
        seed.seed(session, seeded_at, history_days=20)
        session.commit()

        # A real public fixing for a day the roll-forward will also cover, and a real gas price
        # with its hub in the JSON metadata (the DISTINCT that failed read it).
        fixing_day = (later - timedelta(days=1)).date()
        session.add(
            InterestRateObservationRecord(
                observation_id="boe-sonia-test", benchmark_id="SONIA", currency="GBP",
                value_date=fixing_day, rate_pct=3.9, day_count="ACT/365F",
                source_system="BOE", source_reference="test", ingested_at_utc=later,
            )
        )
        session.add(
            MarketObservationRecord(
                observation_id="real-ttf-test", source_system="TEST_EXCHANGE",
                market_venue="TEST", source_reference="test",
                product="TTF month-ahead", price=31.0, unit="EUR/MWh", currency="EUR",
                observed_at_utc=later - timedelta(days=1),
                period_start_utc=later, period_end_utc=later + timedelta(days=30),
                freshness="daily", quality_score=1.0, research_only=True,
                metadata_json={"hub": "TTF", "tenor": "month-ahead"},
            )
        )
        session.commit()

        assert {row[0] for row in seed._real_price_rows(session)} == {"TTF"}
        counts = seed.roll_forward(session, later)
        session.commit()
        assert counts["rate_rows"] > 0

        sonia = (
            session.query(InterestRateObservationRecord)
            .filter(
                InterestRateObservationRecord.benchmark_id == "SONIA",
                InterestRateObservationRecord.value_date == fixing_day,
            )
            .all()
        )
        assert [row.source_system for row in sonia] == ["BOE"]
        # A second start the same day adds nothing and still succeeds.
        again = seed.roll_forward(session, later)
        session.commit()
        assert again["rate_rows"] == 0
        # The demo market (every product of every hub) writes and rolls on PostgreSQL too.
        assert counts["market_close_rows"] > 0 and counts["market_quote_rows"] > 0
        assert again["market_close_rows"] == 0 and again["market_quote_rows"] == 0
        assert session.query(func.count(MarketObservationRecord.observation_id)).scalar() > 0


def test_an_older_volume_is_topped_up_with_what_a_newer_seed_adds():
    """A volume an older build seeded lacks the newer fixtures; the start-up adds them once."""

    from eurogas_nexus.db.models import CreditLineRecord, MarketQuoteRecord, TsoTariffRecord
    from eurogas_nexus.db.models.decision import DecisionCaseRecord

    seed = _seed_module()
    seeded_at = datetime(2026, 11, 2, 9, tzinfo=UTC)
    later = seeded_at + timedelta(days=1)
    with _session() as session:
        seed.seed(session, seeded_at, history_days=15)
        session.commit()
        # What the previous release's seed did not write, or a tester changed.
        session.query(TsoTariffRecord).filter(
            TsoTariffRecord.document_id == seed.SIMULATED_TARIFF_DOCUMENT).delete()
        session.query(DecisionCaseRecord).filter(
            DecisionCaseRecord.case_id == seed.DEMO_REVIEW_CASE_ID).delete()
        session.query(CreditLineRecord).filter(CreditLineRecord.counterparty_id == "ALD").delete()
        session.get(CreditLineRecord, "RHM").limit_amount = 5_000_000  # a tester's change
        session.query(MarketObservationRecord).filter(
            MarketObservationRecord.source_reference == "demo:market").delete()
        session.query(MarketQuoteRecord).delete()
        session.commit()

        counts = seed.roll_forward(session, later)
        session.commit()
        from eurogas_nexus.application.simulated_tariffs import SIMULATED_PRODUCT_MULTIPLIERS

        # One row per leg and capacity product (yearly, monthly, daily; quant review
        # 2026-11-26). This expectation predated the short-term rows and missed the merge.
        assert counts["fixture_tariffs"] == (
            len(seed.SIMULATED_TARIFFS) * len(SIMULATED_PRODUCT_MULTIPLIERS)
        )
        assert counts["fixture_review_case"] == 1
        assert counts["fixture_credit_lines"] == 1
        assert counts["market_quote_rows"] > 0
        assert session.get(CreditLineRecord, "RHM").limit_amount == 5_000_000
        assert session.get(DecisionCaseRecord, seed.DEMO_REVIEW_CASE_ID) is not None

        again = seed.roll_forward(session, later)
        session.commit()
        assert not any(key.startswith("fixture_") for key in again)


def test_a_reseed_passes_with_a_stock_level_on_the_storage_and_keeps_a_testers():
    """PostgreSQL holds a facility that a stock level names; SQLite fixtures do not."""

    from eurogas_nexus.db.models import (
        StorageFacilityMasterRecord,
        StorageInventoryObservationRecord,
    )

    seed = _seed_module()
    seeded_at = datetime(2026, 11, 2, 9, tzinfo=UTC)

    def levels(session) -> list[tuple[str, str]]:
        return sorted(
            session.query(
                StorageInventoryObservationRecord.observation_id,
                StorageInventoryObservationRecord.source_system,
            ).filter(StorageInventoryObservationRecord.facility_id == seed.DEMO_STORAGE_ID)
        )

    with _session() as session:
        seed.seed(session, seeded_at, history_days=5)
        session.commit()
        (simulated,) = levels(session)
        assert simulated[1] == seed.SOURCE

        # The simulated level goes with the storage and comes back with it.
        seed.seed(session, seeded_at + timedelta(minutes=1), history_days=5)
        session.commit()
        assert levels(session) == [simulated]

        # A level a tester recorded for a later gas day stays, and so does the storage.
        session.add(
            StorageInventoryObservationRecord(
                observation_id="tester-stock",
                facility_id=seed.DEMO_STORAGE_ID,
                inventory_mwh=1234.0,
                observed_at_utc=seeded_at + timedelta(days=1),
                period_start_utc=seeded_at + timedelta(days=1),
                source_system="TESTER",
                source_reference="test",
                research_only=False,
                human_review_required=False,
            )
        )
        session.commit()
        seed.seed(session, seeded_at + timedelta(minutes=2), history_days=5)
        session.commit()
        assert levels(session) == [("tester-stock", "TESTER")]
        assert session.get(StorageFacilityMasterRecord, seed.DEMO_STORAGE_ID) is not None


def test_a_reseed_removes_a_testers_contract_under_a_demo_master_on_postgresql():
    """The 2026-12-14 incident: PostgreSQL restricts the delete of a master that a tester's
    contract (with revisions) names; SQLite does not enforce it. The re-seed must replace
    the tester's dependants, report them and keep an independent tester contract."""

    from eurogas_nexus.db.models import (
        UpstreamContractRevisionRecord,
        UpstreamResourceContractRecord,
    )

    seed = _seed_module()
    seeded_at = datetime(2026, 11, 2, 9, tzinfo=UTC)

    def clone(session, contract_id, **overrides):
        source = session.get(UpstreamResourceContractRecord, "demo-haldor-24")
        values = {c.name: getattr(source, c.name)
                  for c in UpstreamResourceContractRecord.__table__.columns}
        values.update(contract_id=contract_id, contract_name=contract_id, book_id=None,
                      **overrides)
        session.add(UpstreamResourceContractRecord(**values))
        session.flush()
        session.add(UpstreamContractRevisionRecord(
            contract_revision_id=f"rev-{contract_id}", contract_id=contract_id,
            revision_number=1, schema_version="t", capture_origin="legacy_capture",
            snapshot_json="{}", display_metadata_json="{}", content_hash="h",
            recorded_at_utc=seeded_at, recorded_by="tester"))

    with _session() as session:
        seed.seed(session, seeded_at, history_days=5)
        session.commit()
        clone(session, "test-late-ttf-cn", master_contract_id="demo-mspa-atlantic",
              contract_kind="LNG_CARGO")
        clone(session, "test-independent")
        session.commit()

        seed.seed(session, seeded_at + timedelta(minutes=1), history_days=5)
        session.commit()

        ids = {row[0] for row in session.query(UpstreamResourceContractRecord.contract_id)}
        assert "test-late-ttf-cn" not in ids and "test-independent" in ids
        assert [row[0] for row in session.query(
            UpstreamContractRevisionRecord.contract_id)] == ["test-independent"]
        assert session.info["demo_reseed_removed"]["contracts"] == ["test-late-ttf-cn"]
