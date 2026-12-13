/**
 * Three areas as the top-level navigation (web client design, revision 2): Opportunities,
 * Operations and Book, on keys 1, 2 and 3. Five secondary pages sit in the account menu and
 * Ctrl K: Contracts and Analysis (declared here as secondary modes, so they keep a title and a
 * task row), Settings, Help and Administration (utility pages, `productNavigation.ts`). At most
 * two levels: an area, then its tabs. A screen that no longer earns a tab is parked: it keeps its
 * address, Ctrl K finds it, and it opens with a way back to its area instead of a tab.
 *
 * A mode is a row of tasks. A task names the technical page that renders it and, where that page
 * has several, the page's own task: the URL stays the page's address (`?workspace=<page>&task=`),
 * so every link, test and bookmark that worked before keeps working, and the area is derived from
 * where the user is. Earlier mode ids (`desk`, `deals`, `research`) still resolve through the
 * redirects below.
 *
 * Presentation only. Whether a mode or task is offered follows the caller's identity (a task the
 * role cannot use is absent, never an error); the backend authorises every request whatever the
 * shell shows. A work mode or persona never grants authority.
 */
import { needsCommercialWorkspaceReads } from "../../stores/workspaceReadScope.ts";
import type { CurrentUserDTO } from "../../api/client.ts";
import { isWorkspacePageId, type WorkspacePageId } from "../../workspaceNavigation.ts";
import { marketTaskFromLocation } from "../model/marketCockpitModel.ts";
import { decisionTaskFromLocation, portfolioTaskFromLocation } from "../model/commercialWorkflowModel.ts";

export const MODE_IDS = ["opportunities", "operations", "book", "contracts", "analysis"] as const;
export type ModeId = (typeof MODE_IDS)[number];
/** The three areas of the top bar, in key order (1, 2, 3). */
export const AREA_IDS = ["opportunities", "operations", "book"] as const satisfies readonly ModeId[];
/** Mode ids of the earlier navigation, still accepted in `?mode=` and `?workspace=` links. */
export const LEGACY_MODE_IDS = ["desk", "deals", "research"] as const;

/** The three fields of the trader context a panel window's header can print. */
export type ContextField = "gasDay" | "product" | "hub";
export const CONTEXT_FIELDS: readonly ContextField[] = ["gasDay", "product", "hub"];

/**
 * What a task says about the trader context, so a panel window's header prints only what the page
 * does not already show ("one number, one place"). Required on every task: a task that forgets it
 * fails to compile, and `tests/panelContextDeclaration.test.ts` checks each declaration against
 * the fields.
 * - `shows`: the page renders the field itself (a control or text); the header leaves it out.
 * - `ignores`: the page reads no such field, so printing it would read as a filter that is not
 *   there; the header leaves it out as well.
 * Whatever is in neither list is printed by the header, as text.
 */
export interface PanelContextDeclaration {
  readonly shows: readonly ContextField[];
  readonly ignores: readonly ContextField[];
}

const ALL_FIELDS: readonly ContextField[] = ["gasDay", "product", "hub"];
const NO_FIELDS: readonly ContextField[] = [];
/** The page's own summary line carries gas day, product and hub (Position, Deals tasks, Review). */
const CONTEXT_SUMMARY: PanelContextDeclaration = { shows: ALL_FIELDS, ignores: NO_FIELDS };
/** A page that reads nothing from the trading context. */
const CONTEXT_UNUSED: PanelContextDeclaration = { shows: NO_FIELDS, ignores: ALL_FIELDS };
/** The page shows none of it and reads it: the header prints all three. */
const CONTEXT_IN_HEADER: PanelContextDeclaration = { shows: NO_FIELDS, ignores: NO_FIELDS };

/** The fields a panel header prints for a task: the three minus what the page shows or ignores. */
export function panelContextFields(declaration: PanelContextDeclaration): ContextField[] {
  return CONTEXT_FIELDS.filter((field) => !declaration.shows.includes(field) && !declaration.ignores.includes(field));
}

