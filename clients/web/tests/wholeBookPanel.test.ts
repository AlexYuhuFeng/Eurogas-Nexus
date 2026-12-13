/**
 * The whole-book plan is shown on Gas days: a page mounts it at every width, every style class
 * its pieces use is defined, and every string they name exists in both languages. It was once
 * left in the tree with no page showing it, on styles and strings a removed page had owned.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const read = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");
const PIECES = ["WholeBookPanel", "WholeBookSteps", "WholeBookWhatIf", "WholeBookBilateral"].map((name) => read(`../src/components/operations/${name}.tsx`));

test("Gas days shows the plan at every width, above the flows on a desktop", () => {
  const screen = read("../src/components/operations/OperationsScreen.tsx");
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

test("what shows first is what to do now, with the proof line; the whole plan is one step away", () => {
  const panel = PIECES[0];
  const now = panel.indexOf("<Now now={plan.now}");
  const proof = panel.indexOf('data-whole-book="proof"');
  const whole = panel.indexOf('<details data-whole-book="whole-plan">');
  assert.ok(now > 0 && proof > now && whole > proof);
  // Nothing here trades, books or nominates: the pieces only read.
  for (const source of PIECES) assert.doesNotMatch(source, /api\.(submit|send|nominate|book|record)/i);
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
