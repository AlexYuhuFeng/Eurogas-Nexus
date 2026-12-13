/**
 * How a desk figure is written (UX-05, FRESH-02), for figures that come computed from the server
 * (`GET /api/desk/today` and the reads that share its rules); nothing here recomputes a figure.
 * It decides only decimals by unit, the state in words when a figure is not current, and an
 * outage's window.
 */
import type { FigureStateDTO } from "@/api/client";

type Translate = (key: string, options?: Record<string, unknown>) => string;

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** "12 min", "3 h", "2 d": how old a figure is, or null without a time. */
export function ageText(asOf: string | null | undefined, nowMs: number, t: Translate): string | null {
  if (!asOf) return null;
  const at = Date.parse(asOf.length === 10 ? `${asOf}T00:00:00Z` : asOf);
  if (!Number.isFinite(at)) return null;
  const elapsed = Math.max(0, nowMs - at);
  if (elapsed < HOUR) return t("today.age.minutes", { count: Math.max(1, Math.round(elapsed / MINUTE)) });
  if (elapsed < DAY) return t("today.age.hours", { count: Math.round(elapsed / HOUR) });
  return t("today.age.days", { count: Math.round(elapsed / DAY) });
}

/**
 * The state in words, or null when the figure is current: "late 3 h", "stale 2 d", "manual",
 * "not received". A simulated figure says "simulated" whatever its age: on the demo desk the
 * age of a static series is not news.
 */
export function stateWords(
  figure: { state: FigureStateDTO; as_of: string | null; simulated?: boolean },
  nowMs: number,
  t: Translate,
): string | null {
  if (figure.state === "current") return null;
  if (figure.state === "manual") return t("today.state.manual");
  if (figure.state === "never") return t("today.state.never");
  const age = ageText(figure.as_of, nowMs, t);
  return t(`today.state.${figure.state}`, { age: age ?? "" }).trim();
}

/** Decimal places by unit: prices to three, energy and money to whole units, shares to one. */
export function decimalsFor(unit: string): number {
  if (/\/(MWh|th|MMBtu)$/i.test(unit) || /^p\/th$/i.test(unit)) return 3;
  if (unit === "%") return 1;
  if (/TWh$/i.test(unit)) return 1;
  return 0;
}

/** A figure's value in desk format ("33.662", "46,000", "72.6"); a missing value is "–". */
export function formatValue(value: number | null | undefined, unit: string, signed = false): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  const decimals = decimalsFor(unit);
  const text = Math.abs(value).toLocaleString("en-GB", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
  const zero = Number(Math.abs(value).toFixed(decimals)) === 0;
  const sign = value < 0 && !zero ? "−" : signed && !zero ? "+" : "";
  return `${sign}${text}`;
}

/** A day-change: always signed, same decimals as the price. */
export function formatChange(value: number | null | undefined, unit: string): string {
  return formatValue(value, unit, true);
}

/**
 * An outage's window in UTC, as a desk reads it: "16 Nov 09:56 – 19 Nov 09:56" for a short
 * outage; a window of a week or more drops the clock ("1 Oct – 15 Nov"); the year is shown on
 * both ends whenever the window leaves the current year or spans years ("1 Oct 2026 –
 * 1 Oct 2029"). An open end reads "1 Oct 2026 –". `nowMs` fixes "the current year".
 */
export function timeWindow(startUtc: string, endUtc: string | null, nowMs: number = Date.now()): string {
  const start = new Date(startUtc);
  const end = endUtc ? new Date(endUtc) : null;
  if (Number.isNaN(start.getTime()) || (end && Number.isNaN(end.getTime()))) {
    return endUtc ? `${startUtc} – ${endUtc}` : startUtc;
  }
  const currentYear = new Date(nowMs).getUTCFullYear();
  const withYear = start.getUTCFullYear() !== currentYear || (end !== null && end.getUTCFullYear() !== start.getUTCFullYear());
  const long = end === null || end.getTime() - start.getTime() >= 7 * 24 * 3600 * 1000;
  const format = (at: Date) => {
    const day = at.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC", ...(withYear ? { year: "numeric" } : {}) });
    return long ? day : `${day} ${at.toISOString().slice(11, 16)}`;
  };
  return end ? `${format(start)} – ${format(end)}` : `${format(start)} –`;
}
