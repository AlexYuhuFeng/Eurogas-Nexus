/** The chart layer's pure rules (UX-09): gas-day ticks, periods, stacks, gaps and the CSV export. */
import assert from "node:assert/strict";
import test from "node:test";

import {
  DASH,
  HUE_ORDER,
  seriesLooks,
  chartCsv,
  gasDayTicks,
  nextPointIndex,
  periodLabel,
  periodTicks,
  splitForecast,
  stackBases,
  valueRange,
  xLabel,
  xValues,
  type ChartData,
  type ChartSeries,
} from "../src/components/ui/charts/chartModel.ts";

function days(first: string, count: number): string[] {
  const start = Date.parse(`${first}T00:00:00Z`);
  return Array.from({ length: count }, (_, index) => new Date(start + index * 86_400_000).toISOString().slice(0, 10));
}

test("a gas-day series is plotted at gas-day starts (05:00 UTC winter, 04:00 UTC summer), never midnight", () => {
  const [winter, summer] = xValues({ axis: "gas-day", x: ["2026-11-16", "2026-07-01"] });
  assert.equal(new Date(winter * 1000).toISOString(), "2026-11-16T05:00:00.000Z");
  assert.equal(new Date(summer * 1000).toISOString(), "2026-07-01T04:00:00.000Z");
  // Across the October clock change the step is 25 hours, as the gas day is.
  const [before, after] = xValues({ axis: "gas-day", x: ["2026-10-24", "2026-10-25"] });
  assert.equal(after - before, 25 * 3600);
  assert.equal(xLabel("gas-day", "2026-11-16"), "16 Nov 2026");
});

test("gas-day ticks fit the budget, keep the last day, and fall back to month starts", () => {
  const week = days("2026-11-10", 7);
  assert.deepEqual(gasDayTicks(week, 10), [0, 1, 2, 3, 4, 5, 6]);
  const month = days("2026-10-18", 30);
  const ticks = gasDayTicks(month, 6);
  assert.ok(ticks.length <= 6, String(ticks));
  assert.equal(ticks.at(-1), 29, "today keeps its tick");
  const season = days("2026-07-20", 120);
  const monthly = gasDayTicks(season, 6);
  assert.ok(monthly.every((index) => season[index].endsWith("-01")), monthly.map((i) => season[i]).join());
  assert.equal(gasDayTicks([], 5).length, 0);
});

test("delivery periods read as the desk names them, ticks thinned evenly", () => {
  assert.equal(periodLabel("2026-12"), "Dec-26");
  assert.equal(periodLabel("Q1-27"), "Q1-27");
  assert.deepEqual(xValues({ axis: "period", x: ["2026-12", "2027-01"] }), [0, 1]);
  assert.deepEqual(periodTicks(36, 12), [0, 3, 6, 9, 12, 15, 18, 21, 24, 27, 30, 33]);
  assert.deepEqual(periodTicks(5, 12), [0, 1, 2, 3, 4]);
});

test("stacks go up for supply and down for an injection; a gap stays a gap", () => {
  const series = [
    { id: "a", label: "Norway", values: [10, 10, null], stack: true },
    { id: "b", label: "LNG", values: [5, 4, 3], stack: true },
    { id: "c", label: "Storage", values: [2, -3, 1], stack: true },
  ];
  const bases = stackBases(series, 3);
  assert.deepEqual(bases.get("a"), [0, 0, null]);
  assert.deepEqual(bases.get("b"), [10, 10, 0]);
  assert.deepEqual(bases.get("c"), [15, 0, 3]);
  const range = valueRange({ axis: "gas-day", x: ["1", "2", "3"], xTitle: "Gas day", unit: "GWh/d", series })!;
  assert.ok(range[0] <= -3 && range[1] >= 17, String(range));
});

test("the CSV export is the plotted data: units in the header, gaps empty, simulated named", () => {
  const data: ChartData = {
    axis: "period",
    x: ["2026-12", "2027-01"],
    xTitle: "Delivery month",
    unit: "EUR/MWh",
    series: [
      { id: "ttf", label: "TTF", values: [31.4, null], simulated: true },
      { id: "the", label: "THE, Germany", values: [32.1, 33] },
    ],
  };
  assert.equal(chartCsv(data), 'Delivery month,TTF [simulated] (EUR/MWh),"THE, Germany (EUR/MWh)"\n2026-12,31.4,32.1\n2027-01,,33\n');
});

test("keyboard steps skip points no series has; a forecast shares its joining point", () => {
  const data: ChartData = {
    axis: "gas-day",
    x: days("2026-11-01", 5),
    xTitle: "Gas day",
    unit: "%",
    series: [{ id: "f", label: "Fill", values: [1, null, null, 4, 5] }],
  };
  assert.equal(nextPointIndex(data, 0, 1), 3);
  assert.equal(nextPointIndex(data, 3, -1), 0);
  assert.equal(nextPointIndex(data, 4, 1), 4);
  const [measured, forecast] = splitForecast({ id: "c", label: "Call", values: [1, 2, 3, 4], forecastFrom: 2 });
  assert.deepEqual(measured.values, [1, 2, null, null]);
  assert.deepEqual(forecast!.values, [null, 2, 3, 4]);
});

