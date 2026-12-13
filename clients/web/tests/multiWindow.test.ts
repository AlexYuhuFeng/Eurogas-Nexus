/**
 * Multi-window workstation contract (app/host/multiWindow.ts): cross-window context sync with an
 * echo-loop guard, named link channels (isolation, "none", per-tab persistence, last context for
 * joiners, a pop-out starting on its opener's channel), the storage-event fallback, and pop-out windows that open
 * from a user gesture, report a blocked pop-up and survive a missing or refused Window Management API.
 */
import assert from "node:assert/strict";
import test, { afterEach } from "node:test";
import {
  CHANNEL_MEMORY_STORAGE_KEY,
  CHANNEL_MEMORY_TTL_MS,
  CONTEXT_CHANNELS,
  CONTEXT_SYNC_CHANNEL,
  CONTEXT_SYNC_STORAGE_KEY,
  POP_OUT_WINDOW_PREFIX,
  WINDOW_CHANNEL_SESSION_KEY,
  broadcastContextSync,
  disposeContextSyncChannel,
  getWindowChannel,
  getWindowInstanceId,
  isPopOutWindow,
  openWorkstationProfile,
  openWorkstationWindow,
  parseWindowChannel,
  popOutBounds,
  recallChannelContext,
  rememberChannelContext,
  resetWindowChannelState,
  sanitizeContextSyncMessage,
  setWindowChannel,
  subscribeContextSync,
  subscribeWindowChannel,
  type ChannelContextSnapshot,
  type ContextSyncMessage,
} from "../src/app/host/multiWindow.ts";

const globals = globalThis as Record<string, unknown>;
const originals = {
  window: globals.window,
  BroadcastChannel: globals.BroadcastChannel,
  navigator: Object.getOwnPropertyDescriptor(globalThis, "navigator"),
};

afterEach(() => {
  resetWindowChannelState();
  disposeContextSyncChannel();
  if (originals.window === undefined) delete globals.window;
  else globals.window = originals.window;
  globals.BroadcastChannel = originals.BroadcastChannel;
  if (originals.navigator) Object.defineProperty(globalThis, "navigator", originals.navigator);
});

const tick = (ms = 40) => new Promise((resolve) => setTimeout(resolve, ms));

function message(patch: Record<string, unknown>, senderId = "other-window", messageId = `${senderId}:1`) {
  return { senderId, messageId, channelId: "1", sentAt: 1, ...patch };
}

interface FakeWindowOptions {
  open?: (url: string, name: string, features: string) => unknown;
  getScreenDetails?: () => Promise<unknown>;
  name?: string;
  search?: string;
  /** Seed this tab's sessionStorage (what a window.open child may inherit from its opener). */
  session?: Record<string, string>;
}

function installWindow(options: FakeWindowOptions = {}) {
  const storage = new Map<string, string>();
  const session = new Map<string, string>(Object.entries(options.session ?? {}));
  const replaced: string[] = [];
  const writes: Array<{ key: string; value: string }> = [];
  const listeners = new Map<string, Set<(event: unknown) => void>>();
  const opened: Array<{ url: string; name: string; features: string }> = [];
  const fake: Record<string, unknown> = {
    location: { search: options.search ?? "?hub=TTF&gasDay=2026-03-02", pathname: "/", hash: "" },
    history: {
      state: null,
      replaceState: (_state: unknown, _title: string, url: string) => {
        replaced.push(url);
      },
    },
    sessionStorage: {
      setItem: (key: string, value: string) => session.set(key, value),
      getItem: (key: string) => session.get(key) ?? null,
      removeItem: (key: string) => session.delete(key),
    },
    screen: { availWidth: 1920, availHeight: 1080 },
    name: options.name ?? "",
    open: (url: string, name: string, features: string) => {
      opened.push({ url, name, features });
      return options.open ? options.open(url, name, features) : { focus() {} };
    },
    localStorage: {
      setItem: (key: string, value: string) => {
        writes.push({ key, value });
        storage.set(key, value);
      },
      removeItem: (key: string) => storage.delete(key),
      getItem: (key: string) => storage.get(key) ?? null,
    },
    addEventListener: (type: string, listener: (event: unknown) => void) => {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type)!.add(listener);
    },
    removeEventListener: (type: string, listener: (event: unknown) => void) => {
      listeners.get(type)?.delete(listener);
    },
  };
  if (options.getScreenDetails) fake.getScreenDetails = options.getScreenDetails;
  globals.window = fake;
  const dispatch = (type: string, event: unknown) => {
    for (const listener of [...(listeners.get(type) ?? [])]) listener(event);
  };
  return { fake, opened, writes, session, storage, replaced, dispatch, listenerCount: (type: string) => listeners.get(type)?.size ?? 0 };
}

