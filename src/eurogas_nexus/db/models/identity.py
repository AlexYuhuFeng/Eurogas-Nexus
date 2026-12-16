"""Production identity persistence models (R32 + CR-10).

Local USER/SERVICE principals are authenticated by hashed bearer API keys,
interactive OIDC sessions, validated OIDC access tokens, or - for local accounts
only - a password stored as a salted scrypt derivation (never reversible). API-key
plaintext is returned exactly once and only its SHA-256 hash is persisted; session
tokens are likewise stored only as hashes.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from eurogas_nexus.db.base import Base


class IdentityPrincipalRecord(Base):
    """One local identity principal and its role/data-scope grants."""

    __tablename__ = "identity_principals"
    __table_args__ = (
        Index("ix_identity_principals_role_status", "role", "status"),
    )

    principal_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    principal_type: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    roles: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    identity_source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="LOCAL", server_default="LOCAL"
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    data_scopes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    # Declared job functions (TRADER, RISK_MANAGER, ...): composition only, never a grant.
    job_functions: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    # Home office code (UK, CA, SG, CN, ...): local time and future regional scoping.
    office: Mapped[str | None] = mapped_column(String(16), nullable=True)
    created_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    updated_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    last_login_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )



class IdentityApiKeyRecord(Base):
    """One hashed bearer API key bound to a principal.

    ``key_hash`` holds either the legacy unkeyed SHA-256 hex digest (64
    characters) or the keyed ``hmac:<sha256-hex>`` digest (69 characters) that
    ``hash_key_secret`` produces once ``EUROGAS_NEXUS_SECRET_KEY`` is configured;
    the full bearer token is ``nexus_<key_id>_<secret>``. The column is wider than
    either digest so the keyed form fits: at ``String(64)`` PostgreSQL refused
    every insert with ``22001``, which made minting an API key impossible on any
    deployment that set the credential-encryption key. Migration
    ``0039_identity_api_key_hash_width`` widens it.
    """

    __tablename__ = "identity_api_keys"
    __table_args__ = (
        Index("ix_identity_api_keys_principal", "principal_id", "revoked_at_utc"),
    )

    key_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    principal_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("identity_principals.principal_id"),
        nullable=False,
    )
    key_hash: Mapped[str] = mapped_column(String(80), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    expires_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_used_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    revoked_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_bootstrap: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    scopes: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(80), nullable=True)


class IdentityExternalIdRecord(Base):
    """Canonical issuer+subject mapping from an OIDC provider to a principal."""

    __tablename__ = "identity_external_ids"
    __table_args__ = (
        Index("ix_identity_external_ids_principal", "principal_id"),
        Index("ix_identity_external_ids_email", "email"),
        UniqueConstraint("issuer", "subject", name="uq_identity_external_ids_issuer_subject"),
    )

    identity_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    principal_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("identity_principals.principal_id"),
        nullable=False,
    )
    issuer: Mapped[str] = mapped_column(String(256), nullable=False)
    subject: Mapped[str] = mapped_column(String(256), nullable=False)
    provider_id: Mapped[str] = mapped_column(String(80), nullable=False)
    email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    last_seen_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class UserSessionRecord(Base):
    """One backend-managed interactive session (token stored as SHA-256)."""

    __tablename__ = "user_sessions"
    __table_args__ = (
        Index("ix_user_sessions_principal", "principal_id", "revoked_at_utc"),
        Index("ix_user_sessions_expiry", "expires_at_utc"),
        Index("uq_user_sessions_token", "session_token_hash", unique=True),
    )

    session_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    principal_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("identity_principals.principal_id"),
        nullable=False,
    )
    session_token_hash: Mapped[str] = mapped_column(String(80), nullable=False)
    created_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    last_seen_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    expires_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    revoked_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    client_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="browser"
    )
    client_label: Mapped[str | None] = mapped_column(String(128), nullable=True)


class IdentityLocalCredentialRecord(Base):
    """The password of one local account (firms without SSO; demo test accounts).

    A row exists only for a principal that signs in with a user name and password. The
    password is stored as a salted scrypt derivation (``security/passwords.py``): the KDF
    name and its parameters are recorded so a later release can raise them and upgrade the
    hash at the next sign-in. Nothing here is reversible. ``must_change_password`` holds a
    one-time temporary password (set by an administrator, valid until
    ``temporary_expires_at_utc``) that only lets the person choose their own; the
    password-change step after such a sign-in is a single-use token stored as SHA-256.
    ``failed_attempts`` / ``locked_until_utc`` are the per-account back-off. ``is_demo``
    marks a demo-profile test account, which signs in only on a demo server.
    """

    __tablename__ = "identity_local_credentials"

    principal_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("identity_principals.principal_id"),
        primary_key=True,
    )
    kdf: Mapped[str] = mapped_column(String(16), nullable=False)
    kdf_params: Mapped[dict] = mapped_column(JSON, nullable=False)
    salt_b64: Mapped[str] = mapped_column(String(64), nullable=False)
    password_hash_b64: Mapped[str] = mapped_column(String(128), nullable=False)
    must_change_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    temporary_expires_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    password_set_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    failed_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_failed_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    change_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    change_token_expires_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class OidcAuthorizationStateRecord(Base):
    """One-time interactive OIDC authorization state (PKCE + nonce)."""

    __tablename__ = "oidc_authorization_states"
    __table_args__ = (
        Index("ix_oidc_auth_states_expiry", "expires_at_utc"),
    )

    state: Mapped[str] = mapped_column(String(128), primary_key=True)
    code_challenge: Mapped[str] = mapped_column(String(128), nullable=False)
    code_challenge_method: Mapped[str] = mapped_column(String(16), nullable=False)
    code_verifier_hash: Mapped[str] = mapped_column(String(80), nullable=False)
    nonce: Mapped[str] = mapped_column(String(80), nullable=False)
    redirect_uri: Mapped[str] = mapped_column(String(512), nullable=False)
    flow_type: Mapped[str] = mapped_column(String(16), nullable=False, default="browser")
    client_type: Mapped[str] = mapped_column(String(16), nullable=False, default="browser")
    created_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    expires_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    consumed_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class IdentityMfaRecord(Base):
    """A local account's second factor: a TOTP secret and its recovery codes (review H6).

    The secret is encrypted with the deployment key (``security/credentials.py``, rotatable);
    recovery codes are stored as hashes and each works once. ``last_step`` refuses a code a
    second time. ``challenge_hash`` is the single-use token between the password step and the
    code step of one sign-in. Migration 0095.
    """

    __tablename__ = "identity_mfa"

    principal_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("identity_principals.principal_id"), primary_key=True
    )
    secret_encrypted: Mapped[str] = mapped_column(String(400), nullable=False)
    confirmed_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_step: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    recovery_code_hashes: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    challenge_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    challenge_expires_at_utc: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    challenge_client_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    failed_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    created_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
