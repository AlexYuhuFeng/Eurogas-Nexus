/**
 * The daily balance's presentation rules (Operations → Delivery, read the way Operations → Gas days
 * reads its balance). Every figure comes from the server; nothing is recomputed here.
 */
import type { DailyBalanceDTO, GasDayQuantityDTO } from "@/api/client";

type Translate = (key: string, options?: Record<string, unknown>) => string;

/**
 * The daily balance's cash-out rate and where it came from, read from the response: the
 * approved assumption set and version, or "entered by hand"; never a client default (QA-T-07).
 */
export function dailyBalanceRateText(balance: DailyBalanceDTO, t: Translate): string | null {
  const cost = balance.days.find((day) => day.cash_out?.rate != null)?.cash_out;
  if (cost?.rate != null) {
    const side = t(cost.side === "short_premium" ? "balance.side_short_premium" : "balance.side_long_discount");
    if (cost.basis === "entered") return t("balance.rate_entered", { rate: cost.rate, unit: cost.rate_unit ?? "", side });
    return t("balance.rate_source", {
      rate: cost.rate, unit: cost.rate_unit ?? "", side, set: cost.assumption_set ?? "", version: cost.assumption_version ?? "",
    });
  }
  return balance.days.some((day) => day.cash_out?.basis === "missing") ? t("balance.rate_missing") : null;
}

/** How Delivery's daily balance reads a day, the same way Operations does (review T15). */
export type DailyBalanceWord = "to_sell" | "to_buy" | "in_band" | "provisional";

/**
 * Each day of the daily balance read as Operations reads it: the net in the hub's desk unit, and
 * provisional where a scheduled line (an offtake, storage, an import) that runs on an earlier day
 * is missing, so the net is not a position yet. Pure.
 */
export function dailyBalanceReading(days: DailyBalanceDTO["days"]): { gasDay: string; word: DailyBalanceWord; net: GasDayQuantityDTO | null }[] {
  const scheduledOn = new Map<string, string[]>();
  for (const day of days) {
    for (const line of day.lines ?? []) {
      if (line.basis !== "scheduled") continue;
      scheduledOn.set(line.ref, [...(scheduledOn.get(line.ref) ?? []), day.gas_day]);
    }
  }
  return days.map((day) => {
    const refs = new Set((day.lines ?? []).map((line) => line.ref));
    const provisional = [...scheduledOn.entries()].some(([ref, on]) => !refs.has(ref) && on.some((other) => other < day.gas_day));
    const word: DailyBalanceWord = provisional ? "provisional" : day.state === "long" ? "to_sell" : day.state === "short" ? "to_buy" : "in_band";
    return { gasDay: day.gas_day, word, net: day.net ?? null };
  });
}
