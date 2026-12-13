import type {
  FacilityDTO,
  MapCargoDTO,
  MapContractDTO,
  MapOutageDTO,
  MapPointFlowDTO,
  MapRegasSlotDTO,
  MapSituationDTO,
} from "@/api/client";
import { cargoHeading } from "./mapCargo.ts";
import { seaRoute } from "./seaLanes.ts";
import { situationColours, type MapTheme } from "./mapPalette.ts";
import { PNL_COLOR_CONVENTIONS, type PnlColorConvention } from "./model/pnlColor.ts";

/**
 * The live map's situation layers as GeoJSON, built from `/api/portfolio/map-situation`.
 *
 * Rules (docs/ux/LIVE_MAP.md):
 * - an item is drawn only where a source located it; nothing is snapped or guessed;
 * - colour carries meaning, not decoration: red = capacity out now, amber = scheduled,
 *   accent = the firm's own positions, grey = market information;
 * - the leg from a cargo's last reported position to its destination is drawn dashed along the
 *   indicative sea lanes and labelled as such: it is not the vessel's sailed route.
 */

export type Project = (lon: number, lat: number) => [number, number];

/**
 * The situation layers, in the Layers menu's order. On by default (useCockpitControls): our
 * positions, our cargoes and the outages that touch our book; everything else one click away.
 */
export const SITUATION_LAYERS = ["positions", "cargoes", "outages", "outages_all", "flows", "vessels", "infrastructure"] as const;
export type SituationLayer = (typeof SITUATION_LAYERS)[number];
/** The network's own layers, in the Layers menu's order: hubs first, the rest off by default. */
export const NETWORK_LAYERS = ["corridors", "hubs", "lng", "ips", "network", "routes"] as const;
/**
 * The first view (owner review 2026-11-26): the map answers "what in the gas system affects my
 * book right now". Hubs with their price, our positions, our cargoes, the outages that touch
 * the book, and the import supply corridors (where Europe's gas comes from); every other point, all flows, all vessels and all outages are one click away.
 */
export const DEFAULT_MAP_LAYERS: readonly string[] = ["corridors", "hubs", "positions", "cargoes", "outages"];

type Props = Record<string, string | number | boolean | null>;
interface PointFeature {
  type: "Feature";
  properties: Props;
  geometry: { type: "Point"; coordinates: [number, number] };
}
interface LineFeature {
  type: "Feature";
  properties: Props;
  geometry: { type: "LineString"; coordinates: Array<[number, number]> };
}
export interface Collection<F> {
  type: "FeatureCollection";
  features: F[];
}

const collection = <F>(features: F[]): Collection<F> => ({ type: "FeatureCollection", features });

/** The overlay's colours by token role and P&L convention (app/mapPalette.ts; tests/mapPalette.test.ts
 * holds them to tokens.css). An opportunity's path on the book view (CP-21) is green, apart from
 * our own blue. */
const SITUATION_TABLE = Object.fromEntries(
  PNL_COLOR_CONVENTIONS.map((convention) => [
    convention,
    { light: situationColours("light", convention), dark: situationColours("dark", convention) },
  ]),
) as Record<PnlColorConvention, Record<MapTheme, ReturnType<typeof situationColours>>>;

/** The overlay's colours under a P&L convention: outages and opportunities follow it. */
export function situationPalette(theme: MapTheme, convention: PnlColorConvention): ReturnType<typeof situationColours> {
  return SITUATION_TABLE[convention][theme];
}

/** The overlay's colours under the default convention: use only for the roles no convention
 * moves (own, market, flow, facility, halo); outages and opportunities go through situationPalette. */
export const SITUATION_COLOURS = SITUATION_TABLE.green_up;

function point(project: Project, lon: number, lat: number, properties: Props): PointFeature {
  return { type: "Feature", properties, geometry: { type: "Point", coordinates: project(lon, lat) } };
}

export function outageFeatures(outages: MapOutageDTO[], project: Project): Collection<PointFeature> {
  return collection(
    outages.map((outage) =>
      point(project, outage.location.lon, outage.location.lat, {
        kind: "outage",
        id: outage.event_id,
        ref: outage.location.ref_id ?? "",
        status: outage.status,
        // Radius grows with the share of capacity out; unknown share draws the minimum.
        share: outage.unavailable_share ?? 0,
        name: outage.facility_name,
      }),
    ),
  );
}

