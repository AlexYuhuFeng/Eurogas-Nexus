/**
 * The Price history panel (Opportunities): the window it draws, where its line breaks, what its
 * y axis covers, and what Today says when it has no trace. Pure model tests, plus the history read
 * run against a controlled fetch through the real API transport.
 */
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { after, afterEach, before, test } from "node:test";
import { createServer } from "vite";

import type { MarketQuoteDTO } from "../src/api/client.ts";
import { clearTicks, heldTicks, MAX_TICKS, recordQuoteTicks, recordTick, tickKey } from "../src/app/data/quoteTicks.ts";
import { boardContracts } from "../src/app/model/traderBoardModel.ts";
import {
  addDays,
  daysBetween,
  intradayState,
  intradaySummary,
  MAX_BRIDGE_DAYS,
  priceWindow,
  type PricePoint,
} from "../src/app/model/traderDetailModel.ts";
import {
  evenTicks,
  gasDayTickLabel,
  gasDayTicks,
  isolatedIndices,
  valueRange,
  type ChartData,
} from "../src/components/ui/charts/chartModel.ts";

const close = (at: string, value: number): PricePoint => ({ at, value });
const run = (from: string, days: number, value: (day: number) => number): PricePoint[] =>
  Array.from({ length: days }, (_, day) => close(addDays(from, day), value(day)));

function chart(window: ReturnType<typeof priceWindow>): ChartData {
  return {
    axis: "gas-day",
    x: window.x,
    xTitle: "Gas day",
    unit: "EUR/MWh",
    series: [{ id: "close", label: "TTF", values: window.values, simulated: true }],
  };
}

test("day arithmetic is in whole gas days", () => {
  assert.equal(addDays("2026-12-13", 1), "2026-12-14");
  assert.equal(addDays("2026-12-31", 1), "2027-01-01");
  assert.equal(daysBetween("2026-11-13", "2026-12-13"), 30);
});

test("the y axis covers every point drawn, across a level step and a gap", () => {
  // The simulated level moved from about 40 to about 73 and the days between hold no price.
  const closes = [...run("2026-11-14", 10, (day) => 40 + day * 0.1), ...run("2026-12-10", 4, () => 73.4)];
  const window = priceWindow(closes, "2026-11-12", "2026-12-13");
  const range = valueRange(chart(window))!;
  const drawn = window.values.filter((value): value is number => value !== null);
  assert.ok(range[0] <= Math.min(...drawn), "the axis starts below the lowest close");
  assert.ok(range[1] >= Math.max(...drawn), "the axis ends above the highest close");
  assert.ok(range[0] < 41 && range[1] > 73.4, "both levels are on the axis");
});

test("a stretch with no prices is drawn as a gap, a weekend is not", () => {
  const monday = "2026-12-07";
  const weekend = [close("2026-12-04", 70), close(monday, 71)]; // Friday to Monday: 3 days
  const bridged = priceWindow(weekend, "2026-12-04", "2026-12-07");
  assert.deepEqual(bridged.x, ["2026-12-04", monday]);
  assert.deepEqual(bridged.gaps, []);
  assert.equal(daysBetween("2026-12-04", monday) <= MAX_BRIDGE_DAYS, true);

  const gap = priceWindow([close("2026-11-20", 40), close("2026-12-10", 73)], "2026-11-20", "2026-12-10");
  assert.deepEqual(gap.gaps, ["2026-11-20"]);
  // An empty day sits inside the gap, so the line stops after the last close before it.
  assert.deepEqual(gap.x, ["2026-11-20", "2026-11-21", "2026-12-10"]);
  assert.deepEqual(gap.values, [40, null, 73]);
});

test("a year with a few days of history shows them at the right and says where the history starts", () => {
  const window = priceWindow(run("2026-12-10", 4, () => 73.4), "2025-12-12", "2026-12-13");
  assert.equal(window.x[0], "2025-12-12", "the window opens at its start, empty");
  assert.equal(window.values[0], null);
  assert.deepEqual(window.x.slice(1, 5), ["2026-12-10", "2026-12-11", "2026-12-12", "2026-12-13"]);
  assert.equal(window.startsOn, "2026-12-10");
  // The last close is today: nothing is added after it.
  assert.equal(window.x.length, 5);
});

test("a history that reaches the window's start says nothing, and an unfinished day is padded", () => {
  const full = priceWindow(run("2026-11-12", 31, () => 70), "2026-11-12", "2026-12-13");
  assert.equal(full.startsOn, null);
  assert.equal(full.x[0], "2026-11-12");
  assert.equal(full.x[full.x.length - 1], "2026-12-13");
  const early = priceWindow([close("2026-11-12", 70), close("2026-11-13", 71)], "2026-11-12", "2026-11-14");
  assert.deepEqual(early.x, ["2026-11-12", "2026-11-13", "2026-11-14"]);
  assert.equal(early.values[2], null, "today has no close yet: drawn empty, never carried");
  assert.deepEqual(priceWindow([], "2026-11-12", "2026-12-13").x, []);
});

