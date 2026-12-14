/**
 * "Arrange panels" asked for from outside a screen (the command palette): the screen that owns
 * the panels reads the request when it is on screen, turns arrange mode on and clears it.
 */
import { create } from "zustand";

interface ArrangeRequestState {
  /** The screen id (`ScreenSpec.id`) asked to arrange its panels, or null. */
  pending: string | null;
  request: (screen: string) => void;
  clear: () => void;
}

export const useArrangeRequestStore = create<ArrangeRequestState>((set) => ({
  pending: null,
  request: (screen) => set({ pending: screen }),
  clear: () => set({ pending: null }),
}));
