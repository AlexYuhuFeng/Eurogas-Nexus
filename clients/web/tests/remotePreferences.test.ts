import assert from "node:assert/strict";
import test from "node:test";

import type { PreferencesDTO } from "../src/api/client.ts";
import { resolveSignInPreferences } from "../src/app/preferences/preferenceResolution.ts";

function server(
  personal: PreferencesDTO["personal"],
  enabled: string[] = ["en", "zh-CN"],
): PreferencesDTO {
  return {
    personal,
    organisation_defaults: {},
    effective: {
      language: personal.language ?? "en",
      theme: personal.theme ?? "system",
      market_view: personal.market_view ?? "curves",
      market_board_layout: personal.market_board_layout ?? "board",
      pnl_colors: personal.pnl_colors ?? "green_up",
      enabled_languages: enabled,
    },
    updated_at_utc: null,
  };
}

test("a choice made on this device wins here and becomes the personal value", () => {
  const { effective, seed } = resolveSignInPreferences(server({ language: "en" }), { language: "zh-CN" });
  assert.equal(effective.language, "zh-CN");
  assert.deepEqual(seed, { language: "zh-CN" });
});

test("a device with no choice takes the personal value and seeds nothing", () => {
  const { effective, seed } = resolveSignInPreferences(server({ theme: "dark" }), {});
  assert.equal(effective.theme, "dark");
  assert.deepEqual(seed, {});
});

test("an unchanged choice is not saved again; a switched-off language is not kept", () => {
  assert.deepEqual(resolveSignInPreferences(server({ theme: "dark" }), { theme: "dark" }).seed, {});
  const off = resolveSignInPreferences(server({}, ["en"]), { language: "zh-CN" });
  assert.equal(off.effective.language, "en");
  assert.deepEqual(off.seed, {});
});

import { readFileSync } from "node:fs";
import { closeApiStoreHarness, loadApiStore } from "./support/apiStoreHarness.ts";

test("the profit colour preference is resolved like the others", () => {
  const { effective, seed } = resolveSignInPreferences(server({}), { pnl_colors: "red_up" });
  assert.equal(effective.pnl_colors, "red_up");
  assert.deepEqual(seed, { pnl_colors: "red_up" });
});

test("loadRemotePreferences skips PUT /me/preferences when canWrite is false and seeds when true", async () => {
  const g = globalThis as { window?: unknown; localStorage?: unknown; document?: unknown };
  const originalWindow = g.window;
  const originalLocalStorage = g.localStorage;
  const originalDocument = g.document;
  const storage = new Map<string, string>([["eurogas.pnl_colors", "red_up"]]);
  const localStorageStub = {
    getItem: (key: string) => storage.get(key) ?? null,
    setItem: (key: string, value: string) => void storage.set(key, value),
    removeItem: (key: string) => void storage.delete(key),
  };
  g.localStorage = localStorageStub;
  g.document = {
    documentElement: {
      classList: { remove: () => undefined, add: () => undefined },
      dataset: {},
      style: { setProperty: () => undefined, removeProperty: () => undefined },
    },
  };
  g.window = {
    localStorage: localStorageStub,
    dispatchEvent: () => true,
    matchMedia: () => ({ matches: false, addEventListener: () => undefined, removeEventListener: () => undefined }),
  };
  try {
    const harness = await loadApiStore();
    harness.answer("myPreferences", () => ({ data: server({}), meta: {} }));
    harness.answer("saveMyPreferences", () => ({ data: server({ pnl_colors: "red_up" }), meta: {} }));
    const { loadRemotePreferences } = await harness.load<typeof import("../src/app/preferences/remotePreferences.ts")>(
      "/src/app/preferences/remotePreferences.ts",
    );

    // The store the module under test imports (the harness's own copy carries a test suffix).
    const { useApiStore: live } = await harness.load<{ useApiStore: typeof harness.store }>("/src/stores/api.ts");
    live.setState({ currentUser: { principal_id: "dev-operator-1" } as never });
    await loadRemotePreferences("dev-operator-1", { canWrite: false });
    assert.equal(harness.calls.filter((call) => call.method === "myPreferences").length, 1);
    assert.equal(harness.calls.filter((call) => call.method === "saveMyPreferences").length, 0);

    await loadRemotePreferences("dev-operator-1");
    assert.equal(harness.calls.filter((call) => call.method === "saveMyPreferences").length, 1);

    // A read for person A that returns after person B signed in applies nothing and hydrates nothing.
    const { useScreenLayoutStore } = await harness.load<typeof import("../src/stores/screenLayouts.ts")>("/src/stores/screenLayouts.ts");
    const layout = { v: 2, variants: { desk: [{ id: "chart", c: 3, r: 4 }] } };
    harness.answer("myPreferences", () => ({ data: server({ screen_layouts: { opportunities: layout } }), meta: {} }));
    live.setState({ currentUser: { principal_id: "person-b" } as never });
    assert.equal(await loadRemotePreferences("person-a", { canWrite: false }), null);
    assert.equal(useScreenLayoutStore.getState().local.screens.opportunities, undefined);
    live.setState({ currentUser: { principal_id: "person-a" } as never });
    await loadRemotePreferences("person-a", { canWrite: false });
    assert.deepEqual(useScreenLayoutStore.getState().local.screens.opportunities?.payload, layout);

    const shell = readFileSync(new URL("../src/app/shell/AppShell.tsx", import.meta.url), "utf8");
    assert.match(shell, /const hasCsrf = Boolean\(api\.currentUser\?\.csrf_token\);/);
    assert.match(shell, /loadRemotePreferences\(principalId, \{ canWrite: hasCsrf \}\)/);
  } finally {
    if (originalWindow === undefined) delete g.window;
    else g.window = originalWindow;
    if (originalLocalStorage === undefined) delete g.localStorage;
    else g.localStorage = originalLocalStorage;
    if (originalDocument === undefined) delete g.document;
    else g.document = originalDocument;
    await closeApiStoreHarness();
  }
});
