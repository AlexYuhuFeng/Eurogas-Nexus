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
import { boardFitProblems, boardReady, widestFor } from "../../../scripts/uat/boardFigureFit.mjs";

const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");

const whole = { present: true, cells: 60, clipped: [], sideways: null, beyond: null, hubs: 5, priced: 12, reading: 0, dated: 4, simulated: 12 };

test("a cut figure, an ellipsis, a sideways scroll or a board past its panel is a problem; a whole board is not", () => {
  assert.deepEqual(boardFitProblems(whole, "1920px"), []);
  assert.match(boardFitProblems({ ...whole, clipped: ['WD NBP-offer: "182.…" needs 52 px in 46 px'] }, "1920px")[0], /a figure is cut/);
  assert.match(boardFitProblems({ ...whole, sideways: "the board's wrapper holds 1227 px in 1146 px" }, "1920px")[0], /scrolls sideways/);
  assert.match(boardFitProblems({ ...whole, beyond: "the board ends at 1500, the panel at 1300" }, "1440px")[0], /past its panel/);
  assert.match(boardFitProblems({ present: false } as never, "1440px")[0], /no Opportunities price board/);
});

test("a board still reading, or with fewer than five hubs, is never read as fitting (the old check passed on one)", () => {
  // The board that was 81 px too wide was read before its quotes arrived: no figures, a narrow table.
  const early = { ...whole, reading: 12, priced: 0 };
  assert.equal(boardReady(early), false);
  assert.match(boardFitProblems(early, "1920px")[0], /not ready to measure/);
  assert.equal(boardReady({ ...whole, hubs: 3 }), false);
  assert.equal(boardReady(whole), true);
});

test("the widest figures: 7-character prices at 1440, 6 at 1920 where five hubs of four columns leave no room for more", () => {
  const narrow = widestFor(1440);
  assert.equal(narrow.eur.length, 7);
  assert.equal(narrow.chg.length, 6);
  const wide = widestFor(1920);
  assert.equal(wide.nbp.length, 6);
  assert.equal(wide.eur.length, 6);
  assert.equal(wide.chg.length, 6);
});

test("board columns take what their figures need, cells never end in an ellipsis, and the dated chip is in the flow", () => {
  const opp = read("../src/components/opportunities/opportunities-screen.css");
  assert.match(opp, /\.opp-screen \.opp-prices \.trader-board-grid \{\s*table-layout: auto;/);
  // The budget: padding between neighbouring figures stays 8 px, and the table is no wider than its wrapper's 1146 / 894 px.
  assert.match(opp, /1115 with the chips the demo holds,\s+against 1146/);
  assert.match(opp, /td:is\(\[data-col\$="-bid"\], \[data-col\$="-offer"\]\) \{\s*font-size: var\(--ds-text-base\);/, "Bid and Offer sit one step under the table size");
  const widths = ["bid", "offer", "last", "chg"].map((name) => Number(new RegExp(`--board-col-${name}: (\\d+)px`).exec(opp)![1]));
  const contract = Number(/--board-col-contract: (\d+)px/.exec(opp)![1]);
  assert.ok(contract + 5 * widths.reduce((sum, width) => sum + width, 0) <= 1146, "the least widths: five hubs of four columns fit 1146 px");
  assert.ok(contract + 5 * (widths[0] + widths[1] + widths[3]) <= 894, "the least widths: five hubs of three columns fit 894 px");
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
