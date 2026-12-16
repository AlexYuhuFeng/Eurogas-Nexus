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

export interface LngMilpCargoInputDTO {
  cargo_id: string;
  vessel_name?: string;
  loaded_volume_mwh: number;
  boil_off_rate_per_day?: number;
  charter_rate_eur_per_day?: number;
  demurrage_rate_eur_per_day?: number;
  fob_cost_eur_mwh?: number;
}

export interface LngMilpTerminalInputDTO {
  terminal_id: string;
  hub: string;
  hub_price_eur_mwh: number;
  regas_tariff_eur_mwh?: number;
  tank_capacity_mwh: number;
  initial_tank_mwh?: number;
  max_sendout_mwh_per_day: number;
  berth_turnaround_days?: number;
  heel_min_mwh?: number;
  available_arrival_days?: number[] | null;
}

export interface LngMilpVoyageOptionDTO {
  cargo_id: string;
  terminal_id: string;
  speed_knots: number;
  sailing_days: number;
  arrival_day: number;
  fuel_cost_eur: number;
  canal_toll_eur?: number;
  port_fee_eur?: number;
  carbon_cost_eur?: number;
}

export interface LngMilpOptimizeRequestDTO {
  cargoes: LngMilpCargoInputDTO[];
  terminals: LngMilpTerminalInputDTO[];
  voyage_options: LngMilpVoyageOptionDTO[];
  horizon_days?: number;
  max_anchorage_wait_days?: number;
  must_deliver_all?: boolean;
  eur_usd_fx?: number;
}

export interface LngMilpAssignmentDTO {
  cargo_id: string;
  terminal_id: string;
  hub: string;
  speed_knots: number;
  sailing_days: number;
  arrival_day: number;
  wait_days: number;
  discharge_day: number;
  loaded_mwh: number;
  delivered_mwh: number;
  boil_off_mwh: number;
  revenue_eur: number;
  freight_fuel_canal_eur: number;
  charter_cost_eur: number;
  demurrage_cost_eur: number;
  regas_cost_eur: number;
  fob_cost_eur: number;
  carbon_cost_eur?: number;
  net_margin_eur: number;
  netback_eur_mwh: number;
}

export interface LngMilpSwitchingPriceDTO {
  cargo_id: string;
  from_terminal: string;
  to_terminal: string;
  from_hub: string;
  to_hub: string;
  from_netback_eur_mwh: number;
  to_netback_eur_mwh: number;
  current_hub_spread_eur_mwh: number;
  breakeven_spread_eur_mwh: number;
  breakeven_spread_usd_mmbtu: number;
  diversion_advantage_eur: number;
  recommended_destination: string;
}

export interface LngMilpOptimizeResultDTO {
  status: string;
  solver: string;
  objective_net_margin_eur: number;
  total_delivered_mwh: number;
  total_boil_off_mwh: number;
  total_demurrage_eur: number;
  assignments: LngMilpAssignmentDTO[];
  switching_prices: LngMilpSwitchingPriceDTO[];
  best_bound_eur?: number | null;
  mip_gap?: number | null;
  human_review_required: boolean;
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
    ratchet_segments?: Array<Record<string, unknown>>;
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

export interface StorageExtrinsicResultDTO {
  status?: string;
  intrinsic_value: number;
  rolling_intrinsic_value: number;
  lsmc_value: number | null;
  extrinsic_value_ri: number;
  extrinsic_value_lsmc: number | null;
  total_value_ri?: number;
  total_value_lsmc?: number | null;
  currency?: string;
  n_paths?: number;
  deltas_by_period?: Record<string, number>;
  gammas_by_period?: Record<string, number>;
  human_review_required?: boolean;
}

export interface PnlExplainRequestDTO {
  reporting_currency?: string;
  prior_positions: Array<{
    hub: string;
    tenor: string;
    net_mwh: number;
    currency?: string;
  }>;
  prior_prices: Record<string, number>;
  today_prices: Record<string, number>;
  prior_fx?: Record<string, number>;
  today_fx?: Record<string, number>;
  new_trades?: Array<{
    hub: string;
    tenor: string;
    quantity_mwh: number;
    trade_price: number;
    currency?: string;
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

export interface PnlExplainResultDTO {
  reporting_currency: string;
  curve_parallel_pnl: number;
  curve_slope_pnl: number;
  curve_total_pnl: number;
  new_trades_pnl: number;
  fx_pnl: number;
  imbalance_pnl: number;
  explained_total_pnl: number;
  actual_total_pnl: number | null;
  unexplained_residual_pnl: number | null;
  human_review_required?: boolean;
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
  status: string;
}

export interface MarginStressResultDTO {
  reporting_currency: string;
  baseline_im: number;
  posted_collateral: number;
  available_liquidity: number;
  worst_case_net_cash_call: number;
  worst_case_status: string;
  scenarios: MarginStressScenarioDTO[];
  human_review_required?: boolean;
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
  reconciled_gwh_d: number | null;
  reporting_channels: number;
  expected_channels: number;
  bilateral_discrepancy_pct: number | null;
  discrepancy_alert: boolean;
}

export interface ItpReconcileResultDTO {
  reconciled_days: ItpReconciledEdgeDayDTO[];
  alert_count?: number;
  corridor_totals?: Record<string, number>;
  gas_quality_totals?: Record<string, number>;
}
