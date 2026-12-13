/**
 * The customisable workspace's layout model: pure functions, no React, no storage.
 *
 * A screen declares its panels (a `ScreenSpec`: stable ids, a default order and size, and the
 * smallest and largest each panel may take on a 12-column grid). A person's arrangement is a
 * `PanelLayout`: every declared panel exactly once, in reading order, each with a size in grid
 * spans and a hidden flag. The grid places panels by flow (no dense packing), so the reading
 * order, the keyboard focus order and the visual order are one and the same.
 *
 * Nothing here is financial: a layout is presentation only, it grants nothing and changes no
 * figure. Layouts are saved per person (`stores/screenLayouts.ts`; the server validates them
 * again against its own panel registry, which a contract test keeps equal to the declarations in this app).
 *
 * To adopt this on another screen: declare its panels in a `ScreenSpec`, render each panel in a
 * `PanelGrid` (components/workspace), and keep the screen's own fixed layout as the default.
 */

/** The version of the stored shape. A newer shape than this is not read (the default stands). */
export const LAYOUT_VERSION = 2;

/** The version before arrangements were kept per window variant; still read, never written. */
export const LEGACY_LAYOUT_VERSION = 1;

/** The key a window variant is kept under (the screen's built-in board, no variant, is "wide"). */
export const variantKey = (variant?: string | null): string => variant ?? "wide";

/** `[min, max, default]` of a panel's span on one axis. */
export type SpanRange = readonly [min: number, max: number, preferred: number];

export interface PanelSpec {
  /** Stable id: a panel's `data-*-panel` value. Never reused for another panel. */
  readonly id: string;
  readonly cols: SpanRange;
  readonly rows: SpanRange;
  /** Not shown until the person adds it. */
  readonly hiddenByDefault?: boolean;
}

/** A named variant of the built-in arrangement (the narrower desktop shows fewer panels). */
export interface LayoutVariant {
  readonly order?: readonly string[];
  readonly hidden?: readonly string[];
  readonly sizes?: Readonly<Record<string, readonly [cols: number, rows: number]>>;
}

export interface ScreenSpec {
  readonly id: string;
  readonly columns: number;
  /** In the built-in reading order. */
  readonly panels: readonly PanelSpec[];
  readonly variants?: Readonly<Record<string, LayoutVariant>>;
}

export interface PanelEntry {
  readonly id: string;
  readonly cols: number;
  readonly rows: number;
  readonly hidden: boolean;
}

export type PanelLayout = readonly PanelEntry[];

/** The stored shape (what the browser keeps and the preferences API carries). */
export interface PanelRecord { id: string; c: number; r: number; h?: 1 }

/**
 * Version 2 keeps one arrangement per window variant (`wide`, `desk`) under the screen's key, so
 * what a person does on the narrower desktop never becomes their choice on the wide one (the
 * variants differ in order, sizes and which panels are shown). Version 1 held one list for both
 * and is still read, as the arrangement of every variant, until the next change rewrites it.
 */
export interface LayoutPayload {
  readonly v: number;
  readonly variants?: Readonly<Record<string, PanelRecord[]>>;
  readonly panels?: PanelRecord[];
}

/** Where the grid puts a visible panel (1-based lines). */
export interface Placement {
  readonly id: string;
  readonly col: number;
  readonly row: number;
  readonly cols: number;
  readonly rows: number;
}

const clamp = (value: number, [min, max]: SpanRange): number => Math.min(max, Math.max(min, Math.round(value)));

function specOf(spec: ScreenSpec, id: string): PanelSpec | undefined {
  return spec.panels.find((panel) => panel.id === id);
}

function sized(panel: PanelSpec, columns: number, variant: LayoutVariant | undefined): PanelEntry {
  const size = variant?.sizes?.[panel.id];
  const cols = Math.min(columns, clamp(size ? size[0] : panel.cols[2], panel.cols));
  const rows = clamp(size ? size[1] : panel.rows[2], panel.rows);
  const hidden = variant?.hidden ? variant.hidden.includes(panel.id) : Boolean(panel.hiddenByDefault);
  return { id: panel.id, cols, rows, hidden };
}

