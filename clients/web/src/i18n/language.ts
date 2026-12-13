/**
 * Language preference: the one place that knows the storage key, the supported
 * set, and what a stored value is allowed to be. Theme already persists this way
 * (`stores/theme.ts`); language did not, so a choice made in settings died on
 * every reload and the workspace silently returned to English.
 *
 * Kept free of any i18next import so it stays a pure module the test runner can
 * exercise with a fake storage. `i18n/index.ts` applies it at init and
 * `changeAppLanguage` writes it whenever a surface switches language.
 */

import { LOCALES, type LocaleCode } from "./locales.ts";

export const LANGUAGE_STORAGE_KEY = "eurogas.language.v1";

/**
 * Set only when the person picked a language on this device (sign-in picker, account menu,
 * Settings). `LANGUAGE_STORAGE_KEY` alone is just the last language shown, which also receives the
 * organisation default when it is applied; treating that copy as a personal choice would freeze the
 * interface on yesterday's organisation default and save it as the person's own.
 */
export const LANGUAGE_CHOSEN_KEY = "eurogas.language.chosen.v1";

export const SUPPORTED_LANGUAGES: readonly LocaleCode[] = LOCALES.map((locale) => locale.code);

export type SupportedLanguage = LocaleCode;

export const DEFAULT_LANGUAGE: SupportedLanguage = "en";

export interface PreferenceStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

export function isSupportedLanguage(value: unknown): value is SupportedLanguage {
  return typeof value === "string" && (SUPPORTED_LANGUAGES as readonly string[]).includes(value);
}

/**
 * Coerce anything - a stored value, an i18next language tag such as `zh` or
 * `zh-Hans`, or a hostile string - to a supported language. English is the
 * fallback because it is the language the interface ships complete in.
 */
export function normalizeLanguage(value: unknown): SupportedLanguage {
  if (isSupportedLanguage(value)) return value;
  if (typeof value === "string") {
    const lower = value.trim().toLowerCase();
    const exact = SUPPORTED_LANGUAGES.find((code) => code.toLowerCase() === lower);
    if (exact) return exact;
    // A tag such as `zh`, `zh-Hans` or `en-US` resolves by its primary subtag.
    const primary = lower.split("-")[0];
    const byPrimary = SUPPORTED_LANGUAGES.find((code) => code.toLowerCase().split("-")[0] === primary);
    if (byPrimary) return byPrimary;
  }
  return DEFAULT_LANGUAGE;
}

/** Read the persisted language, falling back to the default when storage is unusable. */
export function readStoredLanguage(storage?: PreferenceStorage | null): SupportedLanguage {
  const store = storage ?? safeStorage();
  if (!store) return DEFAULT_LANGUAGE;
  try {
    return normalizeLanguage(store.getItem(LANGUAGE_STORAGE_KEY));
  } catch {
    return DEFAULT_LANGUAGE;
  }
}

/** Persist the language. Storage failures are ignored: the session keeps the choice. */
export function storeLanguage(language: unknown, storage?: PreferenceStorage | null): SupportedLanguage {
  const normalized = normalizeLanguage(language);
  const store = storage ?? safeStorage();
  if (store) {
    try {
      store.setItem(LANGUAGE_STORAGE_KEY, normalized);
    } catch {
      // Private mode or a full quota must not break the language switch.
    }
  }
  return normalized;
}

/** Record that the person picked this language on this device. */
export function markLanguageChosen(language: unknown, storage?: PreferenceStorage | null): void {
  const store = storage ?? safeStorage();
  if (!store) return;
  try {
    store.setItem(LANGUAGE_CHOSEN_KEY, normalizeLanguage(language));
  } catch {
    // The choice still applies to this session.
  }
}

/** Forget the device choice (the person went back to the organisation default). */
export function clearLanguageChosen(storage?: (PreferenceStorage & { removeItem?(key: string): void }) | null): void {
  const store = storage ?? (safeStorage() as (PreferenceStorage & { removeItem?(key: string): void }) | null);
  try {
    store?.removeItem?.(LANGUAGE_CHOSEN_KEY);
  } catch {
    // Nothing to forget.
  }
}

/** The language the person picked on this device, or null when none was picked. */
export function readChosenLanguage(storage?: PreferenceStorage | null): SupportedLanguage | null {
  const store = storage ?? safeStorage();
  if (!store) return null;
  try {
    const raw = store.getItem(LANGUAGE_CHOSEN_KEY);
    return raw ? normalizeLanguage(raw) : null;
  } catch {
    return null;
  }
}

export interface EffectiveLanguageInputs {
  /** Picked on this device (sign-in picker, account menu). */
  chosenOnDevice?: string | null;
  /** The person's own saved language. */
  personal?: string | null;
  /** The organisation's default. */
  organisationDefault?: string | null;
  /** Languages the organisation offers; omitted means all of them. */
  enabled?: readonly string[] | null;
}

/**
 * The language in force: the person's own choice (this device, then their saved one) beats the
 * organisation default, which beats the shipped fallback. A language the organisation no longer
 * offers is skipped, never kept.
 */
export function resolveEffectiveLanguage(inputs: EffectiveLanguageInputs): SupportedLanguage {
  for (const candidate of [inputs.chosenOnDevice, inputs.personal, inputs.organisationDefault]) {
    if (!isSupportedLanguage(candidate)) continue;
    if (inputs.enabled && !inputs.enabled.includes(candidate)) continue;
    return candidate;
  }
  return DEFAULT_LANGUAGE;
}

function safeStorage(): PreferenceStorage | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    return null;
  }
}