test("a message keeps only valid display context and drops everything else", () => {
  assert.equal(sanitizeContextSyncMessage(null), null);
  assert.equal(sanitizeContextSyncMessage("TTF"), null);
  assert.equal(sanitizeContextSyncMessage({ gasDay: "2026-03-02" }), null, "no sender");
  assert.equal(sanitizeContextSyncMessage(message({})), null, "nothing to apply");
  assert.equal(sanitizeContextSyncMessage(message({ hubId: "TTF", channelId: "9" })), null, "unknown channel");
  assert.equal(sanitizeContextSyncMessage(message({ hubId: "TTF", channelId: "none" })), null, "none is not a message channel");
  assert.equal(sanitizeContextSyncMessage(message({ hubId: "TTF", channelId: undefined })), null, "a v1-style message has no channel");
  assert.equal(sanitizeContextSyncMessage(message({ gasDay: "2026-02-30" })), null, "impossible day");
  assert.equal(sanitizeContextSyncMessage(message({ hubId: "EVIL" })), null);

  const clean = sanitizeContextSyncMessage(
    message({
      gasDay: "2026-03-02",
      deliveryProduct: "day-ahead",
      hubId: "TTF",
      contractKey: "M1:TTF",
      // None of these may survive: only display navigation context travels.
      token: "secret",
      price: 31.4,
      role: "ADMIN",
    }),
  );
  assert.deepEqual(clean, {
    senderId: "other-window",
    channelId: "1",
    messageId: "other-window:1",
    sentAt: 1,
    gasDay: "2026-03-02",
    deliveryProduct: "day-ahead",
    hubId: "TTF",
    contractKey: "M1:TTF",
  });
  assert.equal(JSON.stringify(clean).includes("secret"), false);

  // `null` clears the hub and the selection; an invalid contract key is dropped, not applied.
  const cleared = sanitizeContextSyncMessage(message({ hubId: null, contractKey: null }));
  assert.equal(cleared?.hubId, null);
  assert.equal(cleared?.contractKey, null);
  assert.equal(sanitizeContextSyncMessage(message({ contractKey: "<script>" })), null);
  assert.equal(sanitizeContextSyncMessage(message({ contractKey: "x".repeat(41) })), null);
});

test("a window never applies its own broadcast, and a message arrives once", async () => {
  installWindow();
  const peer = new BroadcastChannel(CONTEXT_SYNC_CHANNEL);
  const heard: ContextSyncMessage[] = [];
  const peerHeard: ContextSyncMessage[] = [];
  peer.onmessage = (event) => peerHeard.push(event.data as ContextSyncMessage);
  const unsubscribe = subscribeContextSync((received) => heard.push(received));
  try {
    // This window's broadcast reaches the peer, carries this window's id, and is not heard here.
    assert.equal(broadcastContextSync({ hubId: "NBP" }), true);
    await tick();
    assert.equal(peerHeard.length, 1);
    assert.equal(peerHeard[0].senderId, getWindowInstanceId());
    assert.equal(peerHeard[0].hubId, "NBP");
    assert.equal(heard.length, 0);

    // A peer message claiming this window's id is an echo and is dropped.
    peer.postMessage(message({ hubId: "TTF" }, getWindowInstanceId(), "echo:1"));
    // A real sibling message is heard once, even when delivered twice (channel plus storage).
    peer.postMessage(message({ hubId: "THE" }, "sibling", "sibling:7"));
    peer.postMessage(message({ hubId: "THE" }, "sibling", "sibling:7"));
    await tick();
    assert.deepEqual(heard.map((item) => [item.senderId, item.hubId]), [["sibling", "THE"]]);

    // Malformed traffic on the channel is ignored rather than thrown.
    peer.postMessage({ senderId: "sibling", hubId: "NOPE" });
    peer.postMessage("garbage");
    await tick();
    assert.equal(heard.length, 1);
  } finally {
    unsubscribe();
    peer.close();
  }
});

