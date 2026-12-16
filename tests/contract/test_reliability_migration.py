"""CR-11 reliability migration/index contracts."""

from __future__ import annotations

from eurogas_nexus.db.models import AuditEventRecord, UserSessionRecord


def test_evidence_indexes_are_declared_on_models() -> None:
    session_indexes = {index.name for index in UserSessionRecord.__table__.indexes}
    assert "uq_user_sessions_token" in session_indexes

    audit_indexes = {index.name for index in AuditEventRecord.__table__.indexes}
    assert "ix_audit_events_actor_action" in audit_indexes
