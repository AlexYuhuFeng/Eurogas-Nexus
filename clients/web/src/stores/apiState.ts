/** The api store's state and actions (implemented in stores/api.ts and stores/slices/). */

import type { LiveQuoteDelta } from "@/app/data/liveStream";
import type { ReleaseCompatibility } from "@/app/releaseCompatibility";
import type { TraderContext } from "@/app/context/traderContext";
import type { SourceRunOutcome } from "@/app/model/sourceRunModel";
import type { DecisionActionState } from "@/app/model/decisionActionModel";
import type {
  AnalysisRequestDTO,
  AnalysisResultDTO,
  AnalysisSnapshotDTO,
  ApiMeta,
  CapacityObsDTO,
  CredentialProviderDTO,
  CurrentUserDTO,
  EdgeDTO,
  FlowObsDTO,
  FxRateDTO,
  GlossaryTermDTO,
  JobDTO,
  GlossaryContextDTO,
  LngObsDTO,
  IntradayOpportunityDTO,
  MarketContextProjectionDTO,
  MarketQuoteDTO,
  MarketSpreadDTO,
  MonitoringAlertDTO,
  MonitoringAnalysisDTO,
  MonitoringSummaryDTO,
  NodeDTO,
  NominationWindowOccurrenceDTO,
  NominationWindowReadDTO,
  NormalizedMarketObsDTO,
  PipelineHealthDTO,
  PortfolioLiveSummaryDTO,
  PortfolioOptimizationRequestDTO,
  PortfolioOptimizationResultDTO,
  PortfolioPnlSnapshotDTO,
  PortfolioSnapshotProjectionDTO,
  ResourcePoolOptionsDTO,
  ReviewContextProjectionDTO,
  ReviewDecisionDTO,
  ReviewDecisionInputDTO,
  RouteRecommendationRequestDTO,
  RouteRecommendationResultDTO,
  RouteCandidateDTO,
  RouteEligibilityDTO,
  RuntimeDbStatusDTO,
  RuntimeDependenciesDTO,
  RuntimeReleaseDTO,
  ScreenOrderObservationDTO,
  SourceSystemDTO,
  StorageObsDTO,
  TsoAccessPointDTO,
  TsoTariffDTO,
  UpstreamContractDTO,
  UpstreamContractInputDTO,
  TypedContractInputDTO,
} from "@/api/client";
import type { WorkspaceEndpointFailureCode, AuthState } from "./workspaceLoading";
import type { AuthStatusSnapshot } from "./authGate";
import type { DecisionComputeRequestOptions } from "./apiRuntime";

