"""Migration 0107 on SQLite: a trade's decision link and the look-alikes kept beside it."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"
ADDED = {"decision_kind", "decision_ref", "decision_linked_by", "decision_linked_at_utc",
         "kept_beside"}


def _load():
    spec = importlib.util.spec_from_file_location(
        "tests.migration_0107", VERSIONS / "0107_trade_assignment.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_chain_up_down_and_model_match():
    from eurogas_nexus.db.models import CapturedDealRecord
    from eurogas_nexus.release.constants import DB_SCHEMA_REVISION

    module = _load()
    assert module.down_revision == "0106_phone_trade_ticket"
    assert DB_SCHEMA_REVISION == module.revision
    assert module.reversibility == "conditional"
    deals = CapturedDealRecord.__table__
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    with engine.begin() as connection:
        before = deals.to_metadata(type(deals.metadata)())
        for name in ADDED:
            before._columns.remove(before.c[name])  # noqa: SLF001
        before.create(connection)
        connection.exec_driver_sql(
            "INSERT INTO captured_deals (version_id, deal_key, version, status, venue, "
            "venue_trade_id, leg_id, trade_date, trader, counterparty, cleared, hub, product, "
            "delivery_start, delivery_end, side, volume, volume_unit, total_mwh, price, "
            "price_currency, price_unit, physical, instrument, origin, entered_by, "
            "recorded_at_utc, content_digest, booking_state, tickets_made) VALUES ('v1', "
            "'ICE:1', 1, 'live', 'ICE', '1', '', '2026-11-26', 't', '', 1, 'TTF', 'Dec-26', "
            "'2026-12-01', '2026-12-31', 'buy', 5, 'MW', 3720, 31.25, 'EUR', 'EUR/MWh', 0, "
            "'future', 'file', 't', '2026-11-26 09:00:00', 'x', 'provisional', 0)")
        module.op = Operations(MigrationContext.configure(connection=connection))
        module.upgrade()
        columns = {c["name"] for c in inspect(connection).get_columns("captured_deals")}
        assert columns == set(deals.columns.keys())
        row = connection.exec_driver_sql(
            "SELECT decision_kind, decision_ref, kept_beside, trader, booking_state "
            "FROM captured_deals").one()
        # Every existing trade has no decision and nothing kept beside it; the rest is as it was.
        assert tuple(row) == (None, None, None, "t", "provisional")
        module.downgrade()
        names = {c["name"] for c in inspect(connection).get_columns("captured_deals")}
        assert not names & ADDED


def test_the_downgrade_refuses_while_a_decision_is_linked():
    from eurogas_nexus.db.models import CapturedDealRecord

    module = _load()
    deals = CapturedDealRecord.__table__
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    with engine.begin() as connection:
        before = deals.to_metadata(type(deals.metadata)())
        for name in ADDED:
            before._columns.remove(before.c[name])  # noqa: SLF001
        before.create(connection)
        module.op = Operations(MigrationContext.configure(connection=connection))
        module.upgrade()
        connection.exec_driver_sql(
            "INSERT INTO captured_deals (version_id, deal_key, version, status, venue, "
            "venue_trade_id, leg_id, trade_date, trader, counterparty, cleared, hub, product, "
            "delivery_start, delivery_end, side, volume, volume_unit, total_mwh, price, "
            "price_currency, price_unit, physical, instrument, origin, entered_by, "
            "recorded_at_utc, content_digest, booking_state, tickets_made, decision_kind, "
            "decision_ref) VALUES ('v1', 'ICE:1', 1, 'live', 'ICE', '1', '', '2026-11-26', 't', "
            "'', 1, 'TTF', 'Dec-26', '2026-12-01', '2026-12-31', 'buy', 5, 'MW', 3720, 31.25, "
            "'EUR', 'EUR/MWh', 0, 'future', 'file', 't', '2026-11-26 09:00:00', 'x', "
            "'provisional', 0, 'opportunity', 'opp-1')")
        try:
            module.downgrade()
        except RuntimeError as refused:
            assert "restore a verified backup" in str(refused)
        else:
            raise AssertionError("the downgrade dropped a trade's decision link")
        names = {c["name"] for c in inspect(connection).get_columns("captured_deals")}
        assert ADDED <= names
