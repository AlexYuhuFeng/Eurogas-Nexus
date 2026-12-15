/**
 * The prices this window has been told about today, kept per series so the Today chart draws a
 * trace from them (the board read holds only the newest quote of each series, so without this a
 * chart that opens mid-day has one price and no trace until the history read says otherwise).
 *
 * Nothing is computed: a point is the quote's own mid at the quote's own instant, in the order
 * received, and what is held is only what arrived while this page was open. The chart says so.
 * Series are kept apart by hub, contract and whether the quote is simulated, so a simulated
 * price and a real one never draw one line.
 *
 * Bounded like the server's own quote history (the demo feed keeps every quote of the last hour
 * and thins older ones to the last of each ten minutes, `scripts/demo/exchange_feed.py`): a
 * series holds every point of the last `RAW_KEEP_MS` before its newest, and before that the last
 * point of each whole `THIN_BUCKET_MS`, so a gas day holds at most an hour of ticks and 144
 * buckets (the Today chart joins points less than 15 minutes apart, so a thinned trace stays one
 * line). A new gas day drops the earlier points of every series, and `MAX_TICKS` caps a series
 * whatever its tick rate. Before this every tick was kept until the cap: 216 series every 15 s
 * held 103,896 points after two hours (15 Dec 2026).
 */
import type { MarketQuoteDTO } from "../../api/client.ts";
import { onReadCacheScopeChange } from "./readCache.ts";
import { quoteMid } from "../model/boardQuote.ts";
import { contractOfQuote, inHubUnit, type BoardContract } from "../model/traderBoardModel.ts";
import type { PricePoint } from "../model/traderDetailModel.ts";

export const MAX_TICKS = 600;
/** Every point of this long before a series' newest is kept (the server's raw hour). */
export const RAW_KEEP_MS = 60 * 60_000;
/** Before it, the last point of each of these (the server's thinning bucket). */
export const THIN_BUCKET_MS = 10 * 60_000;

const held = new Map<string, PricePoint[]>();
/** Up to where (ms) each series is already thinned. */
const thinnedTo = new Map<string, number>();
let heldDayStart = "";

/** The key of one series: hub, board contract and the simulated or real class of its quotes. */
export function tickKey(hub: string, contract: string, simulated: boolean): string {
  return `${hub.toUpperCase()}|${contract}|${simulated ? "sim" : "real"}`;
}

/** The first index whose instant is not before `at` (the list is ordered by instant). */
function lowerBound(list: readonly PricePoint[], at: string): number {
  let low = 0;
  let high = list.length;
  while (low < high) {
    const mid = (low + high) >> 1;
    if (list[mid].at < at) low = mid + 1;
    else high = mid;
  }
  return low;
}

/** A new gas day: every series drops what is before it, and a series left empty goes. */
function startDay(gasDayStartIso: string): void {
  if (gasDayStartIso <= heldDayStart) return;
  heldDayStart = gasDayStartIso;
  for (const [key, list] of held) {
    list.splice(0, lowerBound(list, gasDayStartIso));
    if (list.length === 0) {
      held.delete(key);
      thinnedTo.delete(key);
    }
  }
}

/** Keep the last point of each whole bucket that ended `RAW_KEEP_MS` before the newest point. */
function thin(key: string, list: PricePoint[], insertedAtMs: number): void {
  const newest = Date.parse(list[list.length - 1].at);
  if (!Number.isFinite(newest)) return;
  const boundary = Math.floor((newest - RAW_KEEP_MS) / THIN_BUCKET_MS) * THIN_BUCKET_MS;
  const done = thinnedTo.get(key) ?? -Infinity;
  // Nothing new to thin: the boundary has not moved and the point joined the raw hour.
  if (boundary <= done && !(insertedAtMs < done)) return;
  const kept: PricePoint[] = [];
  let index = 0;
  for (; index < list.length; index += 1) {
    const at = Date.parse(list[index].at);
    if (!(at < boundary)) break;
    const bucket = Math.floor(at / THIN_BUCKET_MS);
    const next = index + 1 < list.length ? Date.parse(list[index + 1].at) : Infinity;
    // The last point of its bucket (the next one is in a later bucket, or in the raw hour).
    if (!(next < boundary) || Math.floor(next / THIN_BUCKET_MS) !== bucket) kept.push(list[index]);
  }
  if (kept.length !== index) list.splice(0, index, ...kept);
  thinnedTo.set(key, Math.max(done, boundary));
}

/** Remember one price; a repeat of an instant already held, or one before today, is ignored. */
export function recordTick(key: string, point: PricePoint, gasDayStartIso: string): boolean {
  if (point.at < gasDayStartIso || !Number.isFinite(point.value)) return false;
  startDay(gasDayStartIso);
  const list = held.get(key) ?? [];
  // Older points of a series that has not ticked since the day began.
  if (list.length > 0 && list[0].at < gasDayStartIso) list.splice(0, lowerBound(list, gasDayStartIso));
  const index = lowerBound(list, point.at);
  // An instant already held is not held twice.
  if (list[index]?.at === point.at) return false;
  list.splice(index, 0, point);
  thin(key, list, Date.parse(point.at));
  if (list.length > MAX_TICKS) list.splice(0, list.length - MAX_TICKS);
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
  thinnedTo.clear();
  heldDayStart = "";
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
