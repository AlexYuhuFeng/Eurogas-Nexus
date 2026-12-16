/**
 * Operations (key 2, web client design stage 2): one rolling timeline of every physical flow,
 * whatever its source (beach entry, terminal send-out, storage, the schedule, hub trades), for
 * today's gas day and the days after it. Pure: the screen passes the timeline read
 * (`GET /api/desk/operations/timeline`) and the clock, so a test pins everything.
 *
 * What it never does: add quantities across hubs or across gas days (each figure is one hub on
 * one gas day, in that hub's desk unit), invent a status the server did not record, overwrite the
 * agent's quantity, or send anything. The instruction sheet is prepared here from the recorded
 * lines; a person sends it to the scheduling agent and records it
 * (`POST /api/desk/gas-day/status/batch`).
 */
import type {
  GasDayQuantityDTO,
  OperationsCapacityDTO,
  OperationsCellDTO,
  OperationsHubDTO,
  OperationsHubDayDTO,
  OperationsRowDTO,
  OperationsStatusDTO,
  OperationsTimelineDTO,
} from "../../api/client.ts";
import { type CountdownWords, deskTimeZone, deskZoneLabel, EN_COUNTDOWN_WORDS, UK_TIME_ZONE } from "../../components/ui/countdownModel.ts";
import { deskDay, MARKET_TIME_ZONE } from "../time/timeFormat.ts";

export type OpsLayout = "ultra" | "wide" | "desk" | "tablet" | "phone";

/** Days shown at each width (spec, "At each width": 2560 eight, 1920 five, 1440 four). */
export const DAYS_SHOWN: Readonly<Record<OpsLayout, number>> = { ultra: 8, wide: 5, desk: 4, tablet: 3, phone: 3 };

/** The pager moves a week at a time (review T14). */
export const PAGE_DAYS = 7;

export type SourceFilter = "all" | "beach" | "cargoes" | "storage" | "trades";
export const SOURCE_FILTERS: readonly SourceFilter[] = ["all", "beach", "cargoes", "storage", "trades"];

const FILTER_GROUPS: Readonly<Record<Exclude<SourceFilter, "all">, OperationsRowDTO["group"]>> = {
  beach: "entry",
  cargoes: "send_out",
  storage: "storage",
  trades: "trades",
};

/** Whose gas a row carries: the desk's, or a cargo owner's sent out through a slot the desk
 *  runs as agent (an older server says nothing: the desk's). */
export function isOwnerRow(row: OperationsRowDTO): boolean {
  return row.whose === "owner";
}

/** The desk's rows for the filter: the owner's gas is never among them (it is shown apart). */
export function filterRows(rows: readonly OperationsRowDTO[], filter: SourceFilter): OperationsRowDTO[] {
  const desk = rows.filter((row) => !isOwnerRow(row));
  if (filter === "all") return desk;
  return desk.filter((row) => row.group === FILTER_GROUPS[filter]);
}

/** The owner's rows (agency send-out): shown apart, outside the desk balance and the sheet. */
export function ownerRows(rows: readonly OperationsRowDTO[], filter: SourceFilter): OperationsRowDTO[] {
  if (filter !== "all" && filter !== "cargoes") return [];
  return rows.filter(isOwnerRow);
}

/** The status as the desk says it: to instruct, instructed, confirmed by the agent, changed. */
export type StatusWord = "to_instruct" | "instructed" | "confirmed" | "changed" | "queried" | "done";

export function statusWord(status: string | null | undefined): StatusWord | null {
  switch (status) {
    case "to_send":
      return "to_instruct";
    case "sent":
      return "instructed";
    case "confirmed":
      return "confirmed";
    case "renominated":
      return "changed";
    case "mismatch_queried":
      return "queried";
    case "done":
      return "done";
    default:
      return null;
  }
}

/** Statuses after which the sheet line has gone to the agent. */
const SENT = new Set(["sent", "confirmed", "renominated", "done", "mismatch_queried"]);
const CONFIRMED = new Set(["confirmed", "done"]);

/** A cell's second line: its status on a tracked day, else how the quantity is known. */
export type CellWord = StatusWord | "contract" | "scheduled" | "cargo_plan" | "slot" | "booked" | "nominated" | "forecast" | "renominated" | "owner";

export function cellWord(cell: OperationsCellDTO, tracked: boolean): CellWord {
  const status = tracked ? statusWord(cell.status?.status) : null;
  if (status) return status;
  switch (cell.basis) {
    case "contract_quantity":
      return tracked ? "contract" : "forecast";
    case "renominated":
      return "renominated";
    case "scheduled":
      return "scheduled";
    case "cargo_plan":
      return "cargo_plan";
    case "slot":
      return "slot";
    case "booked":
    case "booked_today":
      return "booked";
    case "nominated":
      return "nominated";
    default:
      return "forecast";
  }
}

/** The tone a cell's word takes: action wanted, done, changed, neutral. */
export function wordTone(word: CellWord | null): "attn" | "ok" | "watch" | "neutral" {
  if (word === "to_instruct" || word === "queried") return "attn";
  if (word === "confirmed" || word === "done") return "ok";
  if (word === "changed" || word === "renominated") return "watch";
  return "neutral";
}

/* ------------------------------------------------------------------ one expected quantity */

