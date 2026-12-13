import { readOnlyForRole } from "@/stores/workspaceReadScope";
import { useApiStore } from "@/stores/api";
import { lazy, Suspense, useEffect } from "react";
import { useNow } from "@/app/data/connection";
import { Button, Skeleton, WorkspaceHeader } from "@/components/ui";
import { DESK_NETWORK_KEPT } from "@/components/DeskNetworkTask";
import { KeptSlot } from "@/app/data/keepAlive";
import { warmMapAssets } from "@/app/mapAssetWarmup";
import { MarketContextStrip } from "@/components/MarketContextStrip";
import { SimulatedScope, simulatedScopeOf } from "@/components/ui/SimulatedScope";
import { SourceApprovalNotice } from "@/components/PublicSourceApprovals";
import { FigureFreshness, openFigureHome } from "@/components/FigureFreshness";
import { OpportunitiesScreen, type OppTarget } from "@/components/opportunities/OpportunitiesScreen";
import { OperationsScreen, type OpsTarget } from "@/components/operations/OperationsScreen";
import { readStoredDensity } from "@/app/model/density";

const PriceCharts = lazy(() => import("@/components/PriceCharts").then((m) => ({ default: m.PriceCharts })));
const MarketTerminal = lazy(() => import("@/components/MarketTerminal").then((m) => ({ default: m.MarketTerminal })));
const CargoBoard = lazy(() => import("@/components/CargoBoard").then((m) => ({ default: m.CargoBoard })));
const RegasCaseScreen = lazy(() => import("@/components/opportunities/RegasCaseScreen").then((m) => ({ default: m.RegasCaseScreen })));
const CargoStudy = lazy(() => import("@/components/research/CargoStudy").then((m) => ({ default: m.CargoStudy })));
import { tradingContextControlsFor } from "@/components/TradingContextControls";
import { useDeskToday } from "@/app/hooks/useDeskToday";
import { useModeHeader } from "@/app/navigation/useModeHeader";
import { compositionFromProfile, compositionSeesAdministration } from "@/app/experience/experienceProfile";
import { marketObservationSubject } from "@/app/model/inspectorDetail";
import { useInspectorStore } from "@/stores/inspector";
import type { AppController } from "@/app/hooks/useAppController";
import "./market-cockpit.css";

import {
  type MarketTask,
} from "@/app/model/marketCockpitModel";

