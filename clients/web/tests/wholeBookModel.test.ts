/** WB-2, the whole-book plan row's presentation rules (`src/app/model/wholeBookModel.ts`). */
import assert from "node:assert/strict";
import test from "node:test";

import type { WholeBookEndingDTO, WholeBookFlowDTO, WholeBookHedgeDTO, WholeBookNowStepDTO, WholeBookOptionDTO, WholeBookSendOutDTO, WholeBookStorageMoveDTO } from "../src/api/wholeBook.ts";
import {
  bilateralAsk,
  daySpan,
  flowsByRoute,
  cashOutKey,
  hedgeKey,
  leftOut,
  moneyText,
  nowStepKey,
  planNameKey,
  planTone,
  priceBasisKey,
  priceText,
  quantityText,
  roomKey,
  roomLeftOut,
  sendOutStepKey,
  sendOutSteps,
  signedMoney,
  signedMwh,
  splitEndings,
  splitHedges,
  splitNow,
  splitPlans,
  stepKey,
  stockText,
  storageStepKey,
  storageSteps,
  takeStepKey,
  triggerKey,
} from "../src/app/model/wholeBookModel.ts";

function option(key: WholeBookOptionDTO["key"], rank: number, short = 0): WholeBookOptionDTO {
  return { key, rank, value: 0, value_vs_best: 0, short_mwh: short, unpenalised_short_mwh: short, unplaced_mwh: 0, actions: [], shortfalls: [], unplaced: [], flows: [], storage: [], send_out: [], takes: [] };
}

test("a trigger, a plan and a step are said through their own keys", () => {
  assert.equal(triggerKey("outage.published"), "wholebook.trigger.outage_published");
  assert.equal(triggerKey("book.changed"), "wholebook.trigger.book_changed");
  // An event this client does not know is a changed input, never a raw event name.
  assert.equal(triggerKey("freight.changed"), "wholebook.trigger.other");
  assert.equal(triggerKey(""), "wholebook.trigger.other");
  assert.equal(planNameKey("trade_and_book"), "wholebook.plan.trade_and_book");
  assert.equal(stepKey("book_capacity"), "wholebook.step.book_capacity");
});

test("a single gas day is a quantity, a span is a rate", () => {
  assert.equal(quantityText(710, "2026-11-17", "2026-11-17"), "710 MWh");
  assert.equal(quantityText(18000.4, "2026-11-17", "2026-11-18"), "18,000 MWh/d");
  assert.equal(daySpan("2026-11-17", "2026-11-17", "en"), "17 Nov");
  assert.equal(daySpan("2026-11-17", "2026-11-18", "en"), "17 Nov – 18 Nov");
});

test("money always shows its sign and a price keeps three decimals", () => {
  assert.equal(signedMoney(-27104.25, "EUR"), "EUR −27,104");
  assert.equal(signedMoney(10111.4, "EUR"), "EUR +10,111");
  assert.equal(signedMoney(0.2, "EUR"), "EUR 0");
  assert.equal(priceText(38.175), "38.175");
  assert.equal(priceText(2.7), "2.700");
});

test("flows are grouped per route with their spans of gas days in order", () => {
  const flows: WholeBookFlowDTO[] = [
    { route: "route:bbl", label: "TTF -> BBL -> NBP", level: "held", day: "2026-11-19", last_day: "2026-11-30", mwh: 400, flow_charge_held: false },
    { route: "capacity:ZTP>TTF", label: "ZTP to TTF daily capacity", level: "capacity", day: "2026-11-17", last_day: "2026-11-17", mwh: 18000, flow_charge_held: true },
    { route: "route:bbl", label: "TTF -> BBL -> NBP", level: "held", day: "2026-11-17", last_day: "2026-11-18", mwh: 660, flow_charge_held: false },
  ];
  const grouped = flowsByRoute(flows);
  assert.deepEqual(grouped.map((item) => item.route), ["route:bbl", "capacity:ZTP>TTF"]);
  assert.deepEqual(grouped[0].days, [
    { day: "2026-11-17", lastDay: "2026-11-18", mwh: 660 },
    { day: "2026-11-19", lastDay: "2026-11-30", mwh: 400 },
  ]);
  assert.equal(grouped[0].flowChargeHeld, false);
  assert.equal(grouped[1].flowChargeHeld, true);
});

