"""AI call records: one row per model call through the one call path (owner, 2026-12-15).

``ai_call_records``: time, use, outcome and reason, provider and model, cache and fallback,
attempts, tokens in and out, cost from the declared price table (null when no price is
declared), latency, principal and correlation id, prompt version. No prompt or reply text.

Expand-only: one new table; the downgrade drops only that table, and refuses while it
holds rows.
"""

import sqlalchemy as sa

from alembic import op

revision = "0112_ai_call_records"
down_revision = "0111_gassco_exit_nominations"
branch_labels = None
depends_on = None
# Reversibility, printed by the gated upgrade (scripts/ops/upgrade_database.py).
reversibility = "conditional"
reversibility_note = (
    "The downgrade drops ai_call_records and refuses while it holds any call record; restore "
    "a verified backup taken before this revision instead."
)


def upgrade() -> None:
    op.create_table(
        "ai_call_records",
        sa.Column("record_id", sa.String(64), primary_key=True),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.Column("feature", sa.String(64), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(160), nullable=False, server_default=""),
        sa.Column("provider", sa.String(64), nullable=True),
        sa.Column("model", sa.String(128), nullable=True),
        sa.Column("cache", sa.String(8), nullable=False, server_default="off"),
        sa.Column("fallback", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cost", sa.Numeric(14, 6), nullable=True),
        sa.Column("cost_currency", sa.String(3), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("principal_id", sa.String(64), nullable=True),
        sa.Column("correlation_id", sa.String(64), nullable=True),
        sa.Column("prompt_version", sa.String(64), nullable=True),
    )
    op.create_index(
        "ix_ai_call_records_created_feature", "ai_call_records", ["created_at_utc", "feature"]
    )


def downgrade() -> None:
    migration = op.get_context()
    if migration.as_sql:
        migration.impl.static_output(
            "-- 0112_ai_call_records: the downgrade refuses on a live database while call "
            "records are held; this offline script cannot check that."
        )
    else:
        held = op.get_bind().execute(sa.text("SELECT count(*) FROM ai_call_records")).scalar()
        if held:
            raise RuntimeError(
                f"refusing to downgrade below 0112_ai_call_records: {held} AI call record(s) "
                "are held and would be deleted; restore a verified backup taken before this "
                "revision instead"
            )
    op.drop_index("ix_ai_call_records_created_feature", table_name="ai_call_records")
    op.drop_table("ai_call_records")
