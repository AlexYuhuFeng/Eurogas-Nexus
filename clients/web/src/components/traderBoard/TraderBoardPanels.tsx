/**
 * Presentation panels for Desk → Board (PriceBoard, Spreads, Book, Fundamentals, Events).
 * Extracted from TraderScreen.tsx so each trading board grid is maintainable independently.
 */
import { tenorTitle } from "@/app/model/tenorTerms";
import { countdownWords, quoteAge, type CountdownWords } from "@/components/ui/countdownModel";
import { useMemo, useRef, useState, type ReactNode } from "react";
import { useRovingGrid } from "@/components/ui/useRovingGrid";
import { useNow } from "@/app/data/connection";

import type { DealPnlDTO } from "@/api/deals";
import { formatMeasure } from "@/app/time/valueFormat";
import { deskDay } from "@/app/time/timeFormat";
import { sourceSystemLabel } from "@/app/model/enumLabels";
import { boardReasonText } from "@/app/model/spreadsBoard";
import {
  BOARD_HUBS,
  hubDelayedSince,
  hubPositionUnit,
  hubPriceUnit,
  priceDecimals,
  TIME_SPREAD_KEYS,
  type BoardCell,
  type BoardContract,
  type HubSpreadRow,
  type PositionCell,
  type SpreadFigure,
  type TimeSpreadCell,
  type TimeSpreadKey,
} from "@/app/model/traderBoardModel";
import { selectionKey, type BoardSelection } from "@/app/model/traderDetailModel";
import { Button, DataGrid, EmptyState, Instant, KeyFigure, Segmented, SignedFigure, signedClass, StatusBadge, type DataGridColumn } from "@/components/ui";
import { isAlertEvent, type BoardEvent } from "@/app/model/traderEventsModel";
import { useSimulatedPills } from "@/components/ui/SimulatedScope";
import type { FundamentalLine, FundamentalSection, Translate } from "./fundamentalSections";

const HUBS: readonly string[] = BOARD_HUBS;

/* ------------------------------------------------------------------ shared bits */

/** The sim mark beside a simulated value, unless the whole screen says it once. */
function SimMark({ t }: { t: Translate }) {
  if (!useSimulatedPills()) return null;
  return (
    <span className="ds-cell-mark" data-state="simulated" title={t("board.sim_long")}>
      <span aria-hidden="true">{t("board.sim")}</span>
      <span className="ds-visually-hidden">{t("board.sim_long")}</span>
    </span>
  );
}

function price(value: number | null, hub?: string): string {
  return formatMeasure("price", value, hub ? { decimals: priceDecimals(hub) } : {});
}

const MONTH_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "27 Nov" (English) or "11月27日" (Chinese): the day a published price is for. */
export function publishedDay(day: string, t: Translate): string {
  const mm = Number(day.slice(5, 7));
  const dd = Number(day.slice(8, 10));
  if (!mm || !dd) return day;
  return t("board.published.day", { dd, mm, mon: MONTH_ABBR[mm - 1] });
}

/** The title of a published daily price: what it is, its day and delivery, its source. */
export function publishedTitle(cell: BoardCell, t: Translate): string {
  const published = cell.published!;
  const delivery = published.deliveryStart && published.deliveryEnd && published.deliveryStart !== published.deliveryEnd ? `${published.deliveryStart} – ${published.deliveryEnd}` : published.deliveryStart ?? published.day;
  return [
    t("board.published.title", {
      name: published.name || sourceSystemLabel(cell.publishedSource ?? cell.source ?? ""),
      kind: t(`board.published.kind_long.${published.kind}`),
      day: published.day,
      delivery,
      status: t(`board.published.status.${published.status === "preliminary" ? "preliminary" : "final"}`),
    }),
    published.publisher ?? "",
    published.consent ?? "",
    cell.unit,
  ].filter(Boolean).join(" · ");
}

function change(value: number | null, hub?: string): string {
  return value === null ? "" : formatMeasure("change", value, hub ? { decimals: priceDecimals(hub) } : {});
}

/** One line under a panel: provenance and method, quiet. */
function Foot({ children }: { children: ReactNode }) {
  return <p className="trader-foot">{children}</p>;
}

/* ------------------------------------------------------------------ price board */

interface BoardRow {
  contract: BoardContract;
  cells: Record<string, BoardCell>;
}

