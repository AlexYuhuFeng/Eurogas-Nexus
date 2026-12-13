import { useEffect, useState } from "react";

import { api, type OrganisationSettingsDTO, type PreferenceKey, type PreferencesDTO } from "@/api/client";
import { LOCALES } from "@/i18n/locales";
import { applyEffectivePreferences, refreshEffectivePreferences } from "@/app/preferences/remotePreferences";
import { clearLanguageChosen, markLanguageChosen } from "@/i18n/language";
import { FOCUS_HUB_CHOICES, MAX_FOCUS_HUBS, STRIP_BUILT_IN, STRIP_CHOICES } from "@/app/preferences/stripPreferences";
import { PanelHelp } from "@/components/ui/PanelHelp";
import { Button } from "@/components/ui/Button";
import { useTranslation } from "react-i18next";
import { useHintsSeenStore } from "@/stores/hintsSeen";
import { formatInstant, TIME_ZONE_PREFERENCES } from "@/app/time/timeFormat";
import { ENERGY_UNITS, REPORTING_CURRENCIES } from "@/app/time/valueFormat";

type Translate = (key: string, options?: Record<string, unknown>) => string;

/** Keys chosen from a closed list (the focus hubs and the hide list are edited differently). */
type ChoiceKey = Exclude<PreferenceKey, "strip_focus_hubs" | "strip_hidden" | "hints_seen">;

const stripChoices = (key: keyof typeof STRIP_CHOICES, labelKey: string) =>
  STRIP_CHOICES[key].map((value) => ({ value, labelKey, labelValue: value }));

const CHOICES: Record<ChoiceKey, { value: string; labelKey?: string; label?: string; labelValue?: string }[]> = {
  language: LOCALES.map((locale) => ({ value: locale.code, label: locale.nativeName })),
  theme: [
    { value: "system", labelKey: "theme.system" },
    { value: "light", labelKey: "theme.light" },
    { value: "dark", labelKey: "theme.dark" },
  ],
  // Not offered in the panel (the market always opens on Board); the server's vocabulary still
  // carries the retired `overview`, which the client reads as Board (viewPreference.ts).
  market_view: [
    { value: "board", labelKey: "nav.area.opportunities" },
    { value: "curves", labelKey: "market.view.numeric" },
    { value: "network", labelKey: "market.view.map" },
  ],
  market_board_layout: [
    { value: "board", labelKey: "preferences.layout_board" },
    { value: "ladder", labelKey: "preferences.layout_ladder" },
  ],
  pnl_colors: [
    { value: "green_up", labelKey: "preferences.pnl_green_up" },
    { value: "red_up", labelKey: "preferences.pnl_red_up" },
    { value: "blue_orange", labelKey: "preferences.pnl_blue_orange" },
  ],
  density: [
    { value: "comfortable", labelKey: "preferences.density.comfortable" },
    { value: "compact", labelKey: "preferences.density.compact" },
  ],
  time_zone: [
    { value: "device", labelKey: "preferences.time_zone.device" },
    { value: "utc", labelKey: "preferences.time_zone.utc" },
    { value: "market", labelKey: "preferences.time_zone.market" },
  ],
  reporting_currency: REPORTING_CURRENCIES.map((code) => ({ value: code, label: code })),
  // Unit symbols are written the same in every language; only the therm is a word.
  energy_unit: ENERGY_UNITS.map((unit) => (unit === "th" ? { value: unit, labelKey: "preferences.energy_unit.th" } : { value: unit, label: unit })),
  strip_outage_gwh_d: stripChoices("strip_outage_gwh_d", "strip.pref.gwh_value"),
  strip_outage_share_pct: stripChoices("strip_outage_share_pct", "strip.pref.pct_value"),
  strip_price_move_pct: stripChoices("strip_price_move_pct", "strip.pref.pct_value"),
  strip_quiet_line: [
    { value: "on", labelKey: "strip.pref.quiet_on" },
    { value: "off", labelKey: "strip.pref.quiet_off" },
  ],
};

const LABEL_KEYS: Record<ChoiceKey, string> = {
  language: "settings.language",
  theme: "settings.appearance",
  market_view: "settings.market_default_view",
  market_board_layout: "preferences.board_layout",
  pnl_colors: "preferences.pnl_colors",
  density: "preferences.density",
  time_zone: "preferences.time_zone",
  reporting_currency: "preferences.reporting_currency",
  energy_unit: "preferences.energy_unit",
  strip_outage_gwh_d: "strip.pref.outage_gwh_d",
  strip_outage_share_pct: "strip.pref.outage_share_pct",
  strip_price_move_pct: "strip.pref.price_move_pct",
  strip_quiet_line: "strip.pref.quiet_line",
};

