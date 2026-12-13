/**
 * Opportunities (key 1, web client design) and the design amendments that touch it: the ranked
 * list, a case's room in neutral words, the two reference figures (amendment 1), time zones on
 * every deadline (amendment 2), the screen's states and layouts, the desk line (amendment 4),
 * tenor explanations (amendment 7). The clock is pinned.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  dueElsewhere,
  deadlineLines,
  rankedItems,
  regasRoom,
  screenLayout,
  screenStacks,
  screenState,
  signedText,
} from "../src/app/model/opportunitiesScreenModel.ts";
import { caseSteps, CASE_WORDS } from "../src/app/model/regasCaseModel.ts";
import { countdown, deskTimeZone, zonedClock } from "../src/components/ui/countdownModel.ts";
import { deskLimitParts, deskLine } from "../src/app/model/deskLineModel.ts";
import { liveIndicatorState } from "../src/components/ui/liveIndicatorModel.ts";
import { quoteAge } from "../src/components/ui/countdownModel.ts";
import { oppListAllLabel, spreadInputStale } from "../src/app/model/opportunitiesScreenModel.ts";
import { fundamentalSections } from "../src/components/traderBoard/fundamentalSections.ts";
import { tenorTitle } from "../src/app/model/tenorTerms.ts";

const NOW = Date.parse("2026-12-03T11:22:00Z");
const en = JSON.parse(readFileSync(new URL("../src/i18n/en.json", import.meta.url), "utf8")) as Record<string, string>;
const zh = JSON.parse(readFileSync(new URL("../src/i18n/zh.json", import.meta.url), "utf8")) as Record<string, string>;

const at = (minutes: number) => new Date(NOW + minutes * 60_000).toISOString();

function regasCase(id: string, closesIn: number, state = "open", hub = "TTF", extra: Record<string, unknown> = {}) {
  return {
    case_id: id, book_id: "b", title: `Case ${id}`, terminal_id: "t", terminal_name: "Terminal", hub,
    counterparty_id: null, counterparty_name: "Owner", state, auction_opens_at_utc: null,
    auction_closes_at_utc: at(closesIn), offer_expires_at_utc: null, notice_key: null, version: 1,
    created_by: "a", created_at_utc: at(-600), updated_by: "a", updated_at_utc: at(-600),
    closed_by: null, closed_at_utc: null, close_note: null, position_seam: null, ...extra,
  } as never;
}

function opportunity(id: string, deadlineIn: number | null, subject = "TTF → THE", state = "actionable") {
  return {
    opportunity_id: id, state, subject, claim: id, deadline_utc: deadlineIn === null ? null : at(deadlineIn),
    expires_at_utc: at(10_000), rank: null,
  };
}

test("one ranked list: open items by the time left, then the rest; closed cases last, gone after a day", () => {
  const list = { lanes: { must_act: { items: [opportunity("o1", 300), opportunity("gone", 10, "x", "expired")] }, could_act: { items: [opportunity("o2", null)] } } } as never;
  const cases = [
    regasCase("r1", 45),
    regasCase("won", -120, "won", "TTF", { closed_at_utc: at(-60) }),
    regasCase("old", -3000, "lost", "TTF", { closed_at_utc: at(-2000) }),
  ];
  assert.deepEqual(rankedItems(list, cases, NOW).map((item) => item.key), ["regas:r1", "opp:o1", "opp:o2", "regas:won"]);
});

test("a case's room is in neutral words; the API's maximum bid is the price at target margin", () => {
  const base = { computed: true, missing: [], missing_labels: [], simulated: false, illustration: null, hand_entered: [], defaults: [], grade: "A", currency: "EUR", quotation: "per_mwh", as_of_utc: at(0), max_bid_quoted: "1.250" } as const;
  assert.deepEqual(regasRoom({ ...base, state: "room", level: "1.000", headroom: "0.250" } as never), { kind: "room", targetPrice: "1.250", breakEven: null, level: "1.000", room: "0.250", unit: "EUR/MWh" });
  // Audit EN-16: the break-even slot price travels with the row when the answer holds it.
  const held = regasRoom({ ...base, state: "room", level: "0.400", headroom: "2.966", max_bid_quoted: "3.366", break_even_slot_quoted: "3.613" } as never);
  assert.equal(held?.breakEven, "3.613");
  for (const dict of [en, zh]) {
    assert.match(dict["opp.regas.line_room_break_even"], /\{\{break_even\}\}/);
    assert.doesNotMatch(dict["opp.regas.line_room_break_even"], /maximum bid|bid at most|not held|未持有/);
  }
  const screen = readFileSync(new URL("../src/components/opportunities/OpportunitiesScreen.tsx", import.meta.url), "utf8");
  assert.match(screen, /room\.breakEven !== null\s*\?\s*t\("opp\.regas\.line_room_break_even"/);
  assert.equal(regasRoom({ ...base, state: "stop", level: "1.300", headroom: "-0.050" } as never)?.kind, "not_viable");
  assert.equal(regasRoom({ ...base, state: "at_limit", level: "1.250", headroom: "0" } as never)?.kind, "at_target");
  assert.equal(regasRoom({ ...base, state: "no_level", level: null, headroom: null } as never)?.kind, "no_level");
  assert.equal(regasRoom({ ...base, computed: false, state: "missing_inputs" } as never)?.kind, "not_valued");
  assert.equal(regasRoom(null), null);
  assert.equal(signedText("-0.04", 3), "−0.040");
  assert.equal(signedText("0.273", 3), "+0.273");
});

test("amendment 1: two reference figures, never a maximum or a limit", () => {
  // The panel names both reference figures itself (main's regas contract model): the wrapper
  // passes those keys through and adds no figure of its own (review round 3).
  assert.equal(en["regas.answer.bid_at_most"], "Price at target margin");
  assert.equal(en["regas.answer.break_even_slot"], "Break-even slot price");
  assert.equal(CASE_WORDS["regas.answer.bid_at_most"], undefined);
  assert.equal(CASE_WORDS["regas.cost.max_bid"], undefined);
  const wrapper = readFileSync(new URL("../src/components/opportunities/RegasCaseScreen.tsx", import.meta.url), "utf8");
  assert.doesNotMatch(wrapper, /opp-case-refs|not_held/, "no second set of reference figures");
  // The state names still read as the design's words, never "Stop".
  assert.equal(en[CASE_WORDS["regas.state.stop"]], "not viable at this level");
  // No case or Opportunities string says maximum, limit or stop.
  for (const [key, value] of Object.entries(en)) {
    if (!key.startsWith("opp.") || key === "opp.drawer.order_note") continue;
    assert.doesNotMatch(value, /\b(maximum|max|limit|limits|stop)\b/i, key);
  }
  for (const key of Object.values(CASE_WORDS)) {
    assert.ok(en[key] && zh[key], key);
    assert.doesNotMatch(en[key], /\b(maximum|max|limit|stop)\b/i, key);
  }
});

test("the case's steps: Quote, Netback, Outcome follow the case", () => {
  assert.deepEqual(caseSteps(null).map((step) => step.state), ["todo", "locked", "locked"]);
  const open = { case: { state: "open" }, answer: { computed: true } } as never;
  assert.deepEqual(caseSteps(open).map((step) => `${step.id}:${step.state}:${step.detail}`), ["quote:done:done", "netback:now:running", "outcome:locked:after_result"]);
  const won = { case: { state: "won" }, answer: { computed: true } } as never;
  assert.equal(caseSteps(won)[2].detail, "won");
  const missing = { case: { state: "open" }, answer: { computed: false } } as never;
  assert.deepEqual(caseSteps(missing).map((step) => step.state), ["attn", "locked", "locked"]);
  // Every step line the model can produce (each case state, quoted or not, and no case), and the
  // panel's neutral first step while a case is being created, says something in both languages.
  const produced = new Set<string>(["opp.case.step.quote.new"]);
  const inputs = [null, ...(["open", "won", "lost", "lapsed"] as const).flatMap((state) =>
    [true, false].map((computed) => ({ case: { state }, answer: { computed } }) as never))];
  for (const input of inputs) for (const step of caseSteps(input)) {
    produced.add(`opp.case.step.${step.id}`);
    produced.add(`opp.case.step.${step.id}.${step.detail}`);
  }
  assert.ok(produced.size >= 14, `too few step keys: ${produced.size}`);
  for (const key of produced) {
    assert.ok(typeof en[key] === "string" && en[key].length > 0, `en lacks ${key}`);
    assert.ok(typeof zh[key] === "string" && zh[key].length > 0, `zh lacks ${key}`);
    assert.notEqual(zh[key], en[key], `zh copies en for ${key}`);
  }
});

test("amendment 2: GB items in UK time, the continent in CET or CEST by date; every deadline shows its zone", () => {
  assert.equal(deskTimeZone("NBP"), "Europe/London");
  assert.equal(deskTimeZone(["TTF", "Gate"]), "Europe/Berlin");
  assert.equal(deskTimeZone("Isle of Grain slot"), "Europe/London");
  assert.equal(countdown(at(40), NOW, "Europe/London")?.at, "12:02 UK");
  assert.equal(countdown(at(40), NOW, "Europe/Berlin")?.at, "13:02 CET");
  const summer = Date.parse("2026-07-03T11:22:00Z");
  assert.equal(countdown(summer + 40 * 60_000, summer, "Europe/Berlin")?.at, "14:02 CEST");
  assert.equal(countdown(summer + 40 * 60_000, summer, "Europe/London")?.at, "13:02 UK");
  // The top bar's two clocks.
  assert.equal(zonedClock(NOW, "Europe/London"), "11:22 UK");
  assert.equal(zonedClock(NOW, "Europe/Berlin"), "12:22 CET");
  const items = rankedItems(null, [regasCase("gb", 90, "open", "NBP"), regasCase("nl", 30)], NOW);
  const lines = deadlineLines(items, [], NOW, { auction: (item) => (item as { title: string }).title, opportunity: () => "" });
  assert.deepEqual(lines.map((line) => line.timeZone), ["Europe/Berlin", "Europe/London"]);
  const due = dueElsewhere([{ kind: "nomination", id: "n", title: "Renomination", simulated: false, as_of: null, hub: "NBP", deadline_utc: at(20) } as never], [], NOW);
  assert.equal(due[0].timeZone, "Europe/London");
  assert.equal(due[0].where, "operations");
});

test("the screen's states and layouts", () => {
  const base = { pricesLoading: false, listLoading: false, pricesFailed: false, listFailed: false, priced: 0, stale: 0, items: 0 };
  assert.equal(screenState({ ...base, pricesFailed: true, listFailed: true }), "error");
  assert.equal(screenState({ ...base, pricesLoading: true }), "loading");
  assert.equal(screenState(base), "empty");
  assert.equal(screenState({ ...base, priced: 4, stale: 4 }), "stale");
  assert.equal(screenState({ ...base, priced: 4, stale: 1 }), "ready");
  assert.equal(screenLayout(2560), "ultra");
  assert.equal(screenLayout(1920), "wide");
  assert.equal(screenLayout(1440), "desk");
  assert.equal(screenLayout(1366), "desk");
  assert.equal(screenLayout(1024), "tablet");
  assert.equal(screenLayout(390), "phone");
  // 1280 x 800 stacks the desk layout (no sideways clipping); 1366 and up keep the 1440 board.
  assert.equal(screenStacks(1280), true);
  assert.equal(screenStacks(1359), true);
  assert.equal(screenStacks(1366), false);
  assert.equal(screenStacks(1920), false);
  assert.equal(screenStacks(1024), false);
});

test("amendment 4: the desk line's P&L (an estimate), the largest mandate use or a breach, the selected net", () => {
  const today = {
    front_month: "Jan-27",
    rows: [
      { key: "key_figures", tightest_limit: { name: "NBP mandate", utilisation_pct: 82.4, status: "watch", counts: { breach: 0, watch: 1, expired: 0, shown: 1 }, simulated: false }, position: { front_month: { label: "Front month", value: -1200, unit: "MWh", state: "current", simulated: false } } },
      { key: "changes" },
      { key: "book", hubs: [
        { hub: "TTF", day_pnl_change: { value: 1200, unit: "EUR", state: "current", simulated: false } },
        { hub: "THE", day_pnl_change: { value: -200, unit: "EUR", state: "stale", simulated: false } },
        { hub: "NBP", day_pnl_change: { empty: { code: "none" } } },
      ] },
    ],
  } as never;
  const line = deskLine(today, null);
  assert.deepEqual(line.pnl, [{ value: 1000, unit: "EUR", estimate: true, simulated: false, stale: true }]);
  assert.equal(line.mandate?.name, "NBP mandate");
  assert.equal(line.mandate?.breach, false);
  // Review round 3, A4: the server's front-month figure sums across hubs; the line never shows it.
  assert.equal(line.position, null);
  assert.equal(line.mandate?.kind, "mandate");
  const front = deskLine(today, { contract: "Jan-27", nets: [{ hub: "NBP", net: 631797, unit: "th/d" }, { hub: "TTF", net: 667, unit: "MW" }], selected: false });
  assert.equal(front.position?.selected, false);
  assert.deepEqual(front.position?.hubs.map((item) => `${item.hub} ${item.value} ${item.unit}`), ["NBP 631797 th/d", "TTF 667 MW"]);
  const chosen = deskLine(today, { contract: "Q1-27", nets: [{ hub: "NBP", net: 15000, unit: "th/d" }, { hub: "TTF", net: 40, unit: "MW" }, { hub: "ZTP", net: null, unit: null }] });
  assert.deepEqual(chosen.position?.hubs, [{ hub: "NBP", value: 15000, unit: "th/d" }, { hub: "TTF", value: 40, unit: "MW" }]);
  assert.equal(chosen.position?.selected, true);
  assert.deepEqual(deskLine(null, null), { pnl: [], mandate: null, position: null });
});

test("audit EN-15: a breach is said of the limit in breach, never beside another limit's percentage", () => {
  const note = { code: "MANDATE_HUB_OUTSIDE", params: { hub: "NBP", ref: "deal-1" }, text: "NBP is outside the mandate (deal-1)" };
  const watch = { name: "TTF desk trader", kind: "mandate", utilisation_pct: 93, status: "watch", simulated: false };
  const keyFigures = (limit: Record<string, unknown>) => ({ rows: [{ key: "key_figures", tightest_limit: limit }] }) as never;
  const counts = { breach: 1, watch: 1, expired: 0, shown: 2, limits_breached: 1 };
  // The server names the breached mandate: the line shows it, its reason and no percentage.
  const named = deskLine(keyFigures({ ...watch, counts, breached: [{ kind: "mandate", id: "DEMO-UK-1", name: "NBP desk trader", limit_kind: "mandate", status: "breach", utilisation_pct: null, breach_notes: [note] }] }), null).mandate;
  assert.equal(named?.breach, true);
  assert.equal(named?.name, "NBP desk trader");
  assert.equal(named?.value, null);
  assert.deepEqual(deskLimitParts(named), { pct: null, reason: { kind: "note", note }, count: null });
  // An older server that only counts: the 93% stays a use, and the count is said on its own.
  const counted = deskLine(keyFigures({ ...watch, counts }), null).mandate;
  assert.equal(counted?.breach, false);
  assert.equal(counted?.name, "TTF desk trader");
  assert.deepEqual(deskLimitParts(counted), { pct: 93, reason: null, count: { key: "deskline.limits_in_breach", count: 1 } });
  // The largest use is itself in breach: its own name, percentage and reason.
  const own = deskLine(keyFigures({ ...watch, utilisation_pct: 104, status: "breach", counts: { ...counts, limits_breached: 2 }, breached: [{ kind: "mandate", id: "DEMO-NL-1", name: "TTF desk trader", status: "breach", utilisation_pct: 104, breach_notes: [] }, { kind: "mandate", id: "DEMO-UK-1", name: "NBP desk trader", status: "breach", utilisation_pct: null, breach_notes: [note] }] }), null).mandate;
  assert.equal(own?.name, "TTF desk trader");
  assert.deepEqual(deskLimitParts(own), { pct: 104, reason: null, count: { key: "deskline.breaches", count: 2 } });
  for (const key of ["deskline.limits_in_breach_one", "deskline.limits_in_breach_other", "deskline.limit_expired"]) assert.ok(en[key] && zh[key], key);
});

test("review of EN-15: a breach keeps its simulated flag and its reasons are matched by id", () => {
  const keyFigures = (limit: Record<string, unknown>) => ({ rows: [{ key: "key_figures", tightest_limit: limit }] }) as never;
  const counts = { breach: 1, watch: 1, expired: 0, shown: 2, limits_breached: 1 };
  const watch = { name: "TTF desk trader", kind: "mandate", utilisation_pct: 93, status: "watch", simulated: false, why: { subject: "mandate", id: "M-1" } };
  const credit = { kind: "credit", id: "CP-1", name: "Example Energy", status: "breach", utilisation_pct: 120, breach_notes: [], simulated: true };
  assert.equal(deskLine(keyFigures({ ...watch, counts, breached: [credit] }), null).mandate?.simulated, true);
  // Two mandates of one display name: the shown one's reasons are its own, found by id.
  const mine = { code: "MANDATE_TENOR", params: {} };
  const theirs = { code: "MANDATE_HUB_OUTSIDE", params: {} };
  const shown = { ...watch, status: "breach", why: { subject: "mandate", id: "M-2" } };
  const breached = [
    { kind: "mandate", id: "M-1", name: "TTF desk trader", status: "breach", utilisation_pct: null, breach_notes: [theirs] },
    { kind: "mandate", id: "M-2", name: "TTF desk trader", status: "breach", utilisation_pct: 93, breach_notes: [mine] },
  ];
  assert.deepEqual(deskLine(keyFigures({ ...shown, counts, breached }), null).mandate?.reasons, [mine]);
});

test("amendment 7: tenor and term abbreviations explain themselves on hover", () => {
  assert.equal(tenorTitle("WDNW")?.key, "term.tenor.wdnw");
  assert.equal(tenorTitle("BOM")?.key, "term.tenor.bom");
  assert.deepEqual(tenorTitle("Win-27"), { key: "term.tenor.winter", values: { label: "Win-27", year: "2027", next: "2028" } });
  assert.deepEqual(tenorTitle("Q2-27"), { key: "term.tenor.quarter", values: { label: "Q2-27", from: "Apr", to: "Jun", year: "2027" } });
  assert.equal(tenorTitle("Jan-27")?.key, "term.tenor.month");
  assert.equal(tenorTitle("level")?.key, "term.level");
  assert.equal(tenorTitle("room")?.key, "term.room");
  assert.equal(tenorTitle("TTF"), null);
  for (const key of ["term.tenor.wd", "term.tenor.da", "term.tenor.we", "term.tenor.wdnw", "term.tenor.bom", "term.tenor.month", "term.tenor.quarter", "term.tenor.winter", "term.tenor.summer", "term.tenor.cal", "term.level", "term.room"]) {
    assert.ok(en[key] && zh[key], key);
  }
});

test("amendment 6: nothing below 12 px; Compact table numerals 13 px, Comfortable 14 px", () => {
  const tokens = readFileSync(new URL("../src/styles/tokens.css", import.meta.url), "utf8");
  assert.match(tokens, /--ds-text-xs:\s*12px/);
  const sizes = [...tokens.matchAll(/--ds-text-[a-z]+:\s*(\d+)px/g)].map((m) => Number(m[1]));
  assert.ok(sizes.every((size) => size >= 12), sizes.join(","));
});

test("amendment 3: no green Live while a shown source is delayed; a delayed cell says its age", () => {
  // The indicator's state, from what is on screen.
  assert.equal(liveIndicatorState("live", 2), "live_delayed");
  assert.equal(liveIndicatorState("live", 0), "live");
  assert.equal(liveIndicatorState("live", 0, true), "simulated");
  assert.equal(liveIndicatorState("connecting", 0, true), "simulated");
  assert.equal(liveIndicatorState("live", 1, true), "live_delayed");
  assert.equal(liveIndicatorState("offline", 0, true), "offline");
  // The watch tone is a stylesheet rule: the only part read from source.
  const css = readFileSync(new URL("../src/components/ui/liveIndicator.css", import.meta.url), "utf8");
  assert.match(css, /data-live-state="live_delayed"\] \.ds-live-dot \{\s*background: var\(--ds-status-watch\)/);
  // A delayed cell says its age.
  const now = Date.parse("2026-12-03T11:00:00Z");
  assert.equal(quoteAge("2026-12-03T10:22:00Z", now), "38 min");
  assert.equal(quoteAge("2026-12-03T08:20:00Z", now), "2 h 40 min");
  assert.equal(quoteAge(null, now), "");
  // A spread is marked stale only when an input of its own tenor is stale (review item 5).
  const rows = [{ pair: "TTF-NBP", hub: "TTF", reference: "NBP" }] as never;
  const cells = { DA: { TTF: { stale: false }, NBP: { stale: false } }, M1: { TTF: { stale: true }, NBP: { stale: false } } };
  assert.equal(spreadInputStale("TTF-NBP", rows, cells, "da"), false);
  assert.equal(spreadInputStale("TTF-NBP", rows, cells, "ma"), true);
  assert.equal(spreadInputStale("ZTP-NBP", rows, cells, "ma"), false);
});


test("the landing states a count or an empty list only after its read has completed (audit EN-07)", () => {
  const t = (key: string, options?: Record<string, unknown>) => (options ? `${key}:${JSON.stringify(options)}` : key);
  assert.equal(oppListAllLabel(t, 0, true), "opp.list.all_pending");
  assert.equal(oppListAllLabel(t, 0, false), 'opp.list.all:{"count":0}');
  const outages = (input: Parameters<typeof fundamentalSections>[0]) =>
    fundamentalSections(input, t).find((section) => section.key === "outages")!.lines.map((line) => line.key);
  assert.deepEqual(outages({ outages: null }), ["outage-unread"]);
  assert.deepEqual(outages({}), ["outage-unread"]);
  assert.deepEqual(outages({ outages: [] }), ["outage-none"]);
});

test("the landing's scrolling regions are named apart from their panels and no header is blank (audit EN-08)", () => {
  const screen = readFileSync(new URL("../src/components/opportunities/OpportunitiesScreen.tsx", import.meta.url), "utf8");
  const regions = [...screen.matchAll(/role="region"([^>]*)>/g)].map((match) => match[1]);
  assert.ok(regions.length >= 2);
  // A region labelled by its panel's heading is a second landmark of the same name (landmark-unique).
  for (const attributes of regions) assert.match(attributes, /aria-label=\{t\("opp\.[a-z_.]+list_label"\)\}/);
  const board = readFileSync(new URL("../src/components/traderBoard/TraderBoardPanels.tsx", import.meta.url), "utf8");
  // A column header names its column, visibly or not (empty-table-header).
  assert.doesNotMatch(board, /header: ""/);
  assert.match(board, /id: "detail", header: <span className="ds-visually-hidden">\{t\("board\.fund\.detail"\)\}<\/span>/);
});
