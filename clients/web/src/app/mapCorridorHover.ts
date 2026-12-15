/**
 * What hovering a supply corridor on the map says: name, from -> to, the latest flow and its gas
 * day, the firm capacity where published, whether it is in service, the source, a mark where the
 * data is simulated (rule 17), and what a click does. Every figure is the server's, only
 * formatted here (capacity kWh/d shown in GWh/d, the map's own flow unit).
 */
import type { SupplyCorridorDTO } from "../api/client.ts";
import { corridorFlowDay, corridorFlowText } from "./mapCorridors.ts";

type Translate = (key: string, options?: Record<string, unknown>) => string;

export interface CorridorHoverCard {
  title: string;
  /** "Nyhamna → Easington (NBP)". */
  route: string;
  /** "Latest flow 61 GWh/d (2026-11-24)"; "not published" when none is stored. */
  flow: string;
  /** "Firm capacity 1,060 GWh/d (2026-11-25)"; null when the payload holds none. */
  capacity: string | null;
  /** "In service" / "Out of service since 2022-09-01" / "Status not published". */
  status: string;
  source: string | null;
  /** The "simulated" mark; null for real data. */
  simulated: string | null;
  action: string;
}

const isSimulated = (name: string | undefined) => /simulat/i.test(name ?? "");

export function corridorHoverCard(corridor: SupplyCorridorDTO, t: Translate): CorridorHoverCard {
  const landing = corridor.landing_points?.[0]?.name ?? "–";
  const areas = (corridor.into_market_areas ?? []).length > 0 ? ` (${corridor.into_market_areas.join(", ")})` : "";
  const day = corridorFlowDay(corridor);
  const flowText = corridorFlowText(corridor, t);
  const stored = (corridor.flow_series ?? []).find((item) => item.latest_flow)?.latest_flow;
  const capacityKwh = corridor.capacity?.firm_technical_kwh_d;
  return {
    title: corridor.name,
    route: t("map.corridor.hover.route", { from: corridor.source?.place ?? "–", to: `${landing}${areas}` }),
    flow:
      corridor.latest_flow_gwh_d !== null && day
        ? t("map.corridor.hover.flow", { flow: flowText, day })
        : flowText,
    capacity:
      typeof capacityKwh === "number"
        ? t("map.corridor.hover.capacity", {
            capacity: Math.round(capacityKwh / 1e6).toLocaleString("en-GB"),
            day: corridor.capacity?.gas_day ?? "–",
          })
        : null,
    status:
      corridor.status === "in_service"
        ? t("map.corridor.hover.in_service")
        : corridor.status === "out_of_service"
          ? corridor.since
            ? t("map.corridor.out_since_date", { date: corridor.since.slice(0, 10) })
            : t("map.corridor.out_of_service")
          : t("map.corridor.status.not_published"),
    source: ((name) => (name ? t("map.corridor.hover.source", { source: name }) : null))(
      stored?.source_system ?? corridor.status_source?.citation,
    ),
    simulated: isSimulated(stored?.source_system) ? t("map.corridor.hover.simulated") : null,
    action: t("map.corridor.hover.open"),
  };
}

export function corridorHoverHtml(card: CorridorHoverCard, escape: (value: unknown) => string): string {
  const lines = [card.route, card.flow];
  if (card.capacity) lines.push(card.capacity);
  lines.push(card.status);
  if (card.source) lines.push(card.source);
  if (card.simulated) lines.push(card.simulated);
  lines.push(card.action);
  return (
    `<div class="node-popup situation-card map-corridor-hover" data-corridor-hover><strong>${escape(card.title)}</strong>`
    + lines.map((line) => `<small>${escape(line)}</small>`).join("")
    + "</div>"
  );
}
