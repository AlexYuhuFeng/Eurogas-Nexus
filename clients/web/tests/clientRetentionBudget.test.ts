/**
 * What the client holds after hours of live prices is bounded (the demo's browser ran out of
 * memory after an afternoon: about +1 MB a minute on an idle board, 15 Dec 2026).
 *
 * This drives the real store and the real live path the way the board mounts it
 * (`useWorkspaceRuntime` on the market workspace, through the shared hook probe) with fake
 * timers: a fake stream sends the demo feed's shape, 216 series re-quoted every 15 s with a new
 * quote id each (the stream carries deltas), a heartbeat every 5 s, and the board's own
 * reconciliation reads of the market snapshot. The Today chart's recording of every quote the
 * window hears (`TraderDetail`) is emulated on each change of the store's quotes.
 *
 * It counts every collection the stores and the module caches hold at minutes 1, 5, 30, 60 and
 * 120 (and the heap after a full GC when run with `--expose-gc`), and pins:
 *
 * - nothing but the Today trace grows between minute 30 and minute 120 (a cache keyed by quote
 *   id, a listener set or a journal that grows with ticks fails here);
 * - the Today trace of a series holds every quote of the last hour and one per ten minutes
 *   before it (the server's own thinning of quote history), so past the first hour it grows by
 *   at most one point per ten minutes, not one per tick;
 * - the total stays within `RETAINED_BUDGET`.
 */
import assert from "node:assert/strict";
import test, { after, mock } from "node:test";

import type { LiveQuoteDelta } from "../src/app/data/liveStream.ts";
import type { MarketQuoteDTO } from "../src/api/types/market.ts";
import { AUTHENTICATED_AUTH_STATE } from "../src/stores/workspaceLoading.ts";
import { apiRegistry } from "./support/mockApiClient.ts";
import { closeApiStoreHarness, loadApiStore } from "./support/apiStoreHarness.ts";
import { HookProbe } from "./support/hookProbe.ts";
import { collectionSizes, grown, heapAfterGcMb, merged, total, type Sizes } from "./support/retention.ts";

after(closeApiStoreHarness);

/** The demo feed: 216 instruments, each re-quoted about every 15 s. */
const SERIES = 216;
const TICK_MS = 15_000;
const STEP_MS = 5_000;
/** Within one gas day (05:00 UTC to 05:00 UTC), so the whole run is "today". */
const START = Date.parse("2026-12-15T06:00:00Z");
const GAS_DAY_START = "2026-12-15T05:00:00Z";
/** Everything the stores and caches hold after two hours of ticks, in collection entries. */
export const RETAINED_BUDGET = 80_000;

const flush = async () => {
  for (let i = 0; i < 4; i += 1) await new Promise((resolve) => setImmediate(resolve));
};

function seriesOf(index: number) {
  return { hub: `H${index % 12}`, product: `p${Math.floor(index / 12)}` };
}

function quoteRow(index: number, seq: number, at: string, bid: number): MarketQuoteDTO {
  const { hub, product } = seriesOf(index);
  return {
    quote_id: `q-${index}-${seq}`, source_system: "EEX", venue: "EEX", instrument_id: `${hub}-${product}`, hub,
    product, delivery_start_utc: "2026-12-16T05:00:00Z", delivery_end_utc: "2026-12-17T05:00:00Z",
    bid_price: bid, ask_price: bid + 0.25, last_price: null, currency: "EUR", unit: "MWh", observed_at_utc: at,
    received_at_utc: at, source_reference: "feed:EEX", freshness: "streaming", quality_score: 1, simulated: true,
  } as MarketQuoteDTO;
}

function delta(row: MarketQuoteDTO): LiveQuoteDelta {
  return {
    quote_id: row.quote_id, hub: row.hub, product: row.product, bid_price: row.bid_price, ask_price: row.ask_price,
    last_price: row.last_price, currency: row.currency, source_system: row.source_system, observed_at_utc: row.observed_at_utc,
    instrument_id: row.instrument_id, delivery_start_utc: row.delivery_start_utc, delivery_end_utc: row.delivery_end_utc,
  };
}

