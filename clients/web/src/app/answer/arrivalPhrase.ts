/**
 * The arrival a trader types, read as a gas-day window: "next week", "this week", "the week
 * after next", "in two weeks", "in 10 days", "end of the month", "early/mid/late January",
 * "first half of Jan" / "H1 Jan", "Jan", "22 Dec", "22/12", "20-27 Dec", "20 to 27 December",
 * "w/c 21 Dec", "next Tuesday", and the Chinese forms, with hedges ("roughly", "about",
 * "around", "approx.", "circa", "~", "probably", "sometime") ignored.
 *
 * Calendar logic only, no finance: today is the desk's current GAS day (`gasDayLabelForUtc`,
 * the product's own CAM calendar, never the browser's local date) and weeks run Monday to
 * Sunday. A period becomes a window (first gas day and a length in days), never a single
 * guessed day; the server prices it (`arrival_window_days`) and caps its length, saying so.
 * Every pattern is bounded and the text is cut to `MAX_TEXT` characters with whitespace
 * collapsed first, so the work is linear in a bounded input; no date range is ever expanded
 * day by day.
 */

import { gasDayLabelForUtc } from "../tradingContext.ts";
import { normalizeTyped } from "./numbers.ts";

/** The most characters of a question the parser looks at. */
export const MAX_TEXT = 1000;

export interface ArrivalWindow {
  /** First gas day, `YYYY-MM-DD`. */
  first: string;
  /** Last gas day, `YYYY-MM-DD`. */
  last: string;
  days: number;
}

export interface ArrivalReading {
  /** The server's arrival code: `tomorrow`, `+N`, `--MM-DD`, `YYYY-MM-DD`... or the window's first gas day. */
  code: string;
  typed: string;
  window?: ArrivalWindow;
}

const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
export const MONTH_WORD = "(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)";
const ORDINAL = "(?:st|nd|rd|th)?";
const SEPARATOR = "(?:-|to|until|till|through|thru)";
const WEEKDAYS: Record<string, number> = { mon: 0, tue: 1, wed: 2, thu: 3, fri: 4, sat: 5, sun: 6 };
const NUMBER_WORDS: Record<string, number> = { a: 1, an: 1, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9, ten: 10, eleven: 11, twelve: 12 };

const HEDGES = /\b(?:roughly|about|around|approx(?:imately)?|circa|probably|sometime|some\s+time|maybe)\b|~/g;