export interface LineFigures {
  /** What the desk expects to flow (after outages and re-nominations), unsigned, hub unit. */
  expected: number;
  /** How the expected quantity is known (contract_quantity, renominated, cargo_plan...). */
  basis: string;
  /** What the agent nominated, where known (import or recorded), unsigned, hub unit. */
  nominated: number | null;
  /** What the desk recorded as instructed to the agent, where it did. */
  instructed: number | null;
  /** Agent less expected, hub unit (positive: the agent nominated more). */
  difference: number | null;
  pct: number | null;
  tolerancePct: number | null;
  overTolerance: boolean;
  /** Where an outage capped the line: the contract quantity, what the outage took and the asset,
   *  all unsigned in the hub unit, so the basis says what the number is (review round 3, R2:
   *  "contract quantity 81,891 less outage 60,833: expected 21,058"). */
  outage: { contract: number; cut: number; asset: string } | null;
  /** The whole line where this reader holds part of it (a delegation), unsigned. */
  whole: number | null;
}

function outageOf(cell: OperationsCellDTO, basis: string, expected: number): LineFigures["outage"] {
  if (basis !== "contract_quantity_less_outage" || !cell.contract_quantity) return null;
  const contract = Math.abs(cell.contract_quantity.value);
  const asset = cell.adjustments.find((item) => item.kind === "outage")?.asset ?? "";
  // What the outage took is the difference shown, so the three figures add up as written.
  const cut = cell.contract_quantity.unit === "th/d" ? Math.round(contract - expected) : Math.round((contract - expected) * 10) / 10;
  return { contract, cut, asset };
}

/**
 * The one expected quantity of a line on a day and what the agent did with it (review T1): the
 * cell, the sheet, the mismatch test and the record all read this. The server sends the expected
 * quantity with its basis on a tracked day; on a later day the cell's quantity is the expectation.
 */
export function lineFigures(cell: OperationsCellDTO): LineFigures {
  const status = cell.status;
  const expectedValue = status?.expected ? Math.abs(Number(status.expected.value)) : Math.abs(cell.quantity.value);
  const basis = (status?.expected as { basis?: string } | null | undefined)?.basis ?? cell.basis;
  const nominated = status?.nominated ? Math.abs(status.nominated.value) : null;
  const instructed = status?.instructed ? Math.abs(status.instructed.value) : null;
  const mismatch = status?.mismatch ?? null;
  return {
    expected: expectedValue,
    basis,
    nominated,
    instructed,
    difference: mismatch ? mismatch.quantity.value : nominated !== null ? nominated - expectedValue : null,
    pct: mismatch ? mismatch.pct : null,
    tolerancePct: mismatch ? mismatch.tolerance_pct : null,
    overTolerance: Boolean(mismatch?.over_tolerance),
    outage: outageOf(cell, basis, expectedValue),
    whole: status?.expected_whole ? Math.abs(status.expected_whole.value) : null,
  };
}

/** What to do about a mismatch: re-instruct the agent at the expected quantity, query the agent,
 *  or accept the agent's quantity as confirmed. None while the line is queried already. */
export type MismatchAction = "reinstruct" | "query" | "accept";

export function mismatchActions(cell: OperationsCellDTO): MismatchAction[] {
  const figures = lineFigures(cell);
  if (!figures.overTolerance) return [];
  const status = cell.status?.status;
  if (status === "mismatch_queried") return ["reinstruct", "accept"];
  return ["reinstruct", "query", "accept"];
}

/* ------------------------------------------------------------------ days, pager, balance */

/** The visible window of gas days: `start` is an index into the timeline's days. */
export function visibleDays(timeline: OperationsTimelineDTO | null | undefined, start: number, count: number): OperationsTimelineDTO["days"] {
  const days = timeline?.days ?? [];
  const from = Math.max(0, Math.min(start, Math.max(0, days.length - count)));
  return days.slice(from, from + count);
}

/** The next window start a week on (or back), within the days read. */
export function pageStart(timeline: OperationsTimelineDTO | null | undefined, start: number, count: number, direction: 1 | -1): number {
  const length = timeline?.days.length ?? 0;
  const last = Math.max(0, length - count);
  return Math.max(0, Math.min(last, start + direction * PAGE_DAYS));
}

/** Where the data ends: the last gas day read, and whether the window shows it. */
export function dataEnd(timeline: OperationsTimelineDTO | null | undefined, start: number, count: number): { lastDay: string | null; atEnd: boolean; atStart: boolean } {
  const days = timeline?.days ?? [];
  const shown = visibleDays(timeline, start, count);
  const lastDay = days.length ? days[days.length - 1].gas_day : null;
  return { lastDay, atEnd: !days.length || shown[shown.length - 1]?.gas_day === lastDay, atStart: !days.length || shown[0]?.gas_day === days[0].gas_day };
}

/** The glance (1024, 390): today's and tomorrow's balance, the two days still to buy or sell. */
export function glanceDays(timeline: OperationsTimelineDTO | null | undefined): OperationsTimelineDTO["days"] {
  return (timeline?.days ?? []).filter((day) => day.which === "today" || day.which === "tomorrow");
}

/**
 * The days a hub's balance is provisional on: a scheduled line (offtake, storage, an import)
 * runs on an earlier day and is missing on this one, so the schedule for the day is not in yet
 * and the net would read long or short for a reason that is not a position.
 */
export function provisionalDays(hub: OperationsHubDTO, days: readonly string[]): Set<string> {
  const out = new Set<string>();
  const scheduled = hub.rows.filter((row) => !isOwnerRow(row) && Object.values(row.days).some((cell) => cell.basis === "scheduled"));
  if (scheduled.length === 0) return out;
  for (const day of days) {
    if (scheduled.some((row) => !row.days[day] && Object.keys(row.days).some((other) => other < day))) out.add(day);
  }
  return out;
}

export type BalanceWord = "in_band" | "to_sell" | "to_buy" | "provisional";

export function balanceWord(day: OperationsHubDayDTO, provisional: boolean): BalanceWord {
  if (provisional) return "provisional";
  if (day.state === "long") return "to_sell";
  if (day.state === "short") return "to_buy";
  return "in_band";
}

