import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { usesMacShortcuts } from "@/app/host/platform";
import { showsKeyboardHints, useShellLayout } from "@/app/shell/useShellLayout";
import { needsCommercialWorkspaceReads } from "@/stores/workspaceReadScope";
import {
  primaryWorkspaces,
  type PrimaryWorkspace,
  type PrimaryWorkspaceId,
} from "@/app/navigation/productNavigation";
import { visibleModes, type ModeId } from "@/app/navigation/modeNavigation";
import { topBarEntries } from "@/app/navigation/workspacePlaces";
import {
  compositionFromProfile,
  compositionSeesAdministration,
} from "@/app/experience/experienceProfile";
import { BrandMark, UK_TIME_ZONE, WorkspaceTabs, useCountdownWords, zonedClock } from "@/components/ui";
import { MARKET_TIME_ZONE } from "@/app/time/timeFormat";
import type { WorkspacePageId } from "@/workspaceNavigation";
import { useApiStore } from "@/stores/api";
import { useShallow } from "zustand/react/shallow";
import type { ThemeMode } from "@/stores/theme";
import type { CurrentUserDTO } from "@/api/client";
import { buildSourceStats, buildSourceSummary } from "@/app/workspaceDerivedData";
import {
  dataPlaneState,
  runtimeDataAvailability,
  runtimeDataAvailabilityLabelKey,
} from "@/app/model/dataPlaneStatus";
import type { EndpointFailureSurface, EndpointRetrySurface } from "@/app/model/endpointFailures";
import { AlertCenter } from "./AlertCenter";
import { heldApprovalSources } from "./PublicSourceApprovals";
import { HeaderPreferencesMenu } from "./HeaderPreferencesMenu";
import { ReportProblemDialog } from "./ReportProblemDialog";
import { WindowLinkControls } from "./WindowLinkControls";
import { TopBarStatus, dataHealth } from "./TopBarStatus";
// Registers the response-meta observer the pill's "updating" reads (side effect only).
import "./ViewFreshnessNote";
import { requestFeedback, requestProblemReport } from "@/app/model/supportReport";
import { resolveComposition } from "@/app/experience/roleComposition";
import { useDeskToday } from "@/app/hooks/useDeskToday";
import { canAcknowledgeAlerts } from "@/app/model/tickerItems";
import { BOARD_HUBS, boardContracts, boardDelayedHubs, boardSimulation, buildBoard, delayedSourceCount, gasDayOf } from "@/app/model/traderBoardModel";
import { useNow } from "@/app/data/connection";
import "./WorkspaceTopBar.css";
import { Icon } from "@/components/ui/Icon";

/** "Thu 3 Dec" for an ISO gas day (the day's own calendar date, no zone shift). */
export function gasDayLabel(gasDay: string | null | undefined): string | null {
  if (!gasDay || !/^\d{4}-\d{2}-\d{2}$/.test(gasDay)) return null;
  const date = new Date(`${gasDay}T12:00:00Z`);
  if (Number.isNaN(date.getTime())) return null;
  return new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" }).format(date).replace(",", "");
}

/**
 * Both desk clocks (design amendment 2): UK time for GB items, CET/CEST for the continent. The
 * abbreviation follows the date (GMT/BST, CET/CEST). Ticks on the minute.
 */
export function TopBarClocks({ t, nowMs }: { t: (key: string) => string; nowMs?: number }) {
  const [now, setNow] = useState(() => nowMs ?? Date.now());
  useEffect(() => {
    if (nowMs !== undefined) return;
    const timer = window.setInterval(() => setNow(Date.now()), 15_000);
    return () => window.clearInterval(timer);
  }, [nowMs]);
  const words = useCountdownWords();
  return (
    <span className="topbar-clocks" role="group" aria-label={t("topbar.clocks")} data-topbar-clocks>
      <span title={t("topbar.clock_uk")} data-clock="uk">{zonedClock(now, UK_TIME_ZONE, words)}</span>
      <span title={t("topbar.clock_cet")} data-clock="cet">{zonedClock(now, MARKET_TIME_ZONE, words)}</span>
    </span>
  );
}

/**
 * The alert drawer and its badge. The alert list, summary and per-alert analysis move on every
 * alert poll, so they are read here, in a leaf: the top bar and the shell do not re-render on
 * a poll, only the drawer does.
 */
