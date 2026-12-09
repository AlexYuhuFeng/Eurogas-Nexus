# Deployment Documentation Index

| Field | Value |
|---|---|
| **Status** | `Current` |
| **Audience** | IT Administrators, Infrastructure Operators, Release & Handover Teams |
| **Owner** | Release & Operations Engineering |
| **Last verified** | `1.0.0-beta` (2026-11-30) |

Installation, device-role isolation, provider credential configuration, and customer handover verification for Eurogas Nexus (`1.0.0-beta`). Customer servers use the digest-pinned `deploy/runtime/` stack and never run demo data or unauthenticated endpoints.

## Documents

| Document | Status | Audience | Purpose |
|---|---|---|---|
| [Deployment Roles (EN)](DEPLOYMENT_ROLES-EN.md) / [CN](DEPLOYMENT_ROLES-CN.md) | `Normative` | IT Admins, Operators | `Server` vs. `Client` separation, required `EUROGAS_NEXUS_PUBLIC_API_TOKEN`, TLS, and first-run approvals |
| [Deployment Handover Index](HANDOVER_INDEX.md) | `Current` | Receiving IT, Auditors | Verifiable claims, supplied artifacts, and customer-owned acceptance gates |
| [Provider Credentials (EN)](PROVIDER_CREDENTIALS.md) / [CN](PROVIDER_CREDENTIALS-CN.md) | `Normative` | IT Admins, Operators | Unified resolution rules for GIE, EIA, ENTSO-E, and optional LLM credentials |
| [Optional TimescaleDB](TIMESCALEDB.md) | `Current` | Database Operators | Trade-offs and restore implications of enabling TimescaleDB Community Edition |
| [Self-Hosted Test/Demo Server](SELF_HOSTED_DEMO.md) | `Current` | Evaluators, Testers | Docker Compose test/demo stack (`deploy/demo/`); simulated data, never a customer runtime |

## Related Installation & Release Guides

- [Install on Windows](../release/INSTALL_WINDOWS.md) · [Install on Linux](../release/INSTALL_LINUX.md)
- [Server Configuration Template](../../deploy/runtime/env.server.example) · [Linux Runtime README](../../deploy/runtime/README-EN.md)
- [Database Upgrade](../operations/DATABASE_UPGRADE.md)
