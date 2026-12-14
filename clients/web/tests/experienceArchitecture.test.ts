/**
 * Architecture V2 Wave 1 - Product Experience Architecture contract tests.
 *
 * These tests keep the machine-readable experience contract and the running client in
 * agreement. They are deliberately about *claims*: a region, pattern, panel, action or
 * capability that the contract declares must either exist in the source or be marked
 * as planned, and the composition the renderer uses must come from the registry
 * rather than from a second local list.
 */

import assert from "node:assert/strict";
import { PRODUCT_MODES } from "../src/app/navigation/modeNavigation.ts";
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import test from "node:test";

import {
  ACTIVE_CONTEXT_GAPS,
  ACTIVE_CONTEXT_QUERY_KEYS,
  AI_ACTION_KINDS,
  AI_INVARIANTS,
  ACTION_CONSEQUENCES,
  ACTION_PLACEMENTS,
  DEFAULT_PALETTE_LIMIT,
  EMPTY_INSPECTOR_STATE,
  INSPECTOR_SUBJECT_KINDS,
  PANEL_KINDS,
  SHELL_REGIONS,
  WORKSPACE_PATTERNS,
  WORK_MODE_GRANTS_AUTHORITY,
  WORK_MODE_IDS,
  actionGeography,
  actionPlacement,
  activeContextFromParts,
  activeContextGapOwner,
  activeContextIsReproducible,
  activeContextKey,
  aiActionContract,
  aiActionIsAvailable,
  aiCommands,
  buildPaletteCommands,
  canOpenInspector,
  compositionForPage,
  filterPaletteCommands,
  headerModeForPage,
  inspectorReducer,
  isPaletteDismissKey,
  isPaletteShortcut,
  mayOccupyPrimarySlot,
  navigationCommands,
  openInspector,
  panelContract,
  panelTaxonomy,
  plannedShellRegions,
  registeredPages,
  renderedShellRegions,
  requiredDisclosures,
  requiresDeliberateStep,
  shellRegionContract,
  shellRegionCoverage,
  shellRegions,
  taskPatternFor,
  taskPatterns,
  usesConsolidatedHeader,
  utilityCommands,
  workModeComposition,
  workModes,
  workspaceCompositions,
} from "../src/app/experience/index.ts";
import { hostCapabilities, hostSupports, resolveHostKind } from "../src/app/host/hostCapabilities.ts";
import { workspacePageIds } from "../src/workspaceNavigation.ts";
import {
  primaryWorkspaces,
  primaryWorkspaceForPage,
} from "../src/app/navigation/productNavigation.ts";
import {
  decisionTaskFromLocation,
  portfolioTaskFromLocation,
} from "../src/app/model/commercialWorkflowModel.ts";
import { marketTaskFromLocation } from "../src/app/model/marketCockpitModel.ts";

const WEB_ROOT = new URL("../", import.meta.url);

/** Resolve a repository-relative path (the form the contract documents use). */
function repoFile(relativePath: string): URL {
  return new URL(`../../../${relativePath}`, import.meta.url);
}

function readWebSource(relativePath: string): string {
  return readFileSync(new URL(`../src/${relativePath}`, import.meta.url), "utf8");
}

function readJson(relativePath: string): Record<string, string> {
  return JSON.parse(readFileSync(new URL(`../src/${relativePath}`, import.meta.url), "utf8")) as Record<
    string,
    string
  >;
}

function sourceFiles(relativeDirectory = ""): string[] {
  const directory = new URL(`../src/${relativeDirectory}`, import.meta.url);
  const files: string[] = [];
  for (const entry of readdirSync(directory)) {
    const relative = relativeDirectory ? `${relativeDirectory}/${entry}` : entry;
    if (statSync(new URL(`../src/${relative}`, import.meta.url)).isDirectory()) {
      files.push(...sourceFiles(relative));
    } else if (/\.tsx?$/.test(entry)) {
      files.push(relative);
    }
  }
  return files;
}

