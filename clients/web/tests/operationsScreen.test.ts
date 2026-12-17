// Operations (stage 2): one rolling timeline of every physical flow. The model is pure; these
// tests pin the hard rules the screen rests on (states, statuses, deadlines in each hub's zone
// with the passed ones apart, no quantity added across hubs or days, the instruction sheet's
// stages, capacity held against need, the simulated mark) and the screen's wiring.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import type { OperationsCellDTO, OperationsHubDTO, OperationsRowDTO, OperationsTimelineDTO } from "../src/api/client.ts";
import {
  balanceWord,
  batchItems,
  batchOutcome,
  canRecordStatus,
  capacityLines,
  cellWord,
  dataEnd,
  DAYS_SHOWN,
  deadlineLines,
  defaultSheetDay,
  filteredNet,
  filterRows,
  glanceDays,
  hubAndPoint,
  hubZoneOn,
  instructionSheet,
  lineFigures,
  linesToRecord,
  localDay,
  localDayWithYear,
  mismatchActions,
  opsState,
  ownerRows,
  pageStart,
  provisionalDays,
  quantityText,
  reviewLines,
  rowCapacity,
  sheetTable,
  statusWord,
  tradeRowParts,
  visibleDays,
  type SheetWords,
} from "../src/app/model/operationsModel.ts";
import { readOperationsScreenSource } from "./support/webSource.ts";

const D0 = "2026-12-03";
const D1 = "2026-12-04";
const D2 = "2026-12-05";
const NOW = Date.parse("2026-12-03T09:00:00Z");

function cell(day: string, value: number, unit: "th/d" | "MWh/d", extra: Partial<OperationsCellDTO> = {}): OperationsCellDTO {
  const mwh = unit === "th/d" ? (value * 29.3071) / 1000 : value;
  return {
    gas_day: day,
    ref: `ref:${day}:${value}`,
    quantity: { value, unit, mwh } as OperationsCellDTO["quantity"],
    basis: "nominated",
    simulated: false,
    status: null,
    adjustments: [],
    ...extra,
  };
}

function status(state: string, extra: Record<string, unknown> = {}): OperationsCellDTO["status"] {
  return {
    step: "nomination",
    status: state,
    origin: "none",
    by: null,
    at_utc: null,
    note: null,
    deadline: { key: "nomination", at_utc: "2026-12-03T13:00:00Z" },
    urgency: null,
    mismatch: null,
    nominated: null,
    expected: null,
    ...extra,
  } as OperationsCellDTO["status"];
}

function row(key: string, group: OperationsRowDTO["group"], days: Record<string, OperationsCellDTO>, extra: Partial<OperationsRowDTO> = {}): OperationsRowDTO {
  return {
    key,
    ref: key,
    group,
    kind: group === "send_out" ? "lng_send_out" : group === "trades" ? "trade" : "supply",
    direction: "in",
    label: key,
    point: null,
    book_id: "book-a",
    book: "Desk A",
    cargo_id: null,
    simulated: false,
    days,
    ...extra,
  } as OperationsRowDTO;
}

function hubDay(day: string, net: number, unit: "th/d" | "MWh/d", state: string, cutoffs: { key: string; at_utc: string }[] = []) {
  return {
    gas_day: day,
    state,
    band: { mwh: 50 },
    in: { value: Math.max(net, 0), unit, mwh: Math.max(net, 0) },
    out: { value: Math.min(net, 0), unit, mwh: Math.min(net, 0) },
    net: { value: net, unit, mwh: net },
    cost_of_nothing: null,
    cutoffs,
    delegated: [],
    simulated: false,
    lines: 1,
  } as unknown as OperationsHubDTO["days"][number];
}

function timeline(hubs: OperationsHubDTO[], populated = true): OperationsTimelineDTO {
  return {
    as_of_utc: "2026-12-03T09:00:00+00:00",
    scope: {},
    days: [
      { gas_day: D0, which: "today", hours: 24, tracked: true },
      { gas_day: D1, which: "tomorrow", hours: 24, tracked: true },
      { gas_day: D2, which: "ahead", hours: 24, tracked: false },
    ],
    hubs,
    steps: [],
    statuses: ["to_send", "sent", "confirmed", "renominated", "mismatch_queried", "done"],
    populated,
    simulated: false,
    empty: populated ? null : { code: "no_flows", reason: "none", action: "add" },
    execution: "none",
  } as unknown as OperationsTimelineDTO;
}

const NBP: OperationsHubDTO = {
  hub: "NBP",
  unit: "th/d",
  currency: "GBP",
  rows: [
    row("entry-easington", "entry", {
      [D0]: cell(D0, 300_000, "th/d", { status: status("confirmed", { origin: "import", at_utc: "2026-12-02T15:00:00Z" }) }),
      [D1]: cell(D1, 300_000, "th/d", { status: status("to_send") }),
      [D2]: cell(D2, 300_000, "th/d", { basis: "contract_quantity" }),
    }, { point: "Easington", label: "Northern supply" }),
    row("trade-nbp", "trades", { [D1]: cell(D1, -100_000, "th/d", { basis: "booked" }) }, { kind: "trade", direction: "out" }),
  ],
  days: [
    hubDay(D0, 0, "th/d", "balanced"),
    hubDay(D1, 200_000, "th/d", "long", [{ key: "nomination", at_utc: "2026-12-03T13:00:00Z" }]),
    hubDay(D2, 300_000, "th/d", "long"),
  ],
} as unknown as OperationsHubDTO;

