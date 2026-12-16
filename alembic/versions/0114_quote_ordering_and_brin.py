"""Market quotes nanosecond & sequence ordering columns plus PostgreSQL BRIN index.

Adds two nullable, portable ordering columns to ``market_quotes``:
* ``venue_ts_ns`` (``BIGINT``, nullable): Unix epoch nanoseconds when a licensed feed
  delivers sub-microsecond timestamps (int64 range 1970-2262, matching the representation
  popularized by Optiver's ``timestamp9`` without requiring a custom C extension on
  managed PostgreSQL).
* ``venue_sequence_num`` (``BIGINT``, nullable): monotonic venue sequence number for
  deterministic sub-microsecond tie-breaking across bursts.

Also adds a PostgreSQL-only BRIN index on ``market_quotes (observed_at_utc)`` for compact
time-range scans across multi-year quote history (skipped on SQLite).

Expand-only. The downgrade refuses while any quote row holds ``venue_ts_ns`` or
``venue_sequence_num``; with none held it drops the index and two empty columns.
Chained after ``0113_ai_call_audio``.
"""

import sqlalchemy as sa

from alembic import op

revision = "0114_quote_ordering_and_brin"
down_revision = "0113_ai_call_audio"
branch_labels = None
depends_on = None
reversibility = "conditional"
reversibility_note = (
    "The downgrade refuses while any market_quotes row holds a venue_ts_ns or "
    "venue_sequence_num value: going back would lose sub-microsecond ordering metadata. "
    "Going back then means restoring a verified backup taken before this revision. "
    "With none held it drops the BRIN index and the two empty columns; every quote stays."
)


def upgrade() -> None:
    from eurogas_nexus.db.migration_rules import create_index_nonblocking

    with op.batch_alter_table("market_quotes") as batch:
        batch.add_column(sa.Column("venue_ts_ns", sa.BigInteger(), nullable=True))
        batch.add_column(sa.Column("venue_sequence_num", sa.BigInteger(), nullable=True))
    bind = op.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        create_index_nonblocking(
            "ix_market_quotes_observed_brin",
            "market_quotes",
            ["observed_at_utc"],
            postgresql_using="brin",
        )


def downgrade() -> None:
    migration = op.get_context()
    if migration.as_sql:
        migration.impl.static_output(
            "-- 0114_quote_ordering_and_brin: the downgrade refuses on a live database while "
            "a market quote holds venue_ts_ns or venue_sequence_num; this offline script "
            "cannot check that."
        )
    else:
        held = op.get_bind().execute(
            sa.text(
                "SELECT 1 FROM market_quotes "
                "WHERE venue_ts_ns IS NOT NULL OR venue_sequence_num IS NOT NULL LIMIT 1"
            )
        ).first()
        if held is not None:
            raise RuntimeError(
                "Refusing to drop market_quotes.venue_ts_ns / venue_sequence_num: "
                "one or more quote rows hold ordering metadata. Restore a verified backup "
                "taken before 0114_quote_ordering_and_brin."
            )
    bind = op.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        op.drop_index("ix_market_quotes_observed_brin", table_name="market_quotes")
    with op.batch_alter_table("market_quotes") as batch:
        batch.drop_column("venue_sequence_num")
        batch.drop_column("venue_ts_ns")
