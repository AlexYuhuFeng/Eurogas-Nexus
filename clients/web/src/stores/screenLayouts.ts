/**
 * Each screen's panel arrangement for the signed-in person (`app/workspace/panelLayout.ts`).
 *
 * The browser keeps a copy so a screen opens in its saved arrangement at once and offline
 * (`app/workspace/layoutStorage.ts`); the server keeps the person's copy in their preferences
 * (`screen_layouts`), which wins when the preferences are read at sign-in. A change is applied
 * and kept locally first, then sent after a short pause; one that never reaches the server is
 * sent again at the next sign-in. Presentation only: it grants nothing.
 *
 * Every entry belongs to the person who made it (`LocalLayouts.principal`) and is sent only while
 * that person's session is the live one; a change of identity cancels what was waiting. Writes
 * are sequenced per screen: one request in flight, and the newest value is sent after it settles,
 * so an older request can never finish last and overwrite a newer layout.
 */
import { create } from "zustand";

import { api, hasCsrfToken } from "../api/client.ts";
import { useApiStore } from "./api.ts";
import { useArrangeRequestStore } from "./arrangeRequest.ts";
import {
  SCREEN_LAYOUTS_STORAGE_KEY,
  emptyLocal,
  parseLocal,
  reconcile,
  serialiseLocal,
  withChange,
  withSynced,
  type LocalLayouts,
} from "../app/workspace/layoutStorage.ts";
import type { LayoutPayload } from "../app/workspace/panelLayout.ts";

function readLocal(): LocalLayouts {
  try {
    return typeof window === "undefined" ? emptyLocal() : parseLocal(window.localStorage.getItem(SCREEN_LAYOUTS_STORAGE_KEY));
  } catch {
    return emptyLocal();
  }
}

function writeLocal(local: LocalLayouts): void {
  try {
    window.localStorage.setItem(SCREEN_LAYOUTS_STORAGE_KEY, serialiseLocal(local));
  } catch {
    // Private window: the arrangement holds for this page and on the server.
  }
}

interface ScreenLayoutsState {
  local: LocalLayouts;
  /** A person's own change: applied now, kept on this device, sent to the server. */
  save: (screen: string, payload: LayoutPayload | null) => void;
  /** The preferences were read: the server's copy wins, a change it never got is sent again. */
  hydrate: (principalId: string, server: unknown) => void;
}

const currentPrincipal = (): string | null => useApiStore.getState().currentUser?.principal_id ?? null;

const timers = new Map<string, ReturnType<typeof setTimeout>>();
const inFlight = new Set<string>();

export const useScreenLayoutStore = create<ScreenLayoutsState>((set, get) => {
  /** Send a screen's newest unsent value, if its owner is the signed-in person. */
  const send = (screen: string): void => {
    const { local } = get();
    const entry = local.screens[screen];
    if (!entry?.dirty || !hasCsrfToken()) return;
    if (!local.principal || local.principal !== currentPrincipal()) return;
    if (inFlight.has(screen)) return; // sent again when the one in flight settles
    inFlight.add(screen);
    const owner = local.principal;
    const payload = entry.payload;
    void api
      .saveMyPreferences({ screen_layouts: { [screen]: payload } })
      .then(() => {
        const now = get().local;
        if (now.principal !== owner) return;
        const next = withSynced(now, screen, payload);
        if (next !== now) {
          writeLocal(next);
          set({ local: next });
        }
      })
      .catch((error: unknown) => {
        // A refusal the server will give again (validation, permission: 4xx but not 429/408) is
        // not sent again: the entry stops being "unsent", and the next sign-in takes the server's
        // copy. A throttle, a timeout or a lost connection leaves it unsent for the next sign-in.
        const status = (error as { status?: unknown } | null)?.status;
        if (typeof status !== "number" || status < 400 || status >= 500 || status === 429 || status === 408) return;
        const now = get().local;
        if (now.principal !== owner) return;
        const next = withSynced(now, screen, payload);
        if (next !== now) {
          writeLocal(next);
          set({ local: next });
        }
      })
      .finally(() => {
        inFlight.delete(screen);
        const now = get().local;
        const entry = now.screens[screen];
        // Whoever is signed in now: their unsent value goes next (it may have been kept while
        // this request, possibly another person's, was on its way). The value that just failed
        // is not retried in a loop; the next sign-in sends it again.
        const failedAgain = now.principal === owner && JSON.stringify(entry?.payload) === JSON.stringify(payload);
        if (entry?.dirty && now.principal === currentPrincipal() && !failedAgain) send(screen);
      });
  };
  const cancelAll = () => {
    for (const timer of timers.values()) clearTimeout(timer);
    timers.clear();
  };
  const schedule = (screen: string, wait: number) => {
    clearTimeout(timers.get(screen));
    timers.set(screen, setTimeout(() => send(screen), wait));
  };
  // A different person (or none) is signed in: nothing waiting for the last one is sent, and a
  // request for arrange mode made for them is not left for the next.
  let lastPrincipal = currentPrincipal();
  useApiStore.subscribe(() => {
    const now = currentPrincipal();
    if (now === lastPrincipal) return;
    lastPrincipal = now;
    cancelAll();
    useArrangeRequestStore.getState().clear();
  });
  return {
    local: readLocal(),
    save: (screen, payload) => {
      const principal = currentPrincipal();
      // The record is one person's: another person's is never built on.
      const base = get().local.principal === principal ? get().local : { principal, screens: {} };
      const next = withChange(base, screen, payload);
      writeLocal(next);
      set({ local: next });
      schedule(screen, 600);
    },
    hydrate: (principalId, server) => {
      cancelAll();
      const { local, push } = reconcile(get().local, principalId, server);
      writeLocal(local);
      set({ local });
      for (const screen of Object.keys(push)) schedule(screen, 0);
    },
  };
});