function projection(rows: MarketQuoteDTO[], asOf: string): Record<string, unknown> {
  return {
    projection: "market-context",
    projection_version: "market-context/v1",
    as_of_utc: asOf,
    time_basis: { basis: "as_of_instant", gas_day: "2026-12-15", gas_day_calendar: "EU-CAM-UTC-2025" },
    slices: { quotes: { available: true, row_count: rows.length, rows } },
  };
}

test("two hours of live prices: nothing grows with ticks, the Today trace is thinned like the server's", async () => {
  const g = globalThis as Record<string, unknown>;
  if (!g.window) g.window = globalThis;
  g.document = { visibilityState: "visible", addEventListener: () => undefined, removeEventListener: () => undefined };

  const harness = await loadApiStore();
  const live = await harness.load<typeof import("../src/app/data/liveStream.ts")>("/src/app/data/liveStream.ts");
  const feed = await harness.load<typeof import("../src/stores/quoteFeed.ts")>("/src/stores/quoteFeed.ts");
  const ticks = await harness.load<typeof import("../src/app/data/quoteTicks.ts")>("/src/app/data/quoteTicks.ts");
  const join = await harness.load<typeof import("../src/app/data/quoteSequence.ts")>("/src/app/data/quoteSequence.ts");
  const reads = await harness.load<typeof import("../src/app/data/readCache.ts")>("/src/app/data/readCache.ts");
  const runtime = await harness.load<typeof import("../src/app/hooks/useWorkspaceRuntime.ts")>("/src/app/hooks/useWorkspaceRuntime.ts");
  const { store } = harness;
  type FullStore = typeof store & { subscribe: (listener: (state: { marketQuotes: MarketQuoteDTO[] }, previous: { marketQuotes: MarketQuoteDTO[] }) => void) => () => void };

  mock.timers.enable({ apis: ["setTimeout", "setInterval", "Date"], now: START });
  let probe: HookProbe<unknown, void> | null = null;
  try {
    // The feed's state: the newest quote of every series.
    let seq = 0;
    const iso = () => new Date(Date.now()).toISOString();
    let rows = Array.from({ length: SERIES }, (_, index) => quoteRow(index, seq, iso(), 30 + (index % 7)));
    harness.answer("me", () => ({
      data: { principal_id: "p-trader", role: "ANALYST", roles: ["ANALYST"], permissions: ["market.read", "portfolio.read"] },
      meta: {},
    }));
    harness.answer("marketContext", () => ({ data: projection(rows, iso()), meta: {} }));
    await store.getState().fetchMe();
    store.setState({ authState: AUTHENTICATED_AUTH_STATE });
    await flush();

    // The Today chart records every quote the window hears (TraderDetail's `recordQuoteTicks`).
    (store as FullStore).subscribe((state, previous) => {
      if (state.marketQuotes === previous.marketQuotes) return;
      for (const row of state.marketQuotes) {
        ticks.recordTick(ticks.tickKey(row.hub, row.product, true), { at: row.observed_at_utc, value: row.bid_price ?? 0 }, GAS_DAY_START);
      }
    });

    const state = store.getState() as unknown as {
      refreshMarketData: () => Promise<void>;
      applyLiveQuotePatch: (batch: ReadonlyMap<string, LiveQuoteDelta>) => { patchedCount: number; unseenCount: number };
    };
    const noop = async () => undefined;
    probe = new HookProbe(runtime.useWorkspaceRuntime as (props: unknown) => void, {
      authState: AUTHENTICATED_AUTH_STATE,
      activeWorkspace: "market",
      streamingActive: true,
      bootstrapIdentity: noop,
      fetchWorkspace: noop,
      refreshMarketData: state.refreshMarketData,
      applyLiveQuotePatch: state.applyLiveQuotePatch,
      refreshMonitoring: noop,
    });
    live.setLiveEnabled(true);
    await flush();
    const path = Object.keys(apiRegistry().streams).find((key) => key.startsWith("/stream/live?"));
    assert.ok(path, "the board opened the tab's live stream");
    const handlers = apiRegistry().streams[path];
    handlers.ready?.({ event_id: "e-0" });

    const samples = new Map<number, { sizes: Sizes; heap: number | null }>();
    const measure = (minute: number) => {
      const sizes = merged({
        store: collectionSizes(store.getState()),
        quoteFeed: feed.quoteFeedSizes(),
        quoteTicks: ticks.quoteTickSizes(),
        readCache: reads.readCacheSizes(),
        live: live.liveStreamSizes(),
        join: { journal: join.quoteJoin.journalSize() },
      });
      samples.set(minute, { sizes, heap: heapAfterGcMb() });
    };

    const MINUTES = [1, 5, 30, 60, 120];
    const end = START + 120 * 60_000;
    let nextTick = START + TICK_MS;
    for (let at = START + STEP_MS; at <= end; at += STEP_MS) {
      mock.timers.tick(STEP_MS);
      handlers.heartbeat?.({ event_id: `h-${at}` });
      if (at >= nextTick) {
        nextTick += TICK_MS;
        seq += 1;
        rows = rows.map((row, index) => quoteRow(index, seq, iso(), (row.bid_price ?? 30) + ((seq + index) % 3 === 0 ? 0.05 : -0.05)));
        handlers.change?.({ topic: "prices", changed_at: iso(), event_id: `e-${seq}`, quotes: rows.map(delta), quotes_total: SERIES });
        // The coalesced frame (16 ms timer in Node) and the store's answers.
        mock.timers.tick(20);
      }
      await flush();
      const minute = (at - START) / 60_000;
      if (MINUTES.includes(minute)) measure(minute);
    }

    const at = (minute: number) => samples.get(minute)!.sizes;
    const report = MINUTES.map((minute) => {
      const { sizes, heap } = samples.get(minute)!;
      return `min ${minute}: total ${total(sizes)} (feed.latestById ${sizes["quoteFeed.latestById"]}, ticks ${sizes["quoteTicks.points"]}, longest ${sizes["quoteTicks.longest"]}, store.marketQuotes ${sizes["store.marketQuotes"]})${heap === null ? "" : `, heap ${heap} MB`}`;
    });
    console.log(report.join("\n"));

    // The quotes shown are the newest tick (nothing here may cost freshness).
    const shown = (store.getState().marketQuotes as MarketQuoteDTO[]).map((row) => row.quote_id).sort();
    assert.deepEqual(shown, rows.map((row) => row.quote_id).sort(), "the board holds the newest quote of every series");

    // Nothing but the Today trace grows between minute 30 and minute 120.
    const tickPaths = new Set(["quoteTicks.points", "quoteTicks.longest"]);
    const growing = grown(at(30), at(120), 2).filter(([path]) => !tickPaths.has(path));
    assert.deepEqual(growing, [], `collections that grew with time (path, minute 30, minute 120): ${JSON.stringify(growing)}`);

    // The Today trace: every quote of the last hour, one per ten minutes before it.
    const perHourRaw = 3_600_000 / TICK_MS;
    assert.ok(at(120)["quoteTicks.longest"]! <= perHourRaw + 1 + 6 + 1, `a series holds ${at(120)["quoteTicks.longest"]} points after two hours`);
    const lateGrowth = at(120)["quoteTicks.points"]! - at(60)["quoteTicks.points"]!;
    assert.ok(lateGrowth <= SERIES * 7, `the Today trace grew by ${lateGrowth} points in the second hour (at most one per ten minutes a series)`);

    assert.ok(total(at(120)) <= RETAINED_BUDGET, `${total(at(120))} entries held after two hours (budget ${RETAINED_BUDGET})`);
  } finally {
    probe?.unmount();
    live.setLiveEnabled(false);
    mock.timers.reset();
  }
});

