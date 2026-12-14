/**
 * The review of stage 1 (three areas): each defect the layout review and the code review named,
 * pinned where a unit test can reach it. Item numbers are the code review's unless marked
 * "layout".
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

import {
  caseTimeZone,
  chartHeightStep,
  deadlineLines,
  engineDeadline,
  type OppItem,
} from "../src/app/model/opportunitiesScreenModel.ts";
import { caseStage, caseSteps } from "../src/app/model/regasCaseModel.ts";
import { deadlineBadge, enteredAt } from "../src/app/model/regasAuctionModel.ts";
import { selectionNets } from "../src/app/model/deskLineModel.ts";
import { boardDelayedHubs, delayedSourceCount } from "../src/app/model/traderBoardModel.ts";
import { countdown, countdownWords, EN_COUNTDOWN_WORDS, UK_TIME_ZONE } from "../src/components/ui/countdownModel.ts";
import { layerAboveDrawer, outsideDrawer, returnFocusTarget } from "../src/components/ui/drawerFocus.ts";
import { bareShortcutCommand, shortcutsSuspended } from "../src/app/experience/commandPalette.ts";
import { BARE_SHORTCUT_BINDINGS, shortcutListRows } from "../src/app/host/workstation.ts";
import { parkedBackTarget } from "../src/app/navigation/modeNavigation.ts";
import { MARKET_TIME_ZONE } from "../src/app/time/timeFormat.ts";

const WEB_SRC = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "src");
const en = JSON.parse(readFileSync(path.join(WEB_SRC, "i18n/en.json"), "utf8")) as Record<string, string>;
const zh = JSON.parse(readFileSync(path.join(WEB_SRC, "i18n/zh.json"), "utf8")) as Record<string, string>;
const NOW = Date.parse("2026-12-03T11:22:00Z");
const at = (minutes: number) => new Date(NOW + minutes * 60_000).toISOString();

/* ------------------------------------------------------------------ 1: keys inside layers */

/** A stand-in for an element: `closest` answers from the selectors it is "inside". */
function node(inside: string[]) {
  return { closest: (selector: string) => (selector.split(",").some((part) => inside.includes(part.trim())) ? {} : null) };
}
const page = (open: string[]) => ({ querySelector: (selector: string) => (selector.split(",").some((part) => open.includes(part.trim())) ? {} : null) });

test("1: a bare key inside a native dialog, a sheet, a menu or a listbox is the user's typing", () => {
  assert.equal(shortcutsSuspended(node(["dialog"]), page([])), true, "focus in a native <dialog>");
  assert.equal(shortcutsSuspended(node(["[role=menu]"]), page([])), true);
  assert.equal(shortcutsSuspended(node(["[role=listbox]"]), page([])), true);
  assert.equal(shortcutsSuspended(node(["input"]), page([])), true);
  // Focus outside, but a dialog (or a sheet, the same element) is open on the page.
  assert.equal(shortcutsSuspended(node([]), page(["dialog[open]"])), true);
  assert.equal(shortcutsSuspended(node([]), page(["[aria-modal=true]"])), true);
  assert.equal(shortcutsSuspended(node([]), page([])), false);
  assert.equal(shortcutsSuspended(null, page([])), false);
});

test("1: during IME composition, with any modifier, or on a repeat, a bare key does nothing", () => {
  const press = (key: string, extra: Record<string, unknown> = {}) => bareShortcutCommand({ key, ...extra }, false, null, NOW);
  assert.equal(press("1").commandId, "navigate.mode.opportunities");
  for (const modifier of ["ctrlKey", "metaKey", "altKey", "shiftKey", "isComposing", "repeat"]) {
    assert.equal(press("1", { [modifier]: true }).commandId, null, modifier);
    assert.equal(press("g", { [modifier]: true }).pendingG, null, `${modifier} does not arm G`);
  }
  // G then C within the window; not after it.
  assert.equal(bareShortcutCommand({ key: "c" }, false, NOW - 500, NOW).commandId, "navigate.mode.contracts");
  assert.equal(bareShortcutCommand({ key: "c" }, false, NOW - 5_000, NOW).commandId, null);
});

/* ------------------------------------------------------------------ 9: one staleness */