/**
 * The balance of the rows the filter shows (review T13): the desk rows of the filter on the day,
 * netted in the hub's unit. The full balance is the server's; a filtered one is labelled so.
 */
export function filteredNet(hub: OperationsHubDTO, filter: SourceFilter, gasDay: string): GasDayQuantityDTO | null {
  const cells = filterRows(hub.rows, filter).map((row) => row.days[gasDay]).filter((cell): cell is OperationsCellDTO => Boolean(cell));
  if (!cells.length) return null;
  return sumQuantity(cells, hub.unit);
}

/** The balancing band in the hub's unit, from the server's own figure (no factor here). */
export function bandInUnit(day: OperationsHubDayDTO): number | null {
  const band = day.band;
  if (!band) return null;
  // The net is stated in both the hub unit and MWh: the band scales the same way.
  const net = day.net;
  if (net && net.mwh && net.value && Math.abs(net.mwh) > 1e-9) return (band.mwh * net.value) / net.mwh;
  if (day.in && day.in.mwh && Math.abs(day.in.mwh) > 1e-9) return (band.mwh * day.in.value) / day.in.mwh;
  if (day.out && day.out.mwh && Math.abs(day.out.mwh) > 1e-9) return (band.mwh * day.out.value) / day.out.mwh;
  return null;
}

/* ------------------------------------------------------------------ time in the hub's zone */

/** The zone a hub's times are written in: UK time at NBP, CET/CEST on the continent. */
export function hubZone(hub: string | null | undefined): string {
  return deskTimeZone(hub ?? "");
}

function zoneParts(ms: number, timeZone: string) {
  const parts = new Intl.DateTimeFormat("en-GB", { timeZone, year: "numeric", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", weekday: "short", hourCycle: "h23" }).formatToParts(new Date(ms));
  const get = (type: string) => parts.find((item) => item.type === type)?.value ?? "";
  return { year: get("year"), month: Number(get("month")), day: Number(get("day")), hour: get("hour"), minute: get("minute"), weekday: get("weekday") };
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "Thu 3 Dec 13:00 UK" / "Thu 3 Dec 14:00 CET": a fixed instant in the hub's zone (sheet text). */
export function hubTimeText(ms: number, hub: string, ukWord = EN_COUNTDOWN_WORDS.uk): string {
  if (!Number.isFinite(ms)) return "";
  const zone = hubZone(hub);
  const p = zoneParts(ms, zone);
  const label = zone === UK_TIME_ZONE ? ukWord : deskZoneLabel(new Date(ms), zone);
  return `${p.weekday} ${p.day} ${MONTHS[p.month - 1]} ${p.hour}:${p.minute} ${label}`;
}

/** The hub's zone as written on a gas day: "UK" at NBP, "CET" in winter and "CEST" in summer on
 *  the continent, by the gas day's own date (review round 3, R10: a re-nomination's time was
 *  labelled "CET" in July). Read at the gas day's noon UTC, inside the day in every hub zone. */
export function hubZoneOn(hub: string, gasDay: string, words: CountdownWords = EN_COUNTDOWN_WORDS): string {
  const zone = hubZone(hub);
  const instant = new Date(Date.parse(`${gasDay}T12:00:00Z`));
  if (Number.isNaN(instant.getTime())) return deskZoneLabel(new Date(), zone, words);
  return deskZoneLabel(instant, zone, words);
}

const ZH_WEEKDAYS = ["日", "一", "二", "三", "四", "五", "六"];

function zhLanguage(language: string | null | undefined): boolean {
  return String(language ?? "").toLowerCase().startsWith("zh");
}

/** A gas day in the app's language (review round 3, R12: English dates on the Chinese screen):
 *  "Thu 3 Dec" in English, "12月3日 周四" in Chinese. */
export function localDay(day: string, weekday = false, language?: string | null): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day);
  if (!match || !zhLanguage(language)) return deskDay(day, weekday);
  const dow = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]))).getUTCDay();
  return `${Number(match[2])}月${Number(match[3])}日${weekday ? ` 周${ZH_WEEKDAYS[dow]}` : ""}`;
}

/** A gas day with its year in the app's language: "Thu 3 Dec 2026", "2026年12月3日 周四". */
export function localDayWithYear(day: string, language?: string | null): string {
  if (!zhLanguage(language)) return gasDayWithYear(day);
  return `${day.slice(0, 4)}年${localDay(day, true, language)}`;
}

/** An instant in the hub's zone in the app's language: "Fri 4 Dec 02:00 UK", "12月4日 周五 02:00 英国时间". */
export function localHubTime(ms: number, hub: string, language?: string | null, words: CountdownWords = EN_COUNTDOWN_WORDS): string {
  if (!zhLanguage(language)) return hubTimeText(ms, hub, words.uk);
  if (!Number.isFinite(ms)) return "";
  const zone = hubZone(hub);
  const p = zoneParts(ms, zone);
  const dow = new Date(Date.UTC(Number(p.year), p.month - 1, p.day)).getUTCDay();
  const label = zone === UK_TIME_ZONE ? words.uk : deskZoneLabel(new Date(ms), zone, words);
  return `${p.month}月${p.day}日 周${ZH_WEEKDAYS[dow]} ${p.hour}:${p.minute} ${label}`;
}

/** "Fri 4 Dec 2026": a gas day with its year (the sheet goes to someone outside the desk). */
export function gasDayWithYear(day: string): string {
  return `${deskDay(day, true)} ${day.slice(0, 4)}`;
}

