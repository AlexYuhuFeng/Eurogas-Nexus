/**
 * The first-run setup question is asked once per browser session per signed-in person
 * (`GET /api/setup` is on the administration request budget; a complete setup used to be asked
 * again on every page load).
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { SETUP_ASKED_KEY, recordSetupAsked, setupAskedFor } from "../src/app/model/setupAsked.ts";

function session() {
  const data = new Map<string, string>();
  return { data, getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => void data.set(k, v) };
}

test("one read per session per person; another person asks again", () => {
  const store = session();
  assert.equal(setupAskedFor(store, "admin-a"), false);
  recordSetupAsked(store, "admin-a");
  assert.equal(setupAskedFor(store, "admin-a"), true, "no second read on the next page load");
  assert.equal(setupAskedFor(store, "admin-b"), false, "a different administrator on the same tab asks again");
  recordSetupAsked(store, "admin-b");
  assert.equal(setupAskedFor(store, "admin-a"), false);
  assert.equal(store.data.get(SETUP_ASKED_KEY), "admin-b");
});

test("nothing is recorded without a person or without storage, and a throwing store is tolerated", () => {
  const store = session();
  recordSetupAsked(store, "");
  assert.equal(store.data.size, 0);
  assert.equal(setupAskedFor(store, ""), false);
  assert.equal(setupAskedFor(null, "a"), false);
  const broken = { getItem: () => { throw new Error("denied"); }, setItem: () => { throw new Error("denied"); } };
  assert.equal(setupAskedFor(broken, "a"), false);
  assert.doesNotThrow(() => recordSetupAsked(broken, "a"));
});

test("the gate records only after a successful answer, keeps the reopen path and the shown flag", () => {
  const gate = readFileSync(new URL("../src/components/FirstRunSetup.tsx", import.meta.url), "utf8");
  assert.match(gate, /if \(!shown && !setupAskedFor\(store, principalId\)\) \{\s*api\.setup\(\)\.then\(\(response\) => \{\s*recordSetupAsked\(store, principalId\);/);
  assert.match(gate, /\}\)\.catch\(\(\) => undefined\);/, "a failed read records nothing");
  assert.match(gate, /addEventListener\(OPEN_SETUP_EVENT, reopen\)/);
  assert.match(gate, /sessionStorage\.setItem\(SHOWN_KEY, "1"\)/);
  assert.match(gate, /\[isAdmin, principalId\]\);/, "a change of person re-runs the check");
});