test("9: the top bar counts the hubs the board marks delayed, and Today's other figures, once each", () => {
  const cell = (hub: string, stale: boolean, status = "priced") => ({ hub, stale, status, published: null, observedAt: "2026-12-03T10:00:00Z" }) as never;
  const cells = { DA: { NBP: cell("NBP", true), TTF: cell("TTF", false) }, M1: { NBP: cell("NBP", true), THE: cell("THE", true, "no_source") } };
  assert.deepEqual(boardDelayedHubs(cells), ["NBP"], "a hub once; a cell with no price is not delayed");
  assert.equal(delayedSourceCount(["NBP"], []), 1, "the board alone turns the indicator amber");
  assert.equal(delayedSourceCount(["NBP"], [{ key: "price:nbp" }]), 1, "the same hub from Today is not counted twice");
  assert.equal(delayedSourceCount(["NBP"], [{ key: "storage" }]), 2);
  assert.equal(delayedSourceCount([], []), 0);
});

/* ------------------------------------------------------------------ 6: the case's references */

test("round 3 B1: one stage from one clock; a passed deadline says what happened and when, in the case's zone", () => {
  const open = (minutes: number) => ({ state: "open", auction_closes_at_utc: at(minutes) });
  assert.equal(caseStage(open(30), NOW), "running");
  assert.equal(caseStage(open(-5), NOW), "awaiting_result");
  assert.equal(caseStage({ state: "won", auction_closes_at_utc: at(-60) }, NOW), "won");
  const closed = caseSteps({ case: open(-5), answer: { computed: true } } as never, NOW);
  assert.deepEqual(closed.map((step) => `${step.id}:${step.state}:${step.detail}`), ["quote:done:done", "netback:done:done", "outcome:now:awaiting_result"]);
  // Never "Closes in closed": what happened, the time and the zone.
  assert.deepEqual(deadlineBadge("close", "2026-12-03T10:27:00Z", "Europe/Amsterdam", NOW), { key: "regas.closed_at_badge", values: { at: "11:27 CET" } });
  assert.deepEqual(deadlineBadge("offer", "2026-12-03T10:42:00Z", "Europe/London", NOW), { key: "regas.lapsed_at_badge", values: { at: "10:42 UK" } });
  assert.equal(deadlineBadge("close", at(90), "Europe/London", NOW).key, "regas.closes_in");
  assert.equal(enteredAt("2026-12-03T09:42:00Z", "Europe/London", NOW), "09:42 UK");
  for (const key of ["regas.closed_at_badge", "regas.lapsed_at_badge", "regas.answer.reference_line", "opp.case.step.outcome.awaiting_result", "opp.regas.status.awaiting_result"]) {
    assert.ok(en[key] && zh[key] && en[key] !== zh[key], key);
  }
});

/* ------------------------------------------------------------------ 8: the desk line's nets */

test("8: the selected contract's nets come from the ladder; flat is not 'no deals'; reading until it answers", () => {
  const contract = { key: "M1", label: "Jan-27" };
  const board = { M1: { NBP: { net: 0, unit: "th/d" }, TTF: { net: 0, unit: "MW" } } };
  assert.equal(selectionNets(null, board, 3, ["NBP"]), null);
  assert.equal(selectionNets(contract, null, null, ["NBP"])?.state, "reading");
  assert.equal(selectionNets(contract, board, 0, ["NBP", "TTF"])?.state, "no_deals");
  assert.equal(selectionNets(contract, board, 4, ["NBP", "TTF"])?.state, "flat");
  const held = selectionNets(contract, { M1: { NBP: { net: 631_797, unit: "th/d" } } }, 4, ["NBP", "TTF"]);
  assert.equal(held?.state, "held");
  assert.deepEqual(held?.nets, [{ hub: "NBP", net: 631_797, unit: "th/d" }, { hub: "TTF", net: null, unit: null }]);
});

/* ------------------------------------------------------------------ 11: the shortcut list */

