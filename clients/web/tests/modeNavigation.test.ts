/**
 * Three-area navigation (web client design): Opportunities, Operations and Book on keys 1, 2, 3,
 * with Contracts and Analysis as secondary pages. Every address that worked before keeps working
 * and lands in its new place; a screen that is no longer a tab is "parked" (found with Ctrl K and
 * from the screens that link to it, with a back crumb); old area addresses redirect; a task the
 * role cannot use is absent.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  PRODUCT_MODES,
  legacyAddresses,
  modeLanding,
  modeLocationFor,
  modeLocationFromSearch,
  pageTaskFromLocation,
  redirectSearch,
  retiredTaskAddresses,
  visibleModes,
} from "../src/app/navigation/modeNavigation.ts";
import { workspacePageIds, workspaceTaskSearch, type WorkspacePageId } from "../src/workspaceNavigation.ts";
import { registeredViews } from "../src/app/navigation/viewRegistry.ts";
import type { CurrentUserDTO } from "../src/api/client.ts";

const en = JSON.parse(readFileSync(new URL("../src/i18n/en.json", import.meta.url), "utf8")) as Record<string, string>;
const zh = JSON.parse(readFileSync(new URL("../src/i18n/zh.json", import.meta.url), "utf8")) as Record<string, string>;

/** Where a URL lands: the redirect applied, then the mode and task of the page address. */
function lands(search: string): string {
  const canonical = redirectSearch(search) ?? search.replace(/^\?/, "");
  const page = (new URLSearchParams(canonical).get("workspace") ?? "market") as WorkspacePageId;
  const location = modeLocationFromSearch(page, canonical);
  return location ? `${location.mode.id}/${location.task.id}` : `utility/${page}`;
}

test("the primary row is three areas, then the two secondary pages, each with its tasks", () => {
  assert.deepEqual(PRODUCT_MODES.map((mode) => mode.id), ["opportunities", "operations", "book", "contracts", "analysis"]);
  assert.deepEqual(PRODUCT_MODES.filter((mode) => mode.secondary).map((mode) => mode.id), ["contracts", "analysis"]);
  assert.deepEqual(PRODUCT_MODES.map((mode) => mode.tasks.map((task) => task.id)), [
    ["board", "auctions", "netback", "prices", "network", "all"],
    ["gasday", "delivery", "nominations", "storage", "cargoes"],
    ["position", "limits", "trades", "close", "review"],
    ["contracts"],
    ["fundamentals", "spreads", "reports"],
  ]);
  // Parked: not a tab, reached from the screens that link to it and from Ctrl K.
  assert.deepEqual(
    PRODUCT_MODES.flatMap((mode) => mode.tasks.filter((task) => task.parked).map((task) => `${mode.id}.${task.id}`)),
    ["opportunities.auctions", "opportunities.netback", "opportunities.prices", "opportunities.network", "opportunities.all", "operations.delivery", "operations.nominations", "operations.storage", "operations.cargoes", "book.review"],
  );
});

test("every page address keeps working and lands in its area (no page id redirects)", () => {
  const expected: Record<WorkspacePageId, string> = {
    market: "opportunities/board",
    network: "opportunities/network",
    // "Outages & capacity" is the Network page's panel now; its page address lands there.
    capacity: "opportunities/network",
    // The scenario page with no task opens Review (Evaluate is gone).
    scenario: "book/review",
    review: "book/review",
    contracts: "book/position",
    orders: "book/limits",
    research: "analysis/fundamentals",
    sources: "utility/sources",
    runtime: "utility/runtime",
    access: "utility/access",
    settings: "utility/settings",
    manual: "utility/manual",
    glossary: "utility/glossary",
  };
  assert.deepEqual(Object.keys(expected).sort(), [...workspacePageIds].sort());
  for (const page of workspacePageIds) {
    assert.equal(redirectSearch(`?workspace=${page}`), null, page);
    assert.equal(lands(`?workspace=${page}`), expected[page], page);
  }
});