test("a price standing alone between gaps is marked, a line is not", () => {
  assert.deepEqual(isolatedIndices([null, null, 5, null, null]), [2]);
  assert.deepEqual(isolatedIndices([5, null, 6, 7, null, 8]), [0, 5]);
  assert.deepEqual(isolatedIndices([1, 2, 3]), []);
  assert.deepEqual(isolatedIndices([null, null]), []);
});

test("the x axis always names days: a window inside one month still gets labels", () => {
  const days = Array.from({ length: 31 }, (_, day) => addDays("2026-11-13", day));
  const ticks = gasDayTicks(days, 2);
  assert.ok(ticks.length >= 2, "two labels at least");
  assert.equal(ticks[0], 0);
  assert.equal(ticks[ticks.length - 1], days.length - 1);
  assert.deepEqual(evenTicks(5, 3), [0, 2, 4]);
  assert.deepEqual(evenTicks(0, 3), []);
  assert.equal(gasDayTickLabel("2026-12-01", 366), "Dec-26", "a year-long axis names its months");
  assert.equal(gasDayTickLabel("2026-12-01", 30), "1 Dec");
  assert.equal(gasDayTickLabel("2026-12-13", 366), "13 Dec");
});

/* ------------------------------------------------------------------ Today */

const START = "2026-12-13T05:00:00.000Z";
const summary = (points: PricePoint[]) => intradaySummary(points, START, null, "TTF");

test("Today says why it has no trace: reading, not quoted, or waiting for more prices", () => {
  const todayQuote = { observed_at_utc: "2026-12-13T09:00:00Z" };
  const oldQuote = { observed_at_utc: "2026-12-12T16:00:00Z" };
  const three = [close("2026-12-13T06:00:00Z", 73), close("2026-12-13T07:00:00Z", 73.1), close("2026-12-13T08:00:00Z", 73.2)];
  assert.equal(intradayState(summary(three), null, START, false).state, "trace");
  assert.equal(intradayState(summary([]), null, START, true).state, "reading", "the quote read is still running");
  assert.equal(intradayState(summary([]), null, START, false).state, "not_quoted", "no quote at all");
  assert.equal(intradayState(summary([]), oldQuote, START, false).state, "not_quoted", "newest quote is from an earlier day");
  const waiting = intradayState(summary(three.slice(0, 2)), todayQuote, START, false);
  assert.deepEqual(waiting, { state: "waiting", count: 2 }, "prices came today, fewer than a trace needs");
  assert.equal(intradayState(summary([]), todayQuote, START, false).state, "waiting");
});

function quote(over: Partial<MarketQuoteDTO>): MarketQuoteDTO {
  return {
    quote_id: "q", source_system: "DEMO_Sim", venue: "SIM", instrument_id: "i", hub: "TTF", product: "month-ahead",
    delivery_start_utc: "2027-01-01T05:00:00Z", delivery_end_utc: "2027-02-01T05:00:00Z",
    bid_price: 73, ask_price: 73.2, last_price: null, currency: "EUR", unit: "MWh",
    observed_at_utc: "2026-12-13T08:00:00Z", received_at_utc: "2026-12-13T08:00:00Z",
    source_reference: "s", freshness: "FRESH", quality_score: 1, simulated: true,
    ...over,
  } as MarketQuoteDTO;
}

test("prices received today are held per series and become Today's trace", () => {
  clearTicks();
  const contracts = boardContracts("2026-12-13");
  const ticks = [
    quote({ observed_at_utc: "2026-12-13T08:00:00Z", bid_price: 73, ask_price: 73.2 }),
    quote({ observed_at_utc: "2026-12-13T08:01:00Z", bid_price: 73.1, ask_price: 73.3 }),
    quote({ observed_at_utc: "2026-12-13T08:02:00Z", bid_price: 73.2, ask_price: 73.4 }),
    quote({ observed_at_utc: "2026-12-12T20:00:00Z", bid_price: 60, ask_price: 60.2 }), // yesterday: not held
    quote({ hub: "NBP", currency: "GBP", unit: "MWh", observed_at_utc: "2026-12-13T08:00:00Z" }),
  ];
  recordQuoteTicks(ticks, contracts, START);
  recordQuoteTicks(ticks, contracts, START); // a repeat holds nothing twice
  const held = heldTicks(tickKey("TTF", "M1", true), START);
  assert.deepEqual(held.map((point) => point.at), ["2026-12-13T08:00:00Z", "2026-12-13T08:01:00Z", "2026-12-13T08:02:00Z"]);
  assert.deepEqual(held.map((point) => Number(point.value.toFixed(2))), [73.1, 73.2, 73.3], "each point is the quote's own mid");
  assert.equal(heldTicks(tickKey("TTF", "M1", false), START).length, 0, "a real series never takes simulated prices");
  assert.equal(intradaySummary(held, START, null, "TTF").enough, true, "three held prices draw a trace");
  clearTicks();
  assert.equal(heldTicks(tickKey("TTF", "M1", true), START).length, 0);
});

