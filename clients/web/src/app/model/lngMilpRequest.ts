/**
 * The request the Cargo board's MILP panel sends to `POST /api/lng/milp/optimize`, and how the
 * panel's terminals are resolved from what the product holds (AGENTS.md rules 17 and 19).
 *
 * The terminals come from `GET /api/lng/milp/terminal-inputs`: each of the five inputs (hub price,
 * regas tariff, tank capacity, starting tank, send-out cap) is a held value with its source, or
 * missing with the reason. The trader picks terminals from that list, may override any value, and
 * types the ones the product does not hold. Every value that is typed or overridden is named in
 * `hand_entered`, which the API echoes in its result, so the result states which inputs were
 * entered by hand. Voyage options are not sourced from a record yet: they are editable and always
 * named as hand-entered, as are the panel's own cargo and horizon defaults.
 *
 * `tests/contract/test_lng_milp_panel_request.py` posts the body this builds (pinned in
 * `clients/web/tests/fixtures/lngMilpPanelRequest.json`) to the API, so a renamed or missing
 * field fails a test instead of showing the trader an HTTP 422.
 */

import type {
  LngMilpHeldInputDTO,
  LngMilpHeldTerminalDTO,
  LngMilpOptimizeRequestDTO,
  LngMilpTerminalInputName,
} from "@/api/quantApi";

/** The inputs of a terminal, in the order the request names them. */
export const LNG_MILP_TERMINAL_INPUTS: readonly LngMilpTerminalInputName[] = [
  "hub_price_eur_mwh",
  "regas_tariff_eur_mwh",
  "tank_capacity_mwh",
  "initial_tank_mwh",
  "max_sendout_mwh_per_day",
];

/** The cargo defaults the panel sends (not held in any record, so named as entered by hand). */
const CARGO_BOIL_OFF_PER_DAY = 0.0012;
const CARGO_DEMURRAGE_EUR_PER_DAY = 75000;
const HORIZON_DAYS = 28;

export type LngMilpSpeedMode = "normal" | "fast";

export interface LngMilpVoyagePanelInput {
  readonly terminalId: string;
  readonly speedMode: LngMilpSpeedMode;
  readonly speedKnots: number;
  readonly voyageDays: number;
  /** Fuel plus port fee. */
  readonly voyageCostEur: number;
}

/** A terminal ready to send: its five values, and which of them the trader typed or overrode. */
export interface LngMilpTerminalPanelInput {
  readonly terminalId: string;
  readonly hub: string;
  readonly hubPriceEurMwh: number;
  readonly regasTariffEurMwh: number;
  readonly tankCapacityMwh: number;
  readonly initialTankMwh: number;
  readonly maxSendoutMwhPerDay: number;
  readonly handEntered: readonly LngMilpTerminalInputName[];
}

export interface LngMilpPanelInputs {
  readonly cargoId: string;
  readonly loadedEnergyMwh: number;
  /** The loaded energy was typed (not taken from a board cargo). */
  readonly loadedEnergyHandEntered: boolean;
  readonly terminals: readonly LngMilpTerminalPanelInput[];
  readonly voyages: readonly LngMilpVoyagePanelInput[];
}

/** The default voyage options of a terminal. Not terminal facts: the trader edits them. */
export function defaultVoyages(terminalId: string): LngMilpVoyagePanelInput[] {
  // Voyage cost is fuel plus port fee. 16 kn is the normal speed mode, 18.5 kn the fast one.
  return [
    { terminalId, speedMode: "normal", speedKnots: 16.0, voyageDays: 14, voyageCostEur: 530000 },
    { terminalId, speedMode: "fast", speedKnots: 18.5, voyageDays: 12, voyageCostEur: 650000 },
  ];
}

export function voyageKey(cargoId: string, voyage: LngMilpVoyagePanelInput): string {
  return `${cargoId}/${voyage.terminalId}/${voyage.speedMode}`;
}

/** What the panel shows in a terminal input: a typed value, else the held one. */
export interface ResolvedTerminalInput {
  readonly value: number | null;
  /** The trader typed it or overrode the held value. */
  readonly handEntered: boolean;
}

/**
 * The value a terminal input takes. `typed` is the text the trader entered, or undefined when they
 * left the pre-filled value alone. A typed value equal to the held one is not an override.
 */
export function resolveTerminalInput(
  held: LngMilpHeldInputDTO | undefined,
  typed: string | undefined,
): ResolvedTerminalInput {
  const heldValue = held && held.basis !== "missing" ? held.value : null;
  const text = typed?.trim() ?? "";
  if (text === "") return { value: heldValue, handEntered: false };
  const value = Number(text);
  if (!Number.isFinite(value)) return { value: null, handEntered: true };
  return { value, handEntered: heldValue === null || value !== heldValue };
}