export interface PriceBoardProps {
  contracts: readonly BoardContract[];
  cells: Record<string, Record<string, BoardCell>>;
  hubs?: readonly string[];
  t: Translate;
  /** The instant a quote is shown at, in the reader's zone ("16:08 CET"). */
  formatTime?: (iso: string | null) => string;
  compact?: boolean;
  /** A price cell or a hub's head was chosen: the detail panel follows it. */
  onSelect?: (selection: BoardSelection) => void;
  /** The chosen item's key (`selectionKey`), marked on the board. */
  selected?: string | null;
  /** Quotes not read yet: each cell says it is reading, never "no source" before the answer. */
  loading?: boolean;
  /** The quotes read failed: an unpriced cell shows a dash, never "no source" (the read is missing, not the source). */
  unread?: boolean;
  /** Last column per hub (default). Opportunities at 1440 leaves it to the contract drawer. */
  withLast?: boolean;
}

export { quoteAge } from "@/components/ui/countdownModel";

/** Contracts down, hubs across; Bid | Offer | Last | Chg under each hub, in its quotation. */
export function PriceBoard({ contracts, cells, hubs = HUBS, t, formatTime = (iso) => iso ?? "", compact = false, onSelect, selected = null, loading = false, unread = false, withLast = true }: PriceBoardProps) {
  const rows = useMemo<BoardRow[]>(() => contracts.map((contract) => ({ contract, cells: cells[contract.key] ?? {} })), [contracts, cells]);
  // A delayed quote's age is said once, in its hub's head ("TTF · delayed 4 min") and on hover,
  // never written over a price (review round 3, A2). Re-read each half minute.
  const nowMs = useNow(30_000);
  const delayedAges = useMemo(() => {
    const words = countdownWords(t);
    const out: Record<string, string> = {};
    for (const hub of hubs) {
      const since = hubDelayedSince(cells, hub);
      if (since) out[hub] = quoteAge(since, nowMs, words);
    }
    return out;
  }, [cells, hubs, nowMs, t]);
  const delayedKey = JSON.stringify(delayedAges);
  const columns = useMemo<DataGridColumn<BoardRow>[]>(() => {
    const out: DataGridColumn<BoardRow>[] = [
      {
        id: "contract",
        header: t("board.contract"),
        rowHeader: true,
        // A screen may set its own column widths (Opportunities: --board-col-*); else as before.
        width: "var(--board-col-contract, 64px)",
        value: (row) => row.contract.label,
        // What the abbreviation means, on hover (design amendment 7).
        cellTitle: (row) => {
          const term = tenorTitle(row.contract.label);
          return term ? t(term.key, term.values) : undefined;
        },
        cellAttributes: (row) => ({ "data-contract": row.contract.key }),
      },
    ];
    for (const hub of hubs) {
      const delayedAge = delayedAges[hub];
      const headLabel = (
        <span className="trader-hub-head">
          {hub}
          <span className="ds-grid-unit">{hubPriceUnit(hub)}</span>
          {delayedAge ? <span className="trader-hub-delayed" data-hub-delayed={hub}>{t("board.hub_delayed", { age: delayedAge })}</span> : null}
        </span>
      );
      const group = {
        id: hub,
        header: onSelect ? (
          <button
            type="button"
            className="trader-select trader-hub-button"
            data-select={`curve:${hub}`}
            aria-pressed={selected === `curve:${hub}`}
            title={t("board.detail.open_curve", { hub })}
            onClick={() => onSelect({ kind: "curve", hub })}
          >
            {headLabel}
          </button>
        ) : headLabel,
        title: delayedAge ? `${t("board.hub_unit", { hub, unit: hubPriceUnit(hub) })} · ${t("board.hub_delayed", { age: delayedAge })}` : t("board.hub_unit", { hub, unit: hubPriceUnit(hub) }),
      };
      const cellOf = (row: BoardRow) => row.cells[hub];
      const title = (row: BoardRow) => {
        const cell = cellOf(row);
        if (!cell || cell.status === "no_source") return t("board.no_source_long", { hub, contract: row.contract.label });
        if (cell.status === "unit") return t("board.unit_long");
        if (cell.published && !cell.quotedBeside) return publishedTitle(cell, t);
        const text = t("board.cell_title", {
          source: cell.simulated ? t("board.simulated_source", { source: sourceSystemLabel(cell.source ?? "") }) : sourceSystemLabel(cell.source ?? ""),
          time: formatTime(cell.observedAt),
          unit: cell.unit,
        });
        // A delayed cell says its own age (the hub's head only speaks when the whole feed is late).
        const quoted = cell.stale && cell.observedAt ? `${text} · ${t("board.hub_delayed", { age: quoteAge(cell.observedAt, nowMs, countdownWords(t)) })}` : text;
        // A live quote beside a dated figure: each says its own source, so no one reads them as one.
        return cell.published ? `${quoted} · ${t("board.published.beside_title", { last: publishedTitle(cell, t) })}` : quoted;
      };
      const priced = (row: BoardRow) => cellOf(row)?.status === "priced";
      out.push(
        {
          id: `${hub}-bid`,
          width: "var(--board-col-bid, auto)",
          header: t("board.bid"),
          type: "number",
          group,
          keepWhenEmpty: true,
          value: (row) => cellOf(row)?.bid ?? null,
          render: (row) => {
            const cell = cellOf(row);
            const key = `price:${row.contract.key}:${hub}`;
            const content = !cell || cell.status !== "priced" ? (
              <span className="trader-no-source" data-no-source={loading || unread ? undefined : hub} data-reading={loading ? hub : undefined} data-unread={!loading && unread ? hub : undefined}>
                {loading ? t("board.reading") : unread ? "–" : cell?.status === "unit" ? t("board.unit_short") : t("board.no_source")}
              </span>
            ) : cell.published && !cell.quotedBeside ? (
              // A published daily figure has no bid: its place says the day the figure is for.
              <span className="trader-published-day" data-published-day={cell.published.day} data-consent-withdrawn={cell.published.consentWithdrawn ? "true" : undefined}>
                {publishedDay(cell.published.day, t)}
              </span>
            ) : price(cell.bid, hub);
            if (!onSelect) return content;
            return (
              <button
                type="button"
                className="trader-select trader-cell-button"
                data-select={key}
                aria-pressed={selected === key}
                aria-label={t("board.detail.open_price", { hub, contract: row.contract.label })}
                onClick={() => onSelect({ kind: "price", contract: row.contract.key, hub })}
              >
                {content}
              </button>
            );
          },
          flash: true,
          flashTone: "direction",
          flashQuiet: (row) => Boolean(cellOf(row)?.stale),
          cellTitle: title,
          cellClassName: (row) => (priced(row) ? (cellOf(row)?.stale ? "is-stale" : undefined) : "is-empty"),
          cellAttributes: (row) => ({ "data-cell": `${row.contract.key}:${hub}`, "data-stale": cellOf(row)?.stale ? "true" : undefined, "data-published": cellOf(row)?.published ? cellOf(row)!.published!.kind : undefined }),
        },
        {
          id: `${hub}-offer`,
          width: "var(--board-col-offer, auto)",
          header: t("board.offer"),
          type: "number",
          group,
          keepWhenEmpty: true,
          value: (row) => cellOf(row)?.offer ?? null,
          render: (row) => {
            const cell = cellOf(row);
            if (!cell || cell.status !== "priced") return "";
            // ...and the offer's place says what it is (an index, a daily price), never a side.
            if (cell.published && !cell.quotedBeside) return <span className="trader-published-kind">{t(`board.published.kind.${cell.published.kind}`)}</span>;
            // A simulated quote beside a real dated figure keeps its mark at the quote's own place.
            return <>{price(cell.offer, hub)}{cell.quotedBeside && cell.simulated ? <SimMark t={t} /> : null}</>;
          },
          // The quote's own stale mark, once per hub and contract, in the offer's reserved glyph
          // place; its age is on hover and in the hub's head, never over a figure.
          staleLabel: (row) => (priced(row) && cellOf(row)?.stale ? t("stale.value_since", { time: formatTime(cellOf(row)!.observedAt) }) : null),
          flash: true,
          flashTone: "direction",
          flashQuiet: (row) => Boolean(cellOf(row)?.stale),
          cellTitle: title,
          cellClassName: (row) => (priced(row) ? (cellOf(row)?.stale ? "is-stale" : undefined) : "is-empty"),
        },
        ...(withLast ? [{
          id: `${hub}-last`,
          width: "var(--board-col-last, auto)",
          header: t("board.last"),
          type: "number",
          group,
          keepWhenEmpty: true,
          value: (row) => cellOf(row)?.last ?? null,
          render: (row) => {
            const cell = cellOf(row);
            if (!cell || cell.status !== "priced") return "";
            // The dated figure beside a live quote says its day and kind where it stands.
            return cell.quotedBeside && cell.published ? (
              <>
                {/* A chip in the flow, before the figure: the cell grows to hold it, so it can neither
                    overlap the figure nor read as one of its digits. Its words are for screen readers
                    and the title; the drawer says them in full. */}
                <span className="trader-published-tag" data-published-day={cell.published.day} data-consent-withdrawn={cell.published.consentWithdrawn ? "true" : undefined}>
                  <span aria-hidden="true">{t(`board.published.mark.${cell.published.kind}`)}</span>
                  <span className="ds-visually-hidden">{publishedDay(cell.published.day, t)} {t(`board.published.kind.${cell.published.kind}`)}</span>
                </span>
                {price(cell.last, hub)}
              </>
            ) : price(cell.last, hub);
          },
          flash: true,
          flashTone: "direction",
          flashQuiet: (row) => Boolean(cellOf(row)?.stale),
          cellTitle: title,
          // A published daily price's figure is its Last: it reads as the cell's price.
          cellClassName: (row: BoardRow) => (priced(row) ? (cellOf(row)?.published ? "trader-published-last" : "trader-secondary") : "is-empty"),
        } satisfies DataGridColumn<BoardRow>] : []),
        {
          id: `${hub}-chg`,
          width: "var(--board-col-chg, auto)",
          header: t("board.chg"),
          headerTitle: t("board.chg_long"),
          type: "number",
          group,
          keepWhenEmpty: true,
          value: (row) => cellOf(row)?.change ?? null,
          render: (row) => {
            const cell = cellOf(row);
            if (!cell || cell.status !== "priced") return "";
            return (
              <>
                {/* The change on the day in its direction colour and glyph; a delayed (stale) or
                    published daily figure takes none (its own mark says what it is). */}
                {/* Without the Last column the index's change would stand beside a quote's bid and offer: it waits for the drawer. */}
                {cell.quotedBeside && !withLast ? null : <SignedFigure value={cell.change} neutral={cell.stale || cell.published !== null}>{change(cell.change, hub)}</SignedFigure>}
                {cell.simulated && !cell.quotedBeside ? <SimMark t={t} /> : null}
              </>
            );
          },
          cellTitle: (row) => {
            const cell = cellOf(row);
            if (cell?.published && cell.closeDay) return t("board.published.chg_title", { day: cell.closeDay, today: cell.published.day });
            return cell?.closeDay ? t("board.chg_title", { day: cell.closeDay }) : title(row);
          },
          cellClassName: (row) => (priced(row) ? "trader-secondary" : "is-empty"),
        },
      );
    }
    return out;
  // eslint-disable-next-line react-hooks/exhaustive-deps -- delayedKey stands for delayedAges
  }, [hubs, t, formatTime, onSelect, selected, loading, unread, withLast, delayedKey]);
  // The board is one tab stop: arrows move between prices, Enter opens one (B11).
  const boardRef = useRef<HTMLDivElement | null>(null);
  useRovingGrid(boardRef, ".trader-cell-button", `${selected}|${rows.length}|${loading}`);
  return (
    <div ref={boardRef} className="trader-board-roving" data-roving-grid="">
    <DataGrid
      id="trader-board"
      label={t("board.prices_title")}
      columns={columns}
      // The twelve contracts are the board's definition, drawn whatever data exists: before the
      // first read a cell says it is reading, after it a cell with no quote says "no source".
      rows={rows}
      rowKey={(row) => row.contract.key}
      density={compact ? "compact" : "regular"}
      phoneLayout="scroll"
      className="trader-board-grid"
      tableAttributes={{ "data-trader-board": "", "data-market-board": "trader" }}
      rowAttributes={(row) => ({ "data-record": "board-contract", "data-record-id": row.contract.key })}
      rowClassName={(row) => (selected?.startsWith(`price:${row.contract.key}:`) ? "trader-row-chosen" : undefined)}
    />
    </div>
  );
}

