/** Typed API client for /api. All data flows through backend API only. */

import { createAccessApi } from "./accessApi";
import { nativePhysicalQuery } from "./nativePhysical";
import {
  acquireReadLane,
  asUser,
  BACKGROUND_LANES,
  BACKGROUND_PROMOTION_MS,
  MAX_READS_IN_FLIGHT,
  priorityOf,
  promoteReadLane,
  READ_LANE_LEASE_MS,
  type ReadPriority,
} from "./readLanes";
import { buildWeatherForecastsQuery } from "./weatherForecasts";
import type {
  ItpReconcileRequestDTO,
  ItpReconcileResultDTO,
  LngMilpOptimizeRequestDTO,
  LngMilpOptimizeResultDTO,
  LngMilpMarineRulesBodyDTO, LngMilpMarineRulesDTO, LngMilpMarineRulesRegisterDTO,
  LngMilpTerminalInputsDTO,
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
  ApiMeta,
  ApiOutcomeDTO,
  ApiRequestOptions,
  ApiResponse,
  ContractIntakeDTO,
  CredentialProviderDTO,
  DecisionCaseDTO,
  DecisionCaseDecisionInputDTO,
  EventStreamHandle,
  EventStreamStatus,
  FetchWeatherForecastsOptions,
  ForecastPointReadingDTO,
  ForecastReadEnvelopeDTO,
  ForecastReadMetaDTO,
  HealthDTO,
  NativeCapacityObsDTO,
  NativeFlowObsDTO,
  NativePhysicalFetchOptions,
  ReportFormat,
  ReviewDecisionDTO,
  ReviewDecisionInputDTO,
} from "./types/index";
import { createDeskApi } from "./deskApi";
import { createMarketApi } from "./marketApi";
import { createPortfolioApi } from "./portfolioApi";
import { createLngApi } from "./lngApi";
import { createOperationsApi } from "./operationsApi";
export {
  reconciliationParams,
  dealBlotterParams,
  PRESENTATION_PREFERENCE_KEYS,
  isPresentationPatch,
} from "./requestParams";

/** The transport the route-group modules (deskApi.ts, marketApi.ts, ...) build their calls on. */
export type ApiTransport = {
  get: typeof get;
  post: typeof post;
  put: typeof put;
  patch: typeof patch;
  del: typeof del;
  postRead: typeof postRead;
  postFile: typeof postFile;
  deleteWithBody: typeof deleteWithBody;
  downloadReport: typeof downloadReport;
};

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
export {
  acquireReadLane,
  asUser,
  BACKGROUND_LANES,
  BACKGROUND_PROMOTION_MS,
  MAX_READS_IN_FLIGHT,
  promoteReadLane,
  READ_LANE_LEASE_MS,
  type ReadPriority,
};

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

/** The transport the route-group modules call through. */
const transport: ApiTransport = {
  get,
  post,
  put,
  patch,
  del,
  postRead,
  postFile,
  deleteWithBody,
  downloadReport,
};

export const api = {
  health: async () =>
    parseResponse<HealthDTO>(await trackedFetch(apiUrl("/health"), requestInit())),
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
  saveCredential: (providerId: string, body: { api_key: string; label: string }) =>
    trackedFetch(apiUrl(`/credentials/${providerId}`), requestInit({
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    })).then((res) => parseResponse<ApiResponse<CredentialProviderDTO>>(res)),
  ...createAccessApi({ get, post, put, patch, del }),
  ...createDeskApi(transport),
  ...createMarketApi(transport),
  ...createPortfolioApi(transport),
  ...createLngApi(transport),
  ...createOperationsApi(transport),
};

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
  const params = buildWeatherForecastsQuery(options);
  const response = await get<ForecastPointReadingDTO[], ForecastReadMetaDTO>(
    "/weather/forecasts",
    params,
    { signal: options.signal },
  );
  return { data: response.data, meta: response.meta };
}

/** The terminals the product holds for the MILP panel, each input with its source (`GET /api/lng/milp/terminal-inputs`). */
export async function getLngMilpTerminalInputs(
  query: { cargoMwh?: number; arrivalMonth?: string; horizonDays?: number } = {},
  options: ApiRequestOptions = {},
): Promise<ApiResponse<LngMilpTerminalInputsDTO>> {
  const params: Record<string, string> = {};
  if (query.cargoMwh !== undefined) params.cargo_mwh = String(query.cargoMwh);
  if (query.arrivalMonth) params.arrival_month = query.arrivalMonth;
  if (query.horizonDays !== undefined) params.horizon_days = String(query.horizonDays);
  return get<LngMilpTerminalInputsDTO>("/lng/milp/terminal-inputs", params, options);
}

/** Terminal marine rules, kept by hand and reviewed four-eyes (`/api/lng/terminal-marine-rules`). */
export const getLngTerminalMarineRules = (options: ApiRequestOptions = {}) => get<LngMilpMarineRulesRegisterDTO>("/lng/terminal-marine-rules", {}, options);
export const putLngTerminalMarineRules = (terminalId: string, body: LngMilpMarineRulesBodyDTO) => put<LngMilpMarineRulesDTO>(`/lng/terminal-marine-rules/${encodeURIComponent(terminalId)}`, body);
export const reviewLngTerminalMarineRules = (ruleId: string) => post<LngMilpMarineRulesDTO>(`/lng/terminal-marine-rules/${encodeURIComponent(ruleId)}/review`, {});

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