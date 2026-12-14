/**
 * The third review of stage 1: each blocker (A) and should-fix (B) item a unit test can reach.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

import { dataPill } from "../src/components/ui/dataPillModel.ts";
import { boardExcelTable, boardContracts, hubDelayedSince, type BoardCell } from "../src/app/model/traderBoardModel.ts";
import { DESK_READ_TIMEOUT_MS, deskLine, deskReadState } from "../src/app/model/deskLineModel.ts";
import { deadlineLines, dueElsewhere, PASSED_KEEP_MS } from "../src/app/model/opportunitiesScreenModel.ts";
import { toExcelTsv } from "../src/app/excelClipboard.ts";
import { canCreateContract, canReadPlanningInputs, canReadUpstreamContracts, readOnlyForRole } from "../src/stores/workspaceReadScope.ts";

const WEB_SRC = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "src");
const source = (file: string) => readFileSync(path.join(WEB_SRC, file), "utf8");
const en = JSON.parse(source("i18n/en.json")) as Record<string, string>;
const NOW = Date.parse("2026-12-03T11:22:00Z");
const at = (minutes: number) => new Date(NOW + minutes * 60_000).toISOString();

/* ------------------------------------------------------------------ A1: one pill */

test("A1: the top bar's pill has one precedence: simulated first, never 'Live' with simulated or delayed data", () => {
  const base = { live: "live", simulated: false, delayed: 0, refreshing: false, health: "ok" as const, problems: 0 };
  assert.equal(dataPill(base).state, "live");
  const sim = dataPill({ ...base, simulated: true, delayed: 2 });
  assert.equal(sim.state, "simulated");
  assert.equal(sim.tone, "simulated");
  assert.deepEqual(sim.parts.map((part) => part.key), ["data.pill.simulated", "data.pill.delayed_suffix"]);
  // Simulated wins over a dropped connection and a failing store.
  assert.equal(dataPill({ ...base, simulated: true, live: "offline", health: "down" }).state, "simulated");
  const delayed = dataPill({ ...base, delayed: 3 });
  assert.equal(delayed.state, "delayed");
  assert.ok(!delayed.parts.some((part) => part.key === "data.pill.live"));
  // Never empty: with no stream it says the data is current; every state has a label and a short word.
  for (const input of [{ ...base, live: "idle" }, { ...base, health: "checking" as const }, { ...base, problems: 2 }, { ...base, live: "paused" }]) {
    const pill = dataPill(input);
    assert.ok(pill.parts.length > 0);
    assert.ok(en[pill.parts[0].key], pill.parts[0].key);
    assert.ok(en[pill.short.key], pill.short.key);
  }
  assert.equal(dataPill({ ...base, problems: 2 }).state, "incomplete");
  assert.ok(!/Live/.test(en["data.pill.simulated"]) && !/Live/.test(en["data.pill.delayed"]));
});

/* ------------------------------------------------------------------ A2: stale cells */

test("A2: a delayed hub says its age once in its head; no age text is drawn in a price cell", () => {
  const cell = (hub: string, stale: boolean, observedAt: string): BoardCell => ({ hub, contract: "M1", status: "priced", bid: 1, offer: 2, last: null, change: 0, unit: "EUR/MWh", simulated: false, stale, source: "x", observedAt, closeDay: null, quoteId: null, published: null, publishedSource: null, quotedBeside: false });
  const cells = { M1: { TTF: cell("TTF", true, at(-4)), NBP: cell("NBP", false, at(-1)) }, M2: { TTF: cell("TTF", true, at(-9)) } };
  // The head states the age of the hub's newest live quote (the feed is late when all of it is).
  assert.equal(hubDelayedSince(cells, "TTF"), at(-4));
  assert.equal(hubDelayedSince(cells, "NBP"), null);
  const board = source("components/traderBoard/TraderBoardPanels.tsx");
  assert.ok(!board.includes("trader-age"), "no age label inside a cell");
  assert.ok(board.includes("board.hub_delayed"));
  assert.equal(en["board.hub_delayed"], "delayed {{age}}");
});

/* ------------------------------------------------------------------ A3: never the empty sentence while reading */

