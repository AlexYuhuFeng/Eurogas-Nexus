/**
 * The network map's MapLibre instance: created on the container once per basemap style, with its
 * controls, the basemap's fallback and attribution, the click that clears the selection, the
 * zoom tier and a resize observer; on teardown the camera is remembered and the map removed
 * (see GasNetworkMap.tsx).
 */

import { useEffect } from "react";
import { AttributionControl, Map as MapLibreMap, NavigationControl } from "maplibre-gl";
import { type ZoomTier, zoomTier } from "@/app/mapSituation";
import {
  OSM_ATTRIBUTION,
  buildMapStyle,
  mapZoomRange,
  muteVectorBasemap,
} from "@/app/mapTileProviders";
import { type MapSelection } from "@/app/mapSelection";
import { networkColours } from "@/app/mapPalette";
import { SITUATION_HOVER_LAYERS, remembered, resolveEffectiveTheme } from "@/components/mapScene/gasNetworkMapModel";
import type { MapTileProvider } from "@/app/mapTileProviders";

/** MapLibre instances created in this page's life (see `data-map-instance`). */
let MAP_INSTANCES = 0;

/** A ref the hook reads and writes (whatever React's own ref type is called). */
type Ref<T> = { current: T };

export interface MapInstanceOptions {
  containerRef: Ref<HTMLDivElement | null>;
  mapRef: Ref<MapLibreMap | null>;
  /** The basemap's own place-name layers, cleared when the map goes. */
  basemapSymbolIdsRef: Ref<string[]>;
  /** The camera the next map starts at (a rebuilt map keeps the view). */
  lastViewRef: Ref<{ center: [number, number]; zoom: number } | null>;
  /** The map is rebuilt when this changes (provider, and its theme where it has one). */
  basemapStyleKey: string;
  mapTileProvider: MapTileProvider;
  mapColors: ReturnType<typeof networkColours>;
  effectiveTheme: ReturnType<typeof resolveEffectiveTheme>;
  compact: boolean;
  toMapCoordinates: (lon: number, lat: number) => [number, number];
  setMapReady: (ready: boolean) => void;
  setMapStartError: (error: string | null) => void;
  setSelection: (next: MapSelection | null) => void;
  setTier: (tier: ZoomTier) => void;
  setLabelZoom: (zoom: number) => void;
  setUnreachableBasemap: (providerId: string | null) => void;
}

