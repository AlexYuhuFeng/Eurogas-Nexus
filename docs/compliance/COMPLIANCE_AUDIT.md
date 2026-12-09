# Compliance audit (2026-11-30, release 1.0.0-beta)

Status: Current
Audience: Compliance officers, DPO, IT risk, internal/external auditors
Owner: Eurogas Nexus engineering
Last verified: 2026-11-30 / 1.0.0-beta

An engineering review of how Eurogas Nexus supports a trading house's compliance
obligations: security, operational resilience (DORA), AI governance (EU AI Act), data
protection and residency, market regulation (REMIT / REMIT II / UK REMIT / MAR / MiFID II),
reporting, data sourcing and licensing, and legal exposure. It records what the product does,
the evidence for it, and the gaps. **It is not legal advice**: each customer's counsel and
compliance function confirm the conclusions for their entities and jurisdictions before go-live.

For the full multi-domain control-by-standard view, see
[STANDARDS_COMPLIANCE_MATRIX.md](STANDARDS_COMPLIANCE_MATRIX.md).

## Summary

| Area | Status | Open items |
|---|---|---|
| Product boundary (no orders, nominations, settlement) | Met | — |
| Security controls & CISO pre-onboarding audit (SIG/CAIQ/TPRM) | Largely met | Deployment disk/volume encryption at rest; external pen-test (G15); code signing; WebAuthn, PostgreSQL RLS, KMS/Vault, Tauri CSP narrowing, continuity/escrow |
| Operational resilience (EU DORA 2022/2554) | Supported | Customer-operated ICT risk framework, quarterly PITR drills, third-party vendor register |
| AI governance (EU AI Act 2024/1689) | Supported | External provider off by default; customer-configured EU/local endpoint & per-day LLM budget |
| Data protection (GDPR / UK GDPR / PIPL / PDPA / PIPEDA) | Largely met | Erasure is a documented admin procedure, not self-service |
| Data residency and cross-border transfer | Met by design | China installation and export approvals are customer-run |
| Market regulation (REMIT, REMIT II, UK REMIT, MAR, MiFID II) | Supported | Customer to map desks to book scopes & configure own ACER/Ofgem participant codes |
| IOSCO Principles (PRA 2012 & Financial Benchmarks 2013) | `OUT_OF_SCOPE` (Administrator/PRA) / `SUPPORTED_BY_CONTROLS` (Consumer/IPV) | Never publishes/administers benchmarks; EOD close replay #65 is the next Product Control milestone |
| Reporting | Internal reports and exports met | Regulatory transaction & 24-month exposure reporting stays with the ETRM/RRM |
| Data sourcing, scraping and licensing | Met | Written publisher consents held by owner (`publisher_consents.toml`); confirm before go-live |
| Open-source licences | Met | — |
| Legal claims and trademarks | Met | Customer contract sets liability and warranty terms |

## 1. Product boundary

The product is decision support. It never places orders, nominates capacity, settles or
reports transactions (`AGENTS.md` rules 8-9; [DECISIONS.md](../DECISIONS.md)).
Decided cases leave only as signed hand-offs that a receiving system must book under its
own controls (`GET /api/decision-cases/{id}/handoff`, gated by the `REVIEW` floor and author/approver
membership, carrying "Not an order" in every document). Every analytic output carries
`research_only` and `human_review_required`.

## 2. Security & CISO Pre-Onboarding Audit (SIG / CAIQ / Enterprise TPRM)

Controls reflect the completed 2026-11 pre-onboarding remediation
(what an installation notices: [SECURITY_HARDENING_2026-11.md](../release/notes/SECURITY_HARDENING_2026-11.md))
and are consolidated for vendor/CISO pre-onboarding reviews (SIG/CAIQ, ISO/IEC 27001:2022,
OWASP ASVS 5.0, and DORA Art. 28–30) in
[CISO_PRE_ONBOARDING_PACK.md](../security/CISO_PRE_ONBOARDING_PACK.md):

