import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test, { after } from "node:test";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { signedClass } from "../src/components/ui/dataGridModel.ts";
import { closeApiStoreHarness, loadApiStore } from "./support/apiStoreHarness.ts";

after(closeApiStoreHarness);

type Ui = typeof import("../src/components/ui/index.ts");

async function ui(): Promise<Ui> {
  const { load } = await loadApiStore();
  return load<Ui>("/src/components/ui/index.ts");
}

test("the sign given decides the direction; zero and no value stay neutral", () => {
  assert.equal(signedClass(0.4), "ds-signed-up");
  assert.equal(signedClass(-0.01), "ds-signed-down");
  assert.equal(signedClass(0), "");
  assert.equal(signedClass(null), "");
  assert.equal(signedClass(undefined), "");
  assert.equal(signedClass(Number.NaN), "");
});

test("a stale, delayed or published figure takes no direction colour whatever its sign", () => {
  assert.equal(signedClass(5, true), "");
  assert.equal(signedClass(-5, true), "");
});

test("SignedFigure sets the colour class, the data hook and the glyph from the sign", async () => {
  const { SignedFigure } = await ui();
  const up = renderToStaticMarkup(h(SignedFigure, { value: 1.25, children: "+1.25" }));
  assert.match(up, /class="ds-signed-up" data-direction="up"/);
  assert.match(up, /\+1\.25/);
  assert.match(up, /▲/);
  const down = renderToStaticMarkup(h(SignedFigure, { value: -2, className: "x", children: "-2.00" }));
  assert.match(down, /class="x ds-signed-down" data-direction="down"/);
  assert.match(down, /▼/);
});

test("SignedFigure keeps the figure but no colour and no glyph for zero, no value or neutral", async () => {
  const { SignedFigure } = await ui();
  for (const props of [{ value: 0 }, { value: null }, { value: 3, neutral: true }]) {
    const html = renderToStaticMarkup(h(SignedFigure, { ...props, children: "1.00" }));
    assert.doesNotMatch(html, /ds-signed|data-direction|▲|▼/);
    assert.match(html, /1\.00/);
  }
});

test("the direction colour comes from the mapping layer only, in the glyph, the figure and the flash", () => {
  const primitives = readFileSync(new URL("../src/components/ui/primitives.css", import.meta.url), "utf8");
  assert.match(primitives, /\.ds-direction\[data-direction="up"\],\s*\.ds-signed-up \{\s*color: var\(--ds-direction-up\);/);
  assert.match(primitives, /\.ds-direction\[data-direction="down"\],\s*\.ds-signed-down \{\s*color: var\(--ds-direction-down\);/);
  const grid = readFileSync(new URL("../src/components/ui/datagrid.css", import.meta.url), "utf8");
  assert.match(grid, /var\(--ds-direction-up\)/);
  assert.match(grid, /var\(--ds-direction-down\)/);
  assert.doesNotMatch(grid, /--pnl-(up|down)/);
});