export interface ResolvedTerminals {
  readonly terminals: LngMilpTerminalPanelInput[];
  /** `terminal: input` pairs that have neither a held nor a typed usable value. */
  readonly unfilled: string[];
}

/** Resolve the chosen terminals from the held list and the trader's typed values. */
export function resolveTerminals(
  held: readonly LngMilpHeldTerminalDTO[],
  chosenIds: readonly string[],
  typed: Readonly<Record<string, Partial<Record<LngMilpTerminalInputName, string>>>>,
): ResolvedTerminals {
  const terminals: LngMilpTerminalPanelInput[] = [];
  const unfilled: string[] = [];
  for (const id of chosenIds) {
    const record = held.find((item) => item.terminal_id === id);
    if (!record) continue;
    const values: Partial<Record<LngMilpTerminalInputName, number>> = {};
    const handEntered: LngMilpTerminalInputName[] = [];
    const gaps: string[] = [];
    for (const name of LNG_MILP_TERMINAL_INPUTS) {
      const resolved = resolveTerminalInput(record.inputs[name], typed[id]?.[name]);
      // Tank, send-out and prices must be positive where the API requires it; a zero is a
      // legitimate starting tank and regas tariff only.
      const allowsZero = name === "initial_tank_mwh" || name === "regas_tariff_eur_mwh";
      const usable = resolved.value !== null && resolved.value >= 0 && (allowsZero || resolved.value > 0);
      if (!usable) {
        gaps.push(`${record.name}: ${name}`);
        continue;
      }
      values[name] = resolved.value as number;
      if (resolved.handEntered) handEntered.push(name);
    }
    if (gaps.length > 0) {
      unfilled.push(...gaps);
      continue;
    }
    terminals.push({
      terminalId: id,
      hub: record.hub,
      hubPriceEurMwh: values.hub_price_eur_mwh as number,
      regasTariffEurMwh: values.regas_tariff_eur_mwh as number,
      tankCapacityMwh: values.tank_capacity_mwh as number,
      initialTankMwh: values.initial_tank_mwh as number,
      maxSendoutMwhPerDay: values.max_sendout_mwh_per_day as number,
      handEntered,
    });
  }
  return { terminals, unfilled };
}

export function buildLngMilpRequest(inputs: LngMilpPanelInputs): LngMilpOptimizeRequestDTO {
  const cargoId = inputs.cargoId.trim();
  const handEntered: string[] = [];
  if (inputs.loadedEnergyHandEntered) handEntered.push(`cargoes[${cargoId}].loaded_energy_mwh`);
  handEntered.push(
    `cargoes[${cargoId}].daily_boil_off_rate`,
    `cargoes[${cargoId}].demurrage_eur_per_day`,
  );
  for (const terminal of inputs.terminals) {
    for (const name of LNG_MILP_TERMINAL_INPUTS) {
      if (terminal.handEntered.includes(name)) {
        handEntered.push(`terminals[${terminal.terminalId}].${name}`);
      }
    }
  }
  for (const voyage of inputs.voyages) {
    const key = voyageKey(cargoId, voyage);
    handEntered.push(
      `voyage_options[${key}].speed_knots`,
      `voyage_options[${key}].voyage_days`,
      `voyage_options[${key}].voyage_cost_eur`,
    );
  }
  handEntered.push("horizon_days");
  return {
    cargoes: [
      {
        cargo_id: cargoId,
        loaded_energy_mwh: inputs.loadedEnergyMwh,
        daily_boil_off_rate: CARGO_BOIL_OFF_PER_DAY,
        demurrage_eur_per_day: CARGO_DEMURRAGE_EUR_PER_DAY,
      },
    ],
    terminals: inputs.terminals.map((terminal) => ({
      terminal_id: terminal.terminalId,
      hub: terminal.hub,
      hub_price_eur_mwh: terminal.hubPriceEurMwh,
      regas_tariff_eur_mwh: terminal.regasTariffEurMwh,
      tank_capacity_mwh: terminal.tankCapacityMwh,
      initial_tank_mwh: terminal.initialTankMwh,
      max_sendout_mwh_per_day: terminal.maxSendoutMwhPerDay,
    })),
    voyage_options: inputs.voyages.map((voyage) => ({
      cargo_id: cargoId,
      terminal_id: voyage.terminalId,
      speed_mode: voyage.speedMode,
      speed_knots: voyage.speedKnots,
      voyage_days: voyage.voyageDays,
      voyage_cost_eur: voyage.voyageCostEur,
    })),
    horizon_days: HORIZON_DAYS,
    hand_entered: handEntered,
  };
}
