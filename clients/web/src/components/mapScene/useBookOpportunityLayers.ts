import { useEffect, useRef, type RefObject } from "react";
import type { PnlColorConvention } from "@/app/model/pnlColor";
import { Marker, type GeoJSONSource, type Popup, type Map as MapLibreMap } from "maplibre-gl";
import { splitAtFraction, type DisruptionMark, type ProposalLine } from "@/app/mapBookRelevance";
import { drawInDuration, easeOut } from "@/app/mapMotion";
import { situationPalette } from "@/app/mapSituation";
import { upsertSource } from "./mapGeoJsonSource";
import { labelColours } from "@/app/mapPalette";
import { attachOpportunityHover, type OpportunityHoverHtml } from "./opportunityHover";

interface BookOpportunityLayersOptions {
  mapRef: RefObject<MapLibreMap | null>;
  mapReady: boolean;
  view: "network" | "book";
  bookDisruptions: DisruptionMark[];
  bookProposals: ProposalLine[];
  drawInKey: string | number | null;
  effectiveTheme: "light" | "dark";
  /** The P&L colour convention: outages and opportunities follow it. */
  pnlConvention: PnlColorConvention;
  toMapCoordinates: (lon: number, lat: number) => [number, number];
  onSelectDisruption?: (id: string) => void;
  selectOpportunityRef: RefObject<((id: string) => void) | undefined>;
  /** The hover card for a proposed path. */
  opportunityHoverRef: RefObject<OpportunityHoverHtml | undefined>;
  t: (key: string) => string;
}

/** Installs the disruption markers and alternative route layers on the existing map. */
export function useBookOpportunityLayers({
  mapRef,
  mapReady,
  view,
  bookDisruptions,
  bookProposals,
  drawInKey,
  effectiveTheme,
  pnlConvention,
  toMapCoordinates,
  onSelectDisruption,
  selectOpportunityRef,
  opportunityHoverRef,
  t,
}: BookOpportunityLayersOptions) {
  // Disruptions touching the book (book view only): a quiet mark each; the ones active and
  // touching our contracts pulse slowly (the map's only loop; a still ring under reduced
  // motion, in CSS). Selecting one opens its callout.
  const selectDisruptionRef = useRef(onSelectDisruption);
  selectDisruptionRef.current = onSelectDisruption;
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady || view !== "book") return;
    const markers = bookDisruptions.map((mark) => {
      const element = document.createElement("button");
      element.type = "button";
      element.className = `map-disruption${mark.pulse ? " is-pulse" : ""}${mark.active ? " is-active" : " is-scheduled"}`;
      element.setAttribute("aria-label", t("map.book.disruption_mark"));
      element.dataset.eventId = mark.id;
      element.innerHTML = '<span class="map-disruption-ring" aria-hidden="true"></span><span class="map-disruption-dot" aria-hidden="true"></span>';
      element.addEventListener("click", (event) => {
        event.stopPropagation();
        selectDisruptionRef.current?.(mark.id);
      });
      return new Marker({ element, anchor: "center" }).setLngLat(toMapCoordinates(mark.at[0], mark.at[1])).addTo(map);
    });
    return () => markers.forEach((marker) => marker.remove());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bookDisruptions, mapReady, view]);

  const proposalPopupRef = useRef<Popup | null>(null);
  // Re-route and locational alternatives (book view): the current way dimmed, the proposed
  // one highlighted, with its benefit on the line. The proposed line draws in once (at most
  // 600 ms, the map's motion tokens) when it first shows or is selected; at once under
  // reduced motion.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const colour = situationPalette(effectiveTheme, pnlConvention).opportunity;
    const muted = labelColours(effectiveTheme).quiet;
    const shown = view === "book" ? bookProposals : [];
    const lineData = (share: number) => ({
      type: "FeatureCollection" as const,
      features: shown.flatMap((line) => {
        const proposed = share >= 1 ? line.proposed : splitAtFraction(line.proposed, share).done;
        return [
          ...(line.current.length > 1
            ? [{
                type: "Feature" as const,
                properties: { id: line.id, opportunity_id: line.opportunityId, part: "current" },
                geometry: { type: "LineString" as const, coordinates: line.current.map(([lon, lat]) => toMapCoordinates(lon, lat)) },
              }]
            : []),
          ...(proposed.length > 1
            ? [{
                type: "Feature" as const,
                properties: { id: line.id, opportunity_id: line.opportunityId, part: "proposed" },
                geometry: { type: "LineString" as const, coordinates: proposed.map(([lon, lat]) => toMapCoordinates(lon, lat)) },
              }]
            : []),
        ];
      }),
    });
    if (upsertSource(map, "book-proposals", lineData(1))) {
      map.addLayer({
        id: "book-proposal-current",
        type: "line",
        source: "book-proposals",
        filter: ["==", ["get", "part"], "current"],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": muted, "line-width": 3, "line-opacity": 0.45 },
      }, map.getLayer("node-clusters") ? "node-clusters" : undefined);
      map.addLayer({
        id: "book-proposal-lines",
        type: "line",
        source: "book-proposals",
        filter: ["==", ["get", "part"], "proposed"],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": colour, "line-width": 4.5, "line-opacity": 0.95 },
      }, map.getLayer("node-clusters") ? "node-clusters" : undefined);
      map.on("click", "book-proposal-lines", (event) => {
        const id = event.features?.[0]?.properties?.opportunity_id;
        if (id) selectOpportunityRef.current?.(String(id));
      });
      proposalPopupRef.current = attachOpportunityHover(map, "book-proposal-lines", opportunityHoverRef);
    }
    if (view !== "book") proposalPopupRef.current?.remove();
    map.setPaintProperty("book-proposal-current", "line-color", muted);
    map.setPaintProperty("book-proposal-lines", "line-color", colour);
    const source = map.getSource("book-proposals") as GeoJSONSource;
    const duration = drawInDuration();
    let frame = 0;
    if (duration > 0 && shown.length) {
      const started = performance.now();
      const step = (time: number) => {
        const share = Math.min(1, (time - started) / duration);
        source.setData(lineData(easeOut(share)));
        if (share < 1) frame = requestAnimationFrame(step);
      };
      source.setData(lineData(0));
      frame = requestAnimationFrame(step);
    } else {
      source.setData(lineData(1));
    }
    // The benefit on the line is a label in the map's one label layer.
    return () => {
      cancelAnimationFrame(frame);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bookProposals, drawInKey, effectiveTheme, mapReady, pnlConvention, view]);
}