test("the experience vocabulary is unique, guarded and fully labelled", () => {
  for (const list of [SHELL_REGIONS, WORKSPACE_PATTERNS, PANEL_KINDS, ACTION_PLACEMENTS, AI_ACTION_KINDS, INSPECTOR_SUBJECT_KINDS]) {
    assert.equal(new Set(list).size, list.length, "vocabulary entries must be unique");
    assert.ok(list.length > 0);
  }

  const en = readJson("i18n/en.json");
  const zh = readJson("i18n/zh.json");
  const labelKeys = [
    ...SHELL_REGIONS.map((region) => `experience.region.${region}`),
    ...WORKSPACE_PATTERNS.map((pattern) => `experience.pattern.${pattern.toLowerCase()}`),
    ...PANEL_KINDS.map((kind) => `experience.panel.${kind}`),
    ...AI_ACTION_KINDS.map((action) => `experience.ai.${action}`),
  ];
  for (const key of labelKeys) {
    assert.ok(key in en, `en is missing ${key}`);
    assert.ok(key in zh, `zh is missing ${key}`);
    assert.notEqual(en[key], zh[key], key);
  }
});

test("no locale declares the same key twice", () => {
  // `JSON.parse` keeps the last of two identical keys and says nothing, so a duplicated entry is
  // invisible to every test that reads these files as objects: the earlier value is simply
  // unreachable. The duplicate is read from the raw text for that reason - and this check exists
  // because one was introduced and shipped before it was noticed.
  for (const file of ["i18n/en.json", "i18n/zh.json"]) {
    const keys = readWebSource(file)
      .split("\n")
      .map((line) => /^\s*"([^"]+)":/.exec(line)?.[1])
      .filter((key): key is string => typeof key === "string");
    const seen = new Set<string>();
    const duplicates = keys.filter((key) => (seen.has(key) ? true : (seen.add(key), false)));
    assert.deepEqual(duplicates, [], `${file} declares a key more than once`);
  }
});

test("every declared shell region has a contract and the markup tells the truth", () => {
  assert.deepEqual(
    shellRegions.map((contract) => contract.region).sort(),
    [...SHELL_REGIONS].sort(),
  );

  const shell = readWebSource("app/shell/AppShell.tsx");
  const topBar = readWebSource("components/WorkspaceTopBar.tsx");
  const renderer = readWebSource("app/workspaces/WorkspaceRenderer.tsx");
  const inspector = readWebSource("components/InspectorPanel.tsx");
  const combined = shell + topBar + renderer + inspector;

  // A "present" region must actually be marked in the rendered shell; a "planned"
  // one must not pretend to be.
  for (const region of renderedShellRegions()) {
    const marker = shellRegionContract(region).markupMarker;
    assert.ok(marker, `${region} claims rendered markup but declares no marker`);
    assert.ok(
      combined.includes(`data-shell-region="${marker}"`) ||
        combined.includes(`shellRegion="${marker}"`),
      `${region} declares markup marker '${marker}' that no shell component renders`,
    );
  }
  // Every declared region is now rendered: nothing is left in the planned state.
  assert.deepEqual(plannedShellRegions(), []);
  assert.deepEqual(shellRegionCoverage().partial, ["activity"]);
});

test("the workspace-pattern registry covers every page exactly once and owns one primary", () => {
  assert.equal(workspaceCompositions.length, workspacePageIds.length);
  assert.deepEqual([...registeredPages()].sort(), [...workspacePageIds].sort());

  for (const page of workspacePageIds) {
    const composition = compositionForPage(page);
    assert.equal(composition.primary, primaryWorkspaceForPage(page).id, page);
    assert.ok(WORKSPACE_PATTERNS.includes(composition.pattern), page);
    for (const kind of composition.inspectorSubjects) {
      assert.ok(INSPECTOR_SUBJECT_KINDS.includes(kind), `${page}: ${kind}`);
    }
    for (const panel of composition.panels) {
      assert.ok(PANEL_KINDS.includes(panel), `${page}: ${panel}`);
    }
    // Every inspector subject a surface declares must be openable on that surface.
    for (const kind of composition.inspectorSubjects) {
      assert.ok(canOpenInspector(kind, page), `${page} declares ${kind} but refuses to open it`);
    }
  }
});

