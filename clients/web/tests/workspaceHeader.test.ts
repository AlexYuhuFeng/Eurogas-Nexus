import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { readAppCss } from "./support/readAppCss.ts";
import { marketTaskFromLocation } from "../src/app/model/marketCockpitModel.ts";
import {
  decisionTaskFromLocation,
  portfolioTaskFromLocation,
} from "../src/app/model/commercialWorkflowModel.ts";

function readWebSource(relativePath: string): string {
  return readFileSync(new URL(`../src/${relativePath}`, import.meta.url), "utf8");
}

test("consolidated headers expose the mode and actual task labels (WF-05)", () => {
  const market = readWebSource("components/MarketCockpit.tsx");
  const portfolio = readWebSource("components/PortfolioWorkspace.tsx");
  const decision = readWebSource("components/DecisionWorkspace.tsx");

  // The title is the mode the task belongs to; the tabs are that mode's tasks.
  for (const source of [market, portfolio, decision]) {
    assert.match(source, /useModeHeader\(/);
    assert.match(source, /tabs=\{mode\.tabs\}/);
    assert.match(source, /activeId=\{mode\.activeId\}/);
  }
  // A parked task's header names the task, with a back crumb to its area.
  assert.match(market, /title=\{mode\.parked\?\.title \?\? mode\.title \?\? t\("nav\.area\.opportunities"\)\}/);
  assert.match(market, /taskLabel=\{t\(`market\.task\.\$\{task\}`\)\}/);
  assert.match(portfolio, /title=\{mode\.parked\?\.title \?\? mode\.title \?\? t\("nav\.area\.book"\)\}/);
  assert.match(portfolio, /taskLabel=\{t\(`portfolio\.task\.\$\{task\}`\)\}/);
  assert.match(decision, /title=\{mode\.parked\?\.title \?\? mode\.title \?\? t\("nav\.area\.operations"\)\}/);
  assert.match(decision, /taskLabel=\{t\(`decision\.task\.\$\{task\}`\)\}/);
});

test("initial, deep-link, and history task locations resolve the labels used by headers", () => {
  // The market primary lands on the Opportunities board; the retired Today opens Gas days.
  assert.equal(marketTaskFromLocation("", "market"), "board");
  assert.equal(marketTaskFromLocation("?workspace=market", "market"), "board");
  assert.equal(marketTaskFromLocation("?workspace=market&task=overview", "market"), "operations");
  assert.equal(marketTaskFromLocation("?workspace=market&task=network", "market"), "network");
  assert.equal(marketTaskFromLocation("?workspace=network", "network"), "network");
  assert.equal(portfolioTaskFromLocation(""), "overview");
  assert.equal(portfolioTaskFromLocation("?workspace=contracts&task=exposure"), "exposure");
  assert.equal(decisionTaskFromLocation("?workspace=scenario&task=dispatch"), "dispatch");
  assert.equal(decisionTaskFromLocation("?workspace=review&task=review"), "review");
});

test("only WorkspaceHeader owns the consolidated primary h1 and shared tab semantics remain delegated", () => {
  const header = readWebSource("components/ui/WorkspaceHeader.tsx");
  const renderer = readWebSource("app/workspaces/WorkspaceRenderer.tsx");

  // One top-level heading per header, and one section heading for the local-tabs pages: exactly
  // one branch of each level, so a page can have a single h1 whichever header owns it.
  assert.equal((header.match(/<h1>\{title\}<\/h1>/g) ?? []).length, 1);
  assert.equal((header.match(/<h2>\{title\}<\/h2>/g) ?? []).length, 1);
  assert.match(header, /<WorkspaceTabs/);
  assert.match(header, /idPrefix=\{idPrefix\}/);
  assert.match(header, /panelId=\{panelId\}/);
  assert.match(renderer, /usesConsolidatedHeader/);
  assert.match(renderer, /!usesConsolidatedHeader/);
  assert.match(renderer, /!usesConsolidatedHeader\s*&&\s*\(\s*<header/);
});

test("a page has one h1, and the registry decides which header owns it", () => {
  // A `local-tabs` page's heading belongs to the shell, so a workspace that renders a header of
  // its own there is a *section* under it. Three surfaces (strategy, research, agents) were given
  // their own header by Wave 9 while their pages stayed `local-tabs`, and each rendered a second
  // `<h1>` beside the shell's - invisible to every source-text test and only found by the
  // whole-product browser sweep, which counts h1s per rendered page.
  const registry = readWebSource("app/experience/workspacePatterns.ts");
  assert.match(
    registry,
    /export function workspaceHeaderTitleLevel\(page: WorkspacePageId\): 1 \| 2 \{\s*return headerModeForPage\(page\) === "local-tabs" \? 2 : 1;/s,
  );

  // Those three surfaces left with CP-00. Research is Reports now, a `local-tabs` page whose
  // workspace renders section headings only, under the shell's h1.
  const reports = readWebSource("components/ReportsWorkspace.tsx");
  assert.equal(/<h1[\s>]/.test(reports), false);
});

test("the direct map-first Network route is composed, not intercepted", () => {
  const shell = readWebSource("app/shell/AppShell.tsx");
  const cockpit = readWebSource("components/MarketCockpit.tsx");
  const model = readWebSource("app/model/marketCockpitModel.ts");

  // Conflicting register C9: the shell used to mount its own page-level heading and the
  // network surface for this route. It now composes every page through the workspace
  // renderer, and the market primary owns the page's single heading through
  // WorkspaceHeader, which is the only component that renders an <h1> for a page.
  assert.equal(shell.includes('activeWorkspace === "network"'), false);
  assert.equal(shell.includes("network-main-title"), false);
  assert.match(shell, /<WorkspaceRenderer controller=\{controller\} \/>/);

  // The route still lands on the map: the task resolves from the page id itself, so no
  // URL change is needed for the map-first entry to keep working.
  assert.match(model, /if \(activeWorkspace === "network" \|\| activeWorkspace === "capacity"\) return "network";/);
  assert.match(cockpit, /\{task === "network" && \(/);
  assert.match(cockpit, /<KeptSlot id=\{DESK_NETWORK_KEPT\} \/>/);

  // The scenario hand-off left with the decision rail (design basis 2, CP-21): the map
  // opens no optimiser page.
  assert.equal(cockpit.includes("onOpenScenario"), false);
});

test("the narrow alert trigger keeps a visible text label", () => {
  const alertCenter = readWebSource("components/AlertCenter.tsx");
  const css = readWebSource("components/WorkspaceTopBar.css");

  assert.match(alertCenter, /<span>\{t\("alerts.title"\)\}<\/span>/);
  assert.equal(css.includes(".alert-trigger span:not(.alert-trigger-mark)"), false);
});

test("the header preferences menu owns preference and lifecycle actions with keyboard return", () => {
  const menu = readWebSource("components/HeaderPreferencesMenu.tsx");
  const bar = readWebSource("components/WorkspaceTopBar.tsx");

  assert.match(bar, /<HeaderPreferencesMenu/);
  assert.match(menu, /aria-haspopup="menu"/);
  assert.match(menu, /role="menu"/);
  assert.match(menu, /role="menuitemradio"/);
  assert.match(menu, /role="menuitem"/);
  assert.match(menu, /event\.key === "Escape"/);
  assert.match(menu, /event\.key === "ArrowDown"/);
  assert.match(menu, /event\.key === "ArrowUp"/);
  assert.match(menu, /triggerRef\.current\?\.focus\(\)/);
  // The focus move is synchronous, because the acceptance sweep reads `document.activeElement`
  // immediately after `Escape`: a frame-deferred move cannot promise it. Opening still moves focus
  // into the menu on a frame, which `preferencesAndStatus.test.ts` holds.
  assert.equal(menu.includes("requestAnimationFrame(() => triggerRef.current?.focus())"), false);
  // The full language setting stays in Settings; the menu carries only the fast switch (P0 #2:
  // a two-way toggle that applies at once), drawn from the same locale registry.
  assert.match(menu, /LOCALES\.map\(/);
  assert.match(menu, /onLanguageChange\(locale\.code\)/);
  assert.match(menu, /onModeChange\(themeMode\)/);
  assert.match(menu, /onOpenSettings/);
  assert.match(menu, /onSignOut/);
});

test("the top bar carries no trading context; the trading pages set it in their context line", () => {
  const bar = readWebSource("components/WorkspaceTopBar.tsx");
  const css = readWebSource("styles/design-system.css");

  // Gas day, product and hub only change the trading pages: they are not on the bar (#69).
  assert.equal(bar.includes("topbar-context-disclosure"), false);
  assert.equal(bar.includes('type="date"'), false);
  assert.equal(bar.includes("matchMedia"), false);
  for (const page of ["MarketCockpit", "PortfolioWorkspace", "DecisionWorkspace"]) {
    assert.match(readWebSource(`components/${page}.tsx`), /tradingContextControlsFor\(/);
  }
  // One intrinsic layout: flex items shrink instead of overlapping.
  assert.match(css, /\.cockpit-app \.app-header\.workspace-topbar-page \{\s*display: flex;/);
});

test("the search collapses to its icon at compact width on the shell's breakpoint", () => {
  const bar = readWebSource("components/WorkspaceTopBar.tsx");
  const topbar = readWebSource("components/WorkspaceTopBar.css");
  const app = readAppCss();
  const design = readWebSource("styles/design-system.css");

  // The label is not rendered at compact width (COMPACT_MAX_PX = 719): only the magnifier,
  // whose name stays on aria-label, so it cannot crowd the alerts chip.
  assert.match(bar, /\{!compact && \(\s*<span className="topbar-command-label"/);
  assert.match(design, /@media \(max-width: 719px\) \{[\s\S]*?topbar-command-label\s*\{\s*display: none;/);

  // The top bar's phone layout and its popovers switch at 719, the shell's own breakpoint.
  assert.equal(/@media \(max-width: 900px\)/.test(topbar), false);
  assert.match(topbar, /@media \(max-width: 719px\)/);
  for (const stale of [
    "@media (max-width: 900px) {\n  .topbar-search,",
    "@media (max-width: 900px) {\n  .cockpit-app .workspace-topbar-only",
    "@media (max-width: 900px) {\n  .cockpit-app .cockpit-topbar > *",
    "@media (max-width: 900px) {\n  .workspace-menu {",
  ]) {
    assert.equal(app.includes(stale), false, stale);
  }
  assert.match(app, /@media \(max-width: 719px\) \{\s*\.cockpit-app \.workspace-topbar-only\.has-map-search/);
});

test("the top bar shows who is signed in once, on the account menu", () => {
  const bar = readWebSource("components/WorkspaceTopBar.tsx");
  const menu = readWebSource("components/HeaderPreferencesMenu.tsx");
  const css = readWebSource("components/WorkspaceTopBar.css");

  // The account trigger carries the initials and the display name; the role and office are
  // inside the menu. A separate name/role label beside it showed the same person twice.
  assert.match(bar, /className="topbar-user-menu"/);
  assert.equal(bar.includes("<small>{currentUser.role}</small>"), false);
  assert.match(menu, /className="topbar-account-avatar"/);
  assert.match(menu, /className="topbar-account-name"/);
  const name = /\.topbar-account-name \{[^}]*\}/.exec(css)?.[0] ?? "";
  assert.match(name, /text-overflow: ellipsis;/);
  assert.match(name, /white-space: nowrap;/);
});

