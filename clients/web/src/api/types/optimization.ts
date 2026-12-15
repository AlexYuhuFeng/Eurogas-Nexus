/** Optimization, storage dispatch, scenario analysis, snapshots, and AI Q&A DTOs. */

import type { ProjectionSliceDTO, RiskMethodNoteDTO } from "./core";
import type { ResolvedPriceDTO, ScreenOrderObservationDTO } from "./market";
import type { StorageFacilityInputDTO } from "./network";
import type { GasDayCostDTO, GasDayLineDTO, GasDayQuantityDTO, OpportunityObjectDTO, OpportunityRowDTO, PortfolioSaleOptionDTO, ReportAudience, StorageDecisionDTO, UpstreamContractDTO } from "./portfolio";
import type { PortfolioResourceDTO, SourceSystemDTO } from "./sources";

/**
 * Architecture V2 portfolio projection: the coherent portfolio read model. The
 * `summary` slice carries a payload rather than rows, because the summary is an
 * aggregate and not a row set.
 */
export interface PortfolioSnapshotProjectionDTO {
  projection: string;
  projection_version: string;
  as_of_utc: string;
  time_basis: Record<string, unknown>;
  active_context: Record<string, unknown>;
  slices: {
    summary: ProjectionSliceDTO<never>;
    screen_orders: ProjectionSliceDTO<ScreenOrderObservationDTO>;
    pnl_snapshots: ProjectionSliceDTO<PortfolioPnlSnapshotDTO>;
    contracts: ProjectionSliceDTO<UpstreamContractDTO>;
    resources: ProjectionSliceDTO<Record<string, unknown>>;
    data_sources: ProjectionSliceDTO<SourceSystemDTO>;
  };
  warnings: string[];
  research_only: boolean;
  human_review_required: boolean;
}

export interface PortfolioSnapshotQuery {
  gasDay?: string;
  portfolioId?: string;
  product?: string;
  hub?: string;
  orderLimit?: number;
  snapshotLimit?: number;
  contractLimit?: number;
}

export interface PortfolioPnlSnapshotDTO {
  pnl_snapshot_id: string; portfolio_id: string; resource_id?: string | null;
  strategy_id?: string | null; valuation_time_utc: string;
  realized_pnl_gbp: number; unrealized_pnl_gbp: number; indicative_pnl_gbp: number;
  cash_value_gbp: number; market_value_gbp: number; quantity_mwh: number;
  valuation_basis: string; source_system: string; source_reference: string;
  warnings: string[]; research_only: boolean; human_review_required: boolean;
  /** What the figure is and leaves out (NUM-05). */
  method?: RiskMethodNoteDTO;
}

/** One fact an answer-bar question rests on: the line, its topic, source and as-of. */
export interface AskLineDTO {
  topic: string;
  text: string;
  source: string;
  as_of: string | null;
  simulated: boolean;
}

/** ``POST /api/analysis/ask``: the checked answer (or none) and the facts it rests on. */
export interface AskAnswerDTO {
  question: string;
  topics: string[];
  answer: string | null;
  /** "model": the checked model text is shown; "facts": only the fact lines. */
  basis: "model" | "facts";
  /** used; off (no model for this caller or deployment); refused (failed the checks); failed; skipped (no line could be sent to the model, so none was asked). */
  ai: "used" | "off" | "refused" | "failed" | "skipped";
  lines: AskLineDTO[];
  sources: string[];
  simulated: boolean;
  as_of: string;
  warnings: string[];
  /** A cargo or "what do I do today" question: the rule-based answer built on the server from
   * the fact lines; shown when the AI text is off, refused or missing. */
  headline?: string | null;
}

export interface StorageTrajectoryDTO {
  code: string; as_of_gas_day: string; fill_pct: number; inventory_twh: number;
  working_capacity_twh: number; target_pct: number; deviation_pp: number;
  effective_target_pct: number; target_inventory_twh: number; gap_twh: number;
  window_open: string; deadline: string; days_to_window_open: number; days_to_deadline: number;
  required_net_injection_to_window_twh_d: number | null;
  required_net_injection_to_deadline_twh_d: number | null;
  recent_net_injection_twh_d: number | null; pace_days_used: number;
  projected_fill_at_deadline_pct: number | null;
  status: "target_met" | "on_track" | "behind" | "unreachable" | "withdrawal_season";
  limitations: string[];
}

/** "Why?" for one object (``POST /api/analysis/explain``). */
export type ExplainSubject = "alert" | "outage" | "credit" | "mandate" | "pnl";

export interface ReportAvailabilityDTO {
  can_generate: boolean;
  reason: string | null;
  sections: Record<string, { state: "ok" | "not_held" | "unavailable"; reason: string | null; action?: string | null }>;
  audiences: Record<ReportAudience, { allowed: boolean; reason: string | null }>;
  period: { max_days: number; latest_end: string };
  ai: { available: boolean; reason: string | null };
  languages: ("en" | "zh-CN")[];
}

