"""Composite performance indexes eliminating market_observations & flow_observations scans.

Adds:
- ``ix_market_obs_source_unit_obs_at`` on ``market_observations``
  ``(source_system, unit, observed_at_utc)`` serving indexed ``daily_closes`` reads.
- ``ix_flow_obs_source_period`` on ``flow_observations (source_system, period_start_utc)``
  accelerating ``map_situation`` and fundamentals corridor roll-ups.

Fully reversible: downgrade drops the two indexes cleanly without altering any row.
"""

from alembic import op

revision = "0103_wave3_perf_indexes"
down_revision = "0102_publisher_consents"
branch_labels = None
depends_on = None
reversibility = "reversible"
reversibility_note = "Adds two non-unique B-tree indexes; downgrade drops them cleanly."


def upgrade() -> None:
    op.create_index(
        "ix_market_obs_source_unit_obs_at",
        "market_observations",
        ["source_system", "unit", "observed_at_utc"],
        unique=False,
        if_not_exists=True,
    )
    op.create_index(
        "ix_flow_obs_source_period",
        "flow_observations",
        ["source_system", "period_start_utc"],
        unique=False,
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index("ix_flow_obs_source_period", table_name="flow_observations", if_exists=True)
    op.drop_index(
        "ix_market_obs_source_unit_obs_at", table_name="market_observations", if_exists=True
    )
