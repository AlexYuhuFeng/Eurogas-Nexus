/**
 * The customisable workspace on the Opportunities screen: where an arrangement is kept and which
 * copy wins (app/workspace/layoutStorage.ts), the News panel's list, the chart panel's title,
 * and the source-level rules the browser cannot be asked about here: the built-in screen keeps
 * its panels and their order, the arrange controls exist, every key is in both languages, and
 * nothing outside the design tokens or the allowed dependencies was used.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { chartSubtitle } from "../src/app/model/opportunitiesScreenModel.ts";
import { newsLines } from "../src/app/model/newsPanelModel.ts";
import { emptyLocal, parseLocal, reconcile, serialiseLocal, withChange, withSynced } from "../src/app/workspace/layoutStorage.ts";
import { OPPORTUNITIES_PANEL_TITLES, OPPORTUNITIES_SPEC, opportunitiesVariant } from "../src/app/workspace/opportunitiesWorkspace.ts";
import { defaultLayout, moveLater, toPayload } from "../src/app/workspace/panelLayout.ts";

const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");
const en = JSON.parse(read("../src/i18n/en.json")) as Record<string, string>;
const zh = JSON.parse(read("../src/i18n/zh.json")) as Record<string, string>;
const screen = read("../src/components/opportunities/OpportunitiesScreen.tsx");

const moved = toPayload(OPPORTUNITIES_SPEC, moveLater(defaultLayout(OPPORTUNITIES_SPEC), "prices"))!;
const other = toPayload(OPPORTUNITIES_SPEC, moveLater(defaultLayout(OPPORTUNITIES_SPEC), "due"))!;

/* ------------------------------------------------------------------ persistence */

test("a change is kept at once on this device and marked as not yet on the server", () => {
  const local = withChange(emptyLocal(), "opportunities", moved);
  assert.deepEqual(local.screens.opportunities, { payload: moved, dirty: true });
  assert.deepEqual(parseLocal(serialiseLocal(local)), local, "what is kept on the device reads back the same");
  assert.deepEqual(withSynced(local, "opportunities", moved).screens.opportunities, { payload: moved, dirty: false });
  // A newer change made while the first was on its way stays unsent.
  assert.equal(withSynced(withChange(local, "opportunities", other), "opportunities", moved).screens.opportunities.dirty, true);
});

test("the server's copy wins on sign-in to another device, including a reset made elsewhere", () => {
  const same = { principal: "p1", screens: { opportunities: { payload: other, dirty: false } } };
  assert.deepEqual(reconcile(same, "p1", { opportunities: moved }).local.screens.opportunities, { payload: moved, dirty: false });
  // This device had an arrangement; the person reset it on another one: nothing is saved there.
  const reset = reconcile(same, "p1", {});
  assert.deepEqual(reset.local.screens.opportunities, { payload: null, dirty: false });
  assert.deepEqual(reset.push, {});
  // A fresh device takes the server's copy.
  assert.deepEqual(reconcile(emptyLocal(), "p1", { opportunities: moved }).local.screens.opportunities.payload, moved);
});

test("a change that never reached the server is kept and sent again, not overwritten", () => {
  const offline = { principal: "p1", screens: { opportunities: { payload: moved, dirty: true } } };
  const result = reconcile(offline, "p1", { opportunities: other });
  assert.deepEqual(result.local.screens.opportunities, { payload: moved, dirty: true });
  assert.deepEqual(result.push, { opportunities: moved });
  // Offline reset: the null is sent too.
  assert.deepEqual(reconcile({ principal: "p1", screens: { opportunities: { payload: null, dirty: true } } }, "p1", { opportunities: other }).push, { opportunities: null });
});

test("another person's copy on this browser is never shown or sent", () => {
  const theirs = { principal: "p2", screens: { opportunities: { payload: moved, dirty: true } } };
  const result = reconcile(theirs, "p1", {});
  assert.deepEqual(result.local.screens, {}, "nothing of theirs is kept");
  assert.deepEqual(result.push, {});
  assert.equal(result.local.principal, "p1");
  // What the server holds for this person is what shows.
  assert.deepEqual(reconcile(theirs, "p1", { opportunities: other }).local.screens.opportunities, { payload: other, dirty: false });
});

test("a server value this app cannot read (a newer shape) leaves this device's copy alone", () => {
  const mine = { principal: "p1", screens: { opportunities: { payload: moved, dirty: false } } };
  const result = reconcile(mine, "p1", { opportunities: { v: 9, panels: [] } });
  assert.deepEqual(result.local.screens.opportunities, mine.screens.opportunities);
  assert.deepEqual(result.push, {});
});

test("damaged local storage is an empty record, never an error", () => {
  for (const raw of [null, "", "{", "[]", "null", '{"screens":3}', '{"screens":{"opportunities":{"payload":{"v":3}}}}']) {
    assert.deepEqual(parseLocal(raw).screens, {});
  }
});

