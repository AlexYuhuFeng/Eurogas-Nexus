import { marketReadWantsSources, needsCommercialWorkspaceReads, workspaceReadNeeded, workspaceReadOrder } from "./workspaceReadScope";
import { create } from "zustand";
import { liveStatus, onLiveStatus, setLiveEnabled, type LiveQuoteDelta } from "@/app/data/liveStream";
import { shareRows } from "@/app/data/sameValue";
import { quoteJoin } from "@/app/data/quoteSequence";
import { clearQuoteFeed, patchMarketQuotesInPlace } from "@/stores/quoteFeed";
import {
  CLIENT_RELEASE_METADATA,
  ReleaseCompatibility,
  compatibilityForServer,
} from "@/app/releaseCompatibility";
import {
  contextAlerts,
  contextIsUsable,
  contextNormalizedRows,
  contextOpportunities,
  contextQuotes,
  sliceRows,
} from "@/app/model/marketContextModel";
import {
  snapshotIsUsable,
  snapshotPnlSnapshots,
  snapshotResourcePoolOptions,
  snapshotScreenOrders,
  snapshotSummary,
} from "@/app/model/portfolioSnapshotModel";
import { reviewDecisions, reviewIsUsable } from "@/app/model/reviewContextModel";
import {
  projectionRequestContext,
  type ProjectionRequestContext,
} from "@/app/model/projectionContext";
import {
  DEFAULT_TRADER_CONTEXT,
  traderContextKey,
  type TraderContext,
} from "@/app/context/traderContext";
import {
  analysisSnapshotReadiness,
  analysisSnapshotRequest,
  snapshotContextFrom,
} from "@/app/model/analysisSnapshotModel";
import { sourceRunOutcome, type SourceRunOutcome } from "@/app/model/sourceRunModel";
import { latestUpdateStamp } from "@/app/model/boardQuote";
import { runtimeStoreStatus } from "@/app/model/dataPlaneStatus";
import {
  IDLE_DECISION_ACTION_STATE,
  decisionActionFailed,
  decisionActionPending,
  decisionActionSucceeded,
  type DecisionActionState,
} from "@/app/model/decisionActionModel";
import { contractSaveFailureKind } from "@/app/model/contractDraftModel";
import { describeFailure } from "@/app/experience/errorPresentation";
import {
  api,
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
import { setDeploymentMapDefault } from "@/app/mapTileProviders";
import {
  DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
  MARKET_READ_TIMEOUT_MS,
  DEFAULT_LOGOUT_TIMEOUT_MS,
  AUTHENTICATED_AUTH_STATE,
  commitWorkspaceLoad,
  decisionComputeTimeoutMs,
  identityDeniedWorkspaceReset,
  isIdentityGateOpen,
  loadWorkspaceEndpoint,
  loadWorkspaceEndpoints,
  knownWorkspaceLoaders,
  IdentityReadCoordinator,
  ReadRefreshCoordinator,
  resetIdentityScopedCaches,
  isIdentityDeniedMessage,
  UNRESOLVED_AUTH_STATE,
  UNAUTHENTICATED_AUTH_STATE,
  withAbortTimeout,
  WorkspaceEndpointFailureCode,
  type AuthState,
  type WorkspaceLoaderOutcome,
  WorkspaceLoadCoordinator,
  type WorkspaceLoader,
} from "./workspaceLoading";
import {
  HTTPS_REQUIRED_KEY,
  insecureSessionCookieSuspected,
  SESSION_EXPIRED_KEY,
  UNKNOWN_AUTH_STATUS,
  authStatusSnapshot,
  bootstrapStartState,
  devLoginCurrentUser,
  devLoginErrorKey,
  identityFailureKey,
  passwordChangeErrorKey,
  mfaErrorKey,
  shouldTryDevAfterLocalFailure,
  shouldTryLocalAfterDevFailure,
  resolveIdentity,
  type AuthStatusSnapshot,
} from "./authGate";

/** One context-change re-read pass at a time, with a later change queued behind it. */
let projectionRefetchActive = false;
let projectionRefetchQueued = false;
const workspaceLoadCoordinator = new WorkspaceLoadCoordinator();
const readRefreshCoordinator = new ReadRefreshCoordinator();
/** Which market read last set `marketReadStartedAtMs` (only it clears it). */
let marketReadSequence = 0;
/** The market lane's source-list read (`marketReadWantsSources`, workspaceReadScope.ts). */
let marketSourcesDue = true;
let marketSourcesReadAtMs = Number.NEGATIVE_INFINITY;

/**
 * The exchange rates change once a day, not with a tick: the market lane reads them on its first
 * pass and then at most this often (a failed read is due again at once). Every snapshot read used
 * to send them too, which doubled the idle request count for no new figure.
 */
export const FX_REFRESH_MS = 5 * 60_000;
let fxRatesReadAtMs = Number.NEGATIVE_INFINITY;

/** A `sources` notice, a reconnect or a new identity: the next market read reads the sources. */
export function noteMarketSourcesChanged(): void {
  marketSourcesDue = true;
}

function marketSourcesWanted(nowMs: number): boolean {
  return marketReadWantsSources({
    due: marketSourcesDue,
    live: liveStatus().state === "live",
    nowMs,
    lastReadAtMs: marketSourcesReadAtMs,
  });
}
const identityReadCoordinator = new IdentityReadCoordinator();
const MARKET_REFRESH_ERROR_PREFIX = "Market refresh partial:";
/** How many recent Analysis Snapshots the reproducibility picker offers. */
const SNAPSHOT_PICKER_LIMIT = 25;
let logoutInProgress = false;
/**
 * Which contract save owns the editor's save feedback, and which save still owns `loading`.
 *
 * `saveDraftContract` publishes a draft-scoped notice ("… persisted for decision support", the
 * reload-and-reconcile conflict, or a failed save's error), and `clearContractSaveFeedback` is
 * the editor saying it has moved to another draft. A save may publish its notice only while it
 * is still the newest claim on it: a draft transition or a newer save takes the claim away, so
 * a late answer from a superseded save must not show a notice against whatever draft is held
 * now. `contractSaveAttemptSequence` is the same kind of claim for the busy flag alone, so a
 * superseded attempt cannot settle a `loading` a newer action owns.
 *
 * This is publication ownership, not a security generation: `identityReadCoordinator` stays the
 * only guard for whether a response may be written at all, and the two are deliberately
 * separate. A committed write still returns its saved contract (the submitting editor's own
 * draft-session guard decides whether it lands) and still refreshes the same-identity contract
 * library; only the notice is draft-scoped.
 */
let contractSaveFeedbackSequence = 0;
let contractSaveAttemptSequence = 0;

function timestampMs(value: string): number {
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? 0 : parsed;
}

function latestTimestamp(values: Array<string | null | undefined>): string | null {
  const latestTimestampMs = values.reduce<number>(
    (latest, value) => Math.max(latest, value ? timestampMs(value) : 0),
    0,
  );
  return latestTimestampMs > 0 ? new Date(latestTimestampMs).toISOString() : null;
}

/**
 * Render one connection-test outcome from the backend's own shape. GIE answers with a bounded
 * per-product aggregate (connectivity is never a certification claim); the LLM providers answer
 * with a single `connection_status`. The message never contains a credential or payload.
 */
function connectionTestMessage(
  providerId: string,
  data: {
    connection_status?: string;
    connection_error_code?: string | null;
    connection?: {
      ok: boolean;
      error_code: string | null;
      products: Array<{ product: string; ok: boolean; record_count: number }>;
    };
  },
): string {
  if (data.connection) {
    if (!data.connection.ok) {
      return `${providerId} live connection failed: ${data.connection.error_code ?? "unknown"}`;
    }
    const perProduct = data.connection.products
      .map((product) => `${product.product}:${product.ok ? "ok" : "failed"}(${product.record_count})`)
      .join(" ");
    return `${providerId} live connection passed (bounded page per product${perProduct ? `: ${perProduct}` : ""}).`;
  }
  return data.connection_status === "success"
    ? `${providerId} live connection passed.`
    : `${providerId} live connection failed: ${data.connection_error_code ?? data.connection_status ?? "unknown"}`;
}

function closeDecisionStreams() {
  setLiveEnabled(false);
}

/** The session's live data ends: the connection closes and the pending quote deltas go with it. */
function endLiveSession() {
  closeDecisionStreams();
  clearQuoteFeed();
  quoteJoin.reset();
}

/**
 * Dev-only: a Vite hot replacement creates a new module instance whose closer list is empty,
 * so the replaced instance closes its own streams instead of orphaning them.
 */
if (import.meta.hot) {
  import.meta.hot.dispose(() => {
    closeDecisionStreams();
  });
}

function startWorkspaceLoad() {
  readRefreshCoordinator.beginWorkspaceLoad();
  return workspaceLoadCoordinator.start();
}

function invalidateIdentitySession() {
  identityReadCoordinator.invalidate();
  marketSourcesDue = true;
  marketSourcesReadAtMs = Number.NEGATIVE_INFINITY;
  fxRatesReadAtMs = Number.NEGATIVE_INFINITY;
  readRefreshCoordinator.invalidateLanes();
  workspaceLoadCoordinator.cancel();
  endLiveSession();
  // The context and the lanes it asked for belong to the identity that resolved them: the next
  // session resolves its own, nothing queued survives the one that just ended, and no protected
  // read may be issued - or committed - under the context it stood in.
  projectionRefetchQueued = false;
  resetProjectionLanes();
  tradingContextGeneration += 1;
  useApiStore.setState({ tradingContext: DEFAULT_TRADER_CONTEXT });
}

function isIdentityDenied(error: unknown): boolean {
  return error instanceof Error && isIdentityDeniedMessage(error.message);
}

/**
 * User-triggered follow-up reads answer a question asked by one identity, so a
 * response may only be written back while that identity is still the current
 * one. A sign-out or a sign-in as another principal invalidates the generation;
 * a late response from the previous generation is dropped rather than written
 * into a shell that no longer represents it.
 */
function followUpReadIsCurrent(generation: number): boolean {
  return !logoutInProgress && identityReadCoordinator.isCurrent(generation);
}

/** The projection lanes: one coherent read model each (Architecture V2 Wave 5). */
type ProjectionLaneKey = "marketContext" | "portfolioSnapshot" | "reviewContext";

/**
 * The empty reading of each lane: what the state holds before the lane has answered for the
 * context the caller is standing in.
 *
 * A context change clears exactly these fields (and the lane's own endpoint records), so a payload
 * read for the context the caller has left is never shown under the new one while its replacement
 * is in flight: a projection is coherent with the gas day its own `time_basis` declares, and that
 * declaration cannot be re-labelled by a selector.
 */
const EMPTY_PROJECTION_LANE_READINGS: Record<ProjectionLaneKey, Partial<ApiState>> = {
  marketContext: {
    marketContext: null,
    normalizedMarkets: [],
    marketSpreads: [],
    marketQuotes: [],
    intradayOpportunities: [],
    monitoringAlerts: [],
    marketLastUpdatedAtUtc: null,
  },
  portfolioSnapshot: {
    portfolioSnapshot: null,
    screenOrders: [],
    pnlSnapshots: [],
    portfolioSummary: null,
    resourcePoolOptions: null,
  },
  reviewContext: { reviewContext: null, reviewDecisions: [] },
};

/**
 * The newest request each projection lane has issued, and whether this session has asked for it.
 *
 * `sequence` makes a late answer unable to overwrite a newer one, including the A -> B -> A switch
 * where a context key alone would look current again. `requested` is what a context change
 * re-reads: a lane whose first read is still in flight, or whose read failed, has been asked for
 * and owes the caller an answer, so re-reading only the lanes that already hold a payload would
 * drop a first load with no replacement.
 */
const projectionLanes: Record<ProjectionLaneKey, { sequence: number; requested: boolean }> = {
  marketContext: { sequence: 0, requested: false },
  portfolioSnapshot: { sequence: 0, requested: false },
  reviewContext: { sequence: 0, requested: false },
};

/** Bumped by every published context change; a request carries the generation it was built under. */
let tradingContextGeneration = 0;

/** One projection request: the lane it belongs to and the state it must still match to be written. */
interface ProjectionClaim {
  readonly lane: ProjectionLaneKey;
  readonly sequence: number;
  readonly contextGeneration: number;
  readonly identityGeneration: number;
}

function isProjectionLaneKey(key: string): key is ProjectionLaneKey {
  return key in projectionLanes;
}

/** Claim a lane for one request, in the tick that builds it. */
function claimProjectionLane(lane: ProjectionLaneKey): ProjectionClaim {
  const state = projectionLanes[lane];
  state.requested = true;
  state.sequence += 1;
  return {
    lane,
    sequence: state.sequence,
    contextGeneration: tradingContextGeneration,
    identityGeneration: identityReadCoordinator.capture(),
  };
}

/**
 * Whether an answer may still be written: it is the newest request in its lane, for the context
 * generation it was asked under, and for the identity that asked. A context switch, a superseding
 * re-read and a sign-out each change one of those.
 */
function projectionClaimIsCurrent(claim: ProjectionClaim): boolean {
  return (
    projectionLanes[claim.lane].sequence === claim.sequence &&
    claim.contextGeneration === tradingContextGeneration &&
    followUpReadIsCurrent(claim.identityGeneration)
  );
}

/** Whether a pass's claim for one lane still owns it (`true` when the pass did not read the lane). */
function projectionClaimHolds(claim: ProjectionClaim | undefined): boolean {
  return claim === undefined || projectionClaimIsCurrent(claim);
}

/** Claim every projection lane a pass is about to read, so each answer can be held to its request. */
function claimProjectionLanes(
  loaders: ReadonlyArray<readonly [string, WorkspaceApiLoader]>,
): Partial<Record<ProjectionLaneKey, ProjectionClaim>> {
  const claims: Partial<Record<ProjectionLaneKey, ProjectionClaim>> = {};
  for (const [key] of loaders) {
    if (isProjectionLaneKey(key)) claims[key] = claimProjectionLane(key);
  }
  return claims;
}

/**
 * The contract library's own read lane (`upstreamContracts`).
 *
 * The workspace batch, its bounded retry and a committed save's refresh all answer the same
 * question, and their answers can return out of order. As in a projection lane the newest request
 * owns the field; the difference is the invalidation a committed write performs: every library
 * read dispatched before the write is a pre-write read and loses its claim even when the save's
 * own refresh is never dispatched, so a late pre-write answer cannot replace the library the
 * write just changed. A claim is tested, not held, so a dropped answer leaves the last rows in
 * place rather than publishing an empty library.
 */
let contractLibrarySequence = 0;

interface ContractLibraryClaim {
  readonly sequence: number;
  readonly identityGeneration: number;
}

/** Claim the library lane for one read, in the tick that dispatches it. */
function claimContractLibrary(): ContractLibraryClaim {
  contractLibrarySequence += 1;
  return {
    sequence: contractLibrarySequence,
    identityGeneration: identityReadCoordinator.capture(),
  };
}

/** A committed write turns every library read already in flight into a pre-write read. */
function invalidateContractLibraryReads(): void {
  contractLibrarySequence += 1;
}

/** Whether a library answer may still be written: newest in the lane, for the identity that asked. */
function contractLibraryClaimIsCurrent(claim: ContractLibraryClaim): boolean {
  return (
    claim.sequence === contractLibrarySequence &&
    followUpReadIsCurrent(claim.identityGeneration)
  );
}

/** Whether a pass's claim still owns the library (`true` when the pass did not read it). */
function contractLibraryClaimHolds(claim: ContractLibraryClaim | undefined): boolean {
  return claim === undefined || contractLibraryClaimIsCurrent(claim);
}

/** Claim the library lane for a pass about to read it, when the pass reads it at all. */
function claimContractLibraryFor(
  loaders: ReadonlyArray<readonly [string, WorkspaceApiLoader]>,
): ContractLibraryClaim | undefined {
  return loaders.some(([key]) => key === "upstreamContracts")
    ? claimContractLibrary()
    : undefined;
}

/**
 * A committed write turns every pooled-resource read already in flight into a pre-write read.
 *
 * The resource view is a slice of the portfolio projection, so the lane's own sequence is what
 * the save's canonical re-read claims; a batch dispatched before the write can then no longer
 * publish the payload it read before the contract changed.
 */
function invalidatePortfolioLaneReads(): void {
  projectionLanes.portfolioSnapshot.sequence += 1;
}

/** The lanes this session has asked for. */
function requestedProjectionLanes(): ProjectionLaneKey[] {
  return (Object.keys(projectionLanes) as ProjectionLaneKey[]).filter(
    (lane) => projectionLanes[lane].requested,
  );
}

function resetProjectionLanes(): void {
  for (const lane of Object.values(projectionLanes)) lane.requested = false;
}

/** The cleared readings of the given lanes, with the endpoint records that described them. */
function clearedProjectionLanes(
  state: ApiState,
  lanes: ReadonlyArray<ProjectionLaneKey>,
): Partial<ApiState> {
  const cleared: Partial<ApiState> = {};
  const endpointMeta = { ...state.endpointMeta };
  const endpointErrors = { ...state.endpointErrors };
  const endpointErrorCodes = { ...state.endpointErrorCodes };
  for (const lane of lanes) {
    Object.assign(cleared, EMPTY_PROJECTION_LANE_READINGS[lane]);
    delete endpointMeta[lane];
    delete endpointErrors[lane];
    delete endpointErrorCodes[lane];
  }
  return { ...cleared, endpointMeta, endpointErrors, endpointErrorCodes };
}

/**
 * The endpoint records after one pass, merged per key.
 *
 * A pass records the endpoints it read and leaves every other key as it was: a projection lane that
 * answered while the pass was in flight keeps its own metadata and errors, and a key the pass never
 * read keeps whatever the last read of it established. `skip` names the keys a newer lane owns.
 */
function endpointRecordsAfterPass(
  state: ApiState,
  outcomes: ReadonlyArray<{ key: string; outcome: WorkspaceLoaderOutcome<WorkspaceResponse> }>,
  skip: ReadonlySet<string> = new Set(),
): Pick<ApiState, "endpointMeta" | "endpointErrors" | "endpointErrorCodes"> {
  const endpointMeta = { ...state.endpointMeta };
  const endpointErrors = { ...state.endpointErrors };
  const endpointErrorCodes = { ...state.endpointErrorCodes };
  for (const key of new Set([...Object.keys(endpointMeta), ...Object.keys(endpointErrors)])) {
    if (!projectionOwnsLegacyKey(key)) continue;
    delete endpointMeta[key];
    delete endpointErrors[key];
    delete endpointErrorCodes[key];
  }
  for (const { key, outcome } of outcomes) {
    if (projectionOwnsLegacyKey(key)) {
      delete endpointMeta[key];
      delete endpointErrors[key];
      delete endpointErrorCodes[key];
      continue;
    }
    if (skip.has(key)) continue;
    if (outcome.ok) {
      delete endpointErrors[key];
      delete endpointErrorCodes[key];
      endpointMeta[key] = outcome.value.meta;
    } else {
      endpointErrors[key] = outcome.error.message;
      endpointErrorCodes[key] = outcome.error.code;
    }
  }
  return { endpointMeta, endpointErrors, endpointErrorCodes };
}

/** Once requested, a projection owns its rows; unfiltered reads cannot widen them. */
function projectionOwnsLegacyKey(key: string): boolean {
  return (
    (projectionLanes.marketContext.requested &&
      ["normalizedMarkets", "marketSpreads", "marketQuotes", "intradayOpportunities", "monitoringAlerts"].includes(key)) ||
    (projectionLanes.reviewContext.requested && key === "reviewDecisions")
  );
}

/**
 * A read the requested market lane makes itself: the batch would fetch it only to drop it (the
 * lane owns those rows), and on a large quote table that was a second slow read of the same
 * quotes beside the lane's own, on every cold load of the market workspace. The source list is
 * the lane's too (it reads it with its first answer): the batch read it a second time.
 */
const MARKET_LANE_READS = new Set([
  "normalizedMarkets", "marketSpreads", "marketQuotes", "intradayOpportunities", "monitoringAlerts", "fxRates",
  "sources",
]);

function marketLaneReadsItself(key: string): boolean {
  return projectionLanes.marketContext.requested && MARKET_LANE_READS.has(key);
}

/** Whether a context-change re-read may run: an authenticated session, and no sign-out in flight. */
function projectionRefetchIsAllowed(): boolean {
  return !logoutInProgress && isIdentityGateOpen(useApiStore.getState().authState);
}

/** Re-read one projection lane for the context the caller has moved to. */
function reReadProjectionLane(
  lane: ProjectionLaneKey,
  query: ProjectionRequestContext,
): Promise<void> {
  const store = useApiStore.getState();
  if (lane === "marketContext") return store.refreshMarketData();
  if (lane === "reviewContext") return store.fetchReviewContext();
  return reReadPortfolioSnapshot(query);
}

/**
 * Answer the portfolio lane for one context.
 *
 * The lane rides the workspace batch, so its re-read is its own bounded read rather than a second
 * batch. An answer a newer request has superseded is dropped, a failed re-read records the failure
 * where every other endpoint failure is recorded, and a 401 fails the session closed exactly as it
 * does inside the batch the lane rides.
 */
function reReadPortfolioSnapshot(query: ProjectionRequestContext): Promise<void> {
  const claim = claimProjectionLane("portfolioSnapshot");
  return loadWorkspaceEndpoint((options) => api.portfolioSnapshot(query, options), {
    retries: 0,
    timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
  }).then((outcome) => {
    const identityReset = identityDeniedWorkspaceReset(
      [{ key: "portfolioSnapshot", outcome }],
      DEFAULT_MONITORING_SUMMARY,
    );
    if (identityReset) {
      invalidateIdentitySession();
      useApiStore.setState({ ...identityReset, authErrorKey: SESSION_EXPIRED_KEY });
      return;
    }
    if (!projectionClaimIsCurrent(claim)) return;
    useApiStore.setState((state) => ({
      ...endpointRecordsAfterPass(state, [{ key: "portfolioSnapshot", outcome }]),
      ...(outcome.ok
        ? applyPortfolioSnapshot(state, outcome.value.data as PortfolioSnapshotProjectionDTO)
        : {}),
    }));
  });
}

/**
 * The Prices page's "Updated" stamp: the newest market row, each capped at the time the server
 * received it and the whole at the server's read (QA-R-05), so a future-dated tick never shows
 * a time that has not happened yet.
 */
function latestMarketObservedAt(
  normalizedMarkets: NormalizedMarketObsDTO[],
  marketQuotes: MarketQuoteDTO[],
  fxRates: FxRateDTO[],
  serverAsOf: string | null = null,
): string | null {
  return latestUpdateStamp([...normalizedMarkets, ...marketQuotes, ...fxRates], serverAsOf);
}

/**
 * Architecture V2 Wave 5: map one market-context projection onto the market lane.
 *
 * The projection is the market surface's coherent source - one as-of instant, one
 * time basis, per-slice freshness. Its slices are written into the same state
 * fields the surfaces already read, so no downstream model changes, while every
 * value now comes from a single payload.
 *
 * The projection is never treated as an empty market: a payload the backend could
 * not serve (or whose quotes slice was withheld) leaves the previous values in
 * place, and the surface qualifies them from `sliceReadings`/`degradedSlices`.
 *
 * A successful projection replaces its row set. Merging unfiltered rows would contradict
 * the hub/product scope declared by the payload.
 */
function applyMarketContext(
  state: ApiState,
  projection: MarketContextProjectionDTO | null,
  fxRates: FxRateDTO[] = state.fxRates,
): Pick<
  ApiState,
  | "marketContext"
  | "normalizedMarkets"
  | "marketSpreads"
  | "marketQuotes"
  | "intradayOpportunities"
  | "monitoringAlerts"
  | "marketLastUpdatedAtUtc"
> {
  const usable = contextIsUsable(projection);
  // Structural sharing (app/data/sameValue.ts): a re-read (every 30 s while prices stream) that
  // repeats a row keeps the held object, and a slice it repeats whole keeps the held array, so
  // the board, the charts and the lists are not rebuilt for a snapshot that changed nothing.
  const normalizedMarkets = usable ? shareRows(state.normalizedMarkets, contextNormalizedRows(projection)) : state.normalizedMarkets;
  const marketSpreads = usable
    ? shareRows(state.marketSpreads, sliceRows<MarketSpreadDTO>(projection, "spreads"))
    : state.marketSpreads;
  const marketQuotes = usable
    ? shareRows(state.marketQuotes, contextQuotes(projection))
    : state.marketQuotes;
  const intradayOpportunities = usable
    ? shareRows(state.intradayOpportunities, contextOpportunities(projection))
    : state.intradayOpportunities;
  const monitoringAlerts = usable ? shareRows(state.monitoringAlerts, contextAlerts(projection)) : state.monitoringAlerts;

  return {
    marketContext: projection,
    normalizedMarkets,
    marketSpreads,
    marketQuotes,
    intradayOpportunities,
    monitoringAlerts,
    marketLastUpdatedAtUtc: latestMarketObservedAt(
      normalizedMarkets,
      marketQuotes,
      fxRates,
      usable ? projection?.as_of_utc ?? null : null,
    ),
  };
}

/**
 * Architecture V2 Wave 5: map one portfolio-snapshot projection onto the portfolio
 * lane. The projection's slices fill the same ApiState fields the surfaces already
 * read, so no downstream model changes.
 *
 * The summary is an aggregate: a projection whose summary slice the backend did not
 * serve leaves the previous values in place instead of reporting an unmeasured
 * portfolio as an empty (zero-valued) one.
 */
function applyPortfolioSnapshot(
  state: ApiState,
  projection: PortfolioSnapshotProjectionDTO | null,
): Pick<
  ApiState,
  | "portfolioSnapshot"
  | "screenOrders"
  | "pnlSnapshots"
  | "portfolioSummary"
  | "resourcePoolOptions"
> {
  if (!snapshotIsUsable(projection)) {
    return {
      portfolioSnapshot: projection,
      screenOrders: state.screenOrders,
      pnlSnapshots: state.pnlSnapshots,
      portfolioSummary: state.portfolioSummary,
      resourcePoolOptions: state.resourcePoolOptions,
    };
  }
  return {
    portfolioSnapshot: projection,
    screenOrders: snapshotScreenOrders(projection),
    pnlSnapshots: snapshotPnlSnapshots(projection),
    portfolioSummary: snapshotSummary(projection),
    // The pool block comes from the same coherent payload instead of a second route
    // call, and a slice the backend withheld leaves the previous options in place.
    resourcePoolOptions: snapshotResourcePoolOptions(projection) ?? state.resourcePoolOptions,
  };
}

/**
 * The portfolio lane unchanged, for a projection read that was superseded by a context change.
 *
 * Nothing is written: the state keeps the reading it has (the cleared one, after a context change),
 * and the re-read the change started replaces it with the current context's payload, so a strip is
 * never re-labelled as a context it was not read for.
 */
function retainedPortfolioLane(
  state: ApiState,
): Pick<
  ApiState,
  | "portfolioSnapshot"
  | "screenOrders"
  | "pnlSnapshots"
  | "portfolioSummary"
  | "resourcePoolOptions"
> {
  return {
    portfolioSnapshot: state.portfolioSnapshot,
    screenOrders: state.screenOrders,
    pnlSnapshots: state.pnlSnapshots,
    portfolioSummary: state.portfolioSummary,
    resourcePoolOptions: state.resourcePoolOptions,
  };
}

/**
 * Projection lanes read through one loader key but write several state fields.
 * A retried projection must re-derive every field it feeds, so the retry path maps
 * the payload through the same applier the periodic lane uses.
 */
const PROJECTION_LANE_APPLIERS: Record<
  string,
  (state: ApiState, payload: unknown) => Partial<ApiState>
> = {
  marketContext: (state, payload) =>
    applyMarketContext(state, payload as MarketContextProjectionDTO | null),
  portfolioSnapshot: (state, payload) =>
    applyPortfolioSnapshot(state, payload as PortfolioSnapshotProjectionDTO | null),
  reviewContext: (state, payload) => {
    const projection = payload as ReviewContextProjectionDTO | null;
    return {
      reviewContext: projection,
      reviewDecisions: reviewIsUsable(projection)
        ? reviewDecisions(projection)
        : state.reviewDecisions,
    };
  },
};

/** Optional per-run bound for a governed decision compute; unusable values keep the default. */
type DecisionComputeRequestOptions = {
  timeoutMs?: number;
};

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



function withoutLegacyFlag<T extends object>(body: T): T {
  const payload = { ...body } as Record<string, unknown>;
  delete payload["research" + "_only"];
  return payload as T;
}

// ---------------------------------------------------------------------------
// Independent endpoint loading. Each endpoint has its own deadline and retry;
// failures are recorded per endpoint and can be retried without reloading the workspace.
// ---------------------------------------------------------------------------

type LoaderOutcome<T> = { ok: true; value: T } | { ok: false; error: string };

async function loadEndpointWithRetry<T>(
  loader: () => Promise<T>,
  retries = 1,
): Promise<LoaderOutcome<T>> {
  for (let attempt = 0; ; attempt += 1) {
    try {
      return { ok: true, value: await loader() };
    } catch (error) {
      if (attempt >= retries) return { ok: false, error: String(error) };
      await new Promise((resolve) => setTimeout(resolve, 250 * (attempt + 1)));
    }
  }
}

/**
 * endpointMeta key -> loader. Keys keep the historical endpointMeta names.
 * Identity (`/me`) is deliberately NOT part of this batch: it is resolved by
 * `bootstrapIdentity()` before any protected endpoint may be requested.
 */
type WorkspaceResponse = { data: unknown; meta: ApiMeta };
type WorkspaceApiLoader = WorkspaceLoader<WorkspaceResponse>;

/**
 * The workspace batch, bound to the query of the pass that issues it.
 *
 * The query is an argument rather than a store read because `loadWorkspaceEndpoint` re-invokes its
 * loader on a retry attempt: a loader that resolved the question from the store each time could ask
 * a second one while the pass still judged every answer against the first.
 */
function workspaceLoaders(query: ProjectionRequestContext): Array<[string, WorkspaceApiLoader]> {
  return [
    ["referenceNodes", (options) => api.nodes(undefined, options)],
    ["referenceEdges", (options) => api.edges(undefined, options)],
    ["sources", api.sources],
    ["normalizedMarkets", api.normalizedMarketObservations],
    ["marketSpreads", api.marketSpreads],
    ["marketQuotes", api.marketQuotes],
    ["intradayOpportunities", api.intradayOpportunities],
    // Architecture V2 Wave 5: the portfolio lane reads ONE coherent projection
    // (summary, screen orders, PnL snapshots, contracts on one as-of) instead of
    // joining /portfolio/live-summary, /portfolio/screen-orders and
    // /portfolio/pnl-snapshots. The slices fill the same ApiState fields. The read
    // carries the context the pass was built with, so the payload declares the gas
    // day the caller selected instead of the one the backend derived from its clock.
    ["portfolioSnapshot", (options) => api.portfolioSnapshot(query, options)],
    ["fxRates", api.fxRates],
    ["flows", api.flowObservations],
    ["capacity", api.capacityObservations],
    ["storage", api.storageObservations],
    ["lng", api.lngObservations],
    ["tsoAccess", (options) => api.tsoAccess(undefined, options)],
    ["routes", api.routeEligibility],
    ["routeCandidates", api.routeCandidates],
    ["tsoTariffs", api.tsoTariffs],
    ["upstreamContracts", api.upstreamContracts],
    ["glossaryTerms", (options) => api.glossary("en", undefined, options)],
    ["runtimeDb", api.runtimeDb],
    ["runtimeDependencies", api.runtimeDependencies],
    ["credentialProviders", api.credentialProviders],
    ["monitoringAlerts", api.monitoringAlerts],
    ["monitoringSummary", api.monitoringSummary],
    ["reviewDecisions", (options) => api.reviewDecisions(undefined, options)],
    ["pipelineHealth", api.pipelineHealth],
  ];
}

/**
 * Retry-only loaders: reads the market lane performs outside the workspace batch.
 *
 * They are deliberately absent from the batch so an initial workspace load does not
 * request the projection a second time, but a failed market read stays retryable
 * through the same bounded control as every other endpoint. Like the batch they are
 * bound to the query of the pass that issues them.
 */
function retryOnlyLoaders(
  query: ProjectionRequestContext,
): Array<[string, WorkspaceApiLoader]> {
  return [
    ["marketContext", (options) => api.marketContext(query, options)],
    ["reviewContext", (options) => api.reviewContext(query, options)],
  ];
}

/** endpointMeta key -> ApiState slice key. */
const WORKSPACE_STATE_KEYS: Record<string, keyof ApiState> = {
  referenceNodes: "nodes",
  referenceEdges: "edges",
  sources: "sources",
  normalizedMarkets: "normalizedMarkets",
  marketSpreads: "marketSpreads",
  marketQuotes: "marketQuotes",
  intradayOpportunities: "intradayOpportunities",
  fxRates: "fxRates",
  flows: "flows",
  capacity: "capacity",
  storage: "storage",
  lng: "lng",
  tsoAccess: "tsoAccess",
  routes: "routes",
  routeCandidates: "routeCandidates",
  tsoTariffs: "tsoTariffs",
  upstreamContracts: "upstreamContracts",
  glossaryTerms: "glossaryTerms",
  runtimeDb: "runtimeDb",
  runtimeDependencies: "runtimeDependencies",
  credentialProviders: "credentialProviders",
  monitoringAlerts: "monitoringAlerts",
  monitoringSummary: "monitoringSummary",
  reviewDecisions: "reviewDecisions",
  pipelineHealth: "pipelineHealth",
};

function deriveWorkspaceSlice(key: string, response: { data: unknown }): unknown {
  if (key === "routeCandidates") {
    return (response.data as { route_candidates: unknown }).route_candidates;
  }
  if (key === "tsoTariffs") {
    return (response.data as { tariffs: unknown }).tariffs;
  }
  return response.data;
}

const DEFAULT_MONITORING_SUMMARY = {
  open_count: 0,
  acknowledged_count: 0,
  critical_count: 0,
  warning_count: 0,
  info_count: 0,
  llm_pending_count: 0,
  simulated_count: 0,
};

/** What a successful sign-in answers (tester or local account); display only, never access. */
interface SignedInData {
  principal_id?: string;
  display_name: string;
  role?: string;
  permissions?: string[];
  csrf_token?: string | null;
  mfa_enrolment_required?: boolean;
}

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

  bootstrapIdentity: async () => {
    // Identity first: no workspace, market, monitoring or stream request may be
    // issued before this resolves to an authenticated session.
    const requestGeneration = identityReadCoordinator.capture();
    set((state) => ({
      authState: bootstrapStartState(state.authState),
      authErrorKey: null,
      authNoticeKey: null,
    }));
    endLiveSession();
    const [meOutcome, statusResult] = await Promise.all([
      loadWorkspaceEndpoint(api.me, {
        retries: 0,
        timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
      }),
      loadWorkspaceEndpoint(api.authStatus, {
        retries: 0,
        timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
      }),
    ]);
    if (!identityReadCoordinator.isCurrent(requestGeneration)) return;
    const authStatus = statusResult.ok
      ? authStatusSnapshot(statusResult.value.data)
      : get().authStatus;
    const identity = resolveIdentity(meOutcome);
    if (!meOutcome.ok) {
      invalidateIdentitySession();
      set({
        ...resetIdentityScopedCaches(DEFAULT_MONITORING_SUMMARY),
        authStatus,
        authErrorKey: identityFailureKey(identity.failureReason),
      });
      return;
    }
    const csrf = meOutcome.value.data.csrf_token;
    if (csrf) {
      const { setCsrfToken } = await import("@/api/client");
      if (!identityReadCoordinator.isCurrent(requestGeneration)) return;
      // Browser sessions use the cookie; CSRF token is kept in memory for
      // cookie-authenticated mutations.
      setCsrfToken(csrf);
    }
    set({
      authState: AUTHENTICATED_AUTH_STATE,
      authStatus,
      authErrorKey: null,
      currentUser: meOutcome.value.data,
    });
  },

  login: async (username, password) => {
    if (logoutInProgress) return;
    const requestGeneration = identityReadCoordinator.capture();
    set({ authBusy: true, authErrorKey: null, authNoticeKey: null, passwordChange: null, passwordChangeErrorKey: null });
    const status = get().authStatus;
    try {
      // One form serves local accounts and the tester sign-in (demo/development): local
      // accounts first when offered, falling back to the tester sign-in on 401/invalid_credentials.
      let data: SignedInData | null = null;
      let localFailure: unknown = null;
      if (status.localLoginAvailable) {
        try {
          const local = (await api.localLogin(username, password)).data;
          if (!identityReadCoordinator.isCurrent(requestGeneration) || logoutInProgress) return;
          if (local.password_change_required && local.change_token) {
            set({
              authBusy: false,
              passwordChange: { token: local.change_token, displayName: local.display_name, username },
            });
            return;
          }
          if (local.mfa_required && local.mfa_token) {
            set({ authBusy: false, mfaStep: { token: local.mfa_token, displayName: local.display_name } });
            return;
          }
          data = local;
        } catch (error) {
          if (!shouldTryDevAfterLocalFailure(status, String(error))) throw error;
          localFailure = error;
        }
      }
      if (localFailure !== null || (!status.localLoginAvailable && status.devLoginAvailable) || (!status.localLoginAvailable && !status.devLoginAvailable)) {
        try {
          data = (await api.login(username, password)).data;
        } catch (error) {
          if (!shouldTryLocalAfterDevFailure(status, String(error)) || localFailure !== null) throw error;
          const local = (await api.localLogin(username, password)).data;
          if (!identityReadCoordinator.isCurrent(requestGeneration) || logoutInProgress) return;
          if (local.password_change_required && local.change_token) {
            set({
              authBusy: false,
              passwordChange: { token: local.change_token, displayName: local.display_name, username },
            });
            return;
          }
          if (local.mfa_required && local.mfa_token) {
            set({ authBusy: false, mfaStep: { token: local.mfa_token, displayName: local.display_name } });
            return;
          }
          data = local;
        }
      }
      if (!identityReadCoordinator.isCurrent(requestGeneration) || logoutInProgress) return;
      if (data) await completeSignIn(data);
    } catch (error) {
      if (!identityReadCoordinator.isCurrent(requestGeneration)) return;
      invalidateIdentitySession();
      set({
        ...resetIdentityScopedCaches(DEFAULT_MONITORING_SUMMARY),
        authBusy: false,
        authErrorKey: devLoginErrorKey(String(error)),
      });
    }

    async function completeSignIn(data: SignedInData) {
      if (data.csrf_token) {
        const { setCsrfToken } = await import("@/api/client");
        setCsrfToken?.(data.csrf_token);
      }
      // The backend validated the credential and set the HttpOnly session cookie; this
      // response is never treated as an access decision.
      set({
        authState: AUTHENTICATED_AUTH_STATE,
        authBusy: false,
        authErrorKey: null,
        mfaEnrolmentRequired: Boolean(data.mfa_enrolment_required),
        currentUser: devLoginCurrentUser({
          authenticated: true,
          principal_id: data.principal_id ?? "",
          display_name: data.display_name,
          role: data.role ?? "",
          permissions: data.permissions ?? [],
          csrf_token: data.csrf_token ?? null,
        }),
      });
      // Replace the provisional projection with the authoritative identity read.
      await get().fetchMe();
      // Sign-in answered 200 yet the session did not hold: on a plain-http LAN address the browser
      // dropped the Secure cookie. Say so instead of showing the form again with no reason.
      if (
        get().authState !== AUTHENTICATED_AUTH_STATE &&
        get().authErrorKey === SESSION_EXPIRED_KEY &&
        typeof window !== "undefined" &&
        insecureSessionCookieSuspected({
          loginAccepted: true,
          identityDenied: true,
          protocol: window.location.protocol,
          hostname: window.location.hostname,
        })
      ) {
        set({ authErrorKey: HTTPS_REQUIRED_KEY });
      }
    }
  },

  completePasswordChange: async (newPassword) => {
    const step = get().passwordChange;
    if (!step || logoutInProgress) return;
    const requestGeneration = identityReadCoordinator.capture();
    set({ authBusy: true, passwordChangeErrorKey: null });
    try {
      const response = await api.completePasswordChange(step.token, newPassword);
      if (!identityReadCoordinator.isCurrent(requestGeneration) || logoutInProgress) return;
      if (response.data.mfa_required && response.data.mfa_token) {
        set({
          authBusy: false,
          passwordChange: null,
          mfaStep: { token: response.data.mfa_token, displayName: response.data.display_name },
        });
        return;
      }
      if (response.data.csrf_token) {
        const { setCsrfToken } = await import("@/api/client");
        setCsrfToken?.(response.data.csrf_token);
      }
      set({
        authState: AUTHENTICATED_AUTH_STATE,
        authBusy: false,
        authErrorKey: null,
        passwordChange: null,
        mfaEnrolmentRequired: Boolean(response.data.mfa_enrolment_required),
        currentUser: devLoginCurrentUser({
          authenticated: true,
          principal_id: response.data.principal_id ?? "",
          display_name: response.data.display_name,
          role: response.data.role ?? "",
          permissions: response.data.permissions ?? [],
          csrf_token: response.data.csrf_token ?? null,
        }),
      });
      await get().fetchMe();
    } catch (error) {
      if (!identityReadCoordinator.isCurrent(requestGeneration)) return;
      const key = passwordChangeErrorKey(String(error));
      if (key === "auth.change_step_expired") {
        set({ authBusy: false, passwordChange: null, authErrorKey: key });
        return;
      }
      set({ authBusy: false, passwordChangeErrorKey: key });
    }
  },

  cancelPasswordChange: () => set({ passwordChange: null, passwordChangeErrorKey: null, authBusy: false }),

  completeMfa: async (code, recovery) => {
    const step = get().mfaStep;
    if (!step || logoutInProgress) return;
    const requestGeneration = identityReadCoordinator.capture();
    set({ authBusy: true, mfaErrorKey: null });
    try {
      const response = await api.verifyMfa(
        step.token,
        recovery ? { recovery_code: code.trim() } : { code: code.trim() },
      );
      if (!identityReadCoordinator.isCurrent(requestGeneration) || logoutInProgress) return;
      if (response.data.csrf_token) {
        const { setCsrfToken } = await import("@/api/client");
        setCsrfToken?.(response.data.csrf_token);
      }
      set({
        authState: AUTHENTICATED_AUTH_STATE,
        authBusy: false,
        authErrorKey: null,
        mfaStep: null,
        currentUser: devLoginCurrentUser({
          authenticated: true,
          principal_id: response.data.principal_id ?? "",
          display_name: response.data.display_name,
          role: response.data.role ?? "",
          permissions: response.data.permissions ?? [],
          csrf_token: response.data.csrf_token ?? null,
        }),
      });
      await get().fetchMe();
    } catch (error) {
      if (!identityReadCoordinator.isCurrent(requestGeneration)) return;
      const key = mfaErrorKey(String(error));
      if (key === "auth.mfa_step_expired") {
        set({ authBusy: false, mfaStep: null, authErrorKey: key });
        return;
      }
      set({ authBusy: false, mfaErrorKey: key });
    }
  },

  cancelMfa: () => set({ mfaStep: null, mfaErrorKey: null, authBusy: false }),

  finishMfaEnrolment: async () => {
    set({ mfaEnrolmentRequired: false });
    await get().fetchMe();
  },

  fetchWorkspace: async () => {
    if (logoutInProgress) return;
    if (!isIdentityGateOpen(get().authState)) return;
    const load = startWorkspaceLoad();
    set({ loading: true, workspaceLoading: true, error: null });
    const releaseOutcome = await loadWorkspaceEndpoint(api.runtimeRelease, {
      signal: load.signal,
      timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
    });
    if (!workspaceLoadCoordinator.isCurrent(load.generation, load.signal)) {
      workspaceLoadCoordinator.finish(load.generation);
      return;
    }
    if (releaseOutcome.ok) {
      const releaseCompatibility = compatibilityForServer(
        CLIENT_RELEASE_METADATA,
        releaseOutcome.value.data as RuntimeReleaseDTO,
      );
      const release = releaseOutcome.value.data as RuntimeReleaseDTO;
      setDeploymentMapDefault(release?.deployment?.map_default_provider);
      set({ runtimeRelease: release, releaseCompatibility });
    } else {
      set({
        runtimeRelease: null,
        releaseCompatibility: compatibilityForServer(CLIENT_RELEASE_METADATA, null),
      });
    }
    // The pass's query and claims are taken here, in the tick that builds its requests: every retry
    // attempt asks this same question, and every answer is held to this claim rather than to
    // whatever the store holds when it returns.
    const neededLoaders = workspaceLoaders(projectionRequestContext(get().tradingContext))
      .filter(([key]) => workspaceReadNeeded(key, get().currentUser) && !marketLaneReadsItself(key));
    // The visible page's reads start first (the batch runs a few at a time).
    const order = workspaceReadOrder(
      neededLoaders.map(([key]) => key),
      typeof window === "undefined" ? "" : window.location.search,
    );
    const batchLoaders = order.map((key) => neededLoaders.find(([candidate]) => candidate === key)!);
    const claims = claimProjectionLanes(batchLoaders);
    const libraryClaim = claimContractLibraryFor(batchLoaders);
    const outcomes = await loadWorkspaceEndpoints(batchLoaders, {
      signal: load.signal,
      timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
      onSettled: ({ key, outcome }) => {
        if (
          key === "upstreamContracts" &&
          outcome.ok &&
          workspaceLoadCoordinator.isCurrent(load.generation, load.signal) &&
          contractLibraryClaimHolds(libraryClaim)
        ) {
          set({
            upstreamContracts: deriveWorkspaceSlice("upstreamContracts", outcome.value) as UpstreamContractDTO[],
          });
        }
      },
    });
    if (!workspaceLoadCoordinator.isCurrent(load.generation, load.signal)) {
      workspaceLoadCoordinator.finish(load.generation);
      return;
    }
    const identityReset = identityDeniedWorkspaceReset(outcomes, DEFAULT_MONITORING_SUMMARY);
    if (identityReset) {
      invalidateIdentitySession();
      set({ ...identityReset, authErrorKey: SESSION_EXPIRED_KEY });
      return;
    }
    const workspaceCommit = commitWorkspaceLoad(outcomes);
    const { endpointErrors } = workspaceCommit;
    const batchMeta: Record<string, ApiMeta> = {};
    const slices: Record<string, unknown> = {};
    const previous = get();
    for (const { key, outcome } of outcomes) {
      if (outcome.ok) {
        batchMeta[key] = outcome.value.meta;
        slices[key] = deriveWorkspaceSlice(key, outcome.value);
      } else if (outcome.error.code !== "aborted") {
        // A read that did not answer keeps the last good answer on screen (its own as-of says how
        // old it is) and is listed as a problem; it never blanks a panel that had data.
        const field = WORKSPACE_STATE_KEYS[key];
        const kept = field ? previous[field] : undefined;
        if (kept !== undefined && kept !== null && !(Array.isArray(kept) && kept.length === 0)) slices[key] = kept;
      }
    }
    // The portfolio lane is this batch's projection: when a newer request owns it (the context
    // change's own re-read), the batch writes neither its payload nor its record, and the state
    // keeps the reading it has - the re-read replaces it with the current context's payload.
    const portfolioIsCurrent = projectionClaimHolds(claims.portfolioSnapshot);
    // The contract library is a claimed read too: a batch dispatched before a committed save
    // (or superseded by a newer library read) writes neither its rows nor its record, and a
    // failed read keeps the last good rows with the failure recorded rather than an empty library.
    const libraryIsCurrent = contractLibraryClaimHolds(libraryClaim);
    // Requested projections own their rows, even if the legacy batch started later.
    const marketLaneIsCurrent = !projectionLanes.marketContext.requested;
    const reviewLaneIsCurrent = !projectionLanes.reviewContext.requested;
    const sourceRefs = Object.values(batchMeta).flatMap((item) => item.source_references ?? []);
    const hasRuntime = sourceRefs.some((source) => source === "runtime-postgresql");
    const hasDbMissing = sourceRefs.some((source) => source === "runtime-db-not-configured");
    const runtimeDb = slices.runtimeDb as RuntimeDbStatusDTO | undefined;
    // The portfolio projection fills three state fields from one payload, so the
    // batch maps it through the same applier the retry path uses.
    const portfolioLane = portfolioIsCurrent
      ? applyPortfolioSnapshot(
          get(),
          (slices.portfolioSnapshot ?? null) as PortfolioSnapshotProjectionDTO | null,
        )
      : retainedPortfolioLane(get());
    const allFailed = Object.keys(endpointErrors).length === batchLoaders.length;
    // A status read that did not answer (failed, timed out or superseded) leaves the status
    // unknown: holding no evidence about the store is not evidence that it is unreachable.
    const runtimeStatus = runtimeStoreStatus(runtimeDb);
    const resolvedStatus =
      runtimeStatus === "unknown"
        ? "unknown"
        : runtimeStatus === "unavailable"
          ? "unavailable"
          : hasRuntime && hasDbMissing
            ? "partial"
            : hasRuntime
              ? "runtime"
              : "partial";

    set({
      nodes: (slices.referenceNodes ?? []) as NodeDTO[],
      edges: (slices.referenceEdges ?? []) as EdgeDTO[],
      // The source list when this pass read it; the market lane's own answer otherwise.
      ...(batchLoaders.some(([key]) => key === "sources")
        ? { sources: (slices.sources ?? []) as SourceSystemDTO[] }
        : {}),
      ...(marketLaneIsCurrent
        ? {
            normalizedMarkets: (slices.normalizedMarkets ?? []) as NormalizedMarketObsDTO[],
            marketSpreads: (slices.marketSpreads ?? []) as MarketSpreadDTO[],
            marketQuotes: (slices.marketQuotes ?? []) as MarketQuoteDTO[],
            intradayOpportunities: (slices.intradayOpportunities ?? []) as IntradayOpportunityDTO[],
            monitoringAlerts: (slices.monitoringAlerts ?? []) as MonitoringAlertDTO[],
            fxRates: (slices.fxRates ?? []) as FxRateDTO[],
            marketLastUpdatedAtUtc: latestMarketObservedAt(
              (slices.normalizedMarkets ?? []) as NormalizedMarketObsDTO[],
              (slices.marketQuotes ?? []) as MarketQuoteDTO[],
              (slices.fxRates ?? []) as FxRateDTO[],
            ),
          }
        : {}),
      screenOrders: portfolioLane.screenOrders,
      pnlSnapshots: portfolioLane.pnlSnapshots,
      portfolioSummary: portfolioLane.portfolioSummary,
      portfolioSnapshot: portfolioLane.portfolioSnapshot,
      flows: (slices.flows ?? []) as FlowObsDTO[],
      capacity: (slices.capacity ?? []) as CapacityObsDTO[],
      storage: (slices.storage ?? []) as StorageObsDTO[],
      lng: (slices.lng ?? []) as LngObsDTO[],
      tsoAccess: (slices.tsoAccess ?? []) as TsoAccessPointDTO[],
      routes: (slices.routes ?? []) as RouteEligibilityDTO[],
      routeCandidates: (slices.routeCandidates ?? []) as RouteCandidateDTO[],
      tsoTariffs: (slices.tsoTariffs ?? []) as TsoTariffDTO[],
      ...(libraryIsCurrent && slices.upstreamContracts !== undefined
        ? { upstreamContracts: (slices.upstreamContracts ?? []) as UpstreamContractDTO[] }
        : {}),
      resourcePoolOptions: portfolioLane.resourcePoolOptions,
      glossaryTerms: (slices.glossaryTerms ?? []) as GlossaryTermDTO[],
      runtimeDb: (slices.runtimeDb ?? null) as RuntimeDbStatusDTO | null,
      runtimeDependencies: (slices.runtimeDependencies ?? null) as RuntimeDependenciesDTO | null,
      runtimeRelease: get().runtimeRelease,
      releaseCompatibility: get().releaseCompatibility,
      credentialProviders: (slices.credentialProviders ?? []) as CredentialProviderDTO[],
      monitoringSummary: (slices.monitoringSummary ?? DEFAULT_MONITORING_SUMMARY) as MonitoringSummaryDTO,
      ...(reviewLaneIsCurrent
        ? { reviewDecisions: (slices.reviewDecisions ?? []) as ReviewDecisionDTO[] }
        : {}),
      pipelineHealth: (slices.pipelineHealth ?? null) as PipelineHealthDTO | null,
      // currentUser is owned by the identity reads (bootstrapIdentity/fetchMe);
      // a workspace batch must never rewrite identity.
      ...endpointRecordsAfterPass(get(), outcomes, new Set([
        ...outcomes.filter(({ key }) => projectionOwnsLegacyKey(key)).map(({ key }) => key),
        ...(portfolioIsCurrent ? [] : ["portfolioSnapshot"]),
        ...(marketLaneIsCurrent ? [] : ["fxRates"]),
        ...(libraryIsCurrent ? [] : ["upstreamContracts"]),
      ])),
      meta: batchMeta.referenceNodes ?? null,
      dataStatus: resolvedStatus,
      loading: workspaceCommit.loading,
      workspaceLoading: workspaceCommit.loading,
      workspaceLoadsCommitted: get().workspaceLoadsCommitted + 1,
      error: allFailed ? workspaceCommit.error : null,
    });
    void get().fetchMe();
    get().subscribeDecisionStreams();
    workspaceLoadCoordinator.finish(load.generation);
  },

  retryFailedWorkspaceEndpoints: async () => {
    if (logoutInProgress) return;
    if (!isIdentityGateOpen(get().authState)) return;
    // One bounded attempt at a time. The control is also disabled while an
    // attempt runs, but the refusal is authoritative here so a second caller
    // can never stack another pass with its own timeout budget.
    if (get().endpointRetryBusy) return;
    const failedKeys = Object.keys(get().endpointErrors);
    if (failedKeys.length === 0) return;
    // The pass's query is bound here, once: a retried endpoint is re-read with the question this
    // pass started with, and every answer is held to the claim taken in the same tick.
    const query = projectionRequestContext(get().tradingContext);
    const loaderByKey = new Map([...workspaceLoaders(query), ...retryOnlyLoaders(query)]);
    const retryableLoaders = knownWorkspaceLoaders(failedKeys, loaderByKey)
      .filter(([key]) => workspaceReadNeeded(key, get().currentUser));
    if (retryableLoaders.length === 0) return;

    const load = startWorkspaceLoad();
    set((state) => ({
      loading: true,
      workspaceLoading: true,
      error: null,
      endpointRetryBusy: true,
      endpointRetryAttempts: state.endpointRetryAttempts + 1,
      endpointRetryLastAttemptAtUtc: new Date().toISOString(),
    }));
    try {
      const claims = claimProjectionLanes(retryableLoaders);
      const libraryClaim = claimContractLibraryFor(retryableLoaders);
      const outcomes = await loadWorkspaceEndpoints(retryableLoaders, {
        signal: load.signal,
        timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
      });
      if (!workspaceLoadCoordinator.isCurrent(load.generation, load.signal)) return;
      const identityReset = identityDeniedWorkspaceReset(outcomes, DEFAULT_MONITORING_SUMMARY);
      if (identityReset) {
        invalidateIdentitySession();
        set({ ...identityReset, authErrorKey: SESSION_EXPIRED_KEY });
        return;
      }
      // A projection lane a newer request owns is neither written nor recorded by this pass: the
      // context change's own re-read is the answer for the context the caller is standing in.
      const written = outcomes.filter(({ key }) =>
        key === "upstreamContracts"
          ? contractLibraryClaimHolds(libraryClaim)
          : !projectionOwnsLegacyKey(key) &&
            projectionClaimHolds(claims[key as ProjectionLaneKey]),
      );
      set((state) => {
        const patch: Partial<ApiState> = {};
        for (const { key, outcome } of written) {
          if (!outcome.ok) continue;
          // A projection lane carries several ApiState fields, so a retried read
          // re-derives every field it feeds rather than only the payload.
          const applyProjection = PROJECTION_LANE_APPLIERS[key];
          if (applyProjection) {
            Object.assign(patch, applyProjection(state, outcome.value.data));
            continue;
          }
          const stateKey = WORKSPACE_STATE_KEYS[key];
          if (stateKey) {
            (patch as Record<string, unknown>)[stateKey] = deriveWorkspaceSlice(key, outcome.value);
          }
        }
        const records = endpointRecordsAfterPass(state, written);
        return {
          ...patch,
          ...records,
          error: Object.keys(records.endpointErrors).length === 0 ? null : state.error,
          loading: false,
        };
      });
    } finally {
      const current = workspaceLoadCoordinator.isCurrent(load.generation, load.signal);
      workspaceLoadCoordinator.finish(load.generation);
      // The attempt owns the busy flag: it clears even when a newer workspace
      // load superseded this pass, so the retry control cannot stay disabled.
      set(
        current
          ? { loading: false, workspaceLoading: false, endpointRetryBusy: false }
          : { endpointRetryBusy: false },
      );
    }
  },

  applyLiveQuotePatch: (batch) => {
    // While a snapshot is on its way the deltas are journaled too, and replayed over it.
    quoteJoin.record(batch.values());
    const joining = quoteJoin.inFlight();
    let result = { patchedCount: 0, unseenCount: 0 };
    set((state) => {
      const patched = patchMarketQuotesInPlace(state.marketQuotes, batch);
      // A series the board does not hold is the in-flight snapshot's to answer; one an earlier
      // snapshot already showed absent (outside this board's scope) asks for nothing again.
      result = {
        patchedCount: patched.patchedCount,
        unseenCount: joining ? 0 : quoteJoin.noteUnseen(patched.unseenKeys),
      };
      if (patched.patchedCount === 0) return state;
      const nextObserved =
        patched.latestObservedAtUtc &&
        (!state.marketLastUpdatedAtUtc || patched.latestObservedAtUtc > state.marketLastUpdatedAtUtc)
          ? patched.latestObservedAtUtc
          : state.marketLastUpdatedAtUtc;
      return {
        marketQuotes: patched.quotes,
        marketLastUpdatedAtUtc: nextObserved,
      };
    });
    return result;
  },

  refreshMarketData: async () => {
    if (logoutInProgress) return;
    if (!needsCommercialWorkspaceReads(get().currentUser)) return;
    if (!isIdentityGateOpen(get().authState)) return;
    // One market read at a time: a timer tick, a notice or a gap while one is in flight is
    // answered by it (or by the one resync queued behind it), never by a second request.
    const refresh = readRefreshCoordinator.market.tryStart();
    if (!refresh) return;
    const refreshGeneration = readRefreshCoordinator.currentGeneration();
    marketReadSequence += 1;
    const readSequence = marketReadSequence;
    set({ marketReadStartedAtMs: Date.now() });
    // The lane claims its request here, with the query it carries: the answer is written only while
    // this is still the newest market request, for this context generation and this identity.
    const claim = claimProjectionLane("marketContext");
    const query = projectionRequestContext(get().tradingContext);
    const answerIsCurrent = () =>
      projectionClaimIsCurrent(claim) && readRefreshCoordinator.isCurrent(refreshGeneration);
    // The read is kept open well past the workspace bound: an answer that comes late is still
    // the newest one and is shown (the board says the read is slow meanwhile), where abandoning
    // it at 10 s and asking again left the server computing reads nobody would apply.
    const options = {
      signal: refresh.signal,
      retries: 0,
      timeoutMs: MARKET_READ_TIMEOUT_MS,
    };
    // The request is issued from here: deltas received until its answer is written are replayed
    // over it (app/data/quoteSequence.ts), so neither order of arrival can put a row back.
    const joinMark = quoteJoin.begin();
    try {
      // Architecture V2 Wave 5: the market lane reads ONE coherent projection
      // (one as-of, one time basis, per-slice freshness) instead of joining five
      // low-level endpoints and reconciling their timestamps client-side. Source
      // posture stays independent inside the same lane.
      const readSources = marketSourcesWanted(Date.now());
      if (readSources) marketSourcesDue = false;
      const sourcesPromise = readSources ? loadWorkspaceEndpoint(api.sources, options) : null;
      const readFx = Date.now() - fxRatesReadAtMs >= FX_REFRESH_MS;
      const [contextResult, fxRead] = await Promise.all([
        loadWorkspaceEndpoint((loaderOptions) => api.marketContext(query, loaderOptions), options),
        readFx ? loadWorkspaceEndpoint(api.fxRates, options) : Promise.resolve(null),
      ]);
      if (fxRead?.ok) fxRatesReadAtMs = Date.now();
      // Not re-read this time: the rates held stand (and no failure is recorded for a read not made).
      const fxResult = fxRead ?? { ok: true as const, value: { data: get().fxRates, meta: get().meta } };
      if (answerIsCurrent()) {
        set((state) => {
          // The projection is the market surface's coherent source. Its slices are
          // mapped into the same state fields the surfaces already read, so no
          // downstream model changes - but every value now comes from one payload
          // with one as-of. A projection the backend could not serve leaves the
          // previous values in place instead of inventing an empty market.
          const projection = contextResult.ok ? contextResult.value.data : null;
          const fxRates = fxResult.ok ? fxResult.value.data : state.fxRates;
          const failedMarketEndpoints = [
            ...(contextResult.ok ? [] : ["marketContext"]),
            ...(fxResult.ok ? [] : ["fxRates"]),
          ];

          const applied = applyMarketContext(state, projection, fxRates);
          // Only a snapshot that answered is joined: an unusable one kept the rows held (the
          // deltas were applied to them live) and proves no series absent from the board.
          const joined = contextIsUsable(projection)
            ? quoteJoin.replay(applied.marketQuotes, joinMark)
            : { quotes: applied.marketQuotes, patchedCount: 0, latestObservedAtUtc: null };
          return {
            ...applied,
            ...(joined.patchedCount > 0
              ? {
                  marketQuotes: joined.quotes,
                  marketLastUpdatedAtUtc:
                    joined.latestObservedAtUtc &&
                    (!applied.marketLastUpdatedAtUtc ||
                      joined.latestObservedAtUtc > applied.marketLastUpdatedAtUtc)
                      ? joined.latestObservedAtUtc
                      : applied.marketLastUpdatedAtUtc,
                }
              : {}),
            fxRates,
            ...endpointRecordsAfterPass(state, [
              { key: "marketContext", outcome: contextResult },
              ...(fxRead ? [{ key: "fxRates" as const, outcome: fxRead }] : []),
            ]),
            meta: contextResult.ok ? contextResult.value.meta : state.meta,
            error: failedMarketEndpoints.length > 0
              ? `${MARKET_REFRESH_ERROR_PREFIX} ${failedMarketEndpoints.join(", ")}`
              : state.error?.startsWith(MARKET_REFRESH_ERROR_PREFIX)
                ? null
                : state.error,
          };
        });
      }
      const sources = sourcesPromise ? await sourcesPromise : null;
      if (sources) {
        if (sources.ok) marketSourcesReadAtMs = Date.now();
        else marketSourcesDue = true;
      }
      if (sources && answerIsCurrent()) {
        set((state) => ({
          ...endpointRecordsAfterPass(state, [{ key: "sources", outcome: sources }]),
          ...(sources.ok ? { sources: sources.value.data } : {}),
        }));
      }
    } finally {
      refresh.release();
      if (readSequence === marketReadSequence) set({ marketReadStartedAtMs: null });
      // After the lane is free: a gap that arrived meanwhile is answered by ONE more read.
      quoteJoin.end(joinMark);
    }
  },

  retryMarketData: async () => {
    // The abandoned read's answer is no longer the lane's (its claim is superseded) and its
    // request is aborted, so exactly one read is in flight after this.
    readRefreshCoordinator.market.cancel();
    await get().refreshMarketData();
  },

  /**
   * Publish the context the caller is standing in. `useTraderContext` owns it and calls this on
   * every change, including the reset to the default while the identity gate is closed.
   *
   * A changed context turns every projection this session holds into an answer about another
   * context: the lanes' readings are cleared (nothing is re-labelled), the reads still in flight
   * are aborted - which releases their lanes for the re-read - and the lanes this session has asked
   * for are re-read, whether or not their first answer arrived.
   */
  publishTradingContext: (context) => {
    if (traderContextKey(context) === traderContextKey(get().tradingContext)) return;
    tradingContextGeneration += 1;
    const lanes = requestedProjectionLanes();
    set((state) => ({ tradingContext: context, ...clearedProjectionLanes(state, lanes) }));
    readRefreshCoordinator.market.cancel();
    readRefreshCoordinator.review.cancel();
    void get().refetchTradingContextProjections();
  },

  /**
   * Re-read the projection lanes the current trading context invalidated.
   *
   * Only the lanes this session has asked for are re-read, so a context change refreshes what a
   * surface is showing instead of starting reads the product was not making anyway; a lane whose
   * read is still in flight, or whose read failed, is among them. One pass runs at a time and a
   * change that arrives during one queues another, so a rapid switch cannot leave the last context
   * unanswered. The workspace batch is deliberately not re-run: a context change must not re-read
   * twenty-odd endpoints that no context enters.
   */
  refetchTradingContextProjections: async () => {
    if (!projectionRefetchIsAllowed()) {
      projectionRefetchQueued = false;
      return;
    }
    if (projectionRefetchActive) {
      projectionRefetchQueued = true;
      return;
    }
    projectionRefetchActive = true;
    try {
      do {
        projectionRefetchQueued = false;
        // Re-checked for every pass: an identity that ended while a pass was running (or queued)
        // drops its work instead of issuing another protected read.
        if (!projectionRefetchIsAllowed()) return;
        const query = projectionRequestContext(get().tradingContext);
        await Promise.all(
          requestedProjectionLanes().map((lane) => reReadProjectionLane(lane, query)),
        );
      } while (projectionRefetchQueued && projectionRefetchIsAllowed());
    } finally {
      projectionRefetchActive = false;
    }
  },

  subscribeDecisionStreams: () => {
    // Streams carry protected market and monitoring payloads, so they open only
    // for an authenticated session and are closed by every identity change.
    if (!isIdentityGateOpen(get().authState)) return;
    if (!needsCommercialWorkspaceReads(get().currentUser)) {
      endLiveSession();
      return;
    }
    // Called after every workspace load: an open connection is kept (an identity change has
    // closed it already, invalidateIdentitySession), never re-opened.
    // ONE connection per browser tab (app/data/liveStream.ts): the market, the alerts, the
    // map's changes, the opportunity engine's events and the caller's jobs all ride on it, and
    // pages attach to it. The server caps live streams per person, so a tab never opens a
    // second one; its state ("live" or not) is `streamingActive`.
    setLiveEnabled(true);
  },

  fetchMe: async () => {
    if (logoutInProgress) return;
    const requestGeneration = identityReadCoordinator.capture();
    try {
      const outcome = await loadWorkspaceEndpoint(api.me, {
        retries: 0,
        timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
      });
      if (!identityReadCoordinator.isCurrent(requestGeneration)) return;
      if (!outcome.ok) {
        const identity = resolveIdentity(outcome);
        invalidateIdentitySession();
        set({
          ...resetIdentityScopedCaches(DEFAULT_MONITORING_SUMMARY),
          authErrorKey: identityFailureKey(identity.failureReason),
        });
        return;
      }
      const response = outcome.value;
      const csrf = response.data.csrf_token;
      if (csrf) {
        const { setCsrfToken } = await import("@/api/client");
        if (!identityReadCoordinator.isCurrent(requestGeneration)) return;
        // Browser sessions use the cookie; CSRF token is kept in memory for
        // cookie-authenticated mutations.
        setCsrfToken(csrf);
      }
      set({ authState: AUTHENTICATED_AUTH_STATE, authErrorKey: null, currentUser: response.data });
    } catch (error) {
      if (!identityReadCoordinator.isCurrent(requestGeneration)) return;
      if (isIdentityDenied(error)) {
        invalidateIdentitySession();
        set({
          ...resetIdentityScopedCaches(DEFAULT_MONITORING_SUMMARY),
          authErrorKey: SESSION_EXPIRED_KEY,
        });
      }
    }
  },

  signIn: async () => {
    if (logoutInProgress) return;
    const signInGeneration = identityReadCoordinator.capture();
    const signInIsCurrent = () =>
      !logoutInProgress && identityReadCoordinator.isCurrent(signInGeneration);
    set({ authBusy: true, authErrorKey: null, authNoticeKey: null });
    const client = await import("@/api/client");
    if (!signInIsCurrent()) return;
    // Browser SSO leaves the client; the callback re-enters through /me.
    window.location.assign(`${client.configuredApiBaseUrl()}/auth/oidc/login`);
  },

  signOut: async () => {
    logoutInProgress = true;
    // Fail closed first: the terminal unmounts and every identity-scoped slice
    // is cleared before the (best-effort) server-side revocation runs.
    invalidateIdentitySession();
    set({
      ...resetIdentityScopedCaches(DEFAULT_MONITORING_SUMMARY),
      authNoticeKey: "auth.notice_signed_out",
      authErrorKey: null,
    });
    try {
      // The logout route needs a valid credential, so client-stored auth is
      // cleared only after the revocation attempt.
      await withAbortTimeout(
        (signal) => api.logout({ signal }),
        DEFAULT_LOGOUT_TIMEOUT_MS,
      );
    } catch {
      // Server-side session may already be gone; local state is still cleared.
    } finally {
      try {
        const { clearStoredAuth } = await import("@/api/client");
        clearStoredAuth();
        set({ authState: UNAUTHENTICATED_AUTH_STATE, authBusy: false });
      } finally {
        logoutInProgress = false;
      }
    }
  },

  refreshMonitoring: async () => {
    if (logoutInProgress) return;
    if (!needsCommercialWorkspaceReads(get().currentUser)) return;
    if (!isIdentityGateOpen(get().authState)) return;
    const refresh = readRefreshCoordinator.monitoring.tryStart();
    if (!refresh) return;
    const refreshGeneration = readRefreshCoordinator.currentGeneration();
    try {
      const [alerts, summary, health] = await Promise.all([
        loadWorkspaceEndpoint(api.monitoringAlerts, {
          signal: refresh.signal,
          retries: 0,
          timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
        }),
        loadWorkspaceEndpoint(api.monitoringSummary, {
          signal: refresh.signal,
          retries: 0,
          timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
        }),
        loadWorkspaceEndpoint(api.pipelineHealth, {
          signal: refresh.signal,
          retries: 0,
          timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
        }),
      ]);
      if (!readRefreshCoordinator.isCurrent(refreshGeneration)) return;
      if (!alerts.ok || !summary.ok || !health.ok) {
        const failures: Array<{ key: string; message: string; code: WorkspaceEndpointFailureCode }> = [];
        if (!alerts.ok) failures.push({ key: "monitoringAlerts", ...alerts.error });
        if (!summary.ok) failures.push({ key: "monitoringSummary", ...summary.error });
        if (!health.ok) failures.push({ key: "pipelineHealth", ...health.error });
        set((state) => {
          const endpointErrors = { ...state.endpointErrors };
          const endpointErrorCodes = { ...state.endpointErrorCodes };
          failures.forEach(({ key, message, code }) => {
            endpointErrors[key] = message;
            endpointErrorCodes[key] = code;
          });
          return {
            endpointErrors,
            endpointErrorCodes,
            error: `Monitoring refresh failed: ${failures.map(({ key }) => key).join(", ")}`,
          };
        });
        return;
      }
      set((state) => {
        const endpointErrors = { ...state.endpointErrors };
        const endpointErrorCodes = { ...state.endpointErrorCodes };
        ["monitoringAlerts", "monitoringSummary", "pipelineHealth"].forEach((key) => {
          delete endpointErrors[key];
          delete endpointErrorCodes[key];
        });
        return {
          monitoringAlerts: alerts.value.data,
          monitoringSummary: summary.value.data,
          pipelineHealth: health.value.data,
          endpointErrors,
          endpointErrorCodes,
          endpointMeta: {
            ...state.endpointMeta,
            monitoringAlerts: alerts.value.meta,
            monitoringSummary: summary.value.meta,
            pipelineHealth: health.value.meta,
          },
        };
      });
    } finally {
      refresh.release();
    }
  },

  fetchReviewContext: async () => {
    if (logoutInProgress) return;
    if (!needsCommercialWorkspaceReads(get().currentUser)) return;
    if (!isIdentityGateOpen(get().authState)) return;
    // The review lane coalesces repeat opens: a second request while one is in flight is
    // the same question, and the answer would be the same payload.
    const refresh = readRefreshCoordinator.review.tryStart();
    if (!refresh) return;
    const refreshGeneration = readRefreshCoordinator.currentGeneration();
    const claim = claimProjectionLane("reviewContext");
    const query = projectionRequestContext(get().tradingContext);
    try {
      const result = await loadWorkspaceEndpoint(
        (loaderOptions) => api.reviewContext(query, loaderOptions),
        {
          signal: refresh.signal,
          retries: 0,
          timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
        },
      );
      if (
        !projectionClaimIsCurrent(claim) ||
        !readRefreshCoordinator.isCurrent(refreshGeneration)
      ) {
        return;
      }
      set((state) => {
        const projection = result.ok ? result.value.data : null;
        const usable = reviewIsUsable(projection);
        return {
          reviewContext: projection,
          // A payload the backend could not serve leaves the review surface with the
          // decisions it already had instead of an empty review.
          reviewDecisions: usable ? reviewDecisions(projection) : state.reviewDecisions,
          ...endpointRecordsAfterPass(state, [{ key: "reviewContext", outcome: result }]),
        };
      });
    } finally {
      refresh.release();
    }
  },

  /**
   * Read the deployment's declared nomination windows for one gas day (the day board's clock).
   *
   * On demand rather than part of the workspace batch: the board is the only surface that asks,
   * and it asks when the Decision workspace mounts. The lane coalesces the repeat asks a task
   * switch produces, exactly as the review lane does.
   *
   * The envelope is stored, not summarised: the rows alone cannot distinguish an unconfigured
   * runtime database from a deployment that declares no window master, and the board renders those
   * two sentences differently. A read that failed establishes nothing - it leaves whatever the last
   * successful read left and records the failure where every other endpoint failure is recorded.
   */
  fetchNominationWindows: async (gasDay) => {
    if (logoutInProgress) return;
    if (!needsCommercialWorkspaceReads(get().currentUser)) return;
    if (!isIdentityGateOpen(get().authState)) return;
    const refresh = readRefreshCoordinator.nominationWindows.tryStart();
    if (!refresh) return;
    const refreshGeneration = readRefreshCoordinator.currentGeneration();
    try {
      const result = await loadWorkspaceEndpoint(
        (loaderOptions) => api.nominationWindows(gasDay, loaderOptions),
        {
          signal: refresh.signal,
          retries: 0,
          timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
        },
      );
      if (!readRefreshCoordinator.isCurrent(refreshGeneration)) return;
      set((state) => {
        const endpointErrors = { ...state.endpointErrors };
        const endpointErrorCodes = { ...state.endpointErrorCodes };
        if (!result.ok) {
          endpointErrors.nominationWindows = result.error.message;
          endpointErrorCodes.nominationWindows = result.error.code;
          return { endpointErrors, endpointErrorCodes };
        }
        delete endpointErrors.nominationWindows;
        delete endpointErrorCodes.nominationWindows;
        return {
          nominationWindows: result.value.data.windows,
          nominationWindowsRead: result.value.data,
          nominationWindowsMeta: result.value.meta,
          endpointErrors,
          endpointErrorCodes,
        };
      });
    } finally {
      refresh.release();
    }
  },

  /**
   * Read the deployment's recent Analysis Snapshots for the reproducibility picker.
   *
   * This is a task-scoped read rather than part of the startup batch: the reference list is
   * only needed by a surface that can cite one. A failed read leaves the picker empty and says
   * so; the source the backend cited is kept so an empty list caused by a deployment without a
   * runtime database is not mistaken for "nothing was ever recorded".
   */
  fetchAnalysisSnapshots: async () => {
    if (logoutInProgress) return;
    if (!isIdentityGateOpen(get().authState)) return;
    const requestGeneration = identityReadCoordinator.capture();
    try {
      const result = await api.analysisSnapshots({ limit: SNAPSHOT_PICKER_LIMIT });
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set({
        analysisSnapshots: result.data,
        analysisSnapshotSource: result.meta.source_references?.[0] ?? null,
      });
    } catch (e) {
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set({ analysisSnapshots: [], analysisSnapshotSource: null, error: String(e) });
    }
  },

  publishJobsRead: (jobs) => {
    // Publishing a read is not authority: this only lets the Inspector show a job the timeline
    // already fetched, and clearing it (an empty list) removes detail rather than inventing it.
    set({ jobs });
  },

  requestSourceRun: async (sourceId, reason) => {
    if (logoutInProgress) return;
    if (!isIdentityGateOpen(get().authState)) return;
    const requestGeneration = identityReadCoordinator.capture();
    set({ sourceRunOutcome: null, error: null });
    try {
      const response = await api.requestSourceRun(sourceId, reason);
      if (!followUpReadIsCurrent(requestGeneration)) return;
      // The queued run is shown from the response: the worker's progress is a separate read.
      set({ sourceRunOutcome: sourceRunOutcome(response.data), loading: false });
    } catch (e) {
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set({ sourceRunOutcome: null, error: String(e) });
    }
  },

  setReviewSnapshotId: (snapshotId) => {    // The selection is a choice among references the deployment recorded; clearing it means
    // the next run cites nothing and its payload stays exactly as it was.
    set({ reviewSnapshotId: snapshotId });
  },

  recordAnalysisSnapshot: async (context, runtimeDbReady) => {
    if (logoutInProgress) return null;
    if (!isIdentityGateOpen(get().authState)) return null;
    const readiness = analysisSnapshotReadiness({ context: snapshotContextFrom(context), runtimeDbReady, recording: false });
    // The rule decides, and the surface shows the same blockers: refusing here is the same
    // answer the button's disabled state already gave.
    if (!readiness.canRecord) return readiness.firstBlockerKey;
    const requestGeneration = identityReadCoordinator.capture();
    set({ snapshotMessage: null });
    try {
      const response = await api.createAnalysisSnapshot(
        analysisSnapshotRequest(snapshotContextFrom(context), new Date().toISOString()),
      );
      if (!followUpReadIsCurrent(requestGeneration)) return null;
      // Read the list back from the backend rather than appending the response: the record the
      // deployment holds is the evidence, and the response is only what it said it wrote.
      const recorded = response.data.snapshot_id;
      set({ reviewSnapshotId: recorded, snapshotMessage: "recorded" });
      await get().fetchAnalysisSnapshots();
      return "recorded";
    } catch (e) {
      if (!followUpReadIsCurrent(requestGeneration)) return null;
      // A refusal is reported as itself: an unknown context key, an unavailable store or a
      // failed write must not read as a recorded snapshot.
      set({ snapshotMessage: null, error: String(e) });
      return "failed";
    }
  },

  saveProviderCredential: async (providerId, apiKey, label) => {
    if (logoutInProgress) return;
    const requestGeneration = identityReadCoordinator.capture();
    set({ credentialMessage: null });
    try {
      await api.saveCredential(providerId, { api_key: apiKey, label });
      if (!followUpReadIsCurrent(requestGeneration)) return;
      const credentialProviders = await api.credentialProviders();
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set({
        credentialProviders: credentialProviders.data,
        credentialMessage: `${providerId} credential saved.`,
      });
    } catch (e) {
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set({ credentialMessage: String(e) });
    }
  },

  testProviderConnection: async (providerId) => {
    if (logoutInProgress) return;
    const requestGeneration = identityReadCoordinator.capture();
    set({ credentialMessage: null, credentialConnection: null });
    try {
      const result = await api.testCredentialConnection(providerId);
      if (!followUpReadIsCurrent(requestGeneration)) return;
      const credentialProviders = await api.credentialProviders();
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set({
        credentialProviders: credentialProviders.data,
        credentialMessage: connectionTestMessage(providerId, result.data),
        credentialConnection: result.data.connection
          ? {
              providerId,
              ok: result.data.connection.ok,
              errorCode: result.data.connection.error_code,
              products: result.data.connection.products.map((product) => ({
                product: product.product,
                ok: product.ok,
                record_count: product.record_count,
                bounded_partial: product.bounded_partial,
              })),
            }
          : null,
      });
    } catch (e) {
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set({ credentialMessage: String(e) });
      throw e;
    }
  },

  acknowledgeMonitoringAlert: async (alertId) => {
    set({ monitoringBusyAlertId: alertId });
    try {
      await api.acknowledgeMonitoringAlert(alertId);
      const [alerts, summary] = await Promise.all([
        api.monitoringAlerts(),
        api.monitoringSummary(),
      ]);
      set({
        monitoringAlerts: alerts.data,
        monitoringSummary: summary.data,
        monitoringBusyAlertId: null,
      });
    } catch (e) {
      set({ error: String(e), monitoringBusyAlertId: null });
    }
  },

  analyzeMonitoringAlert: async (alertId, question, language) => {
    if (logoutInProgress) return;
    const requestGeneration = identityReadCoordinator.capture();
    set({ monitoringBusyAlertId: alertId });
    try {
      const result = await api.analyzeMonitoringAlert(alertId, {
        question,
        language,
        model: "deepseek-v4-flash",
      });
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set((state) => ({
        monitoringAnalysisByAlert: {
          ...state.monitoringAnalysisByAlert,
          [alertId]: result.data,
        },
        monitoringBusyAlertId: null,
      }));
    } catch (e) {
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set({ error: String(e), monitoringBusyAlertId: null });
    }
  },

  clearContractSaveFeedback: () => {
    // The editor moved to another draft: the notice is dropped, and whatever save is still in
    // flight loses its claim to publish one - the answer it is waiting for is about the draft
    // that was left, even when the new draft reads the same contract id.
    contractSaveFeedbackSequence += 1;
    set({ contractSaveMessage: null, contractSaveConflict: false });
  },

  saveDraftContract: async (contract) => {
    if (logoutInProgress) return null;
    const requestGeneration = identityReadCoordinator.capture();
    // Claim the draft-scoped notice and the busy flag for this save. An older save's late
    // answer is then refused both: it may not publish its notice against a draft it no longer
    // belongs to, and it may not settle a `loading` a newer action now owns.
    const feedbackSequence = ++contractSaveFeedbackSequence;
    const attemptSequence = ++contractSaveAttemptSequence;
    const ownsFeedback = () => feedbackSequence === contractSaveFeedbackSequence;
    const ownsLoading = () => attemptSequence === contractSaveAttemptSequence;
    set({
      contractSaveMessage: null,
      contractSaveConflict: false,
      loading: true,
      error: null,
    });
    const write = await api.saveUpstreamContract(contract).then(
      (value) => ({ ok: true as const, value }),
      (error: unknown) => ({ ok: false as const, error }),
    );
    if (!write.ok) {
      if (!followUpReadIsCurrent(requestGeneration)) return null;
      // A stale-edit refusal keeps the draft and names the reconciliation step instead of
      // showing a raw error string or pretending the save succeeded. It is published only
      // while this save still owns the notice: an editor that moved to another draft must not
      // be told the draft it left conflicted.
      const conflict = contractSaveFailureKind(write.error) === "contract_edit_conflict";
      set({
        ...(ownsFeedback()
          ? {
              error: String(write.error),
              contractSaveMessage: conflict ? null : String(write.error),
              contractSaveConflict: conflict,
            }
          : {}),
        ...(ownsLoading() ? { loading: false } : {}),
      });
      return null;
    }
    const saved = write.value;
    // The write itself committed: a guard here drops it only when the identity session that
    // issued it is gone. From this point, a failed follow-up read is a refresh problem, not a
    // save failure - the saved contract (with its refreshed token) is still returned, so the
    // editor's own draft-session guard decides whether the result still belongs to the shown
    // draft even when this save no longer owns the notice.
    if (!followUpReadIsCurrent(requestGeneration)) return null;
    set({
      ...(ownsLoading() ? { meta: saved.meta, loading: false } : {}),
      ...(ownsFeedback()
        ? {
            contractSaveMessage: `${saved.data.contract_id} persisted for decision support.`,
            contractSaveConflict: false,
          }
        : {}),
    });
    // The write committed: every read of the affected fields already in flight is a pre-write
    // read and loses its claim. The refresh below claims both lanes at its own dispatch, so a
    // newer read (a later workspace batch, or a newer save's refresh) supersedes it in turn.
    invalidateContractLibraryReads();
    invalidatePortfolioLaneReads();
    const libraryClaim = claimContractLibrary();
    // The pooled resource view is re-read through its canonical portfolio projection - the same
    // read the batch and the context change use - rather than a competing pool-options write.
    const portfolioRead = reReadPortfolioSnapshot(projectionRequestContext(get().tradingContext));
    const library = await loadWorkspaceEndpoint(api.upstreamContracts, {
      retries: 0,
      timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
    });
    // Identity invalidation must drop both the snapshot and the returned commercial
    // record; returning it could repopulate an editor after logout.
    if (!followUpReadIsCurrent(requestGeneration)) return null;
    const identityReset = identityDeniedWorkspaceReset(
      [{ key: "upstreamContracts", outcome: library }],
      DEFAULT_MONITORING_SUMMARY,
    );
    if (identityReset) {
      invalidateIdentitySession();
      set({ ...identityReset, authErrorKey: SESSION_EXPIRED_KEY });
      return null;
    }
    // The committed write updated this identity's library even when the notice moved to
    // another draft, so the same-identity library data is still published: only the notice
    // is draft-scoped. A failed or superseded read keeps the last good rows and records the
    // failure where every other endpoint failure is recorded - never an empty library.
    if (contractLibraryClaimIsCurrent(libraryClaim)) {
      set((state) => ({
        ...endpointRecordsAfterPass(state, [{ key: "upstreamContracts", outcome: library }]),
        ...(library.ok ? { upstreamContracts: library.value.data } : {}),
      }));
    }
    // Saved, but the library refresh failed: reported in its own lane, without claiming the
    // write failed or dropping the success message the saved result earned. The report
    // belongs to the save that owns the editor's notice; a superseded save must not raise
    // its refresh failure against whatever draft the editor holds now.
    if (!library.ok && ownsFeedback() && contractLibraryClaimIsCurrent(libraryClaim)) {
      set({
        error: `${saved.data.contract_id} was saved, but refreshing the contract library failed: ${library.error.message}`,
      });
    }
    try {
      await portfolioRead;
    } catch {
      // The portfolio lane records its own read outcome where every endpoint failure is
      // recorded; a client-side mapping throw here must not turn a committed save into a
      // failure, so the saved result is still returned below.
    }
    if (!followUpReadIsCurrent(requestGeneration)) return null;
    return saved.data;
  },

  setContractLifecycle: async (contractId, action, reason, editToken) => {
    await api.setContractLifecycle(contractId, action, reason, editToken);
    const library = await loadWorkspaceEndpoint(api.upstreamContracts, {
      retries: 0,
      timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
    });
    set((state) => ({
      ...endpointRecordsAfterPass(state, [{ key: "upstreamContracts", outcome: library }]),
      ...(library.ok ? { upstreamContracts: library.value.data } : {}),
    }));
  },

  recordReviewDecision: async (body) => {
    if (logoutInProgress) return;
    const requestGeneration = identityReadCoordinator.capture();
    set({ reviewMessage: null });
    try {
      const saved = await api.recordReviewDecision(body);
      if (!followUpReadIsCurrent(requestGeneration)) return;
      const list = await api.reviewDecisions();
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set({
        reviewDecisions: list.data,
        reviewMessage: `${saved.data.decision_id} recorded for ${saved.data.entity_type}:${saved.data.entity_id}.`,
      });
    } catch (e) {
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set({ reviewMessage: String(e) });
    }
  },

  recommendRouteAllocation: async (request, provenanceKey, options) => {
    if (logoutInProgress) return;
    // One run per action at a time: a second click while the first is in flight is the same
    // question, not a new one, and the button is disabled for the same reason.
    if (get().routeCompareAction.phase === "pending") return;
    const requestGeneration = identityReadCoordinator.capture();
    set((state) => ({
      routeCompareAction: decisionActionPending(state.routeCompareAction, provenanceKey),
      loading: true,
      error: null,
    }));
    try {
      // The bounded wait releases the pending lane when the answer does not arrive; the transport
      // receives the signal, and the helper rejects even if the transport ignores it. A late
      // answer settles nothing: the race is already decided, so only the failure is published.
      const result = await withAbortTimeout(
        (signal) => api.recommendRouteAllocation(request, { signal }),
        decisionComputeTimeoutMs(options?.timeoutMs),
      );
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set((state) => ({
        routeRecommendation: result.data,
        meta: result.meta,
        loading: false,
        routeCompareAction: decisionActionSucceeded(state.routeCompareAction, provenanceKey),
      }));
    } catch (e) {
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set((state) => ({
        loading: false,
        routeCompareAction: decisionActionFailed(
          state.routeCompareAction,
          e,
          describeFailure(e).correlationId,
        ),
      }));
    }
  },

  optimizeResourcePool: async (request, provenanceKey, options) => {
    if (logoutInProgress) return;
    if (get().poolOptimizeAction.phase === "pending") return;
    const requestGeneration = identityReadCoordinator.capture();
    set((state) => ({
      poolOptimizeAction: decisionActionPending(state.poolOptimizeAction, provenanceKey),
      loading: true,
      error: null,
    }));
    try {
      const result = await withAbortTimeout(
        (signal) => api.optimizeResourcePool(withoutLegacyFlag(request), { signal }),
        decisionComputeTimeoutMs(options?.timeoutMs),
      );
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set((state) => ({
        resourcePoolResult: result.data,
        meta: result.meta,
        loading: false,
        poolOptimizeAction: decisionActionSucceeded(state.poolOptimizeAction, provenanceKey),
      }));
    } catch (e) {
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set((state) => ({
        loading: false,
        poolOptimizeAction: decisionActionFailed(
          state.poolOptimizeAction,
          e,
          describeFailure(e).correlationId,
        ),
      }));
    }
  },

  fetchGlossaryContext: async (term, params) => {
    if (logoutInProgress) return;
    const requestGeneration = identityReadCoordinator.capture();
    set({ loading: true, error: null });
    try {
      const result = await api.glossaryContext(term, params);
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set({ glossaryContext: result.data, meta: result.meta, loading: false });
    } catch (e) {
      if (followUpReadIsCurrent(requestGeneration)) {
        set({ error: String(e), loading: false });
      }
    }
  },

  askAnalysis: async (body) => {
    if (logoutInProgress) return;
    const requestGeneration = identityReadCoordinator.capture();
    set({ loading: true, error: null });
    try {
      const result = await api.analysisQuery(body);
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set({ analysisResult: result.data, meta: result.meta, loading: false });
    } catch (e) {
      if (followUpReadIsCurrent(requestGeneration)) {
        set({ error: String(e), loading: false });
      }
    }
  },

  generatePortfolioReport: async (body) => {
    if (logoutInProgress) return;
    const requestGeneration = identityReadCoordinator.capture();
    set({ loading: true, error: null });
    try {
      const result = await api.portfolioReport(body);
      if (!followUpReadIsCurrent(requestGeneration)) return;
      set({ analysisResult: result.data, meta: result.meta, loading: false });
    } catch (e) {
      if (followUpReadIsCurrent(requestGeneration)) {
        set({ error: String(e), loading: false });
      }
    }
  },
}));

// "Push connected" or "Polling fallback" (the runtime page, the monitoring poll): whether the
// tab's one live connection is up.
onLiveStatus((status) => {
  const live = status.state === "live";
  if (useApiStore.getState().streamingActive !== live) useApiStore.setState({ streamingActive: live });
});
