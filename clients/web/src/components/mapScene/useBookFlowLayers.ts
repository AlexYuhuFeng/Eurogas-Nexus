import { useEffect, useRef, type RefObject } from "react";
import type { PnlColorConvention } from "@/app/model/pnlColor";
import { Marker, type Popup, type Map as MapLibreMap } from "maplibre-gl";
import { periodFraction, splitAtFraction } from "@/app/mapBookRelevance";
import type { BookFlowLine } from "@/app/mapLineGeometry";
import { SITUATION_COLOURS, situationPalette } from "@/app/mapSituation";
import { upsertSource } from "./mapGeoJsonSource";
import { attachOpportunityHover, type OpportunityHoverHtml } from "./opportunityHover";

export interface BookReachableLine {
  id: string;
  toHub: string;
  coordinates: Array<[number, number]>;
}

export interface BookOpportunityLine {
  id: string;
  opportunityId: string;
  coordinates: Array<[number, number]>;
  emphasis: "pop" | "outline" | "quiet";
  label: string;
  labelAt?: [number, number];
}

export interface BookMapCallout {
  id: string;
  at: [number, number];
  tone: "alert" | "own" | "opportunity";
  title: string;
  lines: string[];
  progress?: number | null;
}

interface BookFlowLayersOptions {
  mapRef: RefObject<MapLibreMap | null>;
  mapReady: boolean;
  view: "network" | "book";
  activeLayers: string[];
  effectiveTheme: "light" | "dark";
  /** The P&L colour convention: outages and opportunities follow it. */
  pnlConvention: PnlColorConvention;
  bookReachable: BookReachableLine[];
  bookOpportunities: BookOpportunityLine[];
  bookFlows: BookFlowLine[];
  callouts: BookMapCallout[];
  bookFlowOpacity: number;
  toMapCoordinates: (lon: number, lat: number) => [number, number];
  selectOpportunityRef: RefObject<((id: string) => void) | undefined>;
  /** The hover card for an opportunity line. */
  opportunityHoverRef: RefObject<OpportunityHoverHtml | undefined>;
  onSelectContractLine?: (id: string) => void;
}

/**
 * Installs and updates the Our-Book overlay layers: reachable neighbouring paths,
 * opportunity paths, allocated contract flow lines with directional arrowheads, and
 * docked progress callout markers.
 */
