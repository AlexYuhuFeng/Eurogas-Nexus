/**
 * Wire types for the institutional quantitative engines surfaced inside existing desk panels:
 * - LNG Multi-Cargo Fleet MILP & Switching Price Frontier (`POST /api/lng/milp/optimize`)
 * - Storage Extrinsic Valuation & Greeks (`POST /api/optimization/storage-extrinsic`)
 * - Daily P&L Attribution (`POST /api/portfolio/pnl-explain`)
 * - Clearinghouse IM/VM Margin Stress (`POST /api/portfolio/margin-stress`)
 * - Cross-Border ITP Bilateral Flow Reconciliation (`POST /api/fundamentals/itp-reconcile`)
 *
 * Strictly advisory (`AGENTS.md` Rule 8): never submits orders, books capacity, or nominates.
 */

/** Mirrors `LngMilpCargoBody` (`extra="forbid"`: an unknown key is a 422). */
export interface LngMilpCargoInputDTO {
  cargo_id: string;
  loaded_energy_mwh: number;
  daily_boil_off_rate?: number;
  demurrage_eur_per_day?: number;
  laytime_days?: number;
  divertible?: boolean;
  current_terminal_id?: string | null;
  fob_cost_eur_mwh?: number;
}

/** Mirrors `LngMilpTerminalBody`. */
export interface LngMilpTerminalInputDTO {
  terminal_id: string;
  hub: string;
  hub_price_eur_mwh: number;
  regas_tariff_eur_mwh: number;
  tank_capacity_mwh: number;
  initial_tank_mwh: number;
  max_sendout_mwh_per_day: number;
  berth_turnaround_days?: number;
  heel_min_mwh?: number;
  available_arrival_days?: number[] | null;
}

/** Mirrors `LngMilpVoyageOptionBody`. */
export interface LngMilpVoyageOptionDTO {
  cargo_id: string;
  terminal_id: string;
  speed_mode?: "eco" | "normal" | "fast";
  voyage_days: number;
  voyage_cost_eur: number;
  speed_knots?: number | null;
  extra_boil_off_rate_per_day?: number;
}

export interface LngMilpOptimizeRequestDTO {
  cargoes: LngMilpCargoInputDTO[];
  terminals: LngMilpTerminalInputDTO[];
  voyage_options: LngMilpVoyageOptionDTO[];
  horizon_days?: number;
  max_anchorage_wait_days?: number;
  must_deliver_all?: boolean;
  eur_usd_fx?: number;
  /** Field paths the trader typed or overrode (`terminals[GATE].regas_tariff_eur_mwh`). */
  hand_entered?: string[];
}

export type LngMilpTerminalInputName =
  | "hub_price_eur_mwh"
  | "regas_tariff_eur_mwh"
  | "tank_capacity_mwh"
  | "initial_tank_mwh"
  | "max_sendout_mwh_per_day";

/** held: a record; indicative: held but not executable or not reviewed; missing: type it. */
export type LngMilpInputBasis = "held" | "indicative" | "missing";

/** One terminal input as the product holds it (`GET /api/lng/milp/terminal-inputs`). */
export interface LngMilpHeldInputDTO {
  value: number | null;
  unit: string;
  basis: LngMilpInputBasis;
  source: string | null;
  as_of: string | null;
  /** Why the product holds no value; null when it does. */
  reason: string | null;
  detail: Record<string, unknown>;
}

/** The sixth input is a list of gas-day offsets, not a number: its name is `available_arrival_days`. */
export type LngMilpArrivalDaysName = "available_arrival_days";

/** One gas day of the horizon as the sea forecast at the terminal's approach judges it. */
export interface LngMilpArrivalDayDTO {
  /** Offset from the gas day that contains `as_of`. */
  day: number;
  gas_day: string;
  /** `not_forecast`: no stored forecast reaches the day; it stays open and is not assessed. */
  status: "open" | "closed" | "not_forecast";
  closed: boolean;
  wind_max_kn: number | null;
  wave_max_m: number | null;
  /** `land_cell`: the wave model has no value at the point (land): judged on wind alone. */
  wave_state: "assessed" | "land_cell" | "not_stored" | null;
  reason: string | null;
  run_issued_at_utc: string | null;
  steps_h: [number, number] | null;
  steps_used: number;
  grid_cell: { latitude: number | null; longitude: number | null; distance_km: number | null } | null;
}

export interface LngMilpArrivalDaysDetailDTO {
  horizon_days: number;
  limits: {
    wind_kn: number;
    wave_hs_m: number;
    /** `firm`: the firm's own limits for the terminal; `default_assumption`: not the terminal's rule. */
    basis: "firm" | "default_assumption";
    basis_text: string;
    source: string | null;
    as_of: string | null;
  };
  position: { latitude: number; longitude: number; source: string; point_id: string };
  days: LngMilpArrivalDayDTO[];
  closed_days: number[];
  not_forecast_days: number[];
  /** CC-BY-4.0 attribution that travels with every value taken from ECMWF Open Data. */
  attribution: string;
  modification_notice: string;
}