test("A3: the desk line says reading, the kept value with its age, or not available; the empty sentence only after a read", () => {
  const base = { hasData: false, loading: true, error: null, loadingSinceMs: NOW, keptAtMs: null, nowMs: NOW + 1_000 };
  assert.deepEqual(deskReadState(base), { kind: "reading" });
  assert.deepEqual(deskReadState({ ...base, keptAtMs: NOW - 60_000 }), { kind: "kept", atMs: NOW - 60_000 });
  assert.deepEqual(deskReadState({ ...base, nowMs: NOW + DESK_READ_TIMEOUT_MS }), { kind: "unavailable", reason: "timeout", detail: null });
  assert.deepEqual(deskReadState({ ...base, loading: false, error: "HTTP 503" }), { kind: "unavailable", reason: "error", detail: "HTTP 503" });
  assert.deepEqual(deskReadState({ ...base, hasData: true }), { kind: "ready" });
  const line = source("components/DeskLine.tsx");
  // "no deals captured yet" is reached only through a ready read.
  assert.ok(!/desk\.loading && !desk\.today \? t\("board\.reading"\) : t\("deskline\.no_deals"\)/.test(line));
  const snapshots = source("components/RegasAuctionPanel.tsx");
  assert.ok(snapshots.includes("data-regas-snapshots-reading"), "snapshots say reading while they load");
});

/* ------------------------------------------------------------------ A4 / A5: the desk line's figures */

test("A4/A5: the desk line never sums hubs; the tightest limit is named by what the server says it is", () => {
  const today = { rows: [{ key: "key_figures", tightest_limit: { kind: "credit", name: "Rhinmark", utilisation_pct: 121.2, status: "breach", counts: { breach: 2, watch: 0, expired: 0, shown: 3 }, simulated: true }, position: { front_month: { value: 39498, unit: "MWh/d", state: "current" } } }, { key: "changes" }, { key: "book", hubs: [] }] } as never;
  const line = deskLine(today, null);
  assert.equal(line.position, null, "the server's cross-hub front-month sum is not shown");
  assert.equal(line.mandate?.kind, "credit");
  assert.equal(line.mandate?.value, 121.2);
  assert.equal(en["deskline.credit_breach"], "Credit line breach");
  assert.ok(source("components/DeskLine.tsx").includes('selectedKey ?? "M1"'), "front month per hub from the ladder");
});

/* ------------------------------------------------------------------ B3 / B15: passed items */

test("B3/B15: a due item whose time has gone moves to a passed group, then drops", () => {
  const need = (id: string, deadline: string) => ({ kind: "nomination", id, title: id, simulated: false, as_of: null, deadline_utc: deadline }) as never;
  const lines = dueElsewhere([need("soon", at(30)), need("gone", at(-10)), need("old", at(-(PASSED_KEEP_MS / 60_000) - 5))], [], NOW);
  assert.deepEqual(lines.map((line) => [line.key, Boolean(line.passed)]), [["need:nomination:soon", false], ["need:nomination:gone", true]]);
  const calendar = [{ key: "a", at: at(-20), what: "Auction", hubs: ["TTF"] }, { key: "b", at: at(40), what: "Cut-off", hubs: ["TTF"] }] as never;
  const deadlines = deadlineLines([], calendar, NOW, { auction: () => "", opportunity: () => "" });
  assert.deepEqual(deadlines.map((line) => [line.key, Boolean(line.passed)]), [["b", false], ["a", true]]);
  assert.equal(en["opp.due.title"], "Due in other areas");
});

/* ------------------------------------------------------------------ B8: copy for Excel */

test("B8: the board's copy carries a header block (source, time, units) and each hub's precision", () => {
  const contracts = boardContracts("2026-12-03").filter((item) => item.key === "M1");
  const cell = (hub: string, bid: number): BoardCell => ({ hub, contract: "M1", status: "priced", bid, offer: bid + 0.1, last: null, change: 0.01234, unit: "", simulated: true, stale: false, source: "s", observedAt: null, closeDay: null, quoteId: null, published: null, publishedSource: null, quotedBeside: false });
  const table = boardExcelTable(contracts, { M1: { NBP: cell("NBP", 105.8049), TTF: cell("TTF", 42.12345) } }, ["NBP", "TTF"], { title: "Hub prices", source: "Source: Simulated", time: "3 Dec 2026 12:22 CET", units: "Units", contract: "Contract", bid: "Bid", offer: "Offer", last: "Last", chg: "Chg" });
  assert.deepEqual(table.preamble, ["Hub prices · Source: Simulated · 3 Dec 2026 12:22 CET", "Units: NBP p/th; TTF EUR/MWh"]);
  assert.deepEqual(table.rows[0].slice(0, 5), ["Jan-27", 105.8, 105.9, null, 0.01]);
  assert.equal(table.rows[0][5], 42.123);
  const tsv = toExcelTsv(table.headers, table.rows, 6, table.preamble);
  assert.ok(tsv.startsWith("Hub prices · Source: Simulated"));
});

