import { create } from "zustand";

import { isPanelWindowSearch } from "../workspaceNavigation";
import {
  applyReadingSize,
  readStoredReadingSize,
  resolveReadingSize,
  settleFreshReadingSize,
  takeFreshReadingSize,
  writeStoredReadingSize,
  type ReadingSize,
  type WindowKind,
} from "@/app/model/readingSize";

/** The reading size in force in this window (app/model/readingSize.ts). */
interface ReadingSizeState {
  size: ReadingSize;
  /** The user's choice for this window: stored for the tab and applied. */
  setSize: (size: ReadingSize) => void;
  /** The window's kind changed (a panel opened the full workspace): follow its default unless chosen. */
  followWindowKind: (kind: WindowKind) => void;
}

function initialKind(): WindowKind {
  // A test's stub window may have no location: that is a full window.
  const search = typeof window === "undefined" ? "" : (window.location?.search ?? "");
  return isPanelWindowSearch(search) ? "panel" : "full";
}

/**
 * This window's own explicit choice. A pop-out is opened with a fresh mark in its URL: the
 * opener's `sessionStorage` copy (some browsers make one) is not this window's choice, so it is
 * dropped (unless this reused panel made it itself) and the mark consumed, as the link channel does (`app/host/multiWindow.ts`).
 */
function initialChoice(): ReadingSize | null {
  if (typeof window === "undefined") return null;
  try {
    const taken = takeFreshReadingSize(window.location?.search ?? "");
    if (taken.fresh) {
      const kept = settleFreshReadingSize(window.sessionStorage, window.name ?? "");
      window.history?.replaceState?.(
        window.history.state,
        "",
        `${window.location.pathname}${taken.search ? `?${taken.search}` : ""}${window.location.hash ?? ""}`,
      );
      return kept;
    }
  } catch {
    // An unreadable address: fall through to the stored choice.
  }
  return readStoredReadingSize();
}

export const useReadingSizeStore = create<ReadingSizeState>((set) => ({
  size: resolveReadingSize(initialChoice(), initialKind()),
  setSize: (size) => {
    writeStoredReadingSize(size);
    set({ size: applyReadingSize(size) });
  },
  followWindowKind: (kind) => {
    set({ size: applyReadingSize(resolveReadingSize(readStoredReadingSize(), kind)) });
  },
}));

/** Before the first render, so the window never flashes the wrong size. */
export function applyStoredReadingSize(): void {
  applyReadingSize(useReadingSizeStore.getState().size);
}
