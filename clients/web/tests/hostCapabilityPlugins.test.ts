/**
 * The host boundary is pure Web / installable PWA (the Tauri desktop shell is retired for good).
 * Each capability is read from a browser probe, none is claimed by assumption, and nothing in the
 * web client may depend on or import the Tauri JavaScript API again. A test that bans the
 * dependency keeps banning it: this is the guard that stops the coupling from creeping back.
 */
import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import test from "node:test";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { currentHostScope, hostCapabilities, hostSupports } from "../src/app/host/hostCapabilities.ts";

const WEB = new URL("../", import.meta.url);

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.(ts|tsx)$/.test(name) ? [path] : [];
  });
}

test("the host reports exactly the web / PWA capabilities, each from its own probe", () => {
  const names = Object.keys(hostCapabilities({})).sort();
  assert.deepEqual(names, [
    "broadcastChannel",
    "kind",
    "multiWindow",
    "notifications",
    "pwaStandalone",
    "windowManagement",
  ]);

  assert.equal(hostSupports("notifications", { hasNotification: true }), true);
  assert.equal(hostSupports("notifications", { hasWindowOpen: true }), false);
  assert.equal(hostSupports("multiWindow", { hasWindowOpen: true }), true);
  assert.equal(hostSupports("windowManagement", { hasScreenDetails: true }), true);
  assert.equal(hostSupports("broadcastChannel", { hasBroadcastChannel: true }), true);
  assert.equal(hostSupports("pwaStandalone", { standalone: true }), true);
  assert.equal(hostCapabilities({ standalone: true }).kind, "pwa");
  assert.equal(hostCapabilities({ standalone: false }).kind, "browser");
});

test("reading the live scope never throws without a window (server render, node)", () => {
  // `window` is undefined under node: every probe is guarded, nothing is claimed.
  assert.deepEqual(currentHostScope(), {});
  assert.equal(hostCapabilities().multiWindow, false);
});

test("the web client has no Tauri dependency, import or native bridge", () => {
  const manifest = JSON.parse(readFileSync(new URL("package.json", WEB), "utf8")) as {
    dependencies?: Record<string, string>;
    devDependencies?: Record<string, string>;
  };
  const declared = { ...manifest.dependencies, ...manifest.devDependencies };
  assert.deepEqual(
    Object.keys(declared).filter((name) => name.startsWith("@tauri-apps/") || name === "tauri"),
    [],
  );

  const lock = readFileSync(new URL("package-lock.json", WEB), "utf8");
  assert.equal(/@tauri-apps/.test(lock), false, "package-lock.json must not resolve a Tauri package");

  const offenders = sources(fileURLToPath(new URL("src/", WEB))).filter((path) =>
    /@tauri-apps|__TAURI|desktopCommands|window\.__TAURI/.test(readFileSync(path, "utf8")),
  );
  assert.deepEqual(offenders, []);
  assert.equal(existsSync(new URL("src/app/host/desktopCommands.ts", WEB)), false);
});
