/** The map key starts open, closed on a narrow panel, and remembers the user's choice. */
import assert from "node:assert/strict";
import test from "node:test";
import { MAP_KEY_STORAGE, mapKeyStartsOpen, readMapKeyChoice, writeMapKeyChoice } from "../src/app/mapKeyPreference.ts";

const store = () => {
  const data = new Map<string, string>();
  return { getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => void data.set(k, v) };
};

test("open by default on a wide panel, closed on a narrow one", () => {
  assert.equal(mapKeyStartsOpen(null, 1100), true);
  assert.equal(mapKeyStartsOpen(null, 420), false);
});

test("the user's stored choice wins on any width", () => {
  const s = store();
  writeMapKeyChoice(s, "closed");
  assert.equal(readMapKeyChoice(s), "closed");
  assert.equal(mapKeyStartsOpen(readMapKeyChoice(s), 1400), false);
  writeMapKeyChoice(s, "open");
  assert.equal(mapKeyStartsOpen(readMapKeyChoice(s), 300), true);
  assert.equal(MAP_KEY_STORAGE, "egn.map.key");
});

test("a junk or unavailable store means no choice", () => {
  assert.equal(readMapKeyChoice({ getItem: () => "maybe" }), null);
  assert.equal(readMapKeyChoice({ getItem: () => { throw new Error("denied"); } }), null);
  assert.equal(readMapKeyChoice(null), null);
});
