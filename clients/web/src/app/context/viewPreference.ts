import {
  MARKET_VIEW_TASKS,
  marketTaskFromSearch,
  DEFAULT_MARKET_TASK,
  type MarketTask,
} from "../model/marketCockpitModel.ts";
import { primaryWorkspaceForPage } from "../navigation/productNavigation.ts";
import type { WorkspacePageId } from "../../workspaceNavigation.ts";

/**
 * Per-user market view preference.
 *
 * The market primary owns two separate inspection task views: the numeric
 * terminal (`curves`) and the map/network view (`network`); with nothing chosen
 * it opens on Board (`board`). The retired Today view (`overview`), still in the
 * server's vocabulary and its built-in default, reads as Board here
 * (`LEGACY_MARKET_VIEW_PREFERENCES`).
 *
 * Persistence is browser-local and scoped by principal so two operators on the
 * same workstation do not overwrite each other's landing view. Precedence when
 * resolving what to show is URL task > persisted preference > numeric default.
 */
export const MARKET_VIEW_PREFERENCE_STORAGE_KEY = "eurogas.marketView.v1";

export type MarketViewPreferenceId = "board" | "curves" | "network";

export const MARKET_VIEW_PREFERENCE_IDS: MarketViewPreferenceId[] = [
  "board",
  "curves",
  "network",
];

/** With nothing chosen, the market opens on Board (Today was retired, owner 2026-12-04). */
export const DEFAULT_MARKET_VIEW_PREFERENCE: MarketViewPreferenceId = "board";

/**
 * Stored values of retired views and the view each now reads as: Today (`overview`), the
 * server's built-in default, is Board. A stored legacy value keeps working, never rejected.
 */
export const LEGACY_MARKET_VIEW_PREFERENCES: Readonly<Record<string, MarketViewPreferenceId>> = { overview: "board" };

/** Principal key used when identity is unknown; never a shared user identity. */
export const MARKET_VIEW_PREFERENCE_ANONYMOUS_PRINCIPAL = "anonymous";

export type MarketViewPreferenceSource = "url" | "persisted" | "default";

export interface MarketViewTaskResolution {
  task: MarketTask;
  source: MarketViewPreferenceSource;
}

/** The market primary shell; it owns the task switcher for every task. */
export const MARKET_SHELL_PAGE_ID = "market" as const;

/**
 * Page that renders a persisted view with the task switcher available.
 *
 * The standalone `network` page is the map-first workspace and stays reachable
 * as a deep link (`?workspace=network`), but it has no task tabs. Landing a
 * map-preferring user there would leave no in-UI way back to the numeric view,
 * so a persisted preference always lands on the market shell and the resolved
 * task decides which of the two views is shown.
 */
export function marketViewLandingPage(_view: MarketViewPreferenceId): typeof MARKET_SHELL_PAGE_ID {
  return MARKET_SHELL_PAGE_ID;
}

/**
 * Child page the market primary should open, or `null` when the declared
 * default stands. Order: an explicit URL task wins (it needs the shell that
 * owns the task switcher), then the persisted per-user view.
 */
export function marketViewLandingPageCandidate(input: {
  task: MarketTask | null;
  persisted: MarketViewPreferenceId | null | undefined;
}): "market" | "network" | null {
  if (input.task) return MARKET_SHELL_PAGE_ID;
  if (isMarketViewPreferenceId(input.persisted)) {
    return marketViewLandingPage(input.persisted);
  }
  return null;
}

type StorageLike = Pick<Storage, "getItem" | "setItem">;

function defaultStorage(): StorageLike | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

export function isMarketViewPreferenceId(
  value: string | null | undefined,
): value is MarketViewPreferenceId {
  return MARKET_VIEW_PREFERENCE_IDS.includes(value as MarketViewPreferenceId);
}

/** A supported view, or the view a retired one reads as (`overview` → `board`), or null. */
function knownMarketViewPreference(value: unknown): MarketViewPreferenceId | null {
  if (typeof value !== "string") return null;
  if (isMarketViewPreferenceId(value)) return value;
  return Object.prototype.hasOwnProperty.call(LEGACY_MARKET_VIEW_PREFERENCES, value) ? LEGACY_MARKET_VIEW_PREFERENCES[value] : null;
}

export function normalizeMarketViewPreference(
  value: string | null | undefined,
  fallback: MarketViewPreferenceId = DEFAULT_MARKET_VIEW_PREFERENCE,
): MarketViewPreferenceId {
  return knownMarketViewPreference(value) ?? fallback;
}

/** Stable storage key for one principal; unknown identity is its own scope. */
export function marketViewPreferencePrincipalKey(
  principalId: string | null | undefined,
): string {
  const normalized = principalId?.trim();
  return normalized ? normalized : MARKET_VIEW_PREFERENCE_ANONYMOUS_PRINCIPAL;
}

