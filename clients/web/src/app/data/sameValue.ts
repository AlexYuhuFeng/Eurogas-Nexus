/**
 * Structural equality of parsed answers, and structural sharing of rows: what a re-read that
 * found nothing new keeps, so nothing downstream rebuilds or redraws for it. No dependency.
 */

/**
 * Whether two parsed answers hold the same values. Walked, not serialised: comparing two
 * revalidations of a large answer by `JSON.stringify` built two strings of its whole size on
 * every refresh of every panel on screen (the allocation churn of an idle page).
 */
export function sameAnswer(shown: unknown, next: unknown, depth = 0): boolean {
  if (Object.is(shown, next)) return true;
  if (depth > 64 || typeof shown !== "object" || typeof next !== "object" || shown === null || next === null) return false;
  if (Array.isArray(shown)) {
    if (!Array.isArray(next) || shown.length !== next.length) return false;
    for (let i = 0; i < shown.length; i += 1) if (!sameAnswer(shown[i], next[i], depth + 1)) return false;
    return true;
  }
  if (Array.isArray(next)) return false;
  const a = shown as Record<string, unknown>;
  const b = next as Record<string, unknown>;
  let count = 0;
  for (const key in a) {
    if (!Object.prototype.hasOwnProperty.call(a, key)) continue;
    // An absent key and an undefined one serialise alike.
    if (a[key] === undefined) continue;
    count += 1;
    if (!sameAnswer(a[key], b[key], depth + 1)) return false;
  }
  for (const key in b) {
    if (Object.prototype.hasOwnProperty.call(b, key) && b[key] !== undefined) count -= 1;
  }
  return count === 0;
}

/**
 * `next`, sharing what did not change with `previous`: a row equal to the row at the same place
 * is the previous object, and when every row is, the previous array itself is returned. A
 * snapshot re-read that repeats what is held then changes no reference, and a view model keyed
 * by the rows (a board, a chart, a list) is not rebuilt for it.
 */
export function shareRows<T>(previous: readonly T[], next: readonly T[]): T[] {
  if (previous === next) return next as T[];
  let changed = previous.length !== next.length;
  const out = next.map((row, index) => {
    const held = previous[index];
    if (held !== undefined && sameAnswer(held, row)) return held;
    changed = true;
    return row;
  });
  return changed ? out : (previous as T[]);
}