test("every old task address lands on its new task; nothing reachable became unreachable", () => {
  const expected: Record<string, string> = {
    "market.board": "opportunities/board",
    // Operations is one screen (stage 2): the timeline is its task, Gas days.
    "market.operations": "operations/gasday",
    "market.curves": "opportunities/prices",
    "market.network": "opportunities/network",
    "market.cargoes": "operations/cargoes",
    // The regas case and the netback open from the Opportunities list.
    "market.netback": "opportunities/netback",
    "market.auctions": "opportunities/auctions",
    // The retired task lands on Network (its Capacity tab, networkPanelModel).
    "market.capacity": "opportunities/network",
    "contracts.overview": "book/position",
    "contracts.exposure": "book/limits",
    "contracts.delivery": "operations/delivery",
    // The trades left Close for a task of their own (rule 9); Close keeps its address.
    "contracts.trades": "book/trades",
    "contracts.deals": "book/close",
    "contracts.resources": "contracts/contracts",
    "scenario.opportunities": "opportunities/all",
    "scenario.review": "book/review",
    "scenario.nomination": "operations/nominations",
    "scenario.dispatch": "operations/storage",
  };
  for (const [key, where] of Object.entries(expected)) {
    const [page, task] = key.split(".");
    assert.equal(redirectSearch(`?workspace=${page}&task=${task}`), null, key);
    assert.equal(lands(`?workspace=${page}&task=${task}`), where, key);
  }
  // Every task the URL registry declares on a mode page is covered above.
  for (const entry of registeredViews().filter((item) => item.param === "task" && ["market", "contracts", "scenario"].includes(item.page))) {
    assert.ok(`${entry.page}.${entry.view}` in expected, `${entry.page}.${entry.view} has no declared landing`);
  }
});

test("a task removed by CP-00 redirects to the nearest surviving task, keeping the context", () => {
  // Evaluate, Optimise and Routes & netback land on Opportunities · All; Research → Cargo &
  // netback on Opportunities · Netback; Data on Analysis · Reports.
  const expected: Record<string, string> = {
    "scenario:scenario": "opportunities/all",
    "scenario:optimize": "opportunities/all",
    "contracts:routes": "opportunities/all",
    "research:cargo": "opportunities/netback",
    // Today ("My gas day") was replaced by Operations → Gas days (owner, 2026-12-04).
    "market:overview": "operations/gasday",
    "research:datasets": "analysis/reports",
    "research:products": "analysis/reports",
    "research:features": "analysis/reports",
    "research:targets": "analysis/reports",
  };
  assert.deepEqual(retiredTaskAddresses().sort(), Object.keys(expected).sort());
  for (const [key, where] of Object.entries(expected)) {
    const [page, task] = key.split(":");
    const param = page === "research" && task !== "cargo" ? "view" : "task";
    const target = redirectSearch(`?workspace=${page}&${param}=${task}&gasDay=2026-11-15`);
    assert.ok(target, key);
    assert.match(target, /gasDay=2026-11-15/, key);
    assert.equal(redirectSearch(`?${target}`), null, `${key} is stable after one redirect`);
    assert.equal(lands(`?workspace=${page}&${param}=${task}`), where, key);
  }
  // The retired Strategies page lands on its successor, Research → Spreads; the Assistant on
  // Reports.
  assert.equal(redirectSearch("?workspace=strategy&task=backtest"), "workspace=research&task=spreads");
  assert.equal(redirectSearch("?workspace=agents"), "workspace=research&task=reports");
});

