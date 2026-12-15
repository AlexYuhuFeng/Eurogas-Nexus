/**
 * The answer bar's controller: one query, three tiers, cheapest and most certain first.
 *
 * - Tier 1 is computed synchronously on every keystroke (`app/answer/route.ts`): no network,
 *   no model. The units authority's factors and the held ECB rates are read once per session
 *   (the ontology read and one price-conversion read) and kept; until they arrive a conversion
 *   gives no answer rather than a guessed one.
 * - Tier 2 runs 250 ms after typing stops, through the existing public reads, and a newer
 *   query aborts the older read. Reads are shared for a minute so a refined query does not
 *   fetch the same payload again; when every read a look-up needs is already held, it runs at
 *   once, with no debounce (the Today read is warmed when the bar opens, so "NBP" answers as
 *   it is typed).
 * - A live answer (a spread, a screen price) is read again while the bar is open: on each
 *   market update the session receives when a quote stream is open (`liveStamp`, the store's
 *   own quotes), and otherwise every {@link LIVE_ANSWER_REFRESH_MS} through the same reads.
 *   Nothing is read while the bar is closed.
 * - Tier 3 runs only when asked (Enter on the Ask row, or `?` in front): `POST
 *   /api/analysis/ask`, cancellable with Escape.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { api, type AskAnswerDTO, type CargoPlanBoardLineDTO, type MapCargoDTO, type MarketQuoteDTO, type PositionLadderDTO, type UnitsReferenceDTO } from "@/api/client";
import { loadRead, peekRead, readKey } from "@/app/data/readCache";
import { useDeskSelection } from "@/stores/deskSelection";
import { CARGO_BOARD_KEY, readCargoBoard } from "@/app/hooks/useCargoBoard";
import type { AnswerTarget, AnswerView, LookupState } from "@/app/answer/answerModel";
import type { GlossaryEntry } from "@/app/answer/glossary";
import { instantAnswer } from "@/app/answer/instant";
import { intentKey, type LookupIntent } from "@/app/answer/intent";
import { lookup, type AnswerReads } from "@/app/answer/lookups";
import { routeQuery, type Route } from "@/app/answer/route";
import { PRODUCT_MODES } from "@/app/navigation/modeNavigation";
import { fxHeldFrom, type FxHeld } from "@/app/answer/units";
import { useLiveTopics } from "@/app/hooks/useLive";
import { useCargoAnswer, type CargoController } from "@/app/hooks/useCargoAnswer";
import { useAiAvailability } from "@/app/model/aiAvailability";
import { useApiStore } from "@/stores/api";
import { canReadUpstreamContracts } from "@/stores/workspaceReadScope";

export const LOOKUP_DEBOUNCE_MS = 250;
const READ_TTL_MS = 60_000;
/** How often a live answer is read again while the bar is open and no quote stream is. */
export const LIVE_ANSWER_REFRESH_MS = 10_000;
/** With a quote stream open, a safety re-read; the stream's updates drive the rest. */
export const LIVE_ANSWER_STREAM_SAFETY_MS = 60_000;
/** At most one re-read per this many ms however fast the stream ticks. */
const LIVE_ANSWER_MIN_GAP_MS = 1_000;

interface Reference {
  units: UnitsReferenceDTO | null;
  fx: FxHeld | null;
  unitsLoading: boolean;
  fxLoading: boolean;
}

let unitsPromise: Promise<UnitsReferenceDTO | null> | null = null;
let fxPromise: Promise<FxHeld | null> | null = null;
let cachedUnits: UnitsReferenceDTO | null = null;
let cachedFx: FxHeld | null = null;

/** The units authority's factors, read once per session and retried on open if failed. */
export function loadUnitsReference(): Promise<UnitsReferenceDTO | null> {
  if (!unitsPromise) {
    unitsPromise = api
      .ontology()
      .then((response) => response.data.units ?? null)
      .catch(() => null)
      .then((units) => {
        if (units) cachedUnits = units;
        else unitsPromise = null;
        return units;
      });
  }
  return unitsPromise;
}

/** The held ECB rates, read once per session and retried on open if failed. */
export function loadFxReference(): Promise<FxHeld | null> {
  if (!fxPromise) {
    fxPromise = api
      .priceConversion(1, "EUR/MWh", "ECB")
      .then((response) => fxHeldFrom(response.data))
      .catch(() => null)
      .then((fx) => {
        if (fx) cachedFx = fx;
        else fxPromise = null;
        return fx;
      });
  }
  return fxPromise;
}

