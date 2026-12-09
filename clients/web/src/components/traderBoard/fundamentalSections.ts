/**
 * Pure fundamentals section builder for Desk → Board: maps storage, pipeline flows,
 * LNG send-out, REMIT outages, and weather reads into GB (mcm/d) and continental (GWh/d) rows.
 */
import type { FlowObsDTO, OutageEventDTO, StorageEntityDTO } from "@/api/client";
import { formatMeasure } from "../../app/time/valueFormat.ts";
import { gwhToMcm, mcmToGwh } from "../../app/model/traderBoardModel.ts";
import type { BoardSelection } from "@/app/model/traderDetailModel";

export type Translate = (key: string, options?: Record<string, unknown>) => string;

export interface FundamentalLine {
  key: string;
  label: string;
  value: number | null;
  unit: string;
  /** A second figure (a day change, a share), already formatted. */
  detail?: string | null;
  asOf: string | null;
  source: string | null;
  simulated: boolean;
  /** Why there is no figure, one line. */
  empty?: string | null;
  measure?: "volume" | "percent" | "percent_change" | "temperature";
  /** What the detail panel shows for the line (storage band, last 30 days), when it has one. */
  select?: BoardSelection;
}

export interface FundamentalSection {
  key: string;
  title: string;
  lines: FundamentalLine[];
}

const STORAGE_COUNTRIES: readonly { code: string; label: string; gb?: boolean }[] = [
  { code: "GB", label: "GB", gb: true },
  { code: "NL", label: "NL" },
  { code: "DE", label: "DE" },
  { code: "BE", label: "BE" },
  { code: "ES", label: "ES" },
];

const LNG_COUNTRIES: readonly { code: string; gb?: boolean }[] = [
  { code: "GB", gb: true },
  { code: "NL" },
  { code: "BE" },
  { code: "FR" },
  { code: "DE" },
  { code: "ES" },
];

/** Interconnector and pipeline points by the name the flow read gives them. */
export const FLOW_POINTS: readonly { key: string; pattern: RegExp; gb: boolean }[] = [
  { key: "iuk", pattern: /\biuk\b|interconnector\s*uk/i, gb: true },
  { key: "bbl", pattern: /\bbbl\b|balgzand/i, gb: true },
  { key: "fr_es", pattern: /pirineos|irun|biriatou|larrau/i, gb: false },
  { key: "dz_es", pattern: /medgaz|almer[ií]a|tarifa|maghreb/i, gb: false },
];

export interface FundamentalsInputs {
  storage?: { countries: StorageEntityDTO[]; region: StorageEntityDTO | null; missing: { code: string; reason: string }[] } | null;
  flows?: { totals: { code: string; flow_day_gwh_d: number | null; as_of: string; simulated: boolean }[] } | null;
  lng?: { countries: { code: string; send_out_day_gwh_d: number | null; as_of: string; sources: string[]; simulated: boolean }[]; missing: { code: string; reason: string }[] } | null;
  points?: FlowObsDTO[] | null;
  outages?: OutageEventDTO[] | null;
  balance?: { as_of: string | null; simulated: boolean; daily: { demand_gwh_d: number; demand_normal_gwh_d: number | null; hdd_change: number }[] } | null;
  gcv?: number | null;
}

