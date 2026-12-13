export type WorkspacePageId =
  | "network"
  | "capacity"
  | "market"
  | "scenario"
  | "contracts"
  | "review"
  | "orders"
  | "sources"
  | "glossary"
  | "runtime"
  | "settings"
  | "manual"
  | "access"
  | "research";

export const workspacePageIds: WorkspacePageId[] = [
  "network",
  "capacity",
  "market",
  "scenario",
  "contracts",
  "review",
  "orders",
  "sources",
  "glossary",
  "runtime",
  "settings",
  "manual",
  "access",
  "research",
];

export const DEFAULT_WORKSPACE_PAGE_ID: WorkspacePageId = "market";

/**
 * Pages whose reads take the trading context (gas day, delivery product, hub focus). Only
 * these show the context controls in the top bar; on the others (administration, settings,
 * research, the manual) a gas day or a hub would change nothing, and showing them reads as a
 * filter that is not there (#35). The context itself is kept and returns with these pages.
 */
const TRADING_CONTEXT_PAGES: ReadonlySet<WorkspacePageId> = new Set([
  "market",
  "network",
  "capacity",
  "contracts",
  "orders",
  "scenario",
  "review",
]);

export function pageUsesTradingContext(page: WorkspacePageId): boolean {
  return TRADING_CONTEXT_PAGES.has(page);
}

export function isWorkspacePageId(value: string | null | undefined): value is WorkspacePageId {
  return workspacePageIds.includes(value as WorkspacePageId);
}

export function coerceWorkspacePageId(
  value: string | null | undefined,
  fallback: WorkspacePageId = DEFAULT_WORKSPACE_PAGE_ID,
): WorkspacePageId {
  return isWorkspacePageId(value) ? value : fallback;
}

/**
 * URL parameters that name an object on one page (#31): a selected source, an open contract,
 * a glossary term. They belong to that page and are cleared when another page opens, so a
 * stale id never selects something on the wrong page.
 */
export const PAGE_OBJECT_PARAMS: Partial<Record<WorkspacePageId, readonly string[]>> = {
  sources: ["source"],
  contracts: ["contract"],
  // The opportunity open beside the list (Deals → Opportunities).
  scenario: ["opportunity"],
  // The board's tenor once the user chose one (Prices); the Network panel's tab and the outage
  // it selects; the cargo whose plan is open on Cargoes.
  // The regas auction case open beside its list (Cargoes → Regas auctions).
  market: ["tenor", "panel", "outage", "cargo", "auction"],
  glossary: ["term"],
  // The alert or outage a situation report is about (Research → Reports).
  research: ["subject"],
};

/**
 * The selection context (the open decision case, route and resource): carried between the
 * pages that read it (the trading-context pages: Contracts writes `resource`, Decision and
 * Review read it, the Prices and Network views share it) and dropped on every other page, so
 * `?resource=...` set on Contracts no longer rides along into Analysis, Admin or Settings.
 */
export const SELECTION_CONTEXT_PARAMS: readonly string[] = ["case", "route", "resource"];

/**
 * Panel mode: the window shows one workspace task and no shell chrome (a pop-out on a second
 * monitor). The flag is this explicit URL parameter and nothing else: a window name or the fact
 * that a window was opened with `window.open` never hides the shell, so a pop-out the user
 * navigates by pasting an ordinary URL behaves as an ordinary window.
 */
export const PANEL_WINDOW_PARAM = "window";
export const PANEL_WINDOW_VALUE = "panel";

/** Whether a URL search asks for panel mode. */
export function isPanelWindowSearch(search: string): boolean {
  return new URLSearchParams(search).get(PANEL_WINDOW_PARAM) === PANEL_WINDOW_VALUE;
}

/** The search with the panel flag set (`panel` true) or removed (false); nothing else changes. */
export function panelWindowSearch(search: string, panel: boolean): string {
  const next = new URLSearchParams(search);
  if (panel) next.set(PANEL_WINDOW_PARAM, PANEL_WINDOW_VALUE);
  else next.delete(PANEL_WINDOW_PARAM);
  return next.toString();
}

/**
 * The search for a workspace page (and task). The panel flag is neither a page object nor
 * selection context, so it is carried as it stands: in-window task navigation keeps a panel a
 * panel, and the main window, which never has the flag, never gains it here. Only
 * `panelWindowSearch` and the pop-out functions set it, and only "Open full workspace" removes it.
 */
export function workspaceTaskSearch(
  search: string,
  page: WorkspacePageId,
  task?: string,
): string {
  const next = new URLSearchParams(search);
  const previous = next.get("workspace");
  if (previous !== page) {
    // A sub-view and object ids belong to the page they were chosen on.
    next.delete("view");
    for (const [owner, names] of Object.entries(PAGE_OBJECT_PARAMS)) {
      if (owner === page) continue;
      for (const name of names ?? []) next.delete(name);
    }
  }
  if (!pageUsesTradingContext(page)) {
    for (const name of SELECTION_CONTEXT_PARAMS) next.delete(name);
  }
  next.set("workspace", page);
  if (page === "scenario" || page === "review" || task) {
    // The scenario page with no task opens Review: its Scenario task left with CP-00.
    next.set("task", task ?? (page === "scenario" ? "review" : page));
  } else {
    next.delete("task");
  }
  return next.toString();
}
