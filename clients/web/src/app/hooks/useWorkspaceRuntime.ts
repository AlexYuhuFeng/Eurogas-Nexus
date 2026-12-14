import { useCallback, useEffect, useRef } from "react";
import { liveStatus, subscribeLive, subscribeQuoteDeltas, subscribeStreamGap, type LiveQuoteDelta } from "@/app/data/liveStream";
import { QUOTE_SOFT_RESYNC_MS, quoteJoin } from "@/app/data/quoteSequence";
import { useLiveTopics } from "@/app/hooks/useLive";
import { applyLiveQuoteDeltas, subscribeQuoteFlush } from "@/stores/quoteFeed";
import { noteMarketSourcesChanged } from "@/stores/api";
import { isIdentityGateOpen, type AuthState } from "@/stores/workspaceLoading";
import type { WorkspacePageId } from "@/workspaceNavigation";

export const MARKET_REFRESH_INTERVAL_MS = 10_000;
/** While the live stream is up the market is re-read on its notices; this is the safety net. */
export const MARKET_LIVE_SAFETY_MS = 60_000;
/** Periodic server reconciliation of derived spreads/FX when quotes stream via <25 ms inline deltas. */
export const MARKET_DELTA_RECONCILE_MS = 30_000;
/** The market and the alert count re-read at most this often on a burst of notices. */
const LIVE_REREAD_MS = QUOTE_SOFT_RESYNC_MS;
const LIVE_MARKET_WORKSPACES = new Set<WorkspacePageId>([
  "network",
  "market",
]);

interface WorkspaceRuntimeParams {
  authState: AuthState;
  activeWorkspace: WorkspacePageId;
  streamingActive: boolean;
  bootstrapIdentity: () => Promise<void>;
  fetchWorkspace: () => Promise<void>;
  refreshMarketData: () => Promise<void>;
  applyLiveQuotePatch?: (batch: ReadonlyMap<string, LiveQuoteDelta>) => {
    patchedCount: number;
    unseenCount: number;
  };
  refreshMonitoring: () => Promise<void>;
}

export function useWorkspaceRuntime({
  authState,
  activeWorkspace,
  streamingActive,
  bootstrapIdentity,
  fetchWorkspace,
  refreshMarketData,
  applyLiveQuotePatch,
  refreshMonitoring,
}: WorkspaceRuntimeParams) {
  const authenticated = isIdentityGateOpen(authState);

  // Identity resolves first; every protected read below waits for it.
  useEffect(() => {
    void bootstrapIdentity();
  }, [bootstrapIdentity]);

  useEffect(() => {
    if (!authenticated) return;
    void fetchWorkspace();
  }, [authenticated, fetchWorkspace]);

  const lastMarketRead = useRef(0);
  const readMarket = useCallback(() => {
    lastMarketRead.current = Date.now();
    void refreshMarketData();
  }, [refreshMarketData]);
  const marketShown = authenticated && LIVE_MARKET_WORKSPACES.has(activeWorkspace);

  // Fast-path Tier 3 <25 ms quote delta pipeline: coalesce per animation frame in quoteFeed and
  // patch hydrated marketQuotes in place without firing a 3-GET HTTP refetch storm every 2 seconds.
  useEffect(() => {
    if (!marketShown) return;
    // A gap (a reconnect, a batch the event could not carry, a journal that overflowed) and an
    // unseen series are answered by ONE snapshot read, however many arrive while it is in flight.
    quoteJoin.bind(readMarket);
    const stopGap = subscribeStreamGap((reason) => quoteJoin.requestResync(reason));
    const stopDeltas = subscribeQuoteDeltas((deltas) => {
      applyLiveQuoteDeltas(deltas);
    });
    const stopFlush = subscribeQuoteFlush((batch) => {
      const outcome = applyLiveQuotePatch?.(batch);
      const staleDerived = Date.now() - lastMarketRead.current >= MARKET_DELTA_RECONCILE_MS;
      if (outcome && outcome.unseenCount > 0) quoteJoin.requestResync("unseen");
      else if (staleDerived) readMarket();
    });
    const stopPrices = subscribeLive("prices", (change) => {
      // A bare notice (no inline quotes: the server saw rows it did not push) is answered by a
      // read; one that arrives while a read is in flight is answered by one more after it.
      if (!change.quotes || change.quotes.length === 0) quoteJoin.requestResync("notice");
    });
    return () => {
      stopDeltas();
      stopFlush();
      stopPrices();
      stopGap();
      quoteJoin.bind(null);
    };
  }, [marketShown, applyLiveQuotePatch, readMarket]);

  // Source registry changes always trigger an immediate throttled reread, of the sources too
  // (a price notice's re-read leaves them out while the stream is up: stores/api.ts).
  const readMarketAndSources = useCallback(() => {
    noteMarketSourcesChanged();
    readMarket();
  }, [readMarket]);
  useLiveTopics(["sources"], readMarketAndSources, { enabled: marketShown, minIntervalMs: LIVE_REREAD_MS });

  useEffect(() => {
    if (!authenticated) return;
    if (!LIVE_MARKET_WORKSPACES.has(activeWorkspace)) return;
    readMarket();
    const intervalId = window.setInterval(() => {
      // Only while the browser tab is visible: a background tab reads nothing (its reads are
      // conditional, a 304 when unchanged, but an unseen page needs none at all).
      if (document.visibilityState !== "visible") return;
      if (liveStatus().state === "live" && Date.now() - lastMarketRead.current < MARKET_LIVE_SAFETY_MS) return;
      readMarket();
    }, MARKET_REFRESH_INTERVAL_MS);
    return () => window.clearInterval(intervalId);
  }, [authenticated, activeWorkspace, readMarket]);

  // The alerts, their count and summary re-read on the alerts notice of the tab's connection;
  // while it is down, on the timer below.
  useLiveTopics(["alerts"], () => void refreshMonitoring(), {
    enabled: authenticated,
    minIntervalMs: LIVE_REREAD_MS,
    fallbackMs: 0,
  });

  useEffect(() => {
    if (!authenticated) return;
    if (streamingActive) return;
    const intervalId = window.setInterval(() => {
      void refreshMonitoring();
    }, MARKET_REFRESH_INTERVAL_MS);
    return () => window.clearInterval(intervalId);
  }, [authenticated, refreshMonitoring, streamingActive]);
}
