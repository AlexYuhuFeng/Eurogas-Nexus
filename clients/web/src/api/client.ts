/** Typed API client for /api. All data flows through backend API only. */

import type {
  FxForwardDTO,
  InstrumentCatalogueDTO,
  NormaliseRequestDTO,
  NormaliseResponseDTO,
} from "./comparablePrices";
import type { EvaluationDTO, InterpretationDTO, SpreadBoardDTO, StrategySpecDTO } from "./spreads";
import type { PromptMarketDTO } from "./promptMarket";
import type { CargoHypotheticalDTO, CargoHypotheticalRequestDTO } from "./cargoHypothetical";
import type { MarketAccessDTO } from "./marketAccess";
import type { WholeBookAddCargoBody, WholeBookBilateralRoomDTO, WholeBookReadDTO, WholeBookWhatIfBody, WholeBookWhatIfReadDTO } from "./wholeBook";
import type {
  ItpReconcileRequestDTO,
  ItpReconcileResultDTO,
  LngMilpOptimizeRequestDTO,
  LngMilpOptimizeResultDTO,
  MarginStressRequestDTO,
  MarginStressResultDTO,
  PnlExplainRequestDTO,
  PnlExplainResultDTO,
  StorageExtrinsicRequestDTO,
  StorageExtrinsicResultDTO,
} from "./quantApi";
import type {
  AssignTradeInput,
  AssignTradeResultDTO,
  CloseDayInput,
  CloseDayResultDTO,
  DealBlotterDTO,
  DealBlotterFilters,
  DealFormatsDTO,
  DealImportDTO,
  DealPnlDTO,
  DealRowDTO,
  EtrmBookingsDTO,
  EtrmBookingsImportDTO,
  EtrmTicketDTO,
  ManualDealInput,
  ManualDealResultDTO,
  PackScheduleDTO,
  PackScheduleInput,
  TakeBookingResultDTO,
} from "./deals";
import type {
  RegasCaseAnswerDTO,
  RegasCaseBody,
  RegasCaseDTO,
  RegasCasesDTO,
  RegasSnapshotDTO,
  RegasWhatIfDTO,
} from "./regasAuction";
import type { ViewMetaDTO } from "@/app/data/viewFreshness";
import type { ServerNote } from "@/app/warningLabel";
import type {
  AccessApiKeyCreateInputDTO,
  AccessApiKeyDTO,
  AccessUserCreateInputDTO,
  AccessUserCreatedDTO,
  AccessUserDTO,
  AccessUserPatchInputDTO,
  AccountOptionsDTO,
  AiSettingsDTO,
  AiUsageDTO,
  AlertReaderMarkDTO,
  AnalysisRequestDTO,
  AnalysisResultDTO,
  AnalysisSnapshotDTO,
  ApiMeta,
  ApiOutcomeDTO,
  ApiRequestOptions,
  ApiResponse,
  AskAnswerDTO,
  AssumptionSetSummaryDTO,
  AuditContinuationDTO,
  AuditEventDTO,
  AuthStatusDTO,
  CapabilityDTO,
  CapacityBookingDTO,
  CapacityContractDTO,
  CapacityCostDTO,
  CapacityNoticeDTO,
  CapacityObsDTO,
  CargoEconomicsDTO,
  CargoHedgeLegDTO,
  CargoInput,
  CargoPlanBoardLineDTO,
  CargoPlanChangeDTO,
  CargoPlanDTO,
  ChangeRequestDTO,
  ContractIntakeDTO,
  ContractPriceDTO,
  CredentialProviderDTO,
  CreditExposureRowDTO,
  CurrentUserDTO,
  DailyBalanceDTO,
  DataScopeCatalogueDTO,
  DecisionCaseCreateInputDTO,
  DecisionCaseDTO,
  DecisionCaseDecisionInputDTO,
  DecisionCaseEvidenceInputDTO,
  DecisionCaseSummaryDTO,
  DeliveryPerformanceDTO,
  DeskBriefDTO,
  DeskTodayDTO,
  DevLoginIdentityDTO,
  DisruptionDecisionDTO,
  DisruptionFrontierDTO,
  DisruptionFxQuery,
  DisruptionOptionDetailDTO,
  DisruptionOptionsDTO,
  EdgeDTO,
  EventStreamHandle,
  EventStreamStatus,
  ExplainSubject,
  ExplanationDTO,
  FacilityDTO,
  FetchWeatherForecastsOptions,
  FirmMarkDTO,
  FlowObsDTO,
  ForecastPointReadingDTO,
  ForecastReadEnvelopeDTO,
  ForecastReadMetaDTO,
  ForwardBalanceDTO,
  ForwardBalanceQuery,
  FourEyesWriteDTO,
  FreightRouteDTO,
  FundamentalsFlowsDTO,
  FundamentalsLngDTO,
  FundamentalsStorageDTO,
  FxRateDTO,
  GasDayReconciliationDTO,
  GasDayReconciliationFilters,
  OperationsTimelineDTO,
  GasForPowerDayDTO,
  GieConnectionTestDTO,
  GlossaryContextDTO,
  GlossaryTermDTO,
  GovernedSaveDTO,
  HealthDTO,
  HedgeApprovalInput,
  HedgeApprovalRowDTO,
  IntradayOpportunityDTO,
  JobDTO,
  LngObsDTO,
  LngTariffOperatorDTO,
  LngTerminalTariffDTO,
  LngTerminalTariffRegisterDTO,
  LngTerminalTermsDTO,
  LngTerminalTermsInput,
  LocalLoginDTO,
  MandateUsageRowDTO,
  MapSituationDTO,
  MarketContextProjectionDTO,
  MarketContextQuery,
  MarketDataLicenceDTO,
  MarketDataLicenceInput,
  MarketHubDTO,
  MarketObsDTO,
  MarketQuoteBarDTO,
  MarketQuoteBarsMeta,
  MarketQuotesMeta,
  MarketQuoteDTO,
  MarketSpreadDTO,
  MfaConfirmedDTO,
  MfaEnrolmentDTO,
  MfaStatusDTO,
  MonitoringAlertDTO,
  MonitoringAnalysisDTO,
  MonitoringSummaryDTO,
  NativeCapacityObsDTO,
  NativeFlowObsDTO,
  NativePhysicalFetchOptions,
  NewsCategory,
  NewsFilterInput,
  NewsItemDTO,
  NewsItemDetailDTO,
  NewsNoteDTO,
  NewsOutageDTO,
  NewsSourceDTO,
  NodeDTO,
  NominationScheduleResultDTO,
  NominationWindowReadDTO,
  NominationWindowRequestDTO,
  NormalizedMarketObsDTO,
  NotificationChannelDTO,
  NotificationChannelInput,
  NweBalanceDTO,
  OntologyDTO,
  OpportunityDetailDTO,
  OpportunityListDTO,
  OptimizationRunDTO,
  OrganisationSettingsDTO,
  OutageEventDTO,
  PipelineHealthDTO,
  PipelineOutageLinksDTO,
  PortfolioOptimizationRequestDTO,
  PortfolioOptimizationResultDTO,
  PortfolioPnlSnapshotDTO,
  PortfolioSnapshotProjectionDTO,
  PortfolioSnapshotQuery,
  PositionLadderDTO,
  PreferenceKey,
  PreferencesDTO,
  WorkspacePreferencePatch,
  ScreenLayoutsPatch,
  PriceConversionDTO,
  PublicationCalendarItemDTO,
  PublisherConsentDTO,
  ReportAudience,
  ReportCatalogueDTO,
  ReportFormat,
  ReportMetadataDTO,
  ReportPlanProposalDTO,
  ReportRequestDTO,
  ReportScheduleDTO,
  ReportSummaryDTO,
  ResolvedRateDTO,
  ResourcePoolOptionsDTO,
  ReviewContextProjectionDTO,
  ReviewContextQuery,
  ReviewDecisionDTO,
  ReviewDecisionInputDTO,
  RouteCandidateDTO,
  RouteEligibilityDTO,
  RouteRecommendationRequestDTO,
  RouteRecommendationResultDTO,
  RuntimeDbStatusDTO,
  RuntimeDependenciesDTO,
  RuntimeReleaseDTO,
  ScreenOrderObservationDTO,
  SellDownInput,
  SellDownPlanDTO,
  SetupViewDTO,
  SourceApprovalResultDTO,
  SourcePrecedenceDTO,
  SourceSystemDTO,
  SourceSystemWire,
  SpreadAnalysisDTO,
  SpreadLegInputDTO,
  SpreadRuleInputDTO,
  SpreadSeriesDTO,
  StorageDispatchRequestDTO,
  StorageDispatchResultDTO,
  StorageObsDTO,
  StorageTrajectoryDTO,
  SupplyCorridorsDTO,
  SupportReportDTO,
  SupportReportInput,
  TariffBookDTO,
  TariffEntriesViewDTO,
  TariffEntryDTO,
  TariffEntryRequestDTO,
  TariffPublicationDTO,
  TariffPublisherDTO,
  TariffYearDTO,
  TradingBookInput,
  TradingBooksDTO,
  TsoAccessPointDTO,
  TsoTariffsResultDTO,
  TypedContractInputDTO,
  UpstreamContractDTO,
  UpstreamContractInputDTO,
  UpstreamContractRevisionDTO,
  UpstreamContractRevisionListDTO,
  WatchedPublicationDTO,
} from "./types/index";
export type * from "./types/index";
export type * from "./cargoHypothetical";

export const CASH_VALUATION_LEG_CATEGORIES = [
  "cargo_purchase",
  "cargo_sale",
  "shipping",
  "transport",
  "regas",
  "storage",
  "fuel",
  "demurrage",
  "boil_off",
  "other",
] as const;


const DEFAULT_BROWSER_BASE = "/api";
const REFERENCE_NETWORK_READ_LIMIT = "2000";
export const API_BASE_STORAGE_KEY = "eurogas.settings.api_base_url";
export const API_TOKEN_STORAGE_KEY = "eurogas.settings.api_token";
export const PRINCIPAL_STORAGE_KEY = "eurogas.settings.operator_principal";
const envBase = import.meta.env.VITE_EUROGAS_API_BASE_URL as string | undefined;
let currentCsrfToken = "";

/** The CSRF token for cookie-authenticated mutations (the session itself is the HttpOnly cookie). */
export function setCsrfToken(csrfToken: string): void {
  currentCsrfToken = csrfToken.trim();
}

export function hasCsrfToken(): boolean {
  return Boolean(currentCsrfToken);
}

export function configuredApiToken(): string {
  try {
    return (localStorage.getItem(API_TOKEN_STORAGE_KEY) ?? "").trim();
  } catch {
    return "";
  }
}

export function configuredOperatorPrincipal(): string {
  try {
    return (localStorage.getItem(PRINCIPAL_STORAGE_KEY) ?? "").trim();
  } catch {
    return "";
  }
}

export function saveApiAuth(token: string, principal: string): void {
  const normalizedToken = token.trim();
  const normalizedPrincipal = principal.trim();
  try {
    if (normalizedToken) {
      localStorage.setItem(API_TOKEN_STORAGE_KEY, normalizedToken);
    } else {
      localStorage.removeItem(API_TOKEN_STORAGE_KEY);
    }
    if (normalizedPrincipal) {
      localStorage.setItem(PRINCIPAL_STORAGE_KEY, normalizedPrincipal);
    } else {
      localStorage.removeItem(PRINCIPAL_STORAGE_KEY);
    }
  } catch {
    // storage unavailable: auth simply stays unconfigured
  }
}

/**
 * Drop every client-held credential: the stored API token, the stored operator
 * principal and the in-memory CSRF token. Preferences without
 * secrets (theme, language, map tiles, API base URL) are deliberately kept.
 */
export function clearStoredAuth(): void {
  currentCsrfToken = "";
  try {
    localStorage.removeItem(API_TOKEN_STORAGE_KEY);
    localStorage.removeItem(PRINCIPAL_STORAGE_KEY);
  } catch {
    // storage unavailable: nothing stored can survive this call
  }
}

export function authHeaders(): Record<string, string> {
  const headers: Record<string, string> = {};
  const token = configuredApiToken();
  if (token) headers["Authorization"] = `Bearer ${token}`;
  const principal = configuredOperatorPrincipal();
  if (principal) headers["X-Eurogas-Principal"] = principal;
  if (currentCsrfToken) headers["X-Eurogas-CSRF"] = currentCsrfToken;
  return headers;
}


/**
 * Reads in flight at once, across the whole client. A browser opens at most six connections to one
 * HTTP/1.1 origin (the dev server, a preview, a plain reverse proxy), and the API runs one worker
 * with a small thread pool; beyond that requests wait unseen while their callers' timers run, so a
 * page that issues its own reads beside the workspace batch used to time the batch's reads out
 * before they had started. Reads wait here instead, and are told when they leave (`onDispatch`).
 * One connection stays free for the live stream and the writes, which do not wait.
 *
 * Who goes first. A read the user just asked for (`"user"`: the what-if, a cargo question, a detail
 * opened, a refresh pressed) never waits behind the page's own refreshes (`"background"`):
 * - queued user reads leave before queued background reads, whatever their arrival order;
 * - background reads may hold at most `BACKGROUND_LANES` of the lanes, so `MAX_READS_IN_FLIGHT -
 *   BACKGROUND_LANES` lane is always free for a user read, however many refreshes are in flight;
 * - a background read is not starved: one that has waited `BACKGROUND_PROMOTION_MS` is granted on
 *   every second lane given back, ahead of user reads queued behind it (bounded wait, not unfair);
 * - the total in flight stays `MAX_READS_IN_FLIGHT`: priorities order the wait, they add no
 *   connection.
 */
export const MAX_READS_IN_FLIGHT = 5;
/** Lanes background reads may hold at once; the rest are kept for the user's own reads. */
export const BACKGROUND_LANES = 4;
/** A background read that waited this long is no longer overtaken by every user read. */
export const BACKGROUND_PROMOTION_MS = 8_000;
/** A read holds its lane at most this long; a read the server never answers cannot block the rest. */
export const READ_LANE_LEASE_MS = 30_000;

export type ReadPriority = "user" | "background";

interface LaneWaiter {
  priority: ReadPriority;
  since: number;
  grant: () => void;
}

/** The waiter behind each lane promise, so a user's join of a queued background read can promote it. */
const waiterOfLane = new WeakMap<Promise<unknown>, LaneWaiter>();

let readsInFlight = 0;
let backgroundInFlight = 0;
let lastQueueGrantWasUser = false;
const userQueue: LaneWaiter[] = [];
const backgroundQueue: LaneWaiter[] = [];

/** The next read's priority while a user action is being started (see `asUser`). */
let intent: ReadPriority | null = null;

/**
 * Start a request the user just asked for: every read it sends before its first `await` is a user
 * read (`api.wholeBookWhatIf(...)`, `api.positionLadder(...)`), so it leaves ahead of background
 * refreshes. Reads sent later by other code are unaffected.
 */
export function asUser<T>(start: () => T): T {
  const previous = intent;
  intent = "user";
  try {
    return start();
  } finally {
    intent = previous;
  }
}

/** The priority a read gets: what its caller said, else the user action being started, else background. */
function priorityOf(options: { priority?: ReadPriority } | undefined, fallback: ReadPriority = "background"): ReadPriority {
  return options?.priority ?? intent ?? fallback;
}

function abortError(): Error {
  return typeof DOMException === "function"
    ? new DOMException("The read was aborted while it waited for a lane.", "AbortError")
    : Object.assign(new Error("The read was aborted while it waited for a lane."), { name: "AbortError" });
}

function laneNow(): number {
  return Date.now();
}

function leave(waiter: LaneWaiter): void {
  for (const queue of [userQueue, backgroundQueue]) {
    const index = queue.indexOf(waiter);
    if (index !== -1) queue.splice(index, 1);
  }
}

/** Give the free lanes to waiters: user reads first, a long-waiting background read every other time. */
function pumpLanes(): void {
  while (readsInFlight < MAX_READS_IN_FLIGHT) {
    const oldestBackground = backgroundInFlight < BACKGROUND_LANES ? backgroundQueue[0] : undefined;
    const aged = oldestBackground !== undefined && laneNow() - oldestBackground.since >= BACKGROUND_PROMOTION_MS;
    let next: LaneWaiter | undefined;
    if (userQueue.length > 0 && !(aged && lastQueueGrantWasUser)) next = userQueue[0];
    else next = oldestBackground;
    if (!next) return;
    lastQueueGrantWasUser = next.priority === "user";
    leave(next);
    next.grant();
  }
}