/** When the next gas day starts: 06:00 CET/CEST (05:00 or 04:00 UTC) on the day after `gasDay`. */
export function nextGasDayStartMs(gasDay: string): number {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(gasDay);
  if (!match) return NaN;
  const next = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]) + 1, 5);
  // 05:00 UTC is 06:00 CET in winter; in summer (CEST) the day starts at 04:00 UTC.
  return zoneParts(next, MARKET_TIME_ZONE).hour === "06" ? next : next - 3_600_000;
}

/* ------------------------------------------------------------------ deadlines */

export interface DeadlineLine {
  key: string;
  atMs: number;
  timeZone: string;
  passed: boolean;
  kind: "instruct" | "renominate" | "cutoff" | "mismatch";
  hub: string;
  gasDay: string;
  /** Lines still to instruct (instruct), lines open (renominate). */
  count: number;
  /** The lines it is about (for the screen to say which). */
  labels: string[];
}

/**
 * What must be done by when, from the recorded statuses and the hubs' cut-offs: per hub and
 * tracked gas day, the lines still to instruct by their nomination cut-off; the hub's next
 * nomination cut-off for the day ahead; the last renomination of today's gas day while lines are
 * open; a mismatch beyond tolerance. Coming first by time, then the passed ones as their own
 * group (the screen heads it), at most `limit` passed.
 */
export function deadlineLines(timeline: OperationsTimelineDTO | null | undefined, nowMs: number, limit = 12): DeadlineLine[] {
  if (!timeline) return [];
  const tracked = timeline.days.filter((day) => day.tracked).map((day) => day.gas_day);
  const out = new Map<string, DeadlineLine>();
  const add = (line: Omit<DeadlineLine, "passed">, label?: string) => {
    const known = out.get(line.key);
    if (known) {
      known.count += line.count;
      if (label && !known.labels.includes(label)) known.labels.push(label);
      return;
    }
    out.set(line.key, { ...line, labels: label ? [label] : [], passed: line.atMs <= nowMs });
  };
  for (const hub of timeline.hubs) {
    const timeZone = hubZone(hub.hub);
    for (const gasDay of tracked) {
      const day = hub.days.find((item) => item.gas_day === gasDay);
      for (const row of hub.rows) {
        if (isOwnerRow(row)) continue;
        const status = row.days[gasDay]?.status;
        if (!status) continue;
        const atMs = status.deadline ? Date.parse(status.deadline.at_utc) : NaN;
        if (status.status === "to_send" && Number.isFinite(atMs)) {
          add({ key: `instruct:${hub.hub}:${gasDay}:${atMs}`, atMs, timeZone, kind: "instruct", hub: hub.hub, gasDay, count: 1, labels: [] }, row.label);
        }
        if (status.mismatch?.over_tolerance && Number.isFinite(atMs)) {
          add({ key: `mismatch:${hub.hub}:${gasDay}:${row.key}`, atMs, timeZone, kind: "mismatch", hub: hub.hub, gasDay, count: 1, labels: [] }, row.label);
        }
      }
      if (!day) continue;
      // The hub's own cut-offs for the day: the nomination (day-ahead) and, on today's gas day,
      // the last renomination while anything is open.
      const nomination = day.cutoffs.find((cut) => cut.key === "nomination" || cut.key === "window");
      if (nomination && gasDay !== tracked[0]) {
        const atMs = Date.parse(nomination.at_utc);
        if (Number.isFinite(atMs)) add({ key: `cutoff:${hub.hub}:${gasDay}`, atMs, timeZone, kind: "cutoff", hub: hub.hub, gasDay, count: 0, labels: [] });
      }
      const renomination = day.cutoffs.find((cut) => cut.key === "last_renomination");
      const open = hub.rows.filter((row) => {
        const status = row.days[gasDay]?.status?.status;
        return !isOwnerRow(row) && (status === "sent" || status === "to_send");
      });
      if (renomination && gasDay === tracked[0] && open.length) {
        const atMs = Date.parse(renomination.at_utc);
        if (Number.isFinite(atMs)) add({ key: `renominate:${hub.hub}:${gasDay}`, atMs, timeZone, kind: "renominate", hub: hub.hub, gasDay, count: open.length, labels: open.map((row) => row.label) });
      }
    }
  }
  const lines = [...out.values()];
  const coming = lines.filter((line) => !line.passed).sort((a, b) => a.atMs - b.atMs || a.hub.localeCompare(b.hub));
  const passed = lines.filter((line) => line.passed).sort((a, b) => b.atMs - a.atMs).slice(0, limit);
  return [...coming, ...passed];
}

/* ------------------------------------------------------------------ the instruction sheet */

export interface SheetLine {
  hub: string;
  unit: string;
  ref: string;
  step: string;
  rowKey: string;
  label: string;
  group: OperationsRowDTO["group"];
  kind: string;
  direction: "in" | "out";
  point: string | null;
  book: string | null;
  /** The one expected quantity (unsigned, hub unit) and how it is known. */
  quantity: GasDayQuantityDTO;
  basis: string;
  /** Where an outage capped the line: the contract quantity and what the outage took. */
  outage: LineFigures["outage"];
  /** A send-out's cargo, where it has one: a cargo's plan and a slot's rate at one terminal are
   *  two lines and are named apart (review round 3, R14). */
  cargoId: string | null;
  /** What the agent nominated and what the desk instructed, where known (hub unit). */
  nominated: number | null;
  instructed: number | null;
  /** The recorded status (to_send, sent, confirmed, renominated...). */
  status: string;
  origin: string;
  by: string | null;
  atUtc: string | null;
  /** The line's cut-off (nomination before it is sent, else the last re-nomination). */
  deadlineUtc: string | null;
  mismatch: OperationsStatusDTO["mismatch"] | null;
  simulated: boolean;
}

