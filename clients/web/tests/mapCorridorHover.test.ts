/** The corridor hover card: the server's figures in trader wording, the simulated mark, escaped HTML. */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import type { SupplyCorridorDTO } from "../src/api/client.ts";
import { corridorHoverCard, corridorHoverHtml } from "../src/app/mapCorridorHover.ts";

const en = JSON.parse(readFileSync(new URL("../src/i18n/en.json", import.meta.url), "utf8")) as Record<string, string>;
const zh = JSON.parse(readFileSync(new URL("../src/i18n/zh.json", import.meta.url), "utf8")) as Record<string, string>;
const t = (key: string, options?: Record<string, unknown>) =>
  (en[key] ?? key).replace(/\{\{(\w+)\}\}/g, (_, name) => String(options?.[name] ?? ""));
const escape = (v: unknown) => String(v).replace(/&/g, "&amp;").replace(/</g, "&lt;");
const corridor = (over: Partial<SupplyCorridorDTO> = {}): SupplyCorridorDTO => ({
  id: "zeepipe", name: "Zeepipe", group: "norway", source_country: "NO",
  source: { place: "Kollsnes", lon: 4.8, lat: 60.5, position_quality: "scigrid_node" },
  operator: { operator_key: "NO-TSO-0001", name: "Gassco AS" },
  landing_points: [{ point_key: "ITP-1", name: "Zeebrugge", node_id: "n", lon: 3.2, lat: 51.3 }],
  into_market_areas: ["ZTP"], capacity: { firm_technical_kwh_d: 5.2e8, gas_day: "2026-12-14", citation: "ENTSOG" },
  status: "in_service", since: null, status_source: { citation: "ENTSOG" },
  geometry: { basis: "schematic", coordinates: [[4.8, 60.5], [3.2, 51.3]] },
  flow_series: [{ point_key: "ITP-1", operator_key: "BE", latest_flow: { energy_gwh_d: 482.4, gas_day_start_utc: "2026-12-14T05:00:00+00:00", source_system: "ENTSOG" } }],
  latest_flow_gwh_d: 482.4,
  ...over,
});

test("an in-service corridor: route, flow with its gas day, capacity, status, source, click hint", () => {
  const card = corridorHoverCard(corridor(), t);
  assert.equal(card.route, "Kollsnes → Zeebrugge (ZTP)");
  assert.equal(card.flow, "Latest flow 482 GWh/d (2026-12-14)");
  assert.equal(card.capacity, "Firm capacity 520 GWh/d (2026-12-14)");
  assert.equal(card.status, "In service");
  assert.equal(card.source, "Source: ENTSOG");
  assert.equal(card.simulated, null);
  assert.ok(card.action);
});

test("out of service, no flow, no capacity: says so and never invents a figure", () => {
  const card = corridorHoverCard(corridor({ status: "out_of_service", since: "2022-09-26", latest_flow_gwh_d: null, flow_series: [], capacity: null }), t);
  assert.equal(card.status, "Out of service since 2022-09-26");
  assert.equal(card.flow, "not published");
  assert.equal(card.capacity, null);
});

test("simulated data carries the mark, and the markup escapes the name", () => {
  const sim = corridor({ name: "A<b>", flow_series: [{ point_key: "p", operator_key: "o", latest_flow: { energy_gwh_d: 1, gas_day_start_utc: "2026-12-14T05:00:00Z", source_system: "simulated" } }] });
  const card = corridorHoverCard(sim, t);
  assert.ok(card.simulated);
  const html = corridorHoverHtml(card, escape);
  assert.match(html, /A&lt;b>/);
  assert.match(html, /data-corridor-hover/);
});

test("hover wording exists in zh", () => {
  for (const key of Object.keys(en).filter((k) => k.startsWith("map.corridor.hover.") || k.startsWith("map.key."))) assert.ok(zh[key], key);
});
