"""Gassco exit nominations: the published daily figure per exit point, with its revisions.

``gassco_exit_nominations``: one row each time the nominated volume Gassco publishes for an
exit point and gas day changes (gas day, exit point, the figure as published and as a number,
unit, publication time, source reference, time stored).

Expand-only: one new table; the downgrade drops only that table, and refuses while it
holds rows.
"""

import sqlalchemy as sa

from alembic import op

revision = "0111_gassco_exit_nominations"
down_revision = "0104_perf_tier1_indexes"
branch_labels = None
depends_on = None
# Reversibility, printed by the gated upgrade (scripts/ops/upgrade_database.py).
reversibility = "conditional"
reversibility_note = (
    "The downgrade drops gassco_exit_nominations and refuses while it holds any published "
    "figure; restore a verified backup taken before this revision instead."
)


def upgrade() -> None:
    op.create_table(
        "gassco_exit_nominations",
        sa.Column("record_id", sa.String(64), primary_key=True),
        sa.Column("gas_day", sa.Date(), nullable=False),
        sa.Column("exit_point", sa.String(96), nullable=False),
        sa.Column("is_total", sa.Boolean(), nullable=False),
        sa.Column("nomination", sa.Float(), nullable=False),
        sa.Column("value_text", sa.String(32), nullable=False),
        sa.Column("unit", sa.String(16), nullable=False),
        sa.Column("published_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_system", sa.String(32), nullable=False),
        sa.Column("source_reference", sa.String(160), nullable=False),
        sa.Column("ingested_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "gas_day", "exit_point", "published_at_utc",
            name="uq_gassco_exit_nominations_point_publication",
        ),
    )
    op.create_index(
        "ix_gassco_exit_nominations_gas_day_point",
        "gassco_exit_nominations",
        ["gas_day", "exit_point"],
    )


def downgrade() -> None:
    migration = op.get_context()
    if migration.as_sql:
        # Offline (``alembic downgrade --sql``) there is no database to count rows in: the
        # script says so, and the guard runs when the downgrade is applied to a live database.
        migration.impl.static_output(
            "-- 0111_gassco_exit_nominations: the downgrade refuses on a live database while "
            "nominations are held; this offline script cannot check that."
        )
    else:
        held = op.get_bind().execute(
            sa.text("SELECT count(*) FROM gassco_exit_nominations")
        ).scalar()
        if held:
            raise RuntimeError(
                f"refusing to downgrade below 0111_gassco_exit_nominations: {held} published "
                "nomination figure(s) are held and would be deleted; restore a verified backup "
                "taken before this revision instead"
            )
    op.drop_index(
        "ix_gassco_exit_nominations_gas_day_point", table_name="gassco_exit_nominations"
    )
    op.drop_table("gassco_exit_nominations")
