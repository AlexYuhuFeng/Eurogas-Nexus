/**
 * Window presence (app/host/windowPresence.ts): full workspace windows announce themselves on their
 * own channel, panel windows track them with a timeout, and "on this screen" falls back to "any
 * full window is open" wherever screens cannot be told apart.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  HEARTBEAT_MS,
  PRESENCE_CHANNEL,
  PresenceTracker,
  TIMEOUT_MS,
  announceFullWindow,
  sameScreen,
  sanitizePresenceMessage,
  screenSignature,
  watchFullWindows,
  type PresenceEnv,
  type PresenceMessage,
  type PresenceScreen,
} from "../src/app/host/windowPresence.ts";
import { CONTEXT_SYNC_CHANNEL } from "../src/app/host/multiWindow.ts";

const SCREEN_A: PresenceScreen = { key: "0,0,1920x1080", extended: true };
const SCREEN_B: PresenceScreen = { key: "1920,0,1920x1080", extended: true };

/** A bus that delivers every posted message to every other endpoint, like BroadcastChannel. */
class Bus {
  readonly endpoints = new Set<FakeChannel>();
  readonly posted: unknown[] = [];
}
class FakeChannel {
  private readonly listeners = new Set<(event: MessageEvent) => void>();
  closed = false;
  private readonly bus: Bus;
  constructor(bus: Bus) {
    this.bus = bus;
    bus.endpoints.add(this);
  }
  postMessage(data: unknown) {
    this.bus.posted.push(data);
    for (const other of this.bus.endpoints) {
      if (other === this || other.closed) continue;
      for (const listener of other.listeners) listener({ data } as MessageEvent);
    }
  }
  addEventListener(_type: string, listener: (event: MessageEvent) => void) {
    this.listeners.add(listener);
  }
  removeEventListener(_type: string, listener: (event: MessageEvent) => void) {
    this.listeners.delete(listener);
  }
  close() {
    this.closed = true;
    this.bus.endpoints.delete(this);
  }
}

interface Clock {
  now: number;
  timers: Map<number, { handler: () => void; ms: number }>;
  nextId: number;
  advance(ms: number): void;
}
function clock(): Clock {
  const state: Clock = {
    now: 1_000_000,
    timers: new Map(),
    nextId: 1,
    advance(ms) {
      // Fire interval handlers at each of their due times so timeouts are noticed on the heartbeat.
      const end = state.now + ms;
      while (state.now < end) {
        const step = Math.min(HEARTBEAT_MS, end - state.now);
        state.now += step;
        for (const timer of [...state.timers.values()]) timer.handler();
      }
    },
  };
  return state;
}

function env(bus: Bus, time: Clock, id: string, screen: () => PresenceScreen) {
  const pageHandlers = new Map<string, Array<(event: { persisted?: boolean }) => void>>();
  const value: PresenceEnv = {
    channel: new FakeChannel(bus) as unknown as PresenceEnv["channel"],
    now: () => time.now,
    screen,
    setInterval: (handler, ms) => {
      const id = time.nextId++;
      time.timers.set(id, { handler, ms });
      return id;
    },
    clearInterval: (timer) => time.timers.delete(timer as number),
    onPageEvent: (type, handler) => {
      pageHandlers.set(type, [...(pageHandlers.get(type) ?? []), handler]);
      return () => pageHandlers.set(type, (pageHandlers.get(type) ?? []).filter((item) => item !== handler));
    },
    instanceId: id,
  };
  return { value, fire: (type: "pagehide" | "pageshow", event = {}) => (pageHandlers.get(type) ?? []).forEach((h) => h(event)) };
}

test("the presence channel is its own: the link channel's name and wire format are untouched", () => {
  assert.equal(PRESENCE_CHANNEL, "eurogas.presence.v1");
  assert.notEqual(PRESENCE_CHANNEL, CONTEXT_SYNC_CHANNEL);
  assert.equal(CONTEXT_SYNC_CHANNEL, "eurogas.context.v2");
  const link = readFileSync(new URL("../src/app/host/multiWindow.ts", import.meta.url), "utf8");
  assert.equal(/presence/i.test(link), false, "multiWindow.ts knows nothing of presence");
});

