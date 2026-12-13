/**
 * Panel mode of the shell (`?window=panel`): the flag and its URL rules, pop-outs that carry it and
 * the current task, and the source contracts that keep the panel header a quiet leaf.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test, { afterEach } from "node:test";

import {
  PANEL_WINDOW_PARAM,
  PANEL_WINDOW_VALUE,
  isPanelWindowSearch,
  panelWindowSearch,
  workspaceTaskSearch,
} from "../src/workspaceNavigation.ts";
import {
  isPanelWindow,
  leavePanelMode,
  panelAwareSearch,
  resetPanelLatch,
  restorePanelFlag,
} from "../src/app/host/panelWindow.ts";
import { openWorkstationProfile, openWorkstationWindow } from "../src/app/host/multiWindow.ts";
import { popOutTaskFor } from "../src/app/host/workstationActions.ts";

const web = (relativePath: string) => readFileSync(new URL(`../src/${relativePath}`, import.meta.url), "utf8");
const code = (source: string) =>
  source.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "").replace(/\{\/\*[\s\S]*?\*\/\}/g, "");

const globals = globalThis as Record<string, unknown>;
const originalWindow = globals.window;
afterEach(() => {
  resetPanelLatch();
  if (originalWindow === undefined) delete globals.window;
  else globals.window = originalWindow;
});

function installWindow(search: string, name = "") {
  const opened: string[] = [];
  const history: Array<{ kind: string; url: string }> = [];
  const location = { search, pathname: "/", hash: "" };
  const fake = {
    location,
    name,
    screen: { availWidth: 1920, availHeight: 1080 },
    history: {
      state: null,
      replaceState: (_s: unknown, _t: string, url: string) => {
        history.push({ kind: "replace", url });
        location.search = url.includes("?") ? `?${url.split("?")[1]}` : "";
      },
      pushState: (_s: unknown, _t: string, url: string) => {
        history.push({ kind: "push", url });
        location.search = url.includes("?") ? `?${url.split("?")[1]}` : "";
      },
    },
    open: (url: string) => {
      opened.push(url);
      return { focus() {}, opener: "set" as unknown };
    },
  };
  globals.window = fake;
  return { fake, opened, history };
}

test("the panel flag is one explicit parameter, and only its exact value", () => {
  assert.equal(PANEL_WINDOW_PARAM, "window");
  assert.equal(PANEL_WINDOW_VALUE, "panel");
  assert.equal(isPanelWindowSearch("?workspace=market&window=panel"), true);
  assert.equal(isPanelWindowSearch("window=panel"), true);
  for (const search of ["", "?workspace=market", "?window=full", "?window=", "?window=Panel", "?panel=1"]) {
    assert.equal(isPanelWindowSearch(search), false, search);
  }
});

test("setting and removing the flag changes nothing else", () => {
  const withFlag = panelWindowSearch("workspace=market&task=board&hub=TTF", true);
  assert.deepEqual(Object.fromEntries(new URLSearchParams(withFlag)), {
    workspace: "market",
    task: "board",
    hub: "TTF",
    window: "panel",
  });
  assert.equal(panelWindowSearch(withFlag, false), "workspace=market&task=board&hub=TTF");
  assert.equal(panelWindowSearch("workspace=market", false), "workspace=market");
});

test("workspaceTaskSearch carries the flag of a panel and never adds it to the main window", () => {
  const panel = "workspace=market&task=network&window=panel&panel=outages&resource=R1";
  // Task navigation inside a panel keeps it a panel, on trading pages and on others.
  for (const [page, task] of [["market", "board"], ["contracts", "resources"], ["settings", undefined]] as const) {
    assert.equal(isPanelWindowSearch(workspaceTaskSearch(panel, page, task)), true, `${page} keeps the panel flag`);
  }
  // The page-object and selection rules still apply beside it.
  const moved = new URLSearchParams(workspaceTaskSearch(panel, "settings"));
  assert.equal(moved.has("panel"), false);
  assert.equal(moved.has("resource"), false);
  // The main window has no flag, so it never gains one.
  for (const page of ["market", "network", "contracts", "settings", "research"] as const) {
    assert.equal(isPanelWindowSearch(workspaceTaskSearch("workspace=market&hub=TTF", page)), false);
  }
});

test("a panel window keeps its flag when an in-page link was written without it", () => {
  assert.equal(panelAwareSearch("workspace=research&task=reports", true), "workspace=research&task=reports&window=panel");
  assert.equal(panelAwareSearch("workspace=research&window=panel", true), "workspace=research&window=panel");
  assert.equal(panelAwareSearch("workspace=research", false), "workspace=research");

  const env = installWindow("?workspace=market&task=board&window=panel");
  assert.equal(isPanelWindow(), true, "the flag is read from the address");
  env.fake.location.search = "?workspace=research&task=reports";
  assert.equal(restorePanelFlag(), true);
  assert.equal(env.fake.location.search, "?workspace=research&task=reports&window=panel");
  assert.equal(env.history.at(-1)?.kind, "replace", "restoring rewrites the entry, it adds none");
});

test("an ordinary window is never made a panel, by its name or by a restore", () => {
  const env = installWindow("?workspace=market", "eurogas-market-board");
  assert.equal(isPanelWindow(), false, "a pop-out name alone does not hide the shell");
  assert.equal(restorePanelFlag(), false);
  assert.equal(env.history.length, 0);
  assert.equal(env.fake.location.search, "?workspace=market");
});

test("Open full workspace removes the flag in this window and stays out of the way afterwards", () => {
  const env = installWindow("?workspace=network&task=network&hub=TTF&window=panel");
  assert.equal(isPanelWindow(), true);
  leavePanelMode();
  assert.equal(env.opened.length, 0, "no new window");
  assert.equal(env.history.at(-1)?.kind, "push");
  assert.equal(env.fake.location.search, "?workspace=network&task=network&hub=TTF");
  assert.equal(isPanelWindow(), false);
  env.fake.location.search = "?workspace=market";
  assert.equal(restorePanelFlag(), false, "the latch is gone with the flag");
});

test("pop-outs open as panels on the current task, and the profile opens panels", async () => {
  const env = installWindow("?workspace=market&hub=TTF&gasDay=2026-03-02");
  await openWorkstationWindow("market", "network");
  const params = new URLSearchParams(env.opened[0].split("?")[1]);
  assert.equal(params.get("window"), "panel");
  assert.equal(params.get("workspace"), "market");
  assert.equal(params.get("task"), "network");
  assert.equal(params.get("hub"), "TTF");
  // The opener itself is untouched.
  assert.equal(env.fake.location.search, "?workspace=market&hub=TTF&gasDay=2026-03-02");

  const profile = installWindow("?workspace=market&hub=TTF");
  const result = await openWorkstationProfile("market-monitor");
  assert.ok(result.opened >= 1);
  for (const url of profile.opened) {
    assert.equal(new URLSearchParams(url.split("?")[1]).get("window"), "panel", url);
  }
});

test("a pop-out takes the task the window is showing, not the workspace default", () => {
  // Explicit URL task wins.
  assert.equal(popOutTaskFor("market", "?workspace=market&task=network"), "network");
  // The Market page with no task in the address is the board (the resolved task, written out).
  assert.equal(popOutTaskFor("market", "?workspace=market"), "board");
  // The legacy map page names the map task.
  assert.equal(popOutTaskFor("network", "?workspace=network"), "network");
  assert.equal(popOutTaskFor("contracts", "?workspace=contracts&task=deals"), "deals");
  // A page with no tasks opens with none.
  assert.equal(popOutTaskFor("settings", "?workspace=settings"), null);
});

test("panel mode renders one slim header and none of the shell's navigation, search or account menu", () => {
  const shell = code(web("app/shell/AppShell.tsx"));
  assert.match(shell, /const panelMode = isPanelWindow\(\);/);
  assert.match(shell, /\{panelMode \? \(\s*<PanelWindowHeader/);
  assert.match(shell, /\) : \(\s*<WorkspaceTopBar/);
  assert.match(shell, /\{!panelMode && \(\s*<DeskLine/);
  assert.match(shell, /\{!panelMode && <ShellTicker/);
  // The gate, the palette, the inspector and the toasts are not conditional on the mode.
  assert.ok(shell.indexOf("<SignInScreen") < shell.indexOf("const panelMode"));
  for (const kept of ["<ShellCommandPalette", "<ToastHost", "<ShellInspector", "<DeskBriefDialog"]) {
    const at = shell.indexOf(kept);
    assert.ok(at > 0, `${kept} is rendered`);
    assert.equal(/panelMode/.test(shell.slice(Math.max(0, at - 120), at)), false, `${kept} does not depend on panel mode`);
  }

  const header = code(web("components/PanelWindowHeader.tsx"));
  for (const banned of [
    "WorkspaceTopBar",
    "WorkspaceTabs",
    "HeaderPreferencesMenu",
    "AlertCenter",
    "topbar-command",
    "TopBarAlerts",
    "useApiStore",
    "<h1",
  ]) {
    assert.equal(header.includes(banned), false, `the panel header has no ${banned}`);
  }
  assert.match(header, /<WindowChannelChip/);
  assert.match(header, /<LiveIndicator/);
  // Only the fields the page does not show itself (tests/panelContextDeclaration.test.ts).
  assert.match(header, /data-context-gas-day=\{fields\.includes\("gasDay"\) \? context\.gasDay : undefined\}/);
  assert.match(header, /data-panel-open-full/);
});

test("the panel header reads no high-frequency store key, and the exit is plain navigation", () => {
  const header = code(web("components/PanelWindowHeader.tsx"));
  for (const key of ["marketQuotes", "marketLastUpdatedAtUtc", "monitoringAlerts", "monitoringSummary", "jobs"]) {
    assert.equal(new RegExp(`\\b${key}\\b`).test(header), false, `the header does not read ${key}`);
  }
  const navigation = code(web("app/hooks/useWorkspaceNavigation.ts"));
  assert.match(navigation, /function exitPanelMode\(\) \{\s*leavePanelMode\(\);/);
  const panel = code(web("app/host/panelWindow.ts"));
  const leave = panel.slice(panel.indexOf("export function leavePanelMode"));
  assert.equal(/window\.open\(/.test(leave), false, "leaving panel mode opens no window");
});

test("every string the panel header shows exists in both languages", () => {
  const en = JSON.parse(readFileSync(new URL("../src/i18n/en.json", import.meta.url), "utf8"));
  const zh = JSON.parse(readFileSync(new URL("../src/i18n/zh.json", import.meta.url), "utf8"));
  for (const key of ["window.panel_label", "window.open_full", "window.open_full_title"]) {
    assert.equal(typeof en[key], "string", `en ${key}`);
    assert.equal(typeof zh[key], "string", `zh ${key}`);
    assert.notEqual(en[key], zh[key], `${key} is translated`);
  }
});