/**
 * Wait for a read lane; the returned function gives it back (once, however often it is called).
 * A caller that names no priority is a direct request (`"user"`); the client's own GETs say
 * which they are.
 */
export function acquireReadLane(signal?: AbortSignal, priority: ReadPriority = "user"): Promise<() => void> {
  let waiterRef: LaneWaiter | undefined;
  const lane = new Promise<() => void>((resolve, reject) => {
    const waiter: LaneWaiter = { priority, since: laneNow(), grant: () => undefined };
    waiterRef = waiter;
    waiter.grant = () => {
      signal?.removeEventListener("abort", onAbort);
      readsInFlight += 1;
      const held = waiter.priority;
      if (held === "background") backgroundInFlight += 1;
      let released = false;
      const release = () => {
        if (released) return;
        released = true;
        if (lease !== undefined) clearTimeout(lease);
        readsInFlight -= 1;
        if (held === "background") backgroundInFlight -= 1;
        pumpLanes();
      };
      // (A sandbox without timers, as some tests load this module, simply holds no lease.)
      const lease = typeof setTimeout === "function" ? setTimeout(release, READ_LANE_LEASE_MS) : undefined;
      resolve(release);
    };
    const onAbort = () => {
      leave(waiter);
      reject(abortError());
    };
    const free = readsInFlight < MAX_READS_IN_FLIGHT && (priority === "user" || backgroundInFlight < BACKGROUND_LANES);
    // A free lane is granted even to an aborted read: fetch itself then answers the abort.
    if (free && (priority === "user" ? userQueue.length === 0 : backgroundQueue.length === 0)) {
      waiter.grant();
      return;
    }
    if (signal?.aborted) {
      reject(abortError());
      return;
    }
    signal?.addEventListener("abort", onAbort, { once: true });
    (priority === "user" ? userQueue : backgroundQueue).push(waiter);
  });
  if (waiterRef) waiterOfLane.set(lane, waiterRef);
  return lane;
}

/** A read already waiting for a lane is now wanted by the user: it moves up (a no-op once granted). */
export function promoteReadLane(lane: Promise<unknown>): void {
  const waiter = waiterOfLane.get(lane);
  if (!waiter || waiter.priority === "user") return;
  const index = backgroundQueue.indexOf(waiter);
  if (index === -1) return;
  backgroundQueue.splice(index, 1);
  waiter.priority = "user";
  userQueue.push(waiter);
  pumpLanes();
}

function requestInit(init: RequestInit = {}): RequestInit {
  return {
    ...init,
    credentials: "include",
    headers: { ...authHeaders(), ...(init.headers as Record<string, string> | undefined) },
  };
}

export function defaultApiBaseUrl(): string {
  return (envBase?.trim() || DEFAULT_BROWSER_BASE).replace(/\/$/, "");
}

export function normalizeApiBaseUrl(value: string): string {
  const trimmed = value.trim().replace(/\/$/, "");
  if (trimmed === "/api") return trimmed;

  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    throw new Error("Backend API URL must be /api or an absolute URL ending in /api.");
  }
  const loopback = parsed.hostname === "127.0.0.1" || parsed.hostname === "localhost";
  if (parsed.protocol !== "https:" && !(loopback && parsed.protocol === "http:")) {
    throw new Error("Remote backend API URLs must use HTTPS.");
  }
  if (!parsed.pathname.replace(/\/$/, "").endsWith("/api")) {
    throw new Error("Backend API URL must end in /api.");
  }
  parsed.search = "";
  parsed.hash = "";
  return parsed.toString().replace(/\/$/, "");
}

export function configuredApiBaseUrl(): string {
  const fallback = defaultApiBaseUrl();
  try {
    const stored = localStorage.getItem(API_BASE_STORAGE_KEY);
    return stored ? normalizeApiBaseUrl(stored) : fallback;
  } catch {
    return fallback;
  }
}

/**
 * Whether the shared live-stream worker (`public/live-stream-worker.js`) may carry the stream:
 * only the default transport, a same-origin `/api` base with no deployment API token. The
 * worker opens a cookie-only `EventSource` at `/api`; it cannot send the bearer header or reach
 * another backend, so any other configuration reads the stream through `openEventStream`.
 * Pure: the base and token are passed in.
 */
export function sharedLiveStreamAllowed(apiBase: string, apiToken: string): boolean {
  return apiBase === DEFAULT_BROWSER_BASE && apiToken.trim() === "";
}

/** `sharedLiveStreamAllowed` for the transport this client is configured with right now. */
export function canUseSharedLiveStream(): boolean {
  return sharedLiveStreamAllowed(configuredApiBaseUrl(), configuredApiToken());
}

export function saveApiBaseUrl(value: string): string {
  const normalized = normalizeApiBaseUrl(value);
  localStorage.setItem(API_BASE_STORAGE_KEY, normalized);
  return normalized;
}

export function clearApiBaseUrl(): string {
  localStorage.removeItem(API_BASE_STORAGE_KEY);
  return defaultApiBaseUrl();
}

let serverAnswerObserver: ((ok: boolean) => void) | null = null;

/** Hear whether each API request reached the server (app/data/connection.ts). */
export function observeServerAnswers(observer: ((ok: boolean) => void) | null): void {
  serverAnswerObserver = observer;
}

/**
 * `fetch` for the API, reporting each answer to the connection store (app/data/connection.ts):
 * a network failure or a 502/504 from the proxy in front of the API means the server is not
 * answering; any other answer means it is. An aborted request says nothing either way.
 */
async function trackedFetch(input: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(input, init);
  } catch (error) {
    if ((error as { name?: unknown } | null)?.name !== "AbortError") serverAnswerObserver?.(false);
    throw error;
  }
  serverAnswerObserver?.(response.status !== 502 && response.status !== 504);
  return response;
}

/** `/api/health` without reporting it: the connection store's probe reports its own outcome. */
export async function probeHealth(): Promise<HealthDTO> {
  return parseResponse<HealthDTO>(await fetch(apiUrl("/health"), requestInit()));
}

function apiUrl(path: string): string {
  return apiUrlForBase(configuredApiBaseUrl(), path);
}

function apiUrlForBase(base: string, path: string): string {
  return new URL(`${base}${path}`, window.location.origin).toString();
}

/**
 * Server-sent events over fetch, for credentials that must stay in headers. Reconnects after
 * a dropped connection (as EventSource does) until closed; a refusal is reported, not retried.
 */
function openHeaderEventStream(
  path: string,
  handlers: Record<string, (data: unknown) => void>,
  onStatus?: (status: EventStreamStatus) => void,
): EventStreamHandle {
  const controller = new AbortController();
  let closed = false;
  let retry: ReturnType<typeof setTimeout> | undefined;
  const connect = async () => {
    try {
      const response = await trackedFetch(apiUrl(path), requestInit({ signal: controller.signal, headers: { Accept: "text/event-stream" } }));
      if (!response.ok || !response.body) {
        void response.body?.cancel();
        if (!closed) onStatus?.("refused");
        return;
      }
      onStatus?.("open");
      // Loaded on first use: only header-authenticated callers read streams this way.
      const { dispatchSseBlock } = await import("./sse");
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let boundary = buffer.search(/\r?\n\r?\n/);
        while (boundary !== -1) {
          dispatchSseBlock(buffer.slice(0, boundary), handlers);
          buffer = buffer.slice(buffer.slice(boundary).match(/^\r?\n\r?\n/)![0].length + boundary);
          boundary = buffer.search(/\r?\n\r?\n/);
        }
      }
      throw new Error("stream ended");
    } catch {
      if (closed) return;
      onStatus?.("error");
      retry = setTimeout(() => void connect(), 5000);
    }
  };
  void connect();
  return {
    close: () => {
      closed = true;
      if (retry) clearTimeout(retry);
      controller.abort();
    },
  };
}

export function openEventStream(
  path: string,
  handlers: Record<string, (data: unknown) => void>,
  onStatus?: (status: EventStreamStatus) => void,
): EventStreamHandle {
  // The deployment API token is refused in a URL (security review H3: query strings reach
  // access logs) and EventSource cannot set headers, so a configured token reads the stream
  // through fetch and a header.
  if (configuredApiToken()) {
    return openHeaderEventStream(path, handlers, onStatus);
  }
  // A browser session is a same-origin cookie, which EventSource sends by itself.
  const url = new URL(apiUrl(path), window.location.origin);
  const source = new EventSource(url.toString(), { withCredentials: true });
  let opened = false;
  source.onopen = () => {
    opened = true;
    onStatus?.("open");
  };
  // An answer that is not a stream (a 429, a 5xx) closes the EventSource for good before it
  // ever opened; a dropped connection leaves it reconnecting.
  source.onerror = () => onStatus?.(!opened && source.readyState === EventSource.CLOSED ? "refused" : "error");
  for (const [event, handler] of Object.entries(handlers)) {
    source.addEventListener(event, (message: MessageEvent) => {
      let data: unknown = message.data;
      try {
        data = JSON.parse(message.data as string);
      } catch {
        // keep raw text for non-JSON events
      }
      handler(data);
    });
  }
  return { close: () => source.close() };
}

function errorDetail(payload: unknown, fallback: string): string {
  if (!payload || typeof payload !== "object" || !("detail" in payload)) return fallback;
  const detail = (payload as { detail: unknown }).detail;
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object") {
    // The backend error envelope carries a machine code and a human message; the
    // code is surfaced first so the UI can localise it, the message stays visible
    // as the explanation. Auth failures report the code under `error`.
    const structured = detail as { message?: unknown; code?: unknown; error?: unknown };
    const message = typeof structured.message === "string" ? structured.message : "";
    const code =
      typeof structured.code === "string"
        ? structured.code
        : typeof structured.error === "string"
          ? structured.error
          : "";
    if (code && message) return `${code} — ${message}`;
    if (code) return code;
    if (message) return message;
  }
  return fallback;
}

/**
 * An HTTP error envelope: the status plus the machine-readable ``detail`` body.
 *
 * The message stays byte-identical to the previous plain ``Error`` (callers and
 * the identity gate classify it by its ``API <status>:`` prefix), while the raw
 * ``detail`` is retained so a governed surface can render the backend's own
 * structured issues instead of re-parsing the flattened message.
 */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;
  /**
   * The whole error body, envelope included.
   *
   * The backend writes the stable code, family, severity, recoverability, message key,
   * action key and correlation id at the **top level** of the body and passes the
   * endpoint's own `detail` through unchanged beside them. Keeping the complete body is
   * what lets a surface explain a failure through the product error taxonomy instead of
   * reporting every one of them as a generic error (`describeFailure` in
   * `app/experience/errorPresentation.ts` reads this field first).
   */
  readonly body: unknown;

  constructor(message: string, status: number, detail: unknown, body: unknown = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.body = body;
  }
}

export async function apiOutcome<T>(
  operation: () => Promise<ApiResponse<T>>,
): Promise<ApiOutcomeDTO<T>> {
  try {
    return { ok: true, data: (await operation()).data };
  } catch (error) {
    if (error instanceof ApiError) {
      return {
        ok: false,
        failure: {
          status: error.status,
          detail: error.detail,
          body: error.body,
          message: error.message,
        },
      };
    }
    throw error;
  }
}

async function parseResponse<T>(res: Response): Promise<T> {
  const body = await res.text();
  const contentType = res.headers.get("content-type") ?? "";
  const looksJson = contentType.includes("json") || body.trimStart().startsWith("{") || body.trimStart().startsWith("[");
  let payload: unknown = null;
  if (looksJson && body) {
    try {
      payload = JSON.parse(body);
    } catch {
      throw new ApiError(`API ${res.status}: invalid JSON response.`, res.status, null);
    }
  }
  if (!res.ok) {
    const detail = errorDetail(payload, res.statusText || "request failed");
    throw new ApiError(
      `API ${res.status}: ${detail}`,
      res.status,
      payload && typeof payload === "object" && "detail" in payload
        ? (payload as { detail: unknown }).detail
        : payload,
      // The envelope travels whole: the taxonomy fields sit beside `detail`, and a
      // surface that only kept `detail` would report every failure as generic.
      payload,
    );
  }
  if (!looksJson || payload === null) {
    throw new ApiError(
      `API ${res.status}: expected JSON but received ${contentType || "an unknown content type"}.`,
      res.status,
      null,
    );
  }
  return payload as T;
}

export async function testApiBaseUrl(value: string): Promise<HealthDTO> {
  const normalized = normalizeApiBaseUrl(value);
  return parseResponse<HealthDTO>(
    await fetch(apiUrlForBase(normalized, "/health"), requestInit()),
  );
}

/** Query parameters of `GET /api/news`: only the filters set. */
function newsParams(filters: NewsFilterInput): Record<string, string> {
  const params: Record<string, string> = {};
  if (filters.hub) params.hub = filters.hub;
  if (filters.country) params.country = filters.country;
  if (filters.type) params.type = filters.type;
  if (filters.source) params.source = filters.source;
  if (filters.mine) params.mine = "true";
  if (filters.category?.length) params.category = filters.category.join(",");
  if (filters.order) params.order = filters.order;
  if (filters.limit) params.limit = String(filters.limit);
  return params;
}

/** The board's quote read: series per page and the most pages one read follows. */
const MARKET_QUOTE_PAGE_SIZE = 500;
const MARKET_QUOTE_PAGES = 6;
/** A price history read: rows per page and the most pages one read follows. */
const HISTORY_PAGE_SIZE = 1000;
const HISTORY_PAGES = 8;
/** A day's stored quotes of one product: rows per page and the most pages one read follows. */
const QUOTE_HISTORY_PAGE_SIZE = 2000;
const QUOTE_HISTORY_PAGES = 4;

async function get<T, M = ApiMeta>(
  path: string,
  params?: Record<string, string> | URLSearchParams,
  options: ApiRequestOptions = {},
): Promise<ApiResponse<T, M>> {
  const url = new URL(apiUrl(path));
  if (params instanceof URLSearchParams) {
    params.forEach((value, key) => url.searchParams.append(key, value));
  } else if (params) {
    Object.entries(params).forEach(([k, v]) => { if (v) url.searchParams.set(k, v); });
  }
  const key = url.toString();
  const priority = priorityOf(options);
  if (options.signal) {
    // A caller that can abort owns its request: its own signal goes to fetch as it is, and nothing
    // joins it (a joiner would be answered by a request its owner may cancel).
    const release = await acquireReadLane(options.signal, priority);
    try {
      options.onDispatch?.();
      const res = await trackedFetch(key, requestInit({ signal: options.signal }));
      const parsed = await parseResponse<ApiResponse<T, M>>(res);
      responseMetaObserver?.(path, (parsed as { meta?: unknown } | null)?.meta);
      return parsed;
    } finally {
      release();
    }
  }
  // Reads nobody can abort (the page's own refreshes) share: the same read already queued or in
  // flight answers a second asker, so two panels asking within one wait send one request. A user
  // joining a read that still waits behind background reads moves it up.
  const shared = inFlightReads.get(key) ?? startSharedRead<ApiResponse<T, M>>(key, path, priority);
  if (priority === "user") promoteReadLane(shared.lane);
  options.onDispatch && (shared.dispatched ? options.onDispatch() : shared.onDispatch.push(options.onDispatch));
  return shared.promise as Promise<ApiResponse<T, M>>;
}

interface SharedRead<R = unknown> {
  promise: Promise<R>;
  lane: Promise<unknown>;
  dispatched: boolean;
  onDispatch: Array<() => void>;
}

const inFlightReads = new Map<string, SharedRead>();

function startSharedRead<R>(key: string, path: string, priority: ReadPriority): SharedRead<R> {
  const lane = acquireReadLane(undefined, priority);
  const shared: SharedRead<R> = { lane, dispatched: false, onDispatch: [], promise: undefined as unknown as Promise<R> };
  shared.promise = (async () => {
    const release = await lane;
    try {
      shared.dispatched = true;
      for (const told of shared.onDispatch.splice(0)) told();
      const res = await trackedFetch(key, requestInit());
      const parsed = await parseResponse<R>(res);
      responseMetaObserver?.(path, (parsed as { meta?: unknown } | null)?.meta);
      return parsed;
    } finally {
      release();
      if (inFlightReads.get(key) === shared) inFlightReads.delete(key);
    }
  })();
  inFlightReads.set(key, shared as SharedRead);
  return shared;
}

