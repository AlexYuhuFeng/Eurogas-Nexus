import { tabLabels } from "@/components/ui/tabLabels";
import { sourceSystemLabel } from "@/app/model/enumLabels";
import { type FormEventHandler, useEffect, useRef, useState } from "react";
import type { SourceRunOutcome, SourceRunReadiness } from "@/app/model/sourceRunModel";
import { inspectorSubjectFor } from "@/app/model/inspectorDetail";
import type { SourceRegistryReadSurface } from "@/app/model/sourceRegistryRead";
import { useInspectorStore } from "@/stores/inspector";
import { useApiStore } from "@/stores/api";
import { WeatherForecastEvidence } from "@/components/WeatherForecastEvidence";
import { DemoCatchUpLine, PublicSourceApprovals } from "@/components/PublicSourceApprovals";
import { TariffBookPanel } from "@/components/TariffBookPanel";
import { WatchedPublicationsPanel } from "@/components/WatchedPublicationsPanel";
import { CapacityCostPanel } from "@/components/CapacityCostPanel";
import { TariffPublicationsPanel } from "@/components/TariffPublicationsPanel";
import { ReferenceNetworkCatalogue } from "@/components/ReferenceNetworkCatalogue";
import { NativeCapacityContextPanel } from "@/components/NativeCapacityContextPanel";
import { CapacityContractBook } from "@/components/CapacityContractBook";
import { LngTariffRegisterPanel } from "@/components/LngTariffRegisterPanel";
import { TariffEntryPanel } from "@/components/TariffEntryPanel";
import {
  EvidenceBlock,
  MetricStrip,
  PanelHeader,
  StatusBadge,
  WorkspaceTabs,
} from "@/components/ui";
import type {
  CapacityObsDTO,
  CredentialProviderDTO,
  FlowObsDTO,
  LngObsDTO,
  SourceCategoryPostureDTO,
  SourceSystemDTO,
  StorageObsDTO,
  TsoTariffDTO,
} from "@/api/client";
import { useUrlView } from "@/app/navigation/useUrlView";
import { useShellLayout } from "@/app/shell/useShellLayout";
import { CONNECTOR_GROUPS, groupConnectors } from "@/app/model/connectorCatalogModel";
import { formatRecordCount as recordCount } from "@/app/model/recordCount";
import { formatMeasure } from "@/app/time/valueFormat";
import { withoutInternalReferences } from "@/app/model/internalReferences";
import { Icon } from "@/components/ui/Icon";

interface SourceStats {
  total: number;
  active: number;
  issues: number;
  /** null when any source's count is unknown. */
  records: number | null;
  missingCredentials: number;
}


type SourceViewId = "attention" | "catalog" | "access" | "infrastructure";

const SOURCE_VIEWS: SourceViewId[] = ["attention", "catalog", "access", "infrastructure"];

interface SourceCenterProps {
  /** Test sources (`*_Sim`) hidden from the list and counts unless shown on request (#22). */
  testSourceCount?: number;
  showTestSources?: boolean;
  onShowTestSourcesChange?: (show: boolean) => void;
  t: (key: string, options?: Record<string, unknown>) => string;
  sources: SourceSystemDTO[];
  sourceCategories: string[];
  sourceCategory: string;
  sourceCategoryCounts: Map<string, number>;
  sourceStats: SourceStats;
  sourcePostureRows: SourceCategoryPostureDTO[];
  filteredSources: SourceSystemDTO[];
  selectedSource: SourceSystemDTO | null;
  selectedCredentialProvider: CredentialProviderDTO | undefined;
  credentialProviders: CredentialProviderDTO[];
  credentialProvider: string;
  credentialLabel: string;
  credentialValue: string;
  credentialMessage: string | null;
  credentialConnection: {
    providerId: string;
    ok: boolean;
    errorCode: string | null;
    products: Array<{ product: string; ok: boolean; record_count: number; bounded_partial: boolean }>;
  } | null;
  /** Whether the active credential is operator-managed outside the store (env/file). */
  credentialEntryReadonly: boolean;
  flows: FlowObsDTO[];
  capacity: CapacityObsDTO[];
  storage: StorageObsDTO[];
  lng: LngObsDTO[];
  tsoAccessCount: number;
  tsoTariffs: TsoTariffDTO[];
  latestCapacityRows: CapacityObsDTO[];
  onSourceCategoryChange: (category: string, nextSourceId: string | null) => void;
  onSourceSelect: (sourceId: string) => void;
  /** A source the URL asked for that is not listed; the page says so (#31). */
  missingSourceId?: string | null;
  /** What the surface knows about its own registry read (pending / failed / measured). */
  registryRead: SourceRegistryReadSurface;
  /** The store's existing bounded retry path, offered here for this surface's own read. */
  onRegistryRetry: () => void;
  onCredentialProviderChange: (providerId: string) => void;
  onCredentialLabelChange: (label: string) => void;
  onCredentialValueChange: (value: string) => void;
  onCredentialSubmit: FormEventHandler<HTMLFormElement>;
  onCredentialConnectionTest: () => void;
  sourceLabel: (prefix: string, value: string | null | undefined) => string;
  categoryProviderSummary: (category: string) => string;
  sourceNextAction: (source: SourceSystemDTO | null) => string;
  /** Whether the runtime store can accept a queued ingestion run. */
  runtimeDbReady: boolean;
  runReadiness: SourceRunReadiness;
  sourceRunOutcome: SourceRunOutcome | null;
  onRequestSourceRun: () => void;
  formatSourceTimestamp: (value: string | null | undefined) => string;
}

