/** Settings, runtime, monitoring, jobs, credentials, support, reports and the signed-in identity. */

import type { MarketAccessDTO } from "./marketAccess";
import type {
  AiSettingsDTO,
  AiUsageDTO,
  AlertReaderMarkDTO,
  AnalysisRequestDTO,
  AnalysisResultDTO,
  ApiRequestOptions,
  CapabilityDTO,
  CredentialProviderDTO,
  GieConnectionTestDTO,
  JobDTO,
  MonitoringAlertDTO,
  MonitoringAnalysisDTO,
  MonitoringSummaryDTO,
  NotificationChannelDTO,
  NotificationChannelInput,
  OrganisationSettingsDTO,
  PipelineHealthDTO,
  PreferenceKey,
  PreferencesDTO,
  WorkspacePreferencePatch,
  ScreenLayoutsPatch,
  ReportAudience,
  ReportCatalogueDTO,
  ReportMetadataDTO,
  ReportPlanProposalDTO,
  ReportRequestDTO,
  ReportScheduleDTO,
  ReportSummaryDTO,
  RuntimeDbStatusDTO,
  RuntimeDependenciesDTO,
  RuntimeReleaseDTO,
  SupportReportDTO,
  SupportReportInput,
} from "./types/index";
import type { ApiTransport } from "./client";
import { isPresentationPatch } from "./requestParams";