export function flowFeatures(flows: MapPointFlowDTO[], project: Project): Collection<PointFeature> {
  return collection(
    flows
      .filter((flow) => (flow.gwh_d ?? 0) > 0)
      .map((flow) =>
        point(project, flow.location.lon, flow.location.lat, {
          kind: "flow",
          id: `${flow.point_id}|${flow.direction}`,
          ref: flow.location.ref_id ?? "",
          gwh_d: flow.gwh_d ?? 0,
          direction: flow.direction,
          name: flow.point_name,
        }),
      ),
  );
}

export function contractFeatures(contracts: MapContractDTO[], project: Project): Collection<PointFeature> {
  // Several contracts landing at one point share a pin; the hover lists them all.
  const byPoint = new Map<string, MapContractDTO[]>();
  for (const contract of contracts) {
    const key = `${contract.location.lon.toFixed(4)},${contract.location.lat.toFixed(4)}`;
    byPoint.set(key, [...(byPoint.get(key) ?? []), contract]);
  }
  return collection(
    [...byPoint.values()].map((group) =>
      point(project, group[0].location.lon, group[0].location.lat, {
        kind: "contract",
        id: group.map((item) => item.contract_id).join(","),
        ref: group[0].location.ref_id ?? "",
        count: group.length,
        mwh_d: group.reduce((sum, item) => sum + item.delivery_mwh_d, 0),
        name: group[0].delivery_point,
      }),
    ),
  );
}

export function slotTerminalFeatures(slots: MapRegasSlotDTO[], project: Project): Collection<PointFeature> {
  const byTerminal = new Map<string, MapRegasSlotDTO[]>();
  for (const slot of slots) byTerminal.set(slot.terminal_name, [...(byTerminal.get(slot.terminal_name) ?? []), slot]);
  return collection(
    [...byTerminal.entries()].map(([terminal, group]) =>
      point(project, group[0].location.lon, group[0].location.lat, {
        kind: "regas",
        id: terminal,
        ref: group[0].location.ref_id ?? "",
        count: group.length,
        active: group.some((slot) => slot.active),
        name: terminal,
      }),
    ),
  );
}

export function cargoFeatures(
  cargoes: MapCargoDTO[],
  project: Project,
): { positions: Collection<PointFeature>; sailed: Collection<LineFeature>; ahead: Collection<LineFeature> } {
  const positions: PointFeature[] = [];
  const sailed: LineFeature[] = [];
  const ahead: LineFeature[] = [];
  for (const cargo of cargoes) {
    // Where the vessel is: its reported position, or the port it is loading at or the terminal
    // it is discharging at. Nothing else: no position is interpolated (rule 19).
    const at = cargo.position ?? (cargo.status === "loading" ? cargo.origin : null)
      ?? (cargo.status === "discharging" || cargo.status === "delivered" ? cargo.destination : null);
    const heading = cargo.position ? cargoHeading(cargo) : null;
    const props: Props = {
      kind: "cargo",
      id: cargo.cargo_id,
      own: cargo.own,
      status: cargo.status,
      name: cargo.vessel_name,
      heading: heading ?? 0,
      icon: heading === null ? "still" : "heading",
    };
    if (at) positions.push(point(project, at.lon, at.lat, props));
    // The track already sailed, only from the position history the store holds; a straight
    // line from the load port would draw a route the vessel never sailed (over land, even).
    if (cargo.track.length > 1) {
      sailed.push({
        type: "Feature",
        properties: props,
        geometry: { type: "LineString", coordinates: cargo.track.map(([lon, lat]) => project(lon, lat)) },
      });
    }
    // The leg still to go: a dashed run along the indicative sea lanes from the last position
    // to the terminal, named as an indicative sea route, not as the route sailed.
    if (at && cargo.destination && cargo.status === "laden") {
      const route = seaRoute([at.lon, at.lat], [cargo.destination.lon, cargo.destination.lat]);
      ahead.push({
        type: "Feature",
        properties: { ...props, indicative: true },
        geometry: {
          type: "LineString",
          coordinates: route.coordinates.map(([lon, lat]) => project(lon, lat)),
        },
      });
    }
  }
  return { positions: collection(positions), sailed: collection(sailed), ahead: collection(ahead) };
}

const FACILITY_KINDS = new Set([
  "lng_terminal",
  "border_point",
  "production_platform",
  "field",
  "liquefaction",
  "storage",
  "processing_plant",
  "compressor",
  "power_plant",
]);

