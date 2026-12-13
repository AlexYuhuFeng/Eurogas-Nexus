/**
 * The task row of the mode the user is in (WF-05). Every workspace that renders a mode's page
 * draws the same row: the mode's name as the page title and the mode's tasks as tabs, filtered by
 * what the caller's identity can use. A tab that belongs to another page opens that page; one on
 * the same page switches the page's own task. The URL stays the page's address.
 */
import i18n from "i18next";

import { useApiStore } from "@/stores/api";
import type { WorkspacePageId } from "@/workspaceNavigation";

import { modeLocationFor, modeTabs, parkedBackTarget, visibleModes, type ModeTask } from "./modeNavigation";

type Translate = (key: string, options?: Record<string, unknown>) => string;

export interface ModeHeader {
  /** The mode's name (the page title), or null on a utility page. */
  title: string | null;
  modeId: string | null;
  tabs: { id: string; label: string; shortLabel?: string }[];
  activeId: string;
  tabLabel: string;
  activeTask: ModeTask | null;
  /**
   * The task's purpose line (design basis H.1, H.2): one sentence naming the decision the page
   * helps with, from `purpose.<mode>.<task>`; empty when the task has none.
   */
  purpose: string;
  onActivate: (id: string) => void;
  /**
   * A parked screen (no tab of its own): its name, and the way back to its area's first tab
   * this person can open. `back` is null when there is none (the crumb is not drawn rather than
   * doing nothing: review item 21). Null on a tab.
   */
  parked: { title: string; back: { label: string; onBack: () => void } | null } | null;
}

/** Sub-view purpose lines for consolidated tasks behind a level-2 segmented switch. */
const SUBVIEW_PURPOSE_KEYS: Readonly<Record<string, string>> = {
  "market:board": "purpose.opportunities.board",
  "market:overview": "purpose.desk.today",
  "market:curves": "purpose.desk.prices",
  "market:netback": "purpose.research.cargo",
  "market:network": "purpose.desk.network",
  "market:cargoes": "purpose.desk.cargoes",
  "contracts:delivery": "purpose.book.delivery",
  "contracts:resources": "purpose.deals.contracts",
  "scenario:nomination": "purpose.book.planning",
  "scenario:dispatch": "purpose.book.planning",
  "scenario:opportunities": "purpose.deals.opportunities",
  "scenario:review": "purpose.deals.review",
  "market:auctions": "purpose.opportunities.auctions",
  "research:fundamentals": "purpose.research.fundamentals",
  "research:spreads": "purpose.research.spreads",
  "research:reports": "purpose.research.reports",
};

/** The purpose line of a mode's task, or "" when none is written (a utility page, a new task). */
export function purposeKey(modeId: string | null, taskId: string | null | undefined): string | null {
  return modeId && taskId ? `purpose.${modeId}.${taskId}` : null;
}

export function useModeHeader(
  page: WorkspacePageId,
  pageTask: string | undefined,
  openWorkspace: (page: WorkspacePageId, task?: string) => void,
  t: Translate,
): ModeHeader {
  const user = useApiStore((state) => state.currentUser);
  const location = modeLocationFor(page, pageTask);
  const mode = location ? visibleModes(user).find((item) => item.id === location.mode.id) ?? null : null;
  const tasks = mode?.tasks ?? [];
  const tabs = mode ? modeTabs(mode) : [];
  const activeTask = location?.task ?? null;
  const landing = mode ? parkedBackTarget(mode) : null;
  return {
    title: mode ? t(mode.labelKey) : null,
    modeId: mode?.id ?? null,
    tabs: tabs.map((task) => ({ id: task.id, label: t(task.labelKey), shortLabel: task.shortLabelKey ? t(task.shortLabelKey) : undefined })),
    activeId: location?.task.id ?? "",
    tabLabel: mode ? t("nav.mode.tasks", { mode: t(mode.labelKey) }) : "",
    activeTask,
    parked:
      mode && activeTask?.parked
        ? {
            title: t(activeTask.labelKey),
            back: landing ? { label: t(mode.labelKey), onBack: () => openWorkspace(landing.page, landing.pageTask) } : null,
          }
        : null,
    purpose: (() => {
      // The purpose names the page the user is on, so it follows the location, not the caller's
      // task list: while the identity is still loading (or a role reaches a task by its address)
      // the line is still drawn. It grants nothing.
      const subviewKey = pageTask ? SUBVIEW_PURPOSE_KEYS[`${page}:${pageTask}`] : undefined;
      const key = subviewKey ?? purposeKey(location?.mode.id ?? null, location?.task.id);
      return key && i18n.exists(key) ? t(key) : "";
    })(),
    onActivate: (id) => {
      const task = tasks.find((item) => item.id === id);
      if (task) openWorkspace(task.page, task.pageTask);
    },
  };
}
