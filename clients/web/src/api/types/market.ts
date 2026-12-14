/** Market quotes, forward curves, reference indices, news, outages, and weather forecast DTOs. */

import type { ApiMeta, ProjectionSliceDTO } from "./core";
import type { MarginalRouteCostDTO, NativeRateDTO } from "./network";
import type { IntradayOpportunityDTO, TodayEmptyDTO, TodayFigureDTO } from "./portfolio";
import type { MonitoringAlertDTO, NewsSourceDTO, SourceSystemDTO } from "./sources";

export interface MarketHubDTO {
  id: string; name: string; hub_code: string; country: string;
  description: string | null;
  source_system?: string | null; source_dataset?: string | null;
  source_reference?: string | null; source_record_id?: string | null;
  data_quality?: string | null;
  metadata_json?: Record<string, unknown> | null;
}

export interface MarketObsDTO {
  observation_id: string; market_venue: string; product: string;
  price: number; unit: string; currency: string;
  period_start_utc: string; period_end_utc: string;
  observed_at_utc?: string; source_system?: string; source_reference?: string;
  source_record_id?: string | null; metadata_json?: Record<string, unknown>;
  freshness?: string; quality_score?: number; research_only?: boolean;
  /** Stated by the server on the row (never inferred from a source name); older answers lack it. */
  simulated?: boolean;
}

export interface NormalizedMarketObsDTO extends MarketObsDTO {
  price_name?: string;
  hub: string;
  tenor: string;
  is_gas_price: boolean;
  price_gbp_mwh: number | null;
  /**
   * Backend-owned exact source-price evidence. These are the original domain
   * `normalized_view._source_price_fields` names plus the exact/provenance pair
   * (`price_gbp_mwh_exact`, `price_gbp_mwh_provenance`); `price_gbp_mwh` above is
   * the existing numeric normalized field. The web client renders these strings
   * verbatim and never parses them into a float or performs FX arithmetic.
   */
  price_gbp_mwh_exact?: string | null;
  price_gbp_mwh_provenance?: string | null;
  source_price_status?: string | null;
  source_price_exact?: string | null;
  source_price_raw?: string | null;
  source_price_volume_mwh_exact?: string | null;
  source_price_volume_raw?: string | null;
  source_price_volume_status?: string | null;
  source_price_provenance?: string | null;
  source_price_issue?: string | null;
  source_price_issue_detail?: string | null;
  source_price_source_system?: string | null;
  source_price_source_reference?: string | null;
  source_price_source_dataset?: string | null;
  price_float_provenance?: string | null;
  price_semantics?: string | null;
  executable_quote?: boolean | null;
}

export interface MarketSpreadDTO {
  spread_id: string; name: string; from_venue: string; to_venue: string;
  from_hub: string; to_hub: string; spread_eur_mwh: number; period: string;
}

export interface MarketContextProjectionDTO {
  projection: string;
  projection_version: string;
  as_of_utc: string;
  time_basis: Record<string, unknown>;
  active_context: Record<string, unknown>;
  slices: {
    market_observations: ProjectionSliceDTO<MarketObsDTO>;
    normalized_quotes: ProjectionSliceDTO<NormalizedMarketObsDTO>;
    quotes: ProjectionSliceDTO<MarketQuoteDTO>;
    intraday_opportunities: ProjectionSliceDTO<IntradayOpportunityDTO>;
    spreads: ProjectionSliceDTO<MarketSpreadDTO>;
    monitoring: ProjectionSliceDTO<MonitoringAlertDTO>;
    data_sources: ProjectionSliceDTO<SourceSystemDTO>;
  };
  warnings: string[];
  research_only: boolean;
  human_review_required: boolean;
}

export interface MarketContextQuery {
  gasDay?: string;
  product?: string;
  hub?: string;
}

/** The one price every screen shows for a hub and delivery period at one instant (P-08):
 * the freshest in-date tick or settlement, else the firm's mark, else the freshest held
 * (stated stale). `value`/`unit` in the hub's quotation, `value_mwh`/`unit_mwh` per MWh. */