test("the same message from the channel and from storage is applied once", async () => {
  const env = installWindow();
  const peer = new BroadcastChannel(CONTEXT_SYNC_CHANNEL);
  const heard: ContextSyncMessage[] = [];
  const unsubscribe = subscribeContextSync((received) => heard.push(received));
  try {
    const payload = message({ gasDay: "2026-03-03" }, "sibling", "sibling:1");
    peer.postMessage(payload);
    env.dispatch("storage", { key: CONTEXT_SYNC_STORAGE_KEY, newValue: JSON.stringify(payload) });
    await tick();
    assert.equal(heard.length, 1);
    assert.equal(heard[0].gasDay, "2026-03-03");
  } finally {
    unsubscribe();
    peer.close();
  }
});

test("a window applies only messages for its own channel", async () => {
  installWindow();
  const peer = new BroadcastChannel(CONTEXT_SYNC_CHANNEL);
  const heard: ContextSyncMessage[] = [];
  const unsubscribe = subscribeContextSync((received) => heard.push(received));
  try {
    assert.equal(getWindowChannel(), "1", "a new window is on channel 1");
    peer.postMessage(message({ hubId: "TTF", channelId: "2" }, "sibling", "sibling:1"));
    peer.postMessage(message({ hubId: "NBP", channelId: "1" }, "sibling", "sibling:2"));
    await tick();
    assert.deepEqual(heard.map((item) => item.hubId), ["NBP"], "channel 2 is not applied on channel 1");

    // Switching needs no resubscribe: the channel is read per message.
    setWindowChannel("2");
    peer.postMessage(message({ hubId: "THE", channelId: "1" }, "sibling", "sibling:3"));
    peer.postMessage(message({ hubId: "PEG", channelId: "2" }, "sibling", "sibling:4"));
    await tick();
    assert.deepEqual(heard.map((item) => item.hubId), ["NBP", "PEG"]);

    // A message for an unknown channel is dropped at the sanitiser.
    peer.postMessage(message({ hubId: "ZTP", channelId: "7" }, "sibling", "sibling:5"));
    await tick();
    assert.equal(heard.length, 2);
  } finally {
    unsubscribe();
    peer.close();
  }
});

test("a send carries the window's channel", async () => {
  installWindow();
  const peer = new BroadcastChannel(CONTEXT_SYNC_CHANNEL);
  const peerHeard: ContextSyncMessage[] = [];
  peer.onmessage = (event) => peerHeard.push(event.data as ContextSyncMessage);
  try {
    setWindowChannel("3");
    assert.equal(broadcastContextSync({ hubId: "PEG" }), true);
    await tick();
    assert.equal(peerHeard[0].channelId, "3");
  } finally {
    peer.close();
  }
});

test("a window on none neither sends nor applies, and the channel change is observable", async () => {
  installWindow();
  const peer = new BroadcastChannel(CONTEXT_SYNC_CHANNEL);
  const peerHeard: unknown[] = [];
  peer.onmessage = (event) => peerHeard.push(event.data);
  const heard: ContextSyncMessage[] = [];
  const unsubscribe = subscribeContextSync((received) => heard.push(received));
  let changes = 0;
  const unwatch = subscribeWindowChannel(() => {
    changes += 1;
  });
  try {
    setWindowChannel("none");
    setWindowChannel("none"); // no change, no notification
    assert.equal(getWindowChannel(), "none");
    assert.equal(changes, 1);

    assert.equal(broadcastContextSync({ hubId: "PEG" }), false);
    peer.postMessage(message({ hubId: "TTF" }, "sibling", "sibling:2"));
    await tick();
    assert.equal(peerHeard.length, 0, "an unlinked window sends nothing");
    assert.equal(heard.length, 0, "an unlinked window applies nothing");

    // Linked to channel 1 again, it follows the others and sends its own changes.
    setWindowChannel("1");
    assert.equal(changes, 2);
    peer.postMessage(message({ hubId: "TTF" }, "sibling", "sibling:3"));
    assert.equal(broadcastContextSync({ hubId: "PEG" }), true);
    await tick();
    assert.equal(heard.length, 1);
    assert.equal(peerHeard.length, 1);

    // An invalid channel is refused; an unsubscribed watcher hears nothing.
    setWindowChannel("9" as never);
    assert.equal(getWindowChannel(), "1");
    unwatch();
    setWindowChannel("none");
    assert.equal(changes, 2);
  } finally {
    unsubscribe();
    peer.close();
  }
});

