import assert from "node:assert/strict";
import test from "node:test";

import { readFileSync } from "node:fs";

import {
  runWarmUp,
  startWarmUp,
  stopWarmUp,
  WARM_UP_REPEAT_MS,
  warmUpRanRecently,
  warmUpStepsFor,
  type WarmUpMemory,
  type WarmUpStep,
} from "../src/app/data/warmUp.ts";

// After sign-in the heavy reads of the user's tabs are asked for one at a time while idle, so the
// server's warm views hold them when a tab is first opened (application/warm_views.py).

const noWait = async () => undefined;

function steps(log: string[], fail = new Set<string>()): WarmUpStep[] {
  const step = (id: string, permissions: string[]): WarmUpStep => ({
    id,
    permissions,
    read: async () => {
      log.push(`start:${id}`);
      await new Promise((resolve) => setTimeout(resolve, 1));
      log.push(`end:${id}`);
      if (fail.has(id)) throw new Error("500");
    },
  });
  return [step("today", ["market.read"]), step("ladder", ["portfolio.read"]), step("any", [])];
}

test("only the reads of tasks the identity can use are asked for", () => {
  const all = steps([]);
  assert.deepEqual(warmUpStepsFor(["market.read"], all).map((s) => s.id), ["today", "any"]);
  assert.deepEqual(warmUpStepsFor(["portfolio.read", "market.read"], all).map((s) => s.id), ["today", "ladder", "any"]);
  assert.deepEqual(warmUpStepsFor(undefined, all).map((s) => s.id), ["any"]);
});

test("reads run one at a time, in order, and a failure is skipped", async () => {
  const log: string[] = [];
  const answered = await runWarmUp(steps(log, new Set(["today"])), new AbortController().signal, noWait);
  assert.equal(answered, 2);
  assert.deepEqual(log, ["start:today", "end:today", "start:ladder", "end:ladder", "start:any", "end:any"]);
});

test("an abort (sign-out) stops before the next read", async () => {
  const log: string[] = [];
  const controller = new AbortController();
  const idle = async () => {
    if (log.length >= 2) controller.abort();
  };
  await runWarmUp(steps(log), controller.signal, idle);
  assert.deepEqual(log, ["start:today", "end:today"]);
});

test("once per principal; another principal stops the first one's run", async () => {
  const log: string[] = [];
  let release: () => void = () => undefined;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const first = startWarmUp("alice", ["market.read"], steps(log), () => gate, null);
  assert.ok(first);
  assert.equal(startWarmUp("alice", ["market.read"], steps(log), noWait, null), null);
  const second = startWarmUp("bob", ["portfolio.read"], steps(log), noWait, null);
  release();
  assert.equal(await first, 0); // alice's run was stopped before it read anything
  assert.equal(await second, 2); // bob: ladder and any
  assert.ok(!log.includes("start:today"));
  stopWarmUp();
  assert.equal(startWarmUp(null, [], steps(log), noWait, null), null);
});

function memory(): WarmUpMemory & { items: Map<string, string> } {
  const items = new Map<string, string>();
  return { items, getItem: (key) => items.get(key) ?? null, setItem: (key, value) => void items.set(key, value) };
}

test("a page load within half an hour of the last warm-up in this browser does not run it again", async () => {
  // Every cold load is a new page: the run used to repeat its eighteen heavy reads on each one,
  // beside the reads of the page the user had just opened.
  const kept = memory();
  const t0 = Date.parse("2026-12-14T09:00:00Z");
  const log: string[] = [];
  const first = startWarmUp("carol", ["market.read"], steps(log), noWait, kept, t0);
  assert.ok(first);
  assert.equal(await first, 2);
  stopWarmUp(); // the next page load: a new module, nothing running
  assert.equal(startWarmUp("carol", ["market.read"], steps(log), noWait, kept, t0 + 5 * 60_000), null);
  assert.equal(warmUpRanRecently("carol", kept, t0 + WARM_UP_REPEAT_MS - 1), true);
  assert.equal(warmUpRanRecently("dave", kept, t0 + 1), false, "per principal");
  const later = startWarmUp("carol", ["market.read"], steps(log), noWait, kept, t0 + WARM_UP_REPEAT_MS);
  assert.ok(later, "after the repeat interval it runs again");
  await later;
  stopWarmUp();
  // A storage that refuses: every load runs it, as before.
  const refusing: WarmUpMemory = { getItem: () => { throw new Error("denied"); }, setItem: () => { throw new Error("denied"); } };
  const again = startWarmUp("erin", [], steps([]), noWait, refusing, t0);
  assert.ok(again);
  await again;
  stopWarmUp();
});

test("the warm-up does not read Today (the landing reads do, first) and waits for the page's prices", () => {
  const src = readFileSync(new URL("../src/app/data/warmUpSteps.ts", import.meta.url), "utf8");
  assert.doesNotMatch(src, /api\.deskToday\(/);
  const controller = readFileSync(new URL("../src/app/hooks/useAppController.ts", import.meta.url), "utf8");
  assert.match(controller, /useApiStore\.getState\(\)\.marketReadStartedAtMs === null/);
  assert.match(controller, /WARM_UP_MARKET_WAIT_MS/);
});
