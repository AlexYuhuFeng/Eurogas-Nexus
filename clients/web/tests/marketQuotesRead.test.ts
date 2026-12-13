/**
 * The board's quote read (`api.marketQuotes`): the newest quote of each series, followed
 * across `meta.continuation`, honest when the walk stops before the end. Run against a
 * controlled fetch through the real API transport.
 */

import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { after, afterEach, before, test } from "node:test";
import { createServer } from "vite";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const originalFetch = globalThis.fetch;
let vite: Awaited<ReturnType<typeof createServer>>;
let api: {
  marketQuotes: () => Promise<{ data: Array<{ quote_id: string }>; meta: Record<string, any> }>;
  quoteBars: (params?: Record<string, unknown>) => Promise<{ data: unknown[]; meta: Record<string, any> }>;
};

before(async () => {
  vite = await createServer({
    root: ROOT,
    configFile: false,
    logLevel: "silent",
    appType: "custom",
    server: { middlewareMode: true, hmr: false },
    resolve: { alias: { "@": fileURLToPath(new URL("../src", import.meta.url)) } },
    esbuild: { jsx: "automatic" },
  });
  api = ((await vite.ssrLoadModule("/src/api/client.ts")) as { api: typeof api }).api;
});

after(async () => {
  await vite?.close();
});

afterEach(() => {
  globalThis.fetch = originalFetch;
  delete (globalThis as Record<string, unknown>).window;
  delete (globalThis as Record<string, unknown>).localStorage;
});

function stubBrowser(): void {
  const storage = new Map<string, string>([["eurogas.settings.api_token", "test-token"]]);
  (globalThis as Record<string, unknown>).window = {
    location: { origin: "http://localhost", protocol: "http:", hostname: "localhost" },
  };
  (globalThis as Record<string, unknown>).localStorage = {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
    removeItem: (key: string) => storage.delete(key),
    clear: () => storage.clear(),
  };
}

function reply(body: unknown): Response {
  return new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
}

const continuation = (cursor: string | null) => ({
  anchor_utc: "2026-12-09T10:00:00+00:00", limit: 500, returned: 1, has_more: cursor !== null, cursor,
});

test("the board reads the newest quote per series and follows the continuation", async () => {
  stubBrowser();
  const urls: URL[] = [];
  (globalThis as Record<string, unknown>).fetch = async (input: string | URL) => {
    const url = new URL(String(input));
    urls.push(url);
    const cursor = url.searchParams.get("cursor");
    return reply(
      cursor === null
        ? { data: [{ quote_id: "ttf" }], meta: { continuation: continuation("c1") } }
        : { data: [{ quote_id: "nbp" }], meta: { continuation: continuation(null) } },
    );
  };
  const answer = await api.marketQuotes();
  assert.deepEqual(answer.data.map((row) => row.quote_id), ["ttf", "nbp"]);
  assert.equal(urls.length, 2);
  for (const url of urls) {
    assert.equal(url.pathname.endsWith("/market/quotes"), true);
    assert.equal(url.searchParams.get("latest_per_series"), "true");
    assert.equal(url.searchParams.get("limit"), "500");
  }
  assert.equal(urls[1]!.searchParams.get("cursor"), "c1");
  assert.equal(answer.meta.continuation.has_more, false);
});

test("a walk that stops at the page limit still says more follows", async () => {
  stubBrowser();
  let reads = 0;
  (globalThis as Record<string, unknown>).fetch = async () => {
    reads += 1;
    return reply({ data: [{ quote_id: `q${reads}` }], meta: { continuation: continuation(`c${reads}`) } });
  };
  const answer = await api.marketQuotes();
  assert.equal(reads, 6);
  assert.equal(answer.data.length, 6);
  assert.equal(answer.meta.continuation.has_more, true);
});

test("a server that ignores the parameter (no continuation) is read once", async () => {
  stubBrowser();
  let reads = 0;
  (globalThis as Record<string, unknown>).fetch = async () => {
    reads += 1;
    return reply({ data: [{ quote_id: "only" }], meta: {} });
  };
  const answer = await api.marketQuotes();
  assert.equal(reads, 1);
  assert.deepEqual(answer.data.map((row) => row.quote_id), ["only"]);
});

test("quote bars are the rows of data with meta.backend, as the backend answers", async () => {
  stubBrowser();
  const bar = {
    bucket_utc: "2026-12-09T09:00:00+00:00", source_system: "EEX", hub: "TTF", product: "day-ahead",
    low_price: 40, high_price: 41, avg_price: 40.5, tick_count: 12,
  };
  (globalThis as Record<string, unknown>).fetch = async () =>
    reply({ data: [bar], meta: { backend: "sql_fallback" } });
  const answer = await api.quoteBars({ hub: "TTF" });
  assert.deepEqual(answer.data, [bar]);
  assert.equal(answer.meta.backend, "sql_fallback");
});
