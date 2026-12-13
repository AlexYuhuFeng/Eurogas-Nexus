import { useCallback, useEffect, useRef, useState } from "react";
import { useApiStore } from "@/stores/api";
import { useDeskSelection } from "@/stores/deskSelection";
import {
  UNLINKED_CHANNEL,
  broadcastContextSync,
  getWindowChannel,
  isPopOutWindow,
  recallChannelContext,
  rememberChannelContext,
  subscribeContextSync,
  subscribeWindowChannel,
  type ChannelContextSnapshot,
  type ContextSyncMessage,
} from "@/app/host/multiWindow";
import { isIdentityGateOpen, type AuthState } from "@/stores/workspaceLoading";
import { readPersistedTraderContext, writePersistedTraderContext } from "./contextPersistence.ts";
import { traderContextToSearchParams } from "./contextUrl.ts";
import { resolveSessionTraderContext } from "./sessionTraderContext.ts";
import {
  DEFAULT_TRADER_CONTEXT,
  normalizeDeliveryProduct,
  normalizeGasDay,
  normalizeHubId,
  traderContextKey,
  type DeliveryProductId,
  type SupportedHubId,
  type TraderContext,
} from "./traderContext.ts";

/**
 * Trader context mirrors what the operator is looking at, so it may only be
 * restored from the URL inside an authenticated session. While identity is
 * unresolved or denied the context resets to defaults and nothing is written
 * back to history.
 */
function traderContextForSession(authState: AuthState): TraderContext {
  if (typeof window === "undefined") return DEFAULT_TRADER_CONTEXT;
  return resolveSessionTraderContext({
    authState,
    search: window.location.search,
    persisted: readPersistedTraderContext(),
  });
}

/** The full context after `patch`: what the channel remembers for windows that join later. */
function snapshotWith(
  base: TraderContext,
  patch: Parameters<typeof broadcastContextSync>[0],
): ChannelContextSnapshot {
  return {
    gasDay: patch.gasDay ?? base.gasDay,
    deliveryProduct: patch.deliveryProduct ?? base.deliveryProduct,
    hubId: patch.hubId !== undefined ? patch.hubId : base.hubId,
    contractKey:
      patch.contractKey !== undefined ? patch.contractKey : useDeskSelection.getState().contractKey,
  };
}

/** Tell the windows on this channel about a change made here; only an authenticated session sends. */
function sendContext(patch: Parameters<typeof broadcastContextSync>[0], base: TraderContext): void {
  if (isIdentityGateOpen(useApiStore.getState().authState)) {
    broadcastContextSync(patch, snapshotWith(base, patch));
  }
}

/** True while a contract selection received from another window is being applied here. */
let applyingRemoteContract = false;

