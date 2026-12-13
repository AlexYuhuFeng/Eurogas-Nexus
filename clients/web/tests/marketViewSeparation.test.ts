import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

function readWebSource(relativePath: string): string {
  return readFileSync(new URL(`../src/${relativePath}`, import.meta.url), "utf8");
}

function block(source: string, startMarker: string, endMarker: string): string {
  const start = source.indexOf(startMarker);
  assert.notEqual(start, -1, `missing marker: ${startMarker}`);
  const end = source.indexOf(endMarker, start + startMarker.length);
  assert.notEqual(end, -1, `missing marker after ${startMarker}: ${endMarker}`);
  return source.slice(start, end);
}

const NUMERIC_TASK = '{task === "curves" && (';
// The network task is kept once opened (app/data/keepAlive.tsx): the page shows its slot, and the
// map keeps its camera, selection and data across task and page switches.
const MAP_TASK = '{task === "network" && (';
// The map task is the page's last task: its block runs to the end of the panel.
const MAP_TASK_END = '      </div>\n    </div>\n  );';

test("the numeric task mounts no map while the map task mounts the map", () => {
  const market = readWebSource("components/MarketCockpit.tsx");
  const numeric = block(market, NUMERIC_TASK, MAP_TASK);
  const mapView = block(market, MAP_TASK, MAP_TASK_END);

  assert.match(numeric, /<MarketTerminal/);
  assert.equal(numeric.includes("GasNetworkMap"), false);
  assert.match(mapView, /<KeptSlot id=\{DESK_NETWORK_KEPT\} \/>/);
  // The kept page renders the map task's workspace.
  assert.match(readWebSource("components/DeskNetworkTask.tsx"), /<NetworkWorkspace/);

  // The map lives on the network task only: the overview no longer repeats a smaller copy
  // of it (#69), so the market shell itself mounts no map.
  assert.equal(market.includes("<GasNetworkMap"), false);

  // The numeric terminal itself never mounts a map.
  assert.equal(readWebSource("components/MarketTerminal.tsx").includes("GasNetworkMap"), false);

  // The map view keeps its map, its legend and its verified/indicative gate.
  const network = readWebSource("components/NetworkWorkspace.tsx");
  assert.match(network, /<GasNetworkMap/);
  assert.match(network, /map-visual-legend/);
  assert.match(network, /buildVisibleMapNetworkLines/);
  assert.match(network, /networkGeometryState/);
});