const TTF: OperationsHubDTO = {
  hub: "TTF",
  unit: "MWh/d",
  currency: "EUR",
  rows: [
    row("send-out-rotterdam", "send_out", {
      [D1]: cell(D1, 24_000, "MWh/d", { basis: "cargo_plan", simulated: true, status: status("sent", { step: "lng_send_out", origin: "manual", by: "colleague-b", at_utc: "2026-12-03T08:10:00Z", deadline: { key: "nomination", at_utc: "2026-12-03T12:00:00Z" } }) }),
      [D2]: cell(D2, 24_000, "MWh/d", { basis: "cargo_plan", simulated: true }),
    }, { label: "Rotterdam terminal", cargo_id: "cargo-1" }),
    row("schedule|out|offtake", "other", { [D0]: cell(D0, -5_000, "MWh/d", { basis: "scheduled" }), [D1]: cell(D1, -5_000, "MWh/d", { basis: "scheduled" }) }, { direction: "out", kind: "offtake" }),
  ],
  days: [
    hubDay(D0, -5_000, "MWh/d", "short", [{ key: "last_renomination", at_utc: "2026-12-04T02:00:00Z" }]),
    hubDay(D1, 19_000, "MWh/d", "long", [{ key: "nomination", at_utc: "2026-12-03T12:00:00Z" }]),
    hubDay(D2, 24_000, "MWh/d", "long"),
  ],
} as unknown as OperationsHubDTO;

const BOTH = timeline([NBP, TTF]);

test("pending reads, a failure says it failed, empty only after a successful empty read, stale keeps the answer", () => {
  assert.equal(opsState({ data: undefined, loading: true, error: null }), "loading");
  assert.equal(opsState({ data: undefined, loading: false, error: new Error("503") }), "error");
  assert.equal(opsState({ data: timeline([], false), loading: false, error: null }), "empty");
  assert.equal(opsState({ data: BOTH, loading: false, error: null }), "ready");
  // A failed refresh with an answer on screen: the answer stays, marked stale.
  assert.equal(opsState({ data: BOTH, loading: false, error: new Error("timeout") }), "stale");
  assert.equal(opsState({ data: timeline([], false), loading: false, error: new Error("x") }), "stale");
});

test("statuses read as the desk says them; a later day reads its basis, never a status", () => {
  assert.equal(statusWord("to_send"), "to_instruct");
  assert.equal(statusWord("sent"), "instructed");
  assert.equal(statusWord("confirmed"), "confirmed");
  assert.equal(statusWord("renominated"), "changed");
  assert.equal(statusWord("nonsense"), null);
  const entry = NBP.rows[0];
  assert.equal(cellWord(entry.days[D0], true), "confirmed");
  assert.equal(cellWord(entry.days[D1], true), "to_instruct");
  assert.equal(cellWord(entry.days[D2], false), "forecast");
  assert.equal(cellWord(TTF.rows[0].days[D2], false), "cargo_plan");
});

test("the days shown follow the width: 2560 eight, 1920 five, 1440 four", () => {
  assert.deepEqual(DAYS_SHOWN, { ultra: 8, wide: 5, desk: 4, tablet: 3, phone: 3 });
  assert.deepEqual(visibleDays(BOTH, 0, 2).map((day) => day.gas_day), [D0, D1]);
  // Paging past the end keeps a full window.
  assert.deepEqual(visibleDays(BOTH, 5, 2).map((day) => day.gas_day), [D1, D2]);
});

test("the source filter keeps one kind of flow", () => {
  assert.deepEqual(filterRows(NBP.rows, "beach").map((item) => item.key), ["entry-easington"]);
  assert.deepEqual(filterRows(NBP.rows, "trades").map((item) => item.key), ["trade-nbp"]);
  assert.deepEqual(filterRows(TTF.rows, "cargoes").map((item) => item.key), ["send-out-rotterdam"]);
  assert.equal(filterRows(NBP.rows, "all").length, 2);
});

test("deadlines: each hub in its zone, coming by time, the passed ones after them", () => {
  const lines = deadlineLines(BOTH, NOW);
  const coming = lines.filter((line) => !line.passed);
  assert.ok(coming.length >= 3);
  assert.deepEqual(coming.map((line) => line.atMs), [...coming.map((line) => line.atMs)].sort((a, b) => a - b));
  const nbp = lines.find((line) => line.hub === "NBP" && line.kind === "instruct");
  assert.equal(nbp?.timeZone, "Europe/London");
  assert.deepEqual(nbp?.labels, ["Northern supply"]);
  const ttf = lines.find((line) => line.hub === "TTF" && line.kind === "cutoff");
  assert.equal(ttf?.timeZone, "Europe/Berlin");
  // TTF's last renomination of today is open: the send-out is instructed on D+1 only, so today
  // has no open line and no renomination deadline is shown for it.
  assert.equal(lines.some((line) => line.kind === "renominate"), false);
  // After the cut-offs every line is passed and listed after the coming ones.
  const later = deadlineLines(BOTH, Date.parse("2026-12-03T14:00:00Z"));
  assert.ok(later.every((line) => line.passed));
});

