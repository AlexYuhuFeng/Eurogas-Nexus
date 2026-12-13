"""Beach delivery: nominations and allocations, benchmark values, staged capacity bookings.

Expand-only:

- ``beach_daily_quantities``: each revision of an upstream seller's nomination for a gas day
  of a beach contract as received, and of the allocation (metered quantity), in the contract's
  unit, typed by a trader or imported, with the contract's book (book isolation applies
  through ``book_id``);
- ``beach_benchmark_values``: the values of the benchmark a beach contract is priced on, per
  gas day or month, typed by hand or imported from the customer's own exported file (licensed
  assessments enter only this way; the product never fetches them), firm-wide, append-only;
- ``capacity_bookings`` gains nullable columns for a beach contract's staged capacity plan:
  the contract and stage a booking serves, who booked it and when, who recorded it, its
  confirmation, and a ``simulated`` flag (false for every existing row);
- ``gas_day_nomination_events`` gains a nullable ``sent_at_utc``: when an instruction or a
  nomination was actually sent, as the person or the import states it, kept apart from when it
  was recorded (``recorded_at_utc``); it is what a deadline is read against.

A beach contract itself is a row of ``upstream_resource_contracts`` of kind ``BEACH_SUPPLY``
(``kind_terms`` ``beach-supply/v1``); the instruction to the scheduling agent is a
``gas_day_nomination_events`` row, and the newest nomination and allocation are mirrored to
``contract_daily_deliveries``; no other column of those tables changes. Chained after
``0104_perf_tier1_indexes``.
"""

import sqlalchemy as sa

from alembic import op

revision = "0105_beach_delivery"
down_revision = "0104_perf_tier1_indexes"
branch_labels = None
depends_on = None
# Reversibility, printed by the gated upgrade (scripts/ops/upgrade_database.py).
reversibility = "conditional"
reversibility_note = (
    "The downgrade drops the received nominations and allocations, the benchmark values, the "
    "beach columns of capacity_bookings (the stage, who booked and confirmed) and when an "
    "instruction was sent, so on a live database it refuses while any of them is held; "
    "going back then means restoring a verified backup taken before this revision."
)

_TS = sa.DateTime(timezone=True)

_BOOKING_COLUMNS = (
    ("contract_id", sa.String(128)),
    ("stage_key", sa.String(32)),
    ("booked_by", sa.String(128)),
    ("booked_at_utc", _TS),
    ("recorded_by", sa.String(128)),
    ("confirmed_by", sa.String(128)),
    ("confirmed_at_utc", _TS),
    ("confirmation_reference", sa.String(128)),
)


