// Whole-product browser acceptance for the current main ref.
//
// Requires:
// - development/test API on :8000 backed by migrated PostgreSQL
// - Vite dev server on :3000
// - preview/UAT fixtures plus scripts/uat/seed_browser_identity.py
// - Playwright + axe-core (CI installs exact versions outside the repo)
//
// The sweep is deliberately evidence-oriented: every declared workspace is
// rendered in English and Mandarin at 1440x900, 1920x1080, and 390x844,
// checked with axe, checked for document-level horizontal overflow, and
// captured as a screenshot. It does not convert unavailable/licensed data into
// a pass; it only verifies the UI state that the authenticated seeded runtime
// actually exposes.
import { createRequire } from "node:module";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
  collectCapacityOperatingBoard,
  collectVisibleElements,
  collectQuotedBoard,
  evaluateCapacityBoardJoin,
  evaluateCapacityBoardRecovery,
  evaluateRefusedCapacityBoard,
  evaluateRefusedRegistry,
  evaluateRegistryRecovery,
  evaluateRouteBadgeContrast,
  evaluateReadToRender,
  evaluateQuotedBoard,
  marketBoardRows,
  mountRouteBadgeFixture,
  readGroupRows,
  readSourceLabel,
  removeRouteBadgeFixture,
  ROUTE_BADGE_FIXTURE_ATTRIBUTE,
  ROUTE_BADGE_STATES,
} from "./readToRender.mjs";
import { inspectNativeCapacityInteraction } from "./nativeCapacityInteraction.mjs";
import { inspectReferenceIndexInteraction } from "./referenceIndexInteraction.mjs";
import { readStripShape, situationStripInteraction, stripShapeProblems } from "./situationStrip.mjs";
import { contractKindsInteraction } from "./contractKindsInteraction.mjs";
import { operationsRowClippingCheck } from "./operationsRowClipping.mjs";
import { chartFitCheck } from "./chartFit.mjs";
import { boardFigureFitCheck } from "./boardFigureFit.mjs";
import { wholeBookFitCheck } from "./wholeBookFit.mjs";
import { checkPageContract, ENUM_RULE_EXEMPT_ROUTES, findIdInputs, findVisibleEnums, ID_INPUT_EXEMPT_ROUTES, JSON_UPLOAD_PENDING_REMOVAL, measurePhoneOverflow, PHONE_ROUTES, PURPOSE_ROUTES } from "./phoneOverflow.mjs";

const require = createRequire(import.meta.url);
const { chromium } = require(
  process.env.EUROGAS_UAT_PLAYWRIGHT_PATH
    ? path.resolve(process.env.EUROGAS_UAT_PLAYWRIGHT_PATH)
    : "playwright",
);
const axePath =
  process.env.EUROGAS_UAT_AXE_PATH || require.resolve("axe-core/axe.min.js");
const axeSource = readFileSync(axePath, "utf8");

const BASE = process.env.EUROGAS_UAT_BASE_URL || "http://127.0.0.1:3000";
const OUTPUT_DIR =
  process.env.EUROGAS_UAT_OUTPUT_DIR ||
  path.resolve("artifacts", "uat-browser");
const LANGUAGE_STORAGE_KEY = "eurogas.language.v1";
// Set only when a person picks a language on the device (clients/web/src/i18n/language.ts).
const LANGUAGE_CHOSEN_KEY = "eurogas.language.chosen.v1";
const REPO_ROOT = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
  "..",
);

const WORKSPACES = [
  "network",
  "capacity",
  "market",
  "scenario",
  "contracts",
  "review",
  "orders",
  "sources",
  "glossary",
  "runtime",
  "settings",
  "manual",
  "access",
  "research",
];

/**
 * Page addresses whose task now lives on another page's layout. `capacity` was the Desk's
 * "Outages & capacity"; it is the Network page's panel beside the map (Capacity tab), and its
 * operating board is still compared with both of its reads there.
 */
const MERGED_WORKSPACE_LAYOUT = { capacity: "network" };

const LANGUAGES = [
  { id: "en", htmlPrefix: "en", i18n: "en.json" },
  { id: "zh-CN", htmlPrefix: "zh", i18n: "zh.json" },
];

const VIEWPORTS = [
  // 1366 x 768 is the common corporate laptop and the narrowest desktop: the top bar once
  // overlapped there. A flex layout that holds at 1366 and 1920 holds between them.
  { id: "laptop-1366", width: 1366, height: 768 },
  { id: "desktop-1920", width: 1920, height: 1080 },
  { id: "narrow-390", width: 390, height: 844 },
];

/**
 * The sweep's parts after the per-workspace pages. Hosted CI runs the sweep as parallel shards
 * (`scripts/uat/browser_shards.json`, selected with EUROGAS_UAT_SHARD); every workspace and every
 * stage belongs to exactly one shard, so the shards together run what one whole run does. With no
 * shard selected the whole sweep runs in one process, as before.
 */
const SWEEP_STAGES = ["phone-overflow", "interactions"];

export function shardCoverageProblems(shards, workspaces = WORKSPACES, stages = SWEEP_STAGES) {
  const problems = [];
  const owners = new Map();
  for (const [name, shard] of Object.entries(shards)) {
    for (const item of [...(shard.workspaces || []), ...(shard.stages || [])]) {
      if (!workspaces.includes(item) && !stages.includes(item)) {
        problems.push(`shard ${name} names ${item}, which is neither a workspace nor a stage`);
      }
      if (owners.has(item)) problems.push(`${item} is in shards ${owners.get(item)} and ${name}`);
      owners.set(item, name);
    }
  }
  for (const item of [...workspaces, ...stages]) {
    if (!owners.has(item)) problems.push(`${item} is in no shard`);
  }
  return problems;
}

function selectedShard() {
  const name = process.env.EUROGAS_UAT_SHARD || "";
  if (!name) return { name: null, workspaces: WORKSPACES, stages: SWEEP_STAGES };
  const { shards } = JSON.parse(
    readFileSync(new URL("./browser_shards.json", import.meta.url), "utf8"),
  );
  const problems = shardCoverageProblems(shards);
  if (problems.length) throw new Error(`browser_shards.json: ${problems.join("; ")}`);
  const shard = shards[name];
  if (!shard) throw new Error(`EUROGAS_UAT_SHARD=${name} is not declared in browser_shards.json`);
  return {
    name,
    // Kept in the declared order, so a shard sweeps its pages in the order a whole run does.
    workspaces: WORKSPACES.filter((workspace) => (shard.workspaces || []).includes(workspace)),
    stages: SWEEP_STAGES.filter((stage) => (shard.stages || []).includes(stage)),
  };
}


/**
 * What each workspace must show, and where the data it shows comes from.
 *
 * `heading` is matched against the displayed page's own heading, so a deep link that lands on a
 * different surface fails instead of being screenshotted as if it were the requested one.
 * `apiPath` is read from the same session the browser holds.
 *
 * A surface whose own read can be compared row by row declares `readToRender` (see
 * `readToRender.mjs`). Each group names the path the rows have in the read's payload, the payload
 * field that carries each row's record id, and the selector the surface renders those rows under
 * (`data-record` kinds carrying `data-record-id`), so a returned row is compared only with its own
 * group's rendered rows - by exact id, never by page copy. `rowLimit` mirrors the bound the
 * surface itself applies, and `emptySelector` names the surface's own declared empty state
 * (`data-empty-state`), used when the read is a successful, measured zero.
 *
 * `taskTab` names the surface's own task (its tab element id) that renders the rows the group
 * declares. It exists because a surface may open on a task that *filters* the rows its read
 * returned: the Source Center opens on its priority queue, which shows only the sources needing
 * attention, so comparing those rows with the unfiltered registry read would fail a surface that
 * is rendering exactly what its task means to render. The sweep activates the declared task
 * before it collects evidence and restores the task that was active afterwards, so the screenshot
 * still shows the task the deep link opened. `exactRows` marks a read that is the surface's whole
 * row set rather than a bound over one, so a rendered row the read did not return fails too.
 *
 * `displayedContext` names the shell element that states the Active Context the surfaces are
 * showing (`data-context-gas-day`/`-product`/`-hub`). A signal that declares it has its probe read
 * composed for exactly that context, the way the client lane composes it: a surface filtered to a
 * focused hub or product is then compared with a payload read for the same context rather than with
 * an unfiltered read from another context.
 *
 * `quotedBoard` declares the market workspace's numeric hub board: the hub scope it prices
 * (`hubScope`), the cells that carry a price and the row they priced (`data-record="market-hub-price"`
 * with its own id and slice), the tenor the board displays (`data-board-tenor`, held to the active
 * tenor tab) and the projection as-of it states. Its verdict is `evaluateQuotedBoard`; see
 * `readToRender.mjs` for the rules it enforces.
 *
 * `joinedBoard` declares a surface whose rows are the *union* of two reads (`reads`, each lane's
 * own path) rendered one bounded page at a time (`pageSize`, the surface's own bound). Both reads
 * are made in the same session and the surface's visible row keys, stated count, filter and sort
 * context are compared with the union through `evaluateCapacityBoardJoin`: a joined key the
 * surface does not render, a key neither read joined, a read the runtime database did not answer
 * and a total the reads cannot account for all fail by name.
 *
 * A surface without `readToRender`, `quotedBoard` or `joinedBoard` keeps the older whole-page
 * check: it is weaker, and it is why the declared functional gaps below stay declared.
 */
const SURFACE_SIGNALS = {
  network: { heading: /network|market/i, apiPath: "/api/reference-network/edges?limit=5" },
  // The capacity workspace's operating board is a union of two reads keyed `point_id:direction`
  // (`flows` and `capacity`), so it is compared with both rather than with either row list.
  capacity: { heading: /capacity/i, apiPath: "/api/physical/capacity", joinedBoard: { reads: [{ lane: "flows", path: "/api/physical/flows" }, { lane: "capacity", path: "/api/physical/capacity" }], pageSize: 50 } },
  // The market workspace's numeric task (`curves`, the default landing view) prices its hub board
  // from the market-context projection the market lane reads - not from `/api/market/observations`,
  // which the lane never calls. `displayedContext` names the shell element that states the Active
  // Context the surfaces are showing, so the probe reads that projection for the *displayed* gas
  // day, product and hub; `quotedBoard` declares the hub scope the board prices and how its cards
  // are compared with the rows they name.
  // The board and its context controls are on Prices; the market opens on Board, which has
  // neither, so the signal names the task it measures.
  market: { heading: /market/i, task: "curves", apiPath: "/api/projections/market-context", displayedContext: "[data-context-gas-day]", quotedBoard: { hubScope: ["NBP", "TTF", "ZTP", "THE", "PVB"] } },
  scenario: { heading: /decision/i, apiPath: "/api/decision-cases?limit=5" },
  // Match the client's upstream-terms read; this endpoint has no limit parameter. One persisted
  // contract is rendered in two places - the pool row the Portfolio Overview task draws from the
  // projection's `resources` slice, and the contract library row - and both carry the contract's
  // own id (`portfolio_resource_from_contract` maps `contract_id` to `resource_id`), so one group
  // covers both views. `rowLimit` 25 mirrors the overview's own bound. The deep link lands on the
  // overview task, which declares no empty-state row, so an empty read is reported as unmeasured
  // rather than against an empty state this view does not render. The overview now folds the
  // pool under "Supply allocation", so the probe measures the contract library (Deals →
  // Contracts), where the same contracts are the page's subject.
  contracts: { heading: /portfolio|contract/i, apiPath: "/api/route-cost/upstream-contracts", readToRender: [{ label: "upstream contracts", rowsPath: "data", recordIdField: "contract_id", rowSelectors: ['[data-record="portfolio-resource"]', '[data-record="upstream-contract"]'], rowLimit: 25 }] , task: "resources" },
  // Compare the Review workspace's actual projection and its bounded history rows.
  // Unrelated unavailable evidence elsewhere on the page must not turn a rendered decision
  // into a missing-row finding; exact record identity is the authority.
  review: { heading: /review|decision/i, apiPath: "/api/projections/review-context", readToRender: [{ label: "review decisions", rowsPath: "data.slices.decisions", recordIdField: "decision_id", rowSelectors: ['[data-record="review-decision"]'], emptySelector: '[data-empty-state="review-decisions"]', rowLimit: 12 }] },
  // The orders surface renders the rows of the portfolio projection it reads in its own workspace
  // batch (`screen_orders`/`pnl_snapshots`), not the legacy live-summary aggregate the probe used
  // to read: an aggregate is not a row set. `rowLimit` 8 mirrors the PnL table's own bound.
  orders: { heading: /portfolio|order/i, apiPath: "/api/projections/portfolio-snapshot", readToRender: [{ label: "screen orders", rowsPath: "data.slices.screen_orders", recordIdField: "order_observation_id", rowSelectors: ['[data-record="screen-order"]'], emptySelector: '[data-empty-state="screen-orders"]' }, { label: "pnl snapshots", rowsPath: "data.slices.pnl_snapshots", recordIdField: "pnl_snapshot_id", rowSelectors: ['[data-record="pnl-snapshot"]'], emptySelector: '[data-empty-state="pnl-snapshots"]', rowLimit: 8 }] },
  // The Source Center's own read: `GET /api/sources` answers the whole static registry (24
  // registered sources, no page parameter), which the client lane reads unbounded as well. The
  // surface opens on its priority queue - the sources needing attention, a *filtered* subset - so
  // the group declares the catalog task (`source-tab-catalog`), whose category filter is "all" and
  // whose table therefore renders every row the read returned. Comparing the queue against the
  // unfiltered read would be the "filtered UI against unfiltered rows" mistake; `exactRows` holds
  // the catalog to the whole read in both directions, so a missing, hidden or foreign row fails by
  // its own id.
  sources: { heading: /source/i, apiPath: "/api/sources", readToRender: [{ label: "registered sources", rowsPath: "data", recordIdField: "source_id", rowSelectors: ['[data-record="source-row"]'], emptySelector: '[data-empty-state="source-rows"]', taskTab: "source-tab-catalog", exactRows: true }] },
  // The glossary surface's own read (`api.glossary` in the client) answers the whole term
  // catalogue; the probe reads the same route bounded to five terms, so every term it returns must
  // be one the left term index rendered - by the term's own id, in both languages. The surface
  // bounds its own list at 40 terms, which five cannot exceed, and it renders its declared empty
  // state (`data-empty-state="glossary-terms"`) when it has no terms at all.
  glossary: { heading: /glossary/i, apiPath: "/api/glossary?limit=5", readToRender: [{ label: "glossary term index", rowsPath: "data", recordIdField: "term_id", rowSelectors: ['[data-record="glossary-term"]'], emptySelector: '[data-empty-state="glossary-terms"]' }] },
  // Runtime opens on Health (#26): every source the pipeline-health read returns must be a row of
  // the pipeline table, by the source's own name, or the table states its declared empty state.
  runtime: { heading: /runtime/i, apiPath: "/api/runtime/pipeline-health", readToRender: [{ label: "pipeline health sources", rowsPath: "data.sources", recordIdField: "source_name", rowSelectors: ['[data-record="pipeline-source"]'], emptySelector: '[data-empty-state="pipeline-sources"]' }] },
  settings: { heading: /settings/i, apiPath: "/api/runtime/release" },
  manual: { heading: /manual/i, apiPath: null },
  access: { heading: /access/i, apiPath: "/api/access/users" },
  // Research is Reports since CP-00 (the Strategies, Data and Assistant pages left).
  // Its catalogue read is one document (the section menu), not a row set, so the generic
  // rows-rendered probe does not apply; the page is held by its heading and the axe pass.
  research: { heading: /research|report/i, apiPath: null },
};

/**
 * Functional gaps this run already knows about: a surface whose read returns rows while the
 * surface renders none. Declared with the reason so the number is visible in every summary, and so
 * a *new* one fails the run rather than joining a silent list.
 */
