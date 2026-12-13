/**
 * The shared live-stream worker carries the stream only on the default transport: the worker's
 * EventSource is cookie-only at `/api`, so a deployment API token (an Authorization header) or
 * another API base must read through the page's own `openEventStream`.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import test from "node:test";
import vm from "node:vm";

/** The client's predicate, loaded from its source as readLanes.test.ts loads the read lanes. */
function loadPredicate(): (apiBase: string, apiToken: string) => boolean {
  const source = readFileSync(new URL("../src/api/client.ts", import.meta.url), "utf8")
    .replace("import.meta.env.VITE_EUROGAS_API_BASE_URL", "undefined");
  const executable = stripTypeScriptTypes(source).replace(/^export\s+/gm, "");
  const sandbox: Record<string, unknown> = {
    AbortController, URL, URLSearchParams, console, DOMException, setTimeout, clearTimeout,
    localStorage: { getItem: () => null, removeItem: () => undefined, setItem: () => undefined },
    window: { location: { origin: "https://example.test" } },
  };
  vm.runInNewContext(`${executable}\nglobalThis.__allowed = sharedLiveStreamAllowed;`, sandbox, { filename: "client.ts" });
  return sandbox.__allowed as ReturnType<typeof loadPredicate>;
}

const sharedLiveStreamAllowed = loadPredicate();

test("the default same-origin /api base without a token may use the shared worker", () => {
  assert.equal(sharedLiveStreamAllowed("/api", ""), true);
  assert.equal(sharedLiveStreamAllowed("/api", "   "), true);
});

test("a deployment API token keeps the stream on the header transport", () => {
  assert.equal(sharedLiveStreamAllowed("/api", "deploy-token"), false);
});

test("another API base keeps the stream on the page's own transport", () => {
  assert.equal(sharedLiveStreamAllowed("https://backend.example.com/api", ""), false);
  assert.equal(sharedLiveStreamAllowed("http://127.0.0.1:8000/api", ""), false);
  assert.equal(sharedLiveStreamAllowed("https://backend.example.com/api", "t"), false);
});

test("liveStream tries the worker only when the transport allows it, else openEventStream", () => {
  const source = readFileSync(new URL("../src/app/data/liveStream.ts", import.meta.url), "utf8");
  const worker = source.slice(source.indexOf("function openSharedWorkerStream"));
  assert.ok(worker.indexOf("canUseSharedLiveStream()") > worker.indexOf("opener !== openEventStream"));
  assert.ok(worker.indexOf("canUseSharedLiveStream()") < worker.indexOf("new globalThis.SharedWorker"));
  assert.match(source, /openSharedWorkerStream\(topicsParam, eventHandlers, statusHandler\) \?\?\s*\n\s*opener\(`\/stream\/live\?/);
});

/** Run the worker against a fake EventSource and return what it broadcast to one port. */
function runWorker(script: (source: { onopen: () => void; onerror: () => void; readyState: number }) => void) {
  const posted: Array<{ kind: string; status?: string }> = [];
  const sources: Array<{ onopen: () => void; onerror: () => void; readyState: number }> = [];
  class FakeEventSource {
    static CLOSED = 2;
    readyState = 0;
    onopen: () => void = () => undefined;
    onerror: () => void = () => undefined;
    constructor() { sources.push(this); }
    addEventListener() {}
    close() { this.readyState = 2; }
  }
  const sandbox: Record<string, unknown> = {
    EventSource: FakeEventSource, URLSearchParams, setTimeout, clearTimeout,
  };
  sandbox.self = sandbox;
  const code = readFileSync(new URL("../public/live-stream-worker.js", import.meta.url), "utf8");
  vm.runInNewContext(code, sandbox, { filename: "live-stream-worker.js" });
  const port: Record<string, unknown> = { postMessage: (m: { kind: string }) => posted.push(m), start() {} };
  (sandbox.onconnect as (e: unknown) => void)({ ports: [port] });
  (port.onmessage as (e: unknown) => void)({ data: { kind: "configure", enabled: true, active: true, basePath: "/api", topics: "quotes" } });
  script(sources[0]);
  return posted.filter((m) => m.kind === "status").map((m) => m.status);
}

test("the worker reports a stream refused before it opened as refused, like openEventStream", () => {
  assert.deepEqual(runWorker((es) => { es.readyState = 2; es.onerror(); }), ["refused"]);
});

test("the worker reports a dropped open stream, or a reconnecting one, as error", () => {
  assert.deepEqual(runWorker((es) => { es.onopen(); es.readyState = 2; es.onerror(); }), ["open", "error"]);
  assert.deepEqual(runWorker((es) => { es.readyState = 0; es.onerror(); }), ["error"]);
});
