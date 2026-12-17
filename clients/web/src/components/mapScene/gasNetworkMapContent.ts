/**
 * What the network map shows besides its layers: the border hover card, the label priority, the
 * extra labels and the finder's places, as pure functions of the map's inputs (see
 * GasNetworkMap.tsx).
 */

import { MapSituationDTO, NodeDTO } from "@/api/client";
import { type MapLabel } from "@/app/mapLabels";
import { corridorLabel } from "@/app/mapCorridors";
import { type MapFinderPlace } from "@/components/MapFinder";
import { BORDER_FLOWS_BELOW_ZOOM } from "@/app/mapIntensity";
import {
  MAJOR_HUB_PRIORITY,
  escapeHtml,
  fallbackNodeLabel,
  isSearchLabelMatch,
} from "@/components/mapScene/gasNetworkMapModel";
import type {
  EdgeDTO,
  FacilityDTO,
  SupplyCorridorDTO,
  TsoTariffDTO,
} from "@/api/client";
import type { BookFlowLine } from "@/app/mapLineGeometry";
import type { ProposalLine } from "@/app/mapBookRelevance";
import type { CorridorLine } from "@/app/mapCorridors";
import type { IntensityMetric } from "@/app/mapIntensity";
import type { Translate } from "@/components/mapScene/gasNetworkMapModel";
import { metadataString } from "@/components/mapScene/gasNetworkMapModel";
import { NO_ROUTES_MATTER, type RoutesThatMatter } from "@/app/routeEmphasis";
import type { RenderableNetworkLine } from "@/app/networkMapLines";
import type { IntensityLayerData } from "@/components/mapScene/useIntensityLayers";

/**
 * The hover card of a connection between market areas: the two sides, every point on that
 * border with its firm technical capacity, and whether the register holds its tariffs.
 */
export function borderCardHtml(
  props: Record<string, unknown>,
  {
    nodes,
    edges,
    tsoTariffs,
    t,
  }: {
    nodes: NodeDTO[];
    edges: EdgeDTO[];
    tsoTariffs: TsoTariffDTO[];
    t: Translate;
  },
): string {
  const byId = new globalThis.Map(nodes.map((node) => [node.id, node]));
  const nameOfKey = (key: string) =>
    key.startsWith("pipeline:")
      ? key.slice("pipeline:".length)
      : byId.get(`entsog-${key.toLowerCase()}`)?.name ?? key;
  const held = (pointKey: string) => tsoTariffs.filter((row) => row.point_id === pointKey).length;
  if (props.edge_type === "interconnector") {
    const from = byId.get(String(props.from_node_id))?.name ?? "";
    const to = byId.get(String(props.to_node_id))?.name ?? "";
    return `<div class="node-popup situation-card"><strong>${escapeHtml(props.name)}</strong>`
      + `<small>${escapeHtml(t("map.border.pipeline"))}: ${escapeHtml(from)} – ${escapeHtml(to)}</small></div>`;
  }
  let joins: string[] = [];
  try {
    joins = JSON.parse(String(props.joins ?? "[]"));
  } catch {
    joins = [];
  }
  const pair = JSON.stringify(joins);
  const points = new globalThis.Map<string, { name: string; capacity: number | null; drawn: boolean }>();
  for (const edge of edges) {
    const meta = edge.metadata_json ?? {};
    if (edge.edge_type !== "market_area_link" || JSON.stringify([...(Array.isArray(meta.joins) ? meta.joins : [])].sort()) !== pair) continue;
    const key = String(meta.point_key ?? "");
    const capacity = typeof meta.firm_technical_kwh_d === "number" ? meta.firm_technical_kwh_d : null;
    points.set(key, { name: byId.get(edge.from_node_id)?.name ?? key, capacity, drawn: meta.representative === true });
  }
  const rows = [...points.entries()]
    .sort((a, b) => Number(b[1].drawn) - Number(a[1].drawn) || (b[1].capacity ?? 0) - (a[1].capacity ?? 0))
    .map(([key, point]) => {
      const capacity = point.capacity !== null ? `${Math.round(point.capacity / 1e6).toLocaleString()} GWh/d` : t("map.border.capacity_unpublished");
      const tariffs = held(key) > 0 ? t("map.border.tariff_held") : t("map.border.tariff_not_held");
      return `<span><b>${escapeHtml(point.name)}</b><small>${escapeHtml(capacity)} · ${escapeHtml(tariffs)}</small></span>`;
    })
    .join("");
  const title = joins.map(nameOfKey).join(" – ");
  return `<div class="node-popup situation-card"><strong>${escapeHtml(title)}</strong>`
    + `<small>${escapeHtml(t("map.border.points", { count: points.size }))}</small>${rows}`
    // Drawn along the open reference trunk lines: the general direction, not a surveyed route.
    + (props.geometry_basis === "reference_pipeline_direction"
      ? `<small class="muted">${escapeHtml(t("map.border.drawn_along"))}</small>`
      : "")
    + "</div>";
}

