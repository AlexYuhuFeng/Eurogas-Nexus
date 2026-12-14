/**
 * Opportunities (key 1, web client design revision 2): the pure parts of the one screen.
 *
 * - The ranked list: the engine's opportunities (`/api/opportunities`) and the desk's slot
 *   auction and cargo quote cases (`/api/desk/regas-auctions`) in one list, by the time left and
 *   then by the engine's own rank. A case says its room at the entered level, or that it is not
 *   viable at that level with its price at target margin, in neutral words: reference figures,
 *   never a maximum or a limit, and nothing here bids (AGENTS rule 8).
 * - Due elsewhere: what another area is waiting for (a nomination step, a limit, a scheduling
 *   break, a cargo message) and what just happened (an outage), each with where it is acted on.
 * - Deadlines: today's and the coming days' dated lines (auction closes, publications,
 *   non-trading days).
 *
 * Pure: every function takes the clock, so a test pins it.
 */
import type { OpportunityListDTO, OpportunityRowDTO, TodayNeedsMeItemDTO } from "../../api/client.ts";
import type { RegasAnswerDTO, RegasCaseDTO } from "../../api/regasAuction.ts";
import type { BoardEvent } from "./traderEventsModel.ts";
import type { BoardSelection } from "./traderDetailModel.ts";
import type { BoardContract } from "./traderBoardModel.ts";
import { deskTimeZone, UK_TIME_ZONE } from "../../components/ui/countdownModel.ts";
import { MARKET_TIME_ZONE } from "../time/timeFormat.ts";

/* ------------------------------------------------------------------ the ranked list */

export type OppItem =
  | { kind: "opportunity"; key: string; row: OpportunityRowDTO; deadlineMs: number | null; rank: number }
  | { kind: "regas"; key: string; item: RegasCaseDTO; deadlineMs: number | null; rank: number };

const LANE_ORDER = ["must_act", "could_act", "market"] as const;

function parseMs(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const ms = Date.parse(iso);
  return Number.isFinite(ms) ? ms : null;
}

/** Every row the engine shows, lanes first (must act, could act, market), in its own order. */
export function engineRows(list: OpportunityListDTO | null | undefined): OpportunityRowDTO[] {
  if (!list) return [];
  return LANE_ORDER.flatMap((lane) => list.lanes?.[lane]?.items ?? []);
}

/**
 * One list, ranked: what is still open by its deadline (soonest first), then what has no
 * deadline in the engine's order, then cases that are closed (won, lost, lapsed) last. A case
 * that closed leaves for Book and Operations after a day; the list keeps it until then.
 */
export function rankedItems(
  list: OpportunityListDTO | null | undefined,
  cases: readonly RegasCaseDTO[],
  nowMs: number,
): OppItem[] {
  const out: OppItem[] = [];
  engineRows(list).forEach((row, index) => {
    if (row.state === "expired" || row.state === "converted") return;
    out.push({
      kind: "opportunity",
      key: `opp:${row.opportunity_id}`,
      row,
      deadlineMs: parseMs(row.deadline_utc ?? row.expires_at_utc),
      rank: row.rank?.position ?? index + 1,
    });
  });
  cases.forEach((item, index) => {
    const closedMs = parseMs(item.closed_at_utc);
    if (item.state !== "open" && closedMs !== null && nowMs - closedMs > 86_400_000) return;
    out.push({ kind: "regas", key: `regas:${item.case_id}`, item, deadlineMs: parseMs(item.auction_closes_at_utc), rank: index + 1 });
  });
  const open = (entry: OppItem) => (entry.kind === "regas" ? entry.item.state === "open" : true);
  const future = (entry: OppItem) => entry.deadlineMs !== null && entry.deadlineMs > nowMs;
  return out
    .map((entry, order) => ({ entry, order }))
    .sort((a, b) => {
      const openA = open(a.entry) ? 0 : 1;
      const openB = open(b.entry) ? 0 : 1;
      if (openA !== openB) return openA - openB;
      const futureA = future(a.entry) ? 0 : 1;
      const futureB = future(b.entry) ? 0 : 1;
      if (futureA !== futureB) return futureA - futureB;
      if (futureA === 0 && a.entry.deadlineMs !== b.entry.deadlineMs) return (a.entry.deadlineMs ?? 0) - (b.entry.deadlineMs ?? 0);
      return a.order - b.order;
    })
    .map(({ entry }) => entry);
}

/* ------------------------------------------------------------------ a case's room */

