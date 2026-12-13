/**
 * Each screen's panel arrangement for the signed-in person (`app/workspace/panelLayout.ts`).
 *
 * The browser keeps a copy so a screen opens in its saved arrangement at once and offline
 * (`app/workspace/layoutStorage.ts`); the server keeps the person's copy in their preferences
 * (`screen_layouts`), which wins when the preferences are read at sign-in. A change is applied
 * and kept locally first, then sent after a short pause; one that never reaches the server is
 * sent again at the next sign-in. Presentation only: it grants nothing.
 */
import { create } from "zustand";

import { api, hasCsrfToken } from "../api/client.ts";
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

const timers = new Map<string, ReturnType<typeof setTimeout>>();

export const useScreenLayoutStore = create<ScreenLayoutsState>((set, get) => {
  const send = (screen: string) => {
    const entry = get().local.screens[screen];
    if (!entry?.dirty || !hasCsrfToken()) return;
    const payload = entry.payload;
    void api
      .saveMyPreferences({ screen_layouts: { [screen]: payload } })
      .then(() => {
        const next = withSynced(get().local, screen, payload);
        writeLocal(next);
        set({ local: next });
      })
      .catch(() => undefined);
  };
  const schedule = (screen: string, wait: number) => {
    clearTimeout(timers.get(screen));
    timers.set(screen, setTimeout(() => send(screen), wait));
  };
  return {
    local: readLocal(),
    save: (screen, payload) => {
      const next = withChange(get().local, screen, payload);
      writeLocal(next);
      set({ local: next });
      schedule(screen, 600);
    },
    hydrate: (principalId, server) => {
      const { local, push } = reconcile(get().local, principalId, server);
      writeLocal(local);
      set({ local });
      for (const screen of Object.keys(push)) schedule(screen, 0);
    },
  };
});
