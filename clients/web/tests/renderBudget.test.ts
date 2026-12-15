/**
 * Render budget: a live quote tick, an alert poll or a job poll must not re-render the shell.
 *
 * Why this is a test: the root controller used to subscribe to the whole API store and hand it
 * down, so every tick re-rendered the shell, the top bar and the mounted workspace (UX_REFERENCE
 * "Trader-first presentation": prices first, a calm frame). The rule that keeps it fixed:
 *
 * - the root controller and `AppShell` read the store through the shell slice only, never
 *   unselected and never the per-tick keys;
 * - the per-tick keys are read by the leaf that draws them (selector hooks);
 * - the market board's rows do not depend on the clock: a five-second step re-renders only the
 *   leaf that shows an age, or the board when a row actually turns stale.
 *
 * The slice tests run the real selectors on the real store's state: zustand's `useShallow`
 * re-renders a subscriber exactly when its selected object is not shallow-equal to the last.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test, { after } from "node:test";
import { shallow } from "zustand/shallow";

import { closeApiStoreHarness, loadApiStore } from "./support/apiStoreHarness.ts";

const read = (relativePath: string) => readFileSync(new URL(`../src/${relativePath}`, import.meta.url), "utf8");

/** Source with comments removed, so a rule is judged on code and not on prose. */
function code(source: string): string {
  return source.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "").replace(/\{\/\*[\s\S]*?\*\/\}/g, "");
}

const HIGH_FREQUENCY = [
  "marketQuotes",
  "marketLastUpdatedAtUtc",
  "monitoringAlerts",
  "monitoringSummary",
  "monitoringAnalysisByAlert",
  "monitoringBusyAlertId",
  "jobs",
];

after(async () => {
  await closeApiStoreHarness();
});