/* ------------------------------------------------------------------ spreads */

function spreadText(figure: SpreadFigure | null, field: "gross" | "net", t: Translate): ReactNode {
  if (!figure) return "–";
  const value = figure[field];
  if (value === null) return <span className="trader-muted">{field === "net" && figure.available ? t("board.spread.no_route") : "–"}</span>;
  return formatMeasure("spread", value);
}

/** The pair as the server signs it ("NBP minus TTF" reads "NBP − TTF"), else the pair's name. */
function spreadSign(row: HubSpreadRow): string {
  const sign = (row.da ?? row.ma)?.sign;
  return sign ? sign.replace(" minus ", " − ") : row.pair.replace("–", " − ");
}

function transportTitle(figure: SpreadFigure | null, t: Translate): string | undefined {
  if (!figure || !figure.available) return figure?.reason ? boardReasonText(figure.reason, t) : undefined;
  const parts: string[] = [];
  // The server's sign and the legs' basis first: which leg is subtracted, priced at what.
  if (figure.sign) parts.push(t("board.spread.sign_title", { sign: figure.sign }));
  if (figure.priceBasis) parts.push(t(`board.spread.basis_title.${figure.priceBasis}`, { day: figure.closeDay ? deskDay(figure.closeDay) : "" }));
  if (figure.basis === "held") parts.push(t("board.spread.held_title"));
  else if (figure.basis === "part") parts.push(t("board.spread.part_title"));
  else if (figure.basis === "default") parts.push(t("board.spread.default_title"));
  else parts.push(t("board.spread.unpriced_title"));
  if (figure.capacity !== null) parts.push(t("board.spread.capacity_part", { value: formatMeasure("tariff", figure.capacity), product: figure.capacityProduct ?? "" }));
  if (figure.flow !== null) parts.push(t("board.spread.flow_part", { value: formatMeasure("tariff", figure.flow) }));
  if (figure.factor !== null && figure.gbpPerEur !== null) {
    parts.push(t("board.spread.nbp_rate", { rate: formatMeasure("fx_rate", figure.gbpPerEur), day: figure.closeDay ? deskDay(figure.closeDay) : "" }));
  }
  if (figure.direction) parts.push(t("board.spread.flows", { direction: figure.direction }));
  return parts.join(" · ");
}

