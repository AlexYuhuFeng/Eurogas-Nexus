/**
 * The ask dialog under live prices, and what the live hooks leave behind when they unmount.
 *
 * The demo (15 Dec 2026): with an asked answer open and nobody touching the page, the heap swung
 * between about 40 and 80 MB every few seconds and the page sent about 57 requests in 70 s. The
 * palette's leaf subscribed to every quote tick while open, and every price notice made the bar
 * drop its market reads, look its (absent) answer up again and re-render, whatever it showed.
 *
 * - With an Ask answer shown, price ticks and notices re-render the bar at most
 *   `ASK_OPEN_RENDERS_PER_MINUTE` times a minute and send no request (it shows no live figure).
 * - Unmounted, the board's live wiring (`useWorkspaceRuntime`) and the answer bar leave no
 *   listener on the tab's stream, no timer and no bound resync behind (+120 listeners after six
 *   screen switches on the demo: a hook that attaches must detach).
 */
import assert from "node:assert/strict";
import test, { after, mock } from "node:test";
import React from "react";

import type { MarketQuoteDTO } from "../src/api/types/market.ts";
import { AUTHENTICATED_AUTH_STATE } from "../src/stores/workspaceLoading.ts";
import { apiRegistry } from "./support/mockApiClient.ts";
import { closeApiStoreHarness, loadApiStore, settle } from "./support/apiStoreHarness.ts";
import { HookProbe } from "./support/hookProbe.ts";

after(closeApiStoreHarness);

/** Renders of the open bar a minute of ticks may cause while it shows an Ask answer. */
export const ASK_OPEN_RENDERS_PER_MINUTE = 0;

const QUESTION =
  "What does the desk's TTF front-month position look like against the storage injections this week, and which cargoes are at risk?";

const flush = async () => {
  for (let i = 0; i < 4; i += 1) await new Promise((resolve) => setImmediate(resolve));
};

function installDom() {
  const g = globalThis as Record<string, unknown>;
  if (!g.window) g.window = globalThis;
  const listeners = new Map<string, Set<unknown>>();
  g.document = {
    visibilityState: "visible",
    addEventListener: (type: string, listener: unknown) => {
      const set = listeners.get(type) ?? new Set();
      set.add(listener);
      listeners.set(type, set);
    },
    removeEventListener: (type: string, listener: unknown) => listeners.get(type)?.delete(listener),
  };
  return () => [...listeners.values()].reduce((sum, set) => sum + set.size, 0);
}

/**
 * Pending timers, counted through the globals the hooks use (`window` is `globalThis` here):
 * a timeout until it fires or is cleared, an interval until it is cleared.
 */
function trackTimers() {
  const g = globalThis as unknown as Record<string, (...args: unknown[]) => unknown>;
  const pending = new Set<unknown>();
  const saved = { setTimeout: g.setTimeout, clearTimeout: g.clearTimeout, setInterval: g.setInterval, clearInterval: g.clearInterval };
  g.setTimeout = (run: unknown, ms: unknown, ...rest: unknown[]) => {
    const handle: unknown = saved.setTimeout((...args: unknown[]) => {
      pending.delete(handle);
      (run as (...a: unknown[]) => void)(...args);
    }, ms, ...rest);
    pending.add(handle);
    return handle;
  };
  g.clearTimeout = (handle: unknown) => {
    pending.delete(handle);
    return saved.clearTimeout(handle);
  };
  g.setInterval = (...args: unknown[]) => {
    const handle = saved.setInterval(...args);
    pending.add(handle);
    return handle;
  };
  g.clearInterval = (handle: unknown) => {
    pending.delete(handle);
    return saved.clearInterval(handle);
  };
  return {
    pending: () => pending.size,
    restore: () => Object.assign(g, saved),
  };
}

function quote(id: number, at: string): MarketQuoteDTO {
  return {
    quote_id: `q-${id}`, source_system: "EEX", venue: "EEX", instrument_id: "EEX-TTF-DA", hub: "TTF", product: "day-ahead",
    delivery_start_utc: "2026-12-16T05:00:00Z", delivery_end_utc: "2026-12-17T05:00:00Z", bid_price: 30 + id / 100,
    ask_price: 31, last_price: null, currency: "EUR", unit: "MWh", observed_at_utc: at, received_at_utc: at,
    source_reference: "feed:EEX", freshness: "streaming", quality_score: 1, simulated: true,
  } as MarketQuoteDTO;
}

