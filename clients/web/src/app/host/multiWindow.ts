/**
 * Pure Web / PWA Multi-Monitor Workstation & Cross-Window Context Sync.
 *
 * The institutional trading-floor browser workstation pattern (Chrome / Edge):
 * - Cross-window hub / gas-day / delivery-product / selected-contract sync over a
 *   `BroadcastChannel` (`eurogas.context.v2`), with a `storage` event fallback for browsers
 *   without it. A message carries the sender's window id, so a window never applies its own
 *   broadcast, and a duplicate delivery (channel plus storage) is applied once.
 * - Named link channels (the Bloomberg Launchpad group / FDC3 user-channel model): four fixed
 *   channels "1".."4" plus "none". Windows on the same channel follow each other, a window on
 *   another channel or on "none" is independent (it neither sends nor applies). The window's own
 *   channel is per tab (`sessionStorage`), and a pop-out is told the opener's channel in its URL.
 * - Each channel remembers its last context (`localStorage`, display fields only, 12 h), so a
 *   window that joins later - a pop-out, or a window switched to the channel - starts at the
 *   channel's current state without any server and without a broadcast.
 * - Multi-monitor pop-out windows via `window.open()` (always called from the user's gesture)
 *   with progressive placement through the Window Management API (`getScreenDetails()`); a
 *   denied or missing permission falls back to an ordinary cascaded pop-up.
 * - ONE `SharedWorker` SSE stream (`/live-stream-worker.js`) is shared by every window.
 * - Pop-out windows never use the browser full-screen mode (`tests/noFullscreenApi.test.ts`).
 *
 * Security & Authority Invariant:
 * - Only display navigation context (`hubId`, `gasDay`, `deliveryProduct`, a board contract key)
 *   travels over the channel or is remembered - NEVER credentials, tokens, prices, volumes, or entitlements.
 *   Incoming messages are validated field by field, so a malformed or hostile same-origin
 *   message can only select a known hub, product, ISO gas day or short contract key.
 */
import {
  isDeliveryProductId,
  isGasDayString,
  isSupportedHubId,
  type DeliveryProductId,
  type SupportedHubId,
} from "../context/traderContext.ts";
import { panelWindowSearch, workspaceTaskSearch, type WorkspacePageId } from "../../workspaceNavigation.ts";
import { withFreshReadingSize } from "../model/readingSize.ts";
import { workstationProfile, type WorkstationProfileId } from "./workstation.ts";

// v2: messages carry `channelId`. A v1 tab left open (no channelId) listens on the old names and
// is never heard, and never mis-applies a v2 message.
export const CONTEXT_SYNC_CHANNEL = "eurogas.context.v2";
export const CONTEXT_SYNC_STORAGE_KEY = "eurogas.context.sync.v2";
/** The last context of each channel (display fields only), shared by every window. */
export const CHANNEL_MEMORY_STORAGE_KEY = "eurogas.context.channels.v2";
/** This tab's own channel choice (per tab, so a new window never inherits it by accident). */
export const WINDOW_CHANNEL_SESSION_KEY = "eurogas.window.channel.v1";
/** The URL parameter a pop-out is opened with: the opener's channel, consumed on load. */
export const WINDOW_CHANNEL_PARAM = "link";
/** A remembered channel context older than this is not adopted (a gas day goes stale). */
export const CHANNEL_MEMORY_TTL_MS = 12 * 60 * 60 * 1000;
/** Every pop-out window is named with this prefix, which is how a window knows it is one. */
export const POP_OUT_WINDOW_PREFIX = "eurogas-";

/** A selected board contract key ("M1", "Q1-27", "M1:TTF"): short, display-only. */
const CONTRACT_KEY = /^[A-Za-z0-9][A-Za-z0-9:._-]{0,39}$/;

/**
 * The link channels: stable ids (FDC3 user-channel style) and the short label shown as a neutral
 * numeral mark. A link is a number, never a colour (no data colour is borrowed for it).
 */
