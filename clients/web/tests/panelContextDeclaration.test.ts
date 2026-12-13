/**
 * "One number, one place" in a panel window: each task declares which fields of the trader context
 * its page shows (or does not read), in the mode registry (`panelContext` on every task), and the
 * panel header prints only the rest. No task falls back to printing everything silently.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  CONTEXT_FIELDS,
  PRODUCT_MODES,
  modeLocationFor,
  panelContextFields,
  type ContextField,
} from "../src/app/navigation/modeNavigation.ts";
import { pageUsesTradingContext, workspacePageIds } from "../src/workspaceNavigation.ts";

const SRC = new URL("../src/", import.meta.url);
const read = (path: string) => readFileSync(new URL(path, SRC), "utf8");
const code = (source: string) => source.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");

const tasks = PRODUCT_MODES.flatMap((mode) => mode.tasks.map((task) => ({ mode: mode.id, task })));

test("every registered task declares its context, with real and non-overlapping fields", () => {
  assert.ok(tasks.length >= 20);
  for (const { mode, task } of tasks) {
    const name = `${mode}/${task.id}`;
    assert.ok(task.panelContext, `${name} has a panelContext declaration`);
    for (const field of [...task.panelContext.shows, ...task.panelContext.ignores]) {
      assert.ok(CONTEXT_FIELDS.includes(field), `${name}: ${field} is a context field`);
    }
    for (const field of task.panelContext.shows) {
      assert.equal(task.panelContext.ignores.includes(field), false, `${name}: ${field} is shown or ignored, not both`);
    }
  }
});

test("every page that uses the trading context resolves to declaring tasks, whatever its task", () => {
  const withContext = workspacePageIds.filter((page) => pageUsesTradingContext(page));
  assert.ok(withContext.length >= 7);
  for (const page of withContext) {
    const location = modeLocationFor(page);
    assert.ok(location, `${page} is in the registry`);
    assert.ok(location.task.panelContext, `${page} resolves to a task with a declaration`);
  }
  // Every (page, own task) the registry names resolves back to the task that declares it.
  for (const { task } of tasks) {
    assert.equal(modeLocationFor(task.page, task.pageTask)?.task.id, task.id, task.id);
  }
});

test("the fields each task's header prints: the audit of what each page shows itself", () => {
  const printed = Object.fromEntries(tasks.map(({ mode, task }) => [`${mode}/${task.id}`, panelContextFields(task.panelContext)]));
  const none: ContextField[] = [];
  const all: ContextField[] = ["gasDay", "product", "hub"];
  assert.deepEqual(printed, {
    // No context strip: the board reads no trading context (five hubs, today).
    "opportunities/board": none,
    "opportunities/auctions": none,
    "opportunities/netback": none,
    // Prices: gas day control, the tenor selector is the product, the hub picker is the hub.
    "opportunities/prices": none,
    // The map: the gas day control; a product does not apply to a map; the hub is the finder's.
    "opportunities/network": ["hub"],
    // Summary line with all three on the page.
    "opportunities/all": none,
    // Gas days: its own rolling days and a row per hub; no product.
    "operations/gasday": none,
    "operations/delivery": none,
    "operations/nominations": none,
    "operations/storage": none,
    // Cargoes: no hub or tenor filter; the gas day is not on the page.
    "operations/cargoes": ["gasDay"],
    "book/position": none,
    "book/limits": none,
    // Trades lists the live trades with their ETRM state and reads no trading context.
    "book/trades": none,
    // Deals and Contracts read the context and show none of it: the header carries all three.
    "book/close": all,
    "book/review": none,
    "contracts/contracts": all,
    "analysis/fundamentals": none,
    "analysis/spreads": none,
    "analysis/reports": none,
  });
});

test("a task prints all three fields only by saying so: no silent default that prints everything", () => {
  const printsAll = tasks.filter(({ task }) => panelContextFields(task.panelContext).length === CONTEXT_FIELDS.length);
  assert.deepEqual(printsAll.map(({ mode, task }) => `${mode}/${task.id}`), ["book/close", "contracts/contracts"]);
  const source = read("app/navigation/modeNavigation.ts");
  // The declaration is required by the type (a task that forgets it does not compile).
  assert.match(source, /readonly panelContext: PanelContextDeclaration;/);
  assert.match(source, /const CONTEXT_IN_HEADER: PanelContextDeclaration = \{ shows: NO_FIELDS, ignores: NO_FIELDS \};/);
});

test("the header renders only the remaining fields, and [data-context-*] is on the header only for those", () => {
  const header = code(read("components/PanelWindowHeader.tsx"));
  assert.match(header, /panelContextFields\(location\.task\.panelContext\)/);
  assert.match(header, /showGasDay: fields\.includes\("gasDay"\)/);
  assert.match(header, /showProduct: fields\.includes\("product"\)/);
  assert.match(header, /showHub: fields\.includes\("hub"\)/);
  assert.match(header, /const summary = fields\.length/, "no remaining field: no context text");
  assert.match(header, /data-context-gas-day=\{fields\.includes\("gasDay"\) \? context\.gasDay : undefined\}/);
  assert.match(header, /data-context-product=\{fields\.includes\("product"\)/);
  assert.match(header, /data-context-hub=\{fields\.includes\("hub"\)/);
  // No ad-hoc per-page branching in the header.
  assert.equal(/activeWorkspace === "/.test(header), false);
  assert.equal(/task\.id ===|page === "/.test(header), false);
});

test("a page with its own gas-day control leaves the gas day out of the header", () => {
  // Summary and control pages (Position, Deals tasks, Review, Prices, the map) carry
  // `data-context-gas-day` on their own control; the header must not add a second one.
  const withOwnControl = tasks.filter(({ task }) => task.panelContext.shows.includes("gasDay"));
  assert.ok(withOwnControl.length >= 8);
  for (const { task } of withOwnControl) {
    assert.equal(panelContextFields(task.panelContext).includes("gasDay"), false, task.id);
  }
});
