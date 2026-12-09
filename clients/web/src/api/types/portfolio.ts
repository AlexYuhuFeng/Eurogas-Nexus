/** Portfolio, books, positions, contracts, gas-day reconciliation, desk-today, opportunities, and review DTOs. */

import type { ServerNote } from "@/app/warningLabel";
import type { DecisionCaseEvidenceDTO, DecisionPackAuditDTO, DecisionPackEvidenceDTO, FigureProvenanceDTO, FigureStateDTO, ProjectionSliceDTO, ReviewEvidenceEntryDTO, RiskMethodNoteDTO } from "./core";
import type { BookDisruptionDTO, CargoRole, TodayFundamentalsRowDTO } from "./lng";
import type { BookPriceDTO, ForwardCurvePointDTO, ResolvedPriceDTO, TodayMarketDTO, TodayPriceDTO } from "./market";
import type { MapLocationDTO, TariffVersionDTO } from "./network";
import type { ExplainSubject, OptimizationDecisionContextDTO, ReportAvailabilityDTO } from "./optimization";
import type { PaymentScheduleItemDTO } from "./sources";

export interface SourceFreshnessContractDTO {
  source_id: string;
  dataset: string;
  expected: {
    integration: string; schedule_type: string; interval_minutes: number | null;
    daily_at: string | null; timezone: string; calendar: string;
    normal_max_age_minutes: number; stale_after_minutes: number; publication: string;
    period_late_hours: number | null; period_stale_hours: number | null;
  };
  last_received_at_utc: string | null;
  last_period_at_utc: string | null;
  next_expected_at_utc: string | null;
  next_expected_basis: string;
  /** The scheduler's next run has passed without a run (the scheduler is not running). */
  next_expected_overdue?: boolean;
  state: "current" | "late" | "stale" | "never" | "manual";
  /** Why the gate holds this dataset back (`source_not_approved` ...), and where to act. */
  blocked_reason?: string | null;
  blocked_action?: string | null;
}

/**
 * Architecture V2 review projection: the decisions of the current review target, the
 * evidence each of them was decided on, and the monitoring posture - one as-of, one
 * time basis, per-slice freshness.
 */
export interface ReviewContextProjectionDTO {
  projection: string;
  projection_version: string;
  as_of_utc: string;
  time_basis: Record<string, unknown>;
  active_context: Record<string, unknown>;
  review_target: { entity_type?: string | null; entity_id?: string | null };
  slices: {
    decisions: ProjectionSliceDTO<ReviewDecisionDTO>;
    evidence: ProjectionSliceDTO<ReviewEvidenceEntryDTO>;
    monitoring: ProjectionSliceDTO<never>;
  };
  warnings: string[];
  research_only: boolean;
  human_review_required: boolean;
}

export interface ReviewContextQuery {
  entityType?: string;
  entityId?: string;
  gasDay?: string;
  product?: string;
  hub?: string;
  decisionLimit?: number;
  evidenceLimit?: number;
}

export interface ReviewDecisionDTO {
  decision_id: string; entity_type: string; entity_id: string;
  actor: string; decision: string; note: string | null; created_at_utc: string;
}

export interface ReviewDecisionInputDTO {
  entity_type:
    | "intraday_opportunity"
    | "generated_report"
    | "agent_review_pack";
  entity_id: string;
  /**
   * Deprecated: the platform records the authenticated identity as the actor (W0-03 C13) and
   * never uses this field. It is accepted only for compatibility, and a value that disagrees
   * with the identity comes back as an `ACTOR_CLAIM_IGNORED` envelope warning.
   */
  actor?: string;
  decision: "accepted" | "rejected" | "needs_attention";
  note?: string | null;
}

export interface DecisionCaseAssumptionDTO {
  key: string; value: string; source: string; note: string;
}

export interface DecisionCaseAlternativeDTO {
  alternative_id: string; label: string; description: string;
  economics_ref: string; warnings: string[];
}

export interface DecisionCaseRecordDTO {
  outcome: "accepted" | "rejected" | "needs_attention";
  actor: string; note: string; evidence_refs: string[]; recorded_at_utc: string;
}

/** The case context as the pack composed it (`pack.context`). */
export interface DecisionPackContextDTO {
  gas_day: string | null; delivery_product: string | null; hub_id: string | null;
  portfolio_ref: string | null; snapshot_id: string | null;
  reproducible: boolean | null; created_by: string | null; created_at_utc: string | null;
}

/**
 * The decision pack beside a case's own fields (`GET /api/decision-cases/{case_id}`).
 *
 * One governance artefact a reviewer can sign: the context, the evidence with each snapshot's
 * resolvability measured, assumptions, alternatives, AI findings, warnings, the human decision with
 * its actor, the acts recorded against the case, and a canonical content hash over all of it. The
 * platform holds no signature, so `signable` states whether the case has the two things that make it
 * decidable at all (evidence and a recorded decision) and `signature_note` says so where a reader
 * looks for one.
 */
export interface DecisionPackDTO {
  /** The pack shape this payload was composed under, e.g. `decision-pack-1`. */
  pack_version: string;
  case_id: string; objective: string; status: string;
  context: DecisionPackContextDTO;
  evidence: DecisionPackEvidenceDTO[];
  assumptions: DecisionCaseAssumptionDTO[];
  alternatives: DecisionCaseAlternativeDTO[];
  ai_findings: string[]; warnings: string[];
  /** The human decision - the newest of `history` - or null while none has been recorded. */
  decision: DecisionCaseRecordDTO | null;
  /** Every record the case carries, oldest first: the same array as `DecisionCaseDTO.records`. */
  history: DecisionCaseRecordDTO[];
  audit: DecisionPackAuditDTO;
  /** False while there is no recorded decision or no evidence; the signature itself is a human act. */
  signable: boolean;
  /**
   * Blocker codes in two vocabularies: the pack's own `DECISION_PACK_*` codes and the case's own
   * codes. A surface renders every one of them rather than only the ones it recognises.
   */
  blockers: string[];
  signature_note: string;
  content_hash: string;
  content_hash_basis: string;
}

/** Full decision-case payload (`GET /api/decision-cases/{case_id}`). */
export interface DecisionCaseDTO {
  case_id: string; objective: string; status: string;
  created_by: string; created_at_utc: string;
  gas_day: string; delivery_product: string; hub_id: string;
  portfolio_ref: string; snapshot_id: string; reproducible: boolean;
  /** Decision deadline (#58), UTC; null when none was set. */
  decision_due_at_utc?: string | null; deadline_state?: string;
  assumptions: DecisionCaseAssumptionDTO[];
  alternatives: DecisionCaseAlternativeDTO[];
  evidence: DecisionCaseEvidenceDTO[];
  ai_findings: string[]; warnings: string[];
  records: DecisionCaseRecordDTO[];
  /** Whether the case may accept a decision yet, with the blockers when it may not. */
  decidable: boolean; blockers: string[];
  /**
   * The case's decision pack, composed for the reviewer who signs it.
   *
   * Optional on purpose: a deployment whose single-case read predates the pack answers without this
   * field, and a surface says the pack is not in the read rather than rendering an empty one.
   */
  pack?: DecisionPackDTO;
}

/** Compact list row (`GET /api/decision-cases`). */
export interface DecisionCaseSummaryDTO {
  case_id: string; objective: string; status: string;
  gas_day: string; delivery_product: string; hub_id: string;
  /** Who opened the case and when (absent from servers before the situational strip). */
  created_by?: string; created_at_utc?: string;
  evidence_count: number; alternative_count: number; assumption_count: number;
  record_count: number; reproducible: boolean;
  decision_due_at_utc?: string | null; deadline_state?: string;
  last_record: { outcome: string; actor: string; recorded_at_utc: string } | null;
}

export interface DecisionCaseCreateInputDTO {
  objective: string;
  gas_day?: string; delivery_product?: string; hub_id?: string;
  portfolio_ref?: string; snapshot_id?: string;
  /** ISO-8601 with an explicit offset; the API refuses a naive time. */
  decision_due_at_utc?: string | null;
}

export interface DecisionCaseDecisionInputDTO {
  outcome: "accepted" | "rejected" | "needs_attention";
  note?: string;
}

export interface IntradayOpportunityDTO {
  opportunity_id: string; scan_id: string; opportunity_type: string; status: string;
  buy_quote_id: string; sell_quote_id: string; route_id: string; route_name: string;
  buy_venue: string; sell_venue: string; buy_hub: string; sell_hub: string;
  product: string; delivery_start_utc: string; delivery_end_utc: string;
  comparison_currency: string; comparison_unit: string;
  buy_ask: number; sell_bid: number; gross_spread: number;
  route_cost?: number | null; trading_cost: number; risk_buffer: number;
  net_margin?: number | null; max_quantity_mwh?: number | null;
  indicative_net_value?: number | null; quote_age_seconds: number;
  confidence_score: number; cost_components: Array<Record<string, unknown>>;
  source_refs: string[]; assumptions: string[]; missing_inputs: string[]; warnings: string[];
  detected_at_utc: string; valid_until_utc: string; simulated: boolean;
  human_review_required: boolean;
}

export interface PortfolioLiveSummaryDTO {
  portfolio_id: string; latest_valuation_time_utc?: string | null;
  total_realized_pnl_gbp: number | null; total_unrealized_pnl_gbp: number | null;
  total_indicative_pnl_gbp: number | null; total_cash_value_gbp: number | null;
  open_order_count: number; filled_order_count: number; warnings: string[];
  research_only: boolean; human_review_required: boolean;
  method?: RiskMethodNoteDTO;
}

