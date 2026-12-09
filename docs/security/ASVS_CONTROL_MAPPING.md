# ASVS 5.0 Control Mapping

Status: Current
Audience: Security engineers, compliance officers, external auditors
Owner: Eurogas Nexus engineering
Last verified: 2026-11-30 / 1.0.0-beta

Status legend: `IMPLEMENTED` / `PARTIAL` / `EXTERNAL_ACCEPTANCE_REQUIRED` / `NOT_APPLICABLE`.
A status is never claimed merely because a test exists. Controls reflect the codebase after the 2026-11
security review remediation ([SECURITY_HARDENING_2026-11.md](../release/notes/SECURITY_HARDENING_2026-11.md)).

## V1 Architecture, Design and Threat Modeling

| Control area | Status | Evidence |
|---|---|---|
| Explicit single-organization trust boundary | IMPLEMENTED | [IDENTITY_AUDIT_GOVERNANCE.md](../operations/IDENTITY_AUDIT_GOVERNANCE.md), [DECISIONS.md](../DECISIONS.md) (Architecture); no multi-tenant SaaS abstractions |
| No execution/order/nomination/settlement capability | IMPLEMENTED | [DECISIONS.md](../DECISIONS.md); product-boundary tests; no execution permission verbs exist |
| Signed hand-offs gated by review floor & party check | IMPLEMENTED | `GET /api/decision-cases/{case_id}/handoff` requires `REVIEW` and author/approver membership ([BOOK_ISOLATION.md](BOOK_ISOLATION.md)) |
| Threat model | PARTIAL | The 2026-11-26 security review's threat model is in git history only (removed from the tree 2026-12-05); external threat review remains required |

## V2 Authentication

| Control area | Status | Evidence |
|---|---|---|
| OIDC Authorization Code + PKCE for interactive login | IMPLEMENTED | `src/eurogas_nexus/application/enterprise_auth.py`, `src/eurogas_nexus/api/routes/public/auth.py` |
| Provider-neutral issuer/client discovery & gateway SSO | IMPLEMENTED | `src/eurogas_nexus/security/oidc.py`, `src/eurogas_nexus/security/gateway_auth.py` (32+ char shared secret, trusted proxy check, `SCHEDULER` rank included) |
| Explicit SSO group-to-role/scope mapping | IMPLEMENTED | `EUROGAS_NEXUS_OIDC_GROUPS_ROLE_MAP` & `..._SCOPE_MAP`; generic `scope`/alias claims rejected (M3) |
| Local accounts + scrypt KDF + TOTP MFA + recovery codes | IMPLEMENTED | [LOCAL_ACCOUNTS.md](LOCAL_ACCOUNTS.md), `src/eurogas_nexus/security/passwords.py`, `src/eurogas_nexus/security/totp.py`, `alembic/versions/0095_security_hardening.py` (H6); `EUROGAS_NEXUS_MFA_REQUIRED=privileged` by default in `trial`/`release` |
| Fail-closed production sign-in & no auto local accounts | IMPLEMENTED | `assert_sign_in_configured` & `local_accounts_policy.py`; unset `EUROGAS_NEXUS_ENV` defaults to `release`; demo accounts refused outside `demo` profile |
| Dual-controlled password & MFA reset | IMPLEMENTED | `src/eurogas_nexus/api/dual_control.py` on user creation, password reset, MFA reset |
| Disabled/locked principals denied + per-account/address lockout | IMPLEMENTED | Constant-time `hmac.compare_digest`, uniform 401 `invalid_credentials`, 5-failure exponential account lockout, 429 IP throttle |
| Scoped service-principal deployment token | IMPLEMENTED | [DEPLOYMENT_TOKEN.md](DEPLOYMENT_TOKEN.md), `src/eurogas_nexus/security/deployment_token.py` (`service` mode default in `trial`/`release`, `ADMIN`/`*`/`?api_key=` refused) |
| API-key lifecycle (create/rotate/revoke/expire) | IMPLEMENTED | `identity_api_keys`, personal (`/api/me/api-keys`) & service keys (`/api/access/api-keys`), dual control on service-key issue, 90-day cap on privileged personal API keys (`OWN_KEY_PRIVILEGED_MAX_DAYS`) |
| API-key storage strength | PARTIAL | Keyed HMAC with `EUROGAS_NEXUS_SECRET_KEY` (and `_PREVIOUS` rotation); SHA-256 fallback if secret key unset |
| Phishing-resistant MFA (WebAuthn/hardware keys) | PARTIAL | TOTP + recovery codes implemented for local accounts; WebAuthn/FIDO2 not implemented (relies on customer IdP when SSO is used) |

