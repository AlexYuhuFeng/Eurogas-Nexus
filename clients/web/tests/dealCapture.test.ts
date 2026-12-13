import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import type { OpenDifferenceDTO } from "../src/api/deals.ts";
import {
  canAssign,
  canMakeTicket,
  canMakeTicketAgain,
  closeNeedsNote,
  dealSourceText,
  decisionText,
  decisionValue,
  differenceText,
  differingKeys,
  duplicateTrades,
  etrmBadge,
  etrmColumn,
  feedState,
  importNoteLines,
  isProvisional,
  parseDecisionValue,
  sameTradeTwice,
  shownDecimal,
  ticketableKeys,
  todayIso,
} from "../src/app/model/dealCaptureModel.ts";
import { PRODUCT_MODES, redirectSearch } from "../src/app/navigation/modeNavigation.ts";

const t = (key: string, options?: Record<string, unknown>) => `${key}${options ? JSON.stringify(options) : ""}`;

test("Trades is a task of the book; Close keeps the close and links to it", () => {
  const book = PRODUCT_MODES.find((mode) => mode.id === "book");
  assert.deepEqual(book?.tasks.filter((task) => !task.parked).map((task) => task.id), ["position", "limits", "trades", "close"]);
  const trades = book?.tasks.find((task) => task.id === "trades");
  assert.equal(trades?.page, "contracts");
  assert.equal(trades?.pageTask, "trades");
  assert.deepEqual(trades?.permissions, ["portfolio.read"]);
  // The blotter's earlier name finds Trades; Close keeps its address (task=deals).
  assert.ok(trades?.aliasKeys?.includes("nav.mode.book.blotter"));
  const close = book?.tasks.find((task) => task.id === "close");
  assert.equal(close?.pageTask, "deals");
  assert.ok(!close?.aliasKeys?.includes("nav.mode.book.blotter"));
  // An old link to the blotter lands on Trades.
  assert.equal(redirectSearch("?mode=book&task=blotter"), "workspace=contracts&task=trades");
  // One home (rule 9): Close does not render the trades, it links to them; Trades links to Close.
  const workspace = readFileSync(new URL("../src/components/PortfolioWorkspace.tsx", import.meta.url), "utf8");
  assert.match(workspace, /task === "trades" && <TradesPanel/);
  assert.doesNotMatch(workspace, /task === "deals" && <TradesPanel/);
  const close_ = readFileSync(new URL("../src/components/EndOfDayPanel.tsx", import.meta.url), "utf8");
  assert.match(close_, /data-open-trades/);
  assert.doesNotMatch(close_, /dealBlotter\(/);
});

test("Trades shows no price or position figure: Position and Limits own them", () => {
  const panel = readFileSync(new URL("../src/components/TradesPanel.tsx", import.meta.url), "utf8");
  for (const column of ['id: "price"', 'id: "net"', 'id: "avg_buy"', "deal-totals", "totals_title"]) {
    assert.ok(!panel.includes(column), column);
  }
});

test("the ETRM column: provisional, ticket in file, booked, differs", () => {
  const base = { deal_key: "OTC:P-1", status: "live", origin: "phone", booking_state: "provisional", etrm_state: "provisional", ticket_id: null } as const;
  assert.equal(etrmColumn(base), "provisional");
  assert.equal(etrmColumn({ ...base, etrm_state: "ticket_made", ticket_id: "t1" }), "ticket_made");
  assert.equal(etrmColumn({ ...base, booking_state: "booked", etrm_state: "booked" }), "booked");
  const differing = differingKeys([
    { id: "d1", kind: "field_differs", deal_key: "OTC:P-1", etrm_booking_id: "BK-1", hub: "TTF", product: "Dec-26", book_id: "a", matched_by: "nexus_id", fields: [], trade: null, booking: null, can_take: true },
    { id: "d2", kind: "not_booked", deal_key: "OTC:P-2", etrm_booking_id: null, hub: "TTF", product: "Dec-26", book_id: "a", matched_by: null, fields: [], trade: null, booking: null, can_take: false },
  ]);
  // Only a booking with other fields "differs"; a trade not booked yet stays provisional here.
  assert.deepEqual([...differing], ["OTC:P-1"]);
  assert.equal(etrmColumn({ ...base, booking_state: "booked", etrm_state: "booked" }, differing), "differs");
  assert.equal(etrmColumn({ ...base, deal_key: "OTC:P-2" }, differing), "provisional");
  assert.equal(etrmColumn({ ...base, status: "cancelled" }, differing), null);
  // Trader and book are assigned only before the ETRM books the trade.
  assert.equal(canAssign(base), true);
  assert.equal(canAssign({ ...base, booking_state: "booked" }), false);
});

test("the feed status is honest: no feed connected, a feed delayed, or live", () => {
  assert.deepEqual(feedState(undefined), { state: "not_connected", delayed: [] });
  assert.deepEqual(feedState({ feeds: [], watched_folder: true, last_file_at_utc: null }), { state: "not_connected", delayed: [] });
  const feeds = [
    { name: "Exchange A", state: "live", last_trade_at_utc: null },
    { name: "Broker B", state: "delayed", last_trade_at_utc: null },
  ] as const;
  assert.deepEqual(feedState({ feeds: [...feeds], watched_folder: false, last_file_at_utc: null }), { state: "delayed", delayed: ["Broker B"] });
  assert.equal(feedState({ feeds: [feeds[0]], watched_folder: false, last_file_at_utc: null }).state, "live");
});

test("the same trade twice, and the decision behind a trade", () => {
  assert.equal(sameTradeTwice({ status: "live", same_as: ["ICE:1"] }), true);
  assert.equal(sameTradeTwice({ status: "live", same_as: [] }), false);
  assert.equal(sameTradeTwice({ status: "cancelled", same_as: ["ICE:1"] }), false);
  assert.equal(decisionValue({ kind: "hedge_band", ref: "C-7" }), "hedge_band:C-7");
  assert.equal(decisionValue(null), "");
  assert.deepEqual(parseDecisionValue("opportunity:opp:1"), { kind: "opportunity", ref: "opp:1" });
  assert.equal(parseDecisionValue(""), null);
  assert.equal(parseDecisionValue("order:1"), null);
  const linked = { kind: "opportunity", ref: "opp-1", label: "TTF Dec over Jan", linked_by: "t", linked_at_utc: null } as const;
  assert.equal(decisionText(linked, t), 'trades.decision.opportunity{"name":"TTF Dec over Jan"}');
  assert.equal(decisionText({ ...linked, label: null }, t), 'trades.decision.opportunity{"name":"opp-1"}');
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
  const ours = Object.keys(en).filter((key) => key.startsWith("deals.") || key.startsWith("eod.") || key.startsWith("trades."));
  assert.ok(ours.length > 100);
  for (const key of ours) assert.ok(zh[key], key);
  assert.equal(zh["deals.status_estimate"], "交易台估算，ETRM 日结前");
  for (const kind of ["field_differs", "not_booked", "etrm_only"]) assert.ok(en[`eod.kind.${kind}`] && zh[`eod.kind.${kind}`], kind);
  for (const field of ["status", "book", "side", "hub", "period", "volume", "price", "counterparty"]) assert.ok(zh[`eod.field.${field}`], field);
  for (const key of ["deals.phone_title", "deals.phone_duplicate", "deals.ticket_make", "deals.ticket_made", "deals.ticket_again", "trades.title", "trades.feed.not_connected", "trades.etrm.ticket_made", "trades.etrm.differs", "trades.same_twice", "nav.area.book.trades"]) {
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