| Control | Evidence |
|---|---|
| CISO pre-onboarding vendor pack (SIG/CAIQ/TPRM) | [CISO_PRE_ONBOARDING_PACK.md](../security/CISO_PRE_ONBOARDING_PACK.md), [SECURITY_HARDENING_2026-11.md](../release/notes/SECURITY_HARDENING_2026-11.md) |
| Authentication: OIDC PKCE, gateway SSO (SAML, Kerberos, vendor agents; 32+ char secret), local accounts with scrypt + TOTP MFA + recovery codes, scoped service-principal deployment token (`service` default), API keys with HMAC storage (90-day privileged personal key cap) | `security/oidc.py`, `security/gateway_auth.py`, [LOCAL_ACCOUNTS.md](../security/LOCAL_ACCOUNTS.md), [DEPLOYMENT_TOKEN.md](../security/DEPLOYMENT_TOKEN.md), `tests/security/test_personal_api_keys.py` |
| Authorisation: RBAC roles, method/path route permissions, default-on ORM Book Isolation (`db/book_scope.py`), default-commercial boundary (`PLATFORM_PATH_PREFIXES`), `risk.limits.read` limits gate, no self-grants, dual control with cooling period & critical break-glass | `security/permissions.py`, [BOOK_ISOLATION.md](../security/BOOK_ISOLATION.md), `api/dual_control.py`, `tests/security/test_access_self_grant.py` |
| Licensed data & price integrity: licence register gates scope grants (`/api/access/market-data-licences`); `PUBLISH:<family>` service-principal gate for licensed venue ticks; `Cache-Control: no-store` on `/api/me`, `/api/auth/*`, `/api/credentials/*` | `security/credentials.py`, `api/web_client.py`, `tests/security/test_sensitive_cache_control.py` |
| Tamper-evident audit trail: hash chain (`audit_chain`), checkpoints (`audit_chain_anchors`), DB guard triggers (`0095_security_hardening`), INSERT-only app DB role (`eurogas_app`), SIEM forwarding (`EUROGAS_NEXUS_AUDIT_SINK`), 7-year floor (`2557` days) | [DATABASE_ROLES.md](../security/DATABASE_ROLES.md), [RETENTION_SCHEDULE.md](RETENTION_SCHEDULE.md), `GET /api/audit/verify` |
| Secrets, key rotation & abuse protection: `MultiFernet` rotation (`EUROGAS_NEXUS_SECRET_KEY_PREVIOUS`), per-principal write/heavy quotas & SSE stream cap via Valkey shared cache, CSV/XLSX formula neutralisation (`core/csv_safety.py`), startup preflight | `scripts/ops/rotate_secret_key.py`, `security/rate_limit.py`, `scripts/ops/check_config.py --strict` |
| Transport, headers & hardened runtime: HTTPS Caddy gateway, `SecurityHeadersMiddleware` on all deployments, narrowed Web CSP, non-root read-only containers | `api/web_client.py`, `deploy/runtime/` |
| Supply chain: SHA-pinned actions, hash-pinned locks, SPDX 2.3 SBOMs, licence & vulnerability audits, provenance attestation, checksums | [SUPPLY_CHAIN.md](../release/SUPPLY_CHAIN.md) |
| Application security verification | [ASVS_CONTROL_MAPPING.md](../security/ASVS_CONTROL_MAPPING.md), `scripts/security/run_security_acceptance.py`, `tests/security/` |

**Findings**

- **Code signing (not a finding):** the installers ship unsigned (`unsigned_pending_external`).
  Whether to sign them, and with which certificate (public CA or the firm's internal
  enterprise CA), is the deploying firm's decision; the release records each artifact's
  signing state and keeps Authenticode/GPG signing hooks. Integrity is covered by SHA-256
  checksums and build provenance attestations on every release.
- **S2 (medium, customer IT):** encryption at rest (database volume, object-store buckets) is
  provided by the deployment (disk or cloud volume encryption, encrypted backup target),
  alongside pgBackRest backup encryption (`BACKUP_CIPHER_PASSPHRASE`). Record it in the
  installation run book.
- **S3 (low, customer IT):** gateway SSO trusts headers only with a 32+ character secret;
  the gateway must strip client-supplied identity headers (documented).
- **S4 (low, product):** WebAuthn/hardware MFA keys, PostgreSQL RLS as a second isolation
  layer, and external KMS/Vault integration remain
  tracked post-beta improvements in [ASVS_CONTROL_MAPPING.md](../security/ASVS_CONTROL_MAPPING.md).

## 3. Data protection and residency

Personal data held: identity (name, e-mail, office, job functions), sessions, API key
metadata, preferences, and the audit trail of actions. No market counterparty personal
data is required; ETRM imports carry an optional counterparty label only.

