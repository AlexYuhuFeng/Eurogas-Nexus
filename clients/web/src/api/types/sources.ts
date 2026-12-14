/** Data source registry, ingestion posture, publication watch, and monitoring DTOs. */

import type { UnresolvedIdentifierDTO } from "./core";
import type { NominationDecisionDTO, PaymentDateSpecificationDTO, PortfolioSaleOptionDTO, SourceFreshnessContractDTO } from "./portfolio";

export interface SourceSystemDTO {
  source_id: string; source_system: string; datasets: string[];
  status: string; description: string;
  /** Rows held for this source; null when the server could not count them (unknown, not 0). */
  live_record_count: number | null;
  category: string; category_label: string; connectivity_status: string;
  /** How the data arrives: a connector, an operator's file import, a vendor template or a model service (#33). */
  integration?: "api" | "file_import" | "template" | "model_service" | "manual_register";
  operational_status: string; workflow_ready: boolean;
  effective_source_system: string; effective_record_count: number | null;
  effective_last_success_at_utc: string | null;
  entitlement_scope: string; freshness_expectation_minutes: number;
  credential_requirements: string[]; credential_provider_id: string | null;
  credential_state: string; credential_status: string | null;
  credential_last_tested_at_utc: string | null; credential_last_test_status: string | null;
  preview_substitute_source_system: string | null;
  preview_substitute_status: string | null;
  preview_substitute_record_count: number;
  last_success_at_utc: string | null; last_failure_at_utc: string | null;
  last_ingestion_status: string | null; last_ingestion_message: string | null;
  diagnostics: string[]; export_restrictions: string[];
  certification_stage: string; certification_allows_live: boolean;
  scheduler_enabled: boolean; circuit_state: string | null;
  next_run_at_utc: string | null; consecutive_failures: number;
  freshness_state: string | null; freshness_status?: string | null;
  source_age_seconds: number | null;
  certification_state: string | null; entitlement_state: string | null;
  adapter_version: string | null;
  /** FRESH-01: per dataset, what the manifest expects, the last receipt, the next expected
   * update and the state (current, late, stale, never; manual for a register or an import). */
  freshness_contract?: SourceFreshnessContractDTO[];
  /** ONT-02: provider identifiers this source delivered that resolve to nothing, with counts. */
  unresolved_identifiers?: UnresolvedIdentifierDTO[];
  /** The configured model endpoint of a model service (#33); never a key. */
  model_service?: { provider_name: string; model: string; host: string } | null;
  /** Public-source approval (ENTSOG, GIE): class, state and the terms an administrator accepts. */
  approval?: SourceApprovalDTO;
}

/** The approval classes of the registry (`domain/ingestion/source_approval.py`). */
export type SourceApprovalClass =
  | "approval" | "approval_and_key" | "no_approval" | "key_only" | "licensed"
  | "register" | "simulated" | "model";

export type SourceApprovalState =
  | "not_required" | "not_approved" | "approved_waiting_for_key" | "approved" | "running" | "failing";

export interface SourceApprovalDTO {
  required: boolean;
  class?: SourceApprovalClass;
  state: SourceApprovalState;
  state_words?: string;
  /** Stable reason code (`source_not_approved`, `credential_missing`, a validation failure). */
  reason: string | null;
  action?: string;
  approved_by?: string | null;
  approved_at_utc?: string | null;
  terms?: {
    provider: string; summary: string; attribution: string; terms_url: string;
    reference: string; version: string;
  } | null;
}

export interface SourceApprovalResultDTO {
  source_id: string; source_system: string; state: SourceApprovalState | "approved";
  changed: boolean; stage: string; failure?: string | null;
  approval: { approved_by: string | null; approved_at_utc: string | null; reason: string | null };
}

export interface SourceCategoryPostureDTO {
  category: string;
  category_label: string;
  registered_sources: number;
  active_sources: number;
  workflow_ready_sources: number;
  sources_needing_attention: number;
  missing_credentials: number;
  preview_substitutes_active: number;
  runtime_records: number | null;
  next_action: string;
}

export interface SourcePostureSummaryDTO {
  totals: {
    registered_sources: number;
    active_sources: number;
    workflow_ready_sources: number;
    sources_needing_attention: number;
    missing_credentials: number;
    preview_substitutes_active: number;
    runtime_records: number | null;
    /** ONT-02: distinct provider identifiers quarantined across sources. */
    unresolved_identifiers?: number;
  };
  categories: SourceCategoryPostureDTO[];
}

