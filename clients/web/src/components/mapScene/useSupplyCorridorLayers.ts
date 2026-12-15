import { useEffect, useRef, type RefObject } from "react";
import type { Map as MapLibreMap } from "maplibre-gl";
import { CORRIDOR_LINE_LABEL, type CorridorLine } from "@/app/mapCorridors";
import { arrowRotation, labelStops } from "@/app/mapCorridors";
import { corridorArrowId, drawCorridorArrow } from "@/app/mapIcons";
import { SITUATION_COLOURS } from "@/app/mapSituation";
import { attachOpportunityHover, type OpportunityHoverHtml } from "./opportunityHover";
import { upsertSource } from "./mapGeoJsonSource";
import { labelColours } from "@/app/mapPalette";

interface SupplyCorridorLayersOptions {
  mapRef: RefObject<MapLibreMap | null>;
  mapReady: boolean;
  activeLayers: string[];
  effectiveTheme: "light" | "dark";
  corridorDrawn: CorridorLine[];
  toMapCoordinates: (lon: number, lat: number) => [number, number];
  onSelectCorridor?: (id: string) => void;
  /** The map's own label font (its glyph server's name). */
  labelFont: string[];
  /** The hover card's markup for a corridor id; null when there is none. */
  corridorHoverRef: RefObject<OpportunityHoverHtml | undefined>;
}

/**
 * Installs and updates European import supply corridor lines, schematic dashed lines,
 * directional landing arrowheads, and interactive click hit-areas.
 */
export function useSupplyCorridorLayers({
  mapRef,
  mapReady,
  activeLayers,
  effectiveTheme,
  corridorDrawn,
  toMapCoordinates,
  onSelectCorridor,
  labelFont,
  corridorHoverRef,
}: SupplyCorridorLayersOptions) {
  const corridorSelectRef = useRef(onSelectCorridor);
  corridorSelectRef.current = onSelectCorridor;

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const features = corridorDrawn.flatMap((line) => {
      const props = { id: line.id, in_service: line.inService, schematic: line.schematic, width: line.width, label: line.label };
      const projected = line.coordinates.map(([lon, lat]) => toMapCoordinates(lon, lat));
      const turn = line.inService ? arrowRotation(projected) : null;
      return [
        {
          type: "Feature" as const,
          properties: { ...props, part: "line" },
          geometry: { type: "LineString" as const, coordinates: projected },
        },
        // The name and flow written along the line, at a few places on it.
        ...(line.label
          ? labelStops(projected).map((stop) => ({
              type: "Feature" as const,
              properties: { ...props, part: "label", turn: stop.turn, rank: stop.rank },
              geometry: { type: "Point" as const, coordinates: stop.at },
            }))
          : []),
        // The filled arrowhead where the gas arrives (the line's end).
        ...(turn !== null
          ? [{
              type: "Feature" as const,
              properties: { ...props, part: "landing", turn },
              geometry: { type: "Point" as const, coordinates: projected[projected.length - 1] },
            }]
          : []),
      ];
    });
    const flowColour = SITUATION_COLOURS[effectiveTheme].flow;
    const { context: grey, strong } = labelColours(effectiveTheme);
    const halo = SITUATION_COLOURS[effectiveTheme].halo;
    const colour = ["case", ["get", "in_service"], flowColour, grey];
    for (const theme of ["light", "dark"] as const) {
      const id = corridorArrowId(theme);
      if (map.hasImage(id)) continue;
      const image = drawCorridorArrow(SITUATION_COLOURS[theme].flow, SITUATION_COLOURS[theme].halo);
      if (image) map.addImage(id, image, { pixelRatio: 2 });
    }
    const before = map.getLayer("node-clusters") ? "node-clusters" : undefined;
    if (upsertSource(map, "supply-corridors", { type: "FeatureCollection", features })) {
      for (const [id, schematic] of [["supply-corridors", false], ["supply-corridors-schematic", true]] as const) {
        map.addLayer(
          {
            id,
            type: "line",
            source: "supply-corridors",
            filter: ["all", ["==", ["get", "schematic"], schematic], ["==", ["get", "part"], "line"]],
            layout: { "line-cap": "butt", "line-join": "round" },
            paint: {
              "line-color": colour as never,
              "line-width": ["get", "width"],
              "line-opacity": ["case", ["get", "in_service"], 0.85, 0.6],
              ...(schematic ? { "line-dasharray": [2.5, 2] } : {}),
            },
          },
          before,
        );
      }
      // Direction: a filled arrowhead at the landing, and chevrons repeated along long lines.
      const arrow = corridorArrowId(effectiveTheme);
      map.addLayer(
        {
          id: "supply-corridor-arrows",
          type: "symbol",
          source: "supply-corridors",
          filter: ["==", ["get", "part"], "landing"],
          layout: {
            "icon-image": arrow,
            "icon-rotate": ["get", "turn"],
            "icon-rotation-alignment": "map",
            "icon-allow-overlap": true,
            "icon-ignore-placement": true,
            "icon-size": 0.9,
          },
        },
        before,
      );
      map.addLayer(
        {
          id: "supply-corridor-chevrons",
          type: "symbol",
          source: "supply-corridors",
          filter: ["all", ["==", ["get", "part"], "line"], ["==", ["get", "in_service"], true]],
          layout: {
            "symbol-placement": "line",
            "symbol-spacing": 240,
            "icon-image": arrow,
            "icon-rotation-alignment": "map",
            "icon-allow-overlap": true,
            "icon-ignore-placement": true,
            "icon-size": 0.7,
          },
        },
        before,
      );
      // The name and flow written along the line at a few points on it (point symbols turned to
      // the line's angle: the same mechanism as the map's own labels, so it draws wherever they do).
      map.addLayer(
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
        before,
      );
      map.addLayer({
        id: "supply-corridor-hit",
        type: "line",
        source: "supply-corridors",
        filter: ["==", ["get", "part"], "line"],
        paint: { "line-color": "rgba(0,0,0,0)", "line-width": 12 },
      });
      map.on("click", "supply-corridor-hit", (event) => {
        const id = event.features?.[0]?.properties?.id;
        if (id) corridorSelectRef.current?.(String(id));
      });
      // Hover: the corridor's card and a hand cursor; click selects it (the side panel's card).
      attachOpportunityHover(map, "supply-corridor-hit", corridorHoverRef, "id");
    }
    const visible = activeLayers.includes("corridors") ? "visible" : "none";
    for (const id of ["supply-corridors", "supply-corridors-schematic", "supply-corridor-arrows", "supply-corridor-chevrons", "supply-corridor-labels", "supply-corridor-hit"]) {
      if (!map.getLayer(id)) continue;
      map.setLayoutProperty(id, "visibility", visible);
      if (id === "supply-corridor-arrows" || id === "supply-corridor-chevrons") {
        map.setLayoutProperty(id, "icon-image", corridorArrowId(effectiveTheme));
      } else if (id === "supply-corridor-labels") {
        map.setPaintProperty(id, "text-color", strong);
        map.setPaintProperty(id, "text-halo-color", halo);
      } else if (id !== "supply-corridor-hit") map.setPaintProperty(id, "line-color", colour as never);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeLayers, corridorDrawn, effectiveTheme, mapReady]);
}
