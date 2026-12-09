"""Tier 1 performance indexes eliminating tso_tariffs, market_quotes & storage_observations scans.

Adds:
- ``ix_tso_tariffs_point_dir_prod`` on ``tso_tariffs (point_id, direction, capacity_product,
  firmness)`` eliminating 200k+ sequential scans during route-costing and spreads board reads.
- ``ix_tso_tariffs_prod_firm_eff`` on ``tso_tariffs (capacity_product, firmness, effective_from)``
  serving ``load_tariff_rows`` filtering by product & firmness.
- ``ix_market_quotes_source_inst_obs`` on ``market_quotes (source_system, instrument_id,
  delivery_start_utc, observed_at_utc)`` eliminating sequential chunk scans in tick jump checks.
- ``ix_storage_obs_country_period`` on ``storage_observations (country, period_start_utc)``
  accelerating EU/NWE storage fundamentals and balance queries.

Fully reversible and non-blocking on PostgreSQL (``CONCURRENTLY`` on plain tables,
hypertable-safe autocommit on TimescaleDB hypertables).
"""

from eurogas_nexus.db.migration_rules import create_index_nonblocking, drop_index_nonblocking

revision = "0104_perf_tier1_indexes"
down_revision = "0103_wave3_perf_indexes"
branch_labels = None
depends_on = None
reversibility = "reversible"
reversibility_note = (
    "Adds four non-unique B-tree indexes non-blockingly; downgrade drops them cleanly."
)


def upgrade() -> None:
    create_index_nonblocking(
        "ix_tso_tariffs_point_dir_prod",
        "tso_tariffs",
        ["point_id", "direction", "capacity_product", "firmness"],
        unique=False,
    )
    create_index_nonblocking(
        "ix_tso_tariffs_prod_firm_eff",
        "tso_tariffs",
        ["capacity_product", "firmness", "effective_from"],
        unique=False,
    )
    create_index_nonblocking(
        "ix_market_quotes_source_inst_obs",
        "market_quotes",
        ["source_system", "instrument_id", "delivery_start_utc", "observed_at_utc"],
        unique=False,
    )
    create_index_nonblocking(
        "ix_storage_obs_country_period",
        "storage_observations",
        ["country", "period_start_utc"],
        unique=False,
    )


def downgrade() -> None:
    drop_index_nonblocking("ix_storage_obs_country_period", "storage_observations")
    drop_index_nonblocking("ix_market_quotes_source_inst_obs", "market_quotes")
    drop_index_nonblocking("ix_tso_tariffs_prod_firm_eff", "tso_tariffs")
    drop_index_nonblocking("ix_tso_tariffs_point_dir_prod", "tso_tariffs")
