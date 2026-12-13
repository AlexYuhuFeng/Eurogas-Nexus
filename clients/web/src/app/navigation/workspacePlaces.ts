/**
 * The person's workspace (Settings › My workspace): the start page and the pages that sit in the
 * workspace, in order. The server holds the one landing table (job defaults,
 * `security/workspace.py`) and resolves what takes effect; it arrives on `GET /api/me` as
 * `workspace`. This module names the places, says which ones a person can open, lands the shell
 * on the start page and keeps the editor's draft. Composition only: every page is authorised on
 * its own, and a page left out of the workspace stays reachable from Ctrl K and from links.
 *
 * A place is a mode task (`<mode>.<task>`, from `PRODUCT_MODES`) or an administration page
 * (`access`, `sources`, `runtime`). `tests/contract/test_workspace_place_catalogue.py` keeps the
 * server's catalogue equal to this one.
 */
import type { CurrentUserDTO, WorkspaceDTO, WorkspaceLayoutDTO } from "../../api/client.ts";
import type { WorkspacePageId } from "../../workspaceNavigation.ts";
import { compositionFromProfile, compositionSeesAdministration } from "../experience/experienceProfile.ts";
import { PRODUCT_MODES, modeTaskVisible, visibleAreas, type ModeId, type ProductMode } from "./modeNavigation.ts";

/** Administration pages a workspace can hold (an administrator without a commercial role starts here). */
export const ADMINISTRATION_PLACES = ["access", "sources", "runtime"] as const;
export type AdministrationPlace = (typeof ADMINISTRATION_PLACES)[number];

const ADMINISTRATION_LABEL_KEYS: Readonly<Record<AdministrationPlace, string>> = {
  access: "nav.access",
  sources: "nav.sources",
  runtime: "nav.runtime",
};

export interface PlaceInfo {
  readonly id: string;
  /** The mode the place belongs to; null for an administration page. */
  readonly mode: ModeId | null;
  readonly page: WorkspacePageId;
  readonly pageTask?: string;
  /** The group the editor shows it under (the area, or Admin). */
  readonly groupLabelKey: string;
  readonly labelKey: string;
}

/** Every place, in navigation order. */
export const PLACE_CATALOGUE: readonly PlaceInfo[] = [
  ...PRODUCT_MODES.flatMap((mode) =>
    mode.tasks.map((task) => ({
      id: `${mode.id}.${task.id}`,
      mode: mode.id,
      page: task.page,
      pageTask: task.pageTask,
      groupLabelKey: mode.labelKey,
      // The board carries its area's name as its tab; in a list of pages it is the Board.
      labelKey: task.labelKey === mode.labelKey ? "nav.mode.desk.board" : task.labelKey,
    })),
  ),
  ...ADMINISTRATION_PLACES.map((page) => ({
    id: page,
    mode: null,
    page,
    groupLabelKey: "nav.primary.administration",
    labelKey: ADMINISTRATION_LABEL_KEYS[page],
  })),
];

const placeById = new Map(PLACE_CATALOGUE.map((place) => [place.id, place]));

export function placeInfo(id: string | null | undefined): PlaceInfo | null {
  return placeById.get(id ?? "") ?? null;
}

function isAdministrationPlace(id: string): id is AdministrationPlace {
  return (ADMINISTRATION_PLACES as readonly string[]).includes(id);
}

/** Whether the person can open a place: the shell's own rule for its task or page. */
export function placeOpenable(id: string, user: CurrentUserDTO | null | undefined): boolean {
  const place = placeById.get(id);
  if (!place) return false;
  if (isAdministrationPlace(id)) return compositionSeesAdministration(compositionFromProfile(user?.experience));
  const task = PRODUCT_MODES.find((mode) => mode.id === place.mode)?.tasks.find((item) => `${place.mode}.${item.id}` === id);
  return Boolean(user) && task !== undefined && modeTaskVisible(task, user);
}

/** The places the editor offers: only those the person's roles can open. */
export function offeredPlaces(user: CurrentUserDTO | null | undefined): PlaceInfo[] {
  return PLACE_CATALOGUE.filter((place) => placeOpenable(place.id, user));
}