## V3 Session Management

| Control area | Status | Evidence |
|---|---|---|
| Server-side sessions with hashed token | IMPLEMENTED | `user_sessions`; SHA-256 token digest only |
| HttpOnly/Secure/SameSite cookie | IMPLEMENTED | `src/eurogas_nexus/security/cookie_policy.py` (`Secure` forced in `release`/`trial`/`internal` profiles and over HTTPS; `HttpOnly; SameSite=Lax`) |
| Logout and session revocation | IMPLEMENTED | `POST /api/auth/logout`; password change/reset, MFA reset, disable, or lock revokes all active sessions |
| Configurable idle & absolute session lifetimes | IMPLEMENTED | `EUROGAS_NEXUS_SESSION_IDLE_MINUTES` (30 min default in `trial`/`release`), `EUROGAS_NEXUS_SESSION_ABSOLUTE_HOURS` (10 h default in `trial`/`release`) |
| Keyed HMAC CSRF protection & Origin validation | IMPLEMENTED | `src/eurogas_nexus/api/middleware/origin_csrf.py` (domain-separated HMAC `csrf_for_session`, L2), strict origin allow-list (M6: localhost disabled outside dev/test) |
| No-cache directives on session & credential routes | IMPLEMENTED | `SecurityHeadersMiddleware` in `src/eurogas_nexus/api/web_client.py` enforces `Cache-Control: no-store` on `/api/me`, `/api/auth/*`, `/api/credentials/*`, `/api/dev/auth/*` |

## V4 Access Control

| Control area | Status | Evidence |
|---|---|---|
| Centralized RBAC permission expansion | IMPLEMENTED | `src/eurogas_nexus/security/authorization.py` |
| Method- and path-aware route permission registry | IMPLEMENTED | `src/eurogas_nexus/security/permissions.py` (M2: non-GET defaults to deny/WRITE+, contract test over route table) |
| Default-on ORM-level Book Isolation | IMPLEMENTED | [BOOK_ISOLATION.md](BOOK_ISOLATION.md), `src/eurogas_nexus/db/book_scope.py` (`do_orm_execute` & `before_flush`, deny-all pre-auth scope, H1); `tests/security/test_book_scope_inventory.py` |
| Default-commercial boundary (`PLATFORM_PATH_PREFIXES`) | IMPLEMENTED | `src/eurogas_nexus/security/permissions.py` (`PLATFORM_PATH_PREFIXES` allow-list, H2); `tests/security/test_commercial_boundary_h2.py` |
| Object-level ownership & scope checks | IMPLEMENTED | Decision cases, analysis snapshots, credit lines, mandates, hedge bands, deliveries, cargo hedges scoped by book/entity/author/citing case |
| Dual control with cooling period & break-glass | IMPLEMENTED | `src/eurogas_nexus/api/dual_control.py` (H7: sock-puppet cooling period, body SHA-256 binding, audited critical break-glass); Web UI approval queue screen pending |
| Data scopes & licensed-data entitlement | IMPLEMENTED | `identity_principals.data_scopes`, licence register, `risk.limits.read` gating in `limits_service.py`, `PUBLISH:<family>` for licensed ticks (H4) |
| Unknown role/permission/scope fail closed | IMPLEMENTED | Authorization, book-scope, and entitlement tests |
| Database-level Row-Level Security (PostgreSQL RLS) | PARTIAL | ORM-layer isolation enforced for every API session; PostgreSQL RLS as defense-in-depth planned for Architecture V3 |

## V5 Input Validation and API Security

