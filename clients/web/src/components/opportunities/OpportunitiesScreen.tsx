/**
 * Opportunities (key 1, web client design revision 2): the one screen the desk keeps open beside
 * its trading screen. Prices first, then what the desk could choose to do:
 *
 * - **Hub prices**: the trader board (contracts down, NBP TTF ZTP THE PVB across, each hub in its
 *   own quotation), and under it one line with the net position on the chosen contract. A price
 *   opens the contract drawer (its curve, the book's position in it); provenance is on demand.
 * - **Opportunities**: the engine's ranked opportunities and the desk's slot auction and cargo
 *   quote cases in one list, by the time left. A case says its room at the entered level, or
 *   that it is not viable at that level with its break-even, in neutral words.
 * - **Spreads net of transport**, the chart that follows the last choice, **Fundamentals**, and
 *   on the side **Due elsewhere** (what Operations and Book are waiting for, what just happened:
 *   an unplanned outage or a news item that touches the book) and **Deadlines**. A news item opens
 *   its detail in a drawer: source and terms, what it touches in the book, related items and the
 *   note on what it means for the book.
 *
 * Nothing on this screen bids, orders or nominates (AGENTS rule 8): a case opens its calculation;
 * a trader acts in the execution tool or on the terminal's platform. Every value comes from the
 * existing reads (the trader board's, `/api/opportunities`, `/api/desk/regas-auctions`, the desk's
 * Today read); where none prices a value it says "no source".
 */
import { useDeskSelection } from "@/stores/deskSelection";
import { useScreenLayoutStore } from "@/stores/screenLayouts";
import { useArrangeRequestStore } from "@/stores/arrangeRequest";
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";

import { api, type MarketQuoteDTO, type NormalizedMarketObsDTO, type OpportunityListDTO, type OpportunityRowDTO } from "@/api/client";
import type { RegasCaseAnswerDTO, RegasCaseDTO, RegasCasesDTO } from "@/api/regasAuction";
import type { SpreadBoardDTO } from "@/api/spreads";
import { caseStage } from "@/app/model/regasCaseModel";
import { readKey, useCachedRead } from "@/app/data/readCache";
import { useDeskToday } from "@/app/hooks/useDeskToday";
import { useInstantFormatter } from "@/app/time/useInstant";
import { formatMeasure } from "@/app/time/valueFormat";
import {
  BOARD_HUBS,
  boardContracts,
  boardSimulation,
  gasDayOf,
  hubPositionUnit,
  hubPriceUnit,
  hubSpreadRows,
  pairsParam,
  positionOnBoard,
  priceDecimals,
  timeSpreads,
  type BoardCell,
  type BoardContract,
  type SpreadFigure,
} from "@/app/model/traderBoardModel";
import { DEFAULT_SELECTION, selectionKey, type BoardSelection } from "@/app/model/traderDetailModel";
import { boardEvents, calendarEvents } from "@/app/model/traderEventsModel";
import { dueOf, groupSpan, rowFigure, rowTitle } from "@/app/model/opportunitiesModel";
import { boardExcelTable } from "@/app/model/traderBoardModel";
import { sourceSystemLabel } from "@/app/model/enumLabels";
import { deskDatesIn, deskPeriod } from "@/app/time/timeFormat";
import {
  caseTimeZone,
  chartSubtitle,
  spreadInputStale,
  deadlineLines,
  dueElsewhere,
  engineDeadline,
  oppListAllLabel,
  rankedItems,
  regasRoom,
  screenLayout,
  screenStacks,
  screenState,
  signedText,
  plainText,
  type DueLine,
  type OppItem,
  type ScreenLayout,
} from "@/app/model/opportunitiesScreenModel";
import { countdown, deskTimeZone, type CountdownWords } from "@/components/ui/countdownModel";
import { Button, CopyExcelButton, Drawer, NoSource, Segmented, SignedFigure, Skeleton, StatusBadge, ValueMark, useCountdownWords } from "@/components/ui";
import { showToast } from "@/components/ui/toastStore";
import { ArrangeBar, PanelGrid } from "@/components/workspace/PanelGrid";
import { NewsPanel } from "@/components/opportunities/NewsPanel";
import { useOwnNewsRead } from "@/components/opportunities/useNewsPanelRead";
import { DEFAULT_NEWS_CHOICE, newsLines, ownNewsRead, parseNewsChoice, type NewsChoice } from "@/app/model/newsPanelModel";
import {
  OPPORTUNITIES_PANEL_TITLES,
  OPPORTUNITIES_SCREEN_ID,
  OPPORTUNITIES_SPEC,
  opportunitiesVariant,
} from "@/app/workspace/opportunitiesWorkspace";
import { applySaved, defaultLayout, isDefaultLayout, toPayload, visiblePanels, type PanelLayout } from "@/app/workspace/panelLayout";
import { SimulatedScope, simulatedScopeOf, useSimulatedPills } from "@/components/ui/SimulatedScope";
import { TraderDetail } from "@/components/TraderDetail";
import { useFitHeight } from "@/components/TraderScreen";
import { DESK_NETWORK_KEPT } from "@/components/DeskNetworkTask";
import { KeptSlot } from "@/app/data/keepAlive";
import { NewsItemDetail } from "@/components/NewsItemDetail";
import { FLOW_POINTS, fundamentalSections, type Translate } from "@/components/traderBoard/fundamentalSections";
import { useBatchedBoard } from "@/components/traderBoard/useBatchedBoard";
import { Book, Fundamentals, PriceBoard, Spreads, publishedDay, publishedTitle } from "@/components/traderBoard/TraderBoardPanels";

const HUBS: readonly string[] = BOARD_HUBS;
const FLOW_PATTERNS: Readonly<Record<string, RegExp>> = Object.fromEntries(FLOW_POINTS.map((item) => [item.key, item.pattern]));

/** Where a line of the screen sends the trader (the shell's navigation does the move). */
export type OppTarget =
  | { kind: "case"; caseId: string }
  | { kind: "opportunity"; opportunityId: string }
  | { kind: "all" }
  | { kind: "operations" }
  | { kind: "book"; task?: "position" | "limits" | "trades" | "close" }
  | { kind: "analysis"; task?: "fundamentals" | "spreads" }
  | { kind: "prices" }
  | { kind: "contracts" }
  | { kind: "sources" };

export interface OpportunitiesScreenProps {
  quotes: readonly MarketQuoteDTO[];
  markets?: readonly NormalizedMarketObsDTO[];
  quotesLoading?: boolean;
  /** The quotes read failed (its own error, not another panel's). */
  quotesFailed?: boolean;
  /** The quotes read has been in flight past `PRICES_SLOW_AFTER_MS`: the board says so. */
  quotesSlow?: boolean;
  /** Read the prices again (the slow and the failed notice offer it). */
  onRetryPrices?: () => void;
  /** The five-second clock the board ages its quotes by. */
  nowMs: number;
  t: Translate;
  canSeeBook: boolean;
  compact?: boolean;
  /** Whether the reader administers (the empty state's first step names who can do it). */
  administers?: boolean;
  onOpen: (target: OppTarget) => void;
}

type DrawerState =
  | { kind: "contract"; selection: BoardSelection }
  | { kind: "spread"; selection: Extract<BoardSelection, { kind: "spread" }> }
  | { kind: "fundamental"; selection: Extract<BoardSelection, { kind: "storage" | "flow" }> }
  | { kind: "position" }
  | { kind: "map" }
  | { kind: "news"; itemId: string; title: string }
  | null;

/** The layout follows the window's width (1920, 1440, 1024, 390 are the design's boards). */
/** Where a person's News choices are kept for the visit. */
const NEWS_CHOICE_KEY = "eurogas.opportunities.news";