/** The workspace the server resolved, without any place this client would not open. */
export function effectiveWorkspace(user: CurrentUserDTO | null | undefined): { start: string | null; places: string[] } | null {
  const workspace: WorkspaceDTO | undefined = user?.workspace;
  if (!workspace || !Array.isArray(workspace.places)) return null;
  const places = workspace.places.filter((id) => placeOpenable(id, user));
  const start = workspace.start_place && places.includes(workspace.start_place) ? workspace.start_place : (places[0] ?? null);
  return { start, places };
}

/** Where the person lands when the URL names no page: their effective start page's address. */
export function startPlaceAddress(user: CurrentUserDTO | null | undefined): { page: WorkspacePageId; task: string | null } | null {
  const place = placeInfo(effectiveWorkspace(user)?.start);
  return place ? { page: place.page, task: place.pageTask ?? null } : null;
}

/* ------------------------------------------------------------------ the top bar */

export type TopBarEntry =
  | { readonly kind: "mode"; readonly mode: ProductMode }
  | { readonly kind: "page"; readonly page: AdministrationPlace; readonly labelKey: string };

/**
 * The top bar's row, in workspace order: each area that holds a workspace page, and each
 * administration page the person put in their workspace. Without a workspace (an older server):
 * the three areas.
 */
export function topBarEntries(user: CurrentUserDTO | null | undefined): TopBarEntry[] {
  const areas = visibleAreas(user);
  const workspace = effectiveWorkspace(user);
  if (!workspace) return areas.map((mode) => ({ kind: "mode", mode }));
  const entries: TopBarEntry[] = [];
  const seen = new Set<string>();
  for (const id of workspace.places) {
    if (isAdministrationPlace(id)) {
      entries.push({ kind: "page", page: id, labelKey: ADMINISTRATION_LABEL_KEYS[id] });
      continue;
    }
    const mode = areas.find((item) => id.startsWith(`${item.id}.`));
    if (mode && !seen.has(mode.id)) {
      seen.add(mode.id);
      entries.push({ kind: "mode", mode });
    }
  }
  return entries;
}

/* ------------------------------------------------------------------ the editor's draft */

export interface WorkspaceDraft {
  readonly start: string | null;
  readonly places: readonly string[];
}

export type WorkspaceDraftProblem = "empty" | "start_missing";

export function draftFrom(layout: WorkspaceLayoutDTO | { start: string | null; places: readonly string[] } | null): WorkspaceDraft {
  if (!layout) return { start: null, places: [] };
  if ("start_place" in layout) return { start: layout.start_place, places: [...layout.places] };
  return { start: layout.start, places: [...layout.places] };
}

export function addPlace(draft: WorkspaceDraft, id: string): WorkspaceDraft {
  return draft.places.includes(id) ? draft : { ...draft, places: [...draft.places, id] };
}

/** Taking the start page out leaves the draft without a start: the editor says so, and Save waits. */
export function removePlace(draft: WorkspaceDraft, id: string): WorkspaceDraft {
  return { ...draft, places: draft.places.filter((item) => item !== id) };
}

export function movePlace(draft: WorkspaceDraft, id: string, by: -1 | 1): WorkspaceDraft {
  const index = draft.places.indexOf(id);
  const target = index + by;
  if (index < 0 || target < 0 || target >= draft.places.length) return draft;
  const places = [...draft.places];
  [places[index], places[target]] = [places[target], places[index]];
  return { ...draft, places };
}

export function setStart(draft: WorkspaceDraft, id: string): WorkspaceDraft {
  return { ...draft, start: id };
}

/** Why a draft cannot be saved, or null. The start page must be one of the workspace's pages. */
export function draftProblem(draft: WorkspaceDraft): WorkspaceDraftProblem | null {
  if (draft.places.length === 0) return "empty";
  if (!draft.start || !draft.places.includes(draft.start)) return "start_missing";
  return null;
}

export function draftsEqual(a: WorkspaceDraft, b: WorkspaceDraft): boolean {
  return a.start === b.start && a.places.length === b.places.length && a.places.every((id, index) => b.places[index] === id);
}

/** The places the editor can still add: offered, and not already in the draft. */
export function addablePlaces(draft: WorkspaceDraft, offered: readonly PlaceInfo[]): PlaceInfo[] {
  return offered.filter((place) => !draft.places.includes(place.id));
}