const WORDS: SheetWords = {
  title: "Sheet",
  simulatedFirst: "SIMULATED sheet",
  product: "Product",
  shipper: (books) => `Shipper ${books}`,
  gasDay: (day) => `Gas day ${day}`,
  zones: (zones) => `Zones ${zones}`,
  prepared: (at, by) => `Prepared ${at} by ${by}`,
  columns: { gasDay: "Gas day", hub: "Hub", point: "Point", flow: "Flow", direction: "Direction", quantity: "Quantity", unit: "Unit", deadline: "Deadline", basis: "Basis", simulated: "Simulated", status: "Status" },
  noPoint: "no point recorded",
  direction: (line) => (line.direction === "in" ? "into hub" : "out of hub"),
  basisWord: (basis) => basis,
  statusWord: (value) => value,
  simulatedMark: "SIM",
  total: (hub) => `Total ${hub}`,
  tradeLabel: (trade) => `Trade ${trade.name} ${trade.trades}`,
  tradeBasis: "trade notification",
  offSheetHead: "Not on this sheet",
  offSheet: (line) => `${line.label}: ${line.reason}`,
};
const META = { preparedMs: NOW, preparedBy: "Trader One", shipper: null, withStatus: false };

test("no quantity is added across hubs or days: each hub has its own total, in its own unit", () => {
  const sheet = instructionSheet(BOTH, D1);
  // Trade notifications stay within the hub and day, unsigned, in the hub's own unit.
  assert.deepEqual(sheet.trades.map((trade) => [trade.hub, trade.unit, trade.quantity.value, trade.direction]), [["NBP", "th/d", 100_000, "out"]]);
  assert.deepEqual(new Set(sheet.lines.map((line) => line.unit)), new Set(["th/d", "MWh/d"]));
  const text = sheetTable(sheet, WORDS, META);
  const rows = text.split("\n").map((line) => line.split("\t"));
  const totals = rows.filter((row) => row[3]?.startsWith("Total "));
  // One total per hub, each in its own unit; never one across hubs.
  assert.deepEqual(totals.map((row) => [row[1], row[5], row[6]]), [["NBP", "+200,000", "th/d"], ["TTF", "+24,000", "MWh/d"]]);
  assert.doesNotMatch(text, /Total\s*\t|Total all/i);
});

test("the sheet as an e-mail: header, year, zones, deadline, sign in words, sim marks, no status unless chosen", () => {
  const sheet = instructionSheet(BOTH, D1);
  const text = sheetTable(sheet, WORDS, META);
  const lines = text.split("\n");
  // A simulated line makes the whole sheet say so first.
  assert.equal(lines[0], "SIMULATED sheet");
  assert.ok(lines.includes("Shipper Desk A"));
  assert.ok(lines.includes("Gas day Fri 4 Dec 2026"));
  assert.match(text, /Zones NBP UK, TTF CET/);
  assert.match(text, /Prepared Thu 3 Dec 09:00 UK by Trader One/);
  const header = lines.find((line) => line.startsWith("Gas day\t"))!.split("\t");
  assert.deepEqual(header, ["Gas day", "Hub", "Point", "Flow", "Direction", "Quantity", "Unit", "Deadline", "Basis", "Simulated"]);
  const send = lines.find((line) => line.includes("Rotterdam terminal"))!.split("\t");
  // A send-out's point is its terminal (review round 3, R14).
  assert.deepEqual(send.slice(0, 7), ["Fri 4 Dec 2026", "TTF", "Rotterdam terminal", "Rotterdam terminal", "into hub", "24,000", "MWh/d"]);
  assert.equal(send[7], "Thu 3 Dec 13:00 CET");
  assert.equal(send[9], "SIM");
  const entry = lines.find((line) => line.includes("Northern supply"))!.split("\t");
  assert.equal(entry[2], "Easington");
  assert.equal(entry[7], "Thu 3 Dec 13:00 UK");
  // The status column only when chosen.
  assert.doesNotMatch(text, /\tto_send|\tsent/);
  assert.match(sheetTable(sheet, WORDS, { ...META, withStatus: true }), /\tto_send$/m);
  // A row not on the sheet says why: the scheduled offtake has no nomination.
  assert.match(text, /Not on this sheet\nTTF\tschedule\|out\|offtake: not_nominated/);
});