/** A source's name as the desk knows it: a model service shows its configured provider and model. */
function sourceDisplayName(source: SourceSystemDTO): string {
  const service = source.model_service;
  return service ? `${service.provider_name} · ${service.model}` : sourceSystemLabel(source.source_system);
}

function sourcePriority(source: SourceSystemDTO): number {
  if (!source.workflow_ready && ["error", "failed", "unreachable", "degraded"].includes(source.connectivity_status)) return 0;
  if (!source.workflow_ready && (source.credential_state === "missing" || source.connectivity_status === "credential_required")) return 1;
  if (source.live_record_count === 0 && source.preview_substitute_record_count === 0) return 2;
  if (source.connectivity_status === "stale") return 3;
  if (source.operational_status === "active_simulated") return 4;
  return 5;
}

function sourceMode(source: SourceSystemDTO, t: (key: string) => string): string {
  if (source.preview_substitute_status === "active") return t("sources.mode_simulated");
  if (source.credential_provider_id) return t("sources.mode_licensed");
  return t("sources.mode_public");
}

/**
 * The connector catalogue (#26, #33): what needs attention, what is connected and what is
 * available, each card with one status word and one action. The action selects the source;
 * its one detail panel holds the credential, schedule, certification and run controls.
 */
function ConnectorCatalogue({
  sources,
  selectedId,
  t,
  onSelect,
}: {
  sources: SourceSystemDTO[];
  selectedId: string | null;
  t: (key: string) => string;
  onSelect: (sourceId: string) => void;
}) {
  const groups = groupConnectors(sources);
  // One line per connector: name, what it is, its state, its action. Cards three to a row
  // spent a 120 px box on a status word (#69). The available group, the long tail an admin
  // reads only when adding a source, is folded unless the selected connector is in it.
  const selectedAvailable = groups.available.some(({ source }) => source.source_id === selectedId);
  const rows = (group: (typeof CONNECTOR_GROUPS)[number]) => (
    <ul className="connector-list">
      {groups[group].map(({ source, card }) => (
        <li key={source.source_id}>
          <button
            type="button"
            className={`connector-row${selectedId === source.source_id ? " active" : ""}`}
            data-record="connector-card"
            data-record-id={source.source_id}
            aria-pressed={selectedId === source.source_id}
            title={source.description ? withoutInternalReferences(source.description, t) : undefined}
            onClick={() => onSelect(source.source_id)}
          >
            <strong className="connector-row-name">{sourceDisplayName(source)}</strong>
            <span className="connector-row-body">{source.description ? withoutInternalReferences(source.description, t) : source.description}</span>
            <span className={`connector-status connector-status-${card.group}`}>{t(card.statusKey)}</span>
            <span className="connector-row-action">{t(`connectors.action.${card.action}`)}</span>
          </button>
        </li>
      ))}
    </ul>
  );
  return (
    <div className="connector-catalogue">
      {CONNECTOR_GROUPS.map((group) => {
        const heading = (
          <>
            {t(`connectors.group.${group}`)} <span className="connector-group-count">{groups[group].length}</span>
          </>
        );
        if (group === "available" && groups[group].length > 0) {
          return (
            <details
              key={group}
              className={`connector-group connector-group-${group}`}
              aria-label={t(`connectors.group.${group}`)}
              open={selectedAvailable || undefined}
            >
              <summary><h3>{heading}</h3></summary>
              {rows(group)}
            </details>
          );
        }
        return (
          <section key={group} className={`connector-group connector-group-${group}`} aria-label={t(`connectors.group.${group}`)}>
            <h3>{heading}</h3>
            {groups[group].length === 0 ? (
              <p className="muted">{t(`connectors.group.${group}.empty`)}</p>
            ) : (
              rows(group)
            )}
          </section>
        );
      })}
    </div>
  );
}

/**
 * What the surface knows about its own registry read, stated in the surface itself.
 *
 * It renders in two cases only: the most recent read failed (with the shared endpoint vocabulary
 * and the store's bounded retry, disabled while an attempt is in flight), or no committed reading
 * exists yet (unread, or the read is in flight). Neither case may present a count, so the strip
 * and the table are simply not drawn for them.
 */
function SourceRegistryNotice({
  read,
  t,
  onRetry,
}: {
  read: SourceRegistryReadSurface;
  t: (key: string) => string;
  onRetry: () => void;
}) {
  const failed = read.state === "failed";
  if (!failed && read.hasReading) return null;
  return (
    <div
      className={failed ? "source-registry-state is-failed" : "source-registry-state"}
      data-registry-notice={read.state}
      role={failed ? "alert" : "status"}
    >
      <strong>{t("sources.registry.title")}</strong>
      {read.noticeKey && <p>{t(read.noticeKey)}</p>}
      {failed && (
        <p className="source-registry-vocabulary">
          {t(read.failureEndpointKey ?? "workspace.endpoint.unknown")}
          {" · "}
          {t(read.failureMessageKey ?? "workspace.failure.unknown")}
        </p>
      )}
      {failed && (
        <p className="muted">
          {t(read.hasReading ? "sources.registry.failed_stale" : "sources.registry.failed_withheld")}
        </p>
      )}
      {failed && (
        <div className="source-registry-retry">
          <button
            type="button"
            data-source-registry-retry="true"
            disabled={read.retry.disabled}
            aria-busy={read.retry.busy}
            onClick={onRetry}
          >
            {t("sources.registry.retry")}
          </button>
          {(read.retry.busy || read.retry.attempts > 0) && (
            <span className="source-registry-retry-meta">
              {read.retry.attemptsLabel}
              {read.retry.lastAttemptLabel ? ` · ${read.retry.lastAttemptLabel}` : ""}
              {read.retry.runningLabel ? ` · ${read.retry.runningLabel}` : ""}
            </span>
          )}
        </div>
      )}
    </div>
  );
}

