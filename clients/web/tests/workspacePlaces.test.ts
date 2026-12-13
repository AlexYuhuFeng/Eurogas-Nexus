import assert from "node:assert/strict";
import test from "node:test";

import type { CurrentUserDTO, WorkspaceDTO } from "../src/api/client.ts";
import { PRODUCT_MODES, modeLanding, visibleAreas, visibleModes } from "../src/app/navigation/modeNavigation.ts";
import {
  ADMINISTRATION_PLACES,
  PLACE_CATALOGUE,
  addPlace,
  addablePlaces,
  draftFrom,
  draftProblem,
  draftsEqual,
  effectiveWorkspace,
  movePlace,
  offeredPlaces,
  placeInfo,
  placeOpenable,
  removePlace,
  setStart,
  startPlaceAddress,
  topBarEntries,
} from "../src/app/navigation/workspacePlaces.ts";

const TRADER_PERMISSIONS = ["market.read", "portfolio.read", "portfolio.write", "review.read", "scenario.create", "gas_day.record"];

function person(
  permissions: string[],
  workspace?: Partial<WorkspaceDTO>,
  options: { commercial?: boolean; admin?: boolean } = {},
): CurrentUserDTO {
  const commercial = options.commercial ?? true;
  return {
    principal_id: "p-1", name: "p", principal_type: "USER", role: "ANALYST", roles: ["ANALYST"], email: null,
    identity_source: "test", status: "ACTIVE", data_scopes: [], permissions, auth_method: "test", csrf_token: null,
    experience: {
      principal_id: "p-1", role: "ANALYST", roles: ["ANALYST"], functional_assignments: [], available_work_modes: [],
      default_work_mode: null,
      effective_capabilities: options.admin ? ["access.manage"] : [],
      commercial_capabilities: commercial ? ["market.read"] : [],
      scope_refs: [], data_entitlement_refs: [], unsupported_scope_kinds: [], work_mode_grants_authority: false,
    },
    workspace: workspace
      ? {
          start_place: null, places: [], source: "job", job_function: "TRADER", job_default: null, offered: [],
          grants_authority: false, ...workspace,
        }
      : undefined,
  };
}

test("the catalogue is every mode task and the three administration pages, once each", () => {
  const ids = PLACE_CATALOGUE.map((place) => place.id);
  assert.equal(new Set(ids).size, ids.length);
  const tasks = PRODUCT_MODES.flatMap((mode) => mode.tasks.map((task) => `${mode.id}.${task.id}`));
  assert.deepEqual(ids, [...tasks, ...ADMINISTRATION_PLACES]);
  assert.deepEqual(placeInfo("opportunities.board"), {
    id: "opportunities.board", mode: "opportunities", page: "market", pageTask: "board",
    groupLabelKey: "nav.area.opportunities", labelKey: "nav.mode.desk.board",
  });
  assert.equal(placeInfo("access")?.page, "access");
  assert.equal(placeInfo("nowhere"), null);
});

test("only pages the person's roles can open are offered", () => {
  const trader = person(TRADER_PERMISSIONS);
  assert.ok(placeOpenable("book.close", trader));
  assert.ok(!placeOpenable("access", trader));
  const operator = person(["market.read", "source.run"], undefined, { admin: true });
  assert.ok(!placeOpenable("book.position", operator));
  assert.ok(placeOpenable("opportunities.board", operator));
  assert.ok(placeOpenable("sources", operator));
  // An administrator without a commercial role picks among Access, Data sources and Runtime.
  const admin = person(["identity.manage"], undefined, { commercial: false, admin: true });
  assert.deepEqual(offeredPlaces(admin).map((place) => place.id), ["access", "sources", "runtime"]);
  assert.equal(placeOpenable("opportunities.board", null), false);
});

test("the person lands on the server's start page; a page they can no longer open drops out", () => {
  const trader = person(TRADER_PERMISSIONS, { start_place: "book.close", places: ["book.close", "opportunities.board", "access"] });
  assert.deepEqual(effectiveWorkspace(trader), { start: "book.close", places: ["book.close", "opportunities.board"] });
  assert.deepEqual(startPlaceAddress(trader), { page: "contracts", task: "deals" });
  const stale = person(TRADER_PERMISSIONS, { start_place: "access", places: ["access", "operations.gasday"] });
  assert.deepEqual(startPlaceAddress(stale), { page: "market", task: "operations" });
  const admin = person(["identity.manage"], { start_place: "access", places: ["access", "sources"] }, { commercial: false, admin: true });
  assert.deepEqual(startPlaceAddress(admin), { page: "access", task: null });
  // An older server sends no workspace: no start page from the client (the default page stands).
  assert.equal(startPlaceAddress(person(TRADER_PERMISSIONS)), null);
});