test("header composition is read from the registry, not from a local primary list", () => {
  const renderer = readWebSource("app/workspaces/WorkspaceRenderer.tsx");

  assert.match(
    renderer,
    /import \{ headerModeForPage \} from "@\/app\/experience\/workspacePatterns"/,
  );
  assert.match(
    renderer,
    /const usesConsolidatedHeader = headerModeForPage\(activeWorkspace\) === "consolidated";/,
  );
  assert.equal(renderer.includes('["market", "portfolio", "decision"].includes'), false);

  // The registry must reproduce the composition the client renders today.
  const consolidated = primaryWorkspaces
    .filter((primary) => primary.pages.some((page) => usesConsolidatedHeader(page)))
    .map((primary) => primary.id);
  assert.deepEqual(consolidated.sort(), ["decision", "market", "portfolio"]);
  for (const primary of primaryWorkspaces) {
    const modes = new Set(primary.pages.map((page) => headerModeForPage(page)));
    assert.equal(modes.size, 1, `${primary.id} mixes header modes across its pages`);
  }
});

test("task patterns cover the vocabularies the live resolvers can return", () => {
  // Live resolver values, not a copied list: a resolver change breaks this test.
  const marketTasks = new Set(
    ["", "?workspace=market", "?task=overview", "?task=network", "?task=capacity"].map((search) =>
      marketTaskFromLocation(search, "market"),
    ),
  );
  for (const task of marketTasks) assert.doesNotThrow(() => taskPatternFor("market", task));

  const portfolioTasks = new Set(
    ["", "?workspace=orders", "?task=resources", "?task=routes", "?task=exposure"].map(
      portfolioTaskFromLocation,
    ),
  );
  for (const task of portfolioTasks) assert.doesNotThrow(() => taskPatternFor("portfolio", task));

  const decisionTasks = new Set(
    ["", "?workspace=review", "?task=optimize"].map(decisionTaskFromLocation),
  );
  for (const task of decisionTasks) assert.doesNotThrow(() => taskPatternFor("decision", task));

  for (const task of ["spreads", "fundamentals", "cargo", "reports"]) {
    assert.doesNotThrow(() => taskPatternFor("strategy", task));
  }
  // The system primary keeps local views until Wave 9 and claims no task pattern.
  assert.deepEqual(taskPatterns.system, {});
});

test("panel taxonomy owners exist and every composition uses declared panels", () => {
  for (const contract of panelTaxonomy) {
    assert.ok(contract.purpose.length > 0, contract.kind);
    assert.ok(contract.patterns.length > 0, contract.kind);
    for (const owner of contract.owners) {
      assert.ok(existsSync(repoFile(owner)), `${contract.kind}: ${owner}`);
    }
    if (contract.implementation === "present") {
      assert.ok(contract.owners.length > 0, `${contract.kind} claims present without an owner`);
    }
  }

  for (const page of workspacePageIds) {
    const panels = compositionForPage(page).panels;
    assert.ok(panels.length > 0, page);
    assert.ok(requiredDisclosures(panels).length > 0, `${page} owes no disclosure`);
  }
  // Material value panels must carry a time basis and units.
  for (const kind of ["metric-strip", "time-series", "run-result"] as const) {
    const disclosures = panelContract(kind).disclosures;
    assert.ok(disclosures.includes("as-of"), kind);
  }
});

test("action geography places every consequence once, without granting authority", () => {
  assert.deepEqual(
    actionGeography.map((rule) => rule.consequence).sort(),
    [...ACTION_CONSEQUENCES].sort(),
  );
  for (const rule of actionGeography) {
    assert.ok(ACTION_PLACEMENTS.includes(rule.placement), rule.consequence);
    assert.ok(rule.rationale.length > 20, rule.consequence);
  }

  assert.equal(actionPlacement("compute"), "workspace-primary");
  assert.equal(actionPlacement("persist"), "workspace-primary");
  assert.equal(actionPlacement("read"), "surface-local");
  assert.equal(actionPlacement("export"), "workspace-secondary");
  assert.equal(actionPlacement("lifecycle"), "object-overflow");
  assert.equal(actionPlacement("destructive"), "object-overflow");
  assert.equal(actionPlacement("utility"), "shell-utility");

  assert.equal(mayOccupyPrimarySlot("compute"), true);
  assert.equal(mayOccupyPrimarySlot("destructive"), false);
  assert.equal(requiresDeliberateStep("destructive"), true);
  assert.equal(requiresDeliberateStep("read"), false);
});