/* ------------------------------------------------------------------ B12 / B13: roles and defaults */

test("B12: read-only roles are not offered writes nor sent reads the server refuses", () => {
  const user = (roles: string[], permissions: string[]) => ({ principal_id: "p", name: "n", principal_type: "user", role: roles[0], roles, email: null, identity_source: "local", status: "active", data_scopes: [], permissions, auth_method: "password", csrf_token: null }) as never;
  const reviewer = user(["REVIEWER"], ["me.read", "market.read", "portfolio.read", "risk.limits.read", "review.read", "review.record"]);
  const trader = user(["ANALYST"], ["market.read", "portfolio.read", "portfolio.write", "scheduling.optimize", "scenario.create"]);
  assert.equal(canReadPlanningInputs(reviewer), false);
  assert.equal(canReadUpstreamContracts(reviewer), false);
  assert.equal(canCreateContract(reviewer), false);
  assert.equal(readOnlyForRole(reviewer), true);
  assert.equal(canReadPlanningInputs(trader), true);
  assert.equal(canReadUpstreamContracts(trader), true);
  assert.equal(canCreateContract(trader), true);
  assert.equal(readOnlyForRole(trader), false);
  assert.equal(en["role.read_only"], "Read-only for your role");
});

test("B13: 'Use organisation default (X)' names the organisation's value, never the reader's own", () => {
  const panel = source("components/PreferencesPanels.tsx");
  assert.ok(panel.includes("organisationDefaultValue(key, state.organisation_defaults)"));
  assert.ok(!panel.includes("state.organisation_defaults[key] ?? state.effective[key]"));
});

/* ------------------------------------------------------------------ B6 / B7: units and the drawer */

test("B6/B7: one unit per figure; the drawer reads before it says no source; the order button says why", () => {
  const screen = source("components/opportunities/OpportunitiesScreen.tsx");
  // The figure carries its own unit; the slot after it holds only the span a grouped total covers.
  assert.ok(screen.includes("figure={rowFigure(row)} unit={spanText(row, t)}"), "the hedge gap's figure carries its own unit");
  for (const key of ["opp.worth.over_one", "opp.worth.over_other", "opp.worth.over_count_one", "opp.worth.over_count_other"]) {
    assert.doesNotMatch(en[key], /MWh|th\/d|GBP|EUR/, key);
  }
  assert.ok(screen.includes('data-contract-figures="reading"'));
  assert.ok(screen.includes('t("opp.drawer.no_execution_tool")'));
  assert.equal(en["opp.drawer.no_execution_tool"], "No execution tool connected");
  const detail = source("components/TraderDetail.tsx");
  assert.ok(detail.includes('inMcm ? "mcm/d" : "GWh/d"'), "Norway to GB in mcm/d as on the board");
  // The source is the server's own label (stage 2): a simulated series says so, and no operator is
  // named that the server did not name.
  assert.ok(detail.includes('row.source_label ?? row.sources?.[0] ?? (row.simulated ? "flows_sim" : null)'), "a simulated series never names ENTSOG");
  assert.doesNotMatch(detail, /"ENTSOG"/, "no fixed operator name");
  assert.ok(detail.includes("frontWhenEmpty"), "a prompt day without history shows its front month");
});

/* ------------------------------------------------------------------ B5: desk-form dates */