export interface ModeTask {
  /** Stable id within the mode (`prices`, `limits`). */
  readonly id: string;
  readonly labelKey: string;
  /** A shorter name for the phone's task row (the full name stays the accessible name). */
  readonly shortLabelKey?: string;
  /** The page that renders the task. */
  readonly page: WorkspacePageId;
  /** The page's own task (`task=`), when the page has several. */
  readonly pageTask?: string;
  /** Other page tasks the same mode task shows (kept as deep links). */
  readonly alsoPageTasks?: readonly string[];
  /** Additional `(page, pageTask)` pairs this task answers for. */
  readonly alsoLocations?: readonly { readonly page: WorkspacePageId; readonly pageTask: string }[];
  /** Older page ids that land on this task (kept as deep links). */
  readonly alsoPages?: readonly WorkspacePageId[];
  /** Permissions any one of which makes the task usable; none listed: any commercial identity. */
  readonly permissions?: readonly string[];
  /** Earlier names the palette still finds (translation keys of the old labels). */
  readonly aliasKeys?: readonly string[];
  /**
   * Parked: not a tab. The screen keeps its address and Ctrl K finds it; it opens with a way
   * back to its area (design: "nothing reachable becomes unreachable").
   */
  readonly parked?: boolean;
  /** What this task shows of the trader context itself (see `PanelContextDeclaration`). */
  readonly panelContext: PanelContextDeclaration;
}

export interface ProductMode {
  readonly id: ModeId;
  readonly labelKey: string;
  readonly descriptionKey: string;
  readonly tasks: readonly ModeTask[];
  /** Earlier area names the palette still finds. */
  readonly aliasKeys: readonly string[];
  /** A secondary page (account menu and Ctrl K), not an area of the top bar. */
  readonly secondary?: boolean;
}