const R_DAY_AFTER_TOMORROW = /\bday\s+after\s+tomorrow\b|后天/;
const R_TOMORROW = /\btomorrow\b|明天|明日/;
const R_TODAY = /\btoday\b|今天|今日/;
const R_IN_UNITS = /\bin\s+(a|an|\d{1,3}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s+(day|days|week|weeks)\b/;
const R_ZH_AFTER = /(\d{1,3})\s*(天|周|週)后/;
const R_PLUS = /^\+(\d{1,3})$/;
const R_ISO = /\b(\d{4})-(\d{2})-(\d{2})\b/;
const R_ZH_DATE = /(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]/;
const R_ZH_MONTH = /(\d{1,2})\s*月份?\s*(?:到港|到达|抵达|抵港|交付)/;
const R_WEEK = /\b(this|next)\s+week\b|\bweek\s+after\s+next\b|下下周|下周|本周|这周/;
const R_WEEK_COMMENCING = new RegExp(`\\b(?:w\\/c|wc|week\\s+commencing|week\\s+beginning|week\\s+of)\\s+(?:(\\d{1,2})${ORDINAL}\\s+${MONTH_WORD}|${MONTH_WORD}\\s+(\\d{1,2})${ORDINAL})\\b`);
const R_WEEKDAY = /\b(?:(next|this|on|by)\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tues?|wed|thu(?:rs?)?|fri)\b/;
const R_RANGE_DAYS_MONTH = new RegExp(`\\b(\\d{1,2})${ORDINAL}\\s+${MONTH_WORD}\\s*${SEPARATOR}\\s*(\\d{1,2})${ORDINAL}\\s+${MONTH_WORD}\\b(?:\\s+(\\d{4}))?`);
const R_RANGE_DAY_DAY_MONTH = new RegExp(`\\b(\\d{1,2})${ORDINAL}\\s*${SEPARATOR}\\s*(\\d{1,2})${ORDINAL}\\s+(?:of\\s+)?${MONTH_WORD}\\b(?:\\s+(\\d{4}))?`);
const R_RANGE_MONTH_DAY_DAY = new RegExp(`\\b${MONTH_WORD}\\s+(\\d{1,2})${ORDINAL}\\s*${SEPARATOR}\\s*(\\d{1,2})${ORDINAL}\\b(?:,?\\s+(\\d{4}))?`);
const R_DAY_MONTH = new RegExp(`\\b(\\d{1,2})${ORDINAL}\\s+(?:of\\s+)?${MONTH_WORD}\\b(?:\\s+(\\d{4}))?`);
const R_MONTH_DAY = new RegExp(`\\b${MONTH_WORD}\\s+(\\d{1,2})${ORDINAL}\\b(?:,?\\s+(\\d{4}))?`);
const R_SLASH = /(?<![\d/])(\d{1,2})\/(\d{1,2})(?![\d/])/;
const R_PART_OF_MONTH = new RegExp(`\\b(early|mid|late|end\\s+of|start\\s+of|beginning\\s+of|first\\s+half\\s+of|second\\s+half\\s+of|h[12]|first\\s+week\\s+of|last\\s+week\\s+of)(?:\\s+|-)?(?:the\\s+)?${MONTH_WORD}\\b(?:[\\s'-]?(\\d{2}|\\d{4}))?`);
const R_PART_OF_THIS_MONTH = /\b(early|mid|late|end|start|beginning|first\s+half|second\s+half)(?:\s+of)?\s+(?:the\s+|this\s+)?(next\s+)?month\b/;
const R_THIS_NEXT_MONTH = /\b(this|next)\s+month\b/;
const R_MONTH_AFTER_WORD = new RegExp(`\\b(?:arriv\\w*|eta|due|landing|lands?|in|during)\\s+(?:in\\s+)?${MONTH_WORD}\\b(?:[\\s'-]?(\\d{2}|\\d{4}))?`);
const R_BARE_MONTH = new RegExp(`^(?:in\\s+|during\\s+)?${MONTH_WORD}(?:[\\s'-]?(\\d{2}|\\d{4}))?$`);

function monthIndex(word: string): number {
  return MONTHS.indexOf(word.slice(0, 3));
}

function fullYear(text: string | undefined, fallback: number): number {
  if (!text) return fallback;
  return text.length === 2 ? Number(`20${text}`) : Number(text);
}

function iso(year: number, month: number, day: number): string {
  return new Date(Date.UTC(year, month, day)).toISOString().slice(0, 10);
}

/** A real calendar date (31 Feb is not one). */
function valid(year: number, month: number, day: number): boolean {
  const date = new Date(Date.UTC(year, month, day));
  return date.getUTCFullYear() === year && date.getUTCMonth() === month && date.getUTCDate() === day;
}

function addDays(day: string, offset: number): string {
  const [year, month, date] = day.split("-").map(Number);
  return iso(year, month - 1, date + offset);
}

function daysBetween(from: string, to: string): number {
  return Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000);
}

/** Monday is 0. */
function weekdayOf(day: string): number {
  return (new Date(`${day}T00:00:00Z`).getUTCDay() + 6) % 7;
}

function monthLength(year: number, month: number): number {
  return new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
}

/** A window from its first and last gas day, clamped to start no earlier than today; null when it is over. */
function windowOf(typed: string, first: string, last: string, today: string): ArrivalReading | null {
  const start = first < today ? today : first;
  if (last < start) return null;
  const days = daysBetween(start, last) + 1;
  return days > 1 ? { code: start, typed, window: { first: start, last, days } } : { code: start, typed };
}

/** The first year, from this one, in which `build` ends on or after today. */
function nextYear(today: string, build: (year: number) => [string, string] | null): [string, string] | null {
  const thisYear = Number(today.slice(0, 4));
  for (const year of [thisYear, thisYear + 1]) {
    const period = build(year);
    if (period && period[1] >= today) return period;
  }
  return null;
}

type Part = "all" | "early" | "mid" | "late" | "end" | "h1" | "h2" | "week1" | "weekLast";

