/**
 * Role composition registry.
 *
 * One product, role-tuned defaults. The first declared job function picks a composition:
 *
 * - per page, each panel's default state (`open`, `folded` or `hidden`);
 * - the audience of the situational strip under the top bar (§5): which rule decides what may
 *   appear there for this person.
 *
 * Rules, each unit tested (`tests/roleComposition.test.ts`):
 *
 * 1. **Composition, never authority.** What is shown is the registry AND the permission: a panel
 *    the role may not read is `hidden` whatever the registry says. The registry can only narrow.
 *    `ROLE_COMPOSITION_GRANTS_AUTHORITY` is false, like `WORK_MODE_GRANTS_AUTHORITY`.
 * 2. **Several job functions:** the first declared one the role supports sets the defaults.
 *    "View as" chooses among the person's own declared functions only (presentation).
 * 3. **No job function declared:** the composition follows the permissions (ANALYST → trader,
 *    REVIEWER → reviewer, VIEWER → read-only desk head, administration without a commercial
 *    role → platform).
 *
 * Where a person lands and which pages are their tabs is not decided here: the server holds the
 * one landing table (job defaults, `security/workspace.py`) and each person can change their own
 * workspace (`app/navigation/workspacePlaces.ts`, Settings › My workspace).
 *
 * Pure data and pure functions; nothing here calls the backend or renders.
 */
import type { CurrentUserDTO } from "../../api/client.ts";
import type { WorkspacePageId } from "../../workspaceNavigation.ts";
import { needsCommercialWorkspaceReads } from "../../stores/workspaceReadScope.ts";
import { compositionFromProfile, compositionSeesAdministration } from "./experienceProfile.ts";

/** Composition only: a job function or a "View as" choice never grants anything. */
export const ROLE_COMPOSITION_GRANTS_AUTHORITY = false as const;

/** Job functions the server declares (`security/capabilities.py`, `FunctionalAssignment`). */
export const JOB_FUNCTION_IDS = [
  "TRADER",
  "HQ_BUSINESS_ANALYST",
  "QUANT_RESEARCHER",
  "RISK_MANAGER",
  "FINANCE_SETTLEMENT",
  "LEGAL_COMPLIANCE",
  "MANAGEMENT",
  "REVIEWER_MANAGEMENT",
  "DATA_OPERATOR",
  "PLATFORM_ADMINISTRATOR",
  "ORIGINATOR",
  "OPERATIONS",
] as const;
export type JobFunctionId = (typeof JOB_FUNCTION_IDS)[number];

export function isJobFunctionId(value: string | null | undefined): value is JobFunctionId {
  return (JOB_FUNCTION_IDS as readonly string[]).includes(String(value ?? ""));
}

export const COMPOSITION_IDS = [
  "trader",
  "lng",
  "originator",
  "analyst",
  "risk",
  "operations",
  "finance",
  "compliance",
  "reviewer",
  "desk_head",
  "platform",
] as const;
export type CompositionId = (typeof COMPOSITION_IDS)[number];

/** Who the situational strip speaks to (§5.2). One per composition row of that table. */
export const STRIP_AUDIENCES = [
  "trader",
  "originator",
  "analyst",
  "risk",
  "operations",
  "finance",
  "compliance",
  "desk_head",
  "platform",
] as const;
export type StripAudience = (typeof STRIP_AUDIENCES)[number];

export type PanelDefault = "open" | "folded" | "hidden";


export interface RoleComposition {
  readonly id: CompositionId;
  /**
   * Per page, each panel's default state. Pages are filled in by the package that slims them;
   * a panel without an entry is `open`.
   */
  readonly panels: Readonly<Partial<Record<WorkspacePageId, Readonly<Record<string, PanelDefault>>>>>;
  readonly stripAudience: StripAudience;
}