let responseMetaObserver: ((path: string, meta: unknown) => void) | null = null;

/** Hear every GET answer's meta (app/data/viewFreshness.ts names kept answers being recomputed). */
export function observeResponseMeta(observer: ((path: string, meta: unknown) => void) | null): void {
  responseMetaObserver = observer;
}

/**
 * Download a report read as CSV, Excel or PDF (`format=`) with the caller's credentials, and
 * save it under the file name the server chose. Every format holds the same rows.
 */
export async function downloadReport(
  path: string,
  params: Record<string, string> = {},
  format: ReportFormat = "csv",
): Promise<void> {
  const url = new URL(apiUrl(path));
  Object.entries({ ...params, format }).forEach(([k, v]) => { if (v) url.searchParams.set(k, v); });
  const response = await trackedFetch(url.toString(), requestInit());
  if (!response.ok) throw new Error(`export failed (${response.status})`);
  const disposition = response.headers.get("content-disposition") ?? "";
  const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? `eurogas-nexus-report.${format}`;
  const link = document.createElement("a");
  link.href = URL.createObjectURL(await response.blob());
  link.download = name;
  link.click();
  URL.revokeObjectURL(link.href);
}

/** Save text the server answered as a file (an ETRM ticket) under the name it chose. */
export function saveTextFile(content: string, fileName: string, mediaType = "text/csv;charset=utf-8"): void {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([content], { type: mediaType }));
  link.download = fileName;
  link.click();
  URL.revokeObjectURL(link.href);
}

/** A stored market report's self-contained HTML, read with the caller's credentials. */
export async function fetchReportHtml(reportId: string): Promise<string> {
  const response = await trackedFetch(apiUrl(`/reports/market/${encodeURIComponent(reportId)}/html`), requestInit());
  if (!response.ok) throw new Error(`report ${response.status}`);
  return response.text();
}

/**
 * Send a contract PDF to intake and get back a draft for review; nothing is stored.
 * The body is the file itself, so no form-data parser is needed on the server.
 */
export async function intakeContractPdf(file: File): Promise<ContractIntakeDTO> {
  const url = new URL(apiUrl("/contracts/intake"));
  url.searchParams.set("file_name", file.name);
  const response = await trackedFetch(url.toString(), requestInit({
    method: "POST",
    headers: { "Content-Type": "application/pdf" },
    body: file,
  }));
  const parsed = await parseResponse<ApiResponse<ContractIntakeDTO>>(response);
  return parsed.data;
}

/** What the server made of a dictated clip (`POST /api/analysis/transcribe`). */
export interface TranscriptionDTO {
  outcome: "answered" | "skipped" | "refused" | "failed";
  reason: string;
  text: string | null;
  language: string | null;
  provider: string | null;
  model: string | null;
  seconds: number | null;
}

/**
 * Send a dictated clip to be turned into text by the installation's own AI provider. The body is
 * the clip itself (no form-data parser on the server); nothing is kept. The text comes back for
 * the person to check: nothing is asked with it here.
 */
export async function transcribeSpeech(clip: Blob, seconds: number, signal?: AbortSignal): Promise<TranscriptionDTO> {
  const url = new URL(apiUrl("/analysis/transcribe"));
  url.searchParams.set("seconds", String(Math.round(seconds * 10) / 10));
  const response = await trackedFetch(url.toString(), requestInit({
    method: "POST",
    headers: { "Content-Type": clip.type || "audio/webm" },
    body: clip,
    signal,
  }));
  const parsed = await parseResponse<ApiResponse<TranscriptionDTO>>(response);
  return parsed.data;
}

/** The reconciliation's filters as query parameters, leaving out what is not set. */
export function reconciliationParams(filters: GasDayReconciliationFilters): Record<string, string> {
  const params: Record<string, string> = {};
  if (filters.hub) params.hub = filters.hub;
  if (filters.counterparty) params.counterparty = filters.counterparty;
  if (filters.kind) params.kind = filters.kind;
  if (filters.breaks_only) params.breaks_only = "true";
  return params;
}

/** The deal blotter's filters as query parameters, leaving out what is not set. */
export function dealBlotterParams(filters: DealBlotterFilters): Record<string, string> {
  const params: Record<string, string> = { day: filters.day };
  if (filters.trader) params.trader = filters.trader;
  if (filters.hub) params.hub = filters.hub;
  if (filters.venue) params.venue = filters.venue;
  return params;
}

/** CSV download, kept for callers that offer only CSV. */
export function downloadReportCsv(path: string, params: Record<string, string> = {}): Promise<void> {
  return downloadReport(path, params, "csv");
}

/**
 * Told before every write (POST/PUT/PATCH/DELETE): the read cache marks its answers stale
 * (app/data/readCache.ts, wired by the shell). A listener, so this module imports nothing more.
 */
const apiWriteListeners = new Set<() => void>();

export function onApiWrite(listener: () => void): () => void {
  apiWriteListeners.add(listener);
  return () => {
    apiWriteListeners.delete(listener);
  };
}

function notifyApiWrite(): void {
  for (const listener of apiWriteListeners) listener();
}

async function patch<T>(path: string, body: unknown): Promise<ApiResponse<T>> {
  // A write may change what any read answers: kept answers are refreshed on next view.
  notifyApiWrite();
  const response = await trackedFetch(apiUrl(path), requestInit({
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }));
  return parseResponse<ApiResponse<T>>(response);
}

async function del<T>(path: string): Promise<ApiResponse<T>> {
  // A write may change what any read answers: kept answers are refreshed on next view.
  notifyApiWrite();
  const response = await trackedFetch(apiUrl(path), requestInit({ method: "DELETE" }));
  return parseResponse<ApiResponse<T>>(response);
}

/**
 * Personal choices that change how the interface looks or lays out and nothing a read answers:
 * saving one is not a reason to call every kept answer stale (the read cache, app/data/readCache.ts).
 * Without this, choosing a theme marked every kept read stale and each page read again on its
 * next view, over a server that may take seconds to answer. Language is not here: some answers are
 * worded by the server. Everything not named here (a start page, the market view, the strip's
 * thresholds, an organisation default) can change what a read answers and stays a write.
 */
export const PRESENTATION_PREFERENCE_KEYS: ReadonlySet<string> = new Set([
  "theme",
  "density",
  "pnl_colors",
  "time_zone",
  "market_board_layout",
  "hints_seen",
  "strip_hidden",
  "screen_layouts",
]);

/** Whether a preferences patch holds only {@link PRESENTATION_PREFERENCE_KEYS}. */
export function isPresentationPatch(patch: object): boolean {
  const keys = Object.keys(patch);
  return keys.length > 0 && keys.every((key) => PRESENTATION_PREFERENCE_KEYS.has(key));
}

async function put<T>(path: string, body: unknown, { quiet = false }: { quiet?: boolean } = {}): Promise<ApiResponse<T>> {
  // A write may change what any read answers: kept answers are refreshed on next view. A write the
  // caller says changes no answer (a presentation choice) does not say so.
  if (!quiet) notifyApiWrite();
  const response = await trackedFetch(apiUrl(path), requestInit({
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }));
  return parseResponse<ApiResponse<T>>(response);
}

async function deleteWithBody<T>(path: string, body: unknown): Promise<ApiResponse<T>> {
  // A write may change what any read answers: kept answers are refreshed on next view.
  notifyApiWrite();
  const response = await trackedFetch(apiUrl(path), requestInit({
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }));
  return parseResponse<ApiResponse<T>>(response);
}

async function post<T, M = ApiMeta>(path: string, body: unknown, options: ApiRequestOptions = {}): Promise<ApiResponse<T, M>> {
  // A write may change what any read answers: kept answers are refreshed on next view.
  notifyApiWrite();
  const res = await trackedFetch(apiUrl(path), requestInit({
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: options.signal,
  }));
  return parseResponse<ApiResponse<T, M>>(res);
}

/**
 * Send a file's bytes as the request body (an exchange export, an ETRM export), with query
 * parameters; the server reads the body as the file, so no form-data parser is needed.
 */
async function postFile<T, M = ApiMeta>(
  path: string,
  file: Blob,
  params: Record<string, string> = {},
  contentType = "text/csv",
): Promise<ApiResponse<T, M>> {
  notifyApiWrite();
  const url = new URL(apiUrl(path));
  Object.entries(params).forEach(([k, v]) => { if (v) url.searchParams.set(k, v); });
  const response = await fetch(url.toString(), requestInit({
    method: "POST",
    headers: { "Content-Type": contentType },
    body: file,
  }));
  return parseResponse<ApiResponse<T, M>>(response);
}

/**
 * A read sent as POST because its question does not fit a query string (a list of prices to
 * convert). It changes nothing on the server, so kept answers stay valid: no write notice.
 */
async function postRead<T, M = ApiMeta>(path: string, body: unknown, options: ApiRequestOptions = {}): Promise<ApiResponse<T, M>> {
  // A read waits for a lane like every GET: sent beside the page's own reads it would otherwise
  // queue unseen in the browser's connection pool, with no sign of it on the server.
  // A read sent as POST is the user's own question (the what-if, the ask box, a conversion): it
  // leaves ahead of the page's background refreshes unless its caller says otherwise.
  const release = await acquireReadLane(options.signal, priorityOf(options, "user"));
  try {
    options.onDispatch?.();
    const res = await trackedFetch(apiUrl(path), requestInit({
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: options.signal,
    }));
    return await parseResponse<ApiResponse<T, M>>(res);
  } finally {
    release();
  }
}

// --- Types ---

export type {
  AssignTradeInput,
  AssignTradeResultDTO,
  CloseDayInput,
  CloseDayResultDTO,
  DealBlotterDTO,
  DealBlotterFilters,
  DealFormatsDTO,
  DealImportDTO,
  DealPnlDTO,
  DealRowDTO,
  EtrmBookingsDTO,
  EtrmBookingsImportDTO,
  EtrmTicketDTO,
  ManualDealInput,
  ManualDealResultDTO,
  OpenDifferenceDTO,
  PackScheduleDTO,
  PackScheduleInput,
  TakeBookingResultDTO,
} from "./deals";

const SOURCE_CATEGORY_BY_SYSTEM: Record<string, string> = {
  ARGUS: "price",
  BBL: "tariff",
  CNMCENAGAS: "tariff",
  DEEPSEEK: "ai",
  ECB: "fx",
  EEX: "price",
  EEX_SIM: "price",
  ENTSOG: "infrastructure",
  FLUXYSBELGIUM: "tariff",
  GERMANTSO: "tariff",
  GIE: "infrastructure",
  GTS: "tariff",
  ICE_OCM: "price",
  ICE_OCM_SIM: "price",
  ICIS: "price",
  ICIS_SIM: "price",
  IUK: "tariff",
  KPLER: "price",
  NATRAN: "tariff",
  NATIONALGASNTS: "tariff",
  NATIONAL_GAS_NTS: "tariff",
  PLATTS: "price",
  TRAYPORT: "price",
  TRAYPORT_SIM: "price",
  WEATHER: "weather",
};

const SOURCE_CATEGORY_LABELS: Record<string, string> = {
  ai: "LLM",
  fx: "FX",
  infrastructure: "Infrastructure",
  price: "Prices",
  tariff: "TSO Tariffs",
  weather: "Weather",
};

const SIMULATED_PRICE_SOURCE_SYSTEMS = ["EEX_Sim", "ICE_OCM_Sim", "Trayport_Sim", "ICIS_Sim"];

/**
 * A source's record count as sent: null is the server saying it could not count (the read
 * failed), kept unknown rather than read as 0; an absent field (an older server) is 0.
 */
function parseRecordCount(value: unknown): number | null {
  if (value === null) return null;
  const count = Number(value ?? 0);
  return Number.isFinite(count) ? count : null;
}

function sourceSystemKey(value: string): string {
  return value.trim().toUpperCase().replace(/[\s-]+/g, "_");
}

function asStringArray(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string" && item.trim().length > 0)
    : [];
}

function normalizeSourceSystem(raw: SourceSystemWire): SourceSystemDTO {
  const sourceSystem = raw.source_system?.trim() || "Unknown";
  const sourceKey = sourceSystemKey(sourceSystem);
  const category = raw.category || SOURCE_CATEGORY_BY_SYSTEM[sourceKey] || "price";
  const credentialRequirements = asStringArray(raw.credential_requirements);
  const credentialRequired = credentialRequirements.length > 0;
  // null is the server saying the count read failed: keep it unknown, never 0.
  const liveRecordCount = parseRecordCount(raw.live_record_count);
  const hasLiveRecords = (liveRecordCount ?? 0) > 0;
  const status = raw.status || (hasLiveRecords ? "active" : "registered");
  const credentialState = raw.credential_state || (credentialRequired ? "missing" : "not_required");
  const connectivityStatus = raw.connectivity_status ||
    (credentialState === "missing"
      ? "needs_credential"
      : hasLiveRecords
        ? "active"
        : status);
  const diagnostics = asStringArray(raw.diagnostics);
  const previewSubstituteStatus = raw.preview_substitute_status ?? null;
  const previewSubstituteRecordCount = Number(raw.preview_substitute_record_count ?? 0);
  const operationalStatus = raw.operational_status ||
    (connectivityStatus === "active"
      ? "active"
      : previewSubstituteStatus === "active" && previewSubstituteRecordCount > 0
        ? "active_simulated"
        : connectivityStatus);
  const workflowReady = raw.workflow_ready ?? ["active", "active_simulated"].includes(operationalStatus);

  return {
    source_id: raw.source_id || `src-${sourceKey.toLowerCase().replace(/_/g, "-")}`,
    source_system: sourceSystem,
    datasets: asStringArray(raw.datasets),
    status: connectivityStatus,
    description: raw.description || `${sourceSystem} data source.`,
    live_record_count: liveRecordCount,
    category,
    category_label: raw.category_label || SOURCE_CATEGORY_LABELS[category] || category,
    connectivity_status: connectivityStatus,
    operational_status: operationalStatus,
    workflow_ready: workflowReady,
    effective_source_system: raw.effective_source_system ??
      (operationalStatus === "active_simulated"
        ? raw.preview_substitute_source_system ?? sourceSystem
        : sourceSystem),
    effective_record_count: raw.effective_record_count !== undefined
      ? parseRecordCount(raw.effective_record_count)
      : operationalStatus === "active_simulated" ? previewSubstituteRecordCount : liveRecordCount,
    effective_last_success_at_utc: raw.effective_last_success_at_utc ?? raw.last_success_at_utc ?? null,
    entitlement_scope: raw.entitlement_scope || (credentialRequired ? "licensed" : "public"),
    freshness_expectation_minutes: Number(raw.freshness_expectation_minutes ?? 0),
    credential_requirements: credentialRequirements,
    credential_provider_id: raw.credential_provider_id ?? (credentialRequired ? sourceSystem : null),
    credential_state: credentialState,
    credential_status: raw.credential_status ?? null,
    credential_last_tested_at_utc: raw.credential_last_tested_at_utc ?? null,
    credential_last_test_status: raw.credential_last_test_status ?? null,
    preview_substitute_source_system: raw.preview_substitute_source_system ?? null,
    preview_substitute_status: previewSubstituteStatus,
    preview_substitute_record_count: previewSubstituteRecordCount,
    last_success_at_utc: raw.last_success_at_utc ?? null,
    last_failure_at_utc: raw.last_failure_at_utc ?? null,
    last_ingestion_status: raw.last_ingestion_status ?? null,
    last_ingestion_message: raw.last_ingestion_message ?? null,
    certification_stage:
      typeof raw.certification_stage === "string" && raw.certification_stage.trim()
        ? raw.certification_stage.trim()
        : "unverified",
    certification_allows_live: Boolean(raw.certification_allows_live),
    diagnostics: diagnostics.length > 0
      ? diagnostics
      : hasLiveRecords
        ? ["live_records_available"]
        : credentialState === "missing"
          ? ["credential_missing"]
          : ["no_records_in_runtime_db"],
    export_restrictions: asStringArray(raw.export_restrictions),
    scheduler_enabled: Boolean(raw.scheduler_enabled),
    circuit_state: typeof raw.circuit_state === "string" ? raw.circuit_state : null,
    next_run_at_utc: typeof raw.next_run_at_utc === "string" ? raw.next_run_at_utc : null,
    consecutive_failures: Number(raw.consecutive_failures ?? 0),
    freshness_state: typeof raw.freshness_state === "string" ? raw.freshness_state : null,
    source_age_seconds: typeof raw.source_age_seconds === "number" ? raw.source_age_seconds : null,
    certification_state: typeof raw.certification_state === "string" ? raw.certification_state : null,
    entitlement_state: typeof raw.entitlement_state === "string" ? raw.entitlement_state : null,
    adapter_version: typeof raw.adapter_version === "string" ? raw.adapter_version : null,
    // Carried through as the server sent them (they were dropped before, so the detail panel
    // never showed the freshness contract).
    ...(Array.isArray(raw.freshness_contract) ? { freshness_contract: raw.freshness_contract } : {}),
    ...(Array.isArray(raw.unresolved_identifiers) ? { unresolved_identifiers: raw.unresolved_identifiers } : {}),
    ...(raw.model_service !== undefined ? { model_service: raw.model_service } : {}),
    ...(raw.approval && typeof raw.approval === "object" ? { approval: raw.approval } : {}),
  };
}

