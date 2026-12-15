import type { SupplyCorridorDTO } from "@/api/client";

/**
 * Europe's main import supply corridors (GET /api/reference-network/supply-corridors): the big
 * picture of where Europe's gas comes from, one layer on by default.
 *
 * - The line is thin: solid where its path follows SciGRID_gas, dashed where it is a schematic
 *   straight line.
 * - In service: width by the latest flow in GWh/d (the map's flow encoding) and an arrowhead at
 *   the landing. Out of service: grey, no arrow.
 * - The label at the landing: the corridor's name and its flow, "out of service since 2022", or
 *   "not published" when no flow is stored (null is unknown, never zero).
 */

type Translate = (key: string, options?: Record<string, unknown>) => string;

export interface CorridorLine {
  id: string;
  coordinates: Array<[number, number]>;
  schematic: boolean;
  inService: boolean;
  /** Line width in px: 1.2 out of service; in service 1.5 to 5 by the square root of the flow. */
  width: number;
  /** Where the label and the arrowhead sit: the first landing point (else the line's end). */
  landing: [number, number];
  /** The name and flow, "Zeepipe · 482 GWh/d" (the landing label's own string); "" when not asked. */
  label: string;
}

/**
 * Where the name runs along the line: a symbol layer with `symbol-placement: "line"` repeats it
 * every `spacing` px of line (so a long line names itself every so often, text kept upright),
 * hidden below `minZoom` where Europe is too small to read it, and dropped where it would collide.
 * The glyphs are the map's own (app/mapTileProviders.ts `labelFont`): no extra network call.
 */
export const CORRIDOR_LINE_LABEL = {
  minZoom: 4,
  /** Where along the line the name sits (fractions of its length); the middle one wins a collision. */
  fractions: [0.5, 0.25, 0.75],
  size: 11,
  haloWidth: 1.6,
} as const;

export function corridorWidth(flowGwhD: number | null, largest: number, inService: boolean): number {
  if (!inService || flowGwhD === null || !(largest > 0) || !(flowGwhD > 0)) return inService ? 1.5 : 1.2;
  return Math.round((1.5 + 3.5 * Math.sqrt(flowGwhD / largest)) * 10) / 10;
}

export function corridorLines(corridors: readonly SupplyCorridorDTO[], t?: Translate): CorridorLine[] {
  const largest = Math.max(0, ...corridors.map((item) => (item.status === "in_service" ? item.latest_flow_gwh_d ?? 0 : 0)));
  return corridors
    .filter((item) => (item.geometry?.coordinates?.length ?? 0) > 1)
    .map((item) => {
      const coordinates = item.geometry.coordinates;
      const first = item.landing_points[0];
      const inService = item.status === "in_service";
      return {
        id: item.id,
        coordinates,
        schematic: item.geometry.basis === "schematic",
        inService,
        width: corridorWidth(item.latest_flow_gwh_d, largest, inService),
        landing: first ? [first.lon, first.lat] : coordinates[coordinates.length - 1],
        label: t ? corridorLabel(item, t) : "",
      };
    });
}

/**
 * "Langeled · 61 GWh/d", "Nord Stream 1 · out of service since 2022", "Norpipe · not published".
 * A shared entry point carries no figure on the map: the point's flow is not the corridor's.
 */
export function corridorLabel(corridor: SupplyCorridorDTO, t: Translate): string {
  if (corridor.status === "out_of_service") {
    return `${corridor.name} · ${corridor.since ? t("map.corridor.out_since", { year: corridor.since.slice(0, 4) }) : t("map.corridor.out_of_service")}`;
  }
  if (corridor.latest_flow_gwh_d === null) return `${corridor.name} · ${t("map.corridor.not_published")}`;
  if (corridor.shared_entry_point) return `${corridor.name} · ${t("map.corridor.shared")}`;
  return `${corridor.name} · ${Math.round(corridor.latest_flow_gwh_d).toLocaleString("en-GB")} GWh/d`;
}

/**
 * The side panel's latest-flow line. At a shared entry point it names the point and says so,
 * so the point's whole flow is never read as the corridor's own.
 */
export function corridorFlowText(corridor: SupplyCorridorDTO, t: Translate): string {
  if (corridor.latest_flow_gwh_d === null) return t("map.corridor.not_published");
  const flow = `${Math.round(corridor.latest_flow_gwh_d).toLocaleString("en-GB")} GWh/d`;
  if (!corridor.shared_entry_point) return flow;
  const point = corridor.landing_points[0]?.name ?? "–";
  return t("map.corridor.card.shared_flow", { point, flow });
}

/** The newest gas day among the corridor's stored flows, or null. */
export function corridorFlowDay(corridor: SupplyCorridorDTO): string | null {
  const days = corridor.flow_series
    .map((item) => item.latest_flow?.gas_day_start_utc?.slice(0, 10) ?? null)
    .filter((day): day is string => Boolean(day))
    .sort();
  return days[days.length - 1] ?? null;
}

/**
 * The turn, in degrees clockwise (MapLibre's icon-rotate), that lays a right-pointing arrowhead
 * along the line's last segment. East-west is scaled by the latitude's cosine so the angle is
 * the one seen on the map. Geometry only; null for a line with no length.
 */
export function arrowRotation(coordinates: ReadonlyArray<[number, number]>): number | null {
  if (coordinates.length < 2) return null;
  const [lon, lat] = coordinates[coordinates.length - 1];
  const [prevLon, prevLat] = coordinates[coordinates.length - 2];
  const dx = (lon - prevLon) * Math.cos((lat * Math.PI) / 180);
  const dy = lat - prevLat;
  if (!(Math.hypot(dx, dy) > 0)) return null;
  return -(Math.atan2(dy, dx) * 180) / Math.PI;
}

export interface LabelStop {
  at: [number, number];
  /** Degrees clockwise (MapLibre's text-rotate), kept upright: never past a quarter turn. */
  turn: number;
  /** 0 for the line's middle (placed first), 1 for the others. */
  rank: number;
}

/**
 * Points along a line, at fractions of its length, each with the angle of the line there, for a
 * name written along it. Geometry only: lengths are planar after scaling east-west by the
 * latitude's cosine, the angle is the one seen on the map.
 */
export function labelStops(
  coordinates: ReadonlyArray<[number, number]>,
  fractions: readonly number[] = CORRIDOR_LINE_LABEL.fractions,
): LabelStop[] {
  if (coordinates.length < 2) return [];
  const legs = coordinates.slice(1).map((end, index) => {
    const start = coordinates[index];
    const scale = Math.cos((((start[1] + end[1]) / 2) * Math.PI) / 180);
    const dx = (end[0] - start[0]) * scale;
    const dy = end[1] - start[1];
    return { start, end, dx, dy, length: Math.hypot(dx, dy) };
  });
  const total = legs.reduce((sum, leg) => sum + leg.length, 0);
  if (!(total > 0)) return [];
  return fractions.flatMap((fraction, index) => {
    let remaining = fraction * total;
    for (const leg of legs) {
      if (leg.length > 0 && remaining <= leg.length) {
        const share = remaining / leg.length;
        let turn = -(Math.atan2(leg.dy, leg.dx) * 180) / Math.PI;
        if (turn > 90) turn -= 180;
        else if (turn < -90) turn += 180;
        return [{
          at: [leg.start[0] + (leg.end[0] - leg.start[0]) * share, leg.start[1] + (leg.end[1] - leg.start[1]) * share] as [number, number],
          turn,
          rank: index === 0 ? 0 : 1,
        }];
      }
      remaining -= leg.length;
    }
    return [];
  });
}