/** The fundamentals panel's lines from the existing reads, GB in mcm/d and the continent in GWh/d. */
export function fundamentalSections(input: FundamentalsInputs, t: Translate): FundamentalSection[] {
  const gcv = input.gcv ?? null;
  const gbUnit = gcv ? "mcm/d" : "GWh/d";
  const gb = (gwh: number | null) => (gwh === null ? null : gcv ? gwhToMcm(gwh, gcv) : gwh);
  const storage: FundamentalLine[] = STORAGE_COUNTRIES.map(({ code, label, gb: isGb }) => {
    const row = input.storage?.countries.find((item) => item.code === code) ?? null;
    const missing = input.storage?.missing.find((item) => item.code === code);
    const netGwh = row && row.injection_twh_d !== null && row.withdrawal_twh_d !== null ? (row.injection_twh_d - row.withdrawal_twh_d) * 1000 : null;
    return {
      key: `storage-${code}`,
      label,
      value: row?.fill_pct ?? null,
      unit: "%",
      measure: "percent",
      detail: netGwh === null ? null : `${formatMeasure("volume", isGb ? gb(netGwh) : netGwh, { signed: true, decimals: 0 })} ${isGb ? gbUnit : "GWh/d"}`,
      asOf: row?.as_of ?? null,
      source: row?.sources?.[0] ?? null,
      simulated: Boolean(row?.simulated),
      empty: row ? null : missing?.reason ?? t("board.fund.storage_missing"),
      select: { kind: "storage", code },
    };
  });
  const region = input.storage?.region ?? null;
  storage.push({
    key: "storage-EU",
    label: t("board.fund.eu_total"),
    value: region?.fill_pct ?? null,
    unit: "%",
    measure: "percent",
    detail: region?.day_change_pts != null ? `${formatMeasure("percent_change", region.day_change_pts, { unit: "pts" })}` : null,
    asOf: region?.as_of ?? null,
    source: region?.sources?.[0] ?? null,
    simulated: Boolean(region?.simulated),
    empty: region ? null : t("board.fund.storage_missing"),
    select: { kind: "storage", code: "EU" },
  });
  const total = (code: string) => input.flows?.totals.find((item) => item.code === code) ?? null;
  const norwayGb = total("uk_terminal");
  const norwayEu = total("norway");
  const point = (key: string) => {
    const spec = FLOW_POINTS.find((item) => item.key === key)!;
    const rows = (input.points ?? []).filter((row) => spec.pattern.test(row.point_name));
    const latest = rows.sort((a, b) => b.period_start_utc.localeCompare(a.period_start_utc))[0] ?? null;
    return { spec, latest };
  };
  const pointLine = (key: string): FundamentalLine => {
    const { spec, latest } = point(key);
    const mcm = latest?.flow_mcm_d ?? null;
    return {
      key,
      label: t(`board.fund.flow.${key}`) + (latest?.direction ? ` · ${latest.direction}` : ""),
      value: mcm === null ? null : spec.gb ? mcm : gcv ? mcmToGwh(mcm, gcv) : mcm,
      unit: spec.gb || !gcv ? "mcm/d" : "GWh/d",
      asOf: latest?.period_start_utc?.slice(0, 10) ?? null,
      source: latest?.source_system ?? null,
      simulated: /_sim$/i.test(latest?.source_system ?? ""),
      empty: latest ? null : t("board.fund.flow_missing"),
      select: { kind: "flow", key },
    };
  };
  const supply: FundamentalLine[] = [
    {
      key: "norway_gb",
      label: t("board.fund.flow.norway_gb"),
      value: gb(norwayGb?.flow_day_gwh_d ?? null),
      unit: gbUnit,
      asOf: norwayGb?.as_of ?? null,
      source: norwayGb ? flowSource(norwayGb) : null,
      simulated: Boolean(norwayGb?.simulated),
      empty: norwayGb ? null : t("board.fund.flow_missing"),
      select: { kind: "flow", key: "norway_gb" },
    },
    {
      key: "norway_eu",
      label: t("board.fund.flow.norway_eu"),
      value: norwayEu?.flow_day_gwh_d ?? null,
      unit: "GWh/d",
      asOf: norwayEu?.as_of ?? null,
      source: norwayEu ? flowSource(norwayEu) : null,
      simulated: Boolean(norwayEu?.simulated),
      empty: norwayEu ? null : t("board.fund.flow_missing"),
      select: { kind: "flow", key: "norway_eu" },
    },
    pointLine("iuk"),
    pointLine("bbl"),
    pointLine("fr_es"),
    pointLine("dz_es"),
  ];
  const lng: FundamentalLine[] = LNG_COUNTRIES.map(({ code, gb: isGb }) => {
    const row = input.lng?.countries.find((item) => item.code === code) ?? null;
    const missing = input.lng?.missing.find((item) => item.code === code);
    const gwh = row?.send_out_day_gwh_d ?? null;
    return {
      key: `lng-${code}`,
      label: t("board.fund.lng_country", { country: code }),
      value: isGb ? gb(gwh) : gwh,
      unit: isGb ? gbUnit : "GWh/d",
      asOf: row?.as_of ?? null,
      source: row?.sources?.[0] ?? null,
      simulated: Boolean(row?.simulated),
      empty: row ? null : missing?.reason ?? t("board.fund.lng_missing"),
      select: { kind: "flow", key: `lng-${code}` },
    };
  });
  const outages: FundamentalLine[] = (input.outages ?? [])
    .filter((item) => item.status?.toLowerCase() !== "ended")
    .sort((a, b) => (b.unavailable_gwh_d ?? 0) - (a.unavailable_gwh_d ?? 0))
    .slice(0, 4)
    .map((item) => {
      const isGb = item.balancing_zone?.toUpperCase() === "NBP" || item.balancing_zone?.toUpperCase() === "GB";
      const value = isGb ? item.capacity_impact_mcm_d ?? gb(item.unavailable_gwh_d ?? null) : item.unavailable_gwh_d ?? null;
      return {
        key: `outage-${item.event_id}`,
        label: `${item.facility_name}`,
        value: value === null ? null : -Math.abs(value),
        unit: isGb ? (item.capacity_impact_mcm_d != null || gcv ? "mcm/d" : "GWh/d") : "GWh/d",
        detail: t(`board.fund.outage.${item.event_type?.toLowerCase() === "planned" ? "planned" : "unplanned"}`),
        asOf: item.published_at_utc?.slice(0, 10) ?? item.start_utc?.slice(0, 10) ?? null,
        source: item.source_system ?? "REMIT",
        simulated: Boolean(item.simulated),
        empty: value === null ? t("board.fund.outage_no_size") : null,
      };
    });
  if (outages.length === 0 && !Array.isArray(input.outages)) {
    // Not read yet (or the read failed): "None open" only follows a completed read.
    outages.push({ key: "outage-unread", label: t("board.fund.outage_unread"), value: null, unit: "", asOf: null, source: null, simulated: false, empty: t("board.fund.outage_unread_long") });
  } else if (outages.length === 0) {
    outages.push({ key: "outage-none", label: t("board.fund.outage_none"), value: null, unit: "", asOf: null, source: null, simulated: false, empty: t("board.fund.outage_none_long") });
  }
  const day = input.balance?.daily?.[0] ?? null;
  const demandPct = day && day.demand_normal_gwh_d ? ((day.demand_gwh_d - day.demand_normal_gwh_d) / day.demand_normal_gwh_d) * 100 : null;
  const weather: FundamentalLine[] = [
    {
      key: "weather-nwe-temp",
      label: t("board.fund.weather.nwe_temp"),
      value: day ? -day.hdd_change : null,
      unit: "°C",
      measure: "temperature",
      asOf: input.balance?.as_of ?? null,
      source: "Eurostat",
      simulated: Boolean(input.balance?.simulated),
      empty: day ? null : t("board.fund.weather_missing"),
    },
    {
      key: "weather-nwe-demand",
      label: t("board.fund.weather.nwe_demand"),
      value: demandPct,
      unit: "%",
      measure: "percent_change",
      asOf: input.balance?.as_of ?? null,
      source: "ENTSOG",
      simulated: Boolean(input.balance?.simulated),
      empty: demandPct === null ? t("board.fund.weather_missing") : null,
    },
    { key: "weather-gb", label: t("board.fund.weather.gb"), value: null, unit: "", asOf: null, source: null, simulated: false, empty: t("board.fund.weather_region_missing") },
    { key: "weather-iberia", label: t("board.fund.weather.iberia"), value: null, unit: "", asOf: null, source: null, simulated: false, empty: t("board.fund.weather_region_missing") },
  ];
  return [
    { key: "storage", title: t("board.fund.storage"), lines: storage },
    { key: "supply", title: t("board.fund.supply"), lines: supply },
    { key: "lng", title: t("board.fund.lng"), lines: lng },
    { key: "outages", title: t("board.fund.outages"), lines: outages },
    { key: "weather", title: t("board.fund.weather"), lines: weather },
  ];
}

/** The source a flow total was read from, as the server names it (never a name it did not come from). */
function flowSource(row: { simulated?: boolean; sources?: string[]; source_label?: string }): string | null {
  return row.source_label ?? row.sources?.[0] ?? (row.simulated ? "flows_sim" : null);
}