/** How the product looks and reads for this person: appearance, language, time, P&L colours. */
const GENERAL_KEYS: ChoiceKey[] = ["language", "theme", "density", "pnl_colors", "time_zone"];
/** Currency and units (design basis G2): the secondary value beside native figures, never the price itself. */
const DISPLAY_KEYS: ChoiceKey[] = ["reporting_currency", "energy_unit"];
/**
 * How the board is laid out. The desk always opens on the board (web client design), so the old
 * "default market view" is no longer offered (review item 14); a stored value is still cleared by
 * the group's reset.
 */
const LANDING_KEYS: ChoiceKey[] = ["market_board_layout"];
/** The situational strip's thresholds (role-first redesign §5.2), grouped under their own heading. */
const STRIP_KEYS: ChoiceKey[] = ["strip_outage_gwh_d", "strip_outage_share_pct", "strip_price_move_pct", "strip_quiet_line"];
const KEYS: ChoiceKey[] = [...GENERAL_KEYS, ...DISPLAY_KEYS, ...LANDING_KEYS, ...STRIP_KEYS];

/**
 * Settings groups by who owns a setting and what it is about (UX R12): Personal is how the
 * product looks and reads for this person; Workspace is how their desk opens and what the strip
 * watches. Both are the person's own, stored per principal; each can go back to the
 * organisation default in one step.
 */
export type PreferenceGroup = "personal" | "workspace";

export const PREFERENCE_GROUP_KEYS: Record<PreferenceGroup, ChoiceKey[]> = {
  personal: [...GENERAL_KEYS, ...DISPLAY_KEYS],
  workspace: [...LANDING_KEYS, ...STRIP_KEYS],
};

/** Every key a group's "Reset to organisation default" clears, the hand-edited ones included. */
export function resetKeys(group: PreferenceGroup): PreferenceKey[] {
  return group === "workspace" ? [...PREFERENCE_GROUP_KEYS.workspace, "market_view", "strip_focus_hubs"] : [...PREFERENCE_GROUP_KEYS.personal];
}

/** Mirrors BUILT_IN_DEFAULTS in domain/settings/preferences.py. */
const BUILT_IN: Record<ChoiceKey, string> = {
  language: "en",
  theme: "system",
  // The server's built-in default is still the retired "overview", read as Board.
  market_view: "board",
  market_board_layout: "board",
  pnl_colors: "green_up",
  density: "compact",
  time_zone: "device",
  reporting_currency: "EUR",
  energy_unit: "MWh",
  strip_outage_gwh_d: STRIP_BUILT_IN.strip_outage_gwh_d,
  strip_outage_share_pct: STRIP_BUILT_IN.strip_outage_share_pct,
  strip_price_move_pct: STRIP_BUILT_IN.strip_price_move_pct,
  strip_quiet_line: STRIP_BUILT_IN.strip_quiet_line,
};

/**
 * What "Use organisation default (X)" names: the organisation's value, else the product's
 * built-in default; never the reader's own effective value (review round 3, B13).
 */
export function organisationDefaultValue(key: ChoiceKey, organisationDefaults: Partial<Record<PreferenceKey, string | null>>): string {
  return organisationDefaults[key] ?? BUILT_IN[key];
}

function optionLabel(t: Translate, choice: { value: string; labelKey?: string; label?: string; labelValue?: string }): string {
  if (choice.label) return choice.label;
  return t(choice.labelKey ?? choice.value, choice.labelValue !== undefined ? { value: choice.labelValue } : undefined);
}

function choiceLabel(t: Translate, key: ChoiceKey, value: string | undefined): string {
  const choice = CHOICES[key].find((item) => item.value === value);
  if (!choice) return t("preferences.built_in");
  return optionLabel(t, choice);
}

/** The same instant in the three zones, so the choice is concrete ("00:57 CET / 23:57 UTC"). */
function TimeZonePreview({ t }: { t: Translate }) {
  const { i18n } = useTranslation();
  const now = Date.now();
  // A device on UTC or CET reads the same time twice: each distinct time is shown once.
  const shown = TIME_ZONE_PREFERENCES.map((preference) => ({
    preference,
    text: formatInstant(now, { language: i18n.language, preference, nowMs: now })?.text ?? "",
  })).filter((item, index, all) => item.text !== "" && all.findIndex((other) => other.text === item.text) === index);
  return (
    <p className="settings-preference-hint" data-time-zone-preview="">
      {t("preferences.time_zone.preview")}{" "}
      {shown.map((item, index) => (
        <span key={item.preference}>
          {index > 0 ? " · " : ""}
          <strong>{item.text}</strong>
        </span>
      ))}
    </p>
  );
}

