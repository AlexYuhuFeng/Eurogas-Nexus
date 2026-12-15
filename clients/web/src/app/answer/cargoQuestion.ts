/**
 * The answer bar's cargo question: "if I have a DES cargo 140,000 m3 arriving tomorrow at NWE,
 * how should I price it?" read into the structured request `POST /api/lng/cargo-hypothetical`
 * takes. Deterministic and local: no model. Parsing only lifts the words the question holds
 * (the term, the size as typed with its multiplier word, the arrival word or date, a region,
 * hub or terminal, an offered price); it computes nothing. "140k" travels as 140 and
 * "thousand", "tomorrow" as `tomorrow`, "14 Dec" as `--12-14`: the server resolves each and
 * every figure comes from it. What the question does not say is left empty for the server's
 * stated assumptions, and the minimum (size, arrival) is asked for when missing. A term the
 * question does not state is read as DES (the cargo the desk controls, delivered ex-ship) and
 * flagged `termAssumed`, never asked for; the arrival is a window ("next week", "20-27 Dec") the
 * server prices. Input is cut to `MAX_TEXT` characters and whitespace collapsed before any
 * pattern runs; every pattern is bounded (no nested or overlapping quantifiers).
 */

import { MAX_TEXT, MONTH_WORD, readArrival, type ArrivalWindow } from "./arrivalPhrase.ts";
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

export interface CargoArrival {
  /** The server's arrival code (today, tomorrow, +N, YYYY-MM-DD, --MM-DD, or a window's first gas day). */
  code: string;
  typed: string;
  /** A period (a week, a range, a month): the window the server prices, never a single guessed day. */
  window?: ArrivalWindow;
}

/** Where the cargo loads, as typed; `query` is what the server matches against the ports it holds. */
export interface CargoOrigin {
  typed: string;
  query: string;
}

export interface CargoQuestion {
  /** The stated term, else DES (assumed: see `termAssumed`). */
  term: "DES" | "FOB" | null;
  termAssumed: boolean;
  volume: CargoVolume | null;
  arrival: CargoArrival | null;
  origin: CargoOrigin | null;
  /** What the question asks: where to regas, how to price (price when it names neither). */
  intents: { where: boolean; price: boolean };
  region: string | null;
  hub: string | null;
  terminals: string[];
  price: CargoPrice | null;
  priceTyped: string | null;
  slotHeld: boolean | null;
}

/** The most terminals one question names (the server accepts 20). */
const MAX_TERMINALS = 20;

export type CargoField = "term" | "volume" | "arrival";

const MONTHS: Record<string, string> = {
  jan: "01", feb: "02", mar: "03", apr: "04", may: "05", jun: "06",
  jul: "07", aug: "08", sep: "09", oct: "10", nov: "11", dec: "12",
};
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
const LIQUID_TAIL = /^\d{1,3}(?:[ .]\d{3})+\s*(?:k|thousand|mn|million|千|万)?\s*(?:m3|m³|cbm|cubic\s+met(?:re|er)s?)(?![a-z0-9])/i;
const GROUPED = /(?<![\d,.])(\d{1,3}(?:[ .]\d{3})+)(?=\s*(?:k|thousand|mn|million|千|万)?\s*(?:m3|m³|cbm|cubic|sm3|scm|nm3|mwh|gwh|twh|mmbtu|tbtu|therm|thm|立方米|方))/gi;

/** "175 000 m3" and "175.000 m3" as "175,000 m3" (a lone dot group is decimals unless the unit is liquid m3). */
function ungroup(text: string): string {
  return text.replace(GROUPED, (whole: string, digits: string, offset: number) => {
    const dotted = digits.includes(".");
    const groups = digits.split(/[ .]/).length;
    if (dotted && groups === 2 && !LIQUID_TAIL.test(text.slice(offset))) return whole;
    return digits.replace(/[ .]/g, ",");
  });
}

/** The text the parsers read: capped, whitespace collapsed, full-width forms and digit groups normalised. */
function prepare(raw: string): string {
  return ungroup(normalizeTyped(raw.slice(0, MAX_TEXT)).replace(/\s+/g, " "));
}

