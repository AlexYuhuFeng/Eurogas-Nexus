import { api, hasCsrfToken, type PreferenceKey, type PreferencesDTO } from "@/api/client";
import { changeAppLanguage } from "@/i18n";
import { readChosenLanguage } from "@/i18n/language";
import { useThemeStore, type ThemeMode } from "@/stores/theme";
import {
  normalizeMarketViewPreference,
  writeMarketViewPreference,
} from "@/app/context/viewPreference";
import { resolveSignInPreferences } from "./preferenceResolution";
import { applyPnlColorConvention, isPnlColorConvention } from "@/app/model/pnlColor";
import { applyDensity, DENSITY_STORAGE_KEY, isDensity, readStoredDensity } from "@/app/model/density";
import { useDensityStore } from "@/stores/density";
import { TIME_ZONE_STORAGE_KEY, useTimePreferenceStore } from "@/stores/timePreference";
import { isTimeZonePreference } from "@/app/time/timeFormat";
import { useDisplayPreferenceStore } from "@/stores/displayPreference";
import { useApiStore } from "@/stores/api";
import { useHintsSeenStore } from "@/stores/hintsSeen";
import { useScreenLayoutStore } from "@/stores/screenLayouts";
import { applyStripPreferences, setLocalHidden } from "./stripPreferences";

/**
 * Personal preferences live on the server per principal (`/api/me/preferences`), so a
 * trader's language, theme and landing views follow them from the web client to the
 * desktop client and between offices. The browser keeps a local copy so the interface
 * starts in the right state before the server answers and keeps working offline; the
 * server copy wins once it arrives.
 *
 * Organisation defaults (set by a platform administrator) apply wherever the user has
 * not chosen. None of this changes what a person may see.
 */

export const BOARD_LAYOUT_STORAGE_KEY = "eurogas.market.board_view";
export const PNL_COLORS_STORAGE_KEY = "eurogas.pnl_colors";

/** Apply the stored P&L colour convention before the server answers (called at start-up). */
export function applyStoredPnlColors(): void {
  try {
    applyPnlColorConvention(window.localStorage.getItem(PNL_COLORS_STORAGE_KEY) ?? "green_up");
  } catch {
    applyPnlColorConvention("green_up");
  }
}

/** Apply the stored row density before the server answers (called at start-up). */
export function applyStoredDensity(): void {
  applyDensity(readStoredDensity());
}

export function writeLocalPnlColors(convention: string): void {
  try {
    window.localStorage.setItem(PNL_COLORS_STORAGE_KEY, convention);
  } catch {
    // The server copy still holds it.
  }
  applyPnlColorConvention(convention);
}
export const PREFERENCES_APPLIED_EVENT = "eurogas:preferences-applied";

export function readBoardLayout(): "board" | "ladder" {
  try {
    return window.localStorage.getItem(BOARD_LAYOUT_STORAGE_KEY) === "ladder" ? "ladder" : "board";
  } catch {
    return "board";
  }
}

function writeBoardLayout(layout: string): void {
  try {
    window.localStorage.setItem(BOARD_LAYOUT_STORAGE_KEY, layout === "ladder" ? "ladder" : "board");
  } catch {
    // Storage may be unavailable (private window); the server copy still holds it.
  }
}

/** Apply the effective preferences to the local stores the interface reads. */
export async function applyEffectivePreferences(
  effective: PreferencesDTO["effective"],
  principalId: string | null,
): Promise<void> {
  // The effective language is applied, not "chosen": only a person's own pick is remembered as one.
  await changeAppLanguage(effective.language, { explicit: false });
  useThemeStore.getState().setMode(effective.theme as ThemeMode);
  writeMarketViewPreference(principalId, normalizeMarketViewPreference(effective.market_view));
  writeBoardLayout(effective.market_board_layout);
  writeLocalPnlColors(effective.pnl_colors);
  useDensityStore.getState().setDensity(effective.density ?? "compact");
  if (isTimeZonePreference(effective.time_zone)) useTimePreferenceStore.getState().setPreference(effective.time_zone);
  useDisplayPreferenceStore.getState().setDisplayPreference({
    reportingCurrency: effective.reporting_currency,
    energyUnit: effective.energy_unit as never,
  });
  applyStripPreferences(effective);
  useHintsSeenStore.getState().apply(effective.hints_seen);
  window.dispatchEvent(new Event(PREFERENCES_APPLIED_EVENT));
}