export type SourceSystemWire = Partial<SourceSystemDTO> & {
  source_id?: string;
  source_system?: string;
  datasets?: unknown;
  credential_requirements?: unknown;
  diagnostics?: unknown;
  export_restrictions?: unknown;
  certification_stage?: unknown;
  certification_allows_live?: unknown;
};

export interface PipelineHealthSourceDTO {
  source_name: string; status: string;
  started_at_utc: string; finished_at_utc: string | null;
  consecutive_failures: number;
}

export interface CredentialProviderDTO {
  provider_id: string; display_name: string; credential_required: boolean;
  default_model?: string | null;
  configured: boolean; status: string; redacted_preview: string | null;
  last_tested_at_utc: string | null; last_test_status: string | null;
  label?: string | null;
  /** Whether the backend actually implements a live connection test for this provider. */
  connection_test_supported?: boolean;
  /** GIE-only: how the credential was resolved (env | file | credential_store | missing | ...). */
  credential_source_kind?: string;
  /** GIE-only: stable diagnostic codes, never secret content. */
  credential_diagnostics?: string[];
  /** GIE-only: declared backend support flags (connection_test, agsi, alsi). */
  support_flags?: string[];
  /** Where the key a backend call would use comes from (#38); never the key itself. */
  effective_source?: "env" | "file" | "credential_store" | "disabled" | "missing";
  /** The variable that set it, when it came from the environment or a key file. */
  effective_variable?: string | null;
  effective_source_detail?: string;
  /** Environment variables (and key-file variable) that can carry this provider's key. */
  credential_env_vars?: string[];
  /** False when a key can be stored but no connector reads it yet. */
  connector_implemented?: boolean;
  credential_note?: string;
  /** GIE-only: the existing certification gate state, reported separately from connectivity. */
  certification?: { stage: string; allows_live: boolean; reason: string } | null;
}

export interface GieConnectionProductDTO {
  product: string; ok: boolean; error_code: string | null; http_status: number | null;
  record_count: number; normalized_rows: number; provider_last_page: number | null;
  page_size: number | null; complete: boolean | null; bounded_partial: boolean;
  response_date: string | null;
}

export interface GieConnectionTestDTO {
  ok: boolean; error_code: string | null; products: GieConnectionProductDTO[];
  tested_at_utc: string; bounded?: boolean; market_data_persisted?: boolean;
}

/** A scheduled report (``/api/reports/schedules``): generated on the worker for its roles. */
export interface ReportScheduleDTO {
  schedule_id?: string;
  name?: string;
  kind: "daily" | "weekly";
  variant?: "morning" | "eod" | null;
  sections?: string[];
  language: "en" | "zh-CN";
  at_utc: string;
  weekday?: number | null;
  roles: string[];
  email: boolean;
  enabled?: boolean;
}

/** A source in the registry: what it is, its terms and whether it is polled. */
export interface NewsSourceDTO {
  source_id: string;
  publisher: string;
  title: string;
  reuse: string;
  store: string;
  licence: string;
  attribution: string;
  home_url: string;
  terms_url: string;
  terms_read_on: string | null;
  polled: boolean;
  included: boolean;
  not_polled_because: string | null;
  /** Desk categories the source would feed (a licensed wire is an empty slot for them). */
  desk_categories?: string[];
  last_poll?: { at_utc: string | null; status: string; detail: string } | null;
}

export interface MonitoringAlertDTO {
  alert_id: string; fingerprint: string; category: string; alert_type: string;
  severity: "info" | "warning" | "critical";
  status: "open" | "acknowledged" | "resolved";
  title_en: string; title_zh_cn: string; message_en: string; message_zh_cn: string;
  entity_type: string; entity_id: string; event_time_utc: string;
  detected_at_utc: string; updated_at_utc: string;
  acknowledged_at_utc: string | null; resolved_at_utc: string | null;
  occurrence_count: number; evidence_snapshot: Record<string, unknown>;
  source_refs: string[]; warnings: string[]; llm_provider_id: string;
  llm_status: string; llm_summary_en: string | null; llm_summary_zh_cn: string | null;
  llm_last_attempt_at_utc: string | null; simulated: boolean;
  human_review_required: boolean;
}