const KNOWN_FUNCTIONAL_GAPS = {
  // The market hub board's gap was retired rather than moved: the declaration came from the visual
  // review while the probe read `/api/market/observations` - an endpoint the market lane does not
  // read - and the whole-page check could only match the page's own `n/a` copy. The board's cards
  // are now compared with the rows of the market-context projection they priced (`quotedBoard`),
  // for the displayed context and tenor, so a card that renders `n/a` for a served pair fails by
  // name.
  // The operating board's gap was retired the same way: its rows are a union of two reads, and the
  // board's visible joined keys, stated total and read state are now compared with both
  // (`joinedBoard`, `evaluateCapacityBoardJoin`), so a served operating point the board does not
  // render fails by its own `point_id:direction` key.
  // The capability-catalogue gaps of Research → Data and the Assistant left with those pages
  // (CP-00).
};

/**
 * Surface defects this run has measured and that are still open.
 *
 * Declared rather than ignored: each one is counted in `functionalGapCount`, printed in
 * `observations`, and stated in the functional acceptance, so the delivery
 * conversation starts from the measured state. A surface that is *not* listed here fails the run.
 */
const KNOWN_SURFACE_DEFECTS = {
  // The Assistant's catalogue defect left with the page (CP-00).
};

/** Console noise that is a known, declared condition rather than a defect. */
const ALLOWED_CONSOLE_ERRORS = [
  // The shell asks who it is before the session exists; the 401 there is the expected answer.
  /the server responded with a status of 401/,
];

/**
 * The reads this harness refuses on purpose, one entry per installed interception.
 *
 * The registry-failure interaction makes the platform refuse `GET /api/sources` itself, and the
 * browser reports that refusal in the page console exactly as it reports a real one. Such an entry
 * is the harness's own induced failure rather than a product defect, so it is attributed here by
 * the request URL the harness refused (and, only when the browser carries no URL for the entry, by
 * the exact status the harness returned) and reported in the summary as an observation. Every
 * other console error stays a failure, including one on another URL inside the same window.
 *
 * A controlled fixture may instead set `exactUrl: true`: that entry is attributed only by the
 * complete request URL (query included) and the status it returned, never by the endpoint's path,
 * so the fixture's own error console entry cannot mask another point, the default-volume read, or
 * any other error on the same endpoint. The entry's `active` window is scoped to the fixture's
 * helper, but exact-URL matching stays available afterwards for a console entry the browser
 * reports delayed. Exact entries are consulted before path-based entries, so an older path entry
 * for the same endpoint cannot claim the fixture's own console error.
 */
const inducedReadRefusals = [];

/** The origin and path of a URL, without its query, fragment or a trailing slash. */
function requestPath(url) {
  return String(url).split("#")[0].split("?")[0].replace(/\/+$/, "");
}

function inducedReadRefusalFor(message) {
  if (inducedReadRefusals.length === 0) return null;
  const location = typeof message.location === "function" ? message.location() : null;
  const url = location && typeof location.url === "string" ? location.url : "";
  const text = message.text();
  // Exact fixture entries first: an older path-based entry for the same endpoint must not claim the
  // fixture's own console error. The complete URL, query included, and the status decide it.
  for (const refusal of inducedReadRefusals) {
    if (refusal.exactUrl !== true) continue;
    if (
      url !== ""
      && refusal.url !== null
      && url === refusal.url
      && /failed to load resource/i.test(text)
      && text.includes(`status of ${refusal.status}`)
    ) {
      return refusal;
    }
  }
  // Native reads are a separate representation. A previous default-volume fixture
  // must never claim another point/window's native error through path-only matching.
  if (url !== "") {
    try {
      if (new URL(url).searchParams.get("quantity_basis") === "native") return null;
    } catch {
      return null;
    }
  }
  for (const refusal of inducedReadRefusals) {
    if (refusal.exactUrl === true) continue;
    // The same origin and path the harness refused - never another endpoint's message.
    if (url !== "" && refusal.url !== null && requestPath(url) === requestPath(refusal.url)) {
      return refusal;
    }
    if (
      url === ""
      && refusal.active
      && /failed to load resource/i.test(text)
      && text.includes(`status of ${refusal.status}`)
    ) {
      return refusal;
    }
  }
  return null;
}

function safeName(value) {
  return value.replaceAll(/[^a-zA-Z0-9._-]+/g, "-");
}

function recordFailure(failures, scope, detail) {
  failures.push({ scope, detail: String(detail) });
}

/** Record something the run could not measure, or a gap it declares. Never a failure. */
function recordObservation(observations, detail) {
  observations.push(String(detail));
}

/**
 * Capture a stack for errors React only logs.
 *
 * React's internal errors arrive as a bare console.error with no component name and no stack;
 * wrapping console.error before the app loads takes a real stack at the moment React reports.
 */
/**
 * First-use hints (UX_REFERENCE rule 24) are off for this run, as a person who has seen them:
 * a fresh test identity would otherwise meet a hint over the controls the sweep clicks.
 * `firstUseHintCheck` turns them back on for the one step that tests them.
 */
async function installSweepSettings(page) {
  await page.addInitScript(() => {
    try {
      if (window.sessionStorage.getItem("egn.hints.test") !== "1") window.localStorage.setItem("egn.hints.off", "1");
      else window.localStorage.removeItem("egn.hints.off");
    } catch {
      // storage unavailable: hints follow the person's own record
    }
  });
}

/**
 * Desk → Board (SMALL_DESK_PLAN step 4): at 1920 × 1080 the page neither scrolls sideways nor
 * down; at 1440 × 900 it does not scroll sideways. The board shows five hubs, every cell is a
 * price or "no source", and choosing a price moves the chart panel to it.
 */
async function traderBoardCheck(page, failures) {
  const scope = "interaction/trader-board";
  const viewport = page.viewportSize();
  try {
    await setLanguage(page, "en");
    for (const size of [{ width: 1920, height: 1080, noVertical: true }, { width: 1440, height: 900, noVertical: false }]) {
      await page.setViewportSize({ width: size.width, height: size.height });
      await page.goto(`${BASE}/?workspace=market&task=board`, { waitUntil: "domcontentloaded" });
      // The twelve contracts are drawn at once from the board's definition; the measure waits until
      // the first quote read has answered (no cell still "reading"), whatever data the seed holds.
      await page.locator('[data-trader-board] tbody tr[data-record="board-contract"]').first().waitFor({ state: "visible", timeout: 30_000 });
      await page.waitForFunction(() => document.querySelectorAll("[data-trader-board] [data-reading]").length === 0, null, { timeout: 45_000 });
      await page.waitForTimeout(1_500);
      const box = await page.evaluate(() => ({
        sw: document.documentElement.scrollWidth,
        sh: document.documentElement.scrollHeight,
        iw: window.innerWidth,
        ih: window.innerHeight,
        // What reaches below the window, so a failure names it (outside the panels, which scroll).
        below: [...document.querySelectorAll("body *")]
          .filter((el) => el.getBoundingClientRect().bottom > window.innerHeight + 1 && el.getBoundingClientRect().height > 0 && !el.closest(".trader-panel-body"))
          .slice(0, 6)
          .map((el) => `${el.tagName.toLowerCase()}.${String(el.className).split(" ")[0]}@${Math.round(el.getBoundingClientRect().top)}-${Math.round(el.getBoundingClientRect().bottom)}`),
        screen: document.querySelector("[data-trader-screen]")?.getAttribute("style") ?? "",
        hubs: document.querySelectorAll("[data-trader-board] thead .ds-grid-group-row th[scope=colgroup]").length,
        rows: document.querySelectorAll('[data-trader-board] tbody tr[data-record="board-contract"]').length,
        unlabelled: [...document.querySelectorAll('[data-trader-board] tbody tr[data-record="board-contract"] td[data-col$="-bid"]')]
          .filter((cell) => !(cell.textContent ?? "").trim()).length,
      }));
      if (box.sw > box.iw) recordFailure(failures, scope, `${size.width}px: the page scrolls sideways (${box.sw} > ${box.iw})`);
      if (size.noVertical && box.sh > box.ih) recordFailure(failures, scope, `${size.width}px: the page scrolls down (${box.sh} > ${box.ih}; below the window: ${box.below.join(", ") || "nothing"}; screen ${box.screen})`);
      if (box.hubs !== 5) recordFailure(failures, scope, `${size.width}px: ${box.hubs} hub columns, expected 5`);
      if (box.rows !== 12) recordFailure(failures, scope, `${size.width}px: ${box.rows} contracts, expected 12`);
      // Every hub and contract says a price or why not ("no source"): no blank cell.
      if (box.unlabelled > 0) recordFailure(failures, scope, `${size.width}px: ${box.unlabelled} board cells say nothing`);
    }
    await page.setViewportSize({ width: 1920, height: 1080 });
    await page.waitForTimeout(500);
    const target = page.locator('[data-select="price:DA:NBP"]').first();
    await target.click();
    await page.waitForTimeout(1_000);
    if ((await target.getAttribute("aria-pressed")) !== "true") recordFailure(failures, scope, "choosing NBP DA did not select it");
    // Opportunities (web client design): a price opens the contract drawer beside the board.
    const drawer = page.locator('[data-testid="opp-drawer-contract"]');
    await drawer.waitFor({ state: "visible", timeout: 10_000 }).catch(() => recordFailure(failures, scope, "choosing NBP DA did not open the contract drawer"));
    const detail = await drawer.locator("[data-detail]").first().getAttribute("data-detail").catch(() => null);
    if (detail !== "price") recordFailure(failures, scope, `the contract drawer shows ${detail}, expected the price`);
    // The drawer draws the contract's chart, or says "no source" and what would supply it.
    const drawn = drawer.locator('[data-detail="price"] :is([data-chart], [data-detail-state="no-source"])');
    await drawn.first().waitFor({ state: "visible", timeout: 20_000 }).catch(() => recordFailure(failures, scope, "the contract drawer shows neither a chart nor its no-source state"));
    // The product never sends an order: the drawer's "Prepare order" stays disabled (rule 8).
    const prepare = drawer.locator("footer button, .nx-drawer-foot button").first();
    if ((await prepare.count()) > 0 && !(await prepare.isDisabled())) recordFailure(failures, scope, "the drawer's Prepare order is enabled");
    await page.keyboard.press("Escape");
  } catch (error) {
    recordFailure(failures, scope, error);
  } finally {
    if (viewport) await page.setViewportSize(viewport).catch(() => undefined);
  }
}

/**
 * Operations (web client stage 2): one rolling timeline of every physical flow. Whatever the seed
 * holds, the screen answers (a timeline, or the empty sentence after a successful empty read),
 * never scrolls sideways (the page scrolls down: rows are never cut in half, review round 3 R1;
 * the desk shard's operationsRowClippingCheck holds that), prints no ISO date and names
 * the zone of every clock time. The instruction sheet offers only what the server allows and never
 * sends anything (rule 8).
 */
async function operationsCheck(page, failures) {
  const scope = "interaction/operations";
  const viewport = page.viewportSize();
  try {
    await setLanguage(page, "en");
    for (const size of [{ width: 1920, height: 1080, noVertical: false }, { width: 1440, height: 900, noVertical: false }, { width: 390, height: 844, noVertical: false }]) {
      await page.setViewportSize({ width: size.width, height: size.height });
      await page.goto(`${BASE}/?workspace=market&task=operations`, { waitUntil: "domcontentloaded" });
      const screen = page.locator("[data-ops-screen]");
      await screen.waitFor({ state: "visible", timeout: 30_000 });
      await page.waitForFunction(() => document.querySelector("[data-ops-screen]")?.getAttribute("data-state") !== "loading", null, { timeout: 45_000 });
      await page.waitForTimeout(1_000);
      const box = await page.evaluate(() => {
        const root = document.querySelector("[data-ops-screen]");
        const text = root?.innerText ?? "";
        return {
          state: root?.getAttribute("data-state") ?? "",
          sw: document.documentElement.scrollWidth,
          sh: document.documentElement.scrollHeight,
          iw: window.innerWidth,
          ih: window.innerHeight,
          iso: (text.match(/\b20\d\d-\d\d-\d\d\b/g) ?? []).slice(0, 3),
          zoneless: (text.match(/\b\d{1,2}:\d{2}\b(?!\s*(?:UK|CET|CEST|UTC|GMT|BST)\b)[^\n]{0,12}/g) ?? []).slice(0, 3),
          panels: [...document.querySelectorAll("[data-ops-screen] [data-ops-panel]")].map((el) => el.getAttribute("data-ops-panel")),
          live: [...document.querySelectorAll("header *")].some((el) => el.children.length === 0 && /^\s*Live\s*$/.test(el.textContent ?? "")),
          simulated: Boolean(document.querySelector("[data-ops-screen] [data-state=simulated]")),
        };
      });
      const at = `${size.width}px`;
      if (box.state === "error") recordFailure(failures, scope, `${at}: the timeline read failed`);
      if (box.sw > box.iw) recordFailure(failures, scope, `${at}: the page scrolls sideways (${box.sw} > ${box.iw})`);
      if (size.noVertical && box.sh > box.ih) recordFailure(failures, scope, `${at}: the page scrolls down (${box.sh} > ${box.ih})`);
      if (box.iso.length) recordFailure(failures, scope, `${at}: ISO dates on screen: ${box.iso.join(", ")}`);
      if (box.zoneless.length) recordFailure(failures, scope, `${at}: times without a zone: ${box.zoneless.join(" | ")}`);
      if (box.simulated && box.live) recordFailure(failures, scope, `${at}: a Live pill beside simulated figures`);
      if (size.width >= 1440) {
        for (const panel of ["flows", "deadlines", "sheet", "capacity"]) {
          if (!box.panels.includes(panel)) recordFailure(failures, scope, `${at}: no ${panel} panel`);
        }
      }
    }
    // A bare key typed in the search box stays the user's typing: "1" does not leave Operations.
    await page.setViewportSize({ width: 1920, height: 1080 });
    const search = page.locator('header input[type="search"], header [role="combobox"]').first();
    if ((await search.count()) > 0) {
      await search.click().catch(() => undefined);
      await page.keyboard.press("1");
      await page.waitForTimeout(500);
      if ((await page.locator("[data-ops-screen]").count()) === 0) recordFailure(failures, scope, "a bare 1 typed in the search box left Operations");
      await page.keyboard.press("Escape");
    }
    // Nothing on the screen submits a nomination or sends the sheet: the only sheet actions record.
    const sendLike = await page.locator('[data-ops-screen] button').evaluateAll((buttons) =>
      buttons.map((b) => (b.textContent ?? "").trim()).filter((label) => /^(send|submit|nominate)\b/i.test(label)));
    if (sendLike.length) recordFailure(failures, scope, `actions that read as sending: ${sendLike.join(", ")}`);
  } catch (error) {
    recordFailure(failures, scope, error);
  } finally {
    if (viewport) await page.setViewportSize(viewport).catch(() => undefined);
  }
}

/** The case the regas auction check opens: hand-entered prices and costs, so the answer is the
 *  same whatever market data the seed holds (the manual path, stated in the answer). */
function regasSweepCase(now = new Date()) {
  const day = (offset) => new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() + 2, 10 + offset)).toISOString().slice(0, 10);
  const at = (hours) => new Date(now.getTime() + hours * 3_600_000).toISOString().replace(/\.\d+Z$/, "Z");
  return {
    title: "Sweep slot",
    terminal: { terminal_id: "gate-terminal", name: "Gate (Rotterdam)", hub: "TTF" },
    slot: { first_day: day(0), last_day: day(3), quantity: "1000", unit: "GWh" },
    auction: { format: "rising_rounds", opens_at: at(-1), closes_at: at(26), time_zone: "Europe/Amsterdam", quotation: "per_mwh", level: "0.40" },
    owner: { name: "Sweep cargo owner" },
    offer: { kind: "fixed", price: "28.00", price_unit: "EUR/MWh", tolerance_pct: "5", expires_at: at(28) },
    costs: { regas_fee: { value: "450000" }, losses: { value: "1" }, berthing: { value: "120000" }, entry: { value: "0.50" } },
    prices: { TTF: { all: "30.60" } },
    rate_pct: "2.5",
  };
}

