# Standards Compliance Matrix

Status: Current
Audience: Compliance officers, DPO, IT risk, security engineers, external auditors
Owner: Eurogas Nexus engineering
Last verified: 2026-11-30 / 1.0.0-beta

This matrix maps the applicable regulatory, security, operational-resilience, data-protection,
supply-chain, and technical standards for Eurogas Nexus (`1.0.0-beta`) against verified
repository evidence and honest open gaps. **It is not legal advice**; customer legal and
compliance teams confirm applicability per entity and jurisdiction. See
[COMPLIANCE_AUDIT.md](COMPLIANCE_AUDIT.md) for narrative findings and customer actions.

## Status legend

| Status | Meaning |
|---|---|
| `IMPLEMENTED` | Enforced directly by product code, database schema/migrations, or CI gates |
| `SUPPORTED_BY_CONTROLS` | Product provides technical controls, audit records, and exports; customer legal/governance processes complete compliance |
| `PARTIAL` | Core controls exist in code/CI, with explicitly tracked gaps remaining before full satisfaction |
| `CUSTOMER_OPERATED` | Obligation sits with the deploying firm's infrastructure, IT operations, or compliance organisation |
| `OUT_OF_SCOPE` | Intentionally excluded by product boundary (e.g., trade execution, RRM transaction reporting) |

## 1. EU / UK Energy Market Regulations

| Standard | Scope / Relevance | Compliance Status | Concrete Repo Evidence | Honest Open Gaps |
|---|---|---|---|---|
| **REMIT** (Reg. (EU) 1227/2011, Art. 3–5 & 8; Implementing Reg. 1348/2014) | Wholesale gas inside information, market manipulation prevention, 5-year record-keeping; Art. 8 trade reporting | `SUPPORTED_BY_CONTROLS` | [REMIT_OUTAGES.md](../operations/REMIT_OUTAGES.md), [RETENTION_SCHEDULE.md](RETENTION_SCHEDULE.md) (7-year floor), [BOOK_ISOLATION.md](../security/BOOK_ISOLATION.md), `scripts/ops/surveillance_report.py` | Transaction reporting to ACER RRM stays in ETRM/RRM (`OUT_OF_SCOPE` for execution/reporting); customer maps desks to `BOOKS:` scopes and sets `EUROGAS_NEXUS_REMIT_OWN_PARTICIPANTS` |
| **REMIT II** (Reg. (EU) 2024/1106 & Implementing Reg. (EU) 2026/256, in force 29 Apr 2026) | Expanded LNG/storage/algo scope, stricter inside-information controls, faster reporting & 24-month exposure reporting | `SUPPORTED_BY_CONTROLS` | [COMPLIANCE_AUDIT.md](COMPLIANCE_AUDIT.md), [RETENTION_SCHEDULE.md](RETENTION_SCHEDULE.md), [BOOK_ISOLATION.md](../security/BOOK_ISOLATION.md), `scripts/ops/surveillance_report.py`, GIE IIP & ENTSOG UMM feeds | 24-month exposure and RRM transaction reporting remain in ETRM/RRM; non-book-bearing UMMs/market data share by source family unless run in separate installations |
| **UK REMIT** (Ofgem) | GB wholesale gas market integrity, inside information, UMM disclosure & record retention | `SUPPORTED_BY_CONTROLS` | [COMPLIANCE_AUDIT.md](COMPLIANCE_AUDIT.md), [REMIT_OUTAGES.md](../operations/REMIT_OUTAGES.md), [RETENTION_SCHEDULE.md](RETENTION_SCHEDULE.md), `scripts/ops/surveillance_report.py` | Ofgem RRM submission stays with ETRM/RRM; GB operator UMM coverage requires file import where not on GIE IIP/ENTSOG |
| **CAM NC** (Reg. (EU) 2017/459) | Capacity Allocation Mechanisms (standard auction calendars, firm/interruptible products) | `SUPPORTED_BY_CONTROLS` | [DATA_SOURCE_TERMS.md](../legal/DATA_SOURCE_TERMS.md) (`entsog-cam-auction-calendar`), `src/eurogas_nexus/application/publication_watch.py`, `GET /api/capacity/notices` | Capacity booking/bidding on PRISMA/RBP/GSA stays outside the product (`OUT_OF_SCOPE` for execution) |
| **TAR NC** (Reg. (EU) 2017/460) | Harmonised transmission tariff structures & ENTSOG TP reserve-price publication | `SUPPORTED_BY_CONTROLS` | [DATA_SOURCE_TERMS.md](../legal/DATA_SOURCE_TERMS.md) (ENTSOG `tariffsfulls` with citation), `GET /api/tariffs`, `GET /api/route-cost/tariff-entries` (four-eyes operator tariff review) | Operator-entered candidate tariffs require four-eyes review; LNG terminal tariffs without publisher permission are withheld until confirmed |
| **BAL NC** (Reg. (EU) 312/2014) | Gas balancing rules, within-day/day-ahead imbalance cash-out and gas-day nominations | `SUPPORTED_BY_CONTROLS` | [DATA_SOURCE_TERMS.md](../legal/DATA_SOURCE_TERMS.md) (THE & National Gas SAP/SMP under written consent), `GET /api/desk/gas-day/{gas_day}/reconciliation` | Actual nomination submission to TSOs stays outside the product ([DECISIONS.md](../DECISIONS.md)) |
| **Interoperability NC** (Reg. (EU) 2015/703) | Gas day (06:00–06:00 CET/CEST), kWh / MWh / GWh units, EIC point identifiers | `IMPLEMENTED` | [UX_REFERENCE.md](../product/UX_REFERENCE.md), [REMIT_OUTAGES.md](../operations/REMIT_OUTAGES.md), `src/eurogas_nexus/reference_data/nwe_reference_network.json` | None on gas-day/unit alignment; non-EU hubs keep local conventions where applicable |

