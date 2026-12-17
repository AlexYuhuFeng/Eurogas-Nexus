import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Map as MapLibreMap, Marker, setWorkerUrl } from "maplibre-gl";
import mapLibreWorkerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url";
import "maplibre-gl/dist/maplibre-gl.css";
import { MapSituationDTO, NodeDTO } from "@/api/client";
import { SITUATION_COLOURS, type ZoomTier, situationPalette } from "@/app/mapSituation";
import { usePnlColorConvention } from "@/app/model/usePnlColorConvention";
import { buildVisibleMapNetworkLines, buildVisibleNetworkNodes, networkLineMatchesRoute } from "@/app/networkMapLines";
import { lineMatters, type RoutesThatMatter } from "@/app/routeEmphasis";
import { warmMapAssets } from "@/app/mapAssetWarmup";
import { cameraMotion, prefersReducedMotion } from "@/app/mapMotion";
import { corridorHoverCard, corridorHoverHtml } from "@/app/mapCorridorHover";
import { opportunityHoverHtml } from "@/app/mapOpportunityHover";
import type { OpportunityHoverHtml } from "@/components/mapScene/opportunityHover";
import i18n from "@/i18n";
import {
  configuredMapTileProvider,
  labelFont,
  mapTileProviderById,
  transformCoordinate,
} from "@/app/mapTileProviders";
import { labelFeatures, mapLabels, type MapLabel } from "@/app/mapLabels";
import { basemapNameExpression } from "@/app/basemapLabels";
import { corridorLines } from "@/app/mapCorridors";
import { MapFinder, type MapFinderPlace } from "@/components/MapFinder";
import {
  buildSites,
  siteOf,
  type MapSelection,
  type Site,
} from "@/app/mapSelection";
import { useApiStore } from "@/stores/api";
import { useShellLayout } from "@/app/shell/useShellLayout";
import {
  borderCardHtml,
  extraMapLabels,
  finderPlacesFor,
  routeSegmentFeatures,
  routesThatMatter,
  priorityLabelNodesFor,
} from "@/components/mapScene/gasNetworkMapContent";
import { MapDetailPanel } from "@/components/MapDetailPanel";
import { Icon } from "@/components/ui/Icon";
import { useMapInstance } from "@/components/mapScene/useMapInstance";
import { useMapScene } from "@/components/mapScene/useMapScene";
import { useBookOpportunityLayers } from "@/components/mapScene/useBookOpportunityLayers";
import { useBookFlowLayers } from "@/components/mapScene/useBookFlowLayers";
import { useSituationLayers } from "@/components/mapScene/useSituationLayers";
import { useSupplyCorridorLayers } from "@/components/mapScene/useSupplyCorridorLayers";
import { useReplayLayer } from "@/components/mapScene/useReplayLayer";
import { useIntensityLayers } from "@/components/mapScene/useIntensityLayers";
import { useOverlayBlockers } from "@/components/mapScene/useOverlayBlockers";
import { useNetworkBaseLayers } from "@/components/mapScene/useNetworkBaseLayers";
import { useSelectionLayer } from "@/components/mapScene/useSelectionLayer";
import { upsertSource } from "@/components/mapScene/mapGeoJsonSource";
import { MapSceneControls } from "@/components/mapScene/MapSceneControls";
import { flowDayOptions } from "@/app/mapScene";
import { labelColours, networkColours } from "@/app/mapPalette";
import {
  GasNetworkMapProps,
  MAX_MAP_LABELS,
  OVERLAY_SELECTOR,
  SITUATION_HOVER_LAYERS,
  VIEW_EMPHASIS,
  escapeHtml,
  fallbackNodeLabel,
  focusOn,
  frameCargo,
  linkLineColor,
  metadataString,
  propertyText,
  remembered,
  resolveEffectiveTheme,
  routeGeometryStateClass,
  routeGeometryStateLabel,
  routeLineColor,
} from "@/components/mapScene/gasNetworkMapModel";
export { OVERLAY_SELECTOR, fallbackNodeLabel } from "@/components/mapScene/gasNetworkMapModel";
export type { MapCallout } from "@/components/mapScene/gasNetworkMapModel";


// Let Vite resolve and bundle the module worker and its shared imports in both dev and build.
// MapLibre's default relative URL otherwise points inside Vite's optimized dependency cache.
setWorkerUrl(mapLibreWorkerUrl);


// Landing on the map itself: its own files start at once (app/mapAssetWarmup.ts).
if (typeof window !== "undefined" && /[?&]task=network(&|$)/.test(window.location.search)) warmMapAssets();


