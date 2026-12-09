"""Contract term bank: each term of a contract as revisions, and the documents read for it.

Expand-only: two new tables. ``contract_terms`` holds one row per revision of one term of one
contract (type, typed parameters, status, origin, page and words, who and why);
``contract_documents`` holds each document read as metadata and its SHA-256, never the file.
Both carry the contract's book. Nothing else changes. Chained after
``0106_benchmark_methodology``.
"""

import sqlalchemy as sa

from alembic import op

revision = "0107_contract_term_bank"
down_revision = "0106_benchmark_methodology"
branch_labels = None
depends_on = None
# Reversibility, printed by the gated upgrade (scripts/ops/upgrade_database.py).
reversibility = "conditional"
reversibility_note = (
    "The downgrade drops every contract's recorded terms and the list of documents read (the "
    "contracts and their own terms are untouched), so on a live database it refuses while any "
    "is held; going back then means restoring a verified backup taken before this revision."
)

_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "contract_terms",
        sa.Column("term_row_id", sa.String(40), primary_key=True),
        sa.Column("contract_id", sa.String(128), nullable=False),
        sa.Column("book_id", sa.String(64), nullable=True),
        sa.Column("term_key", sa.String(48), nullable=False),
        sa.Column("term_type", sa.String(32), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("params_json", sa.JSON(), nullable=False),
        sa.Column("origin", sa.String(12), nullable=False),
        sa.Column("document_id", sa.String(40), nullable=True),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("evidence", sa.String(2000), nullable=True),
        sa.Column("note", sa.String(300), nullable=True),
        sa.Column("recorded_by", sa.String(128), nullable=False),
        sa.Column("recorded_at_utc", _TS, nullable=False),
        sa.Column("reason", sa.String(500), nullable=True),
        sa.UniqueConstraint("contract_id", "term_key", "revision",
                            name="uq_contract_terms_revision"),
        sa.CheckConstraint("status IN ('proposed', 'confirmed', 'rejected', 'removed')",
                           name="ck_contract_terms_status"),
        sa.CheckConstraint("origin IN ('document', 'hand', 'model')",
                           name="ck_contract_terms_origin"),
    )
    op.create_index("ix_contract_terms_contract", "contract_terms", ["contract_id"])
    op.create_table(
        "contract_documents",
        sa.Column("document_id", sa.String(40), primary_key=True),
        sa.Column("contract_id", sa.String(128), nullable=False),
        sa.Column("book_id", sa.String(64), nullable=True),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("file_name", sa.String(128), nullable=False),
        sa.Column("pages", sa.Integer(), nullable=False),
        sa.Column("text_pages", sa.Integer(), nullable=False),
        sa.Column("ocr_pages", sa.Integer(), nullable=False),
        sa.Column("signature_fields", sa.Integer(), nullable=False),
        sa.Column("read_by", sa.String(128), nullable=False),
        sa.Column("read_at_utc", _TS, nullable=False),
    )
    op.create_index("ix_contract_documents_contract", "contract_documents", ["contract_id"])


def downgrade() -> None:
    migration = op.get_context()
    if migration.as_sql:
        # Offline (``alembic downgrade --sql``) there is no database to count rows in: the
        # script says so, and the guard runs when the downgrade is applied to a live database.
        migration.impl.static_output(
            "-- 0107_contract_term_bank: the downgrade refuses on a live database while "
            "recorded contract terms are held; this offline script cannot check that."
        )
    else:
        refusal = _refusal(op.get_bind())
        if refusal:
            raise RuntimeError(refusal)
    op.drop_index("ix_contract_documents_contract", table_name="contract_documents")
    op.drop_table("contract_documents")
    op.drop_index("ix_contract_terms_contract", table_name="contract_terms")
    op.drop_table("contract_terms")


_HELD_TABLES = ("contract_terms", "contract_documents")


def _refusal(bind) -> str | None:
    """Why the downgrade must not run on this database, or None."""

    held = {
        table: bind.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar() or 0
        for table in _HELD_TABLES
    }
    if any(held.values()):
        counts = ", ".join(f"{count} in {table}" for table, count in held.items() if count)
        return (
            "refusing to downgrade below 0107_contract_term_bank: the recorded contract terms "
            f"({counts}) would be deleted; restore a verified backup taken before this revision "
            "instead"
        )
    return None