/** Keys the user chose explicitly on this device (sign-in language picker, theme menu, …). */
function locallyChosen(principalId: string): Partial<Record<PreferenceKey, string>> {
  const chosen: Partial<Record<PreferenceKey, string>> = {};
  try {
    const language = readChosenLanguage(window.localStorage);
    if (language) chosen.language = language;
    const theme = window.localStorage.getItem("theme");
    if (theme === "system" || theme === "light" || theme === "dark") chosen.theme = theme;
    const layout = window.localStorage.getItem(BOARD_LAYOUT_STORAGE_KEY);
    if (layout === "board" || layout === "ladder") chosen.market_board_layout = layout;
    const pnl = window.localStorage.getItem(PNL_COLORS_STORAGE_KEY);
    if (isPnlColorConvention(pnl)) chosen.pnl_colors = pnl;
    const density = window.localStorage.getItem(DENSITY_STORAGE_KEY);
    if (isDensity(density)) chosen.density = density;
    const zone = window.localStorage.getItem(TIME_ZONE_STORAGE_KEY);
    if (isTimeZonePreference(zone)) chosen.time_zone = zone;
  } catch {
    // Storage unavailable: nothing was chosen on this device.
  }
  // The local market view only mirrors the server's (applyEffectivePreferences writes it), so it
  // is never an explicit choice made on this device (decision D1).
  return chosen;
}

export interface LoadRemotePreferencesOptions {
  /**
   * Whether the caller holds a CSRF token / writable session. Provisional sign-in before `/api/me`
   * returns `csrf_token` may read preferences, but must not issue `PUT /api/me/preferences`.
   */
  canWrite?: boolean;
}

/** Whether the person a read was made for is still the one signed in. */
function stillSignedIn(principalId: string): boolean {
  return useApiStore.getState().currentUser?.principal_id === principalId;
}

/** Load and apply once per signed-in principal; a failed read keeps the local copy. */
export async function loadRemotePreferences(
  principalId: string,
  { canWrite = true }: LoadRemotePreferencesOptions = {},
): Promise<PreferencesDTO | null> {
  try {
    const response = await api.myPreferences();
    // A read that finishes after another person signed in is not theirs: nothing of it is applied
    // (language, theme, the arrangements), whoever it was for.
    if (!stillSignedIn(principalId)) return null;
    const { effective, seed } = resolveSignInPreferences(response.data, locallyChosen(principalId));
    await applyEffectivePreferences(effective, principalId);
    if (!stillSignedIn(principalId)) return null;
    // The panel arrangements follow the person: the server's copy wins, a change this device
    // never managed to send is sent again (a failed read never reaches here).
    useScreenLayoutStore.getState().hydrate(principalId, response.data.personal?.screen_layouts ?? {});
    if (canWrite && Object.keys(seed).length > 0) void api.saveMyPreferences(seed).catch(() => undefined);
    return response.data;
  } catch {
    return null;
  }
}

/**
 * Re-read what applies to this person and put it on screen: used after an organisation default
 * changes, so the running interface follows it unless the person has a choice of their own.
 */
export async function refreshEffectivePreferences(principalId: string | null): Promise<void> {
  try {
    const response = await api.myPreferences();
    // The server's effective values already put a saved personal choice above the organisation
    // default; only a language picked on this device but not yet saved needs the local copy.
    const language = readChosenLanguage(typeof window === "undefined" ? null : window.localStorage);
    const { effective } = resolveSignInPreferences(response.data, language ? { language } : {});
    await applyEffectivePreferences(effective, principalId);
  } catch {
    // The saved default is on the server; the next sign-in applies it.
  }
}

/**
 * Record a personal choice on the server. The local change has already been applied by
 * the caller; a failed save leaves it local for this browser, which is the old behaviour.
 */
export function saveRemotePreference(key: PreferenceKey, value: string | null): void {
  if (!hasCsrfToken()) return;
  void api.saveMyPreferences({ [key]: value }).catch(() => undefined);
}

export function writeLocalBoardLayout(layout: "board" | "ladder"): void {
  writeBoardLayout(layout);
  saveRemotePreference("market_board_layout", layout);
}

/** Hide strip items for this person (stored with their preferences; the alerts are untouched). */
export function saveStripHidden(hidden: readonly string[]): void {
  saveRemotePreference("strip_hidden", setLocalHidden(hidden) || null);
}
