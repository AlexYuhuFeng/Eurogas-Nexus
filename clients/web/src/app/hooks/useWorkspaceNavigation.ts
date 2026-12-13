import { useEffect, useState } from "react";
import {
  defaultWorkspacePageForPrimary,
  primaryWorkspaceForPage,
  type PrimaryWorkspace,
  type PrimaryWorkspaceId,
} from "@/app/navigation/productNavigation";
import { leavePanelMode, restorePanelFlag } from "@/app/host/panelWindow";
import { useApiStore } from "@/stores/api";
import { credentialFreeEntryUrl, shouldScrubEntryUrl } from "@/stores/authGate";
import { isIdentityGateOpen } from "@/stores/workspaceLoading";
import { startPlaceAddress } from "@/app/navigation/workspacePlaces";
import {
  modeLanding,
  modeLocationFromSearch,
  redirectSearch,
  type ModeId,
} from "@/app/navigation/modeNavigation";
import {
  coerceWorkspacePageId,
  DEFAULT_WORKSPACE_PAGE_ID,
  workspaceTaskSearch,
  type WorkspacePageId,
} from "@/workspaceNavigation";

/**
 * Rewrite an old address in place (WF-05): an old area (`?workspace=decision`) or a mode
 * (`?workspace=book&task=limits`, `?mode=deals`) becomes the page address it now lands on, so
 * Back, a refresh and a copied link all name one location. Only the URL changes; nothing mounts.
 */
export function applyAddressRedirect(): boolean {
  if (typeof window === "undefined") return false;
  // A panel window stays a panel when an in-page link was written without the flag.
  const restored = restorePanelFlag();
  const next = redirectSearch(window.location.search);
  if (next === null) return restored;
  window.history.replaceState(
    window.history.state,
    "",
    `${window.location.pathname}${next ? `?${next}` : ""}${window.location.hash}`,
  );
  return true;
}

/**
 * Resolve the requested workspace from the URL. The gate is deliberately inside this function:
 * while identity is unresolved or denied, a deep link cannot select a workspace, so no protected
 * panel can mount from `?workspace=`.
 *
 * An explicit `?workspace=` always wins. When the URL names no page, the person's start page
 * does (`CurrentUserDTO.workspace`: their own choice, else their job's default, else the Board,
 * resolved on the server from its one landing table), and only before the identity arrives does
 * the declared default (`DEFAULT_WORKSPACE_PAGE_ID`) stand. A view remembered inside a page (the
 * market's) never decides where a person lands.
 */
export function workspaceFromLocation(): WorkspacePageId {
  if (typeof window === "undefined") return DEFAULT_WORKSPACE_PAGE_ID;
  applyAddressRedirect();
  if (!isIdentityGateOpen(useApiStore.getState().authState)) return DEFAULT_WORKSPACE_PAGE_ID;
  const requestedWorkspace = new URLSearchParams(window.location.search).get("workspace");
  if (requestedWorkspace === null) {
    const start = startPlaceAddress(useApiStore.getState().currentUser);
    if (start) {
      const params = new URLSearchParams(window.location.search);
      // The start page's address goes into the URL, so Back, a refresh and a copied link name it.
      if (!params.get("task")) {
        params.set("workspace", start.page);
        if (start.task) params.set("task", start.task);
        else params.delete("task");
        window.history.replaceState(window.history.state, "", `${window.location.pathname}?${params}${window.location.hash}`);
      }
      return start.page;
    }
  }
  return coerceWorkspacePageId(requestedWorkspace, DEFAULT_WORKSPACE_PAGE_ID);
}

export function useWorkspaceNavigation() {
  const authState = useApiStore((state) => state.authState);
  const authErrorKey = useApiStore((state) => state.authErrorKey);
  const authNoticeKey = useApiStore((state) => state.authNoticeKey);
  const [activeWorkspace, setActiveWorkspace] = useState<WorkspacePageId>(
    () => workspaceFromLocation(),
  );
  const [locationRevision, setLocationRevision] = useState(0);
  const activePrimaryWorkspace: PrimaryWorkspace = primaryWorkspaceForPage(activeWorkspace);
  // The mode the user is in, derived from where they are (null on a utility page).
  const activeMode: ModeId | null =
    typeof window === "undefined"
      ? null
      : modeLocationFromSearch(activeWorkspace, window.location.search)?.mode.id ?? null;

  // A deep link is honoured as soon as (and only when) the session is confirmed.
  useEffect(() => {
    setActiveWorkspace(workspaceFromLocation());
  }, [authState]);

  // An explicit sign-out or a lost session scrubs the protected context from the
  // entry URL, so browser Back cannot restore a protected view.
  //
  // A plain anonymous visit is deliberately left alone: nothing is mounted while
  // the gate is closed, and keeping `?workspace=`/`?task=` means the requested
  // deep link is honoured once authentication succeeds instead of silently
  // dropping the visitor on the default landing page.
  useEffect(() => {
    if (!shouldScrubEntryUrl(authState, authErrorKey, authNoticeKey)) return;
    const nextUrl = credentialFreeEntryUrl(window.location.href);
    if (nextUrl !== window.location.href) {
      window.history.replaceState(window.history.state, "", nextUrl);
      setLocationRevision((revision) => revision + 1);
    }
  }, [authState, authErrorKey, authNoticeKey]);

  useEffect(() => {
    function syncWorkspaceFromUrl() {
      setActiveWorkspace(workspaceFromLocation());
      setLocationRevision((revision) => revision + 1);
    }

    window.addEventListener("popstate", syncWorkspaceFromUrl);
    return () => window.removeEventListener("popstate", syncWorkspaceFromUrl);
  }, [authState]);

  function openWorkspace(page: WorkspacePageId, task?: string) {
    if (!isIdentityGateOpen(authState)) return;
    setActiveWorkspace(page);
    const nextUrl = new URL(window.location.href);
    nextUrl.search = workspaceTaskSearch(window.location.search, page, task);
    window.history.pushState({ workspace: page }, "", nextUrl);
    setLocationRevision((revision) => revision + 1);
  }

  /** "Open full workspace": this window stops being a panel (same window, no new one). */
  function exitPanelMode() {
    leavePanelMode();
    setLocationRevision((revision) => revision + 1);
  }

  function openPrimaryWorkspace(primary: PrimaryWorkspaceId) {
    openWorkspace(defaultWorkspacePageForPrimary(primary));
  }

  /** Open a mode at its first tab the caller can use (Opportunities always opens on its one screen). */
  function openMode(mode: ModeId) {
    const landing = modeLanding(mode, useApiStore.getState().currentUser);
    if (landing) openWorkspace(landing.page, landing.pageTask);
  }

  return {
    activeWorkspace,
    activePrimaryWorkspace,
    activeMode,
    openMode,
    locationRevision,
    openWorkspace,
    openPrimaryWorkspace,
    exitPanelMode,
  };
}
