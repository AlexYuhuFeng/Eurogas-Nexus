/**
 * The window link is a number in a neutral mark (design: WindowLink): "Link" and a numeral on
 * surface-3 with a strong border, never a colour; Unlinked is one word in a dashed chip; the menu
 * is one Segmented row. The channels themselves (ids, storage, wire format) are unchanged.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { CONTEXT_CHANNELS, UNLINKED_CHANNEL, parseWindowChannel } from "../src/app/host/multiWindow.ts";

const SRC = new URL("../src/", import.meta.url);
const read = (path: string) => readFileSync(new URL(path, SRC), "utf8");
const code = (source: string) => source.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");

test("the channels are exactly 1 to 4 and none, with no colour in the model", () => {
  assert.deepEqual(CONTEXT_CHANNELS.map((channel) => channel.id), ["1", "2", "3", "4"]);
  assert.equal(UNLINKED_CHANNEL, "none");
  for (const channel of CONTEXT_CHANNELS) assert.deepEqual(Object.keys(channel).sort(), ["id", "label"]);
  assert.equal(parseWindowChannel("none"), "none");
  assert.doesNotMatch(read("app/host/multiWindow.ts"), /colorToken|--ds-series/);
});

test("the numeral mark uses the neutral tokens and the 16 px icon box, with no colour token", () => {
  const css = read("components/PwaWorkstation.css");
  const start = css.indexOf(".window-channel-mark {");
  assert.ok(start >= 0);
  const mark = css.slice(start, css.indexOf("}", start));
  for (const token of ["--ds-surface-3", "--ds-border-strong", "--ds-text-1", "--ds-radius-sm", "--ds-icon"]) {
    assert.ok(mark.includes(`var(${token})`), `the mark uses ${token}`);
  }
  assert.equal(css.includes("--ds-series"), false, "no data colour is borrowed for a link");
  assert.equal(/window-channel-swatch/.test(css), false);
  assert.equal(/status-|--ds-accent|--ds-positive|--ds-negative/.test(mark), false);
  assert.match(css, /\.window-link-state\[data-window-link="none"\] \{[^}]*border-style: dashed/);
});

test("the chip says Link and the numeral, or the one word Unlinked with no mark, and keeps its hooks", () => {
  const chip = code(read("components/WindowLinkControls.tsx"));
  assert.match(chip, /data-window-link=\{channel\}/);
  assert.match(chip, /aria-label=\{t\("topbar\.window_link_aria", \{ state: current \}\)\}/);
  assert.match(chip, /channel === UNLINKED_CHANNEL \? \(\s*t\("topbar\.window_unlinked"\)/);
  assert.match(chip, /t\("topbar\.window_link_word"\)\}\s*<span className="window-channel-mark" aria-hidden="true">\{channel\}<\/span>/);
  assert.equal(/swatch|series/.test(chip), false);
  // One Segmented row in the existing Popover; choosing says so once, in a toast.
  assert.match(chip, /<Popover/);
  assert.match(chip, /<Segmented/);
  assert.match(chip, /sayNotice\(t, linkWindowToChannel\(choice\)\);\s*close\(\);/);
  assert.equal(/<ul|className="window-channel-option"/.test(chip), false, "no list of Link 1 to Link 4");
});

test("the words exist in both languages", () => {
  const en = JSON.parse(read("i18n/en.json")) as Record<string, string>;
  const zh = JSON.parse(read("i18n/zh.json")) as Record<string, string>;
  assert.equal(en["topbar.window_link_word"], "Link");
  assert.equal(en["topbar.window_unlinked"], "Unlinked");
  assert.match(zh["topbar.window_link_word"], /[一-鿿]/);
  assert.equal(en["topbar.window_channel"], "Link {{channel}}", "the accessible name of a channel keeps its number");
});
