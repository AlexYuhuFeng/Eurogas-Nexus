/**
 * Desk → Board (SMALL_DESK_PLAN step 4 and section 9): the one screen the desk keeps open beside
 * its trading screen. Four panels on one 1920 × 1080 screen without scrolling:
 *
 * - **Hub prices**: contracts down, NBP, TTF, ZTP, THE and PVB across, bid and offer always with
 *   last and the change on the day, each hub in its own quotation; the source and time of a quote
 *   on hover; the stale mark in the cell; "no source" where nothing prices it (rule 17: never a
 *   simulated number that reads as a price; a simulated price carries the sim mark, or the
 *   page's one "Source: simulated prices" line when every price is simulated).
 * - **Spreads**: the desk's hub pairs net of transport (the owner's rule, stated on screen) and
 *   the time spreads at each hub, all from the server's spread board.
 * - **Book**: today's P&L per currency (a desk estimate before the ETRM close) and the position
 *   on the board's rows, th/d at NBP and MW on the continent. Seam: the position source is the
 *   position ladder; captured deals reach it through the sibling work on the ladder and the
 *   live stream, which this screen reads without change.
 * - **Fundamentals**: storage, supply and interconnectors, LNG send-out, outages and weather,
 *   GB in mcm/d and the continent in GWh/d, each with its date and source on hover.
 *
 * Alerts are in the shell's strip; the stale and "server cannot be reached" states are the
 * shell's (ConnectionNotice, LiveValue). No order leaves this screen (AGENTS rule 8).
 */
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

import { api, type MarketQuoteDTO, type NormalizedMarketObsDTO } from "@/api/client";
import type { SpreadBoardDTO } from "@/api/spreads";
import { readKey, useCachedRead } from "@/app/data/readCache";
import { useCompactWidth } from "@/app/shell/useShellLayout";
import { useInstantFormatter } from "@/app/time/useInstant";
import { formatMeasure } from "@/app/time/valueFormat";
import {
  BOARD_HUBS,
  boardContracts,
  boardSimulation,
  gasDayOf,
  hubPriceUnit,
  hubSpreadRows,
  pairsParam,
  positionOnBoard,
  timeSpreads,
  type SpreadFigure,
} from "@/app/model/traderBoardModel";
import { DEFAULT_SELECTION, selectionKey, type BoardSelection } from "@/app/model/traderDetailModel";
import { CopyExcelButton, EmptyState, Segmented, StatusBadge } from "@/components/ui";
import { TraderDetail } from "@/components/TraderDetail";
import { boardEvents, calendarEvents, isAlertEvent, licensedSlot } from "@/app/model/traderEventsModel";
import { PublicationCalendar } from "@/components/PublicationCalendar";
import { SimulatedScope, simulatedScopeOf } from "@/components/ui/SimulatedScope";
import {
  FLOW_POINTS,
  fundamentalSections,
  type FundamentalLine,
  type FundamentalSection,
  type FundamentalsInputs,
  type Translate,
} from "./traderBoard/fundamentalSections";
import { useBatchedBoard } from "./traderBoard/useBatchedBoard";
import {
  Book,
  Events,
  Fundamentals,
  PriceBoard,
  Spreads,
  ageWords,
  publishedDay,
  publishedTitle,
  type BookProps,
  type EventsProps,
  type PriceBoardProps,
  type SpreadsProps,
} from "./traderBoard/TraderBoardPanels";

export {
  Book,
  Events,
  FLOW_POINTS,
  Fundamentals,
  PriceBoard,
  Spreads,
  ageWords,
  fundamentalSections,
  publishedDay,
  publishedTitle,
  type BookProps,
  type EventsProps,
  type FundamentalLine,
  type FundamentalSection,
  type FundamentalsInputs,
  type PriceBoardProps,
  type SpreadsProps,
};

const HUBS: readonly string[] = BOARD_HUBS;

/* ------------------------------------------------------------------ the screen */