const VOLUME = /(?<![\d,.])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(k|thousand|mn|million|千|万)?\s*(m3|m³|cbm|cubic\s+met(?:re|er)s?|sm3|scm|nm3|mwh|gwh|twh|mmbtu|tbtu|therms?|thm|立方米|方)(?![a-z0-9])/i;

/** A cargo size as typed ("140k m3", "140,000 cbm", "3.4 TBtu", "14万方"), or null. */
export function parseVolume(raw: string): CargoVolume | null {
  const match = VOLUME.exec(prepare(raw));
  if (!match) return null;
  const value = numberOf(match[1]);
  const unit = UNIT_WORDS.find(([pattern]) => pattern.test(match[3].trim()))?.[1];
  if (value === null || !unit || value <= 0) return null;
  return { value, multiplier: MULTIPLIER_WORDS[(match[2] ?? "").toLowerCase()] ?? "", unit, typed: match[0].trim() };
}

/**
 * An arrival ("tomorrow", "14 Dec", "+3", "next week", "20-27 Dec", "end of the month", "Jan",
 * "明天"), or null. A period reads as a window. `field` is the panel's arrival field, where a bare
 * month or "+3" stands alone. `now` is injectable for tests.
 */
export function parseArrival(raw: string, now: Date = new Date(), field = false): CargoArrival | null {
  return readArrival(raw, now, field);
}

const PRICE_CUE = "(?:at|@|priced\\s+at|offered\\s+at|for|按|价格为|报价)";

/** An offered price and the text it took ("at TTF Jan minus 0.1", "at 30 EUR/MWh"), or null. */
export function parsePrice(raw: string): { price: CargoPrice; typed: string } | null {
  const text = prepare(raw);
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
const NOT_AN_ORIGIN = new RegExp(`^(?:NWE|NW|DES|FOB|LNG|${HUB_CODES.join("|")}|${PRICE_HUBS}|${MONTH_WORD}|monday|tuesday|wednesday|thursday|friday|saturday|sunday|next|this|tomorrow|today)$`, "i");

const WHERE_ASK = /\bwhere\b|\bwhich\s+(?:terminal|hub)\b|\bbest\s+(?:terminal|place|hub)\b|哪个接收站|在哪|哪里/i;
const REGAS_WORD = /\bre-?gas\w*|\bdischarg\w*|\bland\b|\bunload\w*|\bsend\b|再气化|卸/i;
const WHICH_TERMINAL = /\bwhich\s+terminal\b|\bbest\s+terminal\b|哪个接收站/i;
const HOW_TO_PRICE = /\bhow\s+(?:should|do|can|would)\s+i\s+(?:price|sell|offer|bid)/i;

/** Whether the text asks where to regas the cargo. */
function asksWhere(text: string): boolean {
  return WHICH_TERMINAL.test(text) || (WHERE_ASK.test(text) && REGAS_WORD.test(text));
}

/** Whether the text reads as a cargo question the bar should price (and not ask the model). */
export function looksLikeCargoQuestion(raw: string): boolean {
  const text = prepare(raw);
  if (!CARGO_WORD.test(text)) return false;
  if (HYPOTHETICAL.test(text) || PRICING.test(text) || asksWhere(text)) return true;
  // "DES 140k m3 tomorrow NWE": a term, a size and an arrival need no other word.
  return /\b(?:DES|FOB)\b|到岸|离岸/i.test(text) && parseVolume(text) !== null && parseArrival(text) !== null;
}

const DES_WORDS = /\bDES\b|delivered\s+ex[\s-]?ship|\bex[\s-]ship\b|到岸/i;
const FOB_WORDS = /\bFOB\b|free\s+on\s+board|\blift(?:ing)?\s+(?:from|at)\b|\bloading\s+at\b|离岸/i;
const ORIGIN_CUE = /\b(?:[Ff]rom|[Ee]x|[Ll]oading at|[Ll]oaded at|[Ll]ifting (?:from|at)|[Ss]ourced from|[Oo]ut of)\s+(?:[Tt]he\s+)?([A-Z][A-Za-z.'-]*(?:\s+(?:of\s+)?[A-Z][A-Za-z.'-]*){0,3})(?:\s*\(([A-Za-z ]{2,24})\))?/;
const ALL_TERMINALS = /\b(?:all|every|any)\s+(?:the\s+)?(?:european\s+)?terminals?\b|\banywhere\s+in\s+europe\b|\bacross\s+europe\b|所有接收站|全部接收站|欧洲各?接收站/i;