export interface SpreadsProps {
  rows: readonly HubSpreadRow[];
  time: Record<TimeSpreadKey, Record<string, TimeSpreadCell>>;
  hubs?: readonly string[];
  t: Translate;
  compact?: boolean;
  onSelect?: (selection: BoardSelection) => void;
  selected?: string | null;
  /** One tenor only: where the column is narrow (Opportunities at 1440, as in the design). */
  dayAheadOnly?: boolean;
  /** With `dayAheadOnly`, the tenor shown: day-ahead (default) or the front month (B4). */
  tenor?: "da" | "ma";
  /** The time spreads' units once in a caption, not in each hub's header (narrow columns). */
  timeUnitsInCaption?: boolean;
}

/** Hub spreads net of transport, and the time spreads at each hub. */
export function Spreads({ rows, time, hubs = HUBS, t, compact = false, onSelect, selected = null, dayAheadOnly = false, tenor = "da", timeUnitsInCaption = false }: SpreadsProps) {
  const pairColumns = useMemo<DataGridColumn<HubSpreadRow>[]>(() => {
    const tenorColumns = (tenor: "da" | "ma"): DataGridColumn<HubSpreadRow>[] => {
      const group = { id: tenor, header: t(`board.spread.${tenor}`) };
      const fig = (row: HubSpreadRow) => row[tenor];
      return [
        { id: `${tenor}-gross`, header: t("board.spread.gross"), type: "number", group, keepWhenEmpty: true, value: (row) => fig(row)?.gross ?? null, render: (row) => (fig(row)?.available ? spreadText(fig(row), "gross", t) : <span className="trader-muted">{t("board.no_source")}</span>), cellTitle: (row) => transportTitle(fig(row), t), cellAttributes: (row) => ({ "data-spread": `${row.pair}:${tenor}`, "data-unit": fig(row)?.unit }) },
        { id: `${tenor}-cost`, header: t("board.spread.transport"), type: "number", group, keepWhenEmpty: true, value: (row) => fig(row)?.transport ?? null, render: (row) => (fig(row)?.transport != null ? <span data-basis={fig(row)!.basis}>{formatMeasure("spread", fig(row)!.transport, { signed: false })}{fig(row)!.basis === "held" ? <span className="trader-basis" aria-hidden="true">{t("board.spread.held_short")}</span> : null}</span> : ""), cellTitle: (row) => transportTitle(fig(row), t), cellAttributes: (row) => ({ "data-basis": fig(row)?.basis }) },
        { id: `${tenor}-net`, header: t("board.spread.net"), type: "number", group, keepWhenEmpty: true, value: (row) => fig(row)?.net ?? null, render: (row) => (fig(row)?.available ? <strong className="trader-net">{spreadText(fig(row), "net", t)}{fig(row)?.simulated ? <SimMark t={t} /> : null}</strong> : ""), cellTitle: (row) => transportTitle(fig(row), t) },
      ];
    };
    return [
      {
        id: "pair",
        header: t("board.spread.pair"),
        rowHeader: true,
        value: (row) => row.pair,
        render: (row) => (
          <span className="trader-pair" data-sign={(row.da ?? row.ma)?.sign ?? undefined}>
            {spreadSign(row)}
            <span className="ds-grid-unit" data-price-basis={(row.da ?? row.ma)?.priceBasis ?? undefined}>
              {[row.da?.unit ?? row.ma?.unit ?? "", (row.da ?? row.ma)?.priceBasis ? t(`board.spread.basis_short.${(row.da ?? row.ma)!.priceBasis}`) : ""].filter(Boolean).join(" · ")}
            </span>
          </span>
        ),
        cellTitle: (row) => (row.route ? t("board.spread.route", { route: row.route }) : undefined),
      },
      ...(dayAheadOnly ? tenorColumns(tenor) : [...tenorColumns("da"), ...tenorColumns("ma")]),
    ];
  }, [t, dayAheadOnly, tenor]);
  const timeRows = useMemo(() => TIME_SPREAD_KEYS.map((key) => ({ key, cells: time[key] ?? {} })), [time]);
  const timeColumns = useMemo<DataGridColumn<{ key: TimeSpreadKey; cells: Record<string, TimeSpreadCell> }>[]>(
    () => [
      { id: "spread", header: t("board.spread.time"), rowHeader: true, value: (row) => t(`board.time.${row.key}`) },
      ...hubs.map<DataGridColumn<{ key: TimeSpreadKey; cells: Record<string, TimeSpreadCell> }>>((hub) => ({
        id: hub,
        header: hub,
        unit: timeUnitsInCaption ? undefined : hubPriceUnit(hub),
        type: "number",
        keepWhenEmpty: true,
        value: (row) => row.cells[hub]?.value ?? null,
        render: (row) => {
          const cell = row.cells[hub];
          if (!cell || cell.value === null) return <span className="trader-muted">–</span>;
          return (
            <>
              {formatMeasure("spread", cell.value)}
              {cell.simulated ? <SimMark t={t} /> : null}
            </>
          );
        },
        cellTitle: (row) => {
          const cell = row.cells[hub];
          if (cell?.reason) return boardReasonText(cell.reason, t);
          if (row.key === "da_wd") return t("board.time.da_wd_title");
          return cell?.label ?? undefined;
        },
      })),
    ],
    [hubs, t, timeUnitsInCaption],
  );
  const units = [...new Set(hubs.map((hub) => hubPriceUnit(hub)))];
  return (
    <>
      <DataGrid
        id="trader-spreads"
        label={t("board.spreads_title")}
        columns={pairColumns}
        rows={rows}
        rowKey={(row) => row.pair}
        density={compact ? "compact" : "regular"}
        phoneLayout="scroll"
        empty={t("board.spread.empty")}
        rowAttributes={(row) => ({ "data-record": "hub-spread", "data-record-id": row.pair, "data-select": `spread:${row.pair}` })}
        onRowAction={onSelect ? (row) => onSelect({ kind: "spread", pair: row.pair, tenor: row.da?.available || !row.ma?.available ? "DA" : "MA" }) : undefined}
        selectedKey={onSelect ? (selected?.startsWith("spread:") ? selected.split(":")[1] ?? null : null) : undefined}
      />
      <p className="trader-rule" data-transport-rule="" title={t("board.spread.rule")}>{t("board.spread.rule")}</p>
      <DataGrid
        id="trader-time-spreads"
        label={t("board.spread.time")}
        columns={timeColumns}
        rows={timeRows}
        rowKey={(row) => row.key}
        density="compact"
        phoneLayout="scroll"
      />
      {timeUnitsInCaption ? (
        <p className="trader-rule" data-time-units="">
          {t("board.time.units", { units: units.map((unit) => `${hubs.filter((hub) => hubPriceUnit(hub) === unit).join(", ")} ${unit}`).join(" · ") })}
        </p>
      ) : null}
    </>
  );
}

