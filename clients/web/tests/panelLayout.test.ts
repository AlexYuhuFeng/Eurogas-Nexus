/**
 * The customisable workspace's layout model (app/workspace/panelLayout.ts): the built-in
 * arrangement, applying a saved one, moving, resizing, hiding and adding back, and what a layout
 * saved by an older or newer version of the screen does. Pure functions; no DOM.
 */
import assert from "node:assert/strict";
import test from "node:test";

import {
  LAYOUT_VERSION,
  applySaved,
  canResize,
  defaultLayout,
  hidePanel,
  hiddenPanels,
  isDefaultLayout,
  moveDown,
  moveEarlier,
  moveLater,
  moveTo,
  moveUp,
  placePanels,
  resize,
  showPanel,
  toPayload,
  visiblePanels,
  type ScreenSpec,
} from "../src/app/workspace/panelLayout.ts";
import { OPPORTUNITIES_SPEC } from "../src/app/workspace/opportunitiesWorkspace.ts";

const ids = (layout: readonly { id: string }[]) => layout.map((entry) => entry.id);
const spec = OPPORTUNITIES_SPEC;

test("the built-in arrangement is today's order: prices, list, spreads, chart, fundamentals, due, deadlines", () => {
  const wide = defaultLayout(spec);
  assert.deepEqual(ids(visiblePanels(wide)), ["prices", "opportunities", "spreads", "chart", "fundamentals", "due", "deadlines"]);
  assert.deepEqual(ids(hiddenPanels(wide)), ["news"], "News is not shown until it is added");
});

test("the narrower desktop's built-in arrangement is its own order and shows no chart or fundamentals", () => {
  const desk = defaultLayout(spec, "desk");
  assert.deepEqual(ids(visiblePanels(desk)), ["prices", "spreads", "opportunities", "due", "deadlines"]);
  assert.deepEqual(ids(hiddenPanels(desk)).sort(), ["chart", "fundamentals", "news"]);
});

test("the built-in arrangement fills the 12-column grid the way the fixed screen does", () => {
  const wide = placePanels(defaultLayout(spec), 12);
  const at = (id: string) => wide.find((item) => item.id === id)!;
  assert.deepEqual([at("prices").row, at("prices").col, at("opportunities").row, at("opportunities").col], [1, 1, 1, 8]);
  assert.deepEqual([at("spreads").row, at("chart").row, at("fundamentals").row, at("due").row], [5, 5, 5, 5]);
  // Due and deadlines share the side column, one over the other.
  assert.deepEqual([at("due").col, at("deadlines").col, at("due").row, at("deadlines").row], [11, 11, 5, 7]);
  const desk = placePanels(defaultLayout(spec, "desk"), 12);
  assert.equal(desk.find((item) => item.id === "opportunities")!.row, 5, "the list sits under prices and spreads");
});

test("a default arrangement is never stored; a changed one is", () => {
  assert.equal(toPayload(spec, defaultLayout(spec)), null);
  assert.equal(toPayload(spec, defaultLayout(spec, "desk"), "desk"), null);
  const moved = moveLater(defaultLayout(spec), "prices");
  const payload = toPayload(spec, moved)!;
  assert.equal(payload.v, LAYOUT_VERSION);
  assert.deepEqual(payload.variants!.wide.map((p) => p.id), ids(moved));
  assert.equal(isDefaultLayout(spec, applySaved(spec, payload)), false);
});

test("a stored layout comes back as it was saved (round trip)", () => {
  let layout = defaultLayout(spec);
  layout = moveTo(layout, "fundamentals", "prices");
  layout = resize(spec, layout, "chart", 2, -1);
  layout = hidePanel(layout, "due");
  layout = showPanel(layout, "news");
  assert.deepEqual(applySaved(spec, toPayload(spec, layout)), layout);
});

