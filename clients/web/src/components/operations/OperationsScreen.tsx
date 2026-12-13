/**
 * Operations (key 2, web client design stage 2): one rolling timeline of every physical flow,
 * whatever its source, for today's gas day and the days after it. Scheduling and nominations are
 * one process across this gas day and the next: beach entry, terminal send-out, storage, the
 * schedule and hub trades are lines of one table, grouped by hub, each in the hub's desk unit.
 *
 * - **Gas days**: per hub, every flow with its one expected quantity per gas day (+ into the
 *   hub, − out), its status on today's and tomorrow's gas day (to instruct, instructed, confirmed
 *   by the scheduling agent, re-nominated), what the agent nominated where it differs, and the
 *   capacity the server pairs with it. Gas the desk sends out as agent for a cargo owner is shown
 *   apart, outside the balance. Under the table, always in view, each hub's balance per day with
 *   what is still to buy or sell and the extra cost of leaving it to cash-out.
 * - **Next deadlines**: what must be instructed by when, in each hub's own zone.
 * - **Instruction sheet**: one sheet per gas day to the scheduling agent, prepared from the
 *   lines; the trader copies, downloads or e-mails it through the agent's own channel, then
 *   records, after a review of the lines, what was sent and what the agent confirmed.
 * - **Capacity**: the capacity the firm holds against the flows through each facility.
 * - **Whole-book plan** (`WholeBookPanel`, its own read): the steps to take now, each as the
 *   difference from what the book holds, above the flows they change.
 *
 * Nothing here nominates, books capacity or sends anything (AGENTS.md rule 8). Reads:
 * `/api/desk/operations/timeline` (flows, balances, cut-offs, statuses, paired capacity) and,
 * from a cargo line, `/api/lng/cargoes/{id}/plan`. Writes: `POST /api/desk/gas-day/status` and
 * `/status/batch` only, and only with `gas_day.record`.
 */
import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { api, type CargoPlanDTO, type MarketQuoteDTO, type OperationsCellDTO, type OperationsHubDTO, type OperationsRowDTO, type OperationsTimelineDTO } from "@/api/client";
import { readKey, useCachedRead } from "@/app/data/readCache";
import { OPERATIONS_FRESH_MS, operationsTimelineKey, readOperationsTimeline, ReadTimeoutError } from "@/app/data/landingPrefetch";
import {
  balanceWord,
  bandInUnit,
  batchItems,
  batchOutcome,
  canRecordStatus,
  capacityLines,
  cellWord,
  dataEnd,
  DAYS_SHOWN,
  deadlineLines,
  defaultSheetDay,
  filteredNet,
  filterRows,
  glanceDays,
  hubAndPoint,
  hubZone,
  hubZoneOn,
  localDay,
  localDayWithYear,
  localHubTime,
  instructionSheet,
  lineFigures,
  linesToRecord,
  mismatchActions,
  moneyText,
  nextGasDayStartMs,
  opsState,
  ownerRows,
  pageStart,
  provisionalDays,
  quantityText,
  reviewLines,
  rowCapacity,
  sheetTable,
  SOURCE_FILTERS,
  statusWord,
  tradeRowParts,
  visibleDays,
  wordTone,
  type BatchItem,
  type BatchLineOutcome,
  type CapacityLine,
  type DeadlineLine,
  type InstructionSheet,
  type OpsLayout,
  type ReviewLine,
  type SheetLine,
  type SheetWords,
  type SourceFilter,
} from "@/app/model/operationsModel";
import { screenLayout } from "@/app/model/opportunitiesScreenModel";
import i18n from "i18next";
import { formatMeasure } from "@/app/time/valueFormat";
import { clockText, countdown, zonedClock, UK_TIME_ZONE, type CountdownWords } from "@/components/ui/countdownModel";
import { Button, CopyExcelButton, Icon, Drawer, NoSource, Segmented, Skeleton, StepSequence, useCountdownWords, showToast } from "@/components/ui";
import { WholeBookPanel } from "@/components/operations/WholeBookPanel";
import { SimulatedScope, simulatedScopeOf, useSimulatedPills } from "@/components/ui/SimulatedScope";
import { MARKET_TIME_ZONE } from "@/app/time/timeFormat";
import { useApiStore } from "@/stores/api";

type Translate = (key: string, options?: Record<string, unknown>) => string;

/** Where a line of the screen sends the trader (the shell does the move). */
export type OpsTarget =
  | { kind: "contracts" }
  | { kind: "storage" }
  | { kind: "book" }
  | { kind: "opportunities" }
  /** Nominations (an assessment, never a submission) for the line's contract and quantity. */
  | { kind: "nominations"; contract: string; quantityMwh: number | null; gasDay: string };

export interface OperationsScreenProps {
  t: Translate;
  nowMs: number;
  permissions: readonly string[] | null | undefined;
  compact?: boolean;
  onOpen: (target: OpsTarget) => void;
}

/** A gas day in the reader's language (review round 3, R12): "Thu 3 Dec", "12月3日 周四". */
function deskDay(day: string | null | undefined, weekday = false): string {
  return localDay(String(day ?? ""), weekday, i18n.language);
}

