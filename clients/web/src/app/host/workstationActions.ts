/**
 * The user-facing workstation actions (pop-out, multi-monitor layout, link channel),
 * shared by the top bar and the command palette so both do exactly the same thing.
 *
 * Every function here must be called straight from a user gesture (a click or key press handler):
 * `window.open` is blocked by the browser otherwise. Each one answers with a short message key so
 * the caller can say what happened; none of them throws.
 */
import type { WorkspacePageId } from "../../workspaceNavigation.ts";
import { pageTaskFromLocation } from "../navigation/modeNavigation.ts";
import {
  UNLINKED_CHANNEL,
  getWindowChannel,
  openWorkstationProfile,
  openWorkstationWindow,
  setWindowChannel,
  type WindowChannel,
} from "./multiWindow.ts";

/** The profile "Open multi-monitor desk layout" opens: the market board plus the network map. */
export const MULTI_MONITOR_PROFILE = "market-monitor" as const;

export interface ActionNotice {
  readonly key: string;
  readonly options?: Record<string, unknown>;
}

/**
 * The task a pop-out of this page opens: the URL's own task, else the page's resolved task (the
 * Market board, not "whatever the default is"). Pages with no tasks open with none.
 */
export function popOutTaskFor(page: WorkspacePageId, search: string): string | null {
  return new URLSearchParams(search).get("task") ?? pageTaskFromLocation(page, search) ?? null;
}

/** Open the current workspace and task as a panel window. */
export async function popOutWorkspace(page: WorkspacePageId): Promise<ActionNotice | null> {
  const task = typeof window === "undefined" ? null : popOutTaskFor(page, window.location.search);
  const result = await openWorkstationWindow(page, task);
  if (result.outcome === "opened") return null;
  return { key: result.outcome === "blocked" ? "window.popup_blocked" : "window.pop_out_unavailable" };
}

/** Open the supporting windows of the multi-monitor desk layout. */
export async function openMultiMonitorLayout(): Promise<ActionNotice> {
  const result = await openWorkstationProfile(MULTI_MONITOR_PROFILE);
  if (result.opened === 0) {
    return { key: result.blocked > 0 ? "window.popup_blocked" : "window.pop_out_unavailable" };
  }
  if (result.blocked > 0) {
    return { key: "window.layout_partial", options: { opened: result.opened, requested: result.requested } };
  }
  return { key: "window.layout_opened", options: { count: result.opened } };
}

/** Link this window to a channel (or unlink it); answers what the window now does. */
export function linkWindowToChannel(channel: WindowChannel): ActionNotice {
  setWindowChannel(channel);
  const now = getWindowChannel();
  return now === UNLINKED_CHANNEL
    ? { key: "window.unlinked_notice" }
    : { key: "window.channel_notice", options: { channel: now } };
}