test("applying an unreadable or newer saved value gives the built-in arrangement", () => {
  const builtIn = defaultLayout(spec);
  for (const bad of [null, undefined, "x", 3, [], {}, { v: 1 }, { v: 1, panels: "prices" }, { v: 2, panels: [{ id: "prices", c: 6, r: 4 }] }, { v: 1, panels: [] }, { v: 1, panels: [{ id: "gone", c: 3, r: 3 }] }]) {
    assert.deepEqual(applySaved(spec, bad), builtIn);
  }
});

test("a layout saved by an older version: removed panels are dropped, new panels join in their built-in place", () => {
  // Saved when the screen had no News panel and still had a panel "legacy_ticker".
  const old = {
    v: 1,
    panels: [
      { id: "fundamentals", c: 4, r: 4 },
      { id: "legacy_ticker", c: 3, r: 3 },
      { id: "prices", c: 7, r: 4 },
      { id: "opportunities", c: 5, r: 4 },
      { id: "spreads", c: 4, r: 4 },
      { id: "chart", c: 3, r: 4 },
      { id: "due", c: 2, r: 2 },
      { id: "deadlines", c: 2, r: 2 },
    ],
  };
  const layout = applySaved(spec, old);
  assert.deepEqual(ids(layout), ["fundamentals", "prices", "opportunities", "spreads", "chart", "due", "deadlines", "news"]);
  assert.equal(layout.find((entry) => entry.id === "news")!.hidden, true, "a new panel keeps its built-in hidden state");
  // A newly added panel lands after the panel before it in the built-in order.
  const bigger: ScreenSpec = { ...spec, panels: [...spec.panels.slice(0, 3), { id: "alerts", cols: [2, 6, 3], rows: [2, 6, 3] }, ...spec.panels.slice(3)] };
  const withNew = applySaved(bigger, { v: 1, panels: spec.panels.map((p) => ({ id: p.id, c: p.cols[2], r: p.rows[2] })) });
  assert.deepEqual(ids(withNew).slice(0, 5), ["prices", "opportunities", "spreads", "alerts", "chart"]);
});

test("saved sizes are clamped to today's limits and repeats and junk are ignored", () => {
  const layout = applySaved(spec, {
    v: 1,
    panels: [
      { id: "prices", c: 1, r: 99 },
      { id: "prices", c: 12, r: 3 },
      { id: "due", c: Number.NaN, r: "tall" },
      null,
      { id: 5 },
      { id: "chart", c: 99.4, r: 0 },
    ],
  });
  const prices = layout.find((entry) => entry.id === "prices")!;
  assert.deepEqual([prices.cols, prices.rows], [6, 8]);
  assert.equal(layout.filter((entry) => entry.id === "prices").length, 1);
  const due = layout.find((entry) => entry.id === "due")!;
  assert.deepEqual([due.cols, due.rows], [2, 2], "an unreadable size falls back to the built-in size");
  const chart = layout.find((entry) => entry.id === "chart")!;
  assert.deepEqual([chart.cols, chart.rows], [12, 2]);
  assert.equal(new Set(ids(layout)).size, spec.panels.length, "every declared panel appears exactly once");
});

test("a very long saved list is bounded", () => {
  const panels = Array.from({ length: 5000 }, (_, i) => ({ id: i % 2 ? "prices" : `x${i}`, c: 3, r: 3 }));
  assert.equal(applySaved(spec, { v: 1, panels }).length, spec.panels.length);
});

test("move earlier and later step over the panels shown and keep hidden ones in place", () => {
  let layout = hidePanel(defaultLayout(spec), "opportunities");
  layout = moveLater(layout, "prices");
  // With the list hidden, prices moves past spreads (the next panel shown), not past the hidden list.
  assert.deepEqual(ids(visiblePanels(layout)).slice(0, 3), ["spreads", "prices", "chart"]);
  assert.deepEqual(ids(layout).slice(0, 3), ["opportunities", "spreads", "prices"]);
  assert.deepEqual(ids(moveEarlier(layout, "prices")).slice(0, 3), ["opportunities", "prices", "spreads"]);
  const first = defaultLayout(spec);
  assert.deepEqual(moveEarlier(first, "prices"), first, "the first panel cannot go earlier");
  const last = moveLater(first, "deadlines");
  assert.deepEqual(last, first, "the last panel shown cannot go later (a hidden one after it does not count)");
});

