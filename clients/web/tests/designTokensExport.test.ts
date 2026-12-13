/**
 * The design system is generated from the code's token file, never edited by hand (AGENTS rule 2:
 * a rule a machine can check is a test). design/tokens.json is what scripts/exportDesignTokens.mjs
 * writes from src/styles/tokens.css plus design/tokens.sidecar.json (the prose CSS cannot say:
 * each token's usage, a group's note, the scopes' names). This fails when they differ.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  OUTPUT_FILE,
  REGENERATE_COMMAND,
  buildDesignTokens,
  generate,
  parseTokenCss,
  serialise,
  scopeSlug,
} from "../scripts/exportDesignTokens.mjs";

const RULE =
  "The design system's tokens are generated from clients/web/src/styles/tokens.css, never edited by hand: " +
  "a token, a value in any theme or scope, or its usage in design/tokens.sidecar.json changed without regenerating.";

test("design/tokens.json is exactly what tokens.css and the sidecar generate", () => {
  const { output, problems } = generate();
  assert.deepEqual(problems, [], `${RULE}\nFix the sidecar (every token needs a usage, every usage a token), then run: ${REGENERATE_COMMAND}`);
  const committed = readFileSync(OUTPUT_FILE, "utf8");
  assert.ok(
    committed === serialise(output),
    `${RULE}\ndesign/tokens.json differs from what the code generates. Regenerate it: ${REGENERATE_COMMAND}, and commit the result.`,
  );
});

test("every scope tokens.css declares is in the output, whatever its selector", () => {
  const css = readFileSync(new URL("../src/styles/tokens.css", import.meta.url), "utf8");
  const selectors = new Set(parseTokenCss(css).declarations.map((item) => item.scope));
  const { output } = generate();
  assert.deepEqual(new Set(output.scopes.map((scope: { selector: string }) => scope.selector)), selectors);
  assert.ok(selectors.size >= 2, "light and dark at least");
});

test("the generator reads scopes and groups generically, and fails a token without a usage", () => {
  const css = `
    :root { /* ------- type */ --a: 1px; /* ------- space: grid */ --b: 2px; }
    :root[data-size="large"] { --a: 2px; }
    @media (min-width: 40em) { :root { --b: 3px; } }
  `;
  const parsed = parseTokenCss(css).declarations.map((item) => [item.scope, item.group, item.name, item.value]);
  assert.deepEqual(parsed, [
    [":root", "type", "a", "1px"],
    [":root", "space", "b", "2px"],
    [':root[data-size="large"]', "space", "a", "2px"],
    ["@media (min-width: 40em) > :root", "space", "b", "3px"],
  ]);
  assert.equal(scopeSlug(':root[data-size="large"]'), "data-size-large");
  const built = buildDesignTokens(css, { usage: { a: "A", b: "B" } });
  assert.deepEqual(built.problems, []);
  assert.deepEqual(built.output.groups.map((group: { id: string }) => group.id), ["type", "space"]);
  assert.deepEqual(built.output.groups[1].tokens[0], { name: "b", value: { base: "2px", "media-min-width-40em": "3px" }, usage: "B" });
  const missing = buildDesignTokens(css, { usage: { a: "A" } });
  assert.match(missing.problems.join("\n"), /--b/);
  const stale = buildDesignTokens(css, { usage: { a: "A", b: "B", gone: "x" } });
  assert.match(stale.problems.join("\n"), /"gone"/);
  const empty = buildDesignTokens(css, { usage: { a: "A", b: "  " } });
  assert.match(empty.problems.join("\n"), /--b/);
});
