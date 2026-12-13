/** WB-12, how the market access list reads (`src/app/model/marketAccessModel.ts`). */
import assert from "node:assert/strict";
import test from "node:test";

import { kindKey, nameNotKnown, partyNames, stateKey, stateTone, validText } from "../src/app/model/marketAccessModel.ts";

const t = (key: string, options?: Record<string, unknown>) => `${key}${options ? `:${String(options.day)}` : ""}`;
const day = (value: string) => value.slice(5);

test("an access in force reads settled, one waiting or held back is a watch, one over is plain", () => {
  assert.equal(stateTone("in_force"), "ok");
  for (const state of ["pending", "not_started", "suspended"] as const) assert.equal(stateTone(state), "watch");
  for (const state of ["ended", "expired"] as const) assert.equal(stateTone(state), "neutral");
  assert.equal(stateKey("not_started"), "market_access.state_not_started");
  assert.equal(kindKey("tso"), "market_access.kind_tso");
});

test("the second name shows only where it says more than the first", () => {
  assert.deepEqual(partyNames({ party: "National Gas", party_name: "National Gas TSO" }), { name: "National Gas", also: "National Gas TSO" });
  assert.deepEqual(partyNames({ party: "GTS", party_name: "gts " }), { name: "GTS", also: null });
  assert.deepEqual(partyNames({ party: "TTF", party_name: null }), { name: "TTF", also: null });
});

test("only a name the server checked and did not find is marked", () => {
  assert.equal(nameNotKnown({ recognised: false }), true);
  assert.equal(nameNotKnown({ recognised: true }), false);
  assert.equal(nameNotKnown({ recognised: null }), false);
});

test("the dates read as a span, a start, an end or nothing", () => {
  assert.equal(validText({ valid_from: "2026-01-01", valid_to: "2026-12-31" }, day, t), "01-01 – 12-31");
  assert.equal(validText({ valid_from: "2026-01-01", valid_to: null }, day, t), "market_access.from:01-01");
  assert.equal(validText({ valid_from: null, valid_to: "2026-12-31" }, day, t), "market_access.until:12-31");
  assert.equal(validText({ valid_from: null, valid_to: null }, day, t), "");
});