export const PRODUCT_MODES: readonly ProductMode[] = [
  {
    id: "opportunities",
    labelKey: "nav.area.opportunities",
    descriptionKey: "nav.area.opportunities.description",
    aliasKeys: ["nav.mode.desk", "nav.primary.market", "nav.mode.deals", "nav.primary.decision"],
    tasks: [
      // One screen: prices, spreads net of transport, the ranked opportunities with slot
      // auctions and cargo quotes, deadlines and fundamentals. Detail opens in drawers.
      {
        id: "board",
        labelKey: "nav.area.opportunities",
        page: "market",
        pageTask: "board",
        panelContext: CONTEXT_UNUSED,
        permissions: ["market.read"],
        aliasKeys: ["nav.mode.desk.board", "nav.mode.desk.board.alias", "nav.market"],
      },
      // A slot auction or cargo quote opens as its case (Quote, Netback, Outcome) from the list.
      { id: "auctions", labelKey: "nav.area.opportunities.auction", page: "market", pageTask: "auctions", panelContext: CONTEXT_UNUSED, parked: true, permissions: ["market.read", "portfolio.read"], aliasKeys: ["regas.alias", "nav.mode.desk.cargoes"] },
      { id: "netback", labelKey: "nav.area.opportunities.netback", page: "market", pageTask: "netback", panelContext: CONTEXT_UNUSED, parked: true, permissions: ["market.read", "portfolio.read"], aliasKeys: ["nav.mode.research.cargo", "lng.cargo.alias_plan"] },
      // Prices: a contract's ladder and curve open in the contract drawer; the full terminal stays parked.
      { id: "prices", labelKey: "nav.area.opportunities.prices", page: "market", pageTask: "curves", panelContext: CONTEXT_SUMMARY, parked: true, permissions: ["market.read"], aliasKeys: ["nav.mode.desk.prices", "market.task.curves"] },
      // The map opens from an outage (and Ctrl K "map"); its page addresses stay.
      { id: "network", labelKey: "nav.area.opportunities.map", page: "market", pageTask: "network", panelContext: { shows: ["gasDay"], ignores: ["product"] }, alsoPages: ["network", "capacity"], parked: true, permissions: ["market.read"], aliasKeys: ["nav.mode.desk.network", "nav.network", "nav.mode.desk.events", "market.task.capacity", "nav.capacity"] },
      { id: "all", labelKey: "nav.area.opportunities.all", page: "scenario", pageTask: "opportunities", panelContext: CONTEXT_SUMMARY, parked: true, permissions: ["portfolio.read"], aliasKeys: ["nav.mode.deals.opportunities", "decision.task.opportunities", "nav.mode.deals.evaluate"] },
    ],
  },
  {
    id: "operations",
    labelKey: "nav.area.operations",
    descriptionKey: "nav.area.operations.description",
    aliasKeys: ["nav.mode.book.scheduling"],
    tasks: [
      // One screen (stage 2): every physical flow on one rolling timeline, the balance per hub,
      // the deadlines and the instruction sheet. The earlier screens are parked: Ctrl K finds
      // them and they open with the way back to Operations.
      // Gas days replaced Today ("My gas day", owner 2026-12-04): its old names find this page.
      { id: "gasday", labelKey: "nav.area.operations.gasday", page: "market", pageTask: "operations", panelContext: { shows: ["gasDay", "hub"], ignores: ["product"] }, permissions: ["portfolio.read"], aliasKeys: ["ops.alias.timeline", "ops.alias.sheet", "nav.mode.desk.today", "market.task.overview"] },
      { id: "delivery", labelKey: "nav.area.operations.delivery", page: "contracts", pageTask: "delivery", panelContext: CONTEXT_UNUSED, parked: true, permissions: ["portfolio.read"], aliasKeys: ["nav.mode.book.delivery"] },
      { id: "nominations", labelKey: "nav.area.operations.nominations", page: "scenario", pageTask: "nomination", panelContext: CONTEXT_SUMMARY, parked: true, permissions: ["portfolio.read", "scenario.create"], aliasKeys: ["decision.task.nomination", "nav.mode.book.nominations", "nav.mode.book.planning"] },
      // On demand: the desk holds no storage and no cargoes today.
      { id: "storage", labelKey: "nav.area.operations.storage", page: "scenario", pageTask: "dispatch", panelContext: CONTEXT_SUMMARY, parked: true, permissions: ["portfolio.read", "scenario.create"], aliasKeys: ["decision.task.dispatch", "nav.mode.book.storage"] },
      { id: "cargoes", labelKey: "nav.area.operations.cargoes", page: "market", pageTask: "cargoes", panelContext: { shows: NO_FIELDS, ignores: ["product", "hub"] }, parked: true, permissions: ["market.read", "portfolio.read"], aliasKeys: ["nav.mode.desk.cargoes", "lng.cargo.alias_vessels"] },
    ],
  },
  {
    id: "book",
    labelKey: "nav.area.book",
    descriptionKey: "nav.area.book.description",
    aliasKeys: ["nav.mode.book", "nav.primary.portfolio"],
    tasks: [
      { id: "position", labelKey: "nav.area.book.position", page: "contracts", pageTask: "overview", panelContext: CONTEXT_SUMMARY, permissions: ["portfolio.read"], aliasKeys: ["nav.mode.book.position", "portfolio.task.overview", "nav.primary.portfolio"] },
      // Limits carries the hedge approvals, the books and the P&L snapshots; `orders` lands here.
      { id: "limits", labelKey: "nav.area.book.limits", shortLabelKey: "nav.mode.book.limits.short", page: "contracts", pageTask: "exposure", panelContext: CONTEXT_UNUSED, alsoPages: ["orders"], permissions: ["portfolio.read"], aliasKeys: ["nav.mode.book.limits", "portfolio.task.exposure", "nav.orders"] },
      // Every trade the moment it is done, with its ETRM state (D44): screen trades
      // from the feeds and files, a phone trade recorded once and its ETRM ticket, the trader,
      // book and decision of each. The blotter's earlier names find it.
      { id: "trades", labelKey: "nav.area.book.trades", page: "contracts", pageTask: "trades", panelContext: CONTEXT_UNUSED, permissions: ["portfolio.read"], aliasKeys: ["nav.mode.book.blotter", "deals.alias_etrm", "deals.alias_phone"] },
      // The close against the ETRM's bookings: bookings taken, open differences, the close note,
      // the day's P&L and the daily pack. It links to Trades for the trades themselves.
      { id: "close", labelKey: "nav.area.book.close", page: "contracts", pageTask: "deals", panelContext: CONTEXT_IN_HEADER, permissions: ["portfolio.read"], aliasKeys: ["portfolio.task.deals", "deals.alias_eod"] },
      // Decision cases left the navigation; Ctrl K "decision cases" still opens them.
      { id: "review", labelKey: "nav.area.book.review", page: "scenario", pageTask: "review", panelContext: CONTEXT_SUMMARY, alsoPages: ["review"], parked: true, permissions: ["review.read", "review.record"], aliasKeys: ["nav.mode.deals.review", "decision.task.review", "nav.review"] },
    ],
  },
  {
    id: "contracts",
    secondary: true,
    labelKey: "nav.area.contracts",
    descriptionKey: "nav.area.contracts.description",
    aliasKeys: ["nav.mode.deals.contracts", "nav.contracts"],
    tasks: [
      { id: "contracts", labelKey: "nav.area.contracts", page: "contracts", pageTask: "resources", panelContext: CONTEXT_IN_HEADER, permissions: ["portfolio.read"], aliasKeys: ["portfolio.task.resources", "nav.contracts"] },
    ],
  },
  {
    id: "analysis",
    secondary: true,
    labelKey: "nav.area.analysis",
    descriptionKey: "nav.area.analysis.description",
    aliasKeys: ["nav.mode.research", "nav.primary.strategy"],
    tasks: [
      { id: "fundamentals", labelKey: "nav.mode.research.fundamentals", page: "research", pageTask: "fundamentals", panelContext: CONTEXT_UNUSED, permissions: ["market.read"] },
      { id: "spreads", labelKey: "nav.mode.research.spreads", page: "research", pageTask: "spreads", panelContext: CONTEXT_UNUSED, permissions: ["market.read"] },
      { id: "reports", labelKey: "nav.mode.research.reports", page: "research", pageTask: "reports", panelContext: CONTEXT_UNUSED, permissions: ["market.read"], aliasKeys: ["nav.research"] },
    ],
  },
];

