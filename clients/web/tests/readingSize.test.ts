/**
 * Reading size (app/model/readingSize.ts, tokens.css `data-reading-size="large"`): panel windows read
 * Large by default and the full workspace Standard, the choice is per window, the Large values are
 * tokens, Large wins over row density, and the one place that needs a row height in pixels
 * (DataGrid windowing) follows the tokens.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  READING_SIZE_SESSION_KEY,
  applyReadingSize,
  clearStoredReadingSize,
  defaultReadingSize,
  gridRowPx,
  isReadingSize,
  pxFromToken,
  readStoredReadingSize,
  READING_SIZE_OWNER_KEY,
  resolveReadingSize,
  settleFreshReadingSize,
  takeFreshReadingSize,
  withFreshReadingSize,
  writeStoredReadingSize,
} from "../src/app/model/readingSize.ts";

const SRC = new URL("../src/", import.meta.url);
const read = (path: string) => readFileSync(new URL(path, SRC), "utf8");
const css = read("styles/tokens.css").replace(/\/\*[\s\S]*?\*\//g, "");
const code = (source: string) => source.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");

function block(selector: string): Record<string, string> {
  const start = css.indexOf(`${selector} {`);
  assert.ok(start >= 0, `${selector} block in tokens.css`);
  const body = css.slice(css.indexOf("{", start) + 1, css.indexOf("}", start));
  return Object.fromEntries([...body.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
}

function memoryStorage(initial: Record<string, string> = {}) {
  const data = new Map(Object.entries(initial));
  return {
    getItem: (key: string) => data.get(key) ?? null,
    setItem: (key: string, value: string) => void data.set(key, value),
    data,
  };
}

test("a panel window opens Large, the full workspace Standard, and an explicit choice wins", () => {
  assert.equal(defaultReadingSize("panel"), "large");
  assert.equal(defaultReadingSize("full"), "standard");
  assert.equal(resolveReadingSize(null, "panel"), "large");
  assert.equal(resolveReadingSize(null, "full"), "standard");
  assert.equal(resolveReadingSize("standard", "panel"), "standard");
  assert.equal(resolveReadingSize("large", "full"), "large");
  assert.equal(resolveReadingSize("huge", "panel"), "large", "an unknown value is no choice");
  assert.equal(isReadingSize("large"), true);
  assert.equal(isReadingSize("compact"), false);
});

test("the choice is per window: this tab's sessionStorage, and only an explicit choice is stored", () => {
  const storage = memoryStorage();
  assert.equal(readStoredReadingSize(storage), null, "no choice stored until the user makes one");
  writeStoredReadingSize("large", storage);
  assert.equal(storage.data.get(READING_SIZE_SESSION_KEY), "large");
  assert.equal(readStoredReadingSize(storage), "large");
  assert.equal(readStoredReadingSize(memoryStorage({ [READING_SIZE_SESSION_KEY]: "wide" })), null);
  const store = code(read("stores/readingSize.ts"));
  assert.doesNotMatch(store, /localStorage/, "never the device-wide store: the choice is per window");
  assert.match(read("app/model/readingSize.ts"), /sessionStorage/);
  // "Open full workspace" follows the new kind unless the user chose.
  assert.match(store, /followWindowKind: \(kind\) => \{\s*set\(\{ size: applyReadingSize\(resolveReadingSize\(readStoredReadingSize\(\), kind\)\) \}\);/);
});

test("applying sets data-reading-size on the document root", () => {
  const root = { dataset: {} as DOMStringMap };
  assert.equal(applyReadingSize("large", root), "large");
  assert.equal(root.dataset.readingSize, "large");
  applyReadingSize("standard", root);
  assert.equal(root.dataset.readingSize, "standard");
  // `data-reading` already means "this figure is still being read" (the trader board; the first-use
  // hints and the acceptance sweep wait while one is on screen). The root must never carry it.
  assert.equal("reading" in root.dataset, false, "the root never carries data-reading");
});

test("Large is tokens: the owner's sizes, scoped by attribute like density", () => {
  const large = block(':root[data-reading-size="large"]');
  assert.equal(large["--ds-text-base"], "16px", "body and controls");
  assert.equal(large["--ds-text-table"], "16px", "table cells");
  assert.equal(large["--ds-text-md"], "18px", "panel titles");
  assert.equal(large["--ds-text-xl"], "22px", "page title");
  assert.equal(large["--ds-text-num"], "28px", "key figures");
  assert.equal(large["--ds-line-num"], "32px", "on a 32 px line");
  assert.equal(large["--ds-text-xs"], "14px", "captions");
  assert.equal(large["--ds-text-sm"], "14px");
  assert.equal(large["--ds-row"], "36px", "rows");
  // Every Large line height holds its text, and Chinese adds 2 px at every step.
  const zhStart = css.indexOf(':root[data-reading-size="large"]:lang(zh),');
  assert.ok(zhStart >= 0, "the Chinese Large block");
  const zhBody = css.slice(css.indexOf("{", zhStart) + 1, css.indexOf("}", zhStart));
  const zh = Object.fromEntries([...zhBody.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
  for (const step of ["xs", "sm", "base", "md", "xl", "num"]) {
    const text = Number.parseInt(large[`--ds-text-${step === "num" ? "num" : step}`] ?? "0", 10);
    const line = Number.parseInt(large[`--ds-line-${step}`], 10);
    assert.ok(line > text, `Large line-${step} ${line} holds ${text}px text`);
    assert.equal(Number.parseInt(zh[`--ds-line-${step}`], 10), line + 2, `Chinese Large line-${step} is +2`);
  }
  // Only type and rows move: controls, space and radii are not in the block.
  for (const name of Object.keys(large)) assert.match(name, /^--ds-(text|line|row)/, name);
  // Nothing in the Standard defaults changed.
  const root = block(":root");
  assert.equal(root["--ds-text-base"], "13px");
  assert.equal(root["--ds-row"], "32px");
  assert.equal(root["--ds-duration-flash"], "400ms");
});

test("with row density, Large wins: its block is after density's and as specific, so rows are 36 in both", () => {
  const density = css.indexOf(':root[data-density="compact"] {');
  const large = css.indexOf(':root[data-reading-size="large"] {');
  assert.ok(density >= 0 && large > density, "the Large block follows the density block");
  assert.equal(block(':root[data-density="compact"]')["--ds-row"], "28px");
  // Same attribute-selector shape, so equal specificity and the later rule wins; and Large sets
  // each token compact density sets, or the compact value would leak through.
  for (const name of Object.keys(block(':root[data-density="compact"]'))) {
    assert.ok(name in block(':root[data-reading-size="large"]'), `Large sets ${name}`);
  }
});

test("the grid's pixel row heights equal the tokens in every reading size and density", () => {
  const standard = block(":root");
  const compact = block(':root[data-density="compact"]');
  const large = block(':root[data-reading-size="large"]');
  const px = (value: string) => Number.parseInt(value, 10);
  assert.equal(gridRowPx("regular", "comfortable", "standard"), px(standard["--ds-row"]));
  assert.equal(gridRowPx("compact", "comfortable", "standard"), px(standard["--ds-row-header"]));
  assert.equal(gridRowPx("regular", "compact", "standard"), px(compact["--ds-row"]));
  assert.equal(gridRowPx("compact", "compact", "standard"), px(compact["--ds-row-header"]));
  for (const density of ["comfortable", "compact"] as const) {
    assert.equal(gridRowPx("regular", density, "large"), px(large["--ds-row"]));
    assert.equal(gridRowPx("compact", density, "large"), px(large["--ds-row-header"]));
  }
  assert.equal(gridRowPx("regular", "compact", "large"), 36);
  assert.equal(pxFromToken(" 36px "), 36);
  assert.equal(pxFromToken("2rem"), null);
  assert.equal(pxFromToken(null), null);
});

test("DataGrid windowing takes its row height from the reading size, not a literal", () => {
  const grid = code(read("components/ui/DataGrid.tsx"));
  assert.doesNotMatch(grid, /density === "compact" \? 28 : 32/, "no literal row height");
  assert.match(grid, /useReadingSizeStore\(\(store\) => store\.size\)/);
  assert.match(grid, /useDensityStore\(\(store\) => store\.density\)/);
  assert.match(grid, /gridRowPx\(density, globalDensity, reading\)/);
  // Measured from the element's own tokens after render, and re-measured when either changes.
  assert.match(grid, /getPropertyValue\(token\)/);
  assert.match(grid, /\[virtualize, density, globalDensity, reading\]/);
});

test("Sparkline cells stay inside the smallest row: 20 px charts in 28 px and larger rows", () => {
  for (const file of ["components/StorageByCountryPanel.tsx", "components/research/FlowsPanel.tsx", "components/research/LngByCountryPanel.tsx"]) {
    const match = /<Sparkline[^>]*height=\{(\d+)\}/.exec(read(file));
    assert.ok(match && Number(match[1]) <= gridRowPx("compact", "compact", "standard") - 4, file);
  }
});

test("a panel window opens Large at start-up, and the switch and the palette pair exist", () => {
  const main = code(read("main.tsx"));
  assert.match(main, /applyStoredReadingSize\(\);/);
  const store = code(read("stores/readingSize.ts"));
  assert.match(store, /isPanelWindowSearch\(search\) \? "panel" : "full"/);
  const shell = code(read("app/shell/AppShell.tsx"));
  assert.match(shell, /<ReadingSizeSync panel=\{panelMode\} \/>/);
  assert.match(shell, /utility === "reading-large" \|\| utility === "reading-standard"/);
  const header = code(read("components/PanelWindowHeader.tsx"));
  assert.match(header, /<ReadingSizeToggle t=\{t\} \/>/);
  const en = JSON.parse(read("i18n/en.json")) as Record<string, string>;
  const zh = JSON.parse(read("i18n/zh.json")) as Record<string, string>;
  for (const key of ["window.reading_toggle", "window.reading_toggle_title", "window.reading_notice_large", "window.reading_notice_standard", "palette.reading_large", "palette.reading_standard"]) {
    assert.ok(en[key] && zh[key], key);
    assert.notEqual(en[key], zh[key], key);
    assert.match(zh[key], /[一-鿿]/, key);
  }
});

test("a pop-out does not inherit the opener's copied sessionStorage choice", () => {
  const opened = withFreshReadingSize("window=panel&workspace=market");
  assert.deepEqual(takeFreshReadingSize(opened), { fresh: true, search: "window=panel&workspace=market" });
  assert.deepEqual(takeFreshReadingSize("window=panel"), { fresh: false, search: "window=panel" });

  // The browser copied the opener's explicit Standard into the child; the mark drops it.
  const copied = { ...memoryStorage({ [READING_SIZE_SESSION_KEY]: "standard" }), removeItem(key: string) { this.data.delete(key); } };
  assert.equal(readStoredReadingSize(copied), "standard");
  clearStoredReadingSize(copied);
  assert.equal(readStoredReadingSize(copied), null);
  assert.equal(resolveReadingSize(readStoredReadingSize(copied), "panel"), "large");

  assert.match(code(read("stores/readingSize.ts")), /takeFreshReadingSize\(/);
  assert.match(code(read("app/host/multiWindow.ts")), /withFreshReadingSize\(linked\.toString\(\)\)/);
});

function windowStorage(initial: Record<string, string> = {}) {
  return { ...memoryStorage(initial), removeItem(key: string) { this.data.delete(key); } };
}

test("a new pop-out starts on its default whatever the opener chose; a reused panel keeps its own choice (#163)", () => {
  // A full window (empty name) chose Standard; the browser copied it, with its empty owner, into the child.
  const copiedFromFull = windowStorage();
  writeStoredReadingSize("standard", copiedFromFull, "");
  assert.equal(settleFreshReadingSize(copiedFromFull, "eurogas-market-main"), null);
  assert.equal(readStoredReadingSize(copiedFromFull), null);
  assert.equal(copiedFromFull.data.has(READING_SIZE_OWNER_KEY), false);

  // An unnamed copy (a choice stored before owners were recorded) is not owned either.
  const legacy = windowStorage({ [READING_SIZE_SESSION_KEY]: "standard" });
  assert.equal(settleFreshReadingSize(legacy, "eurogas-market-main"), null);
  assert.equal(readStoredReadingSize(legacy), null);

  // The panel itself chose Standard, then the same name was opened again: it keeps its choice.
  const reused = windowStorage();
  writeStoredReadingSize("standard", reused, "eurogas-market-main");
  assert.equal(settleFreshReadingSize(reused, "eurogas-market-main"), "standard");
  assert.equal(readStoredReadingSize(reused), "standard");

  // A panel with an owned choice opens another panel: the copy carries the opener's name, not the child's.
  const copiedFromPanel = windowStorage();
  writeStoredReadingSize("standard", copiedFromPanel, "eurogas-market-main");
  assert.equal(settleFreshReadingSize(copiedFromPanel, "eurogas-power-main"), null);
  assert.equal(readStoredReadingSize(copiedFromPanel), null);

  // A full window with an empty name never matches an empty owner.
  const emptyBoth = windowStorage();
  writeStoredReadingSize("large", emptyBoth, "");
  assert.equal(settleFreshReadingSize(emptyBoth, ""), null);

  assert.match(code(read("stores/readingSize.ts")), /settleFreshReadingSize\(/);
});
