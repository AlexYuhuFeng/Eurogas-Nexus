/**
 * Static audit: what the client attaches it also detaches (the demo counted +120 event
 * listeners after six screen switches, 15 Dec 2026).
 *
 * For every source file: each `addEventListener("<type>"` has a `removeEventListener("<type>"`,
 * each `setInterval(` a `clearInterval(`, and each observer it creates a `disconnect()` or an
 * `unobserve(`. The exceptions are attached once per tab at module level, or to an element that
 * goes with its owner, and are named here with the reason; a new one fails until it detaches or
 * is named.
 */
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const SRC = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "src");

/** `file: what` attached once and kept on purpose. */
const ONCE_PER_TAB: Record<string, string> = {
  "app/data/connection.ts": "online/offline and the 1 s connection clock: startConnectionWatch runs once per tab",
  "app/pwa/serviceWorker.ts": "the service worker's registration listeners and update check: once per tab",
  "components/ui/Drawer.tsx": "focusin: one module-level listener for every drawer",
  "components/mapScene/useBookOpportunityLayers.ts": "click on a marker's own element: removed with the marker",
  "app/data/landingPrefetch.ts": "abort: removed on both paths (counted twice)",
};

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = path.join(dir, name);
    if (statSync(full).isDirectory()) return name === "stories" ? [] : files(full);
    return /\.(ts|tsx)$/.test(name) ? [full] : [];
  });
}

function counts(source: string, pattern: RegExp): Map<string, number> {
  const out = new Map<string, number>();
  for (const match of source.matchAll(pattern)) out.set(match[1] ?? "", (out.get(match[1] ?? "") ?? 0) + 1);
  return out;
}

test("every listener, interval and observer a file attaches, it detaches (or it is named here)", () => {
  const unbalanced: string[] = [];
  for (const file of files(SRC)) {
    const rel = path.relative(SRC, file).replace(/\\/g, "/");
    if (ONCE_PER_TAB[rel]) continue;
    const source = readFileSync(file, "utf8");
    const added = counts(source, /addEventListener\("([\w.]+)"/g);
    const removed = counts(source, /removeEventListener\("([\w.]+)"/g);
    for (const [type, count] of added) {
      if ((removed.get(type) ?? 0) < count) unbalanced.push(`${rel}: addEventListener("${type}") x${count}, removed x${removed.get(type) ?? 0}`);
    }
    const intervals = (source.match(/setInterval\(/g) ?? []).length;
    const cleared = (source.match(/clearInterval\(/g) ?? []).length;
    if (intervals > cleared) unbalanced.push(`${rel}: setInterval x${intervals}, clearInterval x${cleared}`);
    const observers = (source.match(/new (Resize|Mutation|Intersection)Observer\(/g) ?? []).length;
    const released = (source.match(/\.(disconnect|unobserve)\(/g) ?? []).length;
    if (observers > released) unbalanced.push(`${rel}: ${observers} observers, ${released} disconnects`);
  }
  assert.deepEqual(unbalanced, [], `attached without a matching detach:\n${unbalanced.join("\n")}`);
});

test("the named exceptions still exist (a stale exception hides nothing)", () => {
  for (const rel of Object.keys(ONCE_PER_TAB)) {
    const source = readFileSync(path.join(SRC, rel), "utf8");
    assert.ok(/addEventListener\(|setInterval\(/.test(source), `${rel} no longer attaches anything: drop its exception`);
  }
});
