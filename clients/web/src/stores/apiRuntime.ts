/**
 * The api store's module-level runtime: read coordinators, projection lanes, the contract-library
 * claim and the helpers the actions share. One module instance, so each lane and coordinator is
 * single (see stores/api.ts).
 */

import { marketReadWantsSources } from "./workspaceReadScope";
import { liveStatus, setLiveEnabled } from "@/app/data/liveStream";
import { shareRows } from "@/app/data/sameValue";
import { quoteJoin } from "@/app/data/quoteSequence";
import { clearQuoteFeed } from "@/stores/quoteFeed";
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
import { type ProjectionRequestContext } from "@/app/model/projectionContext";
import { DEFAULT_TRADER_CONTEXT } from "@/app/context/traderContext";
import { latestUpdateStamp } from "@/app/model/boardQuote";
import {
  api,
  ApiMeta,
  FxRateDTO,
  MarketContextProjectionDTO,
  MarketQuoteDTO,
  MarketSpreadDTO,
  NormalizedMarketObsDTO,
  PortfolioSnapshotProjectionDTO,
  ReviewContextProjectionDTO,
} from "@/api/client";
import {
  DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
  identityDeniedWorkspaceReset,
  isIdentityGateOpen,
  loadWorkspaceEndpoint,
  IdentityReadCoordinator,
  ReadRefreshCoordinator,
  isIdentityDeniedMessage,
  type WorkspaceLoaderOutcome,
  WorkspaceLoadCoordinator,
  type WorkspaceLoader,
} from "./workspaceLoading";
import { SESSION_EXPIRED_KEY } from "./authGate";
import { apiStore } from "./apiStoreHandle";
import type { ApiState } from "./apiState";

/** The store's mutable module state: sequences, generations and flags the actions advance. */
export const storeRuntime = {
  /** One context-change re-read pass at a time, with a later change queued behind it. */
  projectionRefetchActive: false,
  projectionRefetchQueued: false,
  /** Which market read last set `marketReadStartedAtMs` (only it clears it). */
  marketReadSequence: 0,
  /** The market lane's source-list read (`marketReadWantsSources`, workspaceReadScope.ts). */
  marketSourcesDue: true,
  marketSourcesReadAtMs: Number.NEGATIVE_INFINITY,
  fxRatesReadAtMs: Number.NEGATIVE_INFINITY,
  logoutInProgress: false,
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
  contractSaveFeedbackSequence: 0,
  contractSaveAttemptSequence: 0,
  /** Bumped by every published context change; a request carries the generation it was built under. */
  tradingContextGeneration: 0,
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
  contractLibrarySequence: 0,
};
export const workspaceLoadCoordinator = new WorkspaceLoadCoordinator();
export const readRefreshCoordinator = new ReadRefreshCoordinator();

/**
 * The exchange rates change once a day, not with a tick: the market lane reads them on its first
 * pass and then at most this often (a failed read is due again at once). Every snapshot read used
 * to send them too, which doubled the idle request count for no new figure.
 */
export const FX_REFRESH_MS = 5 * 60_000;

/** A `sources` notice, a reconnect or a new identity: the next market read reads the sources. */
export function noteMarketSourcesChanged(): void {
  storeRuntime.marketSourcesDue = true;
}

export function marketSourcesWanted(nowMs: number): boolean {
  return marketReadWantsSources({
    due: storeRuntime.marketSourcesDue,
    live: liveStatus().state === "live",
    nowMs,
    lastReadAtMs: storeRuntime.marketSourcesReadAtMs,
  });
}
export const identityReadCoordinator = new IdentityReadCoordinator();
export const MARKET_REFRESH_ERROR_PREFIX = "Market refresh partial:";
/** How many recent Analysis Snapshots the reproducibility picker offers. */
export const SNAPSHOT_PICKER_LIMIT = 25;

export function timestampMs(value: string): number {
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? 0 : parsed;
}

