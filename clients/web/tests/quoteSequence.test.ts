/**
 * Where the live quote deltas join the market snapshot (app/data/quoteSequence.ts).
 *
 * The races: a delta that arrives while a snapshot is in flight, older or newer than it; the same
 * delta twice; two deltas out of order; a series whose newest tick has a quote id the board does
 * not hold; a gap (reconnect, truncated batch, overflowed journal) and the ONE resync it asks for.
 */
import assert from "node:assert/strict";
import test, { after } from "node:test";

import type { LiveQuoteDelta } from "../src/app/data/liveStream.ts";
import {
  QUOTE_RESYNC_COALESCE_MS,
  QUOTE_SOFT_RESYNC_MS,
  createQuoteJoin,
  isNewerQuote,
  reconcileQuotes,
} from "../src/app/data/quoteSequence.ts";
import type { MarketQuoteDTO } from "../src/api/types/market.ts";
import { AUTHENTICATED_AUTH_STATE } from "../src/stores/workspaceLoading.ts";
import { closeApiStoreHarness, deferred, loadApiStore, settle } from "./support/apiStoreHarness.ts";

after(closeApiStoreHarness);

const START = "2026-12-10T05:00:00Z";
const END = "2026-12-11T05:00:00Z";

function row(id: string, at: string, bid = 30, ask = 31, extra: Partial<MarketQuoteDTO> = {}): MarketQuoteDTO {
  return {
    quote_id: id,
    source_system: "EEX",
    venue: "EEX",
    instrument_id: "EEX-TTF-DA",
    hub: "TTF",
    product: "day-ahead",
    delivery_start_utc: START,
    delivery_end_utc: END,
    bid_price: bid,
    ask_price: ask,
    last_price: null,
    currency: "EUR",
    unit: "MWh",
    observed_at_utc: at,
    received_at_utc: at,
    source_reference: "feed:EEX",
    freshness: "streaming",
    quality_score: 1,
    simulated: false,
    ...extra,
  } as MarketQuoteDTO;
}

function delta(id: string, at: string, bid = 30, ask = 31, extra: Partial<LiveQuoteDelta> = {}): LiveQuoteDelta {
  return {
    quote_id: id,
    hub: "TTF",
    product: "day-ahead",
    bid_price: bid,
    ask_price: ask,
    last_price: null,
    currency: "EUR",
    source_system: "EEX",
    observed_at_utc: at,
    instrument_id: "EEX-TTF-DA",
    // The server's own spelling of the same instants: the key must not depend on it.
    delivery_start_utc: "2026-12-10T05:00:00+00:00",
    delivery_end_utc: "2026-12-11T05:00:00+00:00",
    ...extra,
  };
}

const T1 = "2026-12-09T10:00:01Z";
const T2 = "2026-12-09T10:00:02Z";
const T3 = "2026-12-09T10:00:03Z";

test("newest wins by observed time, then by quote id; the same quote twice is no change", () => {
  assert.equal(isNewerQuote({ quote_id: "a", observed_at_utc: T2 }, { quote_id: "z", observed_at_utc: T1 }), true);
  assert.equal(isNewerQuote({ quote_id: "z", observed_at_utc: T1 }, { quote_id: "a", observed_at_utc: T2 }), false);
  assert.equal(isNewerQuote({ quote_id: "b", observed_at_utc: T1 }, { quote_id: "a", observed_at_utc: T1 }), true);
  assert.equal(isNewerQuote({ quote_id: "a", observed_at_utc: T1 }, { quote_id: "a", observed_at_utc: T1 }), false);
  // Microseconds past the millisecond decide, whatever the zone is spelt like.
  assert.equal(
    isNewerQuote(
      { quote_id: "a", observed_at_utc: "2026-12-09T10:00:01.000900+00:00" },
      { quote_id: "z", observed_at_utc: "2026-12-09T10:00:01.000100Z" },
    ),
    true,
  );
});

test("a delta of a known series with a new quote id replaces that row's quote, prices and time only", () => {
  const rows = [row("q1", T1, 30, 31, { resolved_price: null, venue: "EEX Spot" })];
  const out = reconcileQuotes(rows, [delta("q2", T2, 32, 33)]);
  assert.equal(out.patchedCount, 1);
  assert.equal(out.unseenCount, 0);
  assert.equal(out.latestObservedAtUtc, T2);
  assert.deepEqual(
    [out.quotes[0].quote_id, out.quotes[0].bid_price, out.quotes[0].ask_price, out.quotes[0].observed_at_utc],
    ["q2", 32, 33, T2],
  );
  assert.equal(out.quotes[0].venue, "EEX Spot", "the server's own fields stay");
  assert.equal(rows[0].quote_id, "q1", "the input is not mutated");
});

