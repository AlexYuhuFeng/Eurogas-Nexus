import { useEffect, useState } from "react";
import { NotificationChannelsPanel } from "@/components/NotificationChannelsPanel";
import type {
  CredentialProviderDTO,
  RuntimeDbStatusDTO,
  RuntimeReleaseDTO,
  SourceSystemDTO,
} from "@/api/client";
import type { ReleaseCompatibility } from "@/app/releaseCompatibility";
import { CLIENT_BUILD_GIT_SHA, CLIENT_BUILD_GIT_REF, CLIENT_RELEASE_CHANNEL, CLIENT_DISPLAY_VERSION } from "@/app/releaseMetadata";
import {
  clearApiBaseUrl,
  configuredApiBaseUrl,
  configuredApiToken,
  configuredOperatorPrincipal,
  defaultApiBaseUrl,
  saveApiAuth,
  saveApiBaseUrl,
  testApiBaseUrl,
} from "@/api/client";
import {
  RUNTIME_DATA_AVAILABILITY_CAPTION_KEY,
  dataPlaneState,
  runtimeDataAvailability,
  runtimeDataAvailabilityLabelKey,
} from "@/app/model/dataPlaneStatus";
import { StatusBadge, Tabs, tabId } from "@/components/ui";
import { OrganisationDefaultsPanel, PersonalPreferencesPanel } from "@/components/PreferencesPanels";
import { PanelHelp } from "@/components/ui/PanelHelp";
import { PersonalApiKeysPanel } from "@/components/PersonalApiKeysPanel";
import { AiSettingsPanel } from "@/components/AiSettingsPanel";
import { JobWorkspaceDefaultsPanel, MyWorkspacePanel } from "@/components/WorkspaceSettings";
import { MarketAccessPanel } from "@/components/MarketAccessPanel";

type Translate = (key: string) => string;

/** The four Settings groups, by who owns what (UX R12). */
export const SETTINGS_GROUPS = ["personal", "workspace", "organisation", "connection"] as const;
export type SettingsGroup = (typeof SETTINGS_GROUPS)[number];
const SETTINGS_GROUP_KEY = "eurogas.settings.group";

/** The group last opened on this device: a convenience, never a setting. */
function readSettingsGroup(): SettingsGroup {
  try {
    const stored = window.localStorage.getItem(SETTINGS_GROUP_KEY);
    return (SETTINGS_GROUPS as readonly string[]).includes(stored ?? "") ? (stored as SettingsGroup) : "personal";
  } catch {
    return "personal";
  }
}

function writeSettingsGroup(group: SettingsGroup): void {
  try {
    window.localStorage.setItem(SETTINGS_GROUP_KEY, group);
  } catch {
    // Private window: the page opens on Personal next time.
  }
}

type ApiConnectionState =
  | { kind: "connected"; version: string; profile: string }
  | { kind: "failed"; error: string };

interface SettingsCenterProps {
  t: Translate;
  language: string;
  /** Authenticated principal whose preferences are being edited. */
  principalId: string | null;
  /** Platform administrators edit the organisation defaults; everyone else reads them. */
  canManageOrganisation: boolean;
  dataStatus: string;
  runtimeDb: RuntimeDbStatusDTO | null;
  runtimeRelease: RuntimeReleaseDTO | null;
  releaseCompatibility: ReleaseCompatibility | null;
  sources: SourceSystemDTO[];
  credentialProviders: CredentialProviderDTO[];
  counts: {
    nodes: number;
    edges: number;
    routes: number;
  };
  onOpenSources: () => void;
  onBackendBaseChanged: () => Promise<void>;
}

