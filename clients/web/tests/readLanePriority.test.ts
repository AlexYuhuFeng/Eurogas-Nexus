/**
 * A request the user just made goes first (client lanes, api/client.ts): measured on the demo, the
 * what-if answered 22 s after the click while the API itself answers in 1.4-3.6 s, because the POST
 * waited in the same lane queue as the page's background refreshes.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import test from "node:test";
import vm from "node:vm";

interface Call { url: string; method: string; resolve: () => void; signal?: AbortSignal }
let clock = 1_000_000;

function loadClient() {
  const source = readFileSync(new URL("../src/api/client.ts", import.meta.url), "utf8")
    .replace("import.meta.env.VITE_EUROGAS_API_BASE_URL", "undefined");
  const executable = stripTypeScriptTypes(source).replace(/^export\s+/gm, "");
  const calls: Call[] = [];
  class FakeDate extends Date { static override now() { return clock; } }
  const sandbox: Record<string, unknown> = {
    AbortController, URL, URLSearchParams, console, DOMException, setTimeout, clearTimeout, Date: FakeDate,
    localStorage: { getItem: () => null, removeItem: () => undefined, setItem: () => undefined },
    window: { location: { origin: "https://example.test" } },
    fetch: (url: string, init: RequestInit = {}) => new Promise((resolve, reject) => {
      const call: Call = { url, method: init.method ?? "GET", signal: init.signal ?? undefined, resolve: () => resolve({
        ok: true, status: 200, statusText: "OK", headers: { get: () => "application/json" },
        text: async () => '{"data":[],"meta":{}}',
      }) };
      init.signal?.addEventListener("abort", () => reject(Object.assign(new Error("aborted"), { name: "AbortError" })));
      calls.push(call);
    }),
  };
  vm.runInNewContext(
    `${executable}\nglobalThis.__c = { acquireReadLane, MAX_READS_IN_FLIGHT, BACKGROUND_LANES, BACKGROUND_PROMOTION_MS, api, asUser };`,
    sandbox,
    { filename: "client.ts" },
  );
  return { ...(sandbox.__c as {
    acquireReadLane: (s?: AbortSignal, p?: "user" | "background") => Promise<() => void>;
    MAX_READS_IN_FLIGHT: number; BACKGROUND_LANES: number; BACKGROUND_PROMOTION_MS: number;
    api: Record<string, (...a: unknown[]) => Promise<unknown>>;
    asUser: <T>(f: () => T) => T;
  }), calls };
}

const tick = () => new Promise((resolve) => setTimeout(resolve, 5));

test("the what-if POST leaves at once beside a full house of distinct background reads", async () => {
  const c = loadClient();
  for (let i = 0; i < 12; i += 1) void c.api.news!({ limit: i + 1 }).catch(() => undefined);
  await tick();
  assert.equal(c.calls.length, c.BACKGROUND_LANES);
  void c.api.wholeBookWhatIf!({ changes: [], limits: {} });
  await tick();
  const post = c.calls.filter((call) => call.method === "POST");
  assert.equal(post.length, 1, "the user's POST is in flight beside the four background reads");
});

test("queued user reads leave before queued background reads", async () => {
  const c = loadClient();
  const order: string[] = [];
  const held = await Promise.all(Array.from({ length: c.BACKGROUND_LANES }, () => c.acquireReadLane(undefined, "background")));
  const userHeld = await c.acquireReadLane(undefined, "user");
  void c.acquireReadLane(undefined, "background").then((r) => { order.push("bg1"); r(); });
  void c.acquireReadLane(undefined, "background").then((r) => { order.push("bg2"); r(); });
  void c.acquireReadLane(undefined, "user").then((r) => { order.push("user"); r(); });
  await tick();
  assert.deepEqual(order, []);
  userHeld();
  await tick();
  assert.deepEqual(order.slice(0, 1), ["user"], "the user read overtook two earlier background reads");
  for (const r of held) r();
  await tick();
  assert.deepEqual(order, ["user", "bg1", "bg2"]);
});

test("background reads never hold the reserved lane", async () => {
  const c = loadClient();
  const held = await Promise.all(Array.from({ length: c.BACKGROUND_LANES }, () => c.acquireReadLane(undefined, "background")));
  let granted = false;
  void c.acquireReadLane(undefined, "background").then(() => { granted = true; });
  await tick();
  assert.equal(granted, false);
  const user = await c.acquireReadLane(undefined, "user");
  user();
  for (const r of held) r();
});

test("a background read that waited long is not starved by a stream of user reads", async () => {
  const c = loadClient();
  const held = await Promise.all(Array.from({ length: c.MAX_READS_IN_FLIGHT }, (_, i) => c.acquireReadLane(undefined, i === 0 ? "user" : "background")));
  const order: string[] = [];
  const queued: Array<() => void> = [];
  void c.acquireReadLane(undefined, "background").then((r) => { order.push("bg"); queued.push(r); });
  clock += c.BACKGROUND_PROMOTION_MS + 1;
  for (let i = 0; i < 3; i += 1) void c.acquireReadLane(undefined, "user").then((r) => { order.push(`user${i}`); queued.push(r); });
  held[0]!();
  await tick();
  held[1]!();
  await tick();
  assert.deepEqual(order.slice(0, 2).sort(), ["bg", "user0"], "within two freed lanes the aged background read is granted");
  for (const r of [...held.slice(2), ...queued]) r();
});

test("identical reads queued or in flight share one request; a user join promotes a queued one", async () => {
  const c = loadClient();
  for (let i = 0; i < c.BACKGROUND_LANES; i += 1) void c.api.news!({ limit: i + 1 }).catch(() => undefined);
  const first = c.api.fxRates!();
  const second = c.api.fxRates!();
  await tick();
  assert.equal(c.calls.filter((call) => call.url.includes("fx")).length, 0, "queued behind the background lanes");
  void c.asUser(() => c.api.fxRates!());
  await tick();
  const fx = c.calls.filter((call) => call.url.includes("fx"));
  assert.equal(fx.length, 1, "one request for three askers, sent on the reserved lane");
  fx[0]!.resolve();
  await Promise.all([first, second]);
});

test("one follower aborting does not abort the shared request; the last one does", async () => {
  const c = loadClient();
  const a = new AbortController();
  const b = new AbortController();
  const pa = c.api.fxRates!({ signal: a.signal });
  const pb = c.api.fxRates!({ signal: b.signal });
  await tick();
  a.abort();
  await assert.rejects(pa, (e: unknown) => (e as { name?: string }).name === "AbortError");
  assert.equal(c.calls[0]!.signal!.aborted, false);
  c.calls[0]!.resolve();
  await pb;
  const x = new AbortController();
  const px = c.api.fxRates!({ signal: x.signal });
  await tick();
  x.abort();
  await assert.rejects(px);
  assert.equal(c.calls[1]!.signal!.aborted, true);
});
