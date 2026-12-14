/**
 * Cell-granular 100ms batched live board state (ADR Decision 43).
 *
 * Prevents high-frequency SSE quote bursts from rebuilding and re-rendering the entire
 * Desk → Board grid on every tick:
 *
 * 1. Coalesces rapid `quotes` / `nowMs` updates into at most one board pass per
 *    `BATCH_INTERVAL_MS` (100ms / 10 Hz).
 * 2. Reconciles cell objects structurally (`reconcileBoardCells`) so unchanged
 *    `(contract, hub)` cells and unchanged contract rows keep exact referential
 *    identity (`===`), enabling downstream memoization.
 * 3. Computes per-cell semantic tick direction (`"up" | "down"`) exclusively for
 *    cells whose numeric price actually moved.
 */
import { useEffect, useRef, useState } from "react";

import type { MarketQuoteDTO } from "../../api/client.ts";
import { buildBoard, type BoardCell, type BoardContract } from "../../app/model/traderBoardModel.ts";

export const BATCH_INTERVAL_MS = 100;
export const TICK_FLASH_MS = 250;

export type BoardGrid = Record<string, Record<string, BoardCell>>;
export type TickDirectionMap = Record<string, "up" | "down">;

function samePublished(
  a: BoardCell["published"],
  b: BoardCell["published"],
): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  return (
    a.day === b.day &&
    a.kind === b.kind &&
    a.status === b.status &&
    a.name === b.name &&
    a.publisher === b.publisher &&
    a.consent === b.consent &&
    a.consentWithdrawn === b.consentWithdrawn &&
    a.deliveryStart === b.deliveryStart &&
    a.deliveryEnd === b.deliveryEnd
  );
}

/** True when two BoardCell objects represent the exact same visible quote state. */
export function sameBoardCell(a: BoardCell | undefined, b: BoardCell | undefined): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  return (
    a.status === b.status &&
    a.bid === b.bid &&
    a.offer === b.offer &&
    a.last === b.last &&
    a.change === b.change &&
    a.stale === b.stale &&
    a.simulated === b.simulated &&
    a.observedAt === b.observedAt &&
    a.source === b.source &&
    a.unit === b.unit &&
    a.closeDay === b.closeDay &&
    a.quotedBeside === b.quotedBeside &&
    a.publishedSource === b.publishedSource &&
    samePublished(a.published, b.published)
  );
}

/**
 * Reconcile a freshly computed board grid against the previous grid, preserving
 * exact object references (`===`) for every unchanged cell and every unchanged row.
 */
export function reconcileBoardCells(prev: BoardGrid, next: BoardGrid): BoardGrid {
  const prevKeys = Object.keys(prev);
  const nextKeys = Object.keys(next);
  let gridChanged = prevKeys.length !== nextKeys.length;
  const out: BoardGrid = {};

  for (const contractKey of nextKeys) {
    const prevRow = prev[contractKey];
    const nextRow = next[contractKey];
    if (!prevRow) {
      out[contractKey] = nextRow;
      gridChanged = true;
      continue;
    }
    const prevHubs = Object.keys(prevRow);
    const nextHubs = Object.keys(nextRow);
    let rowChanged = prevHubs.length !== nextHubs.length;
    const reconciledRow: Record<string, BoardCell> = {};

    for (const hub of nextHubs) {
      const prevCell = prevRow[hub];
      const nextCell = nextRow[hub];
      if (sameBoardCell(prevCell, nextCell)) {
        reconciledRow[hub] = prevCell;
      } else {
        reconciledRow[hub] = nextCell;
        rowChanged = true;
      }
    }
    out[contractKey] = rowChanged ? reconciledRow : prevRow;
    if (rowChanged) gridChanged = true;
  }

  return gridChanged ? out : prev;
}

function numericAnchor(cell: BoardCell | undefined): number | null {
  if (!cell || cell.status !== "priced") return null;
  if (cell.last !== null) return cell.last;
  if (cell.bid !== null && cell.offer !== null) return (cell.bid + cell.offer) / 2;
  return cell.bid ?? cell.offer;
}

/** Identify only the `(contract:hub)` cells whose numeric price ticked up or down. */
export function computeTickDirections(prev: BoardGrid, next: BoardGrid): TickDirectionMap {
  const ticks: TickDirectionMap = {};
  for (const [contractKey, nextRow] of Object.entries(next)) {
    const prevRow = prev[contractKey];
    if (!prevRow) continue;
    for (const [hub, nextCell] of Object.entries(nextRow)) {
      const prevCell = prevRow[hub];
      if (prevCell === nextCell || nextCell.stale) continue;
      const before = numericAnchor(prevCell);
      const after = numericAnchor(nextCell);
      if (before !== null && after !== null && after !== before) {
        ticks[`${contractKey}:${hub}`] = after > before ? "up" : "down";
      }
    }
  }
  return ticks;
}

export interface BatchedBoardResult {
  cells: BoardGrid;
  tickDirections: TickDirectionMap;
}

/**
 * Coalesces live quote updates at `batchMs` (default 100ms) with structural sharing
 * across unchanged cells and 250ms semantic tick-flash expiration.
 */
export function useBatchedBoard(
  quotes: readonly MarketQuoteDTO[],
  contracts: readonly BoardContract[],
  hubs: readonly string[],
  nowMs: number,
  batchMs: number = BATCH_INTERVAL_MS,
): BatchedBoardResult {
  const [cells, setCells] = useState<BoardGrid>(() => buildBoard(quotes, contracts, hubs, nowMs));
  const [tickDirections, setTickDirections] = useState<TickDirectionMap>({});

  const latestRef = useRef({ quotes, contracts, hubs, nowMs });
  latestRef.current = { quotes, contracts, hubs, nowMs };

  const lastFlushRef = useRef<number>(Date.now());
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const flashTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    const flush = () => {
      timerRef.current = null;
      lastFlushRef.current = Date.now();
      const { quotes: q, contracts: c, hubs: h, nowMs: now } = latestRef.current;
      const computed = buildBoard(q, c, h, now);
      setCells((prev) => {
        const reconciled = reconcileBoardCells(prev, computed);
        if (reconciled === prev) return prev;
        const ticks = computeTickDirections(prev, reconciled);
        if (Object.keys(ticks).length > 0) {
          setTickDirections(ticks);
          if (flashTimerRef.current) clearTimeout(flashTimerRef.current);
          flashTimerRef.current = setTimeout(() => {
            flashTimerRef.current = null;
            setTickDirections({});
          }, TICK_FLASH_MS);
        }
        return reconciled;
      });
    };

    const elapsed = Date.now() - lastFlushRef.current;
    if (elapsed >= batchMs) {
      flush();
    } else if (!timerRef.current) {
      timerRef.current = setTimeout(flush, batchMs - elapsed);
    }
  }, [quotes, contracts, hubs, nowMs, batchMs]);

  useEffect(
    () => () => {
      if (timerRef.current) clearTimeout(timerRef.current);
      if (flashTimerRef.current) clearTimeout(flashTimerRef.current);
    },
    [],
  );

  return { cells, tickDirections };
}
