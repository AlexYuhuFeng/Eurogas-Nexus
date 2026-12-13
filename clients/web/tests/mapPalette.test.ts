/**
 * The live map paints with the design tokens (app/mapPalette.ts repeats their values because
 * MapLibre cannot read a CSS variable). Each repeated value must equal the token in
 * src/styles/tokens.css in both themes, and the map must draw no colour of its own, so the
 * canvas, the layer chips and legend swatches (CSS, same tokens) and the fallback drawing agree.
 */
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import {
  MAP_SCHEME_TOKENS,
  MAP_TOKENS,
  iconFamilyColours,
  intensityColours,
  labelColours,
  networkColours,
  outlineColours,
  sceneColours,
  situationColours,
} from "../src/app/mapPalette.ts";
import { PNL_COLOR_CONVENTIONS } from "../src/app/model/pnlColor.ts";
import { contrast, cvdDistance } from "./support/colourVision.ts";

const css = readFileSync(new URL("../src/styles/tokens.css", import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

function block(selector: string): Record<string, string> {
  const start = css.indexOf(`${selector} {`);
  assert.ok(start >= 0, `${selector} block in tokens.css`);
  const body = css.slice(css.indexOf("{", start) + 1, css.indexOf("\n}", start));
  return Object.fromEntries([...body.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
}

const light = block(":root");
const dark = { ...light, ...block(":root.dark") };
const blueOrange = {
  light: { ...light, ...block(':root[data-pnl="blue_orange"]') },
  dark: { ...dark, ...block(':root[data-pnl="blue_orange"]'), ...block(':root.dark[data-pnl="blue_orange"]') },
};

function resolve(theme: Record<string, string>, name: string, depth = 0): string {
  const value = theme[name];
  assert.ok(value !== undefined, `token ${name} is defined in tokens.css`);
  const ref = value.match(/^var\((--[\w-]+)\)$/);
  return ref && depth < 8 ? resolve(theme, ref[1], depth + 1) : value.toLowerCase();
}

test("every map colour is the token tokens.css defines, in both themes", () => {
  for (const [name, [lightValue, darkValue]] of Object.entries(MAP_TOKENS)) {
    assert.equal(lightValue, resolve(light, name), `${name} (light)`);
    assert.equal(darkValue, resolve(dark, name), `${name} (dark)`);
  }
});

test("the colour-vision friendly scheme's map colours are the tokens tokens.css gives it, in both themes", () => {
  const scheme = MAP_SCHEME_TOKENS.blue_orange ?? {};
  assert.ok(Object.keys(scheme).length > 0, "the scheme moves some map colours");
  for (const [name, [lightValue, darkValue]] of Object.entries(scheme)) {
    assert.equal(lightValue, resolve(blueOrange.light, name), `${name} (light, blue_orange)`);
    assert.equal(darkValue, resolve(blueOrange.dark, name), `${name} (dark, blue_orange)`);
  }
  // Every other map token keeps its value under the scheme, so the table needs no more rows.
  for (const name of Object.keys(MAP_TOKENS)) {
    if (name in scheme) continue;
    assert.equal(resolve(blueOrange.light, name), resolve(light, name), `${name} (light) is not moved by blue_orange`);
    assert.equal(resolve(blueOrange.dark, name), resolve(dark, name), `${name} (dark) is not moved by blue_orange`);
  }
});

test("every role the map paints resolves to one of those tokens", () => {
  const known = new Set([...Object.values(MAP_TOKENS), ...Object.values(MAP_SCHEME_TOKENS).flatMap((scheme) => Object.values(scheme ?? {}))].flat());
  for (const theme of ["light", "dark"] as const) {
    const all = [
      networkColours(theme),
      ...PNL_COLOR_CONVENTIONS.map((convention) => situationColours(theme, convention)),
      iconFamilyColours(theme),
      sceneColours(theme),
      outlineColours(theme),
      labelColours(theme),
    ].flatMap((roles) => Object.values(roles));
    const intensity = PNL_COLOR_CONVENTIONS.map((convention) => intensityColours(theme, convention));
    for (const colour of [...all, ...intensity.flatMap((item) => [item.into, item.out, item.outage, ...item.ramp])]) {
      assert.ok(known.has(colour), `${theme}: ${colour} is a token value`);
    }
  }
});

test("the canvas and its legend use the same tokens for each layer", () => {
  const read = (file: string) => readFileSync(new URL(`../src/${file}`, import.meta.url), "utf8");
  const calm = read("components/map-calm.css");
  const swatch = (layer: string) => calm.match(new RegExp(`\\.map-layer-swatch\\.layer-${layer} \\{[^}]*background: var\\((--[\\w-]+)\\)`))?.[1];
  assert.equal(swatch("network"), "--ds-map-node");
  assert.equal(swatch("lng"), "--ds-map-lng");
  assert.equal(swatch("ips"), "--ds-map-interconnector");
  assert.equal(swatch("hubs"), "--ds-map-hub");
  assert.equal(swatch("flows"), "--ds-series-2");
  assert.equal(swatch("outages"), "--ds-map-outage-active");
  assert.equal(swatch("outages_all"), "--ds-map-outage-active");
  // The key's point swatches: the last rule that sets each one, in any stylesheet.
  const sheets = [read("styles/app/network-cockpit.css"), read("styles/design-system.css")].join("\n");
  const last = (selector: string) => {
    const rules = [...sheets.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter(([, head]) =>
      head.replace(/\/\*[\s\S]*?\*\//g, "").split(",").some((item) => item.trim() === selector),
    );
    const values = rules.flatMap(([, , body]) => [...body.matchAll(/background:\s*var\((--[\w-]+)\)/g)].map((m) => m[1]));
    return values.at(-1);
  };
  assert.equal(last(".node-swatch.network"), "--ds-map-node");
  assert.equal(last(".node-swatch.lng"), "--ds-map-lng");
  assert.equal(last(".node-swatch.ips"), "--ds-map-interconnector");
  assert.equal(last(".node-swatch.hubs"), "--ds-map-hub");
  assert.equal(last(".situation-dot.outage-active"), "--ds-map-outage-active");
  assert.equal(last(".situation-dot.outage-scheduled"), "--ds-map-outage-scheduled");
  assert.equal(last(".map-layer-chip.layer-outages::before"), "--ds-map-outage-active");
  assert.equal(last(".map-layer-chip.layer-flows::before"), "--ds-series-2");
  for (const theme of ["light", "dark"] as const) {
    const colours = networkColours(theme);
    const t = theme === "light" ? light : dark;
    assert.equal(colours.node, resolve(t, "--ds-map-node"));
    assert.equal(colours.hub, resolve(t, "--ds-map-hub"));
    assert.equal(colours.lng, resolve(t, "--ds-map-lng"));
    assert.equal(colours.interconnection, resolve(t, "--ds-map-interconnector"));
    assert.equal(colours.route, resolve(t, "--ds-map-route"));
    assert.equal(situationColours(theme).flow, resolve(t, "--ds-series-2"));
    for (const convention of PNL_COLOR_CONVENTIONS) {
      const values = convention === "blue_orange" ? blueOrange[theme] : t;
      const colours = situationColours(theme, convention);
      assert.equal(colours.outageActive, resolve(values, "--ds-map-outage-active"), `${theme} ${convention} active outage`);
      assert.equal(colours.outageScheduled, resolve(values, "--ds-map-outage-scheduled"), `${theme} ${convention} scheduled outage`);
      assert.equal(colours.opportunity, resolve(values, "--ds-map-opportunity"), `${theme} ${convention} opportunity`);
      assert.equal(intensityColours(theme, convention).outage, colours.outageActive, `${theme} ${convention} intensity outage`);
    }
  }
});

/**
 * Under the colour-vision friendly scheme, marks that share the map stay apart for every simulated
 * reader (the series floor of tokenContrast.test.ts: below about 10, small marks are hard to tell
 * apart). With the default map colours a red-green reader got 5.8 between an active and a
 * scheduled outage and 6.8 between an opportunity and an active outage (light theme); the scheme
 * cannot simply reuse its blue profit for an opportunity, which would sit at 4.8 from our own blue.
 */
const MAP_PAIR_FLOOR = 10;

for (const theme of ["light", "dark"] as const) {
  test(`the map's good and bad news stay apart under colour-vision deficiency (blue_orange, ${theme})`, () => {
    const s = situationColours(theme, "blue_orange");
    const n = networkColours(theme);
    const i = intensityColours(theme, "blue_orange");
    const pairs: Array<[string, string, string]> = [
      ["active / scheduled outage", s.outageActive, s.outageScheduled],
      ["active outage / own position", s.outageActive, s.own],
      ["scheduled outage / own position", s.outageScheduled, s.own],
      ["active outage / market point", s.outageActive, s.market],
      ["scheduled outage / facility", s.outageScheduled, s.facility],
      ["opportunity / active outage", s.opportunity, s.outageActive],
      ["opportunity / scheduled outage", s.opportunity, s.outageScheduled],
      ["opportunity / own book line", s.opportunity, s.own],
      ["opportunity / flow", s.opportunity, s.flow],
      ["opportunity / route that matters", s.opportunity, n.route],
      ["opportunity / pipeline", s.opportunity, n.edge],
      ["intensity: outage / exit", i.outage, i.out],
      ["intensity: outage / entry", i.outage, i.into],
    ];
    const failures = pairs
      .map(([name, a, b]) => ({ name, ...cvdDistance(a, b) }))
      .filter((pair) => pair.min < MAP_PAIR_FLOOR)
      .map((pair) => `${pair.name}: ${pair.min.toFixed(1)} (${pair.vision})`);
    assert.deepEqual(failures, []);
  });
}

test("outage and opportunity labels stay legible on their halo in every convention", () => {
  for (const theme of ["light", "dark"] as const) {
    for (const convention of PNL_COLOR_CONVENTIONS) {
      const s = situationColours(theme, convention);
      for (const [role, colour] of [["active outage", s.outageActive], ["opportunity", s.opportunity]] as const) {
        assert.ok(contrast(colour, s.halo) >= 4.5, `${theme} ${convention} ${role} label on its halo: ${contrast(colour, s.halo).toFixed(2)}`);
      }
    }
  }
});

test("no map module writes a colour literal outside the palette", () => {
  const src = fileURLToPath(new URL("../src/", import.meta.url));
  const files = [
    ...["app/mapSituation.ts", "app/mapIcons.ts", "app/mapScene.ts", "app/mapTileProviders.ts", "components/GasNetworkMap.tsx"],
    ...readdirSync(path.join(src, "components/mapScene"))
      .filter((name) => name.endsWith(".ts"))
      .map((name) => `components/mapScene/${name}`),
  ];
  for (const file of files) {
    const full = path.join(src, file);
    if (!statSync(full).isFile()) continue;
    const code = readFileSync(full, "utf8").replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, "");
    // rgba(0,0,0,0) is a transparent hit area, not a colour anyone sees.
    const literals = [...code.matchAll(/#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b|rgba?\([^)]*\)/g)]
      .map((m) => m[0])
      .filter((value) => value.replace(/\s/g, "") !== "rgba(0,0,0,0)");
    assert.deepEqual(literals, [], `${file} paints a colour that is not a token`);
  }
});
