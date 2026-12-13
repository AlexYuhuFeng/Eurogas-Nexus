import { useEffect, useState } from "react";

import { getWindowInstanceId } from "@/app/host/multiWindow";
import { announceFullWindow, browserPresenceEnv, watchFullWindows } from "@/app/host/windowPresence";
import { ShellTicker } from "@/components/ShellTicker";
import type { WorkspacePageId } from "@/workspaceNavigation";

type Translate = (key: string, options?: Record<string, unknown>) => string;

/**
 * Renders nothing: a full workspace window mounts this so panel windows know it is open
 * (app/host/windowPresence.ts). It subscribes to no store, so the shell does not re-render for it.
 */
export function FullWindowPresence() {
  useEffect(() => announceFullWindow(browserPresenceEnv(getWindowInstanceId())), []);
  return null;
}

/**
 * Whether a full workspace window is on this window's screen (or may be: see `sameScreen`).
 * Until the first answer it is "yes", so a panel never flashes a strip it is about to hide.
 */
export function useFullWindowOnThisScreen(): boolean {
  const [present, setPresent] = useState(true);
  useEffect(() => watchFullWindows(browserPresenceEnv(getWindowInstanceId()), setPresent), []);
  return present;
}

/**
 * The panel window's urgent line: the situation strip in its urgent state only, one 28 px line under
 * the header, and only on a screen with no full workspace window (whose own strip already says it).
 * This leaf owns the presence state and, when it shows, the strip's reads; the shell owns neither.
 * Quiet and hidden strips render nothing, so a calm day costs no height.
 */
export function PanelUrgentLine({
  language,
  t,
  openWorkspace,
}: {
  language: string;
  t: Translate;
  openWorkspace: (page: WorkspacePageId, task?: string) => void;
}) {
  const fullWindowHere = useFullWindowOnThisScreen();
  if (fullWindowHere) return null;
  return <ShellTicker urgentOnly language={language} t={t} openWorkspace={openWorkspace} />;
}
