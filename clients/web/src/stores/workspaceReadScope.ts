import type { CurrentUserDTO } from "../api/client";

/** Request composition only. Every request remains authorised by the backend. */
export function needsCommercialWorkspaceReads(user: CurrentUserDTO | null): boolean {
  if (user?.experience) return user.experience.commercial_capabilities.length > 0;
  // Compatibility with identity responses predating the experience projection.
  // ADMIN is an administration bundle; overlapping commercial roles still compose reads.
  if (!user) return true;
  const roles = user.roles?.length ? user.roles : [user.role];
  return roles.some((role) => role !== "ADMIN");
}

const COMMERCIAL_WORKSPACE_KEYS = new Set([
  "normalizedMarkets", "marketSpreads", "marketQuotes", "intradayOpportunities",
  "portfolioSnapshot", "fxRates", "routes", "routeCandidates", "tsoTariffs",
  "upstreamContracts", "monitoringAlerts", "monitoringSummary", "reviewDecisions",
  "marketContext", "reviewContext",
]);

/** Raw editable resource terms belong to scenario preparation. Reviewers read
 * persisted case evidence and portfolio projections instead of issuing this
 * governed preparation read. This is composition, never an authorization gate. */
export function workspaceReadNeeded(key: string, user: CurrentUserDTO | null): boolean {
  if (key === "reviewDecisions" && viewerOnly(user)) {
    // GET /api/review/decisions has the REVIEWER role floor: a VIEWER-only identity is refused,
    // and the refusal read as "some data failed to load" on every page of a fresh installation.
    return false;
  }
  if (key === "upstreamContracts" && Array.isArray(user?.permissions)) {
    return needsCommercialWorkspaceReads(user) && user.permissions.includes("scenario.create");
  }
  return !COMMERCIAL_WORKSPACE_KEYS.has(key) || needsCommercialWorkspaceReads(user);
}

/** An identity whose only role is VIEWER (composition only; the server decides access). */
function viewerOnly(user: CurrentUserDTO | null): boolean {
  const roles = Array.isArray(user?.roles) && user.roles.length > 0 ? user.roles : user?.role ? [user.role] : [];
  return roles.length > 0 && roles.every((role) => String(role).toUpperCase() === "VIEWER");
}

/**
 * While the live stream is up, the market lane re-reads the source list (`/sources`) when a
 * `sources` notice (or a reconnect) said it changed, and at least this often; while it is down,
 * with every market read. The quotes the lane re-reads on price notices do not change the source
 * list: re-reading it with each of them sent a 170 KB answer, computed from every observation
 * table, every two seconds per open board (2026-12-14).
 */
export const MARKET_SOURCES_SAFETY_MS = 60_000;

/** Whether a market read also reads the source list (see `MARKET_SOURCES_SAFETY_MS`). */
export function marketReadWantsSources(input: {
  due: boolean;
  live: boolean;
  nowMs: number;
  lastReadAtMs: number;
}): boolean {
  return input.due || !input.live || input.nowMs - input.lastReadAtMs >= MARKET_SOURCES_SAFETY_MS;
}

/**
 * The reads the visible page draws first: they start before the rest of the workspace batch
 * (which is bounded to a few reads at a time), so the page a reader is looking at fills first.
 */
const FIRST_READS: Record<string, readonly string[]> = {
  market: ["normalizedMarkets", "marketQuotes", "fxRates", "marketSpreads", "monitoringAlerts"],
  network: ["referenceNodes", "referenceEdges", "flows", "capacity", "storage", "lng", "tsoAccess"],
  capacity: ["capacity", "flows", "storage", "lng"],
  contracts: ["portfolioSnapshot", "upstreamContracts", "routes", "routeCandidates", "fxRates"],
  scenario: ["portfolioSnapshot", "upstreamContracts", "reviewDecisions"],
  review: ["reviewDecisions", "portfolioSnapshot"],
  sources: ["sources", "pipelineHealth"],
  runtime: ["runtimeDb", "runtimeDependencies", "pipelineHealth", "credentialProviders"],
  glossary: ["glossaryTerms"],
};

export function workspaceReadOrder(keys: readonly string[], search: string): string[] {
  const params = new URLSearchParams(search);
  const page = params.get("workspace") ?? "market";
  const task = params.get("task");
  const first = FIRST_READS[page === "market" && task === "network" ? "network" : page === "market" && task === "capacity" ? "capacity" : page] ?? [];
  const rank = (key: string) => {
    const index = first.indexOf(key);
    return index === -1 ? first.length : index;
  };
  return [...keys].sort((left, right) => rank(left) - rank(right));
}

/**
 * Whether to ask for the planning prefill (`GET /api/optimization/planning-inputs`): the handler
 * requires `scheduling.optimize`, so a reviewer or viewer is not sent a request the server will
 * refuse (review round 3, B12). Composition only; the server decides.
 */
export function canReadPlanningInputs(user: CurrentUserDTO | null | undefined): boolean {
  if (!user || !Array.isArray(user.permissions)) return true;
  return user.permissions.includes("scheduling.optimize");
}

/**
 * Whether to ask for the upstream contract terms (`/api/route-cost/upstream-contracts`, the
 * GOVERNED floor inside the commercial boundary): the same rule as the workspace batch's read.
 */
export function canReadUpstreamContracts(user: CurrentUserDTO | null | undefined): boolean {
  return workspaceReadNeeded("upstreamContracts", user ?? null);
}

/**
 * Whether to offer "New contract": saving one (`POST /api/route-cost/upstream-contracts`) is a
 * governed write whose handler requires `portfolio.write`; the server's own permission answer
 * (`currentUser.permissions`) decides what is offered.
 */
export function canCreateContract(user: CurrentUserDTO | null | undefined): boolean {
  if (!user || !Array.isArray(user.permissions)) return false;
  return needsCommercialWorkspaceReads(user) && user.permissions.includes("portfolio.write");
}

/**
 * A role that reads the desk but writes nothing on it (no `portfolio.write`, no
 * `gas_day.record`): the page says "Read-only for your role" once at its top (B12).
 */
export function readOnlyForRole(user: CurrentUserDTO | null | undefined): boolean {
  if (!user || !Array.isArray(user.permissions)) return false;
  return !user.permissions.includes("portfolio.write") && !user.permissions.includes("gas_day.record");
}
