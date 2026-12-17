/** The network map's props, view emphasis, colours and the pure helpers its parts share (see GasNetworkMap.tsx). */

import { type ReactNode } from "react";
import { Map as MapLibreMap } from "maplibre-gl";
import type { ExpressionSpecification } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import {
  EdgeDTO,
  FacilityDTO,
  MapCargoDTO,
  MapSituationDTO,
  NodeDTO,
  RouteEligibilityDTO,
  type SupplyCorridorDTO,
} from "@/api/client";
import { type NetworkHighlightedRoute } from "@/app/networkMapLines";
import { type DisruptionMark, type ProposalLine } from "@/app/mapBookRelevance";
import { cameraMotion, prefersReducedMotion } from "@/app/mapMotion";
import { type OpportunityHoverCard } from "@/app/mapOpportunityHover";
import { type BookFlowLine } from "@/app/mapLineGeometry";
import type { RouteGeometryState } from "@/app/resourcePoolMapPaths";
import { type MapSelection } from "@/app/mapSelection";
import { type IntensityDatum, type IntensityMetric } from "@/app/mapIntensity";


export type Translate = (key: string, options?: Record<string, unknown>) => string;

export interface GasNetworkMapProps {
  nodes: NodeDTO[];
  edges: EdgeDTO[];
  routes: RouteEligibilityDTO[];
  themeMode: "light" | "dark" | "system";
  activeLayers: string[];
  searchTerm: string;
  t: Translate;
  highlightedRoute?: NetworkHighlightedRoute;
  /** Routes the decision's allocations flow on (by route and pipeline segment): drawn bright. */
  routesInUse?: { routeIds: string[]; edgeIds: string[] };
  /**
   * Hand a clicked node to the canonical Inspector. Omitted where the page's composition
   * does not declare `network-node` as an inspectable subject, so no surface promises
   * detail it has no contract for.
   */
  onInspectNode?: (nodeId: string, label: string) => void;
  /** Live situation (outages, flows, own positions) from `/api/portfolio/map-situation`. */
  situation?: MapSituationDTO | null;
  /** Located infrastructure (platforms, storage, plants) from the reference facilities. */
  facilities?: FacilityDTO[];
  /**
   * "network": infrastructure is quiet context (small muted points, faint lines) under the
   * live situation. "book": the firm's own deals carry the picture and the network steps
   * further back. Either way everything stays clickable.
   */
  view?: "network" | "book";
  /** A completed deal being replayed: the whole path faint, the part sailed so far and the vessel. */
  replay?: { path: Array<[number, number]>; sailed: Array<[number, number]>; at: [number, number]; label: string } | null;
  /**
   * A preview (the Market overview's mini-map): no place finder and no zoom-tier card, which
   * would cover most of a small map; the full map is one click away (#12).
   */
  compact?: boolean;
  /**
   * Select and fly to a place or a cargo from outside the map (the book list, the Network
   * panel); `nonce` re-fires it. `at` (longitude, latitude) flies there when the item names no
   * network point or facility of its own.
   */
  focus?: {
    refId?: string | null;
    cargoId?: string;
    at?: [number, number] | null;
    /** A path to frame (an opportunity's): the map fits it in view. */
    path?: Array<[number, number]> | null;
    nonce: number;
  } | null;
  /**
   * The selection, when the page holds it (the Network panel lists what the selected object
   * relates to). Omitted, the map keeps its own. Either way every change is reported through
   * `onSelectionChange`.
   */
  selection?: MapSelection | null;
  onSelectionChange?: (selection: MapSelection | null) => void;
  /** false: the page shows the selected object's card (the Network panel), not the map. */
  detailCard?: boolean;
  /** The visible area after each move, in longitude and latitude (the panel's "Follow map"). */
  onViewChange?: (bounds: { west: number; south: number; east: number; north: number }) => void;
  /** A quiet ring where a hovered list row is (longitude, latitude); null for none. */
  hoverAt?: [number, number] | null;
  /**
   * The book's allocated flows, one per origin and destination (see mapLineGeometry.ts):
   * width by volume, the volume at the destination, one arrowhead for direction.
   */
  bookFlows?: BookFlowLine[];
  /**
   * The "Our book" view's emphasis (design basis 2, J.5; see app/mapBookRelevance.ts): node ids
   * that are ours (full), on a reachable path (medium); everything else dims in the book view.
   */
  bookEmphasis?: { ours: ReadonlySet<string>; reachable: ReadonlySet<string> };
  /** Paths to reachable neighbouring market areas, drawn at medium emphasis in the book view. */
  bookReachable?: Array<{ id: string; toHub: string; coordinates: Array<[number, number]> }>;
  /**
   * The caller's opportunity paths in the book view (app/mapBookRelevance.ts): actionable ones
   * pop out with their headline on the far hub, a watch-state one is a thin outline.
   */
  bookOpportunities?: Array<{
    id: string;
    opportunityId: string;
    emphasis: "pop" | "outline";
    coordinates: Array<[number, number]>;
    labelAt: [number, number];
    label: string;
  }>;
  /** Selecting an opportunity path or its label opens the opportunity. */
  onSelectOpportunity?: (opportunityId: string) => void;
  /**
   * What hovering an opportunity's line says (title, state, figure, window; app/mapOpportunityHover.ts),
   * for the opportunity id the line carries; null when there is nothing to say.
   */
  opportunityHover?: (opportunityId: string) => OpportunityHoverCard | null;
  /**
   * Disruptions touching the book (book view): a quiet mark each; one active and touching our
   * contracts pulses slowly (a ring, no pulse, under reduced motion). Selecting opens it.
   */
  bookDisruptions?: DisruptionMark[];
  onSelectDisruption?: (eventId: string) => void;
  /**
   * Re-route and locational alternatives (book view): the current way dimmed, the proposed
   * one highlighted with its benefit on the line, drawn in once when `drawInKey` changes.
   */
  bookProposals?: ProposalLine[];
  drawInKey?: string | number | null;
  /** Selecting a contract's path (its done or to-go part) opens its window. */
  onSelectContractLine?: (lineId: string) => void;
  /** Callouts anchored on the map: what, until when, how much of ours, progress. */
  callouts?: MapCallout[];
  /** The page's own key lines, shown first in the map's one key. */
  keyExtra?: ReactNode;
  /** The stored gas day the flows show (null: each point's latest closed day); the page's toolbar picks it. */
  flowDay?: string | null;
  /** The intensity view's metric (the Layers menu), or null for the flat map. */
  intensity?: IntensityMetric | null;
  /** A clicked intensity column: its figure, unit, gas day and source go to the side panel. */
  onSelectIntensity?: (pick: { metric: IntensityMetric; datum: IntensityDatum }) => void;
  /** Europe's import supply corridors (the "Supply corridors" layer). */
  corridors?: SupplyCorridorDTO[];
  /** A clicked corridor: its facts go to the side panel. */
  onSelectCorridor?: (corridorId: string) => void;
}