/** One person's own mark on one alert (GET/POST /api/me/alert-state). */
export interface AlertReaderMarkDTO {
  read: boolean;
  dismissed: boolean;
  read_at_utc: string | null;
  dismissed_at_utc: string | null;
}

export interface MonitoringSummaryDTO {
  open_count: number; acknowledged_count: number; critical_count: number;
  warning_count: number; info_count: number; llm_pending_count: number;
  simulated_count: number;
}

export interface MonitoringAnalysisDTO {
  analysis_id: string | null; alert_id: string; provider_id: string;
  provider_status: string; answer: string | null; model: string; language: string;
  source_refs: string[]; warnings: string[]; human_review_required: boolean;
}

/** One declared payable line of a stored payment schedule (read-only transport). */
export interface PaymentScheduleItemDTO {
  item_id: string;
  cash_flow_category: string;
  flow_direction: "INFLOW" | "OUTFLOW";
  source_reference: string;
  date_specification: PaymentDateSpecificationDTO;
}

export interface PortfolioResourceDTO {
  resource_id: string; resource_name: string; resource_type: string; delivery_mode: string;
  location_point_name: string; available_quantity_mwh_per_day: number;
  contract_cost_gbp_mwh: number; variable_cost_gbp_mwh?: number;
  fuel_loss_allowance_pct?: number; screen_sale_cash_lag_days?: number | null;
  delivery_tolerance_pct?: number | null; nomination_tolerance_pct?: number | null;
  tolerance_risk_allowance_gbp_mwh?: number; upstream_payment_lag_days?: number;
  settlement_frequency?: string; required_tso_access?: string[];
  accessible_tsos?: string[] | null; pricing_method?: string; source_refs?: string[];
}

export interface ResourcePoolOptionsDTO {
  scope: string; data_source: string;
  /** The explicit gas day the composition selected tariffs for, or null. */
  tariff_applicability_date?: string | null;
  portfolio_resources: PortfolioResourceDTO[];
  sale_options: PortfolioSaleOptionDTO[];
  blockers: string[]; warnings: string[];
}

/**
 * One Data Product catalogue entry (Architecture V2 Wave 4).
 *
 * The catalogue is the platform's declared read model: what a product is, which case it
 * answers, its time basis, the source families behind it, and - per principal - whether this
 * caller may see its values. `provenance` is present only when the caller is entitled **and**
 * the deployment could measure it: a restricted product carries none because the values are
 * withheld, and an entitled product carries none when the deployment has no runtime database
 * to measure with. Both read as "nothing to show" rather than as a zero, which is a
 * measurement - the two are told apart by `restricted` and by the catalogue's own
 * `runtime_available` flag, never by the absence alone.
 */
export interface DataProductDTO {
  product_id: string;
  business_name: string;
  description: string;
  domain: string;
  availability: { state: string; note: string };
  time_basis: {
    basis: string;
    gas_day_calendar: string | null;
    freshness_expectation_minutes: number | null;
  };
  source_families: string[];
  simulated_families: string[];
  entitlement_families: string[];
  served_by: Array<{ kind: string; reference: string; description: string }>;
  provenance_tables: string[];
  restricted: boolean;
  entitlement: {
    status: string;
    reason: string;
    required_family_count: number;
    granted_family_count: number;
    restricted_family_count: number;
    note: string;
  };
  provenance: {
    as_of_utc: string | null;
    row_count: number;
    freshness: { status: string; expectation_minutes: number | null; last_observed_at_utc: string | null };
    confidence: string;
    quality_flags: string[];
  } | null;
  human_review_required: boolean;
}

export interface DataProductCatalogueDTO {
  catalogue_version: string;
  generated_at_utc: string;
  runtime_available: boolean;
  products: DataProductDTO[];
  entitlement_summary: {
    total_products: number;
    allowed_products: number;
    restricted_products: number;
  };
}

/** TAR-2: one source tier in precedence order, and whether it was the one used. */
export interface SourceTierDTO {
  tier: string;
  label: string;
  used: boolean;
  /** not_held, stale, not_covering, not_configured, not_entitled, not_tried, or used. */
  reason: string;
  note: string | null;
  quantity?: number;
  value?: number;
  source?: string;
  reference?: string;
  as_of?: string;
  unit?: string;
}

