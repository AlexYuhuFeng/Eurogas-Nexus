"""Wave 10 tests: chunked bulk_upsert_rows, PostgreSQL pg_notify, and bulk-path integration."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import DateTime, String, create_engine, event
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

import eurogas_nexus.db.models  # noqa: F401  (registers all tables on Base.metadata)
from eurogas_nexus.db.base import Base
from eurogas_nexus.db.bulk_upsert import bulk_upsert_rows
from eurogas_nexus.db.models import (
    EntitlementDecisionRecord,
    MarketObservationRecord,
    PortfolioPnlSnapshotRecord,
    ScreenOrderObservationRecord,
    TsoTariffRecord,
)
from eurogas_nexus.db.pg_notify import (
    LIVE_WAKE_CHANNEL,
    MAX_NOTIFY_PAYLOAD_BYTES,
    encode_notify_payload,
    notify_live_topic,
    validate_channel_name,
)
from eurogas_nexus.db.repositories.market_positioning_import import (
    upsert_market_positioning_import_batch,
)
from eurogas_nexus.domain.market_positioning_import import MarketPositioningImportBatch
from eurogas_nexus.ingestion.entsog_tariffs import persist_entsog_tariffs
from eurogas_nexus.reference_data.network_bundle import load_bundle


class _DefaultsBase(DeclarativeBase):
    pass


class _DefaultedItem(_DefaultsBase):
    __tablename__ = "wave10_defaulted_items"

    item_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default="GBP", server_default="GBP"
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="OPEN")
    created_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


def _obs_row(obs_id: str, price: float, observed_at: datetime) -> dict:
    return {
        "observation_id": obs_id,
        "market_venue": "EEX",
        "product": "TTF day-ahead",
        "price": price,
        "unit": "EUR/MWh",
        "currency": "EUR",
        "period_start_utc": datetime(2026, 12, 1, 5, 0, tzinfo=UTC),
        "period_end_utc": datetime(2026, 12, 2, 5, 0, tzinfo=UTC),
        "observed_at_utc": observed_at,
        "source_system": "EEX_Sim",
        "source_reference": f"test:{obs_id}",
        "source_record_id": f"rec-{obs_id}",
        "freshness": "simulated_live",
        "quality_score": 0.9,
        "research_only": False,
        "metadata_json": {"hub": "TTF"},
    }


def test_bulk_upsert_rows_chunking_dedup_idempotency_and_empty_noop() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    insert_statements: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _record_sql(_conn, _cursor, statement, _params, _context, _executemany):
        if statement.lstrip().upper().startswith("INSERT"):
            insert_statements.append(statement)

    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)

    with Session(engine) as session:
        # Empty batch is a clean no-op.
        assert bulk_upsert_rows(session, MarketObservationRecord, []) == 0
        assert insert_statements == []

        # 125 distinct rows + 3 intra-batch duplicate PKs (last row must win).
        batch = [_obs_row(f"obs-{i:04d}", 30.0 + i * 0.1, t0) for i in range(125)]
        batch.append(_obs_row("obs-0005", 99.5, t0))
        batch.append(_obs_row("obs-0050", 88.25, t0))
        batch.append(_obs_row("obs-0005", 101.75, t0))

        written = bulk_upsert_rows(
            session, MarketObservationRecord, batch, chunk_size=30
        )
        assert written == 128
        # 125 deduplicated rows / chunk_size 30 -> 5 chunked INSERT statements.
        assert len(insert_statements) == 5

        session.commit()
        assert session.query(MarketObservationRecord).count() == 125
        cached_5 = session.get(MarketObservationRecord, "obs-0005")
        assert cached_5 is not None
        assert cached_5.price == pytest.approx(101.75)
        assert session.get(MarketObservationRecord, "obs-0050").price == pytest.approx(88.25)

        # Second call updates existing rows idempotently and expires cached ORM objects.
        insert_statements.clear()
        second = [
            _obs_row("obs-0005", 42.0, t0),
            _obs_row("obs-0100", 43.5, t0),
        ]
        assert bulk_upsert_rows(session, MarketObservationRecord, second, chunk_size=30) == 2
        assert len(insert_statements) == 1
        # Identity map reflects updated value even before commit.
        assert session.get(MarketObservationRecord, "obs-0005").price == pytest.approx(42.0)
        session.commit()
        assert session.query(MarketObservationRecord).count() == 125
        assert session.get(MarketObservationRecord, "obs-0100").price == pytest.approx(43.5)


def test_bulk_upsert_rows_preserves_python_and_server_column_defaults() -> None:
    engine = create_engine("sqlite:///:memory:")
    _DefaultsBase.metadata.create_all(engine)

    with Session(engine) as session:
        # Mixed batch: item-1 overrides currency; item-2 omits all defaulted columns.
        rows = [
            {"item_id": "item-1", "name": "Alpha", "currency": "EUR"},
            {"item_id": "item-2", "name": "Beta"},
            {"item_id": "item-3", "name": "Gamma"},
        ]
        assert bulk_upsert_rows(session, _DefaultedItem, rows, chunk_size=10) == 3
        session.commit()

        item1 = session.get(_DefaultedItem, "item-1")
        item2 = session.get(_DefaultedItem, "item-2")
        item3 = session.get(_DefaultedItem, "item-3")
        assert item1 is not None and item2 is not None and item3 is not None
        assert item1.currency == "EUR"
        assert item2.currency == "GBP"
        assert item3.currency == "GBP"
        assert item1.status == "OPEN"
        assert item2.status == "OPEN"
        assert item1.created_at_utc is not None
        assert item2.created_at_utc is not None
        original_ts = item1.created_at_utc

        # Partial update omitting currency/status/created_at_utc preserves stored values.
        assert (
            bulk_upsert_rows(
                session,
                _DefaultedItem,
                [{"item_id": "item-1", "name": "Alpha-v2"}],
            )
            == 1
        )
        session.commit()
        refreshed = session.get(_DefaultedItem, "item-1")
        assert refreshed is not None
        assert refreshed.name == "Alpha-v2"
        assert refreshed.currency == "EUR"
        assert refreshed.status == "OPEN"
        assert refreshed.created_at_utc == original_ts


def test_bulk_upsert_rows_postgresql_dialect_and_fallback_and_validation() -> None:
    # 1. Mocked PostgreSQL session issues compiled PG INSERT ... ON CONFLICT DO UPDATE.
    pg_session = MagicMock()
    pg_session.new = set()
    pg_session.dirty = set()
    pg_session.deleted = set()
    pg_session.identity_map = {}
    pg_session.get_bind.return_value = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    rows = [_obs_row(f"pg-{i}", 31.0 + i, t0) for i in range(5)]
    assert bulk_upsert_rows(pg_session, MarketObservationRecord, rows, chunk_size=2) == 5
    # 5 rows with chunk_size=2 -> 3 execute calls.
    assert pg_session.execute.call_count == 3
    compiled_sql = str(
        pg_session.execute.call_args_list[0].args[0].compile(dialect=postgresql.dialect())
    )
    assert "INSERT INTO market_observations" in compiled_sql
    assert "ON CONFLICT (observation_id) DO UPDATE SET" in compiled_sql
    pg_session.flush.assert_called_once()

    # 2. Unknown dialect falls back cleanly to session.merge().
    other_session = MagicMock()
    other_session.get_bind.return_value = SimpleNamespace(dialect=SimpleNamespace(name="custom"))
    assert bulk_upsert_rows(other_session, MarketObservationRecord, rows[:2]) == 2
    assert other_session.merge.call_count == 2
    other_session.flush.assert_called_once()

    # 3. Validation guards.
    with pytest.raises(ValueError, match="chunk_size"):
        bulk_upsert_rows(pg_session, MarketObservationRecord, rows, chunk_size=0)
    with pytest.raises(ValueError, match="Unknown conflict column"):
        bulk_upsert_rows(
            pg_session, MarketObservationRecord, rows, conflict_columns=["no_such_col"]
        )
    with pytest.raises(ValueError, match="Unknown column"):
        bulk_upsert_rows(
            pg_session,
            MarketObservationRecord,
            [{"observation_id": "x", "bogus_col": 1}],
        )


def test_pg_notify_channel_validation_rejects_sql_injection() -> None:
    assert validate_channel_name(LIVE_WAKE_CHANNEL) == LIVE_WAKE_CHANNEL
    assert validate_channel_name("a") == "a"
    assert validate_channel_name("feed_01_live") == "feed_01_live"
    assert validate_channel_name("a" + "b" * 62) == "a" + "b" * 62

    bad_channels = [
        "",
        "1starts_with_digit",
        "UpperCase",
        "eurogas; DROP TABLE users;--",
        "eurogas' OR '1'='1",
        "chan-with-dash",
        "chan with space",
        "eurogas_live_wake\n",
        "a" * 64,
    ]
    for bad in bad_channels:
        with pytest.raises(ValueError, match="Invalid PostgreSQL NOTIFY channel"):
            validate_channel_name(bad)


def test_pg_notify_payload_metadata_only_and_size_guard() -> None:
    ts = datetime(2026, 12, 15, 12, 30, 0, tzinfo=UTC)
    payload = encode_notify_payload(
        "market.quotes",
        event_id="evt-1234",
        sequence=42,
        as_of_utc=ts,
    )
    assert len(payload.encode("utf-8")) <= MAX_NOTIFY_PAYLOAD_BYTES
    parsed = json.loads(payload)
    assert set(parsed.keys()) == {"topic", "event_id", "sequence", "as_of_utc"}
    assert parsed["topic"] == "market.quotes"
    assert parsed["event_id"] == "evt-1234"
    assert parsed["sequence"] == 42
    assert parsed["as_of_utc"] == "2026-12-15T12:30:00+00:00"

    # Commercial price/value kwargs are structurally disallowed.
    with pytest.raises(TypeError):
        encode_notify_payload("market.quotes", price=34.5)  # type: ignore[call-arg]

    # Oversized payload (> 7,500 bytes) is rejected before touching PostgreSQL.
    with pytest.raises(ValueError, match="exceeds"):
        encode_notify_payload("market.quotes", event_id="x" * (MAX_NOTIFY_PAYLOAD_BYTES + 10))

    with pytest.raises(ValueError, match="non-empty"):
        encode_notify_payload("   ")
    with pytest.raises(ValueError, match="integer"):
        encode_notify_payload("market.quotes", sequence=True)  # type: ignore[arg-type]


def test_pg_notify_sqlite_noop_and_mocked_pg_executes_sql() -> None:
    engine = create_engine("sqlite:///:memory:")
    with Session(engine) as sqlite_session:
        # Clean no-op returning False on SQLite.
        assert (
            notify_live_topic(
                sqlite_session,
                "market.quotes",
                event_id="evt-1",
                sequence=10,
                as_of_utc=datetime(2026, 12, 15, 12, 0, tzinfo=UTC),
            )
            is False
        )
        # Channel validation still runs on SQLite to catch bugs early.
        with pytest.raises(ValueError, match="Invalid PostgreSQL NOTIFY channel"):
            notify_live_topic(sqlite_session, "market.quotes", channel="bad;channel")

    # Mocked PostgreSQL session issues parameterized SELECT pg_notify(:channel, :payload).
    pg_session = MagicMock()
    pg_session.get_bind.return_value = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    ts = datetime(2026, 12, 15, 13, 0, tzinfo=UTC)
    sent = notify_live_topic(
        pg_session,
        "tariffs.updated",
        channel="eurogas_live_wake",
        event_id="tar-77",
        sequence=77,
        as_of_utc=ts,
    )
    assert sent is True
    pg_session.execute.assert_called_once()
    stmt, params = pg_session.execute.call_args.args
    assert "pg_notify(:channel, :payload)" in str(stmt)
    assert params["channel"] == LIVE_WAKE_CHANNEL
    decoded = json.loads(params["payload"])
    assert decoded == {
        "as_of_utc": "2026-12-15T13:00:00+00:00",
        "event_id": "tar-77",
        "sequence": 77,
        "topic": "tariffs.updated",
    }


def test_market_positioning_import_bulk_upsert_integration() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    now = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)

    def _make_batch(price_offset: float) -> MarketPositioningImportBatch:
        return MarketPositioningImportBatch(
            batch_id=f"batch-bulk-{price_offset}",
            source_reference="synthetic:bulk-test",
            screen_orders=[
                {
                    "order_observation_id": f"ord-bulk-{i:03d}",
                    "provider_id": "ICE_OCM",
                    "venue": "ICE OCM",
                    "account_label": "synthetic-account",
                    "external_order_id": f"ext-{i:03d}",
                    "side": "BUY" if i % 2 == 0 else "SELL",
                    "order_type": "LIMIT",
                    "hub": "NBP",
                    "product": "Within-day",
                    "contract_code": "NBP-WD-20260601",
                    "delivery_start_utc": "2026-06-01T06:00:00Z",
                    "delivery_end_utc": "2026-06-02T06:00:00Z",
                    "price": 30.0 + price_offset + i * 0.05,
                    "currency": "GBP",
                    "unit": "GBP/MWh",
                    "quantity_mwh": 1000.0,
                    "filled_quantity_mwh": 250.0,
                    "remaining_quantity_mwh": 750.0,
                    "status": "PARTIALLY_FILLED",
                    "observed_at_utc": "2026-06-01T09:45:00Z",
                    "source_system": "ICE_OCM",
                    "source_reference": "synthetic:ice-ocm:bulk",
                    "research_only": True,
                    "human_review_required": True,
                }
                for i in range(25)
            ],
            pnl_snapshots=[
                {
                    "pnl_snapshot_id": f"pnl-bulk-{i:03d}",
                    "portfolio_id": "synthetic-portfolio",
                    "valuation_time_utc": "2026-06-01T09:50:00Z",
                    "realized_pnl_gbp": 100.0 + i,
                    "unrealized_pnl_gbp": 50.0 + price_offset,
                    "indicative_pnl_gbp": 150.0 + i + price_offset,
                    "cash_value_gbp": 500.0,
                    "market_value_gbp": 1500.0,
                    "quantity_mwh": 2500.0,
                    "valuation_basis": "mark_to_market",
                    "source_system": "INTERNAL_PNL",
                    "source_reference": "synthetic:pnl:bulk",
                    "warnings": [],
                    "research_only": True,
                    "human_review_required": True,
                }
                for i in range(15)
            ],
        )

    with Session(engine) as session:
        for src, ds in (("ICE_OCM", "screen-orders"), ("INTERNAL_PNL", "portfolio-pnl")):
            session.add(
                EntitlementDecisionRecord(
                    decision_id=f"grant-{src}-{ds}",
                    source_system=src,
                    source_dataset=ds,
                    granted=True,
                    scope="internal-research",
                    reason="Synthetic test entitlement.",
                    evaluated_at_utc=now,
                    human_review_required=True,
                )
            )
        session.commit()

        r1 = upsert_market_positioning_import_batch(
            session, _make_batch(0.0), principal="ops-user", now=now
        )
        assert r1.status == "succeeded"
        assert r1.screen_orders_imported == 25
        assert r1.pnl_snapshots_imported == 15
        assert session.query(ScreenOrderObservationRecord).count() == 25
        assert session.query(PortfolioPnlSnapshotRecord).count() == 15

        # Re-importing the same IDs with updated values upserts cleanly in-place.
        r2 = upsert_market_positioning_import_batch(
            session, _make_batch(2.5), principal="ops-user", now=now
        )
        assert r2.status == "succeeded"
        assert session.query(ScreenOrderObservationRecord).count() == 25
        assert session.query(PortfolioPnlSnapshotRecord).count() == 15
        assert session.get(ScreenOrderObservationRecord, "ord-bulk-000").price == pytest.approx(
            32.5
        )
        assert session.get(
            PortfolioPnlSnapshotRecord, "pnl-bulk-000"
        ).unrealized_pnl_gbp == pytest.approx(52.5)


def test_entsog_tariffs_bulk_upsert_and_versioning_integration() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    bundle = load_bundle()
    downloaded = date(2026, 11, 19)
    received = datetime(2026, 11, 19, 9, 0, tzinfo=UTC)

    def _entsog_rec(point: str, operator: str, direction: str, value: float) -> dict:
        return {
            "id": f"{operator}-{point}-{direction}-{value}",
            "pointKey": point,
            "pointLabel": f"label {point}",
            "operatorKey": operator,
            "operator": f"operator {operator}",
            "countryCode": "NL",
            "directionKey": direction,
            "productType": "Yearly",
            "tariffCapacityType": "Firm",
            "tariffCapacityUnit": "kWh/h",
            "periodFrom": "2026-01-01T06:00:00+01:00",
            "periodTo": "2027-01-01T06:00:00+01:00",
            "productPeriodFrom": "2026-01-01T06:00:00+01:00",
            "productPeriodTo": "2027-01-01T06:00:00+01:00",
            "multiplier": "N/A",
            "seasonalFactor": "N/A",
            "discountForInterruptibleCapacityValue": "N/A",
            "operatorCurrency": "EUR",
            "applicableTariffPerLocalCurrencyKWhHValue": str(value),
            "applicableTariffPerLocalCurrencyKWhHUnit": "EUR/(kWh/h)/y",
            "applicableTariffPerLocalCurrencyKWhDValue": str(value / 24.0),
            "applicableTariffPerLocalCurrencyKWhDUnit": "EUR/(kWh/d)/y",
            "applicableTariffPerEURKWhHValue": str(value),
            "applicableTariffPerEURKWhHUnit": "Euro/(kWh/h)/y",
            "applicableTariffInCommonUnitValue": str(value / 365.0),
            "applicableTariffInCommonUnitUnit": "Euro/(kWh/h)/d",
            "applicableTariffRemarks": "",
            "exchangeRateReferenceDate": "N/A",
            "fromBZ": "Netherlands",
            "toBZ": "DE THE BZ",
            "isArchived": False,
        }

    def _result(records: list[dict], run_tag: str, at: datetime):
        from eurogas_nexus.ingestion.entsog_transport import EntsogFetchResult, EntsogPage

        raw_body = json.dumps({"tariffsfulls": records}).encode("utf-8")
        page = EntsogPage(
            dataset="tariffsfulls",
            offset=0,
            requested_limit=100,
            record_count=len(records),
            provider_total=len(records),
            request_url=f"https://transparency.entsog.eu/api/v1/tariffsfulls?tag={run_tag}",
            received_at_utc=at,
            raw_body=raw_body,
        )
        return EntsogFetchResult(
            dataset="tariffsfulls",
            pages=(page,),
            complete=True,
            stop_reason="exhausted",
            budget_records=1000,
            budget_pages=10,
        )

    with Session(engine) as session:
        summary1 = persist_entsog_tariffs(
            session,
            results=[
                _result(
                    [
                        _entsog_rec("ITP-10012", "NL-TSO-0001", "exit", 4.0),
                        _entsog_rec("ITP-10012", "DE-TSO-0005", "entry", 6.0),
                    ],
                    "run-1",
                    received,
                )
            ],
            run_id="entsog-bulk-run-1",
            bundle=bundle,
            downloaded=downloaded,
        )
        session.commit()
        assert summary1["records"] == 2
        assert sum(summary1["tariff_versions"].values()) == 2
        assert session.query(TsoTariffRecord).count() == 2

        # Second read with updated GTS exit figure updates the tariff row and records 1 new version.
        later = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
        summary2 = persist_entsog_tariffs(
            session,
            results=[
                _result(
                    [
                        _entsog_rec("ITP-10012", "NL-TSO-0001", "exit", 4.5),
                        _entsog_rec("ITP-10012", "DE-TSO-0005", "entry", 6.0),
                    ],
                    "run-2",
                    later,
                )
            ],
            run_id="entsog-bulk-run-2",
            bundle=bundle,
            downloaded=date(2026, 11, 20),
        )
        session.commit()
        assert summary2["records"] == 2
        assert sum(summary2["tariff_versions"].values()) == 1
        assert session.query(TsoTariffRecord).count() == 2
        by_dir = {row.direction: row for row in session.query(TsoTariffRecord).all()}
        assert by_dir["EXIT"].tariff_value == pytest.approx(4.5)
        assert by_dir["ENTRY"].tariff_value == pytest.approx(6.0)
