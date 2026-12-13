/**
 * Which full workspace windows are open, and on which screen (decided 9 Dec 2026).
 *
 * A panel window has no situation strip, so a screen of panels alone would miss a cut-off. Its
 * urgent line shows only where no full workspace window is on that screen; the full window's own
 * strip already says it there. For that a panel has to know the full windows around it.
 *
 * - A **full window** (any window that is not a panel) announces itself on its own same-origin
 *   BroadcastChannel (`PRESENCE_CHANNEL`, never the link channel): when it loads, every
 *   `HEARTBEAT_MS`, when a panel asks, and on `pagehide` ("bye").
 * - A **panel** tracks the announcements. A window it has not heard from for `TIMEOUT_MS` (a
 *   crash, a killed tab, a frozen background tab) no longer counts; a "bye" removes it at once.
 *
 * Which screen: a plain browser only knows what `window.screen` says about the window's own
 * screen, and precise identity needs the Window Management permission, which this module never
 * asks for (no `getScreenDetails()`). The signature is the screen's available-area origin
 * (`availLeft`, `availTop`) and size in device pixels (CSS pixels times `devicePixelRatio`, so
 * browser zoom does not change it), plus `isExtended` where the browser has it.
 *
 * `sameScreen` is the one rule, and it errs towards "the same screen" only where it cannot tell:
 * - either window says it is on a single-screen desktop (`isExtended === false`): same screen;
 * - either window has no origin (`availLeft`/`availTop` missing or not numbers): cannot tell, so
 *   same screen, which means "any full window open counts" and the line shows only when no full
 *   window exists at all;
 * - otherwise the signatures must be equal. A signature that differs only by rounding makes the
 *   panel show the urgent line next to a full window: redundant, never a missed deadline.
 */

export const PRESENCE_CHANNEL = "eurogas.presence.v1";
/** A full window re-announces this often. */
export const HEARTBEAT_MS = 5_000;
/** A full window not heard from for this long is gone (three missed heartbeats). */
export const TIMEOUT_MS = 15_000;

/** Where a window is: `key` is null when the browser does not say. */
export interface PresenceScreen {
  readonly key: string | null;
  /** `screen.isExtended` (more than one screen), null when the browser does not have it. */
  readonly extended: boolean | null;
}

export type PresenceKind = "here" | "bye" | "ask";

export interface PresenceMessage {
  readonly v: 1;
  readonly kind: PresenceKind;
  readonly senderId: string;
  /** What the sender is. Only full windows are counted; a panel only ever asks. */
  readonly windowKind: "full" | "panel";
  readonly screen: PresenceScreen;
  readonly sentAt: number;
}

interface ScreenLike {
  readonly availLeft?: unknown;
  readonly availTop?: unknown;
  readonly width?: unknown;
  readonly height?: unknown;
  readonly isExtended?: unknown;
}

const finite = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);

/** This window's screen signature from `window.screen`; never prompts for a permission. */
export function screenSignature(screen: ScreenLike | null | undefined, pixelRatio = 1): PresenceScreen {
  if (!screen) return { key: null, extended: null };
  const extended = typeof screen.isExtended === "boolean" ? screen.isExtended : null;
  if (!finite(screen.availLeft) || !finite(screen.availTop) || !finite(screen.width) || !finite(screen.height)) {
    return { key: null, extended };
  }
  const scale = finite(pixelRatio) && pixelRatio > 0 ? pixelRatio : 1;
  const px = (value: number) => Math.round(value * scale);
  return {
    key: `${px(screen.availLeft)},${px(screen.availTop)},${px(screen.width)}x${px(screen.height)}`,
    extended,
  };
}

/** Whether two windows are (or, when it cannot be told, may be) on the same screen. */
export function sameScreen(a: PresenceScreen, b: PresenceScreen): boolean {
  if (a.extended === false || b.extended === false) return true;
  if (a.key === null || b.key === null) return true;
  return a.key === b.key;
}

/** A message from the wire, or null when it is not one of ours. */
export function sanitizePresenceMessage(raw: unknown): PresenceMessage | null {
  if (typeof raw !== "object" || raw === null) return null;
  const value = raw as Record<string, unknown>;
  if (value.v !== 1) return null;
  const kind = value.kind;
  if (kind !== "here" && kind !== "bye" && kind !== "ask") return null;
  const windowKind = value.windowKind;
  if (windowKind !== "full" && windowKind !== "panel") return null;
  if (typeof value.senderId !== "string" || value.senderId.length === 0 || value.senderId.length > 80) return null;
  if (!finite(value.sentAt)) return null;
  const screen = value.screen as Record<string, unknown> | null | undefined;
  const key = typeof screen?.key === "string" && screen.key.length <= 64 ? screen.key : null;
  const extended = typeof screen?.extended === "boolean" ? screen.extended : null;
  return { v: 1, kind, senderId: value.senderId, windowKind, screen: { key, extended }, sentAt: value.sentAt };
}

/** The full windows a panel has heard from, each with the time it was last heard. */
export class PresenceTracker {
  private readonly windows = new Map<string, { screen: PresenceScreen; heardAt: number }>();

  private readonly timeoutMs: number;

  constructor(timeoutMs = TIMEOUT_MS) {
    this.timeoutMs = timeoutMs;
  }

  /** Take one message in (the receiver's clock stamps it, not the sender's). */
  observe(message: PresenceMessage, nowMs: number): void {
    if (message.windowKind !== "full") return;
    if (message.kind === "bye") this.windows.delete(message.senderId);
    else if (message.kind === "here") this.windows.set(message.senderId, { screen: message.screen, heardAt: nowMs });
  }

