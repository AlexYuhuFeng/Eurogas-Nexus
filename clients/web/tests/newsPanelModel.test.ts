import assert from "node:assert/strict";
import test from "node:test";

import type { NewsItemDTO, NewsSourceDTO } from "../src/api/client.ts";
import {
  categoriesFor,
  DEFAULT_NEWS_CHOICE,
  emptySlot,
  newsFilterFor,
  newsLines,
  NEWS_TABS,
  outageKindCounts,
  parseNewsChoice,
  tabCounts,
} from "../src/app/model/newsPanelModel.ts";
import en from "../src/i18n/en.json" with { type: "json" };
import zh from "../src/i18n/zh.json" with { type: "json" };

const COUNTS = {
  outage_unplanned: 2, outage_planned: 3, outage_unspecified: 1, supply: 0, demand: 4,
  storage: 1, policy: 5, geopolitical: 2, market: 0, other: 6,
};

function item(id: string, over: Partial<NewsItemDTO> = {}): NewsItemDTO {
  return {
    item_id: id, source_id: "remit-umm", source_title: "REMIT", publisher: "Gasunie", url: null,
    title: `Item ${id}`, summary: "", language: "en", published_at_utc: "2026-12-14T08:00:00Z",
    retrieved_at_utc: null, licence_note: "", event_types: [], entities: [], hubs: [], countries: [],
    capacity_change: false, linked_event_key: null, revision: 1, first_seen_at_utc: null,
    relevance: { score: 0, matches: 0, roles: [], reasons: [] }, book_hidden: false,
    category: "other", ...over,
  } as NewsItemDTO;
}

function source(over: Partial<NewsSourceDTO>): NewsSourceDTO {
  return {
    source_id: "wire", publisher: "Licensed wires", title: "Wires", reuse: "licensed", store: "title_only",
    licence: "", attribution: "", home_url: "", terms_url: "", terms_read_on: null, polled: false,
    included: false, not_polled_because: "licensed", desk_categories: ["supply", "demand", "market"], ...over,
  };
}

test("each tab asks the server for its categories, outages with their second level", () => {
  assert.deepEqual(categoriesFor(DEFAULT_NEWS_CHOICE), []);
  assert.deepEqual(categoriesFor({ ...DEFAULT_NEWS_CHOICE, tab: "outage" }), ["outage"]);
  assert.deepEqual(categoriesFor({ ...DEFAULT_NEWS_CHOICE, tab: "outage", outage: "planned" }), ["outage_planned"]);
  assert.deepEqual(categoriesFor({ ...DEFAULT_NEWS_CHOICE, tab: "outage", outage: "unplanned" }), ["outage_unplanned"]);
  assert.deepEqual(categoriesFor({ ...DEFAULT_NEWS_CHOICE, tab: "geopolitical" }), ["geopolitical"]);
  assert.deepEqual(categoriesFor({ ...DEFAULT_NEWS_CHOICE, tab: "storage" }), ["storage"]);
});

test("the filters add my book and the board's hub only when asked", () => {
  assert.deepEqual(newsFilterFor(DEFAULT_NEWS_CHOICE, "TTF"), { order: "time", limit: 30 });
  const choice = { ...DEFAULT_NEWS_CHOICE, tab: "supply" as const, mine: true, hubOnly: true };
  assert.deepEqual(newsFilterFor(choice, "NBP"), { order: "time", limit: 30, category: ["supply"], mine: true, hub: "NBP" });
  // "This hub only" with no hub chosen on the board filters nothing.
  assert.equal(newsFilterFor(choice, null).hub, undefined);
  assert.equal(newsFilterFor({ ...choice, hubOnly: false }, "NBP").hub, undefined);
});

test("every tab shows the server's count, empty tabs show zero and nothing is shown before a read", () => {
  const shown = tabCounts(COUNTS);
  assert.equal(shown.all, 24);
  assert.equal(shown.outage, 6);
  assert.equal(shown.supply, 0);
  assert.equal(shown.market, 0);
  assert.equal(shown.policy, 5);
  assert.deepEqual(Object.keys(shown), [...NEWS_TABS]);
  assert.ok(Object.values(tabCounts(null)).every((value) => value === null));
  assert.deepEqual(outageKindCounts(COUNTS), { all: 6, unplanned: 2, planned: 3 });
  assert.deepEqual(outageKindCounts(null), { all: null, unplanned: null, planned: null });
});

test("an empty category names the unconnected licensed services that would fill it, from the registry", () => {
  const sources = [source({}), source({ source_id: "gov", publisher: "GOV.UK", reuse: "permitted", polled: true, desk_categories: ["policy"] })];
  assert.deepEqual(emptySlot("supply", COUNTS, sources), { publishers: "Licensed wires" });
  assert.deepEqual(emptySlot("market", COUNTS, sources), { publishers: "Licensed wires" });
  // A filled category, the All tab and a category no service feeds say nothing.
  assert.equal(emptySlot("policy", COUNTS, sources), null);
  assert.equal(emptySlot("all", { ...COUNTS, other: 0, demand: 0 }, sources), null);
  assert.equal(emptySlot("storage", { ...COUNTS, storage: 0 }, sources), null);
  // A connected (polled) service is no empty slot, and nothing is said before counts are read.
  assert.equal(emptySlot("supply", COUNTS, [source({ polled: true })]), null);
  assert.equal(emptySlot("supply", null, sources), null);
  assert.equal(emptySlot("supply", COUNTS, undefined), null);
});

