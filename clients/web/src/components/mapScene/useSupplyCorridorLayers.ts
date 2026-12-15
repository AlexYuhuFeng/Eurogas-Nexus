import { useEffect, useRef, type RefObject } from "react";
import type { Map as MapLibreMap } from "maplibre-gl";
import { CORRIDOR_LINE_LABEL, type CorridorLine } from "@/app/mapCorridors";
import { chevronAt } from "@/app/mapScene";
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
      const chevron = line.inService ? chevronAt(line.coordinates, 30) : null;
      return [
        {
          type: "Feature" as const,
          properties: { ...props, part: "line" },
          geometry: { type: "LineString" as const, coordinates: line.coordinates.map(([lon, lat]) => toMapCoordinates(lon, lat)) },
        },
        ...(chevron
          ? [{
              type: "Feature" as const,
              properties: { ...props, part: "arrow" },
              geometry: { type: "LineString" as const, coordinates: chevron.map(([lon, lat]) => toMapCoordinates(lon, lat)) },
            }]
          : []),
      ];
    });
    const flowColour = SITUATION_COLOURS[effectiveTheme].flow;
    const { context: grey, strong } = labelColours(effectiveTheme);
    const halo = SITUATION_COLOURS[effectiveTheme].halo;
    const colour = ["case", ["get", "in_service"], flowColour, grey];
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
      map.addLayer(
        {
          id: "supply-corridor-arrows",
          type: "line",
          source: "supply-corridors",
          filter: ["==", ["get", "part"], "arrow"],
          layout: { "line-cap": "round", "line-join": "round" },
          paint: { "line-color": colour as never, "line-width": 2, "line-opacity": 0.9 },
        },
        before,
      );
      // The name and flow along the line, repeated, upright, hidden at Europe-wide zoom.
      map.addLayer(
        {
          id: "supply-corridor-labels",
          type: "symbol",
          source: "supply-corridors",
          minzoom: CORRIDOR_LINE_LABEL.minZoom,
          filter: ["all", ["==", ["get", "part"], "line"], ["!=", ["get", "label"], ""]],
          layout: {
            "symbol-placement": "line",
            "symbol-spacing": CORRIDOR_LINE_LABEL.spacing,
            "text-field": ["get", "label"],
            "text-font": labelFont,
            "text-size": CORRIDOR_LINE_LABEL.size,
            "text-keep-upright": true,
            "text-pitch-alignment": "viewport",
            "text-padding": 4,
            "text-allow-overlap": false,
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
    for (const id of ["supply-corridors", "supply-corridors-schematic", "supply-corridor-arrows", "supply-corridor-labels", "supply-corridor-hit"]) {
      if (!map.getLayer(id)) continue;
      map.setLayoutProperty(id, "visibility", visible);
      if (id === "supply-corridor-labels") {
        map.setPaintProperty(id, "text-color", strong);
        map.setPaintProperty(id, "text-halo-color", halo);
      } else if (id !== "supply-corridor-hit") map.setPaintProperty(id, "line-color", colour as never);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeLayers, corridorDrawn, effectiveTheme, mapReady]);
}
