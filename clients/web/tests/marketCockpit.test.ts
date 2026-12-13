import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  DEFAULT_MARKET_TASK,
  MAJOR_MARKET_HUBS,
  MARKET_TASKS,
  MARKET_VIEW_TASKS,
  marketTaskFromLocation,
  marketTaskFromSearch,
  marketTaskToSearch,
} from "../src/app/model/marketCockpitModel.ts";
import { BOARD_HUBS } from "../src/app/model/traderBoardModel.ts";
import { runtimeDataAvailabilityLabelKey } from "../src/app/model/dataPlaneStatus.ts";

function readWebSource(relativePath: string): string {
  return readFileSync(new URL(`../src/${relativePath}`, import.meta.url), "utf8");
}

test("market cockpit has linked tasks including unified LNG netback; the retired capacity task lands on Network", () => {
  // `netback` and `auctions` sit beside `cargoes` under Desk → Cargoes.
  // Operations (stage 2) is a market task: the rolling timeline, key 2.
  assert.deepEqual(MARKET_TASKS, ["board", "operations", "curves", "network", "cargoes", "netback", "auctions"]);
  // "Outages & capacity" became the Network page's panel beside the map.
  assert.equal(marketTaskFromSearch("?task=capacity"), "network");
  // Today ("My gas day") was replaced by Operations → Gas days (owner, 2026-12-04).
  assert.equal(marketTaskFromSearch("?task=overview"), "operations");
});

test("Opportunities opens on its board; Prices and Network are parked views reached from it", () => {
  assert.deepEqual(MARKET_VIEW_TASKS, ["curves", "network"]);
  // Web client design: key 1 lands on the board.
  assert.equal(DEFAULT_MARKET_TASK, "board");
});

test("legacy technical deep links map to cockpit tasks", () => {
  assert.equal(marketTaskFromLocation("?workspace=network", "network"), "network");
  assert.equal(marketTaskFromLocation("?workspace=capacity", "capacity"), "network");
  assert.equal(marketTaskFromLocation("?workspace=market&task=capacity", "market"), "network");
  assert.equal(marketTaskFromLocation("?workspace=market&task=curves", "market"), "curves");
  // The board is the landing task (web client design); a link to the retired Today opens Gas days.
  assert.equal(marketTaskFromLocation("?workspace=market", "market"), "board");
  assert.equal(marketTaskFromLocation("", "market"), "board");
  assert.equal(marketTaskFromLocation("?workspace=market&task=overview", "market"), "operations");
  assert.equal(marketTaskFromSearch("?task=overview"), "operations");
  assert.equal(marketTaskFromSearch("?task=network"), "network");
  assert.equal(marketTaskFromSearch("?task=unsupported"), null);
  assert.equal(marketTaskFromSearch(""), null);
});

test("task navigation preserves unrelated trader context query keys", () => {
  assert.equal(
    marketTaskToSearch("?gasDay=2026-09-07&product=day-ahead", "operations"),
    "gasDay=2026-09-07&product=day-ahead&workspace=market&task=operations",
  );
  const context = "?gasDay=2026-09-07&product=day-ahead&hub=TTF&route=route-1";
  const toMap = marketTaskToSearch(context, "network");
  const mapParams = new URLSearchParams(toMap);
  assert.equal(mapParams.get("task"), "network");
  assert.equal(mapParams.get("gasDay"), "2026-09-07");
  assert.equal(mapParams.get("product"), "day-ahead");
  assert.equal(mapParams.get("hub"), "TTF");
  assert.equal(mapParams.get("route"), "route-1");

  const backToNumeric = marketTaskToSearch(toMap, "curves");
  const numericParams = new URLSearchParams(backToNumeric);
  assert.equal(numericParams.get("task"), "curves");
  assert.equal(numericParams.get("gasDay"), "2026-09-07");
  assert.equal(numericParams.get("product"), "day-ahead");
  assert.equal(numericParams.get("hub"), "TTF");
  assert.equal(numericParams.get("route"), "route-1");
});

test("supported major hubs are explicit and finite", () => {
  assert.deepEqual(MAJOR_MARKET_HUBS, ["NBP", "TTF", "ZTP", "THE", "PVB"]);
  // The price board opens on the same hubs as the Board, so the desk sees one set of hubs.
  assert.deepEqual(MAJOR_MARKET_HUBS, [...BOARD_HUBS]);
});