test("a line carries its category and an outage's status, window and size as stated", () => {
  const lines = newsLines([
    item("a", {
      category: "outage_planned",
      outage: { status: "scheduled", start_utc: "2027-01-11T05:00:00Z", end_utc: "2027-02-03T05:00:00Z", event_type: "planned", asset_type: "storage", unit: "mcm/d", technical_capacity: 100, unavailable_capacity: 30, unavailable_gwh_d: null, unavailable_mcm_d: null },
    }),
    item("b", { category: "policy", published_at_utc: "2026-12-14T09:00:00Z" }),
    item("c", { category: "outage_unspecified", outage: { status: "ended", start_utc: null, end_utc: null, event_type: "unspecified", asset_type: null, unit: null, technical_capacity: null, unavailable_capacity: 5, unavailable_gwh_d: null, unavailable_mcm_d: null } }),
  ], new Set());
  assert.deepEqual(lines.map((line) => line.id), ["b", "a", "c"].sort((x, y) => (lines.find((l) => l.id === y)!.at ?? "").localeCompare(lines.find((l) => l.id === x)!.at ?? "") || x.localeCompare(y)));
  const a = lines.find((line) => line.id === "a")!;
  assert.equal(a.category, "outage_planned");
  assert.deepEqual(a.outage, { status: "scheduled", start: "2027-01-11T05:00:00Z", end: "2027-02-03T05:00:00Z", size: { value: 30, unit: "mcm/d" } });
  assert.equal(lines.find((line) => line.id === "b")!.outage, null);
  // A figure with no unit is not shown.
  assert.equal(lines.find((line) => line.id === "c")!.outage!.size, null);
});

test("touching the book follows the server's match or a held hub; a reader without the book gets no mark", () => {
  const matched = item("m", { relevance: { score: 1, matches: 1, roles: [], reasons: [] } });
  const hidden = item("h", { relevance: { score: 0, matches: 1, roles: [], reasons: [] }, book_hidden: true });
  const hub = item("t", { hubs: ["TTF"] });
  const lines = newsLines([matched, hidden, hub], new Set(["TTF"]));
  const mark = (id: string) => lines.find((line) => line.id === id)!.touchesBook;
  assert.deepEqual([mark("m"), mark("h"), mark("t")], [true, false, true]);
});

test("a stored choice is read back, and anything else is the default", () => {
  const stored = { tab: "outage", outage: "planned", mine: true, hubOnly: true };
  assert.deepEqual(parseNewsChoice(JSON.stringify(stored)), stored);
  assert.deepEqual(parseNewsChoice(null), DEFAULT_NEWS_CHOICE);
  assert.deepEqual(parseNewsChoice("{not json"), DEFAULT_NEWS_CHOICE);
  assert.deepEqual(parseNewsChoice(JSON.stringify({ tab: "rumours", outage: 3, mine: "yes" })), DEFAULT_NEWS_CHOICE);
});

test("every panel string exists in English and Chinese", () => {
  const keys = [
    ...NEWS_TABS.map((tab) => `opp.news.tab.${tab}`),
    ...["all", "unplanned", "planned"].map((kind) => `opp.news.outage.${kind}`),
    ...["outage_unplanned", "outage_planned", "outage_unspecified", "supply", "demand", "storage", "policy", "geopolitical", "market", "other"].map((c) => `opp.news.cat.${c}`),
    ...["active", "scheduled", "ended", "withdrawn"].map((s) => `opp.news.status.${s}`),
    "opp.news.tabs_label", "opp.news.outage_label", "opp.news.scope_label", "opp.news.scope.all", "opp.news.scope.mine",
    "opp.news.hub_only", "opp.news.open_ended", "opp.news.empty_category", "opp.news.licensed_slot",
  ];
  const e = en as Record<string, string>;
  const z = zh as Record<string, string>;
  for (const key of keys) {
    assert.ok(e[key], `en ${key}`);
    assert.ok(z[key], `zh ${key}`);
  }
  assert.match(z["opp.news.hub_only"], /\{\{hub\}\}/);
  assert.match(z["opp.news.licensed_slot"], /\{\{publishers\}\}/);
  assert.match(z["opp.news.empty_category"], /\{\{category\}\}/);
});

test("a hidden panel reads nothing and a default panel reuses the screen's news read", async () => {
  const { ownNewsRead } = await import("../src/app/model/newsPanelModel.ts");
  // (a) hidden: no request, whatever the choice.
  assert.equal(ownNewsRead(DEFAULT_NEWS_CHOICE, "TTF", false), null);
  assert.equal(ownNewsRead({ ...DEFAULT_NEWS_CHOICE, tab: "supply", mine: true }, "TTF", false), null);
  // (b) shown with the default choice: the existing read, no second request, even with a hub on the board.
  assert.equal(ownNewsRead(DEFAULT_NEWS_CHOICE, "TTF", true), null);
  assert.equal(ownNewsRead({ ...DEFAULT_NEWS_CHOICE, tab: "outage" }, null, true)!.category?.[0], "outage");
  // (c) only a category, my book or this hub only reads on its own.
  assert.deepEqual(ownNewsRead({ ...DEFAULT_NEWS_CHOICE, mine: true }, null, true), { order: "time", limit: 30, mine: true });
  assert.equal(ownNewsRead({ ...DEFAULT_NEWS_CHOICE, hubOnly: true }, "NBP", true)!.hub, "NBP");
  assert.equal(ownNewsRead({ ...DEFAULT_NEWS_CHOICE, hubOnly: true }, null, true), null);
  // The default read is the screen's own (`order=time&limit=30`).
  const own = newsFilterFor(DEFAULT_NEWS_CHOICE, "TTF");
  assert.deepEqual(own, { order: "time", limit: 30 });
});