test("a delta older than the row, or the row's own quote again, changes nothing and returns the same array", () => {
  const rows = [row("q2", T2, 32, 33)];
  assert.equal(reconcileQuotes(rows, [delta("q1", T1, 99, 99)]).quotes, rows, "older: dropped");
  assert.equal(reconcileQuotes(rows, [delta("q2", T2, 99, 99)]).patchedCount, 0, "duplicate: idempotent");
  const once = reconcileQuotes(rows, [delta("q3", T3, 34, 35)]);
  const twice = reconcileQuotes(once.quotes, [delta("q3", T3, 34, 35)]);
  assert.equal(twice.quotes, once.quotes, "delivered twice, applied once");
});

test("two deltas of a series in either order leave the newer one", () => {
  const rows = [row("q0", T1)];
  const forward = reconcileQuotes(rows, [delta("q2", T2, 32, 33), delta("q3", T3, 34, 35)]);
  const backward = reconcileQuotes(rows, [delta("q3", T3, 34, 35), delta("q2", T2, 32, 33)]);
  assert.equal(forward.quotes[0].quote_id, "q3");
  assert.deepEqual(backward.quotes, forward.quotes);
});

test("a series the board does not hold is unseen; so is a delta that states no delivery window and no known id", () => {
  const rows = [row("q1", T1)];
  const other = delta("q9", T2, 1, 2, { delivery_start_utc: "2026-12-12T05:00:00Z", delivery_end_utc: "2026-12-13T05:00:00Z" });
  assert.equal(reconcileQuotes(rows, [other]).unseenCount, 1);
  const bare = delta("q8", T2, 1, 2, { delivery_start_utc: undefined, delivery_end_utc: undefined });
  assert.equal(reconcileQuotes(rows, [bare]).unseenCount, 1);
  // An older server's delta (no window) still patches the row it names by id.
  const named = delta("q1", T1, 1, 2, { delivery_start_utc: undefined, delivery_end_utc: undefined });
  assert.equal(reconcileQuotes(rows, [named]).unseenCount, 0);
});

test("a delta journaled while the snapshot was in flight: older than the snapshot is dropped, newer is applied once", () => {
  const join = createQuoteJoin();
  const mark = join.begin();
  // Arrive during the request: one the snapshot already contains (older), one it does not.
  join.record([delta("q2", T2, 32, 33)]);
  join.record([delta("q4", "2026-12-09T10:00:04Z", 36, 37)]);
  const snapshot = [row("q3", T3, 34, 35)];
  const out = join.replay(snapshot, mark);
  assert.equal(out.quotes[0].quote_id, "q4", "the newer delta is on the board");
  assert.equal(out.patchedCount, 1);
  // Replaying the same journal over the result is a no-op (idempotent).
  assert.equal(join.replay(out.quotes, mark).quotes, out.quotes);
  join.end();
});

test("the snapshot is not overwritten by an older one: a delta that beat it is replayed over it", () => {
  const join = createQuoteJoin();
  const mark = join.begin();
  join.record([delta("q5", "2026-12-09T10:00:05Z", 40, 41)]);
  const stale = join.replay([row("q1", T1)], mark);
  assert.equal(stale.quotes[0].quote_id, "q5");
  join.end();
});

test("deltas received with no snapshot in flight are not journaled; the journal empties when the last request ends", () => {
  const join = createQuoteJoin();
  join.record([delta("q1", T1)]);
  assert.equal(join.journalSize(), 0);
  join.begin();
  join.record([delta("q1", T1), delta("q2", T2)]);
  assert.equal(join.journalSize(), 2);
  join.end();
  assert.equal(join.journalSize(), 0);
});