test("held prices are bounded and ordered", () => {
  clearTicks();
  const key = tickKey("TTF", "M1", true);
  for (let at = MAX_TICKS + 20; at >= 0; at -= 1) {
    recordTick(key, { at: new Date(Date.parse("2026-12-13T06:00:00Z") + at * 1000).toISOString(), value: 70 + at / 1000 }, START);
  }
  const held = heldTicks(key, START);
  assert.equal(held.length, MAX_TICKS);
  assert.deepEqual(held.map((point) => point.at), [...held.map((point) => point.at)].sort());
  clearTicks();
});

/* ------------------------------------------------------------------ the history read */

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const originalFetch = globalThis.fetch;
let vite: Awaited<ReturnType<typeof createServer>>;
let api: {
  marketObservationHistory: (range: { from_utc: string; product: string }) => Promise<{ rows: Array<{ observation_id: string }>; complete: boolean }>;
};

before(async () => {
  vite = await createServer({
    root: ROOT,
    configFile: false,
    logLevel: "silent",
    appType: "custom",
    server: { middlewareMode: true, hmr: false },
    resolve: { alias: { "@": fileURLToPath(new URL("../src", import.meta.url)) } },
    esbuild: { jsx: "automatic" },
  });
  api = ((await vite.ssrLoadModule("/src/api/client.ts")) as { api: typeof api }).api;
});

after(async () => {
  await vite?.close();
});

afterEach(() => {
  globalThis.fetch = originalFetch;
  delete (globalThis as Record<string, unknown>).window;
  delete (globalThis as Record<string, unknown>).localStorage;
});

function stubBrowser(): void {
  const storage = new Map<string, string>([["eurogas.settings.api_token", "test-token"]]);
  (globalThis as Record<string, unknown>).window = { location: { origin: "http://localhost", protocol: "http:", hostname: "localhost" } };
  (globalThis as Record<string, unknown>).localStorage = {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
    removeItem: (key: string) => storage.delete(key),
    clear: () => storage.clear(),
  };
}

const reply = (body: unknown): Response => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const continuation = (cursor: string | null) => ({ anchor_utc: "2026-12-13T10:00:00+00:00", limit: 1000, returned: 1, has_more: cursor !== null, cursor });

test("a price history read follows the pages, newest first, and says when it is complete", async () => {
  stubBrowser();
  const urls: URL[] = [];
  (globalThis as Record<string, unknown>).fetch = async (input: string | URL) => {
    const url = new URL(String(input));
    urls.push(url);
    return reply(url.searchParams.get("cursor") === null
      ? { data: [{ observation_id: "new" }], meta: { continuation: continuation("c1") } }
      : { data: [{ observation_id: "old" }], meta: { continuation: continuation(null) } });
  };
  const answer = await api.marketObservationHistory({ from_utc: "2025-12-12T00:00:00Z", product: "TTF month-ahead" });
  assert.deepEqual(answer.rows.map((row) => row.observation_id), ["new", "old"]);
  assert.equal(answer.complete, true);
  assert.equal(urls.length, 2);
  assert.equal(urls[1]!.searchParams.get("cursor"), "c1");
  assert.equal(urls[0]!.searchParams.get("product"), "TTF month-ahead");
  assert.equal(urls[0]!.searchParams.get("limit"), "1000");
});

test("a history walk that stops at the page cap says it did not reach the window's start", async () => {
  stubBrowser();
  let reads = 0;
  (globalThis as Record<string, unknown>).fetch = async () => {
    reads += 1;
    return reply({ data: [{ observation_id: `o${reads}` }], meta: { continuation: continuation(`c${reads}`) } });
  };
  const answer = await api.marketObservationHistory({ from_utc: "2025-12-12T00:00:00Z", product: "TTF month-ahead" });
  assert.equal(reads, 8);
  assert.equal(answer.rows.length, 8);
  assert.equal(answer.complete, false);
});
