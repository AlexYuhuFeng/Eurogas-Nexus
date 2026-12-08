"""Wave 3 (Cycle 12): psycopg3/COPY, TimescaleDB, Gassco, EIA & enterprise transport."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from eurogas_nexus.db.connection_url import normalize_database_url
from eurogas_nexus.db.copy_bulk import copy_rows
from eurogas_nexus.db.timescale import HYPERTABLE_PLANS, TableFacts, conversion_statements
from eurogas_nexus.domain.connectors.executable import RawBatch
from eurogas_nexus.domain.connectors.manifest import ConnectorManifest
from eurogas_nexus.ingestion.eia import (
    US_LNG_EXPORTS_SERIES,
    WEEKLY_STORAGE_SERIES,
    lng_exports_request_url,
    parse_fundamental_series,
    storage_request_url,
)
from eurogas_nexus.ingestion.enterprise_transport import (
    ConnectorRegistry,
    SqlWatermarkCursor,
    build_incremental_query,
    extract_json_records,
    extract_xml_records,
    scan_drop_directory,
    sign_webhook_payload,
    verify_webhook_signature,
)
from eurogas_nexus.ingestion.gassco import parse_gassco_flows, parse_gassco_umms


def test_psycopg3_url_preservation_and_env_opt_in(monkeypatch) -> None:
    # Explicit postgresql+psycopg:// is preserved (never downgraded back to pg8000).
    assert (
        normalize_database_url("postgresql+psycopg://u:p@db:5432/app")
        == "postgresql+psycopg://u:p@db:5432/app"
    )
    # Default postgres:// remains pg8000 for backwards compatibility.
    monkeypatch.delenv("EUROGAS_NEXUS_PG_DRIVER", raising=False)
    assert normalize_database_url("postgres://u:p@db/app") == "postgresql+pg8000://u:p@db/app"
    # Explicit EUROGAS_NEXUS_PG_DRIVER=psycopg switches standard URIs to psycopg3.
    monkeypatch.setenv("EUROGAS_NEXUS_PG_DRIVER", "psycopg")
    assert normalize_database_url("postgresql://u:p@db/app") == "postgresql+psycopg://u:p@db/app"


def test_copy_rows_portable_fallback_and_sql_safety() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    with Session(engine) as session:
        session.execute(text("CREATE TABLE bulk_demo (id TEXT, val REAL)"))
        count = copy_rows(
            session,
            "bulk_demo",
            ["id", "val"],
            [("a", 1.5), ("b", 2.5), ("c", 3.5)],
            chunk_size=2,
        )
        assert count == 3
        total = session.execute(text("SELECT count(*) FROM bulk_demo")).scalar()
        assert total == 3
        with pytest.raises(ValueError, match="Unsafe SQL identifier"):
            copy_rows(session, "bulk_demo; DROP TABLE x", ["id"], [("a",)])


def test_timescale_quotes_compression_env_override(monkeypatch) -> None:
    quotes_plan = next(p for p in HYPERTABLE_PLANS if p.table == "market_quotes")
    facts = TableFacts(exists=True, primary_key=("quote_id",), time_column_not_null=True)
    monkeypatch.setenv("EUROGAS_NEXUS_TIMESCALE_COMPRESS_AFTER_QUOTES", "1 day")
    stmts = conversion_statements(quotes_plan, facts)
    assert any("INTERVAL '1 day'" in s for s in stmts)


def test_gassco_flows_and_umm_parsers() -> None:
    flows_json = json.dumps(
        {
            "data": [
                {
                    "terminal": "Dornum",
                    "flowMsm3d": 42.5,
                    "timestamp": "2026-12-08T08:00:00Z",
                },
                {
                    "terminal": "Easington",
                    "flowMsm3d": 55.0,
                    "timestamp": "2026-12-08T08:00:00Z",
                },
            ]
        }
    )
    flows = parse_gassco_flows(flows_json)
    assert len(flows) == 2
    assert flows[0].hub == "THE"
    assert flows[1].hub == "NBP"
    assert flows[0].flow_mwh_d == pytest.approx(42.5 * 11_150.0, rel=1e-6)

    umm_json = json.dumps(
        {
            "messages": [
                {
                    "messageId": "GASSCO-UMM-2026-001",
                    "assetName": "Troll",
                    "eventStart": "2026-12-08T06:00:00Z",
                    "eventStop": "2026-12-10T06:00:00Z",
                    "unavailableCapacityMsm3d": 18.0,
                    "eventType": "UNPLANNED",
                    "status": "ACTIVE",
                }
            ]
        }
    )
    umms = parse_gassco_umms(umm_json)
    assert len(umms) == 1
    assert umms[0].asset_name == "Troll"
    assert umms[0].unavailable_mwh_d == pytest.approx(18.0 * 11_150.0)


def test_eia_weekly_storage_and_lng_exports() -> None:
    from datetime import date

    assert "stor/wkly" in storage_request_url("demo-key", date(2026, 1, 1))
    assert "move/expc" in lng_exports_request_url("demo-key", date(2026, 1, 1))

    stor_payload = json.dumps(
        {
            "response": {
                "data": [
                    {
                        "period": "2026-11-27",
                        "series": WEEKLY_STORAGE_SERIES,
                        "value": "3935",
                        "units": "BCF",
                    }
                ]
            }
        }
    )
    pts = parse_fundamental_series(stor_payload, series=WEEKLY_STORAGE_SERIES)
    assert len(pts) == 1 and pts[0].value == 3935.0 and pts[0].unit == "BCF"

    lng_payload = json.dumps(
        {
            "response": {
                "data": [
                    {
                        "period": "2026-10",
                        "series": US_LNG_EXPORTS_SERIES,
                        "value": "385000",
                        "units": "MMCF",
                    }
                ]
            }
        }
    )
    lng_pts = parse_fundamental_series(
        lng_payload, series=US_LNG_EXPORTS_SERIES, default_unit="MMCF"
    )
    assert len(lng_pts) == 1 and lng_pts[0].value == 385000.0


def test_enterprise_transport_rest_xml_webhook_cdc_and_plugin_registry(tmp_path: Path) -> None:
    assert (
        len(extract_json_records('{"response":{"rows":[{"id":1},{"id":2}]}}', "response.rows")) == 2
    )
    xml = "<feed><item id='1'><hub>TTF</hub><px>35.2</px></item></feed>"
    xml_rows = extract_xml_records(xml, "item")
    assert xml_rows == [{"id": "1", "hub": "TTF", "px": "35.2"}]

    body = b'{"event":"trade.booked","id":"T-1"}'
    sig = sign_webhook_payload("wh-secret", body)
    assert verify_webhook_signature("wh-secret", body, sig) is True
    assert verify_webhook_signature("wh-secret", body, "sha256=deadbeef") is False

    sql, params = build_incremental_query(
        SqlWatermarkCursor(
            source_id="src-erp",
            table_name="etrm_deals",
            watermark_column="updated_at_utc",
            last_watermark="2026-12-08T00:00:00Z",
            batch_size=500,
        ),
        ["deal_id", "hub", "updated_at_utc"],
    )
    assert "WHERE updated_at_utc > :watermark" in sql
    assert params["limit"] == 500

    (tmp_path / "b.csv").write_text("x\n1\n")
    (tmp_path / "a.csv").write_text("x\n2\n")
    assert [p.name for p in scan_drop_directory(tmp_path, "*.csv")] == ["a.csv", "b.csv"]

    class _DummyPlugin:
        manifest = ConnectorManifest(
            source_id="src-custom-vendor",
            system="CUSTOM_VENDOR",
            category="fundamentals",
            datasets=("flows",),
            description="Custom vendor executable plugin",
            entitled=True,
            freshness_minutes=60,
        )

        def fetch_batch(self, *, cursor=None, since_utc=None, until_utc=None) -> RawBatch:
            return RawBatch(
                source_id="src-custom-vendor",
                records=({"k": 1}, {"k": 2}),
                next_cursor="c-2",
                fetched_at_utc=until_utc,
            )

        def normalize(self, batch: RawBatch):
            return list(batch.records)

        def health_check(self):
            return {"ok": True}

    reg = ConnectorRegistry()
    reg.register("src-custom-vendor", _DummyPlugin())
    now = datetime.now(UTC)
    res = reg.dispatch("src-custom-vendor", since_utc=now, until_utc=now)
    assert res.ok and res.records_received == 2 and res.records_normalized == 2
