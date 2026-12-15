/**
 * Transient, requestAnimationFrame-coalesced live quote delta bus.
 *
 * Backend Tier 3 (`_LiveStream.push_quotes`) delivers <25 ms compact quote deltas on
 * `/api/stream/live` (`event: change`, `topic: "prices"`, `quotes: [...]`).
 *
 * Instead of firing 3 HTTP GETs on every tick or calling React `setState` per tick:
 * 1. Incoming deltas are merged by `quote_id` in a mutable pending map.
 * 2. One flush runs per animation frame (~60 Hz max, or 16 ms timer fallback in headless/Node).
 * 3. Per-cell transient subscribers (`subscribeQuoteDelta`) update without full-tree React renders.
 * 4. Store-level batch subscribers (`subscribeQuoteFlush`) patch hydrated `MarketQuoteDTO` rows
 *    in place by `quote_id` — zero client-side FX or spread computation.
 */
import type { LiveQuoteDelta } from "@/app/data/liveStream";
import type { MarketQuoteDTO } from "@/api/types/market";
import { isNewerQuote, quoteSeriesKey, reconcileQuotes, type QuoteReconciled } from "@/app/data/quoteSequence";

type QuoteDeltaListener = (delta: LiveQuoteDelta) => void;
type QuoteFlushListener = (batch: ReadonlyMap<string, LiveQuoteDelta>) => void;

/**
 * The newest delta of each quote id still current. Every tick is a new `quote_id`, so a map
 * keyed by id alone grew by every tick of every series (216 series every 15 s: 864 entries a
 * minute, 103,680 after two hours, 15 Dec 2026). Each series' previous id is dropped when its
 * next tick arrives: at most one entry per series (`idOfSeries`).
 */
const latestById = new Map<string, LiveQuoteDelta>();
/** The quote id `latestById` holds for each series, least recently ticked first. */
const idOfSeries = new Map<string, string>();
/**
 * Series held at most. A delivery window rolls every day (yesterday's day-ahead is a series that
 * never ticks again), so the series a session has heard of grow by the day; the board holds a
 * few hundred. Past this the series that ticked longest ago is dropped.
 */
export const QUOTE_FEED_SERIES_CAPACITY = 2_000;
const latestByHubProduct = new Map<string, LiveQuoteDelta>();
const pendingBatch = new Map<string, LiveQuoteDelta>();
const quoteListeners = new Map<string, Set<QuoteDeltaListener>>();
const flushListeners = new Set<QuoteFlushListener>();

let flushScheduled = false;
let rafId: number | null = null;
let timerId: ReturnType<typeof setTimeout> | null = null;

function hubProductKey(hub: string, product: string, sourceSystem: string): string {
  return `${hub.toUpperCase()}|${product.toLowerCase()}|${sourceSystem}`;
}

function scheduleFlush(): void {
  if (flushScheduled) return;
  flushScheduled = true;
  if (typeof globalThis.requestAnimationFrame === "function") {
    rafId = globalThis.requestAnimationFrame(() => {
      rafId = null;
      flushQuoteDeltasNow();
    });
  } else {
    timerId = setTimeout(() => {
      timerId = null;
      flushQuoteDeltasNow();
    }, 16);
  }
}

/** Flush buffered live quote deltas immediately (also called by rAF and deterministic tests). */
export function flushQuoteDeltasNow(): void {
  flushScheduled = false;
  if (rafId !== null && typeof globalThis.cancelAnimationFrame === "function") {
    globalThis.cancelAnimationFrame(rafId);
    rafId = null;
  }
  if (timerId !== null) {
    clearTimeout(timerId);
    timerId = null;
  }
  if (pendingBatch.size === 0) return;

  const batch = new Map(pendingBatch);
  pendingBatch.clear();

  for (const [quoteId, delta] of batch) {
    const series = quoteSeriesKey(delta) ?? hubProductKey(delta.hub, delta.product, delta.source_system);
    const previous = idOfSeries.get(series);
    const held = previous === undefined ? undefined : latestById.get(previous);
    // An older quote of a series arriving late is not its latest: the newer one stays held.
    if (!held || previous === quoteId || isNewerQuote(delta, held)) {
      if (previous !== undefined && previous !== quoteId) latestById.delete(previous);
      idOfSeries.delete(series);
      idOfSeries.set(series, quoteId);
      latestById.set(quoteId, delta);
      while (idOfSeries.size > QUOTE_FEED_SERIES_CAPACITY) {
        const [oldest, oldestId] = idOfSeries.entries().next().value as [string, string];
        idOfSeries.delete(oldest);
        latestById.delete(oldestId);
      }
    }
    latestByHubProduct.set(hubProductKey(delta.hub, delta.product, delta.source_system), delta);
    const cellListeners = quoteListeners.get(quoteId);
    if (cellListeners) {
      for (const listener of cellListeners) listener(delta);
    }
  }

  for (const listener of flushListeners) {
    listener(batch);
  }
}