test("canonical AI actions keep the deterministic and entitlement boundary", () => {
  assert.deepEqual(
    AI_ACTION_KINDS.map((action) => aiActionContract(action).action),
    [...AI_ACTION_KINDS],
  );

  assert.equal(AI_INVARIANTS.deterministicEnginesOwnNumbers, true);
  assert.equal(AI_INVARIANTS.inheritsUserAuthority, true);
  assert.equal(AI_INVARIANTS.mayBypassEntitlement, false);
  assert.equal(AI_INVARIANTS.mayInventMissingData, false);
  assert.equal(AI_INVARIANTS.mayExecuteOrNominate, false);
  assert.equal(AI_INVARIANTS.storesHiddenReasoning, false);
  assert.equal(AI_INVARIANTS.requiresReauthorisationPerCall, true);

  // No AI action may be offered without context and at least one evidence reference.
  for (const action of AI_ACTION_KINDS) {
    assert.equal(
      aiActionIsAvailable(action, { activeContextComplete: false, evidenceRefCount: 3 }),
      false,
      action,
    );
    assert.equal(
      aiActionIsAvailable(action, { activeContextComplete: true, evidenceRefCount: 0 }),
      false,
      action,
    );
    assert.equal(
      aiActionIsAvailable(action, { activeContextComplete: true, evidenceRefCount: 1 }),
      true,
      action,
    );
  }

  for (const contract of ["interpret-only", "evidence-backed-draft", "evidence-backed-review"]) {
    assert.ok(
      AI_ACTION_KINDS.some((action) => aiActionContract(action).posture === contract),
      contract,
    );
  }
});

test("the Inspector is a pure state machine with a bounded history", () => {
  let state = EMPTY_INSPECTOR_STATE;
  assert.equal(state.subject, null);

  state = inspectorReducer(state, openInspector({
    kind: "route",
    ref: "ROUTE-1",
    label: "Route 1",
    originPage: "network",
  }));
  assert.equal(state.subject?.ref, "ROUTE-1");

  state = inspectorReducer(state, openInspector({
    kind: "capacity",
    ref: "CAP-9",
    label: "Capacity 9",
    originPage: "capacity",
  }));
  assert.equal(state.subject?.ref, "CAP-9");
  assert.equal(state.history.length, 1);

  state = inspectorReducer(state, { type: "back" });
  assert.equal(state.subject?.ref, "ROUTE-1");
  assert.equal(state.history.length, 0);

  // An empty reference is not a subject and must not open the panel.
  const unchanged = inspectorReducer(state, openInspector({
    kind: "route",
    ref: "",
    label: "empty",
    originPage: "network",
  }));
  assert.deepEqual(unchanged, state);

  state = inspectorReducer(state, { type: "close" });
  assert.equal(state.subject, null);
  state = inspectorReducer(state, { type: "reset" });
  assert.deepEqual(state, EMPTY_INSPECTOR_STATE);

  assert.equal(canOpenInspector("route", "network"), true);
  assert.equal(canOpenInspector("route", "settings"), false);
});

test("Active Context is canonical, keyed and honest about its gaps", () => {
  const context = activeContextFromParts({
    workspace: "network",
    trader: { gasDay: "2026-09-14", deliveryProduct: "day-ahead", hubId: "NBP" },
    selection: {
      routeId: "ROUTE-1",
      resourceId: null,
    },
  });

  assert.equal(context.gasDay, "2026-09-14");
  assert.equal(activeContextKey(context).startsWith("network|2026-09-14|day-ahead|NBP"), true);

  // Selecting a different object changes the key; the same context is stable.
  const same = activeContextFromParts({
    workspace: "network",
    trader: { gasDay: "2026-09-14", deliveryProduct: "day-ahead", hubId: "NBP" },
    selection: {
      routeId: "ROUTE-1",
      resourceId: null,
    },
  });
  assert.equal(activeContextKey(same), activeContextKey(context));

  assert.deepEqual(ACTIVE_CONTEXT_GAPS, ["organization", "portfolio", "decision-case", "analysis-snapshot"]);
  for (const gap of ACTIVE_CONTEXT_GAPS) assert.ok(activeContextGapOwner(gap).startsWith("Wave"));
  // Results are not reproducible until the Analysis Snapshot exists; the product
  // must not imply otherwise.
  assert.equal(activeContextIsReproducible(), false);
  assert.equal(activeContextIsReproducible(["organization", "portfolio"]), true);

  const params = new URLSearchParams(
    "?workspace=network&task=exposure&gasDay=2026-09-14&product=day-ahead&hub=NBP&route=ROUTE-1",
  );
  for (const key of Object.values(ACTIVE_CONTEXT_QUERY_KEYS)) {
    if (key === "resource") continue;
    assert.ok(params.has(key), key);
  }
});