test("the instruction sheet: prepared while a line is to instruct, then sent, then confirmed by the agent", () => {
  const sheet = instructionSheet(BOTH, D1);
  assert.equal(sheet.stage, "prepared");
  assert.equal(sheet.toInstruct, 1);
  assert.deepEqual(linesToRecord(sheet, "sent").map((line) => line.label), ["Northern supply"]);
  assert.deepEqual(linesToRecord(sheet, "confirmed").map((line) => line.label), ["Rotterdam terminal"]);
  // A colleague already instructed the send-out: the sheet says who, when and at which hub.
  assert.deepEqual(sheet.lastManual, { by: "colleague-b", atUtc: "2026-12-03T08:10:00Z", hub: "TTF" });
  assert.equal(defaultSheetDay(BOTH), D1);
  const today = instructionSheet(BOTH, D0);
  assert.equal(today.stage, "confirmed");
  assert.equal(linesToRecord(today, "sent").length, 0);
  // A day without a nominated line has nothing to instruct.
  assert.equal(instructionSheet(BOTH, D2).stage, "empty");
});

const MISMATCH = { quantity: { value: 51_006, unit: "th/d", mwh: 1494.8 }, pct: 242.2, tolerance_pct: 2, over_tolerance: true };

function mismatchTimeline(): OperationsTimelineDTO {
  const entry = row("entry-mm", "entry", {
    [D1]: cell(D1, 21_058, "th/d", {
      ref: "contract:mm",
      status: status("sent", {
        expected: { value: 21_058, unit: "th/d", mwh: 617.2, basis: "renominated" },
        nominated: { value: 72_064, unit: "th/d", mwh: 2112.0 },
        instructed: { value: 21_058, unit: "th/d", mwh: 617.2 },
        mismatch: MISMATCH,
      }),
    }),
  }, { label: "Mismatched beach" });
  const ok = row("entry-ok", "entry", { [D1]: cell(D1, 10_000, "th/d", { ref: "contract:ok", status: status("sent", { instructed: { value: 10_000, unit: "th/d", mwh: 293.1 } }) }) }, { label: "Clean beach" });
  const todo = row("entry-todo", "entry", { [D1]: cell(D1, 5_000, "th/d", { ref: "contract:todo", status: status("to_send") }) }, { label: "Todo beach" });
  return timeline([{ ...NBP, rows: [entry, ok, todo] } as OperationsHubDTO]);
}

test("one expected quantity per line and day: the cell, the sheet, the mismatch and the record read it", () => {
  const data = mismatchTimeline();
  const figures = lineFigures(data.hubs[0].rows[0].days[D1]);
  assert.equal(figures.expected, 21_058);
  assert.equal(figures.basis, "renominated");
  assert.equal(figures.nominated, 72_064);
  assert.equal(figures.overTolerance, true);
  assert.equal(figures.difference, 51_006);
  assert.deepEqual(mismatchActions(data.hubs[0].rows[0].days[D1]), ["reinstruct", "query", "accept"]);
  const sheet = instructionSheet(data, D1);
  const line = sheet.lines.find((item) => item.label === "Mismatched beach")!;
  assert.equal(line.quantity.value, 21_058);
  assert.equal(line.nominated, 72_064);
  // A mismatch is never in a bulk record; a line still to instruct cannot be confirmed.
  assert.deepEqual(linesToRecord(sheet, "confirmed").map((item) => item.label), ["Clean beach"]);
  assert.deepEqual(linesToRecord(sheet, "sent").map((item) => item.label), ["Todo beach"]);
});

test("the review before a record: ticked lines, blocked ones say why, cut-off passed, quantities and a batch", () => {
  const data = mismatchTimeline();
  const sheet = instructionSheet(data, D1);
  const review = reviewLines(sheet, "confirmed", Date.parse("2026-12-03T14:00:00Z"));
  const byLabel = Object.fromEntries(review.map((item) => [item.line.label, item]));
  assert.equal(byLabel["Mismatched beach"].blocked, "mismatch");
  assert.equal(byLabel["Todo beach"].blocked, "to_instruct");
  assert.equal(byLabel["Clean beach"].blocked, null);
  assert.equal(byLabel["Clean beach"].checked, true);
  assert.equal(byLabel["Clean beach"].quantity, 10_000);
  assert.equal(byLabel["Clean beach"].cutoffPassed, true);
  // The trader edits the confirmed quantity: it is recorded in MWh by the line's own ratio.
  const items = batchItems(sheet, "confirmed", review.map((item) => (item.line.label === "Clean beach" ? { ...item, quantity: 9_000 } : item)));
  assert.equal(items.length, 1);
  assert.equal(items[0].line_ref, "contract:ok");
  assert.equal(items[0].status, "confirmed");
  assert.ok(Math.abs((items[0].quantity_mwh ?? 0) - 263.8) < 0.1);
  // "Record as sent" records the sheet quantity with its basis.
  const sent = batchItems(sheet, "sent", reviewLines(sheet, "sent", NOW));
  assert.deepEqual(sent.map((item) => [item.line_ref, item.note]), [["contract:todo", "sheet quantity (nominated)"]]);
});