test("move up and down go a row at a time, over the panel that sits above or below", () => {
  const start = defaultLayout(spec);
  const up = moveUp(start, "deadlines", 12);
  const rowOf = (layout: typeof start, id: string) => placePanels(layout, 12).find((item) => item.id === id)!.row;
  assert.ok(rowOf(up, "deadlines") < rowOf(up, "due"), "deadlines went over due");
  const down = moveDown(start, "prices", 12);
  assert.ok(rowOf(down, "prices") > rowOf(down, "spreads"), "prices went under the row below it");
  assert.deepEqual(moveUp(start, "prices", 12), start, "nothing above the top row");
  assert.deepEqual(moveDown(start, "deadlines", 12), start, "nothing below the bottom");
  assert.deepEqual(moveUp(start, "no_such_panel", 12), start);
});

test("drop on a panel puts the dragged one in its place; dropping on itself changes nothing", () => {
  const start = defaultLayout(spec);
  assert.deepEqual(ids(moveTo(start, "fundamentals", "prices")).slice(0, 2), ["fundamentals", "prices"]);
  assert.deepEqual(ids(moveTo(start, "prices", "deadlines")).slice(-3), ["deadlines", "prices", "news"]);
  assert.equal(moveTo(start, "prices", "prices"), start);
  assert.equal(moveTo(start, "prices", "nowhere"), start);
});

test("resizing steps a span at a time and stops at each panel's limits", () => {
  let layout = defaultLayout(spec);
  const prices = () => layout.find((entry) => entry.id === "prices")!;
  for (let i = 0; i < 20; i += 1) layout = resize(spec, layout, "prices", 1, 1);
  assert.deepEqual([prices().cols, prices().rows], [12, 8]);
  for (let i = 0; i < 20; i += 1) layout = resize(spec, layout, "prices", -1, -1);
  assert.deepEqual([prices().cols, prices().rows], [6, 3], "a price board never gets narrower than it can be read");
  assert.equal(canResize(spec, layout, "prices", -1, 0), false);
  assert.equal(canResize(spec, layout, "prices", 1, 0), true);
  const same = defaultLayout(spec);
  assert.equal(resize(spec, same, "due", 0, 0), same);
  assert.equal(resize(spec, same, "nothing", 1, 1), same);
});

test("hide and add back: the panel keeps its size and its place in the order", () => {
  const start = defaultLayout(spec);
  const hidden = hidePanel(start, "chart");
  assert.deepEqual(ids(visiblePanels(hidden)), ["prices", "opportunities", "spreads", "fundamentals", "due", "deadlines"]);
  assert.deepEqual(ids(hiddenPanels(hidden)), ["chart", "news"]);
  assert.deepEqual(showPanel(hidden, "chart"), start);
  assert.equal(hidePanel(hidden, "chart"), hidden);
  assert.equal(showPanel(start, "prices"), start);
});

test("the grid's placement matches automatic placement in rows, and never leaves the grid", () => {
  const layout = defaultLayout(spec).map((entry) => ({ ...entry, cols: 7, rows: 2, hidden: false })).filter((entry) => entry.id !== "news");
  const placed = placePanels(layout, 12);
  for (const item of placed) assert.ok(item.col >= 1 && item.col + item.cols - 1 <= 12);
  // Seven columns wide: two never fit side by side, so each starts a new row band.
  assert.deepEqual(placed.map((item) => item.col), placed.map(() => 1));
  assert.deepEqual(placed.map((item) => item.row), [1, 3, 5, 7, 9, 11, 13]);
});
