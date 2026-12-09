"""Publisher consents: an administrator's withdrawal of a written consent, and polite fetching.

- ``publisher_consent_states``: one row per publisher whose shipped consent record
  (``reference_data/publisher_consents.toml``) an administrator withdrew or restored: when, by
  whom and why. No row means the shipped record is in force.
- ``watched_publications``: three more states (``consent_withdrawn``, ``not_implemented``,
  ``site_refuses``), the count of failed checks in a row and the time before which the next
  check waits (back-off on errors, a publisher's ``Retry-After``).

Expand-only. The downgrade drops the table and the two columns only while no consent state is
recorded: a withdrawal forgotten by a downgrade would let the product fetch a withdrawn
publisher again, so with rows held it refuses and going back means restoring a verified
backup. It leaves the widened state
check in place (no row is rewritten in a migration); code of the earlier version never writes
the three new states. Chained after ``0101_regas_auction_cases``.
"""

import sqlalchemy as sa

from alembic import op

revision = "0102_publisher_consents"
down_revision = "0101_regas_auction_cases"
branch_labels = None
depends_on = None
# Reversibility, printed by the gated upgrade (scripts/ops/upgrade_database.py).
reversibility = "conditional"
reversibility_note = (
    "The downgrade refuses while any publisher consent withdrawal or restoration is recorded, "
    "or a watched publication is stopped because consent was withdrawn or the site refuses: "
    "going back would let the product fetch them again. Going back then means "
    "restoring a verified backup taken before this revision. With no consent state recorded "
    "the downgrade drops the table and forgets each watched publication's failure count."
)

_EARLIER_STATES = ("'current', 'needs_confirmation', 'unreachable', 'never_fetched', "
                   "'hand_maintained', 'link_only'")
_NEW_STATES = _EARLIER_STATES + ", 'consent_withdrawn', 'not_implemented', 'site_refuses'"


def upgrade() -> None:
    op.create_table(
        "publisher_consent_states",
        sa.Column("publisher_id", sa.String(64), primary_key=True),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("withdrawn_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawn_by", sa.String(128), nullable=True),
        sa.Column("reason", sa.String(500), nullable=False, server_default=""),
        sa.Column("restored_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("restored_by", sa.String(128), nullable=True),
        sa.Column("updated_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("state IN ('withdrawn', 'in_force')",
                           name="ck_publisher_consent_states_state"),
    )
    with op.batch_alter_table("watched_publications") as batch:
        batch.drop_constraint("ck_watched_publications_state", type_="check")
        batch.create_check_constraint("ck_watched_publications_state", f"state IN ({_NEW_STATES})")
        batch.add_column(sa.Column("consecutive_failures", sa.Integer(), nullable=False,
                                   server_default="0"))
        batch.add_column(sa.Column("next_check_at_utc", sa.DateTime(timezone=True),
                                   nullable=True))


def downgrade() -> None:
    migration = op.get_context()
    if migration.as_sql:
        # Offline (``alembic downgrade --sql``) there is no database to count rows in: the
        # script says so, and the guard runs when the downgrade is applied to a live database.
        migration.impl.static_output(
            "-- 0102_publisher_consents: the downgrade refuses on a live database while consent "
            "states or refusing publications are held; this offline script cannot check that."
        )
    else:
        refusal = _refusal(op.get_bind())
        if refusal:
            raise RuntimeError(refusal)
    with op.batch_alter_table("watched_publications") as batch:
        batch.drop_column("next_check_at_utc")
        batch.drop_column("consecutive_failures")
    op.drop_table("publisher_consent_states")


def _refusal(bind) -> str | None:
    """Why the downgrade must not run on this database, or None."""

    held = bind.execute(sa.text("SELECT count(*) FROM publisher_consent_states")).scalar()
    if held:
        return (
            f"refusing to downgrade below 0102_publisher_consents: {held} publisher consent "
            "state(s) are recorded (withdrawals would be forgotten and fetching resume); "
            "restore a verified backup taken before this revision instead"
        )
    # A publication stopped because consent was withdrawn or the site refuses: the earlier
    # version knows neither state and would fetch it again.
    refusing = bind.execute(sa.text(
        "SELECT count(*) FROM watched_publications "
        "WHERE state IN ('consent_withdrawn', 'site_refuses')"
    )).scalar()
    if refusing:
        return (
            f"refusing to downgrade below 0102_publisher_consents: {refusing} watched "
            "publication(s) are stopped because consent was withdrawn or the site refuses "
            "(the earlier version would fetch them again); restore a verified backup taken "
            "before this revision instead"
        )
    return None