export type RegasRoomKind = "room" | "not_viable" | "at_target" | "no_level" | "not_valued" | "illustration";

export interface RegasRoom {
  kind: RegasRoomKind;
  /**
   * Price at target margin in the auction's quotation, as sent: the API's maximum bid, which
   * includes the desk margin.
   */
  targetPrice: string | null;
  /** Break-even slot price (zero margin) in the same quotation, as sent; null when the case's
   * answer does not hold one (audit EN-16: the row says "not held" only then). */
  breakEven: string | null;
  level: string | null;
  /** Room at the entered level (price at target margin − level), signed, as sent. */
  room: string | null;
  unit: string;
}

/** The quotation's unit: "EUR/MWh" or "EUR per slot". */
export function regasUnit(answer: Pick<RegasAnswerDTO, "currency" | "quotation">): string {
  return answer.quotation === "per_mwh" ? `${answer.currency}/MWh` : `${answer.currency}`;
}

/**
 * What a case is worth now, in the design's neutral words. The server's state names
 * (`room`, `at_limit`, `stop`) are read for the sign only: the screen never says "stop" or
 * "limit" about a reference price.
 */
export function regasRoom(answer: RegasAnswerDTO | null | undefined): RegasRoom | null {
  if (!answer) return null;
  const unit = regasUnit(answer);
  const breakEven = answer.break_even_slot_quoted ?? null;
  if (!answer.computed || answer.state === "missing_inputs") return { kind: "not_valued", targetPrice: null, breakEven: null, level: answer.level ?? null, room: null, unit };
  const targetPrice = answer.max_bid_quoted ?? null;
  if (answer.state === "illustration") return { kind: "illustration", targetPrice, breakEven, level: answer.level ?? null, room: null, unit };
  if (!answer.level || answer.headroom === null || answer.headroom === undefined || answer.state === "no_level") {
    return { kind: "no_level", targetPrice, breakEven, level: null, room: null, unit };
  }
  const room = Number(answer.headroom);
  const kind: RegasRoomKind = !Number.isFinite(room) ? "no_level" : room < 0 ? "not_viable" : room === 0 ? "at_target" : "room";
  return { kind, targetPrice, breakEven, level: answer.level, room: answer.headroom, unit };
}

/** "+0.273" / "−0.040": a signed decimal as the desk writes it (a true minus sign). */
export function signedText(value: string | number | null | undefined, decimals: number): string {
  if (value === null || value === undefined || value === "") return "–";
  const number = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(number)) return "–";
  const fixed = Math.abs(number).toFixed(decimals);
  if (Number(fixed) === 0) return fixed;
  return `${number < 0 ? "−" : "+"}${fixed}`;
}

export function plainText(value: string | number | null | undefined, decimals: number): string {
  if (value === null || value === undefined || value === "") return "–";
  const number = typeof value === "number" ? value : Number(value);
  return Number.isFinite(number) ? number.toFixed(decimals) : "–";
}

/* ------------------------------------------------------------------ due elsewhere */

/** Where a line is worked on; "news" opens the item's detail in Board's own drawer. */
export type DueWhere = "operations" | "book" | "map" | "opportunities" | "news";

export interface DueLine {
  key: string;
  /** When it is due, or when it happened. */
  atMs: number | null;
  text: string;
  where: DueWhere;
  /** Past: it happened (an outage, a breach); else it is due. */
  happened: boolean;
  /** It was due and its time has gone by (review round 3, B3): its own group, dropped later. */
  passed?: boolean;
  /** The zone it is dated in: UK time for GB items, else CET/CEST. */
  timeZone: string;
  simulated: boolean;
  item?: TodayNeedsMeItemDTO;
  event?: BoardEvent;
  /** A news item's id: its line opens the item's detail (source, exposures, note for my book). */
  newsItemId?: string;
}

const NEED_WHERE: Readonly<Record<TodayNeedsMeItemDTO["kind"], DueWhere | null>> = {
  nomination: "operations",
  reconciliation: "operations",
  cargo: "operations",
  limit: "book",
  outage: "map",
  // An opportunity is in the list itself.
  opportunity: null,
};

/**
 * What another area is waiting for, and what just happened: the server's "needs me" items (not
 * the opportunities, which are the list), and the unplanned outages and news items of the last
 * day that touch the book (news that does not touch it stays off Board). Soonest due first, then
 * the latest that happened.
 */
/** How long a passed item stays in its "passed" group before it drops (review round 3, B3). */
export const PASSED_KEEP_MS = 2 * 3_600_000;