export interface TradeNotice {
  hub: string;
  unit: string;
  rowKey: string;
  /** The counterparty (bilateral) or the venue (exchange), as the server names the row. */
  name: string;
  venue: string | null;
  direction: "in" | "out";
  /** Trades behind the line (a prompt row sums several). */
  trades: number;
  /** Unsigned, in the hub's unit. */
  quantity: GasDayQuantityDTO;
  simulated: boolean;
}

/** A row of the day that is not on the sheet, and why. */
export interface OffSheetLine {
  hub: string;
  label: string;
  reason: "owner" | "not_nominated";
  owner: string | null;
}

export interface InstructionSheet {
  gasDay: string;
  lines: SheetLine[];
  trades: TradeNotice[];
  offSheet: OffSheetLine[];
  stage: "prepared" | "sent" | "confirmed" | "empty";
  toInstruct: number;
  sent: number;
  confirmed: number;
  simulated: boolean;
  books: string[];
  /** Who recorded the newest status by hand, and when (a colleague's instruction). */
  lastManual: { by: string; atUtc: string; hub: string } | null;
}

function sumQuantity(cells: readonly OperationsCellDTO[], unit: string): GasDayQuantityDTO {
  const mwh = cells.reduce((total, cell) => total + cell.quantity.mwh, 0);
  const value = cells.reduce((total, cell) => total + cell.quantity.value, 0);
  return { value: unit === "th/d" ? Math.round(value) : Math.round(value * 10) / 10, unit: unit as GasDayQuantityDTO["unit"], mwh: Math.round(mwh * 10) / 10 };
}

function unsigned(quantity: GasDayQuantityDTO): GasDayQuantityDTO {
  return { ...quantity, value: Math.abs(quantity.value), mwh: Math.abs(quantity.mwh) };
}

/**
 * The gas day's instruction sheet: every desk line the scheduling agent nominates (a status is
 * recorded for it), each on its own (two references are two lines, never merged), and per hub
 * the trades the hub's notifications carry. The owner's gas and lines no agent nominates are
 * listed as not on the sheet, with why. The stage is the slowest line's.
 */
export function instructionSheet(timeline: OperationsTimelineDTO | null | undefined, gasDay: string): InstructionSheet {
  const lines: SheetLine[] = [];
  const trades: TradeNotice[] = [];
  const offSheet: OffSheetLine[] = [];
  const books = new Set<string>();
  for (const hub of timeline?.hubs ?? []) {
    for (const row of hub.rows) {
      const cell = row.days[gasDay];
      if (!cell) continue;
      if (isOwnerRow(row)) {
        offSheet.push({ hub: hub.hub, label: row.label, reason: "owner", owner: row.owner ?? null });
        continue;
      }
      if (row.group === "trades") {
        trades.push({
          hub: hub.hub,
          unit: hub.unit,
          rowKey: row.key,
          // The counterparty when there is one (round 3, R9), else the venue word.
          name: row.prompt_trade ? tradeRowParts(row).name ?? "" : row.label,
          venue: row.venue ?? null,
          direction: row.direction,
          trades: row.trades ?? (row.prompt_trade && /^\d+$/.test(row.label) ? Number(row.label) : 1),
          quantity: unsigned(cell.quantity),
          simulated: cell.simulated,
        });
        if (row.book) books.add(row.book);
        continue;
      }
      const status = cell.status;
      if (!status) {
        offSheet.push({ hub: hub.hub, label: row.label, reason: "not_nominated", owner: null });
        continue;
      }
      const figures = lineFigures(cell);
      if (row.book) books.add(row.book);
      lines.push({
        hub: hub.hub,
        unit: hub.unit,
        ref: cell.ref,
        step: status.step,
        rowKey: row.key,
        label: row.label,
        group: row.group,
        kind: row.kind,
        direction: row.direction,
        // A send-out's point is its terminal (never "no point recorded").
        point: row.point ?? (row.group === "send_out" ? row.label : null),
        book: row.book,
        cargoId: row.cargo_id ?? null,
        quantity: { ...unsigned(cell.quantity), value: figures.expected },
        basis: figures.basis,
        outage: figures.outage,
        nominated: figures.nominated,
        instructed: figures.instructed,
        status: status.status,
        origin: status.origin,
        by: status.by,
        atUtc: status.at_utc,
        deadlineUtc: status.deadline?.at_utc ?? null,
        mismatch: status.mismatch ?? null,
        simulated: cell.simulated,
      });
    }
  }
  const toInstruct = lines.filter((line) => !SENT.has(line.status)).length;
  const sent = lines.filter((line) => SENT.has(line.status)).length;
  const confirmed = lines.filter((line) => CONFIRMED.has(line.status)).length;
  const manual = lines
    .filter((line) => line.origin === "manual" && line.by && line.atUtc)
    .sort((a, b) => String(b.atUtc).localeCompare(String(a.atUtc)))[0];
  return {
    gasDay,
    lines,
    trades,
    offSheet,
    stage: lines.length === 0 ? "empty" : toInstruct > 0 ? "prepared" : confirmed === lines.length ? "confirmed" : "sent",
    toInstruct,
    sent,
    confirmed,
    simulated: lines.some((line) => line.simulated) || trades.some((trade) => trade.simulated),
    books: [...books].sort(),
    lastManual: manual ? { by: manual.by as string, atUtc: manual.atUtc as string, hub: manual.hub } : null,
  };
}

/** Whether a line is beyond the agent's tolerance: never part of a bulk record (review 2). */
export function inMismatch(line: SheetLine): boolean {
  return Boolean(line.mismatch?.over_tolerance);
}

/**
 * Which lines a bulk "Record as sent" or "Record confirmed" may write: never a line in mismatch
 * (it has its own action), never a confirmation of a line still to instruct, only lines not
 * already at the status.
 */