export interface ResolvedPriceDTO {
  hub: string;
  period_start: string;
  period_end: string;
  side: "mid" | "bid" | "ask";
  value: number;
  unit: string;
  value_mwh: number;
  unit_mwh: string;
  kind: "live_tick" | "settlement" | "firm_mark" | "derived";
  source_system: string;
  as_of_utc: string | null;
  state: "current" | "late" | "stale";
  freshness_state: string;
  simulated: boolean;
  basis: string;
  reference: string;
}

export interface MarketQuoteDTO {
  quote_id: string; source_system: string; source_record_id?: string | null;
  venue: string; instrument_id: string; hub: string; product: string;
  delivery_start_utc: string; delivery_end_utc: string;
  bid_price?: number | null; ask_price?: number | null; last_price?: number | null;
  bid_quantity_mwh?: number | null; ask_quantity_mwh?: number | null;
  currency: string; unit: string; observed_at_utc: string; received_at_utc: string;
  source_reference: string; freshness: string; quality_score: number;
  simulated: boolean; metadata_json?: Record<string, unknown>;
  /** Session fields the feed carries (stored per MWh in the quote currency). */
  settlement_price?: number | null; prior_settlement_price?: number | null;
  /** The read instant and the quote's age then, against the source's declared cadence
   * (`stale_after_seconds`); `freshness_state` FRESH, STALE or UNKNOWN (never read as fresh). */
  as_of_utc?: string; age_seconds?: number | null;
  stale_after_seconds?: number | null; freshness_state?: string | null;
  /** The previous close of the same hub and tenor (the desk's daily closes; else the feed's
   * prior settlement, with no day), per MWh in the quote currency like the bid and ask. */
  close_price?: number | null; close_day?: string | null;
  close_kind?: "settlement" | "close" | "prior_settlement" | null;
  close_source_system?: string | null; close_simulated?: boolean | null;
  /** The one price every screen shows for this hub and delivery window now (P-08). */
  resolved_price?: ResolvedPriceDTO | null;
}

/**
 * One hourly bar of `GET /api/market/quotes/bars` (a row of `data`; application/market_bars.py).
 * The bars carry no currency or unit: they aggregate whatever the quotes stored, so a reader
 * takes the unit from the quote it compares against.
 */
export interface MarketQuoteBarDTO {
  bucket_utc: string;
  hub: string;
  product: string;
  source_system: string;
  low_price: number | null;
  high_price: number | null;
  avg_price: number | null;
  tick_count: number;
}

/** `meta` of the bars read: the envelope's, plus how the bars were computed. */
export type MarketQuoteBarsMeta = ApiMeta & {
  backend?: "timescaledb_cagg" | "sql_fallback" | string;
};

/** `meta.continuation` of a paged read (core/keyset_paging.py). */
export interface PageContinuationDTO {
  anchor_utc: string | null;
  limit: number;
  returned: number;
  has_more: boolean;
  cursor: string | null;
}

/** `meta` of `GET /api/market/quotes`. `latest_per_series` is present only on that read. */
export type MarketQuotesMeta = ApiMeta & {
  continuation?: PageContinuationDTO;
  latest_per_series?: { series_key: string[]; window_from_utc: string | null };
};

export interface ScreenOrderObservationDTO {
  order_observation_id: string; provider_id: string; venue: string;
  account_label: string; external_order_id: string; side: string; order_type: string;
  hub: string; product: string; contract_code: string;
  delivery_start_utc: string; delivery_end_utc: string;
  price: number; currency: string; unit: string; quantity_mwh: number;
  filled_quantity_mwh: number; remaining_quantity_mwh: number; status: string;
  observed_at_utc: string; source_system: string; source_reference: string;
  linked_strategy_id?: string | null; linked_resource_id?: string | null;
  research_only: boolean; human_review_required: boolean;
}

export interface FlowObsDTO {
  observation_id: string; point_id: string; point_name: string; direction: string;
  flow_mcm_d: number; period_start_utc: string; period_end_utc: string;
  observed_at_utc?: string; source_system?: string; source_reference?: string; freshness?: string;
}