export const CONTEXT_CHANNELS = [
  { id: "1", label: "1" },
  { id: "2", label: "2" },
  { id: "3", label: "3" },
  { id: "4", label: "4" },
] as const;
export type ContextChannelId = (typeof CONTEXT_CHANNELS)[number]["id"];
/** A window's link: one of the channels, or `none` (independent). */
export type WindowChannel = ContextChannelId | "none";
export const UNLINKED_CHANNEL = "none" as const;
/** A new window is on channel 1, which is what "linked" meant before channels existed. */
export const DEFAULT_CONTEXT_CHANNEL: ContextChannelId = "1";

export function isContextChannelId(value: unknown): value is ContextChannelId {
  return typeof value === "string" && CONTEXT_CHANNELS.some((channel) => channel.id === value);
}

/** `"1".."4"` or `"none"`; anything else is not a window channel. */
export function parseWindowChannel(value: unknown): WindowChannel | null {
  if (value === UNLINKED_CHANNEL) return UNLINKED_CHANNEL;
  return isContextChannelId(value) ? value : null;
}

export interface ContextSyncMessage {
  readonly senderId: string;
  /** The link channel the message belongs to; a window applies only its own channel's messages. */
  readonly channelId: ContextChannelId;
  readonly messageId: string;
  readonly sentAt: number;
  readonly gasDay?: string;
  readonly deliveryProduct?: DeliveryProductId;
  /** `null` clears the hub; `undefined` leaves it unchanged. */
  readonly hubId?: SupportedHubId | null;
  /** `null` clears the selection; `undefined` leaves it unchanged. */
  readonly contractKey?: string | null;
}

export type ContextSyncPatch = Pick<
  ContextSyncMessage,
  "gasDay" | "deliveryProduct" | "hubId" | "contractKey"
>;

const WINDOW_INSTANCE_ID =
  typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `win-${Math.random().toString(36).slice(2, 10)}${Date.now().toString(36)}`;

let sequence = 0;
let sharedChannel: BroadcastChannel | null = null;
let windowChannel: WindowChannel | null = null;
const channelListeners = new Set<() => void>();

/** This window's id, carried on every message it sends. */
export function getWindowInstanceId(): string {
  return WINDOW_INSTANCE_ID;
}

function getChannel(): BroadcastChannel | null {
  if (typeof globalThis.BroadcastChannel !== "function") return null;
  if (!sharedChannel) {
    try {
      sharedChannel = new globalThis.BroadcastChannel(CONTEXT_SYNC_CHANNEL);
    } catch {
      return null;
    }
  }
  return sharedChannel;
}

/** Close the shared channel (tests, and a clean shutdown); the next use reopens it. */
export function disposeContextSyncChannel(): void {
  try {
    sharedChannel?.close();
  } catch {
    // Already closed.
  }
  sharedChannel = null;
}

function sessionStore(): Storage | null {
  try {
    return typeof window !== "undefined" ? (window.sessionStorage ?? null) : null;
  } catch {
    return null;
  }
}

function persistWindowChannel(channel: WindowChannel): void {
  try {
    sessionStore()?.setItem(WINDOW_CHANNEL_SESSION_KEY, channel);
  } catch {
    // Storage disabled: the choice lasts until reload.
  }
}

/**
 * The channel this window starts on. The pop-out URL parameter wins: a window opened by
 * `window.open` can inherit the opener's `sessionStorage` copy in some browsers, so the opener's
 * channel is passed explicitly and the parameter is consumed (stripped from the address) once
 * read. Otherwise this tab's own `sessionStorage` choice (it survives a reload), else channel 1.
 */
function resolveInitialChannel(): WindowChannel {
  if (typeof window === "undefined") return DEFAULT_CONTEXT_CHANNEL;
  let fromUrl: WindowChannel | null = null;
  try {
    const params = new URLSearchParams(window.location?.search ?? "");
    if (params.has(WINDOW_CHANNEL_PARAM)) {
      fromUrl = parseWindowChannel(params.get(WINDOW_CHANNEL_PARAM));
      params.delete(WINDOW_CHANNEL_PARAM);
      const search = params.toString();
      window.history?.replaceState?.(
        window.history.state,
        "",
        `${window.location.pathname}${search ? `?${search}` : ""}${window.location.hash ?? ""}`,
      );
    }
  } catch {
    // An unreadable address: fall through to the stored choice.
  }
  if (fromUrl) {
    persistWindowChannel(fromUrl);
    return fromUrl;
  }
  let stored: WindowChannel | null = null;
  try {
    stored = parseWindowChannel(sessionStore()?.getItem(WINDOW_CHANNEL_SESSION_KEY));
  } catch {
    stored = null;
  }
  return stored ?? DEFAULT_CONTEXT_CHANNEL;
}