/** The person's focus hubs: a set of toggles; none chosen means "the hubs of my book". */
function FocusHubsField({
  t,
  value,
  fallback,
  onChange,
}: {
  t: Translate;
  value: string | undefined;
  fallback: string;
  onChange: (next: string | null) => void;
}) {
  const chosen = (value ?? "").split(",").filter(Boolean);
  const toggle = (hub: string) => {
    const next = chosen.includes(hub) ? chosen.filter((item) => item !== hub) : [...chosen, hub];
    onChange(next.length ? next.join(",") : null);
  };
  return (
    <fieldset className="settings-focus-hubs" data-preference="strip_focus_hubs">
      <legend>{t("strip.pref.focus_hubs")}</legend>
      <div className="settings-focus-hub-set">
        {FOCUS_HUB_CHOICES.map((hub) => {
          const on = chosen.includes(hub);
          return (
            <button
              key={hub}
              type="button"
              className={on ? "settings-hub-toggle is-on" : "settings-hub-toggle"}
              aria-pressed={on}
              disabled={!on && chosen.length >= MAX_FOCUS_HUBS}
              onClick={() => toggle(hub)}
            >
              {hub}
            </button>
          );
        })}
      </div>
      <small className="muted">
        {chosen.length
          ? t("strip.pref.focus_hubs_chosen")
          : t("strip.pref.focus_hubs_auto", { value: fallback || t("strip.pref.focus_hubs_book") })}
      </small>
    </fieldset>
  );
}

interface PersonalPreferencesPanelProps {
  t: Translate;
  principalId: string | null;
  /** Which of the person's groups this panel edits (UX R12); Personal by default. */
  group?: PreferenceGroup;
}

/**
 * The user's own choices, stored on the server per person. Each row shows what the
 * organisation default is, so "Use organisation default" is an informed choice.
 */
export function PersonalPreferencesPanel({ t, principalId, group = "personal" }: PersonalPreferencesPanelProps) {
  const [state, setState] = useState<PreferencesDTO | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    api
      .myPreferences()
      .then((response) => live && setState(response.data))
      .catch(() => live && setError(t("preferences.unavailable")));
    return () => {
      live = false;
    };
  }, [t]);

  const groupKeys = PREFERENCE_GROUP_KEYS[group];
  const cleared = resetKeys(group);
  const anyPersonal = Boolean(state && cleared.some((key) => state.personal[key] !== undefined && state.personal[key] !== null));

  const savePatch = async (patch: Partial<Record<PreferenceKey, string | null>>) => {
    try {
      const response = await api.saveMyPreferences(patch);
      setState(response.data);
      setError(null);
      // A picked language is this person's own choice on this device; resetting hands it back
      // to the organisation default.
      if (typeof patch.language === "string") markLanguageChosen(patch.language);
      else if (patch.language === null) clearLanguageChosen();
      await applyEffectivePreferences(response.data.effective, principalId);
    } catch {
      setError(t("preferences.save_failed"));
    }
  };
  const save = (key: PreferenceKey, value: string | null) => savePatch({ [key]: value });

  const titleId = `settings-${group}-title`;
  return (
    <section
      className={`workspace-panel settings-panel settings-${group}-panel`}
      aria-labelledby={titleId}
      data-preference-group={group}
    >
      <div className="settings-group-head">
        <h2 id={titleId}>{t(group === "personal" ? "preferences.personal_title" : "settings.group.workspace_title")}</h2>
        <Button
          data-reset-group={group}
          disabled={!anyPersonal}
          onClick={() => void savePatch(Object.fromEntries(cleared.map((key) => [key, null])))}
        >
          {t("settings.group.reset")}
        </Button>
      </div>
      <PanelHelp text={t(group === "personal" ? "preferences.personal_help" : "settings.group.workspace_help")} label={t("panel.how_to_read")} />
      {error && <p className="settings-backend-message" role="alert">{error}</p>}
      {state &&
        groupKeys.map((key) => {
          const personal = state.personal[key];
          const options = key === "language"
            ? CHOICES.language.filter((item) => state.effective.enabled_languages.includes(item.value))
            : CHOICES[key];
          return (
            <div key={key} className="settings-preference-group">
              {key === DISPLAY_KEYS[0] && (
                <h3 className="settings-subheading" id="settings-display-title">{t("preferences.display_title")}</h3>
              )}
              {key === DISPLAY_KEYS[0] && <p className="panel-copy">{t("preferences.display_hint")}</p>}
              {key === STRIP_KEYS[0] && (
                <h3 className="settings-subheading" id="settings-strip-title">{t("strip.pref.title")}</h3>
              )}
              {key === STRIP_KEYS[0] && <p className="panel-copy">{t("strip.pref.help")}</p>}
              <label className="settings-preference-row" data-preference={key}>
                <span>{t(LABEL_KEYS[key])}</span>
                <select
                  value={personal ?? ""}
                  onChange={(event) => void save(key, event.target.value === "" ? null : event.target.value)}
                >
                  <option value="">
                    {t("preferences.use_default", {
                      value: choiceLabel(t, key, organisationDefaultValue(key, state.organisation_defaults)),
                    })}
                  </option>
                  {options.map((choice) => (
                    <option key={choice.value} value={choice.value}>
                      {optionLabel(t, choice)}
                    </option>
                  ))}
                </select>
              </label>
              {key === "time_zone" && <TimeZonePreview t={t} />}
            </div>
          );
        })}
      {state && group === "workspace" && (
        <FocusHubsField
          t={t}
          value={state.personal.strip_focus_hubs}
          fallback={state.organisation_defaults.strip_focus_hubs ?? ""}
          onChange={(next) => void save("strip_focus_hubs", next)}
        />
      )}
      {group === "personal" && (
        <p className="settings-preference-row" data-preference="hints_seen">
          <span>{t("hints.title")}</span>
          <Button onClick={() => useHintsSeenStore.getState().replay()}>{t("hints.replay")}</Button>
        </p>
      )}
      <small className="muted">{t("preferences.follows_you")}</small>
    </section>
  );
}