/** The built-in arrangement (of a variant, when the screen has one for this window). */
export function defaultLayout(spec: ScreenSpec, variant?: string | null): PanelLayout {
  const chosen = variant ? spec.variants?.[variant] : undefined;
  const order = chosen?.order ?? spec.panels.map((panel) => panel.id);
  const known = order.filter((id, index) => specOf(spec, id) && order.indexOf(id) === index);
  const rest = spec.panels.map((panel) => panel.id).filter((id) => !known.includes(id));
  return [...known, ...rest].map((id) => sized(specOf(spec, id)!, spec.columns, chosen));
}

function sameLayout(a: PanelLayout, b: PanelLayout): boolean {
  return a.length === b.length && a.every((entry, i) => entry.id === b[i].id && entry.cols === b[i].cols && entry.rows === b[i].rows && entry.hidden === b[i].hidden);
}

/** Whether a layout is the built-in one (a default arrangement is never stored). */
export function isDefaultLayout(spec: ScreenSpec, layout: PanelLayout, variant?: string | null): boolean {
  return sameLayout(layout, defaultLayout(spec, variant));
}

/**
 * Read a stored value for a screen as it stands now. Anything unreadable gives the built-in
 * arrangement. Panels the screen no longer declares are dropped, sizes are clamped to the
 * limits of today's spec, and a panel the saved value does not know (added since it was saved)
 * is placed after the panel that precedes it in the built-in order, as the built-in says
 * (hidden if the built-in hides it).
 */
function recordsFor(saved: unknown, variant?: string | null): unknown[] | null {
  const payload = saved as { v?: unknown; panels?: unknown; variants?: unknown };
  if (payload.v === LEGACY_LAYOUT_VERSION) return Array.isArray(payload.panels) ? payload.panels : null;
  if (payload.v !== LAYOUT_VERSION || !payload.variants || typeof payload.variants !== "object") return null;
  const own = (payload.variants as Record<string, unknown>)[variantKey(variant)];
  return Array.isArray(own) ? own : null;
}

export function applySaved(spec: ScreenSpec, saved: unknown, variant?: string | null): PanelLayout {
  const builtIn = defaultLayout(spec, variant);
  if (!saved || typeof saved !== "object") return builtIn;
  const records = recordsFor(saved, variant);
  if (!records) return builtIn;
  const seen = new Set<string>();
  const kept: PanelEntry[] = [];
  for (const raw of records.slice(0, 64)) {
    if (!raw || typeof raw !== "object") continue;
    const item = raw as { id?: unknown; c?: unknown; r?: unknown; h?: unknown };
    if (typeof item.id !== "string" || seen.has(item.id)) continue;
    const panel = specOf(spec, item.id);
    if (!panel) continue;
    seen.add(item.id);
    kept.push({
      id: panel.id,
      cols: Math.min(spec.columns, clamp(typeof item.c === "number" && Number.isFinite(item.c) ? item.c : panel.cols[2], panel.cols)),
      rows: clamp(typeof item.r === "number" && Number.isFinite(item.r) ? item.r : panel.rows[2], panel.rows),
      hidden: item.h === 1,
    });
  }
  if (kept.length === 0) return builtIn;
  // Panels added to the screen since this was saved: after their built-in predecessor.
  for (let index = 0; index < builtIn.length; index += 1) {
    const entry = builtIn[index];
    if (seen.has(entry.id)) continue;
    let at = 0;
    for (let back = index - 1; back >= 0; back -= 1) {
      const found = kept.findIndex((item) => item.id === builtIn[back].id);
      if (found >= 0) {
        at = found + 1;
        break;
      }
    }
    kept.splice(at, 0, entry);
    seen.add(entry.id);
  }
  return kept;
}