def upgrade() -> None:
    op.create_table(
        "beach_daily_quantities",
        sa.Column("quantity_id", sa.String(40), primary_key=True),
        sa.Column("contract_id", sa.String(128), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("book_id", sa.String(64), nullable=True),
        sa.Column("gas_day", sa.Date(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Numeric(20, 6), nullable=False),
        sa.Column("quantity_unit", sa.String(8), nullable=False),
        sa.Column("quantity_mwh", sa.Numeric(20, 6), nullable=False),
        sa.Column("received_at_utc", _TS, nullable=False),
        sa.Column("origin", sa.String(8), nullable=False),
        sa.Column("recorded_by", sa.String(128), nullable=False),
        sa.Column("recorded_at_utc", _TS, nullable=False),
        sa.Column("source_reference", sa.String(256), nullable=True),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("simulated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.UniqueConstraint("contract_id", "gas_day", "kind", "revision",
                            name="uq_beach_daily_quantities_revision"),
        sa.CheckConstraint("kind IN ('nomination', 'allocation')",
                           name="ck_beach_daily_quantities_kind"),
        sa.CheckConstraint("origin IN ('hand', 'import')",
                           name="ck_beach_daily_quantities_origin"),
    )
    op.create_index("ix_beach_daily_quantities_day", "beach_daily_quantities",
                    ["contract_id", "gas_day", "kind"])
    op.create_table(
        "beach_benchmark_values",
        sa.Column("value_id", sa.String(40), primary_key=True),
        sa.Column("series", sa.String(32), nullable=False),
        sa.Column("period_kind", sa.String(8), nullable=False),
        sa.Column("period", sa.String(10), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("value", sa.Numeric(20, 6), nullable=False),
        sa.Column("unit", sa.String(16), nullable=False),
        sa.Column("licence", sa.String(8), nullable=False),
        sa.Column("origin", sa.String(8), nullable=False),
        sa.Column("entered_by", sa.String(128), nullable=False),
        sa.Column("entered_at_utc", _TS, nullable=False),
        sa.Column("source_file", sa.String(256), nullable=True),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("simulated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.UniqueConstraint("series", "period", "revision",
                            name="uq_beach_benchmark_values_revision"),
        sa.CheckConstraint("period_kind IN ('gas_day', 'month')",
                           name="ck_beach_benchmark_values_period_kind"),
        sa.CheckConstraint("licence IN ('licensed', 'public')",
                           name="ck_beach_benchmark_values_licence"),
        sa.CheckConstraint("origin IN ('hand', 'import')",
                           name="ck_beach_benchmark_values_origin"),
    )
    op.create_index("ix_beach_benchmark_values_period", "beach_benchmark_values",
                    ["series", "period"])
    with op.batch_alter_table("capacity_bookings") as batch:
        for name, kind in _BOOKING_COLUMNS:
            batch.add_column(sa.Column(name, kind, nullable=True))
        batch.add_column(sa.Column("simulated", sa.Boolean(), nullable=False,
                                   server_default=sa.false()))
        batch.create_index("ix_capacity_bookings_contract", ["contract_id", "stage_key"])
    with op.batch_alter_table("gas_day_nomination_events") as batch:
        batch.add_column(sa.Column("sent_at_utc", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    migration = op.get_context()
    if migration.as_sql:
        # Offline (``alembic downgrade --sql``) there is no database to count rows in: the
        # script says so, and the guard runs when the downgrade is applied to a live database.
        migration.impl.static_output(
            "-- 0105_beach_delivery: the downgrade refuses on a live database while beach "
            "records are held; this offline script cannot check that."
        )
    else:
        refusal = _refusal(op.get_bind())
        if refusal:
            raise RuntimeError(refusal)
    with op.batch_alter_table("gas_day_nomination_events") as batch:
        batch.drop_column("sent_at_utc")
    with op.batch_alter_table("capacity_bookings") as batch:
        batch.drop_index("ix_capacity_bookings_contract")
        batch.drop_column("simulated")
        for name, _kind in reversed(_BOOKING_COLUMNS):
            batch.drop_column(name)
    op.drop_index("ix_beach_benchmark_values_period", table_name="beach_benchmark_values")
    op.drop_table("beach_benchmark_values")
    op.drop_index("ix_beach_daily_quantities_day", table_name="beach_daily_quantities")
    op.drop_table("beach_daily_quantities")


#: What the downgrade would delete: table -> the rows that hold beach records.
_HELD = {
    "beach_daily_quantities": "",
    "beach_benchmark_values": "",
    "capacity_bookings": " WHERE "
    + " OR ".join(f"{name} IS NOT NULL" for name, _kind in _BOOKING_COLUMNS),
    "gas_day_nomination_events": " WHERE sent_at_utc IS NOT NULL",
}


def _refusal(bind) -> str | None:
    """Why the downgrade must not run on this database, or None."""

    held = {
        table: bind.execute(sa.text(f"SELECT count(*) FROM {table}{where}")).scalar() or 0
        for table, where in _HELD.items()
    }
    if any(held.values()):
        counts = ", ".join(f"{count} in {table}" for table, count in held.items() if count)
        return (
            f"refusing to downgrade below 0105_beach_delivery: the beach records ({counts}) "
            "would be deleted; restore a verified backup taken before this revision instead"
        )
    return None