/** How fresh a source is expected to be, in the unit a reader uses ("24 h", "15 min"). */
function freshnessText(minutes: number | null | undefined, t: (key: string) => string): string {
  if (!minutes) return "–";
  if (minutes % 1440 === 0) return t("sources.freshness_days").replace("{{count}}", String(minutes / 1440));
  if (minutes % 60 === 0) return t("sources.freshness_hours").replace("{{count}}", String(minutes / 60));
  return t("sources.freshness_minutes").replace("{{count}}", String(minutes));
}

export function SourceCenter({
  t,
  sources,
  testSourceCount = 0,
  showTestSources = false,
  onShowTestSourcesChange,
  sourceCategories,
  sourceCategory,
  sourceCategoryCounts,
  sourceStats,
  sourcePostureRows,
  filteredSources,
  selectedSource,
  selectedCredentialProvider,
  credentialProviders,
  credentialProvider,
  credentialLabel,
  credentialValue,
  credentialMessage,
  credentialConnection,
  credentialEntryReadonly,
  flows,
  capacity,
  storage,
  lng,
  tsoAccessCount,
  tsoTariffs,
  latestCapacityRows,
  onSourceCategoryChange,
  onSourceSelect,
  missingSourceId = null,
  registryRead,
  onRegistryRetry,
  onCredentialProviderChange,
  onCredentialLabelChange,
  onCredentialValueChange,
  onCredentialSubmit,
  onCredentialConnectionTest,
  sourceLabel,
  categoryProviderSummary,
  sourceNextAction,
  runtimeDbReady,
  runReadiness,
  sourceRunOutcome,
  onRequestSourceRun,
  formatSourceTimestamp,
}: SourceCenterProps) {
  // Commercial reference panels need their own read permission; a platform administrator
  // without it does not open them (their reads would only be refused).
  const permissions = useApiStore((state) => state.currentUser?.permissions ?? []);
  const canReadMarket = permissions.includes("market.read");
  const canReadBook = permissions.includes("portfolio.read");
  const inspector = useInspectorStore();
  const [activeView, setActiveView] = useUrlView<SourceViewId>("sources", "attention");
  // On a phone the source detail is a full-screen sheet opened from the list, with Back;
  // wider screens keep the side-by-side detail panel.
  const compact = useShellLayout().widthClass === "compact";
  const [detailSheetOpen, setDetailSheetOpen] = useState(false);
  const sheetOpenerRef = useRef<HTMLElement | null>(null);
  const detailHeadingRef = useRef<HTMLDivElement>(null);
  const openSource = (sourceId: string) => {
    onSourceSelect(sourceId);
    if (compact) {
      sheetOpenerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      setDetailSheetOpen(true);
      window.requestAnimationFrame(() => detailHeadingRef.current?.focus());
    }
  };
  const closeSheet = () => {
    setDetailSheetOpen(false);
    const opener = sheetOpenerRef.current;
    if (opener?.isConnected) window.requestAnimationFrame(() => opener.focus());
  };
  useEffect(() => {
    if (!compact) setDetailSheetOpen(false);
  }, [compact]);
  useEffect(() => {
    if (!detailSheetOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeSheet();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detailSheetOpen]);
  const sortedSources = [...filteredSources].sort((left, right) => {
    const priorityDelta = sourcePriority(left) - sourcePriority(right);
    return priorityDelta || left.source_system.localeCompare(right.source_system);
  });
  const attentionSources = sortedSources.filter((source) => sourcePriority(source) < 5);
  const accessSources = sortedSources.filter((source) => (
    source.entitlement_scope === "licensed"
    || source.credential_requirements.length > 0
    || Boolean(source.credential_provider_id)
  ));
  const displayedSources = activeView === "attention"
    ? attentionSources
    : activeView === "access"
      ? accessSources
      : sortedSources;
  // The strip counts the same three groups the Connectors view lists (#26).
  const connectorGroups = groupConnectors(sources);
  const simulatedOrPreviewSources = sources.filter((source) => (
    source.operational_status === "active_simulated"
    || source.preview_substitute_status === "active"
  )).length;

  const activateView = (view: SourceViewId) => {
    setActiveView(view);
    if (view === "access" && !accessSources.some((source) => source.source_id === selectedSource?.source_id)) {
      const nextSource = accessSources[0];
      if (nextSource) onSourceSelect(nextSource.source_id);
    }
  };
  return (
    <div
      className={`workspace-grid sources-page source-center source-view-${activeView}`}
      // The surface declares what it knows about its own read, so a measurement can hold the
      // failure path to a stated state instead of inferring it from the page's copy
      // (`scripts/uat/browser_workflow_smoke.mjs`).
      data-source-registry-state={registryRead.state}
    >
      <div className="workspace-panel span-3 source-overview source-readiness-strip">
        <SourceRegistryNotice read={registryRead} t={t} onRetry={onRegistryRetry} />
        {/* Counts are a measurement of a committed reading: a read that has not answered is not a
            zero, and rows held from an earlier read are not a fresh count. */}
        {registryRead.hasReading && (
          <MetricStrip
            className="metric-inline"
            items={[
              { label: t("connectors.group.connected"), value: connectorGroups.connected.length },
              { label: t("connectors.group.attention"), value: connectorGroups.attention.length },
              { label: t("connectors.group.available"), value: connectorGroups.available.length },
              {
                label: t("sources.runtime_records"),
                value: recordCount(sourceStats.records),
                // A zero earns no note (normal operation earns no badge).
                detail: simulatedOrPreviewSources > 0 ? `${simulatedOrPreviewSources} ${t("sources.preview_substitutes_active")}` : undefined,
              },
            ]}
          />
        )}
      </div>

      <DemoCatchUpLine t={t} />
      {registryRead.hasReading && <PublicSourceApprovals sources={sources} t={t} />}

      <WorkspaceTabs
        idPrefix="source-tab"
        role="tablist"
        label={t("sources.workspace_views")}
        tabs={SOURCE_VIEWS.map((view) => ({
          id: view,
          ...tabLabels(t, `sources.view.${view}`),
          controls: "source-active-panel",
        }))}
        activeId={activeView}
        panelId="source-active-panel"
        className="source-view-tabs span-3"
        onActivate={activateView}
      />

      {registryRead.hasReading && activeView !== "attention" && (
      <div className="workspace-panel span-3 source-posture-board">
        <PanelHeader title={t("sources.posture_board")} meta={t("sources.next_action")} />
        <div className="source-category-filter source-posture-grid compact" aria-label={t("sources.categories")}>
          {sourceCategories.map((category) => {
            const posture = sourcePostureRows.find((row) => row.category === category);
            const nextSource = category === "all"
              ? sources[0]
              : sources.find((source) => source.category === category);
            return (
              <button
                key={`source-category-${category}`}
                type="button"
                // The filter carries its own category code, so the browser sweep can ask for the
                // category a read declares by exact value instead of matching the localized label
                // (`scripts/uat/browser_workflow_smoke.mjs`).
                data-source-category={category}
                aria-pressed={sourceCategory === category}
                className={sourceCategory === category ? "source-posture-row active" : "source-posture-row"}
                title={categoryProviderSummary(category)}
                onClick={() => onSourceCategoryChange(category, nextSource?.source_id ?? null)}
              >
                <strong>{sourceLabel("sources.category", category)}</strong>
                <span>{posture ? `${posture.workflow_ready_sources}/${sourceCategoryCounts.get(category) ?? posture.registered_sources}` : `${sourceStats.active}/${sources.length}`} {t("sources.workflow_ready")}</span>
                {/* Counted from the listed sources, so hidden test sources never add issues. */}
                <small>{sources.filter((source) => (category === "all" || source.category === category) && sourcePriority(source) < 5).length} {t("context.issues")}</small>
              </button>
            );
          })}
        </div>
      </div>
      )}

      {activeView !== "infrastructure" && (
      <div id="source-active-panel" role="tabpanel" aria-labelledby={`source-tab-${activeView}`} className="workspace-panel span-2 source-catalog-panel">
        {missingSourceId && (
          <p className="source-missing-notice" role="status">{t("sources.requested_missing").replace("{{id}}", missingSourceId)}</p>
        )}
        {testSourceCount > 0 && onShowTestSourcesChange && (
          <label className="settings-checkbox source-test-toggle">
            <input
              type="checkbox"
              checked={showTestSources}
              onChange={(event) => onShowTestSourcesChange(event.target.checked)}
            />
            {t("sources.show_test_sources").replace("{{count}}", String(testSourceCount))}
          </label>
        )}
        {activeView === "attention" && registryRead.hasReading && (
          <ConnectorCatalogue
            sources={sortedSources}
            selectedId={selectedSource?.source_id ?? null}
            t={t}
            onSelect={openSource}
          />
        )}
        {activeView !== "attention" && (<>
        <PanelHeader
          title={activeView === "access" ? t("sources.access_queue") : t("sources.registered_feeds")}
          meta={registryRead.hasReading
            ? `${displayedSources.length} / ${sources.length} · ${sourceStats.missingCredentials} ${t("sources.missing_credentials")}`
            : t("sources.registry.title")}
        />
        {/* Scrollable region: focusable so keyboard users can scroll the wide
            operations table, including in locales whose labels overflow it
            (axe: scrollable-region-focusable). */}
        <div className="source-operations-table-wrap" tabIndex={0} role="region" aria-label={t("sources.title")}>
          {registryRead.hasReading ? (
          <table className="source-operations-table">
            <thead>
              <tr>
                <th>{t("panel.status")}</th>
                <th>{t("sources.source")}</th>
                <th>{t("sources.freshness")}</th>
                <th>{t("sources.next_run")}</th>
                <th>{t("sources.certification")}</th>
                <th>{t("sources.last_success")}</th>
                <th>{t("panel.records")}</th>
                <th>{t("sources.failures")}</th>
                <th>{t("sources.next_action")}</th>
              </tr>
            </thead>
            <tbody>
              {displayedSources.map((source) => (
                <tr
                  key={`source-row-${source.source_id}`}
                  // The row carries the registered source's own id, so the acceptance sweep
                  // compares the table with the source registry read by exact id rather than by
                  // the page's copy (`scripts/uat/readToRender.mjs`).
                  data-record="source-row"
                  data-record-id={source.source_id}
                  className={selectedSource?.source_id === source.source_id ? "source-row active" : "source-row"}
                  aria-selected={selectedSource?.source_id === source.source_id}
                  // The whole row selects the source (#21); its buttons stay the keyboard
                  // targets, and their own clicks select the same source.
                  onClick={() => openSource(source.source_id)}
                >
                  <td>
                    <StatusBadge variant="source" status={source.operational_status}>
                      {sourceLabel("sources.status", source.operational_status)}
                    </StatusBadge>
                  </td>
                  <td>
                    <button type="button" className="source-row-select" onClick={(event) => { event.stopPropagation(); openSource(source.source_id); }}>
                      <strong>{sourceDisplayName(source)}</strong>
                      <small>
                        {sourceLabel("sources.category", source.category)}
                        {source.integration && source.integration !== "api"
                          ? ` · ${t(`sources.integration.${source.integration}`)}`
                          : ""}
                      </small>
                    </button>
                  </td>
                  <td>
                    <StatusBadge variant="source" status={(source.freshness_state ?? source.freshness_status ?? "unknown").toLowerCase()}>
                      {sourceLabel("sources.freshness_state", source.freshness_state ?? source.freshness_status ?? "unknown")}
                    </StatusBadge>
                  </td>
                  <td><span>{source.scheduler_enabled ? formatSourceTimestamp(source.next_run_at_utc) : t("sources.scheduler_disabled")}</span></td>
                  <td>
                    {source.credential_requirements.length > 0 && (
                      <span className={`source-cert source-cert-${source.certification_stage}`}>
                        {sourceLabel("sources.certification", source.certification_stage)}
                      </span>
                    )}
                  </td>
                  <td><span>{formatSourceTimestamp(source.effective_last_success_at_utc)}</span></td>
                  <td>
                    <strong title={source.effective_record_count === null ? t("sources.count_unavailable") : undefined}>{recordCount(source.effective_record_count)}</strong>
                    {source.operational_status === "active_simulated" && <small>{source.effective_source_system}</small>}
                  </td>
                  <td><span>{source.consecutive_failures}</span></td>
                  <td>
                    <button type="button" className="source-diagnostic-action" onClick={(event) => { event.stopPropagation(); openSource(source.source_id); }}>
                      {sourceNextAction(source)}
                    </button>
                  </td>
                </tr>
              ))}
              {displayedSources.length === 0 && (
                <tr data-empty-state="source-rows">
                  <td colSpan={9}><span>{t(sources.length === 0 ? "sources.registry.empty" : "sources.registry.no_matches")}</span></td>
                </tr>
              )}
            </tbody>
          </table>
          ) : (
            <p className="muted">{t(registryRead.noticeKey ?? "sources.registry.title")}</p>
          )}
        </div>
        </>)}
      </div>
      )}

      {activeView !== "infrastructure" && (
      <div
        className={[
          "workspace-panel",
          activeView === "access" ? "span-3" : "",
          "source-detail-panel",
          compact ? (detailSheetOpen ? "source-detail-sheet" : "source-detail-folded") : "",
        ].filter(Boolean).join(" ")}
        role={compact && detailSheetOpen ? "dialog" : undefined}
        aria-modal={compact && detailSheetOpen ? true : undefined}
        aria-label={compact && detailSheetOpen && selectedSource ? sourceDisplayName(selectedSource) : undefined}
        // The detail panel declares the record it is showing, so the browser sweep's source
        // interaction can hold the selection to the exact row that was clicked instead of
        // comparing the page's own copy with itself (`browser_workflow_smoke.mjs`).
        data-record="source-detail"
        data-record-id={selectedSource?.source_id}
      >
        {compact && detailSheetOpen && (
          <button type="button" className="inspector-sheet-back" onClick={closeSheet}>
            <Icon name="chevron-left" /> {t("experience.inspector.back")}
          </button>
        )}
        <div ref={detailHeadingRef} tabIndex={-1} className="source-detail-focus">
        <PanelHeader
          title={selectedSource ? sourceDisplayName(selectedSource) : t("sources.no_source")}
          meta={selectedSource ? (
            <StatusBadge variant="source" status={selectedSource.operational_status}>
              {sourceLabel("sources.status", selectedSource.operational_status)}
            </StatusBadge>
          ) : undefined}
        />
        </div>
        {selectedSource && (
          <>
            <p>{selectedSource.description ? withoutInternalReferences(selectedSource.description, t) : null}</p>
            {/* Wave 9: the connection's own record belongs to the canonical Inspector, so this
                surface hands the subject over rather than growing a second detail pane. The row
                it already received is what the Inspector resolves against - no fetch. */}
            <button
              type="button"
              className="link-button"
              onClick={() => {
                const subject = inspectorSubjectFor(
                  "provider-connection",
                  selectedSource.source_id,
                  selectedSource.source_system,
                  "sources",
                );
                if (subject) inspector.open(subject);
              }}
            >
              {t("sources.inspect_connection")}
            </button>
            <EvidenceBlock
              className="source-evidence-block"
              ariaLabel={t("sources.title")}
              items={[
                {
                  label: t("sources.effective_source"),
                  value: selectedSource.effective_source_system,
                  detail: sourceLabel("sources.status", selectedSource.operational_status),
                },
                {
                  label: t("sources.freshness_state"),
                  value: sourceLabel(
                    "sources.freshness_state",
                    selectedSource.freshness_state ?? selectedSource.freshness_status ?? "unknown",
                  ),
                  detail: `${t("sources.last_success")}: ${formatSourceTimestamp(selectedSource.effective_last_success_at_utc)}`,
                },
                {
                  label: t("sources.entitlement"),
                  value: selectedSource.entitlement_scope,
                  detail: selectedSource.credential_requirements.length > 0
                    ? sourceLabel("sources.certification", selectedSource.certification_stage)
                    : t("credentials.not_required"),
                },
              ]}
            />
            {selectedSource.source_system === "ECMWF_OPEN_DATA" && (
              <WeatherForecastEvidence key={selectedSource.source_id} t={t} />
            )}
            <div className="kv-list source-detail-metrics">
              <div><span>{t("sources.category_label")}</span><strong>{sourceLabel("sources.category", selectedSource.category)}</strong></div>
              <div><span>{t("sources.integration_label")}</span><strong>{t(`sources.integration.${selectedSource.integration ?? "api"}`)}</strong></div>
              <div><span>{t("sources.native_status")}</span><strong>{sourceLabel("sources.status", selectedSource.connectivity_status)}</strong></div>
              <div><span>{t("sources.credential_state")}</span><strong>{sourceLabel("sources.credential", selectedSource.credential_state)}</strong></div>
              <div><span>{t("sources.freshness")}</span><strong>{freshnessText(selectedSource.freshness_expectation_minutes, t)}</strong></div>
              <div><span>{t("sources.last_failure")}</span><strong>{formatSourceTimestamp(selectedSource.last_failure_at_utc)}</strong></div>
              <div><span>{t("sources.next_run")}</span><strong>{selectedSource.scheduler_enabled ? formatSourceTimestamp(selectedSource.next_run_at_utc) : t("sources.scheduler_disabled")}</strong></div>
              {selectedSource.circuit_state && (
                <div><span>{t("sources.circuit_state")}</span><strong>{sourceLabel("sources.circuit", selectedSource.circuit_state)}</strong></div>
              )}
              <div><span>{t("sources.consecutive_failures")}</span><strong>{selectedSource.consecutive_failures}</strong></div>
            </div>
            <div className="source-datasets">
              <span>{t("panel.datasets")}</span>
              <div>{selectedSource.datasets.map((dataset) => <strong key={`${selectedSource.source_id}-${dataset}`}>{dataset}</strong>)}</div>
            </div>
            <div className="source-diagnostics">
              <span>{t("sources.diagnostics")}</span>
              <div>
                {selectedSource.diagnostics.map((diagnostic) => (
                  <strong key={`${selectedSource.source_id}-${diagnostic}`}>{sourceLabel("sources.diagnostic", diagnostic)}</strong>
                ))}
              </div>
            </div>
            {(selectedSource.freshness_contract ?? []).length > 0 && (
              <div className="source-diagnostics source-freshness-contract">
                <span>{t("sources.freshness_contract")}</span>
                <div>
                  {(selectedSource.freshness_contract ?? []).map((row) => (
                    <strong
                      key={`${selectedSource.source_id}-fc-${row.dataset}`}
                      title={`${t("sources.freshness_contract.expected")}: ${row.expected.publication || row.expected.schedule_type} · ${t("sources.freshness_contract.next_expected")}: ${formatSourceTimestamp(row.next_expected_at_utc)}`}
                    >
                      {row.dataset}: {t(`sources.freshness_contract.state.${row.state}`)} · {t("sources.freshness_contract.last_received")} {formatSourceTimestamp(row.last_received_at_utc)}
                      {row.blocked_reason ? ` · ${t("sources.freshness_contract.blocked", { reason: row.blocked_reason, action: row.blocked_action ?? "" })}` : ""}
                    </strong>
                  ))}
                </div>
              </div>
            )}
            {selectedSource.unresolved_identifiers !== undefined && (
              <div className="source-diagnostics source-unresolved-identifiers">
                <span title={t("sources.unresolved_identifiers.hint")}>{t("sources.unresolved_identifiers")}</span>
                <div>
                  {selectedSource.unresolved_identifiers.length === 0
                    ? <strong>{t("sources.unresolved_identifiers.none")}</strong>
                    : selectedSource.unresolved_identifiers.map((item) => (
                      <strong key={`${selectedSource.source_id}-ui-${item.entity_type}-${item.identifier}`}>
                        {item.entity_type} {item.identifier} · {item.reason} · {item.count}
                      </strong>
                    ))}
                </div>
              </div>
            )}
            <div className="source-next-action">
              <span>{t("sources.next_action")}</span>
              <strong>{sourceNextAction(selectedSource)}</strong>
              {/* Wave 4/8: the recommendation named an action no control could perform. Where the
                  recommendation IS the ingestion run, the control belongs beside it - and it
                  states what the platform's guards are doing rather than hiding the act. */}
              {selectedSource && sourceNextAction(selectedSource) === t("sources.action.run_ingestion") && (
                <>
                  {runReadiness.disclosureKeys.map((key) => (
                    <small key={key}>{t(key)}</small>
                  ))}
                  <button
                    type="button"
                    className="source-open-access"
                    disabled={!runReadiness.canRequest}
                    title={
                      runReadiness.firstBlockerKey
                        ? t(runReadiness.firstBlockerKey)
                        : t("sources.run.hint")
                    }
                    onClick={onRequestSourceRun}
                  >
                    {t("sources.action.run_ingestion")}
                  </button>
                </>
              )}
              {activeView !== "access" && (
                <button type="button" className="source-open-access" onClick={() => activateView("access")}>
                  {t("sources.open_access")}
                </button>
              )}
              {sourceRunOutcome?.runId && (
                <small>
                  {t("sources.run.queued")}: <code>{sourceRunOutcome.runId}</code>
                  {sourceRunOutcome.status ? ` · ${sourceRunOutcome.status}` : ""}
                </small>
              )}
            </div>
            {selectedSource.preview_substitute_source_system && (
              <div className="source-next-action source-preview-substitute">
                <span>{t("sources.preview_substitute")}</span>
                <strong>
                  {selectedSource.preview_substitute_source_system} / {sourceLabel("sources.status", selectedSource.preview_substitute_status)}
                </strong>
                <small>
                  {selectedSource.preview_substitute_record_count.toLocaleString()} {t("panel.records")} / {t("sources.preview_substitute_active")}
                </small>
              </div>
            )}
            <p className="source-ingestion-note">
              {t("sources.latest_ingestion")}: {selectedSource.last_ingestion_status ?? "n/a"}
              {selectedSource.last_ingestion_message ? ` / ${selectedSource.last_ingestion_message}` : ""}
            </p>
          </>
        )}
      </div>
      )}

      {activeView === "access" && (
      <div className="workspace-panel source-credential-panel">
        <h2>{t("panel.credentials")}</h2>
        <p>
          {selectedCredentialProvider?.credential_required
            ? `${selectedCredentialProvider.display_name}: ${sourceLabel("sources.credential", selectedCredentialProvider.status)}`
            : t("credentials.not_required")}
        </p>
        <form className="credential-form source-credential-form" onSubmit={onCredentialSubmit}>
          <select
            aria-label={t("panel.credentials")}
            value={credentialProvider}
            onChange={(event) => onCredentialProviderChange(event.target.value)}
          >
            {credentialProviders.map((provider) => <option key={provider.provider_id} value={provider.provider_id}>{provider.display_name}</option>)}
          </select>
          <input
            aria-label={t("credentials.label")}
            autoComplete="username"
            value={credentialLabel}
            disabled={credentialEntryReadonly}
            onChange={(event) => onCredentialLabelChange(event.target.value)}
            placeholder={t("credentials.label")}
          />
          <input
            aria-label={t("credentials.api_key")}
            type="password"
            autoComplete="current-password"
            value={credentialValue}
            disabled={credentialEntryReadonly || !selectedCredentialProvider?.credential_required}
            onChange={(event) => onCredentialValueChange(event.target.value)}
            placeholder={selectedCredentialProvider?.credential_required ? t("credentials.api_key") : t("credentials.not_required")}
          />
          <button
            type="submit"
            disabled={
              credentialEntryReadonly ||
              !selectedCredentialProvider?.credential_required ||
              !credentialValue.trim()
            }
          >
            {t("credentials.save")}
          </button>
          <button
            type="button"
            disabled={
              !selectedCredentialProvider?.connection_test_supported ||
              !selectedCredentialProvider?.configured
            }
            onClick={onCredentialConnectionTest}
          >
            {t("credentials.test_live")}
          </button>
        </form>
        {selectedCredentialProvider && (
          <div className="credential-status-card">
            <span>{selectedCredentialProvider.display_name}</span>
            <strong>{sourceLabel("sources.credential", selectedCredentialProvider.status)}</strong>
            {selectedCredentialProvider.default_model && <small>Model: {selectedCredentialProvider.default_model}</small>}
            {selectedCredentialProvider.credential_source_kind && (
              <small>
                {t("credentials.source_kind")}: {t(
                  `credentials.source_kind.${selectedCredentialProvider.credential_source_kind}`,
                )}
              </small>
            )}
            {!selectedCredentialProvider.credential_source_kind && selectedCredentialProvider.effective_source && (
              <small>
                {t("credentials.source_kind")}: {t(`credentials.effective.${selectedCredentialProvider.effective_source}`, {
                  variable: selectedCredentialProvider.effective_variable ?? "",
                  variables: (selectedCredentialProvider.credential_env_vars ?? []).join(", ") || "—",
                })}
              </small>
            )}
            {(selectedCredentialProvider.effective_source === "env" || selectedCredentialProvider.effective_source === "file") && (
              <small>{t("credentials.effective.env_managed")}</small>
            )}
            {selectedCredentialProvider.connector_implemented === false && (
              <small>{t("credentials.connector_pending")}</small>
            )}
            {selectedCredentialProvider.credential_diagnostics && selectedCredentialProvider.credential_diagnostics.length > 0 && (
              <small>
                {t("credentials.diagnostics")}: {selectedCredentialProvider.credential_diagnostics
                  .map((code) => t(`sources.diagnostic.${code}`))
                  .join(", ")}
              </small>
            )}
            {selectedCredentialProvider.certification && (
              <small>
                {t("credentials.certification")}: {sourceLabel("sources.certification", selectedCredentialProvider.certification.stage)}
              </small>
            )}
            {credentialConnection &&
              credentialConnection.providerId === selectedCredentialProvider.provider_id &&
              selectedCredentialProvider.provider_id === "GIE" && (
              <div className="credential-connection-products">
                <small>
                  {t("credentials.live_connection")}: {credentialConnection.ok ? t("credentials.connected") : t("credentials.failed")}
                </small>
                {credentialConnection.products.map((product) => (
                  <small key={`gie-connection-${product.product}`}>
                    {product.product}: {product.ok ? t("credentials.connected") : t("credentials.failed")}
                    {` (${product.record_count} ${t("panel.records")})`}
                    {product.bounded_partial ? ` · ${t("credentials.bounded_partial")}` : ""}
                  </small>
                ))}
              </div>
            )}
            {(!credentialConnection ||
              credentialConnection.providerId !== selectedCredentialProvider.provider_id) && (
              <small>{selectedCredentialProvider.last_test_status ?? t("sources.not_tested")}</small>
            )}
          </div>
        )}
        {credentialEntryReadonly && (
          // An active env/file key is external and operator-managed: the browser must
          // not present a rotation control that cannot change the credential the source
          // uses. A missing/disabled/unreadable/store-backed credential is not this case.
          <small>{t("credentials.external_readonly")}</small>
        )}
        {credentialMessage && <p>{credentialMessage}</p>}
      </div>
      )}

      {activeView === "access" && registryRead.hasReading && canReadMarket && <TariffEntryPanel t={t} />}
      {activeView === "access" && registryRead.hasReading && <LngTariffRegisterPanel t={t} />}

      {activeView === "infrastructure" && (
      <div id="source-active-panel" role="tabpanel" aria-labelledby="source-tab-infrastructure" className="workspace-panel span-3 source-runtime-panel">
        <div className="section-heading">
          {/* Provenance label, not a status: these panels list rows served from
              the runtime store, so the store's name belongs here (§16) while the
              operational state uses the shared vocabulary (§15). */}
          <span className="eyebrow">{t("data.runtime_store")}</span>
          <strong>{t("panel.infrastructure")}</strong>
        </div>
        <div className="metric-grid six-column source-kpi-grid">
          <div><span>{t("panel.flows")}</span><strong>{flows.filter((item) => item.source_system === "ENTSOG").length}</strong></div>
          <div><span>{t("panel.capacity")}</span><strong>{capacity.filter((item) => item.source_system === "ENTSOG").length}</strong></div>
          <div><span>{t("panel.tso_access")}</span><strong>{tsoAccessCount}</strong></div>
          <div><span>{t("panel.storage")}</span><strong>{storage.filter((item) => item.source_system === "GIE").length}</strong></div>
          <div><span>{t("panel.lng")}</span><strong>{lng.filter((item) => item.source_system === "GIE").length}</strong></div>
          <div><span>{t("panel.tariffs")}</span><strong>{tsoTariffs.length}</strong></div>
        </div>
        <div className="source-table-split">
          <div className="data-table">
            <div className="data-table-row header four"><span>{t("panel.point")}</span><span>{t("panel.direction")}</span><span>{t("panel.capacity_type")}</span><span>mcm/d</span></div>
            {latestCapacityRows.map((row) => (
              <div key={`capacity-row-${row.observation_id}`} className="data-table-row four">
                <strong>{row.point_name}</strong>
                <span>{row.direction}</span>
                <span>{row.capacity_type}</span>
                <span>{formatMeasure("volume", row.capacity_mcm_d, { bare: true, decimals: 2 })}</span>
              </div>
            ))}
            {latestCapacityRows.length === 0 && (
              <div className="data-table-row four"><strong>n/a</strong><span>ENTSOG</span><span>{t("data.unavailable")}</span><span>n/a</span></div>
            )}
          </div>
          <div className="data-table tariff-table">
            <div className="data-table-row header four"><span>{t("panel.point")}</span><span>{t("panel.direction")}</span><span>{t("panel.product")}</span><span>{t("panel.tariff")}</span></div>
            {tsoTariffs.slice(0, 5).map((tariff) => (
              <div key={`tariff-page-${tariff.tariff_id}`} className="data-table-row four">
                <strong>{tariff.source_point_name}</strong>
                <span>{tariff.direction}</span>
                <span>{tariff.capacity_product}</span>
                <span>{formatMeasure("tariff", tariff.tariff_value, { unit: `${tariff.currency}/MWh` })}</span>
              </div>
            ))}
            {tsoTariffs.length === 0 && (
              <div className="data-table-row four"><strong>n/a</strong><span>TSO</span><span>{t("data.unavailable")}</span><span>n/a</span></div>
            )}
          </div>
        </div>
        {/* Registers and plumbing that left the commercial pages with CP-00 (design basis 2,
            I.2): the tariff publications, the reference network the map is drawn against, the
            ENTSOG point query and the declared capacity profiles. Each is one line until opened. */}
        {/* Package G: what is published is fetched, not typed; and what is not (yet) automatic. */}
        <details className="source-infrastructure-fold" open>
          <summary>{t("watch.title")}</summary>
          <WatchedPublicationsPanel t={t} canConfirm={permissions.includes("identity.manage")} />
        </details>
        <details className="source-infrastructure-fold">
          <summary>{t("tariffBook.title")}</summary>
          <TariffBookPanel t={t} />
        </details>
        {/* The firm's capacity bookings and their cost are commercial records: a role without
            commercial reads (platform administration) does not open it, so it never asks. */}
        {(canReadMarket || canReadBook) && <details className="source-infrastructure-fold">
          <summary>{t("capacityCost.title")}</summary>
          <CapacityCostPanel t={t} />
        </details>}
        {canReadMarket && <details className="source-infrastructure-fold">
          <summary>{t("tariffs.title")}</summary>
          <TariffPublicationsPanel t={t} />
        </details>}
        <details className="source-infrastructure-fold">
          <summary>{t("network.reference.title")}</summary>
          <ReferenceNetworkCatalogue t={t} />
        </details>
        <details className="source-infrastructure-fold">
          <summary>{t("nativeCapacity.title")}</summary>
          <NativeCapacityContextPanel t={t} />
        </details>
        {canReadBook && <details className="source-infrastructure-fold">
          <summary>{t("network.panel.contract_book")}</summary>
          <CapacityContractBook t={t} />
        </details>}
      </div>
      )}
    </div>
  );
}