/** Market reports (``/api/reports/...``): the catalogue, a plan, a stored report. */
export type ReportKind = "daily" | "weekly" | "monthly" | "situation" | "ask";

export type ReportAudience = "internal" | "shareable";

export interface ReportSectionTypeDTO {
  key: string;
  title: string;
  group: string;
  data_source: string;
  charts: string[];
  internal_only: boolean;
  params: string[];
  description: string;
}

export interface ReportCatalogueDTO {
  template_version: string;
  kinds: ReportKind[];
  daily_variants: ("morning" | "eod")[];
  audiences: ReportAudience[];
  groups: string[];
  sections: ReportSectionTypeDTO[];
  default_sections: Record<ReportKind, string[]>;
  pdf: string;
  /** Known hub codes (what a typed hub must resolve to). */
  hubs?: string[];
  /** What this user's form may offer, read before Generate (null: the store could not be read). */
  availability?: ReportAvailabilityDTO | null;
}

export interface ReportPlanDTO {
  kind: ReportKind;
  audience: ReportAudience;
  variant: "morning" | "eod" | null;
  sections: string[];
  hubs: string[];
  countries: string[];
  period_start: string | null;
  period_end: string | null;
  alert_id: string | null;
  outage_id: string | null;
  question: string | null;
  notes: string[];
}

export interface ReportPlanProposalDTO {
  question: string;
  answerable: boolean;
  message: string | null;
  missing: string[];
  basis: "model" | "rules";
  model_refusal: string | null;
  plan: ReportPlanDTO | null;
  notes: string[];
}

export interface ReportRequestDTO {
  kind: ReportKind;
  variant?: "morning" | "eod";
  audience: ReportAudience;
  sections?: string[];
  hubs?: string[];
  countries?: string[];
  period_start?: string;
  period_end?: string;
  alert_id?: string;
  outage_id?: string;
  question?: string;
  /** Print the data annex; omitted: the kind's default (weekly and monthly). */
  annex?: boolean;
  /** Optional reporting currency and energy unit; prices keep their native unit. */
  currency?: "EUR" | "GBP" | "USD";
  energy_unit?: "MWh" | "th" | "MMBtu";
  language?: "en" | "zh-CN";
  use_model?: boolean;
}

export interface ReportSummaryDTO {
  report_id: string;
  kind: ReportKind;
  variant: string | null;
  title: string;
  audience: ReportAudience;
  headline: string;
  period_start: string | null;
  period_end: string | null;
  as_of: string | null;
  created_at: string | null;
  generated_by_type: string;
  simulated: boolean;
  licensed_families: string[];
  model_use: { attempted?: number; passed?: number };
  /** An asked report's question. */
  question?: string | null;
  generated_by?: string;
  edited_by?: "model" | "rule";
}

export interface ReportMetadataDTO {
  report_id: string;
  title: string;
  kind: ReportKind;
  audience: ReportAudience;
  headline: string;
  key_points: string[];
  as_of: string;
  simulated: boolean;
  sections: { key: string; title: string; status: string; commentary_basis: string; simulated: boolean; forecast: boolean }[];
  omitted: { key: string; title: string; reason: string; action: string | null }[];
  licensed: { sources?: string[] };
  model_use: { attempted?: number; passed?: number };
  snapshot_sha256: string;
  html_sha256: string;
  pdf: string;
  issue?: number;
  standfirst?: string | null;
  answer?: { text: string; fact_ids: string[]; basis: "model" | "rule" } | null;
  findings?: { fact_ids: string[]; text: string; implication: string | null; why: string; basis?: string }[];
  editorial?: { basis: "model" | "rule"; model: string | null; directive: string | null; temperature?: number | null; elements?: Record<string, { ok: boolean; detail: string }> };
}

/** One Today figure: value, native unit, as-of time, state and simulated flag. */
export interface TodayFigureDTO {
  key: string;
  label: string;
  value: number | null;
  unit: string;
  as_of: string | null;
  state: FigureStateDTO;
  simulated: boolean;
  source: string | null;
  method?: RiskMethodNoteDTO;
  [extra: string]: unknown;
}

/** An explicit empty state: why there is nothing and what would fill it. */
export interface TodayEmptyDTO {
  code: string;
  reason: string;
  action: string;
  /** The underlying cause as a code (an FX forward's own, "no_benchmark_rate") and what it names. */
  cause?: string;
  params?: Record<string, string>;
}

export interface TodayWhyDTO {
  subject: ExplainSubject;
  id: string;
}

/** Design basis 2, E.2 row 3: what needs me, ranked server-side, at most five. */
export interface TodayNeedsMeItemDTO {
  /** "cargo": a cargo change's message for one of the reader's roles (LNG-2; additive). */
  /** "reconciliation": a scheduling break near its cut-off (SCHED-1; additive). */
  kind: "opportunity" | "outage" | "limit" | "nomination" | "cargo" | "reconciliation";
  id: string;
  title: string;
  title_zh?: string | null;
  simulated: boolean;
  as_of: string | null;
  lane?: "must_act" | "could_act";
  headline?: { value: string | null; unit: string | null } | null;
  period?: string | null;
  target?: { mode: string; task: string; params?: Record<string, string> };
  hub?: string;
  touches_book?: boolean;
  size?: { value: number | null; unit: string | null };
  status?: string | null;
  utilisation_pct?: number | null;
  /** Since when an outage is out (or from when planned); none for a standing limit state. */
  since_utc?: string | null;
  why?: TodayWhyDTO | null;
  /** A nomination step due soon or overdue, or nominated beyond tolerance (gas day checklist). */
  step?: string;
  urgency?: "overdue" | "due_soon" | "open" | "none";
  deadline_utc?: string | null;
  gas_day?: string;
  /** For kind "cargo": the role the message is for and the cargo it is about. */
  role?: CargoRole;
  cargo_id?: string;
  /** For kind "reconciliation": the break, its words and the quantity at risk (SCHED-1). */
  break_kind?: ReconciliationBreakKind;
  explanation?: string;
  explanation_zh?: string;
  quantity?: ReconciliationQuantityDTO | null;
}

/** A day's quantity in the hub's desk unit (NBP th/d; continental MWh/d with its MW). */
export interface GasDayQuantityDTO {
  value: number;
  unit: "th/d" | "MWh/d";
  mwh: number;
  mw?: number;
}

export interface GasDayTargetDTO {
  mode: string;
  task: string;
  params: Record<string, string>;
}

export interface GasDayLineDTO {
  ref: string;
  direction: "in" | "out";
  kind: string;
  label: string;
  point: string | null;
  /** nominated, contract_quantity, booked, booked_today, scheduled, slot (assumed), cargo_plan. */
  basis: string;
  book_id: string;
  quantity: GasDayQuantityDTO;
  simulated: boolean;
  prompt_trade: boolean;
  target: GasDayTargetDTO;
  /** The record behind the quantity beyond the line itself: `cargo:<id>` for a cargo-plan line. */
  source_ref?: string | null;
  /** What changed the quantity: an outage at the line's source, with its source and id. */
  adjustments?: GasDayAdjustmentDTO[];
}

export interface GasDayAdjustmentDTO {
  kind: "outage";
  source: string;
  id: string;
  version: number | null;
  source_reference: string | null;
  asset: string;
  share_out_pct: number;
  day_share_pct: number;
  /** Taken off the line for the day (0 when the nomination was already under the cap). */
  quantity: GasDayQuantityDTO;
  simulated: boolean;
  target: GasDayTargetDTO;
}

export interface GasDayCutoffDTO {
  key: "nomination" | "last_renomination" | "gas_day_end" | "window";
  name: string | null;
  at_utc: string;
  /** held: a declared window; assumption: the network-code default; calendar: the gas day. */
  basis: "held" | "assumption" | "calendar";
  source: string;
  passed: boolean;
}

export interface GasDayCostDTO {
  value: number | null;
  currency: string;
  basis: "balanced" | "assumption" | "missing" | "published";
  reason?: string;
  rate?: number;
  rate_unit?: string;
  side?: "long_discount" | "short_premium";
  assumption_set?: string;
  assumption_version?: number;
  /** basis "published": the TSO's own cash-out of the newest published gas day. */
  published_gas_day?: string;
  published_source?: string;
  published_publisher?: string | null;
  published_reference?: number;
  published_price?: number;
  published_status?: "final" | "preliminary";
}

export interface GasDayHubDTO {
  hub: string;
  state: "long" | "short" | "balanced";
  /** Within this band around zero the net is rounding, not a position (assumption or default). */
  band?: { pct: number; mwh: number; basis: "assumption" | "default"; set: string | null };
  in: GasDayQuantityDTO;
  out: GasDayQuantityDTO;
  net: GasDayQuantityDTO;
  lines: GasDayLineDTO[];
  done_today: { trades: number; bought: GasDayQuantityDTO; sold: GasDayQuantityDTO; target: GasDayTargetDTO };
  delegated: { ref: string; label: string; direction: "in" | "out"; quantity: GasDayQuantityDTO; trader: string; trader_name: string; delegation_id: string | null; book: string }[];
  cutoffs: GasDayCutoffDTO[];
  cost_of_nothing: GasDayCostDTO;
  books: string[];
  simulated: boolean;
}

