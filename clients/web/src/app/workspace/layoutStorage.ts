/**
 * Where a person's panel arrangements are kept, and which copy wins (pure; the store applies it).
 *
 * Two copies exist per screen: the browser's own (read at once on load and when offline) and the
 * server's, in the person's preferences (`personal.screen_layouts`, so the arrangement follows
 * them to another device). The browser's copy remembers whether its last change reached the
 * server (`dirty`). On sign-in:
 *
 * - a change that never reached the server is kept and sent again;
 * - otherwise the server's copy wins, including "nothing saved" (a reset on another device);
 * - a server value this app cannot read (a newer shape) leaves the browser's copy alone.
 *
 * A record kept for another person on this browser is discarded, never shown to this one.
 */
import { LAYOUT_VERSION, LEGACY_LAYOUT_VERSION, type LayoutPayload } from "./panelLayout.ts";

export const SCREEN_LAYOUTS_STORAGE_KEY = "egn.screen_layouts";

export interface LocalScreen {
  /** `null`: the built-in arrangement. */
  payload: LayoutPayload | null;
  /** The last change has not reached the server. */
  dirty: boolean;
}

export interface LocalLayouts {
  principal: string | null;
  screens: Record<string, LocalScreen>;
}

export const emptyLocal = (): LocalLayouts => ({ principal: null, screens: {} });

/** Whether a value has the stored shape this app reads. */
export function isReadablePayload(value: unknown): value is LayoutPayload {
  if (!value || typeof value !== "object") return false;
  const item = value as { v?: unknown; panels?: unknown };
  const bag = value as { variants?: unknown };
  if (item.v === LEGACY_LAYOUT_VERSION) return Array.isArray(item.panels);
  return item.v === LAYOUT_VERSION && Boolean(bag.variants) && typeof bag.variants === "object" && !Array.isArray(bag.variants);
}

export function parseLocal(raw: string | null | undefined): LocalLayouts {
  if (!raw) return emptyLocal();
  try {
    const value = JSON.parse(raw) as { principal?: unknown; screens?: unknown };
    if (!value || typeof value !== "object" || !value.screens || typeof value.screens !== "object") return emptyLocal();
    const screens: Record<string, LocalScreen> = {};
    for (const [screen, entry] of Object.entries(value.screens as Record<string, unknown>)) {
      if (!entry || typeof entry !== "object") continue;
      const item = entry as { payload?: unknown; dirty?: unknown };
      const payload = item.payload === null ? null : isReadablePayload(item.payload) ? item.payload : undefined;
      if (payload === undefined) continue;
      screens[screen] = { payload, dirty: item.dirty === true };
    }
    return { principal: typeof value.principal === "string" ? value.principal : null, screens };
  } catch {
    return emptyLocal();
  }
}

export const serialiseLocal = (local: LocalLayouts): string => JSON.stringify(local);

/** A change made on this device (kept at once; sent to the server next). */
export function withChange(local: LocalLayouts, screen: string, payload: LayoutPayload | null): LocalLayouts {
  return { ...local, screens: { ...local.screens, [screen]: { payload, dirty: true } } };
}

/** The server has the change. */
export function withSynced(local: LocalLayouts, screen: string, payload: LayoutPayload | null): LocalLayouts {
  const current = local.screens[screen];
  // A newer change made while this one was on its way stays dirty.
  if (!current || JSON.stringify(current.payload) !== JSON.stringify(payload)) return local;
  return { ...local, screens: { ...local.screens, [screen]: { payload, dirty: false } } };
}

export interface Reconciled {
  local: LocalLayouts;
  /** What to send to the server again (a change that never reached it). */
  push: Record<string, LayoutPayload | null>;
}

/**
 * `server` is the person's `personal.screen_layouts` from a read that succeeded (an absent key
 * is "nothing saved"); a failed read never gets here.
 */
export function reconcile(local: LocalLayouts, principal: string, server: unknown): Reconciled {
  // A record with no owner yet was made before the first read of the preferences: this person's.
  const mine = local.principal === principal || local.principal === null ? local : { principal, screens: {} as Record<string, LocalScreen> };
  const remote = server && typeof server === "object" ? (server as Record<string, unknown>) : {};
  const screens: Record<string, LocalScreen> = {};
  const push: Record<string, LayoutPayload | null> = {};
  for (const screen of new Set([...Object.keys(mine.screens), ...Object.keys(remote)])) {
    const own = mine.screens[screen];
    if (own?.dirty) {
      screens[screen] = own;
      push[screen] = own.payload;
    } else if (screen in remote && isReadablePayload(remote[screen])) {
      screens[screen] = { payload: remote[screen] as LayoutPayload, dirty: false };
    } else if (screen in remote) {
      // Written by a newer app: not readable here, so this device's copy stands.
      if (own) screens[screen] = own;
    } else {
      screens[screen] = { payload: null, dirty: false };
    }
  }
  return { local: { principal, screens }, push };
}