## 2. Financial Market, Resilience & AI Regulations

| Standard | Scope / Relevance | Compliance Status | Concrete Repo Evidence | Honest Open Gaps |
|---|---|---|---|---|
| **MiFID II / MAR** (Dir. 2014/65/EU Art. 16(6)-(7); Reg. (EU) 596/2014 Art. 16; UK MAR) | Decision record-keeping (5–7 years), surveillance, Chinese-wall controls, non-advisory boundary | `SUPPORTED_BY_CONTROLS` | [RETENTION_SCHEDULE.md](RETENTION_SCHEDULE.md) (7-year `2557`-day floor), [BOOK_ISOLATION.md](../security/BOOK_ISOLATION.md), [DECISIONS.md](../DECISIONS.md), content-hashed decision packs | MiFID/MiFIR transaction reporting and order execution stay in ETRM/OMS (`OUT_OF_SCOPE`) |
| **EU DORA** (Reg. (EU) 2022/2554, in force 17 Jan 2025) | ICT risk management, incident reporting, resilience testing (HA/PITR), third-party ICT risk, info sharing | `SUPPORTED_BY_CONTROLS` | [COMPLIANCE_AUDIT.md](COMPLIANCE_AUDIT.md), [DISASTER_RECOVERY.md](../operations/DISASTER_RECOVERY.md), [BACKUP_RESTORE.md](../operations/BACKUP_RESTORE.md), [SUPPLY_CHAIN.md](../release/SUPPLY_CHAIN.md), [DATABASE_ROLES.md](../security/DATABASE_ROLES.md) | Customer operates quarterly ≥50 GB PITR drills, external TLPT/pen-test, third-party vendor register, and regulatory incident notifications |
| **EU AI Act** (Reg. (EU) 2024/1689) | Transparency, human oversight, non-autonomous high-risk boundary, data governance, audit logging | `SUPPORTED_BY_CONTROLS` | [LLM_MONITORING-EN.md](../operations/LLM_MONITORING-EN.md), [COMPLIANCE_AUDIT.md](COMPLIANCE_AUDIT.md), `src/eurogas_nexus/llm/provider.py` (no default provider; off in prod unless configured), `NEVER_MODEL_TOOLS` | Per-user daily LLM token budget not yet implemented; customer selects EU/on-prem LLM endpoint and issues internal AI transparency notices |
| **IOSCO Principles for Oil Price Reporting Agencies (2012) & Financial Benchmarks (2013) — Benchmark Administrator / PRA Obligations** | Publishing, administering, or selling market price assessments or financial benchmarks | `OUT_OF_SCOPE` | [DECISIONS.md](../DECISIONS.md) (Product boundary), [DATA_SOURCE_TERMS.md](../legal/DATA_SOURCE_TERMS.md) | Eurogas Nexus is a single-firm decision-support consumer; it never calculates, publishes, administers, or sells market benchmarks or price assessments |
| **IOSCO Principles for Oil Price Reporting Agencies (2012) & Financial Benchmarks (2013) — Benchmark Consumer & IPV Controls** | Benchmark provenance, data-integrity governance, four-eyes firm marks/overrides, reproducibility & auditability for Independent Price Verification (IPV) | `SUPPORTED_BY_CONTROLS` | [DATA_STATUS_AND_PROVENANCE.md](../user/DATA_STATUS_AND_PROVENANCE.md), `application/price_resolver.py`, `governance/four_eyes.py`, `api/routes/public/assumptions.py`, `application/as_of_reads.py`, [RETENTION_SCHEDULE.md](RETENTION_SCHEDULE.md) (7-year floor) | Strict separation of licensed, public, firm-mark, and simulated (`*_Sim`) prices; EOD close replay #65 (frozen EOD close run & IPV variance reports) remains the next Product Control milestone |