/** A callout on the map: a title, short lines and an optional progress bar (0..1). */
export interface MapCallout {
  id: string;
  at: [number, number];
  title: string;
  lines: string[];
  progress?: number | null;
  tone: "alert" | "own" | "opportunity";
}

/**
 * How strongly the reference layers draw in each view. The network is the stage, not the
 * subject: points are small and muted and lines faint, so the live situation and the firm's
 * own positions read first. Layers not listed keep their own opacity.
 */
export const VIEW_EMPHASIS: Record<"network" | "book", Record<string, unknown>> = {
  network: {
    "nodes-circle": ["case", ["==", ["get", "node_type"], "hub"], 0.85, 0.5],
    "node-clusters": 0.45,
    // Context routes dimmed; a route the book uses at full strength. Lines stay quieter
    // than the points they join.
    "verified-pipeline-lines": ["case", ["==", ["get", "matters"], true], 0.95, 0.32],
    "network-link-lines": ["case", ["==", ["get", "matters"], true], 0.95, 0.85],
    "adjacency-points": 0.9,
    "indicative-route-lines": ["case", ["==", ["get", "matters"], true], 0.9, 0.24],
    "book-flow-lines": 0.85,
    "situation-facilities": 0.55,
  },
  book: {
    "nodes-circle": ["case", ["==", ["get", "node_type"], "hub"], 0.55, 0.22],
    "node-clusters": 0.2,
    "verified-pipeline-lines": ["case", ["==", ["get", "matters"], true], 0.95, 0.12],
    "network-link-lines": ["case", ["==", ["get", "matters"], true], 0.9, 0.3],
    "adjacency-points": 0.35,
    "indicative-route-lines": ["case", ["==", ["get", "matters"], true], 0.9, 0.12],
    "book-flow-lines": 0.95,
    "situation-facilities": 0.2,
  },
};

/** Context pipelines in the neutral edge colour, routes the book uses in the route colour. */
export function routeLineColor(colors: { edge: string; route: string }): ExpressionSpecification {
  return ["case", ["==", ["get", "matters"], true], colors.route, colors.edge];
}

/** Connections between market areas in the link colour; one the book uses in the route colour. */
export function linkLineColor(colors: { link: string; route: string }): ExpressionSpecification {
  return ["case", ["==", ["get", "matters"], true], colors.route, colors.link];
}

/** The HTML overlays drawn over the map canvas; names keep clear of them (see the blockers). */
export const OVERLAY_SELECTOR = [
  ".map-finder",
  ".map-finder-toggle",
  ".map-control-stack",
  ".maplibregl-ctrl-top-right .maplibregl-ctrl",
  ".maplibregl-ctrl-bottom-left .maplibregl-ctrl",
  ".map-basemap-state",
  ".map-scene-key",
  ".map-intensity-legend",
].join(", ");

export const SITUATION_HOVER_LAYERS = [
  "situation-outages",
  "situation-contracts",
  "situation-regas",
  "situation-cargo-positions",
  "situation-flows",
  "situation-facilities",
] as const;

