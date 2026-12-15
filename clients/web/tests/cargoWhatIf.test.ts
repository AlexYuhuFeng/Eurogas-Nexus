/**
 * "See it in the whole book" from the cargo answer, and the study's pre-fill on every hand-off.
 * The server builds each row's `add_cargo` change from its own figures; the client forwards that
 * object as it is (no figure is worked out here), shows what the server says about the mapping
 * (the hub fallback, a price not carried), and gates the action on the permission it needs.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test, { after } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import type { CargoHypotheticalDTO, CargoHypotheticalRowDTO } from "../src/api/cargoHypothetical.ts";
import type { WholeBookAddCargoBody } from "../src/api/wholeBook.ts";
import { askWholeBook } from "../src/app/model/cargoWhatIfRun.ts";
import { studyPrefill, whatIfAction, whatIfOffer } from "../src/app/model/cargoHypothetical.ts";
import { exampleForm, formFromHypothetical, pendingHypothetical } from "../src/app/model/cargoStudy.ts";
import { closeApiStoreHarness, loadApiStore } from "./support/apiStoreHarness.ts";

after(closeApiStoreHarness);

const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");

const CHANGE: WholeBookAddCargoBody = {
  kind: "add_cargo",
  at: "gate",
  energy_mwh: 910000,
  arrival_day: "2026-12-15",
  send_out_mwh_per_day: 45500,
  price_terms: { basis: "fixed", unit: "EUR/MWh", fixed_price: 60 },
};
const HUB_NOTE = { key: "hub_fallback", hub: "TTF", terminal: "Gate", text: "Added at the hub TTF: the what-if has no terminal record for Gate." };

const row = (over: Partial<CargoHypotheticalRowDTO> = {}): CargoHypotheticalRowDTO => ({
  rank: 1, terminal_id: "gate", name: "Gate", hub: "TTF", currency: "EUR", country: "NL", reason: null,
  size: null, delivered: { delivered_mwh: 910000, sent_out_mwh: 905450, gas_in_kind_pct: 0.5, boil_off: "seller" },
  send_out: { rate_mwh_per_day: 45500, rate_source: "x", pricing: { segments: [], missing_days: [], simulated: false, price: 70, unit: "EUR/MWh" } },
  basis: { view: "send_out", hub_price: 70, unit: "EUR/MWh", input_class: "simulated", source: "TTF", simulated: false },
  break_even: { native: { value: 70, unit: "EUR/MWh" }, eur_mwh: { value: 70, unit: "EUR/MWh" }, usd_mmbtu: { value: 24, unit: "USD/MMBtu" }, not_converted: [] },
  margin: null, cost_lines: [], not_held: [], grade: "indicative", simulated: false,
  what_if_change: CHANGE, what_if_notes: [], what_if_at: { kind: "terminal", id: "gate" },
  arrival_month_view: { month: "2026-12", hub_price: 70, reason: null, break_even: null },
  ...over,
});

const RESULT = {
  request: {
    delivery_term: "DES", volume: 140000, volume_unit: "m3", energy_mwh: 910000, energy_mmbtu: 3105047.97, conversion: null,
    arrival: { stated: "tomorrow", gas_day: "2026-12-15", month: "2026-12", assumed: null }, region: null, hub: null,
    terminals: ["gate", "fos-cavaou"], unresolved_terminals: [], price: null, price_offered: false, slot_held: null, product: "spot",
  },
  headline: { state: "priced", terminal_id: "gate", name: "Gate", hub: "TTF", break_even: row().break_even, margin: null, simulated: false, no_winner: false },
  rows: [row(), row({ rank: 2, terminal_id: "fos-cavaou", name: "Fos Cavaou", hub: "PEG", what_if_change: { ...CHANGE, at: "PEG" }, what_if_notes: [{ ...HUB_NOTE, hub: "PEG", terminal: "Fos Cavaou" }] })],
  excluded: [], assumptions: [], best_terminal_id: "gate", no_winner: false, blocked: null, simulated: false,
  as_of_utc: "2026-12-14T10:00:00+00:00", fx_method: "spot", reporting_currency: "EUR",
} as unknown as CargoHypotheticalDTO;

const BOOK = ["market.read", "portfolio.read"];

test("the action forwards the server's own change object, wrapped as the whole-book question", () => {
  const action = whatIfAction(RESULT.rows[0], BOOK);
  assert.ok(action && action.state === "ready");
  // The very object the server built: nothing re-derived, rounded or re-keyed on the client.
  assert.equal(action.body.changes[0], RESULT.rows[0].what_if_change);
  assert.deepEqual(action.body, { changes: [CHANGE], limits: { hubs: null, books: null, fixed: [] } });
});

test("the action follows the selected row, and carries what the server says about the mapping", () => {
  const second = whatIfAction(RESULT.rows[1], BOOK);
  assert.ok(second && second.state === "ready");
  assert.equal((second.body.changes[0] as WholeBookAddCargoBody).at, "PEG");
  assert.deepEqual(second.notes.map((note) => note.key), ["hub_fallback"]);
  assert.equal(whatIfAction(null, BOOK), null);
});

test("the action is blocked, with its reason, without portfolio.read or when the server held no change", () => {
  const forbidden = whatIfAction(RESULT.rows[0], ["market.read"]);
  assert.deepEqual(forbidden && [forbidden.state, forbidden.state === "blocked" ? forbidden.reason : null], ["blocked", "forbidden"]);
  const none = whatIfAction(row({ what_if_change: null, what_if_notes: [{ key: "not_des", text: "x" }] }), BOOK);
  assert.deepEqual(none && [none.state, none.state === "blocked" ? none.reason : null], ["blocked", "unavailable"]);
  assert.deepEqual(none?.notes.map((note) => note.key), ["not_des"]);
});

test("the panel shows the action for the selected row, disabled with a reason when it cannot be used", async () => {
  const harness = await loadApiStore();
  const { CargoPanel } = await harness.load<typeof import("../src/components/CargoAnswer.tsx")>("/src/components/CargoAnswer.tsx");
  const question = { term: "DES", termAssumed: false, origin: null, intents: { where: false, price: true }, volume: { value: 140000, multiplier: "", unit: "m3", typed: "140,000 m3" }, arrival: { code: "tomorrow", typed: "tomorrow" }, region: "NWE", hub: null, terminals: [], price: null, priceTyped: null, slotHeld: null };
  const render = (permissions: string[], chosen: string | null, whatIf: unknown = { status: "idle" }) =>
    renderToStaticMarkup(React.createElement(CargoPanel, {
      controller: { state: { status: "done", text: "q", question, result: RESULT, chosen }, allowed: true, permissions, whatIf, openWhatIf: () => {}, closeWhatIf: () => {}, start: () => {}, update: () => {}, choose: () => {}, retry: () => {}, close: () => {} } as never,
      onOpenStudy: () => {},
      onOpenReport: () => {},
    }));
  const ready = render(BOOK, null);
  assert.match(ready, /data-cargo-whatif-action="ready"/);
  assert.match(ready, /answer\.cargo\.whatif\.open/);
  assert.doesNotMatch(ready, /data-cargo-whatif-reason/);
  // The selected row's own note shows beside the action: the hub it was added at.
  const fos = render(BOOK, "fos-cavaou");
  assert.match(fos, /data-whatif-note="hub_fallback"/);
  const blocked = render(["market.read"], null);
  assert.match(blocked, /data-cargo-whatif-action="blocked"[^>]*disabled|disabled[^>]*data-cargo-whatif-action="blocked"/);
  assert.match(blocked, /data-cargo-whatif-reason="forbidden"/);
  // The what-if view replaces the answer until Back, and says it is decision support only.
  const view = render(BOOK, null, { status: "error", terminalId: "gate", reason: "refused", message: "state the send-out rate" });
  assert.match(view, /data-cargo-whatif="error"/);
  assert.match(view, /answer\.cargo\.whatif\.back/);
  assert.match(view, /state the send-out rate/);
  assert.doesNotMatch(view, /data-cargo-ranked/);
});

test("the cargo hook asks the whole book with the action's body and Back returns to the answer", () => {
  const hook = read("../src/app/hooks/useCargoAnswer.ts");
  assert.match(hook, /whatIfAction\(row, permissions\)/);
  assert.match(hook, /askWholeBook\(api\.wholeBookWhatIf, action\.body/);
  assert.match(hook, /closeWhatIf/);
  const component = read("../src/components/CargoAnswer.tsx");
  assert.match(component, /answer\.cargo\.whatif\.back/);
  assert.match(component, /!whatIfOpen && \(/);
});

test("a study already open applies every hand-off, each once", () => {
  const search = (handoff: string) => `?task=netback&hypothetical=${encodeURIComponent(JSON.stringify(studyPrefill(RESULT, handoff)))}`;
  const first = pendingHypothetical(search("a-1"), null);
  assert.ok(first);
  assert.equal(first.handoff, "a-1");
  assert.equal(formFromHypothetical(exampleForm(new Date("2026-12-14T00:00:00Z")), first).cargoSize, "3105047.97");
  // The same hand-off, seen again (a second popstate while the URL still carries it): not applied twice.
  assert.equal(pendingHypothetical(search("a-1"), "a-1"), null);
  // The next hand-off, with the study open on the previous one: applied.
  const second = pendingHypothetical(search("a-2"), "a-1");
  assert.equal(second?.handoff, "a-2");
  // A hand-off with no id (an older link) is always applied; nothing in the URL is nothing.
  assert.ok(pendingHypothetical(`?hypothetical=${encodeURIComponent(JSON.stringify(studyPrefill(RESULT)))}`, "a-1"));
  assert.equal(pendingHypothetical("?task=netback", "a-1"), null);
});

test("the study listens for a hand-off while it is open, and the shell gives each one an id", () => {
  const study = read("../src/components/research/CargoStudy.tsx");
  assert.match(study, /addEventListener\("popstate", onHandoff\)/);
  assert.match(study, /pendingHypothetical\(window\.location\.search, appliedHandoff\.current\)/);
  assert.match(read("../src/app/shell/AppShell.tsx"), /studyPrefill\(result, `\$\{Date\.now\(\)\}-\$\{\+\+handoffs\.current\}`\)/);
});

test("en and zh hold the same what-if keys, and every key the panel and the form use exists", () => {
  const en = JSON.parse(read("../src/i18n/en.json")) as Record<string, string>;
  const zh = JSON.parse(read("../src/i18n/zh.json")) as Record<string, string>;
  const mine = (table: Record<string, string>) => Object.keys(table).filter((key) => key.startsWith("answer.cargo.whatif.") || key === "wholebook.whatif.cargo.rate_hint").sort();
  assert.deepEqual(mine(en), mine(zh));
  assert.ok(mine(en).length >= 15);
  for (const key of mine(en)) assert.ok(zh[key].trim() && zh[key] !== en[key], `${key} is translated`);
  for (const file of ["../src/components/CargoAnswer.tsx", "../src/components/operations/WholeBookWhatIf.tsx"]) {
    for (const match of read(file).matchAll(/t\("((?:answer\.cargo\.whatif|wholebook\.whatif\.cargo\.rate_hint)[\w.]*)"/g)) assert.ok(match[1] in en, `${match[1]} exists`);
  }
  for (const key of ["forbidden", "unavailable", "none_takeable"]) assert.ok(`answer.cargo.whatif.blocked.${key}` in en);
  for (const key of ["forbidden", "refused", "failed", "timeout"]) assert.ok(`answer.cargo.whatif.error.${key}` in en);
  for (const key of ["hub_fallback", "no_market", "not_des", "not_priced", "price_not_carried"]) assert.ok(`answer.cargo.whatif.note.${key}` in en);
});

// ---- a row the whole book cannot take, and what the panel does about it

const NO_MARKET = { key: "no_market", hub: "PEG", terminal: "Fos Cavaou", text: "The whole book has no market at PEG: a cargo cannot be added there." };
const blockedTop = row({ rank: 1, terminal_id: "fos-cavaou", name: "Fos Cavaou", hub: "PEG", what_if_change: null, what_if_at: null, what_if_notes: [NO_MARKET] });
const takeable = row({ rank: 2, what_if_at: { kind: "hub", id: "TTF" } });
const PICK = { terminal_id: "gate", name: "Gate", hub: "TTF", rank: 2, at: "hub" as const, is_top: false, top: { terminal_id: "fos-cavaou", name: "Fos Cavaou", hub: "PEG", rank: 1 } };
const AT_PEG = { ...RESULT, rows: [blockedTop, takeable], what_if_pick: PICK } as unknown as CargoHypotheticalDTO;
const NONE = { ...RESULT, rows: [blockedTop, { ...takeable, what_if_change: null, what_if_at: null }], what_if_pick: null } as unknown as CargoHypotheticalDTO;

test("a top row the book cannot take offers the best-ranked row it can, and says which", () => {
  const offer = whatIfOffer(AT_PEG, AT_PEG.rows[0], BOOK);
  assert.ok(offer && offer.state === "ready");
  assert.equal(offer.row.terminal_id, "gate");
  assert.equal(offer.instead?.terminal_id, "fos-cavaou");
  assert.equal(offer.body.changes[0], AT_PEG.rows[1].what_if_change);
  assert.deepEqual(offer.notes.map((note) => note.key), ["no_market"]);
  // A row it can take is offered as it is, with nothing to explain.
  const own = whatIfOffer(AT_PEG, AT_PEG.rows[1], BOOK);
  assert.ok(own && own.state === "ready" && own.instead === null);
});

test("with no row the book can take, the offer is blocked with that reason, and permission still comes first", () => {
  const none = whatIfOffer(NONE, NONE.rows[0], BOOK);
  assert.deepEqual(none && [none.state, none.state === "blocked" ? none.reason : null], ["blocked", "none_takeable"]);
  const forbidden = whatIfOffer(AT_PEG, AT_PEG.rows[0], ["market.read"]);
  assert.deepEqual(forbidden && [forbidden.state, forbidden.state === "blocked" ? forbidden.reason : null], ["blocked", "forbidden"]);
});

test("the panel shows, for every ranked row, whether the whole book can take it", async () => {
  const harness = await loadApiStore();
  const { CargoPanel } = await harness.load<typeof import("../src/components/CargoAnswer.tsx")>("/src/components/CargoAnswer.tsx");
  const question = { term: "DES", termAssumed: false, origin: null, intents: { where: false, price: true }, volume: { value: 140000, multiplier: "", unit: "m3", typed: "140,000 m3" }, arrival: { code: "tomorrow", typed: "tomorrow" }, region: "NWE", hub: null, terminals: [], price: null, priceTyped: null, slotHeld: null };
  const render = (result: CargoHypotheticalDTO, whatIf: unknown = { status: "idle" }) =>
    renderToStaticMarkup(React.createElement(CargoPanel, {
      controller: { state: { status: "done", text: "q", question, result, chosen: null }, allowed: true, permissions: BOOK, whatIf, openWhatIf: () => {}, closeWhatIf: () => {}, start: () => {}, update: () => {}, choose: () => {}, retry: () => {}, close: () => {} } as never,
      onOpenStudy: () => {},
      onOpenReport: () => {},
    }));
  const redirected = render(AT_PEG);
  assert.match(redirected, /data-terminal="fos-cavaou"[\s\S]*data-whatif-at="none"/);
  assert.match(redirected, /data-terminal="gate"[\s\S]*data-whatif-at="hub"/);
  assert.match(redirected, /data-cargo-whatif-action="ready"/);
  assert.match(redirected, /data-cargo-whatif-instead="gate"/);
  const blocked = render(NONE);
  assert.match(blocked, /data-cargo-whatif-action="blocked"/);
  assert.match(blocked, /data-cargo-whatif-reason="none_takeable"/);
  assert.match(blocked, /disabled/);
  // The what-if's own endings are all shown: a timeout says so and offers a retry.
  const timeout = render(AT_PEG, { status: "timeout", terminalId: "gate" });
  assert.match(timeout, /data-cargo-whatif-error="timeout"/);
  assert.match(timeout, /answer\.cargo\.whatif\.retry/);
  assert.doesNotMatch(timeout, /answer-ask-spinner/);
});

// ---- the request itself: one call, the server's object, every ending visible

const FOUND = { plan: { warnings: [] } } as never;
const body = whatIfAction(AT_PEG.rows[1], BOOK);

test("the panel's ask issues exactly one request, with the server's own object", async () => {
  assert.ok(body && body.state === "ready");
  const calls: unknown[] = [];
  const outcome = await askWholeBook(async (sent) => {
    calls.push(sent);
    return { data: { what_if: FOUND, empty: null } };
  }, body.body, { waitMs: 1000 });
  assert.equal(calls.length, 1);
  assert.equal(calls[0], body.body);
  assert.equal((calls[0] as { changes: unknown[] }).changes[0], AT_PEG.rows[1].what_if_change);
  assert.deepEqual(outcome, { status: "done", found: FOUND });
});

test("a 422 shows the server's own message, a 5xx a failure, a book with nothing in it its empty state", async () => {
  assert.ok(body && body.state === "ready");
  const refused = await askWholeBook(async () => { throw Object.assign(new Error("x"), { status: 422, detail: { code: "what_if_not_possible", message: "no terminal or hub called 'PEG': name one the choices offer" } }); }, body.body);
  assert.deepEqual(refused, { status: "error", reason: "refused", message: "no terminal or hub called 'PEG': name one the choices offer" });
  const failed = await askWholeBook(async () => { throw Object.assign(new Error("x"), { status: 503, detail: { code: "runtime_db_unavailable" } }); }, body.body);
  assert.deepEqual(failed, { status: "error", reason: "failed", message: undefined });
  const forbidden = await askWholeBook(async () => { throw Object.assign(new Error("x"), { status: 403, detail: null }); }, body.body);
  assert.equal(forbidden.status === "error" && forbidden.reason, "forbidden");
  const empty = await askWholeBook(async () => ({ data: { what_if: null, empty: { code: "not_in_scope" as const } } }), body.body);
  assert.deepEqual(empty, { status: "empty", code: "not_in_scope" });
});

test("a request nobody answers ends as a timeout, and Back (abort) ends it quietly", async () => {
  assert.ok(body && body.state === "ready");
  const never = (_sent: unknown, options: { signal: AbortSignal }) =>
    new Promise<never>((_resolve, reject) => options.signal.addEventListener("abort", () => reject(Object.assign(new Error("aborted"), { name: "AbortError" }))));
  assert.deepEqual(await askWholeBook(never, body.body, { waitMs: 20 }), { status: "timeout" });
  const user = new AbortController();
  const pending = askWholeBook(never, body.body, { signal: user.signal, waitMs: 5000 });
  user.abort();
  assert.deepEqual(await pending, { status: "aborted" });
});