| Obligation | Support |
|---|---|
| Lawful basis and purpose | Employment / legitimate interest of the firm; data limited to access control and accountability |
| Minimisation | Only the fields above; preferences hold no personal content |
| Retention | By data class ([RETENTION_SCHEDULE.md](RETENTION_SCHEDULE.md)): trading records, decisions and audit kept at least 7 years (`DEFAULT_AUDIT_RETENTION_DAYS = MIN = 2557`, operator prune refuses less); settlements and fundamentals kept; ticks archived then thinned, raw pages stored once then offloaded, intraday snapshots archived then removed, each verified in object storage first; scheduled daily and audited (`scripts/ops/retention.py`) |
| Access requests | `scripts/ops/personal_data_export.py` exports every record naming the person, secrets withheld, and audits the export |
| Erasure and rectification | Administrators disable the identity and minimise its profile; records the firm must keep by law (audit trail, decision records) are retained, which GDPR Art. 17(3)(b) permits for legal obligations |
| Cross-border transfers | One UK-hosted primary for UK, Canada and Singapore; a separate China installation; transfers only by approved, signed, one-way exports ([GLOBAL_DEPLOYMENT.md](../architecture/GLOBAL_DEPLOYMENT.md)) |
| China (PIPL, DSL, CSL) | China staff data stays in the China installation; external LLM calls off by default unless an approved in-country endpoint is configured |

**Findings**

- **P1 (medium, product):** erasure is an administrator procedure, not a self-service
  function; acceptable for an employee system, to be confirmed by the customer's DPO.
- **P2 (low, customer DPO):** record the processing activity, the retention period and the
  transfer mechanism (UK adequacy for Canada; standard clauses for Singapore) in the
  customer's register. `scripts/ops/processing_register.py` drafts the Art. 30 record from
  the installation's own configuration; the DPO completes lawful basis and transfers.

## 4. Market regulation

| Rule | Relevance | Support |
|---|---|---|
| REMIT Art. 3-5 (insider dealing, market manipulation, inside information) | REMIT UMMs and the firm's own analysis may be inside information | UMMs imported from public platforms (GIE IIP, ENTSOG TP) and file import; decision cases, evidence and access are audited; book isolation and four-eyes before any hand-off |
| REMIT II (Regulation (EU) 2024/1106 & Implementing Regulation (EU) 2026/256, in force 29 April 2026) | Expanded scope (LNG, storage, algorithmic trading/DEA), stricter inside-information controls, faster reporting & 24-month exposure obligations | Decision-record keeping (7-year floor), LNG/storage fundamentals & UMM tracking, surveillance alignment (`scripts/ops/surveillance_report.py`), and book/inside-information barriers; regulatory transaction and 24-month exposure reporting stay in the firm's ETRM / RRM |
| UK REMIT (Ofgem) | Equivalent GB wholesale gas market integrity, inside-information & record-keeping regime | Same book-scope barriers, UMM ingestion, 7-year audit/decision retention, and `EUROGAS_NEXUS_REMIT_OWN_PARTICIPANTS` surveillance hooks; Ofgem RRM reporting stays with the ETRM/RRM |
| REMIT Art. 8 / Implementing Regulation 1348/2014 (transaction reporting) | Not performed here | The ETRM / registered reporting mechanism reports trades |
| MAR / UK MAR (surveillance, records of orders and decisions) | Decision evidence and rationale | Decision packs with content hash; audit and decision records retained at least 7 years (`2557`-day floor enforced in code) |
| MiFID II Art. 16(6)-(7) record-keeping (where the firm is authorised) | Records of decisions leading to trades | As above; exports are reproducible from immutable snapshots |
| EMIR | Not performed here | ETRM / trade repository |

**Findings**

- **M1 (low, customer compliance):** information barriers between offices and desks are
  enforced by default-on ORM book scopes (`BOOKS:` scopes,
  [BOOK_ISOLATION.md](../security/BOOK_ISOLATION.md)). Compliance maps each desk to its books and
  reviews the group-to-scope map; analysis that is not book-bearing (market data, REMIT
  UMMs) is shared by source family, so a barrier on those needs a separate installation.