export function linesToRecord(sheet: InstructionSheet, target: "sent" | "confirmed"): SheetLine[] {
  if (target === "sent") return sheet.lines.filter((line) => !SENT.has(line.status) && !inMismatch(line));
  return sheet.lines.filter((line) => SENT.has(line.status) && !CONFIRMED.has(line.status) && !inMismatch(line) && line.status !== "mismatch_queried");
}

export type ReviewBlock = "mismatch" | "to_instruct" | "already" | null;

export interface ReviewLine {
  line: SheetLine;
  /** Why the line may not be recorded at the target (null: it may). */
  blocked: ReviewBlock;
  /** Ticked when the review opens: lines not yet at the status, not in mismatch and, for
   *  "sent", whose cut-off has not passed (review round 3, R14: a line past its cut-off is
   *  recorded only when the person ticks it). */
  checked: boolean;
  /** The quantity recorded (hub unit): the sheet's expected for "sent", the instructed for
   *  "confirmed" (editable there; the agent's own figure stays its own). */
  quantity: number;
  cutoffPassed: boolean;
}

/** The review step before a record (review T3): every line, ticked or not, and why not. */
export function reviewLines(sheet: InstructionSheet, target: "sent" | "confirmed", nowMs: number): ReviewLine[] {
  const eligible = new Set(linesToRecord(sheet, target));
  return sheet.lines.map((line) => {
    const already = target === "sent" ? SENT.has(line.status) : CONFIRMED.has(line.status);
    const blocked: ReviewBlock = inMismatch(line) ? "mismatch" : target === "confirmed" && !SENT.has(line.status) ? "to_instruct" : already ? "already" : null;
    const deadline = line.deadlineUtc ? Date.parse(line.deadlineUtc) : NaN;
    const cutoffPassed = Number.isFinite(deadline) && deadline <= nowMs;
    return {
      line,
      blocked,
      checked: eligible.has(line) && !(target === "sent" && cutoffPassed),
      quantity: target === "confirmed" ? line.instructed ?? line.quantity.value : line.quantity.value,
      cutoffPassed,
    };
  });
}

/** The step a status is recorded on: a line once changed stays a renomination. */
export function recordStep(line: SheetLine): string {
  return line.step === "lng_send_out" ? "lng_send_out" : line.step === "renomination" ? "renomination" : "nomination";
}

/** A quantity in the hub's unit back to MWh, by the line's own ratio (no factor here). */
export function toMwh(line: SheetLine, value: number): number | null {
  const { value: shown, mwh } = line.quantity;
  if (!value) return 0;
  // A zero line gives no ratio: the server keeps the line's recorded quantity (null).
  if (!shown || !mwh) return null;
  return Math.round(((value * mwh) / shown) * 1000) / 1000;
}

export interface BatchItem {
  gas_day: string;
  line_ref: string;
  step: string;
  status: string;
  quantity_mwh: number | null;
  note: string | null;
}

/** The batch a reviewed record writes: one item per ticked line, each with its quantity and basis. */
export function batchItems(sheet: InstructionSheet, target: "sent" | "confirmed", review: readonly ReviewLine[]): BatchItem[] {
  return review
    .filter((item) => item.checked && item.blocked === null)
    .map((item) => ({
      gas_day: sheet.gasDay,
      line_ref: item.line.ref,
      step: recordStep(item.line),
      status: target,
      quantity_mwh: toMwh(item.line, item.quantity),
      note: target === "sent" ? `sheet quantity (${item.line.basis})` : `confirmed at ${item.quantity} ${item.line.unit}`,
    }));
}

export interface BatchLineOutcome {
  ref: string;
  label: string;
  hub: string;
  outcome: "recorded" | "unchanged" | "refused" | "not_answered";
  message: string | null;
  /** The status before this record, to revert to. */
  before: string;
  step: string;
}

/** Per line, what the batch did (all-or-reported): a line the answer leaves out is not recorded. */
export function batchOutcome(
  sheet: InstructionSheet,
  items: readonly BatchItem[],
  answer: { lines?: { line_ref: string | null; step: string | null; outcome: string; message?: string | null }[] } | null,
): BatchLineOutcome[] {
  return items.map((item) => {
    const line = sheet.lines.find((candidate) => candidate.ref === item.line_ref);
    const found = answer?.lines?.find((candidate) => candidate.line_ref === item.line_ref && candidate.step === item.step);
    const outcome = (found?.outcome === "recorded" || found?.outcome === "unchanged" || found?.outcome === "refused" ? found.outcome : "not_answered") as BatchLineOutcome["outcome"];
    return { ref: item.line_ref, label: line?.label ?? item.line_ref, hub: line?.hub ?? "", outcome, message: found?.message ?? null, before: line?.status ?? "to_send", step: item.step };
  });
}

/* ------------------------------------------------------------------ the sheet as text */

export interface SheetWords {
  title: string;
  simulatedFirst: string;
  product: string;
  shipper: (books: string) => string;
  gasDay: (day: string) => string;
  /** A gas day with its year and an instant in a hub's zone, in the reader's language (round 3,
   *  R12); English ("Fri 4 Dec 2026", "Fri 4 Dec 02:00 UK") when not given. */
  dayText?: (day: string) => string;
  timeText?: (ms: number, hub: string) => string;
  zones: (zones: string) => string;
  prepared: (at: string, by: string) => string;
  columns: {
    gasDay: string;
    hub: string;
    point: string;
    flow: string;
    direction: string;
    quantity: string;
    unit: string;
    deadline: string;
    basis: string;
    simulated: string;
    status: string;
  };
  noPoint: string;
  /** "into the hub" / "out of the hub", storage "withdraw (into the hub)" / "inject (...)". */
  direction: (line: { group: string; direction: "in" | "out" }) => string;
  /** The flow's name on the sheet; the line's own label when not given. */
  lineLabel?: (line: SheetLine) => string;
  /** The basis in words; with the line where it has figures of its own (an outage's cut). */
  basisWord: (basis: string, line?: SheetLine) => string;
  statusWord: (status: string) => string;
  simulatedMark: string;
  total: (hub: string) => string;
  tradeLabel: (trade: TradeNotice) => string;
  tradeBasis: string;
  offSheetHead: string;
  offSheet: (line: OffSheetLine) => string;
}

