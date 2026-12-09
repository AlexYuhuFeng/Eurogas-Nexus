# CISO Pre-Onboarding Security & Vendor Pack

| Field | Value |
|---|---|
| **Status** | `Current` |
| **Audience** | CISO office, Information Security, Third-Party Risk (TPRM), Procurement |
| **Owner** | Security & Release Engineering |
| **Last verified** | 2026-11-30 / 1.0.0-beta |

This pack consolidates Eurogas Nexus (`1.0.0-beta`) security architecture, control evidence, and
honest pre-GA open items for customer CISO pre-onboarding reviews, third-party risk management
(TPRM) questionnaires (**SIG**, **CAIQ**), **ISO/IEC 27001:2022** Annex A mappings, **OWASP ASVS
5.0 (Level 2)** verification, and **EU DORA (Regulation (EU) 2022/2554)** Articles 28–30 ICT
third-party risk assessments. It records only controls enforced in code, schema, or CI and
separates customer-operated obligations and open pre-GA items from implemented behaviour.

For detailed control-by-control evidence, see:
- [Security hardening (2026-11)](../release/notes/SECURITY_HARDENING_2026-11.md)
- [ASVS 5.0 Control Mapping](ASVS_CONTROL_MAPPING.md)
- [Standards Compliance Matrix](../compliance/STANDARDS_COMPLIANCE_MATRIX.md)
- [Compliance Audit (2026-11-30)](../compliance/COMPLIANCE_AUDIT.md)

---

## 1. Architecture & Trust Boundary (SIG/CAIQ: IAM/APP/GRC · ISO 27001 A.5/A.8 · DORA Art. 28–30)

- **Single-organization deployment model:** Customer-hosted / single-tenant deployment (`one
  enterprise organization, many authenticated professionals`); no multi-tenant SaaS sharing,
  billing subsystem, public signup, or cross-customer datastore. See
  [Identity, authorization and audit governance](../operations/IDENTITY_AUDIT_GOVERNANCE.md) and
  [Deployment Roles](../deployment/DEPLOYMENT_ROLES-EN.md).
