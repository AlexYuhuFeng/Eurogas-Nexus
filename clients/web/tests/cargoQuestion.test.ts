/**
 * The answer bar's cargo question: the words read into the server's request (en and zh), the
 * route it takes, the "Understood as / Assumed" presentation, the panel's states and the
 * hand-offs to the cargo study and to Reports. No figure is computed here: every number the
 * panel shows is the server's, and the parser and the panel's model hold no arithmetic.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test, { after } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type { CargoHypotheticalDTO } from "../src/api/cargoHypothetical.ts";
import { missingFields, parseArrival, parseCargoQuestion, parsePrice, parseVolume } from "../src/app/answer/cargoQuestion.ts";
import { routeQuery } from "../src/app/answer/route.ts";
import {
  assumedParts,
  cargoReportParams,
  productsLine,
  reportCargoFromSearch,
  requestFromQuestion,
  selectedRow,
  studyPrefill,
  understoodParts,
} from "../src/app/model/cargoHypothetical.ts";
import { exampleForm, formFromHypothetical, hypotheticalFromSearch } from "../src/app/model/cargoStudy.ts";
import { closeApiStoreHarness, loadApiStore } from "./support/apiStoreHarness.ts";

after(closeApiStoreHarness);

const OWNER = "if I have a DES cargo 140,000 m3 arriving tomorrow at NWE, how should I price it?";
const CONTEXT = { units: null, fx: null, glossary: [], bookAllowed: true, zh: false };

test("the owner's question is read word for word into the request", () => {
  const question = parseCargoQuestion(OWNER);
  assert.ok(question);
  assert.equal(question.term, "DES");
  assert.deepEqual(question.volume, { value: 140000, multiplier: "", unit: "m3", typed: "140,000 m3" });
  assert.deepEqual(question.arrival, { code: "tomorrow", typed: "tomorrow" });
  assert.equal(question.region, "NWE");
  assert.deepEqual(question.terminals, []);
  assert.equal(question.price, null);
  assert.deepEqual(missingFields(question), []);
  assert.deepEqual(requestFromQuestion(question), {
    delivery_term: "DES", volume: 140000, volume_multiplier: "", volume_unit: "m3", arrival: "tomorrow", region: "NWE",
  });
});

test("sizes: thousands separators, 140k, cbm, energy units and 万", () => {
  assert.deepEqual(parseVolume("140k cbm"), { value: 140, multiplier: "thousand", unit: "m3", typed: "140k cbm" });
  assert.equal(parseVolume("3.4 TBtu")?.unit, "TBtu");
  assert.equal(parseVolume("950 GWh")?.unit, "GWh");
  assert.equal(parseVolume("3,100,000 MMBtu")?.value, 3100000);
  assert.deepEqual(parseVolume("14万方"), { value: 14, multiplier: "ten_thousand", unit: "m3", typed: "14万方" });
  assert.equal(parseVolume("3,5 m3"), null, "a decimal comma is not read");
});

test("arrivals: tomorrow, a date, +N days, a month after an arrival word, Chinese", () => {
  assert.equal(parseArrival("arriving 14 Dec")?.code, "--12-14");
  assert.equal(parseArrival("ETA Dec 14th 2026")?.code, "2026-12-14");
  assert.equal(parseArrival("in 3 days")?.code, "+3");
  assert.equal(parseArrival("arriving in January")?.code, "--01");
  assert.equal(parseArrival("due Feb-27")?.code, "2027-02");
  assert.equal(parseArrival("明天到港")?.code, "tomorrow");
  assert.equal(parseArrival("12月20日到港")?.code, "--12-20");
  assert.equal(parseArrival("后天")?.code, "+2");
});

test("an offered price: a hub month with a premium, a fixed price, an HH formula", () => {
  assert.deepEqual(parsePrice("offered at TTF Jan minus 0.1")?.price, { mode: "index", benchmark: "TTF", benchmark_month: "--01", premium: -0.1 });
  assert.deepEqual(parsePrice("at TTF Jan-27 +0.2")?.price, { mode: "index", benchmark: "TTF", benchmark_month: "2027-01", premium: 0.2 });
  assert.deepEqual(parsePrice("at 30 EUR/MWh")?.price, { mode: "fixed", value: 30, unit: "per_mwh", currency: "EUR" });
  assert.deepEqual(parsePrice("@ $9.5/MMBtu")?.price, { mode: "fixed", value: 9.5, unit: "per_mmbtu", currency: "USD" });
  assert.deepEqual(parsePrice("at 75 p/th")?.price, { mode: "fixed", value: 75, unit: "p_th", currency: "GBP" });
  assert.deepEqual(parsePrice("priced at 115% HH + 2.5")?.price, { mode: "index", benchmark: "HH", slope_percent: 115, premium: 2.5 });
  // A hub alone is where the cargo goes, not a price.
  assert.equal(parsePrice("arriving at TTF"), null);
});

test("terminals, hubs and the TTF month in the price are told apart", () => {
  const question = parseCargoQuestion("suppose a DES cargo of 140k cbm arrives 14 Dec at Gate, priced at TTF Jan minus 0.1: what is it worth?");
  assert.ok(question);
  assert.deepEqual(question.terminals, ["Gate"]);
  assert.equal(question.arrival?.code, "--12-14", "Jan belongs to the price, not the arrival");
  assert.equal(question.price?.benchmark_month, "--01");
  assert.equal(question.priceTyped, "priced at TTF Jan minus 0.1");
  const fob = parseCargoQuestion("what if I have an FOB cargo 3.4 TBtu arriving in March into NBP with no slot, break-even?");
  assert.equal(fob?.term, "FOB");
  assert.equal(fob?.hub, "NBP");
  assert.equal(fob?.arrival?.code, "--03");
  assert.equal(fob?.slotHeld, false);
});

test("Chinese: 如果/假设, 到岸, 船货, 明天, 怎么定价/保本价/净回值", () => {
  const zh = parseCargoQuestion("如果我有一船到岸 DES 船货 14万方，明天到港西北欧，怎么定价？");
  assert.ok(zh);
  assert.equal(zh.term, "DES");
  assert.equal(zh.volume?.multiplier, "ten_thousand");
  assert.equal(zh.arrival?.code, "tomorrow");
  assert.equal(zh.region, "NWE");
  assert.ok(parseCargoQuestion("假设 FOB 船货 3.4 TBtu 12月20日到港，保本价是多少"));
  assert.ok(parseCargoQuestion("一船 DES 船货 140k m3 明天到，净回值？"));
});

test("routing: a cargo question is priced, not converted or asked; others are untouched", () => {
  const route = routeQuery(OWNER, CONTEXT);
  assert.equal(route.kind, "cargo");
  assert.equal(route.tier, 2);
  assert.notEqual(routeQuery("140000 m3 in MWh", CONTEXT).kind, "cargo");
  assert.notEqual(routeQuery("why is TTF up today?", CONTEXT).kind, "cargo");
  assert.notEqual(routeQuery("TTF", CONTEXT).kind, "cargo");
  // `?` in front still asks the model.
  assert.equal(routeQuery(`?${OWNER}`, CONTEXT).kind, "ask");
});

test("the minimum is asked for, never guessed", () => {
  const question = parseCargoQuestion("if I have an LNG cargo at NWE, how should I price it?");
  assert.ok(question);
  assert.deepEqual(missingFields(question), ["term", "volume", "arrival"]);
  assert.equal(requestFromQuestion(question), null);
});

test("Understood as and Assumed: each stated field as typed; the rest left to the server", () => {
  const question = parseCargoQuestion(OWNER)!;
  assert.deepEqual(understoodParts(question).map((part) => part.field), ["term", "volume", "arrival", "region"]);
  assert.deepEqual(understoodParts(question)[1].text, { key: "answer.cargo.part.volume", values: { volume: "140,000 m³" } });
  assert.deepEqual(assumedParts(question).map((item) => item.key), ["answer.cargo.assumed.price", "answer.cargo.assumed.slot", "answer.cargo.assumed.send_out"]);
});

const RESULT: CargoHypotheticalDTO = {
  request: {
    delivery_term: "DES", volume: 140000, volume_unit: "m3", energy_mwh: 910000, energy_mmbtu: 3105047.97,
    conversion: { value: 6.5, unit: "MWh per m3 of LNG", assumed: true, source: "desk assumption", override: "mwh_per_m3_lng" },
    arrival: { stated: "tomorrow", gas_day: "2026-12-15", month: "2026-12", assumed: null },
    region: { code: "NWE", countries: ["NL"], hubs: ["TTF"], declared_in: "x", assumed: false },
    hub: null, terminals: ["gate", "zeebrugge"], unresolved_terminals: [], price: null, price_offered: false, slot_held: null, product: "spot",
  },
  headline: {
    state: "priced", terminal_id: "gate", name: "Gate", hub: "TTF", simulated: true, no_winner: false, margin: null, products: ["DA", "BOM"],
    break_even: { native: { value: 70.8393, unit: "EUR/MWh" }, eur_mwh: { value: 70.8393, unit: "EUR/MWh" }, usd_mmbtu: { value: 24.0827, unit: "USD/MMBtu", rate: 1.16, rate_source: "ECB" }, not_converted: [] },
  },
  rows: [
    {
      rank: 1, terminal_id: "gate", name: "Gate", hub: "TTF", currency: "EUR", country: "NL", reason: null,
      size: { held: false, fits: null }, delivered: { delivered_mwh: 910000, sent_out_mwh: 905450, gas_in_kind_pct: 0.5, boil_off: "seller" },
      send_out: { rate_source: "assumption: 20 send-out days", pricing: { segments: [
        { product: "DA", basis: "gas day", first_day: "2026-12-15", last_day: "2026-12-15", days: 1, mwh: 45272.5, price: 74, input_class: "indicative", simulated: false, source: "TTF DA", as_of: null },
        { product: "BOM", basis: "balance of month", first_day: "2026-12-16", last_day: "2026-12-31", days: 16, mwh: 724360, price: 73, input_class: "simulated", simulated: true, source: "TTF BOM", as_of: null },
      ], missing_days: [], simulated: true, price: 72.6, unit: "EUR/MWh" } },
      basis: { view: "send_out", hub_price: 72.6, unit: "EUR/MWh", input_class: "simulated", source: "TTF send-out", simulated: true },
      break_even: { native: { value: 70.8393, unit: "EUR/MWh" }, eur_mwh: { value: 70.8393, unit: "EUR/MWh" }, usd_mmbtu: { value: 24.0827, unit: "USD/MMBtu" }, not_converted: [] },
      margin: null,
      cost_lines: [{ key: "regas", per_mwh: -0.95, total: -864500, input_class: "firm_mark", source: "firm_terms" }],
      not_held: [{ key: "demurrage", text: "Laytime and demurrage: not assessed" }],
      grade: "simulated", simulated: true,
      what_if_change: { kind: "add_cargo", at: "gate", energy_mwh: 910000, arrival_day: "2026-12-15", send_out_mwh_per_day: 45500 },
      what_if_notes: [],
      arrival_month_view: { month: "2026-12", hub_price: 42, reason: null, break_even: null },
    },
    {
      rank: null, terminal_id: "zeebrugge", name: "Zeebrugge", hub: "ZTP", currency: "EUR", country: "BE", reason: "no_hub_price",
      size: null, delivered: { delivered_mwh: 910000, sent_out_mwh: null, gas_in_kind_pct: null, boil_off: "seller" }, send_out: {},
      basis: { view: "send_out", hub_price: null, unit: "EUR/MWh", input_class: "missing", source: "", simulated: false },
      break_even: null, margin: null, cost_lines: [], not_held: [], grade: "missing", simulated: false,
      what_if_change: null, what_if_notes: [{ key: "not_priced", text: "x" }],
      arrival_month_view: { month: "2026-12", hub_price: null, reason: "no_hub_price", break_even: null },
    },
  ],
  excluded: [{ terminal_id: "small", name: "Small FSRU", hub: "THE", reason: "too_large", detail: "largest class held med_max" }],
  assumptions: [{ key: "send_out", text: "20 send-out days where no slot or tariff states them.", override: "send_out_days" }],
  best_terminal_id: "gate", no_winner: false, blocked: null, simulated: true, as_of_utc: "2026-12-14T10:00:00+00:00", fx_method: "spot", reporting_currency: "EUR",
};

test("the panel's model only arranges the server's rows and figures", () => {
  assert.equal(selectedRow(RESULT, null)?.terminal_id, "gate");
  assert.equal(selectedRow(RESULT, "zeebrugge")?.terminal_id, "gate", "an unpriced row is never the chosen one");
  assert.equal(productsLine(RESULT.rows[0]), "DA, BOM");
  const prefill = studyPrefill(RESULT);
  assert.deepEqual(prefill, { term: "DES", arrival_month: "2026-12", q_load_mmbtu: 3105047.97, terminal_ids: ["gate"], price: null });
});

test("the cargo study opens pre-filled from the answer", () => {
  const search = `?task=netback&hypothetical=${encodeURIComponent(JSON.stringify({ ...studyPrefill(RESULT), price: { mode: "index", benchmark: "TTF", benchmark_month: "2027-01", premium: -0.1 } }))}`;
  const handed = hypotheticalFromSearch(search);
  assert.ok(handed);
  const form = formFromHypothetical(exampleForm(new Date("2026-12-14T00:00:00Z")), handed);
  assert.equal(form.term, "DES");
  assert.equal(form.arrivalMonth, "2026-12");
  assert.equal(form.cargoSize, "3105047.97");
  assert.deepEqual(form.terminalIds, ["gate"]);
  assert.equal(form.desPricingMode, "index");
  assert.equal(form.desPremium, "-0.1");
  assert.equal(form.pricingMonth, "2027-01");
  assert.equal(hypotheticalFromSearch("?hypothetical=not-json"), null);
});

test("Open as report hands the same request to Reports", () => {
  const request = requestFromQuestion(parseCargoQuestion(OWNER)!)!;
  const params = cargoReportParams(OWNER, request);
  const search = `?workspace=research&task=reports&${new URLSearchParams(params).toString()}`;
  assert.deepEqual(reportCargoFromSearch(search), { question: OWNER, cargo: request });
  assert.equal(reportCargoFromSearch("?task=netback&cargo=%7B%7D"), null);
  const source = readFileSync(new URL("../src/components/ReportsWorkspace.tsx", import.meta.url), "utf8");
  assert.match(source, /sections: \["cargo_hypothetical"\]/);
});

test("the row and the panel: understood, missing, running, error, answer", async () => {
  const harness = await loadApiStore();
  const { CargoRow, CargoPanel } = await harness.load<typeof import("../src/components/CargoAnswer.tsx")>("/src/components/CargoAnswer.tsx");
  const question = parseCargoQuestion(OWNER)!;
  const row = renderToStaticMarkup(React.createElement("ul", { role: "listbox" },
    React.createElement(CargoRow, { question, active: true, onHover: () => {}, onChoose: () => {} })));
  assert.match(row, /role="option"/);
  assert.match(row, /data-answer-kind="cargo"/);
  assert.match(row, /answer\.cargo\.understood/);
  assert.match(row, /answer\.cargo\.offer/);
  const controller = (state: unknown) => ({ state, allowed: true, permissions: ["market.read", "portfolio.read"], whatIf: { status: "idle" }, openWhatIf: () => {}, closeWhatIf: () => {}, start: () => {}, update: () => {}, choose: () => {}, retry: () => {}, close: () => {} }) as never;
  const render = (state: unknown) => renderToStaticMarkup(React.createElement(CargoPanel, { controller: controller(state), onOpenStudy: () => {}, onOpenReport: () => {} }));
  const missing = render({ status: "editing", text: "q", question: { ...question, volume: null }, missing: ["volume"] });
  assert.match(missing, /data-cargo-missing="volume"/);
  assert.match(missing, /answer\.cargo\.assumed_before/);
  assert.match(render({ status: "running", text: "q", question }), /answer\.cargo\.running/);
  assert.match(render({ status: "error", text: "q", question, reason: "forbidden" }), /data-cargo-error="forbidden"/);
  const done = render({ status: "done", text: "q", question, result: RESULT, chosen: null });
  assert.match(done, /data-cargo-headline="true"/);
  assert.match(done, /70\.84/);
  assert.match(done, /24\.08/);
  assert.match(done, /data-state="simulated"/);
  assert.match(done, /data-cargo-ranked="true"/);
  assert.match(done, /data-cost-line="regas"/);
  assert.match(done, /data-not-held="demurrage"/);
  assert.match(done, /data-product="DA"/);
  assert.match(done, /data-product="BOM"/);
  assert.match(done, /answer\.cargo\.open_study/);
  assert.match(done, /answer\.cargo\.open_report/);
  assert.match(done, /data-cargo-left-out="true"/);
  // The panel's inputs and tables are reachable from the keyboard.
  assert.match(done, /<input/);
  assert.match(done, /tabindex="0"/);
});

test("no figure is computed on the client: the parser and the panel hold no arithmetic", () => {
  for (const file of ["../src/app/answer/cargoQuestion.ts", "../src/app/model/cargoHypothetical.ts", "../src/components/CargoAnswer.tsx", "../src/app/hooks/useCargoAnswer.ts"]) {
    const code = readFileSync(new URL(file, import.meta.url), "utf8")
      .split("\n")
      .filter((line) => !/^\s*(\*|\/\/|\/\*)/.test(line))
      .join("\n");
    for (const forbidden of [/Math\./, /\.toFixed\(/, /\.toPrecision\(/, /parseFloat\(/, /[\w)\]]\s[*/]\s[\w(]/, /[\w)\]]\s[+-]\s[\w(]/]) {
      assert.ok(!forbidden.test(code), `${file} must not compute (${forbidden})`);
    }
  }
});

test("en and zh hold the same cargo keys", () => {
  const en = JSON.parse(readFileSync(new URL("../src/i18n/en.json", import.meta.url), "utf8")) as Record<string, string>;
  const zh = JSON.parse(readFileSync(new URL("../src/i18n/zh.json", import.meta.url), "utf8")) as Record<string, string>;
  const keys = (table: Record<string, string>) => Object.keys(table).filter((key) => key.startsWith("answer.cargo.") || key === "answer.tag.cargo" || key === "reports.cargo_failed").sort();
  assert.deepEqual(keys(en), keys(zh));
  assert.ok(keys(en).length > 60);
  const panel = readFileSync(new URL("../src/components/CargoAnswer.tsx", import.meta.url), "utf8");
  for (const match of panel.matchAll(/t\("(answer\.cargo\.[\w.]+)"/g)) assert.ok(match[1] in en, `${match[1]} is translated`);
});