/** Open a regas auction case through the API with the page's own session (CSRF from /api/me). */
async function openRegasCase(page, body) {
  return page.evaluate(async (payload) => {
    const me = await (await fetch("/api/me", { credentials: "include" })).json();
    const csrf = me?.data?.csrf_token ?? me?.csrf_token ?? "";
    const headers = { "Content-Type": "application/json", "X-Eurogas-CSRF": csrf };
    const listing = await (await fetch("/api/desk/regas-auctions", { credentials: "include" })).json();
    let book = listing?.data?.choices?.books?.[0]?.book_id;
    if (!book) {
      // The UAT seed holds no trading book; a case belongs to one (book isolation), so the check
      // defines the desk's book the way middle office does (audited), once.
      book = "uat-regas-desk";
      await fetch(`/api/portfolio/books/${book}`, {
        method: "PUT",
        credentials: "include",
        headers,
        body: JSON.stringify({ name: "UAT regas desk", legal_entity: "UAT", region: "europe", business: "gas", base_currency: "EUR", commodities: ["natural_gas"] }),
      });
    }
    const response = await fetch("/api/desk/regas-auctions", {
      method: "POST",
      credentials: "include",
      headers,
      body: JSON.stringify({ ...payload, book_id: book }),
    });
    return { status: response.status, body: await response.json().catch(() => null) };
  }, body);
}

/**
 * Opportunities → a slot auction case (web client design): the case opens under its steps (Quote,
 * Netback, Outcome); the panel shows the price at target margin and the server's break-even slot price,
 * the level and the room in words, never "maximum" or "limit"; "Prepare hedge orders" is disabled
 * (rule 8); a level above the price at target margin moves the state to not viable (state name
 * "stop"); axe finds nothing on the case; at 1920 and at 390 the page does not scroll sideways.
 */
async function regasAuctionCheck(page, failures) {
  const scope = "interaction/regas-auction";
  const viewport = page.viewportSize();
  try {
    await setLanguage(page, "en");
    await page.setViewportSize({ width: 1920, height: 1080 });
    await page.goto(`${BASE}/?workspace=market&task=auctions`, { waitUntil: "domcontentloaded" });
    await page.locator("[data-regas-desk]").waitFor({ state: "visible", timeout: 30_000 });
    const created = await openRegasCase(page, regasSweepCase());
    if (created.status !== 200) {
      recordFailure(failures, scope, `opening a case answered ${created.status}: ${JSON.stringify(created.body).slice(0, 200)}`);
      return;
    }
    const caseId = created.body.data.case_id;
    await page.goto(`${BASE}/?workspace=market&task=auctions&auction=${caseId}`, { waitUntil: "domcontentloaded" });
    const answer = page.locator(`[data-regas-case="${caseId}"] [data-regas-answer]`);
    await answer.waitFor({ state: "visible", timeout: 30_000 });
    const state = await answer.getAttribute("data-regas-answer");
    if (state !== "room") recordFailure(failures, scope, `the case reads ${state}, expected room`);
    const badge = (await page.locator("[data-regas-state-badge]").first().textContent())?.trim();
    if (badge !== "room at this bid") recordFailure(failures, scope, `the state reads "${badge}", expected "room at this bid"`);
    const steps = await page.locator(".opp-case-steps li, .opp-case-steps [data-step]").count();
    if (steps < 3) recordFailure(failures, scope, `the case shows ${steps} steps, expected Quote, Netback and Outcome`);
    // The panel shows the reference figures once (the wrapper adds none): the price at target
    // margin, the server's break-even slot price where the slot price moves the desk, and the
    // plain line that the product never bids.
    const refs = (await page.locator("[data-regas-reference-label]").first().textContent().catch(() => "")) ?? "";
    if (!refs.includes("Price at target margin")) recordFailure(failures, scope, `the case's reference figure reads "${refs.slice(0, 120)}"`);
    if ((await page.locator(".opp-case-refs").count()) > 0) recordFailure(failures, scope, "the wrapper repeats the reference figures");
    if ((await page.locator("[data-regas-reference-line]").count()) !== 1) recordFailure(failures, scope, "the line that the product never bids is missing");
    const words = (await page.locator(".opp-case").innerText().catch(() => "")) ?? "";
    if (/\bmaximum\b|bid at most|above the maximum/i.test(words)) recordFailure(failures, scope, "the case says maximum or bid at most");
    if (!(await page.locator("[data-regas-prepare-orders]").isDisabled())) recordFailure(failures, scope, "Prepare hedge orders is enabled");
    if ((await page.locator('[data-record="regas-hedge"]').count()) < 1) recordFailure(failures, scope, "no hedge row");
    if ((await page.locator("[data-regas-hand]").count()) !== 1) recordFailure(failures, scope, "the hand-entered inputs are not stated");
    const wide = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    if (wide) recordFailure(failures, scope, "1920px: the page scrolls sideways");
    const violations = await axeViolations(page, "[data-regas-desk]");
    for (const violation of violations) recordFailure(failures, scope, `axe ${violation.id}: ${violation.help}`);
    await page.locator("[data-regas-level-input]").fill("5");
    await page.locator("[data-regas-level-save]").click();
    await page.waitForFunction((id) => document.querySelector(`[data-regas-case="${id}"]`)?.getAttribute("data-regas-state") === "stop", caseId, { timeout: 20_000 })
      .catch(() => recordFailure(failures, scope, "a level above the price at target margin did not read not viable"));
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(800);
    const { problems } = await page.evaluate(measurePhoneOverflow);
    for (const problem of problems) recordFailure(failures, scope, `phone overflow on the case: ${problem}`);
  } catch (error) {
    recordFailure(failures, scope, error);
  } finally {
    if (viewport) await page.setViewportSize(viewport).catch(() => undefined);
  }
}

/** A first-use hint shows once on Contracts after "Show the tips again", and "Got it" moves on. */
async function firstUseHintCheck(page, failures) {
  const scope = "interaction/first-use-hints";
  try {
    await setLanguage(page, "en");
    await page.goto(`${BASE}/?workspace=settings`, { waitUntil: "domcontentloaded" });
    await page.evaluate(() => window.sessionStorage.setItem("egn.hints.test", "1"));
    const replay = page.locator('[data-preference="hints_seen"] button');
    await replay.waitFor({ state: "visible", timeout: 15_000 });
    await replay.click();
    await page.goto(`${BASE}/?workspace=contracts&task=resources`, { waitUntil: "domcontentloaded" });
    const hint = page.locator("[data-first-use-hint]");
    await hint.waitFor({ state: "visible", timeout: 20_000 });
    const first = await hint.getAttribute("data-first-use-hint");
    await page.locator(".first-use-hint-ok").click();
    await page.waitForTimeout(1_200);
    const next = (await hint.count()) ? await hint.getAttribute("data-first-use-hint") : null;
    if (next === first) recordFailure(failures, scope, `"Got it" did not move past ${first}`);
    // Leave the identity as the rest of the run found it: hints seen.
    await page.locator(".ds-inline-link", { hasText: "Skip tips" }).click().catch(() => undefined);
  } catch (error) {
    recordFailure(failures, scope, error);
  } finally {
    await page.evaluate(() => window.sessionStorage.removeItem("egn.hints.test")).catch(() => undefined);
  }
}

async function installReactErrorStackCapture(page) {
  await page.addInitScript(() => {
    const previous = console.error;
    window.__reactErrorStacks = [];
    console.error = function patchedConsoleError(...args) {
      try {
        const first = args[0];
        if (typeof first === "string" && /Internal React error|static flag/i.test(first)) {
          window.__reactErrorStacks.push({
            message: first,
            stack: String(new Error(first).stack || ""),
          });
        }
      } catch {
        // never let the capture break the page it is observing
      }
      return previous.apply(this, args);
    };
  });
}