/** Today row 6, "My gas day" (`application/gas_day.py`): appended, so rows keep their positions. */
export interface TodayGasDayRowDTO {
  key: "gas_day";
  title: string;
  scope: { kind: "mandate" | "all_books" | "books"; mandates: { id: string; name: string; hubs: string[] }[]; books: string[] | null } | null;
  days: { gas_day: string; which: "today" | "tomorrow"; hours: number; hubs: GasDayHubDTO[] }[];
  simulated: boolean;
  populated: boolean;
  empty: TodayEmptyDTO | null;
}

export interface GasDayStepStatusDTO {
  status: string;
  /** import: the scheduling system; manual: entered by hand; delivery_record, slot, contract, none. */
  origin: string;
  by: string | null;
  at_utc: string | null;
  note: string | null;
}

export interface GasDayChecklistItemDTO {
  ref: string;
  hub: string;
  book_id: string | null;
  step: "nomination" | "renomination" | "lng_unloading" | "lng_send_out" | "lng_inventory" | "lng_cargo_window";
  kind: string;
  label: string;
  point: string | null;
  agent: string | null;
  expected: GasDayQuantityDTO | { value: number; unit: string; mwh: number } | null;
  nominated: GasDayQuantityDTO | null;
  mismatch: { quantity: GasDayQuantityDTO; pct: number; tolerance_pct: number; over_tolerance: boolean } | null;
  status: GasDayStepStatusDTO;
  deadline: GasDayCutoffDTO | { key: string; name: string | null; at_utc: string; basis: string; source: string; passed: boolean } | null;
  window?: { start_utc?: string; end_utc?: string; start?: string; end?: string };
  urgency: "overdue" | "due_soon" | "open" | "none";
  simulated: boolean;
  target: GasDayTargetDTO;
}

/** Today row 7, the gas day checklist (`application/gas_day_checklist.py`): status tracking only. */
export interface TodayChecklistRowDTO {
  key: "checklist";
  title: string;
  scope: TodayGasDayRowDTO["scope"];
  days: { gas_day: string; which: "today" | "tomorrow"; items: GasDayChecklistItemDTO[] }[];
  statuses?: string[];
  populated: boolean;
  empty: TodayEmptyDTO | null;
}

/** A line's recorded status on a tracked gas day (today or tomorrow), from the gas day checklist. */
export interface OperationsStatusDTO {
  step: GasDayChecklistItemDTO["step"];
  /** to_send, sent, confirmed, renominated, mismatch_queried, done. */
  status: string;
  /** import: the scheduling import; manual: recorded by hand; delivery_record, none. */
  origin: string;
  by: string | null;
  at_utc: string | null;
  note: string | null;
  deadline: GasDayChecklistItemDTO["deadline"];
  urgency: GasDayChecklistItemDTO["urgency"] | null;
  mismatch: GasDayChecklistItemDTO["mismatch"];
  nominated: GasDayQuantityDTO | null;
  /** The one quantity the desk expects (after outages and re-nominations), with its basis. */
  expected: (GasDayQuantityDTO & { basis?: string }) | GasDayChecklistItemDTO["expected"];
  /** What the desk recorded as instructed to the agent (sent or re-nominated by hand). */
  instructed?: GasDayQuantityDTO | null;
  /** The whole line where a delegation gives this reader part of it: what the agent nominates
   *  and the mismatch is read against (review round 3, R2). */
  expected_whole?: GasDayQuantityDTO | null;
}

export interface OperationsCellDTO {
  gas_day: string;
  /** The line's record on that day (a schedule line's id changes per day). */
  ref: string;
  /** Signed into the hub (+) and out (−), in the hub's desk unit. */
  quantity: GasDayQuantityDTO;
  basis: string;
  simulated: boolean;
  status: OperationsStatusDTO | null;
  adjustments: { kind: string; source: string; id: string; asset: string; share_out_pct: number; quantity?: GasDayQuantityDTO }[];
  /** basis "contract_quantity_less_outage": the contract quantity before the outage took its
   *  part, signed as the line (review round 3, R2). */
  contract_quantity?: GasDayQuantityDTO | null;
}

export interface OperationsRowDTO {
  key: string;
  ref: string;
  /** entry (beach and pipeline supply), send_out (a terminal), storage, other, trades. */
  group: "entry" | "send_out" | "storage" | "other" | "trades";
  kind: string;
  direction: "in" | "out";
  label: string;
  point: string | null;
  book_id: string | null;
  book: string | null;
  cargo_id: string | null;
  simulated: boolean;
  /** Whose gas: the desk's, or a cargo owner's sent out through a slot the desk runs as agent
   *  (shown apart, never in the balance or on the sheet). Absent from older servers: desk. */
  whose?: "desk" | "owner";
  owner?: string | null;
  /** A trade row's venue (exchange, bilateral), whether it sums today's prompt trades, and how
   *  many trades it holds. */
  venue?: string | null;
  prompt_trade?: boolean;
  trades?: number | null;
  /** A summed trade row: the counterparties (bilateral) or venues behind it (round 3, R9). */
  counterparties?: string[];
  /** Keyed by gas day; a day the flow does not run is absent. */
  days: Record<string, OperationsCellDTO>;
}

/** Capacity the firm holds, paired by the server with the flows through its facility (by the
 *  facility's identifier, hub and book). */
export interface OperationsCapacityDTO {
  booking_id: string;
  facility_kind: string;
  facility_id: string;
  facility_name: string;
  direction: string | null;
  book_id: string | null;
  first_gas_day: string;
  last_gas_day: string;
  /** As booked, in the booking's own unit. */
  held: { value: number; unit: string; basis: string };
  held_mwh: number | null;
  days: string[];
  /** The rows (keys) the booking carries; empty on an unpaired booking. */
  rows?: string[];
  /** Per gas day, in the hub's desk unit. */
  per_day?: Record<string, { needed: GasDayQuantityDTO; held: GasDayQuantityDTO | null; short: GasDayQuantityDTO | null }>;
}

export interface OperationsHubDayDTO {
  gas_day: string;
  state: "long" | "short" | "balanced";
  band: GasDayHubDTO["band"];
  in: GasDayQuantityDTO;
  out: GasDayQuantityDTO;
  net: GasDayQuantityDTO;
  cost_of_nothing: GasDayCostDTO;
  cutoffs: GasDayCutoffDTO[];
  delegated: GasDayHubDTO["delegated"];
  simulated: boolean;
  lines: number;
}

export interface OperationsHubDTO {
  hub: string;
  unit: "th/d" | "MWh/d";
  currency: string;
  rows: OperationsRowDTO[];
  days: OperationsHubDayDTO[];
  /** Capacity paired with the hub's flows (absent from older servers). */
  capacity?: OperationsCapacityDTO[];
}

/** `GET /desk/operations/timeline`: every flow per hub and gas day; read only, nothing is sent. */
export interface OperationsTimelineDTO {
  as_of_utc: string;
  scope: TodayGasDayRowDTO["scope"];
  days: { gas_day: string; which: "today" | "tomorrow" | "ahead"; hours: number; tracked: boolean }[];
  hubs: OperationsHubDTO[];
  /** Capacity held on the days read that no flow links to (absent from older servers). */
  unpaired_capacity?: OperationsCapacityDTO[];
  /** Terminal steps and cargo windows that are not a quantity on the instruction sheet. */
  steps: (GasDayChecklistItemDTO & { gas_day: string })[];
  statuses: string[];
  populated: boolean;
  simulated: boolean;
  empty: TodayEmptyDTO | null;
  execution: string;
}

/** SCHED-1: a quantity in the hub's desk unit, with its MWh and kWh/h. */
export interface ReconciliationQuantityDTO {
  value: number;
  unit: "th/d" | "MWh/d";
  mwh: number;
  kwh_h: number;
}

export type ReconciliationBreakKind =
  | "not_nominated"
  | "nomination_without_trade"
  | "quantity_mismatch"
  | "counterparty_mismatch"
  | "shipper_code_mismatch"
  | "wrong_direction"
  | "lesser_rule_cut"
  | "late"
  | "unit_mismatch"
  | "gas_day_misaligned"
  | "not_confirmed";

/** How close the break's cut-off is: due within 3 h, open, no renomination left, day over. */
export type ReconciliationUrgency = "due_soon" | "open" | "passed" | "closed";

export interface ReconciliationCutoffDTO {
  key: string;
  name: string | null;
  at_utc: string;
  basis: string;
  source: string;
  passed?: boolean;
}

export interface ReconciliationBreakDTO {
  id: string;
  gas_day: string;
  kind: ReconciliationBreakKind;
  hub: string;
  point: string | null;
  counterparty: string;
  mwh_at_risk: number;
  /** Signed MWh the firm ends long (+) or short (−) unless fixed; none for an open confirmation. */
  gap_mwh: number | null;
  explanation: string;
  explanation_zh: string;
  next_step: string;
  next_step_zh: string;
  trade_ids: string[];
  line_refs: string[];
  figures: Record<string, unknown>;
  quantity: ReconciliationQuantityDTO | null;
  urgency: ReconciliationUrgency;
  severity: "info" | "warning" | "critical";
  cutoff: ReconciliationCutoffDTO | null;
  minutes_left: number | null;
  cash_out: {
    basis: "indicative" | "missing" | "not_an_imbalance";
    value?: number;
    currency?: string;
    rate?: number;
    rate_unit?: string;
    note?: string;
    reason?: string;
  };
  book_ids: string[];
  simulated: boolean;
}

