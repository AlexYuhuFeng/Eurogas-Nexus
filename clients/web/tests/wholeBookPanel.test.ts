/**
 * The whole-book plan is shown on Gas days: a page mounts it at every width, every style class
 * its pieces use is defined, and every string they name exists in both languages. It was once
 * left in the tree with no page showing it, on styles and strings a removed page had owned.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { readOperationsScreenSource } from "./support/webSource.ts";

const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");
const PIECES = ["WholeBookPanel", "WholeBookSteps", "WholeBookWhatIf", "WholeBookBilateral"].map((name) => read(`../src/components/operations/${name}.tsx`));

test("Gas days shows the plan at every width, above the flows on a desktop", () => {
  const screen = readOperationsScreenSource();
  assert.match(screen, /const planPanel = <WholeBookPanel t=\{t\} language=\{i18n\.language\} nowMs=\{nowMs\} \/>/);
  const from = screen.indexOf('{layout === "phone" ? (');
  const layouts = screen.slice(from, screen.indexOf("<Drawer\n", from));
  const [phone, tablet, desktop] = layouts.split(/\) : layout === "tablet" \? \(|\) : \(/);
  for (const branch of [phone, tablet, desktop]) assert.equal(branch.split("{planPanel}").length - 1, 1);
  assert.match(desktop, /<div className="ops-main">\s*\{planPanel\}\s*\{flowsPanel\}/);
  // The narrow layouts place it by a grid area the stylesheet names.
  const css = read("../src/components/operations/operations.css");
  assert.match(css, /\.ops-screen > \.ops-plan \{\s*grid-area: plan;/);
  assert.equal(css.split('"plan plan"').length - 1, 1);
  assert.match(css, /"balance"\s*"plan"\s*"deadlines"/);
});

test("the plan reads verdict, what caps it, what to do now, what it leaves open, then the detail on demand", () => {
  const panel = PIECES[0];
  const at = (needle: string) => panel.indexOf(needle);
  const order = ["<VerdictBlock", 'metaHook="proof"', "<Blockers", "<Now now={plan.now}", "<Exceptions best={best}", "<Hedges hedges={plan.hedges}", '<details className="wb-group" data-whole-book="whole-plan">', "<WholeBookWhatIf", "<Assumptions"];
  for (const needle of order) assert.ok(at(needle) > 0, needle);
  for (let index = 1; index < order.length; index += 1) assert.ok(at(order[index]) > at(order[index - 1]), `${order[index - 1]} before ${order[index]}`);
  // The simulated mark stays with the plan's time; the result is one box that fits any width.
  assert.match(panel, /plan\.simulated \? ` · \$\{t\("wholebook\.simulated"\)\}`/);
  assert.match(panel, /<ResultBox hook="plan">/);
  // Nothing here trades, books or nominates: the pieces only read.
  for (const source of PIECES) assert.doesNotMatch(source, /api\.(submit|send|nominate|book|record)/i);
});

test("the what-if answer keeps the same order, before and after first, the simulated mark beside its time", () => {
  const whatIf = PIECES[2];
  const from = whatIf.indexOf("export function WhatIfAnswer(");
  const answer = whatIf.slice(from, whatIf.indexOf("export function WholeBookWhatIf(", from));
  const order = ["<VerdictBlock", "<Blockers", "<ChangedSteps", "<CargoDays", "<Exceptions", "<Hedges", "<Assumptions"];
  for (let index = 1; index < order.length; index += 1) assert.ok(answer.indexOf(order[index]) > answer.indexOf(order[index - 1]), `${order[index - 1]} before ${order[index]}`);
  assert.match(answer, /wholebook\.whatif\.before_after/);
  assert.match(answer, /plan\.simulated \? t\("wholebook\.simulated"\)/);
  assert.match(answer, /<ResultBox hook="what-if-answer" live>/);
});

test("the result fits its box: a container that drops columns by container query, never by the viewport", () => {
  const sheet = read("../src/components/operations/whole-book.css");
  assert.match(sheet, /\.wb-result \{[^}]*container: wb \/ inline-size;[^}]*min-width: 0;/);
  assert.match(sheet, /@container wb \(max-width: [0-9.]+rem\) \{\s*\.wb-table \.wb-p3 \{\s*display: none;/);
  assert.match(sheet, /@container wb \(max-width: [0-9.]+rem\) \{\s*\.wb-table \.wb-p2 \{\s*display: none;/);
  assert.doesNotMatch(sheet, /@media \((max|min)-width/, "the box decides, not the screen");
  assert.match(sheet, /\.wb-scroll \{[^}]*overflow-x: auto;/);
  const cargo = read("../src/components/CargoAnswer.css");
  assert.match(cargo, /\.cargo-answer-whatif \{[^}]*min-width: 0;/);
});

test("every plan style class is defined, and none is left from the removed page", () => {
  const sheets = read("../src/components/operations/whole-book.css");
  assert.match(read("../src/styles/design-system.css"), /@import url\("\.\.\/components\/operations\/whole-book\.css"\);/);
  const used = new Set<string>();
  for (const source of PIECES) {
    for (const found of source.matchAll(/className="([^"]+)"/g)) for (const name of found[1].split(/\s+/)) used.add(name);
  }
  const own = [...used].filter((name) => name.startsWith("wb-"));
  assert.ok(own.length >= 10);
  for (const name of own) assert.match(sheets, new RegExp(`\\.${name}\\b`), name);
  for (const name of used) assert.doesNotMatch(name, /^(recon-|today-|gasday-)/);
});

test("every string the plan names exists in English and Chinese", () => {
  const en = JSON.parse(read("../src/i18n/en.json")) as Record<string, string>;
  const zh = JSON.parse(read("../src/i18n/zh.json")) as Record<string, string>;
  const has = (table: Record<string, string>, key: string) => key in table || (`${key}_one` in table && `${key}_other` in table) || `${key}_other` in table;
  let literal = 0;
  for (const source of PIECES) {
    for (const found of source.matchAll(/["'`]((?:wholebook|today|ops)\.[A-Za-z0-9_.]*)(\$\{)?/g)) {
      const [, key, open] = found;
      if (open || key.endsWith(".")) {
        // A key built from a value: at least one string under the prefix, in both languages.
        for (const table of [en, zh]) assert.ok(Object.keys(table).some((name) => name.startsWith(key)), key);
      } else {
        literal += 1;
        for (const table of [en, zh]) assert.ok(has(table, key), key);
      }
    }
  }
  assert.ok(literal > 80);
  for (const basis of ["assumption", "held", "calendar"]) for (const table of [en, zh]) assert.ok(`wholebook.deadline_basis.${basis}` in table);
});
