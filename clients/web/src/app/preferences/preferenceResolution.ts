import type { PreferenceKey, PreferencesDTO } from "@/api/client";
import { resolveEffectiveLanguage } from "../../i18n/language.ts";

export const PREFERENCE_KEYS: PreferenceKey[] = [
  "language",
  "theme",
  "market_view",
  "market_board_layout",
  "pnl_colors",
  "density",
  "time_zone",
];

/**
 * What takes effect after sign-in, per setting: an explicit choice made on this device
 * (the sign-in language picker, the account menu) wins on this device and is saved as the
 * personal value, so a device with no choice of its own starts from it; a device with no
 * choice takes the personal value, else the organisation default. A language the
 * organisation no longer offers is not kept.
 */
export function resolveSignInPreferences(
  server: PreferencesDTO,
  local: Partial<Record<PreferenceKey, string>>,
): { effective: PreferencesDTO["effective"]; seed: Partial<Record<PreferenceKey, string>> } {
  const effective = { ...server.effective };
  const seed: Partial<Record<PreferenceKey, string>> = {};
  for (const key of PREFERENCE_KEYS) {
    const mine = local[key];
    if (key === "language") {
      // Device choice > saved personal > organisation default > fallback.
      effective.language = resolveEffectiveLanguage({
        chosenOnDevice: mine,
        personal: server.personal.language,
        organisationDefault: server.organisation_defaults.language ?? server.effective.language,
        enabled: server.effective.enabled_languages,
      });
      if (mine && effective.language === mine && server.personal.language !== mine) seed.language = mine;
      continue;
    }
    if (!mine) continue;
    effective[key] = mine;
    if (server.personal[key] !== mine) seed[key] = mine;
  }
  return { effective, seed };
}

