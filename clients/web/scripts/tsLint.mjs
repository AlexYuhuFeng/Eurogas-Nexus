#!/usr/bin/env node
/**
 * Zero-dependency TypeScript AST static linter built on the installed TypeScript
 * compiler API (AGENTS.md Rule 2).
 *
 * Enforces production hygiene rules across every `.ts`/`.tsx` file under `src/`:
 * - `no-debugger`: forbids `debugger;` statements.
 * - `no-eval`: forbids `eval(...)` and `new Function(...)`.
 * - `no-explicit-any`: enforces 0 `any` type keywords across the entire Web client.
 * - `no-ts-suppression`: forbids `@ts-ignore`, `@ts-expect-error`, and `@ts-nocheck`.
 * - `no-dangerously-set-inner-html`: forbids `dangerouslySetInnerHTML` XSS sinks.
 * - `no-direct-fetch`: enforces the single API transport boundary (`src/api/`).
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const WEB_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const SRC_DIR = path.join(WEB_ROOT, "src");

const ALLOWED_DIRECT_FETCH_PREFIXES = [
  "src/api/",
  "src/app/pwa/",
  "src/app/contextPipelines.ts",
  "src/app/mapAssetWarmup.ts",
];

function collectTsFiles(dir, out = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) collectTsFiles(full, out);
    else if (entry.isFile() && (full.endsWith(".ts") || full.endsWith(".tsx"))) out.push(full);
  }
  return out;
}

function lineOf(sourceFile, pos) {
  return sourceFile.getLineAndCharacterOfPosition(pos).line + 1;
}

const files = collectTsFiles(SRC_DIR).sort();
const findings = [];

for (const file of files) {
  const rel = path.relative(WEB_ROOT, file).split(path.sep).join("/");
  const text = fs.readFileSync(file, "utf8");
  const sf = ts.createSourceFile(
    file,
    text,
    ts.ScriptTarget.Latest,
    true,
    file.endsWith(".tsx") ? ts.ScriptKind.TSX : ts.ScriptKind.TS,
  );

  for (const match of text.matchAll(/@ts-(?:ignore|expect-error|nocheck)/g)) {
    findings.push(`${rel}:${lineOf(sf, match.index ?? 0)} [no-ts-suppression] ${match[0]} is forbidden`);
  }

  function visit(node) {
    if (node.kind === ts.SyntaxKind.DebuggerStatement) {
      findings.push(`${rel}:${lineOf(sf, node.getStart(sf))} [no-debugger] debugger statement is forbidden`);
    }
    if (node.kind === ts.SyntaxKind.AnyKeyword) {
      findings.push(`${rel}:${lineOf(sf, node.getStart(sf))} [no-explicit-any] explicit 'any' is forbidden`);
    }
    if (ts.isJsxAttribute(node) && node.name.getText(sf) === "dangerouslySetInnerHTML") {
      findings.push(`${rel}:${lineOf(sf, node.getStart(sf))} [no-dangerously-set-inner-html] XSS sink is forbidden`);
    }
    if (ts.isNewExpression(node) && node.expression.getText(sf) === "Function") {
      findings.push(`${rel}:${lineOf(sf, node.getStart(sf))} [no-eval] new Function() is forbidden`);
    }
    if (ts.isCallExpression(node)) {
      const callee = node.expression.getText(sf);
      if (callee === "eval" || callee === "window.eval") {
        findings.push(`${rel}:${lineOf(sf, node.getStart(sf))} [no-eval] eval() is forbidden`);
      }
      if (
        (callee === "fetch" || callee === "window.fetch") &&
        !ALLOWED_DIRECT_FETCH_PREFIXES.some((prefix) => rel === prefix || rel.startsWith(prefix))
      ) {
        findings.push(`${rel}:${lineOf(sf, node.getStart(sf))} [no-direct-fetch] direct fetch() must route through src/api/`);
      }
    }
    ts.forEachChild(node, visit);
  }

  visit(sf);
}

if (findings.length > 0) {
  console.error(`TS AST lint failed with ${findings.length} violation(s):`);
  for (const finding of findings) console.error(`  - ${finding}`);
  process.exit(1);
}

console.log(`TS AST lint: ${files.length} files clean (0 explicit any, 0 @ts-*, 0 debugger/eval/XSS sinks).`);
