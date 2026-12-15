/**
 * Wire types of the hypothetical cargo (`POST /api/lng/cargo-hypothetical`). Every figure is
 * the server's: the cargo-economics engine's netback, the send-out days' prices, the FX it
 * names. The client only shows them.
 */

import type { CargoMultiplier, CargoPrice, CargoUnit } from "@/app/answer/cargoQuestion";
import type { WholeBookAddCargoBody } from "./wholeBook";

/** A word the server says about the hand-off to the whole-book what-if (`hub_fallback`, `price_not_carried`, ...). */
export interface CargoWhatIfNoteDTO {
  key: string;
  text: string;
  hub?: string;
  terminal?: string;
  reason?: string;
}

export interface CargoWhatIfPickDTO {
  terminal_id: string;
  name: string;
  hub: string;
  rank: number;
  at: "terminal" | "hub";
  is_top: boolean;
  top: { terminal_id: string; name: string; hub: string; rank: number };
}

/** The arrival window the server priced (first, middle and last gas day), and what it cut. */
export interface CargoWindowDTO {
  first_gas_day: string;
  last_gas_day: string;
  days: number;
  requested_days: number;
  capped: boolean;
  max_days: number;
  priced_at: "first_mid_last" | "first_and_last";
  priced_days: string[];
  best_changes: boolean;
  last_day: {
    gas_day: string;
    best_terminal_id: string | null;
    headline: CargoHypotheticalDTO["headline"];
    rows: { terminal_id: string; name: string; hub: string; rank: number | null; break_even_eur_mwh: number | null }[];
  };
}

/** One end of a range: the figure, and the terminal and gas day that give it. */
export interface CargoRangeEndDTO {
  value: number;
  terminal_id: string;
  name: string;
  hub: string;
  gas_day: string;
  simulated: boolean;
}

export interface CargoRangeEndsDTO {
  min: CargoRangeEndDTO;
  max: CargoRangeEndDTO;
}

/** The server's range over the priced terminals and arrival days. */
export interface CargoRangeDTO {
  unit: string;
  days: string[];
  terminals: number;
  /** Terminals the question reached (priced or not), and how many were not priced, by the server's reason. */
  considered: number;
  not_priced: Record<string, number>;
  /** The best terminal's own ends over the priced days, and the other terminals' ends. */
  best: { terminal_id: string | null; name: string | null; hub: string | null; ends: CargoRangeEndsDTO | null } | null;
  others: CargoRangeEndsDTO | null;
  /** How many terminals the others' ends cover. */
  others_terminals: number;
  break_even: CargoRangeEndsDTO | null;
  /** Margin ends per currency (a hub's own currency). */
  margin: Record<string, CargoRangeEndsDTO | null>;
  simulated: boolean;
}

export interface CargoWhereDTO {
  state: string;
  terminal_id: string | null;
  name: string | null;
  hub: string | null;
  ranked: { rank: number; terminal_id: string; name: string; hub: string; break_even_eur_mwh: number | null; simulated: boolean }[];
  considered: number;
  priced: number;
  no_winner: boolean;
  text: string;
}

export interface CargoHypotheticalRequestDTO {
  delivery_term: "DES" | "FOB";
  /** Omitted: the server's standard cargo, said in its assumptions. */
  volume?: number;
  volume_multiplier?: CargoMultiplier;
  volume_unit?: CargoUnit;
  /** Omitted: the server's default window from tomorrow, said in its assumptions. */
  arrival?: string;
  /** Gas days the arrival spans from `arrival`; the server prices the first, middle and last and caps the length. */
  arrival_window_days?: number;
  /** Where the cargo loads, as typed; the server matches it to the saved routes' load ports. */
  origin?: string;
  region?: string;
  hub?: string;
  terminals?: string[];
  price?: CargoPrice;
  slot_held?: boolean;
  send_out_days?: number;
  product?: "spot" | "term" | "prompt" | "annual";
  reporting_currency?: "EUR" | "GBP" | "USD";
}

export interface CargoConvertedDTO {
  value: number | null;
  unit: string;
  rate?: number | null;
  pair?: string;
  rate_source?: string;
  input_class?: string;
}

export interface CargoBreakEvenDTO {
  native: CargoConvertedDTO;
  eur_mwh: CargoConvertedDTO | null;
  usd_mmbtu: CargoConvertedDTO | null;
  not_converted: string[];
  fob_usd_mmbtu?: number | null;
}

