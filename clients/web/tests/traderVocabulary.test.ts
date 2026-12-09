/**
 * Trader vocabulary: a netback or target-margin price is a reference for the desk, never a
 * limit or an instruction. No locale string or user-visible literal may call a figure a
 * "maximum bid" or a "recommended trade/hedge" (and the same in Chinese).
 */
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";

const BANNED_EN =
  /\bmax(?:imum)?\.?\s+(?:[A-Z]{2,4}\s+)?bids?\b|\bbid\s+at\s+most\b|\bbid\s+up\s+to\b|\brecommended\s+(?:bids?|trades?|hedges?)\b/i;
// 交易台 is the desk: 建议交易台… ("the desk should…") is not a recommended trade.
const BANNED_ZH = /最高出价|出价上限|出价不超过|最多出价|建议出价|推荐出价|建议交易(?!台)|推荐交易(?!台)|建议对冲|推荐对冲|建议套保|推荐套保/;

const RULE =
  "A target-margin or netback price is a reference for the desk, never a limit or a trade recommendation: say 'price at target margin', not 'maximum bid' or 'recommended trade'.";

const srcRoot = new URL("../src", import.meta.url).pathname;

function files(dir: string, suffixes: string[]): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return files(path, suffixes);
    return suffixes.some((suffix) => path.endsWith(suffix)) ? [path] : [];
  });
}

function flatten(value: unknown, prefix = ""): Array<[string, string]> {
  if (typeof value === "string") return [[prefix, value]];
  if (value && typeof value === "object") {
    return Object.entries(value).flatMap(([key, inner]) => flatten(inner, prefix ? `${prefix}.${key}` : key));
  }
  return [];
}

/** Source text without comments: what is left can reach the screen (strings, JSX text). */
function withoutComments(text: string): string {
  return text.replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[^:"'`\\])\/\/.*$/gm, "$1");
}

function vocabularyViolations(text: string): string[] {
  const found: string[] = [];
  const en = text.match(BANNED_EN);
  if (en) found.push(en[0]);
  const zh = text.match(BANNED_ZH);
  if (zh) found.push(zh[0]);
  return found;
}

test("the banned phrases are recognised", () => {
  assert.deepEqual(vocabularyViolations("Maximum DES bid"), ["Maximum DES bid"]);
  assert.deepEqual(vocabularyViolations("Recommended hedge: sell 20 MW"), ["Recommended hedge"]);
  assert.deepEqual(vocabularyViolations("DES 最高出价"), ["最高出价"]);
  assert.deepEqual(vocabularyViolations("Price at target margin"), []);
  assert.deepEqual(vocabularyViolations("max_bid_quoted"), []);
  assert.deepEqual(vocabularyViolations("建议交易：买入 20 MW"), ["建议交易"]);
  assert.deepEqual(vocabularyViolations("推荐交易 TTF 一月"), ["推荐交易"]);
  assert.deepEqual(vocabularyViolations("建议交易台复核该价位"), []);
  assert.deepEqual(vocabularyViolations("推荐交易台使用目标利润价位"), []);
});

test("no locale string calls a reference price a limit or a recommendation", () => {
  const offenders: string[] = [];
  for (const path of files(join(srcRoot, "i18n"), [".json"])) {
    for (const [key, value] of flatten(JSON.parse(readFileSync(path, "utf8")))) {
      const found = vocabularyViolations(value);
      if (found.length) offenders.push(`${path.slice(srcRoot.length + 1)} ${key}: ${found.join(", ")}`);
    }
  }
  assert.deepEqual(offenders, [], RULE);
});

test("no user-visible literal in the web client calls a reference price a limit or a recommendation", () => {
  const offenders: string[] = [];
  for (const path of files(srcRoot, [".ts", ".tsx"])) {
    const found = vocabularyViolations(withoutComments(readFileSync(path, "utf8")));
    if (found.length) offenders.push(`${path.slice(srcRoot.length + 1)}: ${found.join(", ")}`);
  }
  assert.deepEqual(offenders, [], RULE);
});
