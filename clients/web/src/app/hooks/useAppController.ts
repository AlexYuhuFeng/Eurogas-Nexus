import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import {
  useMarketViewPreference,
  useSelectionContext,
  useTraderContext,
} from "@/app/context";
import { useApiStore } from "@/stores/api";
import { startWarmUp, stopWarmUp } from "@/app/data/warmUp";
import { warmUpSteps } from "@/app/data/warmUpSteps";
import { prefetchLandings } from "@/app/data/landingPrefetch";
import { useThemeStore } from "@/stores/theme";
import { useShellApi } from "@/app/hooks/apiSlices";
import { useCockpitControls } from "./useCockpitControls";
import { useContractEditor } from "./useContractEditor";
import { useIdentitySignal } from "./useIdentitySignal";
import { useReviewAnalysis } from "./useReviewAnalysis";
import { useWorkspaceNavigation } from "./useWorkspaceNavigation";
import { useWorkspaceRuntime } from "./useWorkspaceRuntime";


/** The warm-up waits at most this long for the page's market read to answer. */
export const WARM_UP_MARKET_WAIT_MS = 20_000;

/**
 * The root controller. It subscribes to the shell's slice of the API store only
 * (`useShellApi`, app/hooks/apiSlices.ts): a live quote tick, an alert poll or a job poll must
 * not re-render the shell. The models that read the wider store (portfolio, glossary, source
 * centre) are built at the workspace boundary (`useWorkspaceController`).
 */
export function useAppController() {
  const { t, i18n } = useTranslation();
  const api = useShellApi();
  const theme = useThemeStore();
  const navigation = useWorkspaceNavigation();
  const trader = useTraderContext();
  const selection = useSelectionContext();
  // The market view lives here, above the shell and the cockpit, because both read it: the
  // cockpit renders the task and the shell keys its layout class on it. Resolving it in the
  // cockpit alone left the shell guessing from the URL, and a second resolution would be a
  // second copy of the same per-principal preference.
  const marketView = useMarketViewPreference({
    search: window.location.search,
    activeWorkspace: navigation.activeWorkspace,
    principalId: api.currentUser?.principal_id ?? null,
  });
  const controls = useCockpitControls();
  // The editor receives the store's governed-save action and its feedback reset: the hook
  // folds the server's refreshed edit lease and preserved notes into the draft it owns, and
  // clears the previous draft's save notice when the editor moves to another one. The
  // principal id scopes the draft's persisted-payment-terms carrier to the identity session
  // that read it, so a sign-out or switch cannot present the previous session's declaration.
  const contractEditor = useContractEditor(
    t,
    api.saveDraftContract,
    api.clearContractSaveFeedback,
    api.currentUser?.principal_id ?? null,
  );

  // Identity resolution is published for the desktop shell (window signal).
  useIdentitySignal(api.authState, api.currentUser?.principal_id ?? null);

  // Once the workspace batch has answered, the heavy reads of the user's other tabs are asked for
  // one at a time while the browser is idle, so the server holds them when a tab is first opened
  // (app/data/warmUp.ts). Sign-out or another principal stops it.
  const warmPrincipal = api.authState === "authenticated" ? api.currentUser?.principal_id ?? null : null;
  const warmReady = warmPrincipal !== null && api.workspaceLoadsCommitted > 0;
  useEffect(() => {
    if (warmPrincipal === null) {
      stopWarmUp();
      return;
    }
    if (!warmReady) return;
    const begin = () =>
      void startWarmUp(warmPrincipal, useApiStore.getState().currentUser?.permissions, warmUpSteps(i18n.language));
    // Not while the prices the page shows are still being read: on one server the warm-up's
    // reads were computed beside them (the board waited for its prices meanwhile).
    if (useApiStore.getState().marketReadStartedAtMs === null) {
      begin();
      return;
    }
    const cap = window.setTimeout(() => {
      stop();
      begin();
    }, WARM_UP_MARKET_WAIT_MS);
    const stop = useApiStore.subscribe((state) => {
      if (state.marketReadStartedAtMs !== null) return;
      stop();
      window.clearTimeout(cap);
      begin();
    });
    return () => {
      stop();
      window.clearTimeout(cap);
    };
    // The language at the start is enough: a later change reads its own catalogue on the page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [warmPrincipal, warmReady]);

  // Right after sign-in, the three areas' landing reads go into the read cache, so key 1, 2 or 3
  // opens on an answer (app/data/landingPrefetch.ts). Once per principal.
  useEffect(() => {
    if (warmPrincipal === null) return;
    prefetchLandings(useApiStore.getState().currentUser?.permissions);
  }, [warmPrincipal]);

  useWorkspaceRuntime({
    authState: api.authState,
    activeWorkspace: navigation.activeWorkspace,
    streamingActive: api.streamingActive,
    bootstrapIdentity: api.bootstrapIdentity,
    fetchWorkspace: api.fetchWorkspace,
    refreshMarketData: api.refreshMarketData,
    applyLiveQuotePatch: api.applyLiveQuotePatch,
    refreshMonitoring: api.refreshMonitoring,
  });

  // The report run takes the interface language and the snapshot it cites; the portfolio's
  // resource list is not an input, because the report is not scoped by a selection.
  const review = useReviewAnalysis(i18n.language, api.reviewSnapshotId);
  return {
    t,
    i18n,
    api,
    theme,
    navigation,
    marketView,
    traderContext: trader,
    selection,
    controls,
    contractEditor,
    review,
  };
}

export type AppController = ReturnType<typeof useAppController>;