test("a gap asks for exactly one resync, however many arrive together", () => {
  let now = 0;
  const reads: string[] = [];
  const join = createQuoteJoin({ clock: () => now });
  join.bind((reason) => reads.push(reason));
  join.requestResync("reconnect");
  join.requestResync("truncated");
  join.requestResync("notice");
  assert.deepEqual(reads, ["reconnect"], "the first fires, the rest are covered by it");
  // The read issued its request: the next gap is a new one, answered after that read ends.
  join.begin();
  join.requestResync("reconnect");
  join.requestResync("truncated");
  assert.deepEqual(reads, ["reconnect"], "in flight: nothing yet");
  join.end();
  assert.deepEqual(reads, ["reconnect", "truncated"], "one more, not two (for the latest reason)");
  // Later, with the read long since issued and ended, a new gap fires again.
  now += QUOTE_RESYNC_COALESCE_MS + 1;
  join.requestResync("truncated");
  assert.equal(reads.length, 3);
});

test("a gap seen before a request was issued is answered by that request", () => {
  const reads: string[] = [];
  const join = createQuoteJoin();
  join.bind((reason) => reads.push(reason));
  join.begin();
  join.requestResync("reconnect"); // arrives while the first request is in flight
  join.begin(); // a second request, issued after the gap, answers it
  join.end();
  join.end();
  assert.deepEqual(reads, []);
});

test("an overflowing journal is bounded and asks for a resync once the request ends", () => {
  const reads: string[] = [];
  const join = createQuoteJoin({ capacity: 3 });
  join.bind((reason) => reads.push(reason));
  const mark = join.begin();
  for (let n = 1; n <= 10; n += 1) join.record([delta(`q${n}`, `2026-12-09T10:00:${String(10 + n)}Z`, n, n + 1)]);
  assert.equal(join.journalSize(), 3);
  const out = join.replay([row("q0", T1)], mark);
  assert.equal(out.quotes[0].quote_id, "q10", "what is kept is replayed");
  assert.deepEqual(reads, [], "asked for only when the request ends");
  join.end();
  assert.deepEqual(reads, ["overflow"]);
});

test("a reset (sign-out) drops the journal and a stale request's mark replays nothing", () => {
  const reads: string[] = [];
  const join = createQuoteJoin();
  join.bind((reason) => reads.push(reason));
  const mark = join.begin();
  join.record([delta("q5", T3)]);
  join.reset();
  const rows = [row("q1", T1)];
  assert.equal(join.replay(rows, mark).quotes, rows);
  join.end();
  assert.deepEqual(reads, []);
});

test("a request begun before a reset ends nothing of the request begun after it", () => {
  const join = createQuoteJoin();
  const old = join.begin();
  join.reset();
  const fresh = join.begin();
  join.record([delta("q5", T3)]);
  // The old request settles late: it must not decrement the counter or clear the new journal.
  join.end(old);
  assert.equal(join.inFlight(), true);
  assert.equal(join.journalSize(), 1);
  assert.equal(join.replay([row("q1", T1)], fresh).patchedCount >= 0, true);
  join.end(fresh);
  assert.equal(join.inFlight(), false);
  assert.equal(join.journalSize(), 0);
});

test("without a bound read nothing is asked for", () => {
  const join = createQuoteJoin();
  join.requestResync("reconnect");
  join.begin();
  join.requestResync("reconnect");
  join.end();
});

// ---------------------------------------------------------------------------
// The store: the snapshot arrives after a newer delta
// ---------------------------------------------------------------------------

function projection(rows: MarketQuoteDTO[]): Record<string, unknown> {
  return {
    projection: "market-context",
    projection_version: "market-context/v1",
    as_of_utc: "2026-12-09T10:00:00+00:00",
    time_basis: { basis: "as_of_instant", gas_day: "2026-12-09", gas_day_calendar: "EU-CAM-UTC-2025" },
    slices: { quotes: { available: true, row_count: rows.length, rows } },
  };
}

test("the store replays a delta that arrived while the snapshot was in flight over the older snapshot", async () => {
  const harness = await loadApiStore();
  const { store } = harness;
  const join = (await harness.load<typeof import("../src/app/data/quoteSequence.ts")>("/src/app/data/quoteSequence.ts")).quoteJoin;
  store.setState({ authState: AUTHENTICATED_AUTH_STATE });
  const answer = deferred<unknown>();
  harness.answer("marketContext", () => answer.promise);

  const read = store.getState().refreshMarketData();
  await settle();
  assert.equal(join.inFlight(), true);
  // The board is empty; a tick arrives during the request, newer than what the snapshot will hold.
  const during = store.getState().applyLiveQuotePatch(new Map([["q3", delta("q3", T3, 34, 35)]]));
  assert.equal(during.unseenCount, 0, "the snapshot in flight answers it; no extra read is asked for");
  answer.resolve({ data: projection([row("q2", T2, 32, 33)]), meta: {} });
  await read;
  await settle();
  const quotes = store.getState().marketQuotes;
  assert.deepEqual(quotes.map((quote) => [quote.quote_id, quote.bid_price]), [["q3", 34]]);
  assert.equal(store.getState().marketLastUpdatedAtUtc, T3);
  assert.equal(join.inFlight(), false);
});