export function dueElsewhere(needs: readonly TodayNeedsMeItemDTO[], events: readonly BoardEvent[], nowMs: number, limit = 6): DueLine[] {
  const lines: DueLine[] = [];
  const seenOutages = new Set<string>();
  for (const item of needs) {
    const where = NEED_WHERE[item.kind];
    if (!where) continue;
    const due = parseMs(item.deadline_utc ?? null);
    const happenedAt = parseMs(item.since_utc ?? item.as_of ?? null);
    if (item.kind === "outage") seenOutages.add(item.id);
    lines.push({
      key: `need:${item.kind}:${item.id}`,
      atMs: due ?? happenedAt,
      text: item.title,
      where,
      happened: due === null,
      timeZone: deskTimeZone([item.hub, item.title]),
      simulated: item.simulated,
      item,
    });
  }
  for (const event of events) {
    if ((event.kind !== "unplanned" && event.kind !== "news") || !event.touchesBook) continue;
    const at = parseMs(event.at);
    if (at === null || nowMs - at > 86_400_000 || at > nowMs) continue;
    if (event.kind === "news") {
      lines.push({ key: event.key, atMs: at, text: event.what, where: "news", happened: true, timeZone: deskTimeZone(event.hubs), simulated: false, event, newsItemId: event.key.replace(/^news:/, "") });
      continue;
    }
    if (seenOutages.has(event.key.replace(/^outage:/, ""))) continue;
    lines.push({ key: event.key, atMs: at, text: event.what, where: "map", happened: true, timeZone: deskTimeZone(event.hubs), simulated: event.simulated, event });
  }
  // Re-evaluated against the clock on every render: a due time gone by moves the line to the
  // passed group, and a passed line drops after PASSED_KEEP_MS.
  for (const line of lines) {
    if (!line.happened && line.atMs !== null && line.atMs <= nowMs) line.passed = true;
  }
  const kept = lines.filter((line) => !line.passed || (line.atMs !== null && nowMs - line.atMs <= PASSED_KEEP_MS));
  const due = kept.filter((line) => !line.happened && !line.passed).sort((a, b) => (a.atMs ?? Infinity) - (b.atMs ?? Infinity));
  const happened = kept.filter((line) => line.happened).sort((a, b) => (b.atMs ?? 0) - (a.atMs ?? 0));
  const passed = kept.filter((line) => line.passed).sort((a, b) => (b.atMs ?? 0) - (a.atMs ?? 0));
  return [...due, ...happened, ...passed].slice(0, limit);
}

/* ------------------------------------------------------------------ deadlines */

export interface DeadlineLine {
  key: string;
  atMs: number;
  text: string;
  kind: "auction" | "opportunity" | "calendar";
  /** The zone it is dated in (every deadline shows its zone). */
  timeZone: string;
  /** Its time has gone by: shown in the "passed" group until it drops (review round 3, B3). */
  passed?: boolean;
}

/** A passed deadline stays this long in its group, then drops. */
export const PASSED_DEADLINE_KEEP_MS = 3_600_000;

/**
 * Dated lines from now on: the open cases' closes, the engine's deadlines, and the publication
 * calendar (capacity auctions, publications, non-trading days). Soonest first.
 */
export function deadlineLines(
  items: readonly OppItem[],
  calendar: readonly BoardEvent[],
  nowMs: number,
  label: { auction: (item: RegasCaseDTO) => string; opportunity: (row: OpportunityRowDTO) => string },
  limit = 12,
): DeadlineLine[] {
  const out: DeadlineLine[] = [];
  for (const entry of items) {
    if (entry.deadlineMs === null || entry.deadlineMs <= nowMs) continue;
    if (entry.kind === "regas") {
      if (entry.item.state !== "open") continue;
      out.push({ key: entry.key, atMs: entry.deadlineMs, text: label.auction(entry.item), kind: "auction", timeZone: caseTimeZone(entry.item) });
    } else if (entry.row.deadline_utc) {
      out.push({ key: entry.key, atMs: entry.deadlineMs, text: label.opportunity(entry.row), kind: "opportunity", timeZone: deskTimeZone(entry.row.subject) });
    }
  }
  // One deadline per event: an open case's close is in the list already; the desk calendar's
  // copy of it ("regas_auction_close:<case id>") is not repeated.
  const listedCases = new Set(out.filter((line) => line.kind === "auction").map((line) => line.key.replace(/^regas:/, "")));
  for (const event of calendar) {
    const at = parseMs(event.at);
    if (at === null || at < nowMs - PASSED_DEADLINE_KEEP_MS) continue;
    const closes = /regas_auction_close:([^:]+)$/.exec(event.key);
    if (closes && listedCases.has(closes[1])) continue;
    // The calendar item names no country or zone (the API has no such field): its hubs and the
    // words that name it (venue, publisher, title) decide UK or CET.
    out.push({ key: event.key, atMs: at, text: event.what, kind: "calendar", timeZone: deskTimeZone([...event.hubs, ...(event.zoneWords ?? []), event.what]) });
  }
  for (const line of out) if (line.atMs <= nowMs) line.passed = true;
  const coming = out.filter((line) => !line.passed).sort((a, b) => a.atMs - b.atMs);
  const passed = out.filter((line) => line.passed).sort((a, b) => b.atMs - a.atMs);
  return [...coming, ...passed].slice(0, limit);
}

