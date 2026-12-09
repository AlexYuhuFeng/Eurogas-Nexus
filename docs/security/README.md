# Security Documentation Index

| Field | Value |
|---|---|
| **Status** | `Current` |
| **Audience** | Security Reviewers, IT Administrators, Compliance, Backend Engineers |
| **Owner** | Security & Platform Governance |
| **Last verified** | `1.0.0-beta` (2026-11-30) |

Security architecture, access-control boundaries, database privilege separation, and remediation records for Eurogas Nexus. See also the root [Security Policy](../../SECURITY.md) and the automated security acceptance checks (`scripts/security/run_security_acceptance.py`).

## Documents

| Document | Status | Audience | Purpose |
|---|---|---|---|
| [Book Isolation & Commercial Boundary](BOOK_ISOLATION.md) | `Normative` | Security, Compliance, Admins | Book-level data isolation, commercial access gates, and fail-closed row filtering |
| [Deployment API Token](DEPLOYMENT_TOKEN.md) | `Normative` | Admins, Operators | `EUROGAS_NEXUS_PUBLIC_API_TOKEN` `service` mode, scoping, and zero-downtime rotation |
| [Database Roles & Audit Trail](DATABASE_ROLES.md) | `Normative` | DB Admins, Security | Least-privilege DB roles and tamper-evident hash-chained `audit_events` protection |
| [Local Accounts](LOCAL_ACCOUNTS.md) | `Current` | Admins, Security | Salted scrypt password storage, lockout policy, and break-glass threat notes |
| [ASVS 5.0 Control Mapping](ASVS_CONTROL_MAPPING.md) | `Current` | Security Reviewers, Auditors | OWASP ASVS 5.0 control mapping for CR-10 |
| [CISO Pre-Onboarding Security & Vendor Pack](CISO_PRE_ONBOARDING_PACK.md) | `Current` | CISO office, Infosec, TPRM, Procurement | SIG/CAIQ, ISO 27001, ASVS 5.0, and DORA Art. 28–30 vendor questionnaire pack |
| [Security Hardening (2026-11)](../release/notes/SECURITY_HARDENING_2026-11.md) | `Historical Record` | IT leads, Security Reviewers | What an installation notices after the 2026-11 security review remediation |

## Related Governance

- [Identity, Authorization & Audit Governance](../operations/IDENTITY_AUDIT_GOVERNANCE.md) ([中文](../operations/IDENTITY_AUDIT_GOVERNANCE-CN.md))
- [Compliance & Audit Summary](../compliance/COMPLIANCE_AUDIT.md)
- [Decisions: product boundary](../DECISIONS.md#product-boundary)