test("a panel hears a full window announce, and a pagehide removes it at once", () => {
  const bus = new Bus();
  const time = clock();
  const full = env(bus, time, "full-1", () => SCREEN_A);
  const panel = env(bus, time, "panel-1", () => SCREEN_A);
  const seen: boolean[] = [];
  const stopWatching = watchFullWindows(panel.value, (present) => seen.push(present));
  assert.deepEqual(seen, [false], "nothing announced yet: no full window");
  const stopAnnouncing = announceFullWindow(full.value);
  assert.deepEqual(seen, [false, true], "the load announcement is heard");
  full.fire("pagehide");
  assert.deepEqual(seen, [false, true, false], "bye removes it without waiting for the timeout");
  stopAnnouncing();
  stopWatching();
});

test("a panel that loads after the full window asks, and the full window answers at once", () => {
  const bus = new Bus();
  const time = clock();
  const full = env(bus, time, "full-1", () => SCREEN_A);
  const stopAnnouncing = announceFullWindow(full.value);
  const panel = env(bus, time, "panel-1", () => SCREEN_A);
  const seen: boolean[] = [];
  const stop = watchFullWindows(panel.value, (present) => seen.push(present));
  assert.equal(seen.at(-1), true, "answered the ask without waiting for a heartbeat");
  assert.ok(bus.posted.some((message) => (message as PresenceMessage).kind === "ask"));
  stop();
  stopAnnouncing();
});

test("a full window that stops announcing (a crash) times out", () => {
  const bus = new Bus();
  const time = clock();
  const full = env(bus, time, "full-1", () => SCREEN_A);
  const panel = env(bus, time, "panel-1", () => SCREEN_A);
  const seen: boolean[] = [];
  const stop = watchFullWindows(panel.value, (present) => seen.push(present));
  const watcherTimers = new Set(time.timers.keys());
  const stopAnnouncing = announceFullWindow(full.value);
  assert.equal(seen.at(-1), true);
  // The heartbeat keeps it present well past the timeout.
  time.advance(TIMEOUT_MS * 3);
  assert.equal(seen.at(-1), true, "heartbeats keep a live window present");
  // Crash: no bye, no more heartbeats (the announcer's timer simply stops).
  for (const id of [...time.timers.keys()]) if (!watcherTimers.has(id)) time.timers.delete(id);
  time.advance(TIMEOUT_MS - HEARTBEAT_MS);
  assert.equal(seen.at(-1), true, "still counted just inside the timeout");
  time.advance(2 * HEARTBEAT_MS);
  assert.equal(seen.at(-1), false, "gone once the timeout has passed");
  stop();
  stopAnnouncing();
});

test("the tracker: timeout, bye, and panels never count", () => {
  const tracker = new PresenceTracker(1000);
  const message = (patch: Partial<PresenceMessage>): PresenceMessage => ({
    v: 1, kind: "here", senderId: "a", windowKind: "full", screen: SCREEN_A, sentAt: 0, ...patch,
  });
  tracker.observe(message({}), 0);
  assert.equal(tracker.count(999), 1);
  assert.equal(tracker.count(1000), 0, "the timeout is reached");
  tracker.observe(message({ senderId: "p", windowKind: "panel" }), 0);
  assert.equal(tracker.count(1), 0, "a panel is not a full window");
  tracker.observe(message({}), 2000);
  tracker.observe(message({ kind: "bye" }), 2001);
  assert.equal(tracker.count(2002), 0);
  tracker.observe(message({}), 3000);
  tracker.observe(message({}), 3900);
  assert.equal(tracker.count(4800), 1, "a later announcement renews the window");
});

test("screens: a full window on the other monitor does not count; an unknown screen does", () => {
  const bus = new Bus();
  const time = clock();
  const full = env(bus, time, "full-1", () => SCREEN_B);
  const stopAnnouncing = announceFullWindow(full.value);
  let panelScreen: PresenceScreen = SCREEN_A;
  const panel = env(bus, time, "panel-1", () => panelScreen);
  const seen: boolean[] = [];
  const stop = watchFullWindows(panel.value, (present) => seen.push(present));
  assert.equal(seen.at(-1), false, "two monitors, the full window is on the other: the line shows");
  panelScreen = SCREEN_B;
  time.advance(HEARTBEAT_MS);
  assert.equal(seen.at(-1), true, "the panel dragged onto the full window's screen hides the line");
  panelScreen = { key: null, extended: null };
  time.advance(HEARTBEAT_MS);
  assert.equal(seen.at(-1), true, "a panel that cannot tell its screen assumes the full window is here");
  stop();
  stopAnnouncing();
});