/** §4.2, one row per composition. */
export const ROLE_COMPOSITIONS: Readonly<Record<CompositionId, RoleComposition>> = {
  trader: {
    id: "trader",
    panels: {},
    stripAudience: "trader",
  },
  // QA-L-05: a trader whose books hold LNG cargoes reads the gas day first. The server declares
  // no LNG job function, so this is chosen from the person's book scope (see `servesLngBook`); a
  // declared LNG function would be the cleaner selector.
  lng: {
    id: "lng",
    panels: {},
    stripAudience: "trader",
  },
  originator: {
    id: "originator",
    panels: {},
    stripAudience: "originator",
  },
  analyst: {
    id: "analyst",
    panels: {},
    stripAudience: "analyst",
  },
  risk: {
    id: "risk",
    panels: {},
    stripAudience: "risk",
  },
  operations: {
    id: "operations",
    panels: {},
    stripAudience: "operations",
  },
  finance: {
    id: "finance",
    panels: {},
    stripAudience: "finance",
  },
  compliance: {
    id: "compliance",
    panels: {},
    stripAudience: "compliance",
  },
  reviewer: {
    id: "reviewer",
    panels: {},
    stripAudience: "desk_head",
  },
  desk_head: {
    id: "desk_head",
    panels: {},
    stripAudience: "desk_head",
  },
  platform: {
    id: "platform",
    panels: {},
    stripAudience: "platform",
  },
};

/** Job function → composition. Every server job function has exactly one. */
export const JOB_FUNCTION_COMPOSITION: Readonly<Record<JobFunctionId, CompositionId>> = {
  TRADER: "trader",
  HQ_BUSINESS_ANALYST: "analyst",
  QUANT_RESEARCHER: "analyst",
  RISK_MANAGER: "risk",
  FINANCE_SETTLEMENT: "finance",
  LEGAL_COMPLIANCE: "compliance",
  MANAGEMENT: "desk_head",
  REVIEWER_MANAGEMENT: "reviewer",
  DATA_OPERATOR: "platform",
  PLATFORM_ADMINISTRATOR: "platform",
  ORIGINATOR: "originator",
  OPERATIONS: "operations",
};

/* ------------------------------------------------------------------ resolution */

/**
 * The person's own declared job functions the role supports, in declared order. The server
 * reports declared functions it could not honour as unsatisfied; they never compose.
 */
export function declaredJobFunctions(user: CurrentUserDTO | null | undefined): JobFunctionId[] {
  const experience = user?.experience;
  if (!experience) return [];
  const declared = (experience.declared_job_functions ?? []).filter(isJobFunctionId);
  if (!declared.length) return [];
  const unsatisfied = new Set(experience.unsatisfied_job_functions ?? []);
  const honoured = new Set(experience.functional_assignments ?? []);
  return declared.filter((item) => !unsatisfied.has(item) && honoured.has(item));
}

function hasPermission(user: CurrentUserDTO | null | undefined, permission: string): boolean {
  return Array.isArray(user?.permissions) && user.permissions.includes(permission);
}

/** The composition a person without a declared job function gets, from their permissions. */
export function fallbackComposition(user: CurrentUserDTO | null | undefined): CompositionId {
  if (user && !needsCommercialWorkspaceReads(user)) return "platform";
  if (hasPermission(user, "scenario.create")) return "trader";
  // An operator runs sources; without scenario work their day is the platform's.
  if (compositionSeesAdministration(compositionFromProfile(user?.experience))) return "platform";
  if (hasPermission(user, "review.record")) return "reviewer";
  // A scheduler records nomination status: their day is deliveries and deadlines.
  if (hasPermission(user, "gas_day.record")) return "operations";
  return "desk_head";
}

/**
 * Whether the person's book scope names an LNG book (`PORTFOLIO:...LNG...`). Composition only:
 * the scope is the server's, and choosing a composition from it grants nothing.
 */
export function servesLngBook(user: CurrentUserDTO | null | undefined): boolean {
  return (user?.experience?.scope_refs ?? []).some((ref) => /^PORTFOLIO:.*LNG/i.test(ref));
}