test("11: every row of the shortcut list has its words in English and Chinese, and the bare keys are listed", () => {
  const rows = shortcutListRows();
  for (const row of rows) {
    const key = `shortcuts.${row.id}`;
    assert.ok(en[key], `en lacks ${key}`);
    assert.ok(zh[key], `zh lacks ${key}`);
    assert.notEqual(zh[key], en[key], `zh copies en for ${key}`);
  }
  assert.ok(en["shortcuts.or"] && zh["shortcuts.or"]);
  const shown = rows.flatMap((row) => [row.binding, row.also].filter(Boolean));
  for (const binding of ["1", "2", "3", "G C", "G A", "G S", "G H"]) assert.ok(shown.includes(binding), `${binding} is listed`);
  assert.equal(Object.keys(BARE_SHORTCUT_BINDINGS).length, 7);
  assert.equal(new Set(rows.map((row) => row.id)).size, rows.length, "one row per id");
});

/* ------------------------------------------------------------------ 12 and 19: drawers */

test("12: a drawer leaves Esc to a dialog, the command bar, a menu or a list above it", () => {
  assert.equal(layerAboveDrawer(page(["[aria-modal=true]"])), true, "the command palette");
  assert.equal(layerAboveDrawer(page(["dialog[open]"])), true);
  assert.equal(layerAboveDrawer(page(["[role=listbox]"])), true);
  assert.equal(layerAboveDrawer(page([])), false);
});

test("19: focus goes back to the last element focused outside any drawer, not the first opener", () => {
  const body = {};
  const first = { ...node([]), isConnected: true, name: "first" };
  const second = { ...node([]), isConnected: true, name: "second" };
  const inDrawer = { ...node([".nx-drawer"]), isConnected: true, name: "in-drawer" };
  assert.equal(outsideDrawer(inDrawer, body), null, "an element inside a drawer is not an opener");
  assert.equal(outsideDrawer(body as never, body), null);
  assert.equal(outsideDrawer(second, body), second);
  assert.equal(returnFocusTarget(second, first), second, "the drawer-to-drawer switch's opener");
  assert.equal(returnFocusTarget({ ...second, isConnected: false }, first), first);
  assert.equal(returnFocusTarget(null, null), null);
});

/* ------------------------------------------------------------------ 15: passed deadlines */