test("the best plan is rank one and firm gas still short is a watch", () => {
  const plans = [option("held", 2, 453), option("trade", 1)];
  const { best, others } = splitPlans({ plans });
  assert.equal(best?.key, "trade");
  assert.deepEqual(others.map((item) => item.key), ["held"]);
  assert.equal(planTone({ plans, restrictions: [] }), "ok");
  assert.equal(planTone({ plans, restrictions: [{ restriction_id: "outage:x", label: "x", kind: "outage", costed: true, cost: 1, short_mwh: 0, source: "REMIT", message_id: "x", version: 1 }] }), "info");
  assert.equal(planTone({ plans: [option("held", 1, 453)], restrictions: [] }), "watch");
  assert.equal(splitPlans({ plans: [] }).best, null);
});

test("a storage move is a step only where the plan sets it other than scheduled", () => {
  const move = (kind: WholeBookStorageMoveDTO["kind"], mwh: number, scheduled: number): WholeBookStorageMoveDTO => ({
    store: "storage:cegh", label: "CEGH storage", kind, day: "2026-11-17", last_day: "2026-11-17", mwh, scheduled_mwh: scheduled, fee_per_mwh: 0.469, amount: -mwh * 0.469, stock_mwh: 61000,
  });
  const moves = [move("withdraw", 800, 0), move("inject", 0, 510), move("withdraw", 300, 300.2)];
  const steps = storageSteps(moves);
  // A withdrawal as scheduled is no step; a scheduled injection the plan drops is one.
  assert.deepEqual(steps.map((item) => [item.kind, item.mwh]), [["withdraw", 800], ["inject", 0]]);
  assert.equal(storageStepKey(steps[0]), "wholebook.step.withdraw");
  assert.equal(storageStepKey(steps[1]), "wholebook.step.no_inject");
  assert.equal(storageStepKey(move("inject", 120, 0)), "wholebook.step.inject");
  assert.equal(storageStepKey(move("withdraw", 0, 40)), "wholebook.step.no_withdraw");
});

test("a moved take says whether the contract is taken more or less than scheduled", () => {
  assert.equal(takeStepKey({ mwh: 598, scheduled_mwh: 498 }), "wholebook.step.take_more");
  assert.equal(takeStepKey({ mwh: 448, scheduled_mwh: 498 }), "wholebook.step.take_less");
});

test("an ending that pays is the desk's to weigh; one that does not is kept apart, best first", () => {
  const ending = (contract: string, worth: number, pays: boolean): WholeBookEndingDTO => ({
    contract, label: contract, first_day: "2026-11-19", last_day: "2027-09-30", notice_days: 2, mwh: 568800, fee: 289400, within_plan: 0, after_plan: 0, worth, short_mwh: 0, pays,
  });
  // Worth more than nothing but leaving firm gas short does not pay.
  const { paying, others } = splitEndings([ending("a", -500, false), ending("b", 4100000, true), ending("c", 900, false), ending("d", 12000, true)]);
  assert.deepEqual(paying.map((item) => item.contract), ["b", "d"]);
  assert.deepEqual(others.map((item) => item.contract), ["c", "a"]);
  // A fee is a size: no sign.
  assert.equal(moneyText(289400.4, "EUR"), "EUR 289,400");
  // A plan stored before endings were valued has none.
  assert.deepEqual(splitEndings(undefined), { paying: [], others: [] });
});

test("a terminal's send-out is a step only on the gas days it differs from the cargo plan", () => {
  const row = (day: string, mwh: number, scheduled: number): WholeBookSendOutDTO => ({ terminal: "Zeebrugge terminal", label: "Zeebrugge terminal", day, last_day: day, mwh, scheduled_mwh: scheduled, stock_mwh: 0 });
  const rows = [row("2026-11-25", 150000, 75000), row("2026-11-26", 100000, 100000.2), row("2026-11-27", 0, 100000)];
  assert.deepEqual(sendOutSteps(rows).map((item) => item.day), ["2026-11-25", "2026-11-27"]);
  // A plan stored before terminals were planned holds no send-out rows.
  assert.deepEqual(sendOutSteps(undefined), []);
  assert.equal(sendOutStepKey(rows[0]), "wholebook.step.send_out");
  assert.equal(sendOutStepKey(rows[2]), "wholebook.step.no_send_out");
  assert.equal(stepKey("book_storage"), "wholebook.step.book_storage");
  // Storage booked is a stock held, never a rate.
  assert.equal(stockText(124106.375), "124,106 MWh");
});