export interface CapacityObsDTO {
  observation_id: string; point_id: string; point_name: string; direction: string;
  capacity_type: string; capacity_mcm_d: number; original_value?: number | null;
  original_unit?: string | null; period_start_utc: string; period_end_utc: string;
  observed_at_utc?: string; source_system?: string; source_reference?: string; freshness?: string;
}

export interface NativePhysicalObservationBaseDTO {
  observation_id: string;
  source_record_id: string;
  point_id: string;
  point_name: string;
  direction: string;
  period_start_utc: string;
  period_end_utc: string;
  observed_at_utc: string | null;
  source_system: "ENTSOG";
  operator_key: string | null;
  flow_status: string | null;
  period_type: string | null;
  source_reference: string;
  research_only: boolean;
  quantity_basis: "native";
  normalizer_version: "entsog-native-units-v1";
  native_rate_json: NativeRateDTO;
  raw_archive_id: string | null;
  payload_sha256: string | null;
  received_at_utc: string | null;
}

/** One projected native-unit ENTSOG physical flow observation. */
export interface NativeFlowObsDTO extends NativePhysicalObservationBaseDTO {
  kind: string;
}

/** One projected native-unit ENTSOG physical capacity observation. */
export interface NativeCapacityObsDTO extends NativePhysicalObservationBaseDTO {
  capacity_type: string;
}

export interface PriceConversionDTO {
  value: number;
  from_unit: string;
  converted: Record<string, number | null>;
  fx: Record<string, { rate: number; source?: string | null; fixing?: string; value_dates?: string[] }>;
  fx_fixing: {
    fixing_id: string; source_system: string; label: string; licensed: boolean;
    fixings_used: number; averaged: boolean;
  };
  factors: Record<string, number>;
}

export interface StorageObsDTO {
  observation_id: string; facility_id: string; facility_name: string;
  country?: string; inventory_twh: number | null; working_capacity_twh?: number | null;
  fill_pct: number | null; injection_twh_d?: number | null; withdrawal_twh_d?: number | null;
  period_start_utc?: string; period_end_utc?: string; observed_at_utc?: string;
  source_system?: string; source_reference?: string; freshness?: string;
}

export interface TodayPriceDTO extends TodayFigureDTO {
  hub: string;
  product: string;
  tenor: string;
  close_day: string;
  day_change: number | null;
  day_change_vs: string | null;
  resolved_price?: ResolvedPriceDTO | null;
}

/** A close on Today's market row: the hub's own quotation, its day change and 30 closes. */
export interface TodayMarketFigureDTO extends TodayFigureDTO {
  hub: string;
  product: string;
  tenor: "day-ahead" | "month-ahead";
  close_day: string;
  day_change: number | null;
  series: { day: string; value: number }[];
  /** Month-ahead only: the one price every screen shows for the front month (P-08). */
  resolved_price?: ResolvedPriceDTO | null;
}

/** A front-month spread against TTF in EUR/MWh, with the route cost or why it is not given. */
export interface TodaySpreadDTO extends TodayFigureDTO {
  pair: string;
  product: string;
  fx: { base: string; quote: string; rate: number; [extra: string]: unknown } | null;
  route_cost: {
    value: number | null;
    unit: string;
    verdict: "in_the_money" | "out_of_the_money" | null;
    /** The flow the cost is priced for: cheaper hub to dearer hub, as Research > Spreads. */
    from?: string;
    to?: string;
    /** The spread's absolute value less the route cost. */
    net?: number;
    via?: string[];
    reason?: string;
    /** The capacity product the cost is priced on (MONTHLY for the front month): the
     * marginal cost, with the flow charges and the yearly capacity sunk beside it. */
    product?: string;
    marginal?: MarginalRouteCostDTO;
  };
}

/** Design basis 2, E.2 row 1: my market. */
export interface TodayMarketDTO {
  hubs: {
    hub: string;
    day_ahead: TodayMarketFigureDTO | null;
    front_month: TodayMarketFigureDTO | null;
    empty: TodayEmptyDTO | null;
  }[];
  spreads: (TodaySpreadDTO | { pair: string; empty: TodayEmptyDTO })[];
  series_days: number;
}

