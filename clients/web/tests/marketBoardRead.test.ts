/**
 * The board's prices read on a slow server (the demo's price board said "reading…" in every cell
 * for good while the market read took 5-7 s):
 *
 * - a late answer is still shown (the market lane's bound is no longer the 10 s workspace bound
 *   that abandoned it and asked again);
 * - one market read at a time: ticks, notices and the batch never stack a second one, and the
 *   workspace batch no longer reads the quotes the market lane reads itself;
 * - a failed read proves no series absent from the board (it used to silence the reads the live
 *   stream asks for, for every series it had seen meanwhile);
 * - the board says "reading", then "slow" with a retry, or "failed" with a retry - never
 *   "reading" for good, and never "no source" for a read that did not answer.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test, { after, mock } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type { LiveQuoteDelta } from "../src/app/data/liveStream.ts";
import type { MarketQuoteDTO } from "../src/api/types/market.ts";
import { PRICES_SLOW_AFTER_MS, pricesReadState } from "../src/app/model/opportunitiesScreenModel.ts";
import { BOARD_HUBS, boardContracts, buildBoard } from "../src/app/model/traderBoardModel.ts";
import { AUTHENTICATED_AUTH_STATE, DEFAULT_WORKSPACE_READ_TIMEOUT_MS, MARKET_READ_TIMEOUT_MS } from "../src/stores/workspaceLoading.ts";
import { MARKET_SOURCES_SAFETY_MS, marketReadWantsSources } from "../src/stores/workspaceReadScope.ts";
import { closeApiStoreHarness, deferred, loadApiStore, settle } from "./support/apiStoreHarness.ts";
import { readStoreSource } from "./support/storeSource.ts";

after(closeApiStoreHarness);

const h = React.createElement;
const t = (key: string) => key;
const AT = "2026-12-09T10:00:02Z";

function row(id: string, at = AT): MarketQuoteDTO {
  return {
    quote_id: id, source_system: "EEX", venue: "EEX", instrument_id: "EEX-TTF-DA", hub: "TTF",
    product: "day-ahead", delivery_start_utc: "2026-12-10T05:00:00Z", delivery_end_utc: "2026-12-11T05:00:00Z",
    bid_price: 30, ask_price: 31, last_price: null, currency: "EUR", unit: "MWh", observed_at_utc: at,
    received_at_utc: at, source_reference: "feed:EEX", freshness: "streaming", quality_score: 1, simulated: false,
  } as MarketQuoteDTO;
}

function projection(rows: MarketQuoteDTO[]): Record<string, unknown> {
  return {
    projection: "market-context",
    projection_version: "market-context/v1",
    as_of_utc: "2026-12-09T10:00:00+00:00",
    time_basis: { basis: "as_of_instant", gas_day: "2026-12-09", gas_day_calendar: "EU-CAM-UTC-2025" },
    slices: { quotes: { available: true, row_count: rows.length, rows } },
  };
}

function unseenDelta(id: string): LiveQuoteDelta {
  return {
    quote_id: id, hub: "NBP", product: "day-ahead", bid_price: 80, ask_price: 81, last_price: null,
    currency: "GBX", source_system: "ICE", observed_at_utc: AT, instrument_id: "ICE-NBP-DA",
    delivery_start_utc: "2026-12-10T05:00:00Z", delivery_end_utc: "2026-12-11T05:00:00Z",
  };
}

/** Let the store's promises run while the timers are the test's (no timer of its own). */
async function flushMicrotasks(): Promise<void> {
  for (let turn = 0; turn < 50; turn += 1) await Promise.resolve();
}

const marketReads = (calls: ReadonlyArray<{ method: string }>) => calls.filter((call) => call.method === "marketContext").length;

/** A handler that answers when the test says so, and rejects when its request is aborted. */
function heldAnswer() {
  const answer = deferred<unknown>();
  let aborted = false;
  const handler = (_query: unknown, options?: { signal?: AbortSignal; onDispatch?: () => void }) => {
    // The real client says when the request leaves: the read's own bound starts there.
    options?.onDispatch?.();
    options?.signal?.addEventListener("abort", () => {
      aborted = true;
      answer.reject(Object.assign(new Error("aborted"), { name: "AbortError" }));
    });
    return answer.promise;
  };
  return { answer, handler, aborted: () => aborted };
}

test("the market lane's bound is far above the workspace bound the slow read used to die at", () => {
  assert.ok(MARKET_READ_TIMEOUT_MS >= 4 * DEFAULT_WORKSPACE_READ_TIMEOUT_MS);
  assert.ok(PRICES_SLOW_AFTER_MS < DEFAULT_WORKSPACE_READ_TIMEOUT_MS, "the board says 'slow' before the old bound");
});