test("the channels are four fixed ids with a numeral label and no colour", () => {
  assert.deepEqual(CONTEXT_CHANNELS.map((channel) => channel.id), ["1", "2", "3", "4"]);
  for (const channel of CONTEXT_CHANNELS) {
    assert.equal(channel.label, channel.id);
    assert.deepEqual(Object.keys(channel).sort(), ["id", "label"], "a link carries no colour");
  }
  assert.equal(parseWindowChannel("none"), "none");
  assert.equal(parseWindowChannel("2"), "2");
  assert.equal(parseWindowChannel("5"), null);
  assert.equal(parseWindowChannel(null), null);
});

test("the channel persists per tab across a reload and is not inherited from the shared store", () => {
  const first = installWindow();
  assert.equal(getWindowChannel(), "1");
  setWindowChannel("3");
  assert.equal(first.session.get(WINDOW_CHANNEL_SESSION_KEY), "3");
  // A reload: the module state is gone, the tab's sessionStorage is not.
  resetWindowChannelState();
  assert.equal(getWindowChannel(), "3");
  // Nothing about the channel goes to localStorage, which every window shares.
  assert.equal([...first.storage.keys()].some((key) => key.includes("window.channel")), false);
  // An unrecognised stored value falls back to the default.
  resetWindowChannelState();
  installWindow({ session: { [WINDOW_CHANNEL_SESSION_KEY]: "banana" } });
  assert.equal(getWindowChannel(), "1");
});

test("a pop-out starts on its opener's channel by the URL, not by an inherited sessionStorage copy", async () => {
  // The opener is on channel 2 and opens a pop-out.
  const opener = installWindow();
  setWindowChannel("2");
  await openWorkstationWindow("market", "curves");
  const params = new URLSearchParams(opener.opened[0].url.split("?")[1]);
  assert.equal(params.get("link"), "2");

  // An unlinked opener opens an unlinked window.
  setWindowChannel("none");
  await openWorkstationWindow("market", "curves");
  assert.equal(new URLSearchParams(opener.opened[1].url.split("?")[1]).get("link"), "none");

  // The child: the browser copied the opener's sessionStorage ("4" here, an accident), the URL
  // says "2": the URL wins, is consumed from the address, and is stored for this tab's reloads.
  resetWindowChannelState();
  const child = installWindow({
    search: `?${params.toString()}`,
    session: { [WINDOW_CHANNEL_SESSION_KEY]: "4" },
  });
  assert.equal(getWindowChannel(), "2");
  assert.equal(child.session.get(WINDOW_CHANNEL_SESSION_KEY), "2");
  assert.equal(child.replaced.length, 1);
  assert.equal(new URLSearchParams(child.replaced[0].split("?")[1]).has("link"), false);
  assert.equal(new URLSearchParams(child.replaced[0].split("?")[1]).get("task"), "curves", "the rest of the address is kept");

  // A garbage parameter is consumed but ignored: the stored choice stands.
  resetWindowChannelState();
  installWindow({ search: "?workspace=market&link=zzz", session: { [WINDOW_CHANNEL_SESSION_KEY]: "3" } });
  assert.equal(getWindowChannel(), "3");
});

test("the desk-layout profile opens its windows on the primary window's channel", async () => {
  const env = installWindow();
  setWindowChannel("4");
  await openWorkstationProfile("trading-desk");
  assert.equal(env.opened.length, 2);
  for (const call of env.opened) assert.equal(new URLSearchParams(call.url.split("?")[1]).get("link"), "4");
});

const snapshot = (patch: Partial<ChannelContextSnapshot> = {}): ChannelContextSnapshot => ({
  gasDay: "2026-03-02",
  deliveryProduct: "day-ahead",
  hubId: "TTF",
  contractKey: "M1:TTF",
  ...patch,
});