/** Fill the viewport below the screen's top edge, so the page itself never scrolls. */
export function useFitHeight(enabled: boolean) {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element || !enabled) {
      element?.style.removeProperty("height");
      return;
    }
    // The screen ends at the window's bottom (the page's bottom padding is taken off on this task,
    // trader-screen.css), so its height is one subtraction; a value is written only when it
    // changes, so the observers below settle instead of refitting each other's refit.
    const fit = () => {
      const top = element.getBoundingClientRect().top + window.scrollY;
      const height = Math.max(Math.floor(window.innerHeight - top), 0);
      if (element.style.height !== `${height}px`) element.style.height = `${height}px`;
      // Anything still below the screen (a padding another stylesheet adds) is taken off once.
      const over = document.documentElement.scrollHeight - window.innerHeight;
      if (over > 0) element.style.height = `${Math.max(height - over, 0)}px`;
    };
    // Anything that moves the screen's top edge (a notice under the top bar that appears after
    // the first read, the strip, a font that arrives late) or adds height below it refits it,
    // once per frame: the page itself must never scroll (CI saw 1084 > 1080 on a slow runner).
    let frame = 0;
    const schedule = () => {
      if (frame) return;
      frame = window.requestAnimationFrame(() => {
        frame = 0;
        fit();
      });
    };
    fit();
    window.addEventListener("resize", schedule);
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(schedule);
    // The body may be a fixed-height box that never resizes, so watch the screen's own ancestors
    // (the main area grows when anything above the screen grows) and whatever sits above it.
    for (let node: HTMLElement | null = element.parentElement; node; node = node.parentElement) {
      observer?.observe(node);
      for (let sibling = node.firstElementChild; sibling; sibling = sibling.nextElementSibling) {
        if (sibling !== element && !sibling.contains(element)) observer?.observe(sibling);
      }
    }
    const mutations = typeof MutationObserver === "undefined" ? null : new MutationObserver(schedule);
    mutations?.observe(document.body, { childList: true, subtree: true });
    void document.fonts?.ready.then(schedule);
    return () => {
      window.removeEventListener("resize", schedule);
      observer?.disconnect();
      mutations?.disconnect();
      if (frame) window.cancelAnimationFrame(frame);
    };
  }, [enabled]);
  return ref;
}

/** Whether the screen is wide enough for the detail panel beside the fundamentals (1600 px). */
function useWide(): boolean {
  const query = "(min-width: 1600px)";
  const [wide, setWide] = useState(() => typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia(query).matches);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return undefined;
    const media = window.matchMedia(query);
    const onChange = () => setWide(media.matches);
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);
  return wide;
}

const FLOW_PATTERNS: Readonly<Record<string, RegExp>> = Object.fromEntries(FLOW_POINTS.map((item) => [item.key, item.pattern]));

export interface TraderScreenProps {
  quotes: readonly MarketQuoteDTO[];
  /** The store's normalised observations (today's curve per hub). */
  markets?: readonly NormalizedMarketObsDTO[];
  /** The quotes have not been read yet: the board shows its loading rows, not "no source". */
  quotesLoading?: boolean;
  nowMs: number;
  t: Translate;
  /** Whether the reader may read the book (`portfolio.read`); the Book panel says so otherwise. */
  canSeeBook: boolean;
  /** Compact rows (the person's density, or a short screen). */
  compact?: boolean;
}