test("an answer that comes after 15 s is still written to the board", async () => {
  const harness = await loadApiStore();
  const { store } = harness;
  store.setState({ authState: AUTHENTICATED_AUTH_STATE });
  const held = heldAnswer();
  harness.answer("marketContext", held.handler);
  mock.timers.enable({ apis: ["setTimeout", "Date"], now: Date.parse("2026-12-09T10:00:00Z") });
  try {
    const read = store.getState().refreshMarketData();
    await flushMicrotasks();
    assert.equal(store.getState().marketReadStartedAtMs, Date.parse("2026-12-09T10:00:00Z"));
    mock.timers.tick(15_000);
    await flushMicrotasks();
    assert.equal(held.aborted(), false, "the read is still open past the workspace bound");
    held.answer.resolve({ data: projection([row("q1")]), meta: {} });
    await read;
    await flushMicrotasks();
  } finally {
    mock.timers.reset();
  }
  assert.deepEqual(store.getState().marketQuotes.map((quote) => (quote as MarketQuoteDTO).quote_id), ["q1"]);
  assert.equal(store.getState().marketReadStartedAtMs, null);
  assert.equal(store.getState().endpointErrors.marketContext, undefined);
});

test("one market read at a time: re-asking while it is in flight issues no second request", async () => {
  const harness = await loadApiStore();
  const { store } = harness;
  store.setState({ authState: AUTHENTICATED_AUTH_STATE });
  const held = heldAnswer();
  harness.answer("marketContext", held.handler);
  const first = store.getState().refreshMarketData();
  await settle();
  for (let tick = 0; tick < 5; tick += 1) await store.getState().refreshMarketData();
  assert.equal(marketReads(harness.calls), 1);
  held.answer.resolve({ data: projection([row("q1")]), meta: {} });
  await first;
  await settle();
  assert.equal(marketReads(harness.calls), 1);
});

test("a failed market read proves no series absent: the live stream may still ask for it", async () => {
  const harness = await loadApiStore();
  const { store } = harness;
  store.setState({ authState: AUTHENTICATED_AUTH_STATE });
  const held = heldAnswer();
  harness.answer("marketContext", held.handler);
  const read = store.getState().refreshMarketData();
  await settle();
  // A tick of a series the empty board does not hold, while the read is on its way.
  const during = store.getState().applyLiveQuotePatch(new Map([["n1", unseenDelta("n1")]]));
  assert.equal(during.unseenCount, 0, "the read in flight is expected to answer it");
  held.answer.reject(new Error("upstream timed out"));
  await read;
  await settle();
  assert.ok(store.getState().endpointErrors.marketContext, "the failure is recorded for the board");
  assert.equal(store.getState().marketReadStartedAtMs, null);
  const after = store.getState().applyLiveQuotePatch(new Map([["n2", { ...unseenDelta("n2"), observed_at_utc: "2026-12-09T10:00:03Z" }]]));
  assert.equal(after.unseenCount, 1, "the failed read did not answer it, so it still asks for a read");
});

test("the board's retry abandons the read in flight and issues exactly one; the abandoned answer is not written", async () => {
  const harness = await loadApiStore();
  const { store } = harness;
  store.setState({ authState: AUTHENTICATED_AUTH_STATE });
  const slow = heldAnswer();
  harness.answer("marketContext", slow.handler);
  const first = store.getState().refreshMarketData();
  await settle();
  const fresh = heldAnswer();
  harness.answer("marketContext", fresh.handler);
  const retry = store.getState().retryMarketData();
  await settle();
  assert.equal(slow.aborted(), true);
  assert.equal(marketReads(harness.calls), 2);
  await first;
  assert.notEqual(store.getState().marketReadStartedAtMs, null, "the retry's read is the one in flight");
  fresh.answer.resolve({ data: projection([row("q2")]), meta: {} });
  await retry;
  await settle();
  assert.deepEqual(store.getState().marketQuotes.map((quote) => (quote as MarketQuoteDTO).quote_id), ["q2"]);
  assert.equal(store.getState().marketReadStartedAtMs, null);
  assert.equal(store.getState().endpointErrors.marketContext, undefined);
});

