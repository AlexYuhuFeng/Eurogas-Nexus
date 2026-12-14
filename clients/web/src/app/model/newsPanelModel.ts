/**
 * The Opportunities screen's News panel (pure): the news items held, newest first, each with its
 * desk category, publisher, time and whether it touches the book. The items and the category the
 * server assigned from the item's own evidence are `GET /api/news` as read; this only chooses
 * which read to ask for (the category tabs, "my book", "this hub only"), orders and marks the
 * lines. "Touches my book" is the server's match (`relevance.matches`) or a hub where the desk
 * holds a position (the same rule as the board's event list); a person who may not read the
 * portfolio gets no mark (the server hides the match, `book_hidden`). Counts per tab are the
 * server's (`meta.category_counts`, under every filter but the category); an outage's status,
 * window and size are the outage list's, shown as stated and never converted.
 */
import type { NewsCategory, NewsFilterInput, NewsItemDTO, NewsOutageDTO, NewsSourceDTO } from "../../api/client.ts";
import { hubsFor } from "./traderEventsModel.ts";

export const NEWS_TABS = ["all", "outage", "supply", "demand", "storage", "policy", "geopolitical", "market"] as const;
export type NewsTab = (typeof NEWS_TABS)[number];
/** The second level of the Outages tab. */
export const OUTAGE_KINDS = ["all", "unplanned", "planned"] as const;
export type OutageKind = (typeof OUTAGE_KINDS)[number];

export interface NewsChoice {
  tab: NewsTab;
  outage: OutageKind;
  mine: boolean;
  /** Follow the board: only items tagged with the hub chosen on the price board. */
  hubOnly: boolean;
}

export const DEFAULT_NEWS_CHOICE: NewsChoice = { tab: "all", outage: "all", mine: false, hubOnly: false };

const OUTAGE_CATEGORIES: readonly NewsCategory[] = ["outage_unplanned", "outage_planned", "outage_unspecified"];
const TAB_CATEGORIES: Record<Exclude<NewsTab, "all" | "outage">, NewsCategory> = {
  supply: "supply", demand: "demand", storage: "storage", policy: "policy", geopolitical: "geopolitical", market: "market",
};

/** The categories a choice asks the server for (none: every category, `other` included). */
export function categoriesFor(choice: NewsChoice): string[] {
  if (choice.tab === "all") return [];
  if (choice.tab === "outage") return choice.outage === "all" ? ["outage"] : [`outage_${choice.outage}`];
  return [TAB_CATEGORIES[choice.tab]];
}

/** The `GET /api/news` filters of a choice; `boardHub` is the hub chosen on the price board. */
export function newsFilterFor(choice: NewsChoice, boardHub: string | null, limit = 30): NewsFilterInput {
  const filter: NewsFilterInput = { order: "time", limit };
  const category = categoriesFor(choice);
  if (category.length) filter.category = category;
  if (choice.mine) filter.mine = true;
  if (choice.hubOnly && boardHub) filter.hub = boardHub;
  return filter;
}

/** The count each tab shows; `null` before the first read (no number is shown, never a guess). */
export function tabCounts(counts: Readonly<Record<string, number>> | null | undefined): Record<NewsTab, number | null> {
  const out = Object.fromEntries(NEWS_TABS.map((tab) => [tab, null])) as Record<NewsTab, number | null>;
  if (!counts) return out;
  const n = (category: string) => counts[category] ?? 0;
  out.all = Object.values(counts).reduce((sum, value) => sum + value, 0);
  out.outage = OUTAGE_CATEGORIES.reduce((sum, category) => sum + n(category), 0);
  for (const tab of Object.keys(TAB_CATEGORIES) as (keyof typeof TAB_CATEGORIES)[]) out[tab] = n(TAB_CATEGORIES[tab]);
  return out;
}

/** The counts of the Outages tab's second level. */
export function outageKindCounts(counts: Readonly<Record<string, number>> | null | undefined): Record<OutageKind, number | null> {
  if (!counts) return { all: null, unplanned: null, planned: null };
  const n = (category: string) => counts[category] ?? 0;
  return {
    all: OUTAGE_CATEGORIES.reduce((sum, category) => sum + n(category), 0),
    unplanned: n("outage_unplanned"),
    planned: n("outage_planned"),
  };
}