/** A morning brief or end-of-day draft (``POST /api/analysis/brief``). */
export interface DeskBriefDTO {
  kind: "morning" | "eod";
  title: string;
  lead: string | null;
  lead_basis: "model" | "none";
  sections: { key: string; heading: string; lines: string[]; sources: string[] }[];
  /** The price behind each hub line of the prices section (P-08). */
  resolved_prices?: ResolvedPriceDTO[];
  text: string;
  simulated: boolean;
  warnings: string[];
  as_of: string;
}

/** `GET /api/opportunities/{id}`: the row, its frozen object, snapshot, versions and case. */
export interface OpportunityDetailDTO extends OpportunityRowDTO {
  object: OpportunityObjectDTO | null;
  snapshot: Record<string, unknown> | null;
  versions: { version: number; state: string; snapshot_id: string; recorded_at_utc: string }[];
  case: { case_id: string; converted_by: string; converted_at_utc: string } | null;
  ended_reason: string | null;
  next_steps: ("open_as_case" | "watch" | "dismiss")[];
}

export interface PortfolioOptimizationRequestDTO {
  portfolio_id: string; resources: PortfolioResourceDTO[]; sale_options: PortfolioSaleOptionDTO[];
  annual_financing_rate_pct?: number; objective?: string; research_only?: boolean;
}

export interface PortfolioOptimizationResultDTO {
  portfolio_id: string; status: string; algorithm: string; optimality: string;
  total_allocated_mwh_per_day: number;
  total_unallocated_mwh_per_day: number; total_net_pnl_gbp_per_day: number;
  allocations: Array<{
    resource_id: string; option_id: string; allocated_quantity_mwh_per_day: number;
    gross_sale_price_gbp_mwh: number; total_cost_gbp_mwh: number;
    early_cash_value_gbp_mwh: number; net_margin_gbp_mwh: number;
    // The financing rate that slice used (its contract's own, else the scenario default) (#14).
    financing_rate_pct?: number | null; financing_rate_source?: "contract" | "contract_tranches" | "scenario_default" | null;
    financing_day_count?: "ACT/365F" | "ACT/360" | null;
    /** Per funding segment when the contract is funded by several lenders (#14). */
    financing_tranches?: Array<{
      lender: string; principal: number; share: number; annual_rate_pct: number;
      day_count: "ACT/365F" | "ACT/360"; lag_days: number; early_cash_value_gbp_mwh: number;
    }>;
    net_pnl_gbp_per_day: number; warnings: string[];
  }>;
  missing_inputs: string[]; assumptions: string[]; warnings: string[]; source_refs: string[];
  research_only: boolean; human_review_required: boolean;
}

/**
 * One `/analysis/query` or `/reports/portfolio` request.
 *
 * No selection or filter field is declared here. The analysis pipeline reads no term,
 * asset, contract, section or portfolio selection, and the platform refuses a
 * non-empty one (`422 analysis_selection_not_supported`) rather than returning a run over
 * the whole entitled snapshot as if it had been narrowed. Evidence references belong in
 * `question`, which is the prompt the platform records and the provider receives.
 */
export interface AnalysisRequestDTO {
  question: string; task?: string; provider_id?: string; model?: string;
  invoke_provider?: boolean; duration_start_utc?: string | null;
  duration_end_utc?: string | null; language?: string;
  analysis_snapshot_id?: string | null;
}

export interface AnalysisResultDTO {
  analysis_id: string; task: string; provider_id: string; provider_status: string;
  answer_en: string; answer_zh_cn: string; citations: string[];
  sections: Array<{ section_id: string; title: string; content: string; citations: string[]; warnings: string[] }>;
  missing_inputs: string[]; warnings: string[]; snapshot_id: string;
  /**
   * The Analysis Snapshot the run cited (Architecture V2 Wave 4). Absent from the payload
   * when the caller cited nothing, which is why it is optional rather than nullable: a run
   * that cites no reference does not carry a null one.
   */
  analysis_snapshot_id?: string;
  created_at_utc: string; research_only: boolean; human_review_required: boolean;
}

/** `GET /api/settings/ai`: what an administrator set for AI and what is in force. */
/** One row of `GET /api/settings/ai/usage`: AI calls of one use on one provider and day. */
export interface AiUsageRowDTO {
  day: string;
  feature: string;
  provider: string;
  calls: number;
  outcomes: Record<string, number>;
  cache_hits: number;
  fallbacks: number;
  input_tokens: number;
  output_tokens: number;
  /** Summed on the server per currency, as decimal strings; no client arithmetic. */
  cost: Record<string, string>;
  unpriced_calls: number;
  latency_ms_avg: number | null;
  latency_ms_max: number;
  /** Seconds of audio sent (dictation), summed on the server; "0.0" for text-only rows. */
  audio_seconds?: string;
}

