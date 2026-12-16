#!/usr/bin/env node
/**
 * Machine-enforced cold-boot Web bundle budget gate (AGENTS.md Rule 2).
 *
 * Inspects `dist/assets/` produced by `npm run build` and fails if the initial
 * entry JS chunk, stylesheet, or core React vendor chunk regresses past its
 * recorded ceiling.
 */
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const ASSETS_DIR = path.join(ROOT, "dist", "assets");

const BUDGETS = [
  {
    label: "Cold-boot entry JS (index-*.js)",
    pattern: /^index-[A-Za-z0-9_-]+\.js$/,
    maxRawKb: 445,
    maxGzipKb: 140,
  },
  {
    label: "Main stylesheet (style-*.css)",
    pattern: /^style-[A-Za-z0-9_-]+\.css$/,
    maxRawKb: 620,
    maxGzipKb: 95,
  },
  {
    label: "React vendor chunk (vendor-react-*.js)",
    pattern: /^vendor-react-[A-Za-z0-9_-]+\.js$/,
    maxRawKb: 210,
    maxGzipKb: 68,
  },
];

const files = readdirSync(ASSETS_DIR);
const failures = [];

for (const budget of BUDGETS) {
  const matched = files.filter((file) => budget.pattern.test(file));
  if (matched.length !== 1) {
    failures.push(`${budget.label}: expected 1 matching asset in dist/assets, found ${matched.length} (${matched.join(", ")})`);
    continue;
  }
  const file = matched[0];
  const content = readFileSync(path.join(ASSETS_DIR, file));
  const rawKb = content.length / 1024;
  const gzipKb = gzipSync(content, { level: 9 }).length / 1024;
  console.log(
    `[bundle-budget] ${budget.label}: ${file} = ${rawKb.toFixed(1)} kB raw (max ${budget.maxRawKb}), ` +
      `${gzipKb.toFixed(1)} kB gzip (max ${budget.maxGzipKb})`,
  );
  if (rawKb > budget.maxRawKb) {
    failures.push(`${budget.label} raw size ${rawKb.toFixed(1)} kB > budget ${budget.maxRawKb} kB`);
  }
  if (gzipKb > budget.maxGzipKb) {
    failures.push(`${budget.label} gzip size ${gzipKb.toFixed(1)} kB > budget ${budget.maxGzipKb} kB`);
  }
}

if (failures.length > 0) {
  console.error("Web cold-boot bundle budget exceeded:");
  for (const failure of failures) console.error(`  - ${failure}`);
  process.exit(1);
}
console.log("Web cold-boot bundle budget: OK");
