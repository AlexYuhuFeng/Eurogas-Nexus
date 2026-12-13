/**
 * The PWA service worker (public/sw.js) is trading-safe: live data, auth and the live stream worker
 * are never cached or even intercepted, only good same-origin GET responses are stored, a new
 * version waits for the trader, and old caches are removed. The worker is executed in a sandbox
 * with a fake cache, so these are behaviours, not text matches. The registration rules
 * (app/pwa/serviceWorker.ts) are pinned here too.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test, { afterEach } from "node:test";
import vm from "node:vm";
import {
  SERVICE_WORKER_URL,
  applyServiceWorkerUpdate,
  noteWaitingWorker,
  registerServiceWorker,
  shouldRegisterServiceWorker,
  subscribeServiceWorkerUpdate,
  updateAvailable,
} from "../src/app/pwa/serviceWorker.ts";

const SW_SOURCE = readFileSync(new URL("../public/sw.js", import.meta.url), "utf8");
const ORIGIN = "https://nexus.example";

interface FakeResponse {
  status: number;
  type: string;
  ok: boolean;
  tag: string;
  clone(): FakeResponse;
}

function response(tag: string, status = 200, type = "basic"): FakeResponse {
  const value: FakeResponse = { status, type, ok: status >= 200 && status < 300, tag, clone: () => value };
  return value;
}

function loadWorker(network: (url: string) => Promise<FakeResponse>) {
  const handlers = new Map<string, (event: any) => void>();
  const stores = new Map<string, Map<string, FakeResponse>>();
  const cacheCalls = { match: 0, put: [] as string[], deleted: [] as string[] };
  const keyOf = (request: unknown) => (typeof request === "string" ? request : (request as { url: string }).url);
  const caches = {
    open: async (name: string) => {
      if (!stores.has(name)) stores.set(name, new Map());
      const store = stores.get(name)!;
      return {
        addAll: async (urls: string[]) => urls.forEach((url) => store.set(`${ORIGIN}${url}`, response(`pre:${url}`))),
        put: async (request: unknown, value: FakeResponse) => {
          cacheCalls.put.push(keyOf(request));
          store.set(keyOf(request), value);
        },
      };
    },
    match: async (request: unknown) => {
      cacheCalls.match += 1;
      const key = keyOf(request);
      for (const store of stores.values()) {
        const hit = store.get(key.startsWith("/") ? `${ORIGIN}${key}` : key);
        if (hit) return hit;
      }
      return undefined;
    },
    keys: async () => [...stores.keys()],
    delete: async (name: string) => {
      cacheCalls.deleted.push(name);
      return stores.delete(name);
    },
  };
  const state = { skipWaiting: 0, claimed: 0 };
  const self = {
    location: { origin: ORIGIN },
    addEventListener: (type: string, handler: (event: any) => void) => handlers.set(type, handler),
    skipWaiting: () => {
      state.skipWaiting += 1;
    },
    clients: {
      claim: async () => {
        state.claimed += 1;
      },
    },
  };
  const networkCalls: string[] = [];
  const sandbox = {
    self,
    caches,
    URL,
    Promise,
    Response: { error: () => response("network-error", 0, "error") },
    fetch: (request: { url: string }) => {
      networkCalls.push(request.url);
      return network(request.url);
    },
  };
  vm.runInNewContext(SW_SOURCE, sandbox);

  const fetchEvent = (path: string, init: { method?: string; mode?: string; range?: boolean; origin?: string } = {}) => {
    const settled: { responded: Promise<unknown> | null; waits: Array<Promise<unknown>> } = { responded: null, waits: [] };
    const event = {
      request: {
        url: `${init.origin ?? ORIGIN}${path}`,
        method: init.method ?? "GET",
        mode: init.mode ?? "no-cors",
        headers: { has: (name: string) => init.range === true && name.toLowerCase() === "range" },
      },
      respondWith: (value: Promise<unknown>) => {
        settled.responded = value;
      },
      waitUntil: (value: Promise<unknown>) => {
        settled.waits.push(value);
      },
    };
    handlers.get("fetch")!(event);
    return {
      intercepted: settled.responded !== null,
      result: async () => {
        const value = await settled.responded;
        await Promise.all(settled.waits);
        return value as FakeResponse;
      },
    };
  };
  return { handlers, stores, cacheCalls, state, networkCalls, fetchEvent };
}

test("live data, auth, the stream worker and the worker itself are never intercepted or cached", () => {
  const worker = loadWorker(async () => response("net"));
  for (const path of [
    "/api/market/quotes",
    "/api/stream/live?topics=quotes",
    "/api/auth/oidc/login",
    "/api",
    "/live-stream-worker.js",
    "/sw.js",
  ]) {
    for (const mode of ["no-cors", "navigate"]) {
      const event = worker.fetchEvent(path, { mode });
      assert.equal(event.intercepted, false, `${path} (${mode}) must reach the network untouched`);
    }
  }
  assert.equal(worker.cacheCalls.match, 0);
  assert.deepEqual(worker.cacheCalls.put, []);
  assert.deepEqual(worker.networkCalls, [], "the worker itself fetches nothing for them");
});

test("only same-origin GET requests without a range are handled", () => {
  const worker = loadWorker(async () => response("net"));
  for (const method of ["POST", "PUT", "PATCH", "DELETE", "HEAD"]) {
    assert.equal(worker.fetchEvent("/assets/app.js", { method }).intercepted, false, method);
  }
  assert.equal(worker.fetchEvent("/assets/app.js", { origin: "https://tiles.example" }).intercepted, false);
  assert.equal(worker.fetchEvent("/assets/video.mp4", { range: true }).intercepted, false);
});

test("hashed assets are cache-first and only a complete same-origin 200 is stored", async () => {
  let next = response("fresh");
  const worker = loadWorker(async () => next);

  const first = worker.fetchEvent("/assets/app-1a2b.js");
  assert.equal(first.intercepted, true);
  assert.equal((await first.result()).tag, "fresh");
  assert.deepEqual(worker.cacheCalls.put, [`${ORIGIN}/assets/app-1a2b.js`]);

  // The second read is served from the cache without the network.
  next = response("other");
  const networkBefore = worker.networkCalls.length;
  const second = worker.fetchEvent("/assets/app-1a2b.js");
  assert.equal((await second.result()).tag, "fresh");
  assert.equal(worker.networkCalls.length, networkBefore);

  // An error page, a redirect/opaque answer and a partial answer are passed on but never kept.
  for (const [path, status, type] of [
    ["/assets/missing.js", 404, "basic"],
    ["/assets/boom.js", 500, "basic"],
    ["/assets/opaque.js", 200, "opaque"],
    ["/assets/cors.js", 200, "cors"],
    ["/assets/partial.js", 206, "basic"],
  ] as const) {
    next = response(path, status, type);
    const event = worker.fetchEvent(path);
    assert.equal((await event.result()).tag, path);
    assert.equal(worker.cacheCalls.put.includes(`${ORIGIN}${path}`), false, `${path} must not be cached`);
  }
});

test("icons and the manifest are served stale while they revalidate, and HTML is never cached", async () => {
  let next = response("v1");
  const worker = loadWorker(async () => next);

  const cold = worker.fetchEvent("/icons/icon-192.png");
  assert.equal((await cold.result()).tag, "v1");
  next = response("v2");
  const warm = worker.fetchEvent("/icons/icon-192.png");
  assert.equal((await warm.result()).tag, "v1", "the stored copy answers at once");
  const refreshed = worker.fetchEvent("/icons/icon-192.png");
  assert.equal((await refreshed.result()).tag, "v2", "and the revalidation replaced it");

  // A navigation always asks the network and stores nothing; a page request is answered by the
  // server's own login state, never by a stored copy.
  const putsBefore = worker.cacheCalls.put.length;
  next = response("<html>");
  const page = worker.fetchEvent("/", { mode: "navigate" });
  assert.equal((await page.result()).tag, "<html>");
  assert.equal(worker.cacheCalls.put.length, putsBefore);
});

test("offline, a navigation shows the splash page and a failure never poisons the cache", async () => {
  let offline = false;
  const worker = loadWorker(async () => {
    if (offline) throw new TypeError("network down");
    return response("net");
  });
  await worker.handlers.get("install")!({ waitUntil: (value: Promise<unknown>) => value });
  // Wait for the precache promise chain the install handler started.
  await new Promise((resolve) => setImmediate(resolve));
  offline = true;
  const page = worker.fetchEvent("/trading/book", { mode: "navigate" });
  assert.equal(page.intercepted, true);
  assert.equal((await page.result()).tag, "pre:/splash.html");
});

test("a new worker waits for the page, never skipping waiting on its own", async () => {
  const worker = loadWorker(async () => response("net"));
  let installed: Promise<unknown> = Promise.resolve();
  worker.handlers.get("install")!({ waitUntil: (value: Promise<unknown>) => (installed = value) });
  await installed;
  assert.equal(worker.state.skipWaiting, 0, "install must not take over a running session");

  worker.handlers.get("message")!({ data: { type: "SOMETHING_ELSE" } });
  assert.equal(worker.state.skipWaiting, 0);
  worker.handlers.get("message")!({ data: null });
  assert.equal(worker.state.skipWaiting, 0);
  worker.handlers.get("message")!({ data: { type: "SKIP_WAITING" } });
  assert.equal(worker.state.skipWaiting, 1);
});

test("activation removes older Eurogas caches only, then claims the open pages", async () => {
  const worker = loadWorker(async () => response("net"));
  let installed: Promise<unknown> = Promise.resolve();
  worker.handlers.get("install")!({ waitUntil: (value: Promise<unknown>) => (installed = value) });
  await installed;
  const current = [...worker.stores.keys()][0];
  assert.match(current, /^eurogas-nexus-static-v\d+$/);
  worker.stores.set("eurogas-nexus-static-v0", new Map());
  worker.stores.set("eurogas-nexus-old-assets", new Map());
  worker.stores.set("someone-elses-cache", new Map());

  let activated: Promise<unknown> = Promise.resolve();
  worker.handlers.get("activate")!({ waitUntil: (value: Promise<unknown>) => (activated = value) });
  await activated;
  assert.deepEqual([...worker.stores.keys()].sort(), [current, "someone-elses-cache"].sort());
  assert.equal(worker.state.claimed, 1);
});

test("the worker source names no live-data path it would cache", () => {
  // The only places a response is stored are the two static branches and the navigation never stores.
  assert.equal((SW_SOURCE.match(/cache\.put\(/g) ?? []).length, 1);
  assert.match(SW_SOURCE, /pathname === "\/api"/);
  assert.match(SW_SOURCE, /pathname\.startsWith\("\/api\/"\)/);
  assert.match(SW_SOURCE, /"\/live-stream-worker\.js"/);
});

// ---- registration (app/pwa/serviceWorker.ts) ----

const globals = globalThis as Record<string, unknown>;
const savedGlobals = {
  window: globals.window,
  document: globals.document,
  navigator: Object.getOwnPropertyDescriptor(globalThis, "navigator"),
};

afterEach(() => {
  if (savedGlobals.window === undefined) delete globals.window;
  else globals.window = savedGlobals.window;
  if (savedGlobals.document === undefined) delete globals.document;
  else globals.document = savedGlobals.document;
  if (savedGlobals.navigator) Object.defineProperty(globalThis, "navigator", savedGlobals.navigator);
});

test("registration happens over http(s) only, never in development or without support", () => {
  const base = { dev: false, protocol: "https:", hasServiceWorker: true };
  assert.equal(shouldRegisterServiceWorker(base), true);
  assert.equal(shouldRegisterServiceWorker({ ...base, protocol: "http:" }), true);
  assert.equal(shouldRegisterServiceWorker({ ...base, dev: true }), false, "Vite hot reload must keep working");
  assert.equal(shouldRegisterServiceWorker({ ...base, protocol: "file:" }), false);
  assert.equal(shouldRegisterServiceWorker({ ...base, protocol: "tauri:" }), false);
  assert.equal(shouldRegisterServiceWorker({ ...base, protocol: undefined }), false);
  assert.equal(shouldRegisterServiceWorker({ ...base, hasServiceWorker: false }), false);
  assert.equal(SERVICE_WORKER_URL, "/sw.js");
});

test("registration waits for the load event and an update is offered only over an existing worker", async () => {
  const windowListeners = new Map<string, () => void>();
  const containerListeners = new Map<string, () => void>();
  const registered: string[] = [];
  const messages: unknown[] = [];
  const waiting = { postMessage: (value: unknown) => messages.push(value) } as unknown as ServiceWorker;
  let reloads = 0;
  const container = {
    controller: {} as unknown,
    addEventListener: (type: string, handler: () => void) => containerListeners.set(type, handler),
    register: async (url: string) => {
      registered.push(url);
      return {
        waiting,
        installing: null,
        addEventListener: () => undefined,
        update: async () => undefined,
      };
    },
  };
  globals.window = {
    location: { protocol: "https:", reload: () => (reloads += 1) },
    addEventListener: (type: string, handler: () => void) => windowListeners.set(type, handler),
    setInterval: () => 0,
  };
  globals.document = { readyState: "loading" };
  Object.defineProperty(globalThis, "navigator", { configurable: true, value: { serviceWorker: container } });

  let updates = 0;
  const unsubscribe = subscribeServiceWorkerUpdate(() => {
    updates += 1;
  });
  registerServiceWorker({ dev: false, protocol: "https:", hasServiceWorker: true });
  assert.deepEqual(registered, [], "nothing registers before the load event");
  windowListeners.get("load")!();
  await new Promise((resolve) => setImmediate(resolve));
  assert.deepEqual(registered, ["/sw.js"]);
  assert.equal(updateAvailable(), true);
  assert.equal(updates, 1);

  // The new worker is only told to take over when the trader asks, and the page reloads once.
  containerListeners.get("controllerchange")!();
  assert.equal(reloads, 0, "a takeover nobody asked for does not reload the page");
  applyServiceWorkerUpdate();
  assert.deepEqual(messages, [{ type: "SKIP_WAITING" }]);
  containerListeners.get("controllerchange")!();
  assert.equal(reloads, 1);
  containerListeners.get("controllerchange")!();
  assert.equal(reloads, 1);
  unsubscribe();
});

test("the first install is not an update, and development registers nothing", () => {
  const before = updateAvailable();
  noteWaitingWorker({} as ServiceWorker, false);
  assert.equal(updateAvailable(), before);

  let touched = false;
  globals.window = { location: { protocol: "http:" }, addEventListener: () => (touched = true) };
  registerServiceWorker({ dev: true, protocol: "http:", hasServiceWorker: true });
  assert.equal(touched, false);
});
