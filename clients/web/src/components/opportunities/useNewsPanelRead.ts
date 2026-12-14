/**
 * The News panel's read: nothing while the panel is hidden, the screen's existing news read while
 * the choices are the default, and its own request only for a category, "my book" or "this hub
 * only" (`ownNewsRead`). Kept apart from the screen so the board's cold-load read budget counts
 * the screen's reads, not this conditional one.
 */
import { api } from "@/api/client";
import type { NewsFilterInput } from "@/api/client";
import { readKey, useCachedRead } from "@/app/data/readCache";

export function useOwnNewsRead(filter: NewsFilterInput | null) {
  const key = filter ? readKey("/news", { ...filter, category: filter.category?.join(",") }) : null;
  return useCachedRead(key, (signal) =>
    api.news(filter ?? {}, { signal }).then((r) => ({ items: r.data, sources: r.meta?.sources ?? [], counts: r.meta?.category_counts ?? null })),
  );
}
