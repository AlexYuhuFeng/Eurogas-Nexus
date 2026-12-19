"""LNG terminal marine and berthing rules, kept by hand and reviewed four-eyes.

Adds one table, ``lng_terminal_marine_rules``: what a terminal's published access code or
marine rules state about slot length, berthing window and its own wind, wave and visibility
limits, with the source document, who entered it, who reviewed it and a review-due date. Purely
additive: no existing table or column changes, and no row is written.

The downgrade drops the table and refuses while it holds a row (the rules are the firm's
reviewed records).
"""

import sqlalchemy as sa

from alembic import op

revision = "0002_lng_terminal_marine_rules"
down_revision = "0001_v1_0_baseline"
branch_labels = None
depends_on = None
reversibility = "conditional"
reversibility_note = (
    "The downgrade drops lng_terminal_marine_rules; it refuses while the table holds a row, "
    "because those rows are the firm's reviewed records. Export them first."
)


def upgrade() -> None:
    op.create_table(
        "lng_terminal_marine_rules",
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("terminal_id", sa.String(length=64), nullable=False),
        sa.Column("slot_days", sa.Float(), nullable=True),
        sa.Column("tides_per_slot", sa.Integer(), nullable=True),
        sa.Column("window_kind", sa.String(length=16), nullable=False),
        sa.Column("tidal_hours_around_high_water", sa.Float(), nullable=True),
        sa.Column("wind_limit_kn", sa.Float(), nullable=True),
        sa.Column("wave_limit_hs_m", sa.Float(), nullable=True),
        sa.Column("visibility_limit_m", sa.Float(), nullable=True),
        sa.Column("document_title", sa.String(length=256), nullable=False),
        sa.Column("document_url", sa.String(length=500), nullable=False),
        sa.Column("document_issued_on", sa.Date(), nullable=True),
        sa.Column("effective_from", sa.Date(), nullable=True),
        sa.Column("note", sa.String(length=400), nullable=False),
        sa.Column("review_due_on", sa.Date(), nullable=False),
        sa.Column("review_status", sa.String(length=16), nullable=False),
        sa.Column("recorded_by", sa.String(length=128), nullable=False),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewed_by", sa.String(length=128), nullable=True),
        sa.Column("reviewed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "review_status IN ('CANDIDATE', 'REVIEWED')", name="ck_lng_terminal_marine_review"
        ),
        sa.CheckConstraint(
            "window_kind IN ('tidal', 'daylight', 'none_stated')",
            name="ck_lng_terminal_marine_window",
        ),
        sa.PrimaryKeyConstraint("rule_id"),
    )
    op.create_index(
        "ix_lng_terminal_marine_terminal",
        "lng_terminal_marine_rules",
        ["terminal_id", "recorded_at_utc"],
        unique=False,
    )


def downgrade() -> None:
    if op.get_context().as_sql:
        op.get_context().impl.static_output(
            "-- 0002: the downgrade refuses on a live database while the table holds a row."
        )
    elif op.get_bind().execute(
        sa.text("SELECT 1 FROM lng_terminal_marine_rules LIMIT 1")
    ).first() is not None:
        raise RuntimeError(
            "lng_terminal_marine_rules holds rows (the firm's reviewed marine rules); export "
            "them before this downgrade drops the table."
        )
    op.drop_index("ix_lng_terminal_marine_terminal", table_name="lng_terminal_marine_rules")
    op.drop_table("lng_terminal_marine_rules")