function normalizeSourcesResponse(
  response: ApiResponse<SourceSystemWire[]>,
): ApiResponse<SourceSystemDTO[]> {
  return {
    ...response,
    data: response.data.map(normalizeSourceSystem),
  };
}

const NATIVE_PHYSICAL_TIMESTAMP_PATTERN =
  /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})$/;

/**
 * Parse a strict, timezone-aware ISO 8601 timestamp into an exact epoch instant.
 *
 * The backend expects aware datetimes and rejects naive ones, so the pattern
 * makes a `Z` or `+-HH:MM` zone mandatory. Calendar fields are checked here
 * instead of through `Date.parse`, which silently normalizes impossible dates
 * such as 2026-02-30. No clock/default is consulted: a range is only ever the
 * pair the caller supplied.
 *
 * The instant is integer epoch microseconds, not a JS number: modern epoch
 * milliseconds cannot distinguish a one-microsecond window, while the backend
 * compares Python datetimes at microsecond resolution. `datetime.fromisoformat`
 * truncates digits beyond six, so the fraction is padded/truncated to exactly
 * six digits before it is folded into the instant.
 */
function parseNativePhysicalTimestamp(
  value: unknown,
  label: "fromUtc" | "toUtc",
): { text: string; instant: bigint } {
  if (typeof value !== "string") {
    throw new Error(`${label} must be a string.`);
  }
  const match = NATIVE_PHYSICAL_TIMESTAMP_PATTERN.exec(value);
  if (!match) {
    throw new Error(
      `${label} must be an ISO 8601 timestamp with an explicit timezone (Z or +-HH:MM).`,
    );
  }

  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const hour = Number(match[4]);
  const minute = Number(match[5]);
  const second = Number(match[6]);
  const fraction = match[7] ?? "";
  const zone = match[8] ?? "";
  const leapYear = (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
  const daysInMonth =
    month === 2
      ? leapYear
        ? 29
        : 28
      : [4, 6, 9, 11].includes(month)
        ? 30
        : 31;
  if (
    year < 1 ||
    month < 1 ||
    month > 12 ||
    day < 1 ||
    day > daysInMonth ||
    hour > 23 ||
    minute > 59 ||
    second > 59
  ) {
    throw new Error(`${label} must be a valid calendar date and time.`);
  }

  let offsetMinutes = 0;
  if (zone !== "Z") {
    const offsetHour = Number(zone.slice(1, 3));
    const offsetMinute = Number(zone.slice(4, 6));
    if (offsetHour > 23 || offsetMinute > 59) {
      throw new Error(`${label} must use a valid explicit timezone offset.`);
    }
    offsetMinutes = (zone[0] === "-" ? -1 : 1) * (offsetHour * 60 + offsetMinute);
  }

  const instant = new Date(0);
  instant.setUTCFullYear(year, month - 1, day);
  instant.setUTCHours(hour, minute, second, 0);
  // Match the backend exactly: the first six fraction digits are microseconds,
  // any 7th-9th digits are truncated, and fewer digits are right-padded.
  const fractionMicros = BigInt((fraction + "000000").slice(0, 6));
  return {
    text: value,
    instant:
      BigInt(instant.getTime()) * 1000n +
      fractionMicros -
      BigInt(offsetMinutes) * 60n * 1_000_000n,
  };
}

function nativePhysicalQuery(options: NativePhysicalFetchOptions): URLSearchParams {
  if (!options || typeof options !== "object" || Array.isArray(options)) {
    throw new Error("Native physical options are required.");
  }

  const rawPointId = options.pointId;
  let pointId: string | undefined;
  if (rawPointId !== undefined) {
    if (typeof rawPointId !== "string") {
      throw new Error("pointId must be a string.");
    }
    pointId = rawPointId.trim();
    if (!pointId) {
      throw new Error("pointId must be non-blank.");
    }
    if (pointId.length > 128) {
      throw new Error("pointId must be at most 128 characters.");
    }
  }

  const rawLimit: unknown = options.limit === undefined ? 200 : options.limit;
  if (
    typeof rawLimit !== "number" ||
    !Number.isInteger(rawLimit) ||
    rawLimit < 1 ||
    rawLimit > 2000
  ) {
    throw new Error("limit must be an integer between 1 and 2000.");
  }

  const rawFromUtc: unknown = options.fromUtc;
  const rawToUtc: unknown = options.toUtc;
  const hasFromUtc = rawFromUtc !== undefined;
  const hasToUtc = rawToUtc !== undefined;
  if (hasFromUtc !== hasToUtc) {
    throw new Error("fromUtc and toUtc must be provided together.");
  }
  let fromUtc: string | undefined;
  let toUtc: string | undefined;
  if (hasFromUtc && hasToUtc) {
    const from = parseNativePhysicalTimestamp(rawFromUtc, "fromUtc");
    const to = parseNativePhysicalTimestamp(rawToUtc, "toUtc");
    if (from.instant >= to.instant) {
      throw new Error("fromUtc must be earlier than toUtc.");
    }
    fromUtc = from.text;
    toUtc = to.text;
  }

  const params = new URLSearchParams();
  params.set("quantity_basis", "native");
  if (pointId !== undefined) params.set("point_id", pointId);
  params.set("limit", String(rawLimit));
  if (fromUtc !== undefined && toUtc !== undefined) {
    // Forward the validated text verbatim: an explicit offset is preserved, and
    // URLSearchParams encodes the `+` sign rather than decoding it as a space.
    params.set("from_utc", fromUtc);
    params.set("to_utc", toUtc);
  }
  return params;
}

/**
 * Fetch projected native-unit ENTSOG physical flows through the shared API
 * transport, preserving the envelope's complete meta.
 */
export async function fetchNativeFlows(
  options: NativePhysicalFetchOptions = {},
): Promise<ApiResponse<NativeFlowObsDTO[]>> {
  const params = nativePhysicalQuery(options);
  return get<NativeFlowObsDTO[]>(
    "/physical/flows",
    params,
    options.signal ? { signal: options.signal } : {},
  );
}

/**
 * Fetch projected native-unit ENTSOG physical capacities through the shared API
 * transport, preserving the envelope's complete meta.
 */
export async function fetchNativeCapacity(
  options: NativePhysicalFetchOptions = {},
): Promise<ApiResponse<NativeCapacityObsDTO[]>> {
  const params = nativePhysicalQuery(options);
  return get<NativeCapacityObsDTO[]>(
    "/physical/capacity",
    params,
    options.signal ? { signal: options.signal } : {},
  );
}

/** Query parameters with the unset ones left out, as strings. */
function definedQuery(query: Record<string, string | number | boolean | undefined>): Record<string, string> {
  return Object.fromEntries(
    Object.entries(query)
      .filter(([, value]) => value !== undefined && value !== "")
      .map(([key, value]) => [key, String(value)]),
  );
}

export const api = {
  health: async () =>
    parseResponse<HealthDTO>(await trackedFetch(apiUrl("/health"), requestInit())),

  nodes: (params?: { country?: string; node_type?: string }, options?: ApiRequestOptions) =>
    get<NodeDTO[]>("/reference-network/nodes", {
      limit: REFERENCE_NETWORK_READ_LIMIT,
      ...params,
    }, options),

  supplyCorridors: (options?: ApiRequestOptions) =>
    get<SupplyCorridorsDTO>("/reference-network/supply-corridors", {}, options),

  edges: (params?: { from_node_id?: string; to_node_id?: string }, options?: ApiRequestOptions) =>
    get<EdgeDTO[]>("/reference-network/edges", {
      limit: REFERENCE_NETWORK_READ_LIMIT,
      ...params,
    }, options),

  facilities: (params?: { facility_type?: string; country?: string }) =>
    get<FacilityDTO[]>("/reference-network/facilities", {
      limit: REFERENCE_NETWORK_READ_LIMIT,
      ...params,
    }),

  marketHubs: () => get<MarketHubDTO[]>("/reference-network/market-hubs", {
    limit: REFERENCE_NETWORK_READ_LIMIT,
  }),

  tsoAccess: (params?: {
    point_id?: string; country?: string; operator_key?: string; direction?: string;
  }, options?: ApiRequestOptions) => get<TsoAccessPointDTO[]>("/reference-network/tso-access", {
    limit: REFERENCE_NETWORK_READ_LIMIT,
    ...params,
  }, options),

  sources: (options?: ApiRequestOptions) => get<SourceSystemWire[]>("/sources", undefined, options).then(normalizeSourcesResponse),

  /**
   * One page of observations, newest first (`meta.continuation` says whether more follow and
   * carries the cursor). The read is paged by range: ask for the range you need.
   */
  marketObservations: (range: { from_utc: string; to_utc?: string; product?: string; cursor?: string; limit?: number }) =>
    get<MarketObsDTO[]>("/market/observations", {
      from_utc: range.from_utc,
      ...(range.to_utc ? { to_utc: range.to_utc } : {}),
      ...(range.product ? { product: range.product } : {}),
      ...(range.cursor ? { cursor: range.cursor } : {}),
      ...(range.limit ? { limit: String(range.limit) } : {}),
    }),

  /**
   * One product's observations over a window, newest first, following `meta.continuation` for up
   * to `HISTORY_PAGES` pages. A page holds the newest `limit` rows, so one page alone answers
   * only the last days of a product that ticks densely and a "1 year" chart drawn from it holds
   * a few days at its right edge; a walk that stops at the page cap says so (`complete: false`)
   * and the chart says where its history starts instead of passing for a year.
   */
  marketObservationHistory: async (
    range: { from_utc: string; to_utc?: string; product: string },
    options?: ApiRequestOptions,
  ): Promise<{ rows: MarketObsDTO[]; complete: boolean }> => {
    const limit = String(HISTORY_PAGE_SIZE);
    const query = { from_utc: range.from_utc, product: range.product, limit, ...(range.to_utc ? { to_utc: range.to_utc } : {}) };
    let page = await get<MarketObsDTO[], MarketQuotesMeta>("/market/observations", query, options);
    const rows = [...page.data];
    for (let read = 1; read < HISTORY_PAGES && page.meta?.continuation?.has_more && page.meta.continuation.cursor; read += 1) {
      page = await get<MarketObsDTO[], MarketQuotesMeta>("/market/observations", { ...query, cursor: page.meta.continuation.cursor }, options);
      rows.push(...page.data);
    }
    return { rows, complete: !page.meta?.continuation?.has_more };
  },

  /**
   * The quotes the server holds for one hub and product since `from_utc` (a gas day's start): raw
   * rows, newest first, not the newest of each series. Follows `meta.continuation` up to
   * `QUOTE_HISTORY_PAGES` pages; a walk that stops there says so (`complete: false`).
   */
  marketQuoteHistory: async (
    range: { hub: string; product: string; from_utc: string },
    options?: ApiRequestOptions,
  ): Promise<{ rows: MarketQuoteDTO[]; complete: boolean }> => {
    const query = { hub: range.hub, product: range.product, from_utc: range.from_utc, limit: String(QUOTE_HISTORY_PAGE_SIZE) };
    let page = await get<MarketQuoteDTO[], MarketQuotesMeta>("/market/quotes", query, options);
    const rows = [...page.data];
    for (let read = 1; read < QUOTE_HISTORY_PAGES && page.meta?.continuation?.has_more && page.meta.continuation.cursor; read += 1) {
      page = await get<MarketQuoteDTO[], MarketQuotesMeta>("/market/quotes", { ...query, cursor: page.meta.continuation.cursor }, options);
      rows.push(...page.data);
    }
    return { rows, complete: !page.meta?.continuation?.has_more };
  },

  normalizedMarketObservations: (options?: ApiRequestOptions, limit = 500) =>
    get<NormalizedMarketObsDTO[]>("/market/normalized", { limit: String(limit) }, options),

  marketSpreads: (options?: ApiRequestOptions) => get<MarketSpreadDTO[]>("/market/spreads", undefined, options),

  /**
   * Architecture V2 market projection: one coherent read model (observations,
   * normalized quotes, quotes, opportunities, spreads, monitoring, data sources)
   * on a single as-of and time basis, so the client stops joining several
   * endpoints with mixed timestamps.
   *
   * Query names are translated to the route's snake_case parameters here: a
   * camelCase parameter the route does not declare would be ignored silently,
   * which would drop a caller's filter without any error.
   */
  marketContext: (query?: MarketContextQuery, options?: ApiRequestOptions) => {
    const params: Record<string, string> = {};
    if (query?.gasDay) params.gas_day = query.gasDay;
    if (query?.product) params.delivery_product = query.product;
    if (query?.hub) params.hub = query.hub;
    return get<MarketContextProjectionDTO>("/projections/market-context", params, options);
  },

  /**
   * Architecture V2 portfolio projection: one coherent read model (summary, screen
   * orders, PnL snapshots, upstream contracts, resource-pool follow-up, data
   * sources) on a single as-of, replacing the client's join of
   * `/portfolio/live-summary`, `/portfolio/screen-orders` and
   * `/portfolio/pnl-snapshots`.
   *
   * `GET /portfolio/live-summary` is deliberately not declared here any more. The
   * projection's `summary` slice is the same `summarize_portfolio` result - narrowed by the
   * caller's entitlement, which the route does not do - on one as-of with the orders it
   * summarises. A second client read would answer the same question from a different instant,
   * so the route stays for the SDK and the CLI while the client has exactly one answer.
   */
  portfolioSnapshot: (query?: PortfolioSnapshotQuery, options?: ApiRequestOptions) => {
    const params: Record<string, string> = {};
    if (query?.gasDay) params.gas_day = query.gasDay;
    if (query?.portfolioId) params.portfolio_id = query.portfolioId;
    if (query?.product) params.delivery_product = query.product;
    if (query?.hub) params.hub = query.hub;
    if (query?.orderLimit !== undefined) params.order_limit = String(query.orderLimit);
    if (query?.snapshotLimit !== undefined) params.snapshot_limit = String(query.snapshotLimit);
    if (query?.contractLimit !== undefined) params.contract_limit = String(query.contractLimit);
    return get<PortfolioSnapshotProjectionDTO>(
      "/projections/portfolio-snapshot",
      params,
      options,
    );
  },

  /**
   * Architecture V2 review projection: the decisions, their resolved evidence and the
   * monitoring posture on one as-of. The review surface reads it when it opens rather
   * than putting evidence resolution on every workspace load.
   */
  reviewContext: (query?: ReviewContextQuery, options?: ApiRequestOptions) => {
    const params: Record<string, string> = {};
    if (query?.entityType) params.entity_type = query.entityType;
    if (query?.entityId) params.entity_id = query.entityId;
    if (query?.gasDay) params.gas_day = query.gasDay;
    if (query?.product) params.delivery_product = query.product;
    if (query?.hub) params.hub = query.hub;
    if (query?.decisionLimit !== undefined) params.decision_limit = String(query.decisionLimit);
    if (query?.evidenceLimit !== undefined) params.evidence_limit = String(query.evidenceLimit);
    return get<ReviewContextProjectionDTO>("/projections/review-context", params, options);
  },

  reviewDecisions: (params?: { entity_type?: string; entity_id?: string; limit?: string }, options?: ApiRequestOptions) =>
    get<ReviewDecisionDTO[]>("/review/decisions", params, options),

  /**
   * Architecture V2 Decision Cases: the container that turns analysis into
   * reviewable, human-owned decision evidence. A Decision Record is evidence and
   * rationale, never approval to execute anything.
   */
  decisionCases: (params?: { status?: string; limit?: string }, options?: ApiRequestOptions) =>
    get<DecisionCaseSummaryDTO[]>("/decision-cases", params, options),

  decisionCase: (caseId: string, options?: ApiRequestOptions) =>
    get<DecisionCaseDTO>(`/decision-cases/${encodeURIComponent(caseId)}`, undefined, options),

  createDecisionCase: (body: DecisionCaseCreateInputDTO) =>
    post<DecisionCaseDTO>("/decision-cases", body),

  attachDecisionCaseEvidence: (caseId: string, body: DecisionCaseEvidenceInputDTO) =>
    post<DecisionCaseDTO>(`/decision-cases/${encodeURIComponent(caseId)}/evidence`, body),

  /**
   * Record a human decision on a case.
   *
   * A refusal here is a governed outcome, not an exception: 409 ``case_not_decidable`` carries the
   * blockers, so the caller explains why a case cannot be decided yet instead of showing a generic
   * failure. This is the only decision call the client declares - a throwing twin posting to the
   * same route sat beside it with no caller, and two names for one act is how a surface ends up
   * handling the same refusal two different ways.
   */
  recordDecisionCaseDecisionOutcome: (
    caseId: string,
    body: DecisionCaseDecisionInputDTO,
  ) => apiOutcome(() => post<DecisionCaseDTO>(`/decision-cases/${encodeURIComponent(caseId)}/decisions`, body)),

  reopenDecisionCase: (caseId: string) =>
    post<DecisionCaseDTO>(`/decision-cases/${encodeURIComponent(caseId)}/reopen`, {}),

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

  /**
   * Start a dataset build as a background job (`POST /api/research/datasets`, `background`).
   * The answer is the QUEUED job at once; follow it with `job`/`jobs`. Its `dataset_snapshot:`
   * output names the stored snapshot. The dataset builder is a deferred capability: a server
   * that does not serve it answers 404.
   */
  startDatasetBuild: (datasetSpec: Record<string, unknown>, snapshotId?: string | null) =>
    post<JobDTO>("/research/datasets", {
      dataset_spec: datasetSpec,
      snapshot_id: snapshotId ?? null,
      materialize: true,
      background: true,
    }),

  recordReviewDecision: (body: ReviewDecisionInputDTO) =>
    post<ReviewDecisionDTO>("/review/decisions", body),

  /**
   * Record one review decision while keeping a governed refusal inspectable.
   *
   * Browser sessions are cookie-authenticated, so the mutation rides the shared
   * ``X-Eurogas-CSRF`` header already carried by :func:`authHeaders`. A refusal
   * resolves as a failure instead of throwing, because the caller has to explain
   * the exact status: 422 unknown review artifact kind, 403 identity refused.
   */
  recordReviewDecisionOutcome: (body: ReviewDecisionInputDTO) =>
    apiOutcome(() => post<ReviewDecisionDTO>("/review/decisions", body)),

  pipelineHealth: (options?: ApiRequestOptions) => get<PipelineHealthDTO>("/runtime/pipeline-health", undefined, options),

  /**
   * The board's quotes: the newest quote of each series (hub, product, delivery window, source)
   * of the last days, not the newest raw rows - a hub that ticks densely fills a raw page and
   * crowds every other hub off the board. Follows `meta.continuation` for up to
   * `MARKET_QUOTE_PAGES` pages; a walk that stops there says so in the returned
   * `meta.continuation` (`has_more`) rather than passing for complete.
   */
  marketQuotes: async (options?: ApiRequestOptions): Promise<ApiResponse<MarketQuoteDTO[], MarketQuotesMeta>> => {
    let page = await get<MarketQuoteDTO[], MarketQuotesMeta>(
      "/market/quotes",
      { limit: String(MARKET_QUOTE_PAGE_SIZE), latest_per_series: "true" },
      options,
    );
    const rows = [...page.data];
    for (let read = 1; read < MARKET_QUOTE_PAGES && page.meta.continuation?.has_more && page.meta.continuation.cursor; read += 1) {
      const next = await get<MarketQuoteDTO[], MarketQuotesMeta>(
        "/market/quotes",
        { limit: String(MARKET_QUOTE_PAGE_SIZE), latest_per_series: "true", cursor: page.meta.continuation.cursor },
        options,
      );
      rows.push(...next.data);
      page = { data: rows, meta: { ...page.meta, continuation: next.meta.continuation } };
    }
    return { data: rows, meta: page.meta };
  },
  quoteBars: (
    params: { hub?: string; product?: string; limit?: number; from_utc?: string; to_utc?: string } = {},
    options?: ApiRequestOptions,
  ) =>
    get<MarketQuoteBarDTO[], MarketQuoteBarsMeta>(
      "/market/quotes/bars",
      {
        ...(params.hub ? { hub: params.hub } : {}),
        ...(params.product ? { product: params.product } : {}),
        ...(params.limit !== undefined ? { limit: String(params.limit) } : {}),
        ...(params.from_utc ? { from_utc: params.from_utc } : {}),
        ...(params.to_utc ? { to_utc: params.to_utc } : {}),
      },
      options,
    ),

  intradayOpportunities: (options?: ApiRequestOptions) =>
    get<IntradayOpportunityDTO[]>("/market/opportunities", { limit: "100" }, options),

  screenOrders: (options?: ApiRequestOptions) => get<ScreenOrderObservationDTO[]>("/portfolio/screen-orders", undefined, options),

  pnlSnapshots: (options?: ApiRequestOptions) => get<PortfolioPnlSnapshotDTO[]>("/portfolio/pnl-snapshots", undefined, options),

  flowObservations: (options?: ApiRequestOptions) => get<FlowObsDTO[]>("/physical/flows", undefined, options),

  capacityObservations: (options?: ApiRequestOptions) => get<CapacityObsDTO[]>("/physical/capacity", undefined, options),

  storageObservations: (options?: ApiRequestOptions) => get<StorageObsDTO[]>("/storage/observations", undefined, options),

  /**
   * Backend price conversion with a named FX fix: ECB (default), WMR (WM/Reuters) or BFIX
   * (Bloomberg). Licensed fixes answer only for principals holding that data scope.
   */
  priceConversion: (
    value: number,
    fromUnit: string,
    fxSource: string = "ECB",
    options?: ApiRequestOptions,
  ) =>
    get<PriceConversionDTO>(
      "/market/price-conversion",
      { value: String(value), from_unit: fromUnit, fx_source: fxSource },
      options,
    ),

  interestRates: (benchmark?: string, options?: ApiRequestOptions) =>
    get<{ benchmarks: Record<string, { label: string; day_count: string; attribution: string }>; fixings: unknown[] }>(
      "/market/interest-rates",
      benchmark ? { benchmark } : undefined,
      options,
    ),

  /** The business ontology, with the units authority's conversion factors. */
  ontology: (options?: ApiRequestOptions) => get<OntologyDTO>("/analysis/ontology", undefined, options),

  /** A question from the answer bar, answered from the caller's Today facts. */
  ask: (question: string, language: "en" | "zh-CN", options?: ApiRequestOptions) =>
    post<AskAnswerDTO>("/analysis/ask", { question, language }, options),

  storageTargetTrajectory: (code: string, options?: ApiRequestOptions) =>
    get<StorageTrajectoryDTO | null>("/storage/target-trajectory", { code }, options),

  lngObservations: (options?: ApiRequestOptions) => get<LngObsDTO[]>("/lng/observations", undefined, options),

  /** The last ten days of fixings (the latest per pair is what the screens show); the read is
   * paged by range, so the whole history is never fetched. */
  fxRates: (options?: ApiRequestOptions) =>
    get<FxRateDTO[]>(
      "/market/fx",
      // A whole UTC day, so the address (and its conditional-read cache) holds for the day.
      { from_utc: `${new Date(Date.now() - 10 * 86_400_000).toISOString().slice(0, 10)}T00:00:00Z` },
      options,
    ),

  credentialProviders: (options?: ApiRequestOptions) => get<CredentialProviderDTO[]>("/credentials/providers", undefined, options),

  saveCredential: (providerId: string, body: { api_key: string; label: string }) =>
    trackedFetch(apiUrl(`/credentials/${providerId}`), requestInit({
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })).then((res) => parseResponse<ApiResponse<CredentialProviderDTO>>(res)),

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

  explain: (subject: ExplainSubject, id: string, language: "en" | "zh-CN") =>
    post<ExplanationDTO>("/analysis/explain", { subject, id, language }),

  deskBrief: (kind: "morning" | "eod", language: "en" | "zh-CN") =>
    post<DeskBriefDTO>("/analysis/brief", { kind, language }),

  deskToday: (options?: ApiRequestOptions) => get<DeskTodayDTO>("/desk/today", undefined, options),

  /** Record a gas-day step's status by hand (labelled and audited; nothing is nominated). */
  recordGasDayStatus: (body: { gas_day: string; line_ref: string; step: string; status: string; quantity_mwh?: number | null; note?: string | null }) =>
    post<{ event_id: string; status: string; origin: string; recorded_by: string; recorded_at_utc: string }>("/desk/gas-day/status", body),

  /** Several lines' statuses in one write (an instruction sheet's reviewed lines): each line
   *  recorded, unchanged or refused with its reason; nothing is nominated or sent. */
  recordGasDayStatusBatch: (lines: { gas_day: string; line_ref: string; step: string; status: string; quantity_mwh?: number | null; note?: string | null }[]) =>
    post<{
      lines: { line_ref: string | null; step: string | null; outcome: "recorded" | "unchanged" | "refused"; code?: string; message?: string | null; status?: string }[];
      recorded: number;
      unchanged: number;
      refused: number;
    }>("/desk/gas-day/status/batch", { lines }),

  /** Why the gas day's trades, confirmations and nominations disagree (SCHED-1; read only). */
  gasDayReconciliation: (gasDay: string, filters: GasDayReconciliationFilters = {}, options?: ApiRequestOptions) =>
    get<GasDayReconciliationDTO>(`/desk/gas-day/${encodeURIComponent(gasDay)}/reconciliation`, reconciliationParams(filters), options),
  /** The whole-book plan in force (WB-2): the latest stored run's ranked options. A read. */
  wholeBookPlan: (options?: ApiRequestOptions) => get<WholeBookReadDTO>("/desk/whole-book", undefined, options),
  /** A what-if on the whole book (WB-10): read-only; an empty body returns what can be asked. */
  wholeBookWhatIf: (body: WholeBookWhatIfBody | Record<string, never>, options?: ApiRequestOptions) =>
    postRead<WholeBookWhatIfReadDTO>("/desk/whole-book/what-if", body, options),
  /** The whole book planned with cargoes that are not in it added (WB-10 `add_cargo`): read-only, nothing kept. */
  wholeBookAddCargo: (cargoes: readonly WholeBookAddCargoBody[], options?: ApiRequestOptions) =>
    postRead<WholeBookWhatIfReadDTO>("/desk/whole-book/what-if", { changes: [...cargoes], limits: { hubs: null, books: null, fixed: [] } }, options),
  /** Who a hub sale of the plan could be dealt with bilaterally, with the room on each credit line (WB-21; read only). */
  wholeBookBilateralRoom: (amount: number, currency: string, options?: ApiRequestOptions) =>
    get<WholeBookBilateralRoomDTO>("/desk/whole-book/bilateral-room", { amount: String(amount), currency }, options),

  /** Operations: every flow per hub and gas day from today's, with its recorded status (read only). */
  operationsTimeline: (days = 8, options?: ApiRequestOptions) =>
    get<OperationsTimelineDTO>("/desk/operations/timeline", { days: String(days) }, options),

  /** The same reconciliation as CSV, one row per break (the export decision applies). */
  downloadGasDayReconciliation: (gasDay: string, filters: GasDayReconciliationFilters = {}) =>
    downloadReport(`/desk/gas-day/${encodeURIComponent(gasDay)}/reconciliation`, reconciliationParams(filters), "csv"),

  opportunities: (options?: ApiRequestOptions) => get<OpportunityListDTO>("/opportunities", undefined, options),

  opportunity: (opportunityId: string, options?: ApiRequestOptions) =>
    get<OpportunityDetailDTO>(`/opportunities/${encodeURIComponent(opportunityId)}`, undefined, options),

  evaluateOpportunities: () => post<Record<string, unknown>>("/opportunities/evaluations", {}),

  setOpportunityState: (
    opportunityId: string,
    body: { action: "dismiss" | "restore" | "watch" | "unwatch"; reason?: string; note?: string },
  ) => put<Record<string, unknown>>(`/opportunities/${encodeURIComponent(opportunityId)}/state`, body),

  firmMarks: (options?: ApiRequestOptions) =>
    get<{ marks: FirmMarkDTO[]; statement: string }>("/market/firm-marks", undefined, options),

  putFirmMarks: (marks: { hub: string; period: string; value: number; unit: string; note?: string }[]) =>
    put<{ marks: FirmMarkDTO[] } & GovernedSaveDTO>("/market/firm-marks", { marks }),

  openOpportunityCase: (opportunityId: string) =>
    post<{ case: { case_id: string } | null; evidence_ref: string }>(
      `/opportunities/${encodeURIComponent(opportunityId)}/case`,
      {},
    ),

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

  routeEligibility: (options?: ApiRequestOptions) => get<RouteEligibilityDTO[]>("/contracts/routes", undefined, options),

  routeCandidates: (options?: ApiRequestOptions) => get<{ route_candidates: RouteCandidateDTO[] }>("/route-cost/route-candidates", undefined, options),

  tsoTariffs: (options?: ApiRequestOptions) => get<TsoTariffsResultDTO>("/route-cost/tso-tariffs", undefined, options),

  upstreamContracts: (options?: ApiRequestOptions) => get<UpstreamContractDTO[]>("/route-cost/upstream-contracts", undefined, options),
  retiredUpstreamContracts: (options?: ApiRequestOptions) =>
    get<UpstreamContractDTO[]>("/route-cost/upstream-contracts", { include_retired: "true" }, options),
  /** Retire or reinstate a contract against the version the user looked at (audited). */
  setContractLifecycle: (contractId: string, action: "retire" | "reinstate", reason: string, editToken: string) =>
    post<UpstreamContractDTO>(
      `/route-cost/upstream-contracts/${encodeURIComponent(contractId)}/${action}`,
      { reason, expected_edit_token: editToken },
    ),

  contractPrice: (contractId: string, month: string, options?: ApiRequestOptions) =>
    get<ContractPriceDTO>(`/contracts/${encodeURIComponent(contractId)}/price`, { month }, options),
  saveUpstreamContract: (body: UpstreamContractInputDTO | TypedContractInputDTO) =>
    post<UpstreamContractDTO>("/route-cost/upstream-contracts", body),

  /**
   * One bounded page of a contract's captured economic revisions, oldest
   * first. The revisions are capture-time evidence: not a complete history
   * and not payment terms. No capture is created by reading, and no revision
   * is ever re-attributed; transport only, no client arithmetic.
   */
  upstreamContractRevisions: (
    contractId: string,
    params?: { limit?: number; offset?: number },
    options?: ApiRequestOptions,
  ) =>
    get<UpstreamContractRevisionListDTO>(
      `/route-cost/upstream-contracts/${encodeURIComponent(contractId)}/revisions`,
      {
        ...(params?.limit ? { limit: String(params.limit) } : {}),
        ...(params?.offset ? { offset: String(params.offset) } : {}),
      },
      options,
    ),

  /** One captured revision, scoped to its contract; a cross-contract id is a 404. */
  upstreamContractRevision: (
    contractId: string,
    contractRevisionId: string,
    options?: ApiRequestOptions,
  ) =>
    get<UpstreamContractRevisionDTO>(
      `/route-cost/upstream-contracts/${encodeURIComponent(contractId)}/revisions/${encodeURIComponent(contractRevisionId)}`,
      undefined,
      options,
    ),

  resourcePoolOptions: (options?: ApiRequestOptions) => get<ResourcePoolOptionsDTO>("/route-cost/resource-pool/options", undefined, options),

  recommendRouteAllocation: (body: RouteRecommendationRequestDTO, options?: ApiRequestOptions) =>
    post<RouteRecommendationResultDTO>("/route-cost/recommend", body, options),

  optimizeResourcePool: (body: PortfolioOptimizationRequestDTO, options?: ApiRequestOptions) =>
    post<PortfolioOptimizationResultDTO>("/route-cost/resource-pool/optimize", body, options),

  capacityContracts: () => get<CapacityContractDTO[]>("/contracts/capacity"),

  runtimeDb: (options?: ApiRequestOptions) => get<RuntimeDbStatusDTO>("/runtime/db", undefined, options),
  runtimeDependencies: (options?: ApiRequestOptions) => get<RuntimeDependenciesDTO>("/runtime/dependencies", undefined, options),
  runtimeRelease: (options?: ApiRequestOptions) => get<RuntimeReleaseDTO>("/runtime/release", undefined, options),
  decisionHandoff: (caseId: string) =>
    get<Record<string, unknown>>(`/decision-cases/${encodeURIComponent(caseId)}/handoff`),
  fundamentalsForwardBalance: (query: ForwardBalanceQuery = {}, options?: ApiRequestOptions) =>
    get<ForwardBalanceDTO>(
      "/fundamentals/forward-balance",
      Object.fromEntries(Object.entries(query).filter(([, v]) => v !== undefined && v !== null && v !== "" && v !== 0 && v !== false).map(([k, v]) => [k, String(v)])),
      options,
    ),
  fundamentalsFlows: (season: string[] = [], options?: ApiRequestOptions) =>
    get<FundamentalsFlowsDTO>("/fundamentals/flows", season.length ? { season: season.join(",") } : undefined, options),
  nweBalanceHistory: (historyDays: number, options?: ApiRequestOptions) =>
    get<NweBalanceDTO>("/market/nwe-balance", { days: "1", history_days: String(historyDays) }, options),
  fundamentalsLng: (season: string[] = [], options?: ApiRequestOptions) =>
    get<FundamentalsLngDTO>("/fundamentals/lng", season.length ? { season: season.join(",") } : undefined, options),
  fundamentalsStorage: (
    query: { region?: "eu" | "nwe"; season?: string[]; focus?: string[] } = {},
    options?: ApiRequestOptions,
  ) =>
    get<FundamentalsStorageDTO>(
      "/fundamentals/storage",
      {
        region: query.region ?? "eu",
        ...(query.season?.length ? { season: query.season.join(",") } : {}),
        ...(query.focus?.length ? { focus: query.focus.join(",") } : {}),
      },
      options,
    ),
  nweBalance: (days = 14, options?: ApiRequestOptions) =>
    get<NweBalanceDTO>("/market/nwe-balance", { days: String(days) }, options),
  gasForPower: (zone = "DE_LU", days = 14, options?: ApiRequestOptions) =>
    get<GasForPowerDayDTO[]>("/market/gas-for-power", { zone, days: String(days) }, options),
  mapSituation: (outageHorizonDays = 14, options?: ApiRequestOptions, historyDays = 0) =>
    get<MapSituationDTO>(
      "/portfolio/map-situation",
      historyDays > 0
        ? { outage_horizon_days: String(outageHorizonDays), history_days: String(historyDays) }
        : { outage_horizon_days: String(outageHorizonDays) },
      options,
    ),
  outages: (horizonDays = 90, options?: ApiRequestOptions, view: { grouped?: boolean; endedDays?: number } = {}) =>
    get<OutageEventDTO[]>(
      "/physical/outages",
      {
        horizon_days: String(horizonDays),
        ...(view.grouped ? { grouped: "true" } : {}),
        ...(view.endedDays ? { ended_days: String(view.endedDays) } : {}),
      },
      options,
    ),
  positionLadder: (
    months = 12,
    options?: ApiRequestOptions,
    view: { groupBy?: string; reportingCurrency?: string; shocks?: string[] } = {},
  ) => {
    const params = new URLSearchParams({ months: String(months) });
    if (view.groupBy && view.groupBy !== "hub") params.set("group_by", view.groupBy);
    if (view.reportingCurrency) params.set("reporting_currency", view.reportingCurrency);
    // Tenor shocks (#53), repeated: HUB:YYYY-MM:delta per MWh.
    for (const shock of view.shocks ?? []) params.append("shock", shock);
    return get<PositionLadderDTO>("/portfolio/position-ladder", params, options);
  },
  creditExposure: (options?: ApiRequestOptions) =>
    get<{ rows: CreditExposureRowDTO[]; as_of: string; estimate_label?: string | null; last_import_at_utc?: string | null }>("/portfolio/credit-exposure", undefined, options),
  mandateUsage: (options?: ApiRequestOptions) =>
    get<{ rows: MandateUsageRowDTO[]; as_of: string; estimate_label?: string | null; last_import_at_utc?: string | null }>("/portfolio/mandate-usage", undefined, options),
  deliveryPerformance: (days = 90, contractId?: string, options?: ApiRequestOptions) =>
    get<DeliveryPerformanceDTO>(
      "/contracts/delivery-performance",
      { days: String(days), ...(contractId ? { contract_id: contractId } : {}) },
      options,
    ),
  lngTerminalTerms: (options?: ApiRequestOptions) =>
    get<{ rows: LngTerminalTermsDTO[] }>("/portfolio/lng-terminal-terms", undefined, options),
  saveLngTerminalTerms: (terminalId: string, body: LngTerminalTermsInput) =>
    put<GovernedSaveDTO>(`/portfolio/lng-terminal-terms/${encodeURIComponent(terminalId)}`, body),
  lngTerminalTariffRegister: (options?: ApiRequestOptions) =>
    get<LngTerminalTariffRegisterDTO>("/lng/terminal-tariffs", undefined, options),
  reviewLngTerminalTariff: (tariffId: string) =>
    post<LngTerminalTariffDTO>(`/lng/terminal-tariffs/${encodeURIComponent(tariffId)}/review`, {}),
  tariffEntries: (options?: ApiRequestOptions) =>
    get<TariffEntriesViewDTO>("/route-cost/tariff-entries", undefined, options),
  recordTariffEntry: (body: TariffEntryRequestDTO) => post<TariffEntryDTO>("/route-cost/tariff-entries", body),
  reviewTariffEntry: (entryId: string) =>
    post<TariffEntryDTO>(`/route-cost/tariff-entries/${encodeURIComponent(entryId)}/review`, {}),
  withdrawTariffEntry: (entryId: string, reason: string) =>
    post<TariffEntryDTO>(`/route-cost/tariff-entries/${encodeURIComponent(entryId)}/withdraw`, { reason }),
  recordLngTariffOperatorTerms: (operator: string, body: { permitted: boolean; reference: string }) =>
    put<LngTariffOperatorDTO>(`/lng/terminal-tariffs/operators/${encodeURIComponent(operator)}`, body),
  /** The firm's assumption sets the caller may read (organisation and visible books). */
  assumptionSets: (options?: ApiRequestOptions) =>
    get<{ sets: AssumptionSetSummaryDTO[] }>("/assumption-sets", undefined, options),
  freightRoutes: (options?: ApiRequestOptions) =>
    get<FreightRouteDTO[]>("/lng/freight-routes", undefined, options),
  saveFreightRoute: (
    routeId: string,
    body: Omit<FreightRouteDTO, "route_id" | "version" | "recorded_by" | "recorded_at_utc" | "provenance"> & {
      change_reason?: string;
    },
  ) =>
    put<Partial<FreightRouteDTO> & GovernedSaveDTO>(`/lng/freight-routes/${encodeURIComponent(routeId)}`, body),
  cargoEconomics: (body: {
    arrival_month: string;
    product?: "spot" | "term" | "prompt" | "annual";
    cargoes: CargoInput[];
    terminal_ids?: string[];
    terminal_inputs?: Record<string, { entry_per_mwh?: number; gas_in_kind_pct?: number; regas_per_mwh?: number }>;
    /** EUA in EUR/t for the carbon items; default the snapshot's, else the desk standard. */
    eua_eur_t?: number;
    /** The delivered spread by arrival month for the first FOB cargo (design C.4); 0 for none. */
    series_months?: number;
    series_terminal_id?: string;
    /** Henry Hub against the hub, daily, over this many days (design C.4); 0 for none. */
    history_days?: number;
    /** Terminals in several currencies rank in this currency at the arrival month's FX. */
    reporting_currency?: "EUR" | "GBP" | "USD";
    /** The assumption set to read; default the organisation's approved one. */
    assumption_set_id?: string;
  }, options?: ApiRequestOptions) => post<CargoEconomicsDTO>("/lng/cargo-economics", body, options),
  /** A cargo the desk might have, priced at the terminals that could take it (a read). */
  cargoHypothetical: (body: CargoHypotheticalRequestDTO, options?: ApiRequestOptions) =>
    post<CargoHypotheticalDTO>("/lng/cargo-hypothetical", body, options),
  /** The firm's cargoes in transit, one line each (slot status, last change, next step). */
  cargoPlans: (options?: ApiRequestOptions) =>
    get<CargoPlanBoardLineDTO[]>("/lng/cargoes/plans", undefined, options),
  /** One cargo from its ETA to the hub months its gas lands in, with hedge cover. */
  cargoPlan: (cargoId: string, query?: { berth_delay_hours?: number; laytime_hours?: number; demurrage_per_day?: number }, options?: ApiRequestOptions) =>
    get<CargoPlanDTO>(
      `/lng/cargoes/${encodeURIComponent(cargoId)}/plan`,
      query ? Object.fromEntries(Object.entries(query).map(([key, value]) => [key, String(value)])) : undefined,
      options,
    ),
  /** The plan against the plan under another ETA, slot or berth delay; nothing is stored. */
  cargoPlanWhatIf: (cargoId: string, body: { eta_utc?: string; slot_id?: string; berth_delay_hours?: number; laytime_hours?: number; demurrage_per_day?: number }, options?: ApiRequestOptions) =>
    post<{ change: CargoPlanChangeDTO }>(`/lng/cargoes/${encodeURIComponent(cargoId)}/plan/what-if`, body, options),
  /** LNG-3: the book's re-optimisation as it bears on one cargo (options, frontier, default).
   * LNG-4: every option with its flags and consequences, the recommended set, and the
   * cargo's demurrage at the FX choice (`fx`, ECB by default). */
  disruptionOptions: (cargoId: string, options?: ApiRequestOptions, fx?: DisruptionFxQuery) =>
    get<DisruptionOptionsDTO>(`/lng/cargoes/${encodeURIComponent(cargoId)}/disruption-options`, fxParams(fx), options),
  /** One option in full: legs, arithmetic per scenario with each line's sources, the mandates it moves. */
  disruptionOption: (cargoId: string, optionId: string, options?: ApiRequestOptions, fx?: DisruptionFxQuery) =>
    get<DisruptionOptionDetailDTO>(
      `/lng/cargoes/${encodeURIComponent(cargoId)}/disruption-options/${encodeURIComponent(optionId)}`,
      fxParams(fx),
      options,
    ),
  /** Record the option a person chose (audited). A record only: nothing is booked or sent.
   * LNG-4: an option that breaks a contract may be chosen; the record keeps its consequences
   * and the FX choice the figures were read at. */
  chooseDisruptionOption: (cargoId: string, optionId: string, note?: string, fx?: DisruptionFxQuery) =>
    post<DisruptionDecisionDTO>(
      `/lng/cargoes/${encodeURIComponent(cargoId)}/disruption-options/${encodeURIComponent(optionId)}/choose`,
      { note: note ?? null, ...(fx ?? {}) },
    ),
  /** The whole book's options and frontier, optionally with a pipeline supply curtailed. */
  disruptionFrontier: (
    query: { book_id: string; curtail_supply?: string; curtail_from?: string; curtail_to?: string; curtail_mwh_per_day?: number } & DisruptionFxQuery,
    options?: ApiRequestOptions,
  ) =>
    get<DisruptionFrontierDTO>(
      "/lng/disruption/frontier",
      Object.fromEntries(Object.entries(query).filter(([, value]) => value !== undefined).map(([key, value]) => [key, String(value)])),
      options,
    ),
  /** LNG-4: the REMIT messages linked to a pipeline supply, why, and the days each curtails. */
  pipelineOutageLinks: (supplyId: string, options?: ApiRequestOptions) =>
    get<PipelineOutageLinksDTO>(`/lng/pipeline-supplies/${encodeURIComponent(supplyId)}/outage-links`, undefined, options),
  /** LNG-4: whether linked outages curtail the supply (auto) or only the days entered by hand (manual); audited. */
  setPipelineOutageOverride: (
    supplyId: string,
    body: { outage_mode: "auto" | "manual"; curtailed?: [string, number][]; reason?: string },
  ) => put<PipelineOutageLinksDTO>(`/lng/pipeline-supplies/${encodeURIComponent(supplyId)}/outage-override`, body),
  /** Replace the hedge legs that cover a cargo (a short hedge is negative MWh). */
  saveCargoHedges: (cargoId: string, legs: CargoHedgeLegDTO[]) =>
    put<{ cargo_id: string; legs: number; events?: unknown }>(`/lng/cargoes/${encodeURIComponent(cargoId)}/hedges`, { legs }),
  /** TAR-1: public tariffs in force (or as known at as_of), or one tariff's versions (history). */
  tariffBook: (
    query?: { facility?: string; key?: string; publisher?: string; status?: string; history?: boolean; as_of?: string },
    options?: ApiRequestOptions,
  ) =>
    get<TariffBookDTO>(
      "/tariffs",
      query
        ? Object.fromEntries(
            Object.entries(query)
              .filter(([, value]) => value !== undefined && value !== "")
              .map(([key, value]) => [key, String(value)]),
          )
        : undefined,
      options,
    ),
  /** TAR-2: one facility's tariffs by tariff year, the indicative and final versions side by side. */
  tariffYears: (
    query: { facility: string; direction?: string; product?: string; as_of?: string },
    options?: ApiRequestOptions,
  ) =>
    get<{ facility_id: string; as_of: string | null; years: TariffYearDTO[] }>(
      "/tariffs/years",
      definedQuery(query),
      options,
    ),
  /** TAR-2: capacity the firm holds (imported bookings in the caller's books), as of an instant. */
  capacityBookings: (query?: { kind?: string; facility?: string; as_of?: string }, options?: ApiRequestOptions) =>
    get<{ rows: CapacityBookingDTO[]; as_of: string | null }>("/capacity/bookings", definedQuery(query ?? {}), options),
  /** TAR-2: a capacity requirement priced contracted first, then the public tariff, else not held. */
  capacityCost: (
    query: {
      kind: "pipeline" | "terminal";
      facility: string;
      direction?: string;
      first?: string;
      last?: string;
      mwh_per_day?: number;
      product?: string;
      premium?: number;
      arrival?: string;
      cargo_mwh?: number;
      as_of?: string;
    },
    options?: ApiRequestOptions,
  ) => get<CapacityCostDTO>("/capacity/cost", definedQuery(query), options),
  /** TAR-2: an FX rate resolved through the firm's source order, every tier listed. */
  fxRate: (query: { from: string; to: string; as_of?: string; context?: string }, options?: ApiRequestOptions) =>
    get<ResolvedRateDTO>("/pricing/fx-rate", definedQuery(query), options),
  /** TAR-2: the source order in force per kind of figure, and the firm's configured banks. */
  sourcePrecedence: (query?: { context?: string }, options?: ApiRequestOptions) =>
    get<SourcePrecedenceDTO>("/pricing/source-precedence", definedQuery(query ?? {}), options),
  /** TAR-1: the tariff publisher registry with each publisher's read state. */
  tariffPublishers: (options?: ApiRequestOptions) =>
    get<{ rows: TariffPublisherDTO[] }>("/tariffs/publishers", undefined, options),
  /** TAR-1: upcoming capacity auctions, LNG slot and secondary-capacity windows. */
  capacityNotices: (query?: { days?: number; kind?: string }, options?: ApiRequestOptions) =>
    get<{ rows: CapacityNoticeDTO[] }>(
      "/capacity/notices",
      query ? Object.fromEntries(Object.entries(query).map(([key, value]) => [key, String(value)])) : undefined,
      options,
    ),
  /** Package G: the desk's calendar (holidays, auction windows, reminders), each with its source. */
  publicationCalendar: (days = 60, options?: ApiRequestOptions) =>
    get<{ items: PublicationCalendarItemDTO[]; as_of_utc: string }>("/publications/calendar", { days: String(days) }, options),
  /** Package G: every watched publication with its terms verdict and state. */
  watchedPublications: (options?: ApiRequestOptions) =>
    get<{ rows: WatchedPublicationDTO[] }>("/publications/sources", undefined, options),
  /** Package G: an administrator has checked a changed document; the dates held stay. */
  confirmWatchedPublication: (publicationId: string) =>
    post<{ row: WatchedPublicationDTO }>(`/publications/sources/${encodeURIComponent(publicationId)}/confirm`, {}),
  /** The publishers' written consents (owner, 2026-11-28) with their state. */
  publisherConsents: (options?: ApiRequestOptions) =>
    get<{ rows: PublisherConsentDTO[] }>("/publications/consents", undefined, options),
  /** An administrator withdraws a consent (audited): fetching stops at once, the data stays. */
  withdrawPublisherConsent: (publisherId: string, reason = "") =>
    post<{ row: PublisherConsentDTO }>(`/publications/consents/${encodeURIComponent(publisherId)}/withdraw`, { reason }),
  /** An administrator puts a withdrawn consent back in force (audited). */
  restorePublisherConsent: (publisherId: string) =>
    post<{ row: PublisherConsentDTO }>(`/publications/consents/${encodeURIComponent(publisherId)}/restore`, {}),
  tariffPublications: (options?: ApiRequestOptions) =>
    get<{ rows: TariffPublicationDTO[] }>("/route-cost/tariff-publications", undefined, options),
  saveTariffPublication: (
    publicationId: string,
    body: { tso: string; country: string | null; gas_year: string; status: string; url: string | null; mark_reviewed: boolean },
  ) => put<TariffPublicationDTO>(`/route-cost/tariff-publications/${encodeURIComponent(publicationId)}`, body),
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
  dailyBalance: (
    query: { hub: string; days?: number; short_premium_per_mwh?: number; long_discount_per_mwh?: number },
    options?: ApiRequestOptions,
  ) =>
    get<DailyBalanceDTO>(
      "/portfolio/daily-balance",
      Object.fromEntries(
        Object.entries(query)
          .filter(([, value]) => value !== undefined && value !== null && !Number.isNaN(value))
          .map(([key, value]) => [key, String(value)]),
      ),
      options,
    ),
  hedgeApprovals: (options?: ApiRequestOptions) =>
    get<{
      rows: HedgeApprovalRowDTO[];
      /** Contracts a band can be approved for: identity and hub, no commercial terms. */
      contracts: { contract_id: string; contract_name: string; hub: string }[];
    }>("/portfolio/hedge-approvals", undefined, options),
  /** P-17: proposals the caller made or may decide, and which writes need a second person. */
  changeRequests: (state: "pending" | "decided" | "all" = "pending", options?: ApiRequestOptions) =>
    get<{ changes: ChangeRequestDTO[]; four_eyes: FourEyesWriteDTO[] }>(
      "/portfolio/change-requests",
      { state },
      options,
    ),
  approveChangeRequest: (changeId: string) =>
    post<ChangeRequestDTO>(`/portfolio/change-requests/${encodeURIComponent(changeId)}/approve`, {}),
  rejectChangeRequest: (changeId: string, note: string) =>
    post<ChangeRequestDTO>(`/portfolio/change-requests/${encodeURIComponent(changeId)}/reject`, { note }),
  withdrawChangeRequest: (changeId: string, note = "") =>
    post<ChangeRequestDTO>(`/portfolio/change-requests/${encodeURIComponent(changeId)}/withdraw`, { note }),
  /** NEWS-1: news and events from registered public sources, my book's first. */
  news: (filters: NewsFilterInput = {}, options?: ApiRequestOptions) =>
    get<NewsItemDTO[], ApiMeta & { sources?: NewsSourceDTO[]; order?: string; advisory?: string; category_counts?: Record<string, number> }>(
      "/news",
      newsParams(filters),
      options,
    ),
  newsItem: (itemId: string, options?: ApiRequestOptions) =>
    get<NewsItemDetailDTO>(`/news/${encodeURIComponent(itemId)}`, undefined, options),
  /** The AI note when allowed and grounded, else the rule note (it records an audit row). */
  newsNote: (itemId: string, language: "en" | "zh-CN") =>
    postRead<NewsNoteDTO>(`/news/${encodeURIComponent(itemId)}/note`, { language }),
  saveHedgeApproval: (contractId: string, body: HedgeApprovalInput) =>
    put<GovernedSaveDTO>(`/portfolio/hedge-approvals/${encodeURIComponent(contractId)}`, body),
  sellDownPlan: (body: SellDownInput, options?: ApiRequestOptions) =>
    post<SellDownPlanDTO>("/portfolio/sell-down-plan", body, options),
  // Deal capture (SMALL_DESK_PLAN steps 1-2): the blotter, imports, the ETRM entry sheet,
  // the ETRM's bookings, the open differences and the close, and the daily pack. Types in ./deals.ts.
  dealBlotter: (filters: DealBlotterFilters, options?: ApiRequestOptions) =>
    get<DealBlotterDTO>("/desk/deals", dealBlotterParams(filters), options),
  dealFormats: (options?: ApiRequestOptions) => get<DealFormatsDTO>("/desk/deals/formats", undefined, options),
  dealHistory: (dealKey: string, options?: ApiRequestOptions) =>
    get<DealRowDTO[]>("/desk/deals/history", { deal_key: dealKey }, options),
  dealPnl: (day: string, options?: ApiRequestOptions) => get<DealPnlDTO>("/desk/deals/pnl", { day }, options),
  importDeals: (file: File, bookId: string, format?: string) =>
    postFile<DealImportDTO>("/desk/deals/import", file, { book_id: bookId, file_name: file.name, ...(format ? { format } : {}) }),
  enterManualDeal: (body: ManualDealInput) => post<ManualDealResultDTO>("/desk/deals/manual", body),
  /** Make the pre-filled ETRM ticket (etrm.ticket.v1) for provisional phone trades; `again` for a trade ticketed before. */
  makeEtrmTicket: (dealKeys: string[], again = false) =>
    post<EtrmTicketDTO>("/desk/deals/etrm-ticket", { deal_keys: dealKeys, again }),
  /** Assign a trade's trader and book, link or clear its decision, or keep look-alikes apart (audited). */
  assignTrade: (body: AssignTradeInput) => post<AssignTradeResultDTO>("/desk/deals/assign", body),
  /** Count a captured deal as physical or financial by hand (null: the rule file decides). */
  setDealPositionKind: (dealKey: string, kind: "physical" | "financial" | null, note?: string) =>
    post<{ deal_key: string; kind: string | null; entered_by: string }>("/desk/deals/position-kind", { deal_key: dealKey, kind, note }),
  resolveDealProblem: (problemId: string, note: string) =>
    post<{ problem_id: string }>(`/desk/deals/problems/${encodeURIComponent(problemId)}/resolve`, { note }),
  /** The ETRM's bookings for a day: the last read and the open differences, nothing else. */
  etrmBookings: (day: string, options?: ApiRequestOptions) =>
    get<EtrmBookingsDTO>("/desk/deals/etrm-bookings", { day }, options),
  /** Read the ETRM's bookings export (etrm.bookings.v1); each booking is stored by its id. */
  readEtrmBookings: (file: File) =>
    postFile<EtrmBookingsImportDTO>("/desk/deals/etrm-bookings", file, { file_name: file.name }),
  /** Take the ETRM's booking for one open difference (governed, audited). */
  takeEtrmBooking: (day: string, differenceId: string) =>
    post<TakeBookingResultDTO>("/desk/deals/etrm-bookings/take", { day, difference_id: differenceId }),
  closeDealDay: (body: CloseDayInput) => post<CloseDayResultDTO>("/desk/deals/close", body),
  sendDailyPack: (body: { day: string; kinds: string[]; languages: string[] }) =>
    post<{ queued: { pack_id: string; kind: string; language: string; warnings: string[] }[] }>("/desk/deals/pack/send", body),
  dailyPackSchedule: (options?: ApiRequestOptions) => get<PackScheduleDTO>("/desk/deals/pack-schedule", undefined, options),
  saveDailyPackSchedule: (body: PackScheduleInput) => put<PackScheduleDTO>("/desk/deals/pack-schedule", body),
  /** The ETRM entry sheet (`format` csv or xlsx) and the daily pack (pdf or xlsx) as files. */
  downloadEtrmSheet: (day: string, format: "csv" | "xlsx") => downloadReport("/desk/deals/etrm-sheet", { day }, format),
  downloadDailyPack: (day: string, kind: "management" | "risk", language: "en" | "zh-CN", format: "pdf" | "xlsx") =>
    downloadReport("/desk/deals/pack", { day, kind, language }, format),
  downloadDealBlotter: (filters: DealBlotterFilters) => downloadReport("/desk/deals", dealBlotterParams(filters), "csv"),
  // The regas auction desk (Desk → Cargoes → Regas auctions): cases, the live answer, snapshots,
  // close, a read-only what-if and the case report. Types in ./regasAuction.ts. Nothing bids.
  regasAuctions: (options?: ApiRequestOptions) => get<RegasCasesDTO>("/desk/regas-auctions", undefined, options),
  regasAuction: (caseId: string, options?: ApiRequestOptions) =>
    get<RegasCaseAnswerDTO>(`/desk/regas-auctions/${encodeURIComponent(caseId)}`, undefined, options),
  openRegasAuction: (body: RegasCaseBody) => post<RegasCaseDTO>("/desk/regas-auctions", body),
  saveRegasAuction: (caseId: string, body: RegasCaseBody) =>
    put<RegasCaseDTO>(`/desk/regas-auctions/${encodeURIComponent(caseId)}`, body),
  regasAuctionSnapshots: (caseId: string, options?: ApiRequestOptions) =>
    get<{ snapshots: RegasSnapshotDTO[] }>(`/desk/regas-auctions/${encodeURIComponent(caseId)}/snapshots`, undefined, options),
  saveRegasSnapshot: (caseId: string, note: string) =>
    post<RegasSnapshotDTO>(`/desk/regas-auctions/${encodeURIComponent(caseId)}/snapshots`, { note }),
  closeRegasAuction: (caseId: string, outcome: "won" | "lost" | "lapsed", note: string) =>
    post<RegasCaseDTO>(`/desk/regas-auctions/${encodeURIComponent(caseId)}/close`, { outcome, note }),
  regasAuctionWhatIf: (caseId: string, options?: ApiRequestOptions) =>
    get<RegasWhatIfDTO>(`/desk/regas-auctions/${encodeURIComponent(caseId)}/what-if`, undefined, options),
  downloadRegasReport: (caseId: string, language: "en" | "zh-CN", format: "pdf" | "xlsx") =>
    downloadReport(`/desk/regas-auctions/${encodeURIComponent(caseId)}/report`, { language }, format),
  /** The cargo owner's account under an agency contract (PDF or XLSX); nothing is sent. */
  downloadRegasOwnerStatement: (caseId: string, language: "en" | "zh-CN", format: "pdf" | "xlsx") =>
    downloadReport(`/desk/regas-auctions/${encodeURIComponent(caseId)}/owner-statement`, { language }, format),
  tradingBooks: (options?: ApiRequestOptions) => get<TradingBooksDTO>("/portfolio/books", undefined, options),
  saveTradingBook: (bookId: string, body: TradingBookInput) =>
    put<{ book_id: string; created: boolean; contracts_assigned: number; orders_assigned: number }>(
      `/portfolio/books/${encodeURIComponent(bookId)}`,
      body,
    ),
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
  spreadSeries: (options?: ApiRequestOptions) => get<SpreadSeriesDTO[]>("/research/spread-series", undefined, options),
  spreadAnalysis: (
    body: { legs: SpreadLegInputDTO[]; date_from?: string | null; date_to?: string | null; rule: SpreadRuleInputDTO },
    options?: ApiRequestOptions,
  ) => post<SpreadAnalysisDTO>("/research/spread-analysis", body, options),
  /** Research → Spreads: a description into a StrategySpec, with its questions. */
  spreadsInterpret: (body: { text: string; language: "en" | "zh-CN" }, options?: ApiRequestOptions) =>
    post<InterpretationDTO>("/research/spreads/interpret", body, options),
  /** Research → Spreads: a spec's checks and its result, every figure from the engine. */
  /** Research → Spreads: the desk's spread board (focus hubs first, then the majors). */
  spreadsBoard: (hubs: readonly string[] = [], options?: ApiRequestOptions, pairs?: string) =>
    get<SpreadBoardDTO>(
      "/research/spreads/board",
      hubs.length || pairs ? { ...(hubs.length ? { hubs: hubs.join(",") } : {}), ...(pairs ? { pairs } : {}) } : undefined,
      options,
    ),
  spreadsEvaluate: (spec: StrategySpecDTO, options?: ApiRequestOptions) =>
    post<EvaluationDTO>("/research/spreads/evaluate", { spec }, options),
  /** Prices → Prompt: live WD/DA for one hub and today's post-trade performance. */
  promptMarket: (hub: string, options?: ApiRequestOptions) =>
    get<PromptMarketDTO>("/market/prompt", { hub }, options),
  /** Hub → product kind → tenor: the caller's entitled daily series (the instrument picker). */
  marketInstruments: (options?: ApiRequestOptions) =>
    get<InstrumentCatalogueDTO>("/market/instruments", undefined, options),
  /** A pair's rate for a delivery period: forward by interest parity, licensed, or spot. */
  fxForward: (
    query: { base: string; quote: string; product?: string; value_date?: string; as_of?: string },
    options?: ApiRequestOptions,
  ) =>
    get<FxForwardDTO>(
      "/market/fx-forward",
      Object.fromEntries(Object.entries(query).filter((entry): entry is [string, string] => typeof entry[1] === "string")),
      options,
    ),
  /** Prices into one unit, each with its normalisation record (server-side factors and FX). */
  normaliseMarket: (body: NormaliseRequestDTO, options?: ApiRequestOptions) =>
    postRead<NormaliseResponseDTO>("/market/normalise", body, options),
  capabilities: (params?: { domain?: string }) =>
    get<CapabilityDTO[]>("/capabilities", params),
  capability: (capabilityId: string) =>
    get<CapabilityDTO>(`/capabilities/${encodeURIComponent(capabilityId)}`),
  /**
   * The declared Data Product catalogue with this caller's entitlement verdict
   * (Architecture V2 Wave 4).
   *
   * A deployment without a runtime database still serves the declared contract and reports
   * freshness as `UNKNOWN` rather than a fabricated zero, so the surface renders what it
   * receives instead of assuming a measured value is always present.
   */
  /**
   * Queue one MANUAL ingestion run for a source (Architecture V2 Wave 4/8 operator path).
   *
   * The route queues the run and returns it; the dataops worker executes it. The platform's own
   * guards (credential state, circuit breaker, certification) still decide whether the run will
   * produce data, so the surface discloses what it sees instead of pre-empting the platform.
   */
  /**
   * Approve a public source (ENTSOG, GIE) for the firm: ADMIN only, checked on the server. The
   * administrator has read the provider's terms summary; the server records who, when and why,
   * audits it and runs the bounded live validation the ingestion gate requires.
   */
  approveSource: (sourceId: string, reason: string, acceptTerms: boolean, options?: ApiRequestOptions) =>
    post<SourceApprovalResultDTO>(
      `/sources/${encodeURIComponent(sourceId)}/approve`,
      { reason, accept_terms: acceptTerms },
      options,
    ),
  /**
   * Withdraw a public-source approval (ADMIN, audited). The caller confirmed it: reads stop at
   * the next scheduled run and the source reads "Not approved yet"; stored data is kept.
   */
  revokeSourceApproval: (sourceId: string, reason: string) =>
    deleteWithBody<{ source_id: string; state: string; changed: boolean }>(
      `/sources/${encodeURIComponent(sourceId)}/approve`,
      { reason, confirm: true },
    ),
  requestSourceRun: (sourceId: string, reason: string, options?: ApiRequestOptions) =>
    post<Record<string, unknown>>(
      `/sources/${encodeURIComponent(sourceId)}/run`,
      { reason },
      options,
    ),
  /**
   * Record an Analysis Snapshot from the Active Context (Architecture V2 Wave 4).
   *
   * The route is GOVERNED and refuses the write without a runtime database, because a snapshot
   * is persisted evidence rather than a derived read. Context keys outside the declared subset
   * are refused with `active_context_key_unsupported` instead of being dropped, so the caller
   * learns which dimension the platform cannot express.
   */
  createAnalysisSnapshot: (
    body: { as_of_utc: string; active_context: Record<string, string> },
    options?: ApiRequestOptions,
  ) => post<AnalysisSnapshotDTO>("/analysis-snapshots", body, options),
  /**
   * Recent Analysis Snapshots, newest first (Architecture V2 Wave 4).
   *
   * A snapshot descriptor is lineage metadata: it names the version set a run can cite as its
   * reproducibility reference. A deployment without a runtime database returns an empty list
   * with a warning rather than an error, so the surface can say "none recorded" honestly
   * instead of showing a failure.
   */
  analysisSnapshots: (params?: { limit?: number }, options?: ApiRequestOptions) =>
    get<AnalysisSnapshotDTO[]>(
      "/analysis-snapshots",
      params ? { limit: String(params.limit) } : undefined,
      options,
    ),
  glossary: (lang: string = "en", params?: { category?: string; q?: string }, options?: ApiRequestOptions) =>
    get<GlossaryTermDTO[]>("/glossary", { lang, ...(params ?? {}) }, options),

  glossaryContext: (
    term: string,
    params?: { lang?: string; duration_start_utc?: string; duration_end_utc?: string },
  ) =>
    get<GlossaryContextDTO>(`/glossary/${encodeURIComponent(term)}/context`, params),

  analysisQuery: (body: AnalysisRequestDTO) => post<AnalysisResultDTO>("/analysis/query", body),

  portfolioReport: (body: AnalysisRequestDTO) => post<AnalysisResultDTO>("/reports/portfolio", body),

  /**
   * The two desk assessments, and the run record that makes them checkable (register C14/D8).
   *
   * Assessment only: `nomination-window` evaluates instructions against window rules and returns
   * accepted or adjusted quantities, and `storage-dispatch` returns a per-period inject/withdraw
   * plan. Neither submits a nomination, a booking or a trade - the platform has no execution
   * semantics by design.
   */
  optimizeNominationWindow: (body: NominationWindowRequestDTO) =>
    post<NominationScheduleResultDTO>("/optimization/nomination-window", body),
  optimizeStorageDispatch: (body: StorageDispatchRequestDTO) =>
    post<StorageDispatchResultDTO>("/optimization/storage-dispatch", body),
  optimizationRun: (runId: string, options?: ApiRequestOptions) =>
    get<OptimizationRunDTO>(`/optimization/runs/${encodeURIComponent(runId)}`, undefined, options),

  /**
   * The declared nomination windows for one gas day - the desk's clock.
   *
   * A read of the deployment's own declaration, not an optimization: the query parameter is
   * optional, and omitting it asks for the gas day containing the current UTC instant. The route
   * reports an unconfigured runtime database as an unread input rather than as an empty schedule,
   * so the caller keeps the whole envelope and reads the posture from `meta`.
   */
  nominationWindows: (gasDay?: string, options?: ApiRequestOptions) =>
    get<NominationWindowReadDTO>(
      "/optimization/nomination-windows",
      gasDay ? { gas_day: gasDay } : undefined,
      options,
    ),

  /** What Book -> Planning starts from: contracts in execution, the TSO calendar, storage. */
  planningInputs: (gasDay?: string, options?: ApiRequestOptions) =>
    get<import("@/app/model/planningPrefill").PlanningInputsDTO>(
      "/optimization/planning-inputs",
      gasDay ? { gas_day: gasDay } : undefined,
      options,
    ),

  me: (options?: ApiRequestOptions) => get<CurrentUserDTO>("/me", undefined, options),
  authStatus: () => get<AuthStatusDTO>("/auth/status"),
  /**
   * Development-only credential login. A browser gets the HttpOnly session cookie.
   */
  login: (username: string, password: string) =>
    post<DevLoginIdentityDTO>(
      "/dev/auth/login",
      { username, password },
    ),
  /**
   * Local-account sign-in (firms without SSO). A temporary password answers
   * `password_change_required` with a single-use `change_token` instead of a session.
   */
  localLogin: (username: string, password: string) =>
    post<LocalLoginDTO>(
      "/auth/login",
      { username, password },
    ),
  /** The forced password change after a temporary password; opens the session. */
  completePasswordChange: (changeToken: string, newPassword: string) =>
    post<LocalLoginDTO>(
      "/auth/password-change",
      { change_token: changeToken, new_password: newPassword },
    ),
  /** The code step of a sign-in with a second factor (authenticator or recovery code). */
  verifyMfa: (mfaToken: string, code: { code?: string; recovery_code?: string }) =>
    post<LocalLoginDTO>(
      "/auth/mfa/verify",
      { mfa_token: mfaToken, ...code },
    ),
  /** The caller's second factor: enrolled, required by policy. */
  mfaStatus: () => get<MfaStatusDTO>("/me/mfa"),
  /** A new authenticator secret, shown once; active after confirmation. */
  enrolMfa: () => post<MfaEnrolmentDTO>("/me/mfa/enrol", {}),
  /** Confirm the secret with a code; answers the recovery codes once. */
  confirmMfa: (code: string) => post<MfaConfirmedDTO>("/me/mfa/confirm", { code }),
  /** A signed-in local-account user changes their own password (other sessions end). */
  changeOwnPassword: (currentPassword: string, newPassword: string) =>
    post<LocalLoginDTO>("/me/password", { current_password: currentPassword, new_password: newPassword }),
  logout: (options?: ApiRequestOptions) => post<{ logged_out: boolean }>("/auth/logout", {}, options),
  accessUsers: () => get<AccessUserDTO[], ApiMeta & { account_options?: AccountOptionsDTO }>("/access/users"),
  createAccessUser: (body: AccessUserCreateInputDTO) =>
    post<AccessUserCreatedDTO>("/access/users", body),
  resetAccessUserPassword: (principalId: string) =>
    post<AccessUserCreatedDTO>(`/access/users/${encodeURIComponent(principalId)}/reset-password`, {}),
  deleteAccessUser: (principalId: string) =>
    del<{ principal_id: string; deleted: boolean }>(`/access/users/${encodeURIComponent(principalId)}`),
  patchAccessUser: (principalId: string, body: AccessUserPatchInputDTO) =>
    patch<AccessUserDTO>(`/access/users/${encodeURIComponent(principalId)}`, body),
  accessRoles: () => get<Record<string, string[]>>("/access/roles"),
  accessDataScopes: () => get<DataScopeCatalogueDTO>("/access/data-scopes"),
  marketDataLicences: () => get<MarketDataLicenceDTO[]>("/access/market-data-licences"),
  saveMarketDataLicence: (licenceId: string, body: MarketDataLicenceInput) =>
    put<MarketDataLicenceDTO>(`/access/market-data-licences/${encodeURIComponent(licenceId)}`, body),
  /** The signed-in person's own API keys (for the SDK and scripts); the secret is shown once. */
  myApiKeys: () => get<AccessApiKeyDTO[]>("/me/api-keys"),
  createMyApiKey: (body: { display_name: string; expires_at_utc?: string | null }) =>
    post<{ key: AccessApiKeyDTO; api_key: string; warning: string }>("/me/api-keys", body),
  revokeMyApiKey: (keyId: string) =>
    post<{ key_id: string; revoked: boolean }>(`/me/api-keys/${encodeURIComponent(keyId)}/revoke`, {}),
  accessApiKeys: () => get<AccessApiKeyDTO[]>("/access/api-keys"),
  createAccessApiKey: (body: AccessApiKeyCreateInputDTO) =>
    post<AccessApiKeyDTO & { api_key: string }>("/access/api-keys", body),
  revokeAccessApiKey: (keyId: string) =>
    post<{ key_id: string; revoked: boolean }>(`/access/api-keys/${encodeURIComponent(keyId)}/revoke`, {}),
  auditEvents: (params?: {
    actor?: string; action?: string; resource?: string; outcome?: string; limit?: string;
    /** Window bounds, ISO-8601 with an offset, and the continuation cursor (#59). */
    start_utc?: string; end_utc?: string; cursor?: string;
  }) => get<AuditEventDTO[], ApiMeta & { continuation?: AuditContinuationDTO }>("/audit", params),
  ssoProfile: () => get<Record<string, unknown>>("/access/sso"),
  /** First-run setup (ADMIN): the welcome flow's pages and where it stands. */
  setup: (options?: ApiRequestOptions) => get<SetupViewDTO>("/setup", undefined, options),
  saveSetup: (status: "in_progress" | "completed" | "dismissed", step: string | null) =>
    put<SetupViewDTO>("/setup", { status, step }),
};

function fxParams(fx?: DisruptionFxQuery): Record<string, string> | undefined {
  if (!fx) return undefined;
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(fx)) {
    if (key === "eta_utc" || key === "berth_delay_hours") continue;
    if (value !== undefined && value !== "") out[key] = String(value);
  }
  if (fx.eta_utc) out.eta_utc = fx.eta_utc;
  if (fx.berth_delay_hours && fx.berth_delay_hours > 0) out.berth_delay_hours = String(fx.berth_delay_hours);
  return Object.keys(out).length ? out : undefined;
}

