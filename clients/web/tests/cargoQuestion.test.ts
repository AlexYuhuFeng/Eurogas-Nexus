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
import { missingFields, parseArrival, parseCargoQuestion, parseOrigin, parsePrice, parseVolume } from "../src/app/answer/cargoQuestion.ts";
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

const OWNER_SENTENCE = "If I have a cargo from the United States coming roughly next week, 175,000 m3, where should I regas it? How should I price it";
const OWNER = "if I have a DES cargo 140,000 m3 arriving tomorrow at NWE, how should I price it?";
const NOW = new Date("2026-12-15T12:00:00Z"); // Tuesday; next week is Mon 21 to Sun 27 Dec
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
  assert.equal(parseArrival("arriving in January", NOW)?.code, "2027-01-01", "a month is a window from its first gas day");
  assert.equal(parseArrival("arriving in January", NOW)?.window?.days, 31);
  assert.equal(parseArrival("due Feb-27", NOW)?.code, "2027-02-01");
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
  assert.equal(fob?.arrival?.code, "2027-03-01");
  assert.equal(fob?.arrival?.window?.days, 31);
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

test("nothing blocks: what is left out is a stated default and the server answers a range", () => {
  const question = parseCargoQuestion("if I have an LNG cargo at NWE, how should I price it?")!;
  assert.ok(question);
  assert.deepEqual(missingFields(question), []);
  assert.equal(question.termAssumed, true);
  assert.deepEqual(requestFromQuestion(question), { delivery_term: "DES", region: "NWE" });
  assert.deepEqual(assumedParts(question).map((item) => item.key).slice(0, 3), ["answer.cargo.assumed.term", "answer.cargo.assumed.size", "answer.cargo.assumed.arrival"]);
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


// ------------------------------------------------------------------ the owner's sentence (15 Dec 2026)

test("the owner's sentence: size, next week as a window, DES assumed, origin, all terminals, both intents", () => {
  const question = parseCargoQuestion(OWNER_SENTENCE, NOW)!;
  assert.ok(question);
  assert.equal(question.volume?.value, 175000);
  assert.equal(question.volume?.unit, "m3");
  assert.deepEqual(question.arrival?.window, { first: "2026-12-21", last: "2026-12-27", days: 7 });
  assert.equal(question.term, "DES");
  assert.equal(question.termAssumed, true);
  assert.deepEqual(question.origin, { typed: "United States", query: "United States" });
  assert.deepEqual(question.intents, { where: true, price: true });
  assert.equal(question.region, null);
  assert.deepEqual(missingFields(question), []);
  assert.deepEqual(requestFromQuestion(question), {
    delivery_term: "DES", volume: 175000, volume_multiplier: "", volume_unit: "m3",
    arrival: "2026-12-21", arrival_window_days: 7, origin: "United States", region: "ALL",
  });
  const fields = understoodParts(question).map((part) => part.field);
  assert.deepEqual(fields, ["term", "volume", "arrival", "origin", "region"]);
  assert.equal(understoodParts(question)[0].text.key, "answer.cargo.part.term_assumed");
  assert.equal(understoodParts(question)[4].text.key, "answer.cargo.part.region_all_assumed");
  assert.equal(routeQuery(OWNER_SENTENCE, { ...CONTEXT, now: NOW }).kind, "cargo");
});

const PHRASES: [string, string, string | undefined, number | undefined][] = [
  // [typed, code, last gas day of the window, days]
  ["next week", "2026-12-21", "2026-12-27", 7],
  ["roughly next week", "2026-12-21", "2026-12-27", 7],
  ["this week", "2026-12-15", "2026-12-20", 6],
  ["the week after next", "2026-12-28", "2027-01-03", 7],
  ["in two weeks", "+14", undefined, undefined],
  ["in 10 days", "+10", undefined, undefined],
  ["about in 3 days", "+3", undefined, undefined],
  ["end of the month", "2026-12-25", "2026-12-31", 7],
  ["early January", "2027-01-01", "2027-01-10", 10],
  ["mid-Jan", "2027-01-11", "2027-01-20", 10],
  ["late January", "2027-01-21", "2027-01-31", 11],
  ["first half of Jan", "2027-01-01", "2027-01-15", 15],
  ["H1 Jan", "2027-01-01", "2027-01-15", 15],
  ["Jan", "2027-01-01", "2027-01-31", 31],
  ["approx. 22 Dec", "--12-22", undefined, undefined],
  ["22/12", "--12-22", undefined, undefined],
  ["20-27 Dec", "2026-12-20", "2026-12-27", 8],
  ["20 to 27 December", "2026-12-20", "2026-12-27", 8],
  ["20–27 Dec", "2026-12-20", "2026-12-27", 8],
  ["w/c 21 Dec", "2026-12-21", "2026-12-27", 7],
  ["~ 28 Dec - 3 Jan", "2026-12-28", "2027-01-03", 7],
  ["next Tuesday", "2026-12-22", undefined, undefined],
  ["circa tomorrow", "tomorrow", undefined, undefined],
  ["下周", "2026-12-21", "2026-12-27", 7],
  ["12月20日到港", "--12-20", undefined, undefined],
];

test("arrival phrases a trader types become windows by the gas-day calendar, hedges ignored", () => {
  for (const [typed, code, last, days] of PHRASES) {
    const read = parseArrival(typed, NOW, true);
    assert.ok(read, typed);
    assert.equal(read.code, code, typed);
    assert.equal(read.window?.last, last, typed);
    assert.equal(read.window?.days, days, typed);
  }
  // "20-27 Dec" is the window 20 to 27, never the 27th alone.
  assert.equal(parseArrival("20-27 Dec", NOW)?.window?.first, "2026-12-20");
  // The gas day, not the browser's date: 03:00 UTC on 15 Dec is still gas day 14 Dec in winter.
  assert.equal(parseArrival("this week", new Date("2026-12-15T03:00:00Z"))?.code, "2026-12-14");
  assert.equal(parseArrival("31 Feb", NOW), null);
});

test("the same phrases are read inside a question", () => {
  const question = parseCargoQuestion("a DES cargo of 175,000 m3 arriving 20-27 Dec at NWE, how should I price it?", NOW)!;
  assert.deepEqual(question.arrival?.window, { first: "2026-12-20", last: "2026-12-27", days: 8 });
  assert.equal(question.volume?.value, 175000);
  assert.equal(parseCargoQuestion("what if I have a cargo, say 170,000 m3, w/c 21 Dec, where do I regas it", NOW)?.arrival?.window?.days, 7);
});

test("origin and delivery term: from/ex/lifting, FOB phrases, no weekday or month as a place", () => {
  assert.equal(parseOrigin("a cargo from Sabine Pass next week")?.query, "Sabine Pass");
  assert.equal(parseOrigin("a cargo from USGC")?.query, "USGC");
  assert.equal(parseOrigin("a cargo from Qatar")?.query, "Qatar");
  assert.equal(parseOrigin("a cargo from Nigeria")?.query, "Nigeria");
  assert.deepEqual(parseOrigin("a cargo from Norway (Hammerfest)"), { typed: "Norway (Hammerfest)", query: "Hammerfest" });
  assert.equal(parseOrigin("a cargo ex Sabine Pass")?.query, "Sabine Pass");
  assert.equal(parseOrigin("a cargo from Monday"), null);
  assert.equal(parseOrigin("a cargo from 22 Dec"), null);
  const fob = parseCargoQuestion("I can buy FOB 3.4 TBtu lifting from Sabine Pass in March, what is it worth?", NOW)!;
  assert.equal(fob.term, "FOB");
  assert.equal(fob.termAssumed, false);
  assert.equal(fob.origin?.query, "Sabine Pass");
  const des = parseCargoQuestion("a cargo coming to Europe, 140k m3 tomorrow, where should I regas it?", NOW)!;
  assert.equal(des.term, "DES");
  assert.equal(des.termAssumed, true);
});

test("sizes: every thousands style, repeated numbers, every unit", () => {
  for (const typed of ["175,000 m3", "175.000 m3", "175 000 m3", "175k m3", "175000 cbm", "175,000 m³", "175 thousand m3"]) {
    assert.equal(parseVolume(typed)?.value === 175000 || (parseVolume(typed)?.value === 175 && parseVolume(typed)?.multiplier === "thousand"), true, typed);
  }
  assert.equal(parseVolume("3.4 TBtu")?.value, 3.4, "a lone dot group of an energy unit is decimals");
  assert.equal(parseVolume("3.100.000 MMBtu")?.value, 3100000);
  assert.equal(parseVolume("950 GWh")?.unit, "GWh");
  assert.equal(parseVolume("175,000 m3 or 170,000 m3")?.value, 175000, "the first stated size");
  assert.equal(parseCargoQuestion("a cargo of 175,000 m3 or 170,000 m3 next week, how should I price it?", NOW)?.volume?.value, 175000);
});

// ------------------------------------------------------------------ bounded work

const BUDGET_MS = 50;

function timed(label: string, run: () => unknown): void {
  run(); // warm up
  const start = performance.now();
  run();
  const elapsed = performance.now() - start;
  assert.ok(elapsed < BUDGET_MS, `${label} took ${elapsed.toFixed(1)} ms (budget ${BUDGET_MS} ms)`);
}

test("the parser is linear and bounded on adversarial input", () => {
  const inputs: Record<string, string> = {
    "10,000 chars of a size and a week": "175,000 m3 next week ".repeat(500),
    "the question pasted twice": `${OWNER_SENTENCE} ${OWNER_SENTENCE}`.repeat(30),
    "5,000 characters of text": "if I have a cargo from the United States arriving roughly next week where should I regas it ".repeat(55),
    "a long run of digits": `cargo ${"9".repeat(10000)} m3`,
    "a long run of spaces": `if cargo 175 ${" ".repeat(10000)} m3 price`,
    "a long run of grouped digits": `cargo ${"175,000,".repeat(1500)} m3 price`,
    "capitalised words": `cargo at ${"Gate Of Zee ".repeat(800)} price`,
    "origins": `cargo ${"from Qatar ".repeat(900)} price`,
    "ranges": `cargo ${"20-27 Dec ".repeat(1000)} price`,
    "a range of years": "cargo 1-99999999 Dec price",
    "hedges": `cargo ${"roughly about ~ ".repeat(700)} next week price`,
    "dots and commas": `cargo ${"1.000.000,".repeat(1000)} m3`,
    "Chinese": `如果 船货 ${"14万方 明天 ".repeat(800)}`,
  };
  for (const [label, text] of Object.entries(inputs)) {
    timed(label, () => parseCargoQuestion(text, NOW));
    timed(`${label} (route)`, () => routeQuery(text, { ...CONTEXT, now: NOW }));
    timed(`${label} (arrival)`, () => parseArrival(text, NOW, true));
  }
});

test("the work is bounded: input cut, nothing generated by the question grows with it", () => {
  const question = parseCargoQuestion(`cargo 175,000 m3 next week price ${"at Gate Zee Fos Dunkirk ".repeat(400)}`, NOW)!;
  assert.ok(question.terminals.length <= 20, "the terminals one question names are capped");
  const tail = parseCargoQuestion(`${"x ".repeat(3000)}cargo 175,000 m3 next week price`, NOW);
  assert.equal(tail, null, "text beyond the cap is not read");
});

test("audit: no nested quantifier and no loop over days in the parser sources", () => {
  for (const file of ["../src/app/answer/cargoQuestion.ts", "../src/app/answer/arrivalPhrase.ts"]) {
    const code = readFileSync(new URL(file, import.meta.url), "utf8");
    for (const bad of ["(.*)+", "(.+)+", "(\\w+)*", "(\\s*)*", "(\\d+)+", ".*.*"]) assert.ok(!code.includes(bad), `${file} holds ${bad}`);
    assert.ok(!/\bwhile\s*\(/.test(code), `${file} has no while loop`);
  }
  const arrival = readFileSync(new URL("../src/app/answer/arrivalPhrase.ts", import.meta.url), "utf8");
  const loops = arrival.match(/\bfor\s*\(/g) ?? [];
  assert.equal(loops.length, 1, "the only loop is over this year and next");
  assert.match(arrival, /for \(const year of \[thisYear, thisYear \+ 1\]\)/);
});

test("typing issues no request: the bar parses locally, the server is asked once on Enter, and a newer ask aborts the older", async () => {
  const sent: string[] = [];
  const original = globalThis.fetch;
  globalThis.fetch = (async (input: unknown) => { sent.push(String(input)); return new Response("{}"); }) as typeof fetch;
  try {
    const typed = OWNER_SENTENCE.slice(0, 120);
    let cargoReads = 0;
    for (let length = 1; length <= typed.length; length += 1) {
      if (routeQuery(typed.slice(0, length), { ...CONTEXT, now: NOW }).kind === "cargo") cargoReads += 1;
    }
    assert.ok(cargoReads > 0, "the question is recognised while typing");
    assert.equal(sent.length, 0, "no request while typing");
  } finally {
    globalThis.fetch = original;
  }
  const palette = readFileSync(new URL("../src/components/CommandPalette.tsx", import.meta.url), "utf8");
  assert.equal((palette.match(/cargo\?\.start\(/g) ?? []).length, 1, "start is called from one place: choosing the cargo row");
  const hook = readFileSync(new URL("../src/app/hooks/useCargoAnswer.ts", import.meta.url), "utf8");
  assert.match(hook, /abort\.current\?\.abort\(\);\s*closeWhatIf\(\);/, "a newer request aborts the one before it");
  for (const file of ["../src/app/answer/cargoQuestion.ts", "../src/app/answer/arrivalPhrase.ts", "../src/app/answer/route.ts"]) {
    assert.ok(!/\bfetch\(|api\./.test(readFileSync(new URL(file, import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, "")), `${file} makes no request`);
  }
});

test("filling a field narrows the request: an arrival day drops the window, a terminal drops the all-terminals default", () => {
  const question = parseCargoQuestion(OWNER_SENTENCE, NOW)!;
  const wide = requestFromQuestion(question);
  assert.equal(wide.arrival_window_days, 7);
  assert.equal(wide.region, "ALL");
  const day = requestFromQuestion({ ...question, arrival: parseArrival("22 Dec", NOW, true) });
  assert.equal(day.arrival, "--12-22");
  assert.equal(day.arrival_window_days, undefined);
  const gate = requestFromQuestion({ ...question, terminals: ["Gate"] });
  assert.deepEqual(gate.terminals, ["Gate"]);
  assert.equal(gate.region, undefined);
  const fob = requestFromQuestion({ ...question, term: "FOB", termAssumed: false });
  assert.equal(fob.delivery_term, "FOB");
  const offered = requestFromQuestion({ ...question, price: parsePrice("at TTF Jan minus 0.1")?.price ?? null });
  assert.equal(offered.price?.benchmark, "TTF");
});

test("the panel answers a range first, then where to regas, then invites the details that narrow it", async () => {
  const harness = await loadApiStore();
  const { CargoPanel } = await harness.load<typeof import("../src/components/CargoAnswer.tsx")>("/src/components/CargoAnswer.tsx");
  const question = parseCargoQuestion(OWNER_SENTENCE, NOW)!;
  const end = (value: number, id: string, name: string, hub: string, gas_day: string) => ({ value, terminal_id: id, name, hub, gas_day, simulated: true });
  const result: CargoHypotheticalDTO = {
    ...RESULT,
    range: { unit: "EUR/MWh", days: ["2026-12-21", "2026-12-24", "2026-12-27"], terminals: 2, considered: 4, not_priced: { no_hub_price: 2 }, best: { terminal_id: "gate", name: "Gate", hub: "TTF", ends: { min: end(73.1, "gate", "Gate", "TTF", "2026-12-21"), max: end(73.4, "gate", "Gate", "TTF", "2026-12-27") } }, others_terminals: 1, others: { min: end(70.2, "fos", "Fos Cavaou", "PEG", "2026-12-21"), max: end(70.9, "fos", "Fos Cavaou", "PEG", "2026-12-27") }, simulated: true, margin: {}, break_even: { min: end(73.1, "gate", "Gate", "TTF", "2026-12-21"), max: end(74.6, "fos", "Fos Cavaou", "PEG", "2026-12-27") } },
    where: { state: "priced", terminal_id: "gate", name: "Gate", hub: "TTF", considered: 2, priced: 2, no_winner: false, text: "x", ranked: [{ rank: 1, terminal_id: "gate", name: "Gate", hub: "TTF", break_even_eur_mwh: 73.1, simulated: true }, { rank: 2, terminal_id: "fos", name: "Fos Cavaou", hub: "PEG", break_even_eur_mwh: 74.6, simulated: true }] },
    window: { first_gas_day: "2026-12-21", last_gas_day: "2026-12-27", days: 7, requested_days: 7, capped: false, max_days: 31, priced_at: "first_mid_last", priced_days: ["2026-12-21", "2026-12-24", "2026-12-27"], best_changes: false, last_day: { gas_day: "2026-12-27", best_terminal_id: "gate", headline: RESULT.headline, rows: [] } },
  };
  const controller = { state: { status: "done", text: OWNER_SENTENCE, question, result, chosen: null }, allowed: true, permissions: ["market.read"], whatIf: { status: "idle" }, openWhatIf: () => {}, closeWhatIf: () => {}, start: () => {}, update: () => {}, choose: () => {}, retry: () => {}, close: () => {} } as never;
  const html = renderToStaticMarkup(React.createElement(CargoPanel, { controller, onOpenStudy: () => {}, onOpenReport: () => {} }));
  assert.doesNotMatch(html, /data-cargo-missing/, "never 'Still needed'");
  assert.match(html, /answer\.cargo\.title\.both/);
  assert.match(html, /data-cargo-range-headline="true"/);
  assert.match(html, /data-cargo-where="true"/);
  assert.match(html, /data-cargo-window="true"/);
  assert.match(html, /data-cargo-term-assumed="true"/);
  assert.match(html, /data-cargo-narrow="true"/);
  assert.match(html, /data-cargo-range-others="true"/);
  assert.match(html, /data-cargo-range-coverage="true"/);
  assert.match(html, /answer\.cargo\.range\.meaning/);
  // The simulated chip sits inline inside the headline's strong, never as a block of its own.
  assert.match(html, /<strong>answer\.cargo\.range\.best[^<]*[^]*?<span class="ds-cell-mark" data-state="simulated"[^]*?<\/strong>/);
  // Assumed inputs are tagged where they are, under one grid.
  assert.equal((html.match(/class="cargo-answer-assumed-tag"/g) ?? []).length, 2, "term and where are tagged assumed");
  assert.match(html, /data-cargo-term-assumed="true"/);
  assert.match(html, /data-state="simulated"/);
  assert.ok(html.indexOf("data-cargo-range-headline") < html.indexOf("data-cargo-where"), "range, then where");
  assert.ok(html.indexOf("data-cargo-where") < html.indexOf("data-cargo-headline"), "where, then price");
  assert.ok(html.indexOf("data-cargo-headline") < html.indexOf("data-cargo-narrow"), "price, then the invitation to narrow");
  // Before the server answers, the assumptions already stand and nothing is asked for.
  const running = renderToStaticMarkup(React.createElement(CargoPanel, { controller: { ...(controller as object), state: { status: "running", text: OWNER_SENTENCE, question } } as never, onOpenStudy: () => {}, onOpenReport: () => {} }));
  assert.match(running, /answer\.cargo\.assumed_before/);
  assert.doesNotMatch(running, /data-cargo-missing/);
});

test("the new panel keys exist in en and zh", () => {
  const en = JSON.parse(readFileSync(new URL("../src/i18n/en.json", import.meta.url), "utf8")) as Record<string, string>;
  const zh = JSON.parse(readFileSync(new URL("../src/i18n/zh.json", import.meta.url), "utf8")) as Record<string, string>;
  const model = readFileSync(new URL("../src/app/model/cargoHypothetical.ts", import.meta.url), "utf8");
  const panel = readFileSync(new URL("../src/components/CargoAnswer.tsx", import.meta.url), "utf8");
  for (const match of `${model}${panel}`.matchAll(/"(answer\.cargo\.[\w.]+)"/g)) {
    assert.ok(match[1] in en, `${match[1]} in en`);
    assert.ok(match[1] in zh, `${match[1]} in zh`);
  }
});