## 3. Data Protection & Residency

| Standard | Scope / Relevance | Compliance Status | Concrete Repo Evidence | Honest Open Gaps |
|---|---|---|---|---|
| **GDPR / UK GDPR** (Reg. (EU) 2016/679; UK Data Protection Act 2018) | Employee identity, session, preference & audit data; minimisation, Art. 15 access, Art. 17 erasure, Art. 30 records | `SUPPORTED_BY_CONTROLS` | [COMPLIANCE_AUDIT.md](COMPLIANCE_AUDIT.md), [RETENTION_SCHEDULE.md](RETENTION_SCHEDULE.md), `scripts/ops/personal_data_export.py`, `scripts/ops/processing_register.py` | Erasure is an admin procedure (disabling/minimising while keeping legally mandated 7-year audit/decision records under Art. 17(3)(b)); DPO completes lawful-basis/transfer fields |
| **China PIPL / DSL / CSL** | Mainland China staff data residency, important-data isolation, cross-border export & map compliance | `SUPPORTED_BY_CONTROLS` | [GLOBAL_DEPLOYMENT.md](../architecture/GLOBAL_DEPLOYMENT.md), [DATA_SOURCE_TERMS.md](../legal/DATA_SOURCE_TERMS.md) (Natural Earth borderless outline default in `china` region; external LLM off unless configured) | Separate in-country hosting, ICP filing, and CAC security assessment / standard contract approvals are `CUSTOMER_OPERATED` |
| **Singapore PDPA** | Personal data handling & overseas transfer obligations for SG desk staff | `SUPPORTED_BY_CONTROLS` | [GLOBAL_DEPLOYMENT.md](../architecture/GLOBAL_DEPLOYMENT.md), [COMPLIANCE_AUDIT.md](COMPLIANCE_AUDIT.md) | Customer DPO maintains standard contractual clauses / comparable-protection documentation |
| **Canada PIPEDA** | Personal data handling & cross-border accountability for CA desk staff | `SUPPORTED_BY_CONTROLS` | [GLOBAL_DEPLOYMENT.md](../architecture/GLOBAL_DEPLOYMENT.md), [COMPLIANCE_AUDIT.md](COMPLIANCE_AUDIT.md) | Customer confirms UK adequacy / provincial privacy notice terms in employment policies |

## 4. Information & Application Security