test("old area addresses and mode addresses redirect to a page address, keeping the context", () => {
  const cases: Record<string, string> = {
    "?workspace=decision": "workspace=scenario&task=review",
    "?workspace=portfolio": "workspace=contracts&task=overview",
    "?workspace=system": "workspace=manual",
    "?workspace=administration": "workspace=sources",
    "?workspace=optimize": "workspace=scenario&task=opportunities",
    "?workspace=nomination": "workspace=scenario&task=nomination",
    "?workspace=dispatch": "workspace=scenario&task=dispatch",
    "?workspace=exposure": "workspace=contracts&task=exposure",
    // The retired Desk opens Opportunities' board; the area ids are addresses too.
    "?workspace=desk": "workspace=market&task=board",
    "?workspace=opportunities": "workspace=market&task=board",
    "?workspace=operations": "workspace=market&task=operations",
    "?workspace=analysis": "workspace=research&task=fundamentals",
    "?workspace=deals": "workspace=scenario&task=opportunities",
    "?workspace=book": "workspace=contracts&task=overview",
    "?workspace=research": null as unknown as string,
    "?workspace=strategy": "workspace=research&task=spreads",
    "?workspace=agents": "workspace=research&task=reports",
    "?workspace=book&task=limits": "workspace=contracts&task=exposure",
    "?mode=deals&task=review": "workspace=scenario&task=review",
    "?mode=deals&task=evaluate": "workspace=scenario&task=opportunities",
    "?mode=book&task=storage": "workspace=scenario&task=dispatch",
    "?mode=book&task=delivery": "workspace=contracts&task=delivery",
    "?mode=book&task=planning": "workspace=scenario&task=nomination",
    "?mode=desk&task=today": "workspace=market&task=operations",
    "?mode=desk&task=prices": "workspace=market&task=curves",
    "?mode=research&task=cargo": "workspace=market&task=netback",
    "?mode=research&task=assistant": "workspace=research&task=reports",
  };
  for (const [from, to] of Object.entries(cases)) {
    // `research` is a page id (Research → Reports) as well as a mode: the page address wins.
    assert.equal(redirectSearch(from), to, from);
    if (to) assert.equal(redirectSearch(`?${to}`), null, `${from} is stable after one redirect`);
  }
  for (const address of legacyAddresses()) assert.ok(`?workspace=${address}` in cases, address);
  // Gas day, hub and other context ride along.
  assert.equal(redirectSearch("?workspace=decision&gasDay=2026-11-15&hub=TTF"), "workspace=scenario&task=review&gasDay=2026-11-15&hub=TTF");
  // An unknown mode is dropped, the page address stands.
  assert.equal(redirectSearch("?mode=zzz&workspace=market&task=curves"), "workspace=market&task=curves");
  assert.equal(redirectSearch("?workspace=unknown"), null);
});

function user(roles: string[], permissions: string[] | undefined, commercial = true): CurrentUserDTO {
  return {
    principal_id: "p",
    role: roles[0],
    roles,
    permissions,
    experience: { commercial_capabilities: commercial ? ["market.read"] : [] },
  } as unknown as CurrentUserDTO;
}