/** Reset cached reference promises and values (for tests). */
export function resetAnswerBarReferences(): void {
  unitsPromise = null;
  fxPromise = null;
  cachedUnits = null;
  cachedFx = null;
}

export function peekAnswerBarReferences(): { units: UnitsReferenceDTO | null; fx: FxHeld | null } {
  return { units: cachedUnits, fx: cachedFx };
}

const readCache = new Map<string, { at: number; value: Promise<unknown>; settled: boolean }>();
/**
 * Shared reads kept at most. Keys carry what was typed (`normalise:<body>`, `storage:<code>`),
 * so without a bound every distinct look-up of a session stayed held, its answer with it.
 */
export const ANSWER_READ_CACHE_CAPACITY = 32;

/** Drop reads past their minute, then the least recently stored past the capacity. */
function pruneReads(now: number): void {
  for (const [key, entry] of readCache) if (entry.settled && now - entry.at >= READ_TTL_MS) readCache.delete(key);
  while (readCache.size > ANSWER_READ_CACHE_CAPACITY) readCache.delete(readCache.keys().next().value as string);
}

function shared<T>(key: string, read: () => Promise<T>): Promise<T> {
  const hit = readCache.get(key);
  if (hit && Date.now() - hit.at < READ_TTL_MS) return hit.value as Promise<T>;
  const value = read();
  const entry = { at: Date.now(), value: value as Promise<unknown>, settled: false };
  readCache.delete(key);
  readCache.set(key, entry);
  pruneReads(entry.at);
  value.then(() => { entry.settled = true; }, () => { if (readCache.get(key) === entry) readCache.delete(key); });
  return value;
}

/** Tests and the retention budget: how many shared reads the bar keeps. */
export function answerBarReadCacheSize(): number {
  return readCache.size;
}

/** Whether a shared read is held and answered (so a look-up on it needs no debounce). */
function held(key: string): boolean {
  const hit = readCache.get(key);
  return Boolean(hit && hit.settled && Date.now() - hit.at < READ_TTL_MS);
}

/**
 * The shared reads a look-up needs before it can answer without the network. A kind not
 * listed is always debounced.
 */
export function readsFor(intent: LookupIntent): readonly string[] | null {
  switch (intent.kind) {
    case "price":
      return intent.tenor.kind === "prompt" ? ["quotes"] : intent.tenor.kind === "front" ? ["today"] : null;
    case "storage":
      return intent.country ? null : ["today"];
    case "lng":
      return intent.country ? ["lng"] : ["today"];
    case "norway":
      return ["today"];
    case "outages":
      return ["outages"];
    case "spread":
      return ["quotes", "today"];
    case "portfolio":
      return ["ladder", "credit", "cargoes"];
    case "credit":
      return ["credit"];
    case "contract":
      return ["contracts"];
    default:
      return null;
  }
}

/** Drop the reads a live answer moves with, so the next look-up reads them again. */
function expireLive(): void {
  for (const key of ["quotes", "today"]) readCache.delete(key);
}

const DESK_LINE_LADDER_KEY = (): string => readKey("/portfolio/position-ladder", { months: 15 });

/**
 * The reads tier 2 uses. A shared read is not tied to one query's AbortSignal (another query
 * may be waiting on it); the look-up itself is abandoned when its query is stale.
 */
