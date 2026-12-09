"""Migration 0108 on SQLite: the trade's booking state and the stored ETRM bookings."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"


def _load():
    spec = importlib.util.spec_from_file_location(
        "tests.migration_0108", VERSIONS / "0108_trade_booking_state.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_chain_up_down_and_model_match():
    from eurogas_nexus.db.models import CapturedDealRecord, EtrmBookingRecord

    module = _load()
    assert module.down_revision == "0107_contract_term_bank"
    deals = CapturedDealRecord.__table__
    added = {"booking_state", "etrm_booking_id", "booked_at_utc"}
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    with engine.begin() as connection:
        before = deals.to_metadata(type(deals.metadata)())
        for name in added:
            before._columns.remove(before.c[name])  # noqa: SLF001
        before.create(connection)
        connection.exec_driver_sql(
            "INSERT INTO captured_deals (version_id, deal_key, version, status, venue, "
            "venue_trade_id, leg_id, trade_date, trader, counterparty, cleared, hub, product, "
            "delivery_start, delivery_end, side, volume, volume_unit, total_mwh, price, "
            "price_currency, price_unit, physical, instrument, origin, entered_by, "
            "recorded_at_utc, content_digest) VALUES ('v1', 'ICE:1', 1, 'live', 'ICE', '1', '', "
            "'2026-11-26', 't', '', 1, 'TTF', 'Dec-26', '2026-12-01', '2026-12-31', 'buy', 5, "
            "'MW', 3720, 31.25, 'EUR', 'EUR/MWh', 0, 'future', 'file', 't', "
            "'2026-11-26 09:00:00', 'x')")
        module.op = Operations(MigrationContext.configure(connection=connection))
        module.upgrade()
        columns = {c["name"] for c in inspect(connection).get_columns("captured_deals")}
        assert columns == set(deals.columns.keys())
        booked = {c["name"] for c in inspect(connection).get_columns("etrm_bookings")}
        assert booked == set(EtrmBookingRecord.__table__.columns.keys())
        state = connection.exec_driver_sql("SELECT booking_state FROM captured_deals").scalar()
        assert state == "provisional"  # every existing trade starts provisional
        indexes = {i["name"] for i in inspect(connection).get_indexes("etrm_bookings")}
        assert indexes == {index.name for index in EtrmBookingRecord.__table__.indexes}
        module.downgrade()
        assert inspect(connection).get_table_names() == ["captured_deals"]
        names = {c["name"] for c in inspect(connection).get_columns("captured_deals")}
        assert not names & added


def test_the_downgrade_refuses_while_a_trade_is_booked():
    from eurogas_nexus.db.models import CapturedDealRecord

    module = _load()
    deals = CapturedDealRecord.__table__
    engine = create_engine("sqlite+pysqlite:///:memory:", future=True)
    with engine.begin() as connection:
        before = deals.to_metadata(type(deals.metadata)())
        for name in ("booking_state", "etrm_booking_id", "booked_at_utc"):
            before._columns.remove(before.c[name])  # noqa: SLF001
        before.create(connection)
        module.op = Operations(MigrationContext.configure(connection=connection))
        module.upgrade()
        connection.exec_driver_sql(
            "INSERT INTO captured_deals (version_id, deal_key, version, status, venue, "
            "venue_trade_id, leg_id, trade_date, trader, counterparty, cleared, hub, product, "
            "delivery_start, delivery_end, side, volume, volume_unit, total_mwh, price, "
            "price_currency, price_unit, physical, instrument, origin, entered_by, "
            "recorded_at_utc, content_digest, booking_state, etrm_booking_id) VALUES ('v1', "
            "'ICE:1', 1, 'live', 'ICE', '1', '', '2026-11-26', 't', '', 1, 'TTF', 'Dec-26', "
            "'2026-12-01', '2026-12-31', 'buy', 5, 'MW', 3720, 31.25, 'EUR', 'EUR/MWh', 0, "
            "'future', 'file', 't', '2026-11-26 09:00:00', 'x', 'booked', 'E-1')")
        try:
            module.downgrade()
        except RuntimeError as refused:
            assert "restore a verified backup" in str(refused)
        else:
            raise AssertionError("the downgrade dropped a booked trade's state")
        assert "etrm_bookings" in inspect(connection).get_table_names()