const WEATHER_FORECAST_MAX_IDENTIFIERS = 256;
const WEATHER_FORECAST_MAX_SERIES_ID_LENGTH = 160;
const WEATHER_FORECAST_MAX_ENTITY_ID_LENGTH = 128;
const WEATHER_FORECAST_MAX_LIMIT = 256;
const WEATHER_FORECAST_MAX_WINDOW_MS = 32 * 24 * 60 * 60 * 1000;
const UTC_ISO_TIMESTAMP =
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?(?:Z|z|[+-]00:00)$/;

function forecastIdentifiers(
  value: unknown,
  name: string,
  maxLength: number,
): string[] {
  if (!Array.isArray(value) || value.length === 0) {
    throw new TypeError(`${name} must be a non-empty list of identifiers.`);
  }
  if (value.length > WEATHER_FORECAST_MAX_IDENTIFIERS) {
    throw new TypeError(
      `${name} must contain at most ${WEATHER_FORECAST_MAX_IDENTIFIERS} identifiers.`,
    );
  }
  return value.map((entry, index) => {
    if (typeof entry !== "string") {
      throw new TypeError(`${name}[${index}] must be a string identifier.`);
    }
    const identifier = entry.trim();
    if (!identifier) {
      throw new TypeError(`${name}[${index}] must not be empty.`);
    }
    if (identifier.length > maxLength) {
      throw new TypeError(
        `${name}[${index}] must be at most ${maxLength} characters.`,
      );
    }
    return identifier;
  });
}

