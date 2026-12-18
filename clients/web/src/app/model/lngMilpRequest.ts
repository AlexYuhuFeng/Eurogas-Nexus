/**
 * The request the Cargo board's MILP panel sends to `POST /api/lng/milp/optimize`.
 *
 * The trader enters the loaded energy and the TTF and NBP prices; every other value is the
 * panel's long-standing default. `tests/contract/test_lng_milp_panel_request.py` posts the body
 * this builds (pinned in `clients/web/tests/fixtures/lngMilpPanelRequest.json`) to the API, so
 * a renamed or missing field fails a test instead of showing the trader an HTTP 422.
 */

import type { LngMilpOptimizeRequestDTO } from "@/api/quantApi";

export interface LngMilpPanelInputs {
  readonly cargoId: string;
  readonly loadedEnergyMwh: number;
  readonly ttfPriceEurMwh: number;
  readonly nbpPriceEurMwh: number;
}

export function buildLngMilpRequest(inputs: LngMilpPanelInputs): LngMilpOptimizeRequestDTO {
  const cargoId = inputs.cargoId.trim();
  return {
    cargoes: [
      {
        cargo_id: cargoId,
        loaded_energy_mwh: inputs.loadedEnergyMwh,
        daily_boil_off_rate: 0.0012,
        demurrage_eur_per_day: 75000,
      },
    ],
    terminals: [
      {
        terminal_id: "GATE",
        hub: "TTF",
        hub_price_eur_mwh: inputs.ttfPriceEurMwh,
        regas_tariff_eur_mwh: 0.55,
        tank_capacity_mwh: 3000000,
        initial_tank_mwh: 0,
        max_sendout_mwh_per_day: 250000,
      },
      {
        terminal_id: "ISLE_OF_GRAIN",
        hub: "NBP",
        hub_price_eur_mwh: inputs.nbpPriceEurMwh,
        regas_tariff_eur_mwh: 0.65,
        tank_capacity_mwh: 3000000,
        initial_tank_mwh: 0,
        max_sendout_mwh_per_day: 250000,
      },
    ],
    // Voyage cost is fuel plus port fee. 16 kn is the normal speed mode, 18.5 kn the fast one.
    voyage_options: [
      { cargo_id: cargoId, terminal_id: "GATE", speed_mode: "normal", speed_knots: 16.0, voyage_days: 14, voyage_cost_eur: 420000 + 110000 },
      { cargo_id: cargoId, terminal_id: "GATE", speed_mode: "fast", speed_knots: 18.5, voyage_days: 12, voyage_cost_eur: 540000 + 110000 },
      { cargo_id: cargoId, terminal_id: "ISLE_OF_GRAIN", speed_mode: "normal", speed_knots: 16.0, voyage_days: 13, voyage_cost_eur: 400000 + 125000 },
    ],
    horizon_days: 28,
  };
}