export function useTraderContext() {
  const authState = useApiStore((state) => state.authState);
  const publishTradingContext = useApiStore((state) => state.publishTradingContext);
  const [context, setContext] = useState<TraderContext>(() =>
    traderContextForSession(useApiStore.getState().authState),
  );
  const initialUrlSyncRef = useRef(true);
  const skipNextUrlSyncRef = useRef(false);
  const restoredContextRef = useRef<TraderContext | null>(null);
  const gateOpen = isIdentityGateOpen(authState);
  const contextRef = useRef(context);
  contextRef.current = context;

  useEffect(() => {
    const nextContext = traderContextForSession(authState);
    restoredContextRef.current = nextContext;
    // Published here, not only through the state update below: the store issues the projections, and
    // on a sign-in the first workspace batch must ask for the context the URL restored rather than
    // the default the previous session left behind. Effects run in hook order, so the store holds
    // the restored context before the runtime's own load effect runs.
    publishTradingContext(nextContext);
    setContext((current) =>
      traderContextKey(current) === traderContextKey(nextContext) ? current : nextContext,
    );
  }, [authState, publishTradingContext]);

  // The store issues every projection read, so the canonical context has to reach it: the owner
  // publishes each resolved context here - including the reset to the default while identity is
  // unresolved or denied - and a changed context supersedes and re-reads the projections this
  // session is showing. The store never restores a context of its own.
  useEffect(() => {
    if (restoredContextRef.current &&
        traderContextKey(context) !== traderContextKey(restoredContextRef.current)) return;
    restoredContextRef.current = null;
    publishTradingContext(context);
  }, [context, publishTradingContext]);

  useEffect(() => {
    const skipUrlWrite = skipNextUrlSyncRef.current;
    skipNextUrlSyncRef.current = false;
    if (!gateOpen || skipUrlWrite) return;
    if (restoredContextRef.current &&
        traderContextKey(context) !== traderContextKey(restoredContextRef.current)) return;
    writePersistedTraderContext(context);
    const nextUrl = new URL(window.location.href);
    nextUrl.search = traderContextToSearchParams(window.location.search, context);
    if (initialUrlSyncRef.current) {
      window.history.replaceState({ traderContext: context }, "", nextUrl);
      initialUrlSyncRef.current = false;
    } else {
      window.history.pushState({ traderContext: context }, "", nextUrl);
    }
  }, [context, gateOpen]);

  useEffect(() => {
    function syncFromUrl() {
      skipNextUrlSyncRef.current = true;
      setContext(traderContextForSession(useApiStore.getState().authState));
    }
    window.addEventListener("popstate", syncFromUrl);
    return () => window.removeEventListener("popstate", syncFromUrl);
  }, [authState]);

  // Linked windows (pure Web workstation): a context the trader changes here is sent to the other
  // windows on this window's channel, and one received from them is applied here. Only the setters
  // below send - a received (or remembered) context is applied with `setContext` directly, never
  // through them - so a window can never echo what it was just told, and the channel itself drops
  // this window's own messages, duplicates and other channels' messages. A window on "none" sends
  // and applies nothing (app/host/multiWindow.ts). Nothing is applied while signed out: the context
  // only mirrors what an authenticated operator is looking at.
  const applyMessage = useCallback((message: ContextSyncMessage) => {
    if (!isIdentityGateOpen(useApiStore.getState().authState)) return;
    setContext((current) => {
      const next: TraderContext = {
        gasDay: message.gasDay ?? current.gasDay,
        deliveryProduct: message.deliveryProduct ?? current.deliveryProduct,
        hubId: message.hubId !== undefined ? message.hubId : current.hubId,
      };
      return traderContextKey(next) === traderContextKey(current) ? current : next;
    });
    if (message.contractKey !== undefined) {
      applyingRemoteContract = true;
      try {
        useDeskSelection.getState().select(message.contractKey);
      } finally {
        applyingRemoteContract = false;
      }
    }
  }, []);

  useEffect(() => subscribeContextSync(applyMessage), [applyMessage]);

  // Joining a channel: a window switched to a channel, and a pop-out when it loads, adopts the
  // channel's last remembered context (written by whichever window changed it last). Adopting goes
  // through `applyMessage`, so it is never re-broadcast; a channel with nothing remembered is
  // seeded from this window instead. A main window keeps its own restored context on reload.
  const pendingJoinRef = useRef(isPopOutWindow() && getWindowChannel() !== UNLINKED_CHANNEL);
  const tryJoin = useCallback(() => {
    if (!pendingJoinRef.current) return;
    if (!isIdentityGateOpen(useApiStore.getState().authState)) return;
    if (restoredContextRef.current) return; // the session restore has not settled yet
    pendingJoinRef.current = false;
    const channel = getWindowChannel();
    if (channel === UNLINKED_CHANNEL) return;
    const remembered = recallChannelContext(channel);
    if (remembered) applyMessage(remembered);
    else rememberChannelContext(channel, snapshotWith(contextRef.current, {}));
  }, [applyMessage]);
  useEffect(
    () =>
      subscribeWindowChannel(() => {
        pendingJoinRef.current = true;
        tryJoin();
      }),
    [tryJoin],
  );
  useEffect(() => {
    tryJoin();
  }, [context, gateOpen, tryJoin]);

  // The desk's selected contract lives in the desk-selection store; its changes made in this
  // window are sent too (a change applied from a message above is not).
  useEffect(() => {
    return useDeskSelection.subscribe((state, previous) => {
      if (applyingRemoteContract || state.contractKey === previous.contractKey) return;
      sendContext({ contractKey: state.contractKey }, contextRef.current);
    });
  }, []);

  const setGasDay = useCallback((value: string) => {
    const gasDay = normalizeGasDay(value, DEFAULT_TRADER_CONTEXT.gasDay);
    if (gasDay !== contextRef.current.gasDay) sendContext({ gasDay }, contextRef.current);
    setContext((current) => ({ ...current, gasDay }));
  }, []);

  const setDeliveryProduct = useCallback((value: string) => {
    const deliveryProduct = normalizeDeliveryProduct(value);
    if (deliveryProduct !== contextRef.current.deliveryProduct) sendContext({ deliveryProduct }, contextRef.current);
    setContext((current) => ({ ...current, deliveryProduct }));
  }, []);

  const setHubId = useCallback((value: string | null) => {
    const hubId = normalizeHubId(value);
    if (hubId !== contextRef.current.hubId) sendContext({ hubId }, contextRef.current);
    setContext((current) => ({ ...current, hubId }));
  }, []);

  const clearHub = useCallback(() => {
    if (contextRef.current.hubId !== null) sendContext({ hubId: null }, contextRef.current);
    setContext((current) => ({ ...current, hubId: null }));
  }, []);

  return {
    traderContext: context,
    gasDay: context.gasDay,
    deliveryProduct: context.deliveryProduct,
    hubId: context.hubId,
    setGasDay,
    setDeliveryProduct,
    setHubId,
    clearHub,
  };
}

export type { DeliveryProductId, SupportedHubId, TraderContext };
