/**
 * Panel mode of the shell (a pop-out on a second monitor: the workspace task, no shell chrome).
 *
 * The one thing that makes a window a panel is `?window=panel` in its URL (`isPanelWindowSearch`).
 * It survives a reload because it is in the address, and in-window navigation because the shell's
 * own URL writers carry the search (`workspaceTaskSearch`). A few in-page links are written from
 * scratch (`?workspace=research&task=...`); for those, a window that was seen in panel mode keeps
 * the flag by re-adding it to the address (`restorePanelFlag`). The latch lives in memory only: a
 * reload of an ordinary URL starts an ordinary window, and the main window, which never carries
 * the flag, is never touched.
 */
import { isPanelWindowSearch, panelWindowSearch } from "../../workspaceNavigation.ts";

let latched = false;

/**
 * The search a panel window should show after a navigation: the same search with the flag
 * restored when this window is a panel (flagged now, or latched earlier), otherwise unchanged.
 */
export function panelAwareSearch(search: string, panelLatched: boolean): string {
  if (isPanelWindowSearch(search) || !panelLatched) return search;
  return panelWindowSearch(search, true);
}

/** Whether this window is in panel mode; seeing the flag latches it for the window's lifetime. */
export function isPanelWindow(): boolean {
  if (typeof window === "undefined") return false;
  const flagged = isPanelWindowSearch(window.location.search);
  if (flagged) latched = true;
  return flagged;
}

/**
 * Put the panel flag back on the address when a from-scratch link dropped it. Returns whether the
 * address was rewritten (only the URL changes; nothing mounts).
 */
export function restorePanelFlag(): boolean {
  if (typeof window === "undefined") return false;
  if (isPanelWindowSearch(window.location.search)) {
    latched = true;
    return false;
  }
  if (!latched) return false;
  const next = panelAwareSearch(window.location.search, true);
  window.history.replaceState(
    window.history.state,
    "",
    `${window.location.pathname}?${next}${window.location.hash}`,
  );
  return true;
}

/**
 * "Open full workspace": this window stops being a panel. Plain navigation in the same window
 * (a new history entry without the flag); the caller re-renders the shell.
 */
export function leavePanelMode(): void {
  if (typeof window === "undefined") return;
  latched = false;
  const next = panelWindowSearch(window.location.search, false);
  window.history.pushState(
    window.history.state,
    "",
    `${window.location.pathname}${next ? `?${next}` : ""}${window.location.hash}`,
  );
}

/** Tests only: forget the latch. */
export function resetPanelLatch(): void {
  latched = false;
}