/** The tab whose category chip a line carries (`other` has no tab). */
export function chipKey(category: NewsCategory): string {
  return `opp.news.cat.${category}`;
}

/**
 * The licensed services (from the registry's own rows) that would feed an empty tab and are not
 * connected, as one name list; `null` when the tab is not empty, nothing would feed it, or the
 * counts are not read yet.
 */
export function emptySlot(
  tab: NewsTab,
  counts: Readonly<Record<string, number>> | null | undefined,
  sources: readonly NewsSourceDTO[] | null | undefined,
): { publishers: string } | null {
  const shown = tabCounts(counts)[tab];
  if (shown !== 0 || tab === "all") return null;
  const categories: readonly string[] = tab === "outage" ? OUTAGE_CATEGORIES : [TAB_CATEGORIES[tab]];
  const feeding = (sources ?? []).filter(
    (source) => source.reuse === "licensed" && !source.polled && (source.desk_categories ?? []).some((c) => categories.includes(c)),
  );
  return feeding.length ? { publishers: feeding.map((source) => source.publisher).join(", ") } : null;
}

export interface NewsOutageLine {
  status: NewsOutageDTO["status"];
  start: string | null;
  end: string | null;
  /** The size as the outage list states it, in its own unit, or null when it states none. */
  size: { value: number; unit: string } | null;
}

export interface NewsLine {
  id: string;
  title: string;
  publisher: string;
  /** When it was published, else when it was first seen or retrieved; null when none is stated. */
  at: string | null;
  touchesBook: boolean;
  category: NewsCategory;
  outage: NewsOutageLine | null;
}

export function newsAt(item: NewsItemDTO): string | null {
  return item.published_at_utc ?? item.first_seen_at_utc ?? item.retrieved_at_utc ?? null;
}

function outageLine(outage: NewsOutageDTO | null | undefined): NewsOutageLine | null {
  if (!outage) return null;
  const value = outage.unavailable_capacity;
  return {
    status: outage.status,
    start: outage.start_utc,
    end: outage.end_utc,
    size: value === null || value === undefined || !outage.unit ? null : { value, unit: outage.unit },
  };
}

export function newsLines(items: readonly NewsItemDTO[], bookHubs: ReadonlySet<string>, limit = 30): NewsLine[] {
  return items
    .map((item) => ({
      id: item.item_id,
      title: item.title,
      publisher: item.publisher || item.source_title,
      at: newsAt(item),
      touchesBook: !item.book_hidden && (item.relevance.matches > 0 || hubsFor([...item.hubs, ...item.countries]).some((hub) => bookHubs.has(hub))),
      category: item.category ?? "other",
      outage: outageLine(item.outage),
    }))
    .sort((a, b) => (b.at ?? "").localeCompare(a.at ?? "") || a.id.localeCompare(b.id))
    .slice(0, limit);
}

/** A stored choice, or the default for anything that is not a valid one. */
export function parseNewsChoice(raw: string | null | undefined): NewsChoice {
  try {
    const value = JSON.parse(raw ?? "null") as Partial<NewsChoice> | null;
    if (!value || typeof value !== "object") return DEFAULT_NEWS_CHOICE;
    return {
      tab: (NEWS_TABS as readonly string[]).includes(value.tab as string) ? (value.tab as NewsTab) : "all",
      outage: (OUTAGE_KINDS as readonly string[]).includes(value.outage as string) ? (value.outage as OutageKind) : "all",
      mine: value.mine === true,
      hubOnly: value.hubOnly === true,
    };
  } catch {
    return DEFAULT_NEWS_CHOICE;
  }
}

/**
 * The filters of the News panel's own read, or `null` when it needs none: a hidden panel reads
 * nothing, and a panel on its default choices shows the screen's existing news read (the same
 * key, one request). Only a category, "my book" or "this hub only" asks for a read of its own.
 */
export function ownNewsRead(choice: NewsChoice, boardHub: string | null, shown: boolean): NewsFilterInput | null {
  if (!shown) return null;
  const filter = newsFilterFor(choice, boardHub);
  return filter.category || filter.mine || filter.hub ? filter : null;
}