async function ensureAuthenticated(page) {
  await page.goto(BASE, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(500);

  if (await page.locator("main").isVisible().catch(() => false)) return;

  const username = process.env.EUROGAS_NEXUS_DEV_LOGIN_USERNAME || "";
  const password = process.env.EUROGAS_NEXUS_DEV_LOGIN_PASSWORD || "";
  if (!username || !password) {
    throw new Error(
      "Browser UAT requires EUROGAS_NEXUS_DEV_LOGIN_USERNAME and EUROGAS_NEXUS_DEV_LOGIN_PASSWORD",
    );
  }

  const usernameInput = page.locator("#sign-in-username");
  // The first paint of a cold dev server includes dependency pre-bundling, which is not what
  // this sweep measures; every later wait keeps its tighter limit.
  await usernameInput.waitFor({ state: "visible", timeout: 60_000 });
  await usernameInput.fill(username);
  await page.locator("#sign-in-password").fill(password);
  await page.locator(".sign-in-dev-form button[type=submit]").click();
  await page.locator("main").waitFor({ state: "visible", timeout: 20_000 });
}

/**
 * Pick a language the way a person does on this device: the last-shown copy and the "chosen on this
 * device" marker. The marker is what makes the choice beat the organisation default at sign-in
 * (`resolveEffectiveLanguage`); the last-shown key alone is only what was displayed, and the
 * organisation's English default would replace it on the next load.
 */
async function setLanguage(page, language) {
  await page.evaluate(
    ([keys, value]) => keys.forEach((key) => window.localStorage.setItem(key, value)),
    [[LANGUAGE_STORAGE_KEY, LANGUAGE_CHOSEN_KEY], language],
  );
}

/**
 * Run axe over the whole document, or over one declared element.
 *
 * The context parameter exists for the route-state badge check: CI 36428725740's contrast defect
 * lived in badge markup the seeded data only sometimes renders, so that check mounts the three
 * states deterministically and holds axe to exactly that fixture. There is no axe exclusion and
 * no rule or threshold change here - the same pinned axe-core, the same rule set, a declared
 * context.
 */
/**
 * Wait, bounded, until the page is at rest before axe measures it: no request in flight, nothing
 * `aria-busy`, and no running CSS transition or animation (a control caught mid-transition between
 * its disabled and enabled colours is a state no reader sees - CI caught "Compare Options" that
 * way). The check stays strict: a page that never settles is still measured, as it is.
 */
async function settleForAxe(page) {
  await page.waitForLoadState("networkidle", { timeout: 5_000 }).catch(() => undefined);
  await page
    .waitForFunction(
      () =>
        document.querySelector("[aria-busy='true']") === null
        && document.getAnimations().every((animation) => animation.playState !== "running" || animation.effect?.getTiming?.().iterations === Infinity),
      null,
      { timeout: 5_000, polling: 100 },
    )
    .catch(() => undefined);
}

async function axeViolations(page, contextSelector = null) {
  await settleForAxe(page);
  await page.addScriptTag({ content: axeSource });
  return page.evaluate(async (selector) => {
    const context = selector ? document.querySelector(selector) : document;
    if (!context) {
      throw new Error(`axe was asked to run over '${selector}', which the page does not render`);
    }
    const result = await window.axe.run(context, {
      runOnly: {
        type: "tag",
        values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"],
      },
    });
    return result.violations.map((violation) => ({
      id: violation.id,
      impact: violation.impact,
      nodes: violation.nodes.length,
      help: violation.help,
      targets: violation.nodes.slice(0, 4).map((node) => node.target),
      html: violation.nodes.slice(0, 2).map((node) => node.html),
      failureSummary: violation.nodes.slice(0, 2).map((node) => node.failureSummary),
    }));
  }, contextSelector);
}

/**
 * The app's own labels for the three route states, read from the i18n file the client bundles.
 *
 * The badge fixture renders these exact strings, so the check measures the product's copy in
 * each language instead of a label the harness invented; a missing label is a failure rather
 * than a silently blank pill.
 */
function routeStateLabels(language) {
  const source = JSON.parse(
    readFileSync(
      path.join(REPO_ROOT, "clients", "web", "src", "i18n", language.i18n),
      "utf8",
    ),
  );
  const labels = {};
  for (const state of ROUTE_BADGE_STATES) {
    const value = source[`home.route_state.${state}`];
    if (typeof value !== "string" || value.trim() === "") {
      throw new Error(`i18n ${language.i18n} carries no home.route_state.${state} label`);
    }
    labels[state] = value;
  }
  return labels;
}


/**
 * The id of the task tab that is selected in the same tab list as `tabId`, or null.
 *
 * Used to put the surface back on the task the deep link opened after a scoped comparison had to
 * activate another one. The lookup is scoped to the tab's own tab list, so the page-level tabs the
 * shell renders (which name the *page*, not the task) can never be mistaken for it.
 */
async function selectedTaskTabId(page, tabId) {
  return page.evaluate((id) => {
    const target = document.getElementById(id);
    const list = target ? target.closest('[role="tablist"]') : null;
    const selected = list ? list.querySelector('[role="tab"][aria-selected="true"]') : null;
    return selected && selected.id && selected.id !== id ? selected.id : null;
  }, tabId);
}

/**
 * Activate one of the surface's own tasks (a tab button) and wait, bounded, for the surface to
 * select it. A tab that is not on the page, or that never becomes the selected one, answers false
 * - the caller records that as a failure rather than comparing rows from another task.
 */
async function activateTaskTab(page, tabId) {
  const tab = page.locator(`#${tabId}`);
  if ((await tab.count()) === 0) return false;
  await tab.click();
  return page
    .waitForFunction(
      (id) => document.getElementById(id)?.getAttribute("aria-selected") === "true",
      tabId,
      { timeout: 5_000 },
    )
    .then(() => true)
    .catch(() => false);
}

// The registry contains test sources, but the daily catalog hides them by default.
// Use its real opt-in control before comparing the complete unfiltered API read.
async function setCatalogTestSources(page, checked) {
  const toggle = page.locator('.source-test-toggle input[type="checkbox"]');
  if ((await toggle.count()) === 0) return null;
  const previous = await toggle.isChecked();
  await toggle.setChecked(checked);
  return previous;
}

/**
 * The functional check for one workspace: is the requested page displayed, is its heading the
 * expected one, has loading finished, and does it render what its own API returned?
 */
async function inspectSurfaceFunction(
  page,
  workspace,
  failures,
  observations,
  functionalGaps,
) {
  const signal = SURFACE_SIGNALS[workspace];
  const scope = `functional/${workspace}`;
  if (!signal) {
    recordFailure(
      failures,
      scope,
      "no surface signal is declared for this workspace: add one, so the link cannot pass unmeasured",
    );
    return null;
  }
  if (signal.task && !new URL(page.url()).searchParams.get("task")) {
    await page.goto(`${BASE}/?workspace=${encodeURIComponent(workspace)}&task=${signal.task}`, { waitUntil: "domcontentloaded" });
    await page
      .waitForFunction(() => [...document.querySelectorAll(".workspace-page")].some((element) => element.dataset.workspaceLoadState === "settled"), null, { timeout: 15_000 })
      .catch(() => undefined);
  }

  const state = await page.evaluate(async (probe) => {
    const pages = [...document.querySelectorAll(".workspace-page")];
    const displayed = pages.find((element) => {
      const style = getComputedStyle(element);
      const rect = element.getBoundingClientRect();
      return style.display !== "none" && rect.width > 0 && rect.height > 0;
    });
    // The shell marks the active workspace with a `workspace-<id>` class on an ancestor, which is
    // the only language-independent way to say "this is the page the link asked for": matching the
    // translated heading failed the whole Chinese run for no reason but translation.
    let markedWorkspace = null;
    const known = new Set([
      "network", "capacity", "market", "scenario", "contracts", "review", "orders",
      "sources", "glossary", "runtime", "settings", "manual", "access", "research",
    ]);
    let node = displayed ?? null;
    while (node && markedWorkspace === null) {
      for (const name of String(node.className || "").split(/\s+/)) {
        // `workspace-page` is the page element's own class, not a workspace marker; only a class
        // naming a known workspace identifies which surface is on screen.
        if (name.startsWith("workspace-") && known.has(name.slice("workspace-".length))) {
          markedWorkspace = name.slice("workspace-".length);
          break;
        }
      }
      node = node.parentElement;
    }
    const heading = displayed?.querySelector("h1, h2")?.textContent?.trim() ?? null;
    const text = displayed ? displayed.innerText : "";
    let apiRows = null;
    let apiStatus = null;
    let apiBody = null;
    /**
     * The request the surface's own read was issued under.
     *
     * A signal that names `displayedContext` states that the surface reads for the Active Context
     * the shell is displaying, so the probe composes the same query the client lane composes
     * (`app/model/projectionContext.ts`: the gas day always, the product unless it is "all", the hub
     * only when one is focused). Reading a fixed, unfiltered path instead would compare a surface
     * that is showing one context's rows with another context's payload.
     */
    let requestPath = probe.path;
    let displayedContext = null;
    let contextProblem = null;
    if (probe.path && probe.contextSelector) {
      const element = document.querySelector(probe.contextSelector);
      const value = (name) => {
        if (!element) return "";
        const raw = element.getAttribute(name);
        return raw === null || raw === undefined ? "" : String(raw).trim();
      };
      displayedContext = {
        gasDay: value("data-context-gas-day"),
        product: value("data-context-product"),
        hub: value("data-context-hub"),
      };
      if (!element || displayedContext.gasDay === "") {
        contextProblem =
          `the displayed Active Context could not be read from '${probe.contextSelector}', so the`
          + " surface's own read could not be issued for it";
        requestPath = null;
      } else {
        const params = new URLSearchParams({ gas_day: displayedContext.gasDay });
        if (displayedContext.product && displayedContext.product !== "all") {
          params.set("delivery_product", displayedContext.product);
        }
        if (displayedContext.hub) params.set("hub", displayedContext.hub);
        requestPath = `${probe.path}?${params.toString()}`;
      }
    }
    if (requestPath) {
      try {
        const response = await fetch(requestPath, { credentials: "include" });
        apiStatus = response.status;
        const body = await response.json();
        apiBody = body ?? null;
        const data = body?.data;
        apiRows = Array.isArray(data)
          ? data.length
          : data === null || data === undefined
            ? 0
            : 1;
      } catch (error) {
        apiStatus = 0;
        apiRows = null;
      }
    }
    // Layout: no two visible controls may overlap anywhere on the page (the hub picker once
    // sat under the alerts button on 1366 px laptops, the map toolbar over its zoom buttons).
    // A control's visible part is its box cut by every clipping ancestor; content inside a
    // closed fold is not on screen, and anything aria-hidden is not a control.
    const headerOverlaps = [];
    {
      const shown = (element) => {
        const box = element.getBoundingClientRect();
        const style = getComputedStyle(element);
        if (!(box.width > 0 && box.height > 0 && style.visibility !== "hidden")) return false;
        if (element.closest("[aria-hidden='true'], .maplibregl-ctrl-attrib")) return false;
        const fold = element.closest("details:not([open])");
        return !fold || element.closest("summary")?.parentElement === fold;
      };
      const clippedBox = (element) => {
        const own = element.getBoundingClientRect();
        let box = { l: own.left, t: own.top, r: own.right, b: own.bottom };
        for (let parent = element.parentElement; parent; parent = parent.parentElement) {
          const style = getComputedStyle(parent);
          if (/(auto|scroll|hidden|clip)/.test(style.overflowX + style.overflowY)) {
            const clip = parent.getBoundingClientRect();
            box = {
              l: Math.max(box.l, clip.left), t: Math.max(box.t, clip.top),
              r: Math.min(box.r, clip.right), b: Math.min(box.b, clip.bottom),
            };
          }
        }
        return box;
      };
      const controls = [
        ...document.querySelectorAll("button, select, input:not([type=hidden]), a[href], summary"),
      ].filter(shown);
      const boxes = controls.map(clippedBox);
      const name = (element) =>
        ((element.getAttribute("aria-label") || element.textContent || "").trim().slice(0, 32)
          || `${element.tagName.toLowerCase()}.${String(element.className).split(" ")[0]}`);
      for (let i = 0; i < controls.length && headerOverlaps.length < 4; i += 1) {
        for (let j = i + 1; j < controls.length; j += 1) {
          if (controls[i].contains(controls[j]) || controls[j].contains(controls[i])) continue;
          const a = boxes[i];
          const b = boxes[j];
          const width = Math.min(a.r, b.r) - Math.max(a.l, b.l);
          const height = Math.min(a.b, b.b) - Math.max(a.t, b.t);
          if (width > 4 && height > 4) {
            headerOverlaps.push(`${name(controls[i])} x ${name(controls[j])}`);
          }
        }
      }
    }
    const reactErrors = (window.__reactErrorStacks || []).slice(0, 2).map((entry) => ({
      message: String(entry.message).slice(0, 160),
      stack: String(entry.stack).split("\n").slice(0, 8).join(" | ").slice(0, 900),
    }));
    return {
      displayed: Boolean(displayed),
      headerOverlaps: headerOverlaps.slice(0, 4),
      reactErrors,
      markedWorkspace,
      heading,
      loading: /loading workspace/i.test(text),
      text: text.slice(0, 400),
      apiRows,
      apiStatus,
      apiBody,
      requestPath,
      contextProblem,
    };
  }, { path: signal.apiPath, contextSelector: signal.displayedContext ?? null });

  if (!state.displayed) {
    recordFailure(failures, scope, "the requested workspace page is not displayed");
    return state;
  }
  if (state.contextProblem) {
    recordFailure(failures, scope, state.contextProblem);
  }
  // A retired page address lands on the task that took it over: `?workspace=capacity` (the old
  // "Outages & capacity") is the Network page with its Capacity tab open, so its layout is
  // Network's.
  const expectedLayout = MERGED_WORKSPACE_LAYOUT[workspace] ?? workspace;
  if (state.markedWorkspace && state.markedWorkspace !== expectedLayout) {
    // The deep link resolved to a different surface: the screenshot is evidence for the wrong page.
    // This is the defect that let `contracts.png` capture Portfolio Overview for a run that stayed
    // green.
    recordFailure(
      failures,
      scope,
      `the displayed page is the '${state.markedWorkspace}' workspace, not '${expectedLayout}'`,
    );
  }
  if (state.loading) {
    const declared = KNOWN_SURFACE_DEFECTS[workspace];
    if (declared) {
      functionalGaps.push({ workspace, declared: true, reason: declared });
      recordObservation(observations, `${scope}: declared defect - ${declared}`);
    } else {
      recordFailure(failures, scope, "the surface still shows 'Loading workspace' after load");
    }
  }
  if (state.headerOverlaps && state.headerOverlaps.length > 0) {
    recordFailure(failures, scope, `controls overlap: ${state.headerOverlaps.join("; ")}`);
  }
  // I13: the situational strip is absent or one static line, on every page and width.
  for (const problem of stripShapeProblems(await page.evaluate(readStripShape))) {
    recordFailure(failures, scope, problem);
  }
    if (state.reactErrors && state.reactErrors.length > 0) {
    // A failure, with the captured stack: React's internal error is one per application mount and
    // is a defect on every workspace it reaches, not a condition to be carried in a list.
    recordFailure(
      failures,
      scope,
      `react-internal-error: ${state.reactErrors[0].message} :: ${
        state.reactErrors[0].stack || "(no stack captured)"
      }`,
    );
  }
  if (signal.readToRender) {
    // The surface's own read is compared with the rows the surface actually rendered, by exact
    // record id and only within each group's own selector (`readToRender.mjs`). Page copy is not
    // consulted: a legitimate `n/a` cell, or the portfolio context strip's own "stale, missing or
    // unavailable" sentence, used to be read as "the surface renders none of the read's rows" and
    // failed a surface that had rendered them.
    //
    // A group may also name the task its rows live in (`taskTab`): the surface's opening task can
    // *filter* the rows its read returned, and comparing those rows with the unfiltered read is
    // the "filtered UI against unfiltered rows" mistake rather than a measurement. The declared
    // task is activated first, and the task that was active is restored afterwards so the
    // screenshot keeps showing the task the deep link opened.
    const declaredTabs = [
      ...new Set(signal.readToRender.map((group) => group.taskTab).filter(Boolean)),
    ];
    const tabsToRestore = [];
    for (const tabId of declaredTabs) {
      const restoreTab = await selectedTaskTabId(page, tabId);
      if (await activateTaskTab(page, tabId)) {
        if (restoreTab) tabsToRestore.push(restoreTab);
      } else {
        recordFailure(
          failures,
          scope,
          `the '${tabId}' task never became the active one, so the rows it declares could not be`
          + " compared in it",
        );
      }
    }
    const restoreTestSources = workspace === "sources"
      ? await setCatalogTestSources(page, true) : null;
    const groups = signal.readToRender.map((group) => readGroupRows(state.apiBody, group));
    let compared = null;
    try {
      const evidence = await page.evaluate(collectVisibleElements, {
        groups: groups.map((group) => ({
          rowSelectors: Array.isArray(group.rowSelectors) ? group.rowSelectors : [],
          emptySelector: group.emptySelector ?? null,
        })),
      });
      compared = evaluateReadToRender({
        status: state.apiStatus,
        groups,
        evidence,
        source: readSourceLabel(state.apiBody),
      });
    } finally {
      if (restoreTestSources !== null) await setCatalogTestSources(page, restoreTestSources);
      for (const tabId of tabsToRestore.reverse()) {
        if (!(await activateTaskTab(page, tabId))) {
          recordFailure(
            failures,
            scope,
            `the sweep could not restore the '${tabId}' task after comparing the read, so the`
            + " evidence collected here would show another task than the deep link asked for",
          );
        }
      }
    }
    for (const detail of compared?.observations ?? []) {
      recordObservation(observations, `${scope}: ${detail}`);
    }
    for (const detail of compared?.failures ?? []) {
      recordFailure(failures, scope, detail);
    }
  } else if (signal.quotedBoard) {
    // The market hub board's quoted values are compared with the rows of the projection the board
    // priced (`readToRender.mjs`, `evaluateQuotedBoard`): the probe above read that projection for
    // the *displayed* Active Context, and the board declares the tenor it prices and, per card, the
    // row it priced. The verdict is about those rows: a card whose numbers, source, unit or pair do
    // not match the row it names fails, a served pair no visible card prices fails, and a card with
    // no price is accepted only when the read served that pair no row - so "unread", "not served"
    // and "measured empty" cannot pass as each other. Rows outside the declared hub scope or the
    // displayed tenor are reported as observations instead of being demanded of the board.
    //
    // The market lane reads this projection outside the workspace batch, so the batch's settled
    // state above does not cover it: the sweep waits, bounded, for the surface to hold its own
    // answer (the projection context it renders) instead of judging a board whose read is still in
    // flight. A surface that never states a reading is a failure, not an exemption.
    const boardSettled = await page
      .waitForFunction(
        () => {
          const displayed = [...document.querySelectorAll(".workspace-page")].find((element) => {
            const style = getComputedStyle(element);
            const rect = element.getBoundingClientRect();
            return style.display !== "none" && rect.width > 0 && rect.height > 0;
          });
          return Boolean(displayed && displayed.querySelector("[data-projection-as-of]"));
        },
        null,
        { timeout: 20_000 },
      )
      .then(() => true)
      .catch(() => false);
    if (!boardSettled) {
      recordFailure(
        failures,
        scope,
        "the market projection's own reading never reached the surface (no projection context"
        + " within 20s), so the board could not be compared with what it holds",
      );
    }
    const board = await page.evaluate(collectQuotedBoard);
    const market = marketBoardRows(state.apiBody, {
      rowSelectors: ['[data-record="market-hub-price"]'],
    });
    const compared = evaluateQuotedBoard({
      status: state.apiStatus,
      hubScope: signal.quotedBoard.hubScope,
      board,
      slices: market.slices,
      rows: market.rows,
      problems: market.problems,
      asOf: state.apiBody?.data?.as_of_utc ?? null,
      source: readSourceLabel(state.apiBody),
    });
    for (const detail of compared?.observations ?? []) {
      recordObservation(observations, `${scope}: ${detail}`);
    }
    for (const detail of compared?.failures ?? []) {
      recordFailure(failures, scope, detail);
    }
    if (state.requestPath) {
      recordObservation(observations, `${scope}: read ${state.requestPath}`);
    }
  } else if (signal.joinedBoard) {
    // A surface whose rows are the union of two reads (the capacity operating board's
    // `flows`/`capacity` join keyed `point_id:direction`) is compared with both, not with either
    // row list: the declared reads are read in the same session, the union's keys are the
    // identities the board is held to, and the board's visible row keys, stated total, page and
    // filter/sort context are the evidence (`readToRender.mjs`,
    // `evaluateCapacityBoardJoin`). Only the board's own declared page is compared; a larger
    // union is reported as the bounded slice it is, and no utilization, posture or sort
    // arithmetic is re-derived here.
    const readResults = await page.evaluate(async (readPaths) => {
      const answers = [];
      for (const path of readPaths) {
        try {
          const response = await fetch(path, { credentials: "include" });
          answers.push({ status: response.status, body: await response.json() });
        } catch (error) {
          answers.push({ status: 0, body: null });
        }
      }
      return answers;
    }, signal.joinedBoard.reads.map((read) => read.path));
    const reads = signal.joinedBoard.reads.map((read, index) => ({
      ...read,
      ...(readResults[index] ?? { status: 0, body: null }),
    }));
    const board = await page.evaluate(collectCapacityOperatingBoard);
    const compared = evaluateCapacityBoardJoin({
      reads,
      pageSize: signal.joinedBoard.pageSize,
      board,
    });
    for (const detail of compared?.observations ?? []) {
      recordObservation(observations, `${scope}: ${detail}`);
    }
    for (const detail of compared?.failures ?? []) {
      recordFailure(failures, scope, detail);
    }
  } else if (state.apiRows !== null && state.apiRows > 0) {
    // The read has data. If the surface renders none of it, it is telling the operator the
    // deployment is empty - the defect class this gate exists for. This whole-page check is the
    // weaker one kept for the surfaces that have not declared a scoped `readToRender` contract
    // yet; it treats any non-array body as one row and any `n/a` copy on the page as a missing
    // row, which is why the repaired surfaces no longer use it.
    const rendersNothing = /\bn\/a\b|unavailable|no records|no data|not (?:available|read|configured)/i.test(
      state.text,
    );
    if (rendersNothing) {
      const declared = KNOWN_FUNCTIONAL_GAPS[workspace];
      if (declared) {
        functionalGaps.push({ workspace, declared: true, reason: declared });
        recordObservation(
          observations,
          `${scope}: declared functional gap - ${declared} (api ${state.apiStatus}, ${state.apiRows} row(s))`,
        );
      } else {
        recordFailure(
          failures,
          scope,
          `the read returned ${state.apiRows} row(s) (${state.apiStatus}) and the surface renders none of them`,
        );
      }
    }
  }
  return state;
}

/**
 * Render and measure the three route-state pills with the production stylesheet.
 *
 * CI 36428725740 reported the Chinese candidate pill as white on `#0ea5e9` (2.77 against the
 * 4.5 the product requires) on a run whose seeded data happened to place a candidate path. The
 * overlay's legend and pills only exist when the data does, so that defect was state-dependent:
 * a run that renders no candidate would pass the whole-page axe sweep while saying nothing about
 * the badge it never rendered. This check does not depend on the data. It mounts the overlay's own
 * pill markup (`resource-route-state-pill` with its state class) with the app's own translated
 * labels inside the displayed page, runs axe over exactly that fixture, measures each pill's
 * computed colours, boxes and text fit, screenshots the fixture as evidence, removes it again (the
 * page screenshot that follows is the app's own), and holds the measurements to
 * `evaluateRouteBadgeContrast`. It runs for every language and viewport the sweep declares, so
 * English and Chinese, desktop and 390px all render all three states.
 */
async function inspectRouteBadgeStates(page, language, viewport, failures, observations) {
  const scope = `${language.id}/${viewport.id}/network:route-state-badges`;
  const labels = routeStateLabels(language);
  const fixture = await page.evaluate(mountRouteBadgeFixture, { labels });
  let axeFailure = null;
  if (fixture?.mounted === true) {
    const violations = await axeViolations(page, `[${ROUTE_BADGE_FIXTURE_ATTRIBUTE}]`);
    if (violations.length > 0) {
      axeFailure = `axe violations in the mounted route-state badge fixture: ${JSON.stringify(violations)}`;
    }
    const screenshotDir = path.join(OUTPUT_DIR, safeName(language.id), viewport.id);
    mkdirSync(screenshotDir, { recursive: true });
    await page
      .locator(`[${ROUTE_BADGE_FIXTURE_ATTRIBUTE}]`)
      .screenshot({ path: path.join(screenshotDir, "network-route-state-pills.png") });
    await page.evaluate(removeRouteBadgeFixture);
  }
  const { failures: measured, observations: measuredObservations } = evaluateRouteBadgeContrast({
    fixture,
    labels,
  });
  for (const detail of measuredObservations) {
    recordObservation(observations, `${scope}: ${detail}`);
  }
  for (const detail of measured) {
    recordFailure(failures, scope, detail);
  }
  if (axeFailure !== null) {
    recordFailure(failures, scope, axeFailure);
  }
  return fixture;
}

async function inspectWorkspace(
  page,
  language,
  viewport,
  workspace,
  failures,
  observations,
  functionalGaps,
) {
  await page.setViewportSize({ width: viewport.width, height: viewport.height });
  await page.goto(
    `${BASE}/?workspace=${encodeURIComponent(workspace)}`,
    { waitUntil: "domcontentloaded" },
  );
  await page.waitForTimeout(350);

  const main = page.locator("main");
  try {
    await main.waitFor({ state: "visible", timeout: 12_000 });
  } catch {
    recordFailure(
      failures,
      `${language.id}/${viewport.id}/${workspace}`,
      "main landmark did not become visible",
    );
  }

  /**
   * The functional gate below judges a surface "after load", so the sweep waits for the page's own
   * workspace read to settle instead of racing it.
   *
   * The page publishes that fact itself (`data-workspace-load-state`, `unread | loading | settled`):
   * it is the batch's state, not `api.loading`, which is also true while an unrelated on-demand
   * action runs, and a settled read is not the same as a boolean that is false before the read even
   * starts. The sweep used to evaluate immediately, so on a slow CI database it measured surfaces
   * whose read was still in flight and reported pending states as lingering loading copy and missing
   * rows. A page that never settles is still a failure - the wait is bounded and its expiry recorded.
   */
  const settleScope = `${language.id}/${viewport.id}/${workspace}`;
  const settled = await page
    .waitForFunction(
      () => [...document.querySelectorAll(".workspace-page")]
        .some((element) => element.dataset.workspaceLoadState === "settled"),
      null,
      { timeout: 20_000 },
    )
    .then(() => true)
    .catch(() => false);
  if (!settled) {
    recordFailure(
      failures,
      settleScope,
      "the workspace read never settled (data-workspace-load-state was not 'settled' after 20s)",
    );
  }

  const state = await page.evaluate(() => ({
    lang: document.documentElement.lang,
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
    h1Count: document.querySelectorAll("main h1").length,
    signInVisible: Boolean(document.querySelector(".sign-in-screen")),
    // Whether the page the deep link asked for is actually on screen. Every other check in this
    // function - the language, the heading count, the overflow comparison, the axe sweep - is
    // vacuous for a hidden page: a `display: none` subtree has no overflow, no visible heading and
    // nothing for axe to judge. That is how a workspace whose page never renders could stay green
    // here for as long as this check was missing.
    pageVisible: [...document.querySelectorAll(".workspace-page")].some((element) => {
      const style = getComputedStyle(element);
      const rect = element.getBoundingClientRect();
      return style.display !== "none" && rect.width > 0 && rect.height > 0;
    }),
    pageCount: document.querySelectorAll(".workspace-page").length,
  }));

  const scope = `${language.id}/${viewport.id}/${workspace}`;
  if (!state.pageVisible) {
    // No exemption: a deep link whose page does not render is a failure for every workspace. The
    // map page's own blank view was the declared one; it is repaired, so the declaration is gone
    // with it rather than left to hide the next occurrence.
    recordFailure(
      failures,
      scope,
      `no workspace page is displayed (mounted pages: ${state.pageCount})`,
    );
  }
  if (!state.lang.toLowerCase().startsWith(language.htmlPrefix)) {
    recordFailure(
      failures,
      scope,
      `document language mismatch: ${state.lang}`,
    );
  }
  if (state.signInVisible) {
    recordFailure(failures, scope, "session fell back to sign-in screen");
  }
  if (state.h1Count !== 1) {
    recordFailure(failures, scope, `expected exactly one main h1, got ${state.h1Count}`);
  }
  if (state.scrollWidth > state.clientWidth + 2) {
    recordFailure(
      failures,
      scope,
      `document horizontal overflow ${state.scrollWidth}px > ${state.clientWidth}px`,
    );
  }

  const violations = await axeViolations(page);
  if (violations.length > 0) {
    recordFailure(failures, scope, `axe violations: ${JSON.stringify(violations)}`);
  }

  // The functional gate: the requested page, its data, and no unfinished loading state. The
  // chrome-level checks above cannot see any of that - which is how a run stayed green while the
  // surfaces it captured were empty.
  await inspectSurfaceFunction(page, workspace, failures, observations, functionalGaps);

  // The route-state badges are only data-dependent markup for the rest of this check: the map
  // overlay renders them when the fixture serves resource-pool paths, and CI 36428725740's
  // contrast defect (white on `#0ea5e9`) hid in exactly that variation. The network page mounts
  // the product's pill markup deterministically and measures it before the page screenshot, so
  // the screenshot below still shows only the application.
  const routeStateBadges = workspace === "network"
    ? await inspectRouteBadgeStates(page, language, viewport, failures, observations)
    : null;

  const screenshotDir = path.join(
    OUTPUT_DIR,
    safeName(language.id),
    viewport.id,
  );
  mkdirSync(screenshotDir, { recursive: true });
  await page.screenshot({
    path: path.join(screenshotDir, `${safeName(workspace)}.png`),
    fullPage: false,
  });

  return {
    language: language.id,
    viewport: viewport.id,
    workspace,
    axeViolations: violations.length,
    h1Count: state.h1Count,
    scrollWidth: state.scrollWidth,
    clientWidth: state.clientWidth,
    routeStateBadges,
  };
}

/**
 * Every page, task and sub-view at 390 px in English and Chinese: nothing makes the page wider than
 * the screen, clipped by the frame or not (scripts/uat/phoneOverflow.mjs). The workspace pass above
 * checks each page's default view; this one walks every task a phone can reach.
 */
async function phoneOverflowSweep(page, failures, observations) {
  await page.setViewportSize({ width: 390, height: 844 });
  let measured = 0;
  for (const language of LANGUAGES) {
    await setLanguage(page, language.id);
    for (const route of PHONE_ROUTES) {
      const scope = `${language.id}/phone-390/${route}`;
      try {
        // A navigation that does not start (a busy dev server on a shared runner) is retried once
        // and reported as such; it is not a layout finding. The geometry check itself is not relaxed.
        try {
          await page.goto(`${BASE}/${route}`, { waitUntil: "domcontentloaded" });
        } catch (error) {
          recordObservation(observations, `${scope}: navigation retried after ${String(error).split("\n")[0].slice(0, 120)}`);
          await page.goto(`${BASE}/${route}`, { waitUntil: "domcontentloaded", timeout: 60_000 });
        }
        await page
          .waitForFunction(
            () => [...document.querySelectorAll(".workspace-page")].some((element) => element.dataset.workspaceLoadState === "settled"),
            null,
            { timeout: 15_000 },
          )
          .catch(() => undefined);
        // Late data (a board, a map overlay) changes geometry after the read settles.
        await page.waitForTimeout(600);
        const { problems } = await page.evaluate(measurePhoneOverflow);
        for (const problem of problems) recordFailure(failures, scope, `phone overflow: ${problem}`);
        // Enums are said in words on every page a user works on (UX_REFERENCE rule 21).
        if (!ENUM_RULE_EXEMPT_ROUTES.has(route)) {
          const enums = await page.evaluate(findVisibleEnums);
          if (enums.length) recordFailure(failures, scope, `raw enum on screen: ${enums.join(", ")}`);
          // The page contract (design basis H.1): purpose line, empty states with a reason, no JSON upload.
          const contract = await page.evaluate(checkPageContract, {
            needsPurpose: PURPOSE_ROUTES.has(route),
            jsonUploadAllowed: JSON_UPLOAD_PENDING_REMOVAL.has(route),
          });
          for (const problem of contract.problems) recordFailure(failures, scope, `page contract: ${problem}`);
        }
        // The live principle (UX_REFERENCE rule 25): choose records, never type their ids.
        if (!ID_INPUT_EXEMPT_ROUTES.has(route)) {
          const typedIds = await page.evaluate(findIdInputs);
          if (typedIds.length) recordFailure(failures, scope, `typed identifier: ${typedIds.join("; ")}`);
        }
        measured += 1;
      } catch (error) {
        recordFailure(failures, scope, error);
      }
    }
  }
  await setLanguage(page, "en");
  await page.setViewportSize({ width: 1366, height: 768 });
  recordObservation(observations, `phone-overflow: measured ${measured} page views at 390 px`);
}

async function interactionChecks(page, failures) {
  await setLanguage(page, "en");
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`${BASE}/?workspace=market`, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(350);

  const preferenceTrigger = page.locator(".topbar-preferences-trigger");
  try {
    await preferenceTrigger.click();
    const menu = page.locator('[role="menu"]#topbar-preferences-menu');
    await menu.waitFor({ state: "visible", timeout: 5_000 });
    // Wait for the menu to hold focus before exercising its keyboard model, rather than assuming a
    // frame has run: the popover moves focus into itself on the next animation frame, and a run that
    // pressed ArrowDown before that was testing an unspecified state.
    await page
      .waitForFunction(() => document.activeElement?.closest("#topbar-preferences-menu") !== null, {
        timeout: 5_000,
      })
      .catch(() => recordFailure(failures, "interaction/preferences", "the menu never took focus"));
    await page.keyboard.press("ArrowDown");
    await page.keyboard.press("Escape");
    // Focus restoration is asserted as an outcome with a bounded wait rather than as an instant: a
    // surface that moves focus on the next frame is not wrong, and a surface that never moves it
    // still fails. (The header menu now moves it synchronously, so this passes on the first read.)
    let focusReturned = false;
    for (let attempt = 0; attempt < 20 && !focusReturned; attempt += 1) {
      focusReturned = await preferenceTrigger.evaluate(
        (element) => document.activeElement === element,
      );
      if (!focusReturned) await page.waitForTimeout(50);
    }
    if (!focusReturned) {
      recordFailure(failures, "interaction/preferences", "Escape did not return focus to invoker");
    }
  } catch (error) {
    recordFailure(failures, "interaction/preferences", error);
  }

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`${BASE}/?workspace=network`, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(350);
  // Compact shell: one row, and the lines of work plus the
  // trading context in a drawer that starts closed, opens from the menu button, shows the context
  // controls, and closes on Escape with focus back on the button. The account menu stays on the
  // bar (#39).
  try {
    const menu = page.locator("button.topbar-menu-button");
    await menu.waitFor({ state: "visible", timeout: 10_000 });
    if ((await menu.getAttribute("aria-expanded")) !== "false") {
      recordFailure(failures, "interaction/narrow-disclosure", "the compact drawer should start closed");
    }
    if ((await page.locator(".topbar-preferences-trigger").count()) === 0) {
      recordFailure(failures, "interaction/narrow-disclosure", "the account menu is not on the compact bar");
    }
    // The trading context is set in the page itself (its context line), on a phone too.
    await page.locator(".trading-context-controls").first().waitFor({ state: "visible", timeout: 10_000 });
    await menu.click();
    await page.locator("#topbar-drawer nav").waitFor({ state: "visible", timeout: 5_000 });
    await page.keyboard.press("Escape");
    await page.locator("#topbar-drawer").waitFor({ state: "detached", timeout: 5_000 });
    const focusBack = await menu.evaluate((element) => document.activeElement === element);
    if (!focusBack) {
      recordFailure(failures, "interaction/narrow-disclosure", "Escape did not return focus to the menu button");
    }
  } catch (error) {
    recordFailure(failures, "interaction/narrow-disclosure", error);
  }

  // The day board (the desk's clock). The seeded UAT fixture declares two nomination windows, so a
  // deadline row must exist: this asserts the whole chain the unit and API tests assert in pieces -
  // the fixture declaration, the READ-floor route, the gas-day resolution and the panel - against a
  // running browser. The instant shown must be the API's resolved one (a UTC timestamp), and the
  // countdown beside it must be labelled as the browser's clock, because those are two clocks.
  // The board is read on the nominations task, where its deadlines are the work: the decision
  // cases, where the workspace lands, leave it out (a frozen case has no cut-off to meet).
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`${BASE}/?workspace=scenario&task=nomination`, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(500);
  try {
    const board = page.locator("section.day-board");
    await board.waitFor({ state: "visible", timeout: 10_000 });
    const disclosure = board.locator("details.day-board-disclosure");
    const summary = disclosure.locator("summary.day-board-summary");
    await summary.waitFor({ state: "visible", timeout: 10_000 });
    if (await disclosure.getAttribute("open") !== null) {
      recordFailure(failures, "interaction/day-board", "evidence should start collapsed");
    }
    // Exercise the actual keyboard journey before checking the unchanged deadline evidence.
    await summary.press("Enter");
    if (await disclosure.getAttribute("open") === null) {
      recordFailure(failures, "interaction/day-board", "Enter did not disclose the evidence");
    }
    const deadlines = board.locator(".day-board-clock .day-board-deadline strong");
    await deadlines
      .first()
      .waitFor({ state: "visible", timeout: 10_000 })
      .catch(() =>
        recordFailure(
          failures,
          "interaction/day-board",
          "no nomination-window deadline rendered (the fixture declares two)",
        ),
      );
    const rendered = await deadlines.allTextContents();
    if (rendered.length < 2) {
      recordFailure(
        failures,
        "interaction/day-board",
        `expected two declared windows, rendered ${rendered.length}`,
      );
    }
    // The instant is shown in the reader's zone (UX_REFERENCE rule 17), always with the zone named.
    for (const value of rendered) {
      if (!/\b(UTC|GMT[+-]?\d*|CES?T|[A-Z]{2,5}T)\b/.test(value)) {
        recordFailure(
          failures,
          "interaction/day-board",
          `deadline does not name the zone it is shown in: ${value}`,
        );
      }
    }
    const qualifiers = await board
      .locator(".day-board-clock .day-board-qualifier")
      .allTextContents();
    if (qualifiers.length === 0) {
      recordFailure(
        failures,
        "interaction/day-board",
        "the countdown is not labelled with the clock it was measured against",
      );
    }
    // The board must be usable whatever time the sweep runs: every window row either still has time
    // left on this gas day's deadline, or states the next occurrence the API resolved. A row that
    // has closed without saying when the window next opens leaves the desk with nothing to act on.
    await page
      .waitForFunction(
        () => {
          const rows = [...document.querySelectorAll(".day-board-clock .day-board-row")];
          if (rows.length === 0) return false;
          return rows.every((row) => {
            const overdue = row.querySelector(".day-board-countdown.is-overdue") !== null;
            if (!overdue) return true;
            return row.querySelector(".day-board-next-window") !== null;
          });
        },
        { timeout: 10_000 },
      )
      .catch(() =>
        recordFailure(
          failures,
          "interaction/day-board",
          "a closed window states no next occurrence",
        ),
      );
    const basis = await board.locator(".day-board-clock .day-board-note").first().textContent();
    if (!basis || !/utc-clock-on-gas-day|UTC/i.test(basis)) {
      recordFailure(
        failures,
        "interaction/day-board",
        `the day board does not state the clock basis it assumed: ${basis}`,
      );
    }
  } catch (error) {
    recordFailure(failures, "interaction/day-board", error);
  }
}

/**
 * The glossary's own interaction: the left term index selects, the right wiki article follows.
 *
 * The scoped read-to-render check proves the index rendered the terms its read returned; it cannot
 * prove the index is a control, and this surface's recorded 2026-09-19 finding was only ever a
 * statement about page copy. The two-pane walkthrough at b566459
 * was a visual review with no executable assertion that a
 * selection changes the article. This clicks a term the article is *not* showing and holds the
 * result to the record, never to the copy:
 *
 * - the article starts on a term the read returned, so the comparison below is not vacuous;
 * - after the click the article carries the clicked term's own `data-record-id`;
 * - the article's definition is the clicked term's definition from the same read;
 * - the index's own filter is exercised on the term it just selected: searching for the selected
 *   term's own name must keep that term in the index rather than hiding it.
 */
/**
 * The answer bar in the Ctrl K palette (keyboard first): an instant calculation is the selected
 * option and is announced, Tab takes the result into the field, a definition question opens the
 * glossary on Enter, `?` offers Ask and Enter shows its panel, and Escape leaves the panel before
 * it closes the palette. axe runs over the palette with an answer row and with the Ask panel, and
 * the palette may not overflow a phone-width screen.
 */
async function answerBarInteraction(page, failures) {
  const scope = "interaction/answer-bar";
  try {
    await setLanguage(page, "en");
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`${BASE}/?workspace=market`, { waitUntil: "domcontentloaded" });
    await page.locator(".topbar-command").waitFor({ state: "visible", timeout: 20_000 });
    await page.keyboard.press("Control+k");
    const input = page.locator(".command-palette-input");
    await input.waitFor({ state: "visible", timeout: 5_000 });
    await input.fill("(42.5-39.8)*30");
    const value = page.locator('#palette-answer [data-answer-value]');
    await value.waitFor({ state: "visible", timeout: 5_000 });
    if ((await value.textContent())?.trim() !== "81") recordFailure(failures, scope, "the calculation did not answer 81");
    if ((await input.getAttribute("aria-activedescendant")) !== "palette-answer") {
      recordFailure(failures, scope, "the answer row is not the selected option");
    }
    const live = (await page.locator(".answer-live").textContent()) ?? "";
    if (!live.includes("81")) recordFailure(failures, scope, `the live region did not announce the answer: ${live}`);
    const violations = await axeViolations(page, ".command-palette");
    if (violations.length) recordFailure(failures, scope, `axe violations with an answer row: ${JSON.stringify(violations)}`);
    await input.press("Tab");
    if ((await input.inputValue()) !== "81") recordFailure(failures, scope, "Tab did not take the result into the field");

    await input.fill("TTF Dec-26 to");
    await page.waitForTimeout(400);
    if (await page.locator("#palette-answer").count()) recordFailure(failures, scope, "a half-typed query showed an answer");

    await input.fill("what is TTF");
    const glossary = page.locator('#palette-answer[data-answer-kind="glossary"]');
    if (await glossary.waitFor({ state: "visible", timeout: 5_000 }).then(() => true, () => false)) {
      await input.press("Enter");
      await page.waitForFunction(() => new URL(window.location.href).searchParams.get("term") === "TTF", null, { timeout: 5_000 })
        .catch(() => recordFailure(failures, scope, "Enter on a glossary answer did not open the TTF entry"));
    } else {
      recordFailure(failures, scope, "a definition question with a glossary hit showed no glossary answer");
    }

    await page.keyboard.press("Control+k");
    await input.waitFor({ state: "visible", timeout: 5_000 });
    await input.fill("?what is going on with outages this week");
    const askRow = page.locator("#palette-ask");
    await askRow.waitFor({ state: "visible", timeout: 5_000 });
    await input.press("Enter");
    const panel = page.locator('.answer-ask-panel[aria-busy="false"]');
    await panel.waitFor({ state: "visible", timeout: 30_000 });
    const panelViolations = await axeViolations(page, ".command-palette");
    if (panelViolations.length) recordFailure(failures, scope, `axe violations in the Ask panel: ${JSON.stringify(panelViolations)}`);
    await page.keyboard.press("Escape");
    if (await page.locator(".answer-ask-panel").count()) recordFailure(failures, scope, "Escape did not leave the Ask panel");
    if (!(await input.isVisible())) recordFailure(failures, scope, "the first Escape closed the palette instead of the panel");
    await page.keyboard.press("Escape");
    if (await page.locator(".command-palette").count()) recordFailure(failures, scope, "the second Escape did not close the palette");

    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator(".topbar-command").click();
    await input.fill("10 mcm/d to GWh/d");
    await page.locator("#palette-answer").waitFor({ state: "visible", timeout: 5_000 });
    const overflow = await page.evaluate(() => {
      const box = document.querySelector(".command-palette")?.getBoundingClientRect();
      return box ? box.right > window.innerWidth + 1 || box.left < -1 : true;
    });
    if (overflow) recordFailure(failures, scope, "the palette overflows a 390 px screen");
    await page.keyboard.press("Escape");
  } catch (error) {
    recordFailure(failures, scope, error);
  } finally {
    await page.setViewportSize({ width: 1440, height: 900 }).catch(() => {});
  }
}

