/**
 * Pure parser for forward curve snippets pasted from Excel / CSV into storage valuation forms.
 *
 * Accepts:
 * - Tab-separated 2-column rows (`2026-11\t34.50`)
 * - Comma- or semicolon-separated 2-column rows (`Nov-26, 34.50`)
 * - Single-column price lists (`34.50\n36.20`)
 *
 * Skips blank lines and optional header rows (`Period\tPrice`, `Month\tEUR/MWh`, `周期\t价格`).
 * Strips currency/unit markers (`€`, `£`, `EUR`, `GBP`, whitespace) and valid thousand separators,
 * rejects NaN / non-finite / negative junk with line-level error messages, and caps cleanly at
 * `maxPeriods`.
 */

export interface PastedCurvePeriod {
  readonly periodId: string;
  readonly marketPrice: string;
}

export interface PastedCurveResult {
  readonly periods: Array<{ periodId: string; marketPrice: string }>;
  readonly errors: string[];
}

const SINGLE_NUMBER_WITH_THOUSANDS =
  /^[€£$]?\s*(?:(?:EUR|GBP|USD)\s*)?[+-−]?\d{1,3}(?:,\d{3})+(?:\.\d+)?\s*(?:(?:EUR|GBP|USD|€|£|\$)(?:\/(?:MWh|th))?|p\/th)?$/i;

const HEADER_TOKEN_PATTERN =
  /^(?:period|month|tenor|delivery(?:\s+month)?|date|gas\s*day|contract|hub|product|price|mark|curve|value|forward|eur(?:\/mwh)?|gbp(?:\/mwh)?|usd(?:\/mmbtu)?|p\/th|周期|时段|交割月|月份|价格|远期价格|估值)(?:\s*[(\[（][^)\]）]*[)\]）])?$/i;

function unquote(text: string): string {
  const trimmed = text.trim();
  if (
    trimmed.length >= 2 &&
    ((trimmed.startsWith('"') && trimmed.endsWith('"')) ||
      (trimmed.startsWith("'") && trimmed.endsWith("'")))
  ) {
    return trimmed.slice(1, -1).trim();
  }
  return trimmed;
}

function splitRow(line: string): { periodId: string; rawPrice: string; twoColumn: boolean } {
  if (line.includes("\t")) {
    const cells = line.split("\t").map((cell) => unquote(cell));
    if (cells.length >= 2) {
      return { periodId: cells[0], rawPrice: cells[1], twoColumn: true };
    }
    return { periodId: "", rawPrice: cells[0] ?? "", twoColumn: false };
  }

  if (line.includes(";")) {
    const cells = line.split(";").map((cell) => unquote(cell));
    if (cells.length >= 2) {
      return { periodId: cells[0], rawPrice: cells[1], twoColumn: true };
    }
    return { periodId: "", rawPrice: cells[0] ?? "", twoColumn: false };
  }

  if (line.includes(",") && !SINGLE_NUMBER_WITH_THOUSANDS.test(line)) {
    const firstComma = line.indexOf(",");
    const left = unquote(line.slice(0, firstComma));
    const right = unquote(line.slice(firstComma + 1));
    if (left.length > 0 && right.length > 0) {
      return { periodId: left, rawPrice: right, twoColumn: true };
    }
  }

  return { periodId: "", rawPrice: unquote(line), twoColumn: false };
}

function stripCurrencyAndUnits(raw: string): string {
  let text = unquote(raw).replace(/\u2212/g, "-").trim();
  // Strip leading currency symbols or codes (e.g. "€ 34.50", "EUR 34.50", "£34.50").
  text = text.replace(/^(?:EUR|GBP|USD)\s*/i, "").replace(/^[€£$]\s*/, "");
  // Strip trailing unit or currency markers (e.g. "34.50 EUR/MWh", "34.50 €", "82.5 p/th").
  text = text
    .replace(/\s*(?:EUR|GBP|USD|€|£|\$)\s*\/\s*(?:MWh|MMBtu|th)\s*$/i, "")
    .replace(/\s*p\s*\/\s*th\s*$/i, "")
    .replace(/\s*(?:EUR|GBP|USD)\s*$/i, "")
    .replace(/\s*[€£$]\s*$/, "");
  return text.trim();
}