/* ------------------------------------------------------------------ series looks (colour and dash) */

const lines = (count: number, extra: Partial<ChartSeries> = {}): ChartData => ({
  axis: "gas-day",
  x: ["2026-11-01", "2026-11-02"],
  xTitle: "",
  unit: "EUR/MWh",
  series: Array.from({ length: count }, (_, at) => ({ id: `s${at}`, label: `S${at}`, values: [1, 2], ...extra })),
});
const tokens = (data: ChartData) => seriesLooks(data).map((look) => look.token);

test("one, two and three plain lines: ink, grey, then hue; no dash (blue is our own book, not the subject)", () => {
  assert.deepEqual(tokens(lines(1)), ["text-1"]);
  assert.deepEqual(tokens(lines(2)), ["text-1", "text-3"]);
  const three = seriesLooks(lines(3));
  assert.deepEqual(three.map((look) => look.token), ["text-1", "text-3", "series-2"]);
  assert.ok(three.every((look) => look.dash === null));
});

test("hue starts at the third line: series-2, then 4, 6, 7, and blue, amber, violet last; no dashes", () => {
  assert.deepEqual(tokens(lines(6)), ["text-1", "text-3", "series-2", "series-4", "series-6", "series-7"]);
  assert.deepEqual(
    tokens(lines(10)).slice(2),
    ["series-2", "series-4", "series-6", "series-7", "series-1", "series-3", "series-5", "series-8"],
  );
  assert.deepEqual([...HUE_ORDER], [2, 4, 6, 7, 1, 3, 5, 8]);
  assert.ok(seriesLooks(lines(6)).every((look) => look.dash === null));
});

test("context stays grey and takes no plain slot of its own: a ghost or band mean owns the grey", () => {
  const withGhost = lines(2);
  withGhost.series = [
    { id: "this", label: "This year", values: [1, 2] },
    { id: "last", label: "Last year", values: [1, 2], ghost: true },
    { id: "other", label: "Other", values: [1, 2] },
  ];
  assert.deepEqual(tokens(withGhost), ["text-1", "text-3", "series-2"]);
  const banded = { ...lines(2), bands: [{ id: "5y", label: "5-yr", years: ["2025"], low: [0, 1], high: [2, 3], mean: [1, 2] }] };
  assert.deepEqual(tokens(banded), ["text-1", "series-2"]);
  const ref = lines(2);
  ref.series = [...ref.series, { id: "zero", label: "Zero", values: [0, 0], reference: true }];
  assert.deepEqual(seriesLooks(ref).map((look) => look.token), ["text-1", "text-3", "text-3"]);
  assert.deepEqual(seriesLooks(ref)[2].dash, DASH.reference);
});

test("a dash only marks a simulated, forecast or reference series; a simulated or forecast series changes no one's colour", () => {
  const dashes = new Set(Object.values(DASH).map((dash) => dash.join(",")));
  assert.equal(dashes.size, Object.keys(DASH).length, "every dash pattern is its own");
  assert.ok(!("plain" in DASH), "no plain line is dashed");
  const simulated = lines(3);
  simulated.series[1] = { ...simulated.series[1], simulated: true };
  const forecast = lines(3);
  forecast.series[0] = { ...forecast.series[0], values: [1, 2, 3], forecastFrom: 1 };
  for (const data of [simulated, forecast]) {
    assert.deepEqual(tokens(data), tokens(lines(3)));
    assert.deepEqual(tokens(data), ["text-1", "text-3", "series-2"]);
  }
  // The simulated line keeps the simulated dash; every other line is solid.
  assert.deepEqual(seriesLooks(simulated).map((look) => look.dash), [null, DASH.simulated, null]);
  assert.ok(seriesLooks(forecast).every((look) => look.dash === null));
  // A forecast part is dashed by the chart, not by the look of the line.
  const one = lines(1);
  one.series = [{ id: "ttf", label: "TTF", values: [1, 2, 3], forecastFrom: 2 }];
  assert.deepEqual(seriesLooks(one), [{ token: "text-1", dash: null }]);
  // Any dash on any look is simulated or reference.
  const mixed = lines(5);
  mixed.series[4] = { ...mixed.series[4], reference: true };
  mixed.series[3] = { ...mixed.series[3], simulated: true };
  seriesLooks(mixed).forEach((look, at) => assert.ok(look.dash === null || at === 3 || at === 4));
});

test("bars and stacked members always take a hue; an explicit colour is honoured there, not on a plain line", () => {
  const stack = lines(3);
  stack.series = stack.series.map((item, at) => ({ ...item, style: "bar" as const, stack: true, colour: at + 1 }));
  assert.deepEqual(tokens(stack), ["series-1", "series-2", "series-3"]);
  const plainNamed = lines(2);
  plainNamed.series[0] = { ...plainNamed.series[0], colour: 3 };
  assert.deepEqual(tokens(plainNamed), ["text-1", "text-3"]);
  const mixed = lines(2);
  mixed.series = [{ ...mixed.series[0], style: "bar", stack: true, colour: 2 }, mixed.series[1]];
  assert.deepEqual(tokens(mixed), ["series-2", "series-4"]);
});