function useScreenLayout(): { layout: ScreenLayout; stacked: boolean } {
  const read = () => (typeof window === "undefined" ? 1920 : window.innerWidth);
  const [width, setWidth] = useState<number>(read);
  useEffect(() => {
    const onResize = () => setWidth(read());
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  return { layout: screenLayout(width), stacked: screenStacks(width) };
}

function cellPrice(value: number | null, hub: string): string {
  return formatMeasure("price", value, { decimals: priceDecimals(hub) });
}

/* ------------------------------------------------------------------ the screen */

export function OpportunitiesScreen({ quotes, markets = [], quotesLoading = false, quotesFailed = false, quotesSlow = false, onRetryPrices, nowMs, t, canSeeBook, compact = false, administers = false, onOpen }: OpportunitiesScreenProps) {
  const { layout, stacked } = useScreenLayout();
  const words = useCountdownWords();
  // The panel arrangement (customisable workspace): desktop layouts only; the tablet and the
  // phone keep their stacked order. The built-in arrangement renders the fixed screen below,
  // unchanged; a saved or an in-progress arrangement renders the panel grid.
  const arrangeable = layout === "desk" || layout === "wide" || layout === "ultra";
  const variant = opportunitiesVariant(layout);
  const savedLayout = useScreenLayoutStore((state) => state.local.screens[OPPORTUNITIES_SCREEN_ID]?.payload ?? null);
  const arrangement = useMemo(() => applySaved(OPPORTUNITIES_SPEC, savedLayout, variant), [savedLayout, variant]);
  const builtIn = isDefaultLayout(OPPORTUNITIES_SPEC, arrangement, variant);
  const [arranging, setArranging] = useState(false);
  const [said, setSaid] = useState("");
  const useGrid = arrangeable && (arranging || !builtIn);
  const [selection, setSelection] = useState<BoardSelection>(DEFAULT_SELECTION);
  const [drawer, setDrawer] = useState<DrawerState>(null);
  const [spreadTenor, setSpreadTenor] = useState<"da" | "ma">("da");
  const chosen = selectionKey(selection);
  const gasDay = gasDayOf(nowMs);
  const contracts = useMemo(() => boardContracts(gasDay), [gasDay]);
  const { cells } = useBatchedBoard(quotes, contracts, HUBS, nowMs);
  const format = useInstantFormatter();
  const formatTime = useMemo(() => (iso: string | null) => (iso ? format(iso, { date: "auto" })?.text ?? iso : "–"), [format]);

  // The reads the trader board made, kept under the same keys (one cache, no second request).
  const pairs = pairsParam();
  const spreads = useCachedRead<SpreadBoardDTO>(readKey("/research/spreads/board", { hubs: HUBS.join(","), pairs }), (signal) => api.spreadsBoard(HUBS, { signal }, pairs).then((r) => r.data));
  const ladder = useCachedRead(canSeeBook ? readKey("/portfolio/position-ladder", { months: 15 }) : null, (signal) => api.positionLadder(15, { signal }).then((r) => r.data));
  const pnl = useCachedRead(canSeeBook ? readKey("/desk/deals/pnl", { day: gasDay }) : null, (signal) => api.dealPnl(gasDay, { signal }).then((r) => r.data));
  const storage = useCachedRead(readKey("/fundamentals/storage", { region: "eu", focus: "GB,NL,DE,BE,ES" }), (signal) => api.fundamentalsStorage({ region: "eu", focus: ["GB", "NL", "DE", "BE", "ES"] }, { signal }).then((r) => r.data));
  const flows = useCachedRead(readKey("/fundamentals/flows"), (signal) => api.fundamentalsFlows([], { signal }).then((r) => r.data));
  const lng = useCachedRead(readKey("/fundamentals/lng"), (signal) => api.fundamentalsLng([], { signal }).then((r) => r.data));
  const points = useCachedRead(readKey("/physical/flows"), (signal) => api.flowObservations({ signal }).then((r) => r.data));
  const outages = useCachedRead(readKey("/physical/outages", { horizon_days: 14, grouped: true }), (signal) => api.outages(14, { signal }, { grouped: true }).then((r) => r.data));
  const balance = useCachedRead(readKey("/fundamentals/forward-balance", { summary: true }), (signal) => api.fundamentalsForwardBalance({ summary: true }, { signal }).then((r) => r.data));
  const news = useCachedRead(readKey("/news", { order: "time", limit: 30 }), (signal) => api.news({ order: "time", limit: 30 }, { signal }).then((r) => ({ items: r.data, sources: r.meta?.sources ?? [], counts: r.meta?.category_counts ?? null })));
  // The News panel's own read: the chosen category, "my book" and the board's hub (the default
  // choice is the read above, one request). The tabs keep the last counts while another loads.
  const [newsChoice, setNewsChoice] = useState<NewsChoice>(() => {
    try { return parseNewsChoice(window.sessionStorage.getItem(NEWS_CHOICE_KEY)); } catch { return DEFAULT_NEWS_CHOICE; }
  });
  const chooseNews = (next: NewsChoice) => {
    setNewsChoice(next);
    try { window.sessionStorage.setItem(NEWS_CHOICE_KEY, JSON.stringify(next)); } catch { /* the choice is then for this visit only */ }
  };
  const boardHub = selection.kind !== "spread" && "hub" in selection ? selection.hub : null;
  const newsShown = useGrid && visiblePanels(arrangement).some((item) => item.id === "news");
  const ownFilter = ownNewsRead(newsChoice, boardHub, newsShown);
  const ownNews = useOwnNewsRead(ownFilter);
  const panelNews = ownFilter ? ownNews : news;
  const lastCounts = useRef<Readonly<Record<string, number>> | null>(null);
  if (panelNews.data?.counts) lastCounts.current = panelNews.data.counts;
  const calendar = useCachedRead(readKey("/publications/calendar", { days: 60 }), (signal) => api.publicationCalendar(60, { signal }).then((r) => r.data.items));
  const ontology = useCachedRead(readKey("/analysis/ontology"), (signal) => api.ontology({ signal }).then((r) => r.data));
  // The ranked list: the engine's opportunities and the desk's auction and quote cases.
  const opportunities = useCachedRead<OpportunityListDTO>(canSeeBook ? readKey("/opportunities") : null, (signal) => api.opportunities({ signal }).then((r) => r.data));
  const regas = useCachedRead<RegasCasesDTO>(canSeeBook ? readKey("/desk/regas-auctions") : null, (signal) => api.regasAuctions({ signal }).then((r) => r.data));
  const desk = useDeskToday();

  const spreadRows = useMemo(() => hubSpreadRows(spreads.data), [spreads.data]);
  const time = useMemo(() => timeSpreads(spreads.data, cells, HUBS), [spreads.data, cells]);
  const position = useMemo(() => (ladder.data ? positionOnBoard(ladder.data.rows, contracts, HUBS) : null), [ladder.data, contracts]);
  const gcv = ontology.data?.units?.volume_to_energy?.gcv_kwh_per_m3 ?? null;
  const sections = useMemo(
    () => fundamentalSections({ storage: storage.data, flows: flows.data, lng: lng.data, points: points.data, outages: outages.data, balance: balance.data, gcv }, t),
    [storage.data, flows.data, lng.data, points.data, outages.data, balance.data, gcv, t],
  );
  const bookHubs = useMemo(() => new Set((ladder.data?.rows ?? []).filter((row) => Math.abs(row.net_mwh) > 0).map((row) => row.hub.toUpperCase())), [ladder.data]);
  const calendarLines = useMemo(() => calendarEvents(calendar.data ?? [], bookHubs, nowMs, t), [calendar.data, bookHubs, nowMs, t]);
  const events = useMemo(() => boardEvents(outages.data ?? [], news.data?.items ?? [], bookHubs, calendarLines), [outages.data, news.data, bookHubs, calendarLines]);
  const newsList = useMemo(() => newsLines(panelNews.data?.items ?? [], bookHubs), [panelNews.data, bookHubs]);
  const items = useMemo(() => rankedItems(opportunities.data, regas.data?.cases ?? [], nowMs), [opportunities.data, regas.data, nowMs]);
  const needs = useMemo(() => {
    const row = desk.today?.rows.find((entry) => entry?.key === "needs_me");
    return row && row.key === "needs_me" ? row.items : [];
  }, [desk.today]);
  // At 2560 the side column is full height: more of what is due, and more days of deadlines.
  const due = useMemo(() => dueElsewhere(needs, events, nowMs, layout === "ultra" ? 12 : 6), [needs, events, nowMs, layout]);
  const deadlines = useMemo(
    () =>
      deadlineLines(items, calendarLines, nowMs, {
        auction: (item) => t("opp.deadline.auction", { title: item.title }),
        opportunity: (row) => t(rowTitle(row).key, { ...rowTitle(row).values, defaultValue: row.claim }),
      }, layout === "ultra" ? 24 : 12),
    [items, calendarLines, nowMs, t, layout],
  );

  // Where the layout gives the chart panel a definite height (the desk, wide and ultra grids) the
  // chart fills it; stacked layouts have no such height and draw a fixed one.
  const chartFits = layout === "ultra" || layout === "wide" || (layout === "desk" && !stacked);
  const chartHeight = compact ? 220 : 280;
  const flags = boardSimulation(cells);
  const scope = simulatedScopeOf(flags);
  const priced = flags.length;
  const allCells = Object.values(cells).flatMap((row) => Object.values(row));
  const staleCount = allCells.filter((cell) => cell.status === "priced" && cell.stale).length;
  const newest = allCells.map((cell) => cell.observedAt).filter((value): value is string => Boolean(value)).sort().pop() ?? null;
  // The prices read failed and nothing is shown: cells show a dash and the panel says why.
  const pricesUnread = priced === 0 && !quotesLoading && quotesFailed;
  const state = screenState({
    pricesLoading: quotesLoading,
    listLoading: opportunities.loading || regas.loading,
    // The prices failed when their own read did (not the spreads'): review item 16.
    pricesFailed: priced === 0 && !quotesLoading && quotesFailed,
    listFailed: Boolean(opportunities.error) && Boolean(regas.error),
    priced,
    stale: staleCount,
    items: items.length,
  });
  const spreadScope = simulatedScopeOf(
    spreadRows.flatMap((row) => [row.da, row.ma]).filter((figure): figure is SpreadFigure => Boolean(figure?.available)).map((figure) => figure.simulated),
  );
  const fundScope = simulatedScopeOf(sections.flatMap((section) => section.lines).filter((line) => line.value !== null).map((line) => line.simulated));
  const fundNote = gcv
    ? t("board.fund.units_note", { gcv: formatMeasure("unit_value", gcv), conditions: ontology.data?.units?.volume_to_energy?.reference_conditions ?? "" })
    : t("board.fund.units_note_no_gcv");

  // The board's choice: a price or a hub opens the contract drawer, a spread its drawer, a
  // fundamental line its history. The chart beside the spreads follows the last choice.
  const selectForDeskLine = useDeskSelection((state) => state.select);
  const choose = (next: BoardSelection) => {
    setSelection(next);
    // The desk line shows the chosen contract's net at every hub (amendment 4): the store keeps
    // the choice only; the desk line reads the nets live from the position ladder.
    if (next.kind === "price") selectForDeskLine(next.contract);
    if (next.kind === "price" || next.kind === "curve") setDrawer({ kind: "contract", selection: next });
    else if (next.kind === "spread") setDrawer({ kind: "spread", selection: next });
    else setDrawer({ kind: "fundamental", selection: next });
  };
  // Ctrl K "Jan-27" / "TTF Jan-27" (B10): the palette writes `contract=M1:TTF`; the board opens
  // that contract's drawer and drops the parameter.
  useEffect(() => {
    const follow = () => {
      const url = new URL(window.location.href);
      const wanted = url.searchParams.get("contract");
      if (!wanted) return;
      const [key, hub = "TTF"] = wanted.split(":");
      url.searchParams.delete("contract");
      window.history.replaceState(window.history.state, "", url);
      if (contracts.some((item) => item.key === key) && HUBS.includes(hub)) choose({ kind: "price", contract: key, hub });
    };
    follow();
    window.addEventListener("popstate", follow);
    return () => window.removeEventListener("popstate", follow);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `choose` is recreated each render
  }, [contracts]);
  const chosenContract = selection.kind === "price" ? contracts.find((item) => item.key === selection.contract) ?? null : contracts.find((item) => item.key === "M1") ?? null;
  const retry = () => {
    spreads.refresh();
    opportunities.refresh();
    regas.refresh();
  };

  const changeArrangement = (next: PanelLayout, text?: string) => {
    useScreenLayoutStore.getState().save(OPPORTUNITIES_SCREEN_ID, toPayload(OPPORTUNITIES_SPEC, next, variant, savedLayout));
    if (text) setSaid(text);
  };
  const startArranging = () => {
    setDrawer(null);
    setArranging(true);
    setSaid(t("workspace.arrange.said_on"));
  };
  // "Arrange panels" from the command palette (or anywhere that asks for this screen's panels).
  const arrangeAsked = useArrangeRequestStore((state) => state.pending === OPPORTUNITIES_SCREEN_ID);
  useEffect(() => {
    if (!arrangeAsked) return;
    useArrangeRequestStore.getState().clear();
    if (arrangeable) startArranging();
    else showToast(t("workspace.arrange.unavailable"));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- runs once per request
  }, [arrangeAsked]);
  useEffect(() => {
    if (!arrangeable) setArranging(false);
  }, [arrangeable]);
  // The way in sits in the first shown panel that carries it (the prices, unless hidden).
  const entryHosts = ["prices", "opportunities", "spreads", "due", "deadlines"];
  const entryHost = !arrangeable || arranging ? null : useGrid ? visiblePanels(arrangement).map((item) => item.id).find((id) => entryHosts.includes(id)) ?? null : "prices";
  const entryButton = (
    <Button size="sm" variant="quiet" onClick={startArranging} title={t("workspace.arrange.enter_hint")} data-wsp-enter="">{t("workspace.arrange.enter")}</Button>
  );
  const entry = (id: string): ReactNode => (entryHost === id ? entryButton : null);

  const detail = (sel: BoardSelection, height: number, frontWhenEmpty = false, fit = false) => (
    <TraderDetail
      frontWhenEmpty={frontWhenEmpty}
      fit={fit}
      gcv={gcv}
      selection={sel}
      contracts={contracts}
      quotes={quotes}
      quotesLoading={quotesLoading}
      markets={markets}
      spreads={spreads.data}
      flows={flows.data}
      lng={lng.data}
      points={points.data}
      gasDay={gasDay}
      nowMs={nowMs}
      t={t}
      height={height}
      patterns={FLOW_PATTERNS}
    />
  );

  const pricesPanel = (
    <section className="nx-pnl opp-prices" aria-labelledby="opp-prices-title" data-opp-panel="prices" data-trader-panel="board">
      <header className="nx-ph">
        <h2 id="opp-prices-title">{t("board.prices_title")}</h2>
        <span className="nx-meta">
          {newest ? t(layout === "desk" ? "opp.prices.meta_no_last" : layout === "tablet" || layout === "phone" ? "opp.prices.meta_glance" : "opp.prices.meta", { time: formatTime(newest) }) : quotesLoading || pricesUnread ? "" : t("opp.prices.no_feed")}
        </span>
        {staleCount > 0 ? <span className="nx-attn" data-stale-count={staleCount}>{t("opp.prices.delayed", { count: staleCount })}</span> : null}
        <span className="nx-ph-actions">
          <CopyExcelButton
            t={t}
            tableId="desk-board"
            disabled={priced === 0}
            getTable={() => boardExcelTable(contracts, cells, HUBS, {
              title: t("board.prices_title"),
              source: scope === "none" ? t("excel.source_live", { source: boardSourceName(cells) }) : t("excel.source_simulated"),
              time: format(new Date().toISOString(), { date: "always" })?.text ?? new Date().toISOString(),
              units: t("excel.units"),
              contract: t("board.contract"),
              bid: t("board.bid"),
              offer: t("board.offer"),
              last: t("board.last"),
              chg: t("board.chg"),
            })}
          />
          {entry("prices")}
        </span>
      </header>
      <div className="nx-pb">
        {layout === "tablet" ? (
          <SimulatedScope scope={scope} notice={t("board.all_simulated")}>
            <GlanceBoard cells={cells} contracts={contracts} t={t} loading={quotesLoading} unread={pricesUnread} onSelect={choose} />
          </SimulatedScope>
        ) : (
          <SimulatedScope scope={scope} notice={t("board.all_simulated")}>
            <PriceBoard contracts={contracts} cells={cells} t={t} formatTime={formatTime} compact={compact} onSelect={choose} selected={chosen} loading={quotesLoading} unread={pricesUnread} withLast={layout !== "desk"} />
          </SimulatedScope>
        )}
      </div>
      {/* The prices read never waits silently: past its bound it says it is slow, and a failed
          read says so; both offer a retry (the answer, however late, is still shown). */}
      {priced === 0 && quotesLoading && quotesSlow ? (
        <p className="nx-quiet" role="status" data-prices-read="slow">
          <span>{t("opp.prices.slow")}</span>
          {onRetryPrices ? <Button size="sm" variant="quiet" onClick={onRetryPrices}>{t("opp.retry")}</Button> : null}
        </p>
      ) : pricesUnread ? (
        <div data-prices-read="failed"><ErrLine text={t("opp.error.prices")} t={t} onRetry={onRetryPrices ?? retry} /></div>
      ) : null}
      {/* The selected contract's net sits under the board, outside its scroll, so no layout
          clips it (B4: missing at 1440, cut at 1920 Comfortable). */}
        {canSeeBook ? (
          <PositionLine
            contract={chosenContract}
            position={chosenContract && position ? position[chosenContract.key] ?? null : null}
            loading={ladder.loading && !ladder.data}
            failed={Boolean(ladder.error) && !ladder.data}
            t={t}
            onOpenBook={() => onOpen({ kind: "book", task: "position" })}
            onOpenDetail={() => setDrawer({ kind: "position" })}
            short={layout === "tablet"}
          />
        ) : null}
      <footer className="nx-pf">
        <span>{state === "stale" ? t("opp.prices.stale_foot") : priced === 0 ? t("board.foot_no_entitlement") : t("opp.prices.foot")}</span>
        <span>{t("opp.prices.hint")}</span>
      </footer>
    </section>
  );

  const listPanel = (
    <OpportunityList
      items={items}
      state={state}
      nowMs={nowMs}
      t={t}
      canSeeBook={canSeeBook}
      loading={(opportunities.loading && !opportunities.data) || (regas.loading && !regas.data)}
      failed={Boolean(opportunities.error) && !opportunities.data && Boolean(regas.error) && !regas.data}
      // One of the two reads failed: the list says what is missing (review item 7).
      partial={Boolean(opportunities.error) && !opportunities.data ? "opportunities" : Boolean(regas.error) && !regas.data ? "cases" : null}
      words={words}
      readOnly={layout === "tablet" || layout === "phone"}
      twoLine={layout === "phone"}
      administers={administers}
      onOpen={onOpen}
      onRetry={retry}
      evaluatedAt={opportunities.data?.as_of_utc ?? null}
      formatTime={formatTime}
      headerAction={entry("opportunities")}
    />
  );

  const spreadsPanel = (
    <section className="nx-pnl opp-spreads trader-area-spreads" aria-labelledby="opp-spreads-title" data-opp-panel="spreads" data-trader-panel="spreads">
      <header className="nx-ph">
        <h2 id="opp-spreads-title">{t("board.spreads_title")}</h2>
        <span className="nx-meta">{t("opp.spreads.meta")}</span>
        {/* 1440 shows one tenor at a time; the front month's net is a click away (B4). */}
        {layout === "desk" || entry("spreads") ? (
          <span className="nx-ph-actions">
            {layout === "desk" ? <Segmented label={t("opp.spreads.tenor")} value={spreadTenor} onChange={setSpreadTenor} options={[{ value: "da", label: t("board.spread.da") }, { value: "ma", label: t("board.spread.ma") }]} /> : null}
            {entry("spreads")}
          </span>
        ) : null}
      </header>
      <div className="nx-pb">
        {spreads.loading && !spreads.data ? (
          <Skeleton rows={5} label={t("board.loading")} />
        ) : spreads.error && !spreads.data ? (
          <ErrLine text={t("opp.error.spreads")} t={t} onRetry={spreads.refresh} />
        ) : (
          <SimulatedScope scope={spreadScope} notice={t("board.all_simulated")}>
            <Spreads rows={spreadRows} time={time} t={t} compact={compact} onSelect={choose} selected={chosen} dayAheadOnly={layout === "desk"} tenor={spreadTenor} timeUnitsInCaption />
          </SimulatedScope>
        )}
      </div>
    </section>
  );

  const chartPanel = (
    <section className="nx-pnl opp-chart" aria-labelledby="opp-chart-title" data-opp-panel="chart" data-trader-panel="detail">
      <header className="nx-ph">
        {/* A title of its own (what the panel is); the series it shows follows the last choice. */}
        <h2 id="opp-chart-title">{t("opp.chart.title")}</h2>
        <span className="nx-meta" data-chart-subtitle="">{chartSubtitle(selection, contracts, t)}</span>
      </header>
      <div className="nx-pb opp-chart-body" data-chart-fit={chartFits ? "true" : undefined}>{detail(selection, chartHeight, true, chartFits)}</div>
      <footer className="nx-pf"><span>{t("opp.chart.foot")}</span></footer>
    </section>
  );

  const fundPanel = (
    <section className="nx-pnl opp-fund" aria-labelledby="opp-fund-title" data-opp-panel="fundamentals" data-trader-panel="fundamentals">
      <header className="nx-ph">
        <h2 id="opp-fund-title">{t("board.fund.title_panel")}</h2>
        <span className="nx-meta">{t("board.fund.meta")}</span>
      </header>
      <div className="nx-pb">
        <SimulatedScope scope={fundScope} notice={t("board.fund.all_simulated")}>
          <Fundamentals sections={sections} t={t} note={fundNote} onSelect={choose} selected={chosen} />
        </SimulatedScope>
      </div>
      <footer className="nx-pf"><span>{t("opp.fund.foot")}</span></footer>
    </section>
  );

  const duePanel = (
    <section className="nx-pnl opp-due" aria-labelledby="opp-due-title" data-opp-panel="due">
      <header className="nx-ph">
        <h2 id="opp-due-title">{layout === "phone" || layout === "tablet" ? t("opp.due.title_short") : t("opp.due.title")}</h2>
        {layout === "tablet" ? <span className="nx-meta">{t("opp.due.meta")}</span> : null}
        {entry("due") ? <span className="nx-ph-actions">{entry("due")}</span> : null}
      </header>
      {/* A scrolling list is reachable from the keyboard (axe scrollable-region-focusable),
          named apart from its panel (axe landmark-unique). */}
      <div className="nx-pb" tabIndex={0} role="region" aria-label={t("opp.due.list_label")}>
        <DueList lines={due} t={t} nowMs={nowMs} words={words} loading={desk.loading && !desk.today} failed={Boolean(desk.error) && !desk.today} onRetry={desk.refresh} onOpen={(line) => {
          if (line.where === "news" && line.newsItemId) setDrawer({ kind: "news", itemId: line.newsItemId, title: line.text });
          else if (line.where === "map") setDrawer({ kind: "map" });
          else if (line.where === "book") onOpen({ kind: "book", task: "limits" });
          else onOpen({ kind: "operations" });
        }} />
      </div>
    </section>
  );

  const deadlinesPanel = (
    <section className="nx-pnl opp-deadlines" aria-labelledby="opp-deadlines-title" data-opp-panel="deadlines">
      <header className="nx-ph">
        <h2 id="opp-deadlines-title">{t("opp.deadlines.title")}</h2>
        <span className="nx-meta">{t("opp.deadlines.meta")}</span>
        {entry("deadlines") ? <span className="nx-ph-actions">{entry("deadlines")}</span> : null}
      </header>
      <div className="nx-pb" tabIndex={0} role="region" aria-label={t("opp.deadlines.list_label")}>
        {deadlines.length === 0 ? (
          calendar.error && !calendar.data ? (
            // A failed read never says "no deadlines" (review item 7).
            <ErrLine text={t("opp.error.deadlines")} t={t} onRetry={calendar.refresh} />
          ) : (
            <p className="nx-quiet">{calendar.loading && !calendar.data ? t("board.loading") : t("opp.deadlines.none")}</p>
          )
        ) : (
          <>
            {calendar.error && !calendar.data ? <p className="nx-quiet" role="status">{t("opp.error.deadlines_partial")}</p> : null}
            <ul className="opp-deadline-list">
              {deadlines.map((line, index) => {
                const figure = countdown(line.atMs, nowMs, line.timeZone, words);
                // Passed lines are their own group under the coming ones, then drop (B3).
                const firstPassed = line.passed && !deadlines[index - 1]?.passed;
                return (
                  <li key={line.key} data-deadline-kind={line.kind} data-passed={line.passed ? "true" : undefined}>
                    {firstPassed ? <span className="opp-group-head">{t("opp.group.passed")}</span> : null}
                    {/* Time and zone, then how long from now, so a mixed UK/CET list reads in order. */}
                    <span className="opp-deadline-at">
                      {figure?.at ?? ""}
                      {figure?.left && !line.passed ? <span className={`opp-deadline-in nx-cd-${figure.tone}`}> · {words.inTime(figure.left)}</span> : null}
                    </span>
                    <span className="opp-deadline-text" title={deskDatesIn(line.text)}>{deskDatesIn(line.text)}</span>
                  </li>
                );
              })}
            </ul>
          </>
        )}
      </div>
    </section>
  );

  const newsPanel = (
    <NewsPanel
      lines={newsList}
      loading={panelNews.loading}
      failed={Boolean(panelNews.error)}
      t={t}
      onRetry={panelNews.refresh}
      choice={newsChoice}
      onChoice={chooseNews}
      counts={lastCounts.current}
      sources={panelNews.data?.sources ?? news.data?.sources ?? []}
      boardHub={boardHub}
      onOpen={(line) => setDrawer({ kind: "news", itemId: line.id, title: line.title })}
    />
  );
  const panelNodes: Record<string, ReactNode> = {
    prices: pricesPanel,
    opportunities: listPanel,
    spreads: spreadsPanel,
    chart: chartPanel,
    fundamentals: fundPanel,
    due: duePanel,
    deadlines: deadlinesPanel,
    news: newsPanel,
  };
  const panelTitles = Object.fromEntries(Object.entries(OPPORTUNITIES_PANEL_TITLES).map(([id, key]) => [id, t(key)]));

  // At 1920 and 1440 the built-in screen is one screen: it fills the window and never scrolls the
  // page. An arranged screen has rows of a fixed height, so the page scrolls instead.
  const fitRef = useFitHeight(!useGrid && (layout === "ultra" || layout === "wide" || (layout === "desk" && !stacked)));

  return (
    <div ref={fitRef} className="trader-screen opp-screen" data-trader-screen="" data-opp-screen="" data-layout={layout} data-stacked={stacked ? "" : undefined} data-state={state} data-density={compact ? "compact" : undefined} data-drawer={drawer ? drawer.kind : undefined} data-arranged={useGrid ? "" : undefined} data-arranging={arranging && useGrid ? "" : undefined}>
      {state === "error" ? <ErrLine text={t("opp.error.all", { time: formatTime(new Date(nowMs).toISOString()) })} t={t} onRetry={retry} /> : null}
      {layout === "phone" ? (
        <>
          {listPanel}
          {duePanel}
          <p className="nx-quiet opp-phone-note">{t("opp.phone.note")}</p>
        </>
      ) : layout === "tablet" ? (
        <>
          {pricesPanel}
          {duePanel}
          {listPanel}
        </>
      ) : useGrid ? (
        <>
          {arranging ? (
            <ArrangeBar
              spec={OPPORTUNITIES_SPEC}
              layout={arrangement}
              titles={panelTitles}
              said={said}
              builtIn={builtIn}
              onChange={changeArrangement}
              onReset={() => changeArrangement(defaultLayout(OPPORTUNITIES_SPEC, variant), t("workspace.arrange.said_reset"))}
              onDone={() => { setArranging(false); setSaid(t("workspace.arrange.said_off")); }}
              t={t}
            />
          ) : null}
          {!arranging && !entryHost ? <div className="wsp-entry-row">{entryButton}</div> : null}
          <PanelGrid spec={OPPORTUNITIES_SPEC} layout={arrangement} arranging={arranging} panels={panelNodes} titles={panelTitles} onChange={changeArrangement} t={t} />
        </>
      ) : layout === "desk" ? (
        <>
          {pricesPanel}
          {spreadsPanel}
          {listPanel}
          <div className="opp-side">
            {duePanel}
            {deadlinesPanel}
          </div>
        </>
      ) : (
        <>
          {pricesPanel}
          {listPanel}
          {spreadsPanel}
          {chartPanel}
          {fundPanel}
          <div className="opp-side">
            {duePanel}
            {deadlinesPanel}
          </div>
        </>
      )}

      {/* One drawer at a time, under the top bar; the screen behind it stays live. */}
      <Drawer
        open={drawer?.kind === "contract"}
        title={drawerTitle(drawer, contracts, t)}
        meta={drawer?.kind === "contract" && drawer.selection.kind !== "spread" && "hub" in drawer.selection ? hubPriceUnit(drawer.selection.hub) : undefined}
        size="md"
        onClose={() => setDrawer(null)}
        testId="opp-drawer-contract"
        actions={<Button size="sm" variant="quiet" onClick={() => onOpen({ kind: "prices" })}>{t("opp.drawer.open_prices")}</Button>}
        footer={<><Button size="sm" disabled title={t("opp.drawer.no_execution_tool")} aria-describedby="opp-order-why">{t("opp.drawer.prepare_order")}</Button><span id="opp-order-why" data-order-why="">{t("opp.drawer.no_execution_tool")}</span><span>{t("opp.drawer.order_note")}</span><span>{t("opp.drawer.keys")}</span></>}
      >
        {drawer?.kind === "contract" ? (
          <>
            <ContractFigures selection={drawer.selection} cells={cells} contracts={contracts} t={t} formatTime={formatTime} loading={quotesLoading && !quotes.length} />
            {detail(drawer.selection, 260)}
            {canSeeBook && drawer.selection.kind === "price" ? (
              <ContractPosition
                contract={contracts.find((item) => item.key === (drawer.selection as { contract: string }).contract) ?? null}
                hub={drawer.selection.hub}
                position={position}
                t={t}
              />
            ) : null}
          </>
        ) : null}
      </Drawer>
      <Drawer
        open={drawer?.kind === "spread"}
        title={drawerTitle(drawer, contracts, t)}
        meta={t("opp.drawer.spread_meta")}
        size="md"
        onClose={() => setDrawer(null)}
        testId="opp-drawer-spread"
        actions={<Button size="sm" variant="quiet" onClick={() => onOpen({ kind: "analysis", task: "spreads" })}>{t("opp.drawer.open_analysis")}</Button>}
        footer={<span>{t("board.spread.rule")}</span>}
      >
        {drawer?.kind === "spread" ? (
          <>
            <SpreadFigures pair={drawer.selection.pair} rows={spreadRows} t={t} staleInput={(tenor) => spreadInputStale(drawer.selection.pair, spreadRows, cells, tenor)} />
            {detail(drawer.selection, 260)}
          </>
        ) : null}
      </Drawer>
      <Drawer
        open={drawer?.kind === "fundamental"}
        title={drawerTitle(drawer, contracts, t)}
        size="md"
        onClose={() => setDrawer(null)}
        testId="opp-drawer-fundamental"
        actions={<Button size="sm" variant="quiet" onClick={() => onOpen({ kind: "analysis", task: "fundamentals" })}>{t("opp.drawer.open_analysis")}</Button>}
        footer={<span>{t("opp.fund.foot")}</span>}
      >
        {drawer?.kind === "fundamental" ? detail(drawer.selection, 260) : null}
      </Drawer>
      <Drawer
        open={drawer?.kind === "position"}
        title={t("board.book.title")}
        meta={t("board.book.units")}
        size="md"
        onClose={() => setDrawer(null)}
        testId="opp-drawer-position"
        actions={<Button size="sm" variant="quiet" onClick={() => onOpen({ kind: "book", task: "position" })}>{t("opp.position.open_book")}</Button>}
        footer={<span>{t("board.book.estimate")}</span>}
      >
        {drawer?.kind === "position" ? (
          <Book contracts={contracts} position={position} pnl={pnl.data ?? null} t={t} compact positionEmpty={ladder.error && !ladder.data ? t("board.book.position_failed") : null} />
        ) : null}
      </Drawer>
      <Drawer open={drawer?.kind === "map"} title={t("nav.area.opportunities.map")} meta={t("opp.map.meta")} size="lg" onClose={() => setDrawer(null)} testId="opp-drawer-map">
        {drawer?.kind === "map" ? <div className="opp-map-slot"><KeptSlot id={DESK_NETWORK_KEPT} /></div> : null}
      </Drawer>
      <Drawer open={drawer?.kind === "news"} title={drawerTitle(drawer, contracts, t)} onClose={() => setDrawer(null)} testId="opp-drawer-news">
        {drawer?.kind === "news" ? <NewsItemDetail key={drawer.itemId} itemId={drawer.itemId} t={t} /> : null}
      </Drawer>
    </div>
  );
}

function drawerTitle(drawer: DrawerState, contracts: readonly BoardContract[], t: Translate): ReactNode {
  if (!drawer) return "";
  if (drawer.kind === "contract") {
    const sel = drawer.selection;
    if (sel.kind === "price") return `${sel.hub} ${contracts.find((item) => item.key === sel.contract)?.label ?? sel.contract}`;
    if (sel.kind === "curve") return t("opp.drawer.curve_title", { hub: sel.hub });
  }
  if (drawer.kind === "news") return drawer.title;
  if (drawer.kind === "spread") return `${drawer.selection.pair.replace("–", "−")} ${drawer.selection.tenor === "DA" ? t("board.spread.da") : t("board.spread.ma")}`;
  if (drawer.kind === "fundamental") {
    const sel = drawer.selection;
    return sel.kind === "storage" ? t("opp.drawer.storage_title", { code: sel.code }) : t("opp.drawer.flow_title");
  }
  return "";
}

/* ------------------------------------------------------------------ pieces */

function ErrLine({ text, t, onRetry }: { text: string; t: Translate; onRetry: () => void }) {
  return (
    <p className="nx-errline" role="alert">
      <span>{text}</span>
      <Button size="sm" variant="quiet" onClick={onRetry}>{t("opp.retry")}</Button>
    </p>
  );
}

/** The tablet's prices: each hub's day-ahead and front month, bid and offer. */
function GlanceBoard({ cells, contracts, t, loading, unread = false, onSelect }: { cells: Record<string, Record<string, BoardCell>>; contracts: readonly BoardContract[]; t: Translate; loading: boolean; unread?: boolean; onSelect: (selection: BoardSelection) => void }) {
  const front = contracts.find((item) => item.key === "M1");
  // No simulated price unmarked at any width (review item 2): the scope above says it once when
  // every price is simulated; otherwise each simulated price carries its tag.
  const pills = useSimulatedPills();
  const value = (contract: string, hub: string, side: "bid" | "offer") => {
    const cell = cells[contract]?.[hub];
    if (!cell || cell.status !== "priced") return loading ? <span className="nx-quiet">{t("board.reading")}</span> : unread ? <span className="nx-quiet" data-unread="">–</span> : side === "bid" ? <NoSource /> : null;
    const shown = cellPrice(side === "bid" ? cell.bid : cell.offer, hub);
    return (
      <button type="button" className="opp-glance-cell" onClick={() => onSelect({ kind: "price", contract, hub })} data-stale={cell.stale ? "true" : undefined}>
        {shown}
        {cell.stale && side === "bid" ? <ValueMark kind="stale" /> : null}
        {cell.simulated && pills ? <SimTag t={t} /> : null}
      </button>
    );
  };
  return (
    <table className="opp-glance" data-trader-board="" data-market-board="glance">
      <thead>
        <tr>
          <th scope="col">{t("opp.glance.hub")}</th>
          <th scope="col">{t("opp.glance.da_bid")}</th>
          <th scope="col">{t("opp.glance.da_offer")}</th>
          <th scope="col">{t("opp.glance.front_bid", { contract: front?.label ?? "M1" })}</th>
          <th scope="col">{t("opp.glance.front_offer", { contract: front?.label ?? "M1" })}</th>
        </tr>
      </thead>
      <tbody>
        {HUBS.map((hub) => (
          <tr key={hub}>
            <th scope="row">{hub} <span className="nx-unit">{hubPriceUnit(hub)}</span></th>
            <td>{value("DA", hub, "bid")}</td>
            <td>{value("DA", hub, "offer")}</td>
            <td>{value("M1", hub, "bid")}</td>
            <td>{value("M1", hub, "offer")}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** "Jan-27, selected · net position NBP +15,000 th/d · TTF +40 MW … · Open in Book". */
function PositionLine({ contract, position, loading, failed, t, onOpenBook, onOpenDetail, short }: {
  contract: BoardContract | null;
  position: Record<string, { net: number | null; unit: string }> | null;
  loading: boolean;
  failed: boolean;
  t: Translate;
  onOpenBook: () => void;
  onOpenDetail: () => void;
  short: boolean;
}) {
  const held = HUBS.filter((hub) => position?.[hub]?.net !== null && position?.[hub]?.net !== undefined);
  const parts = held.map((hub) => `${hub} ${formatMeasure("volume", position![hub].net, { signed: true, decimals: 0 })} ${position![hub].unit ?? hubPositionUnit(hub)}`);
  const any = held.some((hub) => (position?.[hub]?.net ?? 0) !== 0);
  return (
    <div className="opp-position-line" data-position-line="">
      <strong>{short ? t("opp.position.short", { contract: contract?.label ?? "" }) : t("opp.position.selected", { contract: contract?.label ?? "" })}</strong>
      {!short ? <span className="nx-meta">{t("opp.position.net")}</span> : null}
      <span className="opp-position-figures">
        {loading ? t("board.loading") : failed ? t("board.book.position_failed") : parts.length === 0 || !any ? t("opp.position.none") : parts.join(" · ")}
      </span>
      <span className="opp-position-actions">
        {!short ? <Button size="sm" variant="quiet" onClick={onOpenDetail}>{t("opp.position.by_contract")}</Button> : null}
        <Button size="sm" variant="quiet" onClick={onOpenBook}>{short ? t("nav.area.book") : t("opp.position.open_book")}</Button>
      </span>
    </div>
  );
}

function ContractFigures({ selection, cells, contracts, t, formatTime, loading = false }: { selection: BoardSelection; cells: Record<string, Record<string, BoardCell>>; contracts: readonly BoardContract[]; t: Translate; formatTime: (iso: string | null) => string; loading?: boolean }) {
  if (selection.kind !== "price") return null;
  const cell = cells[selection.contract]?.[selection.hub];
  const label = contracts.find((item) => item.key === selection.contract)?.label ?? selection.contract;
  // Before the quotes answer the drawer says it is reading, never "no source" (B7).
  if (loading && (!cell || cell.status !== "priced")) return <p className="nx-quiet" data-contract-figures="reading">{t("board.reading")}</p>;
  if (!cell || cell.status !== "priced") {
    return <p className="nx-quiet" data-contract-figures="none"><NoSource /> {t("board.no_source_long", { hub: selection.hub, contract: label })}</p>;
  }
  const figure = (name: string, value: number | null, extra?: ReactNode) => (
    <div className="opp-figure">
      <span>{name}</span>
      <strong>
        {name === t("board.chg") ? (
          <SignedFigure value={value} neutral={cell.stale || cell.published !== null}>{formatMeasure("price", value, { decimals: priceDecimals(selection.hub), signed: true })}</SignedFigure>
        ) : cellPrice(value, selection.hub)}
        {extra}
      </strong>
    </div>
  );
  return (
    <div className="opp-figures" data-contract-figures={`${selection.contract}:${selection.hub}`}>
      {figure(t("board.bid"), cell.bid)}
      {figure(t("board.offer"), cell.offer)}
      {figure(t("board.last"), cell.last, cell.published ? <span className="trader-published-day opp-figure-dated" data-published-day={cell.published.day}>{publishedDay(cell.published.day, t)} {t(`board.published.kind.${cell.published.kind}`)}</span> : cell.stale ? <ValueMark kind="stale" /> : null)}
      {figure(t("board.chg"), cell.change)}
      {cell.published && cell.quotedBeside ? (
        <>
          <p className="nx-quiet opp-figures-source" data-figure-source="quote">
            {t("opp.drawer.bid_offer_source", { source: cell.simulated ? t("board.simulated_source", { source: sourceSystemLabel(cell.source ?? "") }) : sourceSystemLabel(cell.source ?? ""), time: formatTime(cell.observedAt) })}
          </p>
          <p className="nx-quiet opp-figures-source" data-figure-source="last">
            {t("board.published.beside_title", { last: publishedTitle(cell, t) })}
          </p>
        </>
      ) : (
        <p className="nx-quiet opp-figures-source">
          {cell.published ? publishedTitle(cell, t) : cell.simulated ? t("opp.drawer.simulated_source") : t("opp.drawer.source", { source: cell.source ?? "–", time: formatTime(cell.observedAt) })}
        </p>
      )}
    </div>
  );
}

function ContractPosition({ contract, hub, position, t }: { contract: BoardContract | null; hub: string; position: Record<string, Record<string, { net: number | null; physical: number | null; financial: number | null; unit: string }>> | null; t: Translate }) {
  if (!contract) return null;
  const cell = position?.[contract.key]?.[hub];
  return (
    <div className="opp-contract-book" data-contract-book="">
      <h3>{t("opp.drawer.your_book", { contract: contract.label })}</h3>
      <dl>
        <dt>{t("opp.drawer.net_position")}</dt>
        <dd>{cell && cell.net !== null ? `${formatMeasure("volume", cell.net, { signed: true, decimals: 0 })} ${cell.unit}` : t("opp.position.none")}</dd>
      </dl>
    </div>
  );
}


function SpreadFigures({ pair, rows, t, staleInput }: { pair: string; rows: ReturnType<typeof hubSpreadRows>; t: Translate; staleInput: (tenor: "da" | "ma") => boolean }) {
  const row = rows.find((item) => item.pair === pair);
  if (!row) return <p className="nx-quiet"><NoSource /></p>;
  const block = (tenor: "da" | "ma") => {
    const figure = row[tenor];
    const stale = staleInput(tenor);
    return (
      <div className="opp-figures" data-spread-figures={`${pair}:${tenor}`}>
        <h3>{t(`board.spread.${tenor}`)}</h3>
        {!figure || !figure.available ? (
          <p className="nx-quiet"><NoSource /></p>
        ) : (
          <>
            <div className="opp-figure"><span>{t("board.spread.gross")}</span><strong>{formatMeasure("spread", figure.gross)}</strong></div>
            <div className="opp-figure"><span>{t("board.spread.transport")}</span><strong>{figure.transport === null ? "–" : formatMeasure("spread", figure.transport, { signed: false })}</strong></div>
            <div className="opp-figure"><span>{t("board.spread.net")}</span><strong>{figure.net === null ? t("board.spread.no_route") : formatMeasure("spread", figure.net)}
              {/* A derived chip goes neutral when an input is delayed (amendment 3). */}
              {stale ? <ValueMark kind="stale" /> : figure.net !== null && figure.net > 0 ? <ValueMark kind="pays" /> : null}
              {figure.simulated ? <SimTag t={t} /> : null}</strong></div>
            <p className="nx-quiet">{figure.unit}{figure.direction ? ` · ${t("board.spread.flows", { direction: figure.direction })}` : ""}</p>
          </>
        )}
      </div>
    );
  };
  return (
    <div className="opp-spread-blocks">
      {block("da")}
      {block("ma")}
    </div>
  );
}

function DueList({ lines, t, nowMs, words, loading, failed, onRetry, onOpen }: {
  lines: readonly DueLine[];
  t: Translate;
  nowMs: number;
  words: CountdownWords;
  loading: boolean;
  failed: boolean;
  onRetry: () => void;
  onOpen: (line: DueLine) => void;
}) {
  if (loading) return <Skeleton rows={3} label={t("board.loading")} />;
  // A failed read never says "nothing due" (review item 7).
  if (failed && lines.length === 0) return <ErrLine text={t("opp.error.due")} t={t} onRetry={onRetry} />;
  if (lines.length === 0) return <p className="nx-quiet">{t("opp.due.none")}</p>;
  return (
    <>
      {failed ? <p className="nx-quiet" role="status">{t("opp.error.due_partial")}</p> : null}
      <ul className="opp-due-list">
        {lines.map((line, index) => {
          const lead = line.passed ? t("opp.due.was_due") : line.happened ? "" : t("opp.due.due");
          const text = `${lead ? `${lead} · ` : ""}${deskDatesIn(line.text)}`;
          const group = line.passed ? "passed" : line.happened ? "happened" : "due";
          const previous = lines[index - 1];
          const previousGroup = previous ? (previous.passed ? "passed" : previous.happened ? "happened" : "due") : null;
          const heads = group !== previousGroup && (previousGroup !== null || group !== "due");
          return (
            // Time, then the text on up to two lines, then where it is worked on under the text:
            // the link never takes the text's width (review item 2). Groups: due, just happened,
            // passed (review round 3, B3/B15).
            <li key={line.key} data-due-where={line.where} data-due-happened={line.happened ? "true" : undefined} data-due-group={group} data-group-head={heads ? "true" : undefined}>
              {heads ? <span className="opp-group-head">{t(`opp.group.${group}`)}</span> : null}
              <span className="opp-due-at">{line.atMs === null ? "" : countdown(line.atMs, nowMs, line.timeZone, words)?.at ?? ""}</span>
              <span className="opp-due-text" title={text}>
                {lead ? <span className="nx-quiet">{lead} · </span> : null}
                {deskDatesIn(line.text)}
                {line.simulated ? <SimTag t={t} /> : null}
              </span>
              <button type="button" className="nx-link opp-due-go" onClick={() => onOpen(line)}>{t(`opp.due.where.${line.where}`)}</button>
            </li>
          );
        })}
      </ul>
    </>
  );
}

/** The sim tag beside one simulated figure (the board's "sim"), with its words for screen readers. */
function SimTag({ t }: { t: Translate }) {
  return (
    <span className="ds-cell-mark" data-state="simulated" title={t("board.sim_long")}>
      <span aria-hidden="true">{t("board.sim")}</span>
      <span className="ds-visually-hidden">{t("board.sim_long")}</span>
    </span>
  );
}

/* ------------------------------------------------------------------ the list */

/**
 * The ranked list ends on a row boundary (review round 3, B4): its scroll box is cut to the last
 * row that fits whole, and the count of rows below it is returned for an "N more" cue. Measured
 * from the panel body (whose size does not depend on the cut), so it cannot feed back.
 */
function useRowBoundary(total: number, off: boolean): [RefObject<HTMLDivElement | null>, number] {
  const ref = useRef<HTMLDivElement | null>(null);
  const [below, setBelow] = useState(0);
  useLayoutEffect(() => {
    const rows = ref.current;
    const body = rows?.parentElement;
    if (!rows || !body || off) return undefined;
    const measure = () => {
      rows.style.maxHeight = "";
      const cue = body.querySelector<HTMLElement>(".opp-rows-more");
      const limit = body.getBoundingClientRect().bottom - (cue?.offsetHeight ?? 0);
      const top = rows.getBoundingClientRect().top;
      const items = [...rows.querySelectorAll<HTMLElement>(".opp-row-item")];
      let fitBottom = top;
      let hidden = 0;
      for (const item of items) {
        const box = item.getBoundingClientRect();
        if (box.bottom <= limit + 0.5) fitBottom = box.bottom;
        else hidden += 1;
      }
      if (hidden > 0 && fitBottom > top) rows.style.maxHeight = `${Math.floor(fitBottom - top)}px`;
      // Rows below the box's visible end, after a scroll too.
      const end = rows.getBoundingClientRect().bottom;
      setBelow(items.filter((item) => item.getBoundingClientRect().bottom > end + 0.5).length);
    };
    measure();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => measure());
    observer?.observe(body);
    // A row that grows as its figures arrive moves the boundary too.
    const list = rows.querySelector(".opp-rows-list");
    if (list) observer?.observe(list);
    const onScroll = () => {
      const end = rows.getBoundingClientRect().bottom;
      setBelow([...rows.querySelectorAll<HTMLElement>(".opp-row-item")].filter((item) => item.getBoundingClientRect().bottom > end + 0.5).length);
    };
    rows.addEventListener("scroll", onScroll, { passive: true });
    return () => {
      observer?.disconnect();
      rows.removeEventListener("scroll", onScroll);
      rows.style.maxHeight = "";
    };
  }, [total, off]);
  return [ref, below];
}

function OpportunityList({ items, state, nowMs, t, canSeeBook, loading, failed, partial, readOnly, twoLine, administers, onOpen, onRetry, evaluatedAt, formatTime, words, headerAction }: {
  items: readonly OppItem[];
  state: string;
  nowMs: number;
  t: Translate;
  canSeeBook: boolean;
  loading: boolean;
  failed: boolean;
  /** One of the list's two reads failed: which part is missing. */
  partial: "opportunities" | "cases" | null;
  readOnly: boolean;
  twoLine: boolean;
  administers: boolean;
  onOpen: (target: OppTarget) => void;
  onRetry: () => void;
  evaluatedAt: string | null;
  formatTime: (iso: string | null) => string;
  words: CountdownWords;
  /** The way into arrange mode, when this panel carries it. */
  headerAction?: ReactNode;
}) {
  const total = items.length;
  const [rowsRef, below] = useRowBoundary(total, twoLine);
  return (
    <section className="nx-pnl opp-list" aria-labelledby="opp-list-title" data-opp-panel="opportunities" data-state={state}>
      <header className="nx-ph">
        <h2 id="opp-list-title">{t("opp.list.title")}</h2>
        <span className="nx-meta">{t("opp.list.meta")}</span>
        <span className="nx-ph-actions">
          {headerAction}
          <Button size="sm" variant="quiet" onClick={() => onOpen({ kind: "all" })} data-opp-all="">{oppListAllLabel(t, total, loading || failed || !canSeeBook)}</Button>
        </span>
      </header>
      <div className="nx-pb">
        {!canSeeBook ? (
          <p className="nx-quiet">{t("board.book.no_permission")}</p>
        ) : loading ? (
          <Skeleton rows={5} label={t("opp.list.loading")} />
        ) : failed ? (
          <ErrLine text={t("opp.error.list")} t={t} onRetry={onRetry} />
        ) : (
          <>
            {/* One read failed: say what is missing; never the onboarding steps (review item 7). */}
            {partial ? <ErrLine text={t(`opp.error.list_partial_${partial}`)} t={t} onRetry={onRetry} /> : null}
            {total === 0 ? (
              partial ? null : <OppEmpty t={t} administers={administers} onOpen={onOpen} />
            ) : (
              <>
              <div ref={rowsRef} className={twoLine ? "opp-rows opp-rows-phone" : "opp-rows"} data-opp-rows={total}>
                {!twoLine ? (
                  <div className="opp-row opp-row-head" aria-hidden="true">
                    <span>{t("opp.list.col.what")}</span>
                    <span>{t("opp.list.col.worth")}</span>
                    <span>{t("opp.list.col.deadline")}</span>
                    <span>{t("opp.list.col.status")}</span>
                  </div>
                ) : null}
                {/* li > button: each line keeps its button semantics inside the list (review item 13). */}
                <ul className="opp-rows-list" aria-labelledby="opp-list-title">
                  {items.map((item) => (
                    <li key={item.key} className="opp-row-item">
                      {item.kind === "regas" ? (
                        <RegasRow item={item.item} nowMs={nowMs} t={t} words={words} onOpen={() => onOpen({ kind: "case", caseId: item.item.case_id })} />
                      ) : (
                        <EngineRow row={item.row} nowMs={nowMs} t={t} words={words} onOpen={() => onOpen({ kind: "opportunity", opportunityId: item.row.opportunity_id })} />
                      )}
                    </li>
                  ))}
                </ul>
              </div>
              {/* The list ends on a row boundary; what is below says how many (B4). */}
              {!twoLine ? (
                <button type="button" className="nx-link opp-rows-more" data-opp-more={below} aria-hidden={below === 0 ? "true" : undefined} tabIndex={below === 0 ? -1 : 0} style={below === 0 ? { visibility: "hidden" } : undefined} onClick={() => rowsRef.current?.scrollBy({ top: rowsRef.current.clientHeight, behavior: "smooth" })}>
                  {t("opp.list.more", { count: below })} ↓
                </button>
              ) : null}
              </>
            )}
          </>
        )}
      </div>
      <footer className="nx-pf">
        <span>{readOnly ? t("opp.list.foot_read_only") : t("opp.list.foot")}</span>
        {evaluatedAt ? <span>{t("opp.list.evaluated", { time: formatTime(evaluatedAt) })}</span> : null}
      </footer>
    </section>
  );
}

function OppEmpty({ t, administers, onOpen }: { t: Translate; administers: boolean; onOpen: (target: OppTarget) => void }) {
  const step = (title: string, detail: string, who: string, link: string | null, target: OppTarget | null) => (
    <li className="opp-start-step">
      <span className="opp-start-title">{title}</span>
      <StatusBadge tone="neutral">{who}</StatusBadge>
      <span className="opp-start-detail">
        {detail}
        {link && target ? (
          <>
            {" · "}
            <button type="button" className="nx-link" onClick={() => onOpen(target)}>{link}</button>
          </>
        ) : null}
      </span>
    </li>
  );
  return (
    <div className="opp-empty" data-opp-empty="">
      <p className="opp-empty-title">{t("opp.empty.title")}</p>
      <p className="opp-empty-lead">{t("opp.empty.to_start")}</p>
      <ul>
        {/* Only an administrator connects a feed; anyone else is told whom to ask (review item 20). */}
        {administers
          ? step(t("opp.empty.feed"), t("opp.empty.feed_detail"), t("opp.empty.feed_who"), t("opp.empty.feed_link"), { kind: "sources" })
          : step(t("opp.empty.feed"), t("opp.empty.feed_ask_admin"), t("opp.empty.feed_who"), null, null)}
        {step(t("opp.empty.contracts"), t("opp.empty.contracts_detail"), t("nav.area.contracts"), t("nav.area.contracts"), { kind: "contracts" })}
        {step(t("opp.empty.deals"), t("opp.empty.deals_detail"), t("nav.area.book"), t("opp.empty.deals_link"), { kind: "book", task: "trades" })}
      </ul>
    </div>
  );
}

/**
 * The deadline column: one headline (the count, the clock or the day; "passed 09:00" once it
 * has passed) and one secondary line. Every time shows its zone (amendment 2).
 */
/** A period such as "Sum-27/Win-27" breaks only after the slash, never at a contract's hyphen. */
/** The board's sources by name, for the copy's header line. */
function boardSourceName(cells: Record<string, Record<string, BoardCell>>): string {
  const names = new Set<string>();
  for (const cell of Object.values(cells).flatMap((row) => Object.values(row))) {
    if (cell.status !== "priced" || !cell.source) continue;
    names.add(sourceSystemLabel(cell.source));
    if (cell.publishedSource) names.add(sourceSystemLabel(cell.publishedSource));
  }
  return [...names].join(", ") || "–";
}

function periodText(period: string | null | undefined) {
  if (!period) return "–";
  const text = deskPeriod(period);
  // A pair is one unbroken unit (B4): never "Sum-27/" over "Win-27".
  return text.includes("/") ? <span className="opp-nobreak opp-period-pair">{text}</span> : <span className="opp-nobreak">{text}</span>;
}

function DeadlineCell({ iso, nowMs, sub, timeZone, words, title }: { iso: string | null; nowMs: number; sub?: string; timeZone?: string; words: CountdownWords; title?: string }) {
  const figure = countdown(iso, nowMs, timeZone, words);
  if (!figure) return <span className="opp-deadline"><strong>–</strong></span>;
  return (
    <span className={`opp-deadline nx-cd-${figure.tone}`} data-tone={figure.tone} data-past={figure.past ? "true" : undefined} title={title}>
      <strong>{figure.headline}</strong>
      <em>{figure.past ? (sub ?? "") : (sub ?? figure.at)}</em>
    </span>
  );
}

/** "over 36 months, Dec-26 to Nov-29": the span a several-month total adds up over (never a unit). */
function spanText(row: OpportunityRowDTO, t: Translate): string {
  const span = groupSpan(row);
  if (!span) return "";
  return span.first && span.last ? t("opp.worth.over", { count: span.periods, first: span.first, last: span.last }) : t("opp.worth.over_count", { count: span.periods });
}

/** The worth column in one form: what the figure is, the figure, its unit (review item 4a). */
function Worth({ label, figure, unit, marks }: { label: string; figure: ReactNode; unit: string; marks?: ReactNode }) {
  return (
    <span className="opp-worth">
      <span className="opp-worth-label">{label}</span>
      <strong>{figure}</strong>
      <em>{unit}{marks}</em>
    </span>
  );
}

function RegasRow({ item, nowMs, t, words, onOpen }: { item: RegasCaseDTO; nowMs: number; t: Translate; words: CountdownWords; onOpen: () => void }) {
  // The same read the case view makes: one request, shared.
  const read = useCachedRead<RegasCaseAnswerDTO>(readKey(`/desk/regas-auctions/${item.case_id}`), (signal) => api.regasAuction(item.case_id, { signal }).then((r) => r.data));
  const answer = read.data?.answer ?? null;
  const room = regasRoom(answer);
  const decimals = answer?.quotation === "per_mwh" ? 3 : 0;
  const open = item.state === "open";
  // The case's own stated zone (as the case screen shows it); the hub rule only as fallback.
  const zone = caseTimeZone(item, read.data?.case?.inputs?.auction?.time_zone ?? null);
  const sim = answer?.simulated ? <SimTag t={t} /> : null;
  let worth: ReactNode = read.loading && !answer ? <span className="opp-worth"><span className="nx-quiet">{t("board.reading")}</span></span> : <span className="opp-worth"><span className="nx-quiet">{t("opp.regas.not_valued")}</span></span>;
  let line = t("opp.regas.line_owner", { owner: item.counterparty_name, terminal: item.terminal_name });
  // One stage from one clock (review B1): a passed close reads "awaiting result", not running.
  const stage = caseStage(item, nowMs);
  let status = stage === "running" ? t("opp.regas.status.running") : stage === "awaiting_result" ? t("opp.regas.status.awaiting_result") : t(`regas.outcome.${item.state}`);
  if (room) {
    if (room.kind === "room" || room.kind === "at_target" || room.kind === "not_viable") {
      worth = <Worth label={t("opp.worth.room")} figure={signedText(room.room, decimals)} unit={room.unit} marks={sim} />;
      line = room.kind === "not_viable"
        ? t("opp.regas.line_not_viable", { level: plainText(room.level, decimals), target: plainText(room.targetPrice, decimals) })
        : room.breakEven !== null
          ? t("opp.regas.line_room_break_even", { target: plainText(room.targetPrice, decimals), level: plainText(room.level, decimals), break_even: plainText(room.breakEven, decimals), owner: item.counterparty_name })
          : t("opp.regas.line_room", { target: plainText(room.targetPrice, decimals), level: plainText(room.level, decimals), owner: item.counterparty_name });
      if (room.kind === "not_viable" && stage === "running") status = t("opp.regas.status.not_viable");
    } else if (room.kind === "no_level") {
      worth = <Worth label={t("opp.worth.target_price")} figure={plainText(room.targetPrice, decimals)} unit={room.unit} marks={sim} />;
      line = t("opp.regas.line_no_level", { owner: item.counterparty_name });
      if (stage === "running") status = t("opp.regas.status.no_level");
    } else if (room.kind === "illustration") {
      worth = <Worth label={t("opp.worth.target_price")} figure={plainText(room.targetPrice, decimals)} unit={room.unit} marks={<><ValueMark kind="estimate" />{sim}</>} />;
      line = t("regas.illustration_note");
    } else {
      line = t("opp.regas.line_missing");
      if (stage === "running") status = t("opp.regas.status.value_it");
    }
  }
  const closes = countdown(item.auction_closes_at_utc, nowMs, zone, words);
  return (
    <button type="button" className="opp-row" onClick={onOpen} data-record="opp-item" data-opp-kind="regas" data-regas-room={room?.kind ?? "pending"} data-case-id={item.case_id}>
      <span className="opp-what">
        <strong title={t("opp.regas.title", { title: item.title })}>{t("opp.regas.title", { title: item.title })}</strong>
        <span className="opp-line" title={line}>{line}</span>
      </span>
      {worth}
      {open ? <DeadlineCell iso={item.auction_closes_at_utc} nowMs={nowMs} timeZone={zone} words={words} sub={t("opp.regas.closes", { at: closes?.at ?? "" })} /> : <span className="opp-deadline"><strong>–</strong></span>}
      <span className="opp-status"><span className="nx-chip" data-tone={open ? "info" : "neutral"}>{status}</span></span>
    </button>
  );
}

function EngineRow({ row, nowMs, t, words, onOpen }: { row: OpportunityRowDTO; nowMs: number; t: Translate; words: CountdownWords; onOpen: () => void }) {
  const title = rowTitle(row);
  const dueText = dueOf(row, new Date(nowMs));
  const heading = t(title.key, { ...title.values, defaultValue: row.claim });
  // Desk-form dates in the line (B5): "gas day Fri 4 Dec", "Dec-26", "3 Dec, 3 days".
  const claim = deskDatesIn(row.claim_key ? t(`claim.${row.claim_key}`, { ...(row.claim_fields ?? {}), defaultValue: row.claim }) : row.claim);
  const dueWords = dueText ? t(dueText.key, { ...dueText.values, when: dueText.values.whenKey ? t(String(dueText.values.whenKey), { count: dueText.values.count }) : "" }) : undefined;
  const deadline = engineDeadline(row, nowMs);
  return (
    <button type="button" className="opp-row" onClick={onOpen} data-record="opp-item" data-opp-kind="opportunity" data-opportunity-id={row.opportunity_id}>
      <span className="opp-what">
        <strong title={heading}>{heading}</strong>
        <span className="opp-line" title={claim}>{claim}</span>
      </span>
      {/* The figure carries its own unit ("15.39 TWh", "GBP 2,136"): no second unit under it (B6). */}
      <Worth label={t(`opp.worth.type.${row.type}`, { defaultValue: t("opp.worth.value") })} figure={rowFigure(row)} unit={spanText(row, t)} marks={row.simulated ? <SimTag t={t} /> : null} />
      {deadline.kind === "deadline" ? (
        <DeadlineCell iso={deadline.iso} nowMs={nowMs} timeZone={deskTimeZone(row.subject)} words={words} title={dueWords} />
      ) : deadline.kind === "under_way" ? (
        <span className="opp-deadline" title={dueWords}><strong>{t("opp.deadline.under_way")}</strong><em>{deskPeriod(row.period)}</em></span>
      ) : deadline.kind === "delivery" ? (
        // An indication's validity months out is not a deadline: its delivery period is (item 4d).
        <span className="opp-deadline" title={dueWords}><strong>{periodText(row.period)}</strong><em>{t("opp.deadline.delivery")}</em></span>
      ) : (
        <span className="opp-deadline"><strong>–</strong></span>
      )}
      <span className="opp-status"><span className="nx-chip" data-tone="neutral">{t(`opportunities.state.${row.state}`)}</span></span>
    </button>
  );
}