function TopBarAlerts({
  language,
  canAcknowledge,
  t,
}: {
  language: string;
  canAcknowledge: boolean;
  t: WorkspaceTopBarProps["t"];
}) {
  const monitoring = useApiStore(
    useShallow((state) => ({
      monitoringAlerts: state.monitoringAlerts,
      monitoringSummary: state.monitoringSummary,
      monitoringAnalysisByAlert: state.monitoringAnalysisByAlert,
      monitoringBusyAlertId: state.monitoringBusyAlertId,
      acknowledgeMonitoringAlert: state.acknowledgeMonitoringAlert,
      analyzeMonitoringAlert: state.analyzeMonitoringAlert,
    })),
  );
  return (
    <AlertCenter
      alerts={monitoring.monitoringAlerts}
      summary={monitoring.monitoringSummary}
      analysisByAlert={monitoring.monitoringAnalysisByAlert}
      busyAlertId={monitoring.monitoringBusyAlertId}
      language={language}
      canAcknowledge={canAcknowledge}
      t={t}
      onAcknowledge={monitoring.acknowledgeMonitoringAlert}
      onAnalyze={monitoring.analyzeMonitoringAlert}
    />
  );
}

interface WorkspaceTopBarProps {
  activeWorkspace: WorkspacePageId;
  activePrimaryWorkspace: PrimaryWorkspace;
  /** The mode the user is in (null on a utility page: help, settings, administration). */
  activeMode: ModeId | null;
  dataStatus: string;
  loading: boolean;
  streamingActive: boolean;
  /** Current interface language; persisted by the shared language writer. */
  language: string;
  mode: ThemeMode;
  sourceEndpointError?: string;
  currentUser: CurrentUserDTO | null;
  t: (key: string, options?: Record<string, unknown>) => string;
  onOpenPrimaryWorkspace: (primary: PrimaryWorkspaceId) => void;
  /** Open one of the four modes (the primary row). */
  onOpenMode: (mode: ModeId) => void;
  /** Open an administration page the person put in their workspace (the primary row). */
  onOpenPage?: (page: WorkspacePageId) => void;
  onSignIn: () => void;
  onSignOut: () => void;
  onOpenAccess: () => void;
  onOpenSettings: () => void;
  /** Opens the command palette: search and jump to any workspace or action. */
  onOpenCommandPalette?: () => void;
  /** Opens a figure's home page (the status panel's list of figures not current leads there). */
  onOpenFigure?: (key: string) => void;
  onLanguageChange: (language: string) => void;
  onModeChange: (mode: ThemeMode) => void;
  /** Reads that did not load (the status indicator lists them; app/model/endpointFailures.ts). */
  endpointFailures?: EndpointFailureSurface;
  endpointRetry?: EndpointRetrySurface;
  onRetryEndpoints?: () => void;
  /** Administration → Data sources (offered only to whoever administers). */
  onOpenDataSources?: () => void;
}