export interface ReconciliationGroupDTO {
  hub: string;
  point: string | null;
  counterparty: string;
  shipper_codes: string[];
  traded: ReconciliationQuantityDTO | null;
  confirmed: ReconciliationQuantityDTO | null;
  nominated: ReconciliationQuantityDTO | null;
  tso: ReconciliationQuantityDTO | null;
  held: { confirmation: boolean; nomination: boolean; tso: boolean };
  state: "break" | "matched";
  urgency: ReconciliationUrgency;
  cutoff: ReconciliationCutoffDTO | null;
  minutes_left: number | null;
  mwh_at_risk: number;
  break_ids: string[];
  book_ids: string[];
  trades: Record<string, unknown>[];
  nominations: Record<string, unknown>[];
  simulated: boolean;
}

/** `GET /desk/gas-day/{gas_day}/reconciliation` (SCHED-1): read only, nothing is sent. */
export interface GasDayReconciliationDTO {
  gas_day: string;
  hours: number;
  as_of_utc: string;
  filters: { hub: string | null; counterparty: string | null; kind: string | null; book_id: string | null; breaks_only: boolean };
  hubs: { hub: string; bucket: ReconciliationUrgency; cutoff: ReconciliationCutoffDTO | null; minutes_left: number | null; severity: string; cutoffs: ReconciliationCutoffDTO[] }[];
  groups: ReconciliationGroupDTO[];
  breaks: ReconciliationBreakDTO[];
  counts: Partial<Record<ReconciliationBreakKind, number>>;
  kinds: ReconciliationBreakKind[];
  mwh_at_risk: number;
  exchange_trades: { hub: string; trades: number; mwh: number; note: string }[];
  populated: boolean;
  empty: TodayEmptyDTO | null;
  simulated: boolean;
  execution: string;
}

export interface GasDayReconciliationFilters {
  hub?: string;
  counterparty?: string;
  kind?: ReconciliationBreakKind;
  breaks_only?: boolean;
}

export interface TodayNeedsMeRowDTO {
  key: "needs_me";
  title: string;
  populated: boolean;
  empty: TodayEmptyDTO | null;
  items: TodayNeedsMeItemDTO[];
  more: number;
  /** One sentence when nothing qualifies; the row is then not shown. */
  quiet: string | null;
}

export interface TodayKeyFiguresRowDTO {
  key: "key_figures";
  title: string;
  populated: boolean;
  /** Design basis 2, E.2 row 1 (the focus hubs' DA and front month, the spreads). */
  market?: TodayMarketDTO;
  prices: (TodayPriceDTO | { key: string; hub: string; empty: TodayEmptyDTO })[];
  prices_empty: TodayEmptyDTO | null;
  position: { today: TodayFigureDTO; front_month: TodayFigureDTO } | null;
  position_empty: TodayEmptyDTO | null;
  tightest_limit:
    | (TodayFigureDTO & {
        kind: "credit" | "mandate";
        /** What the limit is (credit_line, mandate, position_limit), as the server names it. */
        limit_kind?: string;
        /** What the exposure against it is valued at (credit: "settlement"); mandates: none. */
        valued_at?: string | null;
        name: string;
        status: string;
        /** None for a mandate breached by scope when no limit has a measured use. */
        utilisation_pct: number | null;
        why: TodayWhyDTO;
        counts: { breach: number; watch: number; expired: number; shown: number; limits_breached?: number };
        /** Each line or mandate in breach or expired (up to 10), by its own name (audit EN-15). */
        breached?: TodayBreachedLimitDTO[];
      })
    | null;
  limit_empty: TodayEmptyDTO | null;
}

/** A limit in breach or expired as Today names it: its own utilisation (none for a mandate
 * breached by scope) and the breaches the risk engine declared. */
export interface TodayBreachedLimitDTO {
  kind: "credit" | "mandate";
  id: string | null;
  name: string;
  limit_kind?: string;
  status: string;
  utilisation_pct: number | null;
  breach_notes: { code: string; params?: Record<string, unknown>; text?: string }[];
  /** A credit line valued at simulated marks (never a mandate). */
  simulated?: boolean;
}

export interface TodayChangesRowDTO {
  key: "changes";
  title: string;
  populated: boolean;
  empty: TodayEmptyDTO | null;
  alerts: {
    counts: { open: number; critical: number; warning: number };
    items: {
      alert_id: string;
      severity: "warning" | "critical";
      category: string;
      title: string;
      title_zh: string;
      as_of: string | null;
      simulated: boolean;
      why: TodayWhyDTO;
    }[];
    more: number;
    listed_elsewhere: number;
  };
  outages: {
    counts: { active: number; scheduled: number; total: number };
    horizon_days: number;
    as_of: string | null;
    state: FigureStateDTO;
    items: {
      event_id: string;
      facility: string;
      zone: string | null;
      status: string;
      start_utc: string;
      end_utc: string | null;
      unavailable: number | null;
      unit: string | null;
      as_of: string | null;
      simulated: boolean;
      /** Every operator that published the event (newer servers). */
      operators?: string[];
      message_count?: number;
      why: TodayWhyDTO;
    }[];
    more: number;
  };
}

export interface TodayBookRowDTO {
  key: "book";
  title: string;
  populated: boolean;
  empty: TodayEmptyDTO | null;
  horizon_months?: number;
  /** "desk estimate, before ETRM close" while captured deals of an open day are in it. */
  estimate_label?: string | null;
  hubs: {
    hub: string;
    position_today: TodayFigureDTO;
    position_front_month: TodayFigureDTO;
    net_open_mwh: number;
    /** In the hub's quotation (NBP GBp/th); the book's per-MWh value travels with it. */
    mark:
      | (TodayFigureDTO & {
          same_as: string | null;
          value_mwh?: number;
          unit_mwh?: string;
          resolved_price?: ResolvedPriceDTO | null;
        })
      | null;
    day_pnl_change: TodayFigureDTO | { empty: TodayEmptyDTO };
  }[];
}

/** A measure as the opportunity engine carries it: decimal text, never a float. */
export interface OpportunityMeasureDTO {
  value: string | null;
  unit: string;
  currency?: string | null;
}

/** One row of `GET /api/opportunities` (CP-08): the claim and its figures, ranked by the server. */
export interface OpportunityRowDTO {
  opportunity_id: string;
  key: string;
  type: string;
  type_code: string;
  lane: "must_act" | "could_act" | "market";
  state: "new" | "actionable" | "indicative" | "watch" | "blocked" | "expired" | "converted";
  claim: string;
  headline: { value: string | null; unit: string };
  value: { amount: string | null; currency: string } | null;
  volume: { value: string | null; unit: string } | null;
  period: string;
  quality: { class: string; label: string };
  simulated: boolean;
  book_ids: string[];
  expires_at_utc: string;
  deadline_utc: string | null;
  version: number;
  first_seen_utc: string;
  last_evaluated_utc: string;
  reasons: string[];
  /** The claim as data, for `claim.<claim_key>` (newer servers); `claim` is the English. */
  claim_key?: string;
  claim_fields?: Record<string, string>;
  blocked: { code: string; subject: string; text: string; fix: string; detail?: string } | null;
  rank: { position: number; reason: string } | null;
  user_state: { state: string; reason: string | null; at_version: number; changed_since: boolean } | Record<string, never> | null;
  /** What it is about, in words ("Haldor supply (Easington)", "TTF → THE"). */
  subject: string;
  period_start: string | null;
  period_end: string | null;
  /** One item per subject: its months (largest first) and their totals. */
  group?: OpportunityGroupDTO;
}

export interface OpportunityGroupMemberDTO {
  opportunity_id: string;
  period: string;
  period_start: string | null;
  headline: { value: string | null; unit: string };
  value: { amount: string | null; currency: string } | null;
  volume: { value: string | null; unit: string } | null;
  state: OpportunityRowDTO["state"];
  deadline_utc: string | null;
  expires_at_utc: string;
}

/** The span a group's totals add up over: how many delivery periods, the first and the last. */
export interface OpportunitySpanDTO {
  periods: number;
  first_period: string | null;
  first_period_start?: string | null;
  last_period: string | null;
  last_period_start?: string | null;
  basis?: string;
}

export interface OpportunityGroupDTO {
  count: number;
  members: OpportunityGroupMemberDTO[];
  total_value: { amount: string | null; currency: string } | null;
  total_volume: { value: string | null; unit: string; over?: OpportunitySpanDTO } | null;
  span?: OpportunitySpanDTO;
}

export interface OpportunityBucketDTO {
  total: number;
  offset: number;
  items: OpportunityRowDTO[];
  next_cursor: string | null;
}

/** What the engine needs before it can find anything (B.7 "Empty on day one"). */
export interface OpportunityReadinessDTO {
  book: { ready: boolean; contracts: number; approved_hedge_bands: number; missing: string | null };
  prices: {
    ready: boolean;
    licensed_quote_sources: string[];
    settlement_sources: string[];
    firm_marks: number;
    /** On a demo desk: the simulated market it may read (labelled simulated). */
    simulated_sources?: string[];
    missing: string | null;
  };
  published_costs: {
    ready: boolean;
    transport_tariffs: number;
    /** On a demo desk: the demo's simulated tariffs (labelled simulated). */
    simulated_transport_tariffs?: number;
    terminal_terms: number;
    missing: string | null;
  };
  assumptions: { ready: boolean; approved_versions: number; missing: string | null };
  types_now: string[];
}

