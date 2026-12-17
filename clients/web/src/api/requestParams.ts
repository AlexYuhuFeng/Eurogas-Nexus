/** Query parameters and read limits the API calls share (pure: no transport, no state). */

import type { DealBlotterFilters } from "./deals";
import type { GasDayReconciliationFilters, NewsFilterInput } from "./types/index";

export const REFERENCE_NETWORK_READ_LIMIT = "2000";

/** Query parameters of `GET /api/news`: only the filters set. */
export function newsParams(filters: NewsFilterInput): Record<string, string> {
  const params: Record<string, string> = {};
  if (filters.hub) params.hub = filters.hub;
  if (filters.country) params.country = filters.country;
  if (filters.type) params.type = filters.type;
  if (filters.source) params.source = filters.source;
  if (filters.mine) params.mine = "true";
  if (filters.category?.length) params.category = filters.category.join(",");
  if (filters.order) params.order = filters.order;
  if (filters.limit) params.limit = String(filters.limit);
  return params;
}

/** The board's quote read: series per page and the most pages one read follows. */
export const MARKET_QUOTE_PAGE_SIZE = 500;
export const MARKET_QUOTE_PAGES = 6;
/** A price history read: rows per page and the most pages one read follows. */
export const HISTORY_PAGE_SIZE = 1000;
export const HISTORY_PAGES = 8;
/** A day's stored quotes of one product: rows per page and the most pages one read follows. */
export const QUOTE_HISTORY_PAGE_SIZE = 2000;
export const QUOTE_HISTORY_PAGES = 4;

/** The reconciliation's filters as query parameters, leaving out what is not set. */
export function reconciliationParams(filters: GasDayReconciliationFilters): Record<string, string> {
  const params: Record<string, string> = {};
  if (filters.hub) params.hub = filters.hub;
  if (filters.counterparty) params.counterparty = filters.counterparty;
  if (filters.kind) params.kind = filters.kind;
  if (filters.breaks_only) params.breaks_only = "true";
  return params;
}

/** The deal blotter's filters as query parameters, leaving out what is not set. */
export function dealBlotterParams(filters: DealBlotterFilters): Record<string, string> {
  const params: Record<string, string> = { day: filters.day };
  if (filters.trader) params.trader = filters.trader;
  if (filters.hub) params.hub = filters.hub;
  if (filters.venue) params.venue = filters.venue;
  return params;
}

/**
 * Personal choices that change how the interface looks or lays out and nothing a read answers:
 * saving one is not a reason to call every kept answer stale (the read cache, app/data/readCache.ts).
 * Without this, choosing a theme marked every kept read stale and each page read again on its
 * next view, over a server that may take seconds to answer. Language is not here: some answers are
 * worded by the server. Everything not named here (a start page, the market view, the strip's
 * thresholds, an organisation default) can change what a read answers and stays a write.
 */
export const PRESENTATION_PREFERENCE_KEYS: ReadonlySet<string> = new Set([
  "theme",
  "density",
  "pnl_colors",
  "time_zone",
  "market_board_layout",
  "hints_seen",
  "strip_hidden",
  "screen_layouts",
]);

/** Whether a preferences patch holds only {@link PRESENTATION_PREFERENCE_KEYS}. */
export function isPresentationPatch(patch: object): boolean {
  const keys = Object.keys(patch);
  return keys.length > 0 && keys.every((key) => PRESENTATION_PREFERENCE_KEYS.has(key));
}

/** Query parameters with the unset ones left out, as strings. */
export function definedQuery(query: Record<string, string | number | boolean | undefined>): Record<string, string> {
  return Object.fromEntries(
    Object.entries(query)
      .filter(([, value]) => value !== undefined && value !== "")
      .map(([key, value]) => [key, String(value)]),
  );
}
