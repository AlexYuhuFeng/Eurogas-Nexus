/** Loading the workspace, market refreshes, live quote patches and the trading context. */

import { needsCommercialWorkspaceReads, workspaceReadNeeded, workspaceReadOrder } from "../workspaceReadScope";
import { setLiveEnabled } from "@/app/data/liveStream";
import { quoteJoin } from "@/app/data/quoteSequence";
import { patchMarketQuotesInPlace } from "@/stores/quoteFeed";
import { CLIENT_RELEASE_METADATA, compatibilityForServer } from "@/app/releaseCompatibility";
import { contextIsUsable } from "@/app/model/marketContextModel";
import { projectionRequestContext } from "@/app/model/projectionContext";
import { traderContextKey } from "@/app/context/traderContext";
import { runtimeStoreStatus } from "@/app/model/dataPlaneStatus";
import {
  api,
  ApiMeta,
  CapacityObsDTO,
  CredentialProviderDTO,
  EdgeDTO,
  FlowObsDTO,
  FxRateDTO,
  GlossaryTermDTO,
  LngObsDTO,
  IntradayOpportunityDTO,
  MarketQuoteDTO,
  MarketSpreadDTO,
  MonitoringAlertDTO,
  MonitoringSummaryDTO,
  NodeDTO,
  NormalizedMarketObsDTO,
  PipelineHealthDTO,
  PortfolioSnapshotProjectionDTO,
  ReviewDecisionDTO,
  RouteCandidateDTO,
  RouteEligibilityDTO,
  RuntimeDbStatusDTO,
  RuntimeDependenciesDTO,
  RuntimeReleaseDTO,
  SourceSystemDTO,
  StorageObsDTO,
  TsoAccessPointDTO,
  TsoTariffDTO,
  UpstreamContractDTO,
} from "@/api/client";
import { setDeploymentMapDefault } from "@/app/mapTileProviders";
import {
  DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
  MARKET_READ_TIMEOUT_MS,
  commitWorkspaceLoad,
  identityDeniedWorkspaceReset,
  isIdentityGateOpen,
  loadWorkspaceEndpoint,
  loadWorkspaceEndpoints,
  knownWorkspaceLoaders,
} from "../workspaceLoading";
import { SESSION_EXPIRED_KEY } from "../authGate";
import {
  DEFAULT_MONITORING_SUMMARY,
  FX_REFRESH_MS,
  MARKET_REFRESH_ERROR_PREFIX,
  PROJECTION_LANE_APPLIERS,
  ProjectionLaneKey,
  WORKSPACE_STATE_KEYS,
  applyMarketContext,
  applyPortfolioSnapshot,
  claimContractLibraryFor,
  claimProjectionLane,
  claimProjectionLanes,
  clearedProjectionLanes,
  contractLibraryClaimHolds,
  deriveWorkspaceSlice,
  endLiveSession,
  endpointRecordsAfterPass,
  invalidateIdentitySession,
  latestMarketObservedAt,
  marketLaneReadsItself,
  marketSourcesWanted,
  projectionClaimHolds,
  projectionClaimIsCurrent,
  projectionLanes,
  projectionOwnsLegacyKey,
  projectionRefetchIsAllowed,
  reReadProjectionLane,
  readRefreshCoordinator,
  requestedProjectionLanes,
  retainedPortfolioLane,
  retryOnlyLoaders,
  startWorkspaceLoad,
  storeRuntime,
  workspaceLoadCoordinator,
  workspaceLoaders,
} from "../apiRuntime";
import type { ApiState } from "../apiState";
import type { StoreGet, StoreSet } from "./types";

export const workspaceActions = (
  set: StoreSet,
  get: StoreGet,
): Pick<
  ApiState,
  | "fetchWorkspace"
  | "retryFailedWorkspaceEndpoints"
  | "applyLiveQuotePatch"
  | "refreshMarketData"
  | "retryMarketData"
  | "publishTradingContext"
  | "refetchTradingContextProjections"
  | "subscribeDecisionStreams"
> => ({
  fetchWorkspace: async () => {
    if (storeRuntime.logoutInProgress) return;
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
    if (storeRuntime.logoutInProgress) return;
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
    if (storeRuntime.logoutInProgress) return;
    if (!needsCommercialWorkspaceReads(get().currentUser)) return;
    if (!isIdentityGateOpen(get().authState)) return;
    // One market read at a time: a timer tick, a notice or a gap while one is in flight is
    // answered by it (or by the one resync queued behind it), never by a second request.
    const refresh = readRefreshCoordinator.market.tryStart();
    if (!refresh) return;
    const refreshGeneration = readRefreshCoordinator.currentGeneration();
    storeRuntime.marketReadSequence += 1;
    const readSequence = storeRuntime.marketReadSequence;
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
      if (readSources) storeRuntime.marketSourcesDue = false;
      const sourcesPromise = readSources ? loadWorkspaceEndpoint(api.sources, options) : null;
      const readFx = Date.now() - storeRuntime.fxRatesReadAtMs >= FX_REFRESH_MS;
      const [contextResult, fxRead] = await Promise.all([
        loadWorkspaceEndpoint((loaderOptions) => api.marketContext(query, loaderOptions), options),
        readFx ? loadWorkspaceEndpoint(api.fxRates, options) : Promise.resolve(null),
      ]);
      if (fxRead?.ok) storeRuntime.fxRatesReadAtMs = Date.now();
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
        if (sources.ok) storeRuntime.marketSourcesReadAtMs = Date.now();
        else storeRuntime.marketSourcesDue = true;
      }
      if (sources && answerIsCurrent()) {
        set((state) => ({
          ...endpointRecordsAfterPass(state, [{ key: "sources", outcome: sources }]),
          ...(sources.ok ? { sources: sources.value.data } : {}),
        }));
      }
    } finally {
      refresh.release();
      if (readSequence === storeRuntime.marketReadSequence) set({ marketReadStartedAtMs: null });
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
    storeRuntime.tradingContextGeneration += 1;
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
      storeRuntime.projectionRefetchQueued = false;
      return;
    }
    if (storeRuntime.projectionRefetchActive) {
      storeRuntime.projectionRefetchQueued = true;
      return;
    }
    storeRuntime.projectionRefetchActive = true;
    try {
      do {
        storeRuntime.projectionRefetchQueued = false;
        // Re-checked for every pass: an identity that ended while a pass was running (or queued)
        // drops its work instead of issuing another protected read.
        if (!projectionRefetchIsAllowed()) return;
        const query = projectionRequestContext(get().tradingContext);
        await Promise.all(
          requestedProjectionLanes().map((lane) => reReadProjectionLane(lane, query)),
        );
      } while (storeRuntime.projectionRefetchQueued && projectionRefetchIsAllowed());
    } finally {
      storeRuntime.projectionRefetchActive = false;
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
});
