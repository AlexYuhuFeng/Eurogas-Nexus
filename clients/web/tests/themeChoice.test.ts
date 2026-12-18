/**
 * Choosing a theme (or any other look-only preference) is presentation: it reads nothing, keys
 * nothing, and does not mark the kept reads stale. A theme once went out as a write like any
 * other, so every kept answer was called stale on the way (`onApiWrite(invalidateReads)`), and each
 * page read again on its next view over a server that may take seconds to answer.
 *
 * Run against a controlled fetch through the real API transport and the real read cache. The
 * render-level claim (the screens do not re-read or re-key on a theme change) is asserted on the
 * source, because the suite has no DOM: see the last test.
 */
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { after, afterEach, before, test } from "node:test";
import { createServer } from "vite";

const ROOT = fileURLToPath(new URL("..", import.meta.url));
const originalFetch = globalThis.fetch;
let vite: Awaited<ReturnType<typeof createServer>>;
let client: {
  api: { saveMyPreferences: (patch: Record<string, unknown>) => Promise<unknown> };
  onApiWrite: (listener: () => void) => () => void;
  isPresentationPatch: (patch: object) => boolean;
};
let cache: {
  loadRead: <T>(key: string, fetcher: () => Promise<T>) => Promise<void>;
  invalidateReads: (prefix?: string) => void;
  setReadCacheScope: (principal: string | null) => void;
  clearReadCache: () => void;
  peekRead: <T>(key: string) => { data: T | undefined; loading: boolean; updating: boolean };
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
  client = (await vite.ssrLoadModule("/src/api/client.ts")) as unknown as typeof client;
  cache = (await vite.ssrLoadModule("/src/app/data/readCache.ts")) as unknown as typeof cache;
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
  (globalThis as Record<string, unknown>).window = { location: { origin: "http://localhost", protocol: "http:", hostname: "localhost" } };
  (globalThis as Record<string, unknown>).localStorage = {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => storage.set(key, value),
    removeItem: (key: string) => storage.delete(key),
    clear: () => storage.clear(),
  };
}

const reply = (body: unknown): Response => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });

function recordRequests(): string[] {
  const calls: string[] = [];
  (globalThis as Record<string, unknown>).fetch = async (input: string | URL, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${new URL(String(input)).pathname}`);
    return reply({ data: { effective: {} }, meta: {} });
  };
  return calls;
}

test("a look-only preference is told to nobody: no kept answer is called stale", async () => {
  stubBrowser();
  const calls = recordRequests();
  let told = 0;
  const stop = client.onApiWrite(() => { told += 1; });
  try {
    for (const patch of [{ theme: "dark" }, { density: "comfortable" }, { pnl_colors: "red_up" }, { time_zone: "utc" }, { market_board_layout: "ladder" }, { hints_seen: "a,b" }, { screen_layouts: { opportunities: null } }]) {
      await client.api.saveMyPreferences(patch);
    }
    assert.equal(told, 0, "presentation writes do not reach the read cache");
    assert.equal(calls.length, 7);
    assert.ok(calls.every((call) => call === "PUT /api/me/preferences"), "each is one save and nothing else");
  } finally {
    stop();
  }
});

test("a preference that can change an answer is still a write", async () => {
  stubBrowser();
  recordRequests();
  let told = 0;
  const stop = client.onApiWrite(() => { told += 1; });
  try {
    for (const patch of [{ language: "zh-CN" }, { strip_price_move_pct: "5" }, { strip_focus_hubs: "TTF" }, { start_place: "market.board" }, { theme: "dark", strip_focus_hubs: "TTF" }]) {
      await client.api.saveMyPreferences(patch);
    }
    assert.equal(told, 5);
    assert.equal(client.isPresentationPatch({}), false, "an empty patch is not a presentation choice");
  } finally {
    stop();
  }
});

test("after choosing a theme every screen's kept answer is still fresh: nothing is read again", async () => {
  stubBrowser();
  recordRequests();
  const stop = client.onApiWrite(() => cache.invalidateReads());
  try {
    cache.clearReadCache();
    cache.setReadCacheScope("demo-trader");
    let reads = 0;
    const read = async () => { reads += 1; return { rows: [reads] }; };
    await cache.loadRead("/research/spreads/board", read);
    await cache.loadRead("/portfolio/position-ladder", read);
    assert.equal(reads, 2);

    await client.api.saveMyPreferences({ theme: "dark" });
    await cache.loadRead("/research/spreads/board", read);
    await cache.loadRead("/portfolio/position-ladder", read);
    assert.equal(reads, 2, "a screen shown again after the theme change reads nothing");
    assert.equal(cache.peekRead("/research/spreads/board").loading, false);
    assert.equal(cache.peekRead("/research/spreads/board").updating, false);

    // A write that can change an answer still refreshes it on the next view, the old answer kept.
    await client.api.saveMyPreferences({ strip_focus_hubs: "TTF" });
    await cache.loadRead("/research/spreads/board", read);
    assert.equal(reads, 3);
    assert.ok(cache.peekRead("/research/spreads/board").data, "the answer is replaced, never blanked");
  } finally {
    stop();
    cache.clearReadCache();
  }
});

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? sourceFiles(path) : /\.(ts|tsx)$/.test(name) ? [path] : [];
  });
}

test("a theme choice is setMode and one save: no read, no key, no remount hangs on it", () => {
  const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");
  const shell = read("../src/app/shell/AppShell.tsx");
  const body = /const chooseTheme = \(mode: ThemeMode\) => \{([\s\S]*?)\n  \};/.exec(shell)?.[1] ?? "";
  assert.ok(body.includes("theme.setMode(mode)") && body.includes('saveRemotePreference("theme", mode)'), "chooseTheme sets the mode and saves it");
  assert.equal(/\bapi\.|fetch|refresh|load|invalidate|navigation|resetKey|setReadCacheScope/.test(body), false, "and does nothing else");

  const store = read("../src/stores/theme.ts");
  assert.equal(/from "@\/(api|stores\/api|app\/data)|readCache/.test(store), false, "the theme store knows nothing of the API or the read cache");

  // Paths are shown relative to clients/web, whatever directory the checkout lives in.
  const webRoot = fileURLToPath(new URL("../", import.meta.url));

  // Nothing is keyed on the theme: a key on a mode would remount the screen below it.
  const offenders = sourceFiles(fileURLToPath(new URL("../src", import.meta.url)))
    .filter((path) => /\bkey=\{[^}]*\b(themeMode|theme\.mode|themeKey|theme)\b[^}]*\}/.test(readFileSync(path, "utf8")) && !path.endsWith("HeaderPreferencesMenu.tsx"))
    .map((path) => path.slice(webRoot.length));
  assert.deepEqual(offenders, [], "no component is keyed on the theme (the chart rebuilds its colours inside itself)");

  // Only the chart reads the theme to redraw; no screen subscribes to it for its data.
  const readers = sourceFiles(fileURLToPath(new URL("../src", import.meta.url)))
    .filter((path) => /useThemeStore/.test(readFileSync(path, "utf8")))
    .map((path) => path.slice(webRoot.length).replace(/\\/g, "/"))
    .sort();
  assert.deepEqual(readers, [
    "src/app/hooks/useAppController.ts",
    "src/app/preferences/remotePreferences.ts",
    "src/stores/theme.ts",
  ]);
});