export interface OpportunityListDTO {
  as_of_utc: string | null;
  evaluation: {
    evaluation_id: string;
    status: string;
    finished_at_utc: string;
    demo_desk: boolean;
    /** "schedule" (inputs changed) or "on_demand" (a person asked). */
    trigger?: string;
    next: { pending_inputs: string[]; last_scheduled_utc: string | null; not_before_utc: string | null } | string;
  } | null;
  lanes: Partial<Record<"must_act" | "could_act" | "market", OpportunityBucketDTO>>;
  groups: Partial<Record<"watching" | "blocked", OpportunityBucketDTO>>;
  confirming: number;
  hidden_by_you: number;
  per_lane_shown: number;
  simulated: boolean;
  banner: string | null;
  readiness: OpportunityReadinessDTO;
}

export interface OpportunityLegDTO {
  kind: "term" | "subtotal" | "conversion" | "result" | "volume" | "value";
  label_key: string;
  label: string;
  quantity: OpportunityMeasureDTO | null;
  rate: OpportunityMeasureDTO | null;
  fx: OpportunityMeasureDTO | null;
  contribution: OpportunityMeasureDTO | null;
  subtotal: OpportunityMeasureDTO | null;
  input_class: string | null;
  source_family: string | null;
  source_ref: string;
  as_of_utc: string | null;
  input_keys: string[];
  note: string;
  /** The values `label` names, for `opportunities.leg.<label_key>` (newer servers). */
  label_params?: Record<string, string>;
}

/** The frozen object of one version: what the arithmetic was when it was evaluated. */
export interface OpportunityObjectDTO {
  type: string;
  lane: string;
  claim: { key: string; fields: Record<string, unknown>; text: string };
  legs: OpportunityLegDTO[];
  assumptions: {
    key: string;
    value: OpportunityMeasureDTO;
    origin: string;
    set_by: string;
    set_at_utc: string;
    input_key: string | null;
    range_low: string | null;
    range_high: string | null;
  }[];
  falsifiers: { key: string; text: string }[];
  sensitivity: { driver: string; kind: string; value: OpportunityMeasureDTO; text: string }[];
  checks: { kind: string; result: "pass" | "fail" | "not_assessed"; figure: string; reference: string }[];
  quality: {
    class: string;
    label: string;
    simulated: boolean;
    inputs: {
      key: string;
      kind: string;
      class: string;
      label: string;
      source_family: string | null;
      source_ref: string;
      as_of_utc: string | null;
      value: string | null;
      unit: string;
    }[];
  };
}

/** One of the firm's own marks (`/api/market/firm-marks`): always "firm's mark", never a market price. */
export interface FirmMarkDTO {
  mark_id: string;
  hub: string;
  period: string;
  value: number;
  unit: string;
  currency: string;
  input_class: "firm_mark";
  class_label: string;
  entered_by: string;
  entered_at_utc: string;
  note: string;
  provenance?: FigureProvenanceDTO;
}

/** ``GET /api/desk/today`` (UX-05): the four rows of the Today screen, computed once. */
export interface DeskTodayDTO {
  as_of: string;
  gas_day: string;
  front_month: string;
  simulated: boolean;
  /** Every figure simulated: the page says so once and drops the per-figure marker. */
  all_simulated?: boolean;
  simulated_notice: string | null;
  rows: [TodayKeyFiguresRowDTO, TodayChangesRowDTO, TodayBookRowDTO, TodayFundamentalsRowDTO, TodayNeedsMeRowDTO?, TodayGasDayRowDTO?, TodayChecklistRowDTO?];
  /** My hubs: the user's list, else the book's, then the board's (at most four). */
  focus_hubs?: string[];
  /** Every late or stale figure by name (FRESH-02), instead of a page-wide "N feeds stale". */
  stale_figures: { key: string; label: string; state: FigureStateDTO; as_of: string | null }[];
  warnings: string[];
  /** The same warnings as declared notes (newer servers). */
  notes?: ServerNote[];
}

export interface UpstreamContractDTO {
  contract_id: string; contract_name: string; resource_type: string; delivery_point_name: string;
  gas_year: string; delivery_quantity_mwh_per_day: number; contract_price_gbp_mwh: number;
  // Currency of contract_price_gbp_mwh (the name predates it); absent from older servers = GBP.
  contract_price_currency?: "GBP" | "EUR" | "USD";
  settlement_frequency: string; upstream_payment_lag_days: number; screen_sale_cash_lag_days: number;
  delivery_tolerance_pct: number; nomination_tolerance_pct: number;
  tolerance_risk_allowance_gbp_mwh?: number | null; annual_financing_rate_pct: number;
  /** Funding segments (#14); [] when the contract is funded at its single rate. */
  financing_tranches?: Array<{ lender: string; principal: number; annual_rate_pct: number; day_count: "ACT/365F" | "ACT/360" }>;
  owned_entry_capacity_mwh_per_day?: number | null; owned_exit_capacity_mwh_per_day?: number | null;
  allowed_exit_points: string[]; eligible_sale_modes: string[]; updated_at_utc?: string;
  variable_cost_gbp_mwh?: number; regas_fee_gbp_mwh?: number; fuel_loss_allowance_pct?: number;
  notes?: string | null;
  // The operator-declared payment terms the stored row carries: the strict canonical
  // `contract-payment-terms/v1` document, or `null` for "not stated". Optional because a
  // response from a deployment that predates the carrier carries no field at all, which is
  // "unknown", never "nothing declared"; the model that decides that is
  // `app/model/contractPaymentTerms.ts`.
  payment_terms?: PaymentTermsDTO | null;
  research_only?: boolean; human_review_required?: boolean;
  // Opaque stale-edit token of the stored row (GET and write response). It
  // covers every persisted field of the contract, is not the captured revision
  // number, and is sent back as `expected_edit_token` when this row is edited.
  // A create-only save omits it.
  edit_token?: string;
  /** Lifecycle: set once the contract is retired (it then leaves positions and risk). */
  retired_at_utc?: string | null;
  retired_by?: string | null;
  /** Display name of the person who retired it (the list with retired contracts). */
  retired_by_name?: string | null;
  retire_reason?: string | null;
  /**
   * Contract kind: SUPPLY_GSA, UPSTREAM_TENDER, LNG_MSPA,
   * LNG_CARGO (and kinds named but not entered here). Absent from older servers = SUPPLY_GSA.
   */
  contract_kind?: string;
  /** False while a migrated row's kind is inferred and not yet confirmed by a person. */
  contract_kind_reviewed?: boolean;
  /** The kind's typed terms (with their `schema` label), or null. */
  kind_terms?: Record<string, unknown> | null;
  /** Terms the product does not model yet, kept verbatim. */
  unmodelled_terms?: string | null;
  /** A confirmation's master agreement (an LNG cargo's MSPA). */
  master_contract_id?: string | null;
  /** The trading book this contract belongs to. */
  book_id?: string | null;
  /** The one figure that matters for the kind (native units), from the server. */
  headline?: { key: string; value: number; min?: number; max?: number; unit: string; term?: string; window?: string[] } | null;
  // Additive write metadata: how the governed upsert classified this write and
  // which captured economic revision is newest afterwards. Capture-time evidence,
  // not a revision history or an edit-conflict protocol.
  write_outcome?: "created" | "economics_updated" | "metadata_updated" | "unchanged";
  latest_revision?: {
    contract_revision_id: string; contract_id: string; revision_number: number;
    capture_origin: string; content_hash: string; recorded_at_utc: string; recorded_by: string;
  } | null;
}

/**
 * One declared date specification of a payment-schedule item (read-only transport).
 *
 * Exactly one shape applies, discriminated by `kind`: an operator-stated final payable date,
 * or a rule anchored to a reviewed event that has **not** been resolved into a date. This is
 * the decoded stored declaration, not a calculation: the client neither resolves an anchor
 * nor derives an amount or date from these fields.
 */
export type PaymentDateSpecificationDTO =
  | {
      kind: "EXPLICIT_DATE";
      final_payable_date: string;
      source_reference: string;
    }
  | {
      kind: "ANCHORED_RULE";
      anchor_event: string;
      anchor_offset_days: number;
      offset_day_kind: string;
      business_day_convention: string;
      calendar_reference: string | null;
      source_reference: string;
    };

/**
 * The stored `contract-payment-terms/v1` declaration a contract read may carry.
 *
 * Field names, enum spellings and the single date shape are the backend domain model's, not a
 * client taxonomy: the client decodes this document strictly before rendering it and defines
 * no parallel vocabulary or calculator.
 */
export interface PaymentTermsDTO {
  schema_version: string;
  quantity_basis_reference: string;
  items: PaymentScheduleItemDTO[];
}

export type UpstreamContractInputDTO = Omit<
  UpstreamContractDTO,
  | "updated_at_utc"
  | "research_only"
  | "human_review_required"
  | "write_outcome"
  | "latest_revision"
  | "edit_token"
  // Declared payment terms are read-only in this client: omission preserves the stored
  // declaration (the write route reads presence from `model_fields_set`), so no save builder
  // may set or clear them until an explicit editing workflow is reviewed.
  | "payment_terms"
  | "headline"
  | "contract_kind_reviewed"