function forecastUtcInstant(value: unknown, name: string): number {
  if (typeof value !== "string" || !UTC_ISO_TIMESTAMP.test(value.trim())) {
    throw new TypeError(`${name} must be an explicit UTC ISO-8601 timestamp.`);
  }
  const parsed = Date.parse(value.trim());
  if (!Number.isFinite(parsed)) {
    throw new TypeError(`${name} must be a valid UTC ISO-8601 timestamp.`);
  }
  return parsed;
}

/**
 * Read bounded ECMWF forecast points for explicitly authorized series/entities.
 *
 * Validation happens before any transport call, so an unbounded or implicit
 * query never reaches the backend. The response is returned as the complete
 * typed envelope, including `research_only`, attribution, source references and
 * warnings; HTTP failures reject as the existing `ApiError` with its structured
 * detail intact.
 */
export async function fetchWeatherForecasts(
  options: FetchWeatherForecastsOptions,
): Promise<ForecastReadEnvelopeDTO> {
  if (!options || typeof options !== "object") {
    throw new TypeError("Weather forecast options are required.");
  }

  const seriesIds = forecastIdentifiers(
    options.seriesIds,
    "seriesIds",
    WEATHER_FORECAST_MAX_SERIES_ID_LENGTH,
  );
  const entityIds = forecastIdentifiers(
    options.entityIds,
    "entityIds",
    WEATHER_FORECAST_MAX_ENTITY_ID_LENGTH,
  );
  const predictionOrigin = options.predictionOrigin;
  const validFrom = options.validFrom;
  const validTo = options.validTo;
  forecastUtcInstant(predictionOrigin, "predictionOrigin");
  const validFromMs = forecastUtcInstant(validFrom, "validFrom");
  const validToMs = forecastUtcInstant(validTo, "validTo");

  if (validToMs <= validFromMs) {
    throw new TypeError("validTo must be after validFrom.");
  }
  if (validToMs - validFromMs > WEATHER_FORECAST_MAX_WINDOW_MS) {
    throw new TypeError("The forecast validity window must not exceed 32 days.");
  }

  const limit = options.limit;
  if (
    typeof limit !== "number" ||
    !Number.isInteger(limit) ||
    limit < 1 ||
    limit > WEATHER_FORECAST_MAX_LIMIT
  ) {
    throw new TypeError(
      `limit must be an integer between 1 and ${WEATHER_FORECAST_MAX_LIMIT}.`,
    );
  }

  const params = new URLSearchParams();
  seriesIds.forEach((seriesId) => params.append("series_ids", seriesId));
  entityIds.forEach((entityId) => params.append("entity_ids", entityId));
  params.set("prediction_origin", predictionOrigin.trim());
  params.set("valid_from", validFrom.trim());
  params.set("valid_to", validTo.trim());
  params.set("limit", String(limit));

  const response = await get<ForecastPointReadingDTO[], ForecastReadMetaDTO>(
    "/weather/forecasts",
    params,
    { signal: options.signal },
  );
  return { data: response.data, meta: response.meta };
}

