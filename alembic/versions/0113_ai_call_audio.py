"""AI call records for speech to text: seconds and bytes of audio (owner, 2026-12-15).

Dictation into the search bar sends a short recording through the one call path
(``application/ai_call.transcribe_speech``). Its call record carries the audio's length and
size where a text call carries tokens: ``ai_call_records.audio_seconds`` and ``audio_bytes``,
nullable, null on every text call. No audio and no text is held.

Expand-only. The downgrade drops the two columns only while no call record holds audio
figures: with any held it refuses, and going back means restoring a verified backup.
Chained after ``0112_ai_call_records``.
"""

import sqlalchemy as sa

from alembic import op

revision = "0113_ai_call_audio"
down_revision = "0112_ai_call_records"
branch_labels = None
depends_on = None
# Reversibility, printed by the gated upgrade (scripts/ops/upgrade_database.py).
reversibility = "conditional"
reversibility_note = (
    "The downgrade refuses while any AI call record holds the seconds or bytes of a dictation "
    "clip: going back would lose what those calls used. Going back then means restoring a "
    "verified backup taken before this revision. With none held it drops the two empty "
    "columns; every call record stays."
)


def upgrade() -> None:
    with op.batch_alter_table("ai_call_records") as batch:
        batch.add_column(sa.Column("audio_seconds", sa.Numeric(7, 2), nullable=True))
        batch.add_column(sa.Column("audio_bytes", sa.Integer(), nullable=True))


def downgrade() -> None:
    migration = op.get_context()
    if migration.as_sql:
        migration.impl.static_output(
            "-- 0113_ai_call_audio: the downgrade refuses on a live database while a call "
            "record holds audio figures; this offline script cannot check that."
        )
    else:
        held = op.get_bind().execute(sa.text(
            "SELECT count(*) FROM ai_call_records "
            "WHERE audio_seconds IS NOT NULL OR audio_bytes IS NOT NULL"
        )).scalar()
        if held:
            raise RuntimeError(
                f"refusing to downgrade below 0113_ai_call_audio: {held} AI call record(s) hold "
                "the seconds or bytes of a dictation clip and would lose them; restore a "
                "verified backup taken before this revision instead"
            )
    with op.batch_alter_table("ai_call_records") as batch:
        batch.drop_column("audio_bytes")
        batch.drop_column("audio_seconds")