test("the market source matrix marks simulated provenance at the source identity", () => {
  const terminal = readWebSource("components/MarketTerminal.tsx");

  assert.match(terminal, /className="market-source-identity"/);
  assert.match(terminal, /market-source-pill simulated matrix-simulation-marker/);
  assert.match(terminal, /t\("market\.simulated_source"\)/);
  assert.equal(terminal.includes(' ? ` / ${t("market.simulated_source")}` : ""'), false);
});

test("the network map explains an evidence-empty state inside the map", () => {
  const network = readWebSource("components/NetworkWorkspace.tsx");
  const en = JSON.parse(readWebSource("i18n/en.json")) as Record<string, string>;
  const zh = JSON.parse(readWebSource("i18n/zh.json")) as Record<string, string>;

  assert.match(network, /!mapHasVisibleEvidence/);
  assert.match(network, /className="map-empty-state"/);
  assert.match(network, /map\.empty_title/);
  assert.match(network, /geometryMessageKey\(networkGeometryState\)/);
  assert.match(network, /map\.empty_help/);
  for (const key of ["map.empty_title", "map.empty_help"]) {
    assert.equal(typeof en[key], "string", `en ${key}`);
    assert.equal(typeof zh[key], "string", `zh ${key}`);
  }
});

test("the market overview renders the data status as a translated label", () => {
  const cockpit = readWebSource("components/MarketCockpit.tsx");
  const en = JSON.parse(readWebSource("i18n/en.json")) as Record<string, string>;
  const zh = JSON.parse(readWebSource("i18n/zh.json")) as Record<string, string>;

  // The overview printed the store's enum value verbatim, so both locales showed
  // the internal token ("runtime") next to a translated label, and the zh
  // surface carried an untranslated English word. It now shares the shell's
  // mapping, so the header, settings and this strip say the same words - and the
  // words are about runtime data availability, because "Ready" beside stale or
  // missing projection slices read as decision readiness (HMI audit, P1).
  assert.equal(cockpit.includes("<strong>{api.dataStatus}</strong>"), false);
  // The runtime store's availability is the top bar's status chip, said once (#69): the
  // market page no longer repeats it beside the hub board.
  assert.equal(cockpit.includes("runtimeDataAvailabilityLabelKey("), false);

  // Every state the mapping can produce must stay translatable in both locales, and
  // none of them may stand in for the overall readiness word.
  for (const state of ["available", "partial", "delayed", "unavailable", "unknown"] as const) {
    const key = runtimeDataAvailabilityLabelKey(state);
    for (const [locale, translations] of [["en", en], ["zh", zh]] as const) {
      assert.equal(typeof translations[key], "string", `${locale} ${key}`);
      assert.equal(translations[key].includes(translations["data.ready"]), false, locale);
    }
  }
});

test("Gas days replaced Today: no page renders it, and its own figures have their one home", () => {
  const cockpit = readWebSource("components/MarketCockpit.tsx");
  assert.doesNotMatch(cockpit, /TodayScreen|task === "overview"|NewsPanel/);
  assert.throws(() => readWebSource("components/TodayScreen.tsx"));
  // Today's news panel went with it: a news item's detail opens in Board's drawer.
  assert.throws(() => readWebSource("components/NewsPanel.tsx"));
  assert.match(readWebSource("components/opportunities/OpportunitiesScreen.tsx"), /<NewsItemDetail /);
  // The freshness line names late figures, each leading to its home page, not to Today.
  assert.match(cockpit, /<FigureFreshness[^>]*onOpenFigure=\{\(key\) => openFigureHome\(navigation\.openWorkspace, key\)\}/);
  // Operations' on-demand Cargoes screen is one link away from Gas days (B10).
  assert.match(cockpit, /task === "operations" && canSeeBook && \(\s*<nav className="ops-more-links"/);
});

test("network map suppresses empty-state overlay while loading without error", () => {
  const deskNetwork = readWebSource("components/DeskNetworkTask.tsx");
  const network = readWebSource("components/NetworkWorkspace.tsx");
  assert.match(deskNetwork, /<NetworkWorkspace[\s\S]*?loading=\{loading\}/);
  assert.match(network, /\{!loading && !mapHasVisibleEvidence && \(\s*<div className="map-empty-state"/);
});