/**
 * The nodes whose names the map labels first: the highlighted route's ends, search matches, the
 * major hubs, then hubs, terminals, interconnection points and the rest.
 */
export function priorityLabelNodesFor(
  {
    filteredNodes,
    highlightedRoutePoints,
    normalizedSearchTerm,
  }: {
    filteredNodes: NodeDTO[];
    highlightedRoutePoints: { from: NodeDTO; to: NodeDTO } | null;
    normalizedSearchTerm: string;
  },
): NodeDTO[] {
  const priorityNodes: NodeDTO[] = [];
  const priorityIds = new Set<string>();
  const visibleNodeIds = new Set(filteredNodes.map((node) => node.id));
  const addWithinBudget = (node: NodeDTO | undefined) => {
    if (
      !node ||
      !visibleNodeIds.has(node.id) ||
      priorityIds.has(node.id)
    ) return;
    priorityIds.add(node.id);
    priorityNodes.push(node);
  };

  if (highlightedRoutePoints) {
    addWithinBudget(highlightedRoutePoints.from);
    addWithinBudget(highlightedRoutePoints.to);
  }
  filteredNodes
    .filter((node) => isSearchLabelMatch(node, normalizedSearchTerm))
    .forEach(addWithinBudget);
  MAJOR_HUB_PRIORITY.forEach((marketCode) => addWithinBudget(
    filteredNodes.find((node) => fallbackNodeLabel(node).toUpperCase() === marketCode),
  ));
  filteredNodes.filter((node) => node.node_type === "hub").forEach(addWithinBudget);
  // Then terminals and interconnection points, then the rest: the label pass shows as many
  // as the zoom's budget allows, so names appear progressively as the view narrows.
  filteredNodes.filter((node) => node.node_type === "lng").forEach(addWithinBudget);
  filteredNodes.filter((node) => node.node_type === "interconnection").forEach(addWithinBudget);
  filteredNodes.forEach(addWithinBudget);
  return priorityNodes;
}

/**
 * The labels beyond node names: corridors at their landing, border flows at Europe zoom and, on
 * the book view, our positions, opportunities and proposals.
 */
export function extraMapLabels(
  {
    activeLayers,
    bookFlows,
    bookOpportunities,
    bookProposals,
    corridorDrawn,
    corridors,
    intensity,
    intensityData,
    labelZoom,
    nodes,
    view,
    t,
  }: {
    activeLayers: string[];
    bookFlows: BookFlowLine[];
    bookOpportunities: { labelAt: [number, number]; label: string; opportunityId: string }[];
    bookProposals: ProposalLine[];
    corridorDrawn: CorridorLine[];
    corridors: SupplyCorridorDTO[];
    intensity: IntensityMetric | null;
    intensityData: IntensityLayerData | null;
    labelZoom: number;
    nodes: NodeDTO[];
    view: "network" | "book";
    t: Translate;
  },
): MapLabel[] {
  const base = { price: "", sim: "", action: "" };
  // Each corridor names itself and its flow (or its status) at its landing.
  const lines = new globalThis.Map(corridorDrawn.map((line) => [line.id, line]));
  const corridorLabels: MapLabel[] = activeLayers.includes("corridors")
    ? corridors.flatMap((corridor) => {
        const line = lines.get(corridor.id);
        return line ? [{ ...base, at: line.landing, text: corridorLabel(corridor, t), rank: 2, tone: "point" as const }] : [];
      })
    : [];
  // Flow intensity at Europe zoom: each border's net figure at its middle.
  const byId = new globalThis.Map(nodes.map((node) => [node.id, node]));
  const borderLabels: MapLabel[] = intensity === "flow" && labelZoom < BORDER_FLOWS_BELOW_ZOOM
    ? (intensityData?.borders ?? []).flatMap((border) => {
        const from = byId.get(border.fromId);
        const to = byId.get(border.toId);
        return from && to
          ? [{ ...base, at: [(from.lon + to.lon) / 2, (from.lat + to.lat) / 2] as [number, number], text: `${Math.round(border.value).toLocaleString("en-GB")}`, rank: 2, tone: "point" as const }]
          : [];
      })
    : [];
  if (view !== "book") return [...corridorLabels, ...borderLabels];
  const out: MapLabel[] = [...corridorLabels, ...borderLabels];
  if (activeLayers.includes("positions")) {
    for (const flow of bookFlows) {
      const end = flow.coordinates[flow.coordinates.length - 1];
      if (end) out.push({ ...base, at: end, text: flow.label, rank: 0, tone: "own" });
    }
  }
  for (const line of bookOpportunities) {
    out.push({ ...base, at: line.labelAt, text: line.label, rank: 0, tone: "opportunity", action: `opportunity:${line.opportunityId}` });
  }
  for (const line of bookProposals) {
    out.push({ ...base, at: line.labelAt, text: line.label, rank: 0, tone: "opportunity", action: `opportunity:${line.opportunityId}` });
  }
  return out;
  // eslint-disable-next-line react-hooks/exhaustive-deps
}