/** NEWS-1: one sentence of a news note with the ids of the evidence lines it rests on. */
export interface NewsNoteSentenceDTO {
  text: string;
  cites: string[];
}

/** One evidence line a note cites: a news item (`N1`...) or one of the platform's figures (`F1`...). */
export interface NewsCitationDTO {
  id: string;
  kind: string;
  text: string;
  item_id?: string;
  url?: string | null;
  publisher?: string;
  source_id?: string;
  published_at_utc?: string | null;
  book_id?: string | null;
  message_id?: string;
}

/** "What this means for my book": the rule note always, the model's only when grounded and labelled. */
export interface NewsNoteDTO {
  item_id?: string;
  basis: "rule" | "model";
  label: string | null;
  sentences: NewsNoteSentenceDTO[];
  rule_sentences: NewsNoteSentenceDTO[];
  citations: NewsCitationDTO[];
  ai: { status: "off" | "used" | "refused" | "unavailable"; check: string | null; flags: unknown[]; prompt_version: string | null };
  advisory: string;
}

/** One exposure of the caller's book a news item touches, with why. */
export interface NewsMatchDTO {
  kind: "contract" | "cargo" | "nomination";
  ref: string;
  book_id: string | null;
  label: string;
  role: "trader" | "lng" | "scheduler";
  reason: string;
  basis: string;
  weight: number;
  figure: string;
  source: string;
}

/** One item from a registered public source (`GET /api/news`). */
export interface NewsItemDTO {
  item_id: string;
  source_id: string;
  source_title: string;
  publisher: string;
  url: string | null;
  title: string;
  summary: string;
  language: string;
  published_at_utc: string | null;
  retrieved_at_utc: string | null;
  licence_note: string;
  event_types: string[];
  entities: { entity_id: string; kind: string; name: string; country: string; hubs: string[] }[];
  hubs: string[];
  countries: string[];
  capacity_change: boolean;
  linked_event_key: string | null;
  revision: number;
  first_seen_at_utc: string | null;
  relevance: { score: number; matches: number; roles: string[]; reasons: string[] };
  book_hidden: boolean;
  /** The desk category the server assigned from the item's own evidence (NEWS-2). */
  category: NewsCategory;
  categories_secondary?: NewsCategory[];
  category_evidence?: string[];
  /** A REMIT message's state (or the one a feed item is linked to), as the outage list computes it. */
  outage?: NewsOutageDTO | null;
}

export type NewsCategory =
  | "outage_unplanned" | "outage_planned" | "outage_unspecified"
  | "supply" | "demand" | "storage" | "policy" | "geopolitical" | "market" | "other";

export interface NewsOutageDTO {
  status: "active" | "scheduled" | "ended" | "withdrawn";
  start_utc: string | null;
  end_utc: string | null;
  event_type: string;
  asset_type: string | null;
  unit: string | null;
  technical_capacity: number | null;
  unavailable_capacity: number | null;
  unavailable_gwh_d: number | null;
  unavailable_mcm_d: number | null;
}

/** `GET /api/news/{item_id}`: the item, its source, what it touches and the cited rule note. */
export interface NewsItemDetailDTO extends NewsItemDTO {
  source: NewsSourceDTO | null;
  linked_exposures: NewsMatchDTO[];
  related: { item_id: string; title: string; publisher: string; published_at_utc: string | null; url: string | null }[];
  note: NewsNoteDTO;
}

export interface NewsFilterInput {
  hub?: string;
  country?: string;
  type?: string;
  source?: string;
  mine?: boolean;
  /** Desk categories wanted (`outage` stands for all three outage kinds); empty or absent: all. */
  category?: string[];
  order?: "relevance" | "time";
  limit?: number;
}