/** The days open for berthing (`value`), with the sea forecast behind each day in `detail`. */
export interface LngMilpHeldArrivalDaysDTO {
  value: number[] | null;
  unit: string;
  basis: LngMilpInputBasis;
  source: string | null;
  as_of: string | null;
  reason: string | null;
  detail: LngMilpArrivalDaysDetailDTO | Record<string, never>;
}

export interface LngMilpHeldTerminalDTO {
  terminal_id: string;
  name: string;
  hub: string;
  country: string | null;
  inputs: Record<LngMilpTerminalInputName, LngMilpHeldInputDTO> & {
    available_arrival_days: LngMilpHeldArrivalDaysDTO;
  };
}

export interface LngMilpTerminalInputsDTO {
  as_of: string;
  arrival_month: string;
  cargo_mwh: number;
  horizon_days: number;
  terminals: LngMilpHeldTerminalDTO[];
  notes: string[];
}

export interface LngMilpAssignmentDTO {
  cargo_id: string;
  terminal_id: string;
  hub: string;
  speed_mode: string;
  voyage_days: number;
  berth_day: number;
  anchorage_wait_days: number;
  loaded_energy_mwh: number;
  delivered_energy_mwh: number;
  boil_off_lost_mwh: number;
  voyage_cost_eur: number;
  demurrage_cost_eur: number;
  regas_cost_eur: number;
  gross_revenue_eur: number;
  net_margin_eur: number;
  netback_eur_mwh: number;
  carbon_cost_eur: number;
}

export interface LngMilpSwitchingPriceDTO {
  cargo_id: string;
  base_terminal_id: string;
  base_hub: string;
  base_hub_price_eur_mwh: number;
  alternative_terminal_id: string;
  alternative_hub: string;
  alternative_hub_price_eur_mwh: number;
  alternative_speed_mode: string;
  /** Alternative hub price at which the cargo switches. */
  switching_price_eur_mwh: number;
  switching_price_usd_mmbtu: number;
  /** Switching price minus the base hub price. */
  switching_spread_eur_mwh: number;
  /** Switching price minus the alternative hub's current price. */
  distance_to_switch_eur_mwh: number;
  delivered_energy_alt_mwh: number;
  boil_off_delta_mwh: number;
}

export interface LngMilpTerminalScheduleDTO {
  terminal_id: string;
  hub: string;
  daily_unload_mwh: number[];
  daily_sendout_mwh: number[];
  daily_ending_tank_mwh: number[];
  peak_tank_utilization_pct: number;
}

export interface LngMilpOptimizeResultDTO {
  feasible: boolean;
  status: string;
  total_portfolio_margin_eur: number;
  total_loaded_mwh: number;
  total_delivered_mwh: number;
  total_boil_off_lost_mwh: number;
  assignments: LngMilpAssignmentDTO[];
  terminal_schedules: LngMilpTerminalScheduleDTO[];
  switching_prices: LngMilpSwitchingPriceDTO[];
  solve_ms: number;
  solver_backend: string;
  best_bound_eur: number | null;
  mip_gap: number | null;
  /** Field paths of the request that were typed or overridden (rule 19). */
  inputs_entered_by_hand: string[];
}

export interface StorageRatchetSegmentDTO {
  inventory_mwh: number;
  max_injection_mwh: number;
  max_withdrawal_mwh: number;
}

export interface StorageExtrinsicRequestDTO {
  facility: {
    initial_inventory_mwh: number;
    minimum_inventory_mwh: number;
    maximum_inventory_mwh: number;
    maximum_injection_mwh: number;
    maximum_withdrawal_mwh: number;
    injection_efficiency?: number;
    withdrawal_efficiency?: number;
    injection_cost_gbp_mwh?: number;
    withdrawal_cost_gbp_mwh?: number;
    terminal_inventory_mwh?: number | null;
    ratchet_segments?: StorageRatchetSegmentDTO[];
  };
  periods: Array<{
    period_id: string;
    market_price_gbp_mwh: number;
  }>;
  curve_params?: {
    short_vol?: number;
    long_vol?: number;
    mean_reversion?: number;
    correlation?: number;
    dt_years?: number;
    discount_rate?: number;
  };
  lsmc_paths?: number;
  rolling_intrinsic_paths?: number;
  inventory_grid_points?: number;
  seed?: number;
  decision_context?: "SANDBOX_SCENARIO" | "RUNTIME_DECISION";
  currency?: string | null;
}

export interface StorageExtrinsicDeltaHedgeDTO {
  period_id: string;
  net_sell_mwh: number;
}

/** Money fields are in the run's `currency` (the `_gbp` suffix is historical); `currency` is
 * null when the request stated none, with `currency_note` saying so. */
