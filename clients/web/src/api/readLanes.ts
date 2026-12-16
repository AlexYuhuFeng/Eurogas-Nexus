/**
 * Bounded browser read-lane scheduler with user-over-background priority and anti-starvation.
 *
 * One connection stays free for the live stream and writes, which do not wait.
 */

export const MAX_READS_IN_FLIGHT = 5;
/** Lanes background reads may hold at once; the rest are kept for the user's own reads. */
export const BACKGROUND_LANES = 4;
/** A background read that waited this long is no longer overtaken by every user read. */
export const BACKGROUND_PROMOTION_MS = 8_000;
/** A read holds its lane at most this long; a read the server never answers cannot block the rest. */
export const READ_LANE_LEASE_MS = 30_000;

export type ReadPriority = "user" | "background";

interface LaneWaiter {
  priority: ReadPriority;
  since: number;
  grant: () => void;
}

/** The waiter behind each lane promise, so a user's join of a queued background read can promote it. */
const waiterOfLane = new WeakMap<Promise<unknown>, LaneWaiter>();

let readsInFlight = 0;
let backgroundInFlight = 0;
let lastQueueGrantWasUser = false;
const userQueue: LaneWaiter[] = [];
const backgroundQueue: LaneWaiter[] = [];

/** The next read's priority while a user action is being started (see `asUser`). */
let intent: ReadPriority | null = null;

/**
 * Start a request the user just asked for: every read it sends before its first `await` is a user
 * read (`api.wholeBookWhatIf(...)`, `api.positionLadder(...)`), so it leaves ahead of background
 * refreshes. Reads sent later by other code are unaffected.
 */
export function asUser<T>(start: () => T): T {
  const previous = intent;
  intent = "user";
  try {
    return start();
  } finally {
    intent = previous;
  }
}

/** The priority a read gets: what its caller said, else the user action being started, else background. */
export function priorityOf(
  options: { priority?: ReadPriority } | undefined,
  fallback: ReadPriority = "background",
): ReadPriority {
  return options?.priority ?? intent ?? fallback;
}

function abortError(): Error {
  return typeof DOMException === "function"
    ? new DOMException("The read was aborted while it waited for a lane.", "AbortError")
    : Object.assign(new Error("The read was aborted while it waited for a lane."), { name: "AbortError" });
}

function laneNow(): number {
  return Date.now();
}

function leave(waiter: LaneWaiter): void {
  for (const queue of [userQueue, backgroundQueue]) {
    const index = queue.indexOf(waiter);
    if (index !== -1) queue.splice(index, 1);
  }
}

/** Give the free lanes to waiters: user reads first, a long-waiting background read every other time. */
function pumpLanes(): void {
  while (readsInFlight < MAX_READS_IN_FLIGHT) {
    const oldestBackground = backgroundInFlight < BACKGROUND_LANES ? backgroundQueue[0] : undefined;
    const aged = oldestBackground !== undefined && laneNow() - oldestBackground.since >= BACKGROUND_PROMOTION_MS;
    let next: LaneWaiter | undefined;
    if (userQueue.length > 0 && !(aged && lastQueueGrantWasUser)) next = userQueue[0];
    else next = oldestBackground;
    if (!next) return;
    lastQueueGrantWasUser = next.priority === "user";
    leave(next);
    next.grant();
  }
}

/**
 * Wait for a read lane; the returned function gives it back (once, however often it is called).
 * A caller that names no priority is a direct request (`"user"`); the client's own GETs say
 * which they are.
 */
export function acquireReadLane(signal?: AbortSignal, priority: ReadPriority = "user"): Promise<() => void> {
  let waiterRef: LaneWaiter | undefined;
  const lane = new Promise<() => void>((resolve, reject) => {
    const waiter: LaneWaiter = { priority, since: laneNow(), grant: () => undefined };
    waiterRef = waiter;
    waiter.grant = () => {
      signal?.removeEventListener("abort", onAbort);
      readsInFlight += 1;
      const held = waiter.priority;
      if (held === "background") backgroundInFlight += 1;
      let released = false;
      const release = () => {
        if (released) return;
        released = true;
        if (lease !== undefined) clearTimeout(lease);
        readsInFlight -= 1;
        if (held === "background") backgroundInFlight -= 1;
        pumpLanes();
      };
      // (A sandbox without timers, as some tests load this module, simply holds no lease.)
      const lease = typeof setTimeout === "function" ? setTimeout(release, READ_LANE_LEASE_MS) : undefined;
      resolve(release);
    };
    const onAbort = () => {
      leave(waiter);
      reject(abortError());
    };
    const free = readsInFlight < MAX_READS_IN_FLIGHT && (priority === "user" || backgroundInFlight < BACKGROUND_LANES);
    // A free lane is granted even to an aborted read: fetch itself then answers the abort.
    if (free && (priority === "user" ? userQueue.length === 0 : backgroundQueue.length === 0)) {
      waiter.grant();
      return;
    }
    if (signal?.aborted) {
      reject(abortError());
      return;
    }
    signal?.addEventListener("abort", onAbort, { once: true });
    (priority === "user" ? userQueue : backgroundQueue).push(waiter);
  });
  if (waiterRef) waiterOfLane.set(lane, waiterRef);
  return lane;
}

/** A read already waiting for a lane is now wanted by the user: it moves up (a no-op once granted). */
export function promoteReadLane(lane: Promise<unknown>): void {
  const waiter = waiterOfLane.get(lane);
  if (!waiter || waiter.priority === "user") return;
  const index = backgroundQueue.indexOf(waiter);
  if (index === -1) return;
  backgroundQueue.splice(index, 1);
  waiter.priority = "user";
  userQueue.push(waiter);
  pumpLanes();
}
