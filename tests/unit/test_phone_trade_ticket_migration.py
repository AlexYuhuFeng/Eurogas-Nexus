"""Migration 0106 on SQLite: a phone trade's call reference and the ETRM ticket fields."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"
ADDED = {"call_reference", "ticket_id", "ticket_made_at_utc", "ticket_made_by",
         "ticket_file_name", "tickets_made"}


def _load():
    spec = importlib.util.spec_from_file_location(
        "tests.migration_0106", VERSIONS / "0106_phone_trade_ticket.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_chain_up_down_and_model_match():
    from eurogas_nexus.db.models import CapturedDealRecord
    from eurogas_nexus.release.constants import DB_SCHEMA_REVISION

    module = _load()
    assert module.down_revision == "0105_trade_booking_state"
    assert DB_SCHEMA_REVISION == module.revision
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
            "recorded_at_utc, content_digest, booking_state) VALUES ('v1', 'OTC:M-1', 1, "
            "'live', 'OTC', 'M-1', '', '2026-11-26', 't', 'Northwind Gas', 0, 'TTF', 'Dec-26', "
            "'2026-12-01', '2026-12-31', 'buy', 5, 'MW', 3720, 31.25, 'EUR', 'EUR/MWh', 1, "
            "'forward', 'manual', 't', '2026-11-26 09:00:00', 'x', 'provisional')")
        module.op = Operations(MigrationContext.configure(connection=connection))
        module.upgrade()
        columns = {c["name"] for c in inspect(connection).get_columns("captured_deals")}
        assert columns == set(deals.columns.keys())
        row = connection.exec_driver_sql(
            "SELECT tickets_made, ticket_id, call_reference, booking_state "
            "FROM captured_deals").one()
        # Every existing trade has no ticket and keeps its booking state.
        assert tuple(row) == (0, None, None, "provisional")
        module.downgrade()
        names = {c["name"] for c in inspect(connection).get_columns("captured_deals")}
        assert not names & ADDED


def test_the_downgrade_refuses_while_a_phone_trade_or_ticket_is_held():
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
            "recorded_at_utc, content_digest, booking_state, call_reference) VALUES ('v1', "
            "'OTC:P-1', 1, 'live', 'OTC', 'P-1', '', '2026-11-26', 't', 'Northwind Gas', 0, "
            "'TTF', 'Dec-26', '2026-12-01', '2026-12-31', 'buy', 5, 'MW', 3720, 31.25, 'EUR', "
            "'EUR/MWh', 1, 'forward', 'phone', 't', '2026-11-26 09:00:00', 'x', 'provisional', "
            "'call 0915')")
        try:
            module.downgrade()
        except RuntimeError as refused:
            assert "restore a verified backup" in str(refused)
        else:
            raise AssertionError("the downgrade dropped a phone trade's call reference")
        names = {c["name"] for c in inspect(connection).get_columns("captured_deals")}
        assert ADDED <= names
