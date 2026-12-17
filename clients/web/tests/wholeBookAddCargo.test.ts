/**
 * WB-10 `add_cargo`: a cargo that is not in the book, added to the what-if. The form sends what
 * was typed; the server converts, prices and plans it, so no figure is worked out here.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { WHOLE_BOOK_ADD_CARGO, addCargoQuestion, type WholeBookAddCargoBody, type WholeBookCargoChoicesDTO } from "../src/api/wholeBook.ts";
import { cargoBody, cargoPlaces, emptyCargo, priceTerms, question, openLimits, type CargoDraft } from "../src/app/model/wholeBookWhatIfModel.ts";
import { readClientSource } from "./support/storeSource.ts";

const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");
const DAYS = ["2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20"];
const CARGO: WholeBookCargoChoicesDTO = {
  terminals: [
    { terminal: "demo-gate", label: "Rotterdam terminal", hub: "TTF", send_out_mwh_per_day: 100000, rate_source: "slot s1", gas_in_kind_pct: 0.9 },
    { terminal: "demo-zee", label: "Zeebrugge terminal", hub: "ZTP", send_out_mwh_per_day: null, rate_source: null, gas_in_kind_pct: 1 },
  ],
  hubs: ["NBP", "TTF"],
  books: ["nl", "uk"],
  days: DAYS,
  arrival_day: DAYS[1],
  price: { bases: ["fixed", "index"], indexes: ["TTF", "NBP", "ZTP"], products: ["day_ahead", "month_ahead", "pricing_month"], units: ["EUR/MWh", "GBP/MWh", "GBp/th", "USD/MMBtu"] },
  lng_mwh_per_m3: 6.5,
  max_cargoes: 3,
};

test("a cargo is added at a terminal the book's hubs take, or at a hub", () => {
  assert.deepEqual(
    cargoPlaces(CARGO).map((item) => [item.value, item.label, item.heldRate]),
    [
      ["demo-gate", "Rotterdam terminal · TTF", 100000],
      ["demo-zee", "Zeebrugge terminal · ZTP", null],
      ["NBP", "NBP", null],
      ["TTF", "TTF", null],
    ],
  );
  const fresh = emptyCargo(CARGO);
  // Tomorrow, at the first terminal, priced at its own hub's index when one is given.
  assert.equal(fresh.at, "demo-gate");
  assert.equal(fresh.arrivalDay, DAYS[1]);
  assert.equal(fresh.index, "TTF");
  assert.equal(fresh.priceBasis, "none");
});

test("the owner's cargo: berths tomorrow, priced at TTF January less 0.1, sent as typed", () => {
  const draft: CargoDraft = { ...emptyCargo(CARGO), size: "160000", priceBasis: "index", indexProduct: "pricing_month", pricingMonth: "2027-01", premium: "-0.1", book: "nl" };
  assert.deepEqual(cargoBody(draft, CARGO), {
    kind: "add_cargo",
    at: "demo-gate",
    arrival_day: DAYS[1],
    // m3 of LNG as typed: the server converts it with its own factor and says which.
    volume_m3: 160000,
    price_terms: {
      basis: "index",
      unit: "EUR/MWh",
      index: { index: "TTF", product: "pricing_month", averaging: "pricing_month" },
      premium: -0.1,
      pricing_month: "2027-01",
    },
    book: "nl",
  });
  const asked = question([], openLimits({ hubs: ["NBP", "TTF"], books: ["nl", "uk"] }), { hubs: ["NBP", "TTF"], books: ["nl", "uk"] }, [cargoBody(draft, CARGO)!]);
  assert.equal(asked?.changes.length, 1);
  assert.deepEqual(asked?.limits, { hubs: null, books: null, fixed: [] });
});

test("a draft is a cargo only once it says one the book can take", () => {
  const base: CargoDraft = { ...emptyCargo(CARGO), size: "60000", sizeUnit: "mwh" };
  assert.deepEqual(cargoBody(base, CARGO), { kind: "add_cargo", at: "demo-gate", arrival_day: DAYS[1], energy_mwh: 60000 });
  for (const size of ["", "0", "-5", "lots", "1e5"]) assert.equal(cargoBody({ ...base, size }, CARGO), null, size);
  assert.equal(cargoBody({ ...base, at: "nowhere" }, CARGO), null);
  assert.equal(cargoBody({ ...base, arrivalDay: "2027-01-01" }, CARGO), null);
  // No rate on record at Zeebrugge or at a hub: the rate must be typed.
  assert.equal(cargoBody({ ...base, at: "demo-zee" }, CARGO), null);
  assert.equal(cargoBody({ ...base, at: "TTF" }, CARGO), null);
  assert.deepEqual(cargoBody({ ...base, at: "TTF", rate: "20000", lastDay: DAYS[3] }, CARGO), {
    kind: "add_cargo",
    at: "TTF",
    arrival_day: DAYS[1],
    energy_mwh: 60000,
    send_out_mwh_per_day: 20000,
    send_out_last_day: DAYS[3],
  });
  assert.equal(cargoBody({ ...base, rate: "fast" }, CARGO), null);
  assert.equal(cargoBody({ ...base, lastDay: DAYS[0] }, CARGO), null);
});

test("a price is fixed, or a hub index read one way, with a premium", () => {
  const draft = emptyCargo(CARGO);
  assert.equal(priceTerms(draft), null);
  assert.deepEqual(priceTerms({ ...draft, priceBasis: "fixed", fixedPrice: "38.5" }), { basis: "fixed", unit: "EUR/MWh", fixed_price: 38.5 });
  assert.equal(priceTerms({ ...draft, priceBasis: "fixed", fixedPrice: "" }), "invalid");
  assert.deepEqual(priceTerms({ ...draft, priceBasis: "index", indexProduct: "day_ahead", premium: "" }), {
    basis: "index",
    unit: "EUR/MWh",
    index: { index: "TTF", product: "day_ahead", averaging: "delivery_day" },
    premium: 0,
  });
  assert.deepEqual(priceTerms({ ...draft, priceBasis: "index", indexProduct: "month_ahead", premium: "0.25" }), {
    basis: "index",
    unit: "EUR/MWh",
    index: { index: "TTF", product: "month_ahead", averaging: "month_before_delivery" },
    premium: 0.25,
  });
  // A pricing month must be named; a premium must be a number.
  assert.equal(priceTerms({ ...draft, priceBasis: "index", pricingMonth: "" }), "invalid");
  assert.equal(priceTerms({ ...draft, priceBasis: "index", pricingMonth: "2027-13" }), "invalid");
  assert.equal(priceTerms({ ...draft, priceBasis: "index", pricingMonth: "2027-01", premium: "minus" }), "invalid");
  assert.equal(cargoBody({ ...draft, size: "1000", priceBasis: "index", pricingMonth: "" }, CARGO), null);
});

test("other code can ask with an added cargo: the request type and the question are exported", () => {
  const cargo: WholeBookAddCargoBody = { kind: WHOLE_BOOK_ADD_CARGO, at: "Rotterdam terminal", energy_mwh: 1_000_000 };
  assert.deepEqual(addCargoQuestion([cargo]), { changes: [cargo], limits: { hubs: null, books: null, fixed: [] } });
  const client = readClientSource();
  assert.match(client, /wholeBookAddCargo: \(cargoes: readonly WholeBookAddCargoBody\[\], options\?: ApiRequestOptions\) =>/);
  // The same question addCargoQuestion builds (the client takes no runtime import).
  assert.match(client, /"\/desk\/whole-book\/what-if", \{ changes: \[\.\.\.cargoes\], limits: \{ hubs: null, books: null, fixed: \[\] \} \}, options\)/);
});

test("the form offers adding a cargo beside the other changes and works no figure out itself", () => {
  const form = read("../src/components/operations/WholeBookWhatIf.tsx");
  assert.match(form, /wholebook\.whatif\.kind\.add_cargo/);
  assert.match(form, /<CargoForm /);
  // Figures shown are the server's: the conversion, the cost and the send-out by gas day.
  assert.match(form, /size\.energy_mwh/);
  assert.match(form, /price\.cost_per_mwh/);
  assert.doesNotMatch(form, /lng_mwh_per_m3\s*\*|\*\s*(draft|body)\.(size|volume_m3)/);
  const model = read("../src/app/model/wholeBookWhatIfModel.ts");
  assert.doesNotMatch(model, /lng_mwh_per_m3/);
});
