/**
 * Where the live quote deltas join the market snapshot.
 *
 * The board is hydrated by a snapshot (the market projection's quotes slice: the newest quote of
 * each series, `(hub, product, delivery start, delivery end, source system)`) and then kept
 * current by the deltas of the live stream. Two reads of the same series can reach the client in
 * either order, so the join is defined here, in one place, and does ordering and selection only
 * (no price, unit, FX or spread arithmetic):
 *
 * - A series' row is whichever quote is newest by `observed_at_utc`, then `quote_id`: the order
 *   the server's own "newest per series" read uses. A delta (or a snapshot) never replaces a row
 *   with an older quote, and the same quote twice changes nothing. That makes every application
 *   order-independent and idempotent, which is what lets the join work without a sequence
 *   number: the stream's event id is the connection's resume position, shared by every delta of
 *   an event, not a sequence (api/routes/public/streaming.py), so there is none to compare.
 * - While a snapshot request is in flight the deltas are also journaled (bounded). When the
 *   snapshot arrives it is written, then the journal since the request was issued is replayed
 *   over it: a delta older than the snapshot's row for its series is dropped by the order above,
 *   a newer one is applied once. A snapshot older than a delta can therefore never put the board
 *   back, and a delta delivered while the snapshot was on its way is never lost.
 * - A delta of a known series with a new `quote_id` (every tick is one) replaces that series'
 *   row's quote id, prices and time; every other field of the row stays the server's. A delta of
 *   a series the board does not hold is counted as unseen, and the caller reads.
 * - What the stream cannot repair (a reconnect, a batch larger than the event carries, a
 *   journal that overflowed) is asked for with `requestResync`: ONE snapshot read, coalesced
 *   however many gaps arrive, and one more after it when a gap arrived while it was in flight.
 * - Read rate: a "soft" reason (`unseen`, `notice`) is floored at one read per
 *   `QUOTE_SOFT_RESYNC_MS`, a request inside the window fires once when it ends (trailing edge);
 *   a "hard" reason (reconnect, truncated, overflow) fires at once. At most one read is in
 *   flight and at most one is queued behind it. A series a completed snapshot did not contain
 *   is remembered as not on this board and never asks for a read again (each applied snapshot
 *   re-checks the memory against its own rows), so a series outside the board's scope cannot
 *   loop reads.
 */
import type { LiveQuoteDelta } from "@/app/data/liveStream";
import type { MarketQuoteDTO } from "@/api/types/market";

/** Deltas the journal keeps while snapshots are in flight; past it, a resync is asked for. */
export const QUOTE_JOURNAL_CAPACITY = 5_000;
/** The least time between two soft resync reads (a bare notice, an unseen series). */
export const QUOTE_SOFT_RESYNC_MS = 10_000;
/** Series remembered as not on this board at most. */
export const QUOTE_ABSENT_CAPACITY = 500;
/** Resync requests within this long of the last one fired are covered by it. */
export const QUOTE_RESYNC_COALESCE_MS = 250;

export type QuoteGapReason = "reconnect" | "truncated" | "overflow" | "unseen" | "notice";

function isSoft(reason: QuoteGapReason): boolean {
  return reason === "unseen" || reason === "notice";
}

type Instant = readonly [ms: number, sub: number];

function instant(value: string | null | undefined): Instant | null {
  if (!value) return null;
  const text = /(Z|[+-]\d{2}:?\d{2})$/.test(value) ? value : `${value}Z`;
  const ms = Date.parse(text);
  if (!Number.isFinite(ms)) return null;
  // Microseconds past the millisecond decide a tie the Date cannot see.
  const fraction = /\.(\d+)/.exec(value)?.[1] ?? "";
  const sub = Number(fraction.slice(3).padEnd(3, "0").slice(0, 3));
  return [ms, Number.isFinite(sub) ? sub : 0];
}

function compareInstants(a: Instant | null, b: Instant | null): number {
  if (a === null || b === null) return a === b ? 0 : a === null ? -1 : 1;
  return a[0] - b[0] || a[1] - b[1];
}