const reads = (
  units: () => UnitsReferenceDTO | null,
  fx: () => FxHeld | null,
  /** The session's own quotes while a quote stream keeps them current; else null. */
  streamQuotes: () => readonly MarketQuoteDTO[] | null,
): AnswerReads => ({
  deskToday: () => shared("today", () => api.deskToday().then((r) => r.data)),
  normalizedPrices: () => shared("normalized", () => api.normalizedMarketObservations(undefined, 2000).then((r) => ({ rows: r.data, limit: 2000 }))),
  quotes: () => {
    const streamed = streamQuotes();
    return streamed?.length ? Promise.resolve([...streamed]) : shared("quotes", () => api.marketQuotes().then((r) => r.data));
  },
  storage: (code) => shared(`storage:${code}`, () => api.storageTargetTrajectory(code).then((r) => r.data)),
  lng: () => shared("lng", () => api.lngObservations().then((r) => r.data)),
  outages: () => shared("outages", () => api.outages(14).then((r) => r.data)),
  // The desk line's own ladder read (DeskLine.tsx): the palette's position is the same figure.
  ladder: () => shared("ladder", async () => {
    await loadRead(DESK_LINE_LADDER_KEY(), (signal) => api.positionLadder(15, { signal }).then((r) => r.data));
    const ladder = peekRead<PositionLadderDTO>(DESK_LINE_LADDER_KEY());
    if (!ladder.data) throw ladder.error ?? new Error("position ladder not read");
    return ladder.data;
  }),
  selectedContract: () => useDeskSelection.getState().contractKey,
  credit: () => shared("credit", () => api.creditExposure().then((r) => r.data)),
  // Not asked of a role the server refuses the terms (review round 3, B12): none held then.
  contracts: () => (canReadUpstreamContracts(useApiStore.getState().currentUser) ? shared("contracts", () => api.upstreamContracts().then((r) => r.data)) : Promise.resolve([])),
  normalise: (body) => shared(`normalise:${JSON.stringify(body)}`, () => api.normaliseMarket(body).then((r) => r.data)),
  units,
  fx,
  // The firm's cargoes from the cargo board's own kept read (Desk · Cargoes, QA-L-05): the
  // board, the palette's cargo results and this summary share one read of the plans.
  cargoes: () => shared("cargoes", async () => {
    await loadRead(CARGO_BOARD_KEY, readCargoBoard);
    const board = peekRead<CargoPlanBoardLineDTO[]>(CARGO_BOARD_KEY);
    if (!board.data) throw board.error ?? new Error("cargo board not read");
    return board.data.map((line) => ({
      cargo_id: line.cargo_id,
      vessel_name: line.vessel_name ?? line.cargo_id,
      status: (line.status ?? "") as MapCargoDTO["status"],
      destination_terminal: line.destination_terminal ?? null,
      own: true,
    }) as MapCargoDTO);
  }),
});

export type AskState =
  | { status: "idle" }
  | { status: "running"; question: string; stage: "reading" | "writing" }
  | { status: "done"; question: string; result: AskAnswerDTO }
  | { status: "error"; question: string };

export interface AnswerBarOptions {
  open: boolean;
  query: string;
  glossary: readonly GlossaryEntry[];
  permissions: readonly string[];
  language: string;
  /**
   * The session's latest market update (the store's `marketLastUpdatedAtUtc`): with a quote
   * stream open, a live answer is read again when it moves.
   */
  liveStamp?: string | null;
  /** Whether a quote stream is open (the store's `streamingActive`). */
  streaming?: boolean;
  /** The store's quotes, used for a live answer while the stream keeps them current. */
  liveQuotes?: readonly MarketQuoteDTO[];
  /**
   * The store's quotes read when a look-up runs, in place of `liveQuotes`: the caller then need
   * not subscribe to every tick while no live answer is shown (`followsLive`).
   */
  readLiveQuotes?: () => readonly MarketQuoteDTO[];
}

export interface AnswerBarController {
  route: Route;
  /** The answer row to show now: tier 1, or tier 2 once its read has answered. */
  answer: AnswerView | null;
  lookup: LookupState;
  /** Whether an Ask row is offered for this query. */
  askOffered: boolean;
  askQuestion: string;
  /** Whether this caller may have the model answer (the server re-checks). */
  aiAllowed: boolean;
  ask: AskState;
  runAsk: (question?: string) => void;
  cancelAsk: () => void;
  /** Whether this caller holds a permission the target's task lists: an answer links only to a page its reader may open. */
  canOpen: (target: AnswerTarget, needs?: string) => boolean;
  /** A cargo question's panel: read, edited and priced by the server. */
  cargo: CargoController;
  /**
   * Whether a live answer is shown: only then does it follow the market (`liveStamp`, price
   * notices). An Ask answer, a cargo panel or a fixed figure re-renders for no tick.
   */
  followsLive: boolean;
}

