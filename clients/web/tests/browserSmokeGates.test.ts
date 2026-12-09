/**
 * The browser acceptance gate must fail on the defects it has already measured.
 *
 * The map page's blank view was carried as a declared exemption and React's internal error as an
 * observation, so a green sweep did not prove those paths were usable. Both are repaired and their
 * exemptions are gone; the unrelated declared defects stay declared. This reads the harness source
 * because the harness itself needs a browser, a migrated database and a seeded identity to run.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";
import { readAppCss } from "./support/readAppCss.ts";

const HARNESS = new URL("../../../scripts/uat/browser_workflow_smoke.mjs", import.meta.url);
// Marker parsing is semantic; Git/editor CRLF must not change the gate.
const source = readFileSync(HARNESS, "utf8").replace(/\r\n/g, "\n");

function block(startMarker: string, endMarker: string): string {
  const start = source.indexOf(startMarker);
  assert.notEqual(start, -1, `missing marker: ${startMarker}`);
  const end = source.indexOf(endMarker, start + startMarker.length);
  assert.notEqual(end, -1, `missing marker after ${startMarker}: ${endMarker}`);
  return source.slice(start, end);
}

/** Top-level keys of one declared map, in source order. */
function declaredKeys(constantName: string): string[] {
  const body = block(`const ${constantName} = {`, "\n};");
  return [...body.matchAll(/^\s{2}([a-z_]+):/gm)].map((match) => match[1]);
}

/** The hub codes a declaration names, sorted: declarations may order hubs for display. */
function sortedHubCodes(source: string): string[] {
  return [...source.matchAll(/"([A-Z]+)"/g)].map((match) => match[1]).sort();
}

/**
 * Evaluate the harness's own refusal-attribution rules against a controlled registry.
 *
 * The functions are extracted from the harness source rather than reimplemented here, so this test
 * exercises the code the sweep actually runs: `requestPath` identifies an endpoint, and
 * `inducedReadRefusalFor` closes over the registry the test supplies.
 */
function loadInducedReadRefusalFor(refusals: Array<Record<string, unknown>>) {
  const declarations = [
    block("function requestPath(url) {", "\n}") + "\n}",
    block("function inducedReadRefusalFor(message) {", "\n}") + "\n}",
  ].join("\n");
  return runInNewContext(
    `${declarations}\n({ requestPath, inducedReadRefusalFor });`,
    { inducedReadRefusals: refusals, URL },
  ) as {
    requestPath: (url: string) => string;
    inducedReadRefusalFor: (message: {
      location: () => { url: string } | null;
      text: () => string;
    }) => Record<string, unknown> | null;
  };
}

