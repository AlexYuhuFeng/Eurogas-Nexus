import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import type { NewsItemDTO, NewsNoteDTO } from "../src/api/client.ts";
import { isAiNote, noteSentences, noteStatusKey, safeHref } from "../src/app/model/newsModel.ts";
import { dueElsewhere } from "../src/app/model/opportunitiesScreenModel.ts";
import { boardEvents } from "../src/app/model/traderEventsModel.ts";
import en from "../src/i18n/en.json" with { type: "json" };
import zh from "../src/i18n/zh.json" with { type: "json" };
import { readClientSource } from "./support/storeSource.ts";

const read = (path: string) => readFileSync(new URL(`../src/${path}`, import.meta.url), "utf8");

function note(overrides: Partial<NewsNoteDTO> = {}): NewsNoteDTO {
  return {
    basis: "rule",
    label: null,
    sentences: [
      { text: "Gassco reports an outage at Nyhamna.", cites: ["N1"] },
      { text: "Book uk-nbp: contract delivers 12,000 MWh/d at NBP.", cites: ["N1", "F1"] },
    ],
    rule_sentences: [],
    citations: [
      { id: "N1", kind: "item", text: "Gassco, 20 Nov 2026: outage", url: "https://www.gov.uk/government/news/x" },
      { id: "F1", kind: "contract", text: "Book uk-nbp: contract", url: undefined },
    ],
    ai: { status: "off", check: null, flags: [], prompt_version: null },
    advisory: "Decision support",
    ...overrides,
  };
}

test("each sentence shows its citations, linking only to https pages", () => {
  const sentences = noteSentences(note());
  assert.deepEqual(sentences[1].citations.map((c) => [c.id, c.href]), [
    ["N1", "https://www.gov.uk/government/news/x"],
    ["F1", null],
  ]);
  assert.equal(sentences[1].citations[1].title, "Book uk-nbp: contract");
  assert.equal(safeHref("javascript:alert(1)"), null);
  assert.equal(safeHref("http://www.gov.uk/x"), null);
  assert.equal(safeHref("https://user:pw@www.gov.uk/x"), null);
  assert.equal(safeHref("not a url"), null);
});

test("only a model note carries the AI label, and the reader is told which note is shown", () => {
  assert.equal(isAiNote(note()), false);
  assert.equal(noteStatusKey(note()), "news.note.status.rule");
  const model = note({ basis: "model", label: "AI-generated", ai: { status: "used", check: null, flags: [], prompt_version: "news-note-2026.11.25" } });
  assert.equal(isAiNote(model), true);
  assert.equal(noteStatusKey(model), "news.note.status.used");
  const refused = note({ ai: { status: "refused", check: "number", flags: [], prompt_version: "v" } });
  assert.equal(isAiNote(refused), false);
  assert.equal(noteStatusKey(refused), "news.note.status.refused");
});

test("Board's side list carries the news items of the last day that touch the book, each opening its detail", () => {
  const now = Date.parse("2026-12-04T10:00:00Z");
  const item = (id: string, hours: number, matches: number, hubs: string[] = []) =>
    ({
      item_id: id,
      title: `Item ${id}`,
      publisher: "Gassco",
      published_at_utc: new Date(now - hours * 3_600_000).toISOString(),
      hubs,
      countries: [],
      linked_event_key: null,
      relevance: { score: matches, matches, roles: [], reasons: [] },
    }) as unknown as NewsItemDTO;
  const events = boardEvents([], [item("mine", 2, 1), item("hub", 3, 0, ["NBP"]), item("other", 1, 0, ["TTF"]), item("old", 30, 2)], new Set(["NBP"]));
  const lines = dueElsewhere([], events, now);
  assert.deepEqual(lines.map((line) => [line.key, line.where, line.newsItemId, line.happened]), [
    ["news:mine", "news", "mine", true],
    ["news:hub", "news", "hub", true],
  ]);
  assert.equal(lines[1].timeZone, "Europe/London");
  // The client still sends the read's filters as query parameters (the API keeps them).
  assert.match(readClientSource(), /if \(filters\.mine\) params\.mine = "true";/);
});

test("every string the detail shows exists in English and Chinese, and the list's own strings are gone", () => {
  const source = read("components/NewsItemDetail.tsx") + read("app/model/newsModel.ts");
  const keys = new Set<string>(["opp.due.where.news"]);
  for (const match of source.matchAll(/["`](news\.[a-z_.]+)["`]/g)) keys.add(match[1]);
  for (const role of ["trader", "lng", "scheduler"]) keys.add(`news.role.${role}`);
  assert.ok(keys.size > 20);
  for (const key of keys) {
    assert.ok(key in en, `en: ${key}`);
    assert.ok(key in zh, `zh: ${key}`);
  }
  for (const gone of ["news.title", "news.scope", "news.filter.hub", "news.type.outage", "news.touches_book", "news.empty"]) {
    assert.ok(!(gone in en) && !(gone in zh), gone);
  }
});

test("the detail uses shared ui components, links out safely, and its styles sit in the design-system layer", () => {
  const detail = read("components/NewsItemDetail.tsx");
  assert.match(detail, /from "@\/components\/ui"/);
  assert.match(detail, /safeHref\(item\.url\)/);
  assert.doesNotMatch(detail, /dangerouslySetInnerHTML/);
  assert.match(detail, /rel="noopener noreferrer"/);
  const css = read("components/news-item.css");
  assert.match(css, /^\/\*[^]*?\*\/\s*@layer ds-components \{/);
  assert.doesNotMatch(css, /#[0-9a-fA-F]{3,6}\b/);
  assert.match(read("styles/design-system.css"), /news-item\.css/);
});

test("a news item opens in Board's drawer from its line; the old panel is gone", () => {
  // Its only page was Today, retired for Gas days (owner, 2026-12-04): the panel's list and
  // filters went with it; an item's detail is Board's news drawer.
  assert.throws(() => read("components/NewsPanel.tsx"));
  assert.throws(() => read("components/news-panel.css"));
  const board = read("components/opportunities/OpportunitiesScreen.tsx");
  assert.match(board, /line\.where === "news" && line\.newsItemId\) setDrawer\(\{ kind: "news", itemId: line\.newsItemId, title: line\.text \}\)/);
  assert.match(board, /<Drawer open=\{drawer\?\.kind === "news"\}[^]*?testId="opp-drawer-news">\s*\{drawer\?\.kind === "news" \? <NewsItemDetail key=\{drawer\.itemId\} itemId=\{drawer\.itemId\}/);
  // The line is a button (Enter opens it); the shared drawer closes on Escape and gives focus back.
  assert.match(board, /<button type="button" className="nx-link opp-due-go" onClick=\{\(\) => onOpen\(line\)\}>/);
  const drawer = read("components/ui/Drawer.tsx");
  assert.match(drawer, /event\.key !== "Escape"/);
  assert.match(drawer, /back\.focus\(/);
});
