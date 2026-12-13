import assert from "node:assert/strict";
import test from "node:test";

import { citedSource, parseAskInline, parseAskMarkdown } from "../src/app/answer/askMarkdown.ts";

test("bullet and numbered lists become list blocks, not one flat paragraph", () => {
  const blocks = parseAskMarkdown("Storage moved:\n- Germany up [S1]\n* France flat\n\n1. First\n2) Second\n   continued");
  assert.deepEqual(blocks.map((b) => b.kind), ["p", "ul", "ol"]);
  const ul = blocks[1];
  assert.ok(ul && ul.kind === "ul");
  assert.equal(ul.items.length, 2);
  const ol = blocks[2];
  assert.ok(ol && ol.kind === "ol");
  assert.deepEqual(ol.items[1], [{ kind: "text", text: "Second continued" }]);
});

test("citation tags and bold are separated from text; other markup stays text", () => {
  assert.deepEqual(parseAskInline("TTF **rose** [S1, S3] today <b>x</b>"), [
    { kind: "text", text: "TTF " },
    { kind: "bold", text: "rose" },
    { kind: "text", text: " " },
    { kind: "cite", label: "S1,S3", numbers: [1, 3] },
    { kind: "text", text: " today <b>x</b>" },
  ]);
  assert.deepEqual(parseAskInline("[S2][S4]").map((p) => p.kind), ["cite", "cite"]);
});

test("a citation names the n-th source, one-based, and nothing out of range", () => {
  const sources = ["balance:a", "quote:b"];
  assert.equal(citedSource(sources, 1), "balance:a");
  assert.equal(citedSource(sources, 2), "quote:b");
  assert.equal(citedSource(sources, 3), null);
  assert.equal(citedSource(sources, 0), null);
});

test("plain text is one paragraph; empty input is no blocks", () => {
  assert.deepEqual(parseAskMarkdown("a\nb"), [{ kind: "p", inline: [{ kind: "text", text: "a b" }] }]);
  assert.deepEqual(parseAskMarkdown("  \n"), []);
});
