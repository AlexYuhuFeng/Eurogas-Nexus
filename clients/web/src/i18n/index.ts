import i18n from "i18next";
import { initReactI18next } from "react-i18next";
import en from "./en.json";
import { markLanguageChosen, normalizeLanguage, readStoredLanguage, storeLanguage } from "./language";

const ZH_OVERRIDES = {
  "app.subtitle": "欧洲天然气智能与决策支持工作台",
  "nav.orders": "市场定位",
  "settings.chinese": "中文",
} as const;

const resources = {
  en: {
    translation: {
      ...en,
      // Contract words live in en.json/zh.json only (the desk's language, owner 2026-11-19).
      "app.subtitle": "European gas intelligence and decision-support workspace",
      "nav.orders": "Market Positioning",
      "settings.chinese": "中文",
    },
  },
};

let zhBundlePromise: Promise<void> | null = null;

async function loadZhBundle(): Promise<void> {
  if (i18n.hasResourceBundle("zh-CN", "translation")) return;
  if (!zhBundlePromise) {
    zhBundlePromise = import("./zh.json")
      .then((module) => {
        i18n.addResourceBundle(
          "zh-CN",
          "translation",
          {
            ...module.default,
            ...ZH_OVERRIDES,
          },
          true,
          true,
        );
      })
      .catch((error) => {
        // Clear memoized promise on transient chunk-fetch failure so a retry can succeed.
        zhBundlePromise = null;
        throw error;
      });
  }
  await zhBundlePromise;
}

/**
 * Ensure the translation bundle for `language` is loaded before switching into it,
 * avoiding missing-key flicker while keeping non-default locale payloads off the initial chunk.
 */
export async function ensureLanguageLoaded(language: string): Promise<void> {
  if (normalizeLanguage(language) === "zh-CN") {
    await loadZhBundle();
  }
}

function syncDocumentLanguage(language: string) {
  if (typeof document !== "undefined") {
    document.documentElement.lang = language;
  }
}

i18n.use(initReactI18next).init({
  resources,
  // The stored preference wins; English remains the shipped-complete fallback.
  // Before this, every reload reset the interface to English even after the user
  // picked Mandarin in settings.
  lng: readStoredLanguage(),
  fallbackLng: "en",
  interpolation: { escapeValue: false },
});

syncDocumentLanguage(i18n.language);
i18n.on("languageChanged", syncDocumentLanguage);

if (readStoredLanguage() === "zh-CN") {
  void loadZhBundle()
    .then(() => (i18n.language === "zh-CN" ? i18n.changeLanguage("zh-CN") : undefined))
    .catch(() => undefined);
}

/**
 * The single way a surface switches language: persist the choice, then apply it.
 * Callers must not call `i18n.changeLanguage` directly, or the choice dies on the
 * next load.
 */
export async function changeAppLanguage(language: string, options: { explicit?: boolean } = {}): Promise<void> {
  const normalized = storeLanguage(language);
  // A person's pick is remembered as theirs; an applied default is not (see LANGUAGE_CHOSEN_KEY).
  if (options.explicit !== false) markLanguageChosen(normalized);
  const hadBundle = i18n.hasResourceBundle(normalized, "translation");
  await ensureLanguageLoaded(normalized);
  if (i18n.language !== normalized || !hadBundle) await i18n.changeLanguage(normalized);
}

export default i18n;
