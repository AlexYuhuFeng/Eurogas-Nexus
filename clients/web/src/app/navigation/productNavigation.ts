import type { WorkspacePageId } from "@/workspaceNavigation";

export type PrimaryWorkspaceId =
  | "market"
  | "portfolio"
  | "strategy"
  | "decision"
  | "system"
  | "administration";

export interface PrimaryWorkspace {
  id: PrimaryWorkspaceId;
  labelKey: string;
  descriptionKey: string;
  pages: WorkspacePageId[];
  defaultPage: WorkspacePageId;
  /**
   * Architecture V2 control-plane boundary (the V2 identity and access design
   * section 8): administration is a distinct product surface, not a business
   * workspace. The shell hides it for an identity without an administration
   * capability and refuses a deep link into it; the backend authorises every
   * request independently.
   */
  controlPlane?: boolean;
  /**
   * Business data surface: prices, positions, contracts, strategies, decisions. A platform
   * administrator without a commercial role (separation of duties) is not offered it and a
   * deep link sends them to their own surface; the backend refuses its reads regardless.
   */
  commercial?: boolean;
}

export const primaryWorkspaces: PrimaryWorkspace[] = [
  {
    id: "market",
    commercial: true,
    labelKey: "nav.primary.market",
    descriptionKey: "nav.primary.market.description",
    // Prices first: an experienced trader opens the desk to the hub board, not a map.
    pages: ["market", "network", "capacity"],
    defaultPage: "market",
  },
  {
    id: "portfolio",
    commercial: true,
    labelKey: "nav.primary.portfolio",
    descriptionKey: "nav.primary.portfolio.description",
    pages: ["contracts", "orders"],
    defaultPage: "contracts",
  },
  {
    id: "strategy",
    commercial: true,
    labelKey: "nav.primary.strategy",
    descriptionKey: "nav.primary.strategy.description",
    // Research: the strategy laboratory, the data builder
    // and the assistant workspace were removed; Reports stays, and Spreads, Fundamentals and
    // Cargo & netback are tasks of this one page.
    pages: ["research"],
    defaultPage: "research",
  },
  {
    id: "decision",
    commercial: true,
    labelKey: "nav.primary.decision",
    descriptionKey: "nav.primary.decision.description",
    pages: ["scenario", "review"],
    defaultPage: "scenario",
  },
  {
    id: "system",
    labelKey: "nav.primary.system",
    descriptionKey: "nav.primary.system.description",
    // Personal preferences and help, reachable from every page (#30): no business data here.
    pages: ["settings", "manual", "glossary"],
    defaultPage: "manual",
  },
  {
    id: "administration",
    labelKey: "nav.primary.administration",
    descriptionKey: "nav.primary.administration.description",
    pages: ["sources", "runtime", "access"],
    defaultPage: "sources",
    controlPlane: true,
  },
];

const primaryByPage = new Map<WorkspacePageId, PrimaryWorkspace>(
  primaryWorkspaces.flatMap((primary) =>
    primary.pages.map((page) => [page, primary] as const),
  ),
);

const primaryById = new Map<PrimaryWorkspaceId, PrimaryWorkspace>(
  primaryWorkspaces.map((primary) => [primary.id, primary]),
);

export function primaryWorkspaceForPage(
  page: WorkspacePageId,
): PrimaryWorkspace {
  const primary = primaryByPage.get(page);
  if (!primary) throw new Error(`No primary workspace owns technical page '${page}'.`);
  return primary;
}

export function primaryWorkspaceForId(
  value: string | null | undefined,
): PrimaryWorkspace | undefined {
  if (!value) return undefined;
  return primaryById.get(value as PrimaryWorkspaceId);
}

export function isPrimaryWorkspaceId(
  value: string | null | undefined,
): value is PrimaryWorkspaceId {
  return primaryWorkspaceForId(value) !== undefined;
}

export function defaultWorkspacePageForPrimary(
  primary: PrimaryWorkspaceId | PrimaryWorkspace,
): WorkspacePageId {
  const workspace =
    typeof primary === "string" ? primaryById.get(primary) : primary;
  if (!workspace) throw new Error(`Unknown primary workspace '${String(primary)}'.`);
  return workspace.defaultPage;
}

/** Whether a page belongs to the control plane rather than the business workspace. */
export function isControlPlanePage(page: WorkspacePageId): boolean {
  return primaryWorkspaceForPage(page).controlPlane === true;
}

/** Whether a page shows business data (see `PrimaryWorkspace.commercial`). */
export function isCommercialPage(page: WorkspacePageId): boolean {
  return primaryWorkspaceForPage(page).commercial === true;
}

/** The control-plane primaries. There is one today; the helper keeps it declarative. */
export function controlPlanePrimaries(): PrimaryWorkspace[] {
  return primaryWorkspaces.filter((primary) => primary.controlPlane === true);
}
