/** WB-10, the what-if's presentation rules (`src/app/model/wholeBookWhatIfModel.ts`). */
import assert from "node:assert/strict";
import test from "node:test";

import type { WholeBookChoicesDTO } from "../src/api/wholeBook.ts";
import {
  appliedKey,
  changeBody,
  emptyDraft,
  impactKind,
  limitsAsk,
  limitsBody,
  movedMwh,
  openLimits,
  question,
  targetOptions,
  toggled,
} from "../src/app/model/wholeBookWhatIfModel.ts";

const DAYS = ["2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20"];
const CHOICES: WholeBookChoicesDTO = {
  days: DAYS,
  lines: [
    { target: "in:contract:a", side: "in", kind: "contract", label: "Supply A", at: "NBP", book: "uk", first_day: DAYS[0], last_day: DAYS[3], mwh: 4000 },
    { target: "out:trade:b", side: "out", kind: "trade", label: "Sale B", at: "TTF", book: "nl", first_day: DAYS[0], last_day: DAYS[3], mwh: 2400 },
  ],
  routes: [{ target: "link:route:r", label: "TTF -> NBP", from: "TTF", to: "NBP", level: "held", first_day: DAYS[0], last_day: DAYS[3], mwh_per_day: 660 }],
  hubs: ["NBP", "TTF", "ZTP"],
  books: ["nl", "uk"],
  fixed: ["trades", "capacity", "takes"],
};

test("a line can be cancelled or delayed; an outage can name a route as well", () => {
  assert.deepEqual(targetOptions(CHOICES, "cancel"), [
    { value: "in:contract:a", label: "Supply A · NBP" },
    { value: "out:trade:b", label: "Sale B · TTF" },
  ]);
  assert.deepEqual(targetOptions(CHOICES, "delay"), targetOptions(CHOICES, "cancel"));
  assert.deepEqual(
    targetOptions(CHOICES, "outage").map((item) => item.value),
    ["link:route:r", "in:contract:a", "out:trade:b"],
  );
  assert.deepEqual(emptyDraft(CHOICES, "outage"), { kind: "outage", target: "link:route:r", fromDay: DAYS[0], days: "1", firstDay: DAYS[0], lastDay: DAYS[0], availablePct: "0" });
  assert.equal(emptyDraft({ lines: [], routes: [], days: [] }, "cancel").target, "");
});

test("a draft is a change only once it says one the plan can take", () => {
  const cancel = emptyDraft(CHOICES, "cancel");
  // From the plan's first gas day the line is simply gone: no day is sent.
  assert.deepEqual(changeBody(cancel, DAYS), { kind: "cancel", target: "in:contract:a" });
  assert.deepEqual(changeBody({ ...cancel, fromDay: DAYS[2] }, DAYS), { kind: "cancel", target: "in:contract:a", from_day: DAYS[2] });
  assert.equal(changeBody({ ...cancel, fromDay: "2027-01-01" }, DAYS), null);
  assert.equal(changeBody({ ...cancel, target: "" }, DAYS), null);

  const delay = emptyDraft(CHOICES, "delay");
  assert.deepEqual(changeBody({ ...delay, days: " 3 " }, DAYS), { kind: "delay", target: "in:contract:a", days: 3 });
  for (const days of ["0", "4", "", "two", "1.5", "-1"]) assert.equal(changeBody({ ...delay, days }, DAYS), null, days);

  const outage = emptyDraft(CHOICES, "outage");
  assert.deepEqual(changeBody({ ...outage, lastDay: DAYS[1], availablePct: "25" }, DAYS), {
    kind: "outage",
    target: "link:route:r",
    first_day: DAYS[0],
    last_day: DAYS[1],
    available_pct: 25,
  });
  assert.equal(changeBody({ ...outage, firstDay: DAYS[2], lastDay: DAYS[1] }, DAYS), null);
  for (const availablePct of ["101", "", "half"]) assert.equal(changeBody({ ...outage, availablePct }, DAYS), null, availablePct);
});

test("limits are sent only where they rule something out", () => {
  const open = openLimits(CHOICES);
  assert.deepEqual(limitsBody(open, CHOICES), { hubs: null, books: null, fixed: [] });
  assert.equal(limitsAsk(limitsBody(open, CHOICES)), false);
  // A name leaves and comes back in the order the book offers it.
  assert.deepEqual(toggled(open.hubs, "TTF", CHOICES.hubs), ["NBP", "ZTP"]);
  assert.deepEqual(toggled(["ZTP"], "NBP", CHOICES.hubs), ["NBP", "ZTP"]);
  const narrow = { hubs: ["NBP"], books: ["uk"], fixed: toggled([], "takes", CHOICES.fixed) };
  assert.deepEqual(limitsBody(narrow, CHOICES), { hubs: ["NBP"], books: ["uk"], fixed: ["takes"] });
  assert.equal(limitsAsk(limitsBody(narrow, CHOICES)), true);
});

test("there is a question once a change or a limit is asked", () => {
  const open = openLimits(CHOICES);
  assert.equal(question([], open, CHOICES), null);
  const cancel = { kind: "cancel", target: "in:contract:a" } as const;
  assert.deepEqual(question([cancel], open, CHOICES), { changes: [cancel], limits: { hubs: null, books: null, fixed: [] } });
  assert.deepEqual(question([], { ...open, fixed: ["trades"] }, CHOICES), { changes: [], limits: { hubs: null, books: null, fixed: ["trades"] } });
  // No hub left to trade at is a limit; no book left to plan is no question.
  assert.deepEqual(question([], { ...open, hubs: [] }, CHOICES)?.limits.hubs, []);
  assert.equal(question([cancel], { ...open, books: [] }, CHOICES), null);
});

test("the answer's words follow its figures", () => {
  assert.equal(appliedKey({ kind: "delay" }), "wholebook.whatif.applied.delay");
  assert.equal(impactKind({ amount: -2385.73 }), "worse");
  assert.equal(impactKind({ amount: 120 }), "better");
  assert.equal(impactKind({ amount: -0.4 }), "same");
  assert.equal(movedMwh(7500.2), 7500);
  assert.equal(movedMwh(-320.6), -321);
  assert.equal(movedMwh(0.3), 0);
});
