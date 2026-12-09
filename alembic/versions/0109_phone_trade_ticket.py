"""A phone trade recorded once, and its pre-filled ETRM ticket (D44, slice 2).

- ``captured_deals``: ``call_reference`` (a phone trade's call reference, free text), and the
  last ETRM ticket made for the trade through the export contract ``etrm.ticket.v1``:
  ``ticket_id``, ``ticket_made_at_utc``, ``ticket_made_by``, ``ticket_file_name`` and
  ``tickets_made`` (how many were made; more than one only when a ticket was made again). Every
  existing row has no call reference and no ticket (``tickets_made`` 0). ``booking_state`` is
  unchanged: a ticket made is not a booking.

Expand-only. The downgrade drops the six columns only while no trade carries a call reference
or a ticket: with any held it refuses, and going back means restoring a verified backup.
Chained after ``0108_trade_booking_state``.
"""

import sqlalchemy as sa

from alembic import op

revision = "0109_phone_trade_ticket"
down_revision = "0108_trade_booking_state"
branch_labels = None
depends_on = None
# Reversibility, printed by the gated upgrade (scripts/ops/upgrade_database.py).
reversibility = "conditional"
reversibility_note = (
    "The downgrade refuses while any trade carries a call reference or an ETRM ticket made: "
    "going back would forget which phone trades were ticketed, and a ticket could be keyed "
    "twice. Going back then means restoring a verified backup taken before this revision. "
    "With none held it drops the six empty columns."
)


def upgrade() -> None:
    with op.batch_alter_table("captured_deals") as batch:
        batch.add_column(sa.Column("call_reference", sa.String(200), nullable=True))
        batch.add_column(sa.Column("ticket_id", sa.String(32), nullable=True))
        batch.add_column(sa.Column("ticket_made_at_utc", sa.DateTime(timezone=True),
                                   nullable=True))
        batch.add_column(sa.Column("ticket_made_by", sa.String(128), nullable=True))
        batch.add_column(sa.Column("ticket_file_name", sa.String(256), nullable=True))
        batch.add_column(sa.Column("tickets_made", sa.Integer(), nullable=False,
                                   server_default="0"))


def downgrade() -> None:
    migration = op.get_context()
    if migration.as_sql:
        # Offline (``alembic downgrade --sql``) there is no database to count rows in: the
        # script says so, and the guard runs when the downgrade is applied to a live database.
        migration.impl.static_output(
            "-- 0109_phone_trade_ticket: the downgrade refuses on a live database while a trade "
            "carries a call reference or a ticket; this offline script cannot check that."
        )
    else:
        refusal = _refusal(op.get_bind())
        if refusal:
            raise RuntimeError(refusal)
    with op.batch_alter_table("captured_deals") as batch:
        batch.drop_column("tickets_made")
        batch.drop_column("ticket_file_name")
        batch.drop_column("ticket_made_by")
        batch.drop_column("ticket_made_at_utc")
        batch.drop_column("ticket_id")
        batch.drop_column("call_reference")


def _refusal(bind) -> str | None:
    """Why the downgrade must not run on this database, or None."""

    held = bind.execute(sa.text(
        "SELECT count(*) FROM captured_deals "
        "WHERE call_reference IS NOT NULL OR ticket_id IS NOT NULL OR tickets_made > 0"
    )).scalar()
    if held:
        return (
            f"refusing to downgrade below 0109_phone_trade_ticket: {held} trade version(s) "
            "carry a call reference or an ETRM ticket (the earlier version would forget which "
            "phone trades were ticketed); restore a verified backup taken before this revision "
            "instead"
        )
    return None