export function WorkspaceTopBar({
  activeWorkspace,
  activePrimaryWorkspace,
  activeMode,
  dataStatus,
  loading,
  streamingActive,
  language,
  mode,
  sourceEndpointError,
  currentUser,
  t,
  onOpenPrimaryWorkspace,
  onOpenMode,
  onOpenPage,
  onSignIn,
  onSignOut,
  onOpenAccess,
  onOpenSettings,
  onOpenCommandPalette,
  onOpenFigure,
  onLanguageChange,
  onModeChange,
  endpointFailures,
  endpointRetry,
  onRetryEndpoints,
  onOpenDataSources,
}: WorkspaceTopBarProps) {
  // Today's read, when a page has made it: the status panel names the same figures that are not
  // current. Cache only: the bar never sends a request of its own.
  const deskToday = useDeskToday(false);
  // The source counts come from the store here, so the shell does not carry them.
  const sourceRows = useApiStore((state) => state.sources);
  const sourceStats = useMemo(() => buildSourceStats(sourceRows), [sourceRows]);
  const sourceSummary = buildSourceSummary(sourceStats, {
    loading,
    sourceError: sourceEndpointError,
    dataStatus,
  });
  /**
   * The badge states what the workspace batch reported about the runtime store's own
   * data. It is not the shell's, the market's or a decision's readiness: a runtime
   * store can answer while the readings inside it are stale or missing.
   */
  const runtimeAvailability = runtimeDataAvailability(dataStatus);
  // The primary row is the three areas (web client design): Opportunities, Operations, Book, on
  // keys 1, 2, 3, each offered only when the caller's identity can use at least one of its tasks
  // (presentation only: the backend authorises every request, and an area never grants anything).
  // Contracts and Analysis are secondary pages: the account menu, Ctrl K and G C / G A.
  // With a workspace (Settings › My workspace) the row follows its order: the areas holding its
  // pages and any administration page in it. A secondary page on the row is not repeated in the
  // account menu.
  const allModes = visibleModes(currentUser);
  const entries = topBarEntries(currentUser);
  const modes = entries.flatMap((entry) => (entry.kind === "mode" ? [entry.mode] : []));
  const secondaryModes = allModes.filter((mode) => mode.secondary && !modes.some((item) => item.id === mode.id));
  const seesSecondary = (id: ModeId) => secondaryModes.some((mode) => mode.id === id);
  const modeTabs = entries.map((entry) =>
    entry.kind === "mode"
      ? { id: entry.mode.id, label: t(entry.mode.labelKey) }
      : { id: `page:${entry.page}`, label: t(entry.labelKey) },
  );
  const activeTabId =
    activeMode ?? (entries.some((entry) => entry.kind === "page" && entry.page === activeWorkspace) ? `page:${activeWorkspace}` : "");
  const openTab = (id: string) => {
    if (id.startsWith("page:")) onOpenPage?.(id.slice("page:".length) as WorkspacePageId);
    else onOpenMode(id as ModeId);
  };
  const gasDay = useApiStore((state) => state.tradingContext?.gasDay ?? null);
  const gasDayText = gasDayLabel(gasDay);
  // Help & Settings and Administration are utilities in the account area, not modes. The
  // Architecture V2 control-plane boundary still applies: administration is offered only to an
  // identity whose composition includes an administration capability, and fails closed. Separation
  // of duties the other way round: an administrator without a commercial role sees no mode.
  const composition = compositionFromProfile(currentUser?.experience);
  const seesCommercial = needsCommercialWorkspaceReads(currentUser);
  const visiblePrimaries = primaryWorkspaces.filter(
    (primary) =>
      (primary.controlPlane !== true || compositionSeesAdministration(composition)) &&
      (primary.commercial !== true || seesCommercial),
  );
  const utilities = visiblePrimaries.filter((primary) => primary.commercial !== true);
  const seesAdministration = utilities.some((primary) => primary.id === "administration");
  const activeUtility = activeMode ? null : activePrimaryWorkspace;
  const menuLabel = activeMode
    ? t(allModes.find((mode) => mode.id === activeMode)?.labelKey ?? "nav.area.opportunities")
    : t(activePrimaryWorkspace.labelKey);

  // Compact width: one row - menu, search, alerts, status dot,
  // account - and a drawer holding the lines of work and the trading context (#39, #40).
  const shellLayout = useShellLayout();
  const { widthClass } = shellLayout;
  const keyboardHints = showsKeyboardHints(shellLayout);
  const compact = widthClass === "compact";
  // The drawer holds the lines of work below 1024 px (phones, tablet portrait); the trading
  // context joins it only at compact width, where the bar has no room for its disclosure.
  const drawerNav = shellLayout.drawerNav;
  const [drawerOpen, setDrawerOpen] = useState(false);
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const drawerRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!drawerNav) setDrawerOpen(false);
  }, [drawerNav]);
  useEffect(() => {
    if (!drawerOpen) return;
    drawerRef.current?.querySelector<HTMLElement>("button, select, input")?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setDrawerOpen(false);
        menuButtonRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawerOpen]);
  const shortcutLabel = usesMacShortcuts() ? "⌘K" : "Ctrl K";
  // A deployment valued on simulated prices: its static store's figures are not counted stale.
  // Each simulated figure carries its own source mark; the shell adds no badge for it.
  const simulatedDeployment = useApiStore((state) => state.runtimeRelease?.demo_marks === true) || deskToday.today?.simulated === true;
  const storeSources = useApiStore((state) => state.sources);
  // The same staleness the board shows (review item 9): hubs whose prices carry an age mark.
  const marketQuotes = useApiStore((state) => state.marketQuotes);
  const boardNow = useNow(60_000);
  const board = useMemo(() => {
    if (!seesCommercial || !marketQuotes?.length) return { delayedHubs: [] as string[], simulated: false };
    const cells = buildBoard(marketQuotes, boardContracts(gasDayOf(boardNow)), BOARD_HUBS, boardNow);
    return { delayedHubs: boardDelayedHubs(cells), simulated: boardSimulation(cells)[0] === true };
  }, [seesCommercial, marketQuotes, boardNow]);
  const delayedHubs = board.delayedHubs;
  // Any figure on screen simulated: the deployment, Today's read or a price on the board (A1).
  const simulatedPrices = simulatedDeployment || board.simulated;
  const delayedSources = seesCommercial ? delayedSourceCount(delayedHubs, deskToday.today?.stale_figures ?? []) : 0;
  const heldSources = heldApprovalSources(storeSources ?? []).length;
  const closeDrawer = () => {
    setDrawerOpen(false);
    menuButtonRef.current?.focus();
  };

  return (
    <header
      // The network map has its own finder ("Find a hub, terminal, field or vessel"); the top bar no
      // longer carries a second map search, which pushed the account menu off a 1440 px screen.
      className="app-header cockpit-topbar workspace-topbar-only workspace-topbar-page"
      data-shell-region="global-context"
    >
      {/* Top-left: the mark. Where the lines of work live in the drawer (below 1024 px) the mark
          is the one control that opens it, not a logo beside a separate hamburger. */}
      {drawerNav ? (
        <button
          ref={menuButtonRef}
          type="button"
          className="topbar-menu-button topbar-brand-menu"
          aria-expanded={drawerOpen}
          aria-controls="topbar-drawer"
          aria-label={t("topbar.menu")}
          title={t("topbar.menu")}
          onClick={() => setDrawerOpen((open) => !open)}
        >
          <BrandMark variant="mark" size="md" tone="mono" className="topbar-brand" />
          {!compact ? (
            <span className="topbar-menu-label">
              <span>{menuLabel}</span>
            </span>
          ) : null}
          <Icon name="chevron-down" size="xs" className="topbar-menu-chevron" />
        </button>
      ) : (
        <span className="topbar-brand-group">
          <BrandMark variant={widthClass === "wide" ? "wordmark" : "mark"} size="md" tone="mono" className="topbar-brand" />
        </span>
      )}
      {drawerNav && drawerOpen && createPortal(
        // Portalled to <body>: the header's backdrop blur would otherwise contain the fixed
        // drawer inside the header's own box.
        <div className="topbar-drawer-backdrop" onClick={closeDrawer}>
          <div
            id="topbar-drawer"
            ref={drawerRef}
            className="topbar-drawer"
            role="dialog"
            aria-modal="true"
            aria-label={t("topbar.menu")}
            onClick={(event) => event.stopPropagation()}
          >
            <nav aria-label={t("topbar.primary_navigation")}>
              {/* The same four modes as the wide bar, each with its tasks one tap away. */}
              <ul data-drawer-modes="true">
                {entries.map((entry) => {
                  const id = entry.kind === "mode" ? entry.mode.id : `page:${entry.page}`;
                  return (
                    <li key={id}>
                      <button
                        type="button"
                        data-mode={entry.kind === "mode" ? entry.mode.id : undefined}
                        data-page={entry.kind === "page" ? entry.page : undefined}
                        aria-current={id === activeTabId ? "page" : undefined}
                        onClick={() => {
                          openTab(id);
                          closeDrawer();
                        }}
                      >
                        <strong>{t(entry.kind === "mode" ? entry.mode.labelKey : entry.labelKey)}</strong>
                        {entry.kind === "mode" && (
                          <small>{entry.mode.tasks.filter((task) => !task.parked).map((task) => t(task.labelKey)).join(" · ")}</small>
                        )}
                      </button>
                    </li>
                  );
                })}
              </ul>
              {secondaryModes.length > 0 && (
                <ul className="topbar-drawer-utilities" aria-label={t("topbar.secondary_pages")}>
                  {secondaryModes.map((mode) => (
                    <li key={mode.id}>
                      <button
                        type="button"
                        data-mode={mode.id}
                        aria-current={mode.id === activeMode ? "page" : undefined}
                        onClick={() => {
                          onOpenMode(mode.id);
                          closeDrawer();
                        }}
                      >
                        <strong>{t(mode.labelKey)}</strong>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
              {utilities.length > 0 && (
                <ul className="topbar-drawer-utilities" aria-label={t("topbar.utilities")}>
                  {utilities.map((primary) => (
                    <li key={primary.id}>
                      <button
                        type="button"
                        data-utility={primary.id}
                        aria-current={primary.id === activeUtility?.id ? "page" : undefined}
                        onClick={() => {
                          onOpenPrimaryWorkspace(primary.id);
                          closeDrawer();
                        }}
                      >
                        <strong>{t(primary.labelKey)}</strong>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </nav>
          </div>
        </div>,
        document.body,
      )}
      {!drawerNav && (
      <WorkspaceTabs
        idPrefix="workspace-primary"
        label={t("topbar.primary_navigation")}
        tabs={modeTabs}
        // On a utility page no mode is selected; the row keeps one Tab stop.
        activeId={activeTabId}
        panelId="workspace-primary-content"
        className="workspace-primary-tabs"
        shellRegion="navigation"
        onActivate={openTab}
      />
      )}
      {onOpenCommandPalette && (
        <button
          type="button"
          className="topbar-command"
          aria-label={t("topbar.command")}
          title={keyboardHints ? `${t("topbar.command")} (${shortcutLabel})` : t("topbar.command")}
          onClick={onOpenCommandPalette}
          aria-keyshortcuts={keyboardHints ? "Control+K Meta+K" : undefined}
        >
          <Icon name="search" className="topbar-command-icon" />
          {/* Search says so in words where the bar has room; at compact width it is the
              magnifier alone (the aria-label keeps its name). */}
          {!compact && (
            <span className="topbar-command-label">
              {/* The longer words only where the box has the room (container query); never a
                  word cut in half ("Search or o..."). */}
              <span className="topbar-command-label-full">{t("topbar.search_or_ask")}</span>
              <span className="topbar-command-label-short">{t("topbar.search")}</span>
            </span>
          )}
          {keyboardHints && <kbd aria-hidden="true">{shortcutLabel}</kbd>}
        </button>
      )}
      {/* Alerts, status and the account menu stay on the bar at every width: on a phone the
          context disclosure is folded, and the account menu (Settings, language, sign out)
          used to fold away with it (#39). */}
          <div className="header-controls">
          <TopBarAlerts
            language={language}
            canAcknowledge={canAcknowledgeAlerts(currentUser)}
            t={t}
          />
          {!compact ? <TopBarClocks t={t} /> : null}
          {currentUser ? <WindowLinkControls activeWorkspace={activeWorkspace} t={t} compact={compact} /> : null}
          {gasDayText && !compact ? (
            <span className="topbar-gas-day" data-gas-day={gasDay ?? undefined}>
              {t("topbar.gas_day", { day: gasDayText })}
            </span>
          ) : null}
          {/* One data-status chip; the store, the push connection and the source counts
              are in the panel it opens, not on the bar a trader reads all day. */}
          <TopBarStatus
            t={t}
            health={dataHealth(sourceSummary, dataPlaneState(dataStatus), loading)}
            sourceSummary={sourceSummary}
            storeState={dataPlaneState(dataStatus)}
            storeLabel={t(runtimeDataAvailabilityLabelKey(runtimeAvailability))}
            storeDetail={t("data.runtime_detail")}
            streamingActive={streamingActive}
            showSourceCounts={compositionSeesAdministration(composition)}
            simulatedPrices={simulatedPrices}
            staleFigures={seesCommercial ? deskToday.today?.stale_figures ?? [] : []}
            onOpenFigure={onOpenFigure}
            endpointFailures={endpointFailures}
            endpointRetry={endpointRetry}
            onRetry={onRetryEndpoints}
            onOpenDataSources={seesAdministration ? onOpenDataSources : undefined}
            heldSources={heldSources}
            delayedSources={delayedSources}
            onReportProblem={currentUser ? () =>
              requestProblemReport({
                category: "data",
                severity: "P2",
                summary: t("support.hint_summary", { state: t(runtimeDataAvailabilityLabelKey(runtimeAvailability)) }),
              }) : undefined}
          />
          <div className="topbar-user-menu">
            {currentUser ? (
              <>
                <ReportProblemDialog t={t} />
                <HeaderPreferencesMenu
                  currentUser={currentUser}
                  language={language}
                  mode={mode}
                  t={t}
                  onLanguageChange={onLanguageChange}
                  onModeChange={onModeChange}
                  onOpenSettings={onOpenSettings}
                  onOpenAccess={onOpenAccess}
                  onOpenHelp={() => onOpenPrimaryWorkspace("system")}
                  onOpenContracts={seesSecondary("contracts") ? () => onOpenMode("contracts") : undefined}
                  onOpenAnalysis={seesSecondary("analysis") ? () => onOpenMode("analysis") : undefined}
                  onOpenAdministration={seesAdministration ? () => onOpenPrimaryWorkspace("administration") : undefined}
                  onReportProblem={() => requestProblemReport({})}
                  onSendFeedback={() => requestFeedback(resolveComposition(currentUser).composition.id)}
                  onSignOut={onSignOut}
                />
              </>
            ) : (
              <button type="button" onClick={onSignIn}>{t("topbar.sign_in")}</button>
            )}
          </div>
        </div>
    </header>
  );
}