async function glossaryTermSelectionInteraction(page, failures) {
  const scope = "interaction/glossary-term-selection";
  try {
    await setLanguage(page, "en");
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`${BASE}/?workspace=glossary`, { waitUntil: "domcontentloaded" });
    const settled = await page
      .waitForFunction(
        () => [...document.querySelectorAll(".workspace-page")]
          .some((element) => element.dataset.workspaceLoadState === "settled"),
        null,
        { timeout: 20_000 },
      )
      .then(() => true)
      .catch(() => false);
    if (!settled) {
      throw new Error("the glossary workspace read never settled");
    }

    const readRows = await page.evaluate(async () => {
      const response = await fetch("/api/glossary?limit=5", { credentials: "include" });
      if (!response.ok) throw new Error(`the glossary read answered ${response.status}`);
      const body = await response.json();
      return (Array.isArray(body?.data) ? body.data : []).map((row) => ({
        id: typeof row?.term_id === "string" ? row.term_id.trim() : "",
        term: typeof row?.term === "string" ? row.term : "",
        definition: typeof row?.definition_en === "string" ? row.definition_en : "",
      }));
    });
    const terms = readRows.filter((row) => row.id !== "");
    if (terms.length < 2) {
      throw new Error(
        `the glossary read returned ${terms.length} identifiable term(s): a different term cannot`
        + " be selected",
      );
    }

    const article = page.locator('[data-record="glossary-article"]');
    await article.waitFor({ state: "visible", timeout: 10_000 });
    const initialId = (await article.getAttribute("data-record-id")) ?? "";
    if (!terms.some((row) => row.id === initialId)) {
      recordFailure(
        failures,
        scope,
        `the article opens on '${initialId || "(no term)"}', which the glossary read did not return`,
      );
    }

    const next = terms.find((row) => row.id !== initialId);
    if (!next) {
      // Only possible if the read returned the same id twice, which is the backend's defect, not
      // a page to click around.
      recordFailure(failures, scope, `every term the read returned carries '${initialId}'`);
      return;
    }
    const renderedIds = await page
      .locator('[data-record="glossary-term"]')
      .evaluateAll((cards) => cards.map((card) => card.getAttribute("data-record-id")));
    const cardIndex = renderedIds.indexOf(next.id);
    if (cardIndex === -1) {
      recordFailure(
        failures,
        scope,
        `the term index renders no row for '${next.id}', a term its own read returned`,
      );
      return;
    }
    await page.locator('[data-record="glossary-term"]').nth(cardIndex).click();

    const followed = await page
      .waitForFunction(
        (id) => document.querySelector('[data-record="glossary-article"]')
          ?.getAttribute("data-record-id") === id,
        next.id,
        { timeout: 10_000 },
      )
      .then(() => true)
      .catch(() => false);
    if (!followed) {
      const stayed = (await article.getAttribute("data-record-id")) || "(no term)";
      recordFailure(
        failures,
        scope,
        `selecting '${next.id}' left the wiki article on '${stayed}'`,
      );
      return;
    }

    const definition = ((await article.locator(".glossary-definition").first().textContent()) ?? "").trim();
    const expected = next.definition.trim();
    if (expected !== "" && definition !== expected) {
      recordFailure(
        failures,
        scope,
        `the wiki article shows '${next.id}' with copy its own read did not return:`
        + ` '${definition.slice(0, 120)}'`,
      );
    }

    if (next.term !== "") {
      // The index's filter is the surface's search. Searching for the selected term's own name is
      // the one query whose expected answer this read knows without reimplementing the filter: the
      // term must stay in the index, and the article must stay on it.
      await page.locator(".glossary-left-rail input").first().fill(next.term);
      const filteredIds = await page
        .locator('[data-record="glossary-term"]')
        .evaluateAll((cards) => cards.map((card) => card.getAttribute("data-record-id")));
      if (!filteredIds.includes(next.id)) {
        recordFailure(
          failures,
          scope,
          `filtering the term index by '${next.term}' hides the term its own read returned`,
        );
      } else if ((await article.getAttribute("data-record-id")) !== next.id) {
        recordFailure(
          failures,
          scope,
          `filtering the term index by '${next.term}' moved the article off the selected term`,
        );
      }
    }
  } catch (error) {
    recordFailure(failures, scope, error);
  }
}

