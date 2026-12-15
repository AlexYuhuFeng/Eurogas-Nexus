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
import { observationSeries, dailyCloses, quoteHistoryPoints } from "../src/app/model/traderDetailModel.ts";
import { tickBudget, xValues } from "../src/components/ui/charts/chartModel.ts";
import { clearTicks, heldTicks, MAX_TICKS, recordQuoteTicks, recordTick, tickKey } from "../src/app/data/quoteTicks.ts";
import { boardContracts } from "../src/app/model/traderBoardModel.ts";
import {
  addDays,
  daysBetween,
  intradayState,
  intradaySummary,
  intradayTrace,
  MAX_BRIDGE_DAYS,
  MAX_QUOTE_GAP_MINUTES,
  priceWindow,
  type PricePoint,
} from "../src/app/model/traderDetailModel.ts";
import {
  evenTicks,
  gasDayTickLabel,
  gasDayTicks,
  isolatedIndices,
  timeTicks,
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

/* ------------------------------------------------------------------ a year of daily closes with a level step */

/** The demo's TTF month-ahead: one close a day, about 36-42 until 1 Dec, about 73-74 from 2 Dec. */
function demoYear(source = "DEMO_Sim", simulated?: boolean) {
  return Array.from({ length: 365 }, (_, day) => {
    const at = addDays("2025-12-14", day);
    const price = at >= "2026-12-02" ? 72.8 + (day % 4) * 0.45 : 36 + ((day * 7) % 60) / 10;
    return {
      observation_id: `o${day}`, market_venue: "SIM", product: "TTF month-ahead", price, unit: "MWh", currency: "EUR",
      period_start_utc: `${at}T00:00:00Z`, period_end_utc: `${at}T00:00:00Z`, observed_at_utc: `${at}T05:00:00+00:00`,
      source_system: source, metadata_json: {}, ...(simulated === undefined ? {} : { simulated }),
    };
  }).reverse();
}

const GAS_DAY = "2026-12-14";
function drawn(days: number) {
  const series = observationSeries(demoYear(), "TTF");
  const fromDay = addDays(GAS_DAY, -days);
  const window = priceWindow(dailyCloses(series.points, `${fromDay}T00:00:00Z`), fromDay, GAS_DAY);
  return { series, window, data: chart(window) };
}

test("a year of daily closes: the y axis covers 36 to 74, the x axis the whole window", () => {
  const { series, window, data } = drawn(366);
  assert.equal(series.points.length, 365);
  const range = valueRange(data)!;
  const values = window.values.filter((value): value is number => value !== null);
  assert.ok(range[0] <= Math.min(...values) && range[1] >= Math.max(...values));
  assert.ok(range[0] < 36 && range[1] > 74);
  const xs = xValues(data);
  assert.equal(xs.length, window.x.length);
  assert.equal(window.x[0], addDays(GAS_DAY, -366), "the window opens on its first day");
  assert.equal(window.x[window.x.length - 1], GAS_DAY);
  assert.deepEqual([...xs].sort((a, b) => a - b), xs, "x is ascending, as uPlot needs");
  assert.equal(new Set(xs).size, xs.length, "no two points share an x");
});

test("a month of it shows both levels, and the step is two adjacent days", () => {
  const { window, data } = drawn(31);
  const range = valueRange(data)!;
  assert.ok(range[0] < 40 && range[1] > 74, "both levels are on the axis");
  const step = window.values.findIndex((value, at) => value !== null && value > 70 && (window.values[at - 1] ?? 0) < 45 && window.values[at - 1] !== null);
  assert.ok(step > 0, "the first high day follows a low day directly");
  assert.equal(daysBetween(window.x[step - 1]!, window.x[step]!), 1);
});

test("date ticks are produced for a month and a year at the panel's width (about 430 px)", () => {
  for (const days of [31, 366]) {
    const { data } = drawn(days);
    const budget = tickBudget(378, 44);
    const ticks = gasDayTicks(data.x, budget);
    assert.ok(ticks.length >= 3 && ticks.length <= budget, `${days} days: ${ticks.length} ticks of at most ${budget}`);
    assert.ok(ticks.every((at) => at >= 0 && at < data.x.length));
    assert.equal(new Set(ticks.map((at) => gasDayTickLabel(data.x[at]!, days))).size, ticks.length, "labels are distinct");
  }
});

test("the server's own simulated flag decides, not the source's name", () => {
  const named = observationSeries(demoYear("DEMO_INDEX"), "TTF");
  assert.equal(named.simulated, false, "a source with no _sim suffix reads as real without the flag");
  const flagged = observationSeries(demoYear("DEMO_INDEX", true), "TTF");
  assert.equal(flagged.simulated, true);
  assert.equal(flagged.points.length, 365, "no row is dropped for the name of its source");
  const mixed = [...demoYear("DEMO_Sim", true).slice(0, 12), ...demoYear("DEMO_INDEX", false).slice(12)];
  assert.equal(observationSeries(mixed, "TTF").simulated, false, "real rows still win a mixed set");
});

test("today's stored quotes of the series are the trace: one class, this contract, one per instant", () => {
  const contracts = boardContracts("2026-12-14");
  const at = (minute: number) => `2026-12-14T08:${String(minute).padStart(2, "0")}:00Z`;
  const rows = [
    quote({ observed_at_utc: at(3), bid_price: 73.2, ask_price: 73.4 }),
    quote({ observed_at_utc: at(1), bid_price: 73.0, ask_price: 73.2 }),
    quote({ observed_at_utc: at(1), bid_price: 73.0, ask_price: 73.2 }),
    quote({ observed_at_utc: at(2), bid_price: 50, ask_price: 50, simulated: false }), // a real quote never joins a simulated line
    quote({ observed_at_utc: at(2), hub: "NBP" }),
    quote({ observed_at_utc: at(2), product: "day-ahead", delivery_start_utc: "2026-12-15T05:00:00Z", delivery_end_utc: "2026-12-16T05:00:00Z" }),
    quote({ observed_at_utc: "2026-12-13T20:00:00Z" }), // yesterday
  ];
  const points = quoteHistoryPoints(rows, contracts, "M1", "TTF", true, "2026-12-14T05:00:00.000Z");
  assert.deepEqual(points.map((point) => point.at), [at(1), at(3)]);
  assert.deepEqual(points.map((point) => Number(point.value.toFixed(1))), [73.1, 73.3]);
});

const at = (hhmm: string): string => `2026-12-14T${hhmm}:00Z`;

test("a stretch with no quotes breaks Today's line instead of drawing a flat price across it", () => {
  assert.equal(MAX_QUOTE_GAP_MINUTES, 15);
  // 22:07 to 22:11 (a restart) is one line; 22:20 to 22:49 (a suspended machine) is a gap.
  const points = [close(at("22:05"), 73.7), close(at("22:07"), 73.69), close(at("22:11"), 73.6), close(at("22:20"), 73.5), close(at("22:49"), 73.55)];
  const trace = intradayTrace(points);
  assert.deepEqual(trace.gaps, [at("22:20")]);
  assert.equal(trace.x.length, points.length + 1);
  assert.deepEqual(trace.values, [73.7, 73.69, 73.6, 73.5, null, 73.55]);
  // The empty instant sits just after the last quote before the gap, before the next quote.
  const empty = trace.x[trace.values.indexOf(null)]!;
  assert.ok(empty > at("22:20") && empty < at("22:49"));
  assert.deepEqual(trace.x, [...trace.x].sort(), "instants stay in order");
  assert.deepEqual(intradayTrace(points.slice(0, 3)).gaps, [], "quotes minutes apart are one line");
});

test("a closed session is a gap, not a flat price", () => {
  const trace = intradayTrace([close("2026-12-14T09:00:00Z", 70), close("2026-12-14T09:01:00Z", 70.1), close("2026-12-14T14:00:00Z", 71)]);
  assert.deepEqual(trace.gaps, ["2026-12-14T09:01:00Z"]);
  assert.equal(trace.values.filter((value) => value === null).length, 1);
});

test("a time axis ticks on the clock by the plot's width, never on top of each other", () => {
  const from = Date.parse(at("21:40")) / 1000;
  const to = Date.parse(at("22:50")) / 1000;
  for (const width of [426, 320, 900]) {
    const budget = tickBudget(width, 72);
    const ticks = timeTicks(from, to, budget);
    assert.ok(ticks.length >= 2 && ticks.length <= budget, `${width}px holds ${budget} labels`);
    const gaps = ticks.slice(1).map((tick, i) => tick - ticks[i]!);
    assert.ok(Math.min(...gaps) * (width / (to - from)) >= 72 - 1e-6, `${width}px: labels at least 72 px apart`);
    assert.ok(new Set(gaps).size === 1, "an even step");
    assert.ok(ticks.every((tick) => tick % 60 === 0 && tick >= from && tick <= to));
  }
  // The irregular points that overlapped (21:48 21:52 22:20) no longer decide the ticks.
  assert.deepEqual(timeTicks(from, to, 5).map((tick) => new Date(tick * 1000).toISOString().slice(11, 16)), ["21:45", "22:00", "22:15", "22:30", "22:45"]);
  assert.deepEqual(timeTicks(from, from + 30, 5), [from, from + 30], "a span under a minute gets its two ends");
});
