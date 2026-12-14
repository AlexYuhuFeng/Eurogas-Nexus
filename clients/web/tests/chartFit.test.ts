/**
 * A chart that fills its box (Chart `fit`): the sizing step, and the CSS chain that gives the
 * plot a box the canvas cannot resize. The Opportunities chart once ran away (a 332 px panel held
 * a 1506 px canvas, so its axis and dates sat below the fold) because its height was measured from
 * content that the chart itself made taller. Layout needs a layout engine: the real-browser check is
 * scripts/uat/chartFit.mjs (the desk shard); here the step is pure and the stylesheets are read.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { FIT_MAX_GROWS, FIT_MIN_HEIGHT, FIT_START, fitStep, type FitState } from "../src/components/ui/charts/chartModel.ts";

const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");

test("the same box gives the same height, and an observation equal to what is applied does nothing", () => {
  const first = fitStep(FIT_START, 332.7);
  assert.equal(first.apply, 332, "the box's height, floored");
  assert.equal(fitStep(first.state, 332.2).apply, null, "repeating the observation changes nothing");
  assert.equal(fitStep(first.state, 332).apply, null);
  assert.equal(fitStep(first.state, 250).apply, 250, "a smaller box shrinks the plot");
});

test("a box that keeps growing under the chart is followed a few steps, then left alone", () => {
  // A plot that pushes its own box 10 px taller each time it is given the height.
  let state: FitState = FIT_START;
  let box = 200;
  let applied = 0;
  for (let observation = 0; observation < 100; observation += 1) {
    const step = fitStep(state, box);
    state = step.state;
    if (step.apply !== null) {
      applied += 1;
      box = step.apply + 10;
    }
  }
  assert.ok(applied <= FIT_MAX_GROWS + 2, `followed ${applied} times, not for ever`);
  assert.ok(box < 200 + 10 * (FIT_MAX_GROWS + 3), `the plot ended at ${box} px, not at a runaway height`);
});

test("a box laid out by CSS (the plot cannot push it) settles in one step", () => {
  let state: FitState = FIT_START;
  const heights: number[] = [];
  for (let observation = 0; observation < 20; observation += 1) {
    const step = fitStep(state, 332);
    state = step.state;
    if (step.apply !== null) heights.push(step.apply);
  }
  assert.deepEqual(heights, [332]);
});

test("nothing is drawn into no box, and a sliver is never under the minimum", () => {
  assert.equal(fitStep(FIT_START, 0).apply, null);
  assert.equal(fitStep(FIT_START, Number.NaN).apply, null);
  assert.equal(fitStep(FIT_START, 40).apply, FIT_MIN_HEIGHT);
});

test("the chain from the panel to the canvas gives the plot a box of its own", () => {
  const charts = read("../src/components/ui/charts/charts.css");
  assert.match(charts, /\.ds-chart\.is-fit \.ds-chart-plot \{[^}]*position: absolute;[^}]*inset: 0;/, "the plot is laid over its frame");
  assert.match(charts, /\.ds-chart\.is-fit > \.ds-chart-frame \{[^}]*flex: 1 1 0;[^}]*min-height: 0;/, "the frame takes what the figure leaves");
  assert.match(charts, /\.ds-chart\.is-fit \{[^}]*min-height: 0;[^}]*overflow: hidden;/);
  const trader = read("../src/components/trader-screen.css");
  assert.match(trader, /\.trader-detail\.is-fit,[^{]*\{[^}]*flex: 1 1 0;[^}]*min-height: 0;/, "the detail takes what the panel body leaves");
  const opp = read("../src/components/opportunities/opportunities-screen.css");
  assert.match(opp, /\.opp-chart-body\[data-chart-fit\] > \.trader-detail[^{]*\{[^}]*flex: 1 1 0;[^}]*min-height: 0;/, "and the body's one child takes the rest");
  assert.match(opp, /\.opp-chart-body \{\s*overflow: hidden;/, "the panel body clips, never grows");
});

test("the Opportunities chart is not sized from its own content", () => {
  const screen = read("../src/components/opportunities/OpportunitiesScreen.tsx");
  assert.equal(/useChartHeight|chartHeightStep|offsetHeight/.test(screen.replace(/cue\?\.offsetHeight/g, "")), false, "no height is derived from what the chart drew");
  assert.ok(screen.includes("data-chart-fit"), "the body says when the grid gives it a definite height");
  const chart = read("../src/components/ui/charts/Chart.tsx");
  assert.ok(chart.includes("fitStep(state, measured)"), "a fitting chart sizes through the one step");
  assert.equal(/style=\{fit \? undefined/.test(chart), true, "a fitting plot has no inline min-height of its own");
});

test("the browser check's verdicts: a runaway canvas, a plot below its panel, an empty scale", async () => {
  const { chartBoxProblems } = await import("../../../scripts/uat/chartFit.mjs");
  const body = { top: 702, bottom: 1034, height: 332 };
  const good = { present: true, chart: true, body, plot: { top: 740, bottom: 1030, height: 290 }, canvas: { top: 740, bottom: 1030, height: 290 }, yMin: "33.7", yMax: "76.4" };
  assert.deepEqual(chartBoxProblems(good, "1 year"), []);
  const runaway = { ...good, plot: { top: 740, bottom: 2246, height: 1506 }, canvas: { top: 740, bottom: 2246, height: 1506 } };
  assert.equal(chartBoxProblems(runaway, "1 year").length, 3, "canvas height, plot height and plot bottom");
  assert.deepEqual(chartBoxProblems({ present: true, chart: false }, "Today"), [], "no chart on this fixture is not a failure");
  assert.equal(chartBoxProblems({ present: false }, "Today").length, 1);
  assert.equal(chartBoxProblems({ ...good, yMin: "70", yMax: "70" }, "1 month").length, 1);
});