test("the store keeps a newer snapshot row over an older delta, and a tick of a known series needs no read", async () => {
  const harness = await loadApiStore();
  const { store } = harness;
  store.setState({ authState: AUTHENTICATED_AUTH_STATE });
  harness.answer("marketContext", () => ({ data: projection([row("q3", T3, 34, 35)]), meta: {} }));
  await store.getState().refreshMarketData();
  await settle();
  const old = store.getState().applyLiveQuotePatch(new Map([["q1", delta("q1", T1, 1, 2)]]));
  assert.deepEqual(old, { patchedCount: 0, unseenCount: 0 });
  assert.equal(store.getState().marketQuotes[0].quote_id, "q3");
  const tick = store.getState().applyLiveQuotePatch(new Map([["q4", delta("q4", "2026-12-09T10:00:04Z", 36, 37)]]));
  assert.deepEqual(tick, { patchedCount: 1, unseenCount: 0 });
  assert.equal(store.getState().marketQuotes[0].bid_price, 36);
});

// ---------------------------------------------------------------------------
// The read-rate bound
// ---------------------------------------------------------------------------

/** A clock and timers the test advances; `pending` is how many timers are still armed. */
function fakeTime() {
  let t = 1_000_000;
  const timers = new Map<number, { at: number; run: () => void }>();
  let id = 0;
  return {
    now: () => t,
    setTimer: (run: () => void, ms: number) => {
      id += 1;
      timers.set(id, { at: t + ms, run });
      return id;
    },
    clearTimer: (handle: unknown) => void timers.delete(handle as number),
    pending: () => timers.size,
    advance(ms: number) {
      const end = t + ms;
      for (;;) {
        const next = [...timers.entries()].filter(([, timer]) => timer.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
        if (!next) break;
        timers.delete(next[0]);
        t = Math.max(t, next[1].at);
        next[1].run();
      }
      t = end;
    },
  };
}

/** A join whose read is a snapshot of `rows` that answers at once. */
function joinWithReads(time: ReturnType<typeof fakeTime>, snapshot: () => MarketQuoteDTO[] = () => []) {
  const reads: string[] = [];
  const join = createQuoteJoin({ clock: time.now, setTimer: time.setTimer, clearTimer: time.clearTimer });
  join.bind((reason) => {
    reads.push(reason);
    const mark = join.begin();
    join.replay(snapshot(), mark);
    join.end();
  });
  return { join, reads };
}

function otherSeries(n: number): LiveQuoteDelta {
  const day = String(10 + (n % 15)).padStart(2, "0");
  return delta(`u${n}`, T2, 1, 2, { product: `p${n}`, delivery_start_utc: `2026-12-${day}T05:00:00Z` });
}

test("100 flushes of ever-new unseen series over 10 s issue at most 6 reads", () => {
  const time = fakeTime();
  const { join, reads } = joinWithReads(time);
  for (let n = 0; n < 100; n += 1) {
    const unseen = join.noteUnseen(reconcileQuotes([], [otherSeries(n)]).unseenKeys);
    if (unseen > 0) join.requestResync("unseen");
    time.advance(100);
  }
  assert.ok(reads.length >= 1 && reads.length <= 6, `reads: ${reads.length}`);
  time.advance(10_000);
  assert.ok(reads.length <= 7, "and it settles");
});

test("a series absent from the snapshot costs one read, then none; the next snapshot re-checks it", () => {
  const time = fakeTime();
  let board: MarketQuoteDTO[] = [];
  const { join, reads } = joinWithReads(time, () => board);
  const stray = otherSeries(1);
  const unseenKeys = () => reconcileQuotes(board, [stray]).unseenKeys;
  const tick = () => {
    const unseen = join.noteUnseen(unseenKeys());
    if (unseen > 0) join.requestResync("unseen");
  };
  tick();
  assert.equal(reads.length, 1, "the first sight asks for a read");
  for (let n = 0; n < 20; n += 1) {
    time.advance(500);
    tick();
  }
  time.advance(5_000);
  assert.equal(reads.length, 1, "the snapshot showed it absent: it never asks again");
  // A later snapshot (the periodic reconcile) that now holds the series clears the memory.
  board = [row("u1", T2, 1, 2, { product: "p1", delivery_start_utc: stray.delivery_start_utc ?? START })];
  const mark = join.begin();
  join.replay(board, mark);
  join.end();
  assert.equal(join.noteUnseen(["TTF|p1|x|y|EEX"]), 1, "other series are still judged afresh");
  // And a snapshot that lacks it again keeps it out.
  board = [];
  const again = join.begin();
  join.replay(board, again);
  join.end();
  assert.equal(join.noteUnseen(unseenKeys()), 1, "re-evaluated: not remembered across a snapshot that held it");
});

test("replay never asks for a read for a series it just proved absent", () => {
  const time = fakeTime();
  const reads: string[] = [];
  const join = createQuoteJoin({ clock: time.now, setTimer: time.setTimer, clearTimer: time.clearTimer });
  join.bind((reason) => reads.push(reason));
  const mark = join.begin();
  join.record([otherSeries(7)]);
  join.replay([row("q1", T1)], mark);
  join.end();
  time.advance(10_000);
  assert.deepEqual(reads, []);
  assert.equal(join.noteUnseen(reconcileQuotes([], [otherSeries(7)]).unseenKeys), 0);
});

test("the memory of absent series is bounded", () => {
  const time = fakeTime();
  const { join } = joinWithReads(time);
  const keys = Array.from({ length: 1_200 }, (_, n) => `k${n}`);
  join.noteUnseen(keys);
  const mark = join.begin();
  join.replay([], mark);
  join.end();
  const remembered = keys.filter((key) => join.noteUnseen([key]) === 0).length;
  assert.ok(remembered <= 500, `remembered ${remembered}`);
});

test("a notice burst inside the floor is one read now (none recent) plus one trailing", () => {
  const time = fakeTime();
  const reads: string[] = [];
  const join = createQuoteJoin({ clock: time.now, setTimer: time.setTimer, clearTimer: time.clearTimer });
  join.bind((reason) => reads.push(reason)); // a read that has not begun yet
  for (let n = 0; n < 10; n += 1) {
    join.requestResync("notice");
    time.advance(100);
  }
  assert.equal(reads.length, 1, "immediate, then held for the floor");
  time.advance(QUOTE_SOFT_RESYNC_MS);
  assert.equal(reads.length, 2, "the trailing one fires when the window ends, once");
  time.advance(10_000);
  assert.equal(reads.length, 2);
});

test("a soft request while a read is in flight fires once after it, no sooner than the floor", () => {
  const time = fakeTime();
  const reads: string[] = [];
  const join = createQuoteJoin({ clock: time.now, setTimer: time.setTimer, clearTimer: time.clearTimer });
  join.bind((reason) => reads.push(reason));
  join.begin();
  join.requestResync("notice");
  join.requestResync("unseen");
  time.advance(500);
  join.end();
  assert.equal(reads.length, 0, "inside the floor of the read that just ran");
  time.advance(QUOTE_SOFT_RESYNC_MS);
  assert.equal(reads.length, 1);
});

test("a reconnect during the soft floor still fires promptly", () => {
  const time = fakeTime();
  const reads: string[] = [];
  const join = createQuoteJoin({ clock: time.now, setTimer: time.setTimer, clearTimer: time.clearTimer });
  join.bind((reason) => reads.push(reason));
  join.requestResync("notice");
  time.advance(400);
  join.requestResync("notice"); // held by the floor
  join.requestResync("reconnect");
  assert.deepEqual(reads, ["notice", "reconnect"]);
  time.advance(10_000);
  assert.equal(reads.length, 2, "the held soft request was covered by the hard read");
});

test("reset and unbinding leave no timer armed", () => {
  const time = fakeTime();
  const join = createQuoteJoin({ clock: time.now, setTimer: time.setTimer, clearTimer: time.clearTimer });
  join.bind(() => undefined);
  join.requestResync("notice");
  join.requestResync("notice");
  assert.equal(time.pending(), 1);
  join.reset();
  assert.equal(time.pending(), 0);
  join.bind(() => undefined);
  join.requestResync("notice");
  join.requestResync("notice");
  assert.equal(time.pending(), 1);
  join.bind(null);
  assert.equal(time.pending(), 0);
});