| Standard | Scope / Relevance | Compliance Status | Concrete Repo Evidence | Honest Open Gaps |
|---|---|---|---|---|
| **CISO Pre-Onboarding Audit (SIG / CAIQ / Enterprise TPRM)** | Pre-onboarding vendor security assessment, IAM/SSO/MFA, book isolation, dual control, audit/SIEM, crypto, SSRF/HTTP, supply chain, DR/HA & AI egress | `SUPPORTED_BY_CONTROLS` | [CISO_PRE_ONBOARDING_PACK.md](../security/CISO_PRE_ONBOARDING_PACK.md), [SECURITY_HARDENING_2026-11.md](../release/notes/SECURITY_HARDENING_2026-11.md), `scripts/security/run_security_acceptance.py`, `tests/security/` | External pen-test (G15), installer/container signing, PostgreSQL RLS, WebAuthn, KMS/Vault, Tauri CSP narrowing, and continuity/escrow contract remain open |
| **OWASP ASVS 5.0 (Level 2)** | Application authentication, session, access control, validation, crypto, logging, comms & config security | `PARTIAL` | [ASVS_CONTROL_MAPPING.md](../security/ASVS_CONTROL_MAPPING.md), [SECURITY_HARDENING_2026-11.md](../release/notes/SECURITY_HARDENING_2026-11.md), `tests/security/` (including 90-day privileged personal API key cap) | Open items: WebAuthn/hardware keys, PostgreSQL RLS defense-in-depth, KMS/Vault, Tauri CSP narrowing, external pen-test |
| **OWASP API Security Top 10 (2023)** | Broken object/function auth (BOLA/BFLA), resource consumption, SSRF, inventory, unsafe API consumption | `IMPLEMENTED` | [BOOK_ISOLATION.md](../security/BOOK_ISOLATION.md) (ORM H1 + commercial boundary H2 + method/path M2), `security/rate_limit.py` (M7), `security/permissions.py`, `llm/provider.py` | Per-user daily LLM token budget and PostgreSQL RLS remain tracked enhancements |
| **ISO/IEC 27001:2022** (Annex A technical controls) | Access control, cryptography, logging/monitoring, secure dev, supplier security, backup/resilience | `SUPPORTED_BY_CONTROLS` | [SECURITY_HARDENING_2026-11.md](../release/notes/SECURITY_HARDENING_2026-11.md), [DATABASE_ROLES.md](../security/DATABASE_ROLES.md), [BACKUP_RESTORE.md](../operations/BACKUP_RESTORE.md), [SUPPLY_CHAIN.md](../release/SUPPLY_CHAIN.md) | ISMS governance, HR/physical security, disk encryption at rest, and accredited external certification are `CUSTOMER_OPERATED` |
| **SOC 2 Trust Services Criteria** (Security, Availability, Confidentiality) | Logical access, change management, system monitoring, backup/failover, data isolation | `SUPPORTED_BY_CONTROLS` | [ASVS_CONTROL_MAPPING.md](../security/ASVS_CONTROL_MAPPING.md), [DISASTER_RECOVERY.md](../operations/DISASTER_RECOVERY.md), `.github/workflows/release.yml`, `api/dual_control.py` | SOC 2 Type I/II audit attestation requires independent CPA audit over live customer/operator environment |

## 5. Supply Chain & Secure SDLC

| Standard | Scope / Relevance | Compliance Status | Concrete Repo Evidence | Honest Open Gaps |
|---|---|---|---|---|
| **NIST SSDF (SP 800-218)** | Prepare org, protect software, produce well-secured releases, respond to vulnerabilities | `PARTIAL` | [SUPPLY_CHAIN.md](../release/SUPPLY_CHAIN.md), `tests/release/test_release_engineering.py`, `scripts/security/run_security_acceptance.py`, SHA-pinned CI, `pip-audit`/`cargo-audit` | External penetration testing and mandatory code-signing certificate provisioning pending external acceptance |
| **SLSA (Supply-chain Levels for Software Artifacts)** | Build provenance attestations, pinned build workflows, checksums | `PARTIAL` | [SUPPLY_CHAIN.md](../release/SUPPLY_CHAIN.md) (`actions/attest-build-provenance` with OIDC, SHA256SUMS, multi-arch image digests) | Explicitly documented as provenance attestation without claiming a formal SLSA Level certification; G10 artifact-complete SBOM mapping open |
| **OpenSSF Best Practices** | Reproducible lockfiles, automated vuln/licence scanning, SPDX SBOMs, security policy & disclosure | `PARTIAL` | [DEPENDENCY_LICENSE_REVIEW.md](../legal/DEPENDENCY_LICENSE_REVIEW.md), `requirements*.lock`, `package-lock.json`, `Cargo.lock`, `scripts/release/generate_sboms.py` | Artifact-complete OS/native binary SBOM coverage (G10) and independent external security badge verification not yet completed |