/** Advisory LNG multi-cargo fleet MILP & Switching Price frontier (`POST /api/lng/milp/optimize`). */
export async function optimizeLngFleetMilp(
  body: LngMilpOptimizeRequestDTO,
  options: ApiRequestOptions = {},
): Promise<ApiResponse<LngMilpOptimizeResultDTO>> {
  return post<LngMilpOptimizeResultDTO>("/lng/milp/optimize", body, options);
}

/** Advisory Storage Extrinsic Valuation (RI + LSMC) & Greeks (`POST /api/optimization/storage-extrinsic`). */
export async function valueStorageExtrinsic(
  body: StorageExtrinsicRequestDTO,
  options: ApiRequestOptions = {},
): Promise<ApiResponse<StorageExtrinsicResultDTO>> {
  return post<StorageExtrinsicResultDTO>("/optimization/storage-extrinsic", body, options);
}

/** Advisory daily P&L attribution (`POST /api/portfolio/pnl-explain`). */
export async function computePnlExplain(
  body: PnlExplainRequestDTO,
  options: ApiRequestOptions = {},
): Promise<ApiResponse<PnlExplainResultDTO>> {
  return post<PnlExplainResultDTO>("/portfolio/pnl-explain", body, options);
}

/** Advisory clearinghouse IM/VM liquidity stress (`POST /api/portfolio/margin-stress`). */
export async function computeMarginStress(
  body: MarginStressRequestDTO,
  options: ApiRequestOptions = {},
): Promise<ApiResponse<MarginStressResultDTO>> {
  return post<MarginStressResultDTO>("/portfolio/margin-stress", body, options);
}

/** Advisory bilateral cross-border ITP entry/exit flow reconciliation (`POST /api/fundamentals/itp-reconcile`). */
export async function reconcileItpFlows(
  body: ItpReconcileRequestDTO,
  options: ApiRequestOptions = {},
): Promise<ApiResponse<ItpReconcileResultDTO>> {
  return post<ItpReconcileResultDTO>("/fundamentals/itp-reconcile", body, options);
}
