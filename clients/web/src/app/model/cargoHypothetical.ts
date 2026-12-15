/**
 * The answer bar's cargo panel: the request a read question becomes, what was understood and
 * what is left to the server's assumptions, the ranked rows the server returned, and the
 * hand-offs to the cargo study and to a report. Every figure is the server's; this module
 * arranges and formats, it computes nothing.
 */

import type { CargoHypotheticalDTO, CargoHypotheticalRequestDTO, CargoHypotheticalRowDTO, CargoWhatIfNoteDTO } from "../../api/cargoHypothetical.ts";
import { addCargoQuestion, type WholeBookWhatIfBody } from "../../api/wholeBook.ts";
import { formatGasDay } from "../time/timeFormat.ts";
import type { AnswerText } from "../answer/answerModel.ts";
import type { CargoQuestion } from "../answer/cargoQuestion.ts";

/**
 * The request the server prices. Never null: a size, arrival, term, region or price the question
 * does not state is left out and the server's stated default answers (a standard cargo, a window
 * from tomorrow, DES, every terminal when the question asks where to regas, break-even only).
 */
export function requestFromQuestion(question: CargoQuestion): CargoHypotheticalRequestDTO {
  const body: CargoHypotheticalRequestDTO = { delivery_term: question.term ?? "DES" };
  if (question.volume) {
    body.volume = question.volume.value;
    body.volume_multiplier = question.volume.multiplier;
    body.volume_unit = question.volume.unit;
  }
  if (question.arrival) {
    body.arrival = question.arrival.code;
    if (question.arrival.window) body.arrival_window_days = question.arrival.window.days;
  }
  if (question.origin) body.origin = question.origin.query;
  const region = question.region ?? (question.intents.where && !question.hub && !question.terminals.length ? "ALL" : null);
  if (region) body.region = region;
  if (question.hub) body.hub = question.hub;
  if (question.terminals.length) body.terminals = [...question.terminals];
  if (question.price) body.price = { ...question.price };
  if (question.slotHeld !== null) body.slot_held = question.slotHeld;
  return body;
}

const UNIT_SHOWN: Record<string, string> = { m3: "m³", sm3: "Sm³", therm: "th" };

/** "Understood as": each field the question stated as typed, then each default the question leaves to the server, marked assumed. */
export function understoodParts(question: CargoQuestion, language = "en"): { field: string; text: AnswerText }[] {
  const parts: { field: string; text: AnswerText }[] = [];
  if (question.term) {
    parts.push({ field: "term", text: { key: question.termAssumed ? "answer.cargo.part.term_assumed" : "answer.cargo.part.term", values: { term: question.term } } });
  }
  if (question.volume) {
    parts.push({ field: "volume", text: { key: "answer.cargo.part.volume", values: { volume: question.volume.typed.replace(/\s*(m3|cbm)$/i, " m³") } } });
  }
  const arrival = question.arrival;
  if (arrival?.window) {
    parts.push({
      field: "arrival",
      text: {
        key: "answer.cargo.part.arrival_window",
        values: { arrival: arrival.typed, from: formatGasDay(arrival.window.first, language), to: formatGasDay(arrival.window.last, language), days: arrival.window.days },
      },
    });
  } else if (arrival) {
    parts.push({ field: "arrival", text: { key: "answer.cargo.part.arrival", values: { arrival: arrival.typed } } });
  }
  if (question.origin) parts.push({ field: "origin", text: { key: "answer.cargo.part.origin", values: { origin: question.origin.typed } } });
  if (question.region === "ALL") parts.push({ field: "region", text: { key: "answer.cargo.part.region_all" } });
  else if (question.region) parts.push({ field: "region", text: { key: "answer.cargo.part.region", values: { region: question.region } } });
  else if (!question.hub && !question.terminals.length) {
    parts.push({ field: "region", text: { key: question.intents.where ? "answer.cargo.part.region_all_assumed" : "answer.cargo.part.region_default" } });
  }
  if (question.hub) parts.push({ field: "hub", text: { key: "answer.cargo.part.hub", values: { hub: question.hub } } });
  if (question.terminals.length) parts.push({ field: "terminals", text: { key: "answer.cargo.part.terminals", values: { terminals: question.terminals.join(", ") } } });
  if (question.priceTyped) parts.push({ field: "price", text: { key: "answer.cargo.part.price", values: { price: question.priceTyped } } });
  if (question.slotHeld !== null) parts.push({ field: "slot", text: { key: question.slotHeld ? "answer.cargo.part.slot_held" : "answer.cargo.part.no_slot" } });
  return parts;
}