function nowStep(kind: WholeBookNowStepDTO["kind"], more: Partial<WholeBookNowStepDTO> = {}): WholeBookNowStepDTO {
  return {
    kind,
    where: "TTF",
    label: "TTF",
    day: "2026-11-17",
    last_day: "2026-11-17",
    mwh: 100,
    scheduled_mwh: null,
    minimum_mwh: null,
    maximum_mwh: null,
    price_per_mwh: null,
    price_basis: null,
    amount: null,
    capped_by: null,
    ahead: false,
    costed: true,
    worth: 10,
    short_mwh: 0,
    needed: false,
    status: null,
    ...more,
  };
}

test("a step to take now is said with the verb of what it changes", () => {
  assert.equal(nowStepKey(nowStep("buy")), "wholebook.step.buy");
  assert.equal(nowStepKey(nowStep("book_storage")), "wholebook.step.book_storage");
  // A nomination says which way it moves off what stands, and when it drops to nothing.
  assert.equal(nowStepKey(nowStep("take", { mwh: 448, scheduled_mwh: 498 })), "wholebook.step.take_less");
  assert.equal(nowStepKey(nowStep("take", { mwh: 598, scheduled_mwh: 498 })), "wholebook.step.take_more");
  assert.equal(nowStepKey(nowStep("inject", { mwh: 1000, scheduled_mwh: 0 })), "wholebook.step.inject");
  assert.equal(nowStepKey(nowStep("withdraw", { mwh: 0, scheduled_mwh: 800 })), "wholebook.step.no_withdraw");
  assert.equal(nowStepKey(nowStep("send_out", { mwh: 0, scheduled_mwh: 75000 })), "wholebook.step.no_send_out");
  assert.equal(nowStepKey(nowStep("flow", { mwh: 660, scheduled_mwh: 400 })), "wholebook.step.flow");
  assert.equal(nowStepKey(nowStep("flow", { mwh: 0, scheduled_mwh: 400 })), "wholebook.step.no_flow");
});

test("the steps of the gas days with a schedule come apart from what is booked ahead", () => {
  const steps = [nowStep("buy"), nowStep("book_capacity", { ahead: true, day: "2026-11-25" }), nowStep("flow")];
  const { soon, ahead } = splitNow({ steps });
  assert.deepEqual(soon.map((step) => step.kind), ["buy", "flow"]);
  assert.deepEqual(ahead.map((step) => step.kind), ["book_capacity"]);
  assert.deepEqual(splitNow({ steps: [] }), { soon: [], ahead: [] });
});

test("what leaving a step out does is the run's costing, in the words that fit it", () => {
  assert.deepEqual(leftOut(nowStep("buy", { worth: 555.2 })), { kind: "worse", amount: 555.2, shortMwh: 0 });
  // Firm gas with no penalty recorded goes short at no cost in money: the gas is what is said.
  assert.deepEqual(leftOut(nowStep("buy", { worth: 0, short_mwh: 50 })), { kind: "worse", amount: 0, shortMwh: 50 });
  assert.deepEqual(leftOut(nowStep("buy", { worth: 868, short_mwh: 140 })), { kind: "worse", amount: 868, shortMwh: 140 });
  // Another way is worth the same: the step is a choice between equals, not a gain.
  assert.deepEqual(leftOut(nowStep("sell", { worth: 0.2, short_mwh: 0.1 })), { kind: "same" });
  assert.deepEqual(leftOut(nowStep("book_storage", { needed: true, worth: null })), { kind: "needed" });
  // Beyond the steps the run costs one by one, nothing is claimed.
  assert.deepEqual(leftOut(nowStep("sell", { costed: false, worth: null })), { kind: "not_costed" });
  assert.deepEqual(leftOut(nowStep("sell", { costed: true, worth: null })), { kind: "not_costed" });
  // The run's time budget ran out first: unknown, said so, not "not costed" and never nothing.
  assert.deepEqual(leftOut(nowStep("sell", { costed: false, worth: null, not_in_time: true })), { kind: "not_in_time" });
});