export function facilityFeatures(facilities: FacilityDTO[], project: Project): Collection<PointFeature> {
  return collection(
    facilities
      .filter((facility) => FACILITY_KINDS.has(facility.facility_type))
      .map((facility) =>
        point(project, facility.lon, facility.lat, {
          kind: "facility",
          id: facility.id,
          facility_type: facility.facility_type,
          name: facility.name,
        }),
      ),
  );
}

/** One line a manager reads first: what needs attention now. */
export function situationSummary(situation: MapSituationDTO | null) {
  if (!situation) return null;
  // Counts come from the server's totals, which include assets it could not place on the
  // map, so this number equals the ticker's and the events table's.
  const placedNow = situation.outages.filter((item) => item.status === "active").length;
  const outagesNow = situation.totals?.outages_active ?? placedNow;
  return {
    outagesNow,
    outagesScheduled: situation.totals?.outages_scheduled ?? situation.outages.length - placedNow,
    contracts: situation.totals?.contracts ?? situation.contracts.length,
    cargoesAtSea: situation.cargoes.filter((item) => item.own && item.status === "laden").length,
    slots: situation.regas_slots.length,
    /** Our regas slots whose window is open now: send-out in progress. */
    regasNow: situation.regas_slots.filter((item) => item.active).length,
    /** Measured entry flow over the latest gas day, GWh/d, or null when none is measured. */
    entryGwhD: situation.flows.some((item) => item.direction === "entry" && item.gwh_d != null)
      ? situation.flows
          .filter((item) => item.direction === "entry")
          .reduce((sum, item) => sum + (item.gwh_d ?? 0), 0)
      : null,
    unlocated: Object.values(situation.unlocated).reduce((sum, value) => sum + (value ?? 0), 0),
    /** Every network point the reference knows, placed or not; null from older servers. */
    networkPoints: situation.totals?.network_points ?? null,
    /** Points no source places: listed by name, never drawn at a guessed position. */
    unlocatedPoints: situation.unlocated_network_points ?? [],
    asOf: situation.as_of_utc,
  };
}

function number(value: number | null | undefined, digits = 0): string {
  return value == null ? "—" : value.toLocaleString(undefined, { maximumFractionDigits: digits });
}