/* ------------------------------------------------------------------ book */

type PositionView = "net" | "physical" | "financial";

interface PositionRow {
  contract: BoardContract;
  cells: Record<string, PositionCell>;
}

export interface BookProps {
  contracts: readonly BoardContract[];
  position: Record<string, Record<string, PositionCell>> | null;
  pnl: DealPnlDTO | null;
  hubs?: readonly string[];
  t: Translate;
  compact?: boolean;
  /** Why the position could not be read (a permission, a failed read). */
  positionEmpty?: string | null;
}

/** Today's P&L per currency (desk estimate) and the position on the board's rows. */
export function Book({ contracts, position, pnl, hubs = HUBS, t, compact = false, positionEmpty = null }: BookProps) {
  const [view, setView] = useState<PositionView>("net");
  const rows = useMemo<PositionRow[]>(() => contracts.map((contract) => ({ contract, cells: position?.[contract.key] ?? {} })), [contracts, position]);
  const columns = useMemo<DataGridColumn<PositionRow>[]>(
    () => [
      { id: "contract", header: t("board.contract"), rowHeader: true, value: (row) => row.contract.label },
      ...hubs.map<DataGridColumn<PositionRow>>((hub) => ({
        id: hub,
        header: hub,
        unit: hubPositionUnit(hub),
        type: "number",
        keepWhenEmpty: true,
        value: (row) => row.cells[hub]?.[view] ?? null,
        render: (row) => {
          const cell = row.cells[hub];
          if (!cell || cell.prompt) return <span className="trader-muted">–</span>;
          return formatMeasure("volume", cell[view], { signed: true });
        },
        flash: true,
        cellTitle: (row) => {
          const cell = row.cells[hub];
          if (!cell) return undefined;
          if (cell.prompt) return t("board.book.prompt_title");
          return t("board.book.cell_title", {
            physical: formatMeasure("volume", cell.physical, { signed: true }),
            financial: formatMeasure("volume", cell.financial, { signed: true }),
            net: formatMeasure("volume", cell.net, { signed: true }),
            unit: cell.unit,
          });
        },
      })),
    ],
    [hubs, t, view],
  );
  const totals = pnl?.totals ?? [];
  return (
    <>
      <div className="trader-book-top">
      <div className="trader-pnl" data-trader-pnl="">
        {totals.length === 0 ? (
          <EmptyState compact reason={pnl ? t("board.book.no_pnl") : t("board.book.pnl_loading")} />
        ) : (
          totals.map((total) => {
            const value = Number(total.day);
            return (
              <KeyFigure
                key={total.currency}
                label={t("board.book.day_pnl", { currency: total.currency })}
                value={formatMeasure("pnl", Number.isFinite(value) ? value : null)}
                unit={total.currency}
                size="lg"
                valueClassName={signedClass(value)}
                marker={pnl?.simulated_marks ? <SimMark t={t} /> : undefined}
                title={pnl?.method}
                live={{ watch: Number.isFinite(value) ? value : null, identity: `pnl|${total.currency}` }}
              />
            );
          })
        )}
      </div>
      <div className="trader-book-tools">
        <Segmented
          label={t("board.book.view")}
          value={view}
          onChange={setView}
          options={[
            { value: "net", label: t("board.book.net") },
            { value: "physical", label: t("board.book.physical") },
            { value: "financial", label: t("board.book.financial") },
          ]}
        />
      </div>
      </div>
      {positionEmpty ? (
        <EmptyState compact reason={positionEmpty} />
      ) : (
        <DataGrid
          id="trader-position"
          label={t("board.book.position")}
          columns={columns}
          rows={rows}
          rowKey={(row) => row.contract.key}
          density={compact ? "compact" : "regular"}
          phoneLayout="scroll"
          loading={position === null}
          rowAttributes={(row) => ({ "data-record": "position-contract", "data-record-id": row.contract.key })}
        />
      )}
      <div className="trader-order-row">
        <span className="trader-muted">{t("board.order.note")}</span>
        <Button size="sm" disabled title={t("board.order.note")}>
          {t("board.order.prepare")}
        </Button>
      </div>
    </>
  );
}