| Control area | Status | Evidence |
|---|---|---|
| Pydantic schema & type validation | IMPLEMENTED | All public and internal FastAPI route models |
| Reject forged OIDC issuer/audience/algorithm | IMPLEMENTED | `src/eurogas_nexus/security/oidc.py` + offline RSA tests (`tests/security/test_oidc.py`) |
| Per-principal quotas, stream caps & Valkey shared cache | IMPLEMENTED | `src/eurogas_nexus/security/rate_limit.py` (M7: auth/admin throttles, heavy/write quotas, max 5 SSE streams/principal, shared across workers via Valkey) |
| Streaming body size limits | IMPLEMENTED | Streaming body limit on PDF contract intake (`/api/contracts/intake`) and Caddy gateway body limit (M7) |
| CSV/XLSX formula-injection neutralisation | IMPLEMENTED | `src/eurogas_nexus/core/csv_safety.py` (M4: neutralises `=`, `+`, `-`, `@`, `\t`, `\r` in CSV/dataset exports; `inlineStr` in XLSX) |
| LLM input allow-listing, egress gate & per-day budgets | PARTIAL | Read-only allow-listed AI tools, `NEVER_MODEL_TOOLS`, no default provider (M10), worker service principal (`D7`); per-user daily LLM token budgets not yet implemented |

## V6 Cryptography and Key Handling

| Control area | Status | Evidence |
|---|---|---|
| Cryptographically secure random keys/sessions/states | IMPLEMENTED | `secrets` module; scrypt (`n=2^15, r=8, p=1`) for passwords |
| OIDC RS256/JWKS signature validation | IMPLEMENTED | `src/eurogas_nexus/security/oidc.py` + offline RSA tests |
| Provider credentials & TOTP secrets encrypted at rest | IMPLEMENTED | `src/eurogas_nexus/security/credentials.py` (`MultiFernet` AES-128-CBC + HMAC-SHA256) |
| Key rotation support (`MultiFernet`) | IMPLEMENTED | `EUROGAS_NEXUS_SECRET_KEY_PREVIOUS` + `scripts/ops/rotate_secret_key.py` (M9) |
| Secrets never returned/logged | IMPLEMENTED | API responses, `provider_credentials` write-only previews, audit redaction tests |
| External KMS / Vault & key-purpose separation | PARTIAL | Environment/`*_FILE` secret injection and `MultiFernet` rotation implemented; dedicated KMS/Vault integration and separate per-purpose keys remain open (M9) |

## V7 Logging and Error Handling

| Control area | Status | Evidence |
|---|---|---|
| Tamper-evident hash-chained audit trail | IMPLEMENTED | `audit_events`, `audit_chain`, `audit_chain_anchors`, `alembic/versions/0095_security_hardening.py` (H5), `GET /api/audit/verify`, `scripts/ops/verify_audit_chain.py` |
| Database role separation & guard triggers | IMPLEMENTED | [DATABASE_ROLES.md](DATABASE_ROLES.md), `deploy/runtime/database_roles.sql` (`eurogas_app` INSERT-only on audit tables; PostgreSQL triggers block UPDATE and unapproved DELETE) |
| SIEM forwarding & signed checkpoints | IMPLEMENTED | `EUROGAS_NEXUS_AUDIT_SINK` (`stdout`, `file:`, `syslog://`, `https://` NDJSON) and `POST /api/audit/checkpoint`; external trusted time source / automated daily WORM archive push remain deployment-operated |
| 7-year audit retention floor | IMPLEMENTED | [RETENTION_SCHEDULE.md](../compliance/RETENTION_SCHEDULE.md) (`2557`-day floor enforced in `retention.py` and dual-controlled `POST /api/audit/prune`) |
| Unified error envelope without stack/class leaks | IMPLEMENTED | `src/eurogas_nexus/api/error_handlers.py` (L1: correlation id, taxonomy codes, `operator_detail` restricted to OPERATOR/ADMIN) |
| Secret/token/raw LLM payload redaction | IMPLEMENTED | Audit/minimization policy, credential redaction tests |

## V8 Data Protection