/**
 * The zone a case is dated in: its own stated auction zone when it has one (UK time for
 * Europe/London, the continent's CET/CEST for another European zone, else the stated zone), so
 * the list and the case screen agree; the hub and terminal rule only as a fallback (item 17).
 */
export function caseTimeZone(item: Pick<RegasCaseDTO, "hub" | "terminal_name" | "inputs">, stated: string | null = null): string {
  const zone = stated ?? item.inputs?.auction?.time_zone ?? null;
  if (zone) {
    if (zone === UK_TIME_ZONE) return UK_TIME_ZONE;
    if (zone.startsWith("Europe/")) return MARKET_TIME_ZONE;
    return zone;
  }
  return deskTimeZone([item.hub, item.terminal_name]);
}

export type EngineDeadline =
  | { kind: "deadline"; iso: string }
  | { kind: "under_way" }
  | { kind: "delivery" }
  | { kind: "none" };

/**
 * What the list's deadline column says for an engine row (review item 4b/4d): its decision
 * deadline when it has one; "under way" once delivery has started; else its delivery period
 * (an indication's validity months out is not a deadline); else nothing.
 */
export function engineDeadline(row: Pick<OpportunityRowDTO, "deadline_utc" | "period_start" | "period">, nowMs: number): EngineDeadline {
  const deadline = parseMs(row.deadline_utc);
  if (row.deadline_utc && deadline !== null && deadline > nowMs) return { kind: "deadline", iso: row.deadline_utc };
  const start = parseMs(row.period_start);
  if (start !== null && start <= nowMs) return { kind: "under_way" };
  if (row.deadline_utc && deadline !== null) return { kind: "deadline", iso: row.deadline_utc };
  return row.period ? { kind: "delivery" } : { kind: "none" };
}

/* ------------------------------------------------------------------ the screen's state */

export type ScreenState = "loading" | "empty" | "stale" | "error" | "ready";

/** How long the board says "reading" before it says the read is slow (and offers a retry). */
export const PRICES_SLOW_AFTER_MS = 8_000;

/**
 * Where the board's prices read stands, while the board holds no quote:
 *
 * - `reading`: a read is in flight (or the first workspace read has not answered) for less
 *   than `PRICES_SLOW_AFTER_MS`;
 * - `slow`: the same, for longer: the board says so and offers a retry, and still shows the
 *   answer when it comes;
 * - `failed`: no read is in flight and the last one failed: the board says so with a retry;
 * - `settled`: the board has quotes, or the reads answered with none (a cell then says
 *   "no source", which is now a fact rather than a guess).
 *
 * `pendingSinceMs` is when the read in flight was issued, else, while the first workspace read
 * has not answered, when the board started waiting; null when nothing is pending. Pure.
 */
export type PricesRead = "reading" | "slow" | "failed" | "settled";

export function pricesReadState(input: {
  hasQuotes: boolean;
  pendingSinceMs: number | null;
  failed: boolean;
  nowMs: number;
}): PricesRead {
  if (input.hasQuotes) return "settled";
  if (input.pendingSinceMs !== null) {
    return input.nowMs - input.pendingSinceMs >= PRICES_SLOW_AFTER_MS ? "slow" : "reading";
  }
  return input.failed ? "failed" : "settled";
}

/**
 * The screen's one state: an error when the prices and the list both failed, loading until the
 * first answers, empty when nothing can be valued yet (no price, no opportunity, no case), stale
 * when every price on the board is older than its cadence.
 */