test("the root controller and the shell never subscribe to the whole store or to a per-tick key", () => {
  for (const file of ["app/hooks/useAppController.ts", "app/shell/AppShell.tsx"]) {
    const source = code(read(file));
    assert.equal(/useApiStore\(\s*\)/.test(source), false, `${file} must not call useApiStore() unselected`);
    for (const key of HIGH_FREQUENCY) {
      assert.equal(
        new RegExp(`\\b${key}\\b`).test(source.replace(/function ShellCommandPalette[\s\S]*$/, "")),
        false,
        `${file} must not read ${key} outside its leaves`,
      );
    }
  }
  assert.match(read("app/hooks/useAppController.ts"), /const api = useShellApi\(\);/);
  // The shell's leaves, not the shell, subscribe to the quotes: the palette only while it is open.
  const shell = code(read("app/shell/AppShell.tsx"));
  assert.match(shell, /function ShellCommandPalette\(/);
  // The palette follows the market only while it shows a live answer, and reads the quotes when
  // a look-up runs: an Ask answer or a cargo panel re-renders for no tick.
  assert.match(shell, /palette\.open && followLive \? state\.marketLastUpdatedAtUtc : null/);
  const palette = shell.slice(shell.indexOf("function ShellCommandPalette("), shell.indexOf("function ShellInspector("));
  assert.equal(/useApiStore\(\(state\) => [^)]*marketQuotes/.test(palette), false, "the palette does not subscribe to the quotes");
  assert.match(shell, /function ShellInspector\(/);
});

test("the shell slice lists no per-tick key, and the workspace slice is the store minus them", () => {
  const slices = code(read("app/hooks/apiSlices.ts"));
  const shellKeys = slices.slice(slices.indexOf("export const SHELL_KEYS"), slices.indexOf("export type ShellKey"));
  for (const key of HIGH_FREQUENCY) {
    assert.equal(new RegExp(`"${key}"`).test(shellKeys), false, `SHELL_KEYS must not list ${key}`);
  }
  const highFrequency = slices.slice(slices.indexOf("export const HIGH_FREQUENCY_KEYS"), slices.indexOf("export type HighFrequencyKey"));
  for (const key of HIGH_FREQUENCY) assert.ok(highFrequency.includes(`"${key}"`), `${key} is declared per-tick`);
});

test("a quote tick, an alert poll and a job poll leave the shell and workspace slices shallow-equal", async () => {
  const harness = await loadApiStore();
  const slices = await harness.load<typeof import("../src/app/hooks/apiSlices.ts")>("/src/app/hooks/apiSlices.ts");
  const state = () => harness.store.getState() as never;

  const shellBefore = slices.selectShellState(state());
  const workspaceBefore = slices.selectWorkspaceState(state());

  // The three per-tick writes: a live quote flush, an alert poll and a job poll.
  harness.store.setState({
    marketQuotes: [{ quote_id: "q1" }],
    marketLastUpdatedAtUtc: "2026-12-01T10:00:00Z",
  } as never);
  harness.store.setState({ monitoringAlerts: [{ alert_id: "a1" }], monitoringBusyAlertId: "a1" } as never);
  harness.store.setState({ jobs: [{ job_id: "j1" }] } as never);

  assert.equal(shallow(shellBefore, slices.selectShellState(state())), true, "the shell slice does not move on a tick");
  assert.equal(shallow(workspaceBefore, slices.selectWorkspaceState(state())), true, "the workspace slice does not move on a tick");
  for (const key of HIGH_FREQUENCY) {
    assert.equal(key in slices.selectWorkspaceState(state()), false, `${key} is not in the workspace slice`);
  }

  // Control: a selector that did include a per-tick key would move, so the check above is not vacuous.
  const quotesBefore = { quotes: (state() as { marketQuotes: unknown }).marketQuotes };
  harness.store.setState({ marketQuotes: [{ quote_id: "q1" }, { quote_id: "q2" }] } as never);
  assert.equal(shallow(quotesBefore, { quotes: (state() as { marketQuotes: unknown }).marketQuotes }), false);

  // What the shell does draw still moves it: an identity or failure change reaches the slice.
  harness.store.setState({ endpointRetryAttempts: 3 } as never);
  assert.equal(shallow(shellBefore, slices.selectShellState(state())), false, "a failure-notice change reaches the shell");
});

test("the Market workspace reads the store by selector and its rows do not depend on the clock", () => {
  const cockpit = code(read("components/MarketCockpit.tsx"));
  assert.equal(/\bapi\./.test(cockpit), false, "the cockpit takes no whole-store prop");
  assert.equal(/\bcontroller\.api\b/.test(cockpit), false);
  assert.equal(/marketQuotes/.test(cockpit), false, "the cockpit does not read the live quotes");
  assert.equal(/useNow\(5_?000\)/.test(cockpit), false, "the cockpit does not own the five-second clock");

  const tasks = code(read("components/market/MarketBoardTasks.tsx"));
  assert.match(tasks, /useNow\(5_000\)/);
  assert.match(tasks, /useApiStore\(\(state\) => state\.marketQuotes\)/);

  const terminal = code(read("components/MarketTerminal.tsx"));
  // Hub board: the only users of the clock are the age leaf and the stale summary.
  assert.equal((terminal.match(/useNow\(/g) ?? []).length, 1, "one clock consumer: the QuoteAge leaf");
  assert.match(terminal, /function QuoteAge\(/);
  assert.match(terminal, /useNowKey\(5_000,/);
  const rowData = terminal.slice(terminal.indexOf("const boardRowData"), terminal.indexOf("const staleSummary"));
  assert.ok(rowData.length > 500, "the row data block was found");
  assert.equal(/\bnowMs\b/.test(rowData), false, "the board's row data does not depend on the clock");
  // The row-level attributes the browser checks stay on the row.
  assert.match(terminal, /"data-stale": row\.stale \? "true" : undefined/);
  assert.match(terminal, /"is-live is-stale"/);
});

test("the panel window header is a quiet leaf: no per-tick key, no whole-store read", () => {
  const header = code(read("components/PanelWindowHeader.tsx"));
  assert.equal(/useApiStore/.test(header), false);
  for (const key of HIGH_FREQUENCY) {
    assert.equal(new RegExp(`\\b${key}\\b`).test(header), false, `the panel header must not read ${key}`);
  }
  // Its one live read is the connection indicator, itself a leaf (useLiveStatus).
  assert.match(header, /<LiveIndicator/);
  assert.match(code(read("components/ui/LiveIndicator.tsx")), /useLiveStatus\(\)/);
});