const modeById = new Map<ModeId, ProductMode>(PRODUCT_MODES.map((mode) => [mode.id, mode]));

export function isModeId(value: string | null | undefined): value is ModeId {
  return modeById.has(value as ModeId);
}

export function productMode(id: ModeId): ProductMode {
  const mode = modeById.get(id);
  if (!mode) throw new Error(`Unknown mode '${id}'.`);
  return mode;
}

/** Pages that belong to a mode (every other page is a utility: help, settings, administration). */
export function isModePage(page: WorkspacePageId): boolean {
  return PRODUCT_MODES.some((mode) =>
    mode.tasks.some(
      (task) =>
        task.page === page ||
        task.alsoPages?.includes(page) ||
        task.alsoLocations?.some((loc) => loc.page === page),
    ),
  );
}

/** The page's own task for a location, for pages that have several. */
export function pageTaskFromLocation(page: WorkspacePageId, search: string): string | undefined {
  if (page === "market" || page === "network" || page === "capacity") return marketTaskFromLocation(search, page);
  if (page === "contracts" || page === "orders") {
    return portfolioTaskFromLocation(page === "orders" ? withWorkspace(search, "orders") : search);
  }
  if (page === "research") {
    // Fundamentals is the page's first task; Spreads and Reports are named in the URL.
    const task = new URLSearchParams(search).get("task");
    return task === "reports" || task === "spreads" ? task : "fundamentals";
  }
  if (page === "scenario" || page === "review") {
    return decisionTaskFromLocation(page === "review" ? withWorkspace(search, "review") : search);
  }
  return undefined;
}

function withWorkspace(search: string, page: string): string {
  const next = new URLSearchParams(search);
  next.set("workspace", page);
  return next.toString();
}

export interface ModeLocation {
  mode: ProductMode;
  task: ModeTask;
}

/** The mode and task a page (and its own task) belongs to; null for a utility page. */
export function modeLocationFor(page: WorkspacePageId, pageTask?: string): ModeLocation | null {
  for (const mode of PRODUCT_MODES) {
    for (const task of mode.tasks) {
      if (
        pageTask !== undefined &&
        task.alsoLocations?.some((loc) => loc.page === page && loc.pageTask === pageTask)
      ) {
        return { mode, task };
      }
      const onPage = task.page === page || task.alsoPages?.includes(page);
      if (!onPage) continue;
      // A legacy page id (network, capacity, review, orders) is the task itself.
      if (
        task.alsoPages?.includes(page) ||
        task.pageTask === undefined ||
        task.pageTask === pageTask ||
        (pageTask !== undefined && task.alsoPageTasks?.includes(pageTask))
      ) return { mode, task };
    }
  }
  // A page whose own task is unknown here (a stale value): its mode's first task on that page.
  for (const mode of PRODUCT_MODES) {
    const task = mode.tasks.find((item) => item.page === page);
    if (task) return { mode, task };
  }
  return null;
}

/** The mode location of a URL. */
export function modeLocationFromSearch(page: WorkspacePageId, search: string): ModeLocation | null {
  return modeLocationFor(page, pageTaskFromLocation(page, search));
}

