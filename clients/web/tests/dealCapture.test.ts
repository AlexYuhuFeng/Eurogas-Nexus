import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import type { OpenDifferenceDTO } from "../src/api/deals.ts";
import {
  canMakeTicket,
  canMakeTicketAgain,
  closeNeedsNote,
  dealSourceText,
  differenceText,
  duplicateTrades,
  etrmBadge,
  importNoteLines,
  isProvisional,
  shownDecimal,
  ticketableKeys,
  todayIso,
} from "../src/app/model/dealCaptureModel.ts";
import { PRODUCT_MODES } from "../src/app/navigation/modeNavigation.ts";

const t = (key: string, options?: Record<string, unknown>) => `${key}${options ? JSON.stringify(options) : ""}`;

test("the blotter is a task of the book, not a page of its own", () => {
  const book = PRODUCT_MODES.find((mode) => mode.id === "book");
  // The three-area design: the blotter is Book → Close the business day.
  const blotter = book?.tasks.find((task) => task.id === "close");
  assert.equal(blotter?.page, "contracts");
  assert.equal(blotter?.pageTask, "deals");
  assert.deepEqual(blotter?.permissions, ["portfolio.read"]);
});

test("each row says where the deal came from: file and line, by hand, or the ETRM's booking", () => {
  assert.equal(dealSourceText({ source: { kind: "file", file_name: "ice.csv", line: 4 } }, t), 'deals.source_file{"file":"ice.csv","line":4}');
  assert.equal(dealSourceText({ source: { kind: "manual", entered_by: "trader.a" } }, t), 'deals.source_manual{"who":"trader.a"}');
  assert.equal(dealSourceText({ source: { kind: "etrm", booking_id: "E-3", entered_by: "trader.a" } }, t), 'deals.source_etrm{"booking":"E-3","who":"trader.a"}');
});

test("a phone trade says so, with its call reference when there is one", () => {
  assert.equal(dealSourceText({ source: { kind: "phone", entered_by: "trader.a" } }, t), 'deals.source_phone{"who":"trader.a"}');
  assert.equal(
    dealSourceText({ source: { kind: "phone", entered_by: "trader.a", call_reference: "line 3" } }, t),
    'deals.source_phone_call{"who":"trader.a","call":"line 3"}',
  );
});

test("one quiet badge: provisional, then ticket made, then nothing once booked", () => {
  const phone = { status: "live", origin: "phone", booking_state: "provisional", etrm_state: "provisional", ticket_id: null } as const;
  assert.equal(etrmBadge(phone), "provisional");
  assert.equal(canMakeTicket(phone), true);
  assert.equal(canMakeTicketAgain(phone), false);
  const ticketed = { ...phone, etrm_state: "ticket_made", ticket_id: "abc" } as const;
  assert.equal(etrmBadge(ticketed), "ticket_made");
  assert.equal(canMakeTicket(ticketed), false);
  assert.equal(canMakeTicketAgain(ticketed), true);
  const booked = { ...ticketed, booking_state: "booked", etrm_state: "booked" } as const;
  assert.equal(etrmBadge(booked), null);
  assert.equal(canMakeTicketAgain(booked), false);
  // A screen trade from a file is never ticketed here; a cancelled phone trade neither.
  assert.equal(canMakeTicket({ ...phone, origin: "file" }), false);
  assert.equal(canMakeTicket({ ...phone, status: "cancelled" }), false);
  assert.deepEqual(
    ticketableKeys([
      { ...phone, deal_key: "OTC:P-1" },
      { ...ticketed, deal_key: "OTC:P-2" },
      { ...phone, origin: "file", deal_key: "ICE:1" },
    ]),
    ["OTC:P-1"],
  );
});

test("a possible duplicate is read from the answer; any other failure is not", () => {
  const trade = { deal_key: "OTC:P-1" };
  assert.deepEqual(duplicateTrades({ detail: { code: "possible_duplicate_trade", trades: [trade] } }), [trade]);
  assert.equal(duplicateTrades({ detail: { code: "hub_unknown" } }), null);
  assert.equal(duplicateTrades(new Error("API 500")), null);
  assert.equal(duplicateTrades(null), null);
});

test("a live trade is provisional until the ETRM books it; a cancelled one is not marked", () => {
  assert.equal(isProvisional({ status: "live", booking_state: "provisional" }), true);
  assert.equal(isProvisional({ status: "live", booking_state: null }), true);
  assert.equal(isProvisional({ status: "live", booking_state: "booked" }), false);
  assert.equal(isProvisional({ status: "cancelled", booking_state: "provisional" }), false);
});

