/**
 * The desk's Chinese terms (src/deskGlossaryZh.json) hold in every Chinese string the web
 * client shows: the zh locale and Chinese literals in the source. The server's Chinese strings
 * are checked against the same file by tests/contract/test_zh_glossary.py.
 */
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";

interface GlossaryTerm {
  en: string;
  zh: string;
  avoid: string[];
  why?: string;
}

const srcRoot = new URL("../src", import.meta.url).pathname;
const glossary = JSON.parse(readFileSync(join(srcRoot, "deskGlossaryZh.json"), "utf8")) as { terms: GlossaryTerm[] };
const zh = JSON.parse(readFileSync(join(srcRoot, "i18n/zh.json"), "utf8")) as Record<string, string>;

/**
 * Source files that recognise what a user types, so they accept the words a trader may write,
 * the avoided ones included; they never show them. Path -> the avoided words it may hold.
 */
const INPUT_RECOGNISERS: Record<string, string[]> = {
  "app/model/instrumentPicker.ts": ["亨利港", "亨利中心"],
  "app/answer/gasDay.ts": ["气日"],
  "app/answer/intent.ts": ["授信", "气化"],
  "app/answer/units.ts": ["撒姆"],
  "app/answer/cargoQuestion.ts": ["货船"],
};

const CJK = /[\u4e00-\u9fff]/;

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.tsx?$/.test(path) ? [path] : [];
  });
}

function avoided(text: string): string[] {
  return glossary.terms.flatMap((term) =>
    term.avoid.flatMap((pattern) => {
      const match = new RegExp(pattern, "u").exec(text);
      return match ? [`${match[0]} (say ${term.zh})`] : [];
    }),
  );
}

const RULE = "Chinese strings use the desk's terms in src/deskGlossaryZh.json (a trader reads 船货, 再气化, 燃气日, Henry Hub).";

test("the glossary's patterns are valid and catch what they name", () => {
  assert.ok(glossary.terms.length >= 10);
  assert.deepEqual(avoided("在途货物"), ["货物 (say 船货 / LNG 船货)"]);
  assert.deepEqual(avoided("LNG 船货与再气化"), []);
  assert.deepEqual(avoided("盈亏平衡价位"), []);
  assert.equal(avoided("气日 {{day}}").length, 1);
  assert.deepEqual(avoided("燃气日 {{day}}"), []);
  assert.equal(avoided("NBP 为便士/撒姆").length, 1);
  assert.equal(avoided("NBP 撇姆/日").length, 1);
  assert.deepEqual(avoided("NBP 为便士/色姆与色姆/日"), []);
});

test("every zh locale value uses the desk's terms", () => {
  const offenders = Object.entries(zh).flatMap(([key, value]) => avoided(value).map((found) => `${key}: ${found}`));
  assert.deepEqual(offenders, [], RULE);
});

test("Chinese literals in the web client's source use the desk's terms", () => {
  const offenders: string[] = [];
  for (const path of sources(srcRoot)) {
    const relative = path.slice(srcRoot.length + 1);
    const text = readFileSync(path, "utf8").replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:"'`\\])\/\/.*$/gm, "$1");
    if (!CJK.test(text)) continue;
    const allowed = INPUT_RECOGNISERS[relative] ?? [];
    for (const found of avoided(text)) {
      if (!allowed.some((word) => found.startsWith(`${word} `))) offenders.push(`${relative}: ${found}`);
    }
  }
  assert.deepEqual(offenders, [], RULE);
});