test("a mode or task the role cannot use is absent; a mode never grants anything", () => {
  const viewer = ["me.read", "market.read", "portfolio.read", "review.read", "source.read", "runtime.read", "capability.read", "agent.read"];
  const reviewer = [...viewer, "review.record"];
  const analyst = [...viewer, "portfolio.write", "scenario.create", "optimization.run", "analysis.query", "agent.research"];
  const ids = (u: CurrentUserDTO | null) => visibleModes(u).map((mode) => `${mode.id}:${mode.tasks.map((task) => task.id).join(",")}`);

  // An administrator without a commercial role sees no mode (separation of duties).
  assert.deepEqual(ids(user(["ADMIN"], ["identity.manage", "source.read"], false)), []);
  // A reviewer sees the three areas and the two secondary pages, with every task they can read.
  assert.deepEqual(ids(user(["REVIEWER"], reviewer)), [
    "opportunities:board,auctions,netback,prices,network,all",
    "operations:gasday,delivery,nominations,storage,cargoes",
    "book:position,limits,trades,close,review",
    "contracts:contracts",
    "analysis:fundamentals,spreads,reports",
  ]);
  assert.equal(modeLanding("book", user(["REVIEWER"], reviewer))?.id, "position");
  // An analyst has all 20 tasks (10 on tabs, 10 parked).
  assert.equal(visibleModes(user(["ANALYST"], analyst)).reduce((sum, mode) => sum + mode.tasks.length, 0), 20);
  assert.equal(visibleModes(user(["ANALYST"], analyst)).flatMap((mode) => mode.tasks.filter((task) => task.parked)).length, 10);
  // No identity, or an older server without a permission list: what it had before.
  assert.equal(visibleModes(null).length, 5);
  assert.equal(visibleModes(user(["TRADER"], undefined)).length, 5);
  // The module makes no access decision of its own.
  const source = readFileSync(new URL("../src/app/navigation/modeNavigation.ts", import.meta.url), "utf8");
  assert.doesNotMatch(source, /fetch\(|api\.|localStorage/);
});

test("every mode and task label exists in English and Chinese, in words", () => {
  const keys = PRODUCT_MODES.flatMap((mode) => [mode.labelKey, mode.descriptionKey, ...mode.tasks.map((task) => task.labelKey)]);
  for (const key of [...keys, "nav.mode.tasks", "topbar.open_help", "topbar.utilities"]) {
    assert.ok(en[key]?.trim(), `en ${key}`);
    assert.ok(zh[key]?.trim(), `zh ${key}`);
    assert.doesNotMatch(zh[key], /\?/, `zh ${key} has an ASCII question mark`);
    assert.notEqual(zh[key], en[key], `zh ${key} is untranslated`);
  }
  // Old names stay translatable: the palette finds them as aliases.
  for (const key of PRODUCT_MODES.flatMap((mode) => [...mode.aliasKeys, ...mode.tasks.flatMap((task) => task.aliasKeys ?? [])])) {
    assert.ok(en[key] && zh[key], key);
  }
});

test("Reports is a task of the Research page, held in the URL (task=reports)", () => {
  assert.equal(pageTaskFromLocation("research", "?workspace=research&task=reports"), "reports");
  // Fundamentals is the page's first task: a Research address without a task opens it.
  assert.equal(pageTaskFromLocation("research", "?workspace=research"), "fundamentals");
  assert.equal(pageTaskFromLocation("research", "?workspace=research&task=spreads"), "spreads");
  assert.equal(pageTaskFromLocation("research", "?workspace=research&task=fundamentals"), "fundamentals");
  // Old Research cargo URL redirects cleanly to Opportunities · Netback.
  assert.equal(redirectSearch("?workspace=research&task=cargo&hub=TTF"), "workspace=market&task=netback&hub=TTF");
  assert.equal(modeLocationFor("research", "fundamentals")?.task.id, "fundamentals");
  assert.equal(modeLocationFor("research", "reports")?.task.id, "reports");
  assert.equal(modeLocationFor("research", undefined)?.task.id, "fundamentals");
});

test("a link from what needs me opens one opportunity on Opportunities · All (CP-14)", () => {
  // CP-19's "What needs me" targets ?mode=deals&task=opportunities&opportunity=<id>.
  const target = redirectSearch("?mode=deals&task=opportunities&opportunity=opp_1&gasDay=2026-11-18");
  assert.equal(target, "workspace=scenario&task=opportunities&opportunity=opp_1&gasDay=2026-11-18");
  assert.equal(redirectSearch(`?${target}`), null);
  assert.equal(lands(`?${target}`), "opportunities/all");
  // The opportunity belongs to the Deals page: leaving for another page drops it.
  assert.doesNotMatch(workspaceTaskSearch(target!, "market", "operations"), /opportunity=/);
  assert.match(workspaceTaskSearch(target!, "scenario", "review"), /opportunity=opp_1/);
});