function partOfMonth(year: number, month: number, part: Part): [string, string] {
  const length = monthLength(year, month);
  const at = (day: number) => iso(year, month, day);
  switch (part) {
    case "early": return [at(1), at(10)];
    case "mid": return [at(11), at(20)];
    case "late": return [at(21), at(length)];
    case "end": return [at(length - 6), at(length)];
    case "h1": return [at(1), at(15)];
    case "h2": return [at(16), at(length)];
    case "week1": return [at(1), at(7)];
    case "weekLast": return [at(length - 6), at(length)];
    default: return [at(1), at(length)];
  }
}

function partOf(word: string): Part {
  const key = word.replace(/\s+/g, " ").trim();
  if (key === "early" || key === "start of" || key === "beginning of") return "early";
  if (key === "mid") return "mid";
  if (key === "late") return "late";
  if (key === "end of" || key === "end") return "end";
  if (key === "first half of" || key === "h1" || key === "first half") return "h1";
  if (key === "second half of" || key === "h2" || key === "second half") return "h2";
  if (key === "first week of") return "week1";
  if (key === "last week of") return "weekLast";
  return "all";
}

/**
 * The arrival `raw` names, or null. `field` accepts a bare month ("Jan") and a bare "+3", as the
 * panel's arrival field does; inside a question a month needs an arrival word before it.
 * `now` is injectable for tests.
 */