/* ------------------------------------------------------------------ fundamentals */

function FundamentalTable({ section, t, onSelect, selected }: { section: FundamentalSection; t: Translate; onSelect?: (selection: BoardSelection) => void; selected?: string | null }) {
  const selectable = Boolean(onSelect) && section.lines.some((line) => line.select);
  const columns = useMemo<DataGridColumn<FundamentalLine>[]>(
    () => [
      { id: "label", header: section.title, rowHeader: true, value: (line) => line.label },
      {
        id: "value",
        header: t("board.fund.value"),
        type: "number",
        keepWhenEmpty: true,
        value: (line) => line.value,
        render: (line) =>
          line.value === null ? (
            <span className="trader-muted" title={line.empty ?? undefined}>{line.empty ? t("board.fund.not_held") : "–"}</span>
          ) : (
            <>
              {formatMeasure(line.measure ?? "volume", line.value, { unit: line.measure === "percent" || line.measure === "temperature" ? undefined : line.unit, decimals: line.measure === "volume" ? (Math.abs(line.value) < 100 ? 1 : 0) : undefined, signed: line.measure === "temperature" || line.measure === "percent_change" ? true : undefined })}
              {line.simulated ? <SimMark t={t} /> : null}
            </>
          ),
        cellTitle: (line) =>
          line.value === null
            ? line.empty ?? undefined
            : t("board.fund.title", { day: line.asOf ?? "–", source: line.source ? sourceSystemLabel(line.source) : t("board.fund.source_unknown") }),
      },
      { id: "detail", header: <span className="ds-visually-hidden">{t("board.fund.detail")}</span>, type: "number", keepWhenEmpty: true, value: (line) => line.detail ?? null, render: (line) => <span className="trader-muted">{line.detail ?? ""}</span> },
    ],
    [section.title, t],
  );
  return (
    <DataGrid
      id={`trader-fund-${section.key}`}
      label={section.title}
      columns={columns}
      rows={section.lines}
      rowKey={(line) => line.key}
      density="compact"
      phoneLayout="scroll"
      rowAttributes={(line) => ({ "data-fundamental": line.key, "data-select": line.select ? selectionKey(line.select) : undefined })}
      onRowAction={selectable ? (line) => (line.select ? onSelect!(line.select) : undefined) : undefined}
      selectedKey={selectable ? section.lines.find((line) => line.select && selectionKey(line.select) === selected)?.key ?? null : undefined}
    />
  );
}

