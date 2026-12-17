/**
 * The Opportunities board's cold load has a budget (Desk -> Board, `?workspace=market&task=board`).
 *
 * The demo measured 20-45 s from sign-in until the board's prices stopped saying "reading…": on
 * one server every read of the cold load is computed beside the board's own market read, and the
 * load used to send the source list twice, Today twice and eighteen warm-up reads (the map's
 * 0.9 MB among them) on every page load. This pins what the load may send:
 *
 * - the store's part (identity, release, the workspace batch and the market lane): each endpoint
 *   at most once, at most `STORE_READS` in all, and of the heavy reads only the market projection,
 *   the portfolio projection and the source list;
 * - the board's own reads (`OpportunitiesScreen`): at most `BOARD_READS`, none of them heavy;
 * - the landing reads after sign-in: at most `LANDING_READS`, three of them the board's own keys;
 * - the warm-up is not part of a cold load (`warmUp.test.ts`: once per half hour, after the prices).
 *
 * Raising a number here is a decision about the board's load time: measure first
 * (`scripts/uat/cold_load_requests.mjs`, `scripts/ops/profile_read.py`).
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test, { after } from "node:test";

import { closeApiStoreHarness, loadApiStore, settle } from "./support/apiStoreHarness.ts";
import { AUTHENTICATED_AUTH_STATE } from "../src/stores/workspaceLoading.ts";
import { readStoreSource } from "./support/storeSource.ts";

after(closeApiStoreHarness);

/** The store's reads on a cold load of the board (identity, release, batch, market lane). */
export const STORE_READS = 26;
/** The board's own reads (prices come from the market lane). */
export const BOARD_READS = 15;
/** The landing reads started after sign-in. */
export const LANDING_READS = 5;
/** Heavy reads the board's cold load may send (large answers, or seconds of server time). */
export const ALLOWED_HEAVY = new Set(["marketContext", "portfolioSnapshot", "sources"]);
/** Heavy reads that belong to other screens and must never ride on the board's cold load. */
const OTHER_SCREENS_HEAVY = [
  "mapSituation",
  "scenarioContext",
  "reportCatalogue",
  "marketQuotes",
  "normalizedMarketObservations",
  "deskToday",
];
const HEAVY = new Set([...ALLOWED_HEAVY, ...OTHER_SCREENS_HEAVY]);

const trader = {
  principal_id: "p-trader",
  role: "ANALYST",
  roles: ["ANALYST"],
  permissions: ["market.read", "portfolio.read", "portfolio.write", "scenario.create", "review.read"],
};

test("the store's part of the board's cold load: each read once, within budget, heavy reads allowed only", async () => {
  const harness = await loadApiStore();
  const { store } = harness;
  harness.answer("me", () => ({ data: trader, meta: {} }));
  await store.getState().bootstrapIdentity();
  store.setState({ authState: AUTHENTICATED_AUTH_STATE });
  // The order useWorkspaceRuntime runs them in on the market workspace.
  const batch = store.getState().fetchWorkspace();
  const market = store.getState().refreshMarketData();
  await Promise.all([batch, market]);
  await settle();
  const methods = harness.calls.map((call) => call.method);
  const counts = new Map<string, number>();
  for (const method of methods) counts.set(method, (counts.get(method) ?? 0) + 1);
  // The batch's follow-up identity read is the store's own (`fetchMe`): one more /me.
  const repeated = [...counts].filter(([method, count]) => count > 1 && method !== "me");
  assert.deepEqual(repeated, [], "a read sent twice on one cold load");
  assert.ok(methods.length <= STORE_READS, `the store sent ${methods.length} reads (budget ${STORE_READS})`);
  const heavy = methods.filter((method) => HEAVY.has(method));
  assert.deepEqual(heavy.filter((method) => !ALLOWED_HEAVY.has(method)), [], "a heavy read of another screen");
  assert.ok(methods.includes("marketContext"), "the board's prices come from the market lane");
});

test("the board's own reads: within budget, none of another screen's heavy reads", () => {
  const screen = readFileSync(new URL("../src/components/opportunities/OpportunitiesScreen.tsx", import.meta.url), "utf8");
  // The top-level panel reads of the screen (per-row reads of an opened case are not the load's).
  const body = screen.slice(screen.indexOf("export function OpportunitiesScreen("));
  const reads = body.slice(0, body.indexOf("\n}\n")).match(/useCachedRead(<[^>]*>)?\(|useDeskToday\(/g) ?? [];
  assert.ok(reads.length > 0);
  assert.ok(reads.length <= BOARD_READS, `the board reads ${reads.length} (budget ${BOARD_READS})`);
  for (const heavy of ["api.mapSituation(", "api.scenarioContext(", "api.reportCatalogue(", "api.marketQuotes("]) {
    assert.equal(screen.includes(heavy), false, `${heavy} is another screen's read`);
  }
});

test("the landing reads after sign-in: within budget, the board's three share its keys", async () => {
  const harness = await loadApiStore();
  const { landingReads } = await harness.load<typeof import("../src/app/data/landingPrefetch.ts")>(
    "/src/app/data/landingPrefetch.ts",
  );
  const reads = landingReads(Date.parse("2026-12-14T09:00:00Z"));
  assert.ok(reads.length <= LANDING_READS, `${reads.length} landing reads (budget ${LANDING_READS})`);
  const screen = readFileSync(new URL("../src/components/opportunities/OpportunitiesScreen.tsx", import.meta.url), "utf8");
  for (const read of reads.filter((item) => item.area === "opportunities")) {
    const path = read.key.split("?")[0]!;
    assert.ok(screen.includes(`readKey("${path}"`), `${path}: the board reads the same key (one request)`);
  }
});

test("the stream's price notices do not re-read the source list while live (market lane)", () => {
  const store = readStoreSource();
  assert.match(store, /const readSources = marketSourcesWanted\(Date\.now\(\)\);/);
  // The live price path patches quotes in place; the snapshot is re-read on a gap, never per tick.
  const runtime = readFileSync(new URL("../src/app/hooks/useWorkspaceRuntime.ts", import.meta.url), "utf8");
  assert.match(runtime, /if \(!change\.quotes \|\| change\.quotes\.length === 0\) quoteJoin\.requestResync\("notice"\);/);
});
