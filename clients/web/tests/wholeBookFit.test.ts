/**
 * The whole-book result fits its box (the what-if that ran off the search dialog). Layout needs a
 * layout engine: the real-browser check is scripts/uat/wholeBookFit.mjs (the market shard, the
 * plan panel at 600, 900 and 1400 px and the dialog at 600 px); here its verdicts are pure.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");

test("the browser check's verdicts: a box pushed sideways, a result wider than its box, a table scrolling in its own box", async () => {
  const { wholeBookBoxProblems, WHOLE_BOOK_FIT_WIDTHS } = await import("../../../scripts/uat/wholeBookFit.mjs");
  assert.deepEqual(WHOLE_BOOK_FIT_WIDTHS, [600, 900, 1400]);
  const frame = { scrollWidth: 600, clientWidth: 600, width: 600 };
  const box = { hook: "what-if-answer", scrollWidth: 568, clientWidth: 568, width: 568, parent: { scrollWidth: 568, clientWidth: 568, width: 568 } };
  assert.deepEqual(wholeBookBoxProblems({ present: true, results: 1, frame, boxes: [box], scrolling: 1 }, "dialog"), [], "a table scrolling inside its own box is allowed");
  // The demo: the answer ran 300 px past the dialog's edge.
  const runaway = { present: true, results: 1, frame: { ...frame, scrollWidth: 900 }, boxes: [{ ...box, scrollWidth: 868, width: 868 }], scrolling: 0 };
  assert.equal(wholeBookBoxProblems(runaway, "dialog").length, 3, "the dialog, the result inside, and the result against its box");
  assert.equal(wholeBookBoxProblems({ present: false }, "panel").length, 1);
});

test("the market shard runs it beside the other fit checks", () => {
  const smoke = read("../../../scripts/uat/browser_workflow_smoke.mjs");
  assert.match(smoke, /import \{ wholeBookFitCheck \} from "\.\/wholeBookFit\.mjs";/);
  assert.match(smoke, /await wholeBookFitCheck\(page, \{ base: BASE, recordFailure, failures \}\);/);
});