/** A market-data licence the firm holds; licensed data scopes are granted against it. */
export interface MarketDataLicenceInput {
  vendor: string;
  source_family: string;
  licence_type: "ENTERPRISE" | "SITE" | "NAMED_USER";
  licensed_use: "DISPLAY" | "NON_DISPLAY" | "DISPLAY_AND_NON_DISPLAY";
  valid_from: string;
  valid_to?: string | null;
  offices?: string[];
  seats?: number | null;
  contract_reference?: string;
  notes?: string;
}

export interface MarketDataLicenceDTO extends MarketDataLicenceInput {
  licence_id: string;
  active: boolean;
  holders: { principal_id: string; display_name: string; office: string | null }[];
  seats_used: number | null;
  updated_by: string;
  updated_at_utc: string;
  /** Recorded use of the licence's source family over 30 days (GOV-1, P6). */
  usage_30d?: { principals: number; reads: number; exports: number; last_read_utc: string | null };
}

export interface BookPriceDTO {
  price: number;
  currency: string;
  unit: string;
  simulated: boolean;
  observed_at_utc?: string | null;
}

/** One forward day of the balance (GET /api/fundamentals/forward-balance), GWh/d. */
export interface ForwardBalanceDayDTO {
  day: string;
  horizon_days: number;
  demand_gwh_d: number;
  demand_error_gwh_d: number | null;
  demand_normal_gwh_d: number | null;
  hdd_normal: number;
  hdd_change: number;
  norway_gwh_d: number;
  norway_normal_gwh_d: number | null;
  norway_outage_gwh_d: number;
  lng_gwh_d: number;
  lng_normal_gwh_d: number | null;
  storage_gwh_d: number;
  storage_normal_gwh_d: number | null;
  gap_gwh_d: number;
  inventory_twh: number | null;
  fill_pct: number | null;
  band_low_pct: number | null;
  band_high_pct: number | null;
  band_mean_pct: number | null;
  methods: Record<string, string>;
  flags: string[];
}

export interface ForwardBalanceMonthDTO {
  month: string;
  days: number;
  demand_gwh_d: number;
  demand_error_gwh_d: number | null;
  /** `backtest_mae` (the rule's own backtest) or `weather_spread_no_backtest`. */
  demand_error_basis: string | null;
  hdd_normal: number;
  hdd_normal_std: number;
  hdd_years: number;
  hdd_change: number;
  norway_gwh_d: number;
  norway_outage_gwh_d: number;
  lng_gwh_d: number;
  storage_gwh_d: number;
  gap_gwh_d: number;
  inventory_twh_end: number | null;
  fill_pct_end: number | null;
  band_low_pct: number | null;
  band_high_pct: number | null;
  band_mean_pct: number | null;
  methods: Record<string, string>;
}

export interface ForwardBalanceLineDTO {
  id: "demand" | "norway" | "lng" | "storage" | "weather_normal";
  source: string;
  as_of: string | null;
  /** The weakest input's class: observed, scheduled, forecast, assumption, manual or simulated. */
  class: string;
  inputs: string[];
  note?: string;
}

export interface ForwardBalanceBacktestRowDTO {
  horizon_days: number;
  n: number;
  mae_gwh_d: number | null;
  mape_pct: number | null;
  bias_gwh_d: number | null;
}