export const createOperationsApi = ({
  get,
  post,
  put,
  patch,
  del,
}: ApiTransport) => ({
  /**
   * Architecture V2 unified jobs. Read-only except cancellation; a finished or
   * non-cancellable job answers 409 rather than pretending to have stopped it.
   */
  jobs: (
    params?: { status?: string; kind?: string; principal?: string; limit?: string },
    options?: ApiRequestOptions,
  ) => get<JobDTO[]>("/jobs", params, options),
  job: (jobId: string, options?: ApiRequestOptions) =>
    get<JobDTO>(`/jobs/${encodeURIComponent(jobId)}`, undefined, options),
  cancelJob: (jobId: string) => post<JobDTO>(`/jobs/${encodeURIComponent(jobId)}/cancel`, {}),
  pipelineHealth: (options?: ApiRequestOptions) => get<PipelineHealthDTO>("/runtime/pipeline-health", undefined, options),
  credentialProviders: (options?: ApiRequestOptions) => get<CredentialProviderDTO[]>("/credentials/providers", undefined, options),
  testCredentialConnection: (providerId: string) =>
    post<
      CredentialProviderDTO & {
        connection_status?: string;
        connection_error_code?: string | null;
        connection?: GieConnectionTestDTO;
      }
    >(`/credentials/${providerId}/connection-test`, {}),
  monitoringAlerts: (options?: ApiRequestOptions) =>
    get<MonitoringAlertDTO[]>("/monitoring/alerts", { limit: "100" }, options),
  monitoringSummary: (options?: ApiRequestOptions) => get<MonitoringSummaryDTO>("/monitoring/summary", undefined, options),
  reportCatalogue: (language?: string, options?: ApiRequestOptions) =>
    get<ReportCatalogueDTO>("/reports/catalogue", language ? { language } : undefined, options),
  reportPlan: (question: string, audience: ReportAudience) =>
    post<ReportPlanProposalDTO>("/reports/plan", { question, audience }),
  generateReport: (body: ReportRequestDTO, options?: ApiRequestOptions) =>
    post<ReportMetadataDTO>("/reports/market", body, options),
  deleteReport: (reportId: string) =>
    del<{ deleted: string[] }>(`/reports/market/${encodeURIComponent(reportId)}`),
  deleteReports: (reportIds: string[]) =>
    post<{ deleted: string[]; refused: { report_id: string; code: string }[] }>(
      "/reports/market/bulk-delete", { report_ids: reportIds }),
  reportSchedules: (options?: ApiRequestOptions) =>
    get<{ schedules: ReportScheduleDTO[]; last_slots: Record<string, string> }>("/reports/schedules", undefined, options),
  saveReportSchedules: (schedules: ReportScheduleDTO[]) =>
    put<{ schedules: ReportScheduleDTO[] }>("/reports/schedules", { schedules }),
  renameReport: (reportId: string, title: string) =>
    patch<{ renamed: string[]; title: string }>(`/reports/market/${encodeURIComponent(reportId)}`, { title }),
  marketReports: (options?: ApiRequestOptions) =>
    get<ReportSummaryDTO[]>("/reports/market", { limit: "50" }, options),
  marketReport: (reportId: string) =>
    get<ReportMetadataDTO>(`/reports/market/${encodeURIComponent(reportId)}`),
  /** The caller's own read and dismissed marks on the alerts they can see (personal). */
  alertReaderState: (options?: ApiRequestOptions) =>
    get<{ alerts: Record<string, AlertReaderMarkDTO> }>("/me/alert-state", undefined, options),
  /** Mark alerts read, dismissed or restored for the caller only; the shared status is untouched. */
  markAlerts: (action: "read" | "dismiss" | "restore", alertIds: string[]) =>
    post<{ changed: number; not_found: string[]; alerts: Record<string, AlertReaderMarkDTO> }>(
      "/me/alert-state",
      { action, alert_ids: alertIds },
    ),
  acknowledgeMonitoringAlert: (alertId: string) =>
    post<MonitoringAlertDTO>(`/monitoring/alerts/${encodeURIComponent(alertId)}/acknowledge`, {}),
  analyzeMonitoringAlert: (
    alertId: string,
    body: { question: string; language: "en" | "zh-CN"; model: "deepseek-v4-flash" },
  ) => post<MonitoringAnalysisDTO>(
    `/monitoring/alerts/${encodeURIComponent(alertId)}/analysis`,
    body,
  ),
  runtimeDb: (options?: ApiRequestOptions) => get<RuntimeDbStatusDTO>("/runtime/db", undefined, options),
  runtimeDependencies: (options?: ApiRequestOptions) => get<RuntimeDependenciesDTO>("/runtime/dependencies", undefined, options),
  runtimeRelease: (options?: ApiRequestOptions) => get<RuntimeReleaseDTO>("/runtime/release", undefined, options),
  reportProblem: (body: SupportReportInput) => post<SupportReportDTO>("/support/reports", body),
  supportReports: (status?: string, options?: ApiRequestOptions) =>
    get<{ rows: SupportReportDTO[]; scope: "all" | "mine" }>(
      "/support/reports",
      status ? { status } : undefined,
      options,
    ),
  updateSupportReport: (reportId: string, body: { status: string; assignee?: string | null; resolution?: string | null }) =>
    patch<SupportReportDTO>(`/support/reports/${encodeURIComponent(reportId)}`, body),
  /** Where the organisation is registered to act (WB-12): the imported list, read only. */
  marketAccess: (options?: ApiRequestOptions) => get<MarketAccessDTO>("/settings/market-access", undefined, options),
  notificationChannels: (options?: ApiRequestOptions) =>
    get<{ rows: NotificationChannelDTO[] }>("/settings/notification-channels", undefined, options),
  saveNotificationChannel: (channelId: string, body: NotificationChannelInput) =>
    put<NotificationChannelDTO>(`/settings/notification-channels/${encodeURIComponent(channelId)}`, body),
  testNotificationChannel: (channelId: string) =>
    post<{ sent: boolean; detail: string }>(`/settings/notification-channels/${encodeURIComponent(channelId)}/test`, {}),
  myPreferences: (options?: ApiRequestOptions) => get<PreferencesDTO>("/me/preferences", undefined, options),
  /** Merge personal choices; `null` clears one back to the organisation default. */
  saveMyPreferences: (patch: Partial<Record<PreferenceKey, string | null>> | WorkspacePreferencePatch | ScreenLayoutsPatch) =>
    put<PreferencesDTO>("/me/preferences", patch, { quiet: isPresentationPatch(patch) }),
  organisationSettings: () => get<OrganisationSettingsDTO>("/settings/organisation"),
  saveOrganisationSettings: (settings: OrganisationSettingsDTO) =>
    put<OrganisationSettingsDTO>("/settings/organisation", settings),
  /** Administrators: the AI settings in force (small-desk 3.6). */
  aiSettings: () => get<AiSettingsDTO>("/settings/ai"),
  aiUsage: (days = 30) => get<AiUsageDTO>(`/settings/ai/usage?days=${days}`),
  /** Administrators: the AI master switch, the per-use switches and what the model may be sent. */
  saveAiSettings: (patch: { ai_enabled?: boolean; ai_data_sharing?: Record<string, boolean>; ai_features?: Record<string, boolean> }) =>
    put<Record<string, unknown>>("/settings/organisation", patch),
  capabilities: (params?: { domain?: string }) =>
    get<CapabilityDTO[]>("/capabilities", params),
  capability: (capabilityId: string) =>
    get<CapabilityDTO>(`/capabilities/${encodeURIComponent(capabilityId)}`),
  portfolioReport: (body: AnalysisRequestDTO) => post<AnalysisResultDTO>("/reports/portfolio", body),
});
