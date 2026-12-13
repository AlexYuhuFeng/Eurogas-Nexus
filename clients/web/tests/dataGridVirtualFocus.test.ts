/**
 * DataGrid windowing x keyboard: a windowed grid mounts only the rows near the scroll offset, so
 * a key move must scroll the destination row into the window before focusing it. The index to
 * scroll-offset arithmetic is a pure helper; the wiring is pinned in the source.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { gridRowPx } from "../src/app/model/readingSize.ts";
import { gridRowIndex, gridScrollTopForRow } from "../src/components/ui/keyboard.ts";

const view = { viewportPx: 400, rowPx: 32, headerPx: 32, count: 500 };

test("a row already inside the visible band keeps the scroll offset", () => {
  // band: scrollTop+header .. scrollTop+viewport = 132 .. 500 -> rows 3..14 fully visible
  assert.equal(gridScrollTopForRow(5, { ...view, scrollTop: 100 }), 100);
});

test("a row below the viewport scrolls so its bottom edge meets the viewport", () => {
  const top = gridScrollTopForRow(100, { ...view, scrollTop: 0 });
  assert.equal(top, 32 + 100 * 32 + 32 - 400);
});

test("a row above the visible band scrolls so it sits just under the sticky header", () => {
  const top = gridScrollTopForRow(2, { ...view, scrollTop: 3000 });
  assert.equal(top, 2 * 32);
});

test("End and Home reach the last and first rows, clamped to the scrollable range", () => {
  const last = gridRowIndex(0, view.count, "End")!;
  assert.equal(last, 499);
  const bottom = gridScrollTopForRow(last, { ...view, scrollTop: 0 });
  assert.equal(bottom, 32 + 500 * 32 - 400);
  assert.equal(gridScrollTopForRow(gridRowIndex(499, 500, "Home")!, { ...view, scrollTop: bottom }), 0);
});

test("the destination row lands inside the rendered window (12 rows overscan) for Page and Arrow keys", () => {
  for (const key of ["ArrowDown", "ArrowUp", "PageDown", "PageUp", "Home", "End"]) {
    for (const from of [0, 7, 250, 499]) {
      const next = gridRowIndex(from, 500, key);
      if (next === null) continue;
      const scrollTop = gridScrollTopForRow(next, { ...view, scrollTop: from * 32 });
      const start = Math.max(0, Math.floor(scrollTop / 32) - 12);
      const end = Math.min(500, Math.ceil((scrollTop + 400) / 32) + 12);
      assert.ok(next >= start && next < end, `${key} from ${from} -> ${next} in [${start}, ${end})`);
    }
  }
});

test("the Large reading size's taller row (gridRowPx) moves the offsets", () => {
  const regular = gridRowPx("regular", "regular", "standard");
  const large = gridRowPx("regular", "regular", "large");
  assert.ok(large > regular);
  const at = (rowPx: number) => gridScrollTopForRow(200, { ...view, rowPx, scrollTop: 0 });
  assert.equal(at(large), 32 + 200 * large + large - 400);
  assert.ok(at(large) > at(regular));
});

test("degenerate inputs stay at a valid offset", () => {
  assert.equal(gridScrollTopForRow(3, { ...view, count: 0, scrollTop: 50 }), 50);
  assert.equal(gridScrollTopForRow(3, { ...view, rowPx: 0, scrollTop: 50 }), 50);
  assert.equal(gridScrollTopForRow(10_000, { ...view, scrollTop: 0 }), 32 + 500 * 32 - 400);
  assert.equal(gridScrollTopForRow(-5, { ...view, scrollTop: 0 }), 0);
});

test("DataGrid scrolls the window before focusing and focuses once the row is mounted", () => {
  const source = readFileSync(new URL("../src/components/ui/DataGrid.tsx", import.meta.url), "utf8");
  assert.match(source, /gridScrollTopForRow\(next/);
  assert.match(source, /pendingFocusIndex/);
  assert.match(source, /useLayoutEffect\(\(\) => \{[\s\S]*?pendingFocusIndex\.current/);
  assert.match(source, /if \(virtualize && wrap\)/, "the non-virtualized path keeps its plain focus");
  assert.match(source, /rowPx,\s*\n\s*headerPx/, "the measured (Large-aware) row height is used");
});