test("B5: one formatter writes days, gas days, months and periods in desk form", async () => {
  const { deskDay, deskGasDay, deskPeriod, deskDatesIn } = await import("../src/app/time/timeFormat.ts");
  assert.equal(deskDay("2026-12-03"), "3 Dec");
  assert.equal(deskDay("2026-12-04", true), "Fri 4 Dec");
  assert.equal(deskGasDay("2026-12-04"), "gas day Fri 4 Dec");
  assert.equal(deskPeriod("2026-12"), "Dec-26");
  assert.equal(deskPeriod("2026-12-03+3d"), "3 Dec, 3 days");
  assert.equal(deskPeriod("Sum-27/Win-27"), "Sum-27/Win-27");
  assert.equal(deskDatesIn("NBP gas day 2026-12-04: long residual"), "NBP gas day Fri 4 Dec: long residual");
  assert.equal(deskDatesIn("TTF 2027-01 at the close of 2026-12-02"), "TTF Jan-27 at the close of 2 Dec");
  assert.equal(deskDatesIn("as of 2026-12-03T10:00:00Z"), "as of 2026-12-03T10:00:00Z");
  assert.equal(deskDay("2026-02-30"), "2026-02-30");
});

/* ------------------------------------------------------------------ B9 / B11 / B10 */

test("B9: clock skew under 30 s says nothing, to 2 min a top-bar mark, above it the line", async () => {
  const { clockSkewLevel } = await import("../src/app/data/screenFreshness.ts");
  assert.equal(clockSkewLevel({ clockSkewMs: 20_000 }), "none");
  assert.equal(clockSkewLevel({ clockSkewMs: -45_000 }), "marker");
  assert.equal(clockSkewLevel({ clockSkewMs: 150_000 }), "banner");
  assert.equal(clockSkewLevel({ clockSkewMs: null }), "none");
  const notice = source("components/ConnectionNotice.tsx");
  assert.ok(notice.includes("data-connection-clock"), "the clock joins the connection line, never a second banner");
});

test("B11: the board is one tab stop; arrows move by row and column", async () => {
  const { rovingNext } = await import("../src/components/ui/rovingGrid.ts");
  const rows = [10, 10, 2];
  assert.deepEqual(rovingNext(rows, { row: 0, col: 0 }, "ArrowRight"), { row: 0, col: 1 });
  assert.deepEqual(rovingNext(rows, { row: 1, col: 7 }, "ArrowDown"), { row: 2, col: 1 });
  assert.deepEqual(rovingNext(rows, { row: 0, col: 0 }, "ArrowUp"), { row: 0, col: 0 });
  assert.deepEqual(rovingNext(rows, { row: 1, col: 3 }, "End"), { row: 1, col: 9 });
  assert.equal(rovingNext(rows, { row: 0, col: 0 }, "Enter"), null);
  assert.ok(source("components/traderBoard/TraderBoardPanels.tsx").includes('useRovingGrid(boardRef, ".trader-cell-button"'));
});

test("B10: Ctrl K finds contracts and counterparties; the footer names today's areas", async () => {
  const { contractCommands, counterpartyCommands, filterPaletteCommands } = await import("../src/app/experience/commandPalette.ts");
  const commands = [...contractCommands([{ key: "M1", label: "Jan-27" }], ["NBP", "TTF"]), ...counterpartyCommands(["Rhinmark Handel GmbH"])];
  assert.equal(commands.find((command) => command.label === "TTF Jan-27")?.target.contract, "M1:TTF");
  assert.equal(commands.find((command) => command.label === "Jan-27")?.target.contract, "M1:TTF");
  assert.equal(commands.find((command) => command.label === "Rhinmark Handel GmbH")?.target.counterparty, "Rhinmark Handel GmbH");
  assert.ok(typeof filterPaletteCommands === "function");
  assert.ok(!en["experience.palette.keyboard_help"].includes("Desk, Deals"));
  assert.ok(source("components/MarketCockpit.tsx").includes('data-ops-link="cargoes"'));
  assert.ok(source("components/RegasAuctionPanel.tsx").includes('t("regas.form.discard_confirm")'));
});

test("B16: a first-use tip waits while the page reads, and can be turned off for good", () => {
  const hints = source("components/ui/FirstUseHints.tsx");
  assert.ok(hints.includes("pageIsLoading()"));
  assert.ok(hints.includes("data-hints-never"));
  assert.equal(en["hints.never"], "Don't show tips again");
});