## 6. Technical, API, Accessibility & Documentation Standards

| Standard | Scope / Relevance | Compliance Status | Concrete Repo Evidence | Honest Open Gaps |
|---|---|---|---|---|
| **RFC 9110 / RFC 9111** (HTTP Semantics & Caching) | `ETag`, `304 Not Modified`, `Vary` parity (§15.4.5), `Cache-Control: no-store` on secrets | `IMPLEMENTED` | `src/eurogas_nexus/api/middleware/conditional.py`, `src/eurogas_nexus/api/middleware/compression.py`, `src/eurogas_nexus/api/web_client.py`, `tests/security/test_sensitive_cache_control.py` | None |
| **OpenAPI 3.1** | Machine-readable API schema & security scheme in dev; suppressed in `release` | `IMPLEMENTED` | `src/eurogas_nexus/api/app.py` (`_declare_openapi_security_scheme`, `expose_openapi` profile gate), `tests/api/test_api_profiles.py` | None |
| **SemVer 2.0.0** | Release versioning (`1.0.0-beta`), pre-release channel gating, tag alignment | `IMPLEMENTED` | `tests/release/test_release_engineering.py` (version surfaces agree, channel tags valid, legacy tags rejected), `tests/release/test_bump_version.py` | None |
| **ISO 8601 / RFC 3339** | UTC timestamps across API payloads, audit trail, gas-day alignment | `IMPLEMENTED` | `src/eurogas_nexus/db/models/` (`DateTime(timezone=True)`; the two naive columns keep a provider's raw clock), `tests/unit/test_gas_day.py`, [UX_REFERENCE.md](../product/UX_REFERENCE.md) | None |
| **ISO 4217** | Currency codes (`EUR`, `GBP`, `USD`, `CAD`, `SGD`, `CNY`) & FX conversion provenance | `IMPLEMENTED` | [UX_REFERENCE.md](../product/UX_REFERENCE.md), `GET /api/pricing/fx-rate`, ECB/BoE FX feeds | None |
| **ISO 80000 / ENTSOG SI** | Native gas units (`MWh`, `GWh/d`, `kWh/h`, `p/th`, `EUR/MWh`, `mcm/d`) preserved with explicit conversion | `IMPLEMENTED` | [UX_REFERENCE.md](../product/UX_REFERENCE.md), [REMIT_OUTAGES.md](../operations/REMIT_OUTAGES.md), `AGENTS.md` rule 17 | None |
| **WCAG 2.1 / 2.2 AA** | Keyboard navigation, contrast, focus-return, semantic headings across EN & ZH-CN workspaces | `PARTIAL` | `scripts/uat/browser_workflow_smoke.mjs` run by CI `browser-acceptance-shard` (pinned axe-core 4.10.3, WCAG 2.0/2.1 A and AA rules; a violation fails the job) | Automated gate validates WCAG 2.1 AA; full manual WCAG 2.2 AA assistive-technology (screen-reader) audit remains pending |
| **ISO/IEC/IEEE 26514 & Diátaxis** | Task-oriented client procedures, tutorials/how-to/reference/explanation separation, bilingual parity & link integrity | `IMPLEMENTED` | [docs/README.md](../README.md), `scripts/ci/check_markdown_links.py`, `tests/contract/test_documentation_language.py` | None |
