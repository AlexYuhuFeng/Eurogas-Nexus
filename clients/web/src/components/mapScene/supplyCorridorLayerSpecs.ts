import type { ExpressionSpecification, LayerSpecification } from "maplibre-gl";
import { CORRIDOR_LINE_LABEL } from "../../app/mapCorridors.ts";

export interface SupplyCorridorLayerColours {
  /** The MapLibre image id of the direction arrowhead. */
  arrowImage: string;
  /** The map's label font (its glyph server's name). */
  labelFont: string[];
  /** Line colour expression: the flow colour in service, grey out of it. */
  colour: unknown;
  strong: string;
  halo: string;
}

/**
 * The supply corridor layers in drawing order, as style specifications (kept apart from the
 * hook so a test can validate them against the style specification: MapLibre drops an invalid
 * layer without throwing).
 */
export function supplyCorridorLayerSpecs({ arrowImage, labelFont, colour, strong, halo }: SupplyCorridorLayerColours): LayerSpecification[] {
  const lines = [["supply-corridors", false], ["supply-corridors-schematic", true]] as const;
  return [
    ...lines.map(([id, schematic]) => ({
      id,
      type: "line" as const,
      source: "supply-corridors",
      filter: ["all", ["==", ["get", "schematic"], schematic], ["==", ["get", "part"], "line"]] as ExpressionSpecification,
      layout: { "line-cap": "butt" as const, "line-join": "round" as const },
      paint: {
        "line-color": colour as never,
        "line-width": ["get", "width"] as ExpressionSpecification,
        "line-opacity": ["case", ["get", "in_service"], 0.85, 0.6] as ExpressionSpecification,
        ...(schematic ? { "line-dasharray": [2.5, 2] } : {}),
      },
    })),
    // Direction: a filled arrowhead at the landing, and chevrons repeated along long lines.
    {
      id: "supply-corridor-arrows",
      type: "symbol",
      source: "supply-corridors",
      filter: ["==", ["get", "part"], "landing"],
      layout: {
        "icon-image": arrowImage,
        "icon-rotate": ["get", "turn"],
        "icon-rotation-alignment": "map",
        "icon-allow-overlap": true,
        "icon-ignore-placement": true,
        "icon-size": 1,
      },
      paint: { "icon-opacity": 1 },
    },
    {
      id: "supply-corridor-chevrons",
      type: "symbol",
      source: "supply-corridors",
      filter: ["all", ["==", ["get", "part"], "line"], ["==", ["get", "in_service"], true]],
      layout: {
        "symbol-placement": "line",
        "symbol-spacing": 240,
        "icon-image": arrowImage,
        "icon-rotation-alignment": "map",
        "icon-allow-overlap": true,
        "icon-ignore-placement": true,
        "icon-size": 0.85,
      },
      paint: { "icon-opacity": 1 },
    },
    // The name and flow written along the line at a few points on it (point symbols turned to
    // the line's angle: the same mechanism as the map's own labels, so it draws wherever they do).
    {
      id: "supply-corridor-labels",
      type: "symbol",
      source: "supply-corridors",
      minzoom: CORRIDOR_LINE_LABEL.minZoom,
      filter: ["==", ["get", "part"], "label"],
      layout: {
        "text-field": ["get", "label"],
        "text-font": labelFont,
        "text-size": CORRIDOR_LINE_LABEL.size,
        "text-rotate": ["get", "turn"],
        "text-rotation-alignment": "map",
        "text-pitch-alignment": "map",
        "text-padding": 6,
        "text-allow-overlap": false,
        "symbol-sort-key": ["get", "rank"],
      },
      paint: { "text-color": strong, "text-halo-color": halo, "text-halo-width": CORRIDOR_LINE_LABEL.haloWidth },
    },
    // The wide transparent strip hover and click land on.
    {
      id: "supply-corridor-hit",
      type: "line",
      source: "supply-corridors",
      filter: ["==", ["get", "part"], "line"],
      paint: { "line-color": "rgba(0,0,0,0)", "line-width": 16 },
    },
  ] as LayerSpecification[];
}