test("exact decimals are formatted for display only, in the app's language", () => {
  assert.equal(shownDecimal("-1860", "en", 0), "−1,860");
  assert.equal(shownDecimal(null, "en", 0), "–");
  assert.equal(shownDecimal("31.25", "zh-CN", 3), "31.250");
  assert.equal(todayIso(new Date("2026-11-27T23:30:00Z")), "2026-11-27");
});

test("an open difference reads both sides, and the close needs a note only while one is open", () => {
  const differs: OpenDifferenceDTO = {
    id: "a1", kind: "field_differs", deal_key: "BROKER:B-1", etrm_booking_id: "E-3", hub: "TTF", product: "Jan-27", book_id: "desk-a",
    matched_by: "nexus_id", can_take: true, trade: null, booking: null,
    fields: [{ field: "volume", ours: "7750", etrm: "7440", unit: "MWh" }, { field: "side", ours: "buy", etrm: "sell", unit: null }],
  };
  const unbooked: OpenDifferenceDTO = {
    ...differs, id: "b2", kind: "not_booked", etrm_booking_id: null, matched_by: null, can_take: false, fields: [],
    trade: { side: "buy", total_mwh: "3100", price_per_mwh: "31.25", currency: "EUR" },
  };
  assert.equal(
    differenceText(differs, t),
    'eod.detail.field{"field":"eod.field.volume","ours":"7750 MWh","etrm":"7440 MWh"}; eod.detail.field{"field":"eod.field.side","ours":"buy","etrm":"sell"}',
  );
  assert.equal(differenceText(unbooked, t), 'eod.detail.side{"side":"buy","mwh":"3100","price":"31.25","currency":"EUR"}');
  assert.equal(differenceText({ ...unbooked, trade: null }, t), "");
  assert.equal(closeNeedsNote([differs, unbooked], ""), true);
  assert.equal(closeNeedsNote([differs], "  "), true);
  assert.equal(closeNeedsNote([differs], "broker confirms 240 MWh/d"), false);
  assert.equal(closeNeedsNote([], ""), false);
});

test("both locales carry every deal capture string", () => {
  const en = JSON.parse(readFileSync(new URL("../src/i18n/en.json", import.meta.url), "utf8")) as Record<string, string>;
  const zh = JSON.parse(readFileSync(new URL("../src/i18n/zh.json", import.meta.url), "utf8")) as Record<string, string>;
  const ours = Object.keys(en).filter((key) => key.startsWith("deals.") || key.startsWith("eod."));
  assert.ok(ours.length > 100);
  for (const key of ours) assert.ok(zh[key], key);
  assert.equal(zh["deals.status_estimate"], "交易台估算，ETRM 日结前");
  for (const kind of ["field_differs", "not_booked", "etrm_only"]) assert.ok(en[`eod.kind.${kind}`] && zh[`eod.kind.${kind}`], kind);
  for (const field of ["status", "book", "side", "hub", "period", "volume", "price", "counterparty"]) assert.ok(zh[`eod.field.${field}`], field);
  for (const key of ["deals.phone_title", "deals.phone_duplicate", "deals.ticket_make", "deals.ticket_made", "deals.ticket_again"]) {
    assert.ok(en[key] && zh[key] && en[key] !== zh[key], key);
  }
});


test("an import says which rows were read with an assumed price unit, in both languages (EN-12 review)", () => {
  const en = JSON.parse(readFileSync(new URL("../src/i18n/en.json", import.meta.url), "utf8")) as Record<string, string>;
  const zh = JSON.parse(readFileSync(new URL("../src/i18n/zh.json", import.meta.url), "utf8")) as Record<string, string>;
  assert.ok(en["deals.note.price_unit_assumed"] && zh["deals.note.price_unit_assumed"]);
  const t = (key: string, options?: Record<string, unknown>) =>
    (en[key] ?? String(options?.defaultValue)).replace(/\{\{(\w+)\}\}/g, (_m, name) => String(options?.[name]));
  const result = { deals: [
    { deal_key: "EEX:1", line: 2, outcome: "new", notes: [{ code: "price_unit_assumed", value: "EUR/MWh", text: "x" }] },
    { deal_key: "EEX:2", line: 3, outcome: "new", notes: [] },
  ] };
  assert.deepEqual(importNoteLines(result, t), ["Line 2: price unit not stated, read as EUR/MWh (the hub's quote)."]);
  assert.deepEqual(importNoteLines({}, t), []);
});