export interface ForwardBalanceDTO {
  hub: string;
  unit: string;
  as_of: string | null;
  simulated: boolean;
  headline: {
    direction: "tighter" | "looser" | "about_normal";
    gwh_d: number;
    signed_gwh_d: number;
    window: { from: string; to: string; days: number };
    main_driver: "demand" | "norway" | "lng";
    contributions_gwh_d: Record<"demand" | "norway" | "lng", number>;
    norway_outage_gwh_d: number;
  } | null;
  daily: ForwardBalanceDayDTO[];
  monthly: ForwardBalanceMonthDTO[];
  lines: ForwardBalanceLineDTO[];
  demand_model: { a_gwh_d: number; b_gwh_d_per_hdd: number; r2: number; months: number; residual_std_gwh_d: number; fitted_from: string | null; fitted_to: string | null } | null;
  backtest: {
    daily: { origins: number; from: string | null; to: string; horizons: ForwardBalanceBacktestRowDTO[]; method: string };
    monthly: { n: number; mae_gwh_d: number | null; method: string; months: { month: string; predicted_gwh_d: number; actual_gwh_d: number; error_gwh_d: number }[] };
  };
  storage: {
    fill_pct: number | null;
    as_of: string | null;
    band_label: string | null;
    target: { pct: number; deadline: string; implied_fill_pct: number | null; within_horizon: boolean; gap_pts: number | null } | null;
  };
  overridden: string[];
  what_if: { temperature_shift_c: number; norway_gwh_d: number | null; lng_gwh_d: number | null; added_outage: { line: string; gwh_d: number; from: string; to: string | null } | null };
  outages_applied: number;
  forward_curve: { hub: string; for_reference_only: boolean; months: { hub: string; month: string; price: number; method: string; source: string; simulated?: boolean }[] };
  weather_reference: { attribution: string; licence: string; months: { from: string; to: string } };
  zone_note: string;
  not_a_price_forecast: string;
}

export interface ForwardBalanceQuery {
  temperature_shift_c?: number;
  norway_gwh_d?: number;
  lng_gwh_d?: number;
  outage_line?: "norway" | "lng";
  outage_gwh_d?: number;
  outage_from?: string;
  outage_to?: string;
  /** Today's headline read: no backtest. */
  summary?: boolean;
}

/** One live or upcoming gas facility outage from a REMIT urgent market message. */
export interface OutageEventDTO {
  event_id: string;
  version: number | null;
  facility_id: string;
  facility_name: string;
  asset_type: string;
  event_type: string;
  status: string;
  start_utc: string;
  end_utc: string | null;
  published_at_utc: string | null;
  balancing_zone: string;
  unit: string;
  unavailable_capacity: number | null;
  /**
   * Capacity removed in mcm/d; null when the message gives no volume figure (an outage in
   * GWh/d). Unknown, never 0: show "unknown", or use `unavailable_gwh_d`/`unavailable_capacity`.
   */
  capacity_impact_mcm_d: number | null;
  description: string;
  market_participant: string;
  /** The daily figure through the unit authority; null where the message has none. */
  unavailable_gwh_d?: number | null;
  /** How the daily figure was made (`per_day`, `per_hour_x_24h`, `unconverted:<reason>`). */
  daily_basis?: string;
  direction?: string;
  source_system?: string;
  source_reference?: string;
  /** True for the demo desk's invented messages (rule 17: never read as a real outage). */
  simulated?: boolean;
  attribution?: string;
  /** With `grouped=true`: every message of the event, its operators and how many. */
  messages?: string[];
  operators?: string[];
  message_count?: number;
}

export interface ForwardCurvePointDTO {
  hub: string;
  month: string;
  /** null for a month no quote prices (`method` "not_available"). */
  price: number | null;
  /** "quoted", "derived", "front" (balance of month) or "not_available". */
  method: string;
  /** How the point was obtained, in words: "quoted", "derived from Q1-27", "not available". */
  basis?: string;
  source: string;
  /** The quote's trade date and its age in days against the hub's curve as-of. */
  as_of?: string | null;
  age_days?: number | null;
  warning: string | null;
  /** The price rests on a simulated quote: never a market price (newer servers). */
  simulated?: boolean;
}

export interface SpreadSeriesDTO {
  hub: string;
  tenor: string;
  source_system: string;
  currency: string;
  unit: string;
  first: string;
  last: string;
  days: number;
  simulated: boolean;
}

export interface SpreadLegInputDTO {
  hub: string;
  tenor: string;
  source_system?: string | null;
  weight: number;
}

export interface SpreadRuleInputDTO {
  kind: "zscore" | "threshold";
  lookback: number;
  entry_z: number;
  exit_z: number;
  low?: number | null;
  high?: number | null;
  volume_mwh_per_day: number;
  cost_per_mwh: number;
}

export interface SpreadPointDTO {
  date: string;
  legs: number[];
  spread: number;
  zscore: number | null;
  position: number;
  pnl: number;
  cumulative_pnl: number;
}