/**
 * The Source Center's own interaction: the catalog renders its read's rows, a row selects, the
 * detail panel follows it, and the surface's category filter shows exactly the rows of the
 * category it was asked for.
 *
 * The surface carried a declared functional gap that was a statement about page copy ("sources
 * return rows while the administration surface reports Total sources 0"), measured by a heuristic
 * that read the page's first 400 characters: it could neither see the table nor name the row it
 * believed was missing, and it could not read the Chinese page at all. What replaces it is the
 * workflow itself, held against the read the surface makes:
 *
 * - the catalog task (the surface's registered-feeds task, whose category filter is "all") renders
 *   exactly the registered sources `GET /api/sources` returned - by each source's own `source_id`,
 *   in both directions, so a missing, hidden or foreign row is named by its id. The default task
 *   is the priority queue, a filtered subset of the same read, which is why the rows are compared
 *   in the declared task rather than in the task the deep link opens on;
 * - the detail panel opens on a source the read returned, and clicking a *different* row moves it
 *   to that row's own record, carrying that source's own system name from the same read;
 * - the category filter is exercised on a category the read declares for that row: filtering to it
 *   must leave exactly the read's rows of that category - none missing and none foreign - and
 *   asking for "all" again must bring the whole read back. The filter is a control, not copy.
 *
 * The interaction only clicks the surface's own task, filter and row controls; the ingestion-run
 * and credential controls are never touched, so it performs no write against the API.
 */
async function sourceCenterSelectionInteraction(page, failures) {
  const scope = "interaction/source-center-selection";
  /** The catalog's visible rows, collected by the sweep's own collector. */
  const renderedRowIds = async () => {
    const evidence = await page.evaluate(collectVisibleElements, {
      groups: [{ rowSelectors: ['[data-record="source-row"]'], emptySelector: null }],
    });
    return evidence[0]?.recordIds ?? [];
  };
  const difference = (actual, expected) => {
    const missing = expected.filter((id) => !actual.includes(id));
    const foreign = actual.filter((id) => !expected.includes(id));
    return `${missing.length} missing (${missing.slice(0, 4).join(" | ") || "none"}),`
      + ` ${foreign.length} not in the read (${foreign.slice(0, 4).join(" | ") || "none"})`;
  };
  try {
    await setLanguage(page, "en");
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`${BASE}/?workspace=sources`, { waitUntil: "domcontentloaded" });
    const settled = await page
      .waitForFunction(
        () => [...document.querySelectorAll(".workspace-page")]
          .some((element) => element.dataset.workspaceLoadState === "settled"),
        null,
        { timeout: 20_000 },
      )
      .then(() => true)
      .catch(() => false);
    if (!settled) {
      throw new Error("the sources workspace read never settled");
    }

    const readRows = await page.evaluate(async () => {
      const response = await fetch("/api/sources", { credentials: "include" });
      if (!response.ok) throw new Error(`the sources read answered ${response.status}`);
      const body = await response.json();
      return Array.isArray(body?.data) ? body.data : null;
    });
    if (!Array.isArray(readRows)) {
      throw new Error("the sources read served no row set");
    }
    const sources = readRows.map((row) => ({
      id: typeof row?.source_id === "string" ? row.source_id.trim() : "",
      system: typeof row?.source_system === "string" ? row.source_system : "",
      category: typeof row?.category === "string" ? row.category : "",
    }));
    const unidentified = sources.filter((row) => row.id === "").length;
    if (unidentified > 0) {
      recordFailure(
        failures,
        scope,
        `${unidentified} row(s) the sources read returned carry no source_id, so the catalog`
        + " cannot be compared with them",
      );
      return;
    }
    if (sources.length < 2) {
      throw new Error(
        `the sources read returned ${sources.length} identified source(s): a different row cannot`
        + " be selected",
      );
    }

    // The task that renders the whole read. The surface opens on its priority queue, which filters
    // the same rows down to the sources needing attention, so the comparison runs in the declared
    // catalog task - never as filtered rows against an unfiltered read.
    if (!(await activateTaskTab(page, "source-tab-catalog"))) {
      recordFailure(
        failures,
        scope,
        "the catalog task never became the active one, so the rows it declares could not be"
        + " compared in it",
      );
      return;
    }

    const dailyIds = sources.filter((row) => !/_sim$/i.test(row.system)).map((row) => row.id);
    const testToggle = page.locator('.source-test-toggle input[type="checkbox"]');
    if (dailyIds.length !== sources.length) {
      if ((await testToggle.count()) !== 1 || await testToggle.isChecked()) {
        throw new Error("test sources must have an explicit opt-in and be hidden by default");
      }
    }
    await page.waitForFunction(catalogRendersExactly, dailyIds, { timeout: 5_000 });
    await setCatalogTestSources(page, true);
    const readIds = sources.map((row) => row.id);
    const catalogIds = await renderedRowIds();
    const missing = readIds.filter((id) => !catalogIds.includes(id));
    const foreign = catalogIds.filter((id) => !readIds.includes(id));
    if (missing.length > 0 || foreign.length > 0) {
      recordFailure(
        failures,
        scope,
        "the catalog does not render the sources its own read returned:"
        + ` ${difference(catalogIds, readIds)}`,
      );
      if (missing.length > 0) return;
    }

    const detail = page.locator('[data-record="source-detail"]');
    await detail.waitFor({ state: "visible", timeout: 10_000 });
    const openedId = (await detail.getAttribute("data-record-id")) ?? "";
    if (!sources.some((row) => row.id === openedId)) {
      recordFailure(
        failures,
        scope,
        `the detail panel opens on '${openedId || "(no source)"}', which the sources read did not`
        + " return",
      );
    }

    const next = sources.find((row) => row.id !== openedId);
    if (!next) {
      // Only possible if the read returned the same id twice, which is the backend's defect, not a
      // table to click around.
      recordFailure(failures, scope, `every source the read returned carries '${openedId}'`);
      return;
    }
    if (!/^[A-Za-z0-9_-]+$/.test(next.id)) {
      recordFailure(
        failures,
        scope,
        `the read returned '${next.id}' as a source_id, which cannot address its own row`,
      );
      return;
    }
    const row = page.locator(`[data-record="source-row"][data-record-id="${next.id}"]`);
    if ((await row.count()) === 0) {
      recordFailure(
        failures,
        scope,
        `the catalog renders no row for '${next.id}', a source its own read returned`,
      );
      return;
    }
    await row.first().locator(".source-row-select").click();

    const followed = await page
      .waitForFunction(
        (id) => document.querySelector('[data-record="source-detail"]')
          ?.getAttribute("data-record-id") === id,
        next.id,
        { timeout: 10_000 },
      )
      .then(() => true)
      .catch(() => false);
    if (!followed) {
      const stayed = (await detail.getAttribute("data-record-id")) || "(no source)";
      recordFailure(failures, scope, `selecting '${next.id}' left the detail panel on '${stayed}'`);
      return;
    }
    const shownSystem = ((await detail.locator("h2").first().textContent()) ?? "").trim();
    if (next.system !== "" && shownSystem !== next.system) {
      recordFailure(
        failures,
        scope,
        `the detail panel shows '${next.id}' with a source name its own read did not return:`
        + ` '${shownSystem.slice(0, 80)}'`,
      );
    }

    // The surface's filter. The category comes from the read's own row, so the expected answer is
    // the read's rows of that category - the harness never reimplements the filter's matching rule.
    const filter = page.locator(`[data-source-category="${next.category}"]`);
    if (next.category === "" || (await filter.count()) === 0) {
      recordFailure(
        failures,
        scope,
        `the surface offers no category filter for '${next.category || "(no category)"}', which`
        + ` its own read declares for '${next.id}'`,
      );
      return;
    }
    const expectedFiltered = sources
      .filter((item) => item.category === next.category)
      .map((item) => item.id);
    await filter.click();
    const filtered = await page
      .waitForFunction(catalogRendersExactly, expectedFiltered, { timeout: 5_000 })
      .then(() => true)
      .catch(() => false);
    if (!filtered) {
      const shown = await renderedRowIds();
      recordFailure(
        failures,
        scope,
        `filtering the catalog by '${next.category}' did not leave exactly the rows its own read`
        + ` carries for that category: ${difference(shown, expectedFiltered)}`,
      );
    }
    if ((await filter.getAttribute("aria-pressed")) !== "true") {
      recordFailure(
        failures,
        scope,
        `the category filter for '${next.category}' is not the one the surface reports as pressed`
        + " after it was applied",
      );
    }
    const filteredDetailId = (await detail.getAttribute("data-record-id")) ?? "";
    if (!expectedFiltered.includes(filteredDetailId)) {
      recordFailure(
        failures,
        scope,
        `filtering by '${next.category}' left the detail panel on '${filteredDetailId || "(no source)"}',`
        + " which the filtered task does not hold",
      );
    }

    // Asked back to "all", the catalog must hold every row the read returned again: a filter that
    // cannot be undone is a one-way door, not a view.
    await page.locator('[data-source-category="all"]').click();
    const restored = await page
      .waitForFunction(catalogRendersExactly, readIds, { timeout: 5_000 })
      .then(() => true)
      .catch(() => false);
    if (!restored) {
      const shown = await renderedRowIds();
      recordFailure(
        failures,
        scope,
        "asking for the 'all' category did not put the catalog back on every row its own read"
        + ` returned: ${difference(shown, readIds)}`,
      );
    }
  } catch (error) {
    recordFailure(failures, scope, error);
  }
}

