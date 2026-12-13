/** The chart's in-place update rule: when `setData()` may replace a rebuild (live ticks). */
import assert from "node:assert/strict";
import test from "node:test";

import { chartStructureSignature, type ChartData, type ChartFrame } from "../src/components/ui/charts/chartModel.ts";

const frame: ChartFrame = { height: 220, compact: false, xPad: false, room: 60, theme: "light" };

function data(values: (number | null)[], extra: Partial<ChartData> = {}): ChartData {
  return {
    axis: "time",
    x: values.map((_, at) => `2026-12-09T10:0${at}:00Z`),
    xTitle: "Time",
    unit: "EUR/MWh",
    series: [{ id: "ttf", label: "TTF", values }],
    ...extra,
  };
}

test("new point values, or one more point, keep the signature: the plot takes setData in place", () => {
  const before = chartStructureSignature(data([30, 31, 32]), frame);
  assert.ok(before);
  assert.equal(chartStructureSignature(data([30.5, 31.2, 32.9]), frame), before);
  assert.equal(chartStructureSignature(data([30, 31, 32, 33]), frame), before);
  assert.equal(chartStructureSignature(data([null, 31, 32]), frame), before);
});

test("labels, units and tooltips are not structure", () => {
  const before = chartStructureSignature(data([1, 2]), frame);
  const relabelled = data([1, 2]);
  relabelled.series = [{ id: "ttf", label: "TTF (live)", values: [1, 2], decimals: 3 }];
  assert.equal(chartStructureSignature({ ...relabelled, unit: "p/th" }, frame), before);
});

test("a changed series set, style, colour, axis or context role rebuilds", () => {
  const before = chartStructureSignature(data([1, 2]), frame);
  const more = data([1, 2]);
  more.series = [...more.series, { id: "nbp", label: "NBP", values: [1, 2] }];
  assert.notEqual(chartStructureSignature(more, frame), before);
  const styled = data([1, 2]);
  styled.series = [{ id: "ttf", label: "TTF", values: [1, 2], style: "step" }];
  assert.notEqual(chartStructureSignature(styled, frame), before);
  const coloured = data([1, 2]);
  coloured.series = [{ id: "ttf", label: "TTF", values: [1, 2], colour: 3 }];
  assert.notEqual(chartStructureSignature(coloured, frame), before);
  const ghost = data([1, 2]);
  ghost.series = [{ id: "ttf", label: "TTF", values: [1, 2], ghost: true }];
  assert.notEqual(chartStructureSignature(ghost, frame), before);
  assert.notEqual(chartStructureSignature(data([1, 2], { axis: "gas-day" }), frame), before);
});

test("a forecast that starts or stops adds or drops a plotted series, so it rebuilds", () => {
  const before = chartStructureSignature(data([1, 2, 3]), frame);
  const forecast = data([1, 2, 3]);
  forecast.series = [{ id: "ttf", label: "TTF", values: [1, 2, 3], forecastFrom: 2 }];
  assert.notEqual(chartStructureSignature(forecast, frame), before);
  // Where the forecast starts moves with the data, not the structure.
  const later = data([1, 2, 3, 4]);
  later.series = [{ id: "ttf", label: "TTF", values: [1, 2, 3, 4], forecastFrom: 3 }];
  assert.equal(chartStructureSignature(later, frame), chartStructureSignature(forecast, frame));
});

test("bands and rules are part of the frame", () => {
  const before = chartStructureSignature(data([1, 2]), frame);
  const band = data([1, 2], { bands: [{ id: "5y", label: "5-yr", years: ["2025"], low: [0, 1], high: [2, 3] }] });
  assert.notEqual(chartStructureSignature(band, frame), before);
  const withMean = data([1, 2], { bands: [{ id: "5y", label: "5-yr", years: ["2025"], low: [0, 1], high: [2, 3], mean: [1, 2] }] });
  assert.notEqual(chartStructureSignature(withMean, frame), chartStructureSignature(band, frame));
  assert.notEqual(chartStructureSignature(data([1, 2], { rules: [{ id: "zero", value: 0, kind: "zero" }] }), frame), before);
  // A rule that moves keeps the frame: its position is read at draw time.
  assert.equal(
    chartStructureSignature(data([1, 2], { rules: [{ id: "t", value: 90, kind: "target" }] }), frame),
    chartStructureSignature(data([1, 2], { rules: [{ id: "t", value: 91, kind: "target" }] }), frame),
  );
});

test("height, density, theme, label room, sync and a fixed y range rebuild", () => {
  const base = chartStructureSignature(data([1, 2]), frame);
  for (const changed of [
    { height: 300 }, { compact: true }, { xPad: true }, { room: 80 }, { theme: "dark" }, { syncKey: "desk" }, { yRange: [0, 10] as [number, number] },
  ]) {
    assert.notEqual(chartStructureSignature(data([1, 2]), { ...frame, ...changed }), base, JSON.stringify(changed));
  }
});

test("bars and stacked areas are built from their values at construction: never updated in place", () => {
  const bars = data([1, 2]);
  bars.series = [{ id: "flow", label: "Flow", values: [1, 2], style: "bar" }];
  assert.equal(chartStructureSignature(bars, frame), null);
  const stacked = data([1, 2]);
  stacked.series = [{ id: "a", label: "A", values: [1, 2], style: "area", stack: true }];
  assert.equal(chartStructureSignature(stacked, frame), null);
  // A plain area is a fill under a line: its paths follow the values.
  const area = data([1, 2]);
  area.series = [{ id: "a", label: "A", values: [1, 2], style: "area" }];
  assert.ok(chartStructureSignature(area, frame));
});

test("the resolved colour and dash are structure: a line's slot, a simulated neighbour or the chart's simulated flag rebuilds", () => {
  const two = (extra: object = {}) => data([1, 2], { series: [
    { id: "a", label: "A", values: [1, 2] },
    { id: "b", label: "B", values: [1, 2], ...extra },
  ] });
  const before = chartStructureSignature(two(), frame);
  // Same ids and styles, but b now draws dashed: only the dash differs.
  assert.notEqual(chartStructureSignature(two({ simulated: true }), frame), before);
  // The chart declared simulated is its own structure (the badge), whatever the lines look like.
  const three = data([1, 2], { series: ["a", "b", "c"].map((id) => ({ id, label: id, values: [1, 2] })) });
  assert.notEqual(chartStructureSignature(three, { ...frame, simulated: true }), chartStructureSignature(three, frame));
  // A fourth line's hue and the line's palette position are in it; values are still not.
  const four = data([1, 2], { series: ["a", "b", "c", "d"].map((id) => ({ id, label: id, values: [1, 2] })) });
  assert.equal(chartStructureSignature(four, frame), chartStructureSignature({ ...four, series: four.series.map((s) => ({ ...s, values: [5, 6, 7] })) }, frame));
});