/**
 * Frame our cargo: the vessel and the terminal it is going to in one view, so "where is it and
 * how far to go" reads at a glance; the vessel alone when no destination is located.
 */
export function frameCargo(map: MapLibreMap, cargo: MapCargoDTO | undefined, project: (lon: number, lat: number) => [number, number]): boolean {
  const at = cargo?.position ?? cargo?.origin ?? cargo?.destination;
  if (!cargo || !at) return false;
  const points = [at, cargo.destination].filter(Boolean).map((place) => project(place!.lon, place!.lat));
  if (points.length < 2 || (points[0][0] === points[1][0] && points[0][1] === points[1][1])) {
    focusOn(map, points[0], Math.max(map.getZoom(), 5));
    return true;
  }
  const { clientWidth: width, clientHeight: height } = map.getContainer();
  const pad = Math.max(24, Math.min(90, Math.round(Math.min(width, height) * 0.15)));
  map.fitBounds(
    [[Math.min(points[0][0], points[1][0]), Math.min(points[0][1], points[1][1])], [Math.max(points[0][0], points[1][0]), Math.max(points[0][1], points[1][1])]],
    { padding: pad, maxZoom: 7, ...(prefersReducedMotion() ? { duration: 0 } : cameraMotion()) },
  );
  return true;
}

export function focusOn(map: MapLibreMap, center: [number, number], zoom: number): void {
  const target = { center, zoom: Math.min(zoom, map.getMaxZoom()) };
  if (prefersReducedMotion()) map.jumpTo(target);
  // The design system's map motion (--ds-duration-map, --ds-ease-out).
  else map.flyTo({ ...target, ...cameraMotion(), essential: false });
}

export function resolveEffectiveTheme(themeMode: GasNetworkMapProps["themeMode"]): "light" | "dark" {
  if (themeMode === "dark") return "dark";
  if (themeMode === "light") return "light";
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function propertyText(value: unknown, fallback = "n/a"): string {
  if (value === null || value === undefined || value === "") return fallback;
  return String(value);
}

export function metadataString(metadata: Record<string, unknown> | null | undefined, key: string, fallback = ""): string {
  const value = metadata?.[key];
  return typeof value === "string" && value.trim() ? value.trim() : fallback;
}

export function escapeHtml(value: unknown): string {
  return propertyText(value).replace(/[&<>"']/g, (char) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    "\"": "&quot;",
    "'": "&#39;",
  }[char] ?? char));
}

export function routeGeometryStateLabel(state: RouteGeometryState, t: Translate): string {
  if (state === "not_applicable_local_disposition") {
    return t("map.geometry_not_applicable_local_sale");
  }
  if (state === "surveyed_pipeline_route") return t("map.geometry_surveyed_pipeline");
  if (state === "source_derived_leg_sequence") return t("map.geometry_source_derived_sequence");
  if (state === "source_derived_corridor") return t("map.geometry_source_derived_corridor");
  return t("map.geometry_indicative_corridor");
}

export function routeGeometryStateClass(state: RouteGeometryState): string {
  if (state === "surveyed_pipeline_route") return "surveyed";
  if (state === "source_derived_leg_sequence") return "leg-sequence";
  if (state === "source_derived_corridor") return "corridor";
  return "corridor";
}

export const MAX_MAP_LABELS = 12;
export const MAJOR_HUB_PRIORITY = [
  "TTF",
  "NBP",
  "THE",
  "ZTP",
  "PEG",
  "PSV",
  "CEGH",
  "PVB",
  "VTP",
  "IBP",
];

/** The desk's short name for a point: its market code, else the name's own code part
 * ("ZTP (Zeebrugge Trading Point)" is ZTP, "VTP - Gas Exchange Point" VTP); the full name is
 * the label's tooltip. */
export function fallbackNodeLabel(node: NodeDTO): string {
  const metadata = node.metadata_json ?? {};
  const code = metadata.market_code;
  if (typeof code === "string" && code.trim()) return code.trim();
  const head = node.name.split(/\s+\(|\s+[-–]\s+/)[0].trim();
  // A generic code (VTP, VIP) names several places: it carries its country (VTP CZ, VTP SK).
  if (/^(VTP|VIP|PVB|VHP)$/i.test(head) && node.country) return `${head} ${node.country}`;
  return head.length > 14 ? `${head.slice(0, 13)}…` : head || node.name;
}

export function isSearchLabelMatch(node: NodeDTO, searchTerm: string): boolean {
  if (!searchTerm) return false;
  return [
    node.name,
    node.country,
    node.node_type,
    fallbackNodeLabel(node),
    node.source_system ?? "",
  ].some((value) => value.toLowerCase().includes(searchTerm));
}

/**
 * The full map's camera and selection outlive the component: leaving the Network page (a mode
 * switch unmounts it) and coming back restores them at once instead of starting over. The
 * Market overview's mini-map (``compact``) keeps its own.
 */
export const remembered: {
  camera: { center: [number, number]; zoom: number } | null;
  selection: MapSelection | null;
} = { camera: null, selection: null };