/**
 * True when the surface's own source rows are exactly the ids `wanted`, one row each.
 *
 * Declared at module scope because the sweep serialises it into the page
 * (`page.waitForFunction`), so it may not reference anything outside its own body - the attribute
 * name included. It is the bounded wait's condition, not the verdict: a run that never converges
 * is reported by the caller with the difference between the two sets.
 */
function catalogRendersExactly(wanted) {
  const rendered = [...document.querySelectorAll('[data-record="source-row"]')]
    .map((element) => element.getAttribute("data-record-id"));
  if (rendered.length !== wanted.length) return false;
  const remaining = [...wanted];
  for (const id of rendered) {
    const at = remaining.indexOf(id);
    if (at === -1) return false;
    remaining.splice(at, 1);
  }
  return true;
}

/**
 * The one read the registry-failure interaction refuses: `GET /api/sources`, query string or not.
 *
 * It is deliberately not a broader path: a pattern that also matched `/api/sources/{id}/run` would
 * intercept a write the check must never touch.
 */
const SOURCES_READ_ROUTE = /\/api\/sources(\?.*)?$/;

/**
 * True when the surface has recovered from the refused registry read: no failed-registry notice
 * and exactly the source rows the platform serves, one each.
 *
 * Declared at module scope because the sweep serialises it into the page
 * (`page.waitForFunction`), so it may not reference anything outside its own body - the attribute
 * names included. It is the bounded wait's condition, not the verdict: a run that never converges
 * is reported by the caller with the difference between the two sets.
 */
function registryRecovered(wanted) {
  const surface = document.querySelector("[data-source-registry-state]");
  if (surface?.getAttribute("data-source-registry-state") === "failed") return false;
  if (document.querySelector('[data-registry-notice="failed"]') !== null) return false;
  const rendered = [...document.querySelectorAll('[data-record="source-row"]')]
    .map((element) => element.getAttribute("data-record-id"));
  if (rendered.length !== wanted.length) return false;
  const remaining = [...wanted];
  for (const id of rendered) {
    const at = remaining.indexOf(id);
    if (at === -1) return false;
    remaining.splice(at, 1);
  }
  return true;
}

/**
 * The Source Center's failure path: the registry read is refused by the harness itself, and the
 * surface must state that failure - with the store's own bounded retry, scoped to this surface -
 * instead of the false zero it used to render (`Total sources 0` beside `No active warnings`,
 * recorded in the functional acceptance, 2026-09-25 limits).
 *
 * Exactly one read is refused: `GET /api/sources`, the read the surface's own lane performs
 * (`api.sources` in the client). The refusal is a real 503 the harness fulfils, so nothing about
 * the application is mocked out - only the platform's answer for that one request. Then:
 *
 * - the surface must declare its failure state (`data-source-registry-state="failed"`, with a
 *   failure notice) and must present no measurement at all - no source row, no measured-empty
 *   marker, no KPI strip - because a read that never answered is not a count of zero;
 * - the surface must offer its retry control, enabled while no attempt is in flight (the store's
 *   own path refuses a second concurrent attempt, which the unit tests hold);
 * - the harness removes the interception, and the surface's own retry must bring back exactly the
 *   registry `GET /api/sources` then serves - by each source's own `source_id`, in both
 *   directions, with the failed notice gone.
 *
 * The interaction clicks only the surface's own retry control; no ingestion run, credential write
 * or source-registry write is performed.
 */
async function sourceRegistryFailureInteraction(page, failures) {
  const scope = "interaction/source-registry-failure";
  const refusal = {
    url: null,
    status: 503,
    active: true,
    refusals: 0,
    consoleEntries: [],
  };
  const handler = async (route) => {
    const request = route.request();
    if (request.method() !== "GET") {
      // Only the surface's own read is refused: anything else on this path reaches the app.
      await route.continue();
      return;
    }
    refusal.url = request.url();
    refusal.refusals += 1;
    await route.fulfill({
      status: refusal.status,
      contentType: "application/json",
      body: JSON.stringify({ detail: { error: "service_unavailable" } }),
    });
  };
  inducedReadRefusals.push(refusal);
  await page.route(SOURCES_READ_ROUTE, handler);
  try {
    await setLanguage(page, "en");
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`${BASE}/?workspace=sources`, { waitUntil: "domcontentloaded" });
    const settled = await page
      .waitForFunction(
        () => [...document.querySelectorAll(".workspace-page")]
          .some((element) => element.dataset.workspaceLoadState === "settled"),
        null,
        { timeout: 20_000 },
      )
      .then(() => true)
      .catch(() => false);
    if (!settled) {
      recordFailure(
        failures,
        scope,
        "the sources workspace read never settled while the registry read was refused",
      );
      return refusal;
    }
    if (refusal.refusals === 0) {
      recordFailure(
        failures,
        scope,
        "the harness's own refusal never reached the page: the surface's registry read is not the"
        + " GET this check intercepts",
      );
      return refusal;
    }

    const refused = await page.evaluate(() => ({
      state: document.querySelector("[data-source-registry-state]")
        ?.getAttribute("data-source-registry-state") ?? "",
      failedNotice: document.querySelector('[data-registry-notice="failed"]') !== null,
      rows: document.querySelectorAll('[data-record="source-row"]').length,
      measuredEmpty: document.querySelectorAll('[data-empty-state="source-rows"]').length,
      kpiStrips: document.querySelectorAll(".source-readiness-strip .metric-inline").length,
      retryControls: document.querySelectorAll("[data-source-registry-retry]").length,
      retryDisabled: document.querySelector("[data-source-registry-retry]")?.disabled ?? null,
    }));
    const refusedFailures = evaluateRefusedRegistry(refused);
    for (const detail of refusedFailures) recordFailure(failures, scope, detail);
    if (refusedFailures.length > 0) {
      // A surface that does not state the failure (or offers no retry) cannot be walked further:
      // the recovery half would be measured against a surface in an undefined state.
      return refusal;
    }

    // The recovery half: the harness stops refusing, and the surface's own retry must bring back
    // exactly the registry the platform serves.
    refusal.active = false;
    await page.unroute(SOURCES_READ_ROUTE, handler);
    const readRows = await page.evaluate(async () => {
      const response = await fetch("/api/sources", { credentials: "include" });
      if (!response.ok) throw new Error(`the sources read answered ${response.status}`);
      const body = await response.json();
      return Array.isArray(body?.data)
        ? body.data.map((row) => (typeof row?.source_id === "string" ? row.source_id.trim() : ""))
        : null;
    });
    if (!Array.isArray(readRows) || readRows.length === 0 || readRows.some((id) => id === "")) {
      recordFailure(
        failures,
        scope,
        "the registry read served no identifiable source once the harness stopped refusing it, so"
        + " the retry could not be compared",
      );
      return refusal;
    }
    // The surface opens on its priority queue, a filtered subset of the same read: the recovered
    // rows are compared in the catalog task, as the catalog comparison does.
    if (!(await activateTaskTab(page, "source-tab-catalog"))) {
      recordFailure(
        failures,
        scope,
        "the catalog task never became the active one, so the recovered rows could not be"
        + " compared in it",
      );
      return refusal;
    }
    await page.locator("[data-source-registry-retry]").first().click();
    // The opt-in is absent while the registry is failed/empty; wait for the
    // successful retry to mount it before asking to compare every registry row.
    await page.waitForFunction(
      () => document.querySelector("[data-source-registry-state]")
        ?.getAttribute("data-source-registry-state") === "ready",
      null,
      { timeout: 15_000 },
    );
    await setCatalogTestSources(page, true);
    const recovered = await page
      .waitForFunction(registryRecovered, readRows, { timeout: 15_000 })
      .then(() => true)
      .catch(() => false);
    if (!recovered) {
      const state = await page.evaluate(() =>
        document.querySelector("[data-source-registry-state]")
          ?.getAttribute("data-source-registry-state") ?? "",
      );
      const recoveryFailures = evaluateRegistryRecovery(
        await page.evaluate(() => ({
          failedNotice: document.querySelector('[data-registry-notice="failed"]') !== null,
          recordIds: [...document.querySelectorAll('[data-record="source-row"]')]
            .map((element) => element.getAttribute("data-record-id")),
        })),
        readRows,
      );
      recordFailure(
        failures,
        scope,
        `the surface's own retry did not restore its registry read (state '${state || "(no state)"}')`,
      );
      for (const detail of recoveryFailures) recordFailure(failures, scope, detail);
    }
  } catch (error) {
    recordFailure(failures, scope, error);
  } finally {
    refusal.active = false;
    await page.unroute(SOURCES_READ_ROUTE, handler).catch(() => {});
  }
  return refusal;
}

/**
 * The one read the capacity-board failure interaction refuses: `GET /api/physical/capacity`,
 * query string or not - the capacity lane of the operating board's own join (`api.capacity`).
 *
 * It is deliberately not a broader path: the route carries no other method the check could reach,
 * but a non-GET on this path is continued rather than refused.
 */
const CAPACITY_READ_ROUTE = /\/api\/physical\/capacity(\?.*)?$/;

/**
 * True when the operating board has recovered from the refused capacity read: no notice, and the
 * state its two reads now support.
 *
 * Declared at module scope because the sweep serialises it into the page
 * (`page.waitForFunction`), so it may not reference anything outside its own body. It is the
 * bounded wait's condition, not the verdict: a run that never converges is reported by the caller
 * through the pure recovery rule.
 */
function capacityBoardRecovered(wanted) {
  const surface = document.querySelector("[data-capacity-read-state]");
  const state = surface?.getAttribute("data-capacity-read-state") ?? "";
  if (state !== wanted) return false;
  return document.querySelector("[data-capacity-notice]") === null;
}

/**
 * The operating board's failure path: the capacity read is refused by the harness itself, and the
 * board must state which of its two required reads did not answer instead of presenting a joined
 * zero - the recorded defect being a board of `0 / 0` with the filter sentence "No operating
 * points match the current filters." while the capacity read had not answered.
 *
 * Exactly one read is refused: `GET /api/physical/capacity`, the read the surface's own lane
 * performs. The refusal is a real 503 the harness fulfils, so nothing about the application is
 * mocked out - only the platform's answer for that one request. Then:
 *
 * - the board must declare `failed` (it holds no row) or `partial` (the flow read answered with
 *   rows, which stay on screen as an explicitly incomplete reading) - never `ready`, `empty`,
 *   `pending` or `unread` - with a notice naming the read that did not answer;
 * - it must present no measurement: no KPI strip, no `data-empty-state="capacity-operating-points"`
 *   marker, no filter result, and no row at all in the `failed` state;
 * - it must offer its retry control, enabled while no attempt is in flight (the store's own path
 *   refuses a second concurrent attempt, which the unit tests hold);
 * - the harness removes the interception, and the board's own retry must leave it stating the
 *   reading its two reads now support (`ready` when either served a row, the measured `empty` when
 *   both answered with none) with the notice gone. The joined rows themselves are compared by the
 *   sweep's own probe (`functional/capacity`, `evaluateCapacityBoardJoin`); this interaction
 *   measures the refusal and recovery states.
 *
 * The interaction clicks only the board's own retry control; no capacity, flow or reference write
 * is performed.
 */