- **M2 (low, customer compliance):** `scripts/ops/surveillance_report.py` lines up decision
  cases, recorded decisions and ETRM trades against REMIT disclosure timing and raises
  alerts (late disclosure of the firm's own outages; activity on affected hubs before its own
  or another participant's disclosure) as CSV or JSON for the firm's surveillance system.
  Compliance sets `EUROGAS_NEXUS_REMIT_OWN_PARTICIPANTS`, schedules the report and reviews
  the alerts; they are decision support, not findings.

### IOSCO Principles (PRA Principles 2012 & Financial Benchmarks 2013)

| Scope | Status | Technical & Governance Reality |
|---|---|---|
| **Benchmark Administrator / Price Reporting Agency (PRA) obligations** (IOSCO PRA Principles 2012; Financial Benchmarks 2013, Principles 1–19) | `OUT_OF_SCOPE` | Eurogas Nexus is an internal, single-firm decision-support consumer ([DECISIONS.md](../DECISIONS.md), Product boundary). It never submits quotes to benchmark administrators, calculates official market benchmarks, or publishes/sells price assessments externally ([DATA_SOURCE_TERMS.md](../legal/DATA_SOURCE_TERMS.md)). |
| **Benchmark Consumer & Independent Price Verification (IPV) controls** | `SUPPORTED_BY_CONTROLS` | Every price, curve, and mark preserves source, methodology, delivery period, observation/publication timestamp, and freshness status ([DATA_STATUS_AND_PROVENANCE.md](../user/DATA_STATUS_AND_PROVENANCE.md), `application/price_resolver.py`); licensed venue ticks (`PUBLISH:<family>`), consented public sources (`publisher_consents.toml`), firm marks (`firm_marks`), and simulated series (`*_Sim`) are strictly separated and never mixed (`is_simulated`). Firm marks and curve/assumption overrides require maker-checker / four-eyes approval (`governance/four_eyes.py`, `api/routes/public/assumptions.py`), historical reads support point-in-time `as_of` reproducibility (`application/as_of_reads.py`, `valuation_snapshots`), and settlements/curves/marks/audit trails are retained under a 7-year floor ([RETENTION_SCHEDULE.md](RETENTION_SCHEDULE.md)). **Next Product Control milestone:** EOD close replay (#65 — frozen EOD close run & IPV variance reporting) remains open in the Product Control roadmap. |

## 5. Operational resilience (EU DORA, Regulation (EU) 2022/2554)

Applicable since 17 January 2025 to EU financial entities and relevant third-party ICT setups
serving regulated desks. Eurogas Nexus supports customer DORA compliance across all five pillars
without replacing the firm's enterprise ICT governance:

| DORA Pillar | Technical support in Eurogas Nexus | Customer-operated duty |
|---|---|---|
| 1. ICT Risk Management (Art. 5-16) | Default-on book isolation, RBAC, MFA, dual control, hardened non-root read-only containers, startup security preflight (`check_config.py --strict`), tamper-evident audit chain | Customer ICT risk policy, network segmentation, disk/bucket encryption at rest, key custody |
| 2. ICT Incident Management & Reporting (Art. 17-23) | Unified error taxonomy & `X-Request-Id` correlation IDs (`api/error_handlers.py`), Prometheus metrics & Alertmanager rules, SIEM forwarding (`EUROGAS_NEXUS_AUDIT_SINK`), runbooks ([INCIDENT_RESPONSE.md](../operations/INCIDENT_RESPONSE.md)) | Customer SOC triage, classification, and regulatory major-incident notification timelines |
| 3. Digital Operational Resilience Testing (Art. 24-27) | Two-node PostgreSQL 16 HA hot standby (`deploy/ha/failover.sh`, `rejoin.sh`), pgBackRest continuous WAL + PITR, automated HA/PITR drill harness (`ha_drill.py`), readiness/failover probes ([DISASTER_RECOVERY.md](../operations/DISASTER_RECOVERY.md), [BACKUP_RESTORE.md](../operations/BACKUP_RESTORE.md)) | Quarterly customer PITR/failover drills at realistic DB size (≥ 50 GB) and external threat-led penetration testing |
| 4. ICT Third-Party Risk Management (Art. 28-44) | SHA-pinned CI actions, hash-locked dependencies, SPDX 2.3 SBOMs, build provenance attestations, no default external LLM, no telemetry phone-home ([SUPPLY_CHAIN.md](../release/SUPPLY_CHAIN.md)) | Customer vendor register, contractual exit/audit clauses, licensed data & LLM provider assessments |
| 5. Information Sharing (Art. 45) | Structured SIEM/NDJSON export and auditable alert summaries | Customer participation in sector threat-sharing circles |

## 6. AI governance (EU AI Act, Regulation (EU) 2024/1689)

Eurogas Nexus uses LLMs exclusively as an optional, bounded decision-support aid (alert
enrichment, news summaries, report drafts), never for autonomous trading, credit scoring, or
execution (`AGENTS.md` rule 8; [LLM_MONITORING-EN.md](../operations/LLM_MONITORING-EN.md)).

| Requirement | Technical support in Eurogas Nexus | Open items / customer duty |
|---|---|---|
| Human oversight & non-execution boundary | `NEVER_MODEL_TOOLS` and read-only role-allow-listed AI tools; every AI output marked `research_only`, `human_review_required`, and AI-labelled with source citations; signed hand-offs always require human `REVIEW` | Desk operators review AI notes against underlying cited market/fundamental evidence |
| Transparency & provenance | `GET /api/me` exposes `ai` availability/reason; alert and news notes record AI enrichment status, model provenance, and cited source items | Customer internal AI usage disclosure to staff/compliance |
| Data governance & residency | No default LLM provider (`EUROGAS_NEXUS_LLM_BASE_URL` unset = off in production/release, `llm/provider.py`); supports EU-hosted or self-hosted/on-premises models (vLLM/Ollama); payloads exclude raw licensed datasets | Customer selects approved EU/on-prem endpoint and configures `EUROGAS_NEXUS_LLM_*`; per-user daily LLM token budget remains a post-beta item |
| Auditability & service identity | AI calls attributed to named `ACTIVE SERVICE` principal (`EUROGAS_NEXUS_WORKER_PRINCIPAL`, D7) or authenticated user, logged to tamper-evident `audit_events` | Customer reviews AI audit events in SIEM |

## 7. Reporting

Internal reports: position ladder by hub, book, business, region or legal entity in a chosen
currency; gas-for-power; NW Europe balance; decision packs. All export as CSV
(`format=csv`, formula-injection neutralised by `core/csv_safety.py`) and through the API.
Regulatory reports (REMIT, REMIT II, EMIR, MiFIR) are out of scope by design and stay with
the systems of record.

## 8. Data sourcing, scraping and licensing

- Public sources are used under their published terms with attribution
  ([DATA_SOURCE_TERMS.md](../legal/DATA_SOURCE_TERMS.md)).
- Consented public sources (e.g., THE imbalance prices, National Gas SAP/SMP, MIBGAS, EEX NGP
  and calendars, ICE schedules, LNG slot boards) are governed by
  `src/eurogas_nexus/reference_data/publisher_consents.toml`, enforced in code for internal
  firm use only (no resale/redistribution), with administrator withdrawal in
  **Admin → Data sources → Watched publications** (`publisher_consent_states`).
- Licensed market data enters only under the customer's own licence: connectors or
  file imports, stored under the licence's source family, granted to people only against
  the licence register, which records licence type, display/non-display use, offices,
  seats and holders for vendor audits.
- **No scraping** of exchange or vendor web pages whose terms exclude systematic
  extraction or commercial reuse ([DATA_SOURCE_TERMS.md](../legal/DATA_SOURCE_TERMS.md));
  where no licensed price exists the product shows the gap, never a substitute.
- Simulated prices (`*_Sim`) are labelled, blocked in `trial`/`release`, and never used as
  marks, risk figures or market prices.
- The network map uses open-licence basemaps (OpenFreeMap, VersaTiles; OpenStreetMap data
  under ODbL with attribution shown on the map) and SciGRID_gas IGGIELGN (CC BY 4.0). A China
  installation defaults to a bundled Natural Earth outline (public domain) that draws no
  Chinese territory or borders.

**Findings**

- **D1 (low, customer):** the REMIT import records the source platform with every message.
  GIE IIP states its data may be reused with the source credited. For EEX Transparency,
  Gassco and PRISMA no public commercial-reuse statement was found; the import refuses them
  until the operator confirms the terms in writing (`--terms-confirmed`, stored with the
  data). ACER's position is that platform restrictions on using published inside
  information are not consistent with REMIT.
- **D2 (low, product):** the licence register records display versus non-display use but
  does not yet enforce it per feature (for example, curves and risk are non-display use).
- **D3 (low, customer):** the written publisher consents listed in
  `src/eurogas_nexus/reference_data/publisher_consents.toml` were reported by the owner on
  2026-11-28 and are held outside the repository; the customer's legal team should verify
  and archive the signed consent copies before production go-live.

## 9. Open-source and third-party licences

Dependencies are audited for commercial use in CI (Python, npm, Rust), with reviewed
exceptions in [DEPENDENCY_LICENSE_REVIEW.md](../legal/DEPENDENCY_LICENSE_REVIEW.md); notices ship in
the release's `THIRD_PARTY_NOTICES.md` (written by `scripts/release/generate_sboms.py`); SPDX 2.3 SBOMs ship with every release.

## 10. Legal claims and trademarks

- The product makes no investment recommendation and promises no outcome; outputs are
  labelled as decision support for human review.
- Exchange, vendor and platform names (EEX, ICE, Trayport, Kpler, Platts, Argus, ENTSOG,
  GIE, ENTSO-E) are used descriptively to name data sources; no logos or endorsements.
- The product is proprietary (`LICENSE`); liability, warranty and support terms belong in
  the customer contract.

## Re-run

Repeat this audit before each minor release and before `1.0.0` GA, updating the findings and
[STANDARDS_COMPLIANCE_MATRIX.md](STANDARDS_COMPLIANCE_MATRIX.md). Findings for the customer's
own programme: S2, S3, P2, M1, M2, D1, D3.