export interface SpreadTradeDTO {
  opened: string;
  closed: string | null;
  direction: "long" | "short";
  entry_spread: number;
  exit_spread: number | null;
  pnl: number;
}

export interface SpreadAnalysisDTO {
  labels: string[];
  weights: number[];
  rule: Record<string, unknown>;
  unit: string;
  points: SpreadPointDTO[];
  statistics: Record<string, number | null>;
  trades: SpreadTradeDTO[];
  metrics: Record<string, number | null>;
  limitations: string[];
  analysis_hash: string;
}

/** LNG-4: a REMIT message linked to a pipeline supply. */
export interface PipelineOutageLinkDTO {
  link_id: string;
  supply_id: string;
  message_id: string;
  version: number;
  event_status: string;
  asset_name: string;
  asset_eic: string;
  matched_on: "asset_eic" | "asset_name" | "gie_facility_eic";
  dependency: Record<string, unknown>;
  why: string;
  fraction: number | null;
  curtailed: [string, number][];
  curtailed_mwh: number;
  status: "applied" | "unsized" | "withdrawn" | "ended";
  event_id: string | null;
  first_linked_at_utc: string;
  updated_at_utc: string;
}

/** LNG-4: a pipeline supply's REMIT links and the curtailment the valuation reads. */
export interface PipelineOutageSupplyDTO {
  supply_id: string;
  label: string;
  outage_mode: "auto" | "manual";
  links: PipelineOutageLinkDTO[];
  effective: [string, number][];
  effective_source: Record<string, string>;
}

export interface PipelineOutageLinksDTO extends PipelineOutageSupplyDTO {
  book_id: string;
  depends_on: Record<string, unknown>[];
  entered_by_hand: [string, number][];
  advisory: string;
}

/**
 * One persisted ECMWF forecast-grid reading at a single instant.
 *
 * Mirrors `ForecastPointReading` in the backend contract. Timestamps are the
 * backend's explicit-UTC ISO-8601 strings, not local times, and the two hashes
 * are the stored sha256 provenance. This is transport data only: no client
 * aggregation, persistence or inferred station identity belongs here.
 */
export interface ForecastPointReadingDTO {
  observation_id: string;
  point_id: string;
  series_id: string;
  entity_id: string;
  source_system: "ECMWF_OPEN_DATA";
  provider: "ECMWF";
  model: string;
  run_id: string;
  issued_at_utc: string;
  valid_at_utc: string;
  available_at_utc: string;
  temperature_c: number;
  unit: "degC";
  raw_grib_sha256: string;
  record_content_sha256: string;
  requested_latitude: number;
  requested_longitude: number;
  grid_latitude: number;
  grid_longitude: number;
}

/**
 * Envelope metadata for the research-only forecast surface.
 *
 * `research_only` is the literal `true` the backend emits; the attribution and
 * warnings are part of the answer, not decoration, so callers keep the whole
 * meta object rather than narrowing it to the data array.
 */
export interface ForecastReadMetaDTO {
  research_only: true;
  source_references: string[];
  warnings: string[];
  attribution: string;
  point_kind: "FORECAST_GRID_POINT";
}

/** Bounded forecast-grid response envelope (`GET /api/weather/forecasts`). */
export interface ForecastReadEnvelopeDTO {
  data: ForecastPointReadingDTO[];
  meta: ForecastReadMetaDTO;
}

/**
 * Explicit forecast query. Every field is required: the client never fills in
 * a default region, an implicit "now", or a zero limit on the caller's behalf.
 */
export interface FetchWeatherForecastsOptions {
  seriesIds: string[];
  entityIds: string[];
  /** Explicit UTC instant whose issued/available vintages may be selected. */
  predictionOrigin: string;
  /** Inclusive lower bound of the half-open valid-at window. */
  validFrom: string;
  /** Exclusive upper bound of the half-open valid-at window. */
  validTo: string;
  /** Maximum rows the backend may return, from 1 through 256. */
  limit: number;
  signal?: AbortSignal;
}