> & {
  notes?: string | null;
  /**
   * The edit token read for the stored contract this save updates, or null for
   * a create-only save. Omitting or nulling it never overwrites an existing
   * identity: the backend answers 409 `contract_edit_conflict`.
   */
  expected_edit_token?: string | null;
};

/** A contract's price for one delivery month (`GET /api/contracts/{id}/price`). */
export interface ContractPriceDTO {
  contract_id: string;
  month: string;
  price_terms: Record<string, unknown> | null;
  note: string | null;
  result: {
    value: number | null;
    unit: string;
    currency: string | null;
    input_class: string;
    words: string;
    inputs: Array<{ index: string; weight: number; value: number; unit: string; read_value: number; read_unit: string; input_class: string; source_ref: string; as_of: string | null; window: [string, string]; observations: number }>;
    missing: string[];
    notes: string[];
  } | null;
}

/** A typed contract's write: the server derives the base columns from `kind_terms`. */
export interface TypedContractInputDTO {
  contract_id: string;
  contract_name: string;
  contract_kind: string;
  kind_terms?: Record<string, unknown> | null;
  master_contract_id?: string | null;
  book_id?: string | null;
  unmodelled_terms?: string | null;
  notes?: string | null;
  expected_edit_token?: string | null;
}

/**
 * One captured immutable economic revision of an upstream contract (transport
 * only). `snapshot` is the stored canonical document: exact decimal strings and
 * null-versus-zero exactly as captured. This is capture-time evidence, not a
 * complete history and not payment terms; do not derive dates or amounts here.
 */
export interface UpstreamContractRevisionDTO {
  scope?: string; data_source?: string;
  contract_revision_id: string; contract_id: string; revision_number: number;
  schema_version: string; capture_origin: string; content_hash: string;
  recorded_at_utc: string; recorded_by: string;
  display_metadata: { contract_name: string; operator_notes: string | null };
  snapshot: Record<string, unknown>;
}

/** One bounded, ordered page of a contract's captured revisions, oldest first. */
export interface UpstreamContractRevisionListDTO {
  scope: string; data_source: string; contract_id: string;
  revision_count: number; returned_count: number; has_more: boolean;
  limit: number; offset: number;
  revisions: UpstreamContractRevisionDTO[];
}

export interface PortfolioSaleOptionDTO {
  option_id: string; label: string; delivery_mode: string; target_point_name: string;
  route_topology_kind?: "LOCAL_MARKET_DISPOSITION" | "NETWORK_ROUTE";
  /**
   * The interconnection path the route was priced along (domain/route_cost/route_adjacency.py):
   * "proven" with the crossings and the node ids hub -> point(s) -> hub, "local", or why the
   * route is not connected.
   */
  route_adjacency?: {
    status: "proven" | "local" | "no_proven_connection" | "endpoint_not_in_network";
    crossings?: Array<{ from_hub: string; to_hub: string; points: string[]; point_names: string[]; pipeline_operator: string | null }>;
    path_node_ids?: string[];
    detail?: string;
  } | null;
  sale_price_gbp_mwh: number; route_cost_gbp_mwh?: number | null;
  /** The backend-normalized identity of `sale_price_gbp_mwh` (GBP/MWh). */
  sale_price_currency?: string | null; sale_price_unit?: string | null;
  /** The backend-normalized identity of `route_cost_gbp_mwh` (GBP/MWh). */
  route_cost_currency?: string | null; route_cost_unit?: string | null;
  sale_price_source_system?: string | null; sale_price_source_reference?: string | null;
  sale_price_observed_at_utc?: string | null; sale_price_freshness?: string | null;
  sale_price_quality_score?: number | null; sale_price_simulated?: boolean;
  sale_price_source_family?: string | null;
  capacity_limit_mwh_per_day?: number | null;
  /** KNOWN | NOT_REQUIRED | UNKNOWN; missing state must not be read as NOT_REQUIRED. */
  capacity_status?: "KNOWN" | "NOT_REQUIRED" | "UNKNOWN" | string | null;
  /** The date the backend selected this option's tariff for, or null if unassessed. */
  tariff_applicability_date?: string | null;
  /** Tariff/document provenance the backend actually used for the route cost. */
  route_cost_source_refs?: string[];
  screen_sale_cash_lag_days?: number | null;
  required_tso_access?: string[]; source_refs?: string[];
  eligible_resource_ids?: string[];
}

export interface CapacityContractDTO {
  contract_id: string; route_name: string; from_node_id: string; to_node_id: string;
  capacity_boe_d: number; unit: string; start_utc: string; end_utc: string; status: string;
}

export interface PositionLadderRowDTO {
  hub: string;
  month: string;
  /** When the price that marked the row was taken, and its kind (live_tick, settlement...). */
  mark_as_of_utc?: string | null;
  mark_kind?: string | null;
  physical_mwh: number;
  financial_mwh: number;
  /** Net volume: physical plus financial MWh. */
  net_mwh: number;
  /** Flat-price exposure index-priced contracts hand to this hub's index (opposite sign). */
  index_mwh?: number;
  /** Net flat-price exposure (physical + index + financial): what the net position, the hedge
   * ratio and VaR read. Equals `net_mwh` when no contract is index-priced. */
  price_exposure_mwh?: number;
  /** Share of the physical legs' flat-price exposure offset by financial trades. */
  hedge_ratio: number | null;
  /** Price the month is marked at, in the hub's unit; null when nothing marks it. */
  mark?: number | null;
  /** "quoted" (a tick or settlement), "firm_mark", "derived" (from a quarter, season or
   * year) or "front" (balance of month); null for a month no quote prices. */
  mark_method?: string | null;
  /** The unit of `mark`: the hub's currency per MWh. */
  mark_unit?: string;
  /** The same mark as the desk quotes the hub (NBP in GBp/th), for display. */
  mark_quote?: number | null;
  mark_quote_unit?: string;
  /** The hub's newest daily close behind the marks and its state (QA-R-07). */
  marks_as_of?: string | null;
  state?: FigureStateDTO;
  /** The firm's cargoes in this row, by cargo id: plan send-out and the hedges recorded on it. */
  cargoes?: { cargo_id: string; physical_mwh: number; financial_mwh: number }[];
  /** The price behind `mark`: kind, source, as-of and state (P-08). */
  resolved_price?: ResolvedPriceDTO | null;
}

export interface NweBalanceDayDTO {
  day: string;
  call_gwh: number;
  norway_gwh: number;
  norway_outage_gwh?: number;
  lng_gwh: number;
  storage_net_withdrawal_gwh: number;
  /** Forecast days: the part of the storage draw taken from the facilities in `inventory_twh`. */
  inventory_draw_gwh?: number | null;
  inventory_twh?: number | null;
  fill_pct?: number | null;
  methods?: Record<string, string>;
  flags?: string[];
}

export interface MapContractDTO {
  contract_id: string;
  contract_name: string;
  resource_type: string;
  delivery_point: string;
  gas_year: string;
  delivery_mwh_d: number;
  entry_capacity_mwh_d: number | null;
  book_id: string | null;
  location: MapLocationDTO;
}

/** Why an object is on the "Our book" view: a reason key and its values. */
export interface BookReasonDTO {
  key: string;
  [field: string]: string | number | null | undefined;
}

export interface BookRelevanceItemDTO {
  kind: "point" | "hub" | "capacity" | "storage" | "cargo" | "terminal";
  ref: string;
  name: string;
  location: { lon: number; lat: number } | null;
  reasons: BookReasonDTO[];
}

export interface BookReachableDTO {
  from_hub: string;
  to_hub: string;
  crossings_count: number;
  via: string[];
  path_node_ids: string[];
  crossings: Array<{ point_key: string; name: string; node_id: string | null; pipeline: string | null; firm_technical_gwh_d: number | null }>;
  contracts: string[];
  indicative: true;
  price_from: BookPriceDTO | null;
  price_to: BookPriceDTO | null;
  tariff_gbp_mwh: number | null;
  tariff_status: "held" | "missing" | "fx_missing" | "not_assessed";
  missing: string[];
  missing_legs?: string[];
  spread_gbp_mwh: number | null;
  net_gbp_mwh: number | null;
  simulated: boolean;
  /** We hold capacity at a crossing on the way. */
  with_held_capacity?: boolean;
}

export interface BookOpportunityPathDTO {
  opportunity_id: string;
  type: string;
  type_code: string;
  state: string;
  /** "pop": actionable or indicative, drawn emphasised; "outline": watch, a thin outline. */
  emphasis: "pop" | "outline";
  claim: string;
  headline: { value: string | null; unit: string };
  period: string;
  simulated: boolean;
  from_hub: string;
  to_hub: string;
  path_node_ids: string[];
  via: string[];
  /** The record stated the crossing its evaluator priced (else the default one is drawn). */
  route_stated?: boolean;
  /** on_book: starts or ends at one of our hubs; adjacent: a crossing away; other. */
  relation?: "on_book" | "adjacent" | "other";
  /** The record also states the way the volume goes now (re-route, locational alternative). */
  proposal?: BookProposalDTO | null;
  /** When the window to act closes (the record's deadline, else its expiry). */
  window_closes_utc?: string | null;
  /** Why the core holds it back (a blocked record): the blocker's own words and its fix. */
  blocked?: { code: string; subject: string; text: string; fix?: string } | null;
}