export function latestTimestamp(values: Array<string | null | undefined>): string | null {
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
export function connectionTestMessage(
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

export function closeDecisionStreams() {
  setLiveEnabled(false);
}

/** The session's live data ends: the connection closes and the pending quote deltas go with it. */
export function endLiveSession() {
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

export function startWorkspaceLoad() {
  readRefreshCoordinator.beginWorkspaceLoad();
  return workspaceLoadCoordinator.start();
}

export function invalidateIdentitySession() {
  identityReadCoordinator.invalidate();
  storeRuntime.marketSourcesDue = true;
  storeRuntime.marketSourcesReadAtMs = Number.NEGATIVE_INFINITY;
  storeRuntime.fxRatesReadAtMs = Number.NEGATIVE_INFINITY;
  readRefreshCoordinator.invalidateLanes();
  workspaceLoadCoordinator.cancel();
  endLiveSession();
  // The context and the lanes it asked for belong to the identity that resolved them: the next
  // session resolves its own, nothing queued survives the one that just ended, and no protected
  // read may be issued - or committed - under the context it stood in.
  storeRuntime.projectionRefetchQueued = false;
  resetProjectionLanes();
  storeRuntime.tradingContextGeneration += 1;
  apiStore().setState({ tradingContext: DEFAULT_TRADER_CONTEXT });
}

export function isIdentityDenied(error: unknown): boolean {
  return error instanceof Error && isIdentityDeniedMessage(error.message);
}

/**
 * User-triggered follow-up reads answer a question asked by one identity, so a
 * response may only be written back while that identity is still the current
 * one. A sign-out or a sign-in as another principal invalidates the generation;
 * a late response from the previous generation is dropped rather than written
 * into a shell that no longer represents it.
 */
export function followUpReadIsCurrent(generation: number): boolean {
  return !storeRuntime.logoutInProgress && identityReadCoordinator.isCurrent(generation);
}

/** The projection lanes: one coherent read model each (Architecture V2 Wave 5). */
export type ProjectionLaneKey = "marketContext" | "portfolioSnapshot" | "reviewContext";

/**
 * The empty reading of each lane: what the state holds before the lane has answered for the
 * context the caller is standing in.
 *
 * A context change clears exactly these fields (and the lane's own endpoint records), so a payload
 * read for the context the caller has left is never shown under the new one while its replacement
 * is in flight: a projection is coherent with the gas day its own `time_basis` declares, and that
 * declaration cannot be re-labelled by a selector.
 */
export const EMPTY_PROJECTION_LANE_READINGS: Record<ProjectionLaneKey, Partial<ApiState>> = {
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
export const projectionLanes: Record<ProjectionLaneKey, { sequence: number; requested: boolean }> = {
  marketContext: { sequence: 0, requested: false },
  portfolioSnapshot: { sequence: 0, requested: false },
  reviewContext: { sequence: 0, requested: false },
};

/** One projection request: the lane it belongs to and the state it must still match to be written. */
export interface ProjectionClaim {
  readonly lane: ProjectionLaneKey;
  readonly sequence: number;
  readonly contextGeneration: number;
  readonly identityGeneration: number;
}

export function isProjectionLaneKey(key: string): key is ProjectionLaneKey {
  return key in projectionLanes;
}

/** Claim a lane for one request, in the tick that builds it. */
export function claimProjectionLane(lane: ProjectionLaneKey): ProjectionClaim {
  const state = projectionLanes[lane];
  state.requested = true;
  state.sequence += 1;
  return {
    lane,
    sequence: state.sequence,
    contextGeneration: storeRuntime.tradingContextGeneration,
    identityGeneration: identityReadCoordinator.capture(),
  };
}

/**
 * Whether an answer may still be written: it is the newest request in its lane, for the context
 * generation it was asked under, and for the identity that asked. A context switch, a superseding
 * re-read and a sign-out each change one of those.
 */
export function projectionClaimIsCurrent(claim: ProjectionClaim): boolean {
  return (
    projectionLanes[claim.lane].sequence === claim.sequence &&
    claim.contextGeneration === storeRuntime.tradingContextGeneration &&
    followUpReadIsCurrent(claim.identityGeneration)
  );
}

/** Whether a pass's claim for one lane still owns it (`true` when the pass did not read the lane). */
export function projectionClaimHolds(claim: ProjectionClaim | undefined): boolean {
  return claim === undefined || projectionClaimIsCurrent(claim);
}

/** Claim every projection lane a pass is about to read, so each answer can be held to its request. */
export function claimProjectionLanes(
  loaders: ReadonlyArray<readonly [string, WorkspaceApiLoader]>,
): Partial<Record<ProjectionLaneKey, ProjectionClaim>> {
  const claims: Partial<Record<ProjectionLaneKey, ProjectionClaim>> = {};
  for (const [key] of loaders) {
    if (isProjectionLaneKey(key)) claims[key] = claimProjectionLane(key);
  }
  return claims;
}

export interface ContractLibraryClaim {
  readonly sequence: number;
  readonly identityGeneration: number;
}

/** Claim the library lane for one read, in the tick that dispatches it. */
export function claimContractLibrary(): ContractLibraryClaim {
  storeRuntime.contractLibrarySequence += 1;
  return {
    sequence: storeRuntime.contractLibrarySequence,
    identityGeneration: identityReadCoordinator.capture(),
  };
}

/** A committed write turns every library read already in flight into a pre-write read. */
export function invalidateContractLibraryReads(): void {
  storeRuntime.contractLibrarySequence += 1;
}

/** Whether a library answer may still be written: newest in the lane, for the identity that asked. */
export function contractLibraryClaimIsCurrent(claim: ContractLibraryClaim): boolean {
  return (
    claim.sequence === storeRuntime.contractLibrarySequence &&
    followUpReadIsCurrent(claim.identityGeneration)
  );
}

/** Whether a pass's claim still owns the library (`true` when the pass did not read it). */
export function contractLibraryClaimHolds(claim: ContractLibraryClaim | undefined): boolean {
  return claim === undefined || contractLibraryClaimIsCurrent(claim);
}

/** Claim the library lane for a pass about to read it, when the pass reads it at all. */
export function claimContractLibraryFor(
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
export function invalidatePortfolioLaneReads(): void {
  projectionLanes.portfolioSnapshot.sequence += 1;
}

/** The lanes this session has asked for. */
export function requestedProjectionLanes(): ProjectionLaneKey[] {
  return (Object.keys(projectionLanes) as ProjectionLaneKey[]).filter(
    (lane) => projectionLanes[lane].requested,
  );
}

export function resetProjectionLanes(): void {
  for (const lane of Object.values(projectionLanes)) lane.requested = false;
}

/** The cleared readings of the given lanes, with the endpoint records that described them. */
export function clearedProjectionLanes(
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
export function endpointRecordsAfterPass(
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
export function projectionOwnsLegacyKey(key: string): boolean {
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
export const MARKET_LANE_READS = new Set([
  "normalizedMarkets", "marketSpreads", "marketQuotes", "intradayOpportunities", "monitoringAlerts", "fxRates",
  "sources",
]);

export function marketLaneReadsItself(key: string): boolean {
  return projectionLanes.marketContext.requested && MARKET_LANE_READS.has(key);
}

/** Whether a context-change re-read may run: an authenticated session, and no sign-out in flight. */
export function projectionRefetchIsAllowed(): boolean {
  return !storeRuntime.logoutInProgress && isIdentityGateOpen(apiStore().getState().authState);
}

/** Re-read one projection lane for the context the caller has moved to. */
export function reReadProjectionLane(
  lane: ProjectionLaneKey,
  query: ProjectionRequestContext,
): Promise<void> {
  const store = apiStore().getState();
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
export function reReadPortfolioSnapshot(query: ProjectionRequestContext): Promise<void> {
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
      apiStore().setState({ ...identityReset, authErrorKey: SESSION_EXPIRED_KEY });
      return;
    }
    if (!projectionClaimIsCurrent(claim)) return;
    apiStore().setState((state) => ({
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
export function latestMarketObservedAt(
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
export function applyMarketContext(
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
export function applyPortfolioSnapshot(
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
export function retainedPortfolioLane(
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
export const PROJECTION_LANE_APPLIERS: Record<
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
export type DecisionComputeRequestOptions = {
  timeoutMs?: number;
};



export function withoutLegacyFlag<T extends object>(body: T): T {
  const payload = { ...body } as Record<string, unknown>;
  delete payload["research" + "_only"];
  return payload as T;
}

// ---------------------------------------------------------------------------
// Independent endpoint loading. Each endpoint has its own deadline and retry;
// failures are recorded per endpoint and can be retried without reloading the workspace.
// ---------------------------------------------------------------------------

export type LoaderOutcome<T> = { ok: true; value: T } | { ok: false; error: string };

export async function loadEndpointWithRetry<T>(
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
export type WorkspaceResponse = { data: unknown; meta: ApiMeta };
export type WorkspaceApiLoader = WorkspaceLoader<WorkspaceResponse>;

/**
 * The workspace batch, bound to the query of the pass that issues it.
 *
 * The query is an argument rather than a store read because `loadWorkspaceEndpoint` re-invokes its
 * loader on a retry attempt: a loader that resolved the question from the store each time could ask
 * a second one while the pass still judged every answer against the first.
 */
export function workspaceLoaders(query: ProjectionRequestContext): Array<[string, WorkspaceApiLoader]> {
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
export function retryOnlyLoaders(
  query: ProjectionRequestContext,
): Array<[string, WorkspaceApiLoader]> {
  return [
    ["marketContext", (options) => api.marketContext(query, options)],
    ["reviewContext", (options) => api.reviewContext(query, options)],
  ];
}

/** endpointMeta key -> ApiState slice key. */
export const WORKSPACE_STATE_KEYS: Record<string, keyof ApiState> = {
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

export function deriveWorkspaceSlice(key: string, response: { data: unknown }): unknown {
  if (key === "routeCandidates") {
    return (response.data as { route_candidates: unknown }).route_candidates;
  }
  if (key === "tsoTariffs") {
    return (response.data as { tariffs: unknown }).tariffs;
  }
  return response.data;
}

export const DEFAULT_MONITORING_SUMMARY = {
  open_count: 0,
  acknowledged_count: 0,
  critical_count: 0,
  warning_count: 0,
  info_count: 0,
  llm_pending_count: 0,
  simulated_count: 0,
};

/** What a successful sign-in answers (tester or local account); display only, never access. */
export interface SignedInData {
  principal_id?: string;
  display_name: string;
  role?: string;
  permissions?: string[];
  csrf_token?: string | null;
  mfa_enrolment_required?: boolean;
}