/* ------------------------------------------------------------------ visibility */

/**
 * Whether the caller's identity can use a task. An identity without a commercial role (a platform
 * administrator) sees no mode; otherwise a task listing permissions needs one of them. An identity
 * that reports no permission list (an older server) is offered everything it could before.
 */
export function modeTaskVisible(task: ModeTask, user: CurrentUserDTO | null | undefined): boolean {
  if (!user) return true;
  if (!needsCommercialWorkspaceReads(user)) return false;
  if (!Array.isArray(user.permissions) || !task.permissions?.length) return true;
  return task.permissions.some((permission) => user.permissions.includes(permission));
}

/**
 * The pages of the person's workspace (`<mode>.<task>` and administration page ids), in their
 * order, as the server resolved them (`CurrentUserDTO.workspace`: their own choice, else their
 * job's default, else the Board); null from an older server, which keeps the built-in tabs.
 */
export function workspacePlaceIds(user: CurrentUserDTO | null | undefined): readonly string[] | null {
  const places = user?.workspace?.places;
  return Array.isArray(places) && places.length > 0 ? places : null;
}

/**
 * A mode laid out by the person's workspace: its workspace pages are its tabs, in workspace
 * order; every other task is parked (no tab, still found with Ctrl K and from links, opening with
 * the way back to its area). Presentation only.
 */
function arrangeByWorkspace(mode: ProductMode, places: readonly string[]): ProductMode {
  const rank = (task: ModeTask) => places.indexOf(`${mode.id}.${task.id}`);
  const tabs = mode.tasks
    .filter((task) => rank(task) >= 0)
    .sort((a, b) => rank(a) - rank(b))
    .map((task) => (task.parked ? { ...task, parked: false } : task));
  const rest = mode.tasks.filter((task) => rank(task) < 0).map((task) => (task.parked ? task : { ...task, parked: true }));
  return { ...mode, tasks: [...tabs, ...rest] };
}

/**
 * The modes the caller is offered, each with only the tasks it can use; empty modes are absent.
 * With a workspace, each mode's tabs are the person's workspace pages in their order.
 */
export function visibleModes(user: CurrentUserDTO | null | undefined): ProductMode[] {
  const modes = PRODUCT_MODES.map((mode) => ({ ...mode, tasks: mode.tasks.filter((task) => modeTaskVisible(task, user)) })).filter(
    (mode) => mode.tasks.length > 0,
  );
  const places = workspacePlaceIds(user);
  return places ? modes.map((mode) => arrangeByWorkspace(mode, places)) : modes;
}

/** Where a mode opens: its first tab the caller can use (a parked screen only when nothing else is). */
export function modeLanding(mode: ModeId, user: CurrentUserDTO | null | undefined): ModeTask | null {
  const tasks = visibleModes(user).find((item) => item.id === mode)?.tasks ?? [];
  return tasks.find((task) => !task.parked) ?? tasks[0] ?? null;
}

/**
 * The areas of the top bar the caller is offered. Without a workspace: the three areas in key
 * order. With one: every mode holding a workspace page (Contracts and Analysis too, when the
 * person put one of their pages in it), in the order of its first page. Keys 1, 2 and 3 still
 * open Opportunities, Operations and Book, wherever they sit.
 */
export function visibleAreas(user: CurrentUserDTO | null | undefined): ProductMode[] {
  const modes = visibleModes(user);
  const places = workspacePlaceIds(user);
  if (!places) return modes.filter((mode) => !mode.secondary);
  const first = (mode: ProductMode) => places.findIndex((place) => place.startsWith(`${mode.id}.`));
  return modes
    .filter((mode) => mode.tasks.some((task) => !task.parked))
    .sort((a, b) => first(a) - first(b));
}

/** The tabs of a mode: its tasks that are not parked. */
export function modeTabs(mode: ProductMode): ModeTask[] {
  return mode.tasks.filter((task) => !task.parked);
}

/**
 * Where a parked screen's back crumb goes: the area's first tab among the tasks this person is
 * offered (`mode` as `visibleModes` returns it), or null when none is offered (no crumb).
 */
export function parkedBackTarget(mode: Pick<ProductMode, "tasks">): ModeTask | null {
  return mode.tasks.find((task) => !task.parked) ?? null;
}

/* ------------------------------------------------------------------ redirects */

