/**
 * The Cargo board's MILP panel builds exactly the request pinned in the fixture, which the
 * Python contract test `tests/contract/test_lng_milp_panel_request.py` posts to the API, and
 * names in `hand_entered` every value the trader typed or overrode (AGENTS.md rule 19).
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import type {
  LngMilpHeldArrivalDaysDTO,
  LngMilpHeldInputDTO,
  LngMilpHeldTerminalDTO,
  LngMilpTerminalInputName,
} from "../src/api/quantApi.ts";
import {
  buildLngMilpRequest,
  defaultVoyages,
  formatDayList,
  parseDayList,
  resolveArrivalDays,
  resolveTerminalInput,
  resolveTerminals,
} from "../src/app/model/lngMilpRequest.ts";

function held(value: number, unit: string, basis: "held" | "indicative" = "held"): LngMilpHeldInputDTO {
  return { value, unit, basis, source: "a record (invented)", as_of: "2026-12-18", reason: null, detail: {} };
}

function missing(unit: string): LngMilpHeldInputDTO {
  return { value: null, unit, basis: "missing", source: null, as_of: null, reason: "not held (invented)", detail: {} };
}

// The sea forecast leaves every day of the 28-day horizon open but days 2 and 3 (invented).
const OPEN_DAYS = Array.from({ length: 28 }, (_, day) => day).filter((day) => day !== 2 && day !== 3);

function arrivalDays(value: number[] | null): LngMilpHeldArrivalDaysDTO {
  if (value === null) {
    return {
      value: null, unit: "gas-day offsets", basis: "missing", source: null, as_of: null,
      reason: "no sea forecast stored (invented)", detail: {},
    };
  }
  return {
    value, unit: "gas-day offsets", basis: "indicative", source: "ECMWF Open Data (CC BY 4.0) (invented)",
    as_of: "2026-12-18T00:00:00+00:00", reason: null, detail: {},
  };
}

// Invented terminals: the first holds everything but the tank figures; the second holds all.
const HELD: LngMilpHeldTerminalDTO[] = [
  {
    terminal_id: "gate-terminal",
    name: "Gate (invented)",
    hub: "TTF",
    country: "NL",
    inputs: {
      hub_price_eur_mwh: held(35, "EUR/MWh", "indicative"),
      regas_tariff_eur_mwh: held(0.55, "EUR/MWh"),
      tank_capacity_mwh: missing("MWh"),
      initial_tank_mwh: missing("MWh"),
      max_sendout_mwh_per_day: held(250000, "MWh/d"),
      available_arrival_days: arrivalDays(OPEN_DAYS),
      berth_turnaround_days: held(2, "days"),
    },
  },
  {
    terminal_id: "grain-lng",
    name: "Grain (invented)",
    hub: "NBP",
    country: "GB",
    inputs: {
      hub_price_eur_mwh: held(34, "EUR/MWh"),
      regas_tariff_eur_mwh: held(0.65, "EUR/MWh"),
      tank_capacity_mwh: held(3000000, "MWh"),
      initial_tank_mwh: held(0, "MWh"),
      max_sendout_mwh_per_day: held(250000, "MWh/d"),
      available_arrival_days: arrivalDays(null),
      berth_turnaround_days: missing("days"),
    },
  },
];

const TYPED: Record<string, Partial<Record<LngMilpTerminalInputName, string>>> = {
  "gate-terminal": { tank_capacity_mwh: "3000000", initial_tank_mwh: "0" },
  "grain-lng": { regas_tariff_eur_mwh: "0.7" },
};

test("the MILP panel request equals the fixture the API contract test posts", () => {
  const fixture = JSON.parse(
    readFileSync(new URL("./fixtures/lngMilpPanelRequest.json", import.meta.url), "utf8"),
  );
  const { terminals, unfilled } = resolveTerminals(HELD, ["gate-terminal", "grain-lng"], TYPED);
  assert.deepEqual(unfilled, []);
  const built = buildLngMilpRequest({
    cargoId: " CARGO-1 ",
    loadedEnergyMwh: 1000000,
    loadedEnergyHandEntered: true,
    terminals,
    voyages: terminals.flatMap((terminal) => defaultVoyages(terminal.terminalId)),
  });
  assert.deepEqual(JSON.parse(JSON.stringify(built)), fixture);
});

test("a held value is sent as held; only typed or overridden values are named as entered by hand", () => {
  const { terminals } = resolveTerminals(HELD, ["gate-terminal", "grain-lng"], TYPED);
  assert.deepEqual(terminals[0].handEntered, ["tank_capacity_mwh", "initial_tank_mwh"]);
  assert.deepEqual(terminals[1].handEntered, ["regas_tariff_eur_mwh"]);
  assert.equal(terminals[0].hubPriceEurMwh, 35);
  assert.equal(terminals[1].regasTariffEurMwh, 0.7);

  const request = buildLngMilpRequest({
    cargoId: "C1",
    loadedEnergyMwh: 900000,
    loadedEnergyHandEntered: false,
    terminals,
    voyages: [],
  });
  const named = request.hand_entered ?? [];
  assert.ok(named.includes("terminals[gate-terminal].tank_capacity_mwh"));
  assert.ok(named.includes("terminals[grain-lng].regas_tariff_eur_mwh"));
  assert.ok(!named.includes("terminals[gate-terminal].hub_price_eur_mwh"), "a held price is not typed");
  assert.ok(!named.includes("cargoes[C1].loaded_energy_mwh"), "a board cargo's energy is not typed");
});

test("a typed value equal to the held one is not an override; a missing one must be typed", () => {
  const price = held(35, "EUR/MWh");
  assert.deepEqual(resolveTerminalInput(price, undefined), { value: 35, handEntered: false });
  assert.deepEqual(resolveTerminalInput(price, "35"), { value: 35, handEntered: false });
  assert.deepEqual(resolveTerminalInput(price, "36.5"), { value: 36.5, handEntered: true });
  assert.deepEqual(resolveTerminalInput(missing("MWh"), undefined), { value: null, handEntered: false });
  assert.deepEqual(resolveTerminalInput(missing("MWh"), "100"), { value: 100, handEntered: true });
  assert.equal(resolveTerminalInput(price, "abc").value, null);
});

test("a terminal with an input neither held nor typed is not sent, and the gap is named", () => {
  const { terminals, unfilled } = resolveTerminals(HELD, ["gate-terminal"], {});
  assert.deepEqual(terminals, []);
  assert.deepEqual(unfilled, [
    "Gate (invented): tank_capacity_mwh",
    "Gate (invented): initial_tank_mwh",
  ]);
});

test("the panel carries no terminal figures of its own", () => {
  const source = readFileSync(new URL("../src/app/model/lngMilpRequest.ts", import.meta.url), "utf8");
  for (const hardcoded of ["GATE", "ISLE_OF_GRAIN", "3000000", "250000,", "0.55", "0.65"]) {
    assert.ok(!source.includes(hardcoded), `${hardcoded} is a terminal figure the panel must read from the product`);
  }
});

test("the sea forecast's open days are sent as held, not as hand-entered", () => {
  const { terminals } = resolveTerminals(HELD, ["gate-terminal", "grain-lng"], TYPED);
  assert.deepEqual(terminals[0].availableArrivalDays, OPEN_DAYS);
  assert.equal(terminals[0].arrivalDaysHandEntered, false);
  assert.equal(terminals[1].availableArrivalDays, null, "no forecast: nothing is sent, every day is open");
  const request = buildLngMilpRequest({
    cargoId: "C1", loadedEnergyMwh: 900000, loadedEnergyHandEntered: false, terminals, voyages: [],
  });
  assert.deepEqual(request.terminals[0].available_arrival_days, OPEN_DAYS);
  assert.ok(!("available_arrival_days" in request.terminals[1]));
  assert.ok(!(request.hand_entered ?? []).some((path) => path.endsWith("available_arrival_days")));
});

test("an overridden arrival-day list is sent and named as entered by hand", () => {
  const { terminals, unfilled } = resolveTerminals(
    HELD, ["gate-terminal"], TYPED, { "gate-terminal": "0-5, 7" },
  );
  assert.deepEqual(unfilled, []);
  assert.deepEqual(terminals[0].availableArrivalDays, [0, 1, 2, 3, 4, 5, 7]);
  assert.equal(terminals[0].arrivalDaysHandEntered, true);
  const request = buildLngMilpRequest({
    cargoId: "C1", loadedEnergyMwh: 900000, loadedEnergyHandEntered: false, terminals, voyages: [],
  });
  assert.ok((request.hand_entered ?? []).includes("terminals[gate-terminal].available_arrival_days"));
  // Typing the held list back is not an override; a list outside the horizon is refused.
  assert.equal(resolveArrivalDays(arrivalDays(OPEN_DAYS), formatDayList(OPEN_DAYS)).handEntered, false);
  assert.equal(resolveArrivalDays(arrivalDays(OPEN_DAYS), "0-40").invalid, true);
  const refused = resolveTerminals(HELD, ["gate-terminal"], TYPED, { "gate-terminal": "soon" });
  assert.deepEqual(refused.terminals, []);
  assert.deepEqual(refused.unfilled, ["Gate (invented): available_arrival_days"]);
});

test("day lists parse and print as ranges", () => {
  assert.deepEqual(parseDayList("0-2, 5;7"), [0, 1, 2, 5, 7]);
  assert.equal(parseDayList("3-1"), null);
  assert.equal(parseDayList(""), null);
  assert.equal(formatDayList([0, 1, 2, 5, 7, 8]), "0-2, 5, 7-8");
});

test("the reviewed turnaround is sent as held, an overridden or typed one is named, a missing one is not sent", () => {
  const { terminals } = resolveTerminals(HELD, ["gate-terminal", "grain-lng"], TYPED);
  assert.equal(terminals[0].berthTurnaroundDays, 2);
  assert.equal(terminals[0].berthTurnaroundHandEntered, false);
  assert.equal(terminals[1].berthTurnaroundDays, null, "no slot length held: the optimizer's default applies");
  const request = buildLngMilpRequest({
    cargoId: "C1", loadedEnergyMwh: 900000, loadedEnergyHandEntered: false, terminals, voyages: [],
  });
  assert.equal(request.terminals[0].berth_turnaround_days, 2);
  assert.ok(!("berth_turnaround_days" in request.terminals[1]));
  assert.ok(!(request.hand_entered ?? []).some((path) => path.endsWith("berth_turnaround_days")));

  const typedTurnaround = { ...TYPED, "grain-lng": { ...TYPED["grain-lng"], berth_turnaround_days: "3" } };
  const typedTerminals = resolveTerminals(HELD, ["grain-lng"], typedTurnaround).terminals;
  assert.equal(typedTerminals[0].berthTurnaroundDays, 3);
  const named = buildLngMilpRequest({
    cargoId: "C1", loadedEnergyMwh: 900000, loadedEnergyHandEntered: false,
    terminals: typedTerminals, voyages: [],
  }).hand_entered ?? [];
  assert.ok(named.includes("terminals[grain-lng].berth_turnaround_days"));

  const refused = resolveTerminals(HELD, ["grain-lng"], {
    "grain-lng": { regas_tariff_eur_mwh: "0.7", berth_turnaround_days: "2.5" },
  });
  assert.deepEqual(refused.unfilled, ["Grain (invented): berth_turnaround_days"]);
});
