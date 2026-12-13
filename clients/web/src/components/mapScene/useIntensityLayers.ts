import { useEffect, useMemo, useRef, type RefObject } from "react";
import type { PnlColorConvention } from "@/app/model/pnlColor";
import type { Map as MapLibreMap } from "maplibre-gl";
import type { EdgeDTO, MapSituationDTO, NodeDTO } from "@/api/client";
import { SITUATION_COLOURS } from "@/app/mapSituation";
import { chevronAt } from "@/app/mapScene";
import {
  BORDER_FLOWS_BELOW_ZOOM,
  borderFlows,
  intensityColour,
  intensityPoints,
  intensityRadius,
  type BorderFlow,
  type IntensityDatum,
  type IntensityMetric,
} from "@/app/mapIntensity";
import { upsertSource } from "./mapGeoJsonSource";
import { intensityColours } from "@/app/mapPalette";

export interface IntensityLayerData {
  points: IntensityDatum[];
  borders: BorderFlow[];
}

interface IntensityLayersOptions {
  mapRef: RefObject<MapLibreMap | null>;
  mapReady: boolean;
  compact: boolean;
  intensity: IntensityMetric | null;
  flowDay: string | null;
  effectiveTheme: "light" | "dark";
  /** The P&L colour convention: outages and opportunities follow it. */
  pnlConvention: PnlColorConvention;
  nodes: NodeDTO[];
  edges: EdgeDTO[];
  situation: MapSituationDTO | null;
  toMapCoordinates: (lon: number, lat: number) => [number, number];
  onSelectIntensity?: (pick: { metric: IntensityMetric; datum: IntensityDatum }) => void;
}

/**
 * Intensity on the flat map (`app/mapIntensity.ts`): one metric from the Layers menu. Flow is the
 * flow lines (width, arrowhead) from regional zoom and one net figure per border below it;
 * utilisation, outage impact and storage are circles (area, colour). No figure, no mark.
 */