interface OrganisationDefaultsPanelProps {
  t: Translate;
  canManage: boolean;
  principalId?: string | null;
}

/** Organisation-wide defaults: editable by platform administrators, visible to everyone. */
export function OrganisationDefaultsPanel({ t, canManage, principalId = null }: OrganisationDefaultsPanelProps) {
  const [settings, setSettings] = useState<OrganisationSettingsDTO | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    api
      .organisationSettings()
      .then((response) => live && setSettings(response.data))
      .catch(() => live && setMessage(t("preferences.unavailable")));
    return () => {
      live = false;
    };
  }, [t]);

  const save = async (patch: OrganisationSettingsDTO) => {
    try {
      const response = await api.saveOrganisationSettings(patch);
      setSettings(response.data);
      setMessage(t("preferences.organisation_saved"));
      // The running interface follows the new default (language, units, theme) unless this
      // person has chosen their own.
      await refreshEffectivePreferences(principalId);
    } catch {
      setMessage(t("preferences.save_failed"));
    }
  };

  const enabled = settings?.enabled_languages ?? LOCALES.map((locale) => locale.code);

  return (
    <section className="workspace-panel settings-panel settings-organisation-panel" aria-labelledby="settings-organisation-title">
      <h2 id="settings-organisation-title">{t("preferences.organisation_title")}</h2>
      <p className="panel-copy">
        {t(canManage ? "preferences.organisation_help_admin" : "preferences.organisation_help_readonly")}
      </p>
      {settings &&
        KEYS.map((key) => (
          <label key={key} className="settings-preference-row">
            <span>{t(LABEL_KEYS[key])}</span>
            {canManage ? (
              <select value={settings[key] ?? ""} onChange={(event) => void save({ [key]: event.target.value })}>
                {!settings[key] && (
                  <option value="">
                    {choiceLabel(t, key, BUILT_IN[key])} · {t("preferences.built_in")}
                  </option>
                )}
                {CHOICES[key]
                  .filter((choice) => key !== "language" || enabled.includes(choice.value))
                  .map((choice) => (
                    <option key={choice.value} value={choice.value}>
                      {optionLabel(t, choice)}
                    </option>
                  ))}
              </select>
            ) : (
              <strong>
                {choiceLabel(t, key, settings[key] ?? BUILT_IN[key])}
                {!settings[key] && <small className="muted"> · {t("preferences.built_in")}</small>}
              </strong>
            )}
          </label>
        ))}
      {settings && canManage && (
        <fieldset className="settings-language-set">
          <legend>{t("preferences.enabled_languages")}</legend>
          {LOCALES.map((locale) => (
            <label key={locale.code} className="settings-checkbox">
              <input
                type="checkbox"
                checked={enabled.includes(locale.code)}
                disabled={enabled.length === 1 && enabled.includes(locale.code)}
                onChange={(event) => {
                  const next = event.target.checked
                    ? [...enabled, locale.code]
                    : enabled.filter((code) => code !== locale.code);
                  const language = settings.language && next.includes(settings.language) ? settings.language : next[0];
                  void save({ enabled_languages: next, language });
                }}
              />
              {locale.nativeName}
            </label>
          ))}
        </fieldset>
      )}
      {message && <p className="settings-backend-message" role="status">{message}</p>}
    </section>
  );
}