test("sameScreen: the one rule and its fallbacks", () => {
  assert.equal(sameScreen(SCREEN_A, SCREEN_A), true);
  assert.equal(sameScreen(SCREEN_A, SCREEN_B), false);
  // A single-screen desktop: whatever the signatures say, the windows share the screen.
  assert.equal(sameScreen({ key: "0,0,1920x1080", extended: false }, { key: "5,5,1900x1000", extended: false }), true);
  assert.equal(sameScreen({ key: "0,0,1920x1080", extended: false }, SCREEN_B), true);
  // No availLeft/availTop on one side: cannot tell, so "any full window".
  assert.equal(sameScreen({ key: null, extended: null }, SCREEN_B), true);
  assert.equal(sameScreen(SCREEN_A, { key: null, extended: true }), true);
  // Both known, `isExtended` unsupported: the signatures decide.
  assert.equal(sameScreen({ key: "0,0,1920x1080", extended: null }, { key: "1920,0,1920x1080", extended: null }), false);
});

test("screenSignature uses window.screen only, in device pixels, and needs no permission", () => {
  assert.deepEqual(screenSignature({ availLeft: 0, availTop: 0, width: 1920, height: 1080, isExtended: false }, 1), {
    key: "0,0,1920x1080",
    extended: false,
  });
  // Browser zoom changes CSS pixels and the ratio together: the signature does not move.
  assert.equal(screenSignature({ availLeft: 0, availTop: 0, width: 1920, height: 1080 }, 1).key,
    screenSignature({ availLeft: 0, availTop: 0, width: 960, height: 540 }, 2).key);
  // A browser without availLeft/availTop (or isExtended): no key, extended unknown.
  assert.deepEqual(screenSignature({ width: 1920, height: 1080 }, 1), { key: null, extended: null });
  assert.deepEqual(screenSignature(undefined), { key: null, extended: null });
  const source = readFileSync(new URL("../src/app/host/windowPresence.ts", import.meta.url), "utf8")
    .replace(/\/\*[\s\S]*?\*\//g, "");
  assert.equal(/getScreenDetails|requestPermission|permissions\.query/.test(source), false);
});

test("messages are validated and a malformed one is ignored", () => {
  const good = { v: 1, kind: "here", senderId: "a", windowKind: "full", screen: { key: "0,0,1x1", extended: true }, sentAt: 1 };
  assert.deepEqual(sanitizePresenceMessage(good)?.screen, { key: "0,0,1x1", extended: true });
  for (const bad of [null, "x", { ...good, v: 2 }, { ...good, kind: "ping" }, { ...good, windowKind: "tab" }, { ...good, senderId: "" }, { ...good, sentAt: "now" }]) {
    assert.equal(sanitizePresenceMessage(bad), null);
  }
  // A link-channel context message is not a presence message.
  assert.equal(sanitizePresenceMessage({ senderId: "a", messageId: "a:1", channelId: "1", sentAt: 1 }), null);
});

test("the shell wires it as leaves: no shell subscription, the strip only where no full window is", () => {
  const strip = (name: string) => readFileSync(new URL(`../src/${name}`, import.meta.url), "utf8")
    .replace(/\/\*[\s\S]*?\*\//g, "").replace(/\{\/\*[\s\S]*?\*\/\}/g, "").replace(/^\s*\/\/.*$/gm, "");
  const shell = strip("app/shell/AppShell.tsx");
  assert.match(shell, /panelMode \? <PanelUrgentLine[^>]*\/> : <FullWindowPresence \/>/);
  assert.match(shell, /\{!panelMode && <ShellTicker/, "the full shell's strip is unchanged");
  assert.equal(/useFullWindowOnThisScreen|windowPresence/.test(shell), false, "the shell itself holds no presence state");
  const leaf = strip("components/WindowPresence.tsx");
  assert.match(leaf, /if \(fullWindowHere\) return null;\s*return <ShellTicker urgentOnly/);
  // Urgent-only form of the one strip: quiet and hidden render nothing, no second urgency model.
  const ticker = strip("components/BreakingTicker.tsx");
  assert.match(ticker, /if \(situation\.state === "hidden"\) return null;\s*if \(urgentOnly && situation\.state !== "urgent"\) return null;/);
  assert.equal(/urgen(cy|t)Model|isUrgent/.test(leaf), false);
});
