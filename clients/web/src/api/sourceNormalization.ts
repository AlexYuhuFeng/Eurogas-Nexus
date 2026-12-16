/** Normalization helpers for `/api/sources` responses. */

import type { ApiResponse, SourceSystemDTO, SourceSystemWire } from "./types/index";

const SOURCE_CATEGORY_BY_SYSTEM: Record<string, string> = {
  ARGUS: "price",
  BBL: "tariff",
  CNMCENAGAS: "tariff",
  DEEPSEEK: "ai",
  ECB: "fx",
  EEX: "price",
  EEX_SIM: "price",
  ENTSOG: "infrastructure",
  FLUXYSBELGIUM: "tariff",
  GERMANTSO: "tariff",
  GIE: "infrastructure",
  GTS: "tariff",
  ICE_OCM: "price",
  ICE_OCM_SIM: "price",
  ICIS: "price",
  ICIS_SIM: "price",
  IUK: "tariff",
  KPLER: "price",
  NATRAN: "tariff",
  NATIONALGASNTS: "tariff",
  NATIONAL_GAS_NTS: "tariff",
  PLATTS: "price",
  TRAYPORT: "price",
  TRAYPORT_SIM: "price",
  WEATHER: "weather",
};

const SOURCE_CATEGORY_LABELS: Record<string, string> = {
  ai: "LLM",
  fx: "FX",
  infrastructure: "Infrastructure",
  price: "Prices",
  tariff: "TSO Tariffs",
  weather: "Weather",
};

export const SIMULATED_PRICE_SOURCE_SYSTEMS = ["EEX_Sim", "ICE_OCM_Sim", "Trayport_Sim", "ICIS_Sim"];

/**
 * A source's record count as sent: null is the server saying it could not count (the read
 * failed), kept unknown rather than read as 0; an absent field (an older server) is 0.
 */
function parseRecordCount(value: unknown): number | null {
  if (value === null) return null;
  const count = Number(value ?? 0);
  return Number.isFinite(count) ? count : null;
}

function sourceSystemKey(value: string): string {
  return value.trim().toUpperCase().replace(/[\s-]+/g, "_");
}

function asStringArray(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string" && item.trim().length > 0)
    : [];
}