/** Buffer incoming live quote deltas and coalesce to a single frame flush. */
export function applyLiveQuoteDeltas(deltas: readonly LiveQuoteDelta[]): void {
  if (!deltas || deltas.length === 0) return;
  for (const delta of deltas) {
    if (!delta || typeof delta.quote_id !== "string" || !delta.quote_id) continue;
    pendingBatch.set(delta.quote_id, delta);
  }
  if (pendingBatch.size > 0) {
    scheduleFlush();
  }
}

/** Transient per-quote subscription (no React store selector churn). */
export function subscribeQuoteDelta(quoteId: string, listener: QuoteDeltaListener): () => void {
  const set = quoteListeners.get(quoteId) ?? new Set<QuoteDeltaListener>();
  set.add(listener);
  quoteListeners.set(quoteId, set);
  return () => {
    set.delete(listener);
    if (set.size === 0) quoteListeners.delete(quoteId);
  };
}

/** Subscribe to coalesced per-frame batches of live quote deltas. */
export function subscribeQuoteFlush(listener: QuoteFlushListener): () => void {
  flushListeners.add(listener);
  return () => {
    flushListeners.delete(listener);
  };
}

/** Latest pushed delta for a quote ID, if any arrived since hydration. */
export function getLatestQuoteDelta(quoteId: string): LiveQuoteDelta | undefined {
  return latestById.get(quoteId);
}

/** Latest pushed delta by `(hub, product, source_system)` tuple. */
export function getLatestQuoteDeltaByKey(
  hub: string,
  product: string,
  sourceSystem: string,
): LiveQuoteDelta | undefined {
  return latestByHubProduct.get(hubProductKey(hub, product, sourceSystem));
}

/**
 * Patch already-hydrated `MarketQuoteDTO` rows in place from a coalesced delta batch.
 *
 * Newest-wins per series (`app/data/quoteSequence.ts`): an older or repeated quote never
 * replaces a row, and a new `quote_id` of a known series (every tick) replaces that row's quote
 * id, prices and time. Preserves the server-authoritative fields (venue, instrument, delivery
 * window, freshness, simulated flag, resolved_price) and performs zero client-side FX or spread
 * arithmetic. Returns `unseenCount > 0` when a pushed series is not in the hydrated list so
 * callers can schedule a full server projection sync.
 */
export function patchMarketQuotesInPlace(
  existing: readonly MarketQuoteDTO[],
  batch: ReadonlyMap<string, LiveQuoteDelta>,
): QuoteReconciled {
  return reconcileQuotes(existing, batch.values());
}

/** Tests and the retention budget: how much this module holds. */
export function quoteFeedSizes(): { latestById: number; series: number; latestByHubProduct: number; pending: number; quoteListenerKeys: number; flushListeners: number } {
  return {
    latestById: latestById.size,
    series: idOfSeries.size,
    latestByHubProduct: latestByHubProduct.size,
    pending: pendingBatch.size,
    quoteListenerKeys: quoteListeners.size,
    flushListeners: flushListeners.size,
  };
}

/** Clear cached deltas on sign-out, principal change, or tests. */
export function clearQuoteFeed(): void {
  flushScheduled = false;
  if (rafId !== null && typeof globalThis.cancelAnimationFrame === "function") {
    globalThis.cancelAnimationFrame(rafId);
    rafId = null;
  }
  if (timerId !== null) {
    clearTimeout(timerId);
    timerId = null;
  }
  pendingBatch.clear();
  latestById.clear();
  idOfSeries.clear();
  latestByHubProduct.clear();
}