export interface ResolvedComposition {
  readonly composition: RoleComposition;
  /** The job function that chose it; null when it came from the permissions. */
  readonly jobFunction: JobFunctionId | null;
  /** The person's own declared functions ("View as" offers these and nothing else). */
  readonly declared: readonly JobFunctionId[];
  /** Always false. */
  readonly grantsAuthority: false;
}

/**
 * Resolve the composition for a person. `viewAs` is honoured only when it is one of the
 * person's own declared functions; anything else falls back to the first declared one.
 */
export function resolveComposition(
  user: CurrentUserDTO | null | undefined,
  viewAs?: string | null,
): ResolvedComposition {
  const declared = declaredJobFunctions(user);
  const chosen = viewAs && isJobFunctionId(viewAs) && declared.includes(viewAs) ? viewAs : (declared[0] ?? null);
  const base = chosen ? JOB_FUNCTION_COMPOSITION[chosen] : fallbackComposition(user);
  // A trader of an LNG book: the trader's composition with the cargo board first (QA-L-05).
  const id: CompositionId = base === "trader" && servesLngBook(user) ? "lng" : base;
  return { composition: ROLE_COMPOSITIONS[id], jobFunction: chosen, declared, grantsAuthority: false };
}

/* ------------------------------------------------------------------ what a person is called */

/**
 * The function a person is called by, from the role registry: what the account menu, Settings,
 * Access review and bylines show. The backend authority roles (ANALYST, REVIEWER, ...) are
 * permissions, shown only in Admin → Access; nobody calls themselves an "Analyst" because their
 * authority is ANALYST.
 */
export const PERSON_FUNCTIONS = [
  "trader", "risk", "originator", "operations", "desk_head", "analyst", "finance", "compliance", "administrator",
] as const;
export type PersonFunction = (typeof PERSON_FUNCTIONS)[number];

const JOB_FUNCTION_PERSON: Readonly<Record<JobFunctionId, PersonFunction>> = {
  TRADER: "trader",
  HQ_BUSINESS_ANALYST: "analyst",
  QUANT_RESEARCHER: "analyst",
  RISK_MANAGER: "risk",
  FINANCE_SETTLEMENT: "finance",
  LEGAL_COMPLIANCE: "compliance",
  MANAGEMENT: "desk_head",
  REVIEWER_MANAGEMENT: "desk_head",
  DATA_OPERATOR: "administrator",
  PLATFORM_ADMINISTRATOR: "administrator",
  ORIGINATOR: "originator",
  OPERATIONS: "operations",
};

const COMPOSITION_PERSON: Readonly<Record<CompositionId, PersonFunction>> = {
  trader: "trader",
  lng: "trader",
  originator: "originator",
  analyst: "analyst",
  risk: "risk",
  operations: "operations",
  finance: "finance",
  compliance: "compliance",
  reviewer: "desk_head",
  desk_head: "desk_head",
  platform: "administrator",
};

/** A job function code (`TRADER`) as the function a person is called by, or null. */
export function personFunctionOfJob(code: string | null | undefined): PersonFunction | null {
  return isJobFunctionId(code) ? JOB_FUNCTION_PERSON[code] : null;
}

/**
 * The function to show for a person: their first declared job function, else the function their
 * permissions compose to (a person with no declared function is still not "ANALYST").
 */
export function personFunction(user: CurrentUserDTO | null | undefined): PersonFunction | null {
  if (!user) return null;
  const declared = user.experience?.declared_job_functions?.find(isJobFunctionId);
  if (declared) return JOB_FUNCTION_PERSON[declared];
  return COMPOSITION_PERSON[fallbackComposition(user)];
}

/* ------------------------------------------------------------------ registry AND permission */

/**
 * A panel's default state for the person: `hidden` when the role may not read it, whatever the
 * registry says; otherwise the registry's entry, `open` when it has none. The registry can fold
 * or hide a permitted panel; it can never show a refused one.
 */
export function panelDefault(
  composition: RoleComposition,
  pageId: WorkspacePageId,
  panel: string,
  permitted: boolean,
): PanelDefault {
  if (!permitted) return "hidden";
  return composition.panels[pageId]?.[panel] ?? "open";
}

