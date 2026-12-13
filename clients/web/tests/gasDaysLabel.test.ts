/**
 * The page the code calls `operations/gasday` is named "Gas days" (the owner's 3 Dec choice), in
 * English and Simplified Chinese, wherever it names itself. Identifiers, routes and task ids stay.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { PRODUCT_MODES } from "../src/app/navigation/modeNavigation.ts";

const en = JSON.parse(readFileSync(new URL("../src/i18n/en.json", import.meta.url), "utf8")) as Record<string, string>;
const zh = JSON.parse(readFileSync(new URL("../src/i18n/zh.json", import.meta.url), "utf8")) as Record<string, string>;

test("the tab and the page's own title are Gas days / 燃气日", () => {
  const task = PRODUCT_MODES.find((mode) => mode.id === "operations")?.tasks.find((item) => item.id === "gasday");
  assert.ok(task, "the task id is unchanged");
  assert.equal(task.labelKey, "nav.area.operations.gasday");
  assert.equal(task.pageTask, "operations");
  assert.equal(en["nav.area.operations.gasday"], "Gas days");
  assert.equal(en["ops.flows.title"], "Gas days");
  assert.equal(zh["nav.area.operations.gasday"], "燃气日");
  assert.equal(zh["ops.flows.title"], "燃气日");
});

test("no copy still calls the page Flows by day", () => {
  for (const [key, value] of Object.entries(en)) assert.doesNotMatch(value, /flows by day/i, key);
  for (const [key, value] of Object.entries(zh)) assert.doesNotMatch(value, /按日实物流/, key);
});

test("the sibling labels that read alike stay what they are", () => {
  assert.equal(en["balance.days"], "Gas days", "the Delivery balance's days field is untouched");
  // Today ('My gas day') was retired on main: Gas days is the one page of that name.
  assert.equal(en["today.row.gas_day"], undefined);
});