test("work modes change composition only", () => {
  assert.equal(WORK_MODE_GRANTS_AUTHORITY, false);
  assert.equal(workModes.length, 5);
  assert.deepEqual([...WORK_MODE_IDS], workModes.map((mode) => mode.id));

  const en = readJson("i18n/en.json");
  const zh = readJson("i18n/zh.json");
  const primaryIds = primaryWorkspaces.map((primary) => primary.id);

  for (const mode of workModes) {
    assert.ok(en[mode.labelKey] && zh[mode.labelKey], mode.id);
    assert.ok(mode.emphasis.length > 0, mode.id);
    for (const primary of mode.emphasis) assert.ok(primaryIds.includes(primary), mode.id);
    assert.ok(mode.question.length > 20, mode.id);
  }

  assert.equal(workModeComposition("trading-analysis").defaultPattern, "MONITOR");
  assert.equal(workModeComposition("administration").defaultPattern, "CONFIGURE");
});

test("the command palette is derived from the navigation, AI and utility registries", () => {
  const commands = buildPaletteCommands();
  const ids = commands.map((command) => command.id);
  assert.equal(new Set(ids).size, ids.length, "command ids must be unique");

  const navigation = navigationCommands();
  // The three areas and the two secondary pages, each with its tasks (web client design), then the utilities and their pages; every page
  // is reachable, either as a mode task or as a utility page.
  assert.deepEqual(
    navigation.filter((command) => /^navigate\.mode\.[a-z]+$/.test(command.id)).map((command) => command.target.mode),
    PRODUCT_MODES.map((mode) => mode.id),
  );
  assert.deepEqual(
    navigation.filter((command) => command.target.primary).map((command) => command.target.primary),
    primaryWorkspaces.filter((primary) => primary.commercial !== true).map((primary) => primary.id),
  );
  const reachable = new Set(navigation.map((command) => command.target.page));
  for (const page of workspacePageIds) {
    assert.ok(reachable.has(page) || PRODUCT_MODES.some((mode) => mode.tasks.some((task) => task.alsoPages?.includes(page))), page);
  }
  assert.deepEqual(
    aiCommands().map((command) => command.target.aiAction),
    [...AI_ACTION_KINDS],
  );
  assert.deepEqual(
    utilityCommands().map((command) => command.id),
    [
      "utility.access-identity",
      "utility.brief-morning",
      "utility.brief-eod",
      "utility.help",
      "utility.pop-out",
      "utility.multi-monitor-layout",
      "utility.link-channel-1",
      "utility.link-channel-2",
      "utility.link-channel-3",
      "utility.link-channel-4",
      "utility.unlink-window",
      "utility.reading-large",
      "utility.reading-standard",
      "utility.arrange-panels",
      "utility.report-problem",
      "utility.sign-out",
    ],
  );

  const en = readJson("i18n/en.json");
  const zh = readJson("i18n/zh.json");
  for (const command of commands) {
    assert.ok(en[command.labelKey], command.labelKey);
    assert.ok(zh[command.labelKey], command.labelKey);
  }

  // Ranking: prefix matches first, then substrings, bounded by the limit.
  const fixture = [
    { id: "a", label: "Market curves" },
    { id: "b", label: "Curves" },
    { id: "c", label: "Portfolio" },
  ] as const;
  const ranked = filterPaletteCommands(
    fixture.map((item) => ({
      id: item.id,
      group: "navigate" as const,
      labelKey: item.label,
      consequence: "read" as const,
      placement: "surface-local" as const,
      target: {},
    })),
    "cur",
    (command) => command.labelKey,
  );
  assert.deepEqual(ranked.map((command) => command.id), ["b", "a"]);
  const labelFor = (command: { labelKey: string }) => command.labelKey;
  assert.equal(filterPaletteCommands(commands, "zzzz", labelFor).length, 0);
  assert.equal(filterPaletteCommands(commands, "", labelFor).length, DEFAULT_PALETTE_LIMIT);
  assert.equal(commands.filter((c) => c.id.includes("opportunities")).length > 0, true);

  assert.equal(isPaletteShortcut({ key: "k", ctrlKey: true }), true);
  assert.equal(isPaletteShortcut({ key: "K", metaKey: true }), true);
  assert.equal(isPaletteShortcut({ key: "k" }), false);
  assert.equal(isPaletteShortcut({ key: "k", ctrlKey: true, shiftKey: true }), false);
  assert.equal(isPaletteDismissKey({ key: "Escape" }), true);
  assert.equal(isPaletteDismissKey({ key: "Enter" }), false);
});