/** One side of a now-against-proposed reading: the record's own texts, null = not stated. */
export interface BookProposalSideDTO {
  to_hub: string | null;
  via: string[];
  tariff: string | null;
  capacity: string | null;
  margin: string | null;
  period: string;
  input_class: { class: string; label: string };
}

export interface BookProposalDTO {
  /** The current path's nodes; one node when the volume is sold where it is delivered. */
  current_path_node_ids: string[];
  current_route_stated: boolean;
  now: BookProposalSideDTO;
  proposed: BookProposalSideDTO;
  benefit: { via: string | null; headline: { value: string | null; unit: string }; avoids_outage: string | null };
  /** The inputs it rests on: label, source family and reference, as-of time, input class. */
  evidence: Array<{ label: string; source_family: string | null; source_ref: string | null; as_of_utc: string | null; input_class: string | null }>;
}

/** The gas-year window of a contract and the days delivered. */
export interface BookContractPeriodDTO {
  label: string;
  start: string;
  end: string;
  elapsed_days: number;
  total_days: number;
}

export interface BookArrivalDTO {
  cargo_id: string;
  vessel: string;
  terminal: string | null;
  eta_utc: string | null;
  simulated: boolean;
}

export interface BookContractPathDTO {
  contract_id: string;
  contract: string;
  from_hub: string;
  to_hub: string;
  mwh_d: number | null;
  path_node_ids: string[];
  period?: BookContractPeriodDTO | null;
}

export interface BookRelevanceDTO {
  rule: string;
  ours: BookRelevanceItemDTO[];
  contract_paths: BookContractPathDTO[];
  reachable: BookReachableDTO[];
  /** The caller's live opportunities with a path between two hubs (opportunity core). */
  opportunities: BookOpportunityPathDTO[];
  /** Expected LNG arrivals at terminals where we hold slots (newer servers). */
  arrivals?: BookArrivalDTO[];
  outages_touching: string[];
  /** Outages touching the book with what of ours they touch (newer servers). */
  disruptions?: BookDisruptionDTO[];
  /** Contract id -> its gas-year window and days delivered (newer servers). */
  contract_periods?: Record<string, BookContractPeriodDTO | null>;
}

export interface NweBalanceDTO {
  region: string[];
  unit: string;
  history: NweBalanceDayDTO[];
  forecast: NweBalanceDayDTO[];
  norway_outages: number;
  assumptions: Record<string, unknown>;
}

export interface LadderRollupDTO {
  group: string;
  level: string;
  physical_mwh: number;
  financial_mwh: number;
  net_mwh: number;
  /** Net flat-price exposure (an index-priced contract on its index). */
  price_exposure_mwh?: number;
  hedge_ratio: number | null;
  mark_to_market: number | null;
  legs: number;
}

export interface TradingBookDTO {
  book_id: string;
  name: string;
  legal_entity: string;
  region: string;
  business: string;
  base_currency: string;
  commodities: string[];
  active: boolean;
  contracts: number;
  orders: number;
}

/** Exposure to one counterparty against its approved credit line. */
export interface CreditExposureRowDTO {
  counterparty_id: string;
  /** What the limit is ("credit_line") and what the exposure is valued at ("settlement"). */
  limit_kind?: string;
  valued_at?: string | null;
  counterparty: string;
  legal_entity: string | null;
  rating: string | null;
  currency: string;
  limit: number;
  replacement_exposure: number;
  receivable_exposure: number;
  collateral: number;
  net_exposure: number;
  headroom: number;
  utilisation_pct: number | null;
  remaining_mwh: number;
  legs: number;
  unvalued_legs: number;
  /** Evergreen contracts counted only to the end of the current gas year. */
  open_ended_legs?: number;
  valid_until: string | null;
  status: "ok" | "watch" | "breach" | "expired" | "incomplete";
  /** QA-R-07: the day of the daily close the row's marks come from (its hubs' least current),
   * judged by the one business-day rule: `state` current, late (one business day behind),
   * stale or never; `freshness_state` the same in the quotes' words (FRESH, LATE, STALE, MISSING). */
  marks_as_of?: string | null;
  state?: FigureStateDTO;
  freshness_state?: string;
  method?: RiskMethodNoteDTO;
  provenance?: FigureProvenanceDTO;
}

/** One trader's open positions against their mandate. */
export interface MandateUsageRowDTO {
  mandate_id: string;
  /** What the limit is ("mandate"), as the server names it. */
  limit_kind?: string;
  trader: string;
  name: string;
  books: string;
  hubs: string;
  max_net_mwh_per_month: number | null;
  largest_net_mwh: number;
  largest_at: string;
  utilisation_pct: number | null;
  max_tenor_months: number | null;
  furthest_month: string;
  legs: number;
  breaches: string;
  /** The same breaches as declared notes, each naming its contract (newer servers). */
  breach_notes?: { code: string; params?: Record<string, unknown>; text?: string }[];
  valid_until: string | null;
  status: "ok" | "watch" | "breach" | "expired";
  hedge_policy: string;
  hedge_ratio_range: string | null;
  hedge_room_mwh: number | null;
  instruments: string;
  method?: RiskMethodNoteDTO;
  /** A mandate is measured in MWh, not priced: no marks date, state current (QA-R-07). */
  marks_as_of?: string | null;
  state?: FigureStateDTO;
  freshness_state?: string;
  provenance?: FigureProvenanceDTO;
}

export interface CreditLineInput {
  name: string;
  aliases: string[];
  legal_entity?: string | null;
  limit_amount: number;
  currency: string;
  collateral_amount: number;
  /** A guarantee held (exact decimal text, in the line's currency) and its expiry. */
  guarantee_amount?: string | null;
  guarantee_expiry?: string | null;
  rating?: string | null;
  contract_ids: string[];
  receivable_days: number;
  valid_until?: string | null;
  /** Unlinking every contract from a line that has some must be said out loud (409 otherwise). */
  unlink_contracts?: boolean;
  /** Why (P-17): shown to the person who approves the change. */
  change_reason?: string;
}

/** A stored credit line as the edit form reads it (GET /api/portfolio/credit-lines/{id}). */
export interface CreditLineDTO {
  counterparty_id: string; name: string; aliases: string[]; legal_entity: string | null;
  limit_amount: number; currency: string; collateral_amount: number; rating: string | null;
  guarantee_amount?: string | null; guarantee_expiry?: string | null;
  contract_ids: string[]; receivable_days: number; valid_until: string | null;
  updated_by: string; updated_at_utc: string | null;
  provenance?: FigureProvenanceDTO;
}

export interface MandateInput {
  trader: string;
  display_name: string;
  book_ids: string[];
  hubs: string[];
  max_net_mwh_per_month?: number | null;
  max_tenor_months?: number | null;
  physical_allowed: boolean;
  financial_allowed: boolean;
  valid_until?: string | null;
  min_hedge_ratio_pct?: number | null;
  max_hedge_ratio_pct?: number | null;
  instruments?: string[];
  change_reason?: string;
}

export interface SellDownInput {
  hub: string;
  da_price: number;
  wd_expected_price: number;
  short_penalty_per_mwh: number;
  long_discount_per_mwh: number;
  lot_mwh: number;
  /** The unit the four prices are entered in (NBP in GBp/th); omitted, per MWh. */
  price_unit?: string;
}

export interface SellDownPlanDTO {
  hub: string;
  contracts: string[];
  dcq_mwh: number;
  expected_supply_mwh: number;
  supply_stdev_mwh: number;
  volatility_basis: string;
  lots_day_ahead: number;
  sell_day_ahead_mwh: number;
  keep_within_day_mwh: number;
  critical_ratio: number;
  probability_short_pct: number;
  expected_cost_vs_perfect: number;
  sell_all_cost_vs_perfect: number;
  cost_over_per_mwh: number;
  cost_under_per_mwh: number;
  reasons: string[];
}

/** A bilateral supply contract's allocations against nominations and DCQ. */
export interface DeliveryPerformanceRowDTO {
  contract_id: string;
  contract: string;
  hub: string;
  tso: string;
  dcq_mwh_d: number;
  days: number;
  missing_days: number;
  nominated_mwh: number;
  allocated_mwh: number;
  net_deviation_mwh: number;
  imbalance_mwh: number;
  mean_abs_deviation_mwh_d: number | null;
  max_shortfall_mwh_d: number;
  short_days: number;
  long_days: number;
  outside_swing_days: number;
  mean_allocated_mwh_d: number | null;
  stdev_allocated_mwh_d: number | null;
  cv_pct: number | null;
  trend_7d_vs_dcq_pct: number | null;
  flags: string;
  /** The same flags as declared notes (newer servers). */
  flag_notes?: { code: string; params?: Record<string, unknown>; text?: string }[];
  status: "ok" | "watch";
}

export interface DeliveryDayDTO {
  gas_day: string;
  dcq_mwh: number;
  nominated_mwh: number | null;
  allocated_mwh: number | null;
  deviation_mwh: number | null;
  /** Beyond the contract's nomination tolerance that day, as the table counts it. */
  outside_tolerance: "short" | "long" | null;
}

export interface DeliveryPerformanceDTO {
  rows: DeliveryPerformanceRowDTO[];
  series: DeliveryDayDTO[];
  days: number;
}