test("a partial batch failure says which lines were recorded and which were not, to retry", () => {
  const data = mismatchTimeline();
  const sheet = instructionSheet(data, D1);
  const items = [
    { gas_day: D1, line_ref: "contract:ok", step: "nomination", status: "confirmed", quantity_mwh: 293.1, note: null },
    { gas_day: D1, line_ref: "contract:todo", step: "nomination", status: "confirmed", quantity_mwh: 146.5, note: null },
  ];
  const outcome = batchOutcome(sheet, items, { lines: [{ line_ref: "contract:ok", step: "nomination", outcome: "recorded" }] });
  assert.deepEqual(outcome.map((item) => [item.label, item.outcome, item.before]), [["Clean beach", "recorded", "sent"], ["Todo beach", "not_answered", "to_send"]]);
  assert.deepEqual(batchOutcome(sheet, items, null).map((item) => item.outcome), ["not_answered", "not_answered"]);
});

test("the owner's gas is shown apart: never in the desk rows, the balance or the sheet", () => {
  const owner = row("owner|lng:x", "send_out", { [D1]: cell(D1, 4_800, "MWh/d", { status: status("sent") }) }, { whose: "owner", owner: "Owner Co", label: "Rotterdam terminal" } as Partial<OperationsRowDTO>);
  const hub = { ...TTF, rows: [...TTF.rows, owner] } as OperationsHubDTO;
  assert.equal(filterRows(hub.rows, "all").some((item) => item.key === "owner|lng:x"), false);
  assert.deepEqual(ownerRows(hub.rows, "all").map((item) => item.key), ["owner|lng:x"]);
  assert.deepEqual(ownerRows(hub.rows, "beach"), []);
  const sheet = instructionSheet(timeline([hub]), D1);
  assert.equal(sheet.lines.some((line) => line.rowKey === "owner|lng:x"), false);
  assert.deepEqual(sheet.offSheet.find((line) => line.reason === "owner"), { hub: "TTF", label: "Rotterdam terminal", reason: "owner", owner: "Owner Co" });
});

test("the pager moves a week and says where the data ends; the glance holds today and tomorrow", () => {
  const days = Array.from({ length: 20 }, (_, index) => ({ gas_day: `2026-12-${String(3 + index).padStart(2, "0")}`, which: index === 0 ? "today" : index === 1 ? "tomorrow" : "ahead", hours: 24, tracked: index < 2 }));
  const long = { ...BOTH, days } as OperationsTimelineDTO;
  assert.equal(pageStart(long, 0, 5, 1), 7);
  assert.equal(pageStart(long, 14, 5, 1), 15);
  assert.equal(pageStart(long, 7, 5, -1), 0);
  assert.deepEqual(dataEnd(long, 0, 5), { lastDay: "2026-12-22", atEnd: false, atStart: true });
  assert.deepEqual(dataEnd(long, 15, 5), { lastDay: "2026-12-22", atEnd: true, atStart: false });
  assert.deepEqual(glanceDays(long).map((day) => day.gas_day), ["2026-12-03", "2026-12-04"]);
});

test("a filter's balance is its own, labelled; hub and point are printed once; trade rows by direction", () => {
  assert.deepEqual(filteredNet(NBP, "trades", D1), { value: -100_000, unit: "th/d", mwh: -2930.7 });
  assert.equal(filteredNet(NBP, "storage", D1), null);
  assert.equal(hubAndPoint("TTF", "TTF"), "TTF");
  assert.equal(hubAndPoint("NBP", "Easington"), "NBP · Easington");
  assert.deepEqual(tradeRowParts(row("t", "trades", {}, { direction: "out", label: "Aldermoor", trades: 2 } as Partial<OperationsRowDTO>)), { side: "sold", name: "Aldermoor", count: 2, counterparties: 0 });
  assert.deepEqual(tradeRowParts(row("t", "trades", {}, { direction: "in", label: "3", prompt_trade: true, venue: "exchange" } as Partial<OperationsRowDTO>)), { side: "bought", name: null, count: 3, counterparties: 0 });
});

test("a hub's balance says what is still to sell or buy; a day without its schedule is provisional", () => {
  assert.equal(balanceWord(NBP.days[1], false), "to_sell");
  assert.equal(balanceWord(TTF.days[0], false), "to_buy");
  assert.equal(balanceWord(NBP.days[0], false), "in_band");
  // The offtake is scheduled for D and D+1 only: D+2's TTF net is not a position.
  assert.deepEqual([...provisionalDays(TTF, [D0, D1, D2])], [D2]);
  assert.equal(balanceWord(TTF.days[2], true), "provisional");
});