export interface StorageExtrinsicResultDTO {
  intrinsic_value_gbp: number;
  rolling_intrinsic_value_gbp: number;
  lsmc_total_value_gbp: number;
  extrinsic_rolling_intrinsic_gbp: number;
  extrinsic_lsmc_gbp: number;
  extrinsic_value_gbp: number;
  total_value_gbp: number;
  extrinsic_share_pct: number;
  delta_hedge_mwh: StorageExtrinsicDeltaHedgeDTO[];
  path_value_p10_gbp: number;
  path_value_p50_gbp: number;
  path_value_p90_gbp: number;
  lsmc_paths: number;
  rolling_intrinsic_paths: number;
  inventory_grid_points: number;
  solve_ms: number;
  rolling_intrinsic_p10_gbp: number;
  rolling_intrinsic_p50_gbp: number;
  rolling_intrinsic_p90_gbp: number;
  rolling_intrinsic_std_error_gbp: number;
  lsmc_p10_gbp: number;
  lsmc_p50_gbp: number;
  lsmc_p90_gbp: number;
  lsmc_std_error_gbp: number;
  lsmc_zero_vol_value_gbp: number;
  lsmc_converged: boolean;
  lsmc_grid_aligned: boolean;
  lsmc_inventory_levels: number;
  headline_method: string;
  method: string;
  currency: string | null;
  currency_note: string;
}

export interface PnlExplainRequestDTO {
  reporting_currency?: string;
  prior_positions: Array<{
    hub: string;
    tenor: string;
    net_mwh: number;
    currency?: string;
    book_id?: string | null;
    gamma?: number | null;
    theta_daily?: number | null;
  }>;
  prior_prices: Record<string, number>;
  today_prices: Record<string, number>;
  prior_fx?: Record<string, number>;
  today_fx?: Record<string, number>;
  new_trades?: Array<{
    hub: string;
    tenor: string;
    signed_mwh: number;
    trade_price: number;
    currency?: string;
    book_id?: string | null;
  }>;
  imbalances?: Array<{
    hub: string;
    imbalance_mwh: number;
    cashout_price: number;
    reference_price: number;
    currency?: string;
  }>;
  actual_total_pnl?: number | null;
}

export interface PnlExplainHubDTO {
  curve_parallel_shift_pnl: number;
  curve_slope_twist_pnl: number;
  gamma_convexity_pnl: number;
  time_roll_pnl: number;
  fx_revaluation_pnl: number;
  fx_cross_term_pnl: number;
  new_trades_pnl: number;
  physical_imbalance_pnl: number;
  total_explained_pnl: number;
}

export interface PnlExplainResultDTO {
  reporting_currency: string;
  total_pnl: number;
  new_trades_pnl: number;
  curve_parallel_shift_pnl: number;
  curve_slope_twist_pnl: number;
  gamma_convexity_pnl: number;
  time_roll_pnl: number;
  fx_revaluation_pnl: number;
  fx_cross_term_pnl: number;
  physical_imbalance_pnl: number;
  explained_pnl: number;
  unexplained_residual_pnl: number;
  unexplained_share_pct: number;
  by_hub: Record<string, PnlExplainHubDTO>;
}

export interface MarginStressRequestDTO {
  reporting_currency?: string;
  positions: Array<{
    ccp?: string;
    hub: string;
    tenor: string;
    net_mwh: number;
    mark_price: number;
    daily_vol_pct?: number;
  }>;
  posted_collateral: number;
  available_liquidity: number;
}

export interface MarginStressScenarioDTO {
  scenario: string;
  price_shock_pct: number;
  im_multiplier: number;
  stressed_im: number;
  variation_margin_pnl: number;
  variation_margin_call: number;
  gross_margin_requirement: number;
  net_cash_call: number;
  liquidity_headroom: number;
  status: MarginStressStatus;
}

export type MarginStressStatus = "ADEQUATE" | "WATCH" | "BREACH";

export interface MarginStressResultDTO {
  reporting_currency: string;
  baseline_im: number;
  baseline_im_by_ccp: Record<string, number>;
  posted_collateral: number;
  available_liquidity: number;
  worst_case_scenario: string;
  worst_case_net_call: number;
  worst_case_headroom: number;
  liquidity_coverage_ratio: number | null;
  overall_status: MarginStressStatus;
  scenarios: MarginStressScenarioDTO[];
}

export interface ItpReconcileRequestDTO {
  edges: Array<{
    edge_id: string;
    display_name?: string;
    from_zone: string;
    to_zone: string;
    gas_quality?: string;
    corridor?: string;
    strategy?: string;
    channels: Array<{
      point_key: string;
      operator_key: string;
      direction_key: string;
    }>;
    max_discrepancy_pct?: number;
  }>;
  records: Array<{
    point_key: string;
    operator_key: string;
    direction_key: string;
    gas_day: string;
    value_gwh_d: number;
  }>;
  start_day?: string;
  end_day?: string;
  strict?: boolean;
}

export interface ItpReconciledEdgeDayDTO {
  gas_day: string;
  edge_id: string;
  display_name: string;
  gas_quality: string;
  corridor: string;
  strategy: string;
  reconciled_gwh_d: number | null;
  reporting_channels: number;
  expected_channels: number;
  /** The reporting channels' values, keyed `operator:direction`. */
  channel_values: Record<string, number>;
  bilateral_discrepancy_pct: number | null;
  discrepancy_alert: boolean;
}

export interface ItpReconcileResultDTO {
  rows: ItpReconciledEdgeDayDTO[];
  count: number;
}