export interface SheetMeta {
  preparedMs: number;
  preparedBy: string;
  /** The shipper as the settings name it (the book or desk), else the sheet's books. */
  shipper: string | null;
  withStatus: boolean;
}

function pointText(hub: string, point: string | null, none: string): string {
  if (!point) return none;
  return point.trim().toUpperCase() === hub.trim().toUpperCase() ? hub : point;
}

/**
 * The sheet as tab-separated text (Copy for Excel, Download, the e-mail): a simulated sheet says
 * so in its first line; a header (product, shipper, gas day with its year, the hubs' zones, who
 * prepared it and when); then per hub its lines, its trade notifications and its total (totals per
 * hub only, never across hubs); then what is not on the sheet and why. The status column is
 * there only when chosen.
 */
export function sheetTable(sheet: InstructionSheet, words: SheetWords, meta: SheetMeta): string {
  const rows: string[][] = [];
  const dayText = words.dayText ?? gasDayWithYear;
  const timeText = words.timeText ?? ((ms: number, hub: string) => hubTimeText(ms, hub));
  if (sheet.simulated) rows.push([words.simulatedFirst]);
  rows.push([words.title]);
  rows.push([words.product]);
  rows.push([words.shipper(meta.shipper ?? (sheet.books.join(", ") || "–"))]);
  rows.push([words.gasDay(dayText(sheet.gasDay))]);
  const hubs = [...new Set([...sheet.lines.map((line) => line.hub), ...sheet.trades.map((trade) => trade.hub)])];
  rows.push([words.zones(hubs.map((hub) => `${hub} ${timeText(meta.preparedMs, hub).split(" ").pop()}`).join(", "))]);
  const preparedZone = hubs[0] ?? "TTF";
  rows.push([words.prepared(timeText(meta.preparedMs, preparedZone), meta.preparedBy)]);
  rows.push([]);
  const c = words.columns;
  const header = [c.gasDay, c.hub, c.point, c.flow, c.direction, c.quantity, c.unit, c.deadline, c.basis, c.simulated];
  if (meta.withStatus) header.push(c.status);
  rows.push(header);
  for (const hub of hubs) {
    const hubLines = sheet.lines.filter((line) => line.hub === hub);
    const hubTrades = sheet.trades.filter((trade) => trade.hub === hub);
    const unit = hubLines[0]?.unit ?? hubTrades[0]?.unit ?? "";
    let net = 0;
    for (const line of hubLines) {
      net += (line.direction === "in" ? 1 : -1) * line.quantity.value;
      const row = [
        dayText(sheet.gasDay),
        hub,
        pointText(hub, line.point, words.noPoint),
        words.lineLabel ? words.lineLabel(line) : line.label,
        words.direction(line),
        quantityText(line.quantity.value, line.unit, false),
        line.unit,
        line.deadlineUtc ? timeText(Date.parse(line.deadlineUtc), hub) : "",
        words.basisWord(line.basis, line),
        line.simulated ? words.simulatedMark : "",
      ];
      if (meta.withStatus) row.push(words.statusWord(line.status));
      rows.push(row);
    }
    for (const trade of hubTrades) {
      net += (trade.direction === "in" ? 1 : -1) * trade.quantity.value;
      const row = [
        dayText(sheet.gasDay),
        hub,
        hub,
        words.tradeLabel(trade),
        words.direction({ group: "trades", direction: trade.direction }),
        quantityText(trade.quantity.value, trade.unit, false),
        trade.unit,
        "",
        words.tradeBasis,
        trade.simulated ? words.simulatedMark : "",
      ];
      if (meta.withStatus) row.push("");
      rows.push(row);
    }
    // The hub's total: signed into the hub (+) and out (−), in its own unit only.
    rows.push([dayText(sheet.gasDay), hub, "", words.total(hub), "", quantityText(net, unit), unit, "", "", hubLines.some((line) => line.simulated) || hubTrades.some((trade) => trade.simulated) ? words.simulatedMark : ""]);
  }
  if (sheet.offSheet.length) {
    rows.push([]);
    rows.push([words.offSheetHead]);
    for (const line of sheet.offSheet) rows.push([line.hub, words.offSheet(line)]);
  }
  return rows.map((row) => row.map((cell) => cell.replace(/[\t\r\n]+/g, " ")).join("\t")).join("\n");
}

/** The tracked day a sheet opens on: the first whose sheet still has a line to instruct, else tomorrow. */
export function defaultSheetDay(timeline: OperationsTimelineDTO | null | undefined): string | null {
  const tracked = (timeline?.days ?? []).filter((day) => day.tracked).map((day) => day.gas_day);
  const open = tracked.find((day) => instructionSheet(timeline, day).toInstruct > 0);
  return open ?? tracked[1] ?? tracked[0] ?? null;
}

/* ------------------------------------------------------------------ capacity (server-paired) */

export interface RowCapacity {
  booking: OperationsCapacityDTO;
  needed: GasDayQuantityDTO;
  held: GasDayQuantityDTO | null;
  short: GasDayQuantityDTO | null;
}