test("no workspace is exempt from rendering its own page", () => {
  // The repaired map page was the one declared here; the declaration is gone with the repair.
  assert.equal(source.includes("KNOWN_NON_RENDERING_WORKSPACES"), false);

  const blankPageCheck = block("if (!state.pageVisible) {", "if (!state.lang");
  assert.match(blankPageCheck, /recordFailure\(\s*failures,\s*scope,/);
  assert.match(blankPageCheck, /no workspace page is displayed/);
  assert.equal(blankPageCheck.includes("recordObservation("), false);
});

test("a React internal error fails the run instead of joining the observations", () => {
  // The block ends at the next branch, which is now the scoped read-to-render check: the
  // contracts/orders surfaces stopped using the whole-page heuristic, so the weaker check below
  // is no longer the first thing after the React-error check.
  const reactCheck = block("if (state.reactErrors", "if (signal.readToRender) {");
  assert.match(reactCheck, /recordFailure\(\s*failures,\s*scope,/);
  // The captured stack stays in the failure, because the message alone names no renderer.
  assert.match(reactCheck, /state\.reactErrors\[0\]\.stack/);
  assert.equal(reactCheck.includes("recordObservation("), false);

  // The stack capture is still installed before the app loads.
  assert.match(source, /await installReactErrorStackCapture\(page\);/);
});

test("the repaired surfaces compare rendered rows with their own read, not with page copy", () => {
  // CI run 35996627042 failed contracts and orders as "the read returned 1 row(s) and the surface
  // renders none of them". The verdict came from a page-wide `n/a`/`unavailable` match and a row
  // count that treated an aggregate body as one row. Both surfaces now declare what their reads
  // return and which rendered rows are compared, by exact record id and within each group's own
  // selector, so one group's rows (or the page's copy) cannot stand in for another's.
  const signals = block("const SURFACE_SIGNALS = {", "\n};");
  assert.match(
    signals,
    /contracts: \{ heading: \/portfolio\|contract\/i, apiPath: "\/api\/route-cost\/upstream-contracts", readToRender: \[/,
  );
  assert.match(
    signals,
    /orders: \{ heading: \/portfolio\|order\/i, apiPath: "\/api\/projections\/portfolio-snapshot", readToRender: \[/,
  );
  for (const group of ["rowsPath", "recordIdField", "rowSelectors"]) {
    assert.ok(signals.includes(group), `the scoped groups declare ${group}`);
  }
  // A signal-level row selector would be dead configuration: the rows a group compares are the
  // ones its own selector collects.
  assert.doesNotMatch(signals, /rowSelector: /);
  // Display-text matching is gone: identity is the record's own id, carried by the row element.
  assert.doesNotMatch(signals, /identityFields|identityMode/);
  assert.match(signals, /recordIdField: "contract_id"/);
  assert.match(signals, /recordIdField: "order_observation_id"/);
  assert.match(signals, /recordIdField: "pnl_snapshot_id"/);
  // The orders empty states are declared markers of their own, not "any row in the table".
  assert.match(signals, /emptySelector: '\[data-empty-state="screen-orders"\]'/);
  assert.match(signals, /emptySelector: '\[data-empty-state="pnl-snapshots"\]'/);
  assert.doesNotMatch(signals, /orders: \{[^}]*live-summary/);

  // The scoped branch reads the surface's own endpoint in the session it holds, collects the
  // rows the surface actually rendered for each group's own selector (visibility-filtered, so a
  // hidden row is not evidence) and compares the two through the module: a failure names the
  // returned rows whose own id no rendered row carries.
  const scoped = block("if (signal.readToRender) {", "} else if (state.apiRows !== null && state.apiRows > 0) {");
  assert.match(scoped, /const groups = signal\.readToRender\.map\(\(group\) => readGroupRows\(state\.apiBody, group\)\)/);
  assert.match(scoped, /await page\.evaluate\(collectVisibleElements, \{\s*groups:/);
  assert.match(scoped, /evaluateReadToRender\(\{\s*status: state\.apiStatus,\s*groups,\s*evidence,/);
  assert.match(
    scoped,
    /for \(const detail of compared\?\.failures \?\? \[\]\) \{\s*recordFailure\(failures, scope, detail\);/,
  );
  // What the comparison could not measure is reported as an observation, from the comparison's
  // own result - never from a guess about the page's copy.
  assert.match(
    scoped,
    /for \(const detail of compared\?\.observations \?\? \[\]\) \{\s*recordObservation\(observations, `\$\{scope\}: \$\{detail\}`\);/,
  );

  // The weaker whole-page heuristic survives only for the surfaces that have not declared a
  // scoped contract, and it is no longer reachable from the repaired ones.
  const legacy = source.slice(source.indexOf("} else if (state.apiRows !== null && state.apiRows > 0) {"));
  assert.ok(legacy.includes("const rendersNothing"), "the weaker check is still the declared one");
  assert.ok(legacy.includes("|unavailable|no records|no data|"), "its page-wide heuristic is intact");
  const scopedIndex = source.indexOf("if (signal.readToRender) {");
  const heuristicIndex = source.indexOf("const rendersNothing");
  assert.ok(scopedIndex !== -1 && heuristicIndex > scopedIndex);
});

test("the declared defects name declared workspaces only, and the retired pages took theirs along", () => {
  const workspaces = [...block("const WORKSPACES = [", "];").matchAll(/"([a-z]+)"/g)].map(
    (match) => match[1],
  );
  // The Strategies and Assistant pages left with CP-00 (design basis 2, I.1).
  assert.ok(workspaces.length >= 14, "the sweep still declares its workspaces");
  for (const retired of ["strategy", "agents"]) assert.equal(workspaces.includes(retired), false, retired);

  for (const constant of ["KNOWN_FUNCTIONAL_GAPS", "KNOWN_SURFACE_DEFECTS"]) {
    for (const key of declaredKeys(constant)) {
      assert.ok(workspaces.includes(key), `${constant} names a declared workspace: ${key}`);
      assert.notEqual(key, "network", `${constant} must not exempt the repaired map page`);
    }
  }

  // The capability-catalogue gaps of Research → Data and the Assistant left with those pages; the
  // Research page is Reports now and carries no exemption.
  for (const key of ["agents", "research"]) {
    assert.equal(declaredKeys("KNOWN_FUNCTIONAL_GAPS").includes(key), false, `gap retired with its page: ${key}`);
  }
  // The Users table gap is retired, not moved: Admin -> Users is a DataGrid of every account the
  // read returns (accounts-first-run), and the sweep observed no gap there.
  assert.ok(!declaredKeys("KNOWN_FUNCTIONAL_GAPS").includes("access"), "the access gap is retired");
  assert.deepEqual(declaredKeys("KNOWN_SURFACE_DEFECTS"), []);

  // The capacity board's exemption is retired with its replacement, not moved: its rows are a
  // union of the `flows` and `capacity` reads, and the board's visible joined keys, stated total
  // and read state are compared with both reads (`joinedBoard`/`evaluateCapacityBoardJoin`), so a
  // served operating point the board does not render fails by its own key.
  assert.equal(declaredKeys("KNOWN_FUNCTIONAL_GAPS").includes("capacity"), false);
  assert.equal(declaredKeys("KNOWN_SURFACE_DEFECTS").includes("capacity"), false);

  // The market board's gap is retired for the same reason as the glossary's and the sources': it
  // was a statement about page copy ("every hub card renders n/a") produced while the probe read
  // `/api/market/observations`, an endpoint the market lane never calls. The board's own cards are
  // now compared with the market-context projection rows they priced (`quotedBoard`), so a card
  // that shows no price for a pair the read served fails by name.
  assert.equal(declaredKeys("KNOWN_FUNCTIONAL_GAPS").includes("market"), false);
  assert.equal(declaredKeys("KNOWN_SURFACE_DEFECTS").includes("market"), false);

  // The glossary exemption (measured 2026-09-19) is retired, not moved: it was a statement about
  // page copy, and the surface's term index and wiki article are now compared with the surface's
  // own read by exact term id, with its selection exercised as an interaction
  // (`glossaryTermSelectionInteraction`). A surface that renders no term fails by name.
  assert.equal(declaredKeys("KNOWN_FUNCTIONAL_GAPS").includes("glossary"), false);
  assert.equal(declaredKeys("KNOWN_SURFACE_DEFECTS").includes("glossary"), false);

  // The source center's exemption is retired the same way and for the same reason: "sources
  // return rows while the administration surface reports Total sources 0" was a statement about
  // the page's copy, and the surface's catalog is now compared with the registry read by exact
  // source id, with its selection and category filter exercised as an interaction
  // (`sourceCenterSelectionInteraction`). A row the read returned that the catalog does not render
  // - and a row the catalog renders that the read did not return - fails by name.
  assert.equal(declaredKeys("KNOWN_FUNCTIONAL_GAPS").includes("sources"), false);
  assert.equal(declaredKeys("KNOWN_SURFACE_DEFECTS").includes("sources"), false);

  // The session bootstrap's expected 401 is still the only allowed console error.
  assert.match(block("const ALLOWED_CONSOLE_ERRORS = [", "];"), /status of 401/);
});

test("the summary separates failures from observations", () => {
  // A declared gap or an unmeasurable check is reported, and the run is green only with no failure.
  assert.match(source, /ok: failures\.length === 0/);
  assert.match(source, /observations,/);
  assert.match(source, /functionalGapCount: functionalGaps\.length/);
});

test("each surface probe reads a route the product serves, not a path no endpoint declares", () => {
  // `contracts` asked for `/api/contracts/upstream?limit=5`, which no route declares: the 404 it
  // returned was the probe's own console error on six scopes, and the surface it was meant to
  // measure was never compared with its data. It now reads the upstream resource terms the shell
  // itself reads (`upstreamContracts` in the client). `tests/contract/test_browser_probe_paths.py`
  // holds the same paths against the application's declared GET surface.
  const signals = block("const SURFACE_SIGNALS = {", "\n};");
  assert.match(
    signals,
    /contracts: \{ heading: \/portfolio\|contract\/i, apiPath: "\/api\/route-cost\/upstream-contracts",/,
  );
  assert.doesNotMatch(signals, /apiPath: "\/api\/contracts\/upstream/);

  const client = readFileSync(new URL("../src/api/client.ts", import.meta.url), "utf8");
  assert.match(client, /"\/route-cost\/upstream-contracts"/);
});

test("the functional gate waits for the surface's own read to settle, and fails a stuck one", () => {
  // The gate judges a surface "after load", but it used to evaluate immediately: on CI run
  // 35966584093 it judged surfaces whose workspace batch was still in flight, so pending states
  // were reported as lingering loading copy and as rows the surface never rendered. Waiting for
  // the page's own published load state is the missing "after load"; it is not an exemption,
  // because a page that never settles is recorded as a failure.
  const settle = block("const settled = await page", "const state = await page.evaluate(() => ({");
  assert.match(settle, /dataset\.workspaceLoadState === "settled"/);
  assert.match(settle, /timeout: 20_000/);
  assert.match(settle, /recordFailure\(\s*failures,\s*settleScope,/);
  assert.match(settle, /the workspace read never settled/);
  assert.equal(settle.includes("recordObservation("), false);
  // A false-before-the-read-started boolean would let the sweep race the batch again.
  assert.equal(settle.includes("workspaceLoading"), false);
  // The text-based loading check stays, for the surfaces that are still loading after settling.
  assert.match(source, /"the surface still shows 'Loading workspace' after load"/);
});

test("the glossary term index is compared by term id, and its selection is exercised", () => {
  // The retirement of this surface's exemption has to be carried by measurements, not by its
  // absence: the term index is compared with the surface's own read (`/api/glossary`) by exact
  // `term_id`, in both languages and at every viewport, and the two-pane interaction the user
  // asked for is asserted as an interaction - the article must follow the clicked record.
  const signals = block("const SURFACE_SIGNALS = {", "\n};");
  assert.match(
    signals,
    /glossary: \{ heading: \/glossary\/i, apiPath: "\/api\/glossary\?limit=5", readToRender: \[\{ label: "glossary term index", rowsPath: "data", recordIdField: "term_id", rowSelectors: \['\[data-record="glossary-term"\]'\], emptySelector: '\[data-empty-state="glossary-terms"\]' \}\] \},/,
  );

  const interaction = block(
    "async function glossaryTermSelectionInteraction(",
    "\nexport async function runWorkflowSmoke()",
  );
  // A different term is selected: the click only counts because the choice is taken against the
  // read's own ids, by exact equality rather than by a rendered label or a page-wide substring.
  assert.match(interaction, /const next = terms\.find\(\(row\) => row\.id !== initialId\);/);
  assert.match(interaction, /const cardIndex = renderedIds\.indexOf\(next\.id\);/);
  assert.match(interaction, /await page\.locator\('\[data-record="glossary-term"\]'\)\.nth\(cardIndex\)\.click\(\);/);
  // The article must carry the clicked term's own record, and render that term's definition.
  assert.match(interaction, /getAttribute\("data-record-id"\) === id,/);
  assert.match(interaction, /article\.locator\("\.glossary-definition"\)/);
  assert.match(interaction, /if \(expected !== "" && definition !== expected\)/);
  // The index's filter is exercised on the selected term's own name: the one query whose expected
  // answer the read knows without the harness reimplementing the filter's matching rule.
  assert.match(interaction, /page\.locator\("\.glossary-left-rail input"\)\.first\(\)\.fill\(next\.term\)/);
  assert.match(interaction, /filtering the term index by '\$\{next\.term\}' hides the term its own read returned/);
  // A selection that does not reach the article, an article that opens on no returned term, and an
  // index that never rendered the term are failures, never observations.
  assert.match(interaction, /left the wiki article on/);
  assert.match(interaction, /which the glossary read did not return/);
  assert.match(interaction, /the term index renders no row for/);
  assert.equal(interaction.includes("recordObservation("), false);
  assert.match(source, /currentScope = "interaction\/glossary-term-selection";/);
  assert.match(source, /await glossaryTermSelectionInteraction\(page, failures\);/);

  // The markers the group and the interaction select are the glossary surface's own.
  const component = readFileSync(new URL("../src/components/GlossaryWiki.tsx", import.meta.url), "utf8");
  assert.match(component, /data-record="glossary-term"/);
  assert.match(component, /data-record-id=\{term\.term_id\}/);
  assert.match(component, /data-empty-state="glossary-terms"/);
  assert.match(component, /data-record="glossary-article"/);
  assert.match(component, /data-record-id=\{selectedTerm\?\.term_id\}/);
});

test("the source catalog is compared by source id, in the task that renders the whole read", () => {
  // The surface's declaration was page copy ("sources return rows while the administration surface
  // reports Total sources 0"), produced by a whole-page match over the first 400 characters that
  // could not see the table, name a row, or read the Chinese page. The registry read
  // (`GET /api/sources`, the route the client lane reads) is now compared with the catalog table
  // row by row, by each source's own `source_id`, and the surface's selection and category filter
  // are exercised as interactions.
  const signals = block("const SURFACE_SIGNALS = {", "\n};");
  const sources = block("sources: { heading: /source/i", "glossary: {");
  assert.match(sources, /apiPath: "\/api\/sources"/);
  assert.match(sources, /recordIdField: "source_id"/);
  assert.match(sources, /rowSelectors: \['\[data-record="source-row"\]'\]/);
  assert.match(sources, /emptySelector: '\[data-empty-state="source-rows"\]'/);
  // The surface opens on its priority queue, a filtered subset of the same read, so the group names
  // the catalog task: the comparison is never filtered rows against an unfiltered read.
  assert.match(sources, /taskTab: "source-tab-catalog"/);
  // The registry read is the catalog's whole row set, not a bound over one: a rendered row the read
  // did not return is a failure too, not only a row the read returned and the surface did not.
  assert.match(sources, /exactRows: true/);
  assert.doesNotMatch(sources, /rowLimit/);
  assert.doesNotMatch(signals, /apiPath: "\/api\/sources\?limit=5"/);

  // The declared task is activated before the evidence is collected and the task that was active is
  // restored afterwards, so the screenshot keeps showing the task the deep link opened. A task that
  // never becomes active, and a restore that fails, are failures rather than silent comparisons in
  // another task's rows.
  const scoped = block("if (signal.readToRender) {", "} else if (state.apiRows !== null && state.apiRows > 0) {");
  assert.match(scoped, /const restoreTab = await selectedTaskTabId\(page, tabId\);/);
  assert.match(scoped, /if \(await activateTaskTab\(page, tabId\)\) \{/);
  assert.match(scoped, /the '\$\{tabId\}' task never became the active one/);
  assert.match(scoped, /the sweep could not restore the '\$\{tabId\}' task/);
  assert.ok(
    scoped.indexOf("await activateTaskTab(page, tabId)") < scoped.indexOf("collectVisibleElements"),
    "the task is activated before the rows are collected",
  );
  const helpers = block("async function selectedTaskTabId(", "async function inspectSurfaceFunction(");
  assert.match(helpers, /aria-selected="true"/);
  assert.match(helpers, /timeout: 5_000/);
  assert.equal(helpers.includes("recordObservation("), false);

  const interaction = block(
    "async function sourceCenterSelectionInteraction(",
    "\nfunction catalogRendersExactly(",
  );
  // The catalog is compared in the surface's own task, by the read's ids in both directions: a row
  // the read returned but the catalog does not render, and a row the catalog renders that the read
  // did not return, are both failures - never a pass.
  assert.match(interaction, /if \(!\(await activateTaskTab\(page, "source-tab-catalog"\)\)\) \{/);
  assert.match(interaction, /not in the read/);
  assert.match(interaction, /the catalog does not render the sources its own read returned/);
  assert.match(interaction, /the detail panel opens on/);
  assert.match(interaction, /which the sources read did not/);
  // The selection is taken by exact id, not by a rendered label or an index into the page.
  assert.match(
    interaction,
    /page\.locator\(`\[data-record="source-row"\]\[data-record-id="\$\{next\.id\}"\]`\)/,
  );
  assert.match(interaction, /await row\.first\(\)\.locator\("\.source-row-select"\)\.click\(\);/);
  assert.match(interaction, /left the detail panel on/);
  assert.match(interaction, /detail\.locator\("h2"\)/);
  // The filter is exercised on a category the read itself declares for that row, and the expected
  // answer is the read's own rows of that category: the harness never reimplements the filter's
  // matching rule, and asking for "all" again must bring the whole read back.
  assert.match(
    interaction,
    /page\.locator\(`\[data-source-category="\$\{next\.category\}"\]`\)/,
  );
  assert.match(interaction, /the surface offers no category filter for/);
  assert.match(interaction, /its own read declares for '\$\{next\.id\}'/);
  assert.match(interaction, /did not leave exactly the rows its own read/);
  assert.match(interaction, /is not the one the surface reports as pressed/);
  assert.match(interaction, /asking for the 'all' category did not put the catalog back on every row/);
  assert.equal(interaction.includes("recordObservation("), false);
  // The interaction clicks the surface's own controls only: no ingestion run, no credential write.
  assert.equal(interaction.includes("requestSourceRun"), false);
  assert.equal(interaction.includes("saveProviderCredential"), false);
  assert.equal(interaction.includes("POST"), false);
  assert.match(source, /currentScope = "interaction\/source-center-selection";/);
  assert.match(source, /await sourceCenterSelectionInteraction\(page, failures\);/);

  // The bounded wait's predicate is serialised into the page, so it must be self-contained.
  const predicate = block("function catalogRendersExactly(", "\nexport async function runWorkflowSmoke()");
  assert.match(predicate, /document\.querySelectorAll\('\[data-record="source-row"\]'\)/);
  assert.equal(predicate.includes("renderedRowIds"), false);

  // The markers the group and the interaction select are the source surface's own.
  const component = readFileSync(new URL("../src/components/SourceCenter.tsx", import.meta.url), "utf8");
  assert.match(component, /data-record="source-row"/);
  assert.match(component, /data-record-id=\{source\.source_id\}/);
  assert.match(component, /data-empty-state="source-rows"/);
  assert.match(component, /data-record="source-detail"/);
  assert.match(component, /data-record-id=\{selectedSource\?\.source_id\}/);
  assert.match(component, /data-source-category=\{category\}/);
});

test("the market hub board is compared with the projection rows it priced, for the displayed context", () => {
  // The market surface carried a declared functional gap from the visual review ("market
  // observations return rows while every hub card renders n/a") while the probe read
  // `/api/market/observations` - an endpoint the market lane never calls - and the verdict came
  // from the page's own `n/a` copy. The numeric task (`curves`, the default landing view) prices
  // its hub board from `GET /api/projections/market-context`, the read the lane performs, so the
  // probe now reads that projection for the Active Context the shell displays and each card is
  // compared with the row it priced (`evaluateQuotedBoard`, whose negative cases run in
  // `readToRender.test.ts`).
  const signals = block("const SURFACE_SIGNALS = {", "\n};");
  const market = block("market: { heading: /market/i", "scenario: {");
  assert.match(market, /apiPath: "\/api\/projections\/market-context"/);
  assert.match(market, /displayedContext: "\[data-context-gas-day\]"/);
  assert.match(market, /hubScope: \["TTF", "NBP", "THE", "PEG", "ZTP", "PSV"\]/);
  // The lane's own read replaces the probe that read a different endpoint.
  assert.doesNotMatch(signals, /apiPath: "\/api\/market\/observations/);
  assert.doesNotMatch(market, /readToRender/);

  // The declared hub scope is the product's own declared scope, not a second list invented for the
  // sweep: both are the model's `MAJOR_MARKET_HUBS`.
  const model = readFileSync(
    new URL("../src/app/model/marketCockpitModel.ts", import.meta.url),
    "utf8",
  );
  const declaredHubs = sortedHubCodes(/hubScope: \[[^\]]*\]/.exec(market)?.[0] ?? "");
  assert.deepEqual(declaredHubs, ["NBP", "PEG", "PSV", "THE", "TTF", "ZTP"]);
  assert.deepEqual(sortedHubCodes(/MAJOR_MARKET_HUBS = \[[^\]]*\]/.exec(model)?.[0] ?? ""), declaredHubs);

  // The probe is issued for the context the surfaces are showing, composed the way the client lane
  // composes it - and a context that cannot be read is a failure, never a silent unfiltered read.
  const probe = block("const state = await page.evaluate(async (probe) => {", "if (!state.displayed) {");
  for (const attribute of ["data-context-gas-day", "data-context-product", "data-context-hub"]) {
    assert.ok(probe.includes(attribute), `the probe reads the displayed ${attribute}`);
  }
  assert.match(probe, /new URLSearchParams\(\{ gas_day: displayedContext\.gasDay \}\)/);
  assert.match(probe, /if \(displayedContext\.product && displayedContext\.product !== "all"\) \{/);
  assert.match(probe, /if \(displayedContext\.hub\) params\.set\("hub", displayedContext\.hub\);/);
  assert.match(probe, /contextProblem =/);
  assert.match(
    source,
    /if \(state\.contextProblem\) \{\s*recordFailure\(failures, scope, state\.contextProblem\);/,
  );
  // The omission rule the probe mirrors is the client's own projection-context mapping.
  const contextModel = readFileSync(
    new URL("../src/app/model/projectionContext.ts", import.meta.url),
    "utf8",
  );
  assert.match(
    contextModel,
    /context\.deliveryProduct === "all" \? \{\} : \{ product: context\.deliveryProduct \}/,
  );

  // The verdict is the pure rule's, and it is recorded as failures and observations - never read
  // out of the page's copy.
  const branch = block("} else if (signal.quotedBoard) {", "} else if (state.apiRows !== null");
  // The market lane reads its projection outside the workspace batch, so the batch's settled state
  // does not cover it: the sweep waits, bounded, for the surface to hold its own reading, and a
  // surface that never states one is a failure rather than a board judged mid-read.
  assert.match(branch, /const boardSettled = await page/);
  assert.match(branch, /displayed\.querySelector\("\[data-projection-as-of\]"\)/);
  assert.match(branch, /the market projection's own reading never reached the surface/);
  assert.match(branch, /await page\.evaluate\(collectQuotedBoard\)/);
  assert.match(branch, /marketBoardRows\(state\.apiBody, \{/);
  assert.match(branch, /hubScope: signal\.quotedBoard\.hubScope/);
  assert.match(branch, /evaluateQuotedBoard\(\{/);
  assert.match(branch, /asOf: state\.apiBody\?\.data\?\.as_of_utc \?\? null/);
  assert.match(
    branch,
    /for \(const detail of compared\?\.failures \?\? \[\]\) \{\s*recordFailure\(failures, scope, detail\);/,
  );
  assert.ok(
    source.indexOf("if (signal.readToRender) {") < source.indexOf("} else if (signal.quotedBoard) {"),
    "the market branch is not the read-to-render branch's fallback",
  );
  assert.ok(
    source.indexOf("} else if (signal.quotedBoard) {") < source.indexOf("const rendersNothing"),
    "the market surface no longer reaches the whole-page heuristic",
  );

  // The markers the board and the check select are the components' own.
  const terminal = readFileSync(new URL("../src/components/MarketTerminal.tsx", import.meta.url), "utf8");
  for (const marker of [
    // The board is a DataGrid (UX-03): row and table markers are declared as attribute maps.
    '"data-market-board": "hub-prices"',
    '"data-board-tenor": activeTenor',
    '"data-tenor": tenor',
    '"data-record": "market-hub-price"',
    '"data-record-slice": row.pricedSlice ?? undefined',
    '"data-record-id": row.recordId ?? undefined',
    "recordId: quote?.quote_id ?? row.latest?.observation_id ?? null",
    '"data-price-tenor": row.tenor',
    "data-price-hub-label",
    "data-price-value",
    "data-price-meta",
    "data-price-source",
  ]) {
    assert.ok(terminal.includes(marker), `the market board declares ${marker}`);
  }
  // The trading pages carry their own context controls (no longer the top bar).
  const topbar = readFileSync(new URL("../src/components/TradingContextControls.tsx", import.meta.url), "utf8");
  for (const attribute of [
    "data-context-gas-day={gasDay}",
    "data-context-product={deliveryProduct}",
    'data-context-hub={hubId ?? ""}',
  ]) {
    assert.ok(topbar.includes(attribute), `the shell displays ${attribute}`);
  }
  const strip = readFileSync(
    new URL("../src/components/ProjectionContextStrip.tsx", import.meta.url),
    "utf8",
  );
  assert.match(strip, /data-projection-as-of=\{asOf \?\? undefined\}/);
});

test("the refused-registry check refuses one read, and holds the surface to stating that failure", () => {
  // The Surface Center's recorded defect was that a failed registry read left it rendering "Total
  // sources 0" beside "No active warnings" - the copy of a measured zero, for a read that never
  // answered. The check
  // refuses exactly `GET /api/sources` through a route interception, requires the surface to
  // state the failure with no measurement and its own retry of the store's bounded path, then
  // removes the refusal and requires that retry to restore exactly the read the platform serves.
  const interaction = block(
    "async function sourceRegistryFailureInteraction(",
    "\nexport async function runWorkflowSmoke()",
  );

  // One path, one method, and it is the surface's own read: anything else on this path reaches the
  // application, and a non-GET there is continued rather than refused.
  assert.ok(
    source.includes("const SOURCES_READ_ROUTE = /\\/api\\/sources(\\?.*)?$/;"),
    "the refusal names the registry read alone",
  );
  assert.match(interaction, /await page\.route\(SOURCES_READ_ROUTE, handler\);/);
  assert.match(interaction, /if \(request\.method\(\) !== "GET"\) \{[\s\S]{0,200}await route\.continue\(\);/);
  // The interception is removed in the recovery half and again in the finally, so no later check
  // runs against a page whose registry read is still refused.
  assert.equal(interaction.match(/await page\.unroute\(SOURCES_READ_ROUTE, handler\)/g)?.length, 2);
  assert.match(interaction, /await page\.locator\("\[data-source-registry-retry\]"\)\.first\(\)\.click\(\);/);
  // The refused refusal and the recovery are decided by the same pure rules whose negative cases
  // run in the web suite (`readToRender.test.ts`), not by reading the page's copy.
  assert.match(interaction, /const refusedFailures = evaluateRefusedRegistry\(refused\);/);
  assert.match(interaction, /const recoveryFailures = evaluateRegistryRecovery\(/);
  // A check that measured nothing says so: the refusal must have reached the page it refused.
  assert.match(interaction, /if \(refusal\.refusals === 0\) \{/);
  assert.match(interaction, /the harness's own refusal never reached the page/);
  // Failures only: what the run could not measure is recorded at the call site as an observation.
  assert.equal(interaction.includes("recordObservation("), false);
  // The interaction clicks the surface's own retry control only: no ingestion run, no credential
  // write, and no method other than the GET it refuses.
  assert.equal(interaction.includes("requestSourceRun"), false);
  assert.equal(interaction.includes("saveProviderCredential"), false);
  assert.equal(/\bPOST\b/.test(interaction), false);
  assert.match(source, /currentScope = "interaction\/source-registry-failure";/);
  assert.match(source, /await sourceRegistryFailureInteraction\(page, failures\);/);

  // The console entry the browser reports for the harness's own refusal is attributed to that
  // exact request and reported as an observation - never added to the declared allowlist, which
  // still carries only the pre-login 401.
  const allowed = block("const ALLOWED_CONSOLE_ERRORS = [", "];");
  assert.equal(allowed.includes("503"), false, "the induced refusal is not an exemption");
  assert.match(source, /const induced = inducedReadRefusalFor\(message\);/);
  assert.match(source, /induced\.consoleEntries\.push\(/);
  assert.match(source, /function inducedReadRefusalFor\(message\) \{/);
  // Attribution is by the request the harness refused (origin and path), so a console error for
  // any other endpoint inside the same window stays a failure.
  assert.match(source, /function requestPath\(url\) \{/);
  assert.match(source, /requestPath\(url\) === requestPath\(refusal\.url\)/);

  // The markers the check selects are the source surface's own, and the failed state is the
  // surface's declared one.
  const component = readFileSync(new URL("../src/components/SourceCenter.tsx", import.meta.url), "utf8");
  assert.match(component, /data-source-registry-state=\{registryRead\.state\}/);
  assert.match(component, /data-registry-notice=\{read\.state\}/);
  assert.match(component, /data-source-registry-retry="true"/);
});

test("the capacity board's joined rows are compared with both reads, and its refusal is disclosed", () => {
  // The operating board's rows are a join of two reads, so the whole-page exemption is retired by
  // a joined-row comparison rather than by a single-read one: both read paths are declared and
  // read in the same session, and the board's visible keys, stated count and read state are
  // compared with the union through the pure rule whose negative cases run in
  // `readToRender.test.ts`. The refusal path stays pinned beside it: the harness refuses exactly
  // the board's capacity read, the board must state that a required read did not answer instead
  // of a joined zero, and its own retry of the store's bounded path must restore the reading.
  const signals = block("const SURFACE_SIGNALS = {", "\n};");
  assert.match(
    signals,
    /capacity: \{ heading: \/capacity\/i, apiPath: "\/api\/physical\/capacity", joinedBoard: \{/,
    "the board's own capacity read is still the probe's declared read",
  );
  assert.match(
    signals,
    /reads: \[\{ lane: "flows", path: "\/api\/physical\/flows" \}, \{ lane: "capacity", path: "\/api\/physical\/capacity" \}\]/,
    "the joined comparison declares both reads the board's rows come from",
  );
  assert.match(signals, /pageSize: 50/, "the declared page bound mirrors the surface's own");
  const joined = block("} else if (signal.joinedBoard) {", "} else if (state.apiRows !== null");
  assert.match(joined, /const board = await page\.evaluate\(collectCapacityOperatingBoard\);/);
  assert.match(
    joined,
    /const compared = evaluateCapacityBoardJoin\(\{\s*reads,\s*pageSize: signal\.joinedBoard\.pageSize,\s*board,/,
  );
  assert.match(joined, /for \(const detail of compared\?\.failures \?\? \[\]\) \{\s*recordFailure\(failures, scope, detail\);/);
  // Both reads are the client lane's own, so the comparison is made against the product's reads.
  const client = readFileSync(new URL("../src/api/client.ts", import.meta.url), "utf8");
  assert.ok(client.includes('"/physical/flows"') && client.includes('"/physical/capacity"'));

  const interaction = block(
    "async function capacityBoardFailureInteraction(",
    "\nexport async function runWorkflowSmoke()",
  );
  // One path, one method, and it is the board's own read: anything else on this path reaches the
  // application, and a non-GET there is continued rather than refused.
  assert.ok(
    source.includes("const CAPACITY_READ_ROUTE = /\\/api\\/physical\\/capacity(\\?.*)?$/;"),
    "the refusal names the board's capacity read alone",
  );
  assert.match(interaction, /await page\.route\(CAPACITY_READ_ROUTE, handler\);/);
  assert.match(interaction, /if \(request\.method\(\) !== "GET"\) \{[\s\S]{0,200}await route\.continue\(\);/);
  // The interception is removed in the recovery half and again in the finally, so no later check
  // runs against a page whose capacity read is still refused.
  assert.equal(interaction.match(/await page\.unroute\(CAPACITY_READ_ROUTE, handler\)/g)?.length, 2);
  assert.match(interaction, /await page\.locator\("\[data-capacity-board-retry\]"\)\.first\(\)\.click\(\);/);
  // The refused board and the recovery are decided by the same pure rules whose negative cases run
  // in the web suite (`readToRender.test.ts`), not by reading the page's copy.
  assert.match(interaction, /const refusedFailures = evaluateRefusedCapacityBoard\(refused\);/);
  assert.match(interaction, /const surface = await page\.evaluate\(collectCapacityOperatingBoard\);/);
  assert.match(interaction, /evaluateCapacityBoardRecovery\(surface, served\)/);
  // The recovery half reads the board's two own reads in the session it holds, and fails when
  // either could not be read rather than passing on half an answer.
  assert.match(interaction, /"\/api\/physical\/capacity"/);
  assert.match(interaction, /"\/api\/physical\/flows"/);
  assert.match(interaction, /did not both answer once the harness stopped/);
  // A check that measured nothing says so: the refusal must have reached the page it refused.
  assert.match(interaction, /if \(refusal\.refusals === 0\) \{/);
  assert.match(interaction, /the harness's own refusal never reached the page/);
  // Failures only: what the run could not measure is recorded at the call site as an observation.
  assert.equal(interaction.includes("recordObservation("), false);
  // The interaction clicks the board's own retry control only: no capacity, flow or reference
  // write is performed by the check.
  assert.equal(/\bPOST\b|\bPUT\b|\bPATCH\b|\bDELETE\b/.test(interaction), false);
  assert.match(source, /currentScope = "interaction\/capacity-board-failure";/);
  assert.match(source, /await capacityBoardFailureInteraction\(page, failures\);/);

  // The console entry the browser reports for the harness's own refusal is attributed to that
  // exact request and reported as an observation - never added to the declared allowlist.
  const allowed = block("const ALLOWED_CONSOLE_ERRORS = [", "];");
  assert.equal(allowed.includes("503"), false, "the induced refusal is not an exemption");
  assert.equal(
    source.match(/inducedReadRefusals\.push\(refusal\);/g)?.length,
    3,
    "the two path-based fixture refusals and the native exact-URL refusal are registered",
  );
  // The third entry is registered by the native helper's callback, from the URL and status the
  // helper is about to answer, and is exact-URL only: unlike the two broad fixtures it cannot
  // claim another point, the default-volume read or another error on the same endpoint.
  const nativeRegistration = block(
    "const registerNativeCapacityRefusal = (url, status) => {",
    "\n  };",
  );
  assert.match(nativeRegistration, /url,\s*status,/);
  assert.match(nativeRegistration, /exactUrl: true/);
  assert.match(nativeRegistration, /inducedReadRefusals\.push\(refusal\);/);
  assert.match(source, /onInducedReadRefusal: registerNativeCapacityRefusal/);

  // The markers the check selects are the board component's own.
  const component = readFileSync(
    new URL("../src/components/CapacityWorkspace.tsx", import.meta.url),
    "utf8",
  );
  for (const marker of [
    "data-capacity-read-state={boardRead.state}",
    "data-capacity-notice={read.state}",
    'data-capacity-board-retry="true"',
    // The board is a DataGrid: its rows carry the record markers through rowAttributes.
    '"data-record": "capacity-point"',
    '"data-record-id": row.key',
    "data-empty-state={boardEmptyState.marker}",
    'data-capacity-board-filters={filtersApplied ? "applied" : "none"}',
    "data-capacity-board-sort={sort}",
    "data-capacity-board-count={`${filteredRows.length}/${operatingRows.length}`}",
    "data-capacity-page-start={pageStart}",
  ]) {
    assert.ok(component.includes(marker), `the operating board declares ${marker}`);
  }
  const collector = readFileSync(
    new URL("../../../scripts/uat/readToRender.mjs", import.meta.url),
    "utf8",
  );
  for (const marker of [
    'data-empty-state="capacity-operating-points"',
    'data-empty-state="capacity-filter-no-match"',
    "[data-capacity-board-count]",
    "[data-capacity-board-filters]",
    "[data-capacity-board-sort]",
    "[data-capacity-page-start]",
  ]) {
    assert.ok(collector.includes(marker), `the board's markers include ${marker}`);
  }
});

test("the native capacity refusal is attributed only to its exact query and its 503", () => {
  // The native panel's fixture refuses exactly one capacity read for one explicit point. Its
  // console entry must be attributed by the complete request URL and the status the fixture
  // answered, because the same endpoint also serves other points and the default-volume read
  // during the sweep. The rules below are the harness's own functions, extracted from its source
  // and evaluated against a controlled registry - not a second implementation of them.
  const nativeUrl =
    "http://127.0.0.1:8000/api/physical/capacity"
    + "?point_id=UAT-NATIVE-CONTEXT-ERROR&quantity_basis=native&limit=2000";
  const nativeRefusal = {
    url: nativeUrl,
    status: 503,
    exactUrl: true,
    // The helper closes its active window in its own finally; exact-URL attribution deliberately
    // survives a console entry the browser reports after that cleanup.
    active: false,
    refusals: 1,
    consoleEntries: [],
  };
  const failureText =
    "Failed to load resource: the server responded with a status of 503 (Service Unavailable)";
  const message = (url: string | null, text = failureText) => ({
    location: () => (url === null ? null : { url }),
    text: () => text,
  });
  const { requestPath, inducedReadRefusalFor } = loadInducedReadRefusalFor([nativeRefusal]);

  assert.equal(
    requestPath(nativeUrl),
    "http://127.0.0.1:8000/api/physical/capacity",
    "the harness's requestPath identifies the endpoint without its exact query",
  );
  assert.equal(
    inducedReadRefusalFor(message(nativeUrl)),
    nativeRefusal,
    "the fixture's exact native point query and its 503 are attributed to it",
  );

  const notThisRefusal: Array<[string, string | null, string?]> = [
    ["a different point", nativeUrl.replace("UAT-NATIVE-CONTEXT-ERROR", "UAT-NATIVE-CONTEXT")],
    ["the default-volume read", nativeUrl.replace("quantity_basis=native", "quantity_basis=default")],
    ["a different path", nativeUrl.replace("/api/physical/capacity", "/api/physical/flows")],
    ["a missing URL", null],
    [
      "a 500 on the same URL",
      nativeUrl,
      "Failed to load resource: the server responded with a status of 500 (Internal Server Error)",
    ],
    ["a 503 without the failure text", nativeUrl, "the server answered 503"],
  ];
  for (const [label, url, text] of notThisRefusal) {
    assert.equal(
      inducedReadRefusalFor(message(url, text)),
      null,
      `the exact native refusal must not claim ${label}`,
    );
  }

  // An older path-based fixture for the same endpoint is consulted after the exact entry, so it
  // cannot claim the native fixture's own console error even though its path matches.
  const olderPathRefusal = {
    url: nativeUrl.replace("limit=2000", "limit=500"),
    status: 503,
    active: false,
    refusals: 1,
    consoleEntries: [],
  };
  assert.equal(
    loadInducedReadRefusalFor([olderPathRefusal, nativeRefusal]).inducedReadRefusalFor(
      message(nativeUrl.replace("UAT-NATIVE-CONTEXT-ERROR", "UNRELATED-POINT")),
    ),
    null,
    "an older default-volume fixture cannot claim another native point's error",
  );
  assert.equal(
    loadInducedReadRefusalFor([olderPathRefusal, nativeRefusal]).inducedReadRefusalFor(
      message(nativeUrl),
    ),
    nativeRefusal,
    "an exact entry is consulted before a path entry for the same endpoint",
  );
});

test("path-based induced refusals keep their broad matching without becoming a 503 wildcard", () => {
  const broadUrl = "http://127.0.0.1:8000/api/sources?limit=5";
  const broadRefusal = {
    url: broadUrl,
    status: 503,
    active: true,
    refusals: 1,
    consoleEntries: [],
  };
  const message = (
    url: string,
    text = "Failed to load resource: the server responded with a status of 503",
  ) => ({
    location: () => ({ url }),
    text: () => text,
  });
  const { inducedReadRefusalFor } = loadInducedReadRefusalFor([broadRefusal]);

  assert.equal(
    inducedReadRefusalFor(message("http://127.0.0.1:8000/api/sources?limit=50")),
    broadRefusal,
    "an old fixture still matches its own endpoint when the query changes",
  );
  assert.equal(
    inducedReadRefusalFor(message("http://127.0.0.1:8000/api/sources/UAT/run")),
    null,
    "a path-based refusal does not widen to a different endpoint",
  );
  // There is no status-only wildcard: an unrelated 503 with no registered refusal remains a
  // console error, and the declared allowlist still carries only the pre-login 401.
  assert.equal(
    loadInducedReadRefusalFor([]).inducedReadRefusalFor(
      message("http://127.0.0.1:8000/api/physical/capacity?limit=5"),
    ),
    null,
    "a 503 without a registered induced refusal stays a console error",
  );
});

test("the route-state badges are rendered and measured in every language and viewport", () => {
  // CI 36428725740 measured the Chinese candidate pill as white on `#0ea5e9` (2.77 against the
  // 4.5 the product requires) on a run whose seeded data happened to place a candidate path. The
  // overlay's legend and pills only exist when the data does, so a later run without a candidate
  // could stay green without ever rendering the badge it failed on. The sweep now mounts the
  // overlay's own pill markup with the app's own translated labels inside the displayed network
  // page, runs axe scoped to exactly that fixture, screenshots it, removes it again, and holds
  // the measured colours and boxes to the pure verdict whose negative cases run in
  // `readToRender.test.ts`.
  const check = block(
    "async function inspectRouteBadgeStates(",
    "\nasync function inspectWorkspace(",
  );
  // The labels are the app's own translations, read from the i18n files the client bundles: the
  // fixture cannot measure a label the harness invented, and a language without labels fails.
  assert.match(check, /const labels = routeStateLabels\(language\);/);
  const labels = block("function routeStateLabels(", "\n}");
  assert.match(labels, /"clients", "web", "src", "i18n", language\.i18n/);
  assert.match(labels, /home\.route_state\.\$\{state\}/);
  const languages = block("const LANGUAGES = [", "];");
  assert.match(languages, /id: "en", htmlPrefix: "en", i18n: "en\.json"/);
  assert.match(languages, /id: "zh-CN", htmlPrefix: "zh", i18n: "zh\.json"/);
  // Mounted, axe-checked in its own declared context, screenshotted, removed again.
  assert.match(check, /await page\.evaluate\(mountRouteBadgeFixture, \{ labels \}\)/);
  assert.match(check, /axeViolations\(page, `\[\$\{ROUTE_BADGE_FIXTURE_ATTRIBUTE\}\]`\)/);
  assert.match(check, /network-route-state-pills\.png/);
  assert.match(check, /await page\.evaluate\(removeRouteBadgeFixture\)/);
  assert.match(check, /evaluateRouteBadgeContrast\(\{\s*fixture,\s*labels,/);
  // The verdict's failures are failures and its measurements are observations.
  assert.match(
    check,
    /for \(const detail of measuredObservations\) \{\s*recordObservation\(observations, `\$\{scope\}: \$\{detail\}`\);/,
  );
  assert.match(check, /for \(const detail of measured\) \{\s*recordFailure\(failures, scope, detail\);/);
  // The check runs for the network page only, before the app's own page screenshot, and its
  // measurement travels in the run's results.
  const workspaceCheck = source.slice(source.indexOf("async function inspectWorkspace("));
  const call = workspaceCheck.indexOf('workspace === "network"');
  assert.notEqual(call, -1, "the badge check is declared for the network workspace");
  assert.match(
    workspaceCheck.slice(call, call + 400),
    /await inspectRouteBadgeStates\(page, language, viewport, failures, observations\)/,
  );
  const screenshot = workspaceCheck.indexOf("await page.screenshot({");
  assert.ok(call < screenshot, "the badge check precedes the page screenshot");
  assert.match(workspaceCheck, /routeStateBadges,/);

  // The fixture mounts the route-state pill markup, and the CSS the check measures is the
  // stylesheet being built.
  const collector = readFileSync(
    new URL("../../../scripts/uat/readToRender.mjs", import.meta.url),
    "utf8",
  );
  assert.match(collector, /"resource-route-state-pill " \+ state/);
  assert.match(collector, /\[data-uat-route-state-fixture\]/);
  const css = readAppCss();
  assert.match(css, /\.resource-route-state-pill\.candidate \{\s*background: var\(--ds-badge-candidate-bg\);/);

  // No axe exclusion, no disabled rule, no lowered threshold: the scoped run keeps the same
  // pinned axe-core, rule set and tag list as the whole-page sweep.
  const axe = block("async function axeViolations(", "\n}\n");
  assert.match(axe, /values: \["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"\]/);
  assert.equal(/exclude|threshold|disableRules/.test(axe), false);
  assert.equal(source.includes("disableRules"), false);
});

test("full-registry checks use the test-source opt-in and restore normal screenshots", async () => {
  const helper = block("async function setCatalogTestSources(", "/**\n * The functional check");
  const setCatalogTestSources = runInNewContext(`${helper}; setCatalogTestSources`);
  let checked = false;
  const page = {
    locator: () => ({
      count: async () => 1,
      isChecked: async () => checked,
      setChecked: async (value: boolean) => { checked = value; },
    }),
  };
  const previous = await setCatalogTestSources(page, true);
  assert.equal(previous, false);
  assert.equal(checked, true);
  await setCatalogTestSources(page, previous);
  assert.equal(checked, false);
  assert.equal(await setCatalogTestSources({ locator: () => ({ count: async () => 0 }) }, true), null);

  const functional = block("if (signal.readToRender) {", "} else if (signal.quotedBoard) {");
  assert.ok(functional.indexOf("setCatalogTestSources(page, true)") < functional.indexOf("collectVisibleElements"));
  assert.match(functional, /setCatalogTestSources\(page, restoreTestSources\)/);
  const selection = block("async function sourceCenterSelectionInteraction(", "\nfunction catalogRendersExactly(");
  assert.match(selection, /test sources must have an explicit opt-in and be hidden by default/);
  assert.match(selection, /waitForFunction\(catalogRendersExactly, dailyIds/);
  assert.match(selection, /setCatalogTestSources\(page, true\)/);
  const recovery = block("async function sourceRegistryFailureInteraction(", "\nasync function ");
  assert.ok(recovery.indexOf("setCatalogTestSources(page, true)") < recovery.indexOf(".waitForFunction(registryRecovered"));
});
