"""Identity principal and API-key repository (R32)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from eurogas_nexus.db.models.identity import IdentityApiKeyRecord, IdentityPrincipalRecord
from eurogas_nexus.domain.identity.principal import normalize_principal
from eurogas_nexus.security.identity import (
    AuthenticatedPrincipal,
    IdentityAuthError,
    generate_api_key,
    parse_identity_bearer,
    role_value,
    verify_key_hash,
)


def list_identity_principals(session: Session) -> list[dict]:
    """List active and disabled identities with key metadata (never hashes)."""

    rows = session.query(IdentityPrincipalRecord).order_by(IdentityPrincipalRecord.principal_id)
    from eurogas_nexus.db.models.identity import IdentityLocalCredentialRecord

    keys_by_principal: dict[str, list[IdentityApiKeyRecord]] = {}
    for key in (
        session.query(IdentityApiKeyRecord).order_by(IdentityApiKeyRecord.created_at_utc).all()
    ):
        keys_by_principal.setdefault(key.principal_id, []).append(key)
    credentials = {
        row.principal_id: row for row in session.query(IdentityLocalCredentialRecord).all()
    }
    principals = rows.all()
    history = principals_with_history(session, [row.principal_id for row in principals])
    return [
        {
            **_principal_payload(
                row,
                keys_by_principal.get(row.principal_id, []),
                credentials.get(row.principal_id),
            ),
            # Whether DELETE would be accepted: never signed in, no key, no session, no act.
            "deletable": row.principal_id not in history
            and row.last_login_at_utc is None
            and not keys_by_principal.get(row.principal_id),
        }
        for row in principals
    ]


def principals_with_history(session: Session, principal_ids: list[str]) -> set[str]:
    """Those of ``principal_ids`` who acted (an audit event as actor) or held a session."""

    from eurogas_nexus.db.models import AuditEventRecord
    from eurogas_nexus.db.models.identity import UserSessionRecord

    ids = [value for value in principal_ids if value]
    if not ids:
        return set()
    acted = {
        value
        for (value,) in session.query(AuditEventRecord.principal)
        .filter(AuditEventRecord.principal.in_(ids))
        .distinct()
        .all()
    }
    sessions = {
        value
        for (value,) in session.query(UserSessionRecord.principal_id)
        .filter(UserSessionRecord.principal_id.in_(ids))
        .distinct()
        .all()
    }
    return acted | sessions


def identity_principal_payload(session: Session, principal_id: str) -> dict | None:
    """One principal as the users list shows it (key metadata and account state)."""

    from eurogas_nexus.db.models.identity import IdentityLocalCredentialRecord

    row = get_identity_principal(session, principal_id)
    if row is None:
        return None
    keys = (
        session.query(IdentityApiKeyRecord)
        .filter(IdentityApiKeyRecord.principal_id == principal_id)
        .order_by(IdentityApiKeyRecord.created_at_utc)
        .all()
    )
    payload = _principal_payload(
        row, keys, session.get(IdentityLocalCredentialRecord, principal_id)
    )
    payload["deletable"] = (
        principal_id not in principals_with_history(session, [principal_id])
        and row.last_login_at_utc is None
        and not keys
    )
    return payload


def get_identity_principal(session: Session, principal_id: str) -> IdentityPrincipalRecord | None:
    """Fetch one identity principal by id."""

    return session.get(IdentityPrincipalRecord, principal_id)


def create_identity_principal(
    session: Session,
    *,
    name: str,
    display_name: str,
    role: str,
    principal_type: str = "USER",
    data_scopes: list[str] | None = None,
    now_utc: datetime | None = None,
) -> IdentityPrincipalRecord:
    """Create a local identity principal and return it (no key yet)."""

    normalized_name = normalize_principal(name)
    normalized_type = (principal_type or "USER").strip().upper()
    if normalized_type not in {"USER", "SERVICE"}:
        raise IdentityAuthError(
            code="identity_principal_type_invalid",
            status_code=422,
            message="principal_type must be USER or SERVICE.",
        )
    role_value(role)
    now = _as_utc(now_utc or datetime.now(UTC))
    row = IdentityPrincipalRecord(
        principal_id=f"principal-{uuid4().hex[:12]}",
        principal_type=normalized_type,
        name=normalized_name,
        display_name=(display_name or "").strip() or normalized_name,
        role=role.strip().upper(),
        roles=[role.strip().upper()],
        email=None,
        identity_source="LOCAL",
        status="ACTIVE",
        data_scopes=[
            _normalize_scope(scope) for scope in (data_scopes or []) if _normalize_scope(scope)
        ],
        created_at_utc=now,
        updated_at_utc=now,
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        raise IdentityAuthError(
            code="identity_principal_exists",
            status_code=409,
            message=f"Identity name {normalized_name!r} already exists.",
        ) from exc
    return row


def disable_identity_principal(
    session: Session,
    principal_id: str,
    *,
    now_utc: datetime | None = None,
) -> IdentityPrincipalRecord | None:
    """Disable a principal; keys and sessions stop authenticating immediately."""

    row = get_identity_principal(session, principal_id)
    if row is None:
        return None
    now = _as_utc(now_utc or datetime.now(UTC))
    row.status = "DISABLED"
    row.updated_at_utc = now
    from eurogas_nexus.db.models.identity import UserSessionRecord

    session.query(UserSessionRecord).filter(
        UserSessionRecord.principal_id == principal_id,
        UserSessionRecord.revoked_at_utc.is_(None),
    ).update({"revoked_at_utc": now}, synchronize_session=False)
    session.flush()
    return row


def create_identity_api_key(
    session: Session,
    principal_id: str,
    *,
    display_name: str = "default",
    expires_at_utc: datetime | None = None,
    scopes: list[str] | None = None,
    created_by: str | None = None,
    now_utc: datetime | None = None,
) -> tuple[IdentityApiKeyRecord, str]:
    """Create one hashed bearer key for an active principal.

    Returns the record and the one-time plaintext bearer. The repository and
    DB never see the plaintext again.
    """

    principal = get_identity_principal(session, principal_id)
    if principal is None:
        raise IdentityAuthError(
            code="identity_principal_not_found",
            status_code=404,
            message=f"Identity principal {principal_id!r} not found.",
        )
    if principal.status != "ACTIVE":
        raise IdentityAuthError(
            code="identity_principal_disabled",
            status_code=403,
            message="Identity principal is not active.",
        )
    now = _as_utc(now_utc or datetime.now(UTC))
    key_id = uuid4().hex[:24]
    key = generate_api_key(key_id=key_id, display_name=(display_name or "default").strip())
    row = IdentityApiKeyRecord(
        key_id=key.key_id,
        principal_id=principal.principal_id,
        key_hash=key.key_hash,
        key_prefix=key.key_prefix,
        display_name=key.display_name,
        expires_at_utc=expires_at_utc,
        last_used_at_utc=None,
        created_at_utc=now,
        revoked_at_utc=None,
        scopes=[_normalize_scope(scope) for scope in (scopes or []) if _normalize_scope(scope)],
        created_by=created_by,
        is_bootstrap=False,
    )
    session.add(row)
    session.flush()
    return row, key.bearer


def rotate_identity_api_key(
    session: Session,
    principal_id: str,
    key_id: str,
    *,
    display_name: str = "rotated",
    expires_at_utc: datetime | None = None,
    created_by: str | None = None,
    now_utc: datetime | None = None,
) -> tuple[IdentityApiKeyRecord, str] | None:
    """Revoke an existing key and issue a replacement; old key stops working."""

    now = _as_utc(now_utc or datetime.now(UTC))
    old = session.get(IdentityApiKeyRecord, key_id)
    if old is None or old.principal_id != principal_id:
        return None
    if old.revoked_at_utc is None:
        old.revoked_at_utc = now
        session.flush()
    return create_identity_api_key(
        session,
        principal_id,
        display_name=display_name,
        expires_at_utc=old.expires_at_utc if expires_at_utc is None else expires_at_utc,
        scopes=list(old.scopes or []),
        created_by=created_by,
        now_utc=now,
    )


def revoke_identity_api_key(
    session: Session,
    principal_id: str,
    key_id: str,
    *,
    now_utc: datetime | None = None,
) -> IdentityApiKeyRecord | None:
    """Revoke one key; authentication fails immediately."""

    row = session.get(IdentityApiKeyRecord, key_id)
    if row is None or row.principal_id != principal_id:
        return None
    if row.revoked_at_utc is None:
        row.revoked_at_utc = _as_utc(now_utc or datetime.now(UTC))
        session.flush()
    return row


def authenticate_identity_bearer(
    session: Session,
    bearer: str | None,
    *,
    now_utc: datetime | None = None,
) -> AuthenticatedPrincipal:
    """Authenticate an ``X-Eurogas-Identity`` bearer against PostgreSQL."""

    parsed = parse_identity_bearer(bearer)
    if parsed is None:
        raise IdentityAuthError(
            code="identity_bearer_missing",
            status_code=401,
            message="X-Eurogas-Identity must be a nexus_<key_id>_<secret> bearer.",
        )
    key_id, secret = parsed
    key = session.get(IdentityApiKeyRecord, key_id)
    if key is None:
        raise IdentityAuthError(
            code="identity_key_invalid",
            status_code=403,
            message="Identity key is invalid.",
        )
    now = _as_utc(now_utc or datetime.now(UTC))
    if key.revoked_at_utc is not None:
        raise IdentityAuthError(
            code="identity_key_revoked",
            status_code=403,
            message="Identity key has been revoked.",
        )
    if key.expires_at_utc is not None and _as_utc(key.expires_at_utc) <= now:
        raise IdentityAuthError(
            code="identity_key_expired",
            status_code=403,
            message="Identity key has expired.",
        )
    if not verify_key_hash(secret, key.key_hash):
        raise IdentityAuthError(
            code="identity_key_invalid",
            status_code=403,
            message="Identity key is invalid.",
        )
    principal = get_identity_principal(session, key.principal_id)
    if principal is None:
        raise IdentityAuthError(
            code="identity_principal_not_found",
            status_code=403,
            message="Identity principal is missing.",
        )
    if principal.status != "ACTIVE":
        raise IdentityAuthError(
            code="identity_principal_disabled",
            status_code=403,
            message="Identity principal is not active.",
        )
    if key.last_used_at_utc is None or (now - _as_utc(key.last_used_at_utc)).total_seconds() >= 60:
        key.last_used_at_utc = now
        session.flush()
        session.info["_identity_dirty"] = True
    return AuthenticatedPrincipal(
        principal_id=principal.principal_id,
        name=principal.name,
        principal_type=principal.principal_type,
        role=principal.role,
        status=principal.status,
        data_scopes=_effective_key_scopes(principal.data_scopes, key.scopes),
        roles=tuple(principal.roles or [principal.role]),
        email=principal.email,
        identity_source=principal.identity_source or "LOCAL",
        auth_method="identity_key",
        job_functions=tuple(principal.job_functions or ()),
        office=principal.office,
    )


def _principal_payload(
    row: IdentityPrincipalRecord,
    keys: list[IdentityApiKeyRecord],
    credential=None,
) -> dict:
    from eurogas_nexus.domain.identity.accounts import (
        account_kind,
        account_state,
        credential_payload,
    )

    return {
        "principal_id": row.principal_id,
        "principal_type": row.principal_type,
        "name": row.name,
        "display_name": row.display_name,
        "role": row.role,
        "roles": list(row.roles or [row.role]),
        "email": row.email,
        "identity_source": row.identity_source or "LOCAL",
        "status": row.status,
        "data_scopes": row.data_scopes,
        "created_at_utc": row.created_at_utc.isoformat(),
        "updated_at_utc": row.updated_at_utc.isoformat(),
        "last_login_at_utc": row.last_login_at_utc.isoformat() if row.last_login_at_utc else None,
        "job_functions": list(row.job_functions or []),
        "office": row.office,
        # Admin -> Users: how the person signs in, and the one state shown for them.
        "account_kind": account_kind(row, credential),
        "account_state": account_state(row, credential),
        "local_password": credential_payload(credential),
        "keys": [_key_payload(key) for key in keys],
    }


def _key_payload(key: IdentityApiKeyRecord) -> dict:
    return {
        "key_id": key.key_id,
        "key_prefix": key.key_prefix,
        "display_name": key.display_name,
        "expires_at_utc": key.expires_at_utc.isoformat() if key.expires_at_utc else None,
        "last_used_at_utc": (key.last_used_at_utc.isoformat() if key.last_used_at_utc else None),
        "created_at_utc": key.created_at_utc.isoformat(),
        "revoked_at_utc": key.revoked_at_utc.isoformat() if key.revoked_at_utc else None,
        "scopes": list(key.scopes or []),
        "created_by": key.created_by,
        "is_bootstrap": key.is_bootstrap,
    }


def _effective_key_scopes(
    principal_scopes: list[str] | None,
    key_scopes: list[str] | None,
) -> tuple[str, ...]:
    """Attenuate a bearer to both grants; empty keys retain public access only."""

    principal = {_normalize_scope(value) for value in (principal_scopes or [])}
    key = {_normalize_scope(value) for value in (key_scopes or [])}
    principal.discard("")
    key.discard("")
    if "*" in key:
        # A full key carries everything its principal holds, explicit grants included.
        effective = principal
    elif "*" in principal:
        # A '*' principal reads every family and book, but '*' never grants a permission
        # (security review H1): a key's PERM: entries count only if the principal has them.
        effective = {scope for scope in key if not scope.startswith("PERM:")} | (key & principal)
    else:
        effective = principal & key
    return tuple(sorted(effective))


def _normalize_scope(scope: str) -> str:
    return scope.strip().upper()


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def display_names(session: Session, principal_ids) -> dict[str, str]:
    """``principal_id -> display name`` for the ids given (unknown ids are left out).

    Screens name people, not their internal ids: who retired a contract, who reported a
    problem, who is assigned to it.
    """

    from sqlalchemy import select

    ids = {str(value) for value in principal_ids if value}
    if not ids:
        return {}
    return dict(
        session.execute(
            select(
                IdentityPrincipalRecord.principal_id, IdentityPrincipalRecord.display_name
            ).where(IdentityPrincipalRecord.principal_id.in_(ids))
        ).all()
    )