test("15: a passed deadline says 'passed 09:00'; an old date never reads as a bare weekday", () => {
  const passed = countdown("2026-12-03T08:00:00Z", NOW, MARKET_TIME_ZONE);
  assert.equal(passed?.past, true);
  assert.equal(passed?.headline, "passed 09:00");
  const old = countdown("2026-11-28T08:00:00Z", NOW, MARKET_TIME_ZONE);
  assert.ok(old && !/^(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b/.test(old.headline), `old date headline: ${old?.headline}`);
  assert.match(old!.headline, /passed .*28 Nov/);
});

/* ------------------------------------------------------------------ 17: zones */

test("17: a case is dated in its stated zone; the calendar's zone comes from its hubs and words", () => {
  const item = (hub: string, zone: string | null) => ({ hub, terminal_name: "Gate", inputs: zone ? { auction: { time_zone: zone } } : null }) as never;
  assert.equal(caseTimeZone(item("TTF", "Europe/London")), UK_TIME_ZONE, "the stated zone wins over the hub");
  assert.equal(caseTimeZone(item("NBP", "Europe/Amsterdam")), MARKET_TIME_ZONE);
  assert.equal(caseTimeZone(item("NBP", null)), UK_TIME_ZONE, "the hub only as a fallback");
  assert.equal(caseTimeZone(item("TTF", null)), MARKET_TIME_ZONE);
  const event = (key: string, hubs: string[], zoneWords: string[] = []) => ({ key, at: at(30), kind: "deadline", what: "Cut-off", size: null, until: null, hubs, zoneWords, touchesBook: false, source: "s" }) as never;
  const lines = deadlineLines([], [event("a", ["NBP"]), event("b", [], ["National Gas"]), event("c", ["THE"])], NOW, { auction: () => "", opportunity: () => "" });
  assert.deepEqual(lines.map((line) => [line.key, line.timeZone]), [["a", UK_TIME_ZONE], ["b", UK_TIME_ZONE], ["c", MARKET_TIME_ZONE]]);
});

/* ------------------------------------------------------------------ layout 3: one deadline per event */

test("layout 3: an open case's auction close is listed once, not again from the desk calendar", () => {
  const regas = {
    kind: "regas", key: "regas:case-1", deadlineMs: NOW + 30 * 60_000, rank: 1,
    item: { case_id: "case-1", state: "open", hub: "TTF", terminal_name: "Gate", inputs: null },
  } as unknown as OppItem;
  const calendar = [
    { key: "desk:regas_auction_close:case-1", at: at(30), kind: "deadline", what: "Regas auction closes", size: null, until: null, hubs: ["TTF"], touchesBook: false, source: "s" },
    { key: "desk:regas_auction_close:case-2", at: at(40), kind: "deadline", what: "Other auction", size: null, until: null, hubs: ["TTF"], touchesBook: false, source: "s" },
  ] as never;
  const lines = deadlineLines([regas], calendar, NOW, { auction: () => "Regas auction closes: Gate", opportunity: () => "" });
  assert.deepEqual(lines.map((line) => line.key), ["regas:case-1", "desk:regas_auction_close:case-2"]);
});

/* ------------------------------------------------------------------ layout 4d: an indication's deadline */

test("layout 4d: an indication shows its delivery period, not an expiry months out; under way once it started", () => {
  const months = (n: number) => new Date(NOW + n * 30 * 86_400_000).toISOString();
  assert.deepEqual(engineDeadline({ deadline_utc: at(90), period_start: months(5), period: "Sum-27" }, NOW), { kind: "deadline", iso: at(90) });
  assert.deepEqual(engineDeadline({ deadline_utc: null, period_start: months(5), period: "Sum-27/Win-27" }, NOW), { kind: "delivery" });
  assert.deepEqual(engineDeadline({ deadline_utc: null, period_start: at(-60), period: "2026-12" }, NOW), { kind: "under_way" });
  assert.deepEqual(engineDeadline({ deadline_utc: null, period_start: null, period: null }, NOW), { kind: "none" });
});

/* ------------------------------------------------------------------ 18: countdown words */

test("18: the countdown's words come from the strings; month short forms follow the desk's ('Sep')", () => {
  const t = (key: string, values?: Record<string, unknown>) => {
    const text = zh[key] ?? key;
    return text.replace(/\{\{(\w+)\}\}/g, (_, name: string) => String(values?.[name] ?? ""));
  };
  const words = countdownWords(t);
  assert.notEqual(words.minutes(8), EN_COUNTDOWN_WORDS.minutes(8), "Chinese minutes");
  assert.equal(words.months.length, 12);
  assert.equal(EN_COUNTDOWN_WORDS.months[8], "Sep");
  // Before the strings load, t answers with the key: the English words stand.
  assert.equal(countdownWords((key) => key).minutes(8), "8 min");
});

/* ------------------------------------------------------------------ 21: the back crumb */

test("21: a parked screen's back goes to the first tab offered; none offered, no crumb", () => {
  const task = (id: string, parked = false) => ({ id, parked }) as never;
  assert.equal((parkedBackTarget({ tasks: [task("map", true), task("board"), task("all")] }) as { id: string } | null)?.id, "board");
  assert.equal(parkedBackTarget({ tasks: [task("map", true)] }), null);
});

/* ------------------------------------------------------------------ layout 6: the chart's height */

test("layout 6: the chart fills a fixed panel's slack and settles where the panel follows its content", () => {
  assert.equal(chartHeightStep(280, 120, null), 398, "grows into the slack");
  assert.equal(chartHeightStep(280, -60, null), 218, "shrinks when it overflows");
  assert.equal(chartHeightStep(280, 4, null), null, "within the dead band");
  // The panel grew with the chart: the slack is the same after the grow, so it stops (error 185).
  assert.equal(chartHeightStep(298, 20, 20), null);
  assert.equal(chartHeightStep(298, 60, 20), null, "slack that did not fall is the panel's own padding");
  assert.equal(chartHeightStep(298, 10, 40), 306, "slack that fell: the panel is fixed, keep filling");
  assert.equal(chartHeightStep(150, -100, null), 140, "never under the minimum");
});

/* ------------------------------------------------------------------ 22: every token is defined */
// Held by tests/tokenFoundation.test.ts ("every variable a stylesheet reads is declared
// somewhere"), which covers every custom property, not only --ds-*, and still requires a --ds-*
// token to be declared in a stylesheet.
