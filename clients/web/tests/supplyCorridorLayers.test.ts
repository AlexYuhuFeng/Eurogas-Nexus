/** MapLibre drops an invalid layer silently, so the corridor layers are checked against the style specification. */
import assert from "node:assert/strict";
import test from "node:test";
import { validateStyleMin } from "@maplibre/maplibre-gl-style-spec";
import { supplyCorridorLayerSpecs } from "../src/components/mapScene/supplyCorridorLayerSpecs.ts";

const specs = supplyCorridorLayerSpecs({
  arrowImage: "corridor-arrow-light",
  labelFont: ["Noto Sans Regular"],
  colour: ["case", ["get", "in_service"], "#0f766e", "#a1a1aa"],
  strong: "#18181b",
  halo: "#ffffff",
});

test("every corridor layer is valid against the style specification", () => {
  const style = {
    version: 8,
    glyphs: "https://example.test/{fontstack}/{range}.pbf",
    sprite: undefined,
    sources: { "supply-corridors": { type: "geojson", data: { type: "FeatureCollection", features: [] } } },
    layers: specs,
  };
  const errors = validateStyleMin(style as never);
  assert.deepEqual(errors.map((error) => error.message), []);
});

test("names, arrows and chevrons are drawn, and the hit strip is the last layer", () => {
  const ids = specs.map((spec) => spec.id);
  for (const id of ["supply-corridors", "supply-corridors-schematic", "supply-corridor-arrows", "supply-corridor-chevrons", "supply-corridor-labels"]) assert.ok(ids.includes(id), id);
  assert.equal(ids[ids.length - 1], "supply-corridor-hit");
  const labels = specs.find((spec) => spec.id === "supply-corridor-labels") as { layout: Record<string, unknown> };
  assert.deepEqual(labels.layout["text-field"], ["get", "label"]);
  assert.ok(Array.isArray(labels.layout["text-font"]));
});