/* ------------------------------------------------------------------ the News panel */

function item(id: string, at: string | null, extra: Record<string, unknown> = {}) {
  return {
    item_id: id, source_id: "s", source_title: "Source title", publisher: "Publisher", url: null, title: `Title ${id}`, summary: "",
    language: "en", published_at_utc: at, retrieved_at_utc: null, licence_note: "", event_types: [], entities: [], hubs: [], countries: [],
    capacity_change: false, linked_event_key: null, revision: 1, first_seen_at_utc: null, relevance: { score: 0, matches: 0, roles: [], reasons: [] },
    book_hidden: false, ...extra,
  } as never;
}

test("news is newest first, shows its source and time, and marks what touches the book", () => {
  const lines = newsLines(
    [
      item("old", "2026-12-01T08:00:00Z"),
      item("new", "2026-12-03T08:00:00Z", { relevance: { score: 1, matches: 2, roles: [], reasons: [] } }),
      item("hub", "2026-12-02T08:00:00Z", { hubs: ["TTF"] }),
      item("undated", null),
    ],
    new Set(["TTF"]),
  );
  assert.deepEqual(lines.map((line) => line.id), ["new", "hub", "old", "undated"]);
  assert.deepEqual(lines.map((line) => line.touchesBook), [true, true, false, false]);
  assert.equal(lines[0].publisher, "Publisher");
  assert.equal(lines[0].at, "2026-12-03T08:00:00Z");
});

test("a person who may not read the portfolio gets no book mark, and an empty feed an empty list", () => {
  assert.equal(newsLines([item("a", "2026-12-03T08:00:00Z", { book_hidden: true, relevance: { score: 1, matches: 3, roles: [], reasons: [] } })], new Set()).at(0)!.touchesBook, false);
  assert.deepEqual(newsLines([], new Set()), []);
});