test("the workspace batch does not read the quotes the market lane reads itself", async () => {
  const harness = await loadApiStore();
  const { store } = harness;
  store.setState({ authState: AUTHENTICATED_AUTH_STATE });
  harness.answer("marketContext", () => ({ data: projection([row("q1")]), meta: {} }));
  // The order the app runs them in: the batch starts, then the market workspace's own read.
  const batch = store.getState().fetchWorkspace();
  const market = store.getState().refreshMarketData();
  await Promise.all([batch, market]);
  await settle();
  const methods = harness.calls.map((call) => call.method);
  for (const owned of ["marketQuotes", "normalizedMarketObservations", "marketSpreads", "intradayOpportunities", "monitoringAlerts"]) {
    assert.equal(methods.includes(owned), false, `${owned} is the market lane's, read once by it`);
  }
  assert.equal(methods.filter((method) => method === "fxRates").length, 1, "fx is read once, by the lane");
  assert.equal(methods.filter((method) => method === "sources").length, 1, "the source list too");
  assert.ok(methods.includes("nodes") && methods.includes("flowObservations"), "the rest of the batch still runs");
  assert.deepEqual(store.getState().marketQuotes.map((quote) => (quote as MarketQuoteDTO).quote_id), ["q1"]);
});

test("the prices read state: reading, then slow past the bound, failed when it ended in failure", () => {
  const since = 1_000_000;
  const at = (ms: number) => ({ hasQuotes: false, pendingSinceMs: since, failed: false, nowMs: since + ms });
  assert.equal(pricesReadState(at(0)), "reading");
  assert.equal(pricesReadState(at(PRICES_SLOW_AFTER_MS - 1)), "reading");
  assert.equal(pricesReadState(at(PRICES_SLOW_AFTER_MS)), "slow");
  assert.equal(pricesReadState(at(10 * 60_000)), "slow", "while the read is open it says slow, not reading");
  // A read in flight after a failure is reading (the retry), not failed.
  assert.equal(pricesReadState({ ...at(0), failed: true }), "reading");
  assert.equal(pricesReadState({ hasQuotes: false, pendingSinceMs: null, failed: true, nowMs: since }), "failed");
  assert.equal(pricesReadState({ hasQuotes: false, pendingSinceMs: null, failed: false, nowMs: since }), "settled");
  assert.equal(pricesReadState({ hasQuotes: true, pendingSinceMs: since, failed: true, nowMs: since + 60_000 }), "settled");
});

test("a failed read: cells show a dash, never 'no source', and the board offers a retry in both languages", async () => {
  const contracts = boardContracts("2026-11-27");
  const cells = buildBoard([], contracts, BOARD_HUBS, Date.parse("2026-11-27T10:00:00Z"));
  const { load } = await loadApiStore();
  const { PriceBoard } = await load<typeof import("../src/components/TraderScreen.tsx")>("/src/components/TraderScreen.tsx");
  const html = renderToStaticMarkup(h(PriceBoard, { contracts, cells, t, onSelect: () => undefined, unread: true }));
  assert.equal(html.match(/data-unread="/g)?.length, 60);
  assert.doesNotMatch(html, /data-no-source=|data-reading=/);

  const screen = readFileSync(new URL("../src/components/opportunities/OpportunitiesScreen.tsx", import.meta.url), "utf8");
  assert.match(screen, /data-prices-read="slow"/);
  assert.match(screen, /data-prices-read="failed"/);
  for (const lang of ["en", "zh"]) {
    const words = JSON.parse(readFileSync(new URL(`../src/i18n/${lang}.json`, import.meta.url), "utf8")) as Record<string, string>;
    assert.ok(words["opp.prices.slow"], `${lang}: opp.prices.slow`);
    assert.ok(words["opp.error.prices"], `${lang}: opp.error.prices`);
  }
});

test("while the stream is up a price notice's re-read leaves the source list out; a sources notice reads it", () => {
  const at = 1_000_000;
  const read = (overrides: Partial<Parameters<typeof marketReadWantsSources>[0]>) =>
    marketReadWantsSources({ due: false, live: true, nowMs: at, lastReadAtMs: at - 2_000, ...overrides });
  assert.equal(read({}), false, "a quote re-read two seconds after the last sources read");
  assert.equal(read({ due: true }), true, "a sources notice or a reconnect");
  assert.equal(read({ live: false }), true, "the stream is down: every market read, as before");
  assert.equal(read({ lastReadAtMs: at - MARKET_SOURCES_SAFETY_MS }), true, "the safety interval");
  assert.ok(MARKET_SOURCES_SAFETY_MS <= 60_000, "never staler than the market lane's own safety read");
});

test("a sources notice marks the source list due before the market re-read (and a fresh store reads it)", () => {
  const runtime = readFileSync(new URL("../src/app/hooks/useWorkspaceRuntime.ts", import.meta.url), "utf8");
  assert.match(runtime, /noteMarketSourcesChanged\(\);\s*readMarket\(\);/);
  assert.match(runtime, /useLiveTopics\(\["sources"\], readMarketAndSources/);
  const store = readStoreSource();
  assert.match(store, /marketSourcesDue: true,/);
  assert.match(store, /const sourcesPromise = readSources \? loadWorkspaceEndpoint\(api\.sources, options\) : null;/);
});
