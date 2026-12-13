/**
 * Reading size (decided 9 Dec 2026): how large a window reads, per window, never per account.
 * `standard` is the six-size type scale; `large` is for a screen read at a glance: body and table
 * cells 16 px, panel titles 18, page title 22, key figures 28 on a 32 px line, rows 36, captions 14.
 *
 * - The attribute is `data-reading-size`, never `data-reading`: that one already marks a figure
 *   that is still being read (the trader board), and the first-use hints wait while any is on screen.
 * - The values are tokens: `:root[data-reading-size="large"]` in styles/tokens.css re-points the
 *   `--ds-text-*`, `--ds-line-*`, `--ds-row*` and `--ds-text-table` tokens, so components pick it
 *   up without per-component CSS. This file only decides which size a window is in.
 * - A panel window (`?window=panel`) reads Large unless its user chose otherwise; the full
 *   workspace reads Standard unless chosen. Only an explicit choice is stored, in this window's
 *   `sessionStorage` (like the link channel: it survives a reload, is never inherited by another
 *   window), so "Open full workspace" in a panel that was never switched goes back to Standard.
 * - With row density: Large wins. Density chooses between 28 and 32 px rows at Standard; at Large
 *   every row is 36 px (header 32) and table numerals are 16 px in both densities, because a
 *   16 px cell does not fit a 28 px row.
 */
import type { Density } from "./density.ts";

export type ReadingSize = "standard" | "large";
export type WindowKind = "panel" | "full";

export const READING_SIZES: readonly ReadingSize[] = ["standard", "large"];
/** `sessionStorage` key of this window's explicit choice. */
export const READING_SIZE_SESSION_KEY = "eurogas.window.reading.v1";
/**
 * `sessionStorage` key of the `window.name` of the window that made the stored choice. A copy made
 * for a `window.open` child carries the opener's name here, which is how a copy is told from a
 * choice the reused panel made itself (`settleFreshReadingSize`).
 */
export const READING_SIZE_OWNER_KEY = "eurogas.window.reading.owner.v1";

/**
 * The URL parameter a pop-out is opened with, like the link channel's: some browsers copy the
 * opener's `sessionStorage` into a `window.open` child, which would hand the panel the opener's
 * explicit choice as its own. The parameter says "this window has not chosen yet" and is consumed
 * on load (`takeFreshReadingSize`).
 */
export const READING_SIZE_FRESH_PARAM = "reading";
const READING_SIZE_FRESH_VALUE = "fresh";

export function isReadingSize(value: unknown): value is ReadingSize {
  return value === "standard" || value === "large";
}

/** The size a window opens in when its user has not chosen: panel windows Large, the workspace Standard. */
export function defaultReadingSize(kind: WindowKind): ReadingSize {
  return kind === "panel" ? "large" : "standard";
}

/** The size in force: the explicit choice when there is one, else the window kind's default. */
export function resolveReadingSize(choice: unknown, kind: WindowKind): ReadingSize {
  return isReadingSize(choice) ? choice : defaultReadingSize(kind);
}

export function applyReadingSize(size: ReadingSize, root?: { dataset: DOMStringMap }): ReadingSize {
  const target = root ?? (typeof document !== "undefined" ? document.documentElement : undefined);
  if (target) target.dataset.readingSize = size;
  return size;
}

function session(storage?: Pick<Storage, "getItem" | "setItem"> | null): Pick<Storage, "getItem" | "setItem"> | null {
  if (storage !== undefined) return storage;
  try {
    return typeof window !== "undefined" ? (window.sessionStorage ?? null) : null;
  } catch {
    return null;
  }
}

/** This window's explicit choice, or null when it has not chosen. */
export function readStoredReadingSize(storage?: Pick<Storage, "getItem"> | null): ReadingSize | null {
  try {
    const stored = session(storage as Pick<Storage, "getItem" | "setItem"> | null | undefined)?.getItem(READING_SIZE_SESSION_KEY);
    return isReadingSize(stored) ? stored : null;
  } catch {
    return null;
  }
}

function ownName(): string {
  return typeof window !== "undefined" && typeof window.name === "string" ? window.name : "";
}

export function writeStoredReadingSize(
  size: ReadingSize,
  storage?: Pick<Storage, "setItem"> | null,
  windowName: string = ownName(),
): void {
  try {
    const target = session(storage as Pick<Storage, "getItem" | "setItem"> | null | undefined);
    target?.setItem(READING_SIZE_SESSION_KEY, size);
    target?.setItem(READING_SIZE_OWNER_KEY, windowName);
  } catch {
    // Storage disabled: the choice lasts until reload.
  }
}

/**
 * The height in pixels of a body row of a grid, for the one place that needs a number (row
 * windowing estimates how many rows fit). It repeats the tokens.css values; `tests/readingSize.test.ts`
 * keeps the two equal. A `compact` grid draws its rows at the header-row height.
 */
export function gridRowPx(grid: "compact" | "regular", density: Density, reading: ReadingSize): number {
  if (reading === "large") return grid === "compact" ? 32 : 36;
  const row = density === "compact" ? 28 : 32;
  const header = density === "compact" ? 24 : 28;
  return grid === "compact" ? header : row;
}

/** A px custom-property value ("36px") as a number, or null when it is not one. */
export function pxFromToken(value: string | null | undefined): number | null {
  const match = /^\s*(\d+(?:\.\d+)?)px\s*$/.exec(value ?? "");
  return match ? Number(match[1]) : null;
}

/** The search of a pop-out URL marked as a window that has not chosen a reading size. */
export function withFreshReadingSize(search: string): string {
  const params = new URLSearchParams(search);
  params.set(READING_SIZE_FRESH_PARAM, READING_SIZE_FRESH_VALUE);
  return params.toString();
}

/** Whether the address carries the fresh mark, and the search without it. */
export function takeFreshReadingSize(search: string): { fresh: boolean; search: string } {
  const params = new URLSearchParams(search);
  const fresh = params.get(READING_SIZE_FRESH_PARAM) === READING_SIZE_FRESH_VALUE;
  if (params.has(READING_SIZE_FRESH_PARAM)) params.delete(READING_SIZE_FRESH_PARAM);
  return { fresh, search: params.toString() };
}

/** Forget a choice this window inherited rather than made (and who made it). */
export function clearStoredReadingSize(storage?: Pick<Storage, "removeItem"> | null): void {
  try {
    const target = storage !== undefined ? storage : typeof window !== "undefined" ? window.sessionStorage : null;
    target?.removeItem(READING_SIZE_SESSION_KEY);
    target?.removeItem(READING_SIZE_OWNER_KEY);
  } catch {
    // Storage disabled: nothing was stored.
  }
}

/**
 * The window has loaded with the fresh mark: keep the stored choice only if this very window made
 * it. `window.open` with a name already in use reloads that panel, whose own choice must survive;
 * a new child may carry a copy of the opener's choice (and the opener's name as owner), which is
 * dropped. An empty owner or window name (a full window) never counts as a match. Returns the
 * choice that stands.
 */
export function settleFreshReadingSize(
  storage: Pick<Storage, "getItem" | "removeItem"> | null | undefined,
  windowName: string,
): ReadingSize | null {
  try {
    const owner = storage?.getItem(READING_SIZE_OWNER_KEY) ?? "";
    if (owner !== "" && owner === windowName) return readStoredReadingSize(storage);
  } catch {
    // Unreadable: treat the choice as inherited.
  }
  clearStoredReadingSize(storage);
  return null;
}