export function SettingsCenter({
  t,
  language,
  principalId,
  canManageOrganisation,
  dataStatus,
  runtimeDb,
  runtimeRelease,
  releaseCompatibility,
  sources,
  credentialProviders,
  counts,
  onOpenSources,
  onBackendBaseChanged,
}: SettingsCenterProps) {
  const [apiBaseUrl, setApiBaseUrl] = useState(() => configuredApiBaseUrl());
  const [apiToken, setApiToken] = useState(() => configuredApiToken());
  const [operatorPrincipal, setOperatorPrincipal] = useState(() => configuredOperatorPrincipal());
  const [authMessage, setAuthMessage] = useState<string | null>(null);
  const [apiConnectionState, setApiConnectionState] = useState<ApiConnectionState | null>(null);
  const [testingApi, setTestingApi] = useState(false);
  /**
   * The runtime store's own availability, as the workspace batch reported it - never a
   * statement that the readings inside that store are fresh or fit to decide on.
   */
  const runtimeAvailability = runtimeDataAvailability(dataStatus);
  const [group, setGroup] = useState<SettingsGroup>(() => readSettingsGroup());
  const chooseGroup = (next: SettingsGroup) => {
    setGroup(next);
    writeSettingsGroup(next);
  };

  useEffect(() => {
    setApiBaseUrl(configuredApiBaseUrl());
  }, [dataStatus]);


  const testAndApplyApiBase = async (value: string, useDefault = false) => {
    setTestingApi(true);
    setApiConnectionState(null);
    try {
      const health = await testApiBaseUrl(value);
      const normalized = useDefault ? clearApiBaseUrl() : saveApiBaseUrl(value);
      setApiBaseUrl(normalized);
      setApiConnectionState({ kind: "connected", version: health.version, profile: health.profile });
      await onBackendBaseChanged();
    } catch (error) {
      setApiConnectionState({ kind: "failed", error: String(error) });
    } finally {
      setTestingApi(false);
    }
  };

  const restoreDefaultApiBase = async () => {
    const fallback = defaultApiBaseUrl();
    setApiBaseUrl(fallback);
    await testAndApplyApiBase(fallback, true);
  };

  const panelId = "settings-group-panel";
  return (
    <div className="workspace-grid settings-page settings-preference-center" data-settings-group={group}>
      {/* The page header already names the page: its explanation is one fold, not a panel. */}
      <div className="span-3">
        <PanelHelp text={t("settings.subtitle")} label={t("panel.how_to_read")} />
      </div>

      {/* Four groups by who owns a setting (UX R12): a trader looking for units finds their own
          choices first, and deployment plumbing sits under Connection, behind Advanced. */}
      <div className="span-3 settings-group-tabs">
        <Tabs
          idPrefix="settings-group"
          label={t("settings.groups")}
          tabs={SETTINGS_GROUPS.map((id) => ({ id, label: t(`settings.group.${id}`) }))}
          activeId={group}
          panelId={panelId}
          onChange={chooseGroup}
        />
      </div>

      <div
        className="span-3 settings-group-panel"
        id={panelId}
        role="tabpanel"
        aria-labelledby={tabId("settings-group", group)}
      >
        {group === "personal" && <PersonalPreferencesPanel t={t} principalId={principalId} group="personal" />}

        {group === "workspace" && (
          <>
            {/* The start page and the pages in the workspace (owner, 2026-12-04), then the board and the strip. */}
            <MyWorkspacePanel t={t} />
            <PersonalPreferencesPanel t={t} principalId={principalId} group="workspace" />
          </>
        )}

        {group === "organisation" && (
          <>
            <OrganisationDefaultsPanel t={t} canManage={canManageOrganisation} principalId={principalId} />
            {canManageOrganisation && <JobWorkspaceDefaultsPanel t={t} />}
            <MarketAccessPanel t={t} />
            {canManageOrganisation && <AiSettingsPanel t={t} />}
            {canManageOrganisation && (
              <div className="workspace-panel">
                <NotificationChannelsPanel t={t} />
              </div>
            )}
            {canManageOrganisation && (
              <div className="workspace-panel settings-service-panel">
                {/* Supplier connections have one home, Admin → Data Sources (#26): no counts here. */}
                <h2>{t("settings.service_access")}</h2>
                <p className="panel-copy">{t("settings.service_access_moved")}</p>
                <button type="button" className="secondary-button" onClick={onOpenSources}>{t("settings.open_data_sources")}</button>
              </div>
            )}
          </>
        )}

        {group === "connection" && (
          <>
            <div className="workspace-panel settings-about-panel">
              <div className="panel-title-row">
                <div>
                  <h2>{t("release.about_title")}</h2>
                  <PanelHelp text={t("release.about_subtitle")} label={t("panel.how_to_read")} />
                </div>
                <span className={`status-badge status-${releaseCompatibility?.state === "compatible" ? "runtime" : "unavailable"}`}>
                  {t(releaseCompatibility?.messageKey ?? "release.compat_unknown")}
                </span>
              </div>
              <div className="kv-list settings-about-grid">
                <div><span>{t("release.product")}</span><strong>Eurogas Nexus</strong></div>
                <div><span>{t("release.client_version")}</span><strong>{CLIENT_DISPLAY_VERSION}</strong></div>
                <div><span>{t("release.channel")}</span><strong>{CLIENT_RELEASE_CHANNEL}</strong></div>
                <div><span>{t("release.client_build")}</span><strong>{CLIENT_BUILD_GIT_SHA ?? t("release.not_reported")}</strong></div>
                <div><span>{t("release.server_version")}</span><strong>{runtimeRelease?.application_version ?? t("release.not_reported")}</strong></div>
                <div><span>{t("release.api_contract")}</span><strong>{runtimeRelease?.api_contract_version ?? t("release.not_reported")}</strong></div>
                <div><span>{t("release.db_schema_revision")}</span><strong>{runtimeRelease?.database_schema_revision ?? t("release.not_reported")}</strong></div>
                <div><span>{t("release.update_status")}</span><strong>{t("release.update_disabled_managed")}</strong></div>
              </div>
              {CLIENT_BUILD_GIT_REF && (
                <p className="settings-backend-message" role="status">
                  {t("release.build_ref")}: {CLIENT_BUILD_GIT_REF}
                </p>
              )}
            </div>

            <div className="workspace-panel">
              <PersonalApiKeysPanel t={t} />
            </div>

            {/* A deployment usually fixes these (deploymentConfig): they wait behind one fold. */}
            <details className="settings-advanced" data-settings-advanced="">
              <summary>{t("settings.group.advanced")}</summary>
              <p className="panel-copy">{t("settings.group.advanced_help")}</p>
              <div className="workspace-panel settings-backend-panel">
                <div className="panel-title-row">
                  <div>
                    <h2>{t("settings.backend_api")}</h2>
                    <PanelHelp text={t("settings.backend_api_help")} label={t("panel.how_to_read")} />
                  </div>
                  <StatusBadge
                    variant="runtime-readiness-state"
                    status={dataPlaneState(dataStatus)}
                    title={t("data.runtime_detail")}
                  >
                    {t(runtimeDataAvailabilityLabelKey(runtimeAvailability))}
                  </StatusBadge>
                </div>
                <div className="settings-backend-form">
                  <label>
                    {t("settings.backend_api_url")}
                    <input
                      type="url"
                      value={apiBaseUrl}
                      spellCheck={false}
                      onChange={(event) => setApiBaseUrl(event.target.value)}
                      placeholder="https://nexus.example.com/api"
                    />
                  </label>
                  <button type="button" disabled={testingApi} onClick={() => void testAndApplyApiBase(apiBaseUrl)}>
                    {testingApi ? t("settings.backend_testing") : t("settings.backend_save_test")}
                  </button>
                  <button type="button" className="secondary-button" disabled={testingApi} onClick={() => void restoreDefaultApiBase()}>
                    {t("settings.backend_use_default")}
                  </button>
                </div>
                {apiConnectionState && (
                  <p className="settings-backend-message" role="status">
                    {apiConnectionState.kind === "connected"
                      ? `${t("settings.backend_connected")} ${apiConnectionState.version} / ${apiConnectionState.profile}`
                      : `${t("settings.backend_failed")}: ${apiConnectionState.error}`}
                  </p>
                )}
                <div className="settings-auth-form" aria-label={t("settings.auth_help")}>
                  <PanelHelp text={t("settings.auth_help")} label={t("panel.how_to_read")} />
                  <div className="settings-auth-grid">
                    <label className="settings-auth-field">
                      <span>{t("settings.api_token")}</span>
                      <input
                        type="password"
                        name="eurogas-api-token"
                        value={apiToken}
                        spellCheck={false}
                        autoComplete="new-password"
                        aria-label={t("settings.api_token")}
                        onChange={(event) => setApiToken(event.target.value)}
                        placeholder={t("settings.api_token_placeholder")}
                      />
                    </label>
                    <label className="settings-auth-field">
                      <span>{t("settings.operator_principal")}</span>
                      <input
                        name="eurogas-operator-principal"
                        value={operatorPrincipal}
                        spellCheck={false}
                        autoComplete="off"
                        aria-label={t("settings.operator_principal")}
                        onChange={(event) => setOperatorPrincipal(event.target.value)}
                        placeholder="operator-name"
                      />
                    </label>
                    <button
                      className="settings-auth-save"
                      type="button"
                      onClick={() => {
                        saveApiAuth(apiToken, operatorPrincipal);
                        setAuthMessage(t("settings.auth_saved"));
                      }}
                    >
                      {t("settings.auth_save")}
                    </button>
                  </div>
                  {authMessage && (
                    <p className="settings-backend-message" role="status">{authMessage}</p>
                  )}
                </div>
              </div>

              {/* Fixed guarantees and the reference size: plumbing, kept with the plumbing. */}
              <div className="workspace-panel settings-boundary-panel">
                <h2>{t("settings.backend_boundary")}</h2>
                <PanelHelp text={t("settings.boundary_copy")} label={t("panel.how_to_read")} />
                {/* Four constant guarantees: a one-line list, not four badges (#69). */}
                <p className="settings-guardrail-line muted">
                  {[t("settings.no_client_db_url"), t("settings.no_client_secret_storage"), t("settings.human_review"), t("settings.decision_support_only")].join(" · ")}
                </p>
                {/* What this deployment's network reference holds; one line, not a card of its own. */}
                <p className="settings-reference-counts">
                  {t("map.nodes")} <strong>{counts.nodes}</strong> · {t("map.edges")} <strong>{counts.edges}</strong> · {t("map.routes")} <strong>{counts.routes}</strong>
                </p>
              </div>
            </details>

          </>
        )}
      </div>
    </div>
  );
}