test("the Today trace: the last hour raw, the last of each ten minutes before it, a new gas day drops the old", async () => {
  const harness = await loadApiStore();
  const ticks = await harness.load<typeof import("../src/app/data/quoteTicks.ts")>("/src/app/data/quoteTicks.ts");
  ticks.clearTicks();
  const key = ticks.tickKey("TTF", "DA", false);
  const base = Date.parse("2026-12-15T06:00:00Z");
  const at = (ms: number) => new Date(ms).toISOString();
  // Three hours of a tick every 15 s.
  for (let ms = base; ms <= base + 3 * 3_600_000; ms += 15_000) ticks.recordTick(key, { at: at(ms), value: ms / 1e9 }, GAS_DAY_START);
  const held = ticks.heldTicks(key, GAS_DAY_START);
  const newest = base + 3 * 3_600_000;
  assert.equal(held.at(-1)?.at, at(newest), "the newest tick is always held");
  const rawFrom = newest - ticks.RAW_KEEP_MS;
  const raw = held.filter((point) => Date.parse(point.at) >= Math.floor(rawFrom / ticks.THIN_BUCKET_MS) * ticks.THIN_BUCKET_MS);
  assert.ok(raw.length >= ticks.RAW_KEEP_MS / 15_000, "every tick of the last hour is held");
  const older = held.filter((point) => !raw.includes(point));
  // Two hours before the raw one: twelve ten-minute buckets, the last tick of each.
  assert.equal(older.length, 12);
  for (const point of older) assert.equal((Date.parse(point.at) + 15_000) % ticks.THIN_BUCKET_MS, 0, `${point.at} is the last tick of its bucket`);
  // Consecutive points are never further apart than the chart joins (15 minutes).
  for (let i = 1; i < held.length; i += 1) assert.ok(Date.parse(held[i].at) - Date.parse(held[i - 1].at) <= ticks.THIN_BUCKET_MS);
  // A repeat is ignored; a late tick in a thinned bucket does not undo the thinning.
  assert.equal(ticks.recordTick(key, { at: at(newest), value: 1 }, GAS_DAY_START), false);
  ticks.recordTick(key, { at: at(base + 30_000 + 1), value: 1 }, GAS_DAY_START);
  assert.equal(ticks.quoteTickSizes().points, held.length);
  // The next gas day: the old day's points go, for this series and for one that never ticks again.
  ticks.recordTick(ticks.tickKey("NBP", "DA", false), { at: at(newest), value: 80 }, GAS_DAY_START);
  ticks.recordTick(key, { at: "2026-12-16T05:00:15.000Z", value: 31 }, "2026-12-16T05:00:00Z");
  assert.deepEqual(ticks.quoteTickSizes(), { series: 1, points: 1, longest: 1 });
  ticks.clearTicks();
});

