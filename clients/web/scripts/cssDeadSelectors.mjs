// Dead CSS selector check (Wave 21C): a stylesheet class that no source file names, or could
// build, is dead weight that hides which rules really style a screen.
//
// A class is dead when no token of the web source (src/**/*.{ts,tsx,js,mjs,html} and index.html)
// or of the UAT fixtures that render markup into the running page (scripts/uat/*.mjs) is that
// class, and no token shares its stem either: its first two hyphen-separated segments
// (`resource-path` for `.resource-path-card`), or its first segment when it has two (`is` for
// `.is-up`, so `is-${direction}` keeps it). The stem rule keeps classes built at run time
// (`${base}-${status}`, `job-state-failed`) out of the report, so what is reported is dead for
// certain. A class that starts with a prefix the source builds on (`settings-${group}-panel`,
// `"is-" + state`) is never reported either. Classes that third-party libraries put on their own
// elements are listed in THIRD_PARTY_PREFIXES.
// tests/cssDeadSelectors.test.ts runs this in `npm test`, which CI runs.
//
//   node scripts/cssDeadSelectors.mjs        # report; exit 1 when a dead class is found
import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const WEB_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const SRC = path.join(WEB_ROOT, "src");
const UAT = path.resolve(WEB_ROOT, "..", "..", "scripts", "uat");
const CODE_EXTENSIONS = new Set([".ts", ".tsx", ".js", ".mjs", ".html"]);
/** Classes a library sets on its own elements (MapLibre's controls and popups). */
export const THIRD_PARTY_PREFIXES = ["maplibregl-"];

function walk(dir) {
  const out = [];
  for (const name of readdirSync(dir)) {
    const full = path.join(dir, name);
    if (statSync(full).isDirectory()) out.push(...walk(full));
    else out.push(full);
  }
  return out;
}

/** A selector without its `:not(...)` arguments: a class there that nothing uses leaves the
 * selector matching, so it is not dead weight. */
export function withoutNot(selector) {
  let out = "";
  for (let i = 0; i < selector.length; i += 1) {
    if (selector.startsWith(":not(", i)) {
      let depth = 0;
      let j = i + 4;
      for (; j < selector.length; j += 1) {
        if (selector[j] === "(") depth += 1;
        else if (selector[j] === ")" && --depth === 0) break;
      }
      i = j;
      continue;
    }
    out += selector[i];
  }
  return out;
}

/** The class names in a stylesheet's selectors (comments, at-rule preludes and `:not(...)`
 * arguments skipped). */
export function selectorClasses(css) {
  const text = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const classes = new Set();
  for (const match of text.matchAll(/([^{};]+)\{/g)) {
    const prelude = match[1].trim();
    if (prelude.startsWith("@")) continue;
    for (const cls of withoutNot(prelude).matchAll(/\.(-?[A-Za-z_][A-Za-z0-9_-]*)/g)) classes.add(cls[1]);
  }
  return classes;
}

/** The stem a run-time class name would share with the source (see the header). */
export function classStem(cls) {
  const segments = cls.split("-");
  return segments.length > 2 ? segments.slice(0, 2).join("-") : segments[0];
}

/** What the web source could name or build a class from: its tokens, and the prefixes it
 * builds class names on (`settings-` in `settings-${group}-panel`, `is-` in `"is-" + state`). */
export function sourceVocabulary() {
  const files = walk(SRC).filter((file) => CODE_EXTENSIONS.has(path.extname(file)));
  try {
    files.push(...walk(UAT).filter((file) => file.endsWith(".mjs")));
  } catch {
    // no UAT fixtures beside the client: nothing to add
  }
  const texts = files.map((file) => readFileSync(file, "utf8"));
  try {
    texts.push(readFileSync(path.join(WEB_ROOT, "index.html"), "utf8"));
  } catch {
    // no index.html: nothing to add
  }
  const tokens = new Set();
  const prefixes = new Set();
  for (const text of texts) {
    for (const token of text.matchAll(/[A-Za-z0-9_-]+/g)) tokens.add(token[0]);
    for (const built of text.matchAll(/([A-Za-z][A-Za-z0-9_-]*-)\$\{/g)) prefixes.add(built[1]);
    for (const built of text.matchAll(/["'`]([A-Za-z][A-Za-z0-9_-]*-)["'`]\s*\+/g)) prefixes.add(built[1]);
  }
  return { tokens, prefixes };
}

/** Whether a class is dead for certain, given the source's vocabulary. */
export function isDead(cls, { tokens, prefixes }) {
  if (THIRD_PARTY_PREFIXES.some((prefix) => cls.startsWith(prefix))) return false;
  if (tokens.has(cls)) return false;
  for (const prefix of prefixes) if (cls.startsWith(prefix)) return false;
  const stem = classStem(cls);
  for (const token of tokens) if (token === stem || token.startsWith(`${stem}-`)) return false;
  return true;
}

/** Every dead class, by stylesheet (path relative to src/). */
export function findDeadClasses(vocabulary = sourceVocabulary()) {
  const dead = {};
  for (const file of walk(SRC).filter((f) => f.endsWith(".css"))) {
    const found = [...selectorClasses(readFileSync(file, "utf8"))].filter((cls) => isDead(cls, vocabulary));
    if (found.length) dead[path.relative(SRC, file).split(path.sep).join("/")] = found.sort();
  }
  return dead;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
  const dead = findDeadClasses();
  const files = Object.keys(dead);
  if (!files.length) {
    console.log("CSS dead selectors: none");
  } else {
    console.log("CSS classes that no source file names or builds (remove their rules):");
    for (const file of files) console.log(`  ${file}: ${dead[file].join(", ")}`);
    process.exitCode = 1;
  }
}
