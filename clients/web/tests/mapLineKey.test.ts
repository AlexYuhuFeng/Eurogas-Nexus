/**
 * The book map's key: one row per line style actually drawn, each with a swatch that uses the
 * canvas's token, and the hover card an opportunity line shows (the Opportunities list's own
 * words and figures).
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import type { BookOpportunityPathDTO } from "../src/api/types/portfolio.ts";
import { bookLineKeyRows, type BookLineKeyInput } from "../src/app/mapLineKey.ts";
import { opportunityHoverCard, opportunityHoverFor, opportunityHoverHtml } from "../src/app/mapOpportunityHover.ts";
import { opportunityLabel } from "../src/app/mapBookRelevance.ts";

const none: BookLineKeyInput = { view: "book", positionsOn: true, bookFlows: [], reachableCount: 0, opportunities: [], proposalCount: 0 };
const ids = (input: Partial<BookLineKeyInput>) => bookLineKeyRows({ ...none, ...input }).map((row) => row.id);
const period = (elapsed: number) => ({ label: "Dec", start: "2026-12-01", end: "2026-12-31", elapsed_days: elapsed, total_days: 31 });

test("no book line rows outside the book view or with nothing drawn", () => {
  assert.deepEqual(ids({}), []);
  assert.deepEqual(ids({ view: "network", reachableCount: 3, opportunities: [{ emphasis: "pop" }], proposalCount: 1 }), []);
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
