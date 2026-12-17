/** Monitoring, nomination windows, jobs, source runs and provider credentials. */

import { needsCommercialWorkspaceReads } from "../workspaceReadScope";
import { sourceRunOutcome } from "@/app/model/sourceRunModel";
import { api } from "@/api/client";
import {
  DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
  isIdentityGateOpen,
  loadWorkspaceEndpoint,
  WorkspaceEndpointFailureCode,
} from "../workspaceLoading";
import {
  connectionTestMessage,
  followUpReadIsCurrent,
  identityReadCoordinator,
  readRefreshCoordinator,
  storeRuntime,
} from "../apiRuntime";
import type { ApiState } from "../apiState";
import type { StoreGet, StoreSet } from "./types";

export const operationsActions = (
  set: StoreSet,
  get: StoreGet,
): Pick<
  ApiState,
  | "refreshMonitoring"
  | "fetchNominationWindows"
  | "publishJobsRead"
  | "requestSourceRun"
  | "saveProviderCredential"
  | "testProviderConnection"
  | "acknowledgeMonitoringAlert"
  | "analyzeMonitoringAlert"
> => ({
  refreshMonitoring: async () => {
    if (storeRuntime.logoutInProgress) return;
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
    if (storeRuntime.logoutInProgress) return;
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

  publishJobsRead: (jobs) => {
    // Publishing a read is not authority: this only lets the Inspector show a job the timeline
    // already fetched, and clearing it (an empty list) removes detail rather than inventing it.
    set({ jobs });
  },

  requestSourceRun: async (sourceId, reason) => {
    if (storeRuntime.logoutInProgress) return;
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

  saveProviderCredential: async (providerId, apiKey, label) => {
    if (storeRuntime.logoutInProgress) return;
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
    if (storeRuntime.logoutInProgress) return;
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
    if (storeRuntime.logoutInProgress) return;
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
});
