# Security Policy

## Public Repository Warning

This is a public, source-visible repository. Never commit secrets, API keys, private
certificates, real vendor data, internal commercial data, raw market data, contracts,
customer deployment details, or real business strategy parameters.

## Supported Versions

| Version / Channel | Status | Support Scope |
|---|---|---|
| `1.0.0-beta` (`beta` channel, package `1.0.0b1`) | **Active beta** | Security fixes and customer-acceptance remediation; private-network deployment only until external penetration test (gate G15) completes |
| `< 1.0.0-beta` (earlier preview lines) | **Unsupported** | Upgrade to `1.0.0-beta` |

## Reporting a Vulnerability

Do not open a public GitHub issue, pull request, or discussion for suspected secrets,
credentials, entitlement bypasses, or security vulnerabilities. Report them through the
private project security channel to the repository owner, and allow coordinated remediation
before any public disclosure.

When reporting, include:

- affected component, version/commit SHA, and deployment profile (`development`, `internal`,
  `release`, or `demo`);
- reproduction steps or proof-of-concept request/payload (redacted of any real secrets,
  tokens, or customer data);
- expected vs. observed authorization/data-boundary behavior and impact assessment.

## Runtime Guardrails

- Runtime DB URLs (`RUNTIME_STORE_DATABASE_URL`, `DATABASE_URL`, `EUROGAS_NEXUS_DB_DSN`)
  must never be printed in full (`redact_database_url()`).
- Unknown commercial-data entitlement must fail closed (`403 commercial_access_not_granted`,
  `entitlement_denied`, or `export_denied`).
- Every non-exempt route requires caller authentication (`EUROGAS_NEXUS_PUBLIC_API_TOKEN`,
  `X-Eurogas-Identity`, OIDC access token, or backend session) and fails closed with `503`
  if the deployment token is unconfigured.
- Tests and import-time code must not call external APIs, LLM providers, live connectors,
  live databases, or live infrastructure.
- Trial and release environments must not silently fall back to local files.

## Security Architecture & Controls

Core security controls and evidence live under [`docs/security/`](docs/security/README.md):

- **Identity, SSO & MFA/TOTP**: Single-organization OIDC Authorization Code + PKCE,
  salted scrypt local accounts with lockout, MFA/TOTP enforcement, and dual control for
  sensitive changes ([SSO with OIDC](docs/operations/SSO_OIDC.md),
  [Local Accounts](docs/security/LOCAL_ACCOUNTS.md),
  [Identity, Authorization & Audit Governance](docs/operations/IDENTITY_AUDIT_GOVERNANCE.md)).
- **Book Isolation & Commercial Boundary**: Book-scoped row filtering and strict separation
  between platform administration (`ADMIN`) and commercial data access
  ([Book Isolation](docs/security/BOOK_ISOLATION.md)).
- **Hash-Chained Audit Trail & DB Privilege Separation**: Least-privilege database roles and
  tamper-evident `audit_events` ([Database Roles](docs/security/DATABASE_ROLES.md)).
- **Deployment Token Governance**: Scoped `service` mode (`service:public-api`) and
  zero-downtime rotation ([Deployment API Token](docs/security/DEPLOYMENT_TOKEN.md)).
- **ASVS**: [ASVS 5.0 Control Mapping](docs/security/ASVS_CONTROL_MAPPING.md).

## Supported Scope

The active `1.0.0-beta` line supports the backend/API, PostgreSQL runtime store, Python SDK,
CLI, React Web workspace (installable PWA), Excel add-in, public-source ingestion, and
decision-support research workflows.

Trade execution, sending or routing an order (an order may be pre-filled in the firm's own
execution tool, where a trader confirms it), nomination submission, settlement, legal advice,
official trading recommendations, auto-trading, ETRM replacement behavior (the ETRM is the sole
record of trades), multi-tenant SaaS, public signup, and SCIM are out of scope. A provisional copy
of the desk's trades that the ETRM's bookings replace, a pre-filled ETRM ticket, and live
connectors through the customer's own entitlement are in scope (D44). Interactive enterprise OIDC
login is delivered for single-organization deployments; live enterprise IdP acceptance and
external penetration testing (G15) remain deployment-specific gates.

## Supply Chain

- Release workflows run with least privilege (`contents: read` by default) and publish
  stable only from a pushed semantic tag in the `production` GitHub Environment.
- Release actions are pinned to full commit SHAs; Python/Node/Rust dependencies are locked
  and installed with `--require-hashes` / `npm ci` / `cargo check --locked`.
- Every distributed artifact is covered by final `SHA256SUMS`; the release bundle carries
  SPDX SBOMs, a release manifest, and GitHub OIDC attestation where hosted publishing occurs.
- Windows code signing remains externally pending; unsigned beta/preview assets are
  labelled as such and stable promotion is blocked until verified signing evidence exists.
- No auto-updater ships; managed/offline installation is the only update path. Verify
  checksums before installation (see [Software Supply Chain](docs/release/SUPPLY_CHAIN.md)).