/**
 * Addresses that no longer name a page, and where they now land. The old area ids (Market,
 * Portfolio, Decision Center, Help & Settings, Administration), the new mode ids, and task names
 * that were once used as page ids. A page id itself never redirects: `?workspace=<page>` stays
 * that page's address.
 */
const AREA_REDIRECTS: Readonly<Record<string, { page: WorkspacePageId; task?: string }>> = {
  // Old top-level areas.
  portfolio: { page: "contracts", task: "overview" },
  // Decision Center: its Evaluate task is gone (CP-00); Review is what remains of it in Deals.
  decision: { page: "scenario", task: "review" },
  system: { page: "manual" },
  administration: { page: "sources" },
  // Task names once used as page ids.
  // Optimise left with CP-00: its old page id lands on Opportunities (type R, CP-14).
  optimize: { page: "scenario", task: "opportunities" },
  nomination: { page: "scenario", task: "nomination" },
  dispatch: { page: "scenario", task: "dispatch" },
  exposure: { page: "contracts", task: "exposure" },
  // Pages removed by the second product design (L1): the nearest surviving task.
  strategy: { page: "research", task: "spreads" },
  agents: { page: "research", task: "reports" },
};

/**
 * Tasks of a surviving page that were removed (section I.1, B.8), and where their links now
 * land: Deals → Evaluate and Optimise and Routes & netback land on Deals → Opportunities;
 * Research → Data lands on Reports; Today lands on Operations → Gas days.
 */
const TASK_REDIRECTS: Readonly<Record<string, { page: WorkspacePageId; task?: string }>> = {
  "scenario:scenario": { page: "scenario", task: "opportunities" },
  "scenario:optimize": { page: "scenario", task: "opportunities" },
  "contracts:routes": { page: "scenario", task: "opportunities" },
  "research:cargo": { page: "market", task: "netback" },
  // Today ("My gas day") was replaced by Operations → Gas days (owner, 2026-12-04).
  "market:overview": { page: "market", task: "operations" },
  "research:datasets": { page: "research", task: "reports" },
  "research:products": { page: "research", task: "reports" },
  "research:features": { page: "research", task: "reports" },
  "research:targets": { page: "research", task: "reports" },
};

/**
 * Mode task ids that a `?mode=` link may still carry after consolidation merged or removed them:
 * consolidated views keep their own page task; removed tasks land on the nearest surviving one.
 */
const RETIRED_MODE_TASKS: Readonly<Record<string, { page: WorkspacePageId; task?: string }>> = {
  // The earlier modes' tasks (Desk, Deals, Book, Research before the three areas).
  "desk:board": { page: "market", task: "board" },
  "desk:network": { page: "market", task: "network" },
  "desk:cargoes": { page: "market", task: "cargoes" },
  "desk:events": { page: "market", task: "network" },
  "deals:opportunities": { page: "scenario", task: "opportunities" },
  "deals:contracts": { page: "contracts", task: "resources" },
  "deals:review": { page: "scenario", task: "review" },
  // The blotter moved from Close to Trades (rule 9: one home for the day's trades).
  "book:blotter": { page: "contracts", task: "trades" },
  "book:scheduling": { page: "contracts", task: "delivery" },
  "research:fundamentals": { page: "research", task: "fundamentals" },
  "research:spreads": { page: "research", task: "spreads" },
  "research:reports": { page: "research", task: "reports" },
  "desk:today": { page: "market", task: "operations" },
  "desk:prices": { page: "market", task: "curves" },
  "book:delivery": { page: "contracts", task: "delivery" },
  "book:planning": { page: "scenario", task: "nomination" },
  "book:nominations": { page: "scenario", task: "nomination" },
  "book:storage": { page: "scenario", task: "dispatch" },
  "deals:evaluate": { page: "scenario", task: "opportunities" },
  "deals:optimise": { page: "scenario", task: "opportunities" },
  "deals:routes": { page: "scenario", task: "opportunities" },
  "research:cargo": { page: "market", task: "netback" },
  "research:strategies": { page: "research", task: "spreads" },
  "research:data": { page: "research", task: "reports" },
  "research:assistant": { page: "research", task: "reports" },
};

/** Where an earlier mode opened when a link names no task. */
const LEGACY_MODE_LANDING: Readonly<Record<string, { page: WorkspacePageId; task?: string }>> = {
  desk: { page: "market", task: "board" },
  deals: { page: "scenario", task: "opportunities" },
  research: { page: "research", task: "fundamentals" },
};

