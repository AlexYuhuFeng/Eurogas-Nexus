/**
 * What the client holds, counted: the sizes of every collection in a store's state and in the
 * module-level caches, for the retention budget (`clientRetentionBudget.test.ts`).
 *
 * A collection is an array, a Map or a Set; a plain object counts its keys (a record keyed by
 * endpoint or id grows like a Map). Walked to a small depth so a row's own fields are not
 * counted as collections of the store.
 */

export type Sizes = Record<string, number>;

function sizeOf(value: unknown): number | null {
  if (Array.isArray(value)) return value.length;
  if (value instanceof Map || value instanceof Set) return value.size;
  if (value && typeof value === "object" && Object.getPrototypeOf(value) === Object.prototype) return Object.keys(value).length;
  return null;
}

/** `path -> size` for every collection reachable from `root` within `depth` levels. */
export function collectionSizes(root: unknown, prefix = "", depth = 2, out: Sizes = {}): Sizes {
  if (!root || typeof root !== "object" || depth < 0) return out;
  const entries: Array<[string, unknown]> =
    root instanceof Map ? [...root.entries()].map(([key, value]) => [String(key), value]) : Object.entries(root);
  for (const [key, value] of entries) {
    if (typeof value === "function") continue;
    const path = prefix ? `${prefix}.${key}` : key;
    const size = sizeOf(value);
    if (size === null) continue;
    out[path] = size;
    // Arrays of rows: the length is the collection, the rows are not.
    if (!Array.isArray(value)) collectionSizes(value, path, depth - 1, out);
  }
  return out;
}

/** Merge named groups of sizes into one flat record (`group.path`). */
export function merged(groups: Record<string, Sizes>): Sizes {
  const out: Sizes = {};
  for (const [group, sizes] of Object.entries(groups)) {
    for (const [path, size] of Object.entries(sizes)) out[`${group}.${path}`] = size;
  }
  return out;
}

export function total(sizes: Sizes): number {
  return Object.values(sizes).reduce((sum, size) => sum + size, 0);
}

/** The collections that grew from `earlier` to `later` by more than `slack`, with their sizes. */
export function grown(earlier: Sizes, later: Sizes, slack = 0): Array<[string, number, number]> {
  return Object.keys(later)
    .filter((path) => later[path]! - (earlier[path] ?? 0) > slack)
    .map((path) => [path, earlier[path] ?? 0, later[path]!]);
}

/** Heap in use after a full collection, in MB, when the process runs with `--expose-gc`; else null. */
export function heapAfterGcMb(): number | null {
  const gc = (globalThis as { gc?: () => void }).gc;
  if (typeof gc !== "function") return null;
  gc();
  gc();
  return Math.round((process.memoryUsage().heapUsed / 1_048_576) * 10) / 10;
}