/** This window's link channel (`none` = independent). */
export function getWindowChannel(): WindowChannel {
  if (windowChannel === null) windowChannel = resolveInitialChannel();
  return windowChannel;
}

/**
 * Link this window to a channel, or to `none`. Per window and per tab: it persists across a reload
 * and is never inherited by another window. Switching does not broadcast anything: the window that
 * joins adopts the channel's remembered context (the trader-context owner does that on notice).
 */
export function setWindowChannel(next: WindowChannel): void {
  if (parseWindowChannel(next) === null || getWindowChannel() === next) return;
  windowChannel = next;
  persistWindowChannel(next);
  for (const listener of [...channelListeners]) listener();
}

/** Subscribe to channel changes (shape fits `useSyncExternalStore`). */
export function subscribeWindowChannel(listener: () => void): () => void {
  channelListeners.add(listener);
  return () => {
    channelListeners.delete(listener);
  };
}

/** Tests only: forget the resolved channel so the next read resolves it again. */
export function resetWindowChannelState(): void {
  windowChannel = null;
  channelListeners.clear();
}

export interface ChannelContextSnapshot {
  readonly gasDay: string;
  readonly deliveryProduct: DeliveryProductId;
  readonly hubId: SupportedHubId | null;
  readonly contractKey: string | null;
}