test("a sender remembers the channel's context, and a joiner recalls it through the sanitiser", async () => {
  const env = installWindow();
  setWindowChannel("2");
  assert.equal(broadcastContextSync({ hubId: "TTF" }, snapshot()), true);
  const stored = JSON.parse(env.storage.get(CHANNEL_MEMORY_STORAGE_KEY) ?? "{}") as Record<string, Record<string, unknown>>;
  assert.deepEqual(Object.keys(stored), ["2"], "only the sender's channel is written");
  assert.deepEqual(Object.keys(stored["2"]).sort(), ["contractKey", "deliveryProduct", "gasDay", "hubId", "sentAt"]);

  const recalled = recallChannelContext("2");
  assert.equal(recalled?.channelId, "2");
  assert.equal(recalled?.hubId, "TTF");
  assert.equal(recalled?.gasDay, "2026-03-02");
  assert.equal(recalled?.contractKey, "M1:TTF");
  assert.equal(recallChannelContext("1"), null, "another channel remembers nothing");

  // Remembering is not broadcasting: a joiner's own write never reaches the channel.
  const peer = new BroadcastChannel(CONTEXT_SYNC_CHANNEL);
  const peerHeard: unknown[] = [];
  peer.onmessage = (event) => peerHeard.push(event.data);
  try {
    assert.equal(rememberChannelContext("2", snapshot({ hubId: "NBP" })), true);
    await tick();
    assert.equal(peerHeard.length, 0);
    assert.equal(recallChannelContext("2")?.hubId, "NBP");
  } finally {
    peer.close();
  }
});

test("a remembered context is validated, display-only and expires", () => {
  const env = installWindow();
  const now = 1_000_000_000_000;
  rememberChannelContext("1", snapshot(), now);
  assert.equal(recallChannelContext("1", now + CHANNEL_MEMORY_TTL_MS)?.hubId, "TTF");
  assert.equal(recallChannelContext("1", now + CHANNEL_MEMORY_TTL_MS + 1), null, "a stale gas day is not adopted");

  // Tampered storage: invalid fields are dropped, extras never survive, junk is ignored.
  env.storage.set(
    CHANNEL_MEMORY_STORAGE_KEY,
    JSON.stringify({
      "1": { sentAt: now, hubId: "EVIL", gasDay: "2026-03-02", token: "secret", price: 31.4 },
      "2": { sentAt: now, hubId: "EVIL" },
      "3": "garbage",
      "9": { sentAt: now, hubId: "TTF" },
    }),
  );
  const recalled = recallChannelContext("1", now);
  assert.deepEqual(
    { gasDay: recalled?.gasDay, hubId: recalled?.hubId },
    { gasDay: "2026-03-02", hubId: undefined },
  );
  assert.equal(JSON.stringify(recalled).includes("secret"), false);
  assert.equal(recallChannelContext("2", now), null, "nothing valid to apply");
  assert.equal(recallChannelContext("3", now), null);
  assert.equal(recallChannelContext("9" as never, now), null, "an unknown channel is never recalled");
  env.storage.set(CHANNEL_MEMORY_STORAGE_KEY, "{not json");
  assert.equal(recallChannelContext("1", now), null);
});

test("adopting a remembered context does not re-broadcast, and three linked windows do not echo", async () => {
  installWindow();
  const peer = new BroadcastChannel(CONTEXT_SYNC_CHANNEL);
  const wire: ContextSyncMessage[] = [];
  peer.onmessage = (event) => wire.push(event.data as ContextSyncMessage);
  // The receive path of the trader-context owner: apply, never send (tests/webWorkstationCommands
  // pins that applyMessage has no sender). Here a listener that applied a message stays silent.
  const applied: ContextSyncMessage[] = [];
  const unsubscribe = subscribeContextSync((received) => applied.push(received));
  try {
    rememberChannelContext("1", snapshot({ hubId: "THE" }));
    const joined = recallChannelContext("1");
    assert.equal(joined?.hubId, "THE");
    await tick();
    assert.equal(wire.length, 0, "recalling or remembering puts nothing on the wire");

    // A sibling's change: heard once here, and answering it (applying) sends nothing back.
    peer.postMessage(message({ hubId: "PEG" }, "sibling", "sibling:9"));
    peer.postMessage(message({ hubId: "PEG" }, "sibling", "sibling:9"));
    await tick();
    assert.equal(applied.length, 1);
    assert.equal(wire.filter((item) => item.senderId === getWindowInstanceId()).length, 0);
  } finally {
    unsubscribe();
    peer.close();
  }
});