/** TAR-2: the source order in force per kind, and the firm's configured banks (GET /api/pricing/source-precedence). */
export interface SourcePrecedenceDTO {
  kinds: {
    kind: string;
    context: string | null;
    order: string[];
    order_source: string;
    tiers: { tier: string; label: string }[];
  }[];
  institutions: {
    key: string;
    name: string;
    source_system: string;
    contracted: boolean;
    provides: string[];
    access: string;
    agreement_recorded?: boolean;
    contexts?: string[];
    max_age_days?: number | null;
    live_feed: string | null;
  }[];
  live_feed_terms: string;
}

/** Package G: where a calendar item came from (GET /api/publications/calendar). */
export interface PublicationSourceDTO {
  publication_id: string | null;
  publisher: string | null;
  title: string | null;
  url: string | null;
  /** fetched (read by the product), rule_derived, published, or hand_maintained (typed by the desk). */
  basis: "fetched" | "rule_derived" | "published" | "hand_maintained";
  fetched_at_utc: string | null;
  published_at_utc: string | null;
  changed_at_utc: string | null;
  attribution: string;
  checked?: boolean;
  file_source?: string;
  /** A publication fetched under its publisher's written consent: the consent line. */
  consent?: string;
  version?: string;
}

/** Package G: one item of the desk's calendar. */
export interface PublicationCalendarItemDTO {
  key: string;
  kind: "non_trading_day" | "early_close" | "expiry" | "auction" | "slot_offer" | "offer_levels" | "check_calendar" | "source_changed";
  at: string;
  day?: string;
  title: string;
  hubs: string[];
  venue?: string;
  product?: string;
  capacity?: "firm" | "interruptible";
  offers_from?: string | null;
  offers_to?: string | null;
  overdue?: boolean;
  source: PublicationSourceDTO;
}

/** Package G: one watched publication with its terms and state (GET /api/publications/sources). */
export interface WatchedPublicationDTO {
  publication_id: string;
  title: string;
  publisher: string;
  kind: string;
  hubs: string[];
  url: string;
  document_format: string;
  verdict: "fetch" | "hand_maintained" | "link_only" | "consented";
  terms_quote: string;
  terms_url: string;
  terms_checked_on: string;
  verified_live: boolean;
  interval_minutes: number | null;
  delivery: "web" | "platform" | "email";
  attribution: string;
  notes: string;
  state: "current" | "needs_confirmation" | "unreachable" | "never_fetched" | "hand_maintained" | "link_only" | "consent_withdrawn" | "not_implemented" | "site_refuses";
  detail: string;
  last_checked_at_utc: string | null;
  last_fetched_at_utc: string | null;
  last_changed_at_utc: string | null;
  document_url: string | null;
  pending_url: string | null;
  pending_since_utc: string | null;
  confirmed_by: string | null;
  confirmed_at_utc: string | null;
  fetch_refusal: string | null;
  hand_file?: { venue: string; checked: boolean; check_by: string | null; source: string; years: number[]; overdue: boolean; fallback_only?: boolean } | null;
  /** Fetched under a publisher's written consent (owner, 2026-11-28). */
  consent_publisher?: string | null;
  consent_line?: string | null;
  source_family?: string | null;
  site_refusal?: string;
  history?: string;
  consecutive_failures?: number;
  next_check_at_utc?: string | null;
  record_summary?: { kind: string; first_day?: string | null; last_day?: string | null; series?: number; years?: number[]; closed?: number; early_closes?: number; expiries?: number; version?: string } | null;
}

/** A publisher's written consent, as the owner reported it (GET /api/publications/consents). */
export interface PublisherConsentDTO {
  publisher_id: string;
  name: string;
  scope: string;
  basis: string;
  reported_on: string;
  supersedes: string;
  families: string[];
  state: "in_force" | "withdrawn";
  withdrawn_at_utc: string | null;
  withdrawn_by: string | null;
  withdrawn_reason: string;
  line: string;
}

export interface NominationScheduleResultDTO {
  status: string;
  final_quantity_mwh: number;
  decisions: NominationDecisionDTO[];
  warnings: string[];
  human_review_required: boolean;
}

export interface DevCredentialLoginInputDTO {
  username: string; password: string;
}
