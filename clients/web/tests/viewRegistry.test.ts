import assert from "node:assert/strict";
import test from "node:test";
import {
  PAGE_VIEW_REGISTRY,
  objectFromSearch,
  registeredViews,
  viewFromSearch,
  viewToSearch,
} from "../src/app/navigation/viewRegistry.ts";
import { workspaceTaskSearch } from "../src/workspaceNavigation.ts";

test("every registered sub-view round-trips through the URL (#31)", () => {
  const views = registeredViews();
  // The Strategies, Data and Assistant views left with CP-00, and Scenario, Optimise and Routes.
  assert.ok(views.length >= 20, `only ${views.length} registered views`);
  for (const { page, view } of views) {
    const search = viewToSearch("gasDay=2026-11-05&hub=NBP", page, view);
    assert.equal(viewFromSearch(page, search), view, `${page}/${view}`);
    // Encoding again yields the same URL, and the trading context survives.
    assert.equal(viewToSearch(search, page, view), search, `${page}/${view} is stable`);
    const params = new URLSearchParams(search);
    assert.equal(params.get("gasDay"), "2026-11-05");
    assert.equal(params.get("hub"), "NBP");
  }
});

test("an unknown or stale sub-view falls back to the page's default", () => {
  for (const [page, entry] of Object.entries(PAGE_VIEW_REGISTRY)) {
    const search = `workspace=${page}&${entry!.param}=no-such-view`;
    assert.equal(viewFromSearch(page as never, search), entry!.defaultView, page);
  }
});

test("the admin pages keep their view in the URL", () => {
  for (const [page, view] of [
    ["sources", "catalog"],
    ["runtime", "support"],
    ["access", "api_keys"],
  ] as const) {
    assert.equal(viewFromSearch(page, `workspace=${page}&view=${view}`), view);
  }
});

test("an object id belongs to its page and is dropped elsewhere", () => {
  const sources = viewToSearch("", "sources", "catalog", { source: "src-ecb" });
  assert.equal(objectFromSearch("sources", "source", sources), "src-ecb");
  // Another page's view does not inherit the selected source.
  const market = viewToSearch(sources, "market", "curves");
  assert.equal(new URLSearchParams(market).get("source"), null);
  // Opening a workspace from the shell clears it too, and the stale sub-view.
  const opened = new URLSearchParams(workspaceTaskSearch(sources, "contracts", "resources"));
  assert.equal(opened.get("source"), null);
  assert.equal(opened.get("view"), null);
  assert.equal(opened.get("task"), "resources");
  // The contract a link names is kept on its own page.
  const contract = viewToSearch("", "contracts", "resources", { contract: "ttf-supply-2026" });
  assert.equal(objectFromSearch("contracts", "contract", contract), "ttf-supply-2026");
  assert.equal(objectFromSearch("market", "contract", contract), null);
});

test("a secret never has a place in the URL model", () => {
  const params = Object.values(PAGE_VIEW_REGISTRY).flatMap((entry) => entry?.objectParams ?? []);
  for (const name of params) assert.equal(/key|token|secret|password/i.test(name), false, name);
});

test("the palette offers every registered sub-view under a translated label (#31)", async () => {
  const { navigationCommands, paletteLabel } = await import("../src/app/experience/commandPalette.ts");
  const en = (await import("../src/i18n/en.json", { with: { type: "json" } })).default as Record<string, string>;
  const zh = (await import("../src/i18n/zh.json", { with: { type: "json" } })).default as Record<string, string>;
  const commands = navigationCommands().filter((command) => command.target.view);
  const expected = registeredViews().filter((entry) => entry.page !== "glossary");
  // Each sub-view is offered once: as a mode task (Book · Limits) or as a view of its page.
  for (const entry of expected) {
    const offered = commands.filter((command) => command.target.page === entry.page && command.target.view === entry.view && command.id !== `navigate.mode.${command.target.mode}`);
    assert.equal(offered.length, 1, `${entry.page}.${entry.view}`);
  }
  for (const entry of expected) {
    assert.ok(en[entry.labelKey], `missing en label ${entry.labelKey}`);
    assert.ok(zh[entry.labelKey], `missing zh label ${entry.labelKey}`);
  }
  const catalog = commands.find((command) => command.id === "navigate.view.sources.catalog")!;
  assert.equal(paletteLabel(catalog, (key) => en[key] ?? key), "Data Sources · Catalog");
});

test("selection ids set on Contracts do not leak into pages that do not read them (#6)", () => {
  const from = "workspace=contracts&task=overview&contract=c1&resource=demo-kestrel-18&route=r1&case=k1&hub=TTF&gasDay=2026-12-01";
  for (const [page, task] of [["research", "reports"], ["settings", undefined], ["access", undefined], ["sources", undefined], ["glossary", undefined]] as const) {
    const params = new URLSearchParams(workspaceTaskSearch(from, page, task));
    for (const name of ["resource", "route", "case", "contract"]) assert.equal(params.get(name), null, `${page} drops ${name}`);
    assert.equal(params.get("hub"), "TTF", `${page} keeps the trading context`);
    assert.equal(params.get("gasDay"), "2026-12-01");
  }
  // Pages that read the selection (Decision, Review, Prices/Network, Contracts itself) keep it.
  for (const page of ["scenario", "review", "market", "contracts"] as const) {
    const params = new URLSearchParams(workspaceTaskSearch(from, page));
    assert.equal(params.get("resource"), "demo-kestrel-18", `${page} keeps resource`);
  }
});
