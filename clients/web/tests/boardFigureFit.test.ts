/**
 * No price-board figure is cut (the clipped Offer column, 2026-12). A rule that clipped board cells
 * with an ellipsis turned every Offer into "182.…": the figure had always been a few pixels wider than
 * its fixed column and spilled into the padding. Layout needs a layout engine: the real-browser check
 * is scripts/uat/boardFigureFit.mjs (the desk shard of the browser sweep, `market` workspace); here
 * its pure reading, and the stylesheets that give the columns their room, are read.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

// @ts-expect-error a plain .mjs script with no type declarations
import { WIDEST, boardFitProblems } from "../../../scripts/uat/boardFigureFit.mjs";

const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");

test("a cut figure, an ellipsis or a board that scrolls sideways is a problem; a whole board is not", () => {
  assert.deepEqual(boardFitProblems({ present: true, cells: 60, clipped: [], sideways: null }, "1920px"), []);
  assert.match(boardFitProblems({ present: true, cells: 60, clipped: ['WD:NBP: "182.…" needs 52 px in 46 px'], sideways: null }, "1920px")[0], /a figure is cut/);
  assert.match(boardFitProblems({ present: true, cells: 60, clipped: [], sideways: "opp-prices: 1500 px of 1100 px" }, "1440px")[0], /scrolls sideways/);
  assert.match(boardFitProblems({ present: false }, "1440px")[0], /no Opportunities price board/);
});

test("the widest realistic figures are the character budget the columns are sized for", () => {
  assert.equal(WIDEST.nbp.length, 6);
  assert.equal(WIDEST.eur.length, 7);
  assert.equal(WIDEST.chg.length, 7);
});

test("board columns take what their figures need, cells never end in an ellipsis, and the dated chip is in the flow", () => {
  const opp = read("../src/components/opportunities/opportunities-screen.css");
  assert.match(opp, /\.opp-screen \.opp-prices \.trader-board-grid \{\s*table-layout: auto;/);
  const trader = read("../src/components/trader-screen.css");
  assert.doesNotMatch(trader, /text-overflow:\s*ellipsis/);
  assert.match(trader, /\.trader-board-grid td \{\s*overflow: clip;/);
  assert.match(trader, /\.trader-board-grid td\.is-empty \{\s*overflow: visible;/, "'no source' reads across its empty cells");
  const chip = /\.trader-published-tag \{([^}]*)\}/.exec(trader)![1];
  assert.doesNotMatch(chip, /position:\s*absolute/);
  assert.match(chip, /display:\s*inline-block/);
  assert.match(chip, /background:/);
  assert.match(chip, /margin-inline-end:/);
  const sim = read("../../../scripts/uat/browser_workflow_smoke.mjs");
  assert.match(sim, /boardFigureFitCheck\(page/);
});
