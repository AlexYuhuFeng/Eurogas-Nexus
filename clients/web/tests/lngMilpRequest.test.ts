/**
 * The Cargo board's MILP panel builds exactly the request pinned in the fixture, which the
 * Python contract test `tests/contract/test_lng_milp_panel_request.py` posts to the API.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { buildLngMilpRequest } from "../src/app/model/lngMilpRequest.ts";

test("the MILP panel request equals the fixture the API contract test posts", () => {
  const fixture = JSON.parse(
    readFileSync(new URL("./fixtures/lngMilpPanelRequest.json", import.meta.url), "utf8"),
  );
  const built = buildLngMilpRequest({
    cargoId: " CARGO-1 ",
    loadedEnergyMwh: 1000000,
    ttfPriceEurMwh: 35,
    nbpPriceEurMwh: 34,
  });
  assert.deepEqual(JSON.parse(JSON.stringify(built)), fixture);
});
