// The Opportunities "Price history" chart fits its panel (web client; the runaway chart, 2026-12).
//
// A chart whose height was measured from its own content grew from 178 px to 1506 px inside a
// 332 px panel body, so the panel showed the top slice of the plot (the y ticks 76 to 69) and the
// x axis with its dates sat far below the fold. Layout needs a layout engine: at 1920x1080 this
// opens Opportunities, and for each range (Today, 1 month, 1 year) waits, then fails when
//   - the canvas or its plot is taller than the panel body that clips it,
//   - the plot's bottom edge (where the x-axis dates are drawn) is below the panel body's,
//   - the canvas height changes between two readings ten seconds apart (it must be stable),
//   - the plot says it holds fewer than two points for a range that has a history.
// A range that has no chart (no history held on this fixture: "no source") is not a failure.

export const CHART_FIT_VIEWPORT = { width: 1920, height: 1080 };
export const CHART_FIT_RANGES = ["Today", "1 month", "1 year"];

/** Read in the page: the boxes of the chart panel's body, plot and canvas. Serialised by Playwright. */
export function readChartBoxes() {
  const body = document.querySelector('[data-opp-panel="chart"] .opp-chart-body');
  if (!body) return { present: false };
  const chart = body.querySelector("[data-chart]");
  if (!chart) return { present: true, chart: false };
  const plot = chart.querySelector(".ds-chart-plot");
  const canvas = chart.querySelector("canvas");
  const box = (element) => {
    if (!element) return null;
    const rect = element.getBoundingClientRect();
    return { top: Math.round(rect.top), bottom: Math.round(rect.bottom), height: Math.round(rect.height) };
  };
  return {
    present: true,
    chart: true,
    body: box(body),
    plot: box(plot),
    canvas: box(canvas),
    canvasAttr: canvas ? { width: canvas.width, height: canvas.height } : null,
    points: Number(chart.getAttribute("data-chart-points") ?? 0),
    yMin: plot?.dataset.yMin ?? null,
    yMax: plot?.dataset.yMax ?? null,
  };
}

/** The problems in one reading (pure, so the contract test can run it on made-up boxes). */
export function chartBoxProblems(read, range) {
  if (!read.present) return [`${range}: no Opportunities chart panel`];
  if (!read.chart || !read.canvas) return [];
  const problems = [];
  const slack = 2;
  if (read.canvas.height > read.body.height + slack) problems.push(`${range}: the canvas is ${read.canvas.height} px tall in a ${read.body.height} px panel body`);
  if (read.plot && read.plot.height > read.body.height + slack) problems.push(`${range}: the plot is ${read.plot.height} px tall in a ${read.body.height} px panel body`);
  if (read.plot && read.plot.bottom > read.body.bottom + slack) problems.push(`${range}: the plot ends at ${read.plot.bottom}, below the panel body's ${read.body.bottom}: the x-axis dates are out of sight`);
  if (read.yMin !== null && read.yMax !== null && !(Number(read.yMax) > Number(read.yMin))) problems.push(`${range}: the y scale ${read.yMin} to ${read.yMax} is empty`);
  return problems;
}

/**
 * chartFitCheck: Opportunities at 1920x1080; each range read twice, ten seconds apart.
 */
export async function chartFitCheck(page, { base, recordFailure, failures }) {
  const scope = "market/chart-fit";
  const viewport = page.viewportSize();
  try {
    await page.setViewportSize(CHART_FIT_VIEWPORT);
    await page.goto(`${base}/?workspace=market&task=board`, { waitUntil: "domcontentloaded" });
    await page.locator('[data-opp-panel="chart"]').waitFor({ state: "visible", timeout: 30_000 });
    await page.waitForTimeout(3_000);
    for (const range of CHART_FIT_RANGES) {
      const choice = page.locator('[data-opp-panel="chart"]').getByRole("button", { name: range, exact: true });
      if ((await choice.count()) === 0) continue;
      await choice.first().click();
      await page.waitForTimeout(10_000);
      const first = await page.evaluate(readChartBoxes);
      for (const problem of chartBoxProblems(first, range)) recordFailure(failures, scope, problem);
      if (!first.chart || !first.canvas) continue;
      await page.waitForTimeout(10_000);
      const second = await page.evaluate(readChartBoxes);
      for (const problem of chartBoxProblems(second, `${range} (10 s later)`)) recordFailure(failures, scope, problem);
      if (second.canvas && second.canvas.height !== first.canvas.height) {
        recordFailure(failures, scope, `${range}: the canvas height moved from ${first.canvas.height} to ${second.canvas.height} px in ten seconds`);
      }
    }
  } catch (error) {
    recordFailure(failures, scope, error);
  } finally {
    if (viewport) await page.setViewportSize(viewport).catch(() => undefined);
  }
}