test("the wire names are versioned so a v1 tab left open cannot mis-apply", () => {
  assert.match(CONTEXT_SYNC_CHANNEL, /\.v2$/);
  assert.match(CONTEXT_SYNC_STORAGE_KEY, /\.v2$/);
  assert.match(CHANNEL_MEMORY_STORAGE_KEY, /\.v2$/);
});

test("without BroadcastChannel the storage event carries the context", () => {
  globals.BroadcastChannel = undefined;
  const env = installWindow();
  const heard: ContextSyncMessage[] = [];
  const unsubscribe = subscribeContextSync((received) => heard.push(received));
  assert.equal(env.listenerCount("storage"), 1);

  // Sending writes the message to storage (the event reaches the other windows) and leaves no residue.
  assert.equal(broadcastContextSync({ deliveryProduct: "month-ahead" }), true);
  assert.equal(env.writes.length, 1);
  assert.equal(env.writes[0].key, CONTEXT_SYNC_STORAGE_KEY);
  const sent = JSON.parse(env.writes[0].value) as ContextSyncMessage;
  assert.equal(sent.senderId, getWindowInstanceId());
  assert.equal(sent.deliveryProduct, "month-ahead");
  assert.equal(env.fake.localStorage && (env.fake.localStorage as { getItem: (k: string) => unknown }).getItem(CONTEXT_SYNC_STORAGE_KEY), null);

  // A sibling's storage event is applied; this window's own, a foreign key and junk are not.
  assert.equal(sent.channelId, "1");
  env.dispatch("storage", { key: CONTEXT_SYNC_STORAGE_KEY, newValue: JSON.stringify(message({ hubId: "ZTP" })) });
  // The fallback is isolated by channel too.
  env.dispatch("storage", { key: CONTEXT_SYNC_STORAGE_KEY, newValue: JSON.stringify(message({ hubId: "PEG", channelId: "2" }, "x", "x:9")) });
  env.dispatch("storage", { key: CONTEXT_SYNC_STORAGE_KEY, newValue: JSON.stringify(sent) });
  env.dispatch("storage", { key: "some.other.key", newValue: JSON.stringify(message({ hubId: "TTF" }, "x", "x:1")) });
  env.dispatch("storage", { key: CONTEXT_SYNC_STORAGE_KEY, newValue: "{not json" });
  env.dispatch("storage", { key: CONTEXT_SYNC_STORAGE_KEY, newValue: null });
  assert.deepEqual(heard.map((item) => item.hubId), ["ZTP"]);

  unsubscribe();
  assert.equal(env.listenerCount("storage"), 0);
});

test("blocked storage does not break a broadcast", () => {
  globals.BroadcastChannel = undefined;
  const env = installWindow();
  (env.fake.localStorage as { setItem: () => void }).setItem = () => {
    throw new Error("QuotaExceededError");
  };
  assert.equal(broadcastContextSync({ hubId: "TTF" }), false);
});

test("pop-out placement uses the other monitors, or cascades inside this one", () => {
  const left = { availLeft: 0, availTop: 0, availWidth: 1920, availHeight: 1040 };
  const right = { availLeft: 1920, availTop: 0, availWidth: 2560, availHeight: 1400 };
  const farRight = { availLeft: 4480, availTop: 0, availWidth: 1920, availHeight: 1080 };

  // The monitor this window is on is skipped; extra windows fill the others in turn.
  const set = { screens: [left, right, farRight], current: left };
  assert.deepEqual(popOutBounds(0, set), { left: 1920, top: 0, width: 2560, height: 1400 });
  assert.deepEqual(popOutBounds(1, set), { left: 4480, top: 0, width: 1920, height: 1080 });
  assert.deepEqual(popOutBounds(2, set), { left: 1920, top: 0, width: 2560, height: 1400 });

  // One monitor, or no Window Management API: a cascaded pop-up inside the current screen.
  assert.deepEqual(popOutBounds(0, null, { availWidth: 1920, availHeight: 1080 }), {
    left: 0,
    top: 0,
    width: 1440,
    height: 960,
  });
  assert.equal(popOutBounds(2, { screens: [left], current: left }).left, 80);
  const small = popOutBounds(0, null, { availWidth: 800, availHeight: 600 });
  assert.equal(small.width, 720);
  assert.equal(small.height, 520);
});

