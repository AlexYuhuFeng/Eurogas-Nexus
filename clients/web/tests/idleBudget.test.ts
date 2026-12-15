/**
 * An idle Opportunities page has a request budget (stream live, nobody touching it).
 *
 * The demo showed about one request a second on an idle page (about 20 in 20 s), on one API worker:
 * each bare price notice (no inline quotes) re-read the market snapshot, at most once per soft
 * floor (2 s then), and every snapshot also re-read the exchange rates, which change once a day.
 * This drives the real store with fake timers through twenty seconds of one bare notice a second
 * and counts the requests that reach the client's fetch seam (the mocked client's `calls`).
 * Raising the budget is a decision about idle load: measure first (scripts/ops/profile_read.py).
 */
import assert from "node:assert/strict";
import test, { after, mock } from "node:test";

import { closeApiStoreHarness, loadApiStore } from "./support/apiStoreHarness.ts";
import { AUTHENTICATED_AUTH_STATE } from "../src/stores/workspaceLoading.ts";

after(closeApiStoreHarness);

/** Market-lane requests allowed in 20 idle seconds with a bare price notice every second. */
export const IDLE_MARKET_REQUESTS_20S = 4;

const flush = async () => {
  for (let i = 0; i < 6; i += 1) await new Promise((resolve) => setImmediate(resolve));
};

test("twenty idle seconds of bare price notices stay within the idle request budget", async () => {
  const harness = await loadApiStore();
  const { quoteJoin } = await harness.load<typeof import("../src/app/data/quoteSequence.ts")>("/src/app/data/quoteSequence.ts");
  const { store } = harness;
  harness.answer("me", () => ({
    data: { principal_id: "p-trader", role: "ANALYST", roles: ["ANALYST"], permissions: ["market.read", "portfolio.read"] },
    meta: {},
  }));
  await store.getState().bootstrapIdentity();
  store.setState({ authState: AUTHENTICATED_AUTH_STATE });
  await store.getState().refreshMarketData(); // the cold load's read: not idle
  await flush();
  quoteJoin.bind(() => void store.getState().refreshMarketData());
  const before = harness.calls.length;
  mock.timers.enable({ apis: ["setTimeout", "Date"], now: Date.now() });
  try {
    for (let second = 0; second < 20; second += 1) {
      quoteJoin.requestResync("notice");
      await flush();
      mock.timers.tick(1_000);
      await flush();
    }
  } finally {
    mock.timers.reset();
    quoteJoin.bind(null);
  }
  const sent = harness.calls.slice(before).map((call) => call.method);
  console.log(`idle 20 s: ${sent.length} requests (${sent.join(", ")})`);
  assert.ok(sent.length <= IDLE_MARKET_REQUESTS_20S, `${sent.length} requests in 20 idle seconds (budget ${IDLE_MARKET_REQUESTS_20S}): ${sent.join(", ")}`);
  assert.ok(!sent.includes("fxRates") || sent.filter((m) => m === "fxRates").length <= 1, "exchange rates are not re-read with every snapshot");
});
