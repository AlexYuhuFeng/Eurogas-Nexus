/**
 * How many requests the saved panel layouts make (a rate-limited server answers 429 to a loop):
 * hydrating a clean server layout and opening the screen send nothing; one change sends exactly
 * one PUT, whatever the server answers; a change that fails is not retried in a loop; a layout
 * is never saved from the tablet or phone, where arrange mode does not exist.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { closeApiStoreHarness, loadApiStore } from "./support/apiStoreHarness.ts";

const layout = { v: 2, variants: { desk: [{ id: "chart", c: 3, r: 4 }] } };
const changed = { v: 2, variants: { wide: [{ id: "news", c: 3, r: 4 }] } };
const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

test("hydrating a clean layout sends nothing; one change sends one PUT, failed or not", async () => {
  const g = globalThis as { window?: unknown; localStorage?: unknown };
  const originalWindow = g.window;
  const originalStorage = g.localStorage;
  const storage = new Map<string, string>();
  const stub = {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => void storage.set(key, value),
    removeItem: (key: string) => void storage.delete(key),
  };
  g.localStorage = stub;
  g.window = { localStorage: stub, location: { origin: "http://localhost", href: "http://localhost/", search: "" } };
  // The real client over a fake fetch: every PUT /me/preferences is counted, nothing leaves.
  const realFetch = globalThis.fetch;
  const requests: { url: string; method: string }[] = [];
  let answer: () => Response = () => new Response(JSON.stringify({ data: {}, meta: {} }), { status: 200, headers: { "content-type": "application/json" } });
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    requests.push({ url: String(input), method: init?.method ?? "GET" });
    return answer();
  }) as typeof fetch;
  try {
    const harness = await loadApiStore();
    const puts = () => requests.filter((r) => r.method === "PUT" && r.url.includes("/me/preferences")).length;
    const { useApiStore: live } = await harness.load<{ useApiStore: typeof harness.store }>("/src/stores/api.ts");
    const { setCsrfToken } = await harness.load<{ setCsrfToken: (token: string) => void }>("/src/api/client.ts");
    const { useScreenLayoutStore } = await harness.load<typeof import("../src/stores/screenLayouts.ts")>("/src/stores/screenLayouts.ts");
    live.setState({ currentUser: { principal_id: "person-a" } as never });
    setCsrfToken("token");

    // Sign-in: the server's layout is taken, twice (a second read), and nothing is sent.
    useScreenLayoutStore.getState().hydrate("person-a", { opportunities: layout });
    useScreenLayoutStore.getState().hydrate("person-a", { opportunities: layout });
    await wait(750);
    assert.equal(puts(), 0, "a clean layout is never sent back");
    assert.equal(useScreenLayoutStore.getState().local.screens.opportunities.dirty, false);

    // One change: exactly one PUT, however long we wait, and it is then clean.
    useScreenLayoutStore.getState().save("opportunities", changed as never);
    await wait(750);
    assert.equal(puts(), 1);
    assert.equal(useScreenLayoutStore.getState().local.screens.opportunities.dirty, false);
    await wait(750);
    assert.equal(puts(), 1, "nothing is sent again once it is synced");

    // Several quick changes are one request; a rejected request is not retried in a loop.
    answer = () => new Response(JSON.stringify({ detail: { code: "rate_limited" } }), { status: 429, headers: { "content-type": "application/json" } });
    useScreenLayoutStore.getState().save("opportunities", layout as never);
    useScreenLayoutStore.getState().save("opportunities", changed as never);
    useScreenLayoutStore.getState().save("opportunities", layout as never);
    await wait(1500);
    assert.equal(puts(), 2, "three quick changes make one request, and its failure is not retried");
    assert.equal(useScreenLayoutStore.getState().local.screens.opportunities.dirty, true);
    // The next sign-in sends the unsent value once.
    answer = () => new Response(JSON.stringify({ data: {}, meta: {} }), { status: 200, headers: { "content-type": "application/json" } });
    useScreenLayoutStore.getState().hydrate("person-a", { opportunities: changed });
    await wait(300);
    assert.equal(puts(), 3);
    await wait(500);
    assert.equal(puts(), 3);
  } finally {
    globalThis.fetch = realFetch;
    if (originalWindow === undefined) delete g.window;
    else g.window = originalWindow;
    if (originalStorage === undefined) delete g.localStorage;
    else g.localStorage = originalStorage;
    await closeApiStoreHarness();
  }
});

test("a layout is saved only from the arrange controls, which exist on desktop widths only", () => {
  const screen = readFileSync(new URL("../src/components/opportunities/OpportunitiesScreen.tsx", import.meta.url), "utf8");
  assert.equal(screen.match(/useScreenLayoutStore\.getState\(\)\.save\(/g)?.length, 1);
  assert.match(screen, /const changeArrangement = [\s\S]*?\.save\(OPPORTUNITIES_SCREEN_ID/);
  // changeArrangement is reached only through PanelGrid / ArrangeBar, rendered when `useGrid`.
  assert.match(screen, /const useGrid = arrangeable && \(arranging \|\| !builtIn\);/);
  assert.match(screen, /if \(!arrangeable\) setArranging\(false\);/);
  const store = readFileSync(new URL("../src/stores/screenLayouts.ts", import.meta.url), "utf8");
  assert.equal(store.match(/saveMyPreferences/g)?.length, 1, "one place sends");
  assert.doesNotMatch(readFileSync(new URL("../src/app/preferences/remotePreferences.ts", import.meta.url), "utf8"), /screen_layouts:\s*\{/);
});

test("a sweep of sign-ins: requests stay bounded for every record state, and a 4xx refusal is not resent", async () => {
  const g = globalThis as { window?: unknown; localStorage?: unknown };
  const originalWindow = g.window;
  const originalStorage = g.localStorage;
  const storage = new Map<string, string>();
  const stub = {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => void storage.set(key, value),
    removeItem: (key: string) => void storage.delete(key),
  };
  g.localStorage = stub;
  g.window = { localStorage: stub, location: { origin: "http://localhost", href: "http://localhost/", search: "" } };
  const realFetch = globalThis.fetch;
  let status = 200;
  let puts = 0;
  globalThis.fetch = (async (_input: RequestInfo | URL, init?: RequestInit) => {
    if (init?.method === "PUT") puts += 1;
    return new Response(JSON.stringify(status === 200 ? { data: {}, meta: {} } : { detail: { code: "refused" } }), { status, headers: { "content-type": "application/json" } });
  }) as typeof fetch;
  try {
    const harness = await loadApiStore();
    const { useApiStore: live } = await harness.load<{ useApiStore: typeof harness.store }>("/src/stores/api.ts");
    const { setCsrfToken } = await harness.load<{ setCsrfToken: (token: string) => void }>("/src/api/client.ts");
    const { useScreenLayoutStore: store } = await harness.load<typeof import("../src/stores/screenLayouts.ts")>("/src/stores/screenLayouts.ts");
    live.setState({ currentUser: { principal_id: "p" } as never });
    setCsrfToken("token");
    const signIns = async (server: unknown, times = 12) => {
      for (let i = 0; i < times; i += 1) {
        store.getState().hydrate("p", server);
        await wait(40);
      }
      await wait(300);
    };

    // (i) no local record, (ii) a clean record: twelve sign-ins send nothing.
    await signIns({});
    await signIns({ opportunities: layout });
    assert.equal(puts, 0);

    // (iii-a) an unsent record the server throttles (429): at most one request per sign-in, and
    // only while it is unsent; it is never sent by anything but a change or a sign-in.
    status = 429;
    store.getState().save("opportunities", changed as never);
    await wait(900);
    assert.equal(puts, 1);
    await wait(900);
    assert.equal(puts, 1, "no timer retries a throttled request");
    await signIns({ opportunities: layout }, 5);
    assert.equal(puts, 1 + 5, "one request per sign-in while the throttle lasts, never more");
    status = 200;
    await signIns({ opportunities: layout }, 3);
    assert.equal(puts, 1 + 5 + 1, "the first sign-in after the throttle sends it once, then it is clean");
    assert.equal(store.getState().local.screens.opportunities.dirty, false);

    // (iii-b) an unsent record the server refuses as invalid (422): sent once, then never again.
    status = 422;
    const before = puts;
    store.getState().save("opportunities", layout as never);
    await wait(900);
    assert.equal(puts, before + 1);
    assert.equal(store.getState().local.screens.opportunities.dirty, false, "a refusal is not retried");
    await signIns({ opportunities: changed }, 12);
    assert.equal(puts, before + 1, "twelve more sign-ins send nothing");
    assert.deepEqual(store.getState().local.screens.opportunities.payload, changed, "the server's copy wins at sign-in");
  } finally {
    globalThis.fetch = realFetch;
    if (originalWindow === undefined) delete g.window;
    else g.window = originalWindow;
    if (originalStorage === undefined) delete g.localStorage;
    else g.localStorage = originalStorage;
    await closeApiStoreHarness();
  }
});