test("a pop-out opens the workspace in a named window, with no opener and no full screen", async () => {
  const env = installWindow();
  const child = { focus() {}, opener: "set" as unknown };
  env.fake.open = (url: string, name: string, features: string) => {
    env.opened.push({ url, name, features });
    return child;
  };
  const result = await openWorkstationWindow("market", "curves");
  assert.equal(result.outcome, "opened");
  assert.equal(env.opened.length, 1);
  const [call] = env.opened;
  assert.match(call.url, /^\/\?/);
  const params = new URLSearchParams(call.url.split("?")[1]);
  assert.equal(params.get("workspace"), "market");
  assert.equal(params.get("task"), "curves");
  // The trading context in the URL travels with the window.
  assert.equal(params.get("hub"), "TTF");
  assert.equal(params.get("gasDay"), "2026-03-02");
  assert.ok(call.name.startsWith(POP_OUT_WINDOW_PREFIX));
  assert.match(call.features, /popup=yes/);
  assert.equal(/noopener/.test(call.features), false);
  assert.equal(/fullscreen/i.test(call.features), false);
  assert.equal(child.opener, null, "the child keeps no handle on this window");
});

test("a blocked pop-up and a missing window.open are reported, not thrown", async () => {
  installWindow({ open: () => null });
  assert.deepEqual(await openWorkstationWindow("market"), { outcome: "blocked", window: null });

  installWindow({
    open: () => {
      throw new Error("blocked");
    },
  });
  assert.equal((await openWorkstationWindow("market")).outcome, "blocked");

  const env = installWindow();
  env.fake.open = undefined;
  assert.equal((await openWorkstationWindow("market")).outcome, "unavailable");
});

test("a refused Window Management permission falls back to an ordinary pop-up", async () => {
  let asked = 0;
  const env = installWindow({
    getScreenDetails: async () => {
      asked += 1;
      throw new DOMException("denied", "NotAllowedError");
    },
  });
  // A plain pop-out never asks (the prompt could outlast the click): permission is unknown here.
  assert.equal((await openWorkstationWindow("market")).outcome, "opened");
  assert.equal(asked, 0);
  assert.match(env.opened[0].features, /left=0,top=0,width=1440,height=960/);

  // The explicit multi-monitor layout asks once, is refused, and still opens its windows.
  const layout = await openWorkstationProfile("trading-desk");
  assert.equal(asked, 1);
  assert.deepEqual(layout, { requested: 2, opened: 2, blocked: 0, multiMonitor: false });
});

test("a granted Window Management permission places windows on the other monitors", async () => {
  const left = { availLeft: 0, availTop: 0, availWidth: 1920, availHeight: 1040 };
  const right = { availLeft: 1920, availTop: 0, availWidth: 2560, availHeight: 1400 };
  const env = installWindow({ getScreenDetails: async () => ({ screens: [left, right], currentScreen: left }) });
  Object.defineProperty(globalThis, "navigator", {
    configurable: true,
    value: { permissions: { query: async () => ({ state: "granted" }) } },
  });
  const result = await openWorkstationWindow("market", null);
  assert.equal(result.outcome, "opened");
  assert.match(env.opened[0].features, /left=1920,top=0,width=2560,height=1400/);
});

test("the multi-monitor layout reports windows the browser blocked", async () => {
  let count = 0;
  installWindow({ open: () => (++count === 1 ? { focus() {} } : null) });
  const layout = await openWorkstationProfile("trading-desk");
  assert.deepEqual(layout, { requested: 2, opened: 1, blocked: 1, multiMonitor: false });
});

test("a window knows it is a pop-out from its name, which survives a reload", () => {
  installWindow({ name: "" });
  assert.equal(isPopOutWindow(), false);
  installWindow({ name: `${POP_OUT_WINDOW_PREFIX}market-curves` });
  assert.equal(isPopOutWindow(), true);
  delete globals.window;
  assert.equal(isPopOutWindow(), false);
});