test("an Ask answer open under a minute of live prices: no re-render, no request", async () => {
  installDom();
  const harness = await loadApiStore();
  const live = await harness.load<typeof import("../src/app/data/liveStream.ts")>("/src/app/data/liveStream.ts");
  const bar = await harness.load<typeof import("../src/app/hooks/useAnswerBar.ts")>("/src/app/hooks/useAnswerBar.ts");
  bar.resetAnswerBarReferences();
  const store = harness.store as unknown as {
    getState: () => { marketQuotes: MarketQuoteDTO[]; marketLastUpdatedAtUtc: string | null };
    setState: (patch: Record<string, unknown>) => void;
    subscribe: (listener: () => void) => () => void;
  };
  harness.answer("ask", () => ({
    data: { question: QUESTION, topics: [], answer: "Long 20 MW.", basis: "facts", ai: "off", lines: [], sources: [], simulated: true, as_of: "2026-12-15T10:00:00Z", warnings: [] },
    meta: {},
  }));

  // The shell's palette leaf (AppShell's ShellCommandPalette): the update stamp is subscribed
  // only while the bar follows a live answer, the quotes are read when a look-up runs.
  const useShellPalette = (props: { open: boolean; query: string }) => {
    const [follow, setFollow] = React.useState(false);
    const stamp = React.useSyncExternalStore(store.subscribe, () => (props.open && follow ? store.getState().marketLastUpdatedAtUtc : null));
    const controller = bar.useAnswerBar({
      open: props.open,
      query: props.query,
      glossary: [],
      permissions: ["market.read", "analysis.query", "portfolio.read"],
      language: "en",
      liveStamp: stamp,
      streaming: true,
      readLiveQuotes: () => store.getState().marketQuotes,
    });
    React.useEffect(() => setFollow(controller.followsLive), [controller.followsLive]);
    return controller;
  };

  mock.timers.enable({ apis: ["setTimeout", "setInterval", "Date"], now: Date.parse("2026-12-15T10:00:00Z") });
  const probe = new HookProbe(useShellPalette, { open: true, query: QUESTION });
  // The board under the dialog keeps the tab's stream open.
  const stopBoard = live.subscribeLive("prices", () => undefined);
  try {
    live.setLiveEnabled(true);
    await flush();
    const path = Object.keys(apiRegistry().streams).find((key) => key.startsWith("/stream/live?"));
    assert.ok(path, "the tab's stream is open");
    const handlers = apiRegistry().streams[path];
    handlers.ready?.({ event_id: "e-0" });
    assert.equal(probe.current.route.tier, 3, "a long question is asked, not looked up");
    probe.current.runAsk();
    for (let i = 0; i < 3; i += 1) {
      mock.timers.tick(1_000);
      await flush();
    }
    assert.equal(probe.current.ask.status, "done");
    assert.equal(probe.current.followsLive, false, "an Ask answer is not a live figure");

    const renders = probe.renders;
    const calls = harness.calls.length;
    // A minute of the demo feed: a price notice with deltas every second, the store's quotes
    // patched each time (the frame flush).
    for (let second = 1; second <= 60; second += 1) {
      const at = new Date(Date.now()).toISOString();
      handlers.change?.({ topic: "prices", changed_at: at, event_id: `e-${second}`, quotes: [], quotes_total: 0 });
      store.setState({ marketQuotes: [quote(second, at)], marketLastUpdatedAtUtc: at });
      mock.timers.tick(1_000);
      await flush();
    }
    const rendered = probe.renders - renders;
    const sent = harness.calls.slice(calls).map((call) => call.method);
    console.log(`ask open, one minute of ticks: ${rendered} renders, ${sent.length} requests (${sent.join(", ")})`);
    assert.ok(rendered <= ASK_OPEN_RENDERS_PER_MINUTE, `${rendered} renders of the open bar in a minute of ticks (budget ${ASK_OPEN_RENDERS_PER_MINUTE})`);
    assert.deepEqual(sent, [], "an Ask answer sends no request on a price notice");
    assert.equal(probe.current.ask.status, "done", "the answer stays on screen");
  } finally {
    probe.unmount();
    stopBoard();
    live.setLiveEnabled(false);
    mock.timers.reset();
  }
});

