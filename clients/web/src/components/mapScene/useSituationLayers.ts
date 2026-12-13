import { useEffect, useRef, type RefObject } from "react";
import type { PnlColorConvention } from "@/app/model/pnlColor";
import { Popup, type GeoJSONSource, type Map as MapLibreMap } from "maplibre-gl";
import type { FacilityDTO, MapCargoDTO, MapSituationDTO } from "@/api/client";
import { FACILITY_ICON, drawFacilityIcon, drawVesselIcon, vesselIconId } from "@/app/mapIcons";
import { cameraMotion, easeOut } from "@/app/mapMotion";
import { pointIndex, tweenPoints, type FC } from "@/app/mapScene";
import type { MapSelection } from "@/app/mapSelection";
import {
  OVERVIEW_MAX_ZOOM,
  SITUATION_COLOURS,
  cargoFeatures,
  contractFeatures,
  facilityFeatures,
  flowFeatures,
  outageFeatures,
  situationCardHtml,
  situationPalette,
  slotTerminalFeatures,
} from "@/app/mapSituation";
import { upsertSource, type FeatureCollectionData } from "./mapGeoJsonSource";

type Translate = (key: string, options?: Record<string, unknown>) => string;

interface SituationLayersOptions {
  mapRef: RefObject<MapLibreMap | null>;
  mapReady: boolean;
  view: "network" | "book";
  activeLayers: string[];
  effectiveTheme: "light" | "dark";
  /** The P&L colour convention: outages and opportunities follow it. */
  pnlConvention: PnlColorConvention;
  situation: MapSituationDTO | null;
  situationRef: RefObject<MapSituationDTO | null>;
  facilities: FacilityDTO[];
  outageIds: Set<string>;
  verifiedPipelineCount: number;
  hoverLayers: readonly string[];
  toMapCoordinates: (lon: number, lat: number) => [number, number];
  frameCargo: (map: MapLibreMap, cargo: MapCargoDTO | undefined, project: (lon: number, lat: number) => [number, number]) => boolean;
  focusOn: (map: MapLibreMap, center: [number, number], zoom: number) => void;
  escapeHtml: (value: unknown) => string;
  selectForRef: RefObject<(refId: string) => MapSelection | null>;
  setSelection: (next: MapSelection | null) => void;
  t: Translate;
}

/**
 * Installs and updates live situation layers: located facilities, metering flows, own LNG
 * cargoes & third-party market AIS vessels, regas slots, contracts, and outages, plus hover
 * popups and click-to-select handling.
 */