test("the tabs and the top bar follow the workspace order; keys still open the three areas", () => {
  const trader = person(TRADER_PERMISSIONS, {
    start_place: "book.close",
    places: ["book.close", "analysis.spreads", "opportunities.board", "book.position"],
  });
  const book = visibleModes(trader).find((mode) => mode.id === "book")!;
  assert.deepEqual(book.tasks.filter((task) => !task.parked).map((task) => task.id), ["close", "position"]);
  // Limits left the workspace: parked, still there for Ctrl K and links.
  assert.ok(book.tasks.find((task) => task.id === "limits")?.parked);
  // Operations holds no workspace page: not on the bar, and its key still opens it.
  assert.deepEqual(visibleAreas(trader).map((mode) => mode.id), ["book", "analysis", "opportunities"]);
  assert.equal(modeLanding("operations", trader)?.id, "gasday");
  assert.equal(modeLanding("book", trader)?.id, "close");
  // A parked task the person put in the workspace becomes a tab.
  const parked = person(TRADER_PERMISSIONS, { start_place: "operations.storage", places: ["operations.storage"] });
  assert.deepEqual(
    visibleModes(parked).find((mode) => mode.id === "operations")!.tasks.filter((task) => !task.parked).map((task) => task.id),
    ["storage"],
  );
  // Without a workspace: the built-in tabs and the three areas.
  assert.deepEqual(visibleAreas(person(TRADER_PERMISSIONS)).map((mode) => mode.id), ["opportunities", "operations", "book"]);
});

test("administration pages in the workspace sit on the top bar in their order", () => {
  const admin = person(["identity.manage"], { start_place: "runtime", places: ["runtime", "access"] }, { commercial: false, admin: true });
  assert.deepEqual(
    topBarEntries(admin).map((entry) => (entry.kind === "mode" ? entry.mode.id : entry.page)),
    ["runtime", "access"],
  );
  const both = person([...TRADER_PERMISSIONS, "identity.manage"], { start_place: "book.close", places: ["book.close", "sources", "book.limits", "opportunities.board"] }, { admin: true });
  assert.deepEqual(topBarEntries(both).map((entry) => (entry.kind === "mode" ? entry.mode.id : entry.page)), ["book", "sources", "opportunities"]);
  assert.deepEqual(topBarEntries(person(TRADER_PERMISSIONS)).map((entry) => (entry.kind === "mode" ? entry.mode.id : entry.page)), ["opportunities", "operations", "book"]);
});

test("the editor's draft: add, remove, move, choose the start; the start must be one of the pages", () => {
  let draft = draftFrom({ start_place: "opportunities.board", places: ["opportunities.board", "book.limits"] });
  assert.equal(draftProblem(draft), null);
  draft = addPlace(draft, "book.close");
  draft = addPlace(draft, "book.close");
  assert.deepEqual(draft.places, ["opportunities.board", "book.limits", "book.close"]);
  draft = movePlace(draft, "book.close", -1);
  assert.deepEqual(draft.places, ["opportunities.board", "book.close", "book.limits"]);
  assert.equal(movePlace(draft, "opportunities.board", -1), draft);
  assert.equal(movePlace(draft, "book.limits", 1), draft);
  draft = removePlace(draft, "opportunities.board");
  assert.equal(draftProblem(draft), "start_missing");
  draft = setStart(draft, "book.limits");
  assert.equal(draftProblem(draft), null);
  assert.equal(draftProblem(removePlace(removePlace(draft, "book.close"), "book.limits")), "empty");
  assert.ok(draftsEqual(draft, { start: "book.limits", places: ["book.close", "book.limits"] }));
  assert.ok(!draftsEqual(draft, { start: "book.limits", places: ["book.limits", "book.close"] }));
  const trader = person(TRADER_PERMISSIONS);
  assert.ok(!addablePlaces(draft, offeredPlaces(trader)).some((place) => place.id === "book.close"));
  assert.ok(addablePlaces(draft, offeredPlaces(trader)).some((place) => place.id === "opportunities.board"));
});