test("unmounted, the board's live wiring and the answer bar leave no listener, timer or bound resync", async () => {
  const documentListeners = installDom();
  const harness = await loadApiStore();
  const live = await harness.load<typeof import("../src/app/data/liveStream.ts")>("/src/app/data/liveStream.ts");
  const runtime = await harness.load<typeof import("../src/app/hooks/useWorkspaceRuntime.ts")>("/src/app/hooks/useWorkspaceRuntime.ts");
  const bar = await harness.load<typeof import("../src/app/hooks/useAnswerBar.ts")>("/src/app/hooks/useAnswerBar.ts");
  const feed = await harness.load<typeof import("../src/stores/quoteFeed.ts")>("/src/stores/quoteFeed.ts");
  const join = await harness.load<typeof import("../src/app/data/quoteSequence.ts")>("/src/app/data/quoteSequence.ts");
  harness.answer("me", () => ({
    data: { principal_id: "p-trader", role: "ANALYST", roles: ["ANALYST"], permissions: ["market.read", "portfolio.read"] },
    meta: {},
  }));
  await harness.store.getState().fetchMe();
  harness.store.setState({ authState: AUTHENTICATED_AUTH_STATE });
  await settle();
  const state = harness.store.getState() as unknown as Record<string, () => Promise<void>>;

  mock.timers.enable({ apis: ["setTimeout", "setInterval", "Date"], now: Date.parse("2026-12-15T10:00:00Z") });
  const timers = trackTimers();
  try {
    const before = { subscribers: live.liveSubscriberCount(), timers: timers.pending(), document: documentListeners(), flush: feed.quoteFeedSizes().flushListeners };
    // Six visits of the board (mount, a minute live, unmount), with the palette open on each.
    for (let visit = 0; visit < 6; visit += 1) {
      const board = new HookProbe(runtime.useWorkspaceRuntime as (props: unknown) => void, {
        authState: AUTHENTICATED_AUTH_STATE,
        activeWorkspace: "market",
        streamingActive: true,
        bootstrapIdentity: async () => undefined,
        fetchWorkspace: async () => undefined,
        refreshMarketData: state.refreshMarketData,
        applyLiveQuotePatch: state.applyLiveQuotePatch,
        refreshMonitoring: async () => undefined,
      });
      const palette = new HookProbe(bar.useAnswerBar, {
        open: true,
        query: "TTF DA",
        glossary: [],
        permissions: ["market.read", "analysis.query"],
        language: "en",
        streaming: true,
      });
      live.setLiveEnabled(true);
      await flush();
      assert.ok(live.liveSubscriberCount() > before.subscribers, "mounted, the board listens to the stream");
      for (let second = 0; second < 60; second += 5) {
        mock.timers.tick(5_000);
        await flush();
      }
      palette.unmount();
      board.unmount();
      await flush();
      assert.equal(live.liveSubscriberCount(), before.subscribers, `visit ${visit + 1}: a stream listener left attached`);
      assert.equal(feed.quoteFeedSizes().flushListeners, before.flush, `visit ${visit + 1}: a quote flush listener left attached`);
      assert.equal(documentListeners(), before.document, `visit ${visit + 1}: a document listener left attached`);
    }
    // The stream lingers ten seconds after its last listener, then closes with its timers.
    live.setLiveEnabled(false);
    mock.timers.tick(15_000);
    await flush();
    assert.equal(timers.pending(), before.timers, `${timers.pending() - before.timers} timers left pending after unmount`);
    // The join's resync is unbound: a gap after unmount reads nothing.
    const calls = harness.calls.length;
    join.quoteJoin.requestResync("reconnect");
    await flush();
    assert.equal(harness.calls.length, calls, "an unmounted board's resync still reads");
  } finally {
    timers.restore();
    mock.timers.reset();
  }
});