export function useIntensityLayers({
  mapRef,
  mapReady,
  compact,
  intensity,
  flowDay,
  effectiveTheme,
  pnlConvention,
  nodes,
  edges,
  situation,
  toMapCoordinates,
  onSelectIntensity,
}: IntensityLayersOptions): {
  intensityData: IntensityLayerData | null;
  intensityMax: number;
  intensityPalette: { into: string; out: string; outage: string; ramp: string[] };
} {
  const intensityData = useMemo<IntensityLayerData | null>(() => {
    if (!intensity || compact) return null;
    return {
      points: intensity === "flow" ? [] : intensityPoints(intensity, { situation, nodes, edges, flowDay }),
      borders: intensity === "flow" ? borderFlows({ situation, edges, flowDay }) : [],
    };
  }, [compact, edges, flowDay, intensity, nodes, situation]);

  const intensityPalette = useMemo(() => intensityColours(effectiveTheme, pnlConvention), [effectiveTheme, pnlConvention]);

  const intensityMax = useMemo(() => {
    if (!intensityData) return 0;
    return Math.max(
      0,
      ...intensityData.points.map((item) => item.value),
      ...intensityData.borders.map((item) => item.value),
    );
  }, [intensityData]);

  const intensityDataRef = useRef(intensityData);
  intensityDataRef.current = intensityData;
  const intensityPickRef = useRef(onSelectIntensity);
  intensityPickRef.current = onSelectIntensity;
  const intensityMetricRef = useRef(intensity);
  intensityMetricRef.current = intensity;

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const byId = new globalThis.Map(nodes.map((node) => [node.id, node]));
    const metric = intensity;
    const points = intensityData?.points ?? [];
    const borders = intensityData?.borders ?? [];
    const pointData = {
      type: "FeatureCollection" as const,
      features: metric
        ? points.map((item) => ({
            type: "Feature" as const,
            properties: {
              id: item.id,
              radius: metric === "utilisation" ? 6 : intensityRadius(item.value, intensityMax),
              colour: intensityColour(metric, item, intensityPalette),
            },
            geometry: { type: "Point" as const, coordinates: toMapCoordinates(item.at[0], item.at[1]) },
          }))
        : [],
    };
    const borderLines: Array<{ id: string; coords: Array<[number, number]>; width: number }> = [];
    for (const border of borders) {
      const from = byId.get(border.fromId);
      const to = byId.get(border.toId);
      if (!from || !to) continue;
      const width = Math.round((1.2 + 4.8 * Math.sqrt(border.value / (intensityMax || 1))) * 10) / 10;
      borderLines.push({ id: border.id, coords: [[from.lon, from.lat], [to.lon, to.lat]], width });
    }
    const borderData = {
      type: "FeatureCollection" as const,
      features: borderLines.flatMap((line) => {
        const chevron = chevronAt(line.coords, 40);
        return [
          {
            type: "Feature" as const,
            properties: { id: line.id, width: line.width, part: "line" },
            geometry: {
              type: "LineString" as const,
              coordinates: line.coords.map(([lon, lat]) => toMapCoordinates(lon, lat)),
            },
          },
          ...(chevron
            ? [
                {
                  type: "Feature" as const,
                  properties: { id: line.id, width: line.width, part: "arrow" },
                  geometry: {
                    type: "LineString" as const,
                    coordinates: chevron.map(([lon, lat]) => toMapCoordinates(lon, lat)),
                  },
                },
              ]
            : []),
        ];
      }),
    };
    const flowColour = SITUATION_COLOURS[effectiveTheme].flow;
    const before = map.getLayer("map-labels") ? "map-labels" : undefined;
    if (upsertSource(map, "intensity-points", pointData)) {
      map.addLayer(
        {
          id: "intensity-points",
          type: "circle",
          source: "intensity-points",
          paint: {
            "circle-radius": ["get", "radius"],
            "circle-color": ["get", "colour"],
            "circle-opacity": 0.55,
            "circle-stroke-color": ["get", "colour"],
            "circle-stroke-width": 1.2,
          },
        },
        before,
      );
      map.on("click", "intensity-points", (event) => {
        const id = String(event.features?.[0]?.properties?.id ?? "");
        const datum = intensityDataRef.current?.points.find((item) => item.id === id);
        const current = intensityMetricRef.current;
        if (datum && current) intensityPickRef.current?.({ metric: current, datum });
      });
      map.on("mouseenter", "intensity-points", () => {
        map.getCanvas().style.cursor = "pointer";
      });
      map.on("mouseleave", "intensity-points", () => {
        map.getCanvas().style.cursor = "";
      });
    }
    if (upsertSource(map, "intensity-borders", borderData)) {
      map.addLayer(
        {
          id: "intensity-borders",
          type: "line",
          source: "intensity-borders",
          maxzoom: BORDER_FLOWS_BELOW_ZOOM,
          layout: { "line-cap": "round", "line-join": "round" },
          paint: {
            "line-color": flowColour,
            "line-width": ["case", ["==", ["get", "part"], "arrow"], 2, ["get", "width"]],
            "line-opacity": 0.85,
          },
        },
        before,
      );
    }
    map.setPaintProperty("intensity-borders", "line-color", flowColour);
    map.setLayoutProperty("intensity-points", "visibility", metric && metric !== "flow" ? "visible" : "none");
    map.setLayoutProperty("intensity-borders", "visibility", metric === "flow" ? "visible" : "none");
    // Flow, point by point, from regional zoom; below it the borders carry the picture.
    if (map.getLayer("scene-flow-lines")) {
      const from = metric === "flow" ? BORDER_FLOWS_BELOW_ZOOM : 0;
      map.setLayerZoomRange("scene-flow-lines", from, 24);
      map.setLayerZoomRange("scene-flow-chevrons", from, 24);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [effectiveTheme, intensity, intensityData, intensityMax, intensityPalette, mapReady, nodes]);

  return { intensityData, intensityMax, intensityPalette };
}
