import assert from "node:assert/strict";
import test from "node:test";

import {
  applyPnlColorConvention,
  isPnlColorConvention,
  PNL_COLOR_CONVENTIONS,
  readPnlColorConvention,
} from "../src/app/model/pnlColor.ts";

test("the convention is set on the root and defaults to green-up", () => {
  const root = { dataset: {} as DOMStringMap };
  applyPnlColorConvention("red_up", root);
  assert.equal(root.dataset.pnl, "red_up");
  applyPnlColorConvention("anything", root);
  assert.equal(root.dataset.pnl, "green_up");
});

test("the colour-vision friendly scheme is a convention of its own", () => {
  const root = { dataset: {} as DOMStringMap };
  applyPnlColorConvention("blue_orange", root);
  assert.equal(root.dataset.pnl, "blue_orange");
  assert.deepEqual(PNL_COLOR_CONVENTIONS, ["green_up", "red_up", "blue_orange"]);
  assert.equal(isPnlColorConvention("blue_orange"), true);
  assert.equal(isPnlColorConvention("purple"), false);
});

test("the convention reads back from the root, green-up when unset or unknown", () => {
  const root = { dataset: {} as DOMStringMap };
  assert.equal(readPnlColorConvention(root), "green_up");
  applyPnlColorConvention("blue_orange", root);
  assert.equal(readPnlColorConvention(root), "blue_orange");
  root.dataset.pnl = "purple";
  assert.equal(readPnlColorConvention(root), "green_up");
});