export function screenState(input: {
  pricesLoading: boolean;
  listLoading: boolean;
  pricesFailed: boolean;
  listFailed: boolean;
  priced: number;
  stale: number;
  items: number;
}): ScreenState {
  if (input.pricesFailed && input.listFailed) return "error";
  if ((input.pricesLoading || input.listLoading) && input.priced === 0 && input.items === 0) return "loading";
  if (input.priced === 0 && input.items === 0) return "empty";
  if (input.priced > 0 && input.stale >= input.priced) return "stale";
  return "ready";
}

/* ------------------------------------------------------------------ the layout */

export type ScreenLayout = "ultra" | "wide" | "desk" | "tablet" | "phone";

/**
 * 2560 (a 27-inch monitor) and up: the 1920 screen plus a full-height column of what is due and
 * the deadlines, and an open drawer sits beside the screen instead of over it; 1920: five
 * columns; 1440: four (1366 still fits, untuned); 1024: the tablet's two; under 768: the phone's.
 */
export function screenLayout(width: number): ScreenLayout {
  if (width >= 2400) return "ultra";
  if (width >= 1800) return "wide";
  if (width >= 1200) return "desk";
  if (width >= 768) return "tablet";
  return "phone";
}

/**
 * The 1440 board needs about 1360 pixels: its prices, spreads and side column hold fixed widths
 * that leave the side column a sliver below that (1280 clipped the spreads' Net column and the
 * Due panel's title). Under it the desk layout stacks (prices, then spreads beside the side
 * column, then the list) and the page scrolls vertically instead of clipping sideways.
 */
export const DESK_STACK_BELOW = 1360;

export function screenStacks(width: number): boolean {
  return screenLayout(width) === "desk" && width < DESK_STACK_BELOW;
}

/**
 * Next chart height for a panel with `slack` spare pixels below the chart (negative when the
 * chart overflows), or null to keep the current height. `lastGrowSlack` is the slack measured
 * before the previous grow: if growing did not reduce it, the panel follows its content and a
 * further grow would loop forever, so the chart stays put.
 */
export function chartHeightStep(current: number, slack: number, lastGrowSlack: number | null, min = 140): number | null {
  const delta = slack - 2;
  if (Math.abs(delta) <= 4) return null;
  if (delta > 0 && lastGrowSlack !== null && slack >= lastGrowSlack - 2) return null;
  const next = Math.max(min, Math.floor(current + delta));
  return next === current ? null : next;
}

/**
 * A spread's inputs for one tenor: its two hubs' quotes in that tenor (day-ahead "DA", the
 * month-ahead "M1"). Either one delayed makes that tenor's figures stale, not the other's.
 */
export function spreadInputStale(
  pair: string,
  rows: readonly { pair: string; hub: string; reference: string }[],
  cells: Record<string, Record<string, { stale: boolean } | undefined>>,
  tenor: "da" | "ma" = "da",
): boolean {
  const row = rows.find((item) => item.pair === pair);
  if (!row) return false;
  const contract = tenor === "da" ? "DA" : "M1";
  return [row.hub, row.reference].some((hub) => Boolean(cells[contract]?.[hub]?.stale));
}

/** The list's "All" button: the count only once the read has completed (audit EN-07). */
export function oppListAllLabel(
  t: (key: string, options?: Record<string, unknown>) => string,
  total: number,
  pending: boolean,
): string {
  return pending ? t("opp.list.all_pending") : t("opp.list.all", { count: total });
}

/**
 * The chart panel's subtitle: what the chart shows now, named as the chart's own heading names it
 * (the panel's title is fixed, "Price history"; the series follows the last choice).
 */
export function chartSubtitle(
  selection: BoardSelection,
  contracts: readonly BoardContract[],
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  switch (selection.kind) {
    case "price":
      return t("board.detail.price_title", { hub: selection.hub, contract: contracts.find((item) => item.key === selection.contract)?.label ?? selection.contract });
    case "curve":
      return t("board.detail.curve_title", { hub: selection.hub });
    case "spread":
      return t("board.detail.spread_title", { pair: selection.pair.replace("–", " − "), tenor: t(`board.spread.${selection.tenor.toLowerCase()}`) });
    case "storage":
      return t("board.detail.storage_title", { name: selection.code === "EU" ? t("board.fund.eu_total") : selection.code });
    case "flow":
      return t("board.detail.flow_title", { name: selection.key.startsWith("lng-") ? t("board.fund.lng_country", { country: selection.key.slice(4) }) : t(`board.fund.flow.${selection.key}`) });
  }
}