export function useAnswerBar({
  open, query, glossary, permissions, language, liveStamp = null, streaming = false, liveQuotes, readLiveQuotes,
}: AnswerBarOptions): AnswerBarController {
  const aiOn = useAiAvailability().available;
  const [reference, setReference] = useState<Reference>(() => ({
    units: cachedUnits,
    fx: cachedFx,
    unitsLoading: false,
    fxLoading: false,
  }));
  const [lookupState, setLookupState] = useState<LookupState>({ status: "idle" });
  const [askState, setAskState] = useState<AskState>({ status: "idle" });
  /** Bumped to read a live answer again; it belongs to the query it was bumped for. */
  const [tickState, setTickState] = useState<{ key: string | null; count: number }>({ key: null, count: 0 });
  const askAbort = useRef<AbortController | null>(null);
  const unitsRef = useRef<UnitsReferenceDTO | null>(null);
  unitsRef.current = reference.units;
  const fxRef = useRef<FxHeld | null>(null);
  fxRef.current = reference.fx;
  const streamRef = useRef<() => readonly MarketQuoteDTO[] | null>(() => null);
  streamRef.current = () => {
    if (!streaming) return null;
    const quotes = liveQuotes?.length ? liveQuotes : readLiveQuotes?.();
    return quotes?.length ? quotes : null;
  };

  // Read once a signed-in caller is known (not at the first keystroke), and again on open
  // if the first read failed.
  // Both reads are commercial market reads: a platform administrator (no market.read) is
  // refused them, and the refusal showed as reads that did not load (2026-11-17).
  const signedIn = permissions.length > 0;
  const marketAllowed = permissions.includes("market.read");
  useEffect(() => {
    if (!marketAllowed || (!open && !signedIn)) return;
    let live = true;
    if (!cachedUnits) {
      setReference((current) => (current.units || current.unitsLoading ? current : { ...current, unitsLoading: true }));
    }
    if (!cachedFx) {
      setReference((current) => (current.fx || current.fxLoading ? current : { ...current, fxLoading: true }));
    }
    void loadUnitsReference().then((units) => {
      if (live) setReference((current) => ({ ...current, units, unitsLoading: false }));
    });
    void loadFxReference().then((fx) => {
      if (live) setReference((current) => ({ ...current, fx, fxLoading: false }));
    });
    // Warm the Today read when the bar opens: a hub, storage or Norway then answers as typed.
    if (open) void shared("today", () => api.deskToday().then((r) => r.data)).catch(() => undefined);
    return () => { live = false; };
  }, [open, signedIn, marketAllowed]);

  const bookAllowed = permissions.includes("portfolio.read");
  // AI off for the organisation (small-desk 3.6): the ask still answers with the desk's figures.
  const aiAllowed = permissions.includes("analysis.query") && aiOn;
  const zh = language.toLowerCase().startsWith("zh");

  const route = useMemo(
    () => routeQuery(query, {
      units: reference.units,
      fx: reference.fx,
      unitsLoading: marketAllowed && reference.unitsLoading,
      fxLoading: marketAllowed && reference.fxLoading,
      glossary,
      bookAllowed,
      zh,
    }),
    [query, reference, marketAllowed, glossary, bookAllowed, zh],
  );
  const instant = useMemo(() => instantAnswer(route), [route]);
  const key = route.kind === "lookup" ? intentKey(route.intent) : null;
  const tick = tickState.key === key ? tickState.count : 0;
  const bump = useCallback(() => setTickState((current) => ({ key, count: current.key === key ? current.count + 1 : 1 })), [key]);

  const liveShown = open && lookupState.status === "done" && lookupState.key === key && Boolean(lookupState.answer.live);
  // A live answer on the open bar follows the market: a price notice drops the cached market
  // reads and looks the answer up again (it stays on screen meanwhile). Only while one is shown:
  // under an Ask answer or a cargo panel every notice re-read Today, the quotes and 2,000
  // normalised prices and re-rendered the palette for nothing on screen (15 Dec 2026).
  const [marketVersion, setMarketVersion] = useState(0);
  useLiveTopics(
    ["prices"],
    () => {
      for (const cached of ["quotes", "normalized", "today"]) readCache.delete(cached);
      setMarketVersion((version) => version + 1);
    },
    { enabled: liveShown && marketAllowed },
  );

  useEffect(() => {
    if (!open || route.kind !== "lookup" || !key) {
      setLookupState((current) => (current.status === "idle" ? current : { status: "idle" }));
      return;
    }
    const intent = route.intent;
    const controller = new AbortController();
    // A re-read of a live answer keeps the figure it has until the new one is in.
    setLookupState((current) => (current.status === "done" && current.key === key ? current : { status: "loading", key }));
    const needs = readsFor(intent);
    // The session's streamed quotes count as held.
    const ready = tick > 0 || Boolean(needs && needs.every((name) => (name === "quotes" && streamRef.current()) || held(name)));
    const run = () => {
      lookup(intent, reads(() => unitsRef.current, () => fxRef.current, () => streamRef.current()), controller.signal)
        .then((answer) => { if (!controller.signal.aborted) setLookupState({ status: "done", key, answer }); })
        .catch(() => {
          // A failed re-read keeps the figure shown; a first read says it failed.
          if (!controller.signal.aborted) setLookupState((current) => (current.status === "done" && current.key === key ? current : { status: "error", key }));
        });
    };
    const timer = window.setTimeout(run, ready ? 0 : LOOKUP_DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
    // `route` changes identity with every keystroke; the intent key is what matters.
  }, [open, key, marketVersion, tick]);

  // No stream: read a live answer again on a short interval, only while it is shown.
  useEffect(() => {
    if (!liveShown) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "visible") return;
      expireLive();
      bump();
    }, streaming ? LIVE_ANSWER_STREAM_SAFETY_MS : LIVE_ANSWER_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [liveShown, streaming, bump]);
  // A stream open: each market update the session receives reads it again (at most once a second).
  const lastLive = useRef(0);
  const seenStamp = useRef(liveStamp);
  useEffect(() => {
    const moved = seenStamp.current !== liveStamp;
    seenStamp.current = liveStamp;
    if (!moved || !liveShown || !streaming || !liveStamp) return;
    const wait = Math.max(0, lastLive.current + LIVE_ANSWER_MIN_GAP_MS - Date.now());
    const timer = window.setTimeout(() => {
      lastLive.current = Date.now();
      bump();
    }, wait);
    return () => window.clearTimeout(timer);
  }, [liveShown, streaming, liveStamp, bump]);

  const cancelAsk = useCallback(() => {
    askAbort.current?.abort();
    askAbort.current = null;
    setAskState({ status: "idle" });
  }, []);

  // A new query or closing the bar leaves the answer that was asked.
  useEffect(() => {
    if (!open) cancelAsk();
  }, [open, cancelAsk]);

  const askQuestion = route.tier === 3 ? route.question : query.trim().replace(/^[?？]/, "").trim();

  const runAsk = useCallback(
    (question?: string) => {
      const text = (question ?? askQuestion).trim();
      if (text.length < 3) return;
      askAbort.current?.abort();
      const controller = new AbortController();
      askAbort.current = controller;
      setAskState({ status: "running", question: text, stage: "reading" });
      // The server reads the desk's figures, then (when the model may be used) writes.
      const writing = window.setTimeout(() => {
        if (!controller.signal.aborted && aiAllowed) {
          setAskState((current) => (current.status === "running" ? { ...current, stage: "writing" } : current));
        }
      }, 700);
      api
        .ask(text, zh ? "zh-CN" : "en", { signal: controller.signal })
        .then((response) => {
          if (!controller.signal.aborted) setAskState({ status: "done", question: text, result: response.data });
        })
        .catch(() => {
          if (!controller.signal.aborted) setAskState({ status: "error", question: text });
        })
        .finally(() => window.clearTimeout(writing));
    },
    [askQuestion, aiAllowed, zh],
  );

  const answer = instant ?? (lookupState.status === "done" && lookupState.key === key ? lookupState.answer : null);
  const cargo = useCargoAnswer({ open, permissions });

  return {
    route,
    answer,
    lookup: lookupState,
    askOffered: route.tier === 3,
    askQuestion,
    aiAllowed,
    ask: askState,
    runAsk,
    cancelAsk,
    canOpen: (target, needs) => (!needs || permissions.includes(needs)) && answerTargetAllowed(target, permissions),
    cargo,
    followsLive: liveShown,
  };
}

/** A task target is openable when the caller holds one of the permissions its task lists (navigation's own rule). */
export function answerTargetAllowed(target: AnswerTarget, permissions: readonly string[]): boolean {
  if (target.kind !== "task") return true;
  const task = PRODUCT_MODES.find((mode) => mode.id === target.mode)?.tasks.find((item) => item.id === target.task);
  if (!task?.permissions?.length) return true;
  return task.permissions.some((permission) => permissions.includes(permission));
}