interface Ordered {
  quote_id: string;
  observed_at_utc?: string | null;
}

/** Whether `candidate` is a strictly newer quote than `held`: later observed time, else greater id. */
export function isNewerQuote(candidate: Ordered, held: Ordered): boolean {
  const order = compareInstants(instant(candidate.observed_at_utc), instant(held.observed_at_utc));
  if (order !== 0) return order > 0;
  return candidate.quote_id > held.quote_id;
}

interface SeriesFields {
  hub?: string | null;
  product?: string | null;
  source_system?: string | null;
  delivery_start_utc?: string | null;
  delivery_end_utc?: string | null;
}

/** The series key of a quote or delta, or null when the delivery window is not stated. */
export function quoteSeriesKey(item: SeriesFields): string | null {
  const start = instant(item.delivery_start_utc);
  const end = instant(item.delivery_end_utc);
  if (!item.hub || !item.product || !item.source_system || start === null || end === null) return null;
  return `${item.hub}|${item.product}|${start[0]}|${end[0]}|${item.source_system}`;
}

export interface QuoteReconciled {
  quotes: MarketQuoteDTO[];
  /** Rows replaced by a newer quote. */
  patchedCount: number;
  /** Series (or quote ids, for a delta that states no delivery window) the rows do not hold. */
  unseenCount: number;
  /** The series keys (or `id|<quote_id>`) behind `unseenCount`. */
  unseenKeys: string[];
  latestObservedAtUtc: string | null;
}

/**
 * Apply deltas to the held rows, newest-wins. Pure: returns `rows` itself when nothing changed.
 */
export function reconcileQuotes(
  rows: readonly MarketQuoteDTO[],
  deltas: Iterable<LiveQuoteDelta>,
): QuoteReconciled {
  // The newest delta of each series (or of each quote id, without a delivery window).
  const winners = new Map<string, LiveQuoteDelta>();
  for (const delta of deltas) {
    if (!delta || typeof delta.quote_id !== "string" || !delta.quote_id) continue;
    const key = quoteSeriesKey(delta) ?? `id|${delta.quote_id}`;
    const held = winners.get(key);
    if (!held || isNewerQuote(delta, held)) winners.set(key, delta);
  }
  if (winners.size === 0) {
    return { quotes: rows as MarketQuoteDTO[], patchedCount: 0, unseenCount: 0, unseenKeys: [], latestObservedAtUtc: null };
  }
  const bySeries = new Map<string, number>();
  const byId = new Map<string, number>();
  rows.forEach((row, index) => {
    byId.set(row.quote_id, index);
    const key = quoteSeriesKey(row);
    if (key === null) return;
    const at = bySeries.get(key);
    if (at === undefined || isNewerQuote(row, rows[at])) bySeries.set(key, index);
  });

  let next: MarketQuoteDTO[] | null = null;
  let patchedCount = 0;
  const unseenKeys: string[] = [];
  let latestObservedAtUtc: string | null = null;
  for (const [key, delta] of winners) {
    const index = bySeries.get(key) ?? byId.get(delta.quote_id);
    if (index === undefined || instant(delta.observed_at_utc) === null) {
      unseenKeys.push(key);
      continue;
    }
    const row = (next ?? rows)[index];
    if (!isNewerQuote(delta, row)) continue;
    const pick = <T,>(value: T | undefined, held: T) => (value === undefined ? held : value);
    next ??= rows.slice();
    next[index] = {
      ...row,
      quote_id: delta.quote_id,
      bid_price: pick(delta.bid_price, row.bid_price),
      ask_price: pick(delta.ask_price, row.ask_price),
      last_price: pick(delta.last_price, row.last_price),
      observed_at_utc: delta.observed_at_utc ?? row.observed_at_utc,
    };
    patchedCount += 1;
    const seen = delta.observed_at_utc;
    if (seen && compareInstants(instant(seen), instant(latestObservedAtUtc)) > 0) latestObservedAtUtc = seen;
  }
  return {
    quotes: next ?? (rows as MarketQuoteDTO[]),
    patchedCount,
    unseenCount: unseenKeys.length,
    unseenKeys,
    latestObservedAtUtc,
  };
}