export function readArrival(raw: string, now: Date = new Date(), field = false): ArrivalReading | null {
  const today = gasDayLabelForUtc(now);
  const text = normalizeTyped(raw.slice(0, MAX_TEXT)).toLowerCase().replace(HEDGES, " ").replace(/\s+/g, " ").trim();
  if (!text) return null;
  const single = (code: string, typed: string): ArrivalReading => ({ code, typed: typed.trim() });
  const span = (typed: string, first: string, last: string): ArrivalReading | null => windowOf(typed.trim(), first, last, today);
  const fromPeriod = (typed: string, period: [string, string] | null) => (period ? span(typed, period[0], period[1]) : null);
  let match: RegExpExecArray | null;

  if ((match = R_DAY_AFTER_TOMORROW.exec(text))) return single("+2", match[0]);
  if ((match = R_TOMORROW.exec(text))) return single("tomorrow", match[0]);
  if ((match = R_TODAY.exec(text))) return single("today", match[0]);
  if ((match = R_IN_UNITS.exec(text))) {
    const count = NUMBER_WORDS[match[1]] ?? Number(match[1]);
    return single(`+${match[2].startsWith("week") ? count * 7 : count}`, match[0]);
  }
  if ((match = R_ZH_AFTER.exec(text))) return single(`+${match[2] === "天" ? Number(match[1]) : Number(match[1]) * 7}`, match[0]);
  if (field && (match = R_PLUS.exec(text))) return single(`+${match[1]}`, match[0]);
  if ((match = R_ISO.exec(text))) return single(`${match[1]}-${match[2]}-${match[3]}`, match[0]);
  if ((match = R_ZH_DATE.exec(text)) && Number(match[1]) >= 1 && Number(match[1]) <= 12) {
    return single(`--${match[1].padStart(2, "0")}-${match[2].padStart(2, "0")}`, match[0]);
  }

  if ((match = R_WEEK.exec(text))) {
    const monday = addDays(today, 7 - weekdayOf(today));
    if (match[1] === "this" || match[0] === "本周" || match[0] === "这周") return span(match[0], today, addDays(today, 6 - weekdayOf(today)));
    if (match[0] === "week after next" || match[0] === "下下周") return span(match[0], addDays(monday, 7), addDays(monday, 13));
    return span(match[0], monday, addDays(monday, 6));
  }
  if ((match = R_WEEK_COMMENCING.exec(text))) {
    const day = Number(match[1] ?? match[4]);
    const month = monthIndex(match[2] ?? match[3]);
    const period = nextYear(today, (year) => (valid(year, month, day) ? [iso(year, month, day), addDays(iso(year, month, day), 6)] : null));
    return fromPeriod(match[0], period);
  }
  if ((match = R_WEEKDAY.exec(text))) {
    const target = WEEKDAYS[match[2].slice(0, 3)];
    const now0 = weekdayOf(today);
    let delta = (target - now0 + 7) % 7;
    if (match[1] === "next") delta = 7 - now0 + target;
    else if (match[1] !== "this" && delta === 0) delta = 7;
    return single(addDays(today, delta), match[0]);
  }

  if ((match = R_RANGE_DAYS_MONTH.exec(text))) {
    const [d1, m1, d2, m2] = [Number(match[1]), monthIndex(match[2]), Number(match[3]), monthIndex(match[4])];
    const explicit = match[5] ? Number(match[5]) : null;
    const build = (year: number): [string, string] | null => {
      const end = m2 < m1 ? year + 1 : year;
      return valid(year, m1, d1) && valid(end, m2, d2) ? [iso(year, m1, d1), iso(end, m2, d2)] : null;
    };
    return fromPeriod(match[0], explicit ? build(explicit) : nextYear(today, build));
  }
  const dayRange = R_RANGE_DAY_DAY_MONTH.exec(text);
  const monthRange = dayRange ? null : R_RANGE_MONTH_DAY_DAY.exec(text);
  if (dayRange || monthRange) {
    const hit = (dayRange ?? monthRange) as RegExpExecArray;
    const [d1, d2, month, yearText] = dayRange
      ? [Number(hit[1]), Number(hit[2]), monthIndex(hit[3]), hit[4]]
      : [Number(hit[2]), Number(hit[3]), monthIndex(hit[1]), hit[4]];
    const build = (year: number): [string, string] | null => (d1 <= d2 && valid(year, month, d1) && valid(year, month, d2) ? [iso(year, month, d1), iso(year, month, d2)] : null);
    return fromPeriod(hit[0], yearText ? build(Number(yearText)) : nextYear(today, build));
  }

  if ((match = R_PART_OF_MONTH.exec(text))) {
    const month = monthIndex(match[2]);
    const part = partOf(match[1]);
    const year = match[3] ? fullYear(match[3], Number(today.slice(0, 4))) : null;
    const period = year !== null ? partOfMonth(year, month, part) : nextYear(today, (candidate) => partOfMonth(candidate, month, part));
    return fromPeriod(match[0], period);
  }
  if ((match = R_PART_OF_THIS_MONTH.exec(text))) {
    const [year, month] = today.split("-").map(Number);
    const shifted = match[2] ? iso(year, month, 1) : today;
    const [y, m] = shifted.split("-").map(Number);
    return fromPeriod(match[0], partOfMonth(y, m - 1, partOf(match[1])));
  }
  if ((match = R_THIS_NEXT_MONTH.exec(text))) {
    const [year, month] = today.split("-").map(Number);
    const base = match[1] === "next" ? iso(year, month, 1) : today;
    const [y, m] = base.split("-").map(Number);
    return fromPeriod(match[0], partOfMonth(y, m - 1, "all"));
  }

  const dayMonth = R_DAY_MONTH.exec(text);
  const monthDay = R_MONTH_DAY.exec(text);
  const dated = (day: number, month: number, year: string | undefined, typed: string): ArrivalReading | null => {
    if (day < 1 || !valid(2024, month, day)) return null;
    const mm = String(month + 1).padStart(2, "0");
    const dd = String(day).padStart(2, "0");
    return single(year ? `${year}-${mm}-${dd}` : `--${mm}-${dd}`, typed);
  };
  if (dayMonth && (!monthDay || dayMonth.index <= monthDay.index)) {
    const read = dated(Number(dayMonth[1]), monthIndex(dayMonth[2]), dayMonth[3], dayMonth[0]);
    if (read) return read;
  } else if (monthDay) {
    const read = dated(Number(monthDay[2]), monthIndex(monthDay[1]), monthDay[3], monthDay[0]);
    if (read) return read;
  }
  if ((match = R_SLASH.exec(text))) {
    const [day, month] = [Number(match[1]), Number(match[2])];
    if (day >= 1 && month >= 1 && month <= 12 && valid(2024, month - 1, day)) {
      return single(`--${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`, match[0]);
    }
  }

  const found = (field ? R_BARE_MONTH.exec(text) : null) ?? R_MONTH_AFTER_WORD.exec(text);
  if (found) {
    const month = monthIndex(found[1]);
    const period = found[2]
      ? partOfMonth(fullYear(found[2], Number(today.slice(0, 4))), month, "all")
      : nextYear(today, (candidate) => partOfMonth(candidate, month, "all"));
    return fromPeriod(found[0], period);
  }
  if ((match = R_ZH_MONTH.exec(text)) && Number(match[1]) >= 1 && Number(match[1]) <= 12) {
    return fromPeriod(match[0], nextYear(today, (candidate) => partOfMonth(candidate, Number(match![1]) - 1, "all")));
  }
  return null;
}
