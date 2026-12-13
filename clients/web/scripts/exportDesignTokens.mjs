// Design tokens export: the design system's token file is generated from the code's, never
// edited by hand (AGENTS rule 2: a rule a machine can check is a test).
//
// Reads src/styles/tokens.css, the one place a token's value is written, and writes
// design/tokens.json. Everything a stylesheet can say comes from the CSS: every `--name: value`
// declaration, in the scope (selector, inside any at-rule) that declares it, grouped by the
// section header comment it sits under. What CSS cannot say (what a token is for, a group's
// note, the human names of the scopes, the file's meta) is written by hand in
// design/tokens.sidecar.json, which this script merges. It fails when
//   - a token in the CSS has no usage in the sidecar, or a sidecar usage names no token;
//   - a scope in the sidecar names a selector the CSS no longer has;
//   - a group note in the sidecar names a group the CSS no longer has.
//
// Scopes are parsed generically by selector: whatever scope the CSS adds (a theme, a density, a
// reading size) is picked up without a change here; its id is the selector reduced to a slug
// unless the sidecar names it.
//
//   node scripts/exportDesignTokens.mjs              # write design/tokens.json
//   node scripts/exportDesignTokens.mjs --check      # exit 1 when the committed file differs
//   node scripts/exportDesignTokens.mjs --add-missing  # add empty usage entries to the sidecar
//
// tests/designTokensExport.test.ts runs the check in `npm test`.
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const WEB_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
export const TOKENS_CSS = path.join(WEB_ROOT, "src", "styles", "tokens.css");
export const SIDECAR_FILE = path.join(WEB_ROOT, "design", "tokens.sidecar.json");
export const OUTPUT_FILE = path.join(WEB_ROOT, "design", "tokens.json");
export const REGENERATE_COMMAND = "npm run tokens:export   (in clients/web)";

const collapse = (text) => text.replace(/\s+/g, " ").trim();

/**
 * Parse the CSS into custom-property declarations. Returns, in file order,
 * `{ scope, group, name, value }` where `scope` is the selector (prefixed by any at-rule
 * condition, "@media (...) > .sel") and `group` the slug of the last `/* ---- title *\/`
 * section header seen before the declaration.
 */
export function parseTokenCss(css) {
  const declarations = [];
  const stack = []; // open blocks: { prelude, isRule }
  let group = "";
  let titles = new Map();
  let buffer = ""; // text since the last `{`, `}` or `;`
  let i = 0;
  const flushDeclaration = () => {
    const text = buffer;
    buffer = "";
    const colon = text.indexOf(":");
    if (colon < 0) return;
    const name = text.slice(0, colon).trim();
    if (!name.startsWith("--")) return;
    const rules = stack.filter((block) => block.isRule);
    if (rules.length === 0) return;
    const conditions = stack.filter((block) => !block.isRule).map((block) => collapse(block.prelude));
    const selector = collapse(rules[rules.length - 1].prelude);
    declarations.push({
      scope: [...conditions, selector].join(" > "),
      group,
      name: name.slice(2),
      value: collapse(text.slice(colon + 1)),
    });
  };
  while (i < css.length) {
    const char = css[i];
    if (char === "/" && css[i + 1] === "*") {
      const end = css.indexOf("*/", i + 2);
      const body = css.slice(i + 2, end < 0 ? css.length : end);
      const header = /^\s*-{5,}\s*(.+?)\s*$/.exec(body);
      if (header) {
        const title = header[1].split(":")[0].trim();
        group = title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
        if (!titles.has(group)) titles.set(group, title);
      }
      i = end < 0 ? css.length : end + 2;
      continue;
    }
    if (char === '"' || char === "'") {
      let j = i + 1;
      while (j < css.length && css[j] !== char) j += css[j] === "\\" ? 2 : 1;
      buffer += css.slice(i, j + 1);
      i = j + 1;
      continue;
    }
    if (char === "(") {
      // A `;` or `{` inside parentheses (url(), a data URI) is part of the value.
      let depth = 0;
      let j = i;
      for (; j < css.length; j += 1) {
        if (css[j] === "(") depth += 1;
        else if (css[j] === ")" && --depth === 0) break;
      }
      buffer += css.slice(i, j + 1);
      i = j + 1;
      continue;
    }
    if (char === "{") {
      const prelude = buffer;
      buffer = "";
      stack.push({ prelude, isRule: !prelude.trim().startsWith("@") });
      i += 1;
      continue;
    }
    if (char === ";") {
      flushDeclaration();
      i += 1;
      continue;
    }
    if (char === "}") {
      flushDeclaration();
      stack.pop();
      i += 1;
      continue;
    }
    buffer += char;
    i += 1;
  }
  return { declarations, titles };
}