function utc(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  return `${date.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

/** Compact window bound for cards: "02 Nov 03:34". */
function shortUtc(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value);
  const month = date.toLocaleString("en-GB", { month: "short", timeZone: "UTC" });
  return `${String(date.getUTCDate()).padStart(2, "0")} ${month} ${date.toISOString().slice(11, 16)}`;
}

type Translate = (key: string) => string;
type Escape = (value: unknown) => string;

/** Hover card for one situation feature; plain rows in desk units, no decoration. */
export function situationCardHtml(
  kind: string,
  id: string,
  situation: MapSituationDTO,
  t: Translate,
  escape: Escape,
): string {
  const rows = (pairs: Array<[string, string]>) =>
    pairs.map(([label, value]) => `<span><small>${escape(label)}</small> ${escape(value)}</span>`).join("");
  if (kind === "outage") {
    const item = situation.outages.find((outage) => outage.event_id === id);
    if (!item) return "";
    return `<div class="node-popup situation-card">
      <strong>${escape(item.facility_name)}</strong>
      <em class="situation-tag is-${item.status}">${escape(t(`map.situation.outage_${item.status}`))}</em>
      ${situation.book_relevance?.outages_touching.includes(item.event_id)
        ? `<em class="situation-tag is-own">${escape(t("map.book.touches"))}</em>`
        : ""}
      ${rows([
        [t("map.situation.unavailable"), `${number(item.unavailable_capacity)} / ${number(item.technical_capacity)} ${item.unit}`],
        [t("map.situation.window"), `${shortUtc(item.start_utc)} → ${item.end_utc ? shortUtc(item.end_utc) : "open"} UTC`],
        [t("map.situation.zone"), item.balancing_zone],
        [t("map.situation.reason"), item.description || "—"],
      ])}
      <small>REMIT ${escape(item.event_id)} · ${escape(item.market_participant)}</small>
    </div>`;
  }
  if (kind === "contract") {
    const items = situation.contracts.filter((contract) => id.split(",").includes(contract.contract_id));
    if (!items.length) return "";
    return `<div class="node-popup situation-card">
      <strong>${escape(items[0].delivery_point)}</strong>
      <em class="situation-tag is-own">${escape(t("map.situation.upstream_contracts"))}</em>
      ${items.map((item) => rows([
        [item.contract_name, `${number(item.delivery_mwh_d)} MWh/d`],
        [t("map.situation.entry_capacity"), item.entry_capacity_mwh_d == null ? "—" : `${number(item.entry_capacity_mwh_d)} MWh/d`],
        [t("map.situation.book"), `${item.book_id ?? "—"} · ${item.gas_year}`],
      ])).join("")}
    </div>`;
  }
  if (kind === "cargo") {
    const item = situation.cargoes.find((cargo) => cargo.cargo_id === id);
    if (!item) return "";
    return `<div class="node-popup situation-card">
      <strong>${escape(item.vessel_name)}</strong>
      <em class="situation-tag is-${item.own ? "own" : "market"}">${escape(t(item.own ? "map.situation.own_cargo" : "map.situation.market_cargo"))} · ${escape(t(`map.situation.cargo_${item.status}`))}</em>
      ${rows([
        [t("map.situation.route"), `${item.load_port} → ${item.destination_terminal ?? t("map.situation.destination_unknown")}`],
        [t("map.situation.eta"), utc(item.eta_utc)],
        [t("map.situation.cargo_size"), item.energy_gwh != null ? `${number(item.energy_gwh)} GWh` : item.volume_m3 != null ? `${number(item.volume_m3)} m³ LNG` : "—"],
        [t("map.situation.position_at"), utc(item.position_at_utc)],
      ])}
      <small>${escape(t("map.situation.source"))} ${escape(item.source_system)}${item.status === "laden" && item.destination ? ` · ${escape(t("map.situation.indicative_leg"))}` : ""}</small>
    </div>`;
  }
  if (kind === "regas") {
    const items = situation.regas_slots.filter((slot) => slot.terminal_name === id);
    if (!items.length) return "";
    return `<div class="node-popup situation-card">
      <strong>${escape(id)}</strong>
      <em class="situation-tag is-own">${escape(t("map.situation.regas_slots"))}</em>
      ${items.map((slot) => rows([
        [`${shortUtc(slot.window_start_utc)} → ${shortUtc(slot.window_end_utc)} UTC`, slot.send_out_gwh_d == null ? "—" : `${number(slot.send_out_gwh_d)} GWh/d`],
        [t("map.situation.book"), `${slot.book_id ?? "—"}${slot.cargo_id ? ` · ${slot.cargo_id}` : ""}`],
      ])).join("")}
    </div>`;
  }
  if (kind === "flow") {
    const [pointId, direction] = id.split("|");
    const item = situation.flows.find((flow) => flow.point_id === pointId && flow.direction === direction);
    if (!item) return "";
    return `<div class="node-popup situation-card">
      <strong>${escape(item.point_name)}</strong>
      <em class="situation-tag is-flow">${escape(t("map.situation.physical_flow"))} · ${escape(item.direction)}</em>
      ${rows([
        [t("map.situation.flow"), item.gwh_d != null ? `${number(item.gwh_d, 1)} GWh/d` : `${number(item.value)} ${item.unit}`],
        [t("map.situation.gas_day"), item.gas_day ?? ((item.gas_day_start_utc ?? "").slice(0, 10) || "—")],
        [t("map.situation.reported_by"), item.operator_key ?? "—"],
      ])}
      <small>${escape(t("map.situation.source"))} ${escape(item.source_system)}</small>
    </div>`;
  }
  return "";
}

// ---------------------------------------------------------------------------
// Semantic zoom: the same map answers a different question at each scale.
//   overview  (zoomed out)  how is the portfolio doing, country by country?
//   region                   which assets, where?
//   detail    (zoomed in)    what exactly is happening at this asset?
// ---------------------------------------------------------------------------

export type ZoomTier = "overview" | "region" | "detail";

/** Below this zoom the map shows per-country totals instead of individual assets. */
export const OVERVIEW_MAX_ZOOM = 5;
/** From this zoom each asset carries its key numbers next to it. */
export const DETAIL_MIN_ZOOM = 7.5;

export function zoomTier(zoom: number): ZoomTier {
  if (zoom < OVERVIEW_MAX_ZOOM) return "overview";
  if (zoom < DETAIL_MIN_ZOOM) return "region";
  return "detail";
}

export interface CountrySummary {
  country: string;
  lon: number;
  lat: number;
  contracts: number;
  contractedMwhD: number;
  outagesNow: number;
  outagesScheduled: number;
  unavailableGwhD: number;
  cargoesInbound: number;
  inboundGwh: number;
  slots: number;
}

/**
 * Totals per country for the overview. A country appears only when something located
 * there (a contract, an outage, an inbound own cargo or a held slot); its card sits at
 * the centre of those items, so it lands where the activity is, not at a capital.
 */
export function countrySummaries(situation: MapSituationDTO | null): CountrySummary[] {
  if (!situation) return [];
  const byCountry = new Map<string, CountrySummary & { points: Array<[number, number]> }>();
  const entry = (country: string | null | undefined, lon: number, lat: number) => {
    const key = (country ?? "").toUpperCase();
    if (!key) return null;
    let row = byCountry.get(key);
    if (!row) {
      row = {
        country: key, lon, lat, contracts: 0, contractedMwhD: 0, outagesNow: 0,
        outagesScheduled: 0, unavailableGwhD: 0, cargoesInbound: 0, inboundGwh: 0, slots: 0,
        points: [],
      };
      byCountry.set(key, row);
    }
    row.points.push([lon, lat]);
    return row;
  };
  for (const item of situation.contracts) {
    const row = entry(item.location.country, item.location.lon, item.location.lat);
    if (row) {
      row.contracts += 1;
      row.contractedMwhD += item.delivery_mwh_d;
    }
  }
  for (const item of situation.outages) {
    const row = entry(item.location.country, item.location.lon, item.location.lat);
    if (!row) continue;
    if (item.status === "active") row.outagesNow += 1;
    else row.outagesScheduled += 1;
    if (item.status === "active") row.unavailableGwhD += item.unavailable_gwh_d ?? 0;
  }
  for (const item of situation.cargoes) {
    if (!item.own || item.status !== "laden" || !item.destination) continue;
    const row = entry(item.destination.country, item.destination.lon, item.destination.lat);
    if (row) {
      row.cargoesInbound += 1;
      row.inboundGwh += item.energy_gwh ?? 0;
    }
  }
  for (const item of situation.regas_slots) {
    const row = entry(item.location.country, item.location.lon, item.location.lat);
    if (row) row.slots += 1;
  }
  return [...byCountry.values()]
    .map(({ points, ...row }) => ({
      ...row,
      lon: points.reduce((sum, [lon]) => sum + lon, 0) / points.length,
      lat: points.reduce((sum, [, lat]) => sum + lat, 0) / points.length,
    }))
    .sort((a, b) => a.country.localeCompare(b.country));
}

/** A short line of numbers shown beside an asset once zoomed in. */
export function detailLabel(kind: string, id: string, situation: MapSituationDTO): string | null {
  if (kind === "outage") {
    const item = situation.outages.find((outage) => outage.event_id === id);
    if (!item) return null;
    const out = item.unavailable_capacity == null ? "" : `−${number(item.unavailable_capacity)} ${item.unit}`;
    return `${item.facility_name} · ${out} · ${item.status === "active" ? "until" : "from"} ${shortUtc(item.status === "active" ? item.end_utc : item.start_utc)}`;
  }
  if (kind === "contract") {
    const items = situation.contracts.filter((contract) => id.split(",").includes(contract.contract_id));
    if (!items.length) return null;
    const total = items.reduce((sum, item) => sum + item.delivery_mwh_d, 0);
    return `${items[0].delivery_point} · ${number(total)} MWh/d${items.length > 1 ? ` · ${items.length} contracts` : ""}`;
  }
  if (kind === "cargo") {
    const item = situation.cargoes.find((cargo) => cargo.cargo_id === id);
    if (!item) return null;
    return `${item.vessel_name}${item.energy_gwh != null ? ` · ${number(item.energy_gwh)} GWh` : ""}${item.eta_utc ? ` · ETA ${shortUtc(item.eta_utc)}` : ""}`;
  }
  if (kind === "regas") {
    const items = situation.regas_slots.filter((slot) => slot.terminal_name === id);
    if (!items.length) return null;
    const next = items[0];
    return `${id} · slot ${shortUtc(next.window_start_utc)}–${shortUtc(next.window_end_utc)}${next.send_out_gwh_d != null ? ` · ${number(next.send_out_gwh_d)} GWh/d` : ""}`;
  }
  return null;
}