async function capacityBoardFailureInteraction(page, failures) {
  const scope = "interaction/capacity-board-failure";
  const refusal = {
    url: null,
    status: 503,
    active: true,
    refusals: 0,
    consoleEntries: [],
  };
  const handler = async (route) => {
    const request = route.request();
    if (request.method() !== "GET") {
      await route.continue();
      return;
    }
    refusal.url = request.url();
    refusal.refusals += 1;
    await route.fulfill({
      status: refusal.status,
      contentType: "application/json",
      body: JSON.stringify({ detail: { error: "service_unavailable" } }),
    });
  };
  inducedReadRefusals.push(refusal);
  await page.route(CAPACITY_READ_ROUTE, handler);
  try {
    await setLanguage(page, "en");
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`${BASE}/?workspace=capacity`, { waitUntil: "domcontentloaded" });
    const settled = await page
      .waitForFunction(
        () => [...document.querySelectorAll(".workspace-page")]
          .some((element) => element.dataset.workspaceLoadState === "settled"),
        null,
        { timeout: 20_000 },
      )
      .then(() => true)
      .catch(() => false);
    if (!settled) {
      recordFailure(
        failures,
        scope,
        "the capacity workspace read never settled while the capacity read was refused",
      );
      return refusal;
    }
    if (refusal.refusals === 0) {
      recordFailure(
        failures,
        scope,
        "the harness's own refusal never reached the page: the board's capacity read is not the"
        + " GET this check intercepts",
      );
      return refusal;
    }

    const refused = await page.evaluate(collectCapacityOperatingBoard);
    if (!refused) {
      recordFailure(failures, scope, "no workspace page was displayed to read the board from");
      return refusal;
    }
    const refusedFailures = evaluateRefusedCapacityBoard(refused);
    for (const detail of refusedFailures) recordFailure(failures, scope, detail);
    if (refusedFailures.length > 0) {
      // A board that does not state the failure (or offers no retry) cannot be walked further:
      // the recovery half would be measured against a surface in an undefined state.
      return refusal;
    }

    // The recovery half: the harness stops refusing, and the board's own retry must state the
    // reading its two reads now support.
    refusal.active = false;
    await page.unroute(CAPACITY_READ_ROUTE, handler);
    const served = await page.evaluate(async () => {
      const rowCount = async (path) => {
        const response = await fetch(path, { credentials: "include" });
        if (!response.ok) return null;
        const body = await response.json();
        return Array.isArray(body?.data) ? body.data.length : null;
      };
      return {
        capacityRows: await rowCount("/api/physical/capacity"),
        flowsRows: await rowCount("/api/physical/flows"),
      };
    });
    if (!Number.isFinite(served?.capacityRows) || !Number.isFinite(served?.flowsRows)) {
      recordFailure(
        failures,
        scope,
        "the platform's capacity and flow reads did not both answer once the harness stopped"
        + " refusing them, so the board's recovery could not be compared",
      );
      return refusal;
    }
    const wanted = served.capacityRows + served.flowsRows > 0 ? "ready" : "empty";
    await page.locator("[data-capacity-board-retry]").first().click();
    const recovered = await page
      .waitForFunction(capacityBoardRecovered, wanted, { timeout: 15_000 })
      .then(() => true)
      .catch(() => false);
    if (!recovered) {
      const state = await page.evaluate(() =>
        document.querySelector("[data-capacity-read-state]")
          ?.getAttribute("data-capacity-read-state") ?? "",
      );
      recordFailure(
        failures,
        scope,
        `the board's own retry did not restore its reads (state '${state || "(no state)"}',`
        + ` expected '${wanted}')`,
      );
    }
    const surface = await page.evaluate(collectCapacityOperatingBoard);
    for (const detail of evaluateCapacityBoardRecovery(surface, served)) {
      recordFailure(failures, scope, detail);
    }
  } catch (error) {
    recordFailure(failures, scope, error);
  } finally {
    refusal.active = false;
    await page.unroute(CAPACITY_READ_ROUTE, handler).catch(() => {});
  }
  return refusal;
}

export async function runWorkflowSmoke() {
  const shard = selectedShard();
  mkdirSync(OUTPUT_DIR, { recursive: true });
  const browser = await chromium.launch({ headless: true });
  const contextOptions = {
    viewport: { width: 1440, height: 900 },
    // Accessibility scans must sample settled colours, not a panel mid-entrance: the design
    // system turns motion off under reduced motion, as it does for users who ask for it.
    reducedMotion: "reduce",
  };
  let context = await browser.newContext(contextOptions);
  let page = await context.newPage();
  // A renderer crash (or a page closed under memory pressure) used to end the run with
  // "Target page closed" and no summary. It is now a named failure for the scope it happened
  // in, and the sweep continues on a new page (2026-11-18).
  let pageCrashed = false;

  const failures = [];
  // Observations are not failures: a declared gap or a check that could not measure anything. They
  // are reported in the summary so a green run cannot hide them.
  const observations = [];
  const pageErrors = [];
  // Declared functional gaps: a surface whose read returns rows while the surface renders none.
  // Counted and printed in every summary, and a new one fails the run rather than joining a list
  // nobody reads.
  const functionalGaps = [];
  const consoleErrors = [];
  const results = [];
  const nativeCapacityRefusals = [];
  const referenceIndexEvidence = [];
  let nativeCapacityContext = null;
  let currentScope = "startup";

  /**
   * Register the native panel's one controlled refusal with the console attribution registry.
   *
   * The callback receives the URL and status the helper is about to fulfil. Reusing the entry for
   * the same exact URL keeps a repeated fixture request on one active window; the returned cleanup
   * only closes that window, because exact-URL console attribution must survive a delayed message.
   */
  const registerNativeCapacityRefusal = (url, status) => {
    let refusal = nativeCapacityRefusals.find(
      (entry) => entry.url === url && entry.status === status,
    );
    if (!refusal) {
      refusal = {
        url,
        status,
        exactUrl: true,
        active: true,
        refusals: 0,
        consoleEntries: [],
      };
      inducedReadRefusals.push(refusal);
      nativeCapacityRefusals.push(refusal);
    }
    refusal.active = true;
    refusal.refusals += 1;
    return () => {
      refusal.active = false;
    };
  };

  const attachPageListeners = (target) => {
    target.on("pageerror", (error) => {
      pageErrors.push({ scope: currentScope, detail: String(error) });
    });

    // A React internal error arrives as a console error rather than a pageerror, so a console
    // listener is the only way to see it. Anything outside the declared allowlist is a defect.
    target.on("console", (message) => {
      if (message.type() !== "error") return;
      const text = message.text();
      if (ALLOWED_CONSOLE_ERRORS.some((pattern) => pattern.test(text))) return;
      const induced = inducedReadRefusalFor(message);
      if (induced) {
        induced.consoleEntries.push({ scope: currentScope, detail: text.slice(0, 200) });
        return;
      }
      consoleErrors.push({ scope: currentScope, detail: text.slice(0, 300) });
    });
    target.on("crash", () => {
      pageCrashed = true;
    });
  };
  attachPageListeners(page);

  /** A new page (and context, if that went too) after a crash; the crash is a failure. */
  const recoverPage = async (languageId) => {
    if (!pageCrashed && !page.isClosed()) return;
    recordFailure(
      failures,
      currentScope,
      pageCrashed ? "page crashed (renderer); continued on a new page" : "page closed unexpectedly; continued on a new page",
    );
    pageCrashed = false;
    await page.close().catch(() => {});
    try {
      page = await context.newPage();
    } catch {
      context = await browser.newContext(contextOptions);
      page = await context.newPage();
    }
    attachPageListeners(page);
    await installSweepSettings(page);
    await installReactErrorStackCapture(page);
    await ensureAuthenticated(page);
    if (languageId) await setLanguage(page, languageId);
  };

  try {
    await installSweepSettings(page);
    await installReactErrorStackCapture(page);
    await ensureAuthenticated(page);

    for (const language of LANGUAGES) {
      await setLanguage(page, language.id);
      for (const viewport of VIEWPORTS) {
        for (const workspace of shard.workspaces) {
          currentScope = `${language.id}/${viewport.id}/${workspace}`;
          try {
            await recoverPage(language.id);
            if (process.env.EUROGAS_UAT_INDUCE_CRASH_AT === currentScope) {
              // Proves the crash path: chrome://crash kills this page's renderer.
              await page.goto("chrome://crash").catch(() => {});
              await recoverPage(language.id);
            }
            results.push(
              await inspectWorkspace(
                page,
                language,
                viewport,
                workspace,
                failures,
                observations,
                functionalGaps,
              ),
            );
          } catch (error) {
            recordFailure(failures, currentScope, error);
          }
        }
      }
    }

    // Operations rows are never cut in half at 1440, 1920 and 2560 (review round 3, R1).
    if (shard.workspaces.includes("market")) {
      currentScope = "market/operations-row-clipping";
      await recoverPage("en");
      await setLanguage(page, "en");
      await operationsRowClippingCheck(page, { base: BASE, recordFailure, failures });

      // The Opportunities price chart fits its panel and stays that size (the runaway chart).
      currentScope = "market/chart-fit";
      await recoverPage("en");
      await setLanguage(page, "en");
      await chartFitCheck(page, { base: BASE, recordFailure, failures });

      // No price-board figure is cut, at 1440, 1920 and 2560 (the clipped Offer column).
      currentScope = "market/board-figure-fit";
      await recoverPage("en");
      await setLanguage(page, "en");
      await boardFigureFitCheck(page, { base: BASE, recordFailure, failures });

      // The whole-book plan and its what-if never run off their panel or the search dialog.
      currentScope = "market/whole-book-fit";
      await recoverPage("en");
      await setLanguage(page, "en");
      await wholeBookFitCheck(page, { base: BASE, recordFailure, failures });
    }

    if (shard.stages.includes("phone-overflow")) {
      currentScope = "phone-overflow";
      await recoverPage(null);
      await phoneOverflowSweep(page, failures, observations);
    }

    if (shard.stages.includes("interactions")) {
      await recoverPage(null);

      currentScope = "first-use-hints";
      await firstUseHintCheck(page, failures);

      currentScope = "interaction-checks";
      await interactionChecks(page, failures);

      currentScope = "interaction/trader-board";
      await traderBoardCheck(page, failures);

      // Operations: the rolling timeline, its states and rule 8 on screen.
      currentScope = "interaction/operations";
      await operationsCheck(page, failures);

      // Desk → Cargoes → Regas auctions: the answer, its states and rule 8 on screen.
      currentScope = "interaction/regas-auction";
      await regasAuctionCheck(page, failures);

      // The glossary's selection behaviour is asserted as an interaction, not inferred from the
      // rendered rows: the index is a control and the article must follow the clicked record.
      currentScope = "interaction/glossary-term-selection";
      await glossaryTermSelectionInteraction(page, failures);

      // The answer bar's keyboard paths, axe and phone width (docs/user/ANSWER_BAR.md).
      currentScope = "interaction/answer-bar";
      await answerBarInteraction(page, failures);

      // The situational strip (I13): keyboard, axe, Hide, and no band once nothing is left.
      currentScope = "interaction/situation-strip";
      await situationStripInteraction(
        page,
        BASE,
        (message) => recordFailure(failures, currentScope, message),
        (selector) => axeViolations(page, selector),
        (message) => recordObservation(observations, message),
      );

      // The Source Center's catalog, selection and category filter are asserted the same way: the
      // rows are compared with the registry read by exact source id, the detail panel must follow the
      // clicked row, and the surface's own category filter must show exactly that category's rows.
      currentScope = "interaction/source-center-selection";
      await sourceCenterSelectionInteraction(page, failures);

      // The Source Center's failure path: the harness itself refuses `GET /api/sources`, the surface
      // must state that failure instead of a measured zero, and its own scoped retry of the store's
      // bounded path must recover the read once the refusal is removed.
      currentScope = "interaction/source-registry-failure";
      const registryFailure = await sourceRegistryFailureInteraction(page, failures);
      recordObservation(
        observations,
        `interaction/source-registry-failure: refused ${registryFailure.refusals} GET /api/sources`
        + ` read(s); the browser reported ${registryFailure.consoleEntries.length} console error(s)`
        + " for exactly that refused request (the harness's own induced failure, attributed by the"
        + " request URL it refused)",
      );

      // The operating board's failure path: the harness itself refuses `GET /api/physical/capacity`,
      // the board must state that one of its two required reads did not answer instead of a joined
      // zero, and its own scoped retry of the store's bounded path must restore the reading once the
      // refusal is removed. The joined rows themselves are compared by the sweep's own probe
      // (`functional/capacity`).
      currentScope = "interaction/capacity-board-failure";
      const capacityFailure = await capacityBoardFailureInteraction(page, failures);
      recordObservation(
        observations,
        `interaction/capacity-board-failure: refused ${capacityFailure.refusals}`
        + " GET /api/physical/capacity read(s); the browser reported"
        + ` ${capacityFailure.consoleEntries.length} console error(s) for exactly that refused`
        + " request (the harness's own induced failure, attributed by the request URL it refused)",
      );


      // The receipt-bound EEX TTF NGP reference index, with a controlled transport fixture for
      // exactly `GET /api/projections/market-context` while the helper is active. The fixture keeps
      // the actual projection envelope/metadata and every other slice, and replaces only
      // `data.slices.normalized_quotes.rows` with 51 clearly synthetic rows marked as such; it is
      // not PostgreSQL, EEX or backend evidence. A read that is not a 200 envelope with that slice
      // is left as the actual response (no forged fallback), and the route is removed in the
      // helper's own finally before the market page is reloaded from the real API. The runner's
      // existing language and viewport declarations decide the four measured cases.
      for (const language of LANGUAGES) {
        await setLanguage(page, language.id);
        for (const viewport of VIEWPORTS.filter(
          (item) => item.width === 1440 || item.width === 390,
        )) {
          currentScope = `${language.id}/${viewport.id}/reference-index`;
          referenceIndexEvidence.push(
            await inspectReferenceIndexInteraction({
              page,
              failures,
              observations,
              outputDir: OUTPUT_DIR,
              baseUrl: BASE,
              language,
              viewport,
            }),
          );
        }
      }
      // Leave the shared page in the language the later interactions assume.
      await setLanguage(page, "en");

      // Contract kinds: an LNG master and a cargo under it are
      // saved through the type-first form; each stays on screen as saved and the cargo is listed
      // under its master. A save that appears to lose the form is a failure.
      currentScope = "interaction/contract-kinds";
      await contractKindsInteraction(
        page,
        BASE,
        (message) => recordFailure(failures, currentScope, message),
        async (selector) => (await axeViolations(page, selector)).map((violation) => violation.id),
      );

      // The native capacity context panel, with its own controlled transport fixture for exactly
      // one explicit point id. It runs last so no fixture can reach a later workspace check, and
      // its handler is removed in the helper's own finally.
      currentScope = "interaction/native-capacity-context";
      nativeCapacityContext = await inspectNativeCapacityInteraction({
        page,
        failures,
        observations,
        outputDir: OUTPUT_DIR,
        baseUrl: BASE,
        onInducedReadRefusal: registerNativeCapacityRefusal,
      });
      const refusedReads = nativeCapacityRefusals.reduce(
        (total, refusal) => total + refusal.refusals,
        0,
      );
      const refusedConsoleEntries = nativeCapacityRefusals.reduce(
        (total, refusal) => total + refusal.consoleEntries.length,
        0,
      );
      recordObservation(
        observations,
        `interaction/native-capacity-context: the fixture refused ${refusedReads} controlled native`
        + ` capacity read(s) with HTTP 503; the browser reported ${refusedConsoleEntries} console`
        + " error(s) for exactly that request URL (the harness's own induced failure, attributed by"
        + " exact URL)",
      );
    }
  } catch (error) {
    // Whatever stopped the run is reported with the scope it stopped in, and the summary is
    // still written: a run that ends early is a failure with a name, not a stack trace.
    recordFailure(
      failures,
      currentScope,
      `sweep stopped${pageCrashed ? " after a page crash" : ""}: ${String(error).slice(0, 300)}`,
    );
  } finally {
    await context.close().catch(() => {});
    await browser.close().catch(() => {});
  }

  for (const error of pageErrors) {
    recordFailure(failures, error.scope, `pageerror: ${error.detail}`);
  }
  for (const error of consoleErrors) {
    recordFailure(failures, error.scope, `console error: ${error.detail}`);
  }

  const summary = {
    ok: failures.length === 0,
    baseUrl: BASE,
    workspaces: WORKSPACES.length,
    // Which part of the sweep this run covered: null and every workspace and stage for a whole
    // run, or one shard of the hosted run (scripts/uat/browser_shards.json).
    shard: shard.name,
    sweptWorkspaces: shard.workspaces,
    sweptStages: shard.stages,
    languages: LANGUAGES.map((language) => language.id),
    viewports: VIEWPORTS,
    checks: results.length,
    referenceIndexEvidence,
    nativeCapacityContext,
    // Declared gaps and skipped checks travel with the result: a green run that quietly measured
    // nothing is the failure mode this list exists to prevent.
    observations,
    // The functional state, measured rather than assumed: which declared gaps are still present,
    // and whether every surface rendered what its own API returned.
    functionalGaps,
    functionalGapCount: functionalGaps.length,
    results,
    failures,
  };
  writeFileSync(
    path.join(OUTPUT_DIR, "summary.json"),
    JSON.stringify(summary, null, 2),
    "utf8",
  );
  return summary;
}

const entryPath = process.argv[1] ? path.resolve(process.argv[1]) : "";
if (entryPath === fileURLToPath(import.meta.url)) {
  const result = await runWorkflowSmoke();
  console.log(JSON.stringify(result, null, 2));
  process.exit(result.ok ? 0 : 1);
}