export function Fundamentals({ sections, t, note, onSelect, selected }: { sections: readonly FundamentalSection[]; t: Translate; note?: string | null; onSelect?: (selection: BoardSelection) => void; selected?: string | null }) {
  return (
    <div className="trader-fundamentals">
      {sections.map((section) => (
        <FundamentalTable key={section.key} section={section} t={t} onSelect={onSelect} selected={selected} />
      ))}
      {note ? <Foot>{note}</Foot> : null}
    </div>
  );
}

/* ------------------------------------------------------------------ what just happened */

/** "12 min", "3 h", "2 d": how old an event is, beside its time. */
export function ageWords(at: string, nowMs: number, t: Translate): string {
  const ahead = Math.round((Date.parse(at) - nowMs) / 60_000);
  // A calendar line falls due later: say how far ahead ("in 3 d"), not "0 min ago".
  if (Number.isFinite(ahead) && ahead >= 60) {
    return ahead < 48 * 60 ? t("calendar.due.in_h", { count: Math.round(ahead / 60) }) : t("calendar.due.in_d", { count: Math.round(ahead / 1440) });
  }
  const minutes = Math.max(0, Math.round((nowMs - Date.parse(at)) / 60_000));
  if (!Number.isFinite(minutes)) return "";
  if (minutes < 60) return t("board.events.age_min", { count: minutes });
  if (minutes < 48 * 60) return t("board.events.age_h", { count: Math.round(minutes / 60) });
  return t("board.events.age_d", { count: Math.round(minutes / 1440) });
}