/** Where the cargo loads: "from the United States", "ex Sabine Pass", "from Norway (Hammerfest)"; null when none. */
export function parseOrigin(raw: string): CargoOrigin | null {
  const match = ORIGIN_CUE.exec(prepare(raw));
  if (!match) return null;
  const words = match[1].split(" ").filter((word) => !NOT_AN_ORIGIN.test(word));
  if (!words.length || NOT_AN_ORIGIN.test(match[1].split(" ")[0])) return null;
  const place = words.join(" ");
  const typed = match[2] ? `${place} (${match[2].trim()})` : place;
  return { typed, query: match[2] ? match[2].trim() : place };
}

/** The question's cargo, every field null that the question does not state; null when it is no cargo question. */
export function parseCargoQuestion(raw: string, now: Date = new Date()): CargoQuestion | null {
  if (!looksLikeCargoQuestion(raw)) return null;
  let text = prepare(raw);
  const origin = parseOrigin(text);
  const offered = parsePrice(text);
  if (offered) text = text.replace(offered.typed, " ");
  const volume = parseVolume(text);
  if (volume) text = text.replace(volume.typed, " ");
  const arrival = parseArrival(text, now);
  const stated = DES_WORDS.test(text) ? "DES" : FOB_WORDS.test(text) ? "FOB" : null;
  const where = asksWhere(text);
  const price = PRICING.test(text) || HOW_TO_PRICE.test(text);
  const region = /\bNWE\b|\bNW\s*Europe\b|north[\s-]?west(?:ern)?\s+europe|西北欧/i.test(text) ? "NWE" : ALL_TERMINALS.test(text) ? "ALL" : null;
  const hubMatch = new RegExp(`\\b(?:at|into|to|in)\\s+(${HUB_CODES.join("|")})\\b`).exec(text);
  const terminals: string[] = [];
  const terminalPattern = /\b(?:at|into|to)\s+([A-Z][\w-]+(?:\s+(?:of\s+)?[A-Z][\w-]+){0,2})/g;
  for (const match of text.matchAll(terminalPattern)) {
    const words = match[1].split(/\s+/).filter((word) => !NOT_A_TERMINAL.test(word));
    if (words.length && words.length === match[1].split(/\s+/).length && !terminals.includes(match[1])) terminals.push(match[1]);
    if (terminals.length >= MAX_TERMINALS) break;
  }
  const slotHeld = /\b(?:no|without)\s+(?:a\s+)?(?:regas\s+)?slot\b|没有(?:再气化)?窗口|无窗口/i.test(text)
    ? false
    : /\b(?:with|have|hold|holding)\s+(?:a\s+)?(?:regas\s+)?slot\b|\bslot\s+held\b|有(?:再气化)?窗口/i.test(text)
      ? true
      : null;
  return {
    term: stated ?? "DES",
    termAssumed: stated === null,
    volume,
    arrival,
    origin,
    intents: { where, price: price || !where },
    region,
    hub: hubMatch ? hubMatch[1] : null,
    terminals,
    price: offered?.price ?? null,
    priceTyped: offered?.typed ?? null,
    slotHeld,
  };
}

/**
 * What a question must still give before the server answers: nothing. A size, an arrival, a
 * term, a region and a price each have a stated default (the server's standard cargo and window,
 * DES, every terminal, break-even only), so the answer is a range under those assumptions and the
 * panel invites the details that narrow it.
 */
export function missingFields(_question: CargoQuestion): CargoField[] {
  return [];
}