test("the News panel is a panel nobody sees until they add it, and opens the existing detail drawer", () => {
  assert.equal(OPPORTUNITIES_SPEC.panels.find((panel) => panel.id === "news")!.hiddenByDefault, true);
  const panel = read("../src/components/opportunities/NewsPanel.tsx");
  assert.match(panel, /data-opp-panel="news"/);
  assert.match(panel, /data-news-empty/);
  assert.match(screen, /kind: "news", itemId: line\.id/, "a click opens the news drawer");
  assert.match(screen, /<NewsItemDetail key=\{drawer\.itemId\}/, "the existing detail view is reused");
  assert.match(screen, /readKey\("\/news"/, "the screen's one news read is reused, no second request");
});

/* ------------------------------------------------------------------ the chart panel's title */

test("the chart panel has a stable title and names the series as its subtitle", () => {
  assert.equal(en["opp.chart.title"], "Price history");
  assert.match(screen, /<h2 id="opp-chart-title">\{t\("opp\.chart\.title"\)\}<\/h2>/);
  assert.doesNotMatch(screen, /id="opp-chart-title" className="ds-visually-hidden"/);
  assert.match(screen, /chartSubtitle\(selection, contracts, t\)/);
  const t = (key: string, options?: Record<string, unknown>) => `${key}${options ? `:${JSON.stringify(options)}` : ""}`;
  const contracts = [{ key: "M1", label: "Jan-27" }] as never;
  assert.match(chartSubtitle({ kind: "price", contract: "M1", hub: "TTF" }, contracts, t), /price_title.*TTF.*Jan-27/);
  assert.match(chartSubtitle({ kind: "curve", hub: "NBP" }, contracts, t), /curve_title/);
  assert.match(chartSubtitle({ kind: "storage", code: "DE" }, contracts, t), /storage_title/);
});

/* ------------------------------------------------------------------ the built-in screen and the controls */

test("the built-in arrangement is today's DOM: the fixed branches keep their panels in their order", () => {
  const wide = screen.slice(screen.indexOf("{pricesPanel}\n          {listPanel}\n          {spreadsPanel}"));
  const order = [...wide.slice(0, 400).matchAll(/\{(\w+Panel)\}/g)].map((m) => m[1]);
  assert.deepEqual(order.slice(0, 5), ["pricesPanel", "listPanel", "spreadsPanel", "chartPanel", "fundPanel"]);
  const deskStart = screen.indexOf('layout === "desk" ? (\n        <>\n          {pricesPanel}');
  assert.ok(deskStart > 0);
  assert.deepEqual([...screen.slice(deskStart, deskStart + 260).matchAll(/\{(\w+Panel)\}/g)].map((m) => m[1]), ["pricesPanel", "spreadsPanel", "listPanel", "duePanel", "deadlinesPanel"]);
  // The panels the acceptance harness reads keep their attributes.
  for (const id of ["prices", "opportunities", "spreads", "chart", "fundamentals", "due", "deadlines"]) {
    assert.match(screen, new RegExp(`data-opp-panel="${id}"`), id);
  }
  assert.match(screen, /data-opp-panel="prices" data-trader-panel="board"/);
  assert.match(screen, /data-opp-panel="chart" data-trader-panel="detail"/);
  assert.match(screen, /data-opp-panel="fundamentals" data-trader-panel="fundamentals"/);
  assert.match(screen, /data-opp-panel="spreads" data-trader-panel="spreads"/);
});

test("the declared panels are the screen's panels, each with a name, and the default order is the fixed screen's", () => {
  const ids = OPPORTUNITIES_SPEC.panels.map((panel) => panel.id);
  assert.deepEqual(ids, ["prices", "opportunities", "spreads", "chart", "fundamentals", "due", "deadlines", "news"]);
  assert.deepEqual(Object.keys(OPPORTUNITIES_PANEL_TITLES).sort(), [...ids].sort());
  for (const key of Object.values(OPPORTUNITIES_PANEL_TITLES)) {
    assert.ok(en[key] && zh[key], key);
  }
  assert.equal(opportunitiesVariant("desk"), "desk");
  assert.equal(opportunitiesVariant("wide"), null);
  assert.equal(opportunitiesVariant("ultra"), null);
});

test("arranging is for the desktop layouts only; the tablet and the phone keep their stacked order", () => {
  assert.match(screen, /const arrangeable = layout === "desk" \|\| layout === "wide" \|\| layout === "ultra";/);
  assert.match(screen, /layout === "phone" \? \([\s\S]*?\) : layout === "tablet" \? \([\s\S]*?\) : useGrid \?/);
});

test("the arrange controls move by drag AND by button, resize, hide, add back, reset and finish", () => {
  const grid = read("../src/components/workspace/PanelGrid.tsx");
  for (const needle of ["draggable", "onDragStart", "onDrop", "moveEarlier", "moveLater", "moveUp", "moveDown", "resize(", "hidePanel", "showPanel", 'aria-live="polite"', "inert={arranging}", "data-wsp-reset", "data-wsp-done"]) {
    assert.ok(grid.includes(needle), needle);
  }
  for (const key of ["earlier", "later", "up", "down", "narrower", "wider", "shorter", "taller", "hide"]) {
    assert.ok(grid.includes(`workspace.arrange.${key}`), key);
  }
  assert.match(screen, /data-wsp-enter/);
  assert.match(screen, /onReset=\{\(\) => changeArrangement\(defaultLayout\(OPPORTUNITIES_SPEC, variant\)/);
  const css = read("../src/components/workspace/panel-grid.css");
  assert.doesNotMatch(css, /grid-auto-flow:\s*[^;]*dense/, "no dense packing: the focus order is the visual order");
  assert.doesNotMatch(css, /#[0-9a-fA-F]{3,8}\b|rgba?\(/, "tokens only");
});

test("the palette can turn arrange mode on, and the screen follows the request", () => {
  assert.match(read("../src/app/experience/commandPalette.ts"), /id: "utility\.arrange-panels"/);
  assert.match(read("../src/app/shell/AppShell.tsx"), /utility === "arrange-panels"/);
  assert.match(screen, /useArrangeRequestStore/);
});

test("every new key is in both languages and the workspace needed no new dependency", () => {
  const added = Object.keys(en).filter((key) => key.startsWith("workspace.arrange.") || key.startsWith("opp.news.") || key === "opp.chart.title" || key === "palette.arrange_panels");
  assert.ok(added.length >= 30);
  for (const key of added) {
    assert.ok(zh[key], `zh: ${key}`);
    assert.notEqual(zh[key], en[key], `zh is translated: ${key}`);
    // The same placeholders in both.
    assert.deepEqual([...(zh[key].match(/\{\{\w+\}\}/g) ?? [])].sort(), [...(en[key].match(/\{\{\w+\}\}/g) ?? [])].sort(), key);
  }
  const pkg = JSON.parse(read("../package.json")) as { dependencies: Record<string, string> };
  assert.deepEqual(Object.keys(pkg.dependencies).sort(), ["i18next", "lucide-react", "maplibre-gl", "react", "react-dom", "react-i18next", "uplot", "zustand"]);
});

/* ------------------------------------------------------------------ review findings */

test("the arrange command is offered only to someone who can open Opportunities, and nothing is left pending otherwise", async () => {
  const { paletteCommandAvailable, commandById } = await import("../src/app/experience/commandPalette.ts");
  const command = commandById("utility.arrange-panels")!;
  assert.equal(paletteCommandAvailable(command, { capabilities: ["market.read"], activeContextComplete: false }), true);
  assert.equal(paletteCommandAvailable(command, { capabilities: ["portfolio.read"], activeContextComplete: false }), false);
  assert.match(read("../src/app/shell/AppShell.tsx"), /if \(modeLanding\("opportunities", api\.currentUser\)\) \{[\s\S]*?request\(OPPORTUNITIES_SCREEN_ID\)/);
});

test("saved layouts are sent only for their owner, in order, and a change of person cancels what waits", () => {
  const store = read("../src/stores/screenLayouts.ts");
  assert.match(store, /local\.principal !== currentPrincipal\(\)\) return;/, "an entry is sent only while its owner is signed in");
  assert.match(store, /if \(inFlight\.has\(screen\)\) return;/, "one request in flight per screen");
  assert.match(store, /send\(screen\);\s*\}\);/, "the newest value is sent after the one in flight settles");
  assert.match(store, /useApiStore\.subscribe[\s\S]*?cancelAll\(\);[\s\S]*?useArrangeRequestStore\.getState\(\)\.clear\(\)/);
  assert.match(store, /get\(\)\.local\.principal === principal \? get\(\)\.local : \{ principal, screens: \{\} \}/);
});

test("the client names no backend internals", () => {
  for (const file of ["../src/app/workspace/panelLayout.ts", "../src/app/workspace/opportunitiesWorkspace.ts", "../src/stores/screenLayouts.ts"]) {
    assert.doesNotMatch(read(file), new RegExp(["eurogas", "nexus"].join("_")), file);
  }
});

test("after any request for a screen settles, the signed-in person's unsent value is sent", () => {
  const store = read("../src/stores/screenLayouts.ts");
  assert.match(store, /entry\?\.dirty && now\.principal === currentPrincipal\(\) && !failedAgain\) send\(screen\)/);
});

/* ------------------------------------------------------------------ per window variant */

import { applySaved, defaultLayout as builtInLayout, hidePanel, moveLater as later, toPayload as payloadOf, visiblePanels as shown } from "../src/app/workspace/panelLayout.ts";
import { isReadablePayload } from "../src/app/workspace/layoutStorage.ts";

test("an arrangement made at desk width never hides the chart or fundamentals on the wide board", () => {
  const spec = OPPORTUNITIES_SPEC;
  // At desk width the built-in hides chart and fundamentals; the person only moves a panel.
  const atDesk = later(builtInLayout(spec, "desk"), "prices");
  const saved = payloadOf(spec, atDesk, "desk", null)!;
  assert.deepEqual(Object.keys(saved.variants!), ["desk"]);
  const wide = applySaved(spec, saved, null);
  assert.deepEqual(wide, builtInLayout(spec), "the wide board is untouched");
  assert.ok(shown(wide).some((entry) => entry.id === "chart") && shown(wide).some((entry) => entry.id === "fundamentals"));
  assert.deepEqual(applySaved(spec, saved, "desk"), atDesk);
});

test("an arrangement made on the wide board does not change the desk's built-in one", () => {
  const spec = OPPORTUNITIES_SPEC;
  const atWide = hidePanel(builtInLayout(spec), "chart");
  const saved = payloadOf(spec, atWide, null, null)!;
  assert.deepEqual(applySaved(spec, saved, "desk"), builtInLayout(spec, "desk"));
  assert.deepEqual(applySaved(spec, saved, null), atWide);
  // Both variants kept side by side; resetting one leaves the other.
  const both = payloadOf(spec, later(builtInLayout(spec, "desk"), "prices"), "desk", saved)!;
  assert.deepEqual(Object.keys(both.variants!).sort(), ["desk", "wide"]);
  const resetDesk = payloadOf(spec, builtInLayout(spec, "desk"), "desk", both)!;
  assert.deepEqual(Object.keys(resetDesk.variants!), ["wide"]);
  assert.equal(payloadOf(spec, builtInLayout(spec), null, resetDesk), null);
});

test("a version 1 value is still read for every variant and is rewritten as version 2 by the next change", () => {
  const spec = OPPORTUNITIES_SPEC;
  const v1 = { v: 1, panels: [{ id: "prices", c: 8, r: 4 }, { id: "chart", c: 3, r: 4, h: 1 }] };
  assert.equal(isReadablePayload(v1), true);
  assert.equal(isReadablePayload({ v: 2, variants: {} }), true);
  assert.equal(isReadablePayload({ v: 2, panels: [] }), false);
  assert.equal(isReadablePayload({ v: 3, variants: {} }), false);
  assert.equal(applySaved(spec, v1, "desk").find((e) => e.id === "prices")!.cols, 8);
  assert.equal(applySaved(spec, v1, null).find((e) => e.id === "prices")!.cols, 8);
  const next = payloadOf(spec, later(builtInLayout(spec), "due"), null, v1)!;
  assert.equal(next.v, 2);
  assert.deepEqual(Object.keys(next.variants!).sort(), ["desk", "wide"], "the desk keeps what version 1 gave it");
});
