/**
 * No OS sniffing outside the host layer: a component that reads `navigator.platform` or the user
 * agent decides per platform on its own, and the desktop host's capabilities stop being the one
 * place platform differences live. Use `app/host/platform.ts`.
 */
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";

import { usesMacShortcuts } from "../src/app/host/platform.ts";

const srcRoot = new URL("../src", import.meta.url).pathname;
const HOST_DIR = "app/host/";
const SNIFFING = /navigator\??\.(?:platform|userAgent|userAgentData|appVersion|oscpu|vendor)\b|@tauri-apps\/plugin-os/;

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.tsx?$/.test(path) ? [path] : [];
  });
}

test("only app/host/ reads the operating system", () => {
  const offenders = sources(srcRoot)
    .map((path) => path.slice(srcRoot.length + 1))
    .filter((relative) => !relative.startsWith(HOST_DIR))
    .filter((relative) => SNIFFING.test(readFileSync(join(srcRoot, relative), "utf8")));
  assert.deepEqual(offenders, [], "read the platform through app/host/platform.ts, not navigator");
});

test("shortcut labels follow the keyboard", () => {
  assert.equal(usesMacShortcuts("MacIntel"), true);
  assert.equal(usesMacShortcuts("macOS"), true);
  assert.equal(usesMacShortcuts("iPhone"), true);
  assert.equal(usesMacShortcuts("Win32"), false);
  assert.equal(usesMacShortcuts("Linux x86_64"), false);
});