/** The capacity the server paired with a row on a day (by facility, hub and book), else null. */
export function rowCapacity(hub: OperationsHubDTO, rowKey: string, gasDay: string): RowCapacity | null {
  for (const booking of hub.capacity ?? []) {
    if (!(booking.rows ?? []).includes(rowKey)) continue;
    const day = booking.per_day?.[gasDay];
    if (!day) continue;
    return { booking, needed: day.needed, held: day.held, short: day.short };
  }
  return null;
}

export interface CapacityLine {
  booking: OperationsCapacityDTO;
  hub: string;
  unit: string;
  /** The rows the booking carries, by label. */
  rows: string[];
  needed: GasDayQuantityDTO | null;
  held: GasDayQuantityDTO | null;
  short: GasDayQuantityDTO | null;
  paired: boolean;
}

/** The capacity panel: each paired booking in force on the day, then the unpaired ones. */
export function capacityLines(timeline: OperationsTimelineDTO | null | undefined, gasDay: string): CapacityLine[] {
  const out: CapacityLine[] = [];
  for (const hub of timeline?.hubs ?? []) {
    for (const booking of hub.capacity ?? []) {
      const day = booking.per_day?.[gasDay];
      if (!day) continue;
      const labels = (booking.rows ?? []).map((key) => hub.rows.find((row) => row.key === key)?.label).filter((label): label is string => Boolean(label));
      out.push({ booking, hub: hub.hub, unit: hub.unit, rows: [...new Set(labels)], needed: day.needed, held: day.held, short: day.short, paired: true });
    }
  }
  out.sort((a, b) => (b.short?.value ?? -Infinity) - (a.short?.value ?? -Infinity));
  for (const booking of timeline?.unpaired_capacity ?? []) {
    if (!booking.days.includes(gasDay)) continue;
    out.push({ booking, hub: "", unit: booking.held.unit, rows: [], needed: null, held: null, short: null, paired: false });
  }
  return out;
}

/** The entry points and capacity facilities the timeline names, for the palette (review T5). */
export { operationsEntryPoints } from "./operationsEntryPoints.ts";

/* ------------------------------------------------------------------ trades */

/** How a trade row is named: by its direction, the counterparty or venue, and its count. */
export function tradeRowParts(row: OperationsRowDTO): { side: "bought" | "sold"; name: string | null; count: number; counterparties: number } {
  const count = row.trades ?? (row.prompt_trade && /^\d+$/.test(row.label) ? Number(row.label) : 1);
  const names = row.counterparties ?? [];
  // One counterparty (or venue) names the row; several are counted (review round 3, R9: "Bought
  // · 1 trade" said nothing of whom with).
  const name = row.prompt_trade ? (names.length === 1 ? names[0] : null) : row.label || row.venue || null;
  return { side: row.direction === "in" ? "bought" : "sold", name, count, counterparties: names.length };
}

/** "TTF · TTF" is printed once (review 24). */
export function hubAndPoint(hub: string, point: string | null | undefined): string {
  if (!point) return hub;
  return point.trim().toUpperCase() === hub.trim().toUpperCase() ? hub : `${hub} · ${point}`;
}

/* ------------------------------------------------------------------ cargo send-out */

/** The cargoes sending out on any shown day, with their days (the drawer's delivery by day). */
export function cargoesInSendOut(timeline: OperationsTimelineDTO | null | undefined): { cargoId: string; hub: string; label: string; days: { gasDay: string; quantity: GasDayQuantityDTO }[] }[] {
  const out = [];
  for (const hub of timeline?.hubs ?? []) {
    for (const row of hub.rows) {
      if (!row.cargo_id) continue;
      out.push({
        cargoId: row.cargo_id,
        hub: hub.hub,
        label: row.label,
        days: Object.values(row.days)
          .sort((a, b) => a.gas_day.localeCompare(b.gas_day))
          .map((cell) => ({ gasDay: cell.gas_day, quantity: cell.quantity })),
      });
    }
  }
  return out;
}

/* ------------------------------------------------------------------ the screen's state */

export type OpsState = "loading" | "error" | "empty" | "stale" | "ready";

/**
 * Pending says reading, a failure says what failed, empty only after a successful empty read;
 * a failed refresh with an answer on screen is stale (the answer stays readable, its age said).
 */
export function opsState(read: { data: OperationsTimelineDTO | undefined; loading: boolean; error: unknown }): OpsState {
  if (read.data) {
    if (read.error) return "stale";
    return read.data.populated ? "ready" : "empty";
  }
  if (read.error) return "error";
  return "loading";
}

/** Whether the role may record a status (the server's permission answer, never a persona). */
export function canRecordStatus(permissions: readonly string[] | null | undefined): boolean {
  return Array.isArray(permissions) && permissions.includes("gas_day.record");
}

/* ------------------------------------------------------------------ figures */

const GROUPED = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 0 });
const GROUPED_ONE = new Intl.NumberFormat("en-GB", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

/**
 * A quantity as the desk writes it: th/d whole therms; MWh/d whole above 100, else one decimal.
 * Signed (+ into the hub, − out) with the true minus sign; zero reads "0".
 */
export function quantityText(value: number | null | undefined, unit: string, signed = true): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  const whole = unit === "th/d" || Math.abs(value) >= 100;
  const rounded = whole ? Math.round(value) : Math.round(value * 10) / 10;
  if (rounded === 0) return "0";
  const body = (whole ? GROUPED : GROUPED_ONE).format(Math.abs(rounded));
  if (!signed) return rounded < 0 ? `−${body}` : body;
  return `${rounded < 0 ? "−" : "+"}${body}`;
}

/** A money figure in its currency, whole units: "EUR 3,360". */
export function moneyText(value: number | null | undefined, currency: string): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  return `${currency} ${GROUPED.format(Math.round(value))}`;
}