test("paper hedges are said only where one has no gas behind it or gas stays open", () => {
  const row = (hub: string, month: string, state: WholeBookHedgeDTO["state"], hedged: number, open: number): WholeBookHedgeDTO => ({
    hub,
    month,
    first_day: `${month}-17`,
    last_day: `${month}-30`,
    traded_mwh: open - hedged,
    indexed_mwh: 0,
    exposure_mwh: open - hedged,
    hedged_mwh: hedged,
    open_mwh: open,
    state,
    excess_mwh: state === "over" ? Math.abs(open) : 0,
    close: state === "matched" ? null : { side: open > 0 ? "sell" : "buy", mwh: Math.abs(open), cost: null },
    hedges: [],
  });
  const rows = [row("TTF", "2026-11", "open", -14000, 5561.5), row("NBP", "2026-11", "matched", -48440, 0), row("ZTP", "2026-11", "over", -1800000, -840000), row("CEGH", "2026-11", "open", 9000, -5000)];
  const { flagged, matched } = splitHedges(rows);
  // A hedge with no gas behind it comes first, then open gas by hub.
  assert.deepEqual(flagged.map((item) => item.hub), ["ZTP", "CEGH", "TTF"]);
  assert.deepEqual(matched.map((item) => item.hub), ["NBP"]);
  assert.equal(hedgeKey(rows[2]), "wholebook.hedge_over_sold");
  assert.equal(hedgeKey(row("TTF", "2026-11", "over", 9000, 9000)), "wholebook.hedge_over_bought");
  assert.equal(hedgeKey(rows[0]), "wholebook.hedge_open_long");
  assert.equal(hedgeKey(rows[3]), "wholebook.hedge_open_short");
  // A position always carries its sign; nothing is neither long nor short.
  assert.equal(signedMwh(-14000.2), "−14,000 MWh");
  assert.equal(signedMwh(19561.5), "+19,562 MWh");
  assert.equal(signedMwh(0.2), "0 MWh");
  // Gas left to cash-out says which side it is on.
  assert.equal(cashOutKey({ side: "short" }), "wholebook.cash_out_short");
  assert.equal(cashOutKey({ side: "long" }), "wholebook.cash_out_long");
  // A plan stored before hedges were set against it has none.
  assert.deepEqual(splitHedges(undefined), { flagged: [], matched: [] });
});

test("only a sell step with a worth asks who it could be dealt with bilaterally", () => {
  assert.equal(bilateralAsk(nowStep("sell", { amount: 15000.4 })), 15000.4);
  // A buy pays the seller: it leaves no one owing the firm.
  assert.equal(bilateralAsk(nowStep("buy", { amount: -15000 })), null);
  assert.equal(bilateralAsk(nowStep("sell", { amount: null })), null);
  assert.equal(bilateralAsk(nowStep("sell", { amount: 0.2 })), null);
  assert.equal(bilateralAsk(nowStep("take", { amount: 900 })), null);
});

test("a credit line fits the sale, is short for it, or cannot be judged", () => {
  assert.equal(roomKey({ fits: true }), "wholebook.room.fits");
  assert.equal(roomKey({ fits: false }), "wholebook.room.short");
  // The sale cannot be put in the line's currency: never read as enough or as nothing.
  assert.equal(roomKey({ fits: null }), "wholebook.room.unknown");
  assert.equal(roomLeftOut({ left_out: { not_onboarded: 2, expired: 1 } }), 3);
  assert.equal(roomLeftOut({ left_out: { not_onboarded: 0, expired: 0 } }), 0);
});

test("a step priced from a wider product than its gas day says which", () => {
  assert.equal(priceBasisKey("gas day"), null);
  assert.equal(priceBasisKey(null), null);
  assert.equal(priceBasisKey("weekend"), "wholebook.weekend_price");
  assert.equal(priceBasisKey("balance of month"), "wholebook.bom_price");
  assert.equal(priceBasisKey("month"), "wholebook.month_price");
});