/** A selector as an id: ":root.dark[data-pnl=\"blue_orange\"]" -> "dark-data-pnl-blue_orange". */
export function scopeSlug(scope) {
  const slug = scope
    .replace(/:root/g, " ")
    .replace(/[^A-Za-z0-9_]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .toLowerCase();
  return slug || "base";
}

/**
 * Build the output and the problems with it.
 * @returns {{ output: object, problems: string[], missingUsage: string[] }}
 */
export function buildDesignTokens(css, sidecar) {
  const { declarations, titles } = parseTokenCss(css);
  const problems = [];
  const sidecarScopes = sidecar.scopes ?? {};
  const scopeOrder = [];
  for (const { scope } of declarations) if (!scopeOrder.includes(scope)) scopeOrder.push(scope);
  for (const selector of Object.keys(sidecarScopes)) {
    if (!scopeOrder.includes(selector)) problems.push(`design/tokens.sidecar.json names scope "${selector}", which tokens.css no longer declares`);
  }
  const scopes = scopeOrder.map((selector) => {
    const named = sidecarScopes[selector] ?? {};
    return { id: named.id ?? scopeSlug(selector), name: named.name ?? named.id ?? scopeSlug(selector), selector };
  });
  const ids = new Set();
  for (const scope of scopes) {
    if (ids.has(scope.id)) problems.push(`two scopes share the id "${scope.id}"`);
    ids.add(scope.id);
  }
  const idOf = new Map(scopes.map((scope) => [scope.selector, scope.id]));

  const tokens = new Map(); // name -> { group, values: Map(scope id -> value) }
  for (const { scope, group, name, value } of declarations) {
    let token = tokens.get(name);
    if (!token) {
      token = { group, values: new Map() };
      tokens.set(name, token);
    }
    token.values.set(idOf.get(scope), value);
  }

  const baseId = scopes[0]?.id;
  const usage = sidecar.usage ?? {};
  const missingUsage = [];
  const groups = [];
  for (const [name, token] of tokens) {
    const text = typeof usage[name] === "string" ? usage[name].trim() : "";
    if (!text) missingUsage.push(name);
    const group = token.group || "ungrouped";
    let entry = groups.find((item) => item.id === group);
    if (!entry) {
      entry = { id: group, title: titles.get(group) ?? group, ...(sidecar.groups?.[group]?.note ? { note: sidecar.groups[group].note } : {}), tokens: [] };
      groups.push(entry);
    }
    // One scope, the base: the value is the string. Otherwise each scope that declares it.
    const only = token.values.size === 1 && token.values.has(baseId);
    const value = only
      ? token.values.get(baseId)
      : Object.fromEntries(scopes.filter((scope) => token.values.has(scope.id)).map((scope) => [scope.id, token.values.get(scope.id)]));
    entry.tokens.push({ name, value, usage: text });
  }
  for (const name of Object.keys(usage)) {
    if (!tokens.has(name)) problems.push(`design/tokens.sidecar.json has a usage for "${name}", which tokens.css does not declare`);
  }
  for (const group of Object.keys(sidecar.groups ?? {})) {
    if (!groups.some((item) => item.id === group)) problems.push(`design/tokens.sidecar.json has a note for group "${group}", which tokens.css does not have`);
  }
  if (missingUsage.length) problems.push(`tokens.css declares tokens with no usage in design/tokens.sidecar.json: ${missingUsage.map((name) => `--${name}`).join(", ")}`);

  const output = {
    ...(sidecar.meta ? { meta: sidecar.meta } : {}),
    source: "clients/web/src/styles/tokens.css",
    scopes,
    groups,
  };
  return { output, problems, missingUsage };
}

/** The file's exact bytes: two-space JSON, a final newline. */
export function serialise(output) {
  return `${JSON.stringify(output, null, 2)}\n`;
}

/** Read the files and build; the one function the check and the CLI share. */
export function generate() {
  const css = readFileSync(TOKENS_CSS, "utf8");
  const sidecar = JSON.parse(readFileSync(SIDECAR_FILE, "utf8"));
  return { ...buildDesignTokens(css, sidecar), sidecar };
}

function main(argv) {
  const { output, problems, missingUsage, sidecar } = generate();
  if (argv.includes("--add-missing")) {
    sidecar.usage = { ...(sidecar.usage ?? {}) };
    for (const name of missingUsage) sidecar.usage[name] = "";
    sidecar.usage = Object.fromEntries(Object.entries(sidecar.usage).sort(([a], [b]) => (a < b ? -1 : 1)));
    writeFileSync(SIDECAR_FILE, `${JSON.stringify(sidecar, null, 2)}\n`);
    console.log(`Added ${missingUsage.length} empty usage entr${missingUsage.length === 1 ? "y" : "ies"} to design/tokens.sidecar.json: write each one, then run ${REGENERATE_COMMAND}.`);
    return 0;
  }
  if (problems.length) {
    console.error(problems.join("\n"));
    return 1;
  }
  const text = serialise(output);
  if (argv.includes("--check")) {
    let committed = "";
    try {
      committed = readFileSync(OUTPUT_FILE, "utf8");
    } catch {
      // missing: differs
    }
    if (committed !== text) {
      console.error(`design/tokens.json differs from tokens.css. Regenerate: ${REGENERATE_COMMAND}`);
      return 1;
    }
    return 0;
  }
  writeFileSync(OUTPUT_FILE, text);
  console.log(`Wrote design/tokens.json: ${output.groups.reduce((sum, group) => sum + group.tokens.length, 0)} tokens in ${output.groups.length} groups, ${output.scopes.length} scopes.`);
  return 0;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  process.exitCode = main(process.argv.slice(2));
}