export function useMapInstance({
  containerRef,
  mapRef,
  basemapSymbolIdsRef,
  lastViewRef,
  basemapStyleKey,
  mapTileProvider,
  mapColors,
  effectiveTheme,
  compact,
  toMapCoordinates,
  setMapReady,
  setMapStartError,
  setSelection,
  setTier,
  setLabelZoom,
  setUnreachableBasemap,
}: MapInstanceOptions): void {
  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    const view = lastViewRef.current;
    // Each MapLibre instance is numbered, so a measurement can tell a kept map from a rebuilt one.
    MAP_INSTANCES += 1;
    containerRef.current.dataset.mapInstance = String(MAP_INSTANCES);
    let map: MapLibreMap;
    try {
      map = new MapLibreMap({
        container: containerRef.current,
        // North-west Europe with the Norwegian shelf below the toolbar.
        center: view?.center ?? toMapCoordinates(6.5, 55.2),
        zoom: view?.zoom ?? 3.65,
        ...mapZoomRange(mapTileProvider.id),
        attributionControl: false,
        // Flat and north-up: no rotation, no tilt, by mouse, touch or keyboard.
        dragRotate: false,
        pitchWithRotate: false,
        touchPitch: false,
        maxPitch: 0,
        style: buildMapStyle(
          mapTileProvider.id,
          { background: mapColors.background },
          effectiveTheme === "dark" ? "dark" : "light",
        ),
      });
    } catch (error) {
      console.error("The network map could not start", error);
      setMapStartError(error instanceof Error ? error.message : String(error));
      return;
    }
    setMapStartError(null);

    // Zoom sits bottom-right: the top of the map belongs to the finder, the bar above to the
    // toolbar, so no two control groups can meet at any width.
    // Flat and north-up (owner, 2026-11-26): zoom only, no compass, no rotation, no pitch.
    map.addControl(new NavigationControl({ showCompass: false }), "top-right");
    map.dragRotate.disable();
    map.touchZoomRotate.disableRotation();
    map.keyboard.disableRotation();
    map.addControl(new AttributionControl({ compact: true }), "bottom-left");
    let loaded = false;
    map.on("load", () => {
      loaded = true;
      // OpenStreetMap, muted: the network, our positions and prices are the content.
      if (mapTileProvider.styleUrl) muteVectorBasemap(map);
      setMapReady(true);
    });
    let unreachable: ReturnType<typeof setTimeout> | undefined;
    if (mapTileProvider.styleUrl) {
      // Reachable means the provider's style arrived; a slow or failed tile afterwards is
      // not a reason to drop the basemap. Only a style that never loads falls back.
      let styleArrived = false;
      map.on("style.load", () => {
        styleArrived = true;
        clearTimeout(unreachable);
      });
      // The ODbL credit in the words the licence asks for, once (OpenFreeMap's own line says the
      // same less plainly): the attribution control reads each source's text, which a vector
      // source sets when its TileJSON (metadata) arrives.
      map.on("sourcedata", (event) => {
        if (event.sourceDataType !== "metadata") return;
        const source = map.getSource(event.sourceId) as { attribution?: string } | undefined;
        if (source && typeof source.attribution === "string" && /openstreetmap|openmaptiles/i.test(source.attribution)
          && source.attribution !== OSM_ATTRIBUTION) {
          source.attribution = OSM_ATTRIBUTION;
        }
      });
      const fallBack = () => {
        if (!loaded && !styleArrived) setUnreachableBasemap(mapTileProvider.id);
      };
      map.on("error", fallBack);
      unreachable = setTimeout(fallBack, 20_000);
    }
    // Clicking empty map clears the selection; clicking an object selects it (below).
    map.on("click", (event) => {
      const interactive = ["nodes-circle", "node-clusters", ...SITUATION_HOVER_LAYERS, "situation-cargo-sailed", "situation-cargo-ahead"]
        .filter((layerId) => map.getLayer(layerId));
      if (!map.queryRenderedFeatures(event.point, { layers: interactive }).length) setSelection(null);
    });
    // Semantic zoom: the tier decides what the map shows, not only how big it is.
    const syncTier = () => {
      setTier(zoomTier(map.getZoom()));
      setLabelZoom(Math.floor(map.getZoom()));
    };
    syncTier();
    map.on("zoomend", syncTier);
    mapRef.current = map;
    // For measurement in a real browser (scripts/uat/map_overlap_check.mjs): the map instance on
    // its own container element, read-only use. Nothing in the product reads it.
    (containerRef.current as HTMLElement & { egnMap?: MapLibreMap }).egnMap = map;
    // A map kept mounted while its page is hidden (MarketCockpit) has no size there; it takes
    // its size again the moment the page shows, with no rebuild.
    const resizeObserver = typeof ResizeObserver === "function"
      ? new ResizeObserver(() => {
          const element = containerRef.current;
          if (element && element.clientWidth > 0 && element.clientHeight > 0) map.resize();
        })
      : null;
    if (containerRef.current) resizeObserver?.observe(containerRef.current);
    return () => {
      clearTimeout(unreachable);
      const center = map.getCenter();
      lastViewRef.current = { center: [center.lng, center.lat], zoom: map.getZoom() };
      if (!compact) remembered.camera = lastViewRef.current;
      resizeObserver?.disconnect();
      setMapReady(false);
      basemapSymbolIdsRef.current = [];
      map.remove();
      mapRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [basemapStyleKey]);
}