test("capacity comes paired by the server; a booking nothing links to is shown unpaired, never matched by name", () => {
  const booking = {
    booking_id: "b1",
    facility_kind: "entry",
    facility_id: "easington-entry",
    facility_name: "Easington entry",
    direction: "ENTRY",
    book_id: "book-a",
    first_gas_day: D0,
    last_gas_day: D2,
    held: { value: 2_000_000, unit: "kWh/d", basis: "per_day" },
    held_mwh: 2000,
    days: [D0, D1, D2],
    rows: ["entry-easington"],
    per_day: { [D1]: { needed: { value: 300_000, unit: "th/d", mwh: 8792.1 }, held: { value: 68_243, unit: "th/d", mwh: 2000 }, short: { value: 231_757, unit: "th/d", mwh: 6792.1 } } },
  };
  const unpaired = { ...booking, booking_id: "b2", facility_name: "Bacton entry", rows: [], per_day: {} };
  const data = { ...timeline([{ ...NBP, capacity: [booking] } as unknown as OperationsHubDTO, TTF]), unpaired_capacity: [unpaired] } as unknown as OperationsTimelineDTO;
  const lines = capacityLines(data, D1);
  assert.deepEqual(lines.map((line) => [line.booking.facility_name, line.paired, line.rows]), [["Easington entry", true, ["Northern supply"]], ["Bacton entry", false, []]]);
  assert.equal(lines[0].held?.value, 68_243);
  assert.equal(lines[0].booking.held.unit, "kWh/d");
  const capacity = rowCapacity(data.hubs[0], "entry-easington", D1);
  assert.equal(capacity?.short?.value, 231_757);
  // Not paired on a day the server sent nothing for; not paired with a row it does not name.
  assert.equal(rowCapacity(data.hubs[0], "entry-easington", D0), null);
  assert.equal(rowCapacity(data.hubs[0], "trade-nbp", D1), null);
});

test("recording is offered from the server's permission answer, never from a persona", () => {
  assert.equal(canRecordStatus(["portfolio.read", "gas_day.record"]), true);
  assert.equal(canRecordStatus(["portfolio.read"]), false);
  assert.equal(canRecordStatus(undefined), false);
});

test("quantities: native unit, true minus, signed into the hub", () => {
  assert.equal(quantityText(300_000, "th/d"), "+300,000");
  assert.equal(quantityText(-5_000, "MWh/d"), "−5,000");
  assert.equal(quantityText(12.34, "MWh/d"), "+12.3");
  assert.equal(quantityText(0, "MWh/d"), "0");
  assert.equal(quantityText(null, "MWh/d"), "–");
});

