import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { type OperationsHubDTO, type OperationsRowDTO, type OperationsTimelineDTO } from "@/api/client";
import { useCachedRead } from "@/app/data/readCache";
import {
  OPERATIONS_FRESH_MS,
  operationsTimelineKey,
  readOperationsTimeline,
  ReadTimeoutError,
} from "@/app/data/landingPrefetch";
import {
  canRecordStatus,
  capacityLines,
  dataEnd,
  DAYS_SHOWN,
  deadlineLines,
  defaultSheetDay,
  glanceDays,
  instructionSheet,
  nextGasDayStartMs,
  opsState,
  pageStart,
  SOURCE_FILTERS,
  visibleDays,
  type OpsLayout,
  type SourceFilter,
} from "@/app/model/operationsModel";
import { screenLayout } from "@/app/model/opportunitiesScreenModel";
import i18n from "i18next";
import { clockText, UK_TIME_ZONE } from "@/components/ui/countdownModel";
import {
  Button,
  CopyExcelButton,
  Icon,
  Drawer,
  Segmented,
  Skeleton,
  useCountdownWords,
} from "@/components/ui";
import { WholeBookPanel } from "@/components/operations/WholeBookPanel";
import { SimulatedScope, simulatedScopeOf } from "@/components/ui/SimulatedScope";
import { MARKET_TIME_ZONE } from "@/app/time/timeFormat";
import { useApiStore } from "@/stores/api";
import { OpsTarget, Translate, deskDay } from "./operationsShared";
import {
  BalanceTable,
  CapacityList,
  DeadlineList,
  ErrLine,
  FlowsTable,
  NextText,
  flowsTable,
  lineMeta,
} from "./OperationsTables";
import {
  LineActions,
  ReviewRecord,
  SheetBody,
  SheetDocument,
} from "./OperationsSheet";
import { CargoDetail, LineDetail } from "./OperationsDetails";
export type { OpsTarget } from "./operationsShared";


export interface OperationsScreenProps {
  t: Translate;
  nowMs: number;
  permissions: readonly string[] | null | undefined;
  compact?: boolean;
  onOpen: (target: OpsTarget) => void;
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
