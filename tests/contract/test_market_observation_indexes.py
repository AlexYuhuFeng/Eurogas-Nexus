"""Contracts for the market observation ordering-index milestone."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex

from eurogas_nexus.db.models import MarketObservationRecord

ROOT = Path(__file__).resolve().parents[2]
EXPECTED_INDEXES = {
    "ix_market_observations_observed_venue_product":
        "CREATE INDEX ix_market_observations_observed_venue_product ON market_observations "
        "(observed_at_utc DESC, market_venue, product)",
}


def test_orm_metadata_matches_postgresql_index_ordering() -> None:
    indexes = {
        index.name: index
        for index in MarketObservationRecord.__table__.indexes
        if index.name in EXPECTED_INDEXES
    }

    assert set(indexes) == set(EXPECTED_INDEXES)
    for name, expected_sql in EXPECTED_INDEXES.items():
        sql = str(CreateIndex(indexes[name]).compile(dialect=postgresql.dialect()))
        assert sql == expected_sql