test("HostCapabilities is the single owner of the host boundary (pure Web / PWA)", () => {
  // An empty scope (server render, a test) is a plain browser with nothing to rely on.
  assert.equal(resolveHostKind({}), "browser");
  assert.equal(resolveHostKind({ standalone: false }), "browser");
  assert.equal(resolveHostKind({ standalone: true }), "pwa");
  assert.deepEqual(hostCapabilities({}), {
    kind: "browser",
    notifications: false,
    multiWindow: false,
    windowManagement: false,
    broadcastChannel: false,
    pwaStandalone: false,
  });

  const installed = hostCapabilities({
    standalone: true,
    hasNotification: true,
    hasWindowOpen: true,
    hasScreenDetails: true,
    hasBroadcastChannel: true,
  });
  assert.deepEqual(installed, {
    kind: "pwa",
    notifications: true,
    multiWindow: true,
    windowManagement: true,
    broadcastChannel: true,
    pwaStandalone: true,
  });
  // Each capability reads its own probe, so a browser without the Window Management API still
  // pops windows out and syncs context.
  const tab = hostCapabilities({ hasWindowOpen: true, hasBroadcastChannel: true });
  assert.equal(tab.kind, "browser");
  assert.equal(tab.multiWindow, true);
  assert.equal(tab.broadcastChannel, true);
  assert.equal(tab.windowManagement, false);
  assert.equal(hostSupports("windowManagement", { hasScreenDetails: true }), true);
  assert.equal(hostSupports("windowManagement", {}), false);

  // The Tauri shell is retired for good: no marker, command bridge or invoke call may return to
  // the client, and the native bridge file is gone.
  const offenders = sourceFiles().filter((file) => {
    const source = readFileSync(new URL(`../src/${file}`, import.meta.url), "utf8");
    return (
      source.includes("__TAURI_INTERNALS__") ||
      source.includes("tauri.localhost") ||
      source.includes("@tauri-apps") ||
      source.includes('protocol === "tauri:"') ||
      /invoke(<[^>]*>)?\(\s*"/.test(source)
    );
  });
  assert.deepEqual(offenders, [], "Tauri detection/invocation must not return to the client");
  assert.equal(existsSync(new URL("../src/app/host/desktopCommands.ts", import.meta.url)), false);
  const hostSource = readWebSource("app/host/hostCapabilities.ts");
  assert.equal(/invokeNative|tryHostCommand|requireHostCommand|HOST_COMMANDS/.test(hostSource), false);
});

test("the shell primitive exposes exactly the shell vocabulary", () => {
  const tabs = readWebSource("components/ui/WorkspaceTabs.tsx");
  const marker = /export type ShellRegionMarker =([\s\S]*?);/.exec(tabs)?.[1] ?? "";
  assert.notEqual(marker, "", "WorkspaceTabs must declare the shell region marker union");
  const declared = [...marker.matchAll(/"([a-z-]+)"/g)].map((match) => match[1]);
  assert.deepEqual(declared.sort(), [...SHELL_REGIONS].sort());
  assert.match(tabs, /"data-shell-region": shellRegion/);
});