function parsePriceToken(raw: string): { ok: true; value: string } | { ok: false; reason: string } {
  const stripped = stripCurrencyAndUnits(raw);
  if (!stripped) {
    return { ok: false, reason: "empty price" };
  }

  // Collapse space-delimited thousands (e.g. "1 250.50") when formatted strictly in 3-digit groups.
  let cleaned = stripped.replace(/\u00a0|\u202f/g, " ");
  if (/^[+-]?\d{1,3}(?: \d{3})+(?:\.\d+)?$/.test(cleaned)) {
    cleaned = cleaned.replace(/ /g, "");
  }

  // Strip comma thousand separators only when grouped strictly in 3-digit blocks.
  if (cleaned.includes(",")) {
    if (/^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?$/.test(cleaned)) {
      cleaned = cleaned.replace(/,/g, "");
    } else {
      return { ok: false, reason: `invalid price "${raw.trim()}"` };
    }
  }

  if (!/^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$/.test(cleaned)) {
    return { ok: false, reason: `invalid price "${raw.trim()}"` };
  }

  const parsed = Number(cleaned);
  if (!Number.isFinite(parsed)) {
    return { ok: false, reason: `non-finite price "${raw.trim()}"` };
  }
  if (parsed < 0) {
    return { ok: false, reason: `negative price "${raw.trim()}" is not allowed` };
  }

  const normalized = cleaned.replace(/^\+/, "");
  return { ok: true, value: normalized.startsWith(".") ? `0${normalized}` : normalized };
}

function isHeaderRow(row: { periodId: string; rawPrice: string; twoColumn: boolean }): boolean {
  if (row.twoColumn) {
    const leftMatch = HEADER_TOKEN_PATTERN.test(row.periodId.trim());
    const rightMatch = HEADER_TOKEN_PATTERN.test(row.rawPrice.trim());
    return leftMatch || rightMatch;
  }
  return HEADER_TOKEN_PATTERN.test(row.rawPrice.trim());
}

/**
 * Parse pasted Excel / CSV forward curve rows into `StoragePeriodDraft`-compatible entries.
 */
export function parsePastedCurve(raw: string, maxPeriods: number): PastedCurveResult {
  const cap = Number.isFinite(maxPeriods) ? Math.max(0, Math.floor(maxPeriods)) : 0;
  const lines = raw.replace(/\r\n?/g, "\n").split("\n");
  const periods: Array<{ periodId: string; marketPrice: string }> = [];
  const errors: string[] = [];

  let seenFirstNonEmpty = false;
  for (let index = 0; index < lines.length; index += 1) {
    const trimmed = lines[index].trim();
    if (!trimmed) continue;

    const lineNumber = index + 1;
    const row = splitRow(trimmed);
    const parsedPrice = parsePriceToken(row.rawPrice);

    if (!seenFirstNonEmpty) {
      seenFirstNonEmpty = true;
      if (!parsedPrice.ok && isHeaderRow(row)) {
        continue;
      }
    }

    if (!parsedPrice.ok) {
      errors.push(`Line ${lineNumber}: ${parsedPrice.reason}.`);
      continue;
    }

    if (periods.length >= cap) {
      break;
    }

    periods.push({
      periodId: row.twoColumn ? row.periodId.trim().slice(0, 64) : "",
      marketPrice: parsedPrice.value,
    });
  }

  if (periods.length === 0 && errors.length === 0) {
    errors.push("No price rows found in pasted text.");
  }

  return { periods, errors };
}

export interface PastedHubPricesResult {
  readonly pricesByHub: Record<string, string>;
  readonly errors: string[];
}

/**
 * Parse pasted Excel / CSV two-column hub price rows (e.g. `TTF\t36.40\nNBP\t35.10`)
 * into an uppercase hub-code -> validated price string map.
 */
export function extractHubPrices(raw: string, maxRows = 32): PastedHubPricesResult {
  const parsed = parsePastedCurve(raw, maxRows);
  const pricesByHub: Record<string, string> = {};
  for (const row of parsed.periods) {
    const code = row.periodId.trim().toUpperCase();
    if (code) {
      pricesByHub[code] = row.marketPrice;
    }
  }
  const errors = [...parsed.errors];
  if (Object.keys(pricesByHub).length === 0 && errors.length === 0) {
    errors.push("No labelled hub price rows (e.g. TTF, 36.40) found.");
  }
  return { pricesByHub, errors };
}