export function GasNetworkMap({
  nodes,
  edges,
  themeMode,
  activeLayers,
  searchTerm,
  t,
  highlightedRoute,
  routesInUse,
  onInspectNode,
  situation = null,
  facilities = [],
  view = "network",
  compact = false,
  replay = null,
  focus = null,
  bookFlows = [],
  bookEmphasis,
  bookReachable = [],
  bookOpportunities = [],
  onSelectOpportunity,
  opportunityHover,
  bookDisruptions = [],
  onSelectDisruption,
  bookProposals = [],
  drawInKey = null,
  onSelectContractLine,
  callouts = [],
  keyExtra,
  selection: selectionProp,
  onSelectionChange,
  detailCard = true,
  onViewChange,
  hoverAt = null,
  flowDay = null,
  intensity = null,
  onSelectIntensity,
  corridors = [],
  onSelectCorridor,
}: GasNetworkMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  /** The basemap's own place-name layers (named in the app language). */
  const basemapSymbolIdsRef = useRef<string[]>([]);
  const [mapReady, setMapReady] = useState(false);
  // MapLibre needs WebGL. On a machine without it (remote desktop, locked-down browser, old
  // GPU driver) the constructor throws; without this the throw took the whole page down to a
  // white screen. The page now says why the map is missing and keeps the network lists.
  const [mapStartError, setMapStartError] = useState<string | null>(null);
  const [mapStartErrorDismissed, setMapStartErrorDismissed] = useState(false);
  const [tier, setTier] = useState<ZoomTier>("overview");
  /** The whole zoom level, for the labels that appear as the view narrows. */
  const [labelZoom, setLabelZoom] = useState(3);
  /** The outages the map draws: those touching our book, or every one with "All outages". */
  const outageIds = useMemo(() => {
    if (!situation) return new Set<string>();
    if (activeLayers.includes("outages_all")) return new Set(situation.outages.map((item) => item.event_id));
    if (!activeLayers.includes("outages")) return new Set<string>();
    return new Set(situation.book_relevance?.outages_touching ?? []);
  }, [activeLayers, situation]);
  // The "control tower" selection: one object at a time, its card docked on the right, the
  // object and what it relates to highlighted and the rest dimmed.
  // Uncontrolled, the selection is remembered across a remount (a mode switch), as the camera is.
  const [ownSelection, setOwnSelection] = useState<MapSelection | null>(
    () => (compact ? null : remembered.selection),
  );
  const selectionControlled = selectionProp !== undefined;
  const selection = selectionControlled ? selectionProp : ownSelection;
  useEffect(() => {
    if (!compact) remembered.selection = selection ?? null;
  }, [compact, selection]);
  // Stable for the handlers the map registers once: they always reach the current owner.
  const selectionOwnerRef = useRef({ controlled: selectionControlled, report: onSelectionChange });
  selectionOwnerRef.current = { controlled: selectionControlled, report: onSelectionChange };
  const setSelection = useCallback((next: MapSelection | null) => {
    if (!selectionOwnerRef.current.controlled) setOwnSelection(next);
    selectionOwnerRef.current.report?.(next);
  }, []);
  const viewChangeRef = useRef(onViewChange);
  viewChangeRef.current = onViewChange;
  const sites = useMemo(() => buildSites(nodes, facilities), [facilities, nodes]);
  const tsoTariffs = useApiStore((state) => state.tsoTariffs);
  // The hover card of a connection between market areas: the two sides, every point on that
  // border with its firm technical capacity, and whether the register holds its tariffs.
  const borderCard = (props: Record<string, unknown>): string =>
    borderCardHtml(props, { nodes, edges, tsoTariffs, t });
  const borderCardRef = useRef(borderCard);
  borderCardRef.current = borderCard;
  const phoneWidth = useShellLayout().widthClass === "compact";
  const sitesRef = useRef<Site[]>(sites);
  sitesRef.current = sites;
  const marketRows = useApiStore((state) => state.normalizedMarkets);
  /** The selection a clicked network point, facility or located item stands for. */
  const selectFor = (refId: string, nodeType = ""): MapSelection | null => {
    // Anything located at a hub (a contract delivering "at NBP") selects the hub.
    const hub = nodes.find((node) => node.id === refId && (nodeType === "hub" || node.node_type === "hub"));
    if (hub) return { kind: "hub", id: hub.name.toUpperCase() };
    const site = siteOf(sitesRef.current, refId);
    return site ? { kind: "site", id: site.id } : null;
  };
  const selectForRef = useRef(selectFor);
  selectForRef.current = selectFor;
  const effectiveTheme = resolveEffectiveTheme(themeMode);
  // The canvas cannot read data-pnl through CSS: outages and opportunities follow it from here.
  const pnlConvention = usePnlColorConvention();
  // The deployment profile names the installation's default basemap; it can arrive after the
  // map first mounts, so the provider follows it. A vector basemap that cannot be reached (an
  // office proxy, an air-gapped network) falls back to the bundled outline and says so.
  const deploymentMapDefault = useApiStore((state) => state.runtimeRelease?.deployment?.map_default_provider ?? null);
  const [unreachableBasemap, setUnreachableBasemap] = useState<string | null>(null);
  const configuredProvider = useMemo(configuredMapTileProvider, [deploymentMapDefault]);
  const basemapFellBack = unreachableBasemap === configuredProvider.id;
  const mapTileProvider = basemapFellBack ? mapTileProviderById("outline")! : configuredProvider;
  // The outline is said only when it stands in for OpenStreetMap (offline, unreachable); a China
  // installation draws it by design and says nothing.
  const showingOfflineOutline = mapTileProvider.id === "outline" && deploymentMapDefault !== "outline";
  const toMapCoordinates = (lon: number, lat: number): [number, number] =>
    transformCoordinate(mapTileProvider.id, lon, lat);
  // The map's colours are the design tokens its legend swatches use (app/mapPalette.ts): water
  // under the outline, neutral generic points (blue on this map means the firm's own positions),
  // context lines under everything.
  const mapColors = useMemo(() => networkColours(effectiveTheme), [effectiveTheme]);
  const nodeLookup = useMemo(() => new globalThis.Map(nodes.map((node) => [node.id, node])), [nodes]);
  const filteredNodes = useMemo(
    () => buildVisibleNetworkNodes({ nodes, edges, activeLayers, searchTerm, highlightedRoute }),
    [activeLayers, edges, highlightedRoute, nodes, searchTerm],
  );
  const visibleLines = useMemo(
    () => buildVisibleMapNetworkLines({ nodes, edges, activeLayers, searchTerm, highlightedRoute }),
    [activeLayers, edges, highlightedRoute, nodes, searchTerm],
  );
  // Routes are context, drawn dimmed so a trader sees there is a way through. A route that
  // carries the book (an allocation's route, or a pipeline landing gas where the book has a
  // live contract, slot or cargo) is drawn bright. "Routes" off hides the context routes.
  const routesMatter = useMemo<RoutesThatMatter>(
    () => routesThatMatter({ nodeLookup, routesInUse, situation }),
    [nodeLookup, routesInUse, situation],
  );
  const showContextRoutes = activeLayers.includes("routes");
  const matteringLineIds = useMemo(
    () => new Set(visibleLines.filter((line) => lineMatters(line, routesMatter)).map((line) => line.id)),
    [routesMatter, visibleLines],
  );
  const verifiedPipelineLines = useMemo(
    // Surveyed pipelines and topology links share one layer: both are the network; a link is
    // drawn thinner and its card says the path is schematic.
    () => visibleLines.filter((line) =>
      (line.displayKind === "verified_pipeline" || line.displayKind === "network_link")
      && (showContextRoutes || matteringLineIds.has(line.id))),
    [matteringLineIds, showContextRoutes, visibleLines],
  );
  // A route candidate is a trade route, not a pipe: drawn when the book uses it, or as context
  // only when the server gives its path. Candidates from one hub to every other hub drawn as
  // schematic segments would be a star again.
  const indicativeRouteLines = useMemo(
    () => visibleLines.filter((line) =>
      line.displayKind === "indicative_route" && (
        matteringLineIds.has(line.id) ||
        (showContextRoutes && line.geometryBasis === "backend_route_geometry_coordinates")
      )),
    [matteringLineIds, showContextRoutes, visibleLines],
  );
  const highlightedRoutePoints = useMemo(() => {
    if (!highlightedRoute) return null;
    const from = nodeLookup.get(highlightedRoute.fromNodeId);
    const to = nodeLookup.get(highlightedRoute.toNodeId);
    if (!from || !to) return null;
    return { ...highlightedRoute, from, to };
  }, [highlightedRoute, nodeLookup]);
  const routeSegmentsForHighlight = useMemo(() => {
    if (!highlightedRoutePoints?.routeId) return [];
    return visibleLines
      .filter((line) => networkLineMatchesRoute(line, highlightedRoutePoints.routeId))
      .sort((left, right) => left.routeLegSequence - right.routeLegSequence);
  }, [highlightedRoutePoints?.routeId, visibleLines]);
  const highlightedRouteIsVerified = routeSegmentsForHighlight.length > 0 &&
    routeSegmentsForHighlight.every((line) => line.displayKind === "verified_pipeline");
  const geometryWarning = highlightedRouteIsVerified
    ? `${routeGeometryStateLabel(highlightedRoutePoints?.routeGeometryState ?? "surveyed_pipeline_route", t)} ${t("map.geometry_from_verified_metadata")}`
    : highlightedRoutePoints?.routeGeometryState === "surveyed_pipeline_route"
      ? `${routeGeometryStateLabel(highlightedRoutePoints.routeGeometryState, t)}: ${t("map.geometry_surveyed_metadata_only")}`
      : `${routeGeometryStateLabel(highlightedRoutePoints?.routeGeometryState ?? "source_derived_corridor", t)}: ${t("map.geometry_indicative_warning")}`;
  const highlightedRouteSegmentFeatures = useMemo(
    () =>
      routeSegmentFeatures({ routeSegmentsForHighlight, highlightedRoutePoints, geometryWarning, toMapCoordinates }),
    [geometryWarning, highlightedRoutePoints, routeSegmentsForHighlight, t],
  );
  const normalizedSearchTerm = searchTerm.trim().toLowerCase();
  const priorityLabelNodes = useMemo(
    () => priorityLabelNodesFor({ filteredNodes, highlightedRoutePoints, normalizedSearchTerm }),
    [filteredNodes, highlightedRoutePoints, normalizedSearchTerm],
  );

  const fallbackLabelPriorityIds = useMemo(
    () => new Set(priorityLabelNodes.slice(0, MAX_MAP_LABELS).map((node) => node.id)),
    [priorityLabelNodes],
  );

  function shouldShowFallbackNodeLabel(node: NodeDTO, index: number): boolean {
    return index >= 0 && fallbackLabelPriorityIds.has(node.id);
  }

  // OpenStreetMap has its own light and dark style, so the map is rebuilt when the theme
  // changes; the outline is recoloured in place (below).
  const basemapStyleKey = `${mapTileProvider.id}:${mapTileProvider.styleUrl ? effectiveTheme : "any"}`;
  const lastViewRef = useRef<{ center: [number, number]; zoom: number } | null>(
    compact ? null : remembered.camera,
  );

  useMapInstance({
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
  });

  const { intensityData, intensityMax, intensityPalette } = useIntensityLayers({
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
  });

  useOverlayBlockers({
    mapRef,
    mapReady,
    overlaySelector: OVERLAY_SELECTOR,
  });

  // OpenStreetMap names places in the app language where OSM holds the name (Chinese or
  // English), else in Latin script: a Chinese desk reads 荷兰, not Nederland. Chinese prefers
  // name:zh-Hans and never shows a joined "simplified/traditional" string (basemapLabels.ts).
  useEffect(() => {
    const apply = (language: string) => {
      const map = mapRef.current;
      if (!map || !mapReady || !mapTileProvider.styleUrl) return;
      if (!basemapSymbolIdsRef.current.length) {
        basemapSymbolIdsRef.current = (map.getStyle().layers ?? [])
          .filter((layer) => layer.type === "symbol" && JSON.stringify(layer.layout?.["text-field"] ?? "").includes("name"))
          .map((layer) => layer.id);
      }
      for (const id of basemapSymbolIdsRef.current) {
        if (!map.getLayer(id)) continue;
        map.setLayoutProperty(id, "text-field", basemapNameExpression(language) as never);
      }
    };
    apply(i18n.language);
    i18n.on("languageChanged", apply);
    return () => {
      i18n.off("languageChanged", apply);
    };
  }, [mapReady]);

  useNetworkBaseLayers({
    mapRef,
    mapReady,
    effectiveTheme,
    mapTileProvider,
    mapColors,
    view,
    showContextRoutes,
    filteredNodes,
    verifiedPipelineLines,
    indicativeRouteLines,
    matteringLineIds,
    highlightedRouteSegmentFeatures,
    toMapCoordinates,
    routeLineColor,
    linkLineColor,
    propertyText,
    metadataString,
    focusOn,
    borderCardRef,
    selectForRef,
    setSelection,
    onInspectNode,
    t,
  });

  const selectOpportunityRef = useRef(onSelectOpportunity);
  selectOpportunityRef.current = onSelectOpportunity;
  const opportunityHoverRef = useRef<OpportunityHoverHtml | undefined>(undefined);
  opportunityHoverRef.current = (id) => {
    const card = opportunityHover?.(id);
    return card ? opportunityHoverHtml(card, escapeHtml) : null;
  };

  useBookFlowLayers({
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
    bookFlowOpacity: VIEW_EMPHASIS[view]["book-flow-lines"] as number,
    toMapCoordinates,
    selectOpportunityRef,
    opportunityHoverRef,
    onSelectContractLine,
  });

  useBookOpportunityLayers({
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
  });

  // Live situation layers: facilities, metering flows, own cargoes & third-party market AIS
  // vessels, regas slots, contracts, and outages.
  const situationRef = useRef<MapSituationDTO | null>(situation);
  situationRef.current = situation;
  useSituationLayers({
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
    verifiedPipelineCount: verifiedPipelineLines.length,
    hoverLayers: SITUATION_HOVER_LAYERS,
    toMapCoordinates,
    frameCargo,
    focusOn,
    escapeHtml,
    selectForRef,
    setSelection,
    t,
  });

  useSelectionLayer({
    mapRef,
    mapReady,
    effectiveTheme,
    mapTileProviderId: mapTileProvider.id,
    view,
    viewEmphasis: VIEW_EMPHASIS,
    selection,
    replayActive: Boolean(replay),
    situation,
    sites,
    nodes,
    edges,
    facilities,
    nodeLookup,
    verifiedPipelineLines,
    bookEmphasis,
    toMapCoordinates,
    t,
  });

  useReplayLayer({
    mapRef,
    mapReady,
    effectiveTheme,
    replay: replay ?? null,
    toMapCoordinates,
  });

  // Focus requested from outside (the book list): select it and bring it into view.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady || !focus) return;
    if (focus.path && focus.path.length > 1) {
      const projected = focus.path.map(([lon, lat]) => toMapCoordinates(lon, lat));
      const lons = projected.map((point) => point[0]);
      const lats = projected.map((point) => point[1]);
      map.fitBounds(
        [[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]],
        { padding: 80, maxZoom: 7, ...cameraMotion() },
      );
      return;
    }
    if (focus.cargoId) {
      const cargo = situationRef.current?.cargoes.find((item) => item.cargo_id === focus.cargoId);
      setSelection({ kind: "cargo", id: focus.cargoId });
      frameCargo(map, cargo, toMapCoordinates);
      return;
    }
    if (focus.refId) {
      const next = selectForRef.current(focus.refId);
      if (next) setSelection(next);
      const node = nodes.find((item) => item.id === focus.refId);
      const facility = facilities.find((item) => item.id === focus.refId);
      const place = node ?? facility;
      if (place && place.lon != null && place.lat != null) {
        focusOn(map, toMapCoordinates(place.lon, place.lat), 7);
        return;
      }
    }
    if (focus.at) focusOn(map, toMapCoordinates(focus.at[0], focus.at[1]), 7);
    // Only a new request moves the map; data refreshes do not.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focus?.nonce, mapReady]);

  // The visible area, for a page list that follows the map.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return undefined;
    const report = () => {
      const bounds = map.getBounds();
      viewChangeRef.current?.({ west: bounds.getWest(), south: bounds.getSouth(), east: bounds.getEast(), north: bounds.getNorth() });
    };
    report();
    map.on("moveend", report);
    return () => {
      map.off("moveend", report);
    };
  }, [mapReady]);

  // A quiet ring where a hovered list row is: a hint, not a selection.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady || !hoverAt) return undefined;
    const element = document.createElement("div");
    element.className = "map-hover-ring";
    element.setAttribute("aria-hidden", "true");
    const ring = new Marker({ element }).setLngLat(toMapCoordinates(hoverAt[0], hoverAt[1])).addTo(map);
    return () => {
      ring.remove();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hoverAt?.[0], hoverAt?.[1], mapReady]);

  // Motion rules (design system): nothing on the map loops continuously. Flows, voyages, and
  // disruption rings are drawn still so the desk map never burns idle GPU/CPU.

  const corridorHoverRef = useRef<OpportunityHoverHtml | undefined>(undefined);
  corridorHoverRef.current = (id) => {
    const corridor = corridors.find((item) => item.id === id);
    if (!corridor) return null;
    try {
      return corridorHoverHtml(corridorHoverCard(corridor, t), escapeHtml);
    } catch {
      // A payload missing a field still gets its name, never a silent card.
      return `<div class="node-popup situation-card map-corridor-hover" data-corridor-hover><strong>${escapeHtml(corridor.name)}</strong></div>`;
    }
  };
  const corridorDrawn = useMemo(() => corridorLines(corridors, t), [corridors, t]);
  useSupplyCorridorLayers({
    mapRef,
    mapReady,
    activeLayers,
    effectiveTheme,
    corridorDrawn,
    toMapCoordinates,
    onSelectCorridor,
    labelFont: labelFont(mapTileProvider.id),
    corridorHoverRef,
  });
  const extraLabels = useMemo<MapLabel[]>(
    () => extraMapLabels({ activeLayers, bookFlows, bookOpportunities, bookProposals, corridorDrawn, corridors, intensity, intensityData, labelZoom, nodes, view, t }),
    [activeLayers, bookFlows, bookOpportunities, bookProposals, corridorDrawn, corridors, intensity, intensityData, labelZoom, nodes, view],
  );
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    const palette = situationPalette(effectiveTheme, pnlConvention);
    const { strong, muted } = labelColours(effectiveTheme);
    const labels = mapLabels({
      nodes: filteredNodes,
      activeLayers,
      situation,
      marketRows,
      facilities,
      zoom: labelZoom,
      nowMs: Date.now(),
      t,
      outageIds,
      extra: extraLabels,
    });
    const regular = labelFont(mapTileProvider.id);
    const bold = labelFont(mapTileProvider.id, "bold");
    if (upsertSource(map, "map-labels", labelFeatures(labels, toMapCoordinates))) {
      map.addLayer({
        id: "map-labels",
        type: "symbol",
        source: "map-labels",
        layout: {
          "text-field": [
            "format",
            ["get", "text"], { "text-font": ["match", ["get", "tone"], "hub", ["literal", bold], ["literal", regular]] },
            ["get", "price"], { "text-font": ["literal", bold] },
            ["get", "sim"], { "font-scale": 0.8, "text-font": ["literal", regular] },
          ] as never,
          "text-font": regular,
          "text-size": ["match", ["get", "tone"], "hub", 12.5, "own", 12, "opportunity", 12, 11] as never,
          // A label sits beside its point, on whichever side is free; if none is, it is dropped.
          "text-variable-anchor": ["left", "right", "top", "bottom"],
          "text-radial-offset": 0.8,
          "text-justify": "auto",
          "text-max-width": 28,
          "text-padding": 3,
          "text-allow-overlap": false,
          "text-ignore-placement": false,
          "symbol-sort-key": ["get", "rank"],
        },
        paint: {
          "text-color": ["match", ["get", "tone"], "own", palette.own, "hub", strong, "outage", palette.outageActive, "opportunity", palette.opportunity, muted] as never,
          "text-halo-color": palette.halo,
          "text-halo-width": 1.4,
        },
      });
      map.on("click", "map-labels", (event) => {
        const action = String(event.features?.[0]?.properties?.action ?? "");
        if (action.startsWith("opportunity:")) selectOpportunityRef.current?.(action.slice("opportunity:".length));
      });
    } else {
      map.setPaintProperty("map-labels", "text-color", ["match", ["get", "tone"], "own", palette.own, "hub", strong, "outage", palette.outageActive, "opportunity", palette.opportunity, muted] as never);
      map.setPaintProperty("map-labels", "text-halo-color", palette.halo);
    }
    // Names above every line and mark drawn since (the scene, the selection).
    map.moveLayer("map-labels");
    if (map.getLayer("selection-labels")) map.moveLayer("selection-labels");
    // The overlays' blockers stay topmost, so names keep clear of the HTML over the map.
    if (map.getLayer("overlay-blockers")) map.moveLayer("overlay-blockers");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeLayers, effectiveTheme, extraLabels, facilities, filteredNodes, labelZoom, mapReady, marketRows, outageIds, pnlConvention, situation, t]);

  // Overview tier: no per-country cards over the map (they collided with labels and each
  // other); the outage list groups by zone, and a click on the map selects what is there.

  /** Frame everything the firm holds: contracts, own cargoes and held slots. */
  function fitOurPositions() {
    const map = mapRef.current;
    if (!map || !situation) return;
    // The book list covers the left of the map in the book view. On a phone the padding is
    // scaled to the map: padding wider than the map leaves MapLibre no camera, and fitBounds
    // then throws (the book view went blank at phone width).
    const wanted = view === "book" ? { top: 90, bottom: 90, left: 340, right: 80 } : { top: 80, bottom: 80, left: 80, right: 80 };
    const { clientWidth: width, clientHeight: height } = map.getContainer();
    const scaleX = Math.min(1, (width * 0.6) / (wanted.left + wanted.right));
    const scaleY = Math.min(1, (height * 0.6) / (wanted.top + wanted.bottom));
    const padding = {
      top: Math.round(wanted.top * scaleY),
      bottom: Math.round(wanted.bottom * scaleY),
      left: Math.round(wanted.left * scaleX),
      right: Math.round(wanted.right * scaleX),
    };
    const points: Array<[number, number]> = [
      ...situation.contracts.map((item) => [item.location.lon, item.location.lat] as [number, number]),
      ...situation.regas_slots.map((item) => [item.location.lon, item.location.lat] as [number, number]),
      ...situation.cargoes.filter((item) => item.own && item.status !== "delivered" && item.status !== "ballast").flatMap((item) =>
        [item.position, item.destination].filter(Boolean).map((at) => [at!.lon, at!.lat] as [number, number])),
    ].map(([lon, lat]) => toMapCoordinates(lon, lat));
    if (!points.length) return;
    const lons = points.map(([lon]) => lon);
    const lats = points.map(([, lat]) => lat);
    map.fitBounds(
      [[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]],
      { padding, maxZoom: 7, duration: prefersReducedMotion() ? 0 : 900 },
    );
  }
  const fitOurPositionsRef = useRef(fitOurPositions);
  fitOurPositionsRef.current = fitOurPositions;

  // The first view is our footprint (owner review 2026-11-26): the map opens framed on what we
  // hold (contracts, slots, our cargoes and where they are going), once, unless the person had
  // a view of their own to come back to. Switching to the book frames the book, once per switch.
  const framedBookRef = useRef(false);
  const framedFootprintRef = useRef(compact || remembered.camera !== null);
  useEffect(() => {
    if (!mapReady || !situation) return;
    if (view !== "book") {
      framedBookRef.current = false;
      if (framedFootprintRef.current) return;
      framedFootprintRef.current = true;
      fitOurPositionsRef.current();
      return;
    }
    if (framedBookRef.current) return;
    framedBookRef.current = true;
    framedFootprintRef.current = true;
    fitOurPositionsRef.current();
  }, [mapReady, situation, view]);

  // MAP-1: terminal and storage columns, directional flows, voyages with estimated positions. Its
  // layers are added after the map's own (this hook's effects run after the ones above).
  // The stored gas day the flows show is chosen in the toolbar while flows are drawn (the page
  // holds it), never as a bar over the map's bottom edge.
  const flowDays = useMemo(() => flowDayOptions(situation), [situation]);
  // A stored day that has left the window falls back to the latest.
  const shownFlowDay = flowDay !== null && flowDays.includes(flowDay) ? flowDay : null;
  const sceneProject = useCallback(
    (lon: number, lat: number): [number, number] => transformCoordinate(mapTileProvider.id, lon, lat),
    [mapTileProvider.id],
  );
  const scene = useMapScene({
    map: mapRef.current,
    ready: mapReady,
    enabled: !compact,
    situation,
    nodes,
    edges,
    theme: effectiveTheme,
    flowColour: SITUATION_COLOURS[effectiveTheme].flow,
    project: sceneProject,
    flowDay: shownFlowDay,
    activeLayers,
    t: t as (key: string, options?: Record<string, unknown>) => string,
    onSelectRef: (refId) => {
      const next = selectForRef.current(refId);
      if (next) setSelection(next);
      // A clicked site point brings its site in, as a clicked dot does.
      const map = mapRef.current;
      const node = nodes.find((item) => item.id === refId);
      if (map && node) focusOn(map, toMapCoordinates(node.lon, node.lat), Math.max(map.getZoom(), 7));
    },
  });

  // Everything the map can locate, for the finder. Positions come from the same sources
  // as the layers, so the finder never lands somewhere the map would not draw.
  const finderPlaces = useMemo<MapFinderPlace[]>(
    () => finderPlacesFor({ filteredNodes, activeLayers, facilities, situation, t }),
    [activeLayers, facilities, filteredNodes, situation, t],
  );

  function flyToPlace(place: MapFinderPlace) {
    const map = mapRef.current;
    if (!map) return;
    const at = toMapCoordinates(place.lon, place.lat);
    const cargo = place.cargoId ? situationRef.current?.cargoes.find((item) => item.cargo_id === place.cargoId) : undefined;
    if (!frameCargo(map, cargo, toMapCoordinates)) focusOn(map, at, place.zoom);
    // A short-lived pin marks the spot the map flew to.
    const element = document.createElement("div");
    element.className = "map-finder-pin";
    element.setAttribute("aria-hidden", "true");
    const pin = new Marker({ element }).setLngLat(at).addTo(map);
    window.setTimeout(() => pin.remove(), 4000);
    // A vessel opens its card (name, status, voyage, ETA, cargo, and its terminal's send-out).
    if (place.cargoId) setSelection({ kind: "cargo", id: place.cargoId });
  }

  function project(lon: number, lat: number): [number, number] {
    const x = ((lon + 12) / 47) * 1000;
    const y = ((63 - lat) / 29) * 620;
    return [Math.max(0, Math.min(1000, x)), Math.max(0, Math.min(620, y))];
  }

  return (
    <div
      className="gas-map"
      aria-label={t("map.gas_network_map")}
      // Read by scripts/uat/map_sync_measure.mjs: when the map drew, and the situation it shows.
      data-map-ready={mapReady ? "true" : undefined}
      data-map-situation-as-of={situation?.as_of_utc ?? undefined}
    >
      <div ref={containerRef} className="maplibre-canvas" />
      {mapReady && !compact && (
        <MapFinder places={finderPlaces} onPick={flyToPlace} t={t} collapsible={phoneWidth} />
      )}
      {/* Not at phone width: the network sheet covers the map's foot there, so the scene
          controls would sit under it, drawn but out of reach (browser acceptance, 390 px). */}
      {mapReady && !compact && !phoneWidth && (
        <MapSceneControls
          t={t as (key: string, options?: Record<string, unknown>) => string}
          activeLayers={activeLayers}
          onFitPositions={
            situation && (situation.contracts.length > 0 || situation.regas_slots.length > 0 || situation.cargoes.some((item) => item.own))
              ? fitOurPositions
              : undefined
          }
          keyExtra={keyExtra}
        />
      )}
      {/* Under the finder, one column of what the map says about itself: the offline notice and
          the intensity legend. Nothing in the bottom band, which is the attribution's. */}
      {(showingOfflineOutline || (mapReady && intensity && intensityData)) && !mapStartError && (
        <div className="map-top-left-stack">
          {showingOfflineOutline && (
            // OpenStreetMap could not be reached (offline, a proxy): the coastline outline stands in.
            <p className="map-basemap-state is-fallback" role="status">
              <strong>{t("map.basemap.offline")}</strong>
            </p>
          )}
          {mapReady && intensity && intensityData && (() => {
            // The metric's legend: what size and colour mean, the largest figure and its unit, the
            // scale, the gas day; or that the metric holds nothing for the day.
            const data = intensity === "flow" ? intensityData.borders : intensityData.points;
            const days = [...new Set(data.map((item) => item.gasDay).filter(Boolean))].sort();
            const swatch = (colour: string, label: string) => (
              <span className="map-intensity-swatch"><i style={{ background: colour }} aria-hidden="true" />{label}</span>
            );
            return (
              <div className="map-intensity-legend" role="note" aria-label={t("map.intensity.legend")}>
                <strong>{t(`map.intensity.metric.${intensity}`)}</strong>
                {data.length === 0 ? (
                  <span>{t("map.intensity.no_data")}</span>
                ) : (
                  <>
                    <span>
                      {t(`map.intensity.size.${intensity}`, { max: Math.round(intensityMax).toLocaleString("en-GB") })}
                    </span>
                    <span className="map-intensity-swatches">
                      {intensity === "outage" && swatch(intensityPalette.outage, t("map.intensity.colour.outage"))}
                      {intensity === "utilisation" && intensityPalette.ramp.map((colour, index) => (
                        <span key={colour} className="map-intensity-swatch"><i style={{ background: colour }} aria-hidden="true" />{t(`map.intensity.band.${index}`)}</span>
                      ))}
                      {(intensity === "flow" || intensity === "storage") && (
                        <>
                          {swatch(intensityPalette.into, t(intensity === "storage" ? "map.intensity.colour.into_grid" : "map.intensity.colour.entry"))}
                          {swatch(intensityPalette.out, t(intensity === "storage" ? "map.intensity.colour.out_of_grid" : "map.intensity.colour.exit"))}
                        </>
                      )}
                    </span>
                    {days.length > 0 && <small>{t("map.intensity.gas_day", { day: days.length === 1 ? days[0] : `${days[0]} – ${days[days.length - 1]}` })}</small>}
                  </>
                )}
              </div>
            );
          })()}
        </div>
      )}
      {selection && detailCard && (
        <MapDetailPanel
          selection={selection}
          sites={sites}
          edges={edges}
          situation={situation}
          marketRows={marketRows}
          nodes={nodes}
          onClose={() => setSelection(null)}
          onInspect={onInspectNode}
          onSelect={setSelection}
          t={t as (key: string, options?: Record<string, unknown>) => string}
        />
      )}
      {mapStartError && !mapStartErrorDismissed && (
        <p className="map-basemap-state is-unavailable" role="alert">
          <strong>{t("map.start_failed.title")}</strong>
          <small>{t("map.start_failed.body")}</small>
          <button
            type="button"
            className="map-basemap-dismiss"
            onClick={() => setMapStartErrorDismissed(true)}
            aria-label={t("map.start_failed.dismiss")}
            title={t("map.start_failed.dismiss")}
          >
            <Icon name="close" size="xs" />
          </button>
        </p>
      )}
      {!mapReady && (
      <svg className="fallback-network-map" viewBox="0 0 1000 620" role="presentation">
        <path
          className="fallback-landmass"
          d="M100 180 C150 120 235 100 320 120 C390 80 505 90 610 135 C750 135 865 210 900 330 C850 455 720 520 560 500 C440 570 300 540 220 465 C105 445 60 340 100 180 Z"
        />
        {[-5, 5, 15, 25].map((lon) => {
          const [x] = project(lon, 50);
          return <line key={`lon-${lon}`} className="fallback-grid" x1={x} x2={x} y1={30} y2={590} />;
        })}
        {[40, 45, 50, 55, 60].map((lat) => {
          const [, y] = project(5, lat);
          return <line key={`lat-${lat}`} className="fallback-grid" x1={35} x2={960} y1={y} y2={y} />;
        })}
        {visibleLines.map((line) => {
          const metadata = line.edge?.metadata_json ?? {};
          const capacity = Number(metadata.capacity_mwh_d ?? metadata.firm_capacity_mwh_d ?? 0);
          const flow = Number(metadata.live_physical_flow_mwh_d ?? 0);
          const utilization = Number(metadata.utilization_pct ?? (capacity > 0 ? flow / capacity : 0));
          const pressureClass = utilization >= 0.75 ? " hot" : utilization >= 0.5 ? " warm" : "";
          const indicativeClass = line.displayKind === "indicative_route" ? " route indicative-route" : " verified";
          return (
            <polyline
              key={line.id}
              className={`fallback-edge${indicativeClass}${pressureClass}`}
              points={line.geometryCoordinates.map(([lon, lat]) => project(lon, lat).join(",")).join(" ")}
              fill="none"
            />
          );
        })}
        {highlightedRoutePoints && routeSegmentsForHighlight.length > 0 && (() => {
          const pnlText = highlightedRoutePoints.pnlGbp === null
            ? ""
            : `GBP ${Math.round(highlightedRoutePoints.pnlGbp).toLocaleString()}`;
          const segmentPoints = routeSegmentsForHighlight.map((line) => {
            const projected = line.geometryCoordinates.map(([lon, lat]) => project(lon, lat));
            return { line, projected };
          });
          const labelSegment = segmentPoints[Math.floor(segmentPoints.length / 2)];
          const labelPoint = labelSegment.projected[Math.floor(labelSegment.projected.length / 2)];
          const labelX = labelPoint[0] + 12;
          const labelY = labelPoint[1] - 12;
          const highlightClass = highlightedRouteIsVerified
            ? "verified-highlight"
            : `indicative-highlight ${routeGeometryStateClass(highlightedRoutePoints.routeGeometryState)}`;
          return (
            <g className={`fallback-flow segmented ${highlightClass}`} aria-hidden="true">
              <desc>{geometryWarning}</desc>
              {segmentPoints.map(({ line, projected }) => (
                <g key={`highlighted-fallback-segment-${line.id}`}>
                  <polyline
                    className="fallback-flow-shadow"
                    points={projected.map(([x, y]) => `${x},${y}`).join(" ")}
                    fill="none"
                  />
                  <polyline
                    className="fallback-flow-segment"
                    points={projected.map(([x, y]) => `${x},${y}`).join(" ")}
                    fill="none"
                  />
                </g>
              ))}
              <text className="fallback-flow-label" x={labelX} y={labelY}>
                {highlightedRoutePoints.label}
              </text>
              {pnlText && (
                <text className="fallback-flow-value" x={labelX} y={labelY + 18}>
                  {pnlText}
                </text>
              )}
            </g>
          );
        })()}
        {filteredNodes.map((node, index) => {
          const [x, y] = project(node.lon, node.lat);
          const metadata = node.metadata_json ?? {};
          const label = fallbackNodeLabel(node);
          const coordinateQuality = propertyText(metadata.coordinate_quality, node.data_quality ?? "unknown");
          return (
            <g key={node.id} className={`fallback-node ${node.node_type} ${coordinateQuality === "display_approximation" ? "approximate" : "official"}`}>
              <circle cx={x} cy={y} r={node.node_type === "hub" ? 7 : node.node_type === "lng" ? 6 : 4.8} />
              {shouldShowFallbackNodeLabel(node, index) && (
                <text className="fallback-node-label priority" x={x + 9} y={y - 8}>{label}</text>
              )}
            </g>
          );
        })}
        {filteredNodes.length === 0 && (
          <text className="fallback-empty" x="500" y="310" textAnchor="middle">
            {t("map.loading_network_layers")}
          </text>
        )}
      </svg>
      )}
    </div>
  );
}