/**
 * The value to store for a change made in one window variant: that variant's arrangement is set
 * (or dropped, when it is the built-in one) and every other variant's is kept as `previous` had
 * it. `null` when no variant differs from its built-in arrangement.
 */
export function toPayload(spec: ScreenSpec, layout: PanelLayout, variant?: string | null, previous?: unknown): LayoutPayload | null {
  const variants: Record<string, PanelRecord[]> = {};
  const before = previous && typeof previous === "object" ? (previous as { v?: unknown; panels?: unknown; variants?: unknown }) : null;
  if (before?.v === LEGACY_LAYOUT_VERSION && Array.isArray(before.panels)) {
    for (const key of ["wide", ...Object.keys(spec.variants ?? {})]) variants[key] = before.panels as PanelRecord[];
  } else if (before?.v === LAYOUT_VERSION && before.variants && typeof before.variants === "object") {
    for (const [key, list] of Object.entries(before.variants as Record<string, unknown>)) if (Array.isArray(list)) variants[key] = list as PanelRecord[];
  }
  if (isDefaultLayout(spec, layout, variant)) delete variants[variantKey(variant)];
  else {
    variants[variantKey(variant)] = layout.map((entry) => (entry.hidden ? { id: entry.id, c: entry.cols, r: entry.rows, h: 1 as const } : { id: entry.id, c: entry.cols, r: entry.rows }));
  }
  return Object.keys(variants).length === 0 ? null : { v: LAYOUT_VERSION, variants };
}

export const visiblePanels = (layout: PanelLayout): PanelEntry[] => layout.filter((entry) => !entry.hidden);
export const hiddenPanels = (layout: PanelLayout): PanelEntry[] => layout.filter((entry) => entry.hidden);

/**
 * Where the grid's automatic placement (rows first, no dense packing) puts each visible panel.
 * Mirrors the browser's algorithm so a keyboard move can say where a panel landed and "up" and
 * "down" can find the panel above or below.
 */
export function placePanels(layout: PanelLayout, columns: number): Placement[] {
  const taken = new Set<string>();
  const free = (row: number, col: number, cols: number, rows: number) => {
    for (let r = row; r < row + rows; r += 1) for (let c = col; c < col + cols; c += 1) if (taken.has(`${r}:${c}`)) return false;
    return true;
  };
  const out: Placement[] = [];
  let row = 1;
  let col = 1;
  for (const entry of visiblePanels(layout)) {
    const cols = Math.min(entry.cols, columns);
    for (;;) {
      if (col + cols - 1 > columns) {
        row += 1;
        col = 1;
        continue;
      }
      if (free(row, col, cols, entry.rows)) break;
      col += 1;
    }
    for (let r = row; r < row + entry.rows; r += 1) for (let c = col; c < col + cols; c += 1) taken.add(`${r}:${c}`);
    out.push({ id: entry.id, col, row, cols, rows: entry.rows });
  }
  return out;
}

function replace(layout: PanelLayout, id: string, change: Partial<PanelEntry>): PanelLayout {
  return layout.map((entry) => (entry.id === id ? { ...entry, ...change } : entry));
}

function relocate(layout: PanelLayout, id: string, to: (without: PanelEntry[]) => number): PanelLayout {
  const entry = layout.find((item) => item.id === id);
  if (!entry) return layout;
  const without = layout.filter((item) => item.id !== id);
  const at = Math.max(0, Math.min(without.length, to(without)));
  return [...without.slice(0, at), entry, ...without.slice(at)];
}

/** One place earlier among the panels shown (hidden panels keep their place in the order). */
export function moveEarlier(layout: PanelLayout, id: string): PanelLayout {
  const shown = visiblePanels(layout);
  const at = shown.findIndex((entry) => entry.id === id);
  if (at <= 0) return layout;
  const before = shown[at - 1].id;
  return relocate(layout, id, (without) => without.findIndex((entry) => entry.id === before));
}