/** What the question did not say, which the server assumes and states. */
export function assumedParts(question: CargoQuestion): AnswerText[] {
  const out: AnswerText[] = [];
  if (question.termAssumed) out.push({ key: "answer.cargo.assumed.term" });
  if (!question.volume) out.push({ key: "answer.cargo.assumed.size" });
  if (!question.arrival) out.push({ key: "answer.cargo.assumed.arrival" });
  if (!question.region && !question.hub && !question.terminals.length) out.push({ key: question.intents.where ? "answer.cargo.assumed.region_all" : "answer.cargo.assumed.region" });
  if (!question.price) out.push({ key: "answer.cargo.assumed.price" });
  if (question.slotHeld === null) out.push({ key: "answer.cargo.assumed.slot" });
  out.push({ key: "answer.cargo.assumed.send_out" });
  return out;
}

/** The units a volume can be stated in, for the panel's unit choice. */
export const CARGO_UNITS = ["m3", "sm3", "MWh", "GWh", "TWh", "MMBtu", "TBtu", "therm"] as const;

export function unitLabel(unit: string): string {
  return UNIT_SHOWN[unit] ?? unit;
}

/** A server figure as the desk writes it (grouping, fixed decimals); "–" when absent. */
export function figure(value: number | null | undefined, decimals = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  return value.toLocaleString("en-GB", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}

/** The ranked (priced) rows first, as the server ordered them, then those it could not price. */
export function panelRows(result: CargoHypotheticalDTO): { priced: CargoHypotheticalRowDTO[]; unpriced: CargoHypotheticalRowDTO[] } {
  return {
    priced: result.rows.filter((row) => row.rank !== null),
    unpriced: result.rows.filter((row) => row.rank === null),
  };
}

/** The row whose cost lines show: the chosen one, else the best. */
export function selectedRow(result: CargoHypotheticalDTO, chosen: string | null): CargoHypotheticalRowDTO | null {
  const { priced } = panelRows(result);
  return priced.find((row) => row.terminal_id === chosen) ?? priced[0] ?? null;
}

/** The products that priced the best row's send-out days, in order, once each ("DA, BOM, WE"). */
export function productsLine(row: CargoHypotheticalRowDTO | null): string {
  const seen: string[] = [];
  for (const segment of row?.send_out.pricing?.segments ?? []) if (!seen.includes(segment.product)) seen.push(segment.product);
  return seen.join(", ");
}

/** What the cargo study opens with (the `hypothetical` URL parameter), from the server's answer. */
export interface CargoStudyPrefill {
  term: "DES" | "FOB";
  arrival_month: string;
  /** The server's energy of the cargo, MMBtu (the study's cargo size). */
  q_load_mmbtu: number;
  terminal_ids: string[];
  price: CargoHypotheticalDTO["request"]["price"];
  /** Names this hand-off, so a study that is already open applies it (and applies it once). */
  handoff?: string;
}

export function studyPrefill(result: CargoHypotheticalDTO, handoff?: string): CargoStudyPrefill {
  return {
    ...(handoff ? { handoff } : {}),
    term: result.request.delivery_term,
    arrival_month: result.request.arrival.month,
    q_load_mmbtu: result.request.energy_mmbtu,
    terminal_ids: panelRows(result).priced.map((row) => row.terminal_id),
    price: result.request.price,
  };
}

/** The report the bar's "Open as report" asks for: the same request, its own section. */
export function cargoReportParams(question: string, request: CargoHypotheticalRequestDTO): Record<string, string> {
  return { cargo: JSON.stringify(request), cargo_question: question.slice(0, 500) };
}

/** A cargo handed to Reports in the URL (`?cargo=`), on Reports only; null when none or unreadable. */
export function reportCargoFromSearch(search: string): { question: string; cargo: Record<string, unknown> } | null {
  const params = new URLSearchParams(search);
  if (params.get("task") !== "reports") return null;
  const raw = params.get("cargo");
  if (!raw) return null;
  try {
    const cargo = JSON.parse(raw) as unknown;
    if (!cargo || typeof cargo !== "object" || Array.isArray(cargo)) return null;
    return { question: (params.get("cargo_question") ?? "").slice(0, 500), cargo: cargo as Record<string, unknown> };
  } catch {
    return null;
  }
}

/** The permission the whole-book what-if needs (the server also checks the caller sees every book). */
export const WHAT_IF_PERMISSION = "portfolio.read";

/**
 * The "See it in the whole book" action for a row: ready with the server's own `add_cargo` change
 * wrapped as the what-if's question (the change object itself, not a copy of its figures), or
 * blocked with the reason (no permission, or the server could not hand this row over).
 */
export type WhatIfAction =
  | { state: "ready"; body: WholeBookWhatIfBody; notes: CargoWhatIfNoteDTO[] }
  | { state: "blocked"; reason: "forbidden" | "unavailable"; notes: CargoWhatIfNoteDTO[] };

export function whatIfAction(row: CargoHypotheticalRowDTO | null, permissions: readonly string[]): WhatIfAction | null {
  if (!row) return null;
  const notes = row.what_if_notes ?? [];
  if (!permissions.includes(WHAT_IF_PERMISSION)) return { state: "blocked", reason: "forbidden", notes };
  if (!row.what_if_change) return { state: "blocked", reason: "unavailable", notes };
  return { state: "ready", body: addCargoQuestion([row.what_if_change]), notes };
}

/**
 * The panel's one "See it in the whole book" offer: for the selected row when the whole book can
 * take it, else for the server's pick (the best-ranked row it can take), saying which and why.
 * `ready` carries the server's own change; `blocked` names the reason (no permission, no ranked
 * row the book can take).
 */
export type WhatIfOffer =
  | { state: "ready"; row: CargoHypotheticalRowDTO; body: WholeBookWhatIfBody; notes: CargoWhatIfNoteDTO[]; instead: CargoHypotheticalRowDTO | null }
  | { state: "blocked"; reason: "forbidden" | "unavailable" | "none_takeable"; notes: CargoWhatIfNoteDTO[] };

export function whatIfOffer(result: CargoHypotheticalDTO, chosen: CargoHypotheticalRowDTO | null, permissions: readonly string[]): WhatIfOffer | null {
  if (!chosen) return null;
  const notes = chosen.what_if_notes ?? [];
  if (!permissions.includes(WHAT_IF_PERMISSION)) return { state: "blocked", reason: "forbidden", notes };
  if (chosen.what_if_change) return { state: "ready", row: chosen, body: addCargoQuestion([chosen.what_if_change]), notes, instead: null };
  const pick = result.what_if_pick ? result.rows.find((row) => row.terminal_id === result.what_if_pick?.terminal_id) ?? null : null;
  if (!pick?.what_if_change) return { state: "blocked", reason: "none_takeable", notes };
  return { state: "ready", row: pick, body: addCargoQuestion([pick.what_if_change]), notes: [...notes, ...(pick.what_if_notes ?? [])], instead: chosen };
}