export function normalizeSourceSystem(raw: SourceSystemWire): SourceSystemDTO {
  const sourceSystem = raw.source_system?.trim() || "Unknown";
  const sourceKey = sourceSystemKey(sourceSystem);
  const category = raw.category || SOURCE_CATEGORY_BY_SYSTEM[sourceKey] || "price";
  const credentialRequirements = asStringArray(raw.credential_requirements);
  const credentialRequired = credentialRequirements.length > 0;
  // null is the server saying the count read failed: keep it unknown, never 0.
  const liveRecordCount = parseRecordCount(raw.live_record_count);
  const hasLiveRecords = (liveRecordCount ?? 0) > 0;
  const status = raw.status || (hasLiveRecords ? "active" : "registered");
  const credentialState = raw.credential_state || (credentialRequired ? "missing" : "not_required");
  const connectivityStatus =
    raw.connectivity_status ||
    (credentialState === "missing"
      ? "needs_credential"
      : hasLiveRecords
        ? "active"
        : status);
  const diagnostics = asStringArray(raw.diagnostics);
  const previewSubstituteStatus = raw.preview_substitute_status ?? null;
  const previewSubstituteRecordCount = Number(raw.preview_substitute_record_count ?? 0);
  const operationalStatus =
    raw.operational_status ||
    (connectivityStatus === "active"
      ? "active"
      : previewSubstituteStatus === "active" && previewSubstituteRecordCount > 0
        ? "active_simulated"
        : connectivityStatus);
  const workflowReady = raw.workflow_ready ?? ["active", "active_simulated"].includes(operationalStatus);

  return {
    source_id: raw.source_id || `src-${sourceKey.toLowerCase().replace(/_/g, "-")}`,
    source_system: sourceSystem,
    datasets: asStringArray(raw.datasets),
    status: connectivityStatus,
    description: raw.description || `${sourceSystem} data source.`,
    live_record_count: liveRecordCount,
    category,
    category_label: raw.category_label || SOURCE_CATEGORY_LABELS[category] || category,
    connectivity_status: connectivityStatus,
    operational_status: operationalStatus,
    workflow_ready: workflowReady,
    effective_source_system:
      raw.effective_source_system ??
      (operationalStatus === "active_simulated"
        ? raw.preview_substitute_source_system ?? sourceSystem
        : sourceSystem),
    effective_record_count:
      raw.effective_record_count !== undefined
        ? parseRecordCount(raw.effective_record_count)
        : operationalStatus === "active_simulated"
          ? previewSubstituteRecordCount
          : liveRecordCount,
    effective_last_success_at_utc: raw.effective_last_success_at_utc ?? raw.last_success_at_utc ?? null,
    entitlement_scope: raw.entitlement_scope || (credentialRequired ? "licensed" : "public"),
    freshness_expectation_minutes: Number(raw.freshness_expectation_minutes ?? 0),
    credential_requirements: credentialRequirements,
    credential_provider_id: raw.credential_provider_id ?? (credentialRequired ? sourceSystem : null),
    credential_state: credentialState,
    credential_status: raw.credential_status ?? null,
    credential_last_tested_at_utc: raw.credential_last_tested_at_utc ?? null,
    credential_last_test_status: raw.credential_last_test_status ?? null,
    preview_substitute_source_system: raw.preview_substitute_source_system ?? null,
    preview_substitute_status: previewSubstituteStatus,
    preview_substitute_record_count: previewSubstituteRecordCount,
    last_success_at_utc: raw.last_success_at_utc ?? null,
    last_failure_at_utc: raw.last_failure_at_utc ?? null,
    last_ingestion_status: raw.last_ingestion_status ?? null,
    last_ingestion_message: raw.last_ingestion_message ?? null,
    certification_stage:
      typeof raw.certification_stage === "string" && raw.certification_stage.trim()
        ? raw.certification_stage.trim()
        : "unverified",
    certification_allows_live: Boolean(raw.certification_allows_live),
    diagnostics:
      diagnostics.length > 0
        ? diagnostics
        : hasLiveRecords
          ? ["live_records_available"]
          : credentialState === "missing"
            ? ["credential_missing"]
            : ["no_records_in_runtime_db"],
    export_restrictions: asStringArray(raw.export_restrictions),
    scheduler_enabled: Boolean(raw.scheduler_enabled),
    circuit_state: typeof raw.circuit_state === "string" ? raw.circuit_state : null,
    next_run_at_utc: typeof raw.next_run_at_utc === "string" ? raw.next_run_at_utc : null,
    consecutive_failures: Number(raw.consecutive_failures ?? 0),
    freshness_state: typeof raw.freshness_state === "string" ? raw.freshness_state : null,
    source_age_seconds: typeof raw.source_age_seconds === "number" ? raw.source_age_seconds : null,
    certification_state: typeof raw.certification_state === "string" ? raw.certification_state : null,
    entitlement_state: typeof raw.entitlement_state === "string" ? raw.entitlement_state : null,
    adapter_version: typeof raw.adapter_version === "string" ? raw.adapter_version : null,
    // Carried through as the server sent them (they were dropped before, so the detail panel
    // never showed the freshness contract).
    ...(Array.isArray(raw.freshness_contract) ? { freshness_contract: raw.freshness_contract } : {}),
    ...(Array.isArray(raw.unresolved_identifiers) ? { unresolved_identifiers: raw.unresolved_identifiers } : {}),
    ...(raw.model_service !== undefined ? { model_service: raw.model_service } : {}),
    ...(raw.approval && typeof raw.approval === "object" ? { approval: raw.approval } : {}),
  };
}

export function normalizeSourcesResponse(
  response: ApiResponse<SourceSystemWire[]>,
): ApiResponse<SourceSystemDTO[]> {
  return {
    ...response,
    data: response.data.map(normalizeSourceSystem),
  };
}