export function TraderScreen({ quotes, markets = [], quotesLoading = false, nowMs, t, canSeeBook, compact: compactPreference = false }: TraderScreenProps) {
  // The detail panel follows the last choice; it is kept while the reads refresh (state, not data).
  const [selection, setSelection] = useState<BoardSelection>(DEFAULT_SELECTION);
  const chosen = selectionKey(selection);
  const wide = useWide();
  const [side, setSide] = useState<"fundamentals" | "events" | "calendar" | "detail">("fundamentals");
  const [lower, setLower] = useState<"fundamentals" | "events" | "calendar">("fundamentals");
  const select = (next: BoardSelection) => {
    setSelection(next);
    // Below 1600 px the chart and the fundamentals share one place: a choice shows the chart.
    if (next.kind === "price" || next.kind === "curve" || next.kind === "spread") setSide("detail");
  };
  const phone = useCompactWidth();
  const [short, setShort] = useState(() => typeof window !== "undefined" && window.innerHeight < 1000);
  useEffect(() => {
    const onResize = () => setShort(window.innerHeight < 1000);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  const compact = compactPreference || short;
  const gasDay = gasDayOf(nowMs);
  const contracts = useMemo(() => boardContracts(gasDay), [gasDay]);
  const { cells } = useBatchedBoard(quotes, contracts, HUBS, nowMs);
  const format = useInstantFormatter();
  const formatTime = useMemo(() => (iso: string | null) => (iso ? format(iso, { date: "auto" })?.text ?? iso : "–"), [format]);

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
  const news = useCachedRead(readKey("/news", { order: "time", limit: 30 }), (signal) => api.news({ order: "time", limit: 30 }, { signal }).then((r) => ({ items: r.data, sources: r.meta?.sources ?? [] })));
  // Package G: holidays, auction windows and reminders from where they are published.
  const calendar = useCachedRead(readKey("/publications/calendar", { days: 60 }), (signal) => api.publicationCalendar(60, { signal }).then((r) => r.data.items));
  const ontology = useCachedRead(readKey("/analysis/ontology"), (signal) => api.ontology({ signal }).then((r) => r.data));

  const spreadRows = useMemo(() => hubSpreadRows(spreads.data), [spreads.data]);
  const time = useMemo(() => timeSpreads(spreads.data, cells, HUBS), [spreads.data, cells]);
  const position = useMemo(() => (ladder.data ? positionOnBoard(ladder.data.rows, contracts, HUBS) : null), [ladder.data, contracts]);
  const gcv = ontology.data?.units?.volume_to_energy?.gcv_kwh_per_m3 ?? null;
  const sections = useMemo(
    () =>
      fundamentalSections(
        {
          storage: storage.data,
          flows: flows.data,
          lng: lng.data,
          points: points.data,
          outages: outages.data,
          balance: balance.data,
          gcv,
        },
        t,
      ),
    [storage.data, flows.data, lng.data, points.data, outages.data, balance.data, gcv, t],
  );
  const fundNote = gcv
    ? t("board.fund.units_note", { gcv: formatMeasure("unit_value", gcv), conditions: ontology.data?.units?.volume_to_energy?.reference_conditions ?? "" })
    : t("board.fund.units_note_no_gcv");

  // One rule for the simulated mark (SimulatedScope): every price simulated → one source line.
  const flags = boardSimulation(cells);
  const scope = simulatedScopeOf(flags);
  const priced = flags.length;
  const staleCount = Object.values(cells).flatMap((row) => Object.values(row)).filter((cell) => cell.status === "priced" && cell.stale).length;
  const newest = Object.values(cells)
    .flatMap((row) => Object.values(row))
    .map((cell) => cell.observedAt)
    .filter((value): value is string => Boolean(value))
    .sort()
    .pop() ?? null;
  const fitRef = useFitHeight(!phone);
  const positionEmpty = !canSeeBook ? t("board.book.no_permission") : ladder.error && !ladder.data ? t("board.book.position_failed") : null;

  const bookHubs = useMemo(() => new Set((ladder.data?.rows ?? []).filter((row) => Math.abs(row.net_mwh) > 0).map((row) => row.hub.toUpperCase())), [ladder.data]);
  const calendarLines = useMemo(() => calendarEvents(calendar.data ?? [], bookHubs, nowMs, t), [calendar.data, bookHubs, nowMs, t]);
  const events = useMemo(() => boardEvents(outages.data ?? [], news.data?.items ?? [], bookHubs, calendarLines), [outages.data, news.data, bookHubs, calendarLines]);
  const newCount = events.filter((event) => isAlertEvent(event, nowMs)).length;
  const eventsLabel = newCount > 0 ? t("board.events.tab_new", { count: newCount }) : t("board.events.title");
  const sideSwitch = (
    <Segmented
      label={t("board.side.label")}
      value={side}
      onChange={setSide}
      options={[
        { value: "fundamentals", label: t("board.fund.title_panel") },
        { value: "events", label: eventsLabel },
        { value: "calendar", label: t("calendar.title") },
        { value: "detail", label: t("board.detail.title") },
      ]}
    />
  );
  const lowerSwitch = (
    <Segmented
      label={t("board.side.label")}
      value={lower}
      onChange={setLower}
      options={[
        { value: "fundamentals", label: t("board.fund.title_panel") },
        { value: "events", label: eventsLabel },
        { value: "calendar", label: t("calendar.title") },
      ]}
    />
  );
  const lowerView = wide ? lower : side === "events" || side === "calendar" ? side : "fundamentals";
  const spreadScope = simulatedScopeOf(
    spreadRows.flatMap((row) => [row.da, row.ma]).filter((figure): figure is SpreadFigure => Boolean(figure?.available)).map((figure) => figure.simulated),
  );
  const fundScope = simulatedScopeOf(sections.flatMap((section) => section.lines).filter((line) => line.value !== null).map((line) => line.simulated));

  return (
    <>
      <div ref={fitRef} className="trader-screen" data-trader-screen="" data-density={compact ? "compact" : undefined} data-layout={wide ? "wide" : "narrow"}>
        <section className="trader-panel trader-area-board" aria-labelledby="trader-board-title" data-trader-panel="board">
          <header className="trader-panel-head">
            <h2 id="trader-board-title">{t("board.prices_title")}</h2>
            <span className="trader-meta">{newest ? t("board.as_of", { time: formatTime(newest) }) : quotesLoading ? "" : t("board.no_prices")}</span>
            {staleCount > 0 ? <span className="trader-degraded" data-stale-count={staleCount}>{t("board.stale_count", { count: staleCount })}</span> : null}
            <CopyExcelButton
              t={t}
              tableId="desk-board"
              disabled={priced === 0}
              getTable={() => ({
                headers: [
                  t("board.contract"),
                  ...HUBS.flatMap((hub) => [
                    `${hub} ${t("board.bid")} (${hubPriceUnit(hub)})`,
                    `${hub} ${t("board.offer")} (${hubPriceUnit(hub)})`,
                    `${hub} ${t("board.last")} (${hubPriceUnit(hub)})`,
                    `${hub} ${t("board.chg")}`,
                  ]),
                ],
                rows: contracts.map((contract) => [
                  contract.label,
                  ...HUBS.flatMap((hub) => {
                    const cell = cells[contract.key]?.[hub];
                    if (!cell || cell.status === "no_source" || cell.status === "unit") return [null, null, null, null];
                    return [cell.bid, cell.offer, cell.last, cell.change];
                  }),
                ]),
              })}
            />
          </header>
          <div className="trader-panel-body">
            <SimulatedScope scope={scope} notice={t("board.all_simulated")}>
              <PriceBoard contracts={contracts} cells={cells} t={t} formatTime={formatTime} compact={compact} onSelect={select} selected={chosen} loading={quotesLoading} />
            </SimulatedScope>
          </div>
          <p className="trader-foot">
            {priced === 0 ? t("board.foot_no_entitlement") : t("board.foot")}
          </p>
        </section>

        <section className="trader-panel trader-area-spreads" aria-labelledby="trader-spreads-title" data-trader-panel="spreads">
          <header className="trader-panel-head">
            <h2 id="trader-spreads-title">{t("board.spreads_title")}</h2>
            <span className="trader-meta">{spreads.data ? t("board.spreads_meta", { day: spreads.data.as_of }) : ""}</span>
          </header>
          <div className="trader-panel-body">
            {spreads.loading && !spreads.data ? (
              <EmptyState compact reason={t("board.loading")} />
            ) : spreads.error && !spreads.data ? (
              <EmptyState compact reason={t("board.spread.failed")} />
            ) : (
              <SimulatedScope scope={spreadScope} notice={t("board.all_simulated")}>
                <Spreads rows={spreadRows} time={time} t={t} compact={compact} onSelect={select} selected={chosen} />
              </SimulatedScope>
            )}
          </div>
        </section>

        <section className="trader-panel trader-area-book" aria-labelledby="trader-book-title" data-trader-panel="book">
          <header className="trader-panel-head">
            <h2 id="trader-book-title">{t("board.book.title")}</h2>
            <StatusBadge tone="info">{t("board.book.estimate")}</StatusBadge>
            <span className="trader-meta">{t("board.book.units")}</span>
          </header>
          <div className="trader-panel-body">
            <Book contracts={contracts} position={canSeeBook ? position : null} pnl={pnl.data ?? null} t={t} compact={compact} positionEmpty={positionEmpty} />
          </div>
        </section>

        {(wide || side === "detail") && (
          <section className="trader-panel trader-area-detail" aria-labelledby="trader-detail-title" data-trader-panel="detail">
            <header className="trader-panel-head">
              <h2 id="trader-detail-title">{t("board.detail.title")}</h2>
              {!wide ? sideSwitch : <span className="trader-meta">{t("board.detail.hint")}</span>}
            </header>
            <div className="trader-panel-body">
              <TraderDetail
                selection={selection}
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
                height={wide ? (compact ? 200 : 250) : 220}
                patterns={FLOW_PATTERNS}
              />
            </div>
          </section>
        )}

        {(wide || side !== "detail") && (
        <section className="trader-panel trader-area-fund" aria-labelledby="trader-fund-title" data-trader-panel={lowerView}>
          <header className="trader-panel-head">
            <h2 id="trader-fund-title" className="ds-visually-hidden">{lowerView === "events" ? t("board.events.title") : lowerView === "calendar" ? t("calendar.title") : t("board.fund.title_panel")}</h2>
            {wide ? lowerSwitch : sideSwitch}
            <span className="trader-meta">{lowerView === "events" ? t("board.events.meta") : lowerView === "calendar" ? t("calendar.meta") : t("board.fund.meta")}</span>
          </header>
          <div className="trader-panel-body">
            {lowerView === "events" ? (
              <Events events={events} nowMs={nowMs} t={t} licensed={licensedSlot(news.data?.sources)} onSelect={select} selected={null} />
            ) : lowerView === "calendar" ? (
              <PublicationCalendar items={calendar.data ?? null} nowMs={nowMs} t={t} loading={calendar.loading} failed={Boolean(calendar.error)} formatTime={formatTime} />
            ) : (
              <SimulatedScope scope={fundScope} notice={t("board.fund.all_simulated")}>
                <Fundamentals sections={sections} t={t} note={fundNote} onSelect={select} selected={chosen} />
              </SimulatedScope>
            )}
          </div>
        </section>
        )}
      </div>
    </>
  );
}
