/**
 * The language in force is the person's own choice, else the organisation default, else English;
 * an applied default must never be remembered as the person's choice.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import type { PreferencesDTO } from "../src/api/client.ts";
import { resolveSignInPreferences } from "../src/app/preferences/preferenceResolution.ts";
import {
  clearLanguageChosen,
  LANGUAGE_CHOSEN_KEY,
  markLanguageChosen,
  readChosenLanguage,
  resolveEffectiveLanguage,
} from "../src/i18n/language.ts";

function storage() {
  const map = new Map<string, string>();
  return {
    map,
    getItem: (key: string) => map.get(key) ?? null,
    setItem: (key: string, value: string) => void map.set(key, value),
    removeItem: (key: string) => void map.delete(key),
  };
}

test("personal override beats the organisation default, which beats the fallback", () => {
  assert.equal(resolveEffectiveLanguage({ personal: "zh-CN", organisationDefault: "en" }), "zh-CN");
  assert.equal(resolveEffectiveLanguage({ personal: null, organisationDefault: "zh-CN" }), "zh-CN");
  assert.equal(resolveEffectiveLanguage({}), "en");
  assert.equal(resolveEffectiveLanguage({ personal: "fr", organisationDefault: "de" }), "en");
});

test("a pick on this device beats the saved personal language", () => {
  assert.equal(resolveEffectiveLanguage({ chosenOnDevice: "zh-CN", personal: "en", organisationDefault: "en" }), "zh-CN");
});

test("a language the organisation switched off is skipped, not kept", () => {
  assert.equal(
    resolveEffectiveLanguage({ chosenOnDevice: "zh-CN", personal: "zh-CN", organisationDefault: "en", enabled: ["en"] }),
    "en",
  );
});

test("an applied default is not a device choice; a pick is, until it is cleared", () => {
  const store = storage();
  assert.equal(readChosenLanguage(store), null);
  markLanguageChosen("zh", store);
  assert.equal(store.map.get(LANGUAGE_CHOSEN_KEY), "zh-CN");
  assert.equal(readChosenLanguage(store), "zh-CN");
  clearLanguageChosen(store);
  assert.equal(readChosenLanguage(store), null);
});

function server(personal: PreferencesDTO["personal"], org: Record<string, string> = {}): PreferencesDTO {
  return {
    personal,
    organisation_defaults: org,
    effective: { language: personal.language ?? org.language ?? "en", enabled_languages: ["en", "zh-CN"] } as PreferencesDTO["effective"],
    updated_at_utc: null,
  };
}

test("sign-in follows a changed organisation default when the person has no choice of their own", () => {
  const { effective, seed } = resolveSignInPreferences(server({}, { language: "zh-CN" }), {});
  assert.equal(effective.language, "zh-CN");
  assert.deepEqual(seed, {});
});

test("sign-in keeps a device choice over the organisation default and saves it as personal", () => {
  const { effective, seed } = resolveSignInPreferences(server({}, { language: "zh-CN" }), { language: "en" });
  assert.equal(effective.language, "en");
  assert.deepEqual(seed, { language: "en" });
});

test("only a person's pick is remembered as a choice; the account menu offers every language", () => {
  const index = readFileSync(new URL("../src/i18n/index.ts", import.meta.url), "utf8");
  assert.match(index, /if \(options\.explicit !== false\) markLanguageChosen\(normalized\);/);
  const remote = readFileSync(new URL("../src/app/preferences/remotePreferences.ts", import.meta.url), "utf8");
  assert.match(remote, /changeAppLanguage\(effective\.language, \{ explicit: false \}\)/);
  const menu = readFileSync(new URL("../src/components/HeaderPreferencesMenu.tsx", import.meta.url), "utf8");
  assert.match(menu, /data-language-switch/);
  assert.match(menu, /onLanguageChange\(locale\.code\)/);
  const panels = readFileSync(new URL("../src/components/PreferencesPanels.tsx", import.meta.url), "utf8");
  assert.match(panels, /await refreshEffectivePreferences\(principalId\)/);
});