/** The two separate task views are persistable; Board, the default, and `capacity` are not. */
export function marketViewPreferenceForTask(
  task: MarketTask,
): MarketViewPreferenceId | null {
  return MARKET_VIEW_TASKS.includes(task) && isMarketViewPreferenceId(task)
    ? task
    : null;
}

function storedPreferenceForPrincipal(
  record: Record<string, unknown>,
  principalKey: string,
): MarketViewPreferenceId | null {
  const entry = record[principalKey];
  if (typeof entry === "string") {
    return knownMarketViewPreference(entry);
  }
  // Tolerate an earlier object-shaped entry without trusting it.
  if (entry && typeof entry === "object") {
    const view = (entry as { view?: unknown; task?: unknown }).view ??
      (entry as { view?: unknown; task?: unknown }).task;
    return knownMarketViewPreference(view);
  }
  return null;
}

/**
 * Read the persisted view for one principal. Returns `null` when nothing valid
 * is stored - including unknown, legacy or malformed values - so callers fall
 * back to the numeric default instead of rendering an unsupported view.
 */
export function readMarketViewPreference(
  principalId: string | null | undefined,
  storage: StorageLike | null = defaultStorage(),
): MarketViewPreferenceId | null {
  if (!storage) return null;
  let raw: string | null = null;
  try {
    raw = storage.getItem(MARKET_VIEW_PREFERENCE_STORAGE_KEY);
  } catch {
    return null;
  }
  if (!raw) return null;
  let parsed: unknown = null;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof parsed === "string") {
    // Legacy single-value shape; only a supported (or retired, mapped) view is accepted.
    return knownMarketViewPreference(parsed);
  }
  if (!parsed || typeof parsed !== "object") return null;
  return storedPreferenceForPrincipal(
    parsed as Record<string, unknown>,
    marketViewPreferencePrincipalKey(principalId),
  );
}

/** Best-effort write for one principal; other principals' entries are kept. */
export function writeMarketViewPreference(
  principalId: string | null | undefined,
  view: MarketViewPreferenceId,
  storage: StorageLike | null = defaultStorage(),
): void {
  if (!storage) return;
  const principalKey = marketViewPreferencePrincipalKey(principalId);
  let record: Record<string, unknown> = {};
  try {
    const raw = storage.getItem(MARKET_VIEW_PREFERENCE_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as unknown;
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        record = { ...(parsed as Record<string, unknown>) };
      }
    }
  } catch {
    record = {};
  }
  record[principalKey] = normalizeMarketViewPreference(view);
  try {
    storage.setItem(MARKET_VIEW_PREFERENCE_STORAGE_KEY, JSON.stringify(record));
  } catch {
    // Persistence is best-effort; the URL and the numeric default stay
    // deterministic when storage is unavailable.
  }
}

/**
 * Resolve the landing task for the market primary.
 *
 * URL/workspace-derived tasks (including the `?workspace=network` deep link and a
 * retired `?task=overview`, which opens Operations → Gas days) always win over the
 * stored preference so deep links, history navigation and explicit opt-ins stay
 * authoritative.
 */
export function resolveMarketViewTask(input: {
  search: string;
  activeWorkspace: string;
  persisted: MarketViewPreferenceId | null | undefined;
}): MarketViewTaskResolution {
  const urlTask = marketTaskFromSearch(input.search);
  if (urlTask) return { task: urlTask, source: "url" };
  // The retired capacity page is Network's Capacity tab now.
  if (input.activeWorkspace === "network" || input.activeWorkspace === "capacity") return { task: "network", source: "url" };
  // Opportunities (key 1) always lands on its board (web client design): the views a person
  // could once choose as a landing (Prices, Network) are parked tasks reached from the board or
  // Ctrl K, so a stored choice no longer overrides the landing. It is still read and written, so
  // an older client on the same workstation keeps its behaviour.
  return { task: DEFAULT_MARKET_TASK, source: "default" };
}

/**
 * Page whose layout composes one market task.
 *
 * The map task is the map-first `network` page, and its whole layout is page-scoped in `app.css`
 * (`.workspace-network`, plus the `:not(.workspace-network)` defaults that hide the map stage);
 * `capacity` composes on its own page and the numeric and fused views on the market shell.
 */
export function marketTaskWorkspacePage(task: MarketTask): WorkspacePageId {
  if (task === "network") return "network";
  return MARKET_SHELL_PAGE_ID;
}

/**
 * Page whose layout belongs to the surface being displayed.
 *
 * Only the market primary renders more than one page from one URL page id, because its shell
 * resolves a task inside itself - so there, and there only, the layout page follows the task
 * rather than the page the URL named. Every other page keeps its own id.
 */
export function layoutWorkspacePage(input: {
  activeWorkspace: WorkspacePageId;
  task: MarketTask;
}): WorkspacePageId {
  if (primaryWorkspaceForPage(input.activeWorkspace).id !== "market") {
    return input.activeWorkspace;
  }
  return marketTaskWorkspacePage(input.task);
}