export function MarketCockpit({ controller }: { controller: AppController }) {
  const {
    navigation,
    t,
    api,
    theme,
    portfolio,
    traderContext,
    controls,
    selection,
    marketView,
  } = controller;
  // The task is the URL's (`?task=`), else Board. The numeric (`curves`) and map (`network`)
  // views stay separate tasks, and switching between them keeps gas-day, product, hub and
  // selection context because every switch is a workspace/task URL update that preserves the
  // other query keys. The retired Today task (`overview`) opens Operations → Gas days
  // (`RETIRED_MARKET_TASKS`). The resolution is owned by `useAppController`, so the task
  // rendered here and the shell's layout class cannot disagree.
  const { task, rememberTask } = marketView;

  // The Desk's map is one tab away: its own files load when the browser is idle.
  useEffect(() => {
    const idle = window.requestIdleCallback ?? ((run: () => void) => window.setTimeout(run, 2000));
    idle(() => warmMapAssets());
  }, []);

  const openTask = (next: MarketTask) => {
    rememberTask(next);
    navigation.openWorkspace("market", next);
  };

  // The mode's task row (WF-05): Board, Gas days, Prices, Network and Cargoes are this page's tasks.
  const mode = useModeHeader("market", task, navigation.openWorkspace, t);
  // The desk read: the context line on every market task uses it, so a simulated desk's static
  // store is not counted stale.
  const desk = useDeskToday();
  // Age words in the freshness list move on without a refetch: the shared minute clock.
  const nowMs = useNow(60_000);
  // The board ages each quote against its source's cadence: a five-second clock, as Prices.
  const boardNowMs = useNow(5_000);
  // Selecting a price hands its observation to the inspector (source, time, state), through
  // the Wave 1 contract: the page may only inspect the subject kinds it declares.
  const inspector = useInspectorStore();
  const inspectObservation = (ref: string | null, label: string) => {
    const subject = marketObservationSubject(ref ? { quote_id: ref } : null, "market", label);
    if (subject) inspector.open(subject);
  };
  const canSeeBook = !Array.isArray(api.currentUser?.permissions) || api.currentUser.permissions.includes("portfolio.read");
  const effectiveLngTask: MarketTask =
    (task === "cargoes" || task === "auctions") && !canSeeBook ? "netback" : task;
  // A line of the Opportunities screen opens where it is acted on or read (the shell moves).
  const openFromScreen = (target: OppTarget) => {
    const setParam = (name: string, value: string) => {
      const url = new URL(window.location.href);
      url.searchParams.set(name, value);
      window.history.replaceState(window.history.state, "", url);
    };
    switch (target.kind) {
      case "case":
        navigation.openWorkspace("market", "auctions");
        setParam("auction", target.caseId);
        window.dispatchEvent(new PopStateEvent("popstate", { state: window.history.state }));
        return;
      case "opportunity":
        navigation.openWorkspace("scenario", "opportunities");
        setParam("opportunity", target.opportunityId);
        window.dispatchEvent(new PopStateEvent("popstate", { state: window.history.state }));
        return;
      case "all":
        navigation.openWorkspace("scenario", "opportunities");
        return;
      case "operations":
        navigation.openMode("operations");
        return;
      case "book":
        navigation.openWorkspace("contracts", target.task === "limits" ? "exposure" : target.task === "close" ? "deals" : target.task === "trades" ? "trades" : "overview");
        return;
      case "analysis":
        navigation.openWorkspace("research", target.task ?? "fundamentals");
        return;
      case "prices":
        openTask("curves");
        return;
      case "contracts":
        navigation.openWorkspace("contracts", "resources");
        return;
      case "sources":
        navigation.openWorkspace("sources");
        return;
    }
  };
  // A line of Operations opens where it is read; the storage plan and the earlier screens stay
  // inside the Operations area (parked tasks of the same mode).
  const openFromOperations = (target: OpsTarget) => {
    switch (target.kind) {
      case "contracts":
        navigation.openWorkspace("contracts", "resources");
        return;
      case "storage":
        navigation.openWorkspace("scenario", "dispatch");
        return;
      case "book":
        navigation.openWorkspace("contracts", "overview");
        return;
      case "opportunities":
        navigation.openMode("opportunities");
        return;
      case "nominations": {
        // An assessment of the line's contract and quantity: Nominations never submits (rule 8).
        navigation.openWorkspace("scenario", "nomination");
        const url = new URL(window.location.href);
        url.searchParams.set("nominate_contract", target.contract);
        if (target.quantityMwh !== null) url.searchParams.set("nominate_mwh", String(Math.round(target.quantityMwh * 1000) / 1000));
        else url.searchParams.delete("nominate_mwh");
        window.history.replaceState(window.history.state, "", url);
        return;
      }
    }
  };
  const administers = compositionSeesAdministration(compositionFromProfile(api.currentUser?.experience));

  return (
    <div className="market-cockpit">
      <WorkspaceHeader
        // Operations states its own read-only line (the status writes need gas_day.record).
        readOnlyNote={task !== "operations" && readOnlyForRole(useApiStore.getState().currentUser) ? t("role.read_only") : null}
        title={mode.parked?.title ?? mode.title ?? t("nav.area.opportunities")}
        taskLabel={t(`market.task.${task}`)}
        back={mode.parked?.back ?? null}
        inlinePurpose
        idPrefix="market-cockpit-task"
        tabs={mode.tabs}
        activeId={mode.activeId}
        panelId="market-cockpit-panel"
        tabLabel={mode.tabLabel}
        purpose={mode.purpose}
        tabsClassName="market-cockpit-tabs"
        onActivate={(id) => mode.onActivate(id)}
      />
      {/* The panel owns the task views. It carries its own class because the map task's layout
          (app.css `.workspace-network`) expects the viewport height to arrive through the page,
          the cockpit and this element. */}
      <div id="market-cockpit-panel" className="market-cockpit-panel">
        {/* Desk → Board has no context strip: it shows the desk's five hubs for today, on one
            screen, and every figure carries its own time (SMALL_DESK_PLAN step 4). */}
        {task !== "board" && task !== "operations" && task !== "netback" && task !== "auctions" && <MarketContextStrip
          projection={api.marketContext}
          t={t}
          controls={
            task === "cargoes"
                ? // The cargo board and the auction cases are the book's own: no hub or tenor filter.
                  undefined
                : task === "network"
                  ? // The map: the gas day only. A delivery product does not apply to a map, and
                    // the map's finder focuses a hub (owner review 2026-11-26).
                    tradingContextControlsFor(traderContext, t, { product: false, hub: false })
                  : // On Prices the board's tenor selector is the product choice and its hub picker
                    // (with a click on a hub row for the focus) the hub choice: no second ones here.
                    tradingContextControlsFor(traderContext, t, { product: task !== "curves", hub: task !== "curves" })
          }
          variant="strip"
          freshness={
            // The map's context line has one freshness indicator: the as-of button (owner review
            // 2026-11-26), which names the feeds that are behind when any is.
            desk.today?.simulated && task !== "network" ? (
              <FigureFreshness today={desk.today} t={t} nowMs={nowMs} onOpenFigure={(key) => openFigureHome(navigation.openWorkspace, key)} />
            ) : undefined
          }
        />}
        {/* A public source the ingestion gate holds back is operator information: an
            administrator sees it here and in Data feeds; a desk user does not. */}
        {/* Not on Board: the trader's one screen has no room for operator notices; the
            administrator meets them on the other Desk tasks and in Data feeds. */}
        {task !== "board" && task !== "operations" && api.currentUser?.permissions.includes("identity.manage") && <SourceApprovalNotice
          sources={api.sources}
          t={t}
          onOpen={() => navigation.openWorkspace("sources", "attention")}
        />}
        {task === "board" && (
          <OpportunitiesScreen
            quotes={api.marketQuotes}
            markets={api.normalizedMarkets}
            // Until the first workspace read has answered, an empty board is "reading", not "no source".
            quotesLoading={api.marketQuotes.length === 0 && (api.workspaceLoading || api.workspaceLoadsCommitted === 0)}
            // The quotes' own read failed (review item 16), not another panel's.
            quotesFailed={api.marketQuotes.length === 0 && Boolean(api.endpointErrors?.marketQuotes || api.endpointErrors?.marketContext)}
            nowMs={boardNowMs}
            t={t}
            canSeeBook={canSeeBook}
            compact={readStoredDensity() === "compact"}
            administers={administers}
            onOpen={openFromScreen}
          />
        )}
        {/* Operations' on-demand screens have no tab: a link reaches them from Gas days (B10). */}
        {task === "operations" && canSeeBook && (
          <nav className="ops-more-links" aria-label={t("ops.more_links")}>
            <Button size="sm" variant="quiet" data-ops-link="cargoes" onClick={() => openTask("cargoes")}>{t("nav.area.operations.cargoes")} →</Button>
          </nav>
        )}
        {task === "operations" && (
          <OperationsScreen
            t={t}
            nowMs={boardNowMs}
            permissions={api.currentUser?.permissions}
            quotes={api.marketQuotes}
            compact={readStoredDensity() === "compact"}
            onOpen={openFromOperations}
          />
        )}
        <Suspense fallback={<Skeleton label={t("board.loading")} rows={4} />}>
        {task === "curves" && (
          <>
          <MarketTerminal
            markets={api.normalizedMarkets}
            marketSpreads={api.marketSpreads}
            marketQuotes={api.marketQuotes}
            fxRates={api.fxRates}
            sources={api.sources}
            lastUpdatedAtUtc={api.marketLastUpdatedAtUtc}
            focusedHub={traderContext.hubId}
            onHubChange={traderContext.setHubId}
            onInspect={inspectObservation}
            onRefresh={api.refreshMarketData}
            t={t}
          />
          {/* Term structure and the link into Spreads (CP-20). The price converter is the
              answer bar ("78 p/th in eur/mwh jan27"); a tenor's delivery window is on its
              header; the storage-target trajectory belongs to the storage chart. */}
          {/* The board above says once that every price is simulated; the curve card shares it. */}
          <SimulatedScope scope={simulatedScopeOf(api.normalizedMarkets.map((row) => /_sim/i.test(row.source_system ?? "")))}>
            <PriceCharts markets={api.normalizedMarkets} t={t} />
          </SimulatedScope>
          </>
        )}
        {effectiveLngTask === "auctions" && (
          <RegasCaseScreen
            t={t}
            language={controller.i18n.language}
            canWrite={Array.isArray(api.currentUser?.permissions) && api.currentUser.permissions.includes("portfolio.write")}
          />
        )}
        {effectiveLngTask === "netback" && <CargoStudy />}
        {effectiveLngTask === "cargoes" && (
          <CargoBoard
            t={t}
            language={controller.i18n.language}
            canRecordHedges={Array.isArray(api.currentUser?.permissions) && api.currentUser.permissions.includes("portfolio.write")}
            onOpenNetback={() => openTask("netback")}
          />
        )}
        </Suspense>
        {task === "network" && (
          // The map is rendered once at the shell and kept (app/data/keepAlive.tsx): this slot
          // shows it; leaving parks it, hidden, so returning finds it as it was (camera,
          // selection, layers, data) with no reload and no blank frame, from any page.
          <KeptSlot id={DESK_NETWORK_KEPT} />
        )}
      </div>
    </div>
  );
}
