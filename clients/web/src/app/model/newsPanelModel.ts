/**
 * The Opportunities screen's News panel (pure): the news items held, newest first, each with its
 * publisher, its time and whether it touches the book. The items are `GET /api/news` as read; this
 * only orders and marks them. "Touches my book" is the server's match (`relevance.matches`) or a
 * hub where the desk holds a position (the same rule as the board's event list); a person who may
 * not read the portfolio gets no mark (the server hides the match, `book_hidden`).
 */
import type { NewsItemDTO } from "../../api/client.ts";
import { hubsFor } from "./traderEventsModel.ts";

export interface NewsLine {
  id: string;
  title: string;
  publisher: string;
  /** When it was published, else when it was first seen or retrieved; null when none is stated. */
  at: string | null;
  touchesBook: boolean;
}

export function newsAt(item: NewsItemDTO): string | null {
  return item.published_at_utc ?? item.first_seen_at_utc ?? item.retrieved_at_utc ?? null;
}

export function newsLines(items: readonly NewsItemDTO[], bookHubs: ReadonlySet<string>, limit = 30): NewsLine[] {
  return items
    .map((item) => ({
      id: item.item_id,
      title: item.title,
      publisher: item.publisher || item.source_title,
      at: newsAt(item),
      touchesBook: !item.book_hidden && (item.relevance.matches > 0 || hubsFor([...item.hubs, ...item.countries]).some((hub) => bookHubs.has(hub))),
    }))
    .sort((a, b) => (b.at ?? "").localeCompare(a.at ?? "") || a.id.localeCompare(b.id))
    .slice(0, limit);
}