export interface ApiState {
  authState: AuthState;
  authStatus: AuthStatusSnapshot;
  /** i18n key of the last authentication failure, localised by the sign-in screen. */
  authErrorKey: string | null;
  authNoticeKey: string | null;
  authBusy: boolean;
  /**
   * The forced password change after a temporary-password sign-in: who is changing it and
   * the single-use step token (memory only). Null outside that step.
   */
  passwordChange: { token: string; displayName: string; username: string } | null;
  /** i18n key of the last refused password change (policy, expired step). */
  passwordChangeErrorKey: string | null;
  /** The code step of a sign-in with a second factor: the single-use token (memory only). */
  mfaStep: { token: string; displayName: string } | null;
  /** i18n key of the last refused code. */
  mfaErrorKey: string | null;
  /** Signed in, and the policy requires a second factor that is not set up yet. */
  mfaEnrolmentRequired: boolean;
  /**
   * The canonical trading context the projection lanes request: the gas day, delivery product
   * and hub focus the caller is standing in.
   *
   * `useTraderContext` owns it - it resolves the context from the URL and the persisted
   * preference, and publishes every change here through `publishTradingContext`. The store
   * neither invents a context nor restores one from browser storage; it reads this copy when it
   * builds a projection request, and a change re-reads the projections a surface is showing.
   */
  tradingContext: TraderContext;
  nodes: NodeDTO[];
  edges: EdgeDTO[];
  sources: SourceSystemDTO[];
  normalizedMarkets: NormalizedMarketObsDTO[];
  marketSpreads: MarketSpreadDTO[];
  marketQuotes: MarketQuoteDTO[];
  intradayOpportunities: IntradayOpportunityDTO[];
  marketContext: MarketContextProjectionDTO | null;
  portfolioSnapshot: PortfolioSnapshotProjectionDTO | null;
  reviewContext: ReviewContextProjectionDTO | null;
  screenOrders: ScreenOrderObservationDTO[];
  pnlSnapshots: PortfolioPnlSnapshotDTO[];
  portfolioSummary: PortfolioLiveSummaryDTO | null;
  fxRates: FxRateDTO[];
  flows: FlowObsDTO[];
  capacity: CapacityObsDTO[];
  storage: StorageObsDTO[];
  lng: LngObsDTO[];
  tsoAccess: TsoAccessPointDTO[];
  routes: RouteEligibilityDTO[];
  routeCandidates: RouteCandidateDTO[];
  tsoTariffs: TsoTariffDTO[];
  upstreamContracts: UpstreamContractDTO[];
  resourcePoolOptions: ResourcePoolOptionsDTO | null;
  routeRecommendation: RouteRecommendationResultDTO | null;
  resourcePoolResult: PortfolioOptimizationResultDTO | null;
  /**
   * Per-action lifecycle of the two governed route-cost computes the Decision workspace starts.
   *
   * Each lane owns its own run state and, with it, the trading-context key its **successful**
   * result was computed under (`app/model/decisionActionModel.ts`). The two are separate on
   * purpose: one shared provenance let a route comparison relabel a pool result (and a failed
   * retry erase a context change), so a stale payload could read as current in the Scenario,
   * Portfolio and Review surfaces.
   */
  poolOptimizeAction: DecisionActionState;
  routeCompareAction: DecisionActionState;
  reviewDecisions: ReviewDecisionDTO[];
  reviewMessage: string | null;
  /**
   * The nomination windows the deployment declares for one gas day (the day board's clock).
   *
   * The rows are only half of the read: `nominationWindowsMeta` is kept beside them because the
   * route's three deployment states are told apart by the *envelope*, not by the row count. An
   * unconfigured runtime database answers an empty list with `runtime-db-not-configured` and a
   * named missing input; a configured deployment that declares no window master answers an empty
   * list with the `NOMINATION_WINDOWS_MISSING` warning. Rendering either as `0` would state a fact
   * the deployment never established (`app/model/readPosture.ts` is the one place that decides).
   * `nominationWindowsRead` keeps the block the board quotes: the gas day, the declared time basis,
   * the read's own as-of and `window_masters_declared`.
   */
  nominationWindows: NominationWindowOccurrenceDTO[];
  nominationWindowsRead: NominationWindowReadDTO | null;
  nominationWindowsMeta: ApiMeta | null;
  glossaryTerms: GlossaryTermDTO[];
  glossaryContext: GlossaryContextDTO | null;
  analysisResult: AnalysisResultDTO | null;
  credentialProviders: CredentialProviderDTO[];
  monitoringAlerts: MonitoringAlertDTO[];
  monitoringSummary: MonitoringSummaryDTO;
  monitoringAnalysisByAlert: Record<string, MonitoringAnalysisDTO>;
  monitoringBusyAlertId: string | null;
  currentUser: CurrentUserDTO | null;
  runtimeDb: RuntimeDbStatusDTO | null;
  runtimeDependencies: RuntimeDependenciesDTO | null;
  runtimeRelease: RuntimeReleaseDTO | null;
  releaseCompatibility: ReleaseCompatibility | null;
  pipelineHealth: PipelineHealthDTO | null;
  endpointMeta: Record<string, ApiMeta>;
  endpointErrors: Record<string, string>;
  endpointErrorCodes: Record<string, WorkspaceEndpointFailureCode>;
  /** True while a failed-endpoint retry pass is in flight: one attempt at a time. */
  endpointRetryBusy: boolean;
  /** Bounded retry attempts started in this session, surfaced by the banner. */
  endpointRetryAttempts: number;
  /** Start time (UTC ISO) of the last retry attempt, or null before the first. */
  endpointRetryLastAttemptAtUtc: string | null;
  meta: ApiMeta | null;
  /**
   * Recent Analysis Snapshots (Architecture V2 Wave 4), read when the review task opens.
   *
   * The list is the deployment's own record of reproducibility references, so a surface may
   * offer a choice among them but never invent one. `analysisSnapshotSource` records what the
   * backend cited as the read's origin, so an empty list caused by a deployment without a
   * runtime database is not read as "nothing was ever recorded".
   */
  analysisSnapshots: AnalysisSnapshotDTO[];
  analysisSnapshotSource: string | null;
  /** `recorded` after a snapshot was written and read back; null otherwise. */
  snapshotMessage: string | null;
  /** The reproducibility reference the next report run cites, or null for none. */
  reviewSnapshotId: string | null;
  marketLastUpdatedAtUtc: string | null;
  loading: boolean;
  /** True exactly while the workspace batch (or its retry pass) is in flight. */
  workspaceLoading: boolean;
  /** How many workspace batches have committed for this session; 0 means nothing has answered. */
  workspaceLoadsCommitted: number;
  /**
   * When the market lane's read now in flight was issued (epoch ms), null while none is. The
   * board says "reading" from it, and "slow" past a bound, instead of guessing from the batch.
   */
  marketReadStartedAtMs: number | null;
  streamingActive: boolean;
  error: string | null;
  credentialMessage: string | null;
  /**
   * The most recent bounded connection-test aggregate (GIE shape), rendered per product by the
   * Source Center. It is cleared when a new test starts; it never carries a credential or payload.
   */
  credentialConnection: {
    providerId: string;
    ok: boolean;
    errorCode: string | null;
    products: Array<{ product: string; ok: boolean; record_count: number; bounded_partial: boolean }>;
  } | null;
  contractSaveMessage: string | null;
  /**
   * True when the last contract save was refused as a stale-edit conflict.
   *
   * The draft is kept and the surface says the stored contract changed (or already exists)
   * and must be read again before reconciling; there is no automatic retry or overwrite.
   */
  contractSaveConflict: boolean;
  /**
   * Drop a finished save's message/conflict notice.
   *
   * The editor calls this when it moves to another draft (stored load, reset, import or a
   * typed contract id): the notice names the draft it was about, so it must not show on
   * whatever the surface holds next. It also takes the notice away from a save still in
   * flight - the answer that has not arrived yet is about the draft that was left, so it must
   * not publish it there either.
   */
  clearContractSaveFeedback: () => void;
  /** The last queued ingestion run, as the source surface shows it. */
  sourceRunOutcome: SourceRunOutcome | null;
  /**
   * The most recent jobs the activity timeline read.
   *
   * The timeline owns that read (it is a bounded, operator-triggered refresh rather than a
   * workspace loader), but the Inspector resolves detail from state the identity already received,
   * so the rows it fetched are published here for the `job` subject to resolve against. Nothing
   * else reads them.
   */
  jobs: JobDTO[];
  publishJobsRead: (jobs: JobDTO[]) => void;
  /**
   * Queue one manual ingestion run for a source.
   *
   * The route queues it for the dataops worker; nothing executes inside the request. A refusal
   * (unknown source, no runtime store) is reported as itself and leaves no outcome behind, so the
   * surface cannot show a run that was never queued.
   */
  requestSourceRun: (sourceId: string, reason: string) => Promise<void>;
  /**
   * What the last workspace batch reported about the runtime store's own data. `unknown` is the
   * state before any batch has answered, and after an identity reset.
   */
  dataStatus: "unknown" | "runtime" | "delayed" | "partial" | "unavailable";
  bootstrapIdentity: () => Promise<void>;
  login: (username: string, password: string) => Promise<void>;
  /** Submit the new password for the forced change step; opens the session on success. */
  completePasswordChange: (newPassword: string) => Promise<void>;
  /** Leave the forced change step and return to the sign-in form. */
  cancelPasswordChange: () => void;
  /** Send the authenticator code (or a recovery code) of the second-factor step. */
  completeMfa: (code: string, recovery: boolean) => Promise<void>;
  cancelMfa: () => void;
  /** The second factor is set up: the session is a full one now. */
  finishMfaEnrolment: () => Promise<void>;
  fetchWorkspace: () => Promise<void>;
  retryFailedWorkspaceEndpoints: () => Promise<void>;
  refreshMarketData: () => Promise<void>;
  /** The board's retry: abandon the market read in flight (if any) and issue one new read. */
  retryMarketData: () => Promise<void>;
  applyLiveQuotePatch: (batch: ReadonlyMap<string, LiveQuoteDelta>) => {
    patchedCount: number;
    unseenCount: number;
  };
  /**
   * Publish the context the caller is standing in, owned by `useTraderContext`.
   *
   * A context change is not cosmetic: the projections already read describe another context, so the
   * change clears them and supersedes the reads still in flight for it
   * (`refetchTradingContextProjections`).
   */
  publishTradingContext: (context: TraderContext) => void;
  /**
   * Re-read the projection lanes the current trading context invalidated.
   *
   * Only the lanes this session has asked for are re-read - a first read still in flight or a failed
   * one included - so a context change refreshes what a surface is showing instead of starting
   * reads the product was not making anyway. One pass runs at a time and a change that arrives
   * during one queues another, so a rapid switch cannot leave the last context unanswered.
   * Identity-gated like every other protected read.
   */
  refetchTradingContextProjections: () => Promise<void>;
  subscribeDecisionStreams: () => void;
  refreshMonitoring: () => Promise<void>;
  /**
   * Read the review projection (decisions, resolved evidence, monitoring posture) on
   * demand. The review surface calls this when it opens; it is never part of the
   * workspace batch, because resolving evidence is per-entity work.
   */
  fetchReviewContext: () => Promise<void>;
  /**
   * Read the nomination windows the deployment declares, for the desk's clock.
   *
   * The day board asks for this when the Decision workspace mounts; the read is task-scoped
   * rather than part of the workspace batch, and the store's lane coalesces repeat asks. The
   * gas day is optional: omitting it asks for the gas day containing the current UTC instant,
   * which is the day the board is about.
   */
  fetchNominationWindows: (gasDay?: string) => Promise<void>;
  fetchAnalysisSnapshots: () => Promise<void>;
  /**
   * Record the context the caller is standing in as a reproducibility reference, and select it.
   *
   * Returns the message key the surface should show, or null when nothing was recorded. The
   * list is re-read from the backend afterwards rather than appended to optimistically, and the
   * recorded reference becomes the citation the next report run carries - that is the order the
   * workflow has: freeze the context, then cite it.
   */
  recordAnalysisSnapshot: (
    context: Record<string, string | null | undefined>,
    runtimeDbReady: boolean,
  ) => Promise<string | null>;
  setReviewSnapshotId: (snapshotId: string | null) => void;
  fetchMe: () => Promise<void>;
  signIn: () => Promise<void>;
  signOut: () => Promise<void>;
  saveProviderCredential: (providerId: string, apiKey: string, label: string) => Promise<void>;
  testProviderConnection: (providerId: string) => Promise<void>;
  acknowledgeMonitoringAlert: (alertId: string) => Promise<void>;
  analyzeMonitoringAlert: (
    alertId: string,
    question: string,
    language: "en" | "zh-CN",
  ) => Promise<void>;
  /**
   * Save one reviewed contract draft through the governed write.
   *
   * Returns the server's saved contract (its refreshed `edit_token` and stored `notes`
   * included) on success, or `null` when the save failed or its response was dropped as
   * stale. A failed save never reports success: the message/conflict state is set here and
   * the caller's draft stays untouched.
   *
   * The message/conflict notice belongs to the draft session that submitted the save: a
   * draft transition or a newer save takes that notice away, so a late answer cannot publish
   * it against another draft. A committed write whose notice was taken away still returns its
   * saved contract and refreshes the same-identity library, so the editor's own session guard
   * decides whether the result still belongs to the shown draft.
   */
  saveDraftContract: (contract: UpstreamContractInputDTO | TypedContractInputDTO) => Promise<UpstreamContractDTO | null>;
  /** Retire or reinstate a stored contract, then re-read the library. Throws on refusal. */
  setContractLifecycle: (
    contractId: string,
    action: "retire" | "reinstate",
    reason: string,
    editToken: string,
  ) => Promise<void>;
  recordReviewDecision: (body: ReviewDecisionInputDTO) => Promise<void>;
  /**
   * Compare the sale options and recommend an allocation.
   *
   * `provenanceKey` is the caller's provenance key for the request it is sending - trading
   * context plus the canonical input identity of the request
   * (`app/model/decisionResultProvenance.ts`); it becomes the result's provenance **only if the
   * run succeeds**, so a context or input change is never erased by a failed retry and the
   * surface can tell a current result from a stale one.
   *
   * A failure is kept in the action's own lane as its structured cause (`routeCompareAction`),
   * which the surface renders through the product error taxonomy. The global `error` string is
   * deliberately not set: the map renders that one raw, and a governed compute's refusal belongs
   * next to the action with its correlation id, not as an exception string somewhere else.
   *
   * The run is held to a bounded client deadline (the transport receives an AbortSignal; expiry
   * releases the pending lane as this typed timeout failure, not a cancellation of server work,
   * and a late answer commits nothing).
   */
  recommendRouteAllocation: (
    request: RouteRecommendationRequestDTO,
    provenanceKey: string,
    options?: DecisionComputeRequestOptions,
  ) => Promise<void>;
  /**
   * Optimise the resource pool.
   *
   * `provenanceKey` carries the same successful-result provenance as `recommendRouteAllocation`;
   * the held result is withheld from current metrics while it does not match this caller's
   * current inputs. The same bounded client deadline applies.
   */
  optimizeResourcePool: (
    request: PortfolioOptimizationRequestDTO,
    provenanceKey: string,
    options?: DecisionComputeRequestOptions,
  ) => Promise<void>;
  fetchGlossaryContext: (
    term: string,
    params?: { lang?: string; duration_start_utc?: string; duration_end_utc?: string },
  ) => Promise<void>;
  askAnalysis: (body: AnalysisRequestDTO) => Promise<void>;
  generatePortfolioReport: (body: AnalysisRequestDTO) => Promise<void>;
}
