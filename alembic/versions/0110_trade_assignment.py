"""A trade's decision link and look-alikes kept as different trades (D44, slice 3).

- ``captured_deals``: the decision behind a trade, which the ETRM does not hold:
  ``decision_kind`` (``opportunity`` or ``hedge_band``), ``decision_ref`` (the opportunity's id
  or the hedge band's contract id), ``decision_linked_by`` and ``decision_linked_at_utc``; and
  ``kept_beside`` (JSON, the deal keys of look-alike trades a trader said are different trades,
  so the Trades page stops showing them as the same trade twice). Every existing row has no
  decision and nothing kept beside it.

Expand-only. The downgrade drops the five columns only while no trade has a decision linked or
a look-alike kept beside it: with any held it refuses, and going back means restoring a verified
backup. Chained after ``0109_phone_trade_ticket``.
"""

import sqlalchemy as sa

from alembic import op

revision = "0110_trade_assignment"
down_revision = "0109_phone_trade_ticket"
branch_labels = None
depends_on = None
# Reversibility, printed by the gated upgrade (scripts/ops/upgrade_database.py).
reversibility = "conditional"
reversibility_note = (
    "The downgrade refuses while any trade has a decision linked or a look-alike kept beside "
    "it: going back would forget the decision behind each trade. Going back then means "
    "restoring a verified backup taken before this revision. With none held it drops the five "
    "empty columns; the trades, their trader, book, booking state and tickets are untouched."
)


def upgrade() -> None:
    with op.batch_alter_table("captured_deals") as batch:
        batch.add_column(sa.Column("decision_kind", sa.String(16), nullable=True))
        batch.add_column(sa.Column("decision_ref", sa.String(128), nullable=True))
        batch.add_column(sa.Column("decision_linked_by", sa.String(128), nullable=True))
        batch.add_column(sa.Column("decision_linked_at_utc", sa.DateTime(timezone=True),
                                   nullable=True))
        batch.add_column(sa.Column("kept_beside", sa.JSON(), nullable=True))


def downgrade() -> None:
    migration = op.get_context()
    if migration.as_sql:
        # Offline (``alembic downgrade --sql``) there is no database to count rows in: the
        # script says so, and the guard runs when the downgrade is applied to a live database.
        migration.impl.static_output(
            "-- 0110_trade_assignment: the downgrade refuses on a live database while a trade "
            "has a decision linked or a look-alike kept beside it; this offline script cannot "
            "check that."
        )
    else:
        refusal = _refusal(op.get_bind())
        if refusal:
            raise RuntimeError(refusal)
    with op.batch_alter_table("captured_deals") as batch:
        batch.drop_column("kept_beside")
        batch.drop_column("decision_linked_at_utc")
        batch.drop_column("decision_linked_by")
        batch.drop_column("decision_ref")
        batch.drop_column("decision_kind")


def _refusal(bind) -> str | None:
    """Why the downgrade must not run on this database, or None."""

    held = bind.execute(sa.text(
        "SELECT count(*) FROM captured_deals "
        "WHERE decision_kind IS NOT NULL OR decision_ref IS NOT NULL OR kept_beside IS NOT NULL"
    )).scalar()
    if held:
        return (
            f"refusing to downgrade below 0110_trade_assignment: {held} trade version(s) have a "
            "decision linked or a look-alike kept beside them (the earlier version would forget "
            "them); restore a verified backup taken before this revision instead"
        )
    return None