export function useBookFlowLayers({
  mapRef,
  mapReady,
  view,
  activeLayers,
  effectiveTheme,
  pnlConvention,
  bookReachable,
  bookOpportunities,
  bookFlows,
  callouts,
  bookFlowOpacity,
  toMapCoordinates,
  selectOpportunityRef,
  opportunityHoverRef,
  onSelectContractLine,
}: BookFlowLayersOptions) {
  // Reachable neighbouring market areas (book view, dashed medium emphasis).
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const accent = SITUATION_COLOURS[effectiveTheme].own;
    const data = {
      type: "FeatureCollection" as const,
      features: bookReachable.map((line) => ({
        type: "Feature" as const,
        properties: { id: line.id, to_hub: line.toHub },
        geometry: {
          type: "LineString" as const,
          coordinates: line.coordinates.map(([lon, lat]) => toMapCoordinates(lon, lat)),
        },
      })),
    };
    if (upsertSource(map, "book-reachable-lines", data)) {
      map.addLayer(
        {
          id: "book-reachable-lines",
          type: "line",
          source: "book-reachable-lines",
          layout: { "line-cap": "butt", "line-join": "round" },
          paint: { "line-color": accent, "line-width": 1.8, "line-opacity": 0.55, "line-dasharray": [1.4, 1.4] },
        },
        map.getLayer("node-clusters") ? "node-clusters" : undefined,
      );
    }
    map.setPaintProperty("book-reachable-lines", "line-color", accent);
    map.setLayoutProperty("book-reachable-lines", "visibility", view === "book" ? "visible" : "none");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bookReachable, effectiveTheme, mapReady, view]);

  // Actionable and watch-state opportunity paths (book view).
  const hoverPopupRef = useRef<Popup | null>(null);
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const colour = situationPalette(effectiveTheme, pnlConvention).opportunity;
    const data = {
      type: "FeatureCollection" as const,
      features: bookOpportunities.map((line) => ({
        type: "Feature" as const,
        properties: { id: line.id, opportunity_id: line.opportunityId, emphasis: line.emphasis },
        geometry: {
          type: "LineString" as const,
          coordinates: line.coordinates.map(([lon, lat]) => toMapCoordinates(lon, lat)),
        },
      })),
    };
    if (upsertSource(map, "book-opportunity-lines", data)) {
      map.addLayer(
        {
          id: "book-opportunity-lines",
          type: "line",
          source: "book-opportunity-lines",
          layout: { "line-cap": "round", "line-join": "round" },
          paint: {
            "line-color": colour,
            "line-width": ["case", ["==", ["get", "emphasis"], "pop"], 4, 1.4],
            "line-opacity": ["case", ["==", ["get", "emphasis"], "pop"], 0.95, 0.7],
          },
        },
        map.getLayer("node-clusters") ? "node-clusters" : undefined,
      );
      map.addLayer({
        id: "book-opportunity-hit",
        type: "line",
        source: "book-opportunity-lines",
        paint: { "line-color": "rgba(0,0,0,0)", "line-width": 14 },
      });
      map.on("click", "book-opportunity-hit", (event) => {
        const id = event.features?.[0]?.properties?.opportunity_id;
        if (id) selectOpportunityRef.current?.(String(id));
      });
      hoverPopupRef.current = attachOpportunityHover(map, "book-opportunity-hit", opportunityHoverRef);
    }
    map.setPaintProperty("book-opportunity-lines", "line-color", colour);
    const visible = view === "book" ? "visible" : "none";
    map.setLayoutProperty("book-opportunity-lines", "visibility", visible);
    map.setLayoutProperty("book-opportunity-hit", "visibility", visible);
    if (visible === "none") hoverPopupRef.current?.remove();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bookOpportunities, effectiveTheme, mapReady, pnlConvention, view]);

  // Allocated contract flow lines (delivered solid, remaining dashed) and directional arrowheads.
  const bookFlowMarkersRef = useRef<Marker[]>([]);
  const selectContractLineRef = useRef(onSelectContractLine);
  selectContractLineRef.current = onSelectContractLine;
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const accent = SITUATION_COLOURS[effectiveTheme].own;
    const parts = bookFlows.flatMap((flow) => {
      const fraction = view === "book" ? periodFraction(flow.period) : null;
      if (fraction === null || fraction >= 1) return [{ flow, part: "done", coordinates: flow.coordinates }];
      const { done, toGo } = splitAtFraction(flow.coordinates, fraction);
      return [
        ...(done.length > 1 ? [{ flow, part: "done", coordinates: done }] : []),
        ...(toGo.length > 1 ? [{ flow, part: "to_go", coordinates: toGo }] : []),
      ];
    });
    const data = {
      type: "FeatureCollection" as const,
      features: parts.map(({ flow, part, coordinates }) => ({
        type: "Feature" as const,
        properties: {
          id: flow.id,
          from_node_id: flow.fromId,
          to_node_id: flow.toId,
          width: flow.width,
          mwh_d: flow.mwhPerDay,
          geometry_basis: flow.geometryBasis,
          part,
        },
        geometry: {
          type: "LineString" as const,
          coordinates: coordinates.map(([lon, lat]) => toMapCoordinates(lon, lat)),
        },
      })),
    };
    if (upsertSource(map, "book-flow-lines", data)) {
      map.addLayer(
        {
          id: "book-flow-lines",
          type: "line",
          source: "book-flow-lines",
          filter: ["!=", ["get", "part"], "to_go"],
          layout: { "line-cap": "round", "line-join": "round" },
          paint: {
            "line-color": accent,
            "line-width": ["get", "width"],
            "line-opacity": bookFlowOpacity,
          },
        },
        map.getLayer("node-clusters") ? "node-clusters" : undefined,
      );
      map.addLayer(
        {
          id: "book-flow-ahead",
          type: "line",
          source: "book-flow-lines",
          filter: ["==", ["get", "part"], "to_go"],
          layout: { "line-cap": "butt", "line-join": "round" },
          paint: {
            "line-color": accent,
            "line-width": ["max", 1.5, ["*", 0.6, ["get", "width"]]],
            "line-opacity": 0.8,
            "line-dasharray": [1.6, 1.2],
          },
        },
        map.getLayer("node-clusters") ? "node-clusters" : undefined,
      );
      for (const layerId of ["book-flow-lines", "book-flow-ahead"]) {
        map.on("click", layerId, (event) => {
          const id = event.features?.[0]?.properties?.id;
          if (id) selectContractLineRef.current?.(String(id));
        });
      }
    }
    map.setPaintProperty("book-flow-lines", "line-color", accent);
    map.setPaintProperty("book-flow-ahead", "line-color", accent);
    map.setLayoutProperty("book-flow-lines", "visibility", activeLayers.includes("positions") ? "visible" : "none");
    map.setLayoutProperty("book-flow-ahead", "visibility", activeLayers.includes("positions") ? "visible" : "none");
    const clear = () => {
      bookFlowMarkersRef.current.forEach((marker) => marker.remove());
      bookFlowMarkersRef.current = [];
    };
    const place = () => {
      clear();
      if (!activeLayers.includes("positions")) return;
      for (const flow of bookFlows) {
        if (flow.coordinates.length < 2) continue;
        const end = toMapCoordinates(...flow.coordinates[flow.coordinates.length - 1]);
        const before = toMapCoordinates(...flow.coordinates[flow.coordinates.length - 2]);
        const tip = map.project(end);
        const tail = map.project(before);
        const length = Math.hypot(tip.x - tail.x, tip.y - tail.y) || 1;
        const ux = (tip.x - tail.x) / length;
        const uy = (tip.y - tail.y) / length;
        const arrowAt = map.unproject([tip.x - ux * 16, tip.y - uy * 16]);
        const arrow = document.createElement("div");
        arrow.className = "map-flow-arrow";
        arrow.setAttribute("aria-hidden", "true");
        arrow.style.transform = `rotate(${Math.atan2(uy, ux)}rad)`;
        bookFlowMarkersRef.current.push(
          new Marker({ element: arrow, anchor: "center", rotationAlignment: "viewport" }).setLngLat(arrowAt).addTo(map),
        );
      }
    };
    place();
    map.on("moveend", place);
    return () => {
      map.off("moveend", place);
      clear();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeLayers, bookFlows, effectiveTheme, mapReady, view]);

  // Callouts: what, until when, how much of ours, and a progress bar for a window or voyage.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady || !callouts.length) return;
    const markers = callouts.map((callout) => {
      const element = document.createElement("div");
      element.className = `map-callout is-${callout.tone}`;
      element.dataset.callout = callout.id;
      const title = document.createElement("strong");
      title.textContent = callout.title;
      element.appendChild(title);
      for (const line of callout.lines) {
        const row = document.createElement("span");
        row.textContent = line;
        element.appendChild(row);
      }
      if (typeof callout.progress === "number") {
        const bar = document.createElement("span");
        bar.className = "map-callout-progress";
        bar.setAttribute("role", "progressbar");
        bar.setAttribute("aria-valuemin", "0");
        bar.setAttribute("aria-valuemax", "100");
        bar.setAttribute("aria-valuenow", String(Math.round(callout.progress * 100)));
        const fill = document.createElement("span");
        fill.style.width = `${Math.round(callout.progress * 100)}%`;
        bar.appendChild(fill);
        element.appendChild(bar);
      }
      const marker = new Marker({ element, anchor: "bottom", offset: [0, -16] })
        .setLngLat(toMapCoordinates(callout.at[0], callout.at[1]))
        .addTo(map);
      marker.getElement().style.zIndex = "6";
      return marker;
    });
    return () => markers.forEach((marker) => marker.remove());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [callouts, mapReady]);
}