export interface SupportReportDTO {
  report_id: string;
  reporter: string;
  /** The reporter's display name. */
  reporter_name?: string | null;
  /** The IT desk member working it, by name. */
  assignee_name?: string | null;
  reporter_role: string;
  severity: "P1" | "P2" | "P3" | "P4";
  category: string;
  summary: string;
  description: string;
  page: string | null;
  client_context: Record<string, unknown> | null;
  server_context: Record<string, unknown> | null;
  status: "open" | "acknowledged" | "resolved";
  assignee: string | null;
  resolution: string | null;
  created_at_utc: string;
  updated_at_utc: string;
}

export interface SupportReportInput {
  severity: string;
  category: string;
  summary: string;
  description: string;
  page?: string | null;
  client_context?: Record<string, unknown> | null;
}

/** TAR-2: capacity the firm holds, imported from its ETRM (GET /api/capacity/bookings). */
export interface CapacityBookingDTO {
  booking_id: string;
  source_system: string;
  external_id: string;
  book_id: string | null;
  kind: "entry" | "exit" | "lng_slot" | "regas" | "send_out" | "storage";
  facility_kind: string;
  facility_id: string;
  facility_name: string | null;
  operator: string | null;
  direction: string | null;
  product: string | null;
  firmness: string | null;
  acquired_via: string;
  first_gas_day: string;
  last_gas_day: string;
  quantity: number;
  quantity_unit: string;
  quantity_basis: string;
  price: number | null;
  price_unit: string | null;
  currency: string | null;
  price_recorded: boolean;
  counterparty: string | null;
  source_reference: string;
  recorded_at_utc: string;
  updated_at_utc: string;
  released_at_utc: string | null;
}

export interface TariffBookDTO {
  rows: TariffVersionDTO[];
  total: number;
  as_of: string | null;
  history: boolean;
  limit: number;
  offset: number;
}

/** One contract term read from a PDF, with the page and words it came from. */
export interface ContractIntakeTermDTO {
  field: string;
  value: string | number;
  unit: string;
  page: number;
  evidence: string;
  note: string;
}

export interface ContractIntakeDTO {
  file_name: string;
  pages: number;
  text_pages: number;
  ocr_pages: number;
  record: Record<string, unknown>;
  terms: ContractIntakeTermDTO[];
  warnings: string[];
  sha256: string;
}

export interface TradingBooksDTO {
  books: TradingBookDTO[];
  hierarchy: Record<string, Record<string, Record<string, string[]>>>;
  unassigned: { contracts: number; orders: number };
}

export interface TradingBookInput {
  name: string;
  legal_entity: string;
  region: string;
  business: string;
  base_currency?: string;
  commodities?: string[];
  active?: boolean;
  contract_ids?: string[];
  order_ids?: string[];
}

/** One hub and month of the captured deals in the position, exact, in the hub's desk unit. */
export interface CapturedPositionRowDTO {
  hub: string;
  month: string;
  first_gas_day: string;
  last_gas_day: string;
  /** "th/d" at NBP, "MMBtu/d" at Henry Hub, "MW" at the continental hubs. */
  unit: string;
  physical: string;
  financial: string;
  net: string;
  physical_mwh: string;
  financial_mwh: string;
  net_mwh: string;
  deals: number;
}

/** The captured deals in a position read (``captured_position.summary``). */
export interface CapturedPositionDTO {
  label: string | null;
  deals_counted: number;
  deals_counted_from_etrm: number;
  etrm_trades_not_counted: number;
  kinds: { physical: number; financial: number; entered_by_hand: number };
  rows: CapturedPositionRowDTO[];
  not_valued: { deal_key: string; hub: string; product: string; reason: string | null }[];
  method: string;
  warnings: string[];
}

/** What a ladder column holds, as the server states it (unit, the period it is per, its basis). */
export interface LadderColumnDTO {
  unit: string;
  per: string;
  basis: string;
}

export interface PositionLadderDTO {
  rows: PositionLadderRowDTO[];
  /** Each volume column's unit and basis (physical_mwh, financial_mwh, net_mwh...). */
  columns?: Record<string, LadderColumnDTO>;
  /** "desk estimate, before ETRM close" while captured deals of an open day are in it. */
  estimate_label?: string | null;
  /** The captured deals in it, exact, in desk units (newer servers). */
  captured?: CapturedPositionDTO | null;
  /** No net here: a net across hubs and delivery months is not a position (the net is per row). */
  totals: { physical_mwh: number; financial_mwh: number; index_mwh?: number; gross_tenor_mwh?: number };
  /** Per hub: net and gross (sum of |net| over months) MWh (#53). */
  tenor_exposure?: { hub: string; net_mwh: number; gross_mwh: number; months_held: number }[];
  /** Hubs long in one delivery month and short in another; hub-net VaR is withheld for them. */
  offsetting_hubs?: string[];
  /** Tenor shock scenario, when shocks were requested. */
  scenario?: {
    pnl: number;
    contributions: { hub: string; month: string; net_mwh: number; shock_per_mwh: number; pnl: number }[];
    unshocked: string[];
    excluded_no_fx: string[];
  } | null;
  mark_to_market: number | null;
  unpriced_rows: number;
  /** The least current hub's marks date and state, behind the mark-to-market and VaR. */
  marks_as_of?: string | null;
  marks_state?: FigureStateDTO;
  var_95_1d: number | null;
  var_observations: number;
  horizon: { start: string; end: string };
  legs: { physical: number; financial: number; cargoes?: number };
  curve?: ForwardCurvePointDTO[];
  reporting_currency?: string | null;
  group_by?: string;
  rollup?: LadderRollupDTO[];
  /** Method notes keyed by the figure's field: mark_to_market, var_95_1d, tenor_exposure, scenario. */
  methods?: Record<string, RiskMethodNoteDTO>;
  warnings: string[];
  /** The same warnings as codes with parameters, for the reader's language (newer servers). */
  notes?: { code: string; params?: Record<string, unknown>; text?: string }[];
}

export interface NominationInstructionInputDTO {
  submitted_at: string;
  requested_quantity_mwh: number;
}

export interface NominationWindowInputDTO {
  window_id: string;
  opens_at: string;
  closes_at: string;
  maximum_change_mwh?: number | null;
  maximum_change_pct?: number | null;
}

export interface NominationWindowRequestDTO {
  initial_quantity_mwh: number;
  instructions: NominationInstructionInputDTO[];
  windows: NominationWindowInputDTO[];
  gas_day?: string | null;
  decision_context: OptimizationDecisionContextDTO;
}

export interface NominationDecisionDTO {
  submitted_at: string;
  requested_quantity_mwh: number;
  accepted_quantity_mwh: number;
  window_id: string | null;
  accepted: boolean;
  reason: string;
}

/**
 * One declared nomination window, resolved onto a gas day -
 * `GET /api/optimization/nomination-windows`.
 *
 * The masters declare a *clock* (a time of day), not an instant: the route resolves the declared
 * times against the gas-day calendar and serves the resulting UTC instants, so a surface shows the
 * same deadline the nomination engine matches an instruction against instead of resolving the
 * calendar a second time in the browser.
 */
export interface NominationWindowOccurrenceDTO {
  window_id: string;
  name: string;
  country: string;
  /** The declared clock time, as the master states it (`HH:MM:SS`). */
  opens_at: string;
  closes_at: string;
  /** The deadline the route resolved for this gas day - the instant a board renders. */
  opens_at_utc: string;
  closes_at_utc: string;
  /**
   * Whether the close falls on a later UTC date than the open. The route serves this as
   * `closes_after_utc_midnight` (the frozen contract draft named the field `wraps_utc_midnight`);
   * it is optional here because the board states the declared `closes_at_utc` instant itself and
   * must not need a flag to state a deadline.
   */
  closes_after_utc_midnight?: boolean;
  /**
   * The same daily rule's occurrence on the *following* gas day, resolved by the route.
   *
   * The masters are daily rules, so once the requested gas day's window has closed this is the
   * instant a desk is actually waiting for. The route resolves it on the calendar rather than
   * letting a surface add a day to a clock, which is why the board renders these three fields
   * instead of computing them.
   */
  next_gas_day?: string;
  next_opens_at_utc?: string;
  next_closes_at_utc?: string;
  /** The declared change limit. Null when the master declares none - never rendered as zero. */
  maximum_change_mwh: number | null;
  maximum_change_pct: number | null;
  valid_from_utc: string;
  valid_to_utc: string | null;
  source_system: string | null;
  source_reference: string | null;
}

/**
 * The nomination-window read's data block (`GET /api/optimization/nomination-windows`).
 *
 * `windows` alone cannot be read as a schedule: the route answers an unconfigured runtime database
 * with an empty list *plus a stated reason* (`meta.missing_inputs`, a `runtime-db-not-configured`
 * source), and answers a configured deployment that declares no master with an empty list and the
 * `NOMINATION_WINDOWS_MISSING` warning. `window_masters_declared` is the route's own count of what
 * it declared, so a surface can tell a measured zero from an unread input.
 */
export interface NominationWindowReadDTO {
  gas_day: string;
  calendar: string;
  gas_day_start_utc: string;
  gas_day_end_utc: string;
  /** How the route read the declared clock times; `utc-clock-on-gas-day` today. */
  time_basis: string;
  assessed_at_utc: string;
  window_masters_declared: number;
  windows: NominationWindowOccurrenceDTO[];
}

export interface StorageDecisionDTO {
  period_id: string;
  injection_mwh: number;
  withdrawal_mwh: number;
  ending_inventory_mwh: number;
  cashflow_gbp: number;
}