test("the screen: a simulated figure carries its mark, no empty sentence while reading, no ISO date, nothing sent", () => {
  const source = readOperationsScreenSource();
  // Every quantity cell that can be simulated draws the mark.
  assert.match(source, /cell\.simulated && pills \? <SimTag/);
  assert.match(source, /summary\.simulated && pills \? <SimTag/);
  // The empty sentence is drawn only in the "empty" state, after the read answered.
  assert.match(source, /state === "loading" \? \([\s\S]*?state === "error" \?[\s\S]*?state === "empty" \?/);
  // Days are written as desk days, never as an ISO date.
  assert.doesNotMatch(source, />\s*\{(day|cell|line)\.(gas_day|gasDay)\}\s*</);
  // The product prepares; a person sends. No call sends a nomination.
  assert.doesNotMatch(source, /api\.(submit|send|nominate)/i);
  // Recording needs the server's permission answer and is never offered on a stale screen.
  assert.match(source, /canRecord=\{canRecord && !glance && state !== "stale"\}/);
});

test("right after sign-in the three areas' landing reads are read into the cache, with the screens' own keys", () => {
  const prefetch = readFileSync(new URL("../src/app/data/landingPrefetch.ts", import.meta.url), "utf8");
  const controller = readFileSync(new URL("../src/app/hooks/useAppController.ts", import.meta.url), "utf8");
  const opportunities = readFileSync(new URL("../src/components/opportunities/OpportunitiesScreen.tsx", import.meta.url), "utf8");
  const operations = readOperationsScreenSource();
  const book = readFileSync(new URL("../src/components/MarketPositioningWorkspace.tsx", import.meta.url), "utf8");
  // Started once per signed-in principal, not after the workspace batch.
  assert.match(controller, /prefetchLandings\(useApiStore\.getState\(\)\.currentUser\?\.permissions\);\n\s*\}, \[warmPrincipal\]\);/);
  for (const key of ['readKey("/opportunities")', 'readKey("/portfolio/position-ladder", { months: 15 })', 'readKey("/desk/deals/pnl", { day: gasDay']) {
    assert.ok(opportunities.includes(key), `Opportunities reads ${key}`);
  }
  assert.match(prefetch, /readKey\("\/desk\/deals\/pnl", \{ day: gasDayOf\(nowMs\) \}\)/);
  assert.match(book, /useCachedRead\("\/portfolio\/books"/);
  assert.match(prefetch, /key: "\/portfolio\/books"/);
  // Operations reads through the very key and fetcher the prefetch fills.
  assert.match(operations, /useCachedRead<OperationsTimelineDTO>\(operationsTimelineKey\(\), readOperationsTimeline/);
  // Capacity comes with the timeline (paired by the server): no second read.
  assert.doesNotMatch(operations, /readCapacityBookings|capacityBookingsKey/);
  // Only what the identity may read; a failure is swallowed (a head start, never a dependency).
  assert.match(prefetch, /held\.has\(read\.permission\)/);
  assert.match(prefetch, /\.catch\(\(\) => undefined\)/);
});

test("found in use: a passed deadline names its zone, a stale timeline states its age once, the sheet copies as a table", () => {
  const source = readOperationsScreenSource();
  const en = JSON.parse(readFileSync(new URL("../src/i18n/en.json", import.meta.url), "utf8")) as Record<string, string>;
  // "passed 13:00" named no zone; the passed line says when in the hub's zone.
  assert.match(source, /line\.passed \? \(figure \? words\.passed\(figure\.at\) : ""\)/);
  // The stale line holds the age; the toolbar's "as of" is not repeated beside it.
  assert.match(source, /state === "stale" \? null : <span className="nx-meta ops-asof">/);
  assert.doesNotMatch(en["ops.stale"], /as of \{\{time\}\}/);
  // What is copied is shown cell for cell, and "1 lines" is one line.
  assert.match(source, /className="ops-sheet-table"/);
  assert.equal(en["ops.sheet.trade_label_one"], "Hub trades, {{count}} line");
  assert.equal(en["ops.sheet.trade_label_other"], "Hub trades, {{count}} lines");
});

test("Ctrl K: 'instruction sheet' opens the sheet, 'capacity' and an entry point open the capacity panel (T5)", async () => {
  const { filterPaletteCommands, operationsCommands } = await import("../src/app/experience/commandPalette.ts");
  const { operationsEntryPoints } = await import("../src/app/model/operationsModel.ts");
  const points = operationsEntryPoints(BOTH);
  assert.deepEqual(points, ["Easington"]);
  const commands = operationsCommands(points);
  const label = (command: { label?: string; subLabelKey?: string; labelKey: string }) => [command.label ?? command.labelKey, command.subLabelKey ?? ""].join(" ");
  const aliases = (command: { aliasKeys?: readonly string[] }) => (command.aliasKeys ?? []).map((key) => (key === "ops.alias.sheet" ? "Instruction sheet" : key === "ops.alias.capacity" ? "Capacity held" : key));
  assert.equal(filterPaletteCommands(commands, "instruction sheet", label, 8, aliases)[0]?.target.ops, "sheet");
  assert.equal(filterPaletteCommands(commands, "capacity", label, 8, aliases)[0]?.target.ops, "capacity");
  const easington = filterPaletteCommands(commands, "Easington", label, 8, aliases)[0];
  assert.equal(easington?.target.ops, "capacity");
  assert.equal(easington?.target.modeTask, "gasday");
  // The shell writes the parameter; the screen follows it and clears it.
  const shell = readFileSync(new URL("../src/app/shell/AppShell.tsx", import.meta.url), "utf8");
  const screen = readOperationsScreenSource();
  assert.match(shell, /url\.searchParams\.set\("ops_open", command\.target\.ops\)/);
  assert.match(screen, /if \(wanted === "sheet"\) setDrawer\(\{ kind: "sheet" \}\)/);
});

test("Delivery reads the days as Operations does: native unit, provisional where the schedule is not in (T15)", async () => {
  const { dailyBalanceReading } = await import("../src/app/model/gasDayModel.ts");
  const line = (ref: string, basis: string) => ({ ref, basis }) as never;
  const day = (gasDay: string, state: string, value: number, lines: unknown[]) => ({ gas_day: gasDay, state, residual_mwh: value / 34.12, net: { value, unit: "th/d", mwh: value / 34.12 }, lines }) as never;
  const reading = dailyBalanceReading([
    day(D0, "balanced", 0, [line("offtake", "scheduled"), line("brae", "nominated")]),
    day(D1, "long", 20_000, [line("offtake", "scheduled"), line("brae", "nominated")]),
    day(D2, "long", 95_540, [line("brae", "contract_quantity")]),
  ]);
  assert.deepEqual(reading.map((item) => [item.word, item.net?.unit]), [["in_band", "th/d"], ["to_sell", "th/d"], ["provisional", "th/d"]]);
  const panel = readFileSync(new URL("../src/components/DailyBalancePanel.tsx", import.meta.url), "utf8");
  assert.match(panel, /t\("ops\.balance\.long", \{ quantity: amount \}\)/);
  const en = JSON.parse(readFileSync(new URL("../src/i18n/en.json", import.meta.url), "utf8")) as Record<string, string>;
  assert.equal(en["ops.balance.long"], "long {{quantity}}: to sell or leave to cash-out");
});

/* ------------------------------------------------------------------ review round 3 */

test("R10: the re-nomination zone follows the hub and the gas day's date (CEST in summer)", () => {
  assert.equal(hubZoneOn("TTF", "2027-07-15"), "CEST");
  assert.equal(hubZoneOn("TTF", "2026-12-04"), "CET");
  assert.equal(hubZoneOn("NBP", "2027-07-15"), "UK");
  assert.equal(hubZoneOn("NBP", "2026-12-04"), "UK");
});

test("R12: gas days in Chinese are written in Chinese", () => {
  assert.equal(localDay("2026-12-03", true, "zh-CN"), "12月3日 周四");
  assert.equal(localDay("2026-12-03", false, "zh"), "12月3日");
  assert.equal(localDayWithYear("2026-12-03", "zh"), "2026年12月3日 周四");
  assert.equal(localDayWithYear("2026-12-03", "en"), "Thu 3 Dec 2026");
});

function outageCell(): OperationsCellDTO {
  return cell(D1, 21_058, "th/d", {
    ref: "contract:haldor",
    basis: "contract_quantity_less_outage",
    contract_quantity: { value: 81_891, unit: "th/d", mwh: 2400 } as OperationsCellDTO["quantity"],
    adjustments: [{ kind: "outage", source: "remit", id: "o1", asset: "Haldor platform", share_out_pct: 74.3 }],
    status: status("to_send", { expected: { value: 21_058, unit: "th/d", mwh: 617.2, basis: "contract_quantity_less_outage" } }),
  });
}

test("R2: the basis says what the number is: contract quantity less outage, expected", () => {
  const figures = lineFigures(outageCell());
  assert.equal(figures.expected, 21_058);
  assert.deepEqual(figures.outage, { contract: 81_891, cut: 60_833, asset: "Haldor platform" });
  // The three figures add up as written.
  assert.equal(figures.outage!.contract - figures.outage!.cut, figures.expected);
  const data = timeline([{ ...NBP, rows: [row("entry-h", "entry", { [D1]: outageCell() }, { label: "Haldor supply" })] } as OperationsHubDTO]);
  const sheet = instructionSheet(data, D1);
  const line = sheet.lines.find((item) => item.label === "Haldor supply")!;
  assert.deepEqual(line.outage, { contract: 81_891, cut: 60_833, asset: "Haldor platform" });
  const words: SheetWords = { ...WORDS, basisWord: (basis, item) => (item?.outage ? `contract ${item.outage.contract} less outage ${item.outage.cut}` : basis) };
  const text = sheetTable(sheet, words, META);
  assert.match(text, /contract 81891 less outage 60833/);
});

test("R14: a cargo's send-out and a slot's send-out are told apart on the sheet", () => {
  const cargo = row("send|lng:c1", "send_out", { [D1]: cell(D1, 4_800, "MWh/d", { ref: "lng:c1", status: status("to_send") }) }, { label: "Gate terminal", cargo_id: "c1" } as Partial<OperationsRowDTO>);
  const slot = row("send|lng:s1", "send_out", { [D1]: cell(D1, 2_400, "MWh/d", { ref: "lng:s1", status: status("to_send") }) }, { label: "Gate terminal" } as Partial<OperationsRowDTO>);
  const sheet = instructionSheet(timeline([{ ...TTF, rows: [cargo, slot] } as OperationsHubDTO]), D1);
  assert.deepEqual(sheet.lines.map((line) => [line.label, line.cargoId]), [["Gate terminal", "c1"], ["Gate terminal", null]]);
  const labels = sheetTable(sheet, { ...WORDS, lineLabel: (line) => (line.cargoId ? `Cargo send-out ${line.label}` : `Slot send-out ${line.label}`) }, META);
  assert.match(labels, /Cargo send-out Gate terminal/);
  assert.match(labels, /Slot send-out Gate terminal/);
});

test("R14: \"Record as sent\" does not pre-tick a line whose cut-off has passed", () => {
  const data = mismatchTimeline();
  const sheet = instructionSheet(data, D1);
  const before = reviewLines(sheet, "sent", NOW);
  const after = reviewLines(sheet, "sent", Date.parse("2026-12-04T23:00:00Z"));
  const todo = (lines: typeof before) => lines.find((item) => item.line.label === "Todo beach")!;
  assert.ok(todo(before).line.deadlineUtc);
  assert.deepEqual([todo(before).cutoffPassed, todo(before).checked], [false, true]);
  assert.deepEqual([todo(after).cutoffPassed, todo(after).checked, todo(after).blocked], [true, false, null]);
});

test("R9: one counterparty names the trade row; several are counted", () => {
  const one = row("t", "trades", {}, { direction: "in", label: "1", prompt_trade: true, trades: 1, counterparties: ["Aldermoor"] } as Partial<OperationsRowDTO>);
  assert.deepEqual(tradeRowParts(one), { side: "bought", name: "Aldermoor", count: 1, counterparties: 1 });
  const many = row("t", "trades", {}, { direction: "out", label: "3", prompt_trade: true, trades: 3, counterparties: ["Aldermoor", "Brightwell"] } as Partial<OperationsRowDTO>);
  assert.deepEqual(tradeRowParts(many), { side: "sold", name: null, count: 3, counterparties: 2 });
});

test("R1, R7, R11: rows are never clipped, the pager names its days, and the screen re-reads every 30 s", () => {
  const source = readOperationsScreenSource();
  const css = readFileSync(new URL("../src/components/operations/operations.css", import.meta.url), "utf8");
  assert.match(source, /OPERATIONS_POLL_MS = 30_000/);
  assert.match(source, /ops\.days\.prev_n/);
  assert.match(source, /ops\.days\.next_n/);
  assert.match(source, /CAPACITY_SHOWN/);
  assert.doesNotMatch(source, /useFitHeight/);
  assert.match(css, /\.ops-nowrap\s*\{[^}]*white-space:\s*nowrap/);
});