export interface EventsProps {
  events: readonly BoardEvent[];
  nowMs: number;
  t: Translate;
  /** The licensed headline services the registry names: shown as an empty slot. */
  licensed: { publishers: string } | null;
  onSelect?: (selection: BoardSelection) => void;
  selected?: string | null;
}

/** Newest first: time and age, what, the hubs it bears on, the book mark; source on hover. */
export function Events({ events, nowMs, t, licensed, onSelect, selected = null }: EventsProps) {
  const columns = useMemo<DataGridColumn<BoardEvent>[]>(
    () => [
      {
        id: "at",
        header: t("board.events.time"),
        value: (event) => event.at,
        render: (event) => (
          <span className="trader-event-time">
            <Instant value={event.at} date="auto" />
            <span className="trader-muted">{ageWords(event.at, nowMs, t)}</span>
          </span>
        ),
      },
      {
        id: "what",
        header: t("board.events.what"),
        rowHeader: true,
        value: (event) => event.what,
        render: (event) => (
          <span className="trader-event-what">
            <span className="trader-event-kind" data-kind={event.kind}>{t(`board.events.kind.${event.kind}`)}</span>
            {", "}
            {event.what}
            {event.size ? `, ${formatMeasure("volume", event.size.value, { unit: event.size.unit, decimals: Math.abs(event.size.value) < 100 ? 1 : 0 })}` : ""}
            {event.until ? <> {t("board.events.until")} <Instant value={event.until} date="always" /></> : null}
            {event.simulated ? <SimMark t={t} /> : null}
          </span>
        ),
        cellTitle: (event) => t("board.events.source", { source: sourceSystemLabel(event.source) }),
      },
      {
        id: "hubs",
        header: t("board.events.hubs"),
        value: (event) => event.hubs.join(" "),
        render: (event) => (
          <span className="trader-event-hubs">
            {event.hubs.join(" · ") || <span className="trader-muted">–</span>}
            {event.touchesBook ? <StatusBadge tone="info" className="trader-event-book">{t("board.events.your_book")}</StatusBadge> : null}
          </span>
        ),
      },
    ],
    [nowMs, t],
  );
  const selectable = Boolean(onSelect);
  return (
    <div className="trader-events" data-trader-events="">
      <DataGrid
        id="trader-events"
        label={t("board.events.title")}
        columns={columns}
        rows={events}
        rowKey={(event) => event.key}
        density="compact"
        phoneLayout="scroll"
        empty={t("board.events.empty")}
        rowAttributes={(event) => ({
          "data-event": event.kind,
          "data-event-key": event.key,
          "data-alert": isAlertEvent(event, nowMs) ? "true" : undefined,
          "data-touches-book": event.touchesBook ? "true" : undefined,
        })}
        rowClassName={(event) => (isAlertEvent(event, nowMs) ? "trader-event-new" : undefined)}
        onRowAction={selectable ? (event) => (event.select ? onSelect!(event.select) : undefined) : undefined}
        selectedKey={selectable ? events.find((event) => event.select && `${event.key}` === selected)?.key ?? null : undefined}
      />
      <p className="trader-foot" data-licensed-slot={licensed ? "empty" : undefined}>
        {licensed ? t("board.events.licensed_slot", { publishers: licensed.publishers }) : t("board.events.licensed_none")}
      </p>
    </div>
  );
}
