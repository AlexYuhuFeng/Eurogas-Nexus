import { create } from "zustand";
import { onLiveStatus } from "@/app/data/liveStream";
import { DEFAULT_TRADER_CONTEXT } from "@/app/context/traderContext";
import { IDLE_DECISION_ACTION_STATE } from "@/app/model/decisionActionModel";
import { UNRESOLVED_AUTH_STATE } from "./workspaceLoading";
import { UNKNOWN_AUTH_STATUS } from "./authGate";
import type { ApiState } from "./apiState";
import { bindApiStore } from "./apiStoreHandle";
import { accessActions } from "./slices/access";
import { workspaceActions } from "./slices/workspace";
import { operationsActions } from "./slices/operations";
import { decisionActions } from "./slices/decisions";

export type { ApiState } from "./apiState";
export { storeRuntime, FX_REFRESH_MS, noteMarketSourcesChanged } from "./apiRuntime";

export const useApiStore = create<ApiState>((set, get) => ({
  authState: UNRESOLVED_AUTH_STATE,
  authStatus: UNKNOWN_AUTH_STATUS,
  authErrorKey: null,
  authNoticeKey: null,
  authBusy: false,
  passwordChange: null,
  passwordChangeErrorKey: null,
  mfaStep: null,
  mfaErrorKey: null,
  mfaEnrolmentRequired: false,
  tradingContext: DEFAULT_TRADER_CONTEXT,
  nodes: [],
  edges: [],
  sources: [],
  normalizedMarkets: [],
  marketSpreads: [],
  marketQuotes: [],
  intradayOpportunities: [],
  /**
   * Architecture V2 Wave 5: the coherent market read model the market lane
   * refreshes. Surfaces read it for the single as-of and per-slice freshness;
   * the row slices above stay the rendering input.
   */
  marketContext: null,
  portfolioSnapshot: null,
  reviewContext: null,
  screenOrders: [],
  pnlSnapshots: [],
  portfolioSummary: null,
  fxRates: [],
  flows: [],
  capacity: [],
  storage: [],
  lng: [],
  tsoAccess: [],
  routes: [],
  routeCandidates: [],
  tsoTariffs: [],
  upstreamContracts: [],
  resourcePoolOptions: null,
  routeRecommendation: null,
  resourcePoolResult: null,
  poolOptimizeAction: IDLE_DECISION_ACTION_STATE,
  routeCompareAction: IDLE_DECISION_ACTION_STATE,
  reviewDecisions: [],
  reviewMessage: null,
  nominationWindows: [],
  nominationWindowsRead: null,
  nominationWindowsMeta: null,
  glossaryTerms: [],
  glossaryContext: null,
  analysisResult: null,
  credentialProviders: [],
  monitoringAlerts: [],
  monitoringSummary: {
    open_count: 0,
    acknowledged_count: 0,
    critical_count: 0,
    warning_count: 0,
    info_count: 0,
    llm_pending_count: 0,
    simulated_count: 0,
  },
  monitoringAnalysisByAlert: {},
  monitoringBusyAlertId: null,
  currentUser: null,
  runtimeDb: null,
  runtimeDependencies: null,
  runtimeRelease: null,
  releaseCompatibility: null,
  pipelineHealth: null,
  endpointMeta: {},
  endpointErrors: {},
  endpointErrorCodes: {},
  endpointRetryBusy: false,
  endpointRetryAttempts: 0,
  endpointRetryLastAttemptAtUtc: null,
  meta: null,
  analysisSnapshots: [],
  analysisSnapshotSource: null,
  snapshotMessage: null,
  reviewSnapshotId: null,
  marketLastUpdatedAtUtc: null,
  /**
   * In-flight activity, including on-demand actions. A surface that states the workspace's own
   * load state reads `workspaceLoading` instead.
   */
  loading: false,
  /** The initial workspace batch (and its bounded retry) is in flight; nothing else sets this. */
  workspaceLoading: false,
  workspaceLoadsCommitted: 0,
  marketReadStartedAtMs: null,
  streamingActive: false,
  error: null,
  credentialMessage: null,
  credentialConnection: null,
  contractSaveMessage: null,
  contractSaveConflict: false,
  sourceRunOutcome: null,
  jobs: [],
  dataStatus: "unknown",
  ...accessActions(set, get),
  ...workspaceActions(set, get),
  ...operationsActions(set, get),
  ...decisionActions(set, get),
}));

bindApiStore(useApiStore);


// "Push connected" or "Polling fallback" (the runtime page, the monitoring poll): whether the
// tab's one live connection is up.
onLiveStatus((status) => {
  const live = status.state === "live";
  if (useApiStore.getState().streamingActive !== live) useApiStore.setState({ streamingActive: live });
});
