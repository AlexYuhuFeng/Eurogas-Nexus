"""A contract's term bank and the documents its terms were read from (migration ``0107``).

``contract_terms``: one row per revision of one term of one contract
(``domain/contracts/term_bank``): its type, typed parameters, status (``proposed``,
``confirmed``, ``rejected``, ``removed``), where it came from (``document`` read by the
product, ``hand`` typed by a person, ``model`` proposed by the model and grounded in the
document's words) with the page and words, who recorded it and why. Rows are never changed; a
change is a new revision. Only a confirmed term drives a calculation.

``contract_documents``: each signed or scanned copy read for a contract, as metadata only: its
SHA-256, file name, page counts, how many pages were read by OCR and how many digital signature
fields it holds filled. The document itself is not kept.

Both carry the contract's book, so book isolation applies (``db/book_scope``).

合同条款库与合同文件：条款逐修订保存（类型、参数、状态、来源页码与原文、记录人）；
文件仅保存元数据与 SHA-256，不保存文件本身；均按合同所属账簿隔离。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, CheckConstraint, DateTime, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from eurogas_nexus.db.base import Base


class ContractTermRecord(Base):
    """One revision of one term of one contract."""

    __tablename__ = "contract_terms"
    __table_args__ = (
        UniqueConstraint("contract_id", "term_key", "revision",
                         name="uq_contract_terms_revision"),
        CheckConstraint("status IN ('proposed', 'confirmed', 'rejected', 'removed')",
                        name="ck_contract_terms_status"),
        CheckConstraint("origin IN ('document', 'hand', 'model')",
                        name="ck_contract_terms_origin"),
        Index("ix_contract_terms_contract", "contract_id"),
    )

    term_row_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    contract_id: Mapped[str] = mapped_column(String(128), nullable=False)
    book_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    term_key: Mapped[str] = mapped_column(String(48), nullable=False)
    term_type: Mapped[str] = mapped_column(String(32), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False)
    params_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    origin: Mapped[str] = mapped_column(String(12), nullable=False)
    #: The document the term was read from (``contract_documents.document_id``), its page and
    #: the words it rests on; ``None`` for a term typed by hand.
    document_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    recorded_by: Mapped[str] = mapped_column(String(128), nullable=False)
    recorded_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)


class ContractDocumentRecord(Base):
    """A signed or scanned copy of a contract that was read, as metadata only."""

    __tablename__ = "contract_documents"
    __table_args__ = (Index("ix_contract_documents_contract", "contract_id"),)

    document_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    contract_id: Mapped[str] = mapped_column(String(128), nullable=False)
    book_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    file_name: Mapped[str] = mapped_column(String(128), nullable=False)
    pages: Mapped[int] = mapped_column(Integer, nullable=False)
    text_pages: Mapped[int] = mapped_column(Integer, nullable=False)
    ocr_pages: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Digital signature fields with a signature in them; not validated (no certificate check).
    signature_fields: Mapped[int] = mapped_column(Integer, nullable=False)
    read_by: Mapped[str] = mapped_column(String(128), nullable=False)
    read_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
