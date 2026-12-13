/**
 * Which part of the API store each layer of the client subscribes to.
 *
 * The store holds state that moves at very different speeds. Quotes and the market's as-of stamp
 * change on every live tick, the alert list on every alert poll, the activity rows on every job
 * poll. A component that subscribes to the whole store re-renders on each of them, and the root
 * controller used to do exactly that: every tick re-rendered the shell, the top bar and the
 * mounted workspace (UX_REFERENCE "Trader-first presentation": prices first, a calm frame).
 *
 * Three layers, narrowest first:
 *
 * - {@link useShellApi}: only what the shell itself draws (identity, authentication, the
 *   endpoint-failure notice, the data status) plus the store's actions. The root controller and
 *   `AppShell` read this and nothing else, so a tick never reaches them.
 * - {@link useWorkspaceApi}: everything except the high-frequency keys. A workspace that is not
 *   yet converted to selectors receives this at the workspace boundary (WorkspaceRenderer), so
 *   only the mounted page re-renders on a read, never the shell.
 * - the high-frequency keys ({@link HIGH_FREQUENCY_KEYS}): read by the leaf that displays them,
 *   with its own `useApiStore(selector)`. The types of the two layers above omit these keys, so
 *   reading one through them does not compile.
 *
 * Every selector here returns a fresh object, which zustand 5 treats as a change on each call
 * unless it is wrapped in `useShallow`; the wrapper compares the picked fields one by one.
 */
import { useShallow } from "zustand/react/shallow";

import { useApiStore, type ApiState } from "@/stores/api";

/** State that changes on every live quote tick, alert poll or job poll. */
export const HIGH_FREQUENCY_KEYS = [
  "marketQuotes",
  "marketLastUpdatedAtUtc",
  "monitoringAlerts",
  "monitoringSummary",
  "monitoringAnalysisByAlert",
  "monitoringBusyAlertId",
  "jobs",
] as const satisfies readonly (keyof ApiState)[];

export type HighFrequencyKey = (typeof HIGH_FREQUENCY_KEYS)[number];

/** The store without the keys that move on every tick. */
export type WorkspaceApiState = Omit<ApiState, HighFrequencyKey>;

/** What the shell and the root controller read: low-frequency state and the store's actions. */
export const SHELL_KEYS = [
  // Identity and sign-in.
  "authState",
  "authStatus",
  "authErrorKey",
  "authNoticeKey",
  "authBusy",
  "passwordChange",
  "passwordChangeErrorKey",
  "mfaStep",
  "mfaErrorKey",
  "mfaEnrolmentRequired",
  "currentUser",
  "releaseCompatibility",
  // The one bounded failure model and the data status the top bar and the notice draw.
  "endpointErrors",
  "endpointErrorCodes",
  "endpointRetryBusy",
  "endpointRetryAttempts",
  "endpointRetryLastAttemptAtUtc",
  "dataStatus",
  "loading",
  "streamingActive",
  "workspaceLoadsCommitted",
  // The answer bar and the palette look terms up; the report run cites the chosen snapshot.
  "glossaryTerms",
  "reviewSnapshotId",
  // Actions (stable references: they never change after the store is created).
  "bootstrapIdentity",
  "login",
  "signIn",
  "signOut",
  "completePasswordChange",
  "cancelPasswordChange",
  "completeMfa",
  "cancelMfa",
  "finishMfaEnrolment",
  "fetchWorkspace",
  "refreshMarketData",
  "refreshMonitoring",
  "applyLiveQuotePatch",
  "retryFailedWorkspaceEndpoints",
  "saveDraftContract",
  "clearContractSaveFeedback",
] as const satisfies readonly (keyof ApiState)[];

export type ShellKey = (typeof SHELL_KEYS)[number];
export type ShellApiState = Pick<ApiState, ShellKey>;

/** The shell's slice of a store state (exported so the slice is testable without React). */
export function selectShellState(state: ApiState): ShellApiState {
  const picked: Partial<Record<ShellKey, unknown>> = {};
  for (const key of SHELL_KEYS) picked[key] = state[key];
  return picked as ShellApiState;
}

const HIGH_FREQUENCY = new Set<string>(HIGH_FREQUENCY_KEYS);

/** A store state without its per-tick keys (exported so the slice is testable without React). */
export function selectWorkspaceState(state: ApiState): WorkspaceApiState {
  const kept: Record<string, unknown> = {};
  for (const key of Object.keys(state)) {
    if (!HIGH_FREQUENCY.has(key)) kept[key] = (state as unknown as Record<string, unknown>)[key];
  }
  return kept as unknown as WorkspaceApiState;
}

/** The root controller's and the shell's view of the store (no tick moves it). */
export function useShellApi(): ShellApiState {
  return useApiStore(useShallow(selectShellState));
}

/** A workspace boundary's view of the store: everything except the per-tick keys. */
export function useWorkspaceApi(): WorkspaceApiState {
  return useApiStore(useShallow(selectWorkspaceState));
}
