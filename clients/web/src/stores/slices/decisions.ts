/** Review context, analysis snapshots, contract drafts, allocation, reports and analysis. */

import { needsCommercialWorkspaceReads } from "../workspaceReadScope";
import { reviewDecisions, reviewIsUsable } from "@/app/model/reviewContextModel";
import { projectionRequestContext } from "@/app/model/projectionContext";
import { analysisSnapshotReadiness, analysisSnapshotRequest, snapshotContextFrom } from "@/app/model/analysisSnapshotModel";
import { decisionActionFailed, decisionActionPending, decisionActionSucceeded } from "@/app/model/decisionActionModel";
import { contractSaveFailureKind } from "@/app/model/contractDraftModel";
import { describeFailure } from "@/app/experience/errorPresentation";
import { api } from "@/api/client";
import {
  DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
  decisionComputeTimeoutMs,
  identityDeniedWorkspaceReset,
  isIdentityGateOpen,
  loadWorkspaceEndpoint,
  withAbortTimeout,
} from "../workspaceLoading";
import { SESSION_EXPIRED_KEY } from "../authGate";
import {
  DEFAULT_MONITORING_SUMMARY,
  SNAPSHOT_PICKER_LIMIT,
  claimContractLibrary,
  claimProjectionLane,
  contractLibraryClaimIsCurrent,
  endpointRecordsAfterPass,
  followUpReadIsCurrent,
  identityReadCoordinator,
  invalidateContractLibraryReads,
  invalidateIdentitySession,
  invalidatePortfolioLaneReads,
  projectionClaimIsCurrent,
  reReadPortfolioSnapshot,
  readRefreshCoordinator,
  storeRuntime,
  withoutLegacyFlag,
} from "../apiRuntime";
import type { ApiState } from "../apiState";
import type { StoreGet, StoreSet } from "./types";

export const decisionActions = (
  set: StoreSet,
  get: StoreGet,
): Pick<
  ApiState,
  | "fetchReviewContext"
  | "fetchAnalysisSnapshots"
  | "setReviewSnapshotId"
  | "recordAnalysisSnapshot"
  | "clearContractSaveFeedback"
  | "saveDraftContract"
  | "setContractLifecycle"
  | "recordReviewDecision"
  | "recommendRouteAllocation"
  | "optimizeResourcePool"
  | "fetchGlossaryContext"
  | "askAnalysis"
  | "generatePortfolioReport"
> => ({
  fetchReviewContext: async () => {
    if (storeRuntime.logoutInProgress) return;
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
   * Read the deployment's recent Analysis Snapshots for the reproducibility picker.
   *
   * This is a task-scoped read rather than part of the startup batch: the reference list is
   * only needed by a surface that can cite one. A failed read leaves the picker empty and says
   * so; the source the backend cited is kept so an empty list caused by a deployment without a
   * runtime database is not mistaken for "nothing was ever recorded".
   */
  fetchAnalysisSnapshots: async () => {
    if (storeRuntime.logoutInProgress) return;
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

  setReviewSnapshotId: (snapshotId) => {    // The selection is a choice among references the deployment recorded; clearing it means
    // the next run cites nothing and its payload stays exactly as it was.
    set({ reviewSnapshotId: snapshotId });
  },

  recordAnalysisSnapshot: async (context, runtimeDbReady) => {
    if (storeRuntime.logoutInProgress) return null;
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

  clearContractSaveFeedback: () => {
    // The editor moved to another draft: the notice is dropped, and whatever save is still in
    // flight loses its claim to publish one - the answer it is waiting for is about the draft
    // that was left, even when the new draft reads the same contract id.
    storeRuntime.contractSaveFeedbackSequence += 1;
    set({ contractSaveMessage: null, contractSaveConflict: false });
  },

  saveDraftContract: async (contract) => {
    if (storeRuntime.logoutInProgress) return null;
    const requestGeneration = identityReadCoordinator.capture();
    // Claim the draft-scoped notice and the busy flag for this save. An older save's late
    // answer is then refused both: it may not publish its notice against a draft it no longer
    // belongs to, and it may not settle a `loading` a newer action now owns.
    const feedbackSequence = ++storeRuntime.contractSaveFeedbackSequence;
    const attemptSequence = ++storeRuntime.contractSaveAttemptSequence;
    const ownsFeedback = () => feedbackSequence === storeRuntime.contractSaveFeedbackSequence;
    const ownsLoading = () => attemptSequence === storeRuntime.contractSaveAttemptSequence;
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
    if (storeRuntime.logoutInProgress) return;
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
    if (storeRuntime.logoutInProgress) return;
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
    if (storeRuntime.logoutInProgress) return;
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
    if (storeRuntime.logoutInProgress) return;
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
    if (storeRuntime.logoutInProgress) return;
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
    if (storeRuntime.logoutInProgress) return;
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
});