/** `GET /api/settings/ai/usage` (administrators). */
export interface AiUsageDTO {
  days: number;
  since: string;
  rows: AiUsageRowDTO[];
  total: Omit<AiUsageRowDTO, "day" | "feature" | "provider">;
}

export interface AiSettingsDTO {
  enabled: boolean;
  available: boolean;
  reason: string;
  provider: { name: string; model: string; self_hosted: boolean } | null;
  timeouts_seconds: { interactive: number; draft: number; speech?: number };
  sharing: Record<string, boolean>;
  uses: { use: string; title: string; timing: string; on: boolean; default_on?: boolean }[];
  /** Dictation: whether a speech model is configured and why it would not run now. */
  dictation?: { available: boolean; reason: string; provider: string | null } | null;
  sharing_categories: { category: string; description: string; allowed: boolean }[];
}

export interface DailyBalanceDayDTO {
  gas_day: string;
  supply: number;
  exchange_bought: number;
  exchange_sold: number;
  bilateral_bought: number;
  bilateral_sold: number;
  /** Supply plus purchases minus sales: positive is gas still to sell, negative to buy. */
  residual_mwh: number;
  state: "long" | "short" | "balanced";
  cash_out_cost: number | null;
  /** The physical lines (contracts, LNG, storage, imports, offtake, exports), MWh. */
  physical_in_mwh?: number;
  physical_out_mwh?: number;
  net?: GasDayQuantityDTO;
  band?: { pct: number | null; mwh: number; basis: "assumption" | "default" | "entered"; set: string | null };
  /** The cost and the rate it used, with its source: the approved set and version, or entered by hand. */
  cash_out?: Omit<GasDayCostDTO, "basis"> & { basis: GasDayCostDTO["basis"] | "entered" };
  /** The same lines as Today's "My gas day" for this hub and day. */
  lines?: GasDayLineDTO[];
  simulated?: boolean;
}

export interface DailyBalanceDTO {
  hub: string;
  currency: string;
  /** Measured delivery over the last 30 gas days, for reference: not applied to supply. */
  delivery_ratio: number;
  delivery_ratio_applied?: boolean;
  /** "gas_day": built from the same lines as Today's "My gas day". */
  definition?: string;
  as_of_utc?: string;
  contracts: string[];
  days: DailyBalanceDayDTO[];
}

/**
 * The desk's optimisation assessments (register C14/D8).
 *
 * `POST /api/optimization/nomination-window` and `POST /api/optimization/storage-dispatch` are
 * deterministic *assessment* engines: they evaluate instructions and return accepted or adjusted
 * quantities, and they never submit a nomination, a booking or a trade. Every answer is enveloped
 * with `meta.run_id` - the persisted input/output snapshot `GET /api/optimization/runs/{run_id}`
 * re-reads - or with `run_id: null` when the deployment has no runtime database, which the surface
 * states rather than hiding.
 */
export type OptimizationDecisionContextDTO = "SANDBOX_SCENARIO" | "RUNTIME_DECISION";

export interface StoragePeriodInputDTO {
  period_id: string;
  market_price_gbp_mwh: number;
}

export interface StorageDispatchRequestDTO {
  facility?: StorageFacilityInputDTO | null;
  periods: StoragePeriodInputDTO[];
  inventory_step_mwh?: number;
  facility_id?: string | null;
  gas_day?: string | null;
  max_periods?: number;
  decision_context: OptimizationDecisionContextDTO;
}

export interface StorageDispatchResultDTO {
  status: string;
  /** Null unless the run is optimal: an unsolved run has no objective (never a placeholder 0). */
  objective_value_gbp: number | null;
  decisions: StorageDecisionDTO[];
  /** Null unless the run is optimal. */
  terminal_inventory_mwh: number | null;
  warnings: string[];
  human_review_required: boolean;
}

/**
 * One persisted optimisation run - what was decided, from which inputs.
 *
 * `source_refs` and `warnings` are the run's own, `created_at_utc` is its as-of, and the two
 * snapshots are the evidence: the request the engine received and the result it produced.
 */
export interface OptimizationRunDTO {
  run_id: string;
  optimization_type: string;
  decision_context: string;
  status: string;
  input_snapshot: Record<string, unknown>;
  output_snapshot: Record<string, unknown>;
  source_refs: string[];
  warnings: string[];
  created_at_utc: string;
  research_only: boolean;
  human_review_required: boolean;
}

/**
 * One Analysis Snapshot descriptor (Architecture V2 Wave 4).
 *
 * Only the fields a caller needs to identify a reference are declared: the id it cites, when
 * the snapshot was taken and against which gas day, and who recorded it. The version blocks
 * the descriptor also carries are lineage detail for the platform, not for a picker.
 */
export interface AnalysisSnapshotDTO {
  snapshot_id: string;
  as_of_utc: string;
  gas_day: string;
  gas_day_calendar?: string;
  time_basis?: string;
  created_at_utc?: string;
  created_by?: string;
}