function useLayout(): OpsLayout {
  const read = () => (typeof window === "undefined" ? "wide" : screenLayout(window.innerWidth));
  const [layout, setLayout] = useState<OpsLayout>(read);
  useEffect(() => {
    const onResize = () => setLayout(read());
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  return layout;
}

/** Whole rows only: deadlines and sheet lines shown at each width, the rest counted ("N more"). */
const DEADLINES_SHOWN: Readonly<Record<OpsLayout, number>> = { ultra: 8, wide: 4, desk: 3, tablet: 5, phone: 3 };
const SHEET_LINES_SHOWN: Readonly<Record<OpsLayout, number>> = { ultra: 9, wide: 4, desk: 3, tablet: 6, phone: 4 };
const CAPACITY_SHOWN: Readonly<Record<OpsLayout, number>> = { ultra: 8, wide: 5, desk: 4, tablet: 4, phone: 3 };

/** A re-read on focus or a returning tab only when the answer shown is at least this old. */
const FOCUS_REFRESH_MS = 15_000;
/** While the tab is visible the timeline is read again this often (review round 3, R11: with a
 *  60 s poll and a warm view answering from before a colleague's record, it showed about two
 *  minutes later; a record now makes every reader's next read fresh, and the poll is 30 s). */
export const OPERATIONS_POLL_MS = 30_000;

/** The drawer holds the row's key and reads the row from the current data (review 15). */
type DrawerState =
  | { kind: "line"; hub: string; rowKey: string }
  | { kind: "cargo"; hub: string; rowKey: string }
  | { kind: "sheet" }
  | { kind: "review"; target: "sent" | "confirmed" }
  | null;

function findRow(data: OperationsTimelineDTO | undefined, hubName: string, rowKey: string): { hub: OperationsHubDTO; row: OperationsRowDTO } | null {
  const hub = data?.hubs.find((item) => item.hub === hubName);
  const row = hub?.rows.find((item) => item.key === rowKey);
  return hub && row ? { hub, row } : null;
}

function failureText(error: unknown, t: Translate, key: string): string {
  if (error instanceof ReadTimeoutError) return t("ops.error.timeline_timeout", { seconds: Math.round(error.ms / 1000) });
  const reason = error instanceof Error ? error.message : error ? String(error) : "";
  return reason ? t("ops.error.timeline_reason", { reason }) : t(key);
}

export function OperationsScreen({ t, nowMs, permissions, compact = false, onOpen }: OperationsScreenProps) {
  const layout = useLayout();
  const words = useCountdownWords();
  // The same key and read as the sign-in prefetch (landingPrefetch.ts): one request, kept.
  const timeline = useCachedRead<OperationsTimelineDTO>(operationsTimelineKey(), readOperationsTimeline, { freshMs: OPERATIONS_FRESH_MS });
  const data = timeline.data;
  const state = opsState(timeline);
  const canRecord = canRecordStatus(permissions);
  const preparedBy = useApiStore((store) => store.currentUser?.display_name || store.currentUser?.name || store.currentUser?.principal_id || "");
  const [start, setStart] = useState(0);
  const [filter, setFilter] = useState<SourceFilter>("all");
  const [drawer, setDrawer] = useState<DrawerState>(null);
  const [sheetDay, setSheetDay] = useState<string | null>(null);
  // After a record, the next one waits for the refreshed timeline (review 3): the answer shown
  // when the record was made is held here until a newer one arrives.
  const [awaitingAsOf, setAwaitingAsOf] = useState<string | null>(null);
  const awaiting = awaitingAsOf !== null && data?.as_of_utc === awaitingAsOf && !timeline.error;
  const refresh = timeline.refresh;
  const afterRecord = useCallback(() => {
    setAwaitingAsOf(data?.as_of_utc ?? null);
    refresh();
  }, [data?.as_of_utc, refresh]);

  // Refresh on an interval, on focus or a returning tab, and at the gas-day rollover (review 9).
  const asOfMs = data ? Date.parse(data.as_of_utc) : NaN;
  const asOfRef = useRef(asOfMs);
  asOfRef.current = asOfMs;
  useEffect(() => {
    const interval = window.setInterval(() => {
      if (document.visibilityState === "visible") refresh();
    }, OPERATIONS_POLL_MS);
    const onReturn = () => {
      if (document.visibilityState !== "visible") return;
      const age = Date.now() - asOfRef.current;
      if (!Number.isFinite(age) || age >= FOCUS_REFRESH_MS) refresh();
    };
    window.addEventListener("focus", onReturn);
    document.addEventListener("visibilitychange", onReturn);
    return () => {
      window.clearInterval(interval);
      window.removeEventListener("focus", onReturn);
      document.removeEventListener("visibilitychange", onReturn);
    };
  }, [refresh]);
  // Ctrl K "instruction sheet" opens the sheet, "capacity" or an entry point the capacity panel
  // (review T5): the shell writes `ops_open`; the screen follows it once and clears it.
  const capacityRef = useRef<HTMLElement | null>(null);
  useEffect(() => {
    const follow = () => {
      const url = new URL(window.location.href);
      const wanted = url.searchParams.get("ops_open");
      if (!wanted) return;
      url.searchParams.delete("ops_open");
      window.history.replaceState(window.history.state, "", url);
      if (wanted === "sheet") setDrawer({ kind: "sheet" });
      else if (wanted === "capacity") window.setTimeout(() => {
        capacityRef.current?.scrollIntoView({ block: "nearest" });
        capacityRef.current?.focus();
      }, 0);
    };
    follow();
    window.addEventListener("popstate", follow);
    return () => window.removeEventListener("popstate", follow);
  }, []);
  const firstDay = data?.days[0]?.gas_day ?? null;
  const rolledFor = useRef<string | null>(null);
  useEffect(() => {
    if (!firstDay || rolledFor.current === firstDay) return;
    if (nowMs >= nextGasDayStartMs(firstDay)) {
      rolledFor.current = firstDay;
      refresh();
    }
  }, [firstDay, nowMs, refresh]);

  const shownCount = DAYS_SHOWN[layout];
  const days = useMemo(() => visibleDays(data, start, shownCount), [data, start, shownCount]);
  const end = dataEnd(data, start, shownCount);
  const tracked = useMemo(() => (data?.days ?? []).filter((day) => day.tracked).map((day) => day.gas_day), [data]);
  const chosenSheetDay = sheetDay && tracked.includes(sheetDay) ? sheetDay : defaultSheetDay(data);
  const sheet = useMemo(() => (chosenSheetDay ? instructionSheet(data, chosenSheetDay) : null), [data, chosenSheetDay]);
  const deadlines = useMemo(() => deadlineLines(data, nowMs), [data, nowMs]);
  const next = deadlines.find((line) => !line.passed) ?? null;
  const capacityDay = tracked[1] ?? tracked[0] ?? null;
  const capacity = useMemo(() => (capacityDay ? capacityLines(data, capacityDay) : []), [data, capacityDay]);
  const scope = useMemo(() => simulatedScopeOf((data?.hubs ?? []).flatMap((hub) => hub.rows.filter((row) => row.whose !== "owner").flatMap((row) => Object.values(row.days).map((cell) => cell.simulated)))), [data]);
  const ageMinutes = Number.isFinite(asOfMs) ? Math.max(0, Math.floor((nowMs - asOfMs) / 60_000)) : 0;
  // Review round 3, R1: the screen takes its content's height and the page scrolls; no panel
  // is cut to the window, so no row is ever cut in half behind a panel's edge.
  const glance = layout === "tablet" || layout === "phone";
  const onRow = useCallback((hub: OperationsHubDTO, row: OperationsRowDTO) => setDrawer({ kind: row.cargo_id ? "cargo" : "line", hub: hub.hub, rowKey: row.key }), []);
  const lineOpen = drawer && (drawer.kind === "line" || drawer.kind === "cargo") ? findRow(data, drawer.hub, drawer.rowKey) : null;

  const asOfText = Number.isFinite(asOfMs)
    ? t("ops.as_of", { cet: clockText(asOfMs, nowMs, MARKET_TIME_ZONE, words), uk: clockText(asOfMs, nowMs, UK_TIME_ZONE, words) })
    : "";
  const failure = timeline.error ? failureText(timeline.error, t, "ops.error.timeline") : t("ops.error.timeline");

  const notice =
    state === "stale" ? (
      <p className="nx-errline ops-stale-line" role="status" data-ops-stale="">
        <span>{t("ops.stale", { time: asOfText, age: words.minutes(ageMinutes) })}</span>
        <Button size="sm" variant="quiet" onClick={refresh}>{t("opp.retry")}</Button>
      </p>
    ) : null;

  const lastDayText = end.lastDay ? deskDay(end.lastDay, true) : "";
  const toolbar = (
    <div className="ops-toolbar" data-ops-toolbar="">
      {glance ? null : (
        <>
          {days.length === 0 ? null : <span className="ops-pager">
            <Button size="sm" variant="quiet" aria-label={t("ops.days.prev_n", { count: shownCount })} title={end.atStart ? t("ops.days.start_title") : t("ops.days.prev_n", { count: shownCount })} disabled={end.atStart} onClick={() => setStart((value) => pageStart(data, value, shownCount, -1))}><Icon name="chevron-left" size="sm" /></Button>
            <span className="ops-pager-label" data-ops-days={days.length}>
              {days[0] ? <strong>{t("ops.days.from", { day: deskDay(days[0].gas_day, true) })}</strong> : null}
              <span className="nx-meta" title={t("ops.days.end_title", { count: data?.days.length ?? 0, day: lastDayText })} data-ops-data-end={end.lastDay ?? undefined}>{t("ops.days.shown", { count: days.length })} · {t("ops.days.data_to", { day: lastDayText })}</span>
            </span>
            <Button size="sm" variant="quiet" aria-label={t("ops.days.next_n", { count: shownCount })} title={end.atEnd ? t("ops.days.end_title", { count: data?.days.length ?? 0, day: lastDayText }) : t("ops.days.next_n", { count: shownCount })} disabled={!data || end.atEnd} onClick={() => setStart((value) => pageStart(data, value, shownCount, 1))}><Icon name="chevron-right" size="sm" /></Button>
          </span>}
          <Segmented<SourceFilter> label={t("ops.filter.label")} value={filter} onChange={setFilter} options={SOURCE_FILTERS.map((value) => ({ value, label: t(`ops.filter.${value}`) }))} />
        </>
      )}
      <span className="ops-next" data-ops-next="">
        <span className="nx-meta">{t("ops.next.label")}</span>{" "}
        {next ? <NextText line={next} nowMs={nowMs} t={t} words={words} /> : state === "loading" ? <span className="nx-quiet">{t("ops.reading_short")}</span> : state === "error" ? <span className="nx-quiet">{t("ops.next.unknown")}</span> : <span className="nx-quiet">{t("ops.next.none")}</span>}
      </span>
      {/* When stale, the line above states the age once; the toolbar does not repeat it. */}
      {state === "stale" ? null : <span className="nx-meta ops-asof">{asOfText}{timeline.updating ? ` · ${t("ops.updating")}` : ""}</span>}
    </div>
  );

  const flowsPanel = (
    <section className="nx-pnl ops-flows" aria-labelledby="ops-flows-title" data-ops-panel="flows" data-state={state}>
      <header className="nx-ph">
        <h2 id="ops-flows-title">{t("ops.flows.title")}</h2>
        <span className="nx-meta">{t("ops.flows.meta")}</span>
        <span className="nx-ph-actions">
          <CopyExcelButton t={t} tableId="ops-flows" disabled={!data?.populated} getTable={() => flowsTable(data, days.map((day) => day.gas_day), filter, t)} />
        </span>
      </header>
      <div className="nx-pb ops-flows-pb" tabIndex={0} role="region" aria-labelledby="ops-flows-title">
        {state === "loading" ? (
          <>
            <p className="nx-quiet ops-reading" role="status">{t("ops.reading")}</p>
            <Skeleton rows={8} label={t("ops.reading")} />
          </>
        ) : state === "error" ? (
          <ErrLine text={failure} t={t} onRetry={refresh} />
        ) : state === "empty" ? (
          <div className="ops-empty" data-ops-empty="">
            <p><strong>{t("ops.empty.title")}</strong></p>
            <p>{t("ops.empty.reason")}</p>
            <p className="ops-empty-actions">
              <Button size="sm" variant="secondary" onClick={() => onOpen({ kind: "contracts" })}>{t("ops.empty.add_contract")}</Button>
              <span className="nx-meta">{t("ops.empty.cargoes")}</span>
            </p>
          </div>
        ) : data ? (
          <SimulatedScope scope={scope} notice={t("ops.all_simulated")}>
            <div className={state === "stale" ? "ops-dim" : undefined}>
              <FlowsTable data={data} days={days} filter={filter} capacityDay={capacityDay} t={t} compact={compact} onRow={onRow} />
            </div>
          </SimulatedScope>
        ) : null}
      </div>
      {/* Each hub's balance and its cash-out cost, under the rows (review T10; round 3, R1). */}
      {data && (state === "ready" || state === "stale") ? (
        <div className={`ops-balance-foot${state === "stale" ? " ops-dim" : ""}`} data-ops-balance-foot="">
          <BalanceTable data={data} days={days} filter={filter} t={t} compact={compact} />
        </div>
      ) : null}
      <footer className="nx-pf"><span>{t("ops.flows.foot")}</span></footer>
    </section>
  );

  const deadlinesPanel = (
    <section className="nx-pnl ops-deadlines" aria-labelledby="ops-deadlines-title" data-ops-panel="deadlines">
      <header className="nx-ph">
        <h2 id="ops-deadlines-title">{t("ops.deadlines.title")}</h2>
        <span className="nx-meta">{t("ops.deadlines.meta")}</span>
      </header>
      <div className="nx-pb" tabIndex={0} role="region" aria-labelledby="ops-deadlines-title">
        {state === "loading" ? (
          <p className="nx-quiet" role="status">{t("ops.reading_short")}</p>
        ) : state === "error" ? (
          <ErrLine text={t("ops.error.deadlines")} t={t} onRetry={refresh} />
        ) : deadlines.length === 0 ? (
          <p className="nx-quiet">{t("ops.deadlines.none")}</p>
        ) : (
          <DeadlineList lines={deadlines} nowMs={nowMs} t={t} words={words} limit={DEADLINES_SHOWN[layout]} dim={state === "stale"} />
        )}
      </div>
    </section>
  );

  const sheetPanel = (
    <section className="nx-pnl ops-sheet" aria-labelledby="ops-sheet-title" data-ops-panel="sheet" data-stale={state === "stale" ? "true" : undefined}>
      <header className="nx-ph">
        <h2 id="ops-sheet-title">{chosenSheetDay ? t("ops.sheet.title", { day: deskDay(chosenSheetDay) }) : t("ops.sheet.title_none")}</h2>
      </header>
      <div className="nx-pb ops-sheet-pb">
        {tracked.length > 1 ? (
          <div className="ops-sheet-day">
            <Segmented<string> label={t("ops.sheet.day")} value={chosenSheetDay} onChange={setSheetDay} options={tracked.map((day, index) => ({ value: day, label: `${index === 0 ? t("ops.sheet.today_short") : t("ops.sheet.tomorrow_short")} ${deskDay(day, true)}` }))} />
          </div>
        ) : null}
        {state === "loading" ? (
          <p className="nx-quiet" role="status">{t("ops.reading_short")}</p>
        ) : state === "error" ? (
          <ErrLine text={t("ops.error.sheet")} t={t} onRetry={refresh} />
        ) : sheet ? (
          <SheetBody
            sheet={sheet}
            t={t}
            nowMs={nowMs}
            words={words}
            canRecord={canRecord && !glance && state !== "stale"}
            awaiting={awaiting}
            limit={SHEET_LINES_SHOWN[layout]}
            onOpenSheet={() => setDrawer({ kind: "sheet" })}
            onReview={(target) => setDrawer({ kind: "review", target })}
          />
        ) : (
          <p className="nx-quiet">{t("ops.sheet.nothing")}</p>
        )}
      </div>
      <footer className="nx-pf"><span>{t("ops.sheet.foot")}</span></footer>
    </section>
  );

  const capacityPanel = (
    <section ref={capacityRef} tabIndex={-1} className="nx-pnl ops-capacity" aria-labelledby="ops-capacity-title" data-ops-panel="capacity">
      <header className="nx-ph">
        <h2 id="ops-capacity-title">{capacityDay ? t("ops.capacity.title", { day: deskDay(capacityDay, true) }) : t("ops.capacity.title_none")}</h2>
        <span className="nx-meta">{t("ops.capacity.meta")}</span>
      </header>
      <div className="nx-pb" tabIndex={0} role="region" aria-labelledby="ops-capacity-title">
        {/* The empty sentence only after a read that answered; a failed read says so (review 7). */}
        {state === "loading" ? (
          <p className="nx-quiet" role="status">{t("ops.reading_short")}</p>
        ) : state === "error" ? (
          <ErrLine text={t("ops.error.capacity_timeline")} t={t} onRetry={refresh} />
        ) : (
          <CapacityList lines={capacity} t={t} limit={CAPACITY_SHOWN[layout]} />
        )}
        <p className="ops-gap" data-ops-gap="capacity-stages">{t("ops.capacity.not_recorded")}</p>
      </div>
    </section>
  );

  // 1024 and 390: today's and tomorrow's balance, what is still to buy or sell (review T4).
  const stillToSell = (
    <section className="nx-pnl ops-balance" aria-labelledby="ops-balance-title" data-ops-panel="balance">
      <header className="nx-ph">
        <h2 id="ops-balance-title">{t("ops.balance.title_glance")}</h2>
        <span className="nx-meta">{t("ops.balance.meta_glance")}</span>
      </header>
      <div className="nx-pb">
        {state === "loading" ? (
          <p className="nx-quiet" role="status">{t("ops.reading_short")}</p>
        ) : state === "error" ? (
          <ErrLine text={failure} t={t} onRetry={refresh} />
        ) : state === "empty" ? (
          <p className="nx-quiet">{t("ops.empty.title")}</p>
        ) : data ? (
          <SimulatedScope scope={scope} notice={t("ops.all_simulated")}>
            <div className={state === "stale" ? "ops-dim" : undefined}>
              <BalanceTable data={data} days={glanceDays(data)} filter="all" t={t} compact={compact} glance />
            </div>
          </SimulatedScope>
        ) : null}
      </div>
    </section>
  );

  const readOnly = !canRecord ? <p className="nx-read-only ops-read-only" data-ops-read-only="">{t("ops.read_only")}</p> : null;
  // The plan has its own read and its own states: what to do now, above the flows it changes.
  const planPanel = <WholeBookPanel t={t} language={i18n.language} nowMs={nowMs} />;

  return (
    <div className="ops-screen" data-ops-screen="" data-layout={layout} data-state={state} data-density={compact ? "compact" : undefined} data-drawer={drawer ? drawer.kind : undefined}>
      {glance ? <p className="nx-read-only ops-read-only" data-ops-read-only="glance">{t("ops.glance_note")}</p> : readOnly}
      {notice}
      {toolbar}
      {layout === "phone" ? (
        <>
          {stillToSell}
          {planPanel}
          {deadlinesPanel}
        </>
      ) : layout === "tablet" ? (
        <>
          {stillToSell}
          {deadlinesPanel}
          {planPanel}
          {sheetPanel}
        </>
      ) : (
        <>
          <div className="ops-main">
            {planPanel}
            {flowsPanel}
            {capacityPanel}
          </div>
          <div className="ops-side">
            {deadlinesPanel}
            {sheetPanel}
          </div>
        </>
      )}
      <Drawer
        open={drawer?.kind === "line"}
        title={drawer?.kind === "line" ? lineOpen?.row.label ?? "" : ""}
        meta={drawer?.kind === "line" && lineOpen ? lineMeta(lineOpen.hub, lineOpen.row, t) : undefined}
        size="md"
        onClose={() => setDrawer(null)}
        testId="ops-drawer-line"
        actions={drawer?.kind === "line" && lineOpen ? <LineActions hub={lineOpen.hub} row={lineOpen.row} data={data} t={t} onOpen={onOpen} /> : null}
        footer={<span>{t("ops.drawer.foot")}</span>}
      >
        {drawer?.kind === "line" ? (
          lineOpen && data ? (
            <LineDetail data={data} hub={lineOpen.hub} row={lineOpen.row} nowMs={nowMs} t={t} words={words} canRecord={canRecord && state !== "stale" && !awaiting} onRecorded={afterRecord} />
          ) : (
            <p className="nx-quiet">{t("ops.drawer.gone")}</p>
          )
        ) : null}
      </Drawer>
      <Drawer
        open={drawer?.kind === "cargo"}
        title={drawer?.kind === "cargo" && lineOpen ? t("ops.cargo.title", { terminal: lineOpen.row.label }) : ""}
        meta={drawer?.kind === "cargo" && lineOpen ? lineMeta(lineOpen.hub, lineOpen.row, t) : undefined}
        size="md"
        onClose={() => setDrawer(null)}
        testId="ops-drawer-cargo"
        actions={<Button size="sm" variant="quiet" onClick={() => onOpen({ kind: "book" })}>{t("ops.cargo.open_book")}</Button>}
        footer={<span>{t("ops.cargo.foot")}</span>}
      >
        {drawer?.kind === "cargo" ? (
          lineOpen?.row.cargo_id && data ? <CargoDetail data={data} hub={lineOpen.hub} row={lineOpen.row} cargoId={lineOpen.row.cargo_id} nowMs={nowMs} t={t} words={words} /> : <p className="nx-quiet">{t("ops.drawer.gone")}</p>
        ) : null}
      </Drawer>
      <Drawer
        open={drawer?.kind === "sheet"}
        title={chosenSheetDay ? t("ops.sheet.title", { day: deskDay(chosenSheetDay) }) : ""}
        meta={t("ops.sheet.meta")}
        size="md"
        onClose={() => setDrawer(null)}
        testId="ops-drawer-sheet"
        footer={<span>{t("ops.sheet.foot")}</span>}
      >
        {drawer?.kind === "sheet" && sheet ? <SheetDocument sheet={sheet} t={t} nowMs={nowMs} preparedBy={preparedBy} /> : null}
      </Drawer>
      <Drawer
        open={drawer?.kind === "review"}
        title={drawer?.kind === "review" && chosenSheetDay ? t(drawer.target === "sent" ? "ops.review.title_sent" : "ops.review.title_confirmed", { day: deskDay(chosenSheetDay, true) }) : ""}
        meta={t("ops.review.meta")}
        size="md"
        onClose={() => setDrawer(null)}
        testId="ops-drawer-review"
        footer={<span>{t("ops.sheet.never_sends")}</span>}
      >
        {drawer?.kind === "review" && sheet ? (
          <ReviewRecord key={`${sheet.gasDay}:${drawer.target}`} sheet={sheet} target={drawer.target} nowMs={nowMs} t={t} words={words} canRecord={canRecord && state !== "stale"} awaiting={awaiting} onRecorded={afterRecord} onClose={() => setDrawer(null)} />
        ) : null}
      </Drawer>
    </div>
  );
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

function SimTag({ t }: { t: Translate }) {
  return (
    <span className="ds-cell-mark" data-state="simulated" title={t("ops.sim_long")}>
      <span aria-hidden="true">{t("board.sim")}</span>
      <span className="ds-visually-hidden">{t("ops.sim_long")}</span>
    </span>
  );
}

function hubUnitWord(hub: OperationsHubDTO): string {
  return `${hub.hub} · ${hub.unit}`;
}

function lineMeta(hub: OperationsHubDTO, row: OperationsRowDTO, t: Translate): string {
  // "TTF · TTF" is printed once (review 24).
  return [`${hubAndPoint(hub.hub, row.point)} · ${hub.unit}`, row.book ? t("ops.whose", { book: row.book }) : null, row.whose === "owner" ? t("ops.owner.short", { owner: row.owner ?? "" }) : null].filter(Boolean).join(" · ");
}

function NextText({ line, nowMs, t, words }: { line: DeadlineLine; nowMs: number; t: Translate; words: CountdownWords }) {
  const figure = countdown(line.atMs, nowMs, line.timeZone, words);
  return (
    <span className={`ops-next-text nx-cd-${figure?.tone ?? "neutral"}`}>
      {t(`ops.deadline.${line.kind}`, { hub: line.hub, day: deskDay(line.gasDay), count: line.count })}
      {figure ? ` · ${t("ops.deadline.by", { at: figure.at })}` : ""}
      {figure?.left ? ` · ${words.inTime(figure.left)}` : ""}
    </span>
  );
}

function DeadlineList({ lines, nowMs, t, words, limit, dim }: { lines: DeadlineLine[]; nowMs: number; t: Translate; words: CountdownWords; limit: number; dim: boolean }) {
  const coming = lines.filter((line) => !line.passed);
  const passed = lines.filter((line) => line.passed);
  const shownComing = coming.slice(0, limit);
  const shownPassed = passed.slice(0, Math.max(0, limit - shownComing.length));
  const more = coming.length - shownComing.length + passed.length - shownPassed.length;
  const item = (line: DeadlineLine) => {
    const figure = countdown(line.atMs, nowMs, line.timeZone, words);
    return (
      <li key={line.key} data-deadline-kind={line.kind} data-passed={line.passed ? "true" : undefined}>
        <span className="ops-dl-what">
          <span>{t(`ops.deadline.${line.kind}`, { hub: line.hub, day: deskDay(line.gasDay), count: line.count })}</span>
          {line.labels.length ? <span className="nx-meta" title={line.labels.join(", ")}>{line.labels.slice(0, 2).join(", ")}{line.labels.length > 2 ? ` ${t("ops.more", { count: line.labels.length - 2 })}` : ""}</span> : null}
        </span>
        <span className={`ops-dl-at nx-cd-${line.passed ? "neutral" : figure?.tone ?? "neutral"}`}>
          {/* A passed deadline names its zone too ("passed Thu 13:00 UK"), never a bare clock. */}
          <span>{line.passed ? (figure ? words.passed(figure.at) : "") : t("ops.deadline.by", { at: figure?.at ?? "" })}</span>
          {figure?.left ? <span className="nx-meta">{figure.left}</span> : null}
        </span>
      </li>
    );
  };
  return (
    <div className={dim ? "ops-dim" : undefined}>
      <ul className="ops-dl" data-ops-deadlines="">{shownComing.map(item)}</ul>
      {shownPassed.length ? (
        <>
          <p className="ops-group-head">{t("opp.group.passed")}</p>
          <ul className="ops-dl" data-ops-deadlines="passed">{shownPassed.map(item)}</ul>
        </>
      ) : null}
      {more > 0 ? <p className="nx-meta ops-more" data-more={more}>{t("ops.more", { count: more })}</p> : null}
    </div>
  );
}

function dayHead(day: OperationsTimelineDTO["days"][number], t: Translate): string {
  return day.which === "today" ? t("ops.day.within") : day.which === "tomorrow" ? t("ops.day.ahead") : isWeekend(day.gas_day) ? t("ops.day.weekend") : "";
}

function TableCols({ days }: { days: OperationsTimelineDTO["days"] }) {
  return (
    <colgroup>
      <col className="ops-col-flow" />
      <col className="ops-col-cap" />
      {days.map((day) => <col key={day.gas_day} className={day.which === "tomorrow" ? "ops-col-da" : undefined} />)}
    </colgroup>
  );
}

/** A cell's mismatch in words: both numbers, the difference, the tolerance (review T1). */
function mismatchText(cell: OperationsCellDTO, unit: string, t: Translate): string | null {
  const figures = lineFigures(cell);
  if (!figures.overTolerance || figures.nominated === null) return null;
  return t("ops.mismatch.figures", {
    expected: quantityText(figures.expected, unit, false),
    nominated: quantityText(figures.nominated, unit, false),
    difference: quantityText(figures.difference, unit),
    pct: figures.pct === null ? "–" : Math.round(figures.pct * 10) / 10,
    tolerance: figures.tolerancePct,
    unit,
  });
}

/** The table's rows for the filter, each hub's group head, the owner's gas apart. Memoised: a
 *  clock tick does not redraw it (review 16). */
const FlowsTable = memo(function FlowsTable({ data, days, filter, capacityDay, t, compact, onRow }: {
  data: OperationsTimelineDTO;
  days: OperationsTimelineDTO["days"];
  filter: SourceFilter;
  capacityDay: string | null;
  t: Translate;
  compact: boolean;
  onRow: (hub: OperationsHubDTO, row: OperationsRowDTO) => void;
}) {
  const pills = useSimulatedPills();
  const dayIds = useMemo(() => days.map((day) => day.gas_day), [days]);
  const trackedIds = useMemo(() => new Set(data.days.filter((day) => day.tracked).map((day) => day.gas_day)), [data]);
  const cellOf = (hub: OperationsHubDTO, row: OperationsRowDTO, day: OperationsTimelineDTO["days"][number]) => {
    const cell = row.days[day.gas_day];
    if (!cell) return <td key={day.gas_day} className="ops-num ops-cell" data-which={day.which}><span className="nx-quiet">–</span></td>;
    const word: ReturnType<typeof cellWord> = row.whose === "owner" ? "owner" : cellWord(cell, trackedIds.has(day.gas_day));
    const mismatch = mismatchText(cell, hub.unit, t);
    const figures = mismatch ? lineFigures(cell) : null;
    return (
      <td key={day.gas_day} className="ops-num ops-cell" data-which={day.which} data-word={word} data-mismatch={mismatch ? "true" : undefined} title={[statusTitle(cell, t), mismatch, mismatch ? t("ops.mismatch.next", { expected: quantityText(figures?.expected, hub.unit, false), nominated: quantityText(figures?.nominated, hub.unit, false) }) : null].filter(Boolean).join(" · ")}>
        <span className="ops-qty">
          {quantityText(cell.quantity.value, hub.unit)}
          {cell.simulated && pills ? <SimTag t={t} /> : null}
        </span>
        <span className={`ops-word ops-tone-${wordTone(word)}`}>{t(`ops.word.${word}`)}</span>
        {figures ? <span className="ops-word ops-tone-attn" data-ops-agent="">{t("ops.cell.agent", { quantity: quantityText(figures.nominated, hub.unit, false) })}</span> : null}
      </td>
    );
  };
  return (
    <table className="ops-table" data-ops-table="" data-density={compact ? "compact" : undefined}>
      <TableCols days={days} />
      <thead>
        <tr>
          <th scope="col">{t("ops.col.flow")}</th>
          <th scope="col" className="ops-num">{capacityDay ? t("ops.col.capacity", { day: deskDay(capacityDay) }) : t("ops.col.capacity_none")}</th>
          {days.map((day) => (
            <th key={day.gas_day} scope="col" className="ops-num" data-which={day.which}>
              <span>{deskDay(day.gas_day, true)}</span>
              <span className="ops-th-sub">{dayHead(day, t)}</span>
            </th>
          ))}
        </tr>
      </thead>
      {data.hubs.map((hub) => {
        const rows = filterRows(hub.rows, filter);
        const owners = ownerRows(hub.rows, filter);
        if (!rows.length && !owners.length && filter !== "all") return null;
        const delegated = hub.days.find((day) => day.gas_day === dayIds[0])?.delegated ?? [];
        return (
          <tbody key={hub.hub} data-ops-hub={hub.hub}>
            <tr className="ops-hub-head">
              <th scope="rowgroup" colSpan={2 + days.length}>{hubUnitWord(hub)}</th>
            </tr>
            {rows.map((row) => {
              const capacity = capacityDay ? rowCapacity(hub, row.key, capacityDay) : null;
              return (
                <tr key={row.key} className="ops-row" data-ops-row={row.group} data-cargo={row.cargo_id ?? undefined}>
                  <th scope="row">
                    <button type="button" className="ops-row-button" onClick={() => onRow(hub, row)} title={t("ops.row.open")}>
                      <span className="ops-row-label">{rowTitle(row, t)}</span>
                      <span className="ops-row-sub">{rowSub(row, t)}</span>
                    </button>
                  </th>
                  <td className="ops-num ops-cap">{capacity ? <CapacityCell capacity={capacity} unit={hub.unit} t={t} /> : <span className="nx-quiet" title={t("ops.capacity.none_title")}>–</span>}</td>
                  {days.map((day) => cellOf(hub, row, day))}
                </tr>
              );
            })}
            {filter !== "all" && rows.length ? (
              <tr className="ops-filtered-row" data-ops-filtered={hub.hub}>
                <th scope="row">{t("ops.filtered.row", { filter: t(`ops.filter.${filter}`) })}</th>
                <td />
                {days.map((day) => {
                  const net = filteredNet(hub, filter, day.gas_day);
                  return <td key={day.gas_day} className="ops-num" data-which={day.which}>{net ? quantityText(net.value, hub.unit) : <span className="nx-quiet">–</span>}</td>;
                })}
              </tr>
            ) : null}
            {delegated.length ? (
              <tr className="ops-delegated">
                <td colSpan={2 + days.length}>{delegated.map((item) => t("ops.delegated", { label: item.label, quantity: quantityText(item.quantity.value, hub.unit, false), unit: hub.unit, trader: item.trader_name || item.trader, day: deskDay(dayIds[0]) })).join(" · ")}</td>
              </tr>
            ) : null}
            {owners.length ? (
              <>
                <tr className="ops-owner-head" data-ops-owner-head={hub.hub}>
                  <th scope="rowgroup" colSpan={2 + days.length} title={t("ops.owner.title")}>
                    {owners[0].owner ? t("ops.owner.head", { owner: owners[0].owner }) : t("ops.owner.head_unknown")}
                  </th>
                </tr>
                {owners.map((row) => (
                  <tr key={row.key} className="ops-row ops-owner-row" data-ops-row="owner">
                    <th scope="row">
                      <button type="button" className="ops-row-button" onClick={() => onRow(hub, row)} title={t("ops.owner.title")}>
                        <span className="ops-row-label">{rowTitle(row, t)}</span>
                        <span className="ops-row-sub">{t("ops.owner.short", { owner: row.owner ?? "" })}</span>
                      </button>
                    </th>
                    <td className="ops-num ops-cap"><span className="nx-quiet">–</span></td>
                    {days.map((day) => cellOf(hub, row, day))}
                  </tr>
                ))}
              </>
            ) : null}
          </tbody>
        );
      })}
    </table>
  );
});

/** The cash-out row's label states its assumption (review T17). */
function costLabel(hub: OperationsHubDTO, dayIds: readonly string[], t: Translate): string {
  const cost = hub.days.find((day) => dayIds.includes(day.gas_day) && day.cost_of_nothing && day.cost_of_nothing.basis !== "balanced" && day.cost_of_nothing.rate !== undefined && day.cost_of_nothing.rate !== null)?.cost_of_nothing;
  if (!cost) return t("ops.cost.extra_label");
  const rate = formatMeasure("price", cost.rate ?? null, { bare: true });
  if (cost.basis === "published") return t("ops.cost.extra_published", { rate, unit: cost.rate_unit });
  return t("ops.cost.extra_assumed", { rate, unit: cost.rate_unit });
}

/**
 * Each hub's balance per day, always in view: the net with what is still to buy or sell, and
 * under it the extra cost of leaving it to cash-out. With a filter on, it is the full balance,
 * labelled "all sources" (the filtered net is a row of the table). A provisional day shows its
 * net with its basis and its cost where the server could compute it (review 10, T18).
 */
const BalanceTable = memo(function BalanceTable({ data, days, filter, t, compact, glance = false }: {
  data: OperationsTimelineDTO;
  days: OperationsTimelineDTO["days"];
  filter: SourceFilter;
  t: Translate;
  compact: boolean;
  glance?: boolean;
}) {
  const pills = useSimulatedPills();
  const dayIds = days.map((day) => day.gas_day);
  return (
    <table className={`ops-table ops-balance-table${glance ? " ops-glance" : ""}`} data-ops-glance={glance ? "" : undefined} data-density={compact ? "compact" : undefined}>
      {glance ? null : <TableCols days={days} />}
      <thead className={glance ? undefined : "ds-visually-hidden"}>
        <tr>
          <th scope="col">{t("ops.glance.hub")}</th>
          {glance ? null : <th scope="col" />}
          {days.map((day) => <th key={day.gas_day} scope="col" className="ops-num">{deskDay(day.gas_day, true)}{glance ? <span className="ops-th-sub">{dayHead(day, t)}</span> : null}</th>)}
        </tr>
      </thead>
      <tbody>
        {data.hubs.map((hub) => {
          const provisional = provisionalDays(hub, dayIds);
          return (
            <tr key={hub.hub} className="ops-balance-row" data-ops-balance={hub.hub}>
              <th scope="row">
                <span className="ops-row-label">{hubUnitWord(hub)}</span>
                <span className="ops-row-sub">{filter === "all" ? t("ops.balance.head") : t("ops.balance.all_sources")}</span>
                <span className="ops-row-sub" data-ops-cost-label="">{costLabel(hub, dayIds, t)}</span>
              </th>
              {glance ? null : <td />}
              {days.map((day) => {
                const summary = hub.days.find((item) => item.gas_day === day.gas_day);
                if (!summary) return <td key={day.gas_day} className="ops-num" data-which={day.which}><span className="nx-quiet">–</span></td>;
                const word = balanceWord(summary, provisional.has(day.gas_day));
                const band = bandInUnit(summary);
                const cost = summary.cost_of_nothing;
                const amount = quantityText(Math.abs(summary.net.value), hub.unit, false);
                const wordText = word === "to_sell" ? t("ops.balance.long", { quantity: amount }) : word === "to_buy" ? t("ops.balance.short", { quantity: amount }) : word === "provisional" ? t("ops.balance.provisional_word") : t("ops.balance.in_band");
                return (
                  <td key={day.gas_day} className="ops-num" data-which={day.which} data-balance={word} title={t(`ops.balance.title_${word}`, { band: band === null ? quantityText(summary.band?.mwh ?? null, "MWh/d", false) : quantityText(band, hub.unit, false), unit: band === null ? "MWh/d" : hub.unit })}>
                    <span className="ops-qty">
                      {word === "provisional" ? <span className="ops-provisional">({quantityText(summary.net.value, hub.unit)})</span> : <strong>{quantityText(summary.net.value, hub.unit)}</strong>}
                      {summary.simulated && pills ? <SimTag t={t} /> : null}
                    </span>
                    <span className={`ops-word ops-tone-${word === "to_sell" || word === "to_buy" ? "attn" : "neutral"}`}>{wordText}</span>
                    <span className="ops-word ops-cost" data-ops-cost={cost?.basis ?? "none"} title={cost ? costTitle(cost, t) + (word === "provisional" ? ` · ${t("ops.cost.provisional_title")}` : "") : undefined}>
                      {!cost ? (
                        <span className="nx-quiet">–</span>
                      ) : cost.basis === "balanced" ? (
                        t("ops.cost.cash_out", { money: moneyText(0, cost.currency ?? hub.currency) })
                      ) : cost.value === null ? (
                        <NoSource title={cost.reason ?? t("ops.cost.missing")}>{t("ops.cost.not_computed")}</NoSource>
                      ) : (
                        <>
                          {t("ops.cost.cash_out", { money: moneyText(cost.value, cost.currency) })}
                          {summary.simulated && pills ? <SimTag t={t} /> : null}
                        </>
                      )}
                    </span>
                  </td>
                );
              })}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
});

function isWeekend(day: string): boolean {
  const date = new Date(`${day}T12:00:00Z`);
  return date.getUTCDay() === 0 || date.getUTCDay() === 6;
}

/** A trade row by its direction, its counterparty or venue, and its count (review 23). */
function tradeTitle(row: OperationsRowDTO, t: Translate): string {
  const parts = tradeRowParts(row);
  const side = t(`ops.row.${parts.side}`);
  if (parts.name) return t("ops.row.trade_named", { side, name: parts.name });
  // Several trades: how many and with how many counterparties ("3 trades · 2 counterparties").
  const trades = parts.counterparties > 1 ? `${t("ops.row.trades", { count: parts.count })} · ${t("ops.row.counterparties", { count: parts.counterparties })}` : t("ops.row.trades", { count: parts.count });
  return t("ops.row.trade_count", { side, count: parts.count, trades });
}

function rowTitle(row: OperationsRowDTO, t: Translate): string {
  switch (row.group) {
    case "entry":
      return row.point ? t("ops.row.entry", { point: row.point }) : row.label;
    case "send_out":
      // A cargo's plan and a slot's assumed rate at one terminal are two lines: say which.
      return t(row.cargo_id ? "ops.row.cargo_send_out" : "ops.row.slot_send_out", { terminal: row.label });
    case "storage":
      return t(row.direction === "in" ? "ops.row.withdrawal" : "ops.row.injection", { label: row.label });
    case "trades":
      return tradeTitle(row, t);
    default:
      return row.label;
  }
}

function rowSub(row: OperationsRowDTO, t: Translate): string {
  const title = rowTitle(row, t);
  const parts = [
    row.group === "trades" ? (row.venue ? t(`ops.row.venue.${row.venue}`, { defaultValue: row.venue }) : null) : row.label !== title ? row.label : null,
    row.group === "trades" && !row.prompt_trade ? t("ops.row.trades", { count: tradeRowParts(row).count }) : null,
    row.book ? t("ops.whose", { book: row.book }) : null,
  ];
  return parts.filter(Boolean).join(" · ");
}

/**
 * What the expected quantity is, in words: with a status the contract quantity is the
 * expectation (T18); an outage's cut names the contract quantity, what the outage took and the
 * asset (review round 3, R2: "contract quantity" was written beside 21,058 when the contract
 * quantity is 81,891); a split line names the whole line the agent nominates.
 */
function basisText(cell: OperationsCellDTO, t: Translate): string {
  const figures = lineFigures(cell);
  const unit = cell.quantity.unit;
  const parts = [figures.outage
    ? t("ops.basis.less_outage", { contract: quantityText(figures.outage.contract, unit, false), cut: quantityText(figures.outage.cut, unit, false), expected: quantityText(figures.expected, unit, false), unit, asset: figures.outage.asset })
    : t(cell.status && cell.basis === "contract_quantity" ? "ops.basis.contract_quantity_tracked" : `ops.basis.${figures.basis}`, { defaultValue: figures.basis })];
  if (figures.whole !== null) parts.push(t("ops.basis.whole_line", { whole: quantityText(figures.whole, unit, false), unit }));
  return parts.join(" · ");
}

function statusTitle(cell: OperationsCellDTO, t: Translate): string {
  const status = cell.status;
  const parts = [basisText(cell, t)];
  if (status) {
    if (status.origin === "import") parts.push(status.by ? t("ops.status.by_agent_named", { by: status.by }) : t("ops.status.by_agent"));
    else if (status.origin === "manual" && status.by) parts.push(t("ops.status.by_hand", { by: status.by }));
  }
  for (const adjustment of cell.adjustments) parts.push(t("ops.status.outage", { asset: adjustment.asset, share: adjustment.share_out_pct }));
  return parts.join(" · ");
}

function costTitle(cost: NonNullable<OperationsHubDTO["days"][number]["cost_of_nothing"]>, t: Translate): string {
  if (cost.basis === "published") return t("ops.cost.title_published", { day: deskDay(cost.published_gas_day ?? ""), publisher: cost.published_publisher ?? cost.published_source ?? "", rate: cost.rate, unit: cost.rate_unit });
  if (cost.basis === "assumption") return t("ops.cost.title_assumption", { set: cost.assumption_set ?? "", rate: cost.rate, unit: cost.rate_unit });
  return cost.reason ?? "";
}

/** Held against needed in the hub's unit; the booking's own unit on demand (review 21). */
function CapacityCell({ capacity, unit, t }: { capacity: ReturnType<typeof rowCapacity> & object; unit: string; t: Translate }) {
  const { booking, needed, held, short } = capacity;
  const facility = booking.facility_name || booking.facility_id;
  if (!held) return <span title={t("ops.capacity.unit_title", { unit: booking.held.unit })}>{t("ops.capacity.held_only", { quantity: quantityText(booking.held.value, booking.held.unit, false), unit: booking.held.unit })}</span>;
  const isShort = (short?.value ?? 0) > 0.5;
  return (
    <span className={isShort ? "ops-tone-attn" : undefined} data-ops-capacity-cell="" title={t("ops.capacity.cell_title2", { facility, booked: quantityText(booking.held.value, booking.held.unit, false), bookedUnit: booking.held.unit, held: quantityText(held.value, unit, false), needed: quantityText(Math.abs(needed.value), unit, false), unit })}>
      {t("ops.capacity.cell", { held: quantityText(held.value, unit, false), needed: quantityText(Math.abs(needed.value), unit, false) })}
    </span>
  );
}

function bookedText(line: CapacityLine): string {
  const booked = `${quantityText(line.booking.held.value, line.booking.held.unit, false)} ${line.booking.held.unit}`;
  // The booking in its own unit, with the hub unit's equivalent beside it (Easington kWh/d → th/d).
  if (line.held && line.held.unit !== line.booking.held.unit) return `${booked} (${quantityText(line.held.value, line.held.unit, false)} ${line.held.unit})`;
  return booked;
}

function CapacityList({ lines, t, limit }: { lines: readonly CapacityLine[]; t: Translate; limit: number }) {
  // Whole rows only, the rest counted and opened on request (review round 3, R1).
  const [all, setAll] = useState(false);
  if (!lines.length) return <p className="nx-quiet">{t("ops.capacity.none_held")}</p>;
  const shown = all ? lines : lines.slice(0, limit);
  const more = lines.length - shown.length;
  return (
    <>
    <table className="ops-cap-table" data-ops-capacity="">
      <thead>
        <tr>
          <th scope="col">{t("ops.capacity.col.facility")}</th>
          <th scope="col">{t("ops.capacity.col.kind")}</th>
          <th scope="col" className="ops-num">{t("ops.capacity.col.held")}</th>
          <th scope="col" className="ops-num">{t("ops.capacity.col.needed")}</th>
          <th scope="col" className="ops-num">{t("ops.capacity.col.short")}</th>
        </tr>
      </thead>
      <tbody>
        {shown.map((line) => (
          <tr key={`${line.booking.booking_id}:${line.hub}`} data-ops-capacity-paired={line.paired ? "true" : "false"}>
            <th scope="row">
              <span>{line.booking.facility_name || line.booking.facility_id}</span>
              <span className="nx-meta"> · {line.paired ? `${line.hub} · ${line.rows.join(", ")}` : <span title={t("ops.capacity.unpaired_title")}>{t("ops.capacity.unpaired")}</span>}</span>
            </th>
            <td>{t(`ops.capacity.kind.${line.booking.facility_kind}`, { defaultValue: line.booking.facility_kind })}{line.booking.direction ? ` · ${t(`ops.capacity.kind.${line.booking.direction.toLowerCase()}`, { defaultValue: line.booking.direction.toLowerCase() })}` : ""}</td>
            <td className="ops-num">{bookedText(line)}</td>
            <td className="ops-num">{line.needed ? `${quantityText(Math.abs(line.needed.value), line.unit, false)} ${line.unit}` : "–"}</td>
            <td className="ops-num">{!line.short ? "–" : line.short.value > 0.5 ? <span className="ops-tone-attn">{quantityText(line.short.value, line.unit, false)} {line.unit}</span> : t("ops.capacity.covered")}</td>
          </tr>
        ))}
      </tbody>
    </table>
    {more > 0 ? <p className="ops-more-line"><Button size="sm" variant="quiet" data-more={more} onClick={() => setAll(true)}>{t("ops.more", { count: more })}</Button></p> : null}
    </>
  );
}

function SheetBody({ sheet, t, nowMs, words, canRecord, awaiting, limit, onOpenSheet, onReview }: {
  sheet: InstructionSheet;
  t: Translate;
  nowMs: number;
  words: CountdownWords;
  canRecord: boolean;
  awaiting: boolean;
  limit: number;
  onOpenSheet: () => void;
  onReview: (target: "sent" | "confirmed") => void;
}) {
  const toSend = linesToRecord(sheet, "sent");
  const toConfirm = linesToRecord(sheet, "confirmed");
  if (sheet.stage === "empty") return <p className="nx-quiet">{t("ops.sheet.nothing")}</p>;
  // Lines needing the trader first (a mismatch, to instruct), then the rest; the list ends on a
  // whole line with "N more" (the full sheet opens in the drawer).
  const ordered = [...sheet.lines].sort((a, b) => sheetRank(a) - sheetRank(b));
  const shown = ordered.slice(0, limit);
  const more = sheet.lines.length - shown.length;
  const manual = sheet.lastManual;
  const manualAt = manual ? clockText(Date.parse(manual.atUtc), nowMs, hubZone(manual.hub), words) : "";
  // The Sent step is current only once something is sent; "by a person" names them when known.
  const sentState = sheet.sent === 0 ? "todo" : sheet.toInstruct > 0 ? "now" : "done";
  const sentDetail = sheet.sent === 0
    ? t("ops.sheet.step.sent_none", { count: sheet.toInstruct })
    : manual
      ? t("ops.sheet.step.sent_by", { by: manual.by, at: manualAt, sent: sheet.sent, count: sheet.lines.length })
      : t("ops.sheet.step.sent_some", { sent: sheet.sent, count: sheet.lines.length });
  return (
    <div className="ops-sheet-body">
      <div className="ops-sheet-scroll" tabIndex={0} role="region" aria-label={t("ops.sheet.steps")}>
      <StepSequence
        label={t("ops.sheet.steps")}
        steps={[
          { id: "prepared", title: t("ops.sheet.step.prepared"), detail: t("ops.sheet.step.prepared_detail", { count: sheet.lines.length }), state: "done" },
          { id: "sent", title: t("ops.sheet.step.sent"), detail: sentDetail, state: sentState },
          { id: "confirmed", title: t("ops.sheet.step.confirmed"), detail: t("ops.sheet.step.confirmed_detail", { confirmed: sheet.confirmed, count: sheet.lines.length }), state: sheet.stage === "confirmed" ? "done" : sheet.stage === "sent" ? "now" : "locked" },
        ]}
      />
      <ul className="ops-sheet-lines" data-ops-sheet="">
        {shown.map((line) => {
          const word = statusWord(line.status);
          const zone = hubZone(line.hub);
          return (
            <li key={`${line.ref}:${line.step}`} data-status={line.status} data-mismatch={line.mismatch?.over_tolerance ? "true" : undefined}>
              <span className="ops-sheet-what">
                <span>{sheetLineLabel(line, t)}{line.simulated ? <SimTag t={t} /> : null}</span>
                <span className="nx-meta">{hubAndPoint(line.hub, line.point)}{line.origin === "manual" && line.by && line.atUtc ? ` · ${t("ops.sheet.by", { by: line.by, at: clockText(Date.parse(line.atUtc), nowMs, zone, words) })}` : line.origin === "import" && line.atUtc ? ` · ${line.by ? t("ops.sheet.by_import", { by: line.by, at: clockText(Date.parse(line.atUtc), nowMs, zone, words) }) : t("ops.sheet.by_agent", { at: clockText(Date.parse(line.atUtc), nowMs, zone, words) })}` : ""}</span>
                {line.mismatch?.over_tolerance && line.nominated !== null ? <span className="ops-tone-attn">{t("ops.mismatch.short", { nominated: quantityText(line.nominated, line.unit, false), expected: quantityText(line.quantity.value, line.unit, false), unit: line.unit })}</span> : null}
              </span>
              <span className="ops-num ops-qty">{quantityText(line.quantity.value, line.unit, false)} <span className="nx-meta">{line.unit}</span></span>
              <span className={`ops-word ops-tone-${wordTone(word)}`}>{word ? t(`ops.word.${word}`) : line.status}</span>
            </li>
          );
        })}
      </ul>
      {more > 0 ? <p className="nx-meta ops-more" data-more={more}>{t("ops.more", { count: more })}</p> : null}
      {sheet.trades.length ? <p className="nx-meta">{t("ops.sheet.trades", { hubs: [...new Set(sheet.trades.map((trade) => trade.hub))].map((hub) => `${hub} ${t("ops.sheet.trade_count", { count: sheet.trades.filter((trade) => trade.hub === hub).reduce((total, trade) => total + trade.trades, 0) })}`).join(" · ") })}</p> : null}
      {sheet.offSheet.length ? <p className="nx-meta" data-ops-off-sheet={sheet.offSheet.length}>{t("ops.sheet.not_on_sheet", { count: sheet.offSheet.length })}</p> : null}
      {manual ? <p className="nx-meta" data-ops-colleague="">{t("ops.sheet.last_manual", { by: manual.by, at: manualAt })}</p> : null}
      </div>
      {awaiting ? <p className="nx-meta" role="status" data-ops-awaiting="">{t("ops.review.waiting")}</p> : null}
      <p className="ops-sheet-actions">
        <Button size="sm" variant="secondary" onClick={onOpenSheet}>{t("ops.sheet.open")}</Button>
        {canRecord ? (
          <>
            <Button size="sm" variant="primary" disabled={!toSend.length || awaiting} onClick={() => onReview("sent")} title={toSend.length ? t("ops.sheet.record_sent_title", { count: toSend.length }) : t("ops.sheet.all_sent")}>{t("ops.sheet.review_sent")}</Button>
            <Button size="sm" variant="secondary" disabled={!toConfirm.length || awaiting} onClick={() => onReview("confirmed")} title={toConfirm.length ? t("ops.sheet.record_confirmed_title", { count: toConfirm.length }) : t("ops.sheet.none_to_confirm")}>{t("ops.sheet.review_confirmed")}</Button>
          </>
        ) : null}
      </p>
    </div>
  );
}

function sheetRank(line: InstructionSheet["lines"][number]): number {
  if (line.mismatch?.over_tolerance) return 0;
  if (line.status === "to_send") return 1;
  if (line.status === "sent") return 2;
  return 3;
}

/**
 * The review before a record (review T3): every line with a box, ticked when it is not yet at the
 * status and not in mismatch; for a confirmation, the quantity per line (the instructed one,
 * editable); a warning where the cut-off has passed; one button; one batch write; per line what
 * happened, a retry of what was not recorded, and a revert of what was.
 */
function ReviewRecord({ sheet, target, nowMs, t, words, canRecord, awaiting, onRecorded, onClose }: {
  sheet: InstructionSheet;
  target: "sent" | "confirmed";
  nowMs: number;
  t: Translate;
  words: CountdownWords;
  canRecord: boolean;
  awaiting: boolean;
  onRecorded: () => void;
  onClose: () => void;
}) {
  const initial = useMemo(() => reviewLines(sheet, target, nowMs), [sheet, target, nowMs]);
  const [checked, setChecked] = useState<Record<string, boolean>>(() => Object.fromEntries(initial.map((item) => [item.line.ref, item.checked])));
  const [quantities, setQuantities] = useState<Record<string, string>>(() => Object.fromEntries(initial.map((item) => [item.line.ref, String(item.quantity)])));
  const [phase, setPhase] = useState<"review" | "recording" | "done">("review");
  const [outcomes, setOutcomes] = useState<BatchLineOutcome[]>([]);
  const [reverted, setReverted] = useState<Record<string, string>>({});
  const [failed, setFailed] = useState<string | null>(null);
  const review: ReviewLine[] = initial.map((item) => ({ ...item, checked: Boolean(checked[item.line.ref]) && item.blocked === null, quantity: Number(quantities[item.line.ref] ?? item.quantity) }));
  const ticked = review.filter((item) => item.checked && item.blocked === null);
  const invalid = ticked.some((item) => !Number.isFinite(item.quantity) || item.quantity < 0);

  const run = async (items: BatchItem[]) => {
    setPhase("recording");
    setFailed(null);
    try {
      const response = await api.recordGasDayStatusBatch(items);
      setOutcomes((current) => mergeOutcomes(current, batchOutcome(sheet, items, response.data)));
    } catch (error) {
      // Nothing came back: every line of this write is reported as not answered, to retry.
      setFailed(t("ops.sheet.record_failed", { reason: error instanceof Error ? error.message : String(error) }));
      setOutcomes((current) => mergeOutcomes(current, batchOutcome(sheet, items, null)));
    } finally {
      setPhase("done");
      onRecorded();
    }
  };
  const lastItems = useRef<BatchItem[]>([]);
  const start = () => {
    const items = batchItems(sheet, target, review);
    lastItems.current = items;
    void run(items);
  };
  const retry = () => {
    const open = new Set(outcomes.filter((item) => item.outcome === "refused" || item.outcome === "not_answered").map((item) => item.ref));
    void run(lastItems.current.filter((item) => open.has(item.line_ref)));
  };
  const revert = async (outcome: BatchLineOutcome) => {
    try {
      await api.recordGasDayStatus({ gas_day: sheet.gasDay, line_ref: outcome.ref, step: outcome.step, status: outcome.before, quantity_mwh: null, note: `reverted from ${target} by hand` });
      setReverted((current) => ({ ...current, [outcome.ref]: outcome.before }));
      onRecorded();
    } catch (error) {
      setFailed(t("ops.sheet.record_failed", { reason: error instanceof Error ? error.message : String(error) }));
    }
  };
  const statusText = (status: string) => {
    const word = statusWord(status);
    return word ? t(`ops.word.${word}`) : status;
  };

  if (phase !== "review") {
    const counts = { recorded: outcomes.filter((item) => item.outcome === "recorded").length, unchanged: outcomes.filter((item) => item.outcome === "unchanged").length, failed: outcomes.filter((item) => item.outcome === "refused" || item.outcome === "not_answered").length };
    return (
      <div className="ops-review" data-ops-review={phase}>
        {phase === "recording" ? <p role="status" className="ops-review-progress">{t("ops.review.recording", { count: lastItems.current.length })}</p> : <p role="status" data-ops-review-summary="">{t("ops.review.summary", counts)}</p>}
        {failed ? <p className="nx-errline" role="alert">{failed}</p> : null}
        <ul className="ops-review-outcomes" data-ops-review-outcomes="">
          {outcomes.map((item) => (
            <li key={item.ref} data-outcome={item.outcome}>
              <span className="ops-sheet-what">
                <span>{item.label}</span>
                <span className="nx-meta">{item.hub}</span>
              </span>
              <span className={`ops-word ops-tone-${item.outcome === "recorded" || item.outcome === "unchanged" ? "ok" : "attn"}`}>
                {reverted[item.ref] ? (reverted[item.ref] === "to_send" ? t("ops.review.reverted_to_send") : t("ops.review.reverted", { status: statusText(reverted[item.ref]) })) : t(`ops.review.outcome.${item.outcome}`, { reason: item.message ?? "" })}
              </span>
              {item.outcome === "recorded" && !reverted[item.ref] ? <Button size="sm" variant="quiet" disabled={awaiting} onClick={() => void revert(item)}>{item.before === "to_send" ? t("ops.review.revert_to_send") : t("ops.review.revert", { status: statusText(item.before) })}</Button> : <span />}
            </li>
          ))}
        </ul>
        <p className="ops-sheet-actions">
          {counts.failed ? <Button size="sm" variant="primary" disabled={phase === "recording" || awaiting} onClick={retry}>{t("ops.review.retry", { count: counts.failed })}</Button> : null}
          <Button size="sm" variant="secondary" onClick={onClose}>{t("ops.review.done")}</Button>
        </p>
        {awaiting ? <p className="nx-meta" role="status">{t("ops.review.waiting")}</p> : null}
      </div>
    );
  }
  return (
    <div className="ops-review" data-ops-review="review">
      <ul className="ops-review-lines">
        {review.map((item) => {
          const { line } = item;
          const deadline = line.deadlineUtc ? Date.parse(line.deadlineUtc) : NaN;
          return (
            <li key={line.ref} data-blocked={item.blocked ?? undefined}>
              <label className="ops-review-check">
                <input type="checkbox" checked={item.checked} disabled={item.blocked !== null || !canRecord} onChange={(event) => setChecked((current) => ({ ...current, [line.ref]: event.target.checked }))} />
                <span className="ops-sheet-what">
                  <span>{sheetLineLabel(line, t)}{line.simulated ? <SimTag t={t} /> : null}</span>
                  <span className="nx-meta">{hubAndPoint(line.hub, line.point)} · {statusText(line.status)}</span>
                  {item.blocked ? <span className="ops-tone-attn">{t(`ops.review.blocked.${item.blocked}`, { status: statusText(line.status) })}</span> : null}
                  {item.cutoffPassed && item.blocked === null ? <span className="ops-tone-attn" data-ops-cutoff-passed="">{t("ops.review.cutoff_passed", { at: clockText(deadline, nowMs, hubZone(line.hub), words) })}</span> : null}
                </span>
              </label>
              {target === "confirmed" && item.blocked === null ? (
                <label className="ops-review-qty">
                  <span className="ds-visually-hidden">{t("ops.review.quantity_label", { unit: line.unit })}</span>
                  <input type="text" inputMode="decimal" value={quantities[line.ref] ?? ""} onChange={(event) => setQuantities((current) => ({ ...current, [line.ref]: event.target.value.replace(/,/g, "") }))} aria-label={t("ops.review.quantity_label", { unit: line.unit })} />
                  <span className="nx-meta">{line.unit}</span>
                </label>
              ) : (
                <span className="ops-num ops-qty">{quantityText(line.quantity.value, line.unit, false)} <span className="nx-meta">{line.unit}</span></span>
              )}
            </li>
          );
        })}
      </ul>
      <p className="ops-sheet-actions">
        <Button size="sm" variant="primary" disabled={!canRecord || !ticked.length || invalid || awaiting} onClick={start}>{ticked.length ? t(target === "sent" ? "ops.review.confirm_sent" : "ops.review.confirm_confirmed", { count: ticked.length }) : t("ops.review.none")}</Button>
        <Button size="sm" variant="quiet" onClick={onClose}>{t("ops.review.cancel")}</Button>
      </p>
      {awaiting ? <p className="nx-meta" role="status">{t("ops.review.waiting")}</p> : null}
    </div>
  );
}

function mergeOutcomes(current: BatchLineOutcome[], next: BatchLineOutcome[]): BatchLineOutcome[] {
  const byRef = new Map(current.map((item) => [item.ref, item]));
  for (const item of next) {
    const known = byRef.get(item.ref);
    // A retry keeps what the line was before the first record (its revert target).
    byRef.set(item.ref, known ? { ...item, before: known.before } : item);
  }
  return [...byRef.values()];
}

/** A sheet line's name: a cargo's send-out and a slot's at one terminal are told apart (R14). */
function sheetLineLabel(line: SheetLine, t: Translate): string {
  if (line.group !== "send_out") return line.label;
  return t(line.cargoId ? "ops.row.cargo_send_out" : "ops.row.slot_send_out", { terminal: line.label });
}

function sheetWords(t: Translate, words: CountdownWords): SheetWords {
  return {
    lineLabel: (line) => sheetLineLabel(line, t),
    title: t("ops.sheet.doc_title_plain"),
    simulatedFirst: t("ops.sheet.doc.simulated_first"),
    product: t("ops.sheet.doc.product"),
    shipper: (books) => t("ops.sheet.doc.shipper", { shipper: books }),
    gasDay: (day) => t("ops.sheet.doc.gas_day", { day }),
    zones: (zones) => t("ops.sheet.doc.zones", { zones }),
    prepared: (at, by) => t("ops.sheet.doc.prepared", { at, by: by || "–" }),
    columns: {
      gasDay: t("ops.sheet.col.gas_day"),
      hub: t("ops.sheet.col.hub"),
      point: t("ops.sheet.col.point"),
      flow: t("ops.sheet.col.flow"),
      direction: t("ops.sheet.col.direction"),
      quantity: t("ops.sheet.col.quantity"),
      unit: t("ops.sheet.col.unit"),
      deadline: t("ops.sheet.col.deadline"),
      basis: t("ops.sheet.col.basis"),
      simulated: t("ops.sheet.col.simulated"),
      status: t("ops.sheet.col.status"),
    },
    noPoint: t("ops.sheet.no_point"),
    direction: (line) => t(line.group === "storage" ? (line.direction === "in" ? "ops.sheet.dir.withdraw" : "ops.sheet.dir.inject") : line.direction === "in" ? "ops.sheet.dir.in" : "ops.sheet.dir.out"),
    basisWord: (basis, line) => line?.outage
      ? t("ops.sheet.basis.less_outage", { contract: quantityText(line.outage.contract, line.unit, false), cut: quantityText(line.outage.cut, line.unit, false), asset: line.outage.asset })
      : t(`ops.sheet.basis.${basis}`, { defaultValue: basis }),
    dayText: (day) => localDayWithYear(day, i18n.language),
    timeText: (ms, hub) => localHubTime(ms, hub, i18n.language, words),
    statusWord: (status) => {
      const word = statusWord(status);
      return word ? t(`ops.word.${word}`) : status;
    },
    simulatedMark: t("ops.sheet.sim_mark"),
    total: (hub) => t("ops.sheet.total", { hub }),
    tradeLabel: (trade) => t("ops.sheet.trade_notice", { side: t(`ops.row.${trade.direction === "in" ? "bought" : "sold"}`), name: trade.name || t(`ops.row.venue.${trade.venue ?? "exchange"}`, { defaultValue: trade.venue ?? "" }), trades: t("ops.row.trades", { count: trade.trades }) }),
    tradeBasis: t("ops.sheet.trade_basis"),
    offSheetHead: t("ops.sheet.off_head"),
    offSheet: (line) => t(`ops.sheet.off.${line.reason}`, { label: line.label, owner: line.owner ?? "" }),
  };
}

function SheetDocument({ sheet, t, nowMs, preparedBy }: { sheet: InstructionSheet; t: Translate; nowMs: number; preparedBy: string }) {
  const [withStatus, setWithStatus] = useState(false);
  // The sheet is fixed at the moment it is opened ("prepared 09:12 CET by …").
  const [preparedMs] = useState(nowMs);
  const countdownWords = useCountdownWords();
  const text = sheetTable(sheet, sheetWords(t, countdownWords), { preparedMs, preparedBy, shipper: null, withStatus });
  const lines = text.split("\n").map((line) => line.split("\t"));
  const headerIndex = lines.findIndex((row) => row.length > 3);
  const head = lines.slice(0, Math.max(0, headerIndex)).filter((row) => row.join("").trim());
  const columns = headerIndex >= 0 ? lines[headerIndex] : [];
  const offIndex = lines.findIndex((row, index) => index > headerIndex && row.length === 1 && row[0] === t("ops.sheet.off_head"));
  const body = lines.slice(headerIndex + 1, offIndex > 0 ? offIndex : undefined).filter((row) => row.join("").trim());
  const off = offIndex > 0 ? lines.slice(offIndex + 1).filter((row) => row.join("").trim()) : [];
  const quantityColumn = 5;
  // The gas day, the hub, the unit and the cut-off each read on one line (round 3, R1).
  const NOWRAP_COLUMNS = new Set([0, 1, 6, 7]);
  // The flow and its basis read as a phrase: the table scrolls sideways before they are
  // squeezed to a word a line (review round 4).
  const WIDE_COLUMNS = new Set([3, 8]);
  const download = () => {
    const blob = new Blob([text], { type: "text/tab-separated-values;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `instruction-sheet-${sheet.gasDay}.tsv`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const copy = () => {
    void navigator.clipboard?.writeText(text).then(() => showToast(t("ops.sheet.copied")));
  };
  return (
    <div className="ops-sheet-doc" data-ops-sheet-doc="">
      {head.map((row, index) => <p key={index} className={index === 0 && sheet.simulated ? "ops-tone-attn ops-sheet-head" : "nx-meta ops-sheet-head"}>{row[0]}</p>)}
      <label className="ops-sheet-option">
        <input type="checkbox" checked={withStatus} onChange={(event) => setWithStatus(event.target.checked)} />
        <span>{t("ops.sheet.with_status")}</span>
      </label>
      {/* What is copied, shown as a table: the same rows and cells as the tab-separated text. */}
      <div className="ops-sheet-pre" tabIndex={0} role="region" aria-label={t("ops.sheet.doc_title_plain")}>
        <table className="ops-sheet-table">
          <thead>
            <tr>{columns.map((cell, index) => <th key={index} scope="col" className={index === quantityColumn ? "ops-num" : undefined}>{cell}</th>)}</tr>
          </thead>
          <tbody>
            {body.map((row, rowIndex) => (
              <tr key={rowIndex} data-ops-sheet-total={row[3]?.startsWith(t("ops.sheet.total", { hub: row[1] })) ? "true" : undefined}>{row.map((cell, index) => <td key={index} className={index === quantityColumn ? "ops-num ops-nowrap" : NOWRAP_COLUMNS.has(index) ? "ops-nowrap" : WIDE_COLUMNS.has(index) ? "ops-sheet-wide" : undefined}>{cell}</td>)}</tr>
            ))}
          </tbody>
        </table>
      </div>
      {off.length ? (
        <>
          <p className="ops-group-head">{t("ops.sheet.off_head")}</p>
          <ul className="ops-off-sheet" data-ops-off-sheet-list="">{off.map((row, index) => <li key={index}>{row.join(" · ")}</li>)}</ul>
        </>
      ) : null}
      <p className="ops-sheet-actions">
        <Button size="sm" variant="secondary" onClick={copy}>{t("ops.sheet.copy")}</Button>
        <Button size="sm" variant="secondary" onClick={download}>{t("ops.sheet.download")}</Button>
      </p>
      <p className="nx-meta">{t("ops.sheet.never_sends")}</p>
    </div>
  );
}

/** The line drawer's head actions: its storage plan, its contract in Nominations (an assessment). */
function LineActions({ hub, row, data, t, onOpen }: { hub: OperationsHubDTO; row: OperationsRowDTO; data: OperationsTimelineDTO | undefined; t: Translate; onOpen: (target: OpsTarget) => void }) {
  if (row.group === "storage") return <Button size="sm" variant="quiet" onClick={() => onOpen({ kind: "storage" })}>{t("ops.drawer.open_storage")}</Button>;
  if (!row.ref.startsWith("contract:")) return null;
  const tomorrow = data?.days.find((day) => day.which === "tomorrow")?.gas_day ?? data?.days[0]?.gas_day ?? "";
  const cell = row.days[tomorrow];
  // The Nominations assessment opens on this contract with the line's expected quantity (T16).
  const quantityMwh = cell ? Math.abs(cell.status?.expected?.mwh ?? cell.quantity.mwh) : null;
  return <Button size="sm" variant="quiet" onClick={() => onOpen({ kind: "nominations", contract: row.ref.slice("contract:".length), quantityMwh, gasDay: tomorrow })} title={hub.hub}>{t("ops.drawer.open_nominations")}</Button>;
}

function LineDetail({ data, hub, row, nowMs, t, words, canRecord, onRecorded }: { data: OperationsTimelineDTO; hub: OperationsHubDTO; row: OperationsRowDTO; nowMs: number; t: Translate; words: CountdownWords; canRecord: boolean; onRecorded: () => void }) {
  const pills = useSimulatedPills();
  const zone = hubZone(hub.hub);
  const tracked = new Set(data.days.filter((day) => day.tracked).map((day) => day.gas_day));
  const shownDays = data.days.filter((day) => row.days[day.gas_day]);
  const mismatches = shownDays.filter((day) => tracked.has(day.gas_day) && lineFigures(row.days[day.gas_day]).overTolerance);
  const renominable = row.whose !== "owner" && shownDays.some((day) => tracked.has(day.gas_day) && row.days[day.gas_day].status);
  return (
    <div className="ops-line-detail">
      {row.whose === "owner" ? <p className="ops-gap" data-ops-owner-note="">{t("ops.owner.title")}</p> : null}
      {mismatches.map((day) => (
        <MismatchBlock key={day.gas_day} hub={hub} row={row} gasDay={day.gas_day} t={t} canRecord={canRecord} onRecorded={onRecorded} />
      ))}
      <div className="ops-detail-scroll" tabIndex={0} role="region" aria-label={row.label}>
        <table className="ops-detail-table" data-ops-line-detail="">
          <colgroup>
            <col className="ops-col-day" />
            <col className="ops-col-qty" />
            <col className="ops-col-qty" />
            <col />
            <col className="ops-col-next" />
          </colgroup>
          <thead>
            <tr>
              <th scope="col">{t("ops.detail.day")}</th>
              <th scope="col" className="ops-num">{t("ops.detail.expected", { unit: hub.unit })}</th>
              <th scope="col" className="ops-num">{t("ops.detail.agent", { unit: hub.unit })}</th>
              <th scope="col">{t("ops.detail.status")}</th>
              <th scope="col">{t("ops.detail.next")}</th>
            </tr>
          </thead>
          <tbody>
            {shownDays.map((day) => {
              const cell = row.days[day.gas_day];
              const word = row.whose === "owner" ? "owner" : cellWord(cell, tracked.has(day.gas_day));
              const status = cell.status;
              const figures = lineFigures(cell);
              const deadline = status?.deadline ? countdown(status.deadline.at_utc, nowMs, zone, words) : null;
              return (
                <tr key={day.gas_day} data-mismatch={figures.overTolerance ? "true" : undefined}>
                  <th scope="row" className="ops-detail-day">{deskDay(day.gas_day, true)}</th>
                  <td className="ops-num">{quantityText(cell.quantity.value, hub.unit)}{cell.simulated && pills ? <SimTag t={t} /> : null}</td>
                  <td className={`ops-num${figures.overTolerance ? " ops-tone-attn" : ""}`}>{figures.nominated === null ? <span className="nx-quiet">–</span> : quantityText(figures.nominated, hub.unit, false)}</td>
                  <td>
                    <span className={`ops-tone-${wordTone(word)}`}>{t(`ops.word.${word}`)}</span>
                    {status?.origin === "manual" && status.by && status.at_utc ? <span className="nx-meta"> · {t("ops.sheet.by", { by: status.by, at: clockText(Date.parse(status.at_utc), nowMs, zone, words) })}</span> : null}
                    {status?.origin === "import" && status.at_utc ? <span className="nx-meta"> · {status.by ? t("ops.sheet.by_import", { by: status.by, at: clockText(Date.parse(status.at_utc), nowMs, zone, words) }) : t("ops.sheet.by_agent", { at: clockText(Date.parse(status.at_utc), nowMs, zone, words) })}</span> : null}
                    <span className="nx-meta ops-detail-basis" data-ops-basis={figures.basis}>{basisText(cell, t)}</span>
                  </td>
                  {/* A passed cut-off names its zone ("passed 14:00 CET"), never a bare clock (T12). */}
                  <td className="ops-detail-next">{deadline ? (deadline.past ? <span className="ops-nowrap">{words.passed(deadline.at)}</span> : <><span className="ops-nowrap">{t("ops.deadline.by", { at: deadline.at })}</span> · <span className="ops-nowrap" data-ops-left="">{deadline.left}</span></>) : "–"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {renominable && canRecord ? <RenominationForm hub={hub} row={row} data={data} nowMs={nowMs} t={t} onRecorded={onRecorded} /> : null}
    </div>
  );
}

/** A day's mismatch in the drawer: both numbers and the three things to do (review 2, T1). */
function MismatchBlock({ hub, row, gasDay, t, canRecord, onRecorded }: { hub: OperationsHubDTO; row: OperationsRowDTO; gasDay: string; t: Translate; canRecord: boolean; onRecorded: () => void }) {
  const cell = row.days[gasDay];
  const figures = lineFigures(cell);
  const actions = mismatchActions(cell);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const status = cell.status;
  if (!status || figures.nominated === null) return null;
  const step = status.step === "lng_send_out" ? "lng_send_out" : status.step === "renomination" ? "renomination" : "nomination";
  const nominated = quantityText(figures.nominated, hub.unit, false);
  const expected = quantityText(figures.expected, hub.unit, false);
  const record = async (action: "reinstruct" | "query" | "accept") => {
    setBusy(true);
    setMessage(null);
    try {
      // Accepting records the agent's own quantity; querying keeps it; re-instructing records
      // the expected quantity as sent again. The agent's figure is never overwritten.
      const body = action === "accept"
        ? { status: "confirmed", quantity_mwh: Math.abs(status.nominated?.mwh ?? 0), note: "agent's quantity accepted" }
        : action === "query"
          ? { status: "mismatch_queried", quantity_mwh: null, note: "agent queried about the quantity" }
          : { status: "sent", quantity_mwh: Math.abs(status.expected?.mwh ?? cell.quantity.mwh), note: "re-instructed at the expected quantity" };
      await api.recordGasDayStatus({ gas_day: gasDay, line_ref: cell.ref, step, ...body });
      setMessage(t("ops.mismatch.recorded", { what: t(`ops.mismatch.${action}`, { quantity: action === "accept" ? nominated : expected }) }));
      onRecorded();
    } catch (error) {
      setMessage(t("ops.sheet.record_failed", { reason: error instanceof Error ? error.message : String(error) }));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="ops-mismatch" data-ops-mismatch={gasDay} role="group" aria-label={t("ops.mismatch.title", { nominated, expected, unit: hub.unit })}>
      <p className="ops-tone-attn"><strong>{deskDay(gasDay, true)}: {t("ops.mismatch.title", { nominated, expected, unit: hub.unit })}</strong></p>
      <p className="nx-meta">{mismatchText(cell, hub.unit, t)}</p>
      <p className="nx-meta">{t("ops.mismatch.next", { expected, nominated })}</p>
      {canRecord ? (
        <p className="ops-sheet-actions">
          {actions.map((action) => (
            <Button key={action} size="sm" variant={action === "reinstruct" ? "primary" : "secondary"} disabled={busy} onClick={() => void record(action)}>
              {t(`ops.mismatch.${action}`, { quantity: action === "accept" ? nominated : expected })}
            </Button>
          ))}
        </p>
      ) : null}
      {message ? <p className="nx-meta" role="status">{message}</p> : null}
    </div>
  );
}

/**
 * Record a re-nomination agreed with the agent (review T16): the new quantity, when and with
 * whom. It becomes the line's expected quantity for the day. Recorded by hand, audited; nothing
 * is sent.
 */
function RenominationForm({ hub, row, data, nowMs, t, onRecorded }: { hub: OperationsHubDTO; row: OperationsRowDTO; data: OperationsTimelineDTO; nowMs: number; t: Translate; onRecorded: () => void }) {
  const days = data.days.filter((day) => day.tracked && row.days[day.gas_day]?.status);
  const zone = hubZone(hub.hub);
  const words = useCountdownWords();
  const [open, setOpen] = useState(false);
  const [gasDay, setGasDay] = useState(days[0]?.gas_day ?? "");
  const [quantity, setQuantity] = useState("");
  const [time, setTime] = useState(() => zonedClock(nowMs, zone, words).slice(0, 5));
  const [who, setWho] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const cell = row.days[gasDay];
  if (!days.length) return null;
  const submit = async () => {
    const value = Number(quantity.replace(/,/g, ""));
    if (!cell || !Number.isFinite(value) || value < 0 || !/^\d{2}:\d{2}$/.test(time)) {
      setMessage(t("ops.drawer.renom.invalid"));
      return;
    }
    // The hub unit back to MWh by the line's own ratio (the unit authority's, never a factor here).
    const ratio = cell.quantity.value ? cell.quantity.mwh / cell.quantity.value : 1;
    setBusy(true);
    setMessage(null);
    try {
      await api.recordGasDayStatus({
        gas_day: gasDay,
        line_ref: cell.ref,
        step: cell.status?.step === "lng_send_out" ? "lng_send_out" : "renomination",
        status: "renominated",
        quantity_mwh: Math.round(Math.abs(value * ratio) * 1000) / 1000,
        note: t("ops.drawer.renom.note", { time, zone: hubZoneOn(hub.hub, gasDay, words), who: who || "–" }),
      });
      setMessage(t("ops.drawer.renom.done"));
      setOpen(false);
      onRecorded();
    } catch (error) {
      setMessage(t("ops.sheet.record_failed", { reason: error instanceof Error ? error.message : String(error) }));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="ops-renom" data-ops-renomination="">
      {open ? (
        <form className="ops-renom-form" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
          <h3 className="ops-h3">{t("ops.drawer.renominate")}</h3>
          <label>
            <span className="field-label">{t("ops.drawer.renom.day")}</span>
            <select value={gasDay} onChange={(event) => setGasDay(event.target.value)}>
              {days.map((day) => <option key={day.gas_day} value={day.gas_day}>{deskDay(day.gas_day, true)}</option>)}
            </select>
          </label>
          <label>
            <span className="field-label">{t("ops.drawer.renom.quantity", { unit: hub.unit })}</span>
            <input type="text" inputMode="decimal" value={quantity} placeholder={cell ? String(Math.abs(cell.quantity.value)) : ""} onChange={(event) => setQuantity(event.target.value)} />
          </label>
          <label>
            <span className="field-label" data-ops-renom-zone={hubZoneOn(hub.hub, gasDay, words)}>{t("ops.drawer.renom.time", { zone: hubZoneOn(hub.hub, gasDay, words) })}</span>
            <input type="text" inputMode="numeric" pattern="[0-2][0-9]:[0-5][0-9]" placeholder="HH:MM" maxLength={5} value={time} onChange={(event) => setTime(event.target.value)} />
          </label>
          <label>
            <span className="field-label">{t("ops.drawer.renom.who")}</span>
            <input type="text" value={who} maxLength={120} onChange={(event) => setWho(event.target.value)} />
          </label>
          <p className="ops-sheet-actions">
            <Button size="sm" variant="primary" type="submit" loading={busy}>{t("ops.drawer.renom.submit")}</Button>
            <Button size="sm" variant="quiet" onClick={() => setOpen(false)}>{t("ops.review.cancel")}</Button>
          </p>
        </form>
      ) : (
        <p className="ops-sheet-actions"><Button size="sm" variant="secondary" onClick={() => setOpen(true)}>{t("ops.drawer.renominate")}</Button></p>
      )}
      {message ? <p className="nx-meta" role="status">{message}</p> : null}
    </div>
  );
}

/** A quote whose delivery window holds the gas day's start at the hub (05:00 UTC in winter). */
function priceForDay(quotes: readonly MarketQuoteDTO[], hub: string, gasDay: string): MarketQuoteDTO | null {
  const start = Date.parse(`${gasDay}T05:00:00Z`);
  const candidates = quotes.filter((quote) => quote.hub.toUpperCase() === hub.toUpperCase() && Date.parse(quote.delivery_start_utc) <= start && Date.parse(quote.delivery_end_utc) > start);
  // The shortest window is the day's own product (DA before WE before BOM before the month).
  return candidates.sort((a, b) => (Date.parse(a.delivery_end_utc) - Date.parse(a.delivery_start_utc)) - (Date.parse(b.delivery_end_utc) - Date.parse(b.delivery_start_utc)))[0] ?? null;
}

function quotePrice(quote: MarketQuoteDTO): number | null {
  if (quote.last_price !== null && quote.last_price !== undefined) return quote.last_price;
  if (quote.bid_price !== null && quote.bid_price !== undefined && quote.ask_price !== null && quote.ask_price !== undefined) return (quote.bid_price + quote.ask_price) / 2;
  return null;
}

function CargoDetail({ data, hub, row, cargoId, nowMs, t, words }: { data: OperationsTimelineDTO; hub: OperationsHubDTO; row: OperationsRowDTO; cargoId: string; nowMs: number; t: Translate; words: CountdownWords }) {
  // A send-out day's value at its hub's price: the desk's quotes, read here (the drawer is the
  // only part of the screen that needs them, so the screen does not re-render on a tick).
  const quotes = useApiStore((state) => state.marketQuotes);
  const plan = useCachedRead<CargoPlanDTO>(readKey(`/lng/cargoes/${cargoId}/plan`), (signal) => api.cargoPlan(cargoId, undefined, { signal }).then((r) => r.data));
  const pills = useSimulatedPills();
  const tracked = new Set(data.days.filter((day) => day.tracked).map((day) => day.gas_day));
  const sendOut = Object.values(row.days).sort((a, b) => a.gas_day.localeCompare(b.gas_day));
  const contract = plan.data?.contract ?? null;
  const payCurrency = contract ? String((contract as Record<string, unknown>).currency ?? (contract as Record<string, unknown>).payment_currency ?? (contract as Record<string, unknown>).price_currency ?? "") : "";
  const values = sendOut.map((cell) => {
    const quote = priceForDay(quotes, hub.hub, cell.gas_day);
    const price = quote ? quotePrice(quote) : null;
    // Value in the hub's currency per MWh: NBP is quoted in pence per therm, not valued here.
    const value = price !== null && quote && /\/MWh$/i.test(quote.unit) ? price * Math.abs(cell.quantity.mwh) : null;
    return { cell, quote, price, value };
  });
  const valueCurrency = values.find((item) => item.quote)?.quote?.currency ?? hub.currency;
  const anyValue = values.some((item) => item.value !== null);
  // The berth in the terminal's own zone: UK time for a GB terminal (review 13).
  const zone = hubZone([hub.hub, plan.data?.cargo.destination_terminal ?? ""].join(" "));
  return (
    <div className="ops-cargo" data-ops-cargo={cargoId}>
      {plan.loading && !plan.data ? <p className="nx-quiet" role="status">{t("ops.reading_short")}</p> : null}
      {plan.error && !plan.data ? <ErrLine text={t("ops.error.cargo")} t={t} onRetry={plan.refresh} /> : null}
      {plan.data ? (
        <p className="nx-meta">
          {[plan.data.cargo.vessel_name, plan.data.cargo.destination_terminal, plan.data.plan.berth_utc ? t("ops.cargo.berth", { at: clockText(Date.parse(plan.data.plan.berth_utc), nowMs, zone, words) }) : null, t(`ops.cargo.slot.${plan.data.plan.slot_status}`, { defaultValue: plan.data.plan.slot_status })].filter(Boolean).join(" · ")}
        </p>
      ) : null}
      <h3 className="ops-h3">{t("ops.cargo.by_day")}</h3>
      <table className="ops-detail-table" data-ops-cargo-days="">
        <thead>
          <tr>
            <th scope="col">{t("ops.detail.day")}</th>
            <th scope="col" className="ops-num">{t("ops.cargo.send_out", { unit: hub.unit })}</th>
            <th scope="col">{t("ops.detail.status")}</th>
            <th scope="col" className="ops-num">{t("ops.cargo.value", { currency: valueCurrency })}</th>
          </tr>
        </thead>
        <tbody>
          {values.map(({ cell, quote, price, value }) => {
            const word = cellWord(cell, tracked.has(cell.gas_day));
            return (
              <tr key={cell.gas_day}>
                <th scope="row" className="ops-detail-day">{deskDay(cell.gas_day, true)}</th>
                <td className="ops-num">{quantityText(cell.quantity.value, hub.unit, false)}{cell.simulated && pills ? <SimTag t={t} /> : null}</td>
                <td><span className={`ops-tone-${wordTone(word)}`}>{t(`ops.word.${word}`)}</span></td>
                <td className="ops-num" title={quote ? t("ops.cargo.value_title", { product: quote.product, price: formatMeasure("price", price, { bare: true }), unit: quote.unit }) : undefined}>
                  {value === null ? <NoSource /> : (
                    <>
                      {moneyText(value, quote?.currency ?? hub.currency)}
                      {quote?.simulated ? <SimTag t={t} /> : null}
                    </>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <h3 className="ops-h3">{t("ops.cargo.fx_title")}</h3>
      <p data-ops-fx="">
        {!plan.data
          ? t("ops.reading_short")
          : !payCurrency
            ? t("ops.cargo.fx_unknown")
            : payCurrency.toUpperCase() === valueCurrency.toUpperCase()
              ? t("ops.cargo.fx_none", { currency: payCurrency })
              : anyValue
                ? t("ops.cargo.fx_exposure", { pay: payCurrency, currency: valueCurrency })
                : t("ops.cargo.fx_exposure_no_value", { pay: payCurrency, currency: valueCurrency })}
      </p>
      <p className="nx-meta">{t("ops.cargo.fx_reminder")}</p>
      {plan.data?.plan.months.length ? (
        <>
          <h3 className="ops-h3">{t("ops.cargo.exposure")}</h3>
          <table className="ops-detail-table">
            <thead>
              <tr>
                <th scope="col">{t("ops.cargo.month")}</th>
                <th scope="col" className="ops-num">{t("ops.cargo.physical")}</th>
                <th scope="col" className="ops-num">{t("ops.cargo.hedged")}</th>
                <th scope="col" className="ops-num">{t("ops.cargo.open")}</th>
              </tr>
            </thead>
            <tbody>
              {plan.data.plan.months.map((month) => (
                <tr key={`${month.hub}:${month.month}`}>
                  <th scope="row">{month.hub} {formatMonth(month.month)}</th>
                  <td className="ops-num">{quantityText(month.physical_mwh, "MWh", false)}</td>
                  <td className="ops-num">{quantityText(month.hedge_mwh, "MWh", false)}</td>
                  <td className="ops-num">{quantityText(month.net_mwh, "MWh", false)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="nx-meta">{t("ops.cargo.exposure_note")}</p>
        </>
      ) : null}
    </div>
  );
}

function formatMonth(month: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(month);
  if (!match) return month;
  const names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return `${names[Number(match[2]) - 1]}-${match[1].slice(2)}`;
}

/** Copy for Excel: one row per flow and balance, units in the header, each hub in its own unit;
 *  a simulated figure is marked in its own column. */
function flowsTable(data: OperationsTimelineDTO | undefined, dayIds: readonly string[], filter: SourceFilter, t: Translate) {
  const headers = [t("ops.col.hub"), t("ops.col.unit"), t("ops.col.flow"), ...dayIds.map((day) => deskDay(day, true)), t("ops.sheet.col.simulated")];
  const rows: (string | number | null)[][] = [];
  for (const hub of data?.hubs ?? []) {
    for (const row of filterRows(hub.rows, filter)) {
      const simulated = dayIds.some((day) => row.days[day]?.simulated);
      rows.push([hub.hub, hub.unit, rowTitle(row, t), ...dayIds.map((day) => row.days[day]?.quantity.value ?? null), simulated ? t("ops.sheet.sim_mark") : ""]);
    }
    for (const row of ownerRows(hub.rows, filter)) {
      rows.push([hub.hub, hub.unit, `${rowTitle(row, t)} (${t("ops.owner.short", { owner: row.owner ?? "" })})`, ...dayIds.map((day) => row.days[day]?.quantity.value ?? null), dayIds.some((day) => row.days[day]?.simulated) ? t("ops.sheet.sim_mark") : ""]);
    }
    const balanceSim = dayIds.some((day) => hub.days.find((item) => item.gas_day === day)?.simulated);
    rows.push([hub.hub, hub.unit, filter === "all" ? t("ops.balance.head") : t("ops.balance.all_sources"), ...dayIds.map((day) => hub.days.find((item) => item.gas_day === day)?.net.value ?? null), balanceSim ? t("ops.sheet.sim_mark") : ""]);
    rows.push([hub.hub, hub.days[0]?.cost_of_nothing?.currency ?? hub.currency, costLabel(hub, dayIds, t), ...dayIds.map((day) => hub.days.find((item) => item.gas_day === day)?.cost_of_nothing?.value ?? null), balanceSim ? t("ops.sheet.sim_mark") : ""]);
  }
  return { headers, rows, preamble: [t("ops.flows.title"), t("ops.flows.meta")] };
}
