"""Benchmark methodology versions: what a benchmark prices and how a period's value is formed.

Expand-only: one new table, ``benchmark_methodology_versions``, one row per approved version of
one series' methodology (the typed ``benchmark-methodology/v1`` body, since when it is in force,
who recorded it and the approved proposal when a second person approved it, P-17). Firm-wide,
append-only; nothing else changes. Chained after ``0105_beach_delivery``.
"""

import sqlalchemy as sa

from alembic import op

revision = "0106_benchmark_methodology"
down_revision = "0105_beach_delivery"
branch_labels = None
depends_on = None
# Reversibility, printed by the gated upgrade (scripts/ops/upgrade_database.py).
reversibility = "conditional"
reversibility_note = (
    "The downgrade drops the recorded methodology versions (reads would fall back to the "
    "shipped baseline), so on a live database it refuses while any is held; going back then "
    "means restoring a verified backup taken before this revision."
)

_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "benchmark_methodology_versions",
        sa.Column("row_id", sa.String(40), primary_key=True),
        sa.Column("series", sa.String(32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("body_json", sa.JSON(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("recorded_by", sa.String(128), nullable=False),
        sa.Column("recorded_at_utc", _TS, nullable=False),
        sa.Column("reason", sa.String(500), nullable=True),
        sa.Column("change_id", sa.String(40), nullable=True),
        sa.Column("approved_by", sa.String(128), nullable=True),
        sa.Column("notice_sha256", sa.String(64), nullable=True),
        sa.Column("model_drafted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.UniqueConstraint("series", "version", name="uq_benchmark_methodology_version"),
    )
    op.create_index("ix_benchmark_methodology_series", "benchmark_methodology_versions",
                    ["series"])


def downgrade() -> None:
    migration = op.get_context()
    if migration.as_sql:
        # Offline (``alembic downgrade --sql``) there is no database to count rows in: the
        # script says so, and the guard runs when the downgrade is applied to a live database.
        migration.impl.static_output(
            "-- 0106_benchmark_methodology: the downgrade refuses on a live database while "
            "recorded methodology versions are held; this offline script cannot check that."
        )
    else:
        refusal = _refusal(op.get_bind())
        if refusal:
            raise RuntimeError(refusal)
    op.drop_index("ix_benchmark_methodology_series", table_name="benchmark_methodology_versions")
    op.drop_table("benchmark_methodology_versions")


_HELD_TABLES = ("benchmark_methodology_versions",)


def _refusal(bind) -> str | None:
    """Why the downgrade must not run on this database, or None."""

    held = {
        table: bind.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar() or 0
        for table in _HELD_TABLES
    }
    if any(held.values()):
        counts = ", ".join(f"{count} in {table}" for table, count in held.items() if count)
        return (
            "refusing to downgrade below 0106_benchmark_methodology: the recorded methodology "
            f"versions ({counts}) would be deleted; restore a verified backup taken before this "
            "revision instead"
        )
    return None
