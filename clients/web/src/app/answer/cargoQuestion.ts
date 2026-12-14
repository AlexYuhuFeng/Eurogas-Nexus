/**
 * The answer bar's cargo question: "if I have a DES cargo 140,000 m3 arriving tomorrow at NWE,
 * how should I price it?" read into the structured request `POST /api/lng/cargo-hypothetical`
 * takes. Deterministic and local: no model. Parsing only lifts the words the question holds
 * (the term, the size as typed with its multiplier word, the arrival word or date, a region,
 * hub or terminal, an offered price); it computes nothing. "140k" travels as 140 and
 * "thousand", "tomorrow" as `tomorrow`, "14 Dec" as `--12-14`: the server resolves each and
 * every figure comes from it. What the question does not say is left empty for the server's
 * stated assumptions, and the minimum (term, size, arrival) is asked for when missing.
 */

import { normalizeTyped } from "./numbers.ts";

export type CargoUnit = "m3" | "sm3" | "MWh" | "GWh" | "TWh" | "MMBtu" | "TBtu" | "therm";
export type CargoMultiplier = "" | "thousand" | "million" | "ten_thousand";

export interface CargoPrice {
  mode: "fixed" | "index";
  value?: number;
  currency?: "EUR" | "GBP" | "USD";
  unit?: "per_mwh" | "per_mmbtu" | "p_th";
  benchmark?: string;
  /** `YYYY-MM`, or `--MM` for the month's next occurrence (the server resolves it). */
  benchmark_month?: string;
  premium?: number;
  slope?: number;
  /** A slope typed as a percentage ("115% HH"); the server divides. */
  slope_percent?: number;
}

export interface CargoVolume {
  value: number;
  multiplier: CargoMultiplier;
  unit: CargoUnit;
  /** As typed: "140,000 m3", "140k cbm", "14万方". */
  typed: string;
}

export interface CargoQuestion {
  term: "DES" | "FOB" | null;
  volume: CargoVolume | null;
  /** The server's arrival code (today, tomorrow, +N, YYYY-MM-DD, --MM-DD, YYYY-MM, --MM). */
  arrival: { code: string; typed: string } | null;
  region: string | null;
  hub: string | null;
  terminals: string[];
  price: CargoPrice | null;
  priceTyped: string | null;
  slotHeld: boolean | null;
}

export type CargoField = "term" | "volume" | "arrival";

const MONTHS: Record<string, string> = {
  jan: "01", feb: "02", mar: "03", apr: "04", may: "05", jun: "06",
  jul: "07", aug: "08", sep: "09", oct: "10", nov: "11", dec: "12",
};
const MONTH_WORD = "(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)";
const ZH_MONTH: Record<string, string> = {
  "1": "01", "01": "01", "2": "02", "02": "02", "3": "03", "03": "03", "4": "04", "04": "04",
  "5": "05", "05": "05", "6": "06", "06": "06", "7": "07", "07": "07", "8": "08", "08": "08",
  "9": "09", "09": "09", "10": "10", "11": "11", "12": "12",
};
const HUB_CODES = ["TTF", "NBP", "THE", "PEG", "ZTP", "ETF"];
const PRICE_HUBS = "TTF|NBP|THE|PEG|ZTP|JKM";

const CARGO_WORD = /\bcargo(?:es)?\b|\bDES\b|\bFOB\b|船货|货船|到岸|离岸|\bLNG\b/i;
const HYPOTHETICAL = /\b(?:if|suppose|supposing|say|assume|assuming|imagine|what\s+if|hypothetical(?:ly)?)\b|如果|假设|假如|若是|要是/i;
const PRICING = /\b(?:price|pricing|priced|worth|break[\s-]?even|netback|value|bid|offer)\b|定价|保本|盈亏平衡|净回值|值多少|怎么卖|估值/i;

function pad2(text: string): string {
  return text.length === 1 ? `0${text}` : text;
}

function century(text: string): string {
  return text.length === 2 ? `20${text}` : text;
}

function monthOf(word: string): string | null {
  return MONTHS[word.slice(0, 3).toLowerCase()] ?? null;
}

