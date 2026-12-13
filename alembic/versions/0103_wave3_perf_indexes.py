"""Composite performance indexes eliminating market_observations & flow_observations scans.

Adds:
- ``ix_market_obs_source_unit_obs_at`` on ``market_observations``
  ``(source_system, unit, observed_at_utc)`` serving indexed ``daily_closes`` reads.
- ``ix_flow_obs_source_period`` on ``flow_observations (source_system, period_start_utc)``
  accelerating ``map_situation`` and fundamentals corridor roll-ups.

Fully reversible and non-blocking on PostgreSQL (``CREATE/DROP INDEX CONCURRENTLY``).
"""

from eurogas_nexus.db.migration_rules import create_index_nonblocking, drop_index_nonblocking

revision = "0103_wave3_perf_indexes"
down_revision = "0102_publisher_consents"
branch_labels = None
depends_on = None
reversibility = "reversible"
reversibility_note = (
    "Adds two non-unique B-tree indexes non-blockingly; downgrade drops them concurrently."
)


def upgrade() -> None:
    create_index_nonblocking(
        "ix_market_obs_source_unit_obs_at",
        "market_observations",
        ["source_system", "unit", "observed_at_utc"],
        unique=False,
    )
    create_index_nonblocking(
        "ix_flow_obs_source_period",
        "flow_observations",
        ["source_system", "period_start_utc"],
        unique=False,
    )


def downgrade() -> None:
    drop_index_nonblocking("ix_flow_obs_source_period", "flow_observations")
    drop_index_nonblocking("ix_market_obs_source_unit_obs_at", "market_observations")