export function useSituationLayers({
  mapRef,
  mapReady,
  view,
  activeLayers,
  effectiveTheme,
  pnlConvention,
  situation,
  situationRef,
  facilities,
  outageIds,
  verifiedPipelineCount,
  hoverLayers,
  toMapCoordinates,
  frameCargo,
  focusOn,
  escapeHtml,
  selectForRef,
  setSelection,
  t,
}: SituationLayersOptions) {
  const cargoDrawnRef = useRef<FC<{ type: "Point"; coordinates: [number, number] }> | null>(null);
  const cargoTweenRef = useRef(0);
  useEffect(() => () => cancelAnimationFrame(cargoTweenRef.current), []);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const palette = situationPalette(effectiveTheme, pnlConvention);
    const empty = { type: "FeatureCollection" as const, features: [] };
    const cargo = situation ? cargoFeatures(situation.cargoes, toMapCoordinates) : null;

    for (const theme of ["light", "dark"] as const) {
      for (const facilityType of Object.keys(FACILITY_ICON)) {
        const id = `infra-${facilityType}-${theme}`;
        if (map.hasImage(id)) continue;
        const image = drawFacilityIcon(facilityType, theme);
        if (image) map.addImage(id, image, { pixelRatio: 2 });
      }
    }
    for (const theme of ["light", "dark"] as const) {
      const colours = SITUATION_COLOURS[theme];
      for (const kind of ["heading", "still"] as const) {
        for (const owner of ["own", "market"] as const) {
          const id = vesselIconId(kind, owner, theme);
          if (map.hasImage(id)) continue;
          const image = drawVesselIcon(kind, owner === "own" ? colours.own : colours.market, colours.halo);
          if (image) map.addImage(id, image, { pixelRatio: 2 });
        }
      }
    }
    const vesselImage = ["concat", "vessel-", ["get", "icon"], "-", ["case", ["get", "own"], "own", "market"], `-${effectiveTheme}`];
    const iconImage = ["concat", "infra-", ["get", "facility_type"], `-${effectiveTheme}`];
    if (upsertSource(map, "situation-facilities", facilityFeatures(facilities, toMapCoordinates))) {
      map.addLayer(
        {
          id: "situation-facilities",
          type: "symbol",
          source: "situation-facilities",
          minzoom: 4,
          layout: {
            "icon-image": iconImage as never,
            "icon-size": ["interpolate", ["linear"], ["zoom"], 4, 0.45, 8, 0.7, 12, 0.95],
            "icon-allow-overlap": ["step", ["zoom"], false, 8, true] as never,
            "symbol-sort-key": ["match", ["get", "facility_type"], "lng_terminal", 0, "liquefaction", 0, "storage", 1, "production_platform", 2, 3],
          },
        },
        map.getLayer("nodes-circle") ? "node-clusters" : undefined,
      );
    } else if (map.getLayer("situation-facilities")) {
      map.setLayoutProperty("situation-facilities", "icon-image", iconImage as never);
    }
    if (map.getSource("nodes") && !map.getLayer("nodes-approx-halo")) {
      map.addLayer(
        {
          id: "nodes-approx-halo",
          type: "circle",
          source: "nodes",
          minzoom: 7,
          filter: ["all", ["!", ["has", "point_count"]], ["==", ["get", "coordinate_quality"], "display_approximation"]],
          paint: {
            "circle-radius": ["interpolate", ["exponential", 2], ["zoom"], 7, 10, 12, 120],
            "circle-color": palette.facility,
            "circle-opacity": 0.06,
            "circle-stroke-color": palette.facility,
            "circle-stroke-width": 1,
            "circle-stroke-opacity": 0.35,
          },
        },
        "nodes-circle",
      );
    }
    if (map.getSource("verified-pipeline-lines") && !map.getLayer("situation-pipeline-flow")) {
      map.addLayer({
        id: "situation-pipeline-flow",
        type: "line",
        source: "verified-pipeline-lines",
        filter: [">", ["get", "live_flow_mwh_d"], 0],
        layout: { "line-cap": "butt", "line-join": "round" },
        paint: {
          "line-color": palette.flow,
          "line-width": ["interpolate", ["linear"], ["get", "utilization_pct"], 0, 1.5, 1, 3.5],
          "line-opacity": 0.9,
          "line-dasharray": [0, 4, 3],
        },
      });
    }
    if (upsertSource(map, "situation-flows", situation ? flowFeatures(situation.flows, toMapCoordinates) : empty)) {
      map.addLayer({
        id: "situation-flows",
        type: "circle",
        source: "situation-flows",
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["sqrt", ["get", "gwh_d"]], 0, 2, 30, 7],
          "circle-color": palette.flow,
          "circle-opacity": 0.55,
          "circle-stroke-color": palette.flow,
          "circle-stroke-width": 0,
        },
      });
    }
    if (upsertSource(map, "situation-cargo-sailed", cargo?.sailed ?? empty)) {
      map.addLayer({
        id: "situation-cargo-sailed",
        type: "line",
        source: "situation-cargo-sailed",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": ["case", ["get", "own"], palette.own, palette.market],
          "line-width": ["case", ["get", "own"], 1.6, 1],
          "line-opacity": 0.7,
        },
      });
    }
    if (upsertSource(map, "situation-cargo-ahead", cargo?.ahead ?? empty)) {
      map.addLayer({
        id: "situation-cargo-ahead",
        type: "line",
        source: "situation-cargo-ahead",
        layout: { "line-cap": "butt" },
        paint: {
          "line-color": ["case", ["get", "own"], palette.own, palette.market],
          "line-width": ["case", ["get", "own"], 1.4, 1],
          "line-opacity": 0.65,
          "line-dasharray": [3, 3],
        },
      });
    }
    if (upsertSource(map, "situation-regas", situation ? slotTerminalFeatures(situation.regas_slots, toMapCoordinates) : empty)) {
      map.addLayer({
        id: "situation-regas",
        type: "circle",
        source: "situation-regas",
        paint: {
          "circle-radius": 11,
          "circle-color": palette.own,
          "circle-opacity": ["case", ["get", "active"], 0.22, 0.1],
          "circle-stroke-color": palette.own,
          "circle-stroke-width": 2,
        },
      });
    }
    if (upsertSource(map, "situation-contracts", situation ? contractFeatures(situation.contracts, toMapCoordinates) : empty)) {
      map.addLayer({
        id: "situation-contracts",
        type: "circle",
        source: "situation-contracts",
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["get", "count"], 1, 6, 5, 9],
          "circle-color": palette.halo,
          "circle-stroke-color": palette.own,
          "circle-stroke-width": 3,
        },
      });
    }
    const cargoPositions = (cargo?.positions ?? empty) as FC<{ type: "Point"; coordinates: [number, number] }>;
    const cargoBefore = cargoDrawnRef.current;
    cargoDrawnRef.current = cargoPositions;
    const cargoCreated = upsertSource(map, "situation-cargo-positions", cargoPositions as FeatureCollectionData);
    if (!cargoCreated && cargoBefore && cargoBefore !== cargoPositions) {
      const was = pointIndex(cargoBefore);
      const moved = cargoPositions.features.some((feature) => {
        const at = was.get(`${String(feature.properties.id)}|${String(feature.properties.basis)}`);
        return at !== undefined && (at[0] !== feature.geometry.coordinates[0] || at[1] !== feature.geometry.coordinates[1]);
      });
      const duration = cameraMotion().duration;
      const source = map.getSource("situation-cargo-positions") as GeoJSONSource | undefined;
      if (moved && duration > 0 && source) {
        cancelAnimationFrame(cargoTweenRef.current);
        const start = performance.now();
        const step = (time: number) => {
          const k = Math.min(1, (time - start) / duration);
          source.setData(tweenPoints(was, cargoPositions, easeOut(k)) as FeatureCollectionData);
          if (k < 1) cargoTweenRef.current = requestAnimationFrame(step);
        };
        step(start);
      }
    }
    if (cargoCreated) {
      map.addLayer({
        id: "situation-cargo-positions",
        type: "symbol",
        source: "situation-cargo-positions",
        layout: {
          "icon-image": vesselImage as never,
          "icon-size": ["case", ["get", "own"], 1, 0.75] as never,
          "icon-rotate": ["get", "heading"],
          "icon-rotation-alignment": "map",
          "icon-allow-overlap": true,
          "icon-ignore-placement": false,
          "symbol-sort-key": ["case", ["get", "own"], 0, 1] as never,
        },
      });
    } else if (map.getLayer("situation-cargo-positions")) {
      map.setLayoutProperty("situation-cargo-positions", "icon-image", vesselImage as never);
    }
    if (upsertSource(map, "situation-outages", situation ? outageFeatures(situation.outages, toMapCoordinates) : empty)) {
      map.addLayer({
        id: "situation-outage-halo",
        type: "circle",
        source: "situation-outages",
        filter: ["==", ["get", "status"], "active"],
        paint: {
          "circle-radius": ["+", 12, ["*", 14, ["get", "share"]]],
          "circle-color": palette.outageActive,
          "circle-opacity": 0.14,
        },
      });
      map.addLayer({
        id: "situation-outages",
        type: "circle",
        source: "situation-outages",
        paint: {
          "circle-radius": ["+", 5, ["*", 6, ["get", "share"]]],
          "circle-color": ["match", ["get", "status"], "active", palette.outageActive, palette.outageScheduled],
          "circle-stroke-color": palette.halo,
          "circle-stroke-width": 1.5,
        },
      });

      const hover = new Popup({ closeButton: false, closeOnClick: false, offset: 10, maxWidth: "300px" });
      let lastHoverKey = "";
      let hoverFrame = 0;
      const cardFor = (layerId: string, props: Record<string, unknown>): string => {
        const current = situationRef.current;
        if (layerId === "situation-facilities") {
          return `<div class="node-popup situation-card"><strong>${escapeHtml(props.name)}</strong><small>${escapeHtml(t(`map.situation.facility_${String(props.facility_type)}`))}</small></div>`;
        }
        return current ? situationCardHtml(String(props.kind), String(props.id), current, t, escapeHtml) : "";
      };
      for (const layerId of hoverLayers) {
        map.on("mousemove", layerId, (event) => {
          const feature = event.features?.[0];
          if (!feature) return;
          const props = feature.properties ?? {};
          const hoverKey = `${layerId}:${String(props.id ?? props.name ?? "")}`;
          const lngLat = event.lngLat;
          if (hoverFrame) cancelAnimationFrame(hoverFrame);
          hoverFrame = requestAnimationFrame(() => {
            hoverFrame = 0;
            map.getCanvas().style.cursor = "pointer";
            if (hoverKey !== lastHoverKey) {
              const html = cardFor(layerId, props);
              if (!html) return;
              lastHoverKey = hoverKey;
              hover.setLngLat(lngLat).setHTML(html).addTo(map);
            } else {
              hover.setLngLat(lngLat);
            }
          });
        });
        map.on("mouseleave", layerId, () => {
          if (hoverFrame) {
            cancelAnimationFrame(hoverFrame);
            hoverFrame = 0;
          }
          lastHoverKey = "";
          map.getCanvas().style.cursor = "";
          hover.remove();
        });
        map.on("click", layerId, (event) => {
          const feature = event.features?.[0];
          if (!feature) return;
          const props = feature.properties ?? {};
          const coordinates = (feature.geometry as { coordinates?: [number, number] }).coordinates;
          const target =
            Array.isArray(coordinates) && typeof coordinates[0] === "number"
              ? coordinates
              : ([event.lngLat.lng, event.lngLat.lat] as [number, number]);
          hover.remove();
          if (props.kind === "cargo") {
            const item = situationRef.current?.cargoes.find((row) => row.cargo_id === String(props.id));
            if (!frameCargo(map, item, toMapCoordinates)) focusOn(map, target, Math.max(map.getZoom(), 7));
            setSelection({ kind: "cargo", id: String(props.id) });
            return;
          }
          focusOn(map, target, Math.max(map.getZoom(), layerId === "situation-facilities" ? 9 : 7));
          setSelection(selectForRef.current(String(layerId === "situation-facilities" ? props.id : props.ref ?? "")));
        });
      }
      for (const layerId of ["situation-cargo-sailed", "situation-cargo-ahead"]) {
        map.on("click", layerId, (event) => {
          const id = event.features?.[0]?.properties?.id;
          if (id) setSelection({ kind: "cargo", id: String(id) });
        });
      }
    }

    const visibility = (on: boolean) => (on ? "visible" : "none");
    for (const layerId of [
      "situation-facilities",
      "situation-flows",
      "situation-cargo-sailed",
      "situation-cargo-ahead",
      "situation-regas",
      "situation-contracts",
      "situation-cargo-positions",
      "situation-outage-halo",
      "situation-outages",
    ]) {
      const bookLayer =
        layerId.startsWith("situation-cargo")
        || layerId === "situation-regas"
        || layerId === "situation-contracts"
        || layerId.startsWith("situation-outage");
      if (map.getLayer(layerId)) map.setLayerZoomRange(layerId, bookLayer ? 0 : OVERVIEW_MAX_ZOOM, 24);
    }
    const show: Record<string, boolean> = {
      "situation-facilities": activeLayers.includes("infrastructure"),
      "situation-pipeline-flow": activeLayers.includes("flows"),
      "situation-flows": activeLayers.includes("flows"),
      "situation-cargo-sailed": activeLayers.includes("cargoes") || activeLayers.includes("vessels"),
      "situation-cargo-ahead": activeLayers.includes("cargoes") || activeLayers.includes("vessels"),
      "situation-regas": activeLayers.includes("positions"),
      "situation-contracts": activeLayers.includes("positions"),
      "situation-cargo-positions": activeLayers.includes("cargoes") || activeLayers.includes("vessels"),
      "situation-outage-halo": outageIds.size > 0,
      "situation-outages": outageIds.size > 0,
    };
    for (const [layerId, on] of Object.entries(show)) {
      if (map.getLayer(layerId)) map.setLayoutProperty(layerId, "visibility", visibility(on));
    }
    const cargoFilter = [
      "any",
      ["all", ["==", ["get", "own"], true], activeLayers.includes("cargoes")],
      ["all", ["==", ["get", "own"], false], activeLayers.includes("vessels")],
    ];
    const outageFilter = ["in", ["get", "id"], ["literal", [...outageIds]]];
    for (const layerId of ["situation-outages"]) {
      if (map.getLayer(layerId)) map.setFilter(layerId, outageFilter as never);
    }
    if (map.getLayer("situation-outage-halo")) {
      map.setFilter("situation-outage-halo", ["all", ["==", ["get", "status"], "active"], outageFilter] as never);
    }
    for (const layerId of ["situation-cargo-sailed", "situation-cargo-positions", "situation-cargo-ahead"]) {
      if (map.getLayer(layerId)) map.setFilter(layerId, cargoFilter as never);
    }
    const ownOrMarket = ["case", ["get", "own"], palette.own, palette.market];
    const paints: Array<[string, string, unknown]> = [
      ["nodes-approx-halo", "circle-color", palette.facility],
      ["nodes-approx-halo", "circle-stroke-color", palette.facility],
      ["situation-pipeline-flow", "line-color", palette.flow],
      ["situation-flows", "circle-color", palette.flow],
      ["situation-flows", "circle-stroke-color", palette.flow],
      ["situation-cargo-sailed", "line-color", ownOrMarket],
      ["situation-cargo-ahead", "line-color", ownOrMarket],
      ["situation-regas", "circle-color", palette.own],
      ["situation-regas", "circle-stroke-color", palette.own],
      ["situation-contracts", "circle-color", palette.halo],
      ["situation-contracts", "circle-stroke-color", palette.own],
      ["situation-outage-halo", "circle-color", palette.outageActive],
      ["situation-outages", "circle-color", ["match", ["get", "status"], "active", palette.outageActive, palette.outageScheduled]],
      ["situation-outages", "circle-stroke-color", palette.halo],
    ];
    for (const [layerId, property, value] of paints) {
      if (map.getLayer(layerId)) map.setPaintProperty(layerId, property as never, value as never);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeLayers, effectiveTheme, facilities, mapReady, outageIds, pnlConvention, situation, t, verifiedPipelineCount, view]);
}