function readChannelMemory(): Record<string, unknown> {
  try {
    const raw = window.localStorage.getItem(CHANNEL_MEMORY_STORAGE_KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : null;
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? (parsed as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}

/**
 * Remember a channel's current context (display fields only) for windows that join later. Written
 * by the window that changed the context; never broadcast. Returns whether it was stored.
 */
export function rememberChannelContext(
  channelId: ContextChannelId,
  snapshot: ChannelContextSnapshot,
  now: number = Date.now(),
): boolean {
  if (!isContextChannelId(channelId)) return false;
  try {
    const memory = readChannelMemory();
    memory[channelId] = {
      sentAt: now,
      gasDay: snapshot.gasDay,
      deliveryProduct: snapshot.deliveryProduct,
      hubId: snapshot.hubId,
      contractKey: snapshot.contractKey,
    };
    window.localStorage.setItem(CHANNEL_MEMORY_STORAGE_KEY, JSON.stringify(memory));
    return true;
  } catch {
    return false;
  }
}

/**
 * The channel's last context, validated by the same sanitiser as a live message, or null when
 * nothing (fresh enough) is remembered. A joining window applies it like a received message.
 */
export function recallChannelContext(
  channelId: ContextChannelId,
  now: number = Date.now(),
): ContextSyncMessage | null {
  if (!isContextChannelId(channelId)) return null;
  const entry = readChannelMemory()[channelId];
  if (!entry || typeof entry !== "object") return null;
  const sentAt = (entry as Record<string, unknown>).sentAt;
  if (typeof sentAt !== "number" || !Number.isFinite(sentAt)) return null;
  if (now - sentAt > CHANNEL_MEMORY_TTL_MS) return null;
  return sanitizeContextSyncMessage({
    ...(entry as Record<string, unknown>),
    senderId: "channel-memory",
    messageId: `memory:${channelId}:${sentAt}`,
    channelId,
  });
}

/** Whether this window was opened as a pop-out (its name survives a reload). */
export function isPopOutWindow(): boolean {
  return typeof window !== "undefined" && typeof window.name === "string" && window.name.startsWith(POP_OUT_WINDOW_PREFIX);
}

/** Keep only fields that are valid display context; anything else in a message is dropped. */
export function sanitizeContextSyncMessage(raw: unknown): ContextSyncMessage | null {
  if (!raw || typeof raw !== "object") return null;
  const source = raw as Record<string, unknown>;
  const senderId = source.senderId;
  if (typeof senderId !== "string" || senderId.length === 0 || senderId.length > 80) return null;
  const sentAt = typeof source.sentAt === "number" && Number.isFinite(source.sentAt) ? source.sentAt : 0;
  const messageId =
    typeof source.messageId === "string" && source.messageId.length > 0 && source.messageId.length <= 120
      ? source.messageId
      : `${senderId}:${sentAt}`;
  // A message for an unknown channel is dropped, never applied to some default channel.
  if (!isContextChannelId(source.channelId)) return null;
  const message: {
    -readonly [K in keyof ContextSyncMessage]: ContextSyncMessage[K];
  } = { senderId, channelId: source.channelId, messageId, sentAt };
  let carried = false;
  if (typeof source.gasDay === "string" && isGasDayString(source.gasDay)) {
    message.gasDay = source.gasDay;
    carried = true;
  }
  if (typeof source.deliveryProduct === "string" && isDeliveryProductId(source.deliveryProduct)) {
    message.deliveryProduct = source.deliveryProduct;
    carried = true;
  }
  if (source.hubId === null) {
    message.hubId = null;
    carried = true;
  } else if (typeof source.hubId === "string" && isSupportedHubId(source.hubId)) {
    message.hubId = source.hubId;
    carried = true;
  }
  if (source.contractKey === null) {
    message.contractKey = null;
    carried = true;
  } else if (typeof source.contractKey === "string" && CONTRACT_KEY.test(source.contractKey)) {
    message.contractKey = source.contractKey;
    carried = true;
  }
  return carried ? message : null;
}

/**
 * Broadcast a trader context change to the windows on this window's channel. A window on `none`
 * sends nothing. `snapshot` (the full context after the change) is remembered as the channel's
 * last context for windows that join later. Returns whether a message was sent.
 */
export function broadcastContextSync(patch: ContextSyncPatch, snapshot?: ChannelContextSnapshot): boolean {
  const channelId = getWindowChannel();
  if (channelId === UNLINKED_CHANNEL) return false;
  sequence += 1;
  const payload: ContextSyncMessage = {
    senderId: WINDOW_INSTANCE_ID,
    channelId,
    messageId: `${WINDOW_INSTANCE_ID}:${sequence}`,
    sentAt: Date.now(),
    ...patch,
  };
  if (snapshot) rememberChannelContext(channelId, snapshot, payload.sentAt);
  const channel = getChannel();
  if (channel) {
    try {
      channel.postMessage(payload);
      return true;
    } catch {
      // A closed channel: fall through to the storage path.
      sharedChannel = null;
    }
  }
  // Fallback for browsers without BroadcastChannel: a `storage` event reaches every other window.
  try {
    window.localStorage.setItem(CONTEXT_SYNC_STORAGE_KEY, JSON.stringify(payload));
    // The event carries the value; nothing needs to stay behind for the next window to read.
    window.localStorage.removeItem(CONTEXT_SYNC_STORAGE_KEY);
    return true;
  } catch {
    // Private browsing or disabled storage.
    return false;
  }
}

const SEEN_MESSAGE_LIMIT = 64;

/**
 * Listen for cross-window trader context updates from sibling tabs/monitors. The listener never
 * hears this window's own messages, a message twice, a message for another channel, or anything
 * while the window is on `none`. The channel is read per message, so switching needs no resubscribe.
 */
export function subscribeContextSync(
  listener: (message: ContextSyncMessage) => void,
): () => void {
  const seen = new Set<string>();
  const handle = (raw: unknown) => {
    const own = getWindowChannel();
    if (own === UNLINKED_CHANNEL) return;
    const message = sanitizeContextSyncMessage(raw);
    if (!message || message.senderId === WINDOW_INSTANCE_ID || message.channelId !== own) return;
    if (seen.has(message.messageId)) return;
    seen.add(message.messageId);
    if (seen.size > SEEN_MESSAGE_LIMIT) {
      const oldest = seen.values().next().value;
      if (oldest !== undefined) seen.delete(oldest);
    }
    listener(message);
  };

  const channel = getChannel();
  const onMessage = (event: MessageEvent) => handle(event.data);
  if (channel) channel.addEventListener("message", onMessage);

  const onStorage = (event: StorageEvent) => {
    if (event.key !== CONTEXT_SYNC_STORAGE_KEY || !event.newValue) return;
    try {
      handle(JSON.parse(event.newValue));
    } catch {
      // Ignore malformed storage entries.
    }
  };
  if (typeof window !== "undefined") window.addEventListener("storage", onStorage);

  return () => {
    if (channel) channel.removeEventListener("message", onMessage);
    if (typeof window !== "undefined") window.removeEventListener("storage", onStorage);
  };
}

export interface ScreenDetailLike {
  readonly availLeft: number;
  readonly availTop: number;
  readonly availWidth: number;
  readonly availHeight: number;
  readonly isPrimary?: boolean;
}

interface ScreenDetailsLike {
  readonly screens: readonly ScreenDetailLike[];
  readonly currentScreen?: ScreenDetailLike;
}

export interface WindowBounds {
  readonly left: number;
  readonly top: number;
  readonly width: number;
  readonly height: number;
}

type PermissionState = "granted" | "denied" | "prompt" | "unknown";

async function windowManagementPermission(): Promise<PermissionState> {
  try {
    const permissions = (navigator as Navigator & {
      permissions?: { query: (descriptor: { name: string }) => Promise<{ state: string }> };
    }).permissions;
    if (!permissions) return "unknown";
    const status = await permissions.query({ name: "window-management" });
    return status.state === "granted" || status.state === "denied" || status.state === "prompt"
      ? status.state
      : "unknown";
  } catch {
    // Older Chromium called it "window-placement"; other browsers do not know the name at all.
    return "unknown";
  }
}

export interface ScreenSet {
  readonly screens: readonly ScreenDetailLike[];
  readonly current: ScreenDetailLike | null;
}

/**
 * The monitors, when the Window Management API can tell. `prompt` is whether asking for the
 * permission is allowed here (a multi-monitor layout was explicitly requested); a plain pop-out
 * never triggers the permission prompt, so it cannot lose the click that opens the window.
 */
async function loadScreens(prompt: boolean): Promise<ScreenSet | null> {
  if (typeof window === "undefined") return null;
  const win = window as Window & { getScreenDetails?: () => Promise<ScreenDetailsLike> };
  if (typeof win.getScreenDetails !== "function") return null;
  const permission = await windowManagementPermission();
  if (permission === "denied") return null;
  if (permission !== "granted" && !prompt) return null;
  try {
    const details = await win.getScreenDetails();
    const screens = details?.screens ?? [];
    if (screens.length === 0) return null;
    return { screens, current: details.currentScreen ?? null };
  } catch {
    // The user declined window-management permission, or the prompt was unavailable.
    return null;
  }
}

function sameScreen(a: ScreenDetailLike, b: ScreenDetailLike | null): boolean {
  return (
    a === b ||
    (b !== null &&
      a.availLeft === b.availLeft &&
      a.availTop === b.availTop &&
      a.availWidth === b.availWidth &&
      a.availHeight === b.availHeight)
  );
}

/**
 * Where the n-th pop-out (0-based) goes. With several monitors it fills the monitors other than the
 * one this window is on; otherwise it is a cascaded pop-up inside the current screen.
 */
export function popOutBounds(
  slot: number,
  screenSet: ScreenSet | null,
  fallbackScreen: { availWidth: number; availHeight: number } = { availWidth: 1440, availHeight: 900 },
): WindowBounds {
  const others = (screenSet?.screens ?? []).filter((screen) => !sameScreen(screen, screenSet?.current ?? null));
  if (others.length > 0) {
    const chosen = others[slot % others.length];
    return {
      left: Math.round(chosen.availLeft),
      top: Math.round(chosen.availTop),
      width: Math.max(1, Math.round(chosen.availWidth)),
      height: Math.max(1, Math.round(chosen.availHeight)),
    };
  }
  const offset = 40 * Math.max(0, slot);
  return {
    left: Math.min(240, offset),
    top: Math.min(160, offset),
    width: Math.max(640, Math.min(1440, fallbackScreen.availWidth - 80)),
    height: Math.max(480, Math.min(960, fallbackScreen.availHeight - 80)),
  };
}

export type PopOutOutcome = "opened" | "blocked" | "unavailable";

export interface PopOutResult {
  readonly outcome: PopOutOutcome;
  readonly window: Window | null;
}

function openAt(
  page: WorkspacePageId,
  task: string | null | undefined,
  name: string | undefined,
  bounds: WindowBounds,
): PopOutResult {
  if (typeof window === "undefined" || typeof window.open !== "function") {
    return { outcome: "unavailable", window: null };
  }
  // Every window opened here is a panel (the workspace task without the shell chrome): the flag
  // is in its URL, so it survives a reload and in-window task navigation.
  const panelSearch = panelWindowSearch(workspaceTaskSearch(window.location.search, page, task ?? undefined), true);
  // The opener's channel goes in the URL on purpose: some browsers copy the opener's sessionStorage
  // into a window.open child, which would be an accident; the parameter makes it a decision (and
  // an unlinked opener opens an unlinked window). The child consumes it on load.
  const linked = new URLSearchParams(panelSearch);
  linked.set(WINDOW_CHANNEL_PARAM, getWindowChannel());
  // The same for the reading size: a panel starts on its own default, not the opener's choice.
  const search = withFreshReadingSize(linked.toString());
  const url = `${window.location.pathname}${search ? `?${search}` : ""}`;
  const features = [
    "popup=yes",
    `left=${bounds.left}`,
    `top=${bounds.top}`,
    `width=${bounds.width}`,
    `height=${bounds.height}`,
  ].join(",");
  const targetName = name ?? `${POP_OUT_WINDOW_PREFIX}${page}-${task ?? "main"}`;
  let child: Window | null = null;
  try {
    child = window.open(url, targetName, features);
  } catch {
    child = null;
  }
  // A null window is the browser's pop-up blocker (or a window.open that was not gesture-initiated).
  if (!child) return { outcome: "blocked", window: null };
  try {
    // Same-origin siblings talk over the channel; they need no handle on this window.
    child.opener = null;
    child.focus?.();
  } catch {
    // Non-fatal.
  }
  return { outcome: "opened", window: child };
}

/**
 * Tear out a workspace page/task into a sibling browser window (a panel: `?window=panel`) sharing the same origin session,
 * SharedWorker SSE stream, and BroadcastChannel trader context.
 *
 * Call it from a user gesture (click, key press); a window opened otherwise is blocked and the
 * result says so. Monitor placement is used only when the Window Management permission is already
 * granted, because asking for it first could outlast the gesture.
 */
export async function openWorkstationWindow(
  page: WorkspacePageId,
  task?: string | null,
  options: { windowName?: string; monitorSlot?: number } = {},
): Promise<PopOutResult> {
  const screenSet = await loadScreens(false);
  const bounds = popOutBounds(options.monitorSlot ?? 0, screenSet, windowScreen());
  return openAt(page, task, options.windowName, bounds);
}

function windowScreen(): { availWidth: number; availHeight: number } | undefined {
  if (typeof window === "undefined" || !window.screen) return undefined;
  return { availWidth: window.screen.availWidth, availHeight: window.screen.availHeight };
}

export interface ProfileOpenResult {
  /** Supporting windows the profile asked for. */
  readonly requested: number;
  readonly opened: number;
  /** Windows the browser's pop-up blocker refused. */
  readonly blocked: number;
  /** Whether more than one monitor was available to place windows on. */
  readonly multiMonitor: boolean;
}

/**
 * Open all supporting windows of a declared WorkstationProfile across the other monitors. This is
 * the explicit multi-monitor action, so it may ask for the Window Management permission once.
 * The caller reports `blocked` (the browser allows one pop-up per click unless pop-ups are
 * allowed for the site) so the trader can allow them and run it again.
 */
export async function openWorkstationProfile(profileId: WorkstationProfileId): Promise<ProfileOpenResult> {
  const profile = workstationProfile(profileId);
  const screenSet = await loadScreens(true);
  const fallback = windowScreen();
  let requested = 0;
  let opened = 0;
  let blocked = 0;
  let slot = 0;
  for (const definition of profile.windows) {
    if (definition.role === "primary") continue;
    requested += 1;
    const result = openAt(
      definition.page,
      definition.task,
      `${POP_OUT_WINDOW_PREFIX}${profile.id}-${definition.windowId}`,
      popOutBounds(slot, screenSet, fallback),
    );
    slot += 1;
    if (result.outcome === "opened") opened += 1;
    else blocked += 1;
  }
  const others = (screenSet?.screens ?? []).filter((screen) => !sameScreen(screen, screenSet?.current ?? null));
  return { requested, opened, blocked, multiMonitor: others.length > 0 };
}