/**
 * Everything the map can locate, for the finder, from the same sources as the layers, so the
 * finder never lands somewhere the map would not draw.
 */
export function finderPlacesFor(
  {
    filteredNodes,
    activeLayers,
    facilities,
    situation,
    t,
  }: {
    filteredNodes: NodeDTO[];
    activeLayers: string[];
    facilities: FacilityDTO[];
    situation: MapSituationDTO | null;
    t: Translate;
  },
): MapFinderPlace[] {
  // Only what the active layers draw, so the map never flies to something it hides.
  const places: MapFinderPlace[] = filteredNodes.map((node) => ({
    id: node.id,
    name: node.name,
    kind: t(`map.find.kind_${node.node_type === "hub" || node.node_type === "lng" || node.node_type === "interconnection" ? node.node_type : "point"}`),
    lon: node.lon,
    lat: node.lat,
    zoom: node.node_type === "hub" ? 6 : 7,
  }));
  for (const facility of activeLayers.includes("infrastructure") ? facilities : []) {
    places.push({
      id: facility.id,
      name: facility.name,
      kind: t(`map.situation.facility_${facility.facility_type}`),
      lon: facility.lon,
      lat: facility.lat,
      zoom: 9,
    });
  }
  // Our cargoes with our positions, market vessels with the vessels layer (as drawn).
  for (const cargo of situation?.cargoes ?? []) {
    if (!activeLayers.includes(cargo.own ? "cargoes" : "vessels")) continue;
    const at = cargo.position ?? cargo.origin ?? cargo.destination;
    if (at) {
      places.push({
        id: cargo.cargo_id,
        name: cargo.vessel_name,
        kind: t(cargo.own ? "map.situation.own_cargo" : "map.situation.market_cargo"),
        lon: at.lon,
        lat: at.lat,
        zoom: 7,
        cargoId: cargo.cargo_id,
      });
    }
  }
  return places;
}

/**
 * The routes that carry the book: an allocation's route, or a pipeline landing gas where the book has
 * a live contract, slot or cargo; those are drawn bright.
 */
export function routesThatMatter({
  nodeLookup,
  routesInUse,
  situation,
}: {
  nodeLookup: Map<string, NodeDTO>;
  routesInUse: { routeIds: string[]; edgeIds: string[] } | undefined;
  situation: MapSituationDTO | null;
}): RoutesThatMatter {
  const pointIds = new Set<string>();
  // A delivery at a hub is a market position, not a use of the hub's connections: only a
  // physical point a contract names lights the lines that reach it.
  const isHub = (refId: string) => nodeLookup.get(refId)?.node_type === "hub";
  for (const contract of situation?.contracts ?? []) {
    if (contract.location.ref_id && !isHub(contract.location.ref_id)) pointIds.add(contract.location.ref_id);
  }
  for (const slot of situation?.regas_slots ?? []) if (slot.location.ref_id) pointIds.add(slot.location.ref_id);
  for (const cargo of situation?.cargoes ?? []) {
    if (cargo.own && cargo.status !== "delivered" && cargo.status !== "ballast" && cargo.destination?.ref_id) {
      pointIds.add(cargo.destination.ref_id);
    }
  }
  if (!routesInUse && pointIds.size === 0) return NO_ROUTES_MATTER;
  return {
    routeIds: new Set(routesInUse?.routeIds ?? []),
    edgeIds: new Set(routesInUse?.edgeIds ?? []),
    pointIds,
  };
}

/** The highlighted route's legs as GeoJSON features, each with its geometry's provenance. */
export function routeSegmentFeatures({
  routeSegmentsForHighlight,
  highlightedRoutePoints,
  geometryWarning,
  toMapCoordinates,
}: {
  routeSegmentsForHighlight: RenderableNetworkLine[];
  highlightedRoutePoints: { routeId: string } | null;
  geometryWarning: string;
  toMapCoordinates: (lon: number, lat: number) => [number, number];
}) {
  return routeSegmentsForHighlight.map((line) => {
    const metadata = line.edge?.metadata_json ?? {};
    return {
      type: "Feature" as const,
      properties: {
        id: line.id,
        route_id: line.routeId || highlightedRoutePoints?.routeId || "",
        route_leg_sequence: line.routeLegSequence,
        route_geometry_state: line.routeGeometryState,
        geometry_quality: metadataString(metadata, "geometry_quality", line.geometryBasis),
        geometry_basis: line.geometryBasis,
        display_kind: line.displayKind,
        geometry_verification: line.displayKind === "verified_pipeline" ? "verified" : "unverified",
        is_schematic_corridor: line.displayKind === "indicative_route",
        geometry_warning: geometryWarning,
      },
      geometry: {
        type: "LineString" as const,
        coordinates: line.geometryCoordinates.map(([lon, lat]) => toMapCoordinates(lon, lat)),
      },
    };
  });
}
