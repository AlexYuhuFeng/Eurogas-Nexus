/**
 * The prices this window has been told about today, kept per series so the Today chart draws a
 * trace from them (the board read holds only the newest quote of each series, so without this a
 * chart that opens mid-day has one price and no trace until the history read says otherwise).
 *
 * Nothing is computed: a point is the quote's own mid at the quote's own instant, in the order
 * received, and what is held is only what arrived while this page was open. The chart says so.
 * Series are kept apart by hub, contract and whether the quote is simulated, so a simulated
 * price and a real one never draw one line. At most `MAX_TICKS` points per series; a new gas day
 * drops the earlier ones.
 */
import type { MarketQuoteDTO } from "../../api/client.ts";
import { onReadCacheScopeChange } from "./readCache.ts";
import { quoteMid } from "../model/boardQuote.ts";
import { contractOfQuote, inHubUnit, type BoardContract } from "../model/traderBoardModel.ts";
import type { PricePoint } from "../model/traderDetailModel.ts";

export const MAX_TICKS = 600;

const held = new Map<string, PricePoint[]>();

/** The key of one series: hub, board contract and the simulated or real class of its quotes. */
export function tickKey(hub: string, contract: string, simulated: boolean): string {
  return `${hub.toUpperCase()}|${contract}|${simulated ? "sim" : "real"}`;
}

/** Remember one price; a repeat of an instant already held, or one before today, is ignored. */
export function recordTick(key: string, point: PricePoint, gasDayStartIso: string): boolean {
  if (point.at < gasDayStartIso || !Number.isFinite(point.value)) return false;
  const list = held.get(key) ?? [];
  // An instant already held is not held twice.
  if (list.some((item) => item.at === point.at)) return false;
  list.push(point);
  list.sort((a, b) => a.at.localeCompare(b.at));
  while (list.length > MAX_TICKS) list.shift();
  held.set(key, list);
  return true;
}

/** What is held for a series since the gas day began, oldest first. */
export function heldTicks(key: string, gasDayStartIso: string): PricePoint[] {
  return (held.get(key) ?? []).filter((point) => point.at >= gasDayStartIso);
}

/** Tests and the retention budget: series held and points across them. */
export function quoteTickSizes(): { series: number; points: number; longest: number } {
  let points = 0;
  let longest = 0;
  for (const list of held.values()) {
    points += list.length;
    longest = Math.max(longest, list.length);
  }
  return { series: held.size, points, longest };
}

/** Forget everything (sign-out, another person, tests). */
export function clearTicks(): void {
  held.clear();
}

/**
 * Remember the mid of every board quote that carries one, under its series. Called when the
 * quotes change; a quote already held is ignored, so calling it often costs one pass.
 */
export function recordQuoteTicks(quotes: readonly MarketQuoteDTO[], contracts: readonly BoardContract[], gasDayStartIso: string): void {
  for (const quote of quotes) {
    if (quote.observed_at_utc < gasDayStartIso) continue;
    const contract = contractOfQuote(quote, contracts);
    if (!contract) continue;
    const value = inHubUnit(quote.hub, quoteMid(quote), quote.currency, quote.unit);
    if (value === null) continue;
    recordTick(tickKey(quote.hub, contract.key, Boolean(quote.simulated)), { at: quote.observed_at_utc, value }, gasDayStartIso);
  }
}

// Another person starts with nothing held.
onReadCacheScopeChange(() => clearTicks());