function isLegacyModeId(value: string | null): value is (typeof LEGACY_MODE_IDS)[number] {
  return (LEGACY_MODE_IDS as readonly string[]).includes(value ?? "");
}

function landingOf(modeId: string, taskId: string | null): { page: WorkspacePageId; task?: string } | null {
  const retired = RETIRED_MODE_TASKS[`${modeId}:${taskId}`];
  if (retired) return retired;
  if (isLegacyModeId(modeId)) return LEGACY_MODE_LANDING[modeId];
  if (!isModeId(modeId)) return null;
  const mode = productMode(modeId);
  const task = mode.tasks.find((item) => item.id === taskId) ?? mode.tasks.find((item) => !item.parked) ?? mode.tasks[0];
  return { page: task.page, task: task.pageTask };
}

/** The page address of a mode task, under its current or an earlier mode id (`desk.prices`). */
export function modeTaskAddress(modeId: string, taskId: string): { page: WorkspacePageId; task?: string } | null {
  return landingOf(modeId, taskId);
}

/**
 * The canonical search for a URL that names an old area or a mode (`?workspace=decision`,
 * `?workspace=book&task=limits`, `?mode=deals&task=review`), or null when the URL is already a
 * page address. Other parameters (gas day, hub, a selected object) are kept.
 */
export function redirectSearch(search: string): string | null {
  const params = new URLSearchParams(search);
  const workspace = params.get("workspace");
  const modeParam = params.get("mode");
  let target: { page: WorkspacePageId; task?: string } | null = null;
  if (modeParam !== null) {
    target = landingOf(modeParam, params.get("task"));
    params.delete("mode");
    if (!target) {
      // An unknown mode is dropped; the page address (if any) stands.
      return params.toString() === new URLSearchParams(search).toString() ? null : params.toString();
    }
  } else if (workspace && !isWorkspacePageId(workspace)) {
    if (isModeId(workspace) || isLegacyModeId(workspace)) target = landingOf(workspace, params.get("task"));
    else if (AREA_REDIRECTS[workspace]) target = AREA_REDIRECTS[workspace];
  } else if (workspace) {
    // A removed task of a surviving page (`?workspace=scenario&task=optimize`), or a removed
    // view (`?workspace=research&view=datasets`). A bare page address never redirects: the
    // scenario page with no task opens Review (its default since CP-00).
    const task = params.get("task") ?? params.get("view");
    if (task && TASK_REDIRECTS[`${workspace}:${task}`]) {
      target = TASK_REDIRECTS[`${workspace}:${task}`];
      params.delete("view");
    }
  }
  if (!target) return null;
  // The page address first, then whatever context the link carried.
  const next = new URLSearchParams();
  next.set("workspace", target.page);
  if (target.task) next.set("task", target.task);
  for (const [name, value] of params) {
    if (name !== "workspace" && name !== "task" && name !== "mode") next.append(name, value);
  }
  return next.toString();
}

/** Every old address the redirect table knows, for tests and the user manual. */
export function legacyAddresses(): string[] {
  return Object.keys(AREA_REDIRECTS);
}

/** Removed tasks of surviving pages, as `page:task`, for tests and the user manual. */
export function retiredTaskAddresses(): string[] {
  return Object.keys(TASK_REDIRECTS);
}

/* ------------------------------------------------------------------ shortcuts */

/**
 * Ctrl+Shift+1 … 6 (⌘ on a Mac), and the bare keys 1, 2, 3 outside a text field: the three
 * areas in order, then Contracts, Analysis and Settings (the design's G C, G A, G S go to the
 * same three). The palette shows the same binding from this list.
 */
export const NAVIGATION_SHORTCUT_COMMANDS = [
  "navigate.mode.opportunities",
  "navigate.mode.operations",
  "navigate.mode.book",
  "navigate.mode.contracts",
  "navigate.mode.analysis",
  "navigate.page.settings",
] as const;

/** The design's two-key moves (G then a letter), to the secondary pages. */
export const GO_TO_SHORTCUTS: Readonly<Record<string, string>> = {
  c: "navigate.mode.contracts",
  a: "navigate.mode.analysis",
  s: "navigate.page.settings",
  h: "navigate.page.manual",
};
