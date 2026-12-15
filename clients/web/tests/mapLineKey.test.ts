/**
 * The book map's key: one row per line style actually drawn, each with a swatch that uses the
 * canvas's token, and the hover card an opportunity line shows (the Opportunities list's own
 * words and figures).
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import type { BookOpportunityPathDTO } from "../src/api/types/portfolio.ts";
import { bookLineKeyRows, lineKeyRows, networkLineKeyRows, ownCargoLines, type BookLineKeyInput } from "../src/app/mapLineKey.ts";
import { opportunityHoverCard, opportunityHoverFor, opportunityHoverHtml } from "../src/app/mapOpportunityHover.ts";
import { opportunityLabel } from "../src/app/mapBookRelevance.ts";

const none: BookLineKeyInput = { view: "book", positionsOn: true, bookFlows: [], reachableCount: 0, opportunities: [], proposalCount: 0 };
const ids = (input: Partial<BookLineKeyInput>) => bookLineKeyRows({ ...none, ...input }).map((row) => row.id);
const period = (elapsed: number) => ({ label: "Dec", start: "2026-12-01", end: "2026-12-31", elapsed_days: elapsed, total_days: 31 });

test("no book line rows outside the book view or with nothing drawn", () => {
  assert.deepEqual(ids({}), []);
  assert.deepEqual(ids({ view: "network", reachableCount: 3, opportunities: [{ emphasis: "pop" }], proposalCount: 1 }), []);
});

test("our contracts' route (the thin blue line to a terminal) has its row in the default network view too", () => {
  const flows = [{ period: period(10) }];
  assert.deepEqual(ids({ view: "network", bookFlows: flows }), ["book_flow"]);
  assert.deepEqual(ids({ view: "network", bookFlows: flows, positionsOn: false }), []);
});

test("a row shows only when that line is on the map", () => {
  assert.deepEqual(ids({ reachableCount: 2 }), ["reachable"]);
  assert.deepEqual(ids({ opportunities: [{ emphasis: "pop" }] }), ["opportunity_act"]);
  assert.deepEqual(ids({ opportunities: [{ emphasis: "outline" }] }), ["opportunity_watch"]);
  assert.deepEqual(ids({ opportunities: [{ emphasis: "pop" }, { emphasis: "outline" }] }), ["opportunity_act", "opportunity_watch"]);
  assert.deepEqual(ids({ proposalCount: 1 }), ["proposal_current", "proposal_proposed"]);
});

test("our contracts' flow row follows the positions layer; the dashed row needs a period part-way through", () => {
  const flows = [{ period: period(10) }];
  assert.deepEqual(ids({ bookFlows: flows, positionsOn: false }), []);
  assert.deepEqual(ids({ bookFlows: flows }), ["book_flow", "book_flow_ahead"]);
  assert.deepEqual(ids({ bookFlows: [{ period: period(31) }] }), ["book_flow"]);
  assert.deepEqual(ids({ bookFlows: [{ period: null }] }), ["book_flow"]);
});

test("every row has a swatch class styled in the CSS and a label in both languages", () => {
  const calm = readFileSync(new URL("../src/components/map-calm.css", import.meta.url), "utf8");
  const en = JSON.parse(readFileSync(new URL("../src/i18n/en.json", import.meta.url), "utf8"));
  const zh = JSON.parse(readFileSync(new URL("../src/i18n/zh.json", import.meta.url), "utf8"));
  const all = bookLineKeyRows({
    view: "book", positionsOn: true, bookFlows: [{ period: period(5) }], reachableCount: 1,
    opportunities: [{ emphasis: "pop" }, { emphasis: "outline" }], proposalCount: 1,
  });
  assert.equal(all.length, 7);
  for (const row of all) {
    if (row.swatch !== "flow") assert.ok(calm.includes(`.line-swatch.${row.swatch} {`), `${row.swatch} swatch styled`);
    assert.ok(en[row.labelKey] && zh[row.labelKey], `${row.labelKey} in en and zh`);
  }
});

test("the opportunity swatches use the canvas's opportunity token; the proposal's old way is the quiet label ink", () => {
  const calm = readFileSync(new URL("../src/components/map-calm.css", import.meta.url), "utf8");
  const colour = (swatch: string) => calm.match(new RegExp(`\\.line-swatch\\.${swatch} \\{[^}]*border-top-color: var\\((--[\\w-]+)\\)`))?.[1];
  for (const swatch of ["opportunity", "opportunity-watch", "proposal-proposed"]) assert.equal(colour(swatch), "--ds-map-opportunity", swatch);
  assert.equal(colour("proposal-current"), "--ds-text-3");
  assert.equal(colour("reachable"), "--ds-accent");
  assert.equal(colour("pipeline-flow"), "--ds-series-2");
});

const t = (key: string, options?: Record<string, unknown>) => {
  const en = JSON.parse(readFileSync(new URL("../src/i18n/en.json", import.meta.url), "utf8")) as Record<string, string>;
  return (en[key] ?? key).replace(/\{\{(\w+)\}\}/g, (_, name) => String(options?.[name] ?? ""));
};
const item = (over: Partial<BookOpportunityPathDTO> = {}): BookOpportunityPathDTO => ({
  opportunity_id: "o1", type: "locational", type_code: "L", state: "actionable", emphasis: "pop",
  claim: "Location spread THE → CEGH", headline: { value: "1.25", unit: "EUR/MWh" }, period: "2026-12",
  simulated: true, from_hub: "THE", to_hub: "CEGH", path_node_ids: ["the", "cegh"], via: ["Oberkappel"],
  window_closes_utc: "2026-12-15T12:10:00Z", ...over,
});
const now = Date.parse("2026-12-15T10:00:00Z");

test("the hover card says what the line is, in the list's words and the server's figures", () => {
  const card = opportunityHoverCard(item(), 1, t, now);
  assert.equal(card.title, "Location spread THE → CEGH");
  assert.equal(card.state, "Actionable");
  assert.equal(card.route, "THE → CEGH");
  assert.equal(card.value, opportunityLabel(item()));
  assert.equal(card.value, "L +1.250 EUR/MWh sim");
  assert.equal(card.deadline, "Window closes in 2 h 10 min");
  assert.equal(card.periods, null);
  assert.equal(card.action, "Click to open");
});

test("a watched, closed or grouped opportunity is worded as the list words it", () => {
  const watch = opportunityHoverCard(item({ state: "watch", simulated: false, window_closes_utc: null }), 14, t, now);
  assert.equal(watch.state, "Watching");
  assert.equal(watch.value, "L +1.250 EUR/MWh");
  assert.equal(watch.deadline, null);
  assert.equal(watch.periods, "14 delivery periods on this path");
  assert.equal(opportunityHoverCard(item({ window_closes_utc: "2026-12-15T09:00:00Z" }), 1, t, now).deadline, "Window closed");
});

test("the hover card for an id counts the periods that share its path, and is null for an unknown id", () => {
  const book = [item(), item({ opportunity_id: "o2", period: "2027-01" }), item({ opportunity_id: "o3", path_node_ids: ["x", "y"] })];
  assert.equal(opportunityHoverFor(book, "o1", t, now)?.periods, "2 delivery periods on this path");
  assert.equal(opportunityHoverFor(book, "o3", t, now)?.periods, null);
  assert.equal(opportunityHoverFor(book, "nope", t, now), null);
});

test("the hover markup escapes the server's text and ends with the action", () => {
  const html = opportunityHoverHtml(
    opportunityHoverCard(item({ claim: "A <b>&</b> B" }), 1, t, now),
    (value) => String(value).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"),
  );
  assert.ok(html.includes("<strong>A &lt;b&gt;&amp;&lt;/b&gt; B</strong>"));
  assert.ok(html.includes("<small>Actionable · THE → CEGH</small>"));
  assert.ok(html.endsWith("<small>Click to open</small></div>"));
});

test("every key swatch has a fixed width and the dashed kinds are drawn dashed", () => {
  const css = ["../src/components/map-calm.css", "../src/styles/app/network-cockpit.css", "../src/styles/design-system.css"]
    .map((file) => readFileSync(new URL(file, import.meta.url), "utf8")).join("\n");
  const base = css.match(/\.line-swatch \{([^}]*)\}/)?.[1] ?? "";
  assert.match(base, /\bwidth:\s*\d+px/, "base swatch has a fixed width");
  assert.match(base, /flex:\s*0 0 \d+px/, "and never shrinks in the row");
  const rule = (swatch: string) => css.match(new RegExp(`\\.line-swatch\\.${swatch} \\{([^}]*)\\}`))?.[1] ?? "";
  const rows = lineKeyRows(
    { view: "book", layers: ["corridors", "flows", "cargoes", "routes"], corridors: { inService: 2, inServiceSchematic: 1, notInService: 1 }, ownCargoSailed: true, ownCargoAhead: true, livePipelineFlows: 1, surveyedPipelines: 1, connections: 1, indicativeRoutes: 1 },
    { view: "book", positionsOn: true, bookFlows: [{ period: period(5) }], reachableCount: 1, opportunities: [{ emphasis: "pop" }, { emphasis: "outline" }], proposalCount: 1 },
  );
  for (const row of rows) {
    if (row.swatch === "flow") continue;
    assert.ok(rule(row.swatch), `${row.swatch} swatch styled`);
    const width = rule(row.swatch).match(/(?:^|[;\s])width:\s*(\d+)px/)?.[1];
    if (width) assert.ok(Number(width) > 0);
  }
  for (const dashed of ["corridor-schematic", "ahead", "indicative", "link", "flow-ahead", "reachable", "pipeline-flow"]) {
    assert.match(rule(dashed), /dashed|repeating-linear-gradient/, `${dashed} is dashed`);
  }
  assert.doesNotMatch(rule("corridor"), /dashed/, "the in-service corridor is solid");
});

test("a row with a tooltip names a longer explanation in both languages", () => {
  const en = JSON.parse(readFileSync(new URL("../src/i18n/en.json", import.meta.url), "utf8"));
  const zh = JSON.parse(readFileSync(new URL("../src/i18n/zh.json", import.meta.url), "utf8"));
  const [row] = networkLineKeyRows({ view: "network", layers: ["corridors"], corridors: { inService: 1, inServiceSchematic: 0, notInService: 0 }, ownCargoSailed: false, ownCargoAhead: false, livePipelineFlows: 0, surveyedPipelines: 0, connections: 0, indicativeRoutes: 0 });
  assert.equal(row.id, "corridor");
  assert.ok(en[row.titleKey!] && zh[row.titleKey!]);
  assert.ok(en[row.labelKey].length < en[row.titleKey!].length, "the label is the short one");
  assert.ok(en[row.labelKey].length <= 60);
});

test("own cargo rows follow the lines actually drawn: a track needs history, the sea route a laden cargo", () => {
  const cargo = (over: object) => ({ own: true, status: "laden", track: [], position: { lon: 1, lat: 2 }, origin: null, destination: { lon: 3, lat: 4 }, ...over });
  assert.deepEqual(ownCargoLines([cargo({})]), { sailed: false, ahead: true });
  assert.deepEqual(ownCargoLines([cargo({ track: [[1, 2], [2, 3]], status: "discharging" })]), { sailed: true, ahead: false });
  assert.deepEqual(ownCargoLines([cargo({ own: false, track: [[1, 2], [2, 3]] })]), { sailed: false, ahead: false });
  assert.deepEqual(ownCargoLines([cargo({ position: null })]), { sailed: false, ahead: false });
});

test("corridor rows follow the corridor data: dashed only when a line is schematic, grey only when one is out", () => {
  const base = { view: "network" as const, layers: ["corridors"], ownCargoSailed: false, ownCargoAhead: false, livePipelineFlows: 0, surveyedPipelines: 0, connections: 0, indicativeRoutes: 0 };
  const rows = (corridors: { inService: number; inServiceSchematic: number; notInService: number }) => networkLineKeyRows({ ...base, corridors }).map((row) => row.id);
  assert.deepEqual(rows({ inService: 3, inServiceSchematic: 0, notInService: 0 }), ["corridor"]);
  assert.deepEqual(rows({ inService: 3, inServiceSchematic: 1, notInService: 2 }), ["corridor", "corridor_schematic", "corridor_out"]);
  assert.deepEqual(rows({ inService: 1, inServiceSchematic: 1, notInService: 0 }), ["corridor_schematic"]);
  assert.deepEqual(networkLineKeyRows({ ...base, layers: [], corridors: { inService: 3, inServiceSchematic: 1, notInService: 2 } }), []);
});

test("the demo's own laden cargo with a drawn track has both cargo rows next to the contract route", () => {
  const cargo = {
    own: true, status: "laden", track: [[-3, 51], [0, 53], [3, 52]], position: { lon: 3, lat: 52 },
    origin: { lon: -80, lat: 29 }, destination: { lon: 4.1, lat: 51.95 },
  };
  const lines = ownCargoLines([cargo]);
  const rows = lineKeyRows(
    { view: "network", layers: ["corridors", "cargoes", "positions"], corridors: { inService: 4, inServiceSchematic: 0, notInService: 0 }, ownCargoSailed: lines.sailed, ownCargoAhead: lines.ahead, livePipelineFlows: 0, surveyedPipelines: 0, connections: 0, indicativeRoutes: 0 },
    { ...none, view: "network", bookFlows: [{ period: period(10) }] },
  ).map((row) => row.id);
  assert.deepEqual(rows, ["corridor", "cargo_sailed", "cargo_ahead", "book_flow"]);
});
