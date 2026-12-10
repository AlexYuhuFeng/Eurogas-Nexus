/**
 * The whole-book plan (WB-2): presentation rules only. Every figure, step and cost is the
 * server's (`application/whole_book_view.py`); this file picks words, signs and grouping.
 */
import type { WholeBookEndingDTO, WholeBookFlowDTO, WholeBookOptionDTO, WholeBookPlanDTO, WholeBookSendOutDTO, WholeBookStorageMoveDTO, WholeBookTakeDTO } from "@/api/wholeBook";
import { formatGasDay } from "../time/timeFormat.ts";

const TRIGGERS = new Set([
  "price.updated",
  "fx.updated",
  "outage.published",
  "contract.changed",
  "cargo.changed",
  "book.changed",
  "capacity.changed",
  "tariff.changed",
  "assumption.changed",
]);

/** The i18n key of what set the run off; an event this file does not know is "a changed input". */
export function triggerKey(eventType: string): string {
  return TRIGGERS.has(eventType) ? `wholebook.trigger.${eventType.replace(".", "_")}` : "wholebook.trigger.other";
}

/** The i18n key of a plan's name ("hub trades", "new capacity", ...). */
export function planNameKey(key: string): string {
  return `wholebook.plan.${key}`;
}

/** The i18n key of a step's verb. */
export function stepKey(kind: string): string {
  return `wholebook.step.${kind}`;
}

/** MWh below which a storage move and its schedule are the same nomination. */
const SAME_MOVE_MWH = 0.5;

/** The storage moves that are a step for the desk: those the plan sets other than scheduled. */
export function storageSteps(moves: readonly WholeBookStorageMoveDTO[]): WholeBookStorageMoveDTO[] {
  return moves.filter((move) => Math.abs(move.mwh - move.scheduled_mwh) > SAME_MOVE_MWH);
}

/** The i18n key of a storage step's verb; a scheduled move the plan drops says so. */
export function storageStepKey(move: Pick<WholeBookStorageMoveDTO, "kind" | "mwh">): string {
  return `wholebook.step.${move.mwh > SAME_MOVE_MWH ? "" : "no_"}${move.kind}`;
}

/** A terminal's send-out that is a step for the desk: the gas days the plan sends out other than the cargo plan has. */
export function sendOutSteps(rows: readonly WholeBookSendOutDTO[] | undefined): WholeBookSendOutDTO[] {
  return (rows ?? []).filter((row) => Math.abs(row.mwh - row.scheduled_mwh) > SAME_MOVE_MWH);
}

/** The i18n key of a send-out step's verb; gas days the plan sends nothing out say so. */
export function sendOutStepKey(row: Pick<WholeBookSendOutDTO, "mwh">): string {
  return `wholebook.step.${row.mwh > SAME_MOVE_MWH ? "send_out" : "no_send_out"}`;
}

/** The i18n key of a moved take's verb: more or less than scheduled under the contract. */
export function takeStepKey(take: Pick<WholeBookTakeDTO, "mwh" | "scheduled_mwh">): string {
  return `wholebook.step.${take.mwh > take.scheduled_mwh ? "take_more" : "take_less"}`;
}

/** Contracts whose ending pays (the desk's to weigh) and those it does not, each best first. */
export function splitEndings(endings: readonly WholeBookEndingDTO[] | undefined): { paying: WholeBookEndingDTO[]; others: WholeBookEndingDTO[] } {
  const ranked = [...(endings ?? [])].sort((a, b) => b.worth - a.worth);
  return { paying: ranked.filter((item) => item.pays), others: ranked.filter((item) => !item.pays) };
}

/** A whole number of MWh, grouped; a day's quantity is "MWh", a span's is "MWh/d". */
export function quantityText(mwhPerDay: number, firstDay: string, lastDay: string): string {
  return `${Math.round(mwhPerDay).toLocaleString("en-GB")} ${firstDay === lastDay ? "MWh" : "MWh/d"}`;
}

/** A whole number of MWh held, grouped: a stock, never a rate. */
export function stockText(mwh: number): string {
  return `${Math.round(mwh).toLocaleString("en-GB")} MWh`;
}

/** One gas day, or the first and the last of a span. */
export function daySpan(firstDay: string, lastDay: string, language: string): string {
  const first = formatGasDay(firstDay, language);
  return firstDay === lastDay ? first : `${first} – ${formatGasDay(lastDay, language)}`;
}

/** Money with its sign always shown (a cost is "−", a gain is "+"); zero carries none. */
export function signedMoney(amount: number, currency: string): string {
  const whole = Math.round(Math.abs(amount));
  const sign = whole === 0 ? "" : amount < 0 ? "−" : "+";
  return `${currency} ${sign}${whole.toLocaleString("en-GB")}`;
}

/** An amount that is a size, not a gain or a cost (a fee): whole, grouped, no sign. */
export function moneyText(amount: number, currency: string): string {
  return `${currency} ${Math.round(Math.abs(amount)).toLocaleString("en-GB")}`;
}

/** A price per MWh to three decimals, as the hubs quote. */
export function priceText(price: number): string {
  return price.toLocaleString("en-GB", { minimumFractionDigits: 3, maximumFractionDigits: 3 });
}

export interface RouteFlow {
  route: string;
  label: string;
  flowChargeHeld: boolean;
  days: { day: string; lastDay: string; mwh: number }[];
}

/** A plan's flows, one entry per route in the order first seen, its spans of gas days in order. */
export function flowsByRoute(flows: readonly WholeBookFlowDTO[]): RouteFlow[] {
  const routes = new Map<string, RouteFlow>();
  for (const flow of flows) {
    const entry = routes.get(flow.route) ?? { route: flow.route, label: flow.label, flowChargeHeld: flow.flow_charge_held, days: [] };
    entry.days.push({ day: flow.day, lastDay: flow.last_day, mwh: flow.mwh });
    routes.set(flow.route, entry);
  }
  return [...routes.values()].map((entry) => ({ ...entry, days: [...entry.days].sort((a, b) => a.day.localeCompare(b.day)) }));
}

/** The best plan (rank 1, else the first) and the others in rank order. */
export function splitPlans(plan: Pick<WholeBookPlanDTO, "plans">): { best: WholeBookOptionDTO | null; others: WholeBookOptionDTO[] } {
  const ranked = [...plan.plans].sort((a, b) => a.rank - b.rank);
  return { best: ranked[0] ?? null, others: ranked.slice(1) };
}

/** The row's chip: firm gas still short is a watch; a constraint in force is information. */
export function planTone(plan: Pick<WholeBookPlanDTO, "plans" | "restrictions">): "watch" | "info" | "ok" {
  const { best } = splitPlans(plan);
  if (best && best.short_mwh > 0.5) return "watch";
  return plan.restrictions.length > 0 ? "info" : "ok";
}
