/**
 * The Today read (`GET /api/desk/today`, UX-05): one request for the whole first screen.
 *
 * Several surfaces read it: the Today screen, the Portfolio desk, the context strip and the
 * top bar's status panel (which names the figures
 * that are not current). They share one cache entry keyed by caller and gas day, so a page
 * makes one request per navigation however many components read it, and React's development
 * double effects (StrictMode) join the request already in flight instead of sending another.
 *
 * It is live: while it is shown it re-reads when anything on it changes (a price, a trade, a
 * mark, an alert, an outage, a nomination, a flow for the imbalance, a cargo:
 * app/data/liveStream.ts), at most once per `DESK_TODAY_LIVE_MS` however many components read it.
 *
 * The key carries the caller's principal, so a change of identity never shows another caller's
 * figures; `clearDeskTodayCache` drops everything on sign-out.
 *
 * When the server answers from its kept result while recomputing it (`meta.view.state` is
 * "refreshing", application/warm_views.py), the kept figures show at once with their time in the
 * top bar, and one quiet re-read a few seconds later swaps in the recomputed ones.
 */
import { useCallback, useEffect, useSyncExternalStore } from "react";

import { api, type DeskTodayDTO } from "@/api/client";
import { DEAL_LIVE_MS, DEAL_TOPICS, useLiveTopics } from "@/app/hooks/useLive";
import { useApiStore } from "@/stores/api";

export interface DeskTodayRead {
  today: DeskTodayDTO | null;
  loading: boolean;
  error: string | null;
  refresh: () => void;
}

interface Snapshot {
  today: DeskTodayDTO | null;
  loading: boolean;
  error: string | null;
}

interface Entry {
  snapshot: Snapshot;
  fetchedAt: number;
  inFlight: Promise<void> | null;
  generation: number;
}

/** A read younger than this is the same navigation's read: reuse it. */
export const DESK_TODAY_REUSE_MS = 5_000;

/** After an answer the server is recomputing, re-read this much later, at most this many times. */
export const DESK_TODAY_FOLLOW_UP_MS = 4_000;
export const DESK_TODAY_FOLLOW_UPS = 3;

type DeskTodayAnswer = { data: DeskTodayDTO; meta?: { view?: { state?: string } } };

const EMPTY: Snapshot = { today: null, loading: false, error: null };
const entries = new Map<string, Entry>();
const listeners = new Set<() => void>();
let fetcher: () => Promise<DeskTodayAnswer> = () => api.deskToday();

function emit() {
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** The cache key: who is asking and for which gas day (the server's day boundary is UTC 05:00/06:00; the UTC date is close enough to tell two days apart). */
export function deskTodayKey(principalId: string | null | undefined, now = Date.now()): string {
  return `${principalId ?? "anonymous"}|${new Date(now).toISOString().slice(0, 10)}`;
}

/**
 * Start a read for `key` unless one is in flight or a recent one can be reused. A follow-up
 * (`followUps` > 0) is quiet: the figures on screen stay without a loading state until it lands.
 */
export function loadDeskToday(key: string, force = false, now = Date.now(), followUps = 0): Promise<void> {
  const entry = entries.get(key) ?? { snapshot: EMPTY, fetchedAt: 0, inFlight: null, generation: 0 };
  entries.set(key, entry);
  if (entry.inFlight && !force) return entry.inFlight;
  if (!force && entry.snapshot.today && now - entry.fetchedAt < DESK_TODAY_REUSE_MS) return Promise.resolve();
  const mine = ++entry.generation;
  if (followUps === 0) {
    entry.snapshot = { ...entry.snapshot, loading: true };
    emit();
  }
  const request = fetcher()
    .then((response) => {
      if (mine !== entry.generation) return;
      entry.snapshot = { today: response.data, loading: false, error: null };
      entry.fetchedAt = Date.now();
      if (response.meta?.view?.state === "refreshing" && followUps < DESK_TODAY_FOLLOW_UPS) {
        setTimeout(() => {
          if (mine === entry.generation && entries.get(key) === entry) void loadDeskToday(key, true, Date.now(), followUps + 1);
        }, DESK_TODAY_FOLLOW_UP_MS);
      }
    })
    .catch((caught: unknown) => {
      if (mine !== entry.generation) return;
      entry.snapshot = { ...entry.snapshot, loading: false, error: caught instanceof Error ? caught.message : String(caught) };
    })
    .finally(() => {
      if (entry.inFlight === request) entry.inFlight = null;
      emit();
    });
  entry.inFlight = request;
  return request;
}

/** The topics whose change Today shows, and the shortest time between two live re-reads. */
export const DESK_TODAY_TOPICS = ["prices", "trades", "book", "alerts", "outages", "nominations", "flows", "cargoes"] as const;
export const DESK_TODAY_LIVE_MS = 5_000;

/** Re-read on a change notice: join a read in flight (several readers hear the same notice). */
export function reloadDeskTodayOnChange(key: string): Promise<void> {
  const entry = entries.get(key);
  if (entry?.inFlight) return entry.inFlight;
  // Today is mounted by the page and by the strip, each with its own throttle: a read that landed
  // inside the window already answers this notice (the other reader's trailing read follows it).
  if (entry?.snapshot.today && Date.now() - entry.fetchedAt < DESK_TODAY_LIVE_MS) return Promise.resolve();
  return loadDeskToday(key, true);
}

/** The cached read for `key` (no request). */
export function deskTodaySnapshot(key: string): Snapshot {
  return entries.get(key)?.snapshot ?? EMPTY;
}

/** Drop every cached read (sign-out, identity change). */
export function clearDeskTodayCache() {
  entries.clear();
  emit();
}

/** Tests replace the request. */
export function setDeskTodayFetcher(next: () => Promise<DeskTodayAnswer>) {
  fetcher = next;
}

// A change of identity (sign-out, another sign-in) drops every cached read at once.
useApiStore.subscribe((state, previous) => {
  if (state.currentUser?.principal_id !== previous.currentUser?.principal_id) clearDeskTodayCache();
});

function useKey() {
  const principalId = useApiStore((state) => state.currentUser?.principal_id ?? null);
  return deskTodayKey(principalId);
}

/**
 * Read Today. `enabled` false subscribes to whatever is cached without asking the server
 * (the top bar: it shows the stale list when a page has read Today, and never adds a request).
 */
export function useDeskToday(enabled = true): DeskTodayRead {
  const key = useKey();
  const snapshot = useSyncExternalStore(subscribe, () => deskTodaySnapshot(key), () => EMPTY);
  useEffect(() => {
    if (enabled) void loadDeskToday(key);
  }, [enabled, key]);
  const refresh = useCallback(() => {
    void loadDeskToday(key, true);
  }, [key]);
  useLiveTopics(DESK_TODAY_TOPICS, () => void reloadDeskTodayOnChange(key), {
    enabled,
    minIntervalMs: DESK_TODAY_LIVE_MS,
  });
  // A captured deal changes the book row at once, past the price throttle, and never joins a
  // read that started before it (small-desk plan section 5).
  useLiveTopics(DEAL_TOPICS, () => void loadDeskToday(key, true), { enabled, minIntervalMs: DEAL_LIVE_MS });
  return { ...snapshot, loading: enabled ? snapshot.loading || (!snapshot.today && !snapshot.error) : snapshot.loading, refresh };
}
