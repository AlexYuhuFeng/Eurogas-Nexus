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