/** A typed number under the bar's number policy ("140,000", "3.4"), as a number. */
function numberOf(text: string): number | null {
  if (!/^(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$/.test(text)) return null;
  const value = Number(text.replace(/,/g, ""));
  return Number.isFinite(value) ? value : null;
}

const UNIT_WORDS: [RegExp, CargoUnit][] = [
  [/^(?:m3|m³|cbm|cubic\s+met(?:re|er)s?|立方米|方)$/i, "m3"],
  [/^(?:sm3|scm|nm3)$/i, "sm3"],
  [/^mwh$/i, "MWh"],
  [/^gwh$/i, "GWh"],
  [/^twh$/i, "TWh"],
  [/^mmbtu$/i, "MMBtu"],
  [/^tbtu$/i, "TBtu"],
  [/^(?:therms?|thm)$/i, "therm"],
];
const MULTIPLIER_WORDS: Record<string, CargoMultiplier> = {
  k: "thousand", thousand: "thousand", 千: "thousand", mn: "million", million: "million", 万: "ten_thousand",
};
const VOLUME = /(?<![\d,.])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(k|thousand|mn|million|千|万)?\s*(m3|m³|cbm|cubic\s+met(?:re|er)s?|sm3|scm|nm3|mwh|gwh|twh|mmbtu|tbtu|therms?|thm|立方米|方)(?![a-z0-9])/i;

/** A cargo size as typed ("140k m3", "140,000 cbm", "3.4 TBtu", "14万方"), or null. */
export function parseVolume(raw: string): CargoVolume | null {
  const match = VOLUME.exec(normalizeTyped(raw));
  if (!match) return null;
  const value = numberOf(match[1]);
  const unit = UNIT_WORDS.find(([pattern]) => pattern.test(match[3].trim()))?.[1];
  if (value === null || !unit || value <= 0) return null;
  return { value, multiplier: MULTIPLIER_WORDS[(match[2] ?? "").toLowerCase()] ?? "", unit, typed: match[0].trim() };
}

/** An arrival word or date ("tomorrow", "14 Dec", "+3", "2026-12-20", "in January", "明天"), or null. */
export function parseArrival(raw: string): { code: string; typed: string } | null {
  const text = normalizeTyped(raw);
  const lower = text.toLowerCase();
  const found = (code: string, typed: string) => ({ code, typed: typed.trim() });
  let match: RegExpExecArray | null;
  if ((match = /\b(day\s+after\s+tomorrow)\b|后天/.exec(lower))) return found("+2", match[0]);
  if ((match = /\btomorrow\b|明天|明日/.exec(lower))) return found("tomorrow", match[0]);
  if ((match = /\btoday\b|今天|今日/.exec(lower))) return found("today", match[0]);
  if ((match = /\bin\s+(\d{1,3})\s+days?\b|(\d{1,3})\s*天后/.exec(lower))) return found(`+${match[1] ?? match[2]}`, match[0]);
  if ((match = /^\+(\d{1,3})$/.exec(lower.trim()))) return found(`+${match[1]}`, match[0]);
  if ((match = /\b(\d{4})-(\d{2})-(\d{2})\b/.exec(lower))) return found(`${match[1]}-${match[2]}-${match[3]}`, match[0]);
  if ((match = /(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]/.exec(lower)) && ZH_MONTH[match[1]]) {
    return found(`--${ZH_MONTH[match[1]]}-${pad2(match[2])}`, match[0]);
  }
  const dayMonth = new RegExp(`\\b(\\d{1,2})(?:st|nd|rd|th)?\\s+${MONTH_WORD}\\b(?:\\s+(\\d{4}))?`, "i").exec(lower);
  const monthDay = new RegExp(`\\b${MONTH_WORD}\\s+(\\d{1,2})(?:st|nd|rd|th)?\\b(?:,?\\s+(\\d{4}))?`, "i").exec(lower);
  if (dayMonth && monthOf(dayMonth[2])) {
    const month = monthOf(dayMonth[2]) as string;
    return found(dayMonth[3] ? `${dayMonth[3]}-${month}-${pad2(dayMonth[1])}` : `--${month}-${pad2(dayMonth[1])}`, dayMonth[0]);
  }
  if (monthDay && monthOf(monthDay[1]) && Number(monthDay[2]) <= 31) {
    const month = monthOf(monthDay[1]) as string;
    return found(monthDay[3] ? `${monthDay[3]}-${month}-${pad2(monthDay[2])}` : `--${month}-${pad2(monthDay[2])}`, monthDay[0]);
  }
  // A month only after an arrival word or "in": "arriving January", "in Feb-27", "1月到港".
  const month = new RegExp(`\\b(?:arriv\\w*|eta|due|landing|in)\\s+(?:in\\s+)?${MONTH_WORD}\\b(?:[\\s'-]?(\\d{2}|\\d{4}))?`, "i").exec(lower);
  if (month && monthOf(month[1])) {
    const code = monthOf(month[1]) as string;
    return found(month[2] ? `${century(month[2])}-${code}` : `--${code}`, month[0]);
  }
  if ((match = /(\d{1,2})\s*月份?\s*(?:到港|到达|抵达|抵港|交付)/.exec(lower)) && ZH_MONTH[match[1]]) {
    return found(`--${ZH_MONTH[match[1]]}`, match[0]);
  }
  return null;
}

const PRICE_CUE = "(?:at|@|priced\\s+at|offered\\s+at|for|按|价格为|报价)";

/** An offered price and the text it took ("at TTF Jan minus 0.1", "at 30 EUR/MWh"), or null. */
export function parsePrice(raw: string): { price: CargoPrice; typed: string } | null {
  const text = normalizeTyped(raw);
  // A hub index: the hub with a month or a premium (a hub alone is where the cargo goes).
  const index = new RegExp(
    `${PRICE_CUE}\\s*\\b(${PRICE_HUBS})\\b\\s*(?:${MONTH_WORD}(?:[\\s'-]?(\\d{2}|\\d{4}))?|(\\d{1,2})月)?\\s*(?:(minus|less|plus|\\+|-|减|加)\\s*(\\d+(?:\\.\\d+)?))?`,
    "i",
  ).exec(text);
  if (index && (index[2] || index[4] || index[5])) {
    const price: CargoPrice = { mode: "index", benchmark: index[1].toUpperCase() };
    const month = index[2] ? monthOf(index[2]) : index[4] ? ZH_MONTH[index[4]] ?? null : null;
    if (month) price.benchmark_month = index[3] ? `${century(index[3])}-${month}` : `--${month}`;
    if (index[5] && index[6]) {
      const negative = /^(?:minus|less|-|减)$/i.test(index[5]);
      price.premium = Number(negative ? `-${index[6]}` : index[6]);
    }
    return { price, typed: index[0].trim() };
  }
  // A Henry Hub formula: "115% HH + 2.5", "1.15 x HH plus 2.50".
  const formula = /(\d+(?:\.\d+)?)\s*(%|x|\*)\s*(?:of\s+)?HH\b\s*(?:(\+|plus|-|minus)\s*(\d+(?:\.\d+)?))?/i.exec(text);
  if (formula) {
    const price: CargoPrice = { mode: "index", benchmark: "HH" };
    if (formula[2] === "%") price.slope_percent = Number(formula[1]);
    else price.slope = Number(formula[1]);
    if (formula[3] && formula[4]) price.premium = Number(/^(?:-|minus)$/i.test(formula[3]) ? `-${formula[4]}` : formula[4]);
    return { price, typed: formula[0].trim() };
  }
  // A fixed price with its unit: "at 30 EUR/MWh", "@ $9.5/MMBtu", "for 75 p/th".
  const fixed = new RegExp(`${PRICE_CUE}\\s*([$€£])?\\s*(\\d+(?:\\.\\d+)?)\\s*(eur|usd|gbp|\\$|€|£|p|pence)?\\s*(?:\\/|per\\s+)\\s*(mwh|mmbtu|th|therm)\\b`, "i").exec(text);
  if (fixed) {
    const word = (fixed[1] ?? fixed[3] ?? "").toLowerCase();
    const unitWord = fixed[4].toLowerCase();
    const price: CargoPrice = { mode: "fixed", value: Number(fixed[2]) };
    if (word === "p" || word === "pence" || unitWord === "th" || unitWord === "therm") {
      price.unit = "p_th";
      price.currency = "GBP";
    } else {
      price.unit = unitWord === "mmbtu" ? "per_mmbtu" : "per_mwh";
      const currency = ({ eur: "EUR", "€": "EUR", usd: "USD", $: "USD", gbp: "GBP", "£": "GBP" } as const)[word as "eur"];
      if (currency) price.currency = currency;
    }
    return { price, typed: fixed[0].trim() };
  }
  return null;
}

const NOT_A_TERMINAL = new RegExp(`^(?:NWE|NW|North|DES|FOB|LNG|${HUB_CODES.join("|")}|${PRICE_HUBS}|${MONTH_WORD})$`, "i");

/** Whether the text reads as a cargo question the bar should price (and not ask the model). */
export function looksLikeCargoQuestion(raw: string): boolean {
  const text = normalizeTyped(raw);
  if (!CARGO_WORD.test(text)) return false;
  if (HYPOTHETICAL.test(text) || PRICING.test(text)) return true;
  // "DES 140k m3 tomorrow NWE": a term, a size and an arrival need no other word.
  return /\b(?:DES|FOB)\b|到岸|离岸/i.test(text) && parseVolume(text) !== null && parseArrival(text) !== null;
}

/** The question's cargo, every field null that the question does not state; null when it is no cargo question. */
export function parseCargoQuestion(raw: string): CargoQuestion | null {
  if (!looksLikeCargoQuestion(raw)) return null;
  let text = normalizeTyped(raw);
  const offered = parsePrice(text);
  if (offered) text = text.replace(offered.typed, " ");
  const volume = parseVolume(text);
  if (volume) text = text.replace(volume.typed, " ");
  const arrival = parseArrival(text);
  const term = /\bDES\b|delivered\s+ex[\s-]?ship|到岸/i.test(text) ? "DES" : /\bFOB\b|free\s+on\s+board|离岸/i.test(text) ? "FOB" : null;
  const region = /\bNWE\b|\bNW\s*Europe\b|north[\s-]?west(?:ern)?\s+europe|西北欧/i.test(text) ? "NWE" : null;
  const hubMatch = new RegExp(`\\b(?:at|into|to|in)\\s+(${HUB_CODES.join("|")})\\b`).exec(text);
  const terminals: string[] = [];
  const terminalPattern = /\b(?:at|into|to)\s+([A-Z][\w-]+(?:\s+(?:of\s+)?[A-Z][\w-]+){0,2})/g;
  for (const match of text.matchAll(terminalPattern)) {
    const words = match[1].split(/\s+/).filter((word) => !NOT_A_TERMINAL.test(word));
    if (words.length && words.length === match[1].split(/\s+/).length && !terminals.includes(match[1])) terminals.push(match[1]);
  }
  const slotHeld = /\b(?:no|without)\s+(?:a\s+)?(?:regas\s+)?slot\b|没有(?:再气化)?窗口|无窗口/i.test(text)
    ? false
    : /\b(?:with|have|hold|holding)\s+(?:a\s+)?(?:regas\s+)?slot\b|\bslot\s+held\b|有(?:再气化)?窗口/i.test(text)
      ? true
      : null;
  return {
    term,
    volume,
    arrival,
    region,
    hub: hubMatch ? hubMatch[1] : null,
    terminals,
    price: offered?.price ?? null,
    priceTyped: offered?.typed ?? null,
    slotHeld,
  };
}

/** The minimum the server needs that the question does not give. */
export function missingFields(question: CargoQuestion): CargoField[] {
  return [
    ...(question.term ? [] : (["term"] as const)),
    ...(question.volume ? [] : (["volume"] as const)),
    ...(question.arrival ? [] : (["arrival"] as const)),
  ];
}
