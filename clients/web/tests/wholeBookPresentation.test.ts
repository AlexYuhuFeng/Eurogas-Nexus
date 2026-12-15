/**
 * The whole-book plan and a what-if's answer in a trader's reading order
 * (`src/app/model/wholeBookPresentation.ts`): identical gas days grouped into ranges, steps split
 * by the server's own `ahead` and cut-off fields, what caps the plan read off the payload, and the
 * verdict picked from the server's figures. The payloads are captured from the seeded demo desk
 * (tests/fixtures/wholeBook*.demo.json); nothing here works out a figure, so every figure a test
 * reads back is one the payload carries.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test, { after } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type { WholeBookAppliedChangeDTO, WholeBookImbalanceDTO, WholeBookNowStepDTO, WholeBookReadDTO, WholeBookWhatIfDTO } from "../src/api/wholeBook.ts";
import { splitPlans } from "../src/app/model/wholeBookModel.ts";
import { blockers, cargoDays, cashOutRanges, cutOffPassed, mergeDays, nextGasDay, planVerdict, notInTime, positionRows, replanFailure, splitActions, splitChanged, whatIfVerdict } from "../src/app/model/wholeBookPresentation.ts";
import { closeApiStoreHarness, loadApiStore } from "./support/apiStoreHarness.ts";

after(closeApiStoreHarness);

const fixture = <T>(name: string): T => JSON.parse(readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8")) as T;
const PLAN = fixture<WholeBookReadDTO>("wholeBookPlan.demo.json").plan!;
const WHAT_IF = fixture<{ what_if: WholeBookWhatIfDTO }>("wholeBookWhatIfAddCargo.demo.json").what_if;
const CARGO = WHAT_IF.asked.changes.find((change) => change.kind === "add_cargo")!;
const PLANNED_AT = Date.parse("2026-12-14T09:42:00Z");

test("the gas day after a day crosses months and years", () => {
  assert.equal(nextGasDay("2026-12-14"), "2026-12-15");
  assert.equal(nextGasDay("2026-12-31"), "2027-01-01");
  assert.equal(nextGasDay("2027-02-28"), "2027-03-01");
});

test("consecutive gas days showing the same figures are one range; a different figure or a gap starts another", () => {
  // The owner's demo: 45,500 MWh sent out every day with an empty tank, once a sentence per day.
  const days = Array.from({ length: 13 }, (_, at) => ({ day: `2026-12-${String(15 + at).padStart(2, "0")}`, send_out_mwh: 45500, tank_mwh: 0 }));
  const ranges = mergeDays(days, { first: (row) => row.day, same: (row) => `${row.send_out_mwh}|${row.tank_mwh}` });
  assert.deepEqual(ranges.map((range) => [range.first, range.last, range.rows, range.row.send_out_mwh]), [["2026-12-15", "2026-12-27", 13, 45500]]);
  const broken = mergeDays([...days.slice(0, 3), { ...days[3], send_out_mwh: 30000 }, ...days.slice(5)], { first: (row) => row.day, same: (row) => String(row.send_out_mwh) });
  assert.deepEqual(broken.map((range) => [range.first, range.last]), [
    ["2026-12-15", "2026-12-17"],
    ["2026-12-18", "2026-12-18"],
    ["2026-12-20", "2026-12-27"],
  ]);
  // The range keeps the per-day figure it was made of, and its last row: never a total.
  assert.equal(ranges[0].end.day, "2026-12-27");
});

test("cash-out by gas day: identical single days merge per hub and side; a span the server gave stays as it is", () => {
  const day = (first_day: string, mwh_per_day: number, amount: number, node = "TTF", side: "long" | "short" = "long", last_day = first_day): WholeBookImbalanceDTO => ({ node, side, first_day, last_day, mwh_per_day, price_per_mwh: 37.8575, amount });
  const rows = [day("2026-12-16", 6386, 241763.37), day("2026-12-17", 6386, 241763.37), day("2026-12-18", 6386, 241763.37), day("2026-12-19", 6386, 483526.74, "TTF", "long", "2026-12-20"), day("2026-12-17", 6386, 241763.37, "NBP")];
  const ranges = cashOutRanges(rows);
  assert.deepEqual(ranges.map((range) => [range.row.node, range.first, range.last, range.rows, range.row.amount]), [
    ["TTF", "2026-12-16", "2026-12-18", 3, 241763.37],
    ["NBP", "2026-12-17", "2026-12-17", 1, 241763.37],
    ["TTF", "2026-12-19", "2026-12-20", 1, 483526.74],
  ]);
  // The captured answer: seven rows the server gave, none of them identical, stay seven.
  assert.equal(cashOutRanges(splitPlans(WHAT_IF.plan).best!.imbalances).length, 7);
});

test("an added cargo's gas days are one table beside the cash-out at its hub; ranges where the figures repeat", () => {
  const best = splitPlans(WHAT_IF.plan).best!;
  const { ranges, rest } = cargoDays(CARGO, best.imbalances);
  // 13 gas days of send-out in the plan: four days with their own cash-out, the server's span of
  // 19-20 Dec split where the send-out changes (37,310 MWh on the 19th), then 21-27 Dec as one row.
  assert.deepEqual(ranges.map((range) => [range.first, range.last]), [
    ["2026-12-15", "2026-12-15"],
    ["2026-12-16", "2026-12-16"],
    ["2026-12-17", "2026-12-17"],
    ["2026-12-18", "2026-12-18"],
    ["2026-12-19", "2026-12-19"],
    ["2026-12-20", "2026-12-20"],
    ["2026-12-21", "2026-12-27"],
  ]);
  assert.equal(ranges[4].row.sendOutMwh, 37310);
  assert.equal(ranges[4].row.cashOut, ranges[5].row.cashOut, "both days sit beside the one span row");
  const last = ranges[ranges.length - 1];
  assert.equal(last.row.sendOutMwh, 45500);
  // The tank after a range is its last day's, as the server stated it.
  assert.equal(last.end.tankMwh, CARGO.planned!.find((row) => row.day === "2026-12-27")!.tank_mwh);
  // The span's own row is beside it, with its own amount over exactly those days.
  assert.equal(last.row.cashOut, best.imbalances!.find((row) => row.first_day === "2026-12-21"));
  // What is left to cash-out on no day of the cargo is listed on its own: today's, before it berths.
  assert.deepEqual(rest.map((row) => row.first_day), ["2026-12-14"]);
  // With the same send-out every day and no cash-out, 13 days are one range row.
  const quiet = cargoDays({ hub: "TTF", planned: CARGO.planned!.map((row) => ({ ...row, send_out_mwh: 45500 })) } as WholeBookAppliedChangeDTO, []);
  assert.deepEqual(quiet.ranges.map((range) => [range.first, range.last, range.rows]), [["2026-12-15", "2026-12-27", 13]]);
});

test("steps to take now are those whose cut-off is still ahead; a passed cut-off and a booking ahead are their own groups", () => {
  const steps = PLAN.now!.steps;
  const open = splitActions(steps, PLANNED_AT);
  assert.equal(open.now.length, steps.filter((step) => !step.ahead).length);
  assert.equal(open.passed.length, 0);
  // The soonest cut-off first: today's within-day flow at 10:00 UTC, the day-ahead flow at 13:00.
  assert.deepEqual(open.now.slice(0, 2).map((step) => [step.kind, step.by?.at_utc]), [
    ["flow", "2026-12-14T10:00:00+00:00"],
    ["flow", "2026-12-14T13:00:00+00:00"],
  ]);
  // At 03:00 UTC on 15 Dec the steps handed in by 02:00 have passed; tomorrow's trades are still to do.
  const next = splitActions(steps, Date.parse("2026-12-15T03:00:00Z"));
  assert.deepEqual([next.now.length, next.passed.length], [2, 4]);
  assert.ok(next.now.every((step) => step.day === "2026-12-15" && step.by?.at_utc === "2026-12-16T02:00:00+00:00"));
  const later = splitActions(steps, Date.parse("2026-12-16T03:00:00Z"));
  assert.deepEqual([later.now.length, later.passed.length], [0, open.now.length]);
  assert.ok(cutOffPassed(steps[0], Date.parse("2026-12-15T02:00:00Z")));
  // The what-if's bookings for later gas days are the server's `ahead`, never "now".
  const asked = splitActions(WHAT_IF.plan.now!.steps, PLANNED_AT);
  assert.deepEqual(asked.ahead.map((step) => step.kind), ["book_capacity", "book_capacity", "book_capacity"]);
  assert.ok(asked.now.every((step) => !step.ahead));
  // Soonest cut-off first; a step with no cut-off read comes after those with one.
  const step = (at: string | null, kind: WholeBookNowStepDTO["kind"]) => ({ ...steps[0], kind, by: at ? { ...steps[0].by!, at_utc: at } : null });
  const sorted = splitActions([step(null, "flow"), step("2026-12-14T13:00:00Z", "sell"), step("2026-12-14T11:00:00Z", "buy")], PLANNED_AT);
  assert.deepEqual(sorted.now.map((item) => item.kind), ["buy", "sell", "flow"]);
});

test("a what-if's changed steps come first; the steps that stay as they are are counted", () => {
  const { changed, stand } = splitChanged(WHAT_IF.plan.now!.steps);
  assert.equal(changed.length, 7);
  assert.equal(stand.length, 2);
  assert.ok(changed.every((step) => step.status === "new" || step.status === "changed"));
});

test("what caps the plan is read off the payload: limits with their figure and where they are fixed, outages with their cost", () => {
  const found = blockers({ steps: WHAT_IF.plan.now!.steps, restrictions: WHAT_IF.plan.restrictions, notPriced: WHAT_IF.plan.not_priced }, PLANNED_AT);
  assert.deepEqual(found.map((item) => item.code), ["restriction", "restriction", "held", "tradable_depth", "book_volume", "hours_left", "not_priced"]);
  assert.equal(found[found.length - 1].count, WHAT_IF.plan.not_priced);
  const depth = found.find((item) => item.code === "tradable_depth")!;
  assert.deepEqual([depth.count, depth.mwh, depth.fix?.page, depth.fix?.task], [1, 150000, "market", "curves"]);
  // Two steps at the book's own volume: the chip counts them and carries no single limit.
  const volume = found.find((item) => item.code === "book_volume")!;
  assert.deepEqual([volume.count, volume.mwh], [2, null]);
  const outage = found[0];
  assert.equal(outage.label, "Haldor field, Norwegian shelf");
  assert.equal(outage.cost, WHAT_IF.plan.restrictions[0].cost);
  assert.equal(outage.source, "REMIT demo-umm-1");
  assert.equal(found.find((item) => item.code === "hours_left")!.fix, null, "a gas day running out is fixed nowhere");
  // After the cut-off: what cannot be acted on any more comes first; a missing price is said last.
  const late = blockers({ steps: PLAN.now!.steps, restrictions: [], notPriced: 2 }, Date.parse("2026-12-16T03:00:00Z"));
  assert.equal(late[0].code, "cut_off_passed");
  assert.equal(late[0].count, PLAN.now!.steps.filter((step) => !step.ahead).length);
  assert.equal(late[late.length - 1].code, "not_priced");
  assert.deepEqual(blockers({ steps: [] }, PLANNED_AT), [], "nothing caps it: no chip");
});

test("the plan's verdict: the best plan against holding the book, steps now, what it leaves open", () => {
  const { best } = splitPlans(PLAN);
  const verdict = planVerdict(PLAN, best!, PLANNED_AT);
  const held = PLAN.plans.find((item) => item.key === "held")!;
  assert.equal(verdict.held, "better");
  assert.equal(verdict.heldVsBest, held.value_vs_best);
  assert.equal(verdict.toDo, PLAN.now!.steps.filter((step) => !step.ahead).length);
  assert.deepEqual(verdict.open, { shortMwh: 0, unplacedMwh: 0, cashOutMwh: 0 });
  // Outages in force are information, not a warning.
  assert.equal(verdict.tone, "info");
  // Holding is itself the best plan: nothing to set it against.
  const holding = planVerdict({ ...PLAN, plans: [held] }, { ...held, rank: 1 }, PLANNED_AT);
  assert.deepEqual([holding.held, holding.heldVsBest], ["none", null]);
  // Firm gas short is a watch.
  assert.equal(planVerdict(PLAN, { ...best!, short_mwh: 120 }, PLANNED_AT).tone, "watch");
});

test("the what-if's verdict is before and after as the server stated them, and what moved", () => {
  const verdict = whatIfVerdict(WHAT_IF);
  assert.equal(verdict.impact, "worse");
  assert.equal(verdict.asked, "impact");
  assert.equal(verdict.amount, WHAT_IF.impact.amount);
  assert.deepEqual([verdict.before, verdict.after], [WHAT_IF.before.value, WHAT_IF.after.value]);
  assert.equal(verdict.cashOutMwh, WHAT_IF.impact.imbalance_mwh);
  assert.deepEqual([verdict.shortMwh, verdict.unplacedMwh], [0, 0]);
  assert.deepEqual([verdict.changed, verdict.stand, verdict.tone], [7, 2, "watch"]);
  const limitsOnly = whatIfVerdict({ ...WHAT_IF, asked: { ...WHAT_IF.asked, changes: [] }, impact: { ...WHAT_IF.impact, amount: 0.3, imbalance_mwh: 0 } });
  assert.deepEqual([limitsOnly.asked, limitsOnly.impact, limitsOnly.tone], ["limits", "same", "ok"]);
});

test("the open position lists what needs a look first, then by hub and month", () => {
  const row = (hub: string, month: string, state: "matched" | "open" | "over") => ({ hub, month, state }) as never;
  assert.deepEqual(positionRows([row("TTF", "2026-12", "matched"), row("NBP", "2027-01", "open"), row("TTF", "2027-01", "over"), row("NBP", "2026-12", "open")]).map((item: { hub: string; month: string }) => `${item.hub} ${item.month}`), [
    "TTF 2027-01",
    "NBP 2026-12",
    "NBP 2027-01",
    "TTF 2026-12",
  ]);
});

test("the answer renders in reading order, its cargo schedule as a table and never as a sentence per day", async () => {
  const harness = await loadApiStore();
  const { WhatIfAnswer } = await harness.load<typeof import("../src/components/operations/WholeBookWhatIf.tsx")>("/src/components/operations/WholeBookWhatIf.tsx");
  const t = (key: string, options?: Record<string, unknown>) => (options && "count" in options ? `${key}#${String(options.count)}` : key);
  const html = renderToStaticMarkup(React.createElement(WhatIfAnswer, { found: WHAT_IF, t, language: "en", nowMs: PLANNED_AT }));
  const at = (hook: string) => html.indexOf(`data-whole-book="${hook}"`);
  const order = ["verdict", "blockers", "now", "added-cargo-planned", "exceptions"];
  for (const hook of order) assert.ok(at(hook) > 0, hook);
  for (let index = 1; index < order.length; index += 1) assert.ok(at(order[index]) > at(order[index - 1]), `${order[index - 1]} before ${order[index]}`);
  assert.ok(html.indexOf('data-whole-book="notes"') > at("exceptions"), "what was assumed is last");
  // The verdict says before and after, and the book's time with its simulated mark.
  assert.match(html, /wholebook\.whatif\.before_after/);
  assert.match(html, /data-whole-book="verdict-meta"[^>]*>wholebook\.whatif\.as_of · wholebook\.simulated</);
  // The cargo's gas days: seven rows in one table; no sentence per day is left.
  const table = html.slice(at("cargo-days"), html.indexOf("</table>", at("cargo-days")));
  assert.equal(table.split("<tr data-days=").length - 1, 7);
  // A span's amount is said once, on its first row, with its own days.
  assert.equal(table.split("wholebook.over_days").length - 1, 1);
  assert.doesNotMatch(html, /planned_day/);
  // Only the changed steps are in the first table; the two that stand are one line away.
  const first = html.slice(at("now-steps"), html.indexOf("</table>", at("now-steps")));
  assert.equal(first.split("<tr data-step=").length - 1, 7);
  assert.match(html, /<details class="wb-group" data-whole-book="stand-group"><summary class="wb-text">wholebook\.whatif\.stand#2</);
  // Every chip names where it is fixed when there is such a page.
  assert.match(html, /data-blocker="tradable_depth"[\s\S]*?data-fix="market\/curves"/);
  // The answer is one box that fits its container; tables mark the columns that go first.
  assert.match(html, /^<div class="wb-result" data-whole-book="what-if-answer" aria-live="polite">/);
  assert.match(html, /class="wb-num wb-p2"/);
  assert.match(html, /class="wb-num wb-p3"/);
});

test("a failed re-plan is said with the server's times and reason; a current plan says nothing", () => {
  assert.equal(replanFailure(PLAN), null);
  assert.equal(replanFailure({ ...PLAN, last_attempt_status: "completed", stale_since_utc: null }), null);
  const failed = replanFailure({
    ...PLAN,
    planned_at_utc: "2026-12-15T10:42:00+00:00",
    stale_since_utc: "2026-12-15T10:51:00+00:00",
    last_attempt_at_utc: "2026-12-15T10:57:00+00:00",
    last_attempt_status: "failed",
    last_attempt_reason: "NotSolved: whole-book run not solved: TimeLimit",
  });
  assert.deepEqual(failed, {
    plannedAt: "2026-12-15T10:42:00+00:00",
    failedAt: "2026-12-15T10:57:00+00:00",
    reason: "NotSolved: whole-book run not solved: TimeLimit",
  });
  // A book that never planned: no plan time, the failure still said.
  assert.equal(replanFailure({ stale_since_utc: "2026-12-15T10:51:00+00:00", last_attempt_status: "failed", last_attempt_reason: "RuntimeError" })?.plannedAt, null);
});

test("what the time budget left unworked is named, never read as nothing", () => {
  assert.equal(notInTime(PLAN), null);
  assert.deepEqual(
    notInTime({ not_computed_in_time: { steps: 3, endings: [{ contract: "c-1", label: "Tender A" }], takes_worth: true } }),
    { steps: 3, endings: ["Tender A"], takesWorth: true },
  );
});