export interface CargoSegmentDTO {
  product: string;
  basis: string;
  first_day: string;
  last_day: string;
  days: number;
  mwh: number | null;
  price: number;
  input_class: string;
  simulated: boolean;
  source: string;
  as_of: string | null;
}

export interface CargoCostLineDTO {
  key: string;
  per_mwh: number | null;
  total: number | null;
  input_class: string;
  source: string;
  excluded?: boolean;
}

export interface CargoHypotheticalRowDTO {
  rank: number | null;
  terminal_id: string;
  name: string;
  hub: string;
  currency: string;
  country: string | null;
  reason: string | null;
  size: { held: boolean; fits: boolean | null; note?: string; largest_class?: string; limit_mwh?: number } | null;
  delivered: { delivered_mwh: number | null; sent_out_mwh: number | null; gas_in_kind_pct: number | null; boil_off: string };
  send_out: {
    rate_mwh_per_day?: number | null;
    rate_source?: string;
    rate_assumed?: boolean;
    first_gas_day?: string | null;
    last_gas_day?: string | null;
    pricing?: { segments: CargoSegmentDTO[]; missing_days: string[]; simulated: boolean; price: number | null; unit: string };
    reason?: string;
  };
  basis: { view: string; hub_price: number | null; unit: string; input_class: string; source: string; simulated: boolean };
  break_even: CargoBreakEvenDTO | null;
  margin: { per_mwh: number | null; total: number | null; currency: string; price_per_mwh: number | null; price_source: string } | null;
  cost_lines: CargoCostLineDTO[];
  not_held: { key: string; text: string; override?: string }[];
  grade: string;
  simulated: boolean;
  /** The whole-book what-if's `add_cargo` change for this row, built by the server from this answer; forwarded as it is. Null when the what-if cannot take the row. */
  what_if_change: WholeBookAddCargoBody | null;
  what_if_notes: CargoWhatIfNoteDTO[];
  /** Where the what-if takes this row: the book's own terminal record, or the row's hub; null when it cannot take it. */
  what_if_at: { kind: "terminal" | "hub"; id: string } | null;
  arrival_month_view: { month: string; hub_price: number | null; reason: string | null; break_even: CargoBreakEvenDTO | null };
}

export interface CargoAssumptionDTO {
  key: string;
  text: string;
  override?: string;
}

export interface CargoHypotheticalDTO {
  request: {
    delivery_term: "DES" | "FOB";
    volume: number;
    volume_unit: string;
    energy_mwh: number;
    energy_mmbtu: number;
    conversion: { value: number; unit: string; assumed: boolean; source: string; override: string } | null;
    arrival: { stated: string; gas_day: string; month: string; assumed: string | null; window?: CargoWindowDTO };
    origin?: { stated: string; route_ids: string[]; load_ports: string[] };
    region: { code: string; countries: string[]; hubs: string[]; declared_in: string; assumed: boolean } | null;
    hub: string | null;
    terminals: string[];
    unresolved_terminals: string[];
    price: CargoPrice | null;
    price_offered: boolean;
    slot_held: boolean | null;
    product: string;
  };
  headline: {
    state: "priced" | "none_priced" | "blocked";
    terminal_id?: string;
    name?: string;
    hub?: string;
    break_even?: CargoBreakEvenDTO | null;
    margin?: CargoHypotheticalRowDTO["margin"];
    products?: string[];
    simulated?: boolean;
    no_winner?: boolean;
    reason?: string;
  };
  /** Range, where-to-regas answer and the window, as the server built them (absent on an older server). */
  range?: CargoRangeDTO;
  where?: CargoWhereDTO;
  window?: CargoWindowDTO;
  rows: CargoHypotheticalRowDTO[];
  excluded: { terminal_id: string; name: string; hub: string; reason: string; detail: string }[];
  assumptions: CargoAssumptionDTO[];
  best_terminal_id: string | null;
  /** The best-ranked row the whole book can take (the server's pick); null when it can take none. */
  what_if_pick: CargoWhatIfPickDTO | null;
  no_winner: boolean;
  blocked: string | null;
  simulated: boolean;
  as_of_utc: string;
  fx_method: string;
  reporting_currency: string;
}