| Control area | Status | Evidence |
|---|---|---|
| Row/derived-result commercial entitlement & book isolation | IMPLEMENTED | `src/eurogas_nexus/db/book_scope.py`, CR-09/CR-10 entitlement tests |
| Licensed-data boundary & venue provenance | IMPLEMENTED | `PUBLISH:<family>` service-principal gate for licensed ticks (H4), licence register, consented source scope (`publisher_consents.toml`) |
| Sensitive response caching prevention | IMPLEMENTED | `Cache-Control: no-store` on `/api/me`, `/api/auth/*`, `/api/credentials/*`, `/api/dev/auth/*` (`tests/security/test_sensitive_cache_control.py`) |
| No refresh/access tokens in browser storage | IMPLEMENTED | HttpOnly backend cookie session; desktop opaque session held in memory only |
| Historical run & decision pack immutability | IMPLEMENTED | Content-hashed decision packs and immutable valuation snapshots |
| Deployment encryption at rest (DB volumes & backups) | EXTERNAL_ACCEPTANCE_REQUIRED | Encrypted pgBackRest backups (`BACKUP_CIPHER_PASSPHRASE`); disk/volume/S3 bucket encryption and object-lock WORM policy operated by customer IT |

## V9 Communication Security

| Control area | Status | Evidence |
|---|---|---|
| HTTPS issuer & relay TLS verification | IMPLEMENTED | `EUROGAS_NEXUS_OIDC_ALLOW_HTTP` fail closed; `smtp.starttls(context=ssl.create_default_context())` (M1); Caddy TLS gateway |
| Strict CORS & desktop origin isolation | IMPLEMENTED | `src/eurogas_nexus/api/app.py`, `origin_csrf.py` (M6: localhost dev-only; desktop origins CORS-only, never cookie origins in production) |
| HTTP security headers & narrowed Web CSP | IMPLEMENTED | `SecurityHeadersMiddleware` in `src/eurogas_nexus/api/web_client.py` (M5: unconditionally installed, strict API CSP `default-src 'none'`, Web CSP pinned to `TILE_HOSTS` + `EUROGAS_NEXUS_CSP_EXTRA_HOSTS`, HSTS over HTTPS) |
| RFC 9110 §15.4.5 `Vary` parity on conditional reads | IMPLEMENTED | `src/eurogas_nexus/api/middleware/conditional.py` & `compression.py` (`304` preserves `Vary: Cookie, Authorization, Accept-Encoding`) |
| Desktop (Tauri) CSP narrowing | PARTIAL | No `unsafe-eval` in `tauri.conf.json`; narrowing `connect-src` from general HTTPS to configured server origin remains open (M5) |
| Deep-link hijack resistance | PARTIAL | Loopback single-use OIDC PKCE callback; external acceptance pending |

## V10 Malicious Code / V14 Configuration & Supply Chain

| Control area | Status | Evidence |
|---|---|---|
| No client secrets in Web/desktop binaries | IMPLEMENTED | Public OIDC PKCE client; server-side token exchange and provider keys |
| Tauri least-privilege capabilities | IMPLEMENTED | `capabilities/default.json` (`core:default` only) |
| Hardened non-root read-only containers | IMPLEMENTED | Customer runtime containers run non-root with read-only rootfs, private `/tmp`, dropped capabilities, `no-new-privileges`, fixed trusted proxy CIDR (M8); operator pins PostgreSQL/Caddy digests |
| SHA-pinned CI actions, hash-locked deps, SPDX SBOMs & provenance | IMPLEMENTED | [SUPPLY_CHAIN.md](../release/SUPPLY_CHAIN.md), `requirements*.lock`, `package-lock.json`, `Cargo.lock`, `scripts/release/generate_sboms.py`, `actions/attest-build-provenance` |
| Code signing & external penetration testing | EXTERNAL_ACCEPTANCE_REQUIRED | [RELEASE_SIGNING.md](../operations/RELEASE_SIGNING.md), `tests/release/test_release_engineering.py`; installers ship with Authenticode/GPG hooks (`unsigned_pending_external` until customer/vendor certs supplied); external pen-test pending |
