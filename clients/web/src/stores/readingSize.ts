import { create } from "zustand";

import { isPanelWindowSearch } from "../workspaceNavigation";
import {
  applyReadingSize,
  readStoredReadingSize,
  resolveReadingSize,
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

export const useReadingSizeStore = create<ReadingSizeState>((set) => ({
  size: resolveReadingSize(typeof window === "undefined" ? null : readStoredReadingSize(), initialKind()),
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