  private prune(nowMs: number): void {
    for (const [id, entry] of this.windows) {
      if (nowMs - entry.heardAt >= this.timeoutMs) this.windows.delete(id);
    }
  }

  /** How many full windows are open (heard from within the timeout). */
  count(nowMs: number): number {
    this.prune(nowMs);
    return this.windows.size;
  }

  /** Whether a full workspace window is on (or may be on) the given screen. */
  hasFullWindowOn(screen: PresenceScreen, nowMs: number): boolean {
    this.prune(nowMs);
    for (const entry of this.windows.values()) if (sameScreen(entry.screen, screen)) return true;
    return false;
  }
}

/** What the presence code needs from the page; the defaults are the browser's. */
export interface PresenceEnv {
  channel: Pick<BroadcastChannel, "postMessage" | "addEventListener" | "removeEventListener" | "close"> | null;
  now: () => number;
  /** This window's own screen, read when needed (a moved window changes it). */
  screen: () => PresenceScreen;
  setInterval: (handler: () => void, ms: number) => unknown;
  clearInterval: (id: unknown) => void;
  /** Subscribe to a window event (`pagehide`, `pageshow`); returns the unsubscribe. */
  onPageEvent: (type: "pagehide" | "pageshow", handler: (event: { persisted?: boolean }) => void) => () => void;
  instanceId: string;
}

export function browserPresenceEnv(instanceId: string): PresenceEnv {
  let channel: PresenceEnv["channel"] = null;
  if (typeof globalThis.BroadcastChannel === "function") {
    try {
      channel = new globalThis.BroadcastChannel(PRESENCE_CHANNEL);
    } catch {
      channel = null;
    }
  }
  return {
    channel,
    now: () => Date.now(),
    screen: () =>
      typeof window === "undefined"
        ? { key: null, extended: null }
        : screenSignature(window.screen as ScreenLike, window.devicePixelRatio),
    setInterval: (handler, ms) => globalThis.setInterval(handler, ms),
    clearInterval: (id) => globalThis.clearInterval(id as ReturnType<typeof setInterval>),
    onPageEvent: (type, handler) => {
      if (typeof window === "undefined") return () => undefined;
      const listener = (event: Event) => handler({ persisted: (event as PageTransitionEvent).persisted });
      window.addEventListener(type, listener);
      return () => window.removeEventListener(type, listener);
    },
    instanceId,
  };
}

function post(env: PresenceEnv, kind: PresenceKind, windowKind: "full" | "panel"): void {
  const message: PresenceMessage = { v: 1, kind, senderId: env.instanceId, windowKind, screen: env.screen(), sentAt: env.now() };
  try {
    env.channel?.postMessage(message);
  } catch {
    // A closed channel: presence is best effort; the panel then shows its urgent line.
  }
}

/**
 * A full workspace window announces itself until the returned function is called: now, on every
 * heartbeat, in answer to a panel's "ask", when the page returns from the back-forward cache, and
 * "bye" on `pagehide`.
 */
export function announceFullWindow(env: PresenceEnv): () => void {
  const channel = env.channel;
  const onMessage = (event: MessageEvent) => {
    const message = sanitizePresenceMessage(event.data);
    if (message?.kind === "ask" && message.senderId !== env.instanceId) post(env, "here", "full");
  };
  channel?.addEventListener("message", onMessage as EventListener);
  post(env, "here", "full");
  const timer = env.setInterval(() => post(env, "here", "full"), HEARTBEAT_MS);
  const offHide = env.onPageEvent("pagehide", () => post(env, "bye", "full"));
  const offShow = env.onPageEvent("pageshow", (event) => {
    if (event.persisted) post(env, "here", "full");
  });
  return () => {
    env.clearInterval(timer);
    offHide();
    offShow();
    post(env, "bye", "full");
    channel?.removeEventListener("message", onMessage as EventListener);
    try {
      channel?.close();
    } catch {
      // Already closed.
    }
  };
}

/**
 * A panel watches the full windows. `listener` is told the current answer at once and whenever it
 * changes (a window announced, said bye, timed out, or this panel moved to another screen).
 * Returns the unsubscribe.
 */
export function watchFullWindows(env: PresenceEnv, listener: (fullWindowOnThisScreen: boolean) => void): () => void {
  const tracker = new PresenceTracker();
  let last: boolean | null = null;
  const evaluate = () => {
    const next = tracker.hasFullWindowOn(env.screen(), env.now());
    if (next !== last) {
      last = next;
      listener(next);
    }
  };
  const onMessage = (event: MessageEvent) => {
    const message = sanitizePresenceMessage(event.data);
    if (!message || message.senderId === env.instanceId) return;
    tracker.observe(message, env.now());
    evaluate();
  };
  env.channel?.addEventListener("message", onMessage as EventListener);
  // Ask the full windows to answer now, so a panel that loads does not wait for a heartbeat.
  post(env, "ask", "panel");
  evaluate();
  // Timeouts and a panel dragged to another screen are noticed on the heartbeat.
  const timer = env.setInterval(evaluate, HEARTBEAT_MS);
  return () => {
    env.clearInterval(timer);
    env.channel?.removeEventListener("message", onMessage as EventListener);
    try {
      env.channel?.close();
    } catch {
      // Already closed.
    }
  };
}