/** A snapshot request's place in the journal; opaque to the caller. */
export interface QuoteMark {
  readonly epoch: number;
  readonly seq: number;
}

export interface QuoteJoinOptions {
  capacity?: number;
  clock?: () => number;
  softFloorMs?: number;
  /** Injectable timers (tests); default the global ones. */
  setTimer?: (run: () => void, ms: number) => unknown;
  clearTimer?: (handle: unknown) => void;
}

/**
 * The journal of deltas received while snapshots are in flight, and the one coalesced resync.
 * Single-threaded state, no timers: nothing here can outlive the session or leak a handle.
 */
export function createQuoteJoin(options: QuoteJoinOptions = {}) {
  const capacity = options.capacity ?? QUOTE_JOURNAL_CAPACITY;
  const now = options.clock ?? (() => Date.now());
  const floor = options.softFloorMs ?? QUOTE_SOFT_RESYNC_MS;
  const setTimer = options.setTimer ?? ((run: () => void, ms: number) => setTimeout(run, ms));
  const clearTimer = options.clearTimer ?? ((handle: unknown) => clearTimeout(handle as ReturnType<typeof setTimeout>));
  let journal: LiveQuoteDelta[] = [];
  let firstSeq = 0;
  let nextSeq = 0;
  let epoch = 0;
  let inFlight = 0;
  let wantedHard = false;
  let wantedSoft = false;
  let wantedReason: QuoteGapReason = "reconnect";
  let softTimer: unknown = null;
  let lastReadAt: number | null = null;
  let firedAt: number | null = null;
  let fire: ((reason: QuoteGapReason) => void) | null = null;
  // Series a snapshot did not hold, and those reported unseen that no snapshot has judged yet.
  let absent = new Set<string>();
  const suspects = new Set<string>();

  function clearSoftTimer() {
    if (softTimer !== null) clearTimer(softTimer);
    softTimer = null;
  }

  function runResync(reason: QuoteGapReason) {
    clearSoftTimer();
    wantedSoft = false;
    wantedHard = false;
    if (!fire) return;
    lastReadAt = firedAt = now();
    fire(reason);
  }

  /** A soft read now when the floor allows, else once when it ends. */
  function softResync(reason: QuoteGapReason) {
    if (!fire) return;
    const due = lastReadAt === null ? 0 : lastReadAt + floor;
    if (now() >= due) {
      runResync(reason);
      return;
    }
    if (softTimer !== null) return;
    softTimer = setTimer(() => {
      softTimer = null;
      if (!fire) return;
      if (inFlight > 0) {
        wantedSoft = true;
        return;
      }
      runResync(reason);
    }, due - now());
  }

  function requestResync(reason: QuoteGapReason): void {
    if (!fire) return;
    if (inFlight > 0) {
      wantedReason = reason;
      if (isSoft(reason)) wantedSoft = true;
      else wantedHard = true;
      return;
    }
    if (isSoft(reason)) {
      softResync(reason);
      return;
    }
    // Already asked for a moment ago (the read has not issued its request yet).
    if (firedAt !== null && now() - firedAt < QUOTE_RESYNC_COALESCE_MS) return;
    runResync(reason);
  }

  function trim(set: Set<string>) {
    while (set.size > QUOTE_ABSENT_CAPACITY) set.delete(set.values().next().value as string);
  }

  return {
    /** A snapshot request is being issued now: deltas from here on are journaled for it. */
    begin(): QuoteMark {
      inFlight += 1;
      // This request is issued after every gap seen so far: it answers them.
      wantedHard = wantedSoft = false;
      clearSoftTimer();
      lastReadAt = now();
      firedAt = null;
      return { epoch, seq: nextSeq };
    },

    /**
     * The request ended (answered, failed or superseded); runs the resync a gap during it asked
     * for. Given its own `mark`, a request begun before a `reset()` ends nothing: the reset
     * already cleared it, and the counter and journal now belong to a newer request.
     */
    end(mark?: QuoteMark): void {
      if (mark && mark.epoch !== epoch) return;
      inFlight = Math.max(0, inFlight - 1);
      if (inFlight > 0) return;
      journal = [];
      firstSeq = nextSeq;
      if (wantedHard) runResync(wantedReason);
      else if (wantedSoft) {
        wantedSoft = false;
        softResync(wantedReason);
      }
    },

    /** Whether a snapshot request is in flight (its answer will replay what is journaled). */
    inFlight(): boolean {
      return inFlight > 0;
    },

    /** Journal deltas while a snapshot is in flight (a no-op otherwise: nothing needs them). */
    record(deltas: Iterable<LiveQuoteDelta>): void {
      if (inFlight === 0) return;
      for (const delta of deltas) {
        journal.push(delta);
        nextSeq += 1;
      }
      if (journal.length > capacity) {
        const drop = journal.length - capacity;
        journal = journal.slice(drop);
        firstSeq += drop;
      }
    },

    /**
     * The snapshot `rows` were written for the request `mark`: replay the journal since it over
     * them. Returns the rows to keep. A journal that overflowed since the mark cannot be
     * complete: it asks for a resync (run when the request ends).
     */
    replay(rows: readonly MarketQuoteDTO[], mark: QuoteMark): QuoteReconciled {
      if (mark.epoch !== epoch) {
        return { quotes: rows as MarketQuoteDTO[], patchedCount: 0, unseenCount: 0, unseenKeys: [], latestObservedAtUtc: null };
      }
      if (mark.seq < firstSeq) requestResync("overflow");
      const since = journal.slice(Math.max(0, mark.seq - firstSeq));
      const result = reconcileQuotes(rows, since);
      // What this snapshot proves absent: those remembered, those reported and those journaled
      // that its rows do not hold. A series it does hold is no longer absent.
      const present = new Set<string>();
      for (const row of rows) {
        present.add(`id|${row.quote_id}`);
        const key = quoteSeriesKey(row);
        if (key !== null) present.add(key);
      }
      const proven = new Set<string>();
      for (const key of [...absent, ...suspects, ...result.unseenKeys]) if (!present.has(key)) proven.add(key);
      trim(proven);
      absent = proven;
      suspects.clear();
      return result;
    },

    /**
     * Series keys reported unseen by a live patch: how many of them no snapshot has yet shown
     * absent (only those are worth a read). They are judged by the next snapshot.
     */
    noteUnseen(keys: readonly string[]): number {
      let fresh = 0;
      for (const key of keys) {
        if (absent.has(key)) continue;
        fresh += 1;
        suspects.add(key);
      }
      trim(suspects);
      return fresh;
    },

    /** Something the stream cannot repair happened: one snapshot read, coalesced. */
    requestResync,

    /** The snapshot read a resync runs (the market read); null unbinds. */
    bind(read: ((reason: QuoteGapReason) => void) | null): void {
      fire = read;
      if (!read) {
        wantedHard = wantedSoft = false;
        clearSoftTimer();
        firedAt = null;
      }
    },

    /** Sign-out or identity change: nothing journaled or asked for belongs to the next session. */
    reset(): void {
      epoch += 1;
      journal = [];
      firstSeq = nextSeq;
      inFlight = 0;
      wantedHard = wantedSoft = false;
      clearSoftTimer();
      lastReadAt = firedAt = null;
      absent = new Set();
      suspects.clear();
    },

    /** Tests: how many deltas the journal holds. */
    journalSize(): number {
      return journal.length;
    },
  };
}

export type QuoteJoin = ReturnType<typeof createQuoteJoin>;

/** The tab's one join (the market lane's snapshot and the live stream meet here). */
export const quoteJoin: QuoteJoin = createQuoteJoin();