test("the task switcher stays the shared primitive and remembers the chosen view", () => {
  const market = readWebSource("components/MarketCockpit.tsx");
  const controller = readWebSource("app/hooks/useAppController.ts");

  assert.match(market, /<WorkspaceHeader/);
  // The area's task row goes through the shared mode header (Opportunities has one tab, so the
  // row is hidden; Operations' My gas day uses the same header).
  assert.match(market, /onActivate=\{\(id\) => mode\.onActivate\(id\)\}/);
  assert.match(market, /rememberTask\(next\)/);
  // One resolution, owned above the shell: the cockpit renders the task it returns and the shell
  // keys its layout class on the same value, so neither may resolve the preference again.
  assert.match(market, /const \{ task, rememberTask \} = marketView;/);
  assert.equal(market.includes("useMarketViewPreference("), false);
  assert.match(controller, /useMarketViewPreference\(\{/);
  assert.match(controller, /principalId: api\.currentUser\?\.principal_id \?\? null/);
  assert.equal(market.includes('role="tab"'), false);
  assert.equal(market.includes('role="tablist"'), false);
  // Resolving the task straight from the raw location would ignore the
  // persisted view, so the shell must not do it.
  assert.equal(market.includes("marketTaskFromLocation("), false);
});

test("neither view resets trader context when it mounts", () => {
  const market = readWebSource("components/MarketCockpit.tsx");

  assert.equal(market.includes("traderContext.setGasDay("), false);
  assert.equal(market.includes("traderContext.setDeliveryProduct("), false);

  const effects = market.match(/useEffect\(\(\) => \{[\s\S]*?\n  \}, \[[\s\S]*?\]\);/g) ?? [];
  assert.ok(effects.length >= 1, "expected the market shell effects to be discoverable");
  for (const effect of effects) {
    assert.equal(effect.includes("traderContext.set"), false);
    assert.equal(effect.includes("setGasDay"), false);
    assert.equal(effect.includes("setDeliveryProduct"), false);
    assert.equal(effect.includes("setHubId"), false);
  }

  const mapView = block(market, MAP_TASK, MAP_TASK_END);
  assert.doesNotMatch(mapView, /gasDay=\{traderContext\.gasDay\}/);
  assert.doesNotMatch(mapView, /deliveryProduct=\{traderContext\.deliveryProduct\}/);
  assert.doesNotMatch(mapView, /hubId=\{traderContext\.hubId\}/);

  // Context is one shared control, set in the trading pages' context line rather than
  // re-declared by the map task. The map still consumes market evidence and selection state.
  const controls = readWebSource("components/TradingContextControls.tsx");
  assert.match(controls, /value=\{gasDay\}/);
  assert.match(controls, /value=\{deliveryProduct\}/);
  assert.match(controls, /value=\{hubId \?\? ""\}/);

  const numeric = block(market, NUMERIC_TASK, MAP_TASK);
  assert.match(numeric, /focusedHub=\{traderContext\.hubId\}/);
  assert.match(numeric, /onHubChange=\{traderContext\.setHubId\}/);

  for (const component of ["components/MarketTerminal.tsx", "components/NetworkWorkspace.tsx"]) {
    const source = readWebSource(component);
    assert.equal(source.includes("traderContext"), false, `${component} takes context as props`);
    assert.equal(source.includes("setGasDay"), false, `${component} never resets the gas day`);
    assert.equal(source.includes("setDeliveryProduct"), false, `${component} never resets the product`);
  }
});

test("the map note and view labels are bilingual, explicit and placeholder-free", () => {
  const en = JSON.parse(readWebSource("i18n/en.json")) as Record<string, string>;
  const zh = JSON.parse(readWebSource("i18n/zh.json")) as Record<string, string>;
  const keys = [
    "market.view.numeric",
    "market.view.map",
    "market.map_context_note",
    "settings.market_default_view",
    "settings.market_default_view_help",
  ];

  for (const key of keys) {
    for (const [locale, catalogue] of [["en", en], ["zh", zh]] as const) {
      const value = catalogue[key];
      assert.equal(typeof value, "string", `${key} missing in ${locale}`);
      assert.ok(value.trim().length > 0, `${key} empty in ${locale}`);
      assert.equal(value.includes("?"), false, `${key} ${locale} uses an ASCII question mark`);
      assert.equal(value.includes("\uFFFD"), false, `${key} ${locale} carries a replacement character`);
    }
  }

  const noteEn = en["market.map_context_note"];
  const noteZh = zh["market.map_context_note"];
  assert.notEqual(noteEn, noteZh);
  assert.match(noteEn, /map/i);
  assert.match(noteEn, /numeric/i);
  assert.match(noteEn, /price evidence/i);
  assert.match(noteZh, /地图/);
  assert.match(noteZh, /数值/);
  // The old footnote wording is gone in both locales.
  assert.equal(noteEn.includes("use Network task for deep inspection"), false);
  assert.equal(noteZh.includes("地图为上下文视图"), false);
});

test("an explicit URL wins; then the person's start page; a stored market view never decides the landing", () => {
  const navigation = readWebSource("app/hooks/useWorkspaceNavigation.ts");
  const product = readWebSource("app/navigation/productNavigation.ts");

  // The declared product IA default: prices first, the map one tab away.
  assert.match(
    product,
    /id: "market",[\s\S]*?pages: \["market", "network", "capacity"\],[\s\S]*?defaultPage: "market"/,
  );
  assert.match(navigation, /coerceWorkspacePageId\(requestedWorkspace, DEFAULT_WORKSPACE_PAGE_ID\)/);
  assert.match(navigation, /defaultWorkspacePageForPrimary\(primary\)/);

  // An explicit URL wins; otherwise the person's start page (their choice, their job's default
  // or the Board, resolved on the server); otherwise the default. The market view remembered
  // inside the market workspace (written on every sign-in) no longer shadows the landing.
  assert.match(navigation, /requestedWorkspace === null/);
  assert.match(navigation, /startPlaceAddress\(useApiStore\.getState\(\)\.currentUser\)/);
  assert.doesNotMatch(navigation, /marketViewLandingPageCandidate|readMarketViewPreference/);
});

test("Settings no longer offers a default view the landing would ignore (review item 14)", () => {
  const panels = readWebSource("components/PreferencesPanels.tsx");
  // The landing is the board whatever was stored, so Settings does not offer the choice.
  const landing = /const LANDING_KEYS: ChoiceKey\[\] = \[([^\]]*)\]/.exec(panels)?.[1] ?? "";
  assert.doesNotMatch(landing, /market_view/);
  // A value stored before is cleared by the workspace group's reset.
  assert.match(panels, /PREFERENCE_GROUP_KEYS\.workspace, "market_view", "strip_focus_hubs"/);
});

test("the view preference module and hook are exported through the context boundary", () => {
  const barrel = readWebSource("app/context/index.ts");

  assert.match(barrel, /export \* from "\.\/viewPreference"/);
  assert.match(barrel, /export \{ useMarketViewPreference \} from "\.\/useMarketViewPreference"/);
});