/** One place later among the panels shown. */
export function moveLater(layout: PanelLayout, id: string): PanelLayout {
  const shown = visiblePanels(layout);
  const at = shown.findIndex((entry) => entry.id === id);
  if (at < 0 || at >= shown.length - 1) return layout;
  const after = shown[at + 1].id;
  return relocate(layout, id, (without) => without.findIndex((entry) => entry.id === after) + 1);
}

const overlapsColumns = (a: Placement, b: Placement) => a.col < b.col + b.cols && b.col < a.col + a.cols;

/** Above the nearest panel that sits over it (a row up). Unchanged at the top. */
export function moveUp(layout: PanelLayout, id: string, columns: number): PanelLayout {
  const placed = placePanels(layout, columns);
  const me = placed.find((item) => item.id === id);
  if (!me) return layout;
  const above = placed.filter((item) => item.id !== id && item.row < me.row && overlapsColumns(item, me));
  if (above.length === 0) return layout;
  const row = Math.max(...above.map((item) => item.row));
  const first = layout.findIndex((entry) => above.some((item) => item.row === row && item.id === entry.id));
  return relocate(layout, id, (without) => without.findIndex((entry) => entry.id === layout[first].id));
}

/** Below the nearest panel under it (a row down). Unchanged at the bottom. */
export function moveDown(layout: PanelLayout, id: string, columns: number): PanelLayout {
  const placed = placePanels(layout, columns);
  const me = placed.find((item) => item.id === id);
  if (!me) return layout;
  const below = placed.filter((item) => item.id !== id && item.row >= me.row + me.rows && overlapsColumns(item, me));
  if (below.length === 0) return layout;
  const row = Math.min(...below.map((item) => item.row));
  const sameRow = below.filter((item) => item.row === row).map((item) => item.id);
  const last = Math.max(...sameRow.map((item) => layout.findIndex((entry) => entry.id === item)));
  const anchor = layout[last].id;
  return relocate(layout, id, (without) => without.findIndex((entry) => entry.id === anchor) + 1);
}

/** Drag and drop: the panel takes the place of the one it is dropped on. */
export function moveTo(layout: PanelLayout, id: string, targetId: string): PanelLayout {
  if (id === targetId) return layout;
  const from = layout.findIndex((entry) => entry.id === id);
  const to = layout.findIndex((entry) => entry.id === targetId);
  if (from < 0 || to < 0) return layout;
  return relocate(layout, id, () => to);
}

/** Grow or shrink a panel by whole spans, within its limits (a step that cannot be taken is none). */
export function resize(spec: ScreenSpec, layout: PanelLayout, id: string, dCols: number, dRows: number): PanelLayout {
  const panel = specOf(spec, id);
  const entry = layout.find((item) => item.id === id);
  if (!panel || !entry) return layout;
  const cols = Math.min(spec.columns, clamp(entry.cols + dCols, panel.cols));
  const rows = clamp(entry.rows + dRows, panel.rows);
  return cols === entry.cols && rows === entry.rows ? layout : replace(layout, id, { cols, rows });
}

export function hidePanel(layout: PanelLayout, id: string): PanelLayout {
  return layout.some((entry) => entry.id === id && !entry.hidden) ? replace(layout, id, { hidden: true }) : layout;
}

/** Show a hidden panel again, where it stands in the order. */
export function showPanel(layout: PanelLayout, id: string): PanelLayout {
  return layout.some((entry) => entry.id === id && entry.hidden) ? replace(layout, id, { hidden: false }) : layout;
}

/** Whether a step can be taken (the controls disable themselves at a limit). */
export function canResize(spec: ScreenSpec, layout: PanelLayout, id: string, dCols: number, dRows: number): boolean {
  return resize(spec, layout, id, dCols, dRows) !== layout;
}