test("a snapshot re-read that repeats what is held changes no reference; a tick replaces only its own row", async () => {
  const harness = await loadApiStore();
  const { store } = harness;
  harness.answer("me", () => ({
    data: { principal_id: "p-trader", role: "ANALYST", roles: ["ANALYST"], permissions: ["market.read", "portfolio.read"] },
    meta: {},
  }));
  const at = "2026-12-15T10:00:00.000Z";
  const rows = Array.from({ length: SERIES }, (_, index) => quoteRow(index, 0, at, 30));
  // Every answer is a fresh parse (new objects), as from the network.
  harness.answer("marketContext", () => ({ data: JSON.parse(JSON.stringify(projection(rows, at))), meta: {} }));
  await store.getState().fetchMe();
  store.setState({ authState: AUTHENTICATED_AUTH_STATE });
  await store.getState().refreshMarketData();
  const held = store.getState().marketQuotes as MarketQuoteDTO[];
  assert.equal(held.length, SERIES);
  await store.getState().refreshMarketData();
  assert.equal(store.getState().marketQuotes, held, "the same snapshot again keeps the held quotes array");

  // One series ticks: one row is new, the other 215 are the held objects.
  const state = store.getState() as unknown as { applyLiveQuotePatch: (batch: ReadonlyMap<string, LiveQuoteDelta>) => unknown };
  const next = quoteRow(7, 1, "2026-12-15T10:00:15.000Z", 30.5);
  state.applyLiveQuotePatch(new Map([[next.quote_id, delta(next)]]));
  const patched = store.getState().marketQuotes as MarketQuoteDTO[];
  assert.notEqual(patched, held);
  assert.equal(patched.filter((row, index) => row !== held[index]).length, 1, "a tick re-creates only its own row");
  assert.equal(patched[7].bid_price, 30.5, "the tick is shown");
});