- **Non-execution decision-support boundary:** Eurogas Nexus never executes trades, routes or
  enters orders, submits TSO nominations, or settles payments (`AGENTS.md` rule 8,
  [Decisions: product boundary](../DECISIONS.md#product-boundary)). Analytic outputs carry
  `research_only` and `human_review_required`. Decided cases exit only as signed hand-offs
  (`GET /api/decision-cases/{case_id}/handoff`, gated by the `REVIEW` floor and author/approver
  party membership, labelled `"Not an order"`).
- **Private-network default posture:** Production defaults to
  `EUROGAS_NEXUS_DEPLOYMENT_POSTURE=private_network_preview` (VPN/private-network only);
  `security_accepted` requires an existing external acceptance evidence file named by
  `EUROGAS_NEXUS_SECURITY_ACCEPTANCE_EVIDENCE` (`core/config.py`, `tests/unit/test_deployment_posture.py`).
- **Runtime hardening:** Release containers run as non-root users with read-only root
  filesystems, private `/tmp`, dropped Linux capabilities, `no-new-privileges`, and an explicit
  trusted proxy CIDR behind a TLS Caddy gateway. `release` profile disables OpenAPI docs (`/docs`,
  `/redoc`, `/openapi.json`) and refuses `development` fallbacks (`EUROGAS_NEXUS_ENV` defaults to
  `release`).

---

## 2. Identity, Access Management & Segregation of Duties (SIG/CAIQ: IAM · ISO 27001 A.5.15–A.5.18, A.8.2–A.8.5 · ASVS V2/V3/V4)

| Control | Implementation & Verified Evidence |
|---|---|
| **Enterprise SSO** | Provider-neutral OIDC Authorization Code + PKCE (`security/oidc.py`, `application/enterprise_auth.py`), RS256/JWKS signature, `iss`/`aud`/`exp`/`nbf`/`nonce` validation; `alg=none`/HS256 rejected. Gateway SSO (`security/gateway_auth.py`) requires a 32+ char shared secret and trusted peer IP check; generic `scope` claims ignored (`EUROGAS_NEXUS_OIDC_GROUPS_ROLE_MAP` / `_SCOPE_MAP` only, finding M3). |
| **Local accounts & MFA** | Disabled automatically in `trial`/`release` (`auto` means off; explicit `EUROGAS_NEXUS_LOCAL_ACCOUNTS=on` required, fail-closed startup without SSO or local accounts). Salted `hashlib.scrypt` ($n=2^{15}, r=8, p=1$), constant-time verification, uniform `401` refusal, exponential per-account lockout, IP throttle. TOTP MFA (RFC 6238) + 10 single-use recovery codes; `EUROGAS_NEXUS_MFA_REQUIRED=privileged` by default in `trial`/`release` with enrolment-only session gating (`403 mfa_enrolment_required`, [Local Accounts](LOCAL_ACCOUNTS.md)). |
| **Session security** | Server-side sessions (`user_sessions`, SHA-256 digest only), `HttpOnly; SameSite=Lax; Secure` cookie for Web, in-memory opaque `X-Eurogas-Session` header for Desktop. Production defaults: 30-minute idle timeout, 10-hour absolute timeout. Disabling a principal or resetting password/MFA revokes all active sessions. |
| **Book isolation & commercial boundary** | Default-on ORM-layer isolation (`db/book_scope.py`, `EUROGAS_NEXUS_PORTFOLIO_ISOLATION=true`; `do_orm_execute` + `before_flush`, deny-all pre-auth scope, finding H1). Default-commercial `/api/` boundary (`PLATFORM_PATH_PREFIXES` allow-list, finding H2): `ADMIN` holds zero commercial data access without an explicit commercial role. `risk.limits.read` gates credit, mandates, hedge bands, and firm marks in `limits_service.py`. See [Book Isolation](BOOK_ISOLATION.md). |
| **Dual control & four-eyes** | `api/dual_control.py` (finding H7) enforces two-person approval in `trial`/`release` on user creation, role/scope grants, service-key issuance, password/MFA resets, switching off `four_eyes`, enabling AI uses, alert-recipient edits, and audit pruning—with body SHA-256 binding, cooling period (cannot approve via a recently created/granted account), and critical-audited break-glass. |
| **API keys & 90-day privileged cap** | Scoped personal (`/api/me/api-keys`) and service keys (`/api/access/api-keys`), keyed HMAC storage, no self-minting for other humans (`tests/security/test_personal_api_keys.py`), and a **90-day maximum lifetime cap** on privileged personal API keys (`OWN_KEY_PRIVILEGED_MAX_DAYS = 90`). Deployment token (`EUROGAS_NEXUS_PUBLIC_API_TOKEN`) defaults to scoped `service` mode (`ADMIN` and `*` refused at startup; `?api_key=` URL parameter rejected, [Deployment Token](DEPLOYMENT_TOKEN.md)). |
| **Licensed market data gating** | `PUBLISH:<family>` service-principal gate on licensed venue ticks (finding H4); licence register (`/api/access/market-data-licences`) gates scope grants and file exports (`X-Eurogas-Export-Decision`). |

---

## 3. Tamper-Evident Audit Trail, SIEM & Retention (SIG/CAIQ: LOG · ISO 27001 A.8.15 · ASVS V7 · DORA Art. 17–23)

- **Append-only hash-chained ledger:** Every security-relevant event, denial, dual-control
  action, AI call, and commercial write is sealed into `audit_events` + `audit_chain`
  (sequential `SHA-256(previous_hash || canonical_row)` under advisory lock, finding H5) with
  verification via `GET /api/audit/verify` and `scripts/ops/verify_audit_chain.py`, plus signed
  chain anchors (`POST /api/audit/checkpoint`).
- **Database role separation & triggers:** `deploy/runtime/database_roles.sql` separates
  `eurogas_owner` (migrations/approved prune), `eurogas_app` (**INSERT-only** on `audit_events`,
  `audit_chain`, `audit_chain_anchors`), `eurogas_reader`, and `eurogas_auditor`. Migration
  `0095_security_hardening` enforces PostgreSQL triggers rejecting `UPDATE` and unapproved
  `DELETE` ([Database Roles](DATABASE_ROLES.md)).
- **7-year retention floor:** `DEFAULT_AUDIT_RETENTION_DAYS = 2557` (7 years) is the code-enforced
  minimum floor; lower values are refused/clamped, automated retention never prunes audit or
  trading records, and pruning requires dual control + contiguous prune anchors
  ([Retention Schedule](../compliance/RETENTION_SCHEDULE.md)).
- **SIEM forwarding:** `EUROGAS_NEXUS_AUDIT_SINK` streams sealed audit records in real time as
  NDJSON/RFC 5424 syslog (`stdout`, `file:`, `syslog://`, or `https://` webhook) without secret
  leakage.

---

## 4. Application, HTTP, SSRF, Export & Cryptography Hardening (ASVS V5/V6/V8/V9 · ISO 27001 A.8.20–A.8.28)

- **HTTP security headers & no-store secrets:** `SecurityHeadersMiddleware` (`api/web_client.py`)
  installs strict API (`default-src 'none'; frame-ancestors 'none'`) and narrowed Web CSP headers
  (`TILE_HOSTS` + `EUROGAS_NEXUS_CSP_EXTRA_HOSTS`), `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, HSTS over HTTPS, and enforces
  `Cache-Control: no-store` on `/api/me`, `/api/auth/*`, `/api/credentials/*`, and `/api/dev/auth/*`
  (`tests/security/test_sensitive_cache_control.py`). Conditional reads preserve `Vary` parity on
  `304 Not Modified` (RFC 9110 §15.4.5).
- **CSRF, CORS & OIDC loopback hardening:** Cookie-authenticated mutations require matching
  `Origin` (localhost origins blocked outside dev/test; desktop origins CORS-only, never cookie
  origins, finding M6) plus keyed HMAC `X-Eurogas-CSRF` (`csrf_for_session`, finding L2). Desktop
  OIDC uses RFC 8252 system-browser PKCE with a single-use `127.0.0.1` loopback listener and
  in-memory session tokens (`tests/security/test_authenticated_entry_api.py`).
- **SSRF & outbound redirect controls:** Public/market connectors (`gie_transport.py`,
  `entsog_transport.py`, `national_gas_rest.py`, `national_gas_demand.py`, `socgen.py`) run with
  `follow_redirects=False` and `trust_env=False` (or strict allow-listed HTTPS host/port/userinfo
  validation in `eex_public_download.py` and `ecmwf_open_data.py`), refusing arbitrary redirects so
  credentials cannot leak. LLM endpoints require HTTPS except explicitly validated loopback/RFC 1918
  private hosts (`llm/provider.py`), and reject embedded URL credentials.
- **Export & upload safety:** CSV, dataset, and XLSX exports neutralise spreadsheet formula
  prefixes (`=`, `+`, `-`, `@`, `\t`, `\r`) via `core/csv_safety.py` (finding M4). File downloads
  set explicit `Content-Disposition` headers (`attachment; filename=...` in `api/csv_export.py`;
  sanitised RFC 6266 `filename*` + isolated CSP on `get_market_report_html` in `reports.py`). PDF
  intake and Caddy gateway enforce streaming body-size limits, backed by Valkey cross-worker write
  quotas and SSE stream caps (`security/rate_limit.py`, finding M7).
- **Encryption & key rotation:** Stored provider keys and TOTP secrets use `MultiFernet`
  (AES-128-CBC + HMAC-SHA256) in `security/credentials.py`. Zero-downtime rotation is supported via
  `EUROGAS_NEXUS_SECRET_KEY_PREVIOUS` and `scripts/ops/rotate_secret_key.py` (finding M9).

---

## 5. Supply Chain, Business Continuity & AI Governance (DORA Art. 24–30 · NIST SSDF · EU AI Act)

- **Software supply chain:** All GitHub Actions are pinned by full commit SHA; Python
  (`requirements*.lock` via `--require-hashes`), Node (`package-lock.json` via `npm ci`), and
  Rust (`Cargo.lock` via `--locked`) dependencies are hash/lock-pinned and scanned in CI
  (`pip-audit`, `npm audit`, `cargo audit`, Trivy container scan, commercial-licence audit).
  Releases ship SPDX 2.3 SBOMs (`scripts/release/generate_sboms.py`), `SHA256SUMS`, immutable
  multi-arch `@sha256:` image digests, and GitHub OIDC build provenance attestations
  (`gh attestation verify`). See [Software Supply Chain](../release/SUPPLY_CHAIN.md).
- **High availability & backup/restore drills:** Supported production topology uses two-node
  PostgreSQL 16 streaming hot standby (`deploy/ha/failover.sh`, `rejoin.sh`) and encrypted
  pgBackRest continuous WAL archiving (`BACKUP_CIPHER_PASSPHRASE`) to customer S3-compatible
  storage (object-lock WORM recommended; AGPL MinIO excluded). Automated drill harness
  (`scripts/ops/ha_drill.py failover|pitr`) has measured 2.3 s app readiness recovery on failover
  and verified checksum-accurate PITR at 5.5 GB ([Disaster Recovery](../operations/DISASTER_RECOVERY.md),
  [Backup & Restore](../operations/BACKUP_RESTORE.md)).
- **AI / LLM egress governance:** No default external LLM provider (`EUROGAS_NEXUS_LLM_BASE_URL`
  unset = off in `trial`/`release`). Supports EU-hosted or air-gapped/on-premises OpenAI-compatible
  endpoints (vLLM/Ollama). Outgoing payloads pass field allow-lists (`application/ai_payloads.py`,
  `tests/security/test_ai_payload_allowlist.py`) excluding raw licensed datasets and identifiers,
  background enrichment requires an active `SERVICE` principal (`EUROGAS_NEXUS_WORKER_PRINCIPAL`),
  and deterministic style/grounding checks refuse ungrounded claims or execution advice
  ([DeepSeek Live Monitoring](../operations/LLM_MONITORING-EN.md)).

---

## 6. Honest Open Items & Shared Responsibility (Pre-GA / Customer-Operated)

Eurogas Nexus does not claim controls that depend on external third-party execution or pending
roadmap work. The following items remain open as of `1.0.0-beta` (`2026-11-30`):

| Open Item | Category | Current State & Target / Customer Responsibility |
|---|---|---|
| **External penetration test & security sign-off (Gate G15)** | External / Pre-GA | Automated `tests/security` suite passes (Gate G8), but independent deployment penetration testing and customer Infosec sign-off have not yet been executed; private-network/VPN posture remains required until complete. |
| **Installer & container code signing** | External / Customer Choice | Windows/Linux installers ship with Authenticode/GPG hooks (`unsigned_pending_external`); keyless cosign container signing is not configured. Integrity relies on `SHA256SUMS` and OIDC build provenance until vendor/customer certs are provisioned. |
| **PostgreSQL Row-Level Security (RLS)** | Product Roadmap (Arch V3) | ORM-layer isolation (`db/book_scope.py`) enforces book barriers for all API sessions today; PostgreSQL RLS as a second defense-in-depth layer alongside the database role split is planned for Architecture V3. |
| **WebAuthn / FIDO2 hardware MFA** | Product Roadmap | Local accounts enforce TOTP + recovery codes; phishing-resistant WebAuthn/FIDO2 relies on the customer's enterprise OIDC IdP when SSO is active. |
| **External KMS / Vault & key-purpose separation** | Product Roadmap | `MultiFernet` rotation and `*_FILE` secret injection are implemented; native KMS/Vault envelope integration and per-purpose key splitting remain open (finding M9). |
| **Tauri desktop CSP narrowing** | Product Roadmap | Desktop `tauri.conf.json` omits `unsafe-eval`, but `connect-src` still permits general `https:` because the server origin is customer-configured (finding M5). |
| **Artifact-complete SBOM mapping (Gate G10)** | Release Engineering | Lock-derived SPDX 2.3 SBOMs ship today; base OS package / native binary coverage and per-artifact `sbom_ref` CI wiring remain open. |
| **Quarterly ≥ 50 GB PITR drills & continuity / escrow** | Customer Ops / Commercial | 5.5 GB synthetic PITR and 1.2 GB failover drills are verified; quarterly ≥ 50 GB drills on customer pilot hardware, deployment disk/S3 encryption at rest, SIEM ingestion, and contractual **source-code escrow / second-maintainer continuity** are commercial/operational onboarding prerequisites (tracked in Architecture Plan v3). |
