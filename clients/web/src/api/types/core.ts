/** Core transport, envelope, auth, access, runtime, jobs, audit, and shared UI DTOs. */

import type { ViewMetaDTO } from "@/app/data/viewFreshness";
import type { ServerNote } from "@/app/warningLabel";
import type { ExplainSubject } from "./optimization";
import type { SourcePostureSummaryDTO } from "./sources";

export interface ApiRequestOptions {
  signal?: AbortSignal;
  /**
   * Told when the read actually leaves for the server (after it waited for a free read lane), so
   * a caller's wait bound measures the server's answer, not the browser's queue.
   */
  onDispatch?: () => void;
  /**
   * Who is waiting for the answer: `"user"` for a request the user just made (it leaves ahead of
   * queued refreshes, on a lane background reads cannot take); `"background"` for a refresh the
   * page makes by itself. Unset: the user action being started (`asUser`), else a POST read is the
   * user's and a GET is background.
   */
  priority?: "user" | "background";
}

export interface EventStreamHandle {
  close: () => void;
}

/**
 * How a stream's connection went: `open`; `error`, dropped (it may come back); `refused`, the
 * server answered with an error status (a 429 when the person's streams are at their limit):
 * it is not retried here, the owner decides when to ask again (app/data/liveStream.ts).
 */
export type EventStreamStatus = "open" | "error" | "refused";

export interface ApiMeta {
  research_only: boolean;
  human_review_required: boolean;
  /**
   * Where the payload came from. Optional because not every envelope carries it: the research
   * compute routes return the engine's own `source_references` inside `data` and a meta without
   * them, so a surface reads provenance where the payload actually has it rather than assuming a
   * field the response may not contain.
   */
  source_references?: string[];
  warnings?: string[];
  /** The same warnings as declared notes, `{code, params, text}` (`domain/ontology/notes.py`):
   * render these through `serverWarningText` when present. */
  notes?: ServerNote[];
  /**
   * Inputs the read needed and did not have - a missing runtime DB URL, a missing table. A surface
   * uses this to keep two statements apart: the read established nothing, and the read established
   * an empty result. Which one it was decides what the page is allowed to say.
   */
  missing_inputs?: string[];
  source_posture_summary?: SourcePostureSummaryDTO;
  /** A heavy read answered from the server's kept result: when it was computed, and whether it
   * is being recomputed (application/warm_views.py; app/data/viewFreshness.ts). */
  view?: ViewMetaDTO;
}

export interface ApiResponse<T, M = ApiMeta> {
  data: T;
  meta: M;
}

export interface HealthDTO {
  status: string;
  version: string;
  profile: string;
  /** The server's time when it answered (the client measures its own clock against it). */
  server_time_utc?: string | null;
  /** The server clock's check against NTP (application/clock_check.py). */
  clock?: {
    state: "ok" | "warning" | "unknown" | "checking";
    problems: string[];
    offset_seconds: number | null;
    synchronised: boolean | null;
    reference: string;
    threshold_seconds: number;
    checked_at_utc: string | null;
  } | null;
}

/** Structured failure of one transport call: status plus the parsed detail body. */
export interface ApiFailureDTO {
  status: number;
  detail: unknown;
  /** The whole error body, envelope included (see `ApiError.body`). */
  body: unknown;
  message: string;
}

/**
 * Outcome of a governed request that is expected to fail closed.
 *
 * Resolves instead of throwing for HTTP error responses so the caller keeps the
 * structured envelope (issues, codes, available formats). Transport-level
 * failures (abort, timeout, no response) still reject, because those are not
 * server answers.
 */
export type ApiOutcomeDTO<T> = { ok: true; data: T } | { ok: false; failure: ApiFailureDTO };

export type ReportFormat = "csv" | "xlsx" | "pdf";

export interface TsoAccessPointDTO {
  access_id: string; point_id: string | null; point_key: string; point_name: string;
  country: string; operator_key: string; operator_name: string; tso_eic_code: string | null;
  direction: string; adjacent_country: string | null; adjacent_operator_key: string | null;
  connected_operators: string | null; booking_platform: string | null;
  booking_platform_url: string | null; annual_contracts_available: boolean;
  monthly_contracts_available: boolean; daily_contracts_available: boolean;
  day_ahead_contracts_available: boolean; is_cam_relevant: boolean; is_cmp_relevant: boolean;
  last_update_utc: string | null; source_system: string; source_dataset: string;
  source_reference: string; source_record_id: string; data_quality: string;
  metadata_json?: Record<string, unknown> | null;
}

export interface UnresolvedIdentifierDTO {
  entity_type: string;
  identifier: string;
  reason: string;
  count: number;
}

/**
 * Architecture V2 Wave 5 projection contract.
 *
 * A projection is a coherent, server-composed read model: one `as_of_utc`, one
 * `time_basis`, and per-slice freshness and entitlement. The client renders it
 * instead of joining several low-level endpoints with mixed timestamps.
 */
export interface ProjectionFreshnessDTO {
  state: string;
  basis: string | null;
  evaluated_at_utc: string | null;
  last_observed_at_utc: string | null;
  expected_within_minutes: number | null;
  expectation_source: string | null;
  measured: unknown;
  derived_from: string | null;
}

export interface ProjectionEntitlementDTO {
  row_filter_applied: boolean;
  filtered_out: number;
  reason: string;
}

export interface ProjectionSliceDTO<Row> {
  available: boolean;
  source_references: string[];
  row_count: number;
  rows: Row[] | null;
  payload: Record<string, unknown> | null;
  freshness: ProjectionFreshnessDTO;
  entitlement: ProjectionEntitlementDTO | null;
  context_filter: { applied: string[]; rule: string } | null;
  limits: { row_limit: number; truncated: boolean } | null;
  warnings: string[];
  notes: string[];
}

/**
 * One resolved (or explicitly unresolved) piece of review evidence.
 *
 * Evidence a resolver could not produce is reported as `available: false` with a stable
 * `unavailable_reason` - never as an empty artifact, because "we could not retrieve it"
 * and "it holds nothing" are different answers.
 */
export interface ReviewEvidenceEntryDTO {
  entity_type: string;
  entity_id: string;
  available: boolean;
  resolver: string | null;
  artifact: Record<string, unknown> | null;
  unavailable_reason: string | null;
  warnings: string[];
}

export interface DecisionCaseEvidenceDTO {
  kind: string; ref: string; label: string; as_of_utc: string; snapshot_id: string;
}

/**
 * One evidence reference in a decision pack (`GET /api/decision-cases/{case_id}`, `pack.evidence`).
 *
 * `snapshot_resolvable` is *measured* by the route and three-valued, and the three values say three
 * different things: `true` the cited snapshot is on record, `false` the reference cites a snapshot
 * that is not on record (a hole a reviewer has to see), and `null` the reference cites no snapshot
 * at all, so nothing is claimed either way.
 */
export interface DecisionPackEvidenceDTO {
  kind: string; ref: string; label: string; as_of_utc: string;
  /** The snapshot the reference cites, or null when it cites none. */
  snapshot_id: string | null;
  snapshot_resolvable: boolean | null;
}

/** One audit event the pack cites against its case (`pack.audit.events`). */
export interface DecisionPackAuditEventDTO {
  event_id: string; action: string; principal: string;
  outcome: string; severity: string;
  /** The instant the act was recorded; null when the trail row carries none. */
  event_ts_utc: string | null;
  detail: string;
}

/** The audit trail the pack carries for its own case (`pack.audit`). */
export interface DecisionPackAuditDTO {
  /** The resource the acts were recorded against: `decision_case:<case_id>`. */
  resource: string;
  events: DecisionPackAuditEventDTO[];
  /** Where the trail is readable in full, e.g. `/api/audit`. */
  read_surface: string;
}

export interface DecisionCaseEvidenceInputDTO {
  kind:
    | "MARKET_CONTEXT"
    | "PORTFOLIO_SNAPSHOT"
    | "SCENARIO"
    | "OPTIMIZATION"
    | "ROUTE_RECOMMENDATION"
    | "RESEARCH_DATASET"
    | "AGENT_RUN"
    | "AI_ANALYSIS"
    | "REVIEW_CONTEXT"
    | "MANUAL";
  ref: string; label?: string; as_of_utc?: string; snapshot_id?: string;
}

/**
 * Unified job record (`GET /api/jobs`). Architecture V2 converges ingestion,
 * dataset builds, optimisation, backtests, reporting and agent work on this one
 * lifecycle, so a surface can show what the deployment is actually running.
 */
export interface JobDTO {
  job_id: string;
  kind:
    | "INGESTION"
    | "DATASET_BUILD"
    | "OPTIMISATION"
    | "BACKTEST"
    | "REPORT"
    | "AGENT_RUN"
    | "SNAPSHOT";
  job_version: string;
  status:
    | "QUEUED"
    | "RUNNING"
    | "WAITING_FOR_INPUT"
    | "SUCCEEDED"
    | "FAILED"
    | "CANCELLED"
    | "EXPIRED";
  principal: string;
  scope_refs: string[];
  snapshot_id: string;
  input_hash: string;
  progress: number;
  created_at_utc: string;
  started_at_utc: string | null;
  finished_at_utc: string | null;
  duration_seconds: number | null;
  output_refs: string[];
  error_code: string;
  error_message: string;
  retryable: boolean;
  cancellable: boolean;
  correlation_id: string | null;
  provenance: string[];
  /**
   * A background job's step: working on `step` of `step_total`, named by `step_label` (a stable
   * step code, translated as `jobs.step.<label>`). Null for work tracked inside a request; an
   * older server omits them.
   */
  step?: number | null;
  step_total?: number | null;
  step_label?: string;
}

/**
 * The method note behind a risk figure (``domain/risk/method_notes.py``, NUM-05): what it
 * is, what it includes and leaves out, and its inputs' as-of times. ``i18n`` holds the keys
 * (``risk.method.<key>.*``) to translate the English text; ``params`` fills the summary.
 */
export interface RiskMethodNoteDTO {
  key: string;
  summary: string;
  includes: string[];
  excludes: string[];
  params: Record<string, string | number | null>;
  inputs_as_of: Record<string, string | null>;
  i18n: { summary: string; includes: string[]; excludes: string[] };
  review_status: string;
}

export interface FxRateDTO {
  pair: string; base_currency?: string; quote_currency?: string; rate: number;
  rate_type?: string; value_date?: string; observed_at_utc: string;
  source_system?: string; source_reference?: string; freshness?: string;
}

/** The units authority's factors (``GET /api/analysis/ontology`` → ``units``). */
export interface UnitsReferenceDTO {
  /** MWh in one unit (energy) and m3 in one unit (volume). */
  energy_in_mwh: Record<string, number>;
  volume_in_m3: Record<string, number>;
  price_units: Record<string, { currency: string; divisor: number; unit: string }>;
  price_aliases: Record<string, string>;
  volume_to_energy: {
    gcv_kwh_per_m3: number;
    reference_conditions: string;
    valid_range_kwh_per_m3: [number, number];
    basis: string;
  };
  gas_day_calendar: string;
}

export interface OntologyDTO {
  entities: string[];
  relationships: string[];
  guardrails: string[];
  units?: UnitsReferenceDTO;
}

export interface ExplanationDTO {
  subject: ExplainSubject;
  object_id: string;
  title: string;
  text: string;
  lines: string[];
  sources: string[];
  basis: "rule" | "model";
  simulated: boolean;
  warnings: string[];
  as_of: string;
}

/** Freshness-contract state of one figure (``application/freshness_contract.py``). */
export type FigureStateDTO = "current" | "late" | "stale" | "never" | "manual";

/** P-17: who set a figure, and who approved it when a second person had to (maker-checker). */
export interface FigureProvenanceDTO {
  second_approval: boolean;
  set_by: string | null;
  set_by_name: string | null;
  set_at_utc: string | null;
  approved_by: string | null;
  approved_by_name: string | null;
  approved_at_utc: string | null;
  change_id: string | null;
  reason: string | null;
  /** Set by the ETRM import (credit lines and mandates arrive only that way). */
  from_etrm?: boolean;
}

/** One field of a proposed change, before and after (`null` before for a new record). */
export interface ChangeFieldDTO {
  name: string;
  before: unknown;
  after: unknown;
}

/** A proposed change to a limit or reference data (`/api/portfolio/change-requests`, P-17). */
export interface ChangeRequestDTO {
  change_id: string;
  action: string;
  kind: string;
  label: string;
  label_zh: string;
  resource: string;
  target_key: string;
  subject: string;
  new_record: boolean;
  fields: ChangeFieldDTO[];
  reason: string;
  state: "pending" | "approved" | "rejected" | "withdrawn";
  proposed_by: string;
  proposed_by_name: string | null;
  proposed_at_utc: string | null;
  decided_by: string | null;
  decided_by_name: string | null;
  decided_at_utc: string | null;
  decision_note: string | null;
  own: boolean;
  may_approve: boolean;
  may_reject: boolean;
  may_withdraw: boolean;
  approver: "risk_function" | "desk";
}

/** Whether one governed write needs a second person now (organisation setting `four_eyes`). */
export interface FourEyesWriteDTO {
  action: string;
  kind: string;
  label: string;
  label_zh: string;
  approver: "risk_function" | "desk";
  required: boolean;
  default_on: boolean;
}

/** A write under four eyes answers 202 with the proposal; 200 when it applied at once. */
export interface GovernedSaveDTO {
  key?: string;
  created?: boolean;
  changed?: string[];
  pending_approval?: boolean;
  change?: ChangeRequestDTO;
}

export interface RuntimeDbStatusDTO {
  database_url_present: boolean;
  redacted_database_url: string | null;
  connectivity: { ok: boolean; error: string | null };
  alembic_revision: string | null;
  required_tables: string[];
  missing_tables: string[];
  warnings: string[];
}

export interface GlossaryTermDTO {
  term_id: string; term: string; category: string; definition: string;
  definition_en: string; definition_zh_cn: string;
  aliases: string[]; related_terms: string[]; source_refs: string[];
  /** Desk detail, when the term has it. */
  unit?: string; formula?: string; example?: string; where_in_app?: string[];
}

export interface GlossaryContextDTO {
  term: string; context_type: string; description: string;
  description_en?: string | null; description_zh_cn?: string | null;
  requested_duration?: Record<string, unknown> | null;
  entity_summary?: Record<string, unknown> | null;
  matched_entities: Array<Record<string, unknown>>;
  capacity: Record<string, unknown> | null; capacity_usage: Record<string, unknown> | null;
  metrics: Array<Record<string, unknown>>;
  related_prices: Array<Record<string, unknown>>; related_routes: Array<Record<string, unknown>>;
  related_contracts: Array<Record<string, unknown>>;
  live_market_marks: Array<Record<string, unknown>>;
  context_sections: Array<{
    section_id: string; title: string; items: Array<Record<string, unknown>>;
    metrics?: Array<Record<string, unknown>>; warnings: string[];
  }>;
  related_sources: string[]; data_quality: Record<string, unknown>; warnings: string[];
  research_only: boolean; human_review_required: boolean;
}

// --- API functions ---

export type PreferenceKey =
  | "language"
  | "theme"
  | "market_view"
  | "market_board_layout"
  | "pnl_colors"
  // Row height: comfortable | compact (app/model/density.ts, UX R11).
  | "density"
  // Times shown in: device | utc | market (app/time/timeFormat.ts).
  | "time_zone"
  // The secondary value beside a native figure and totals across currencies
  // (app/time/valueFormat.ts, design basis G2): an ECB currency and MWh | th | MMBtu | GJ.
  | "reporting_currency"
  | "energy_unit"
  // The situational strip: thresholds, focus hubs,
  // the quiet line, and the items this person hid (personal only).
  | "strip_outage_gwh_d"
  | "strip_outage_share_pct"
  | "strip_price_move_pct"
  | "strip_quiet_line"
  | "strip_focus_hubs"
  | "strip_hidden"
  // First-use hints this person dismissed (personal only; components/ui/FirstUseHints.tsx).
  | "hints_seen";

/** A start page and the ordered pages of a workspace (`<mode>.<task>`, or an administration page). */
export interface WorkspaceLayoutDTO {
  start_place: string;
  places: string[];
}

/**
 * The workspace that takes effect for the caller (`GET /api/me`, `GET|PUT /api/me/preferences`):
 * their own choice, else their job's default, else the Board. Composition only: every page is
 * authorised on its own whatever the workspace says, and a page left out stays reachable.
 */
export interface WorkspaceDTO {
  start_place: string | null;
  places: string[];
  /** Where the start page came from. */
  source: "personal" | "job" | "global";
  job_function: string | null;
  /** The job's default (the organisation's row, else the built-in one); null without a job. */
  job_default: WorkspaceLayoutDTO | null;
  /** Every page this person can open, in navigation order (what the editor offers). */
  offered: string[];
  grants_authority: false;
}

/** The person's own workspace choice; `null` clears it back to the job's default. */
export interface WorkspacePreferencePatch {
  start_place?: string | null;
  workspace_places?: string[] | null;
}

/**
 * A person's panel arrangement on one screen (`screen_layouts`, `app/workspace/panelLayout.ts`):
 * versioned and bounded, validated again by the server. `null` puts the built-in one back.
 */
export interface ScreenLayoutPayloadDTO {
  v: number;
  /** Version 2: one arrangement per window variant (`wide`, `desk`). */
  variants?: Record<string, { id: string; c: number; r: number; h?: 1 }[]>;
  /** Version 1 (read only): one list for every variant. */
  panels?: { id: string; c: number; r: number; h?: 1 }[];
}

export interface ScreenLayoutsPatch {
  screen_layouts: Record<string, ScreenLayoutPayloadDTO | null> | null;
}

export interface PreferencesDTO {
  personal: Partial<Record<PreferenceKey, string>> & {
    start_place?: string;
    workspace_places?: string[];
    screen_layouts?: Record<string, ScreenLayoutPayloadDTO>;
  };
  organisation_defaults: Partial<Record<PreferenceKey, string>> & { enabled_languages?: string[] };
  effective: Record<PreferenceKey, string> & { enabled_languages: string[] };
  updated_at_utc: string | null;
  workspace?: WorkspaceDTO;
}

export type OrganisationSettingsDTO = Partial<Record<PreferenceKey, string>> & {
  enabled_languages?: string[];
  /** The organisation's job defaults (administrators write them; `null` puts the built-in row back). */
  job_workspaces?: Record<string, WorkspaceLayoutDTO | null>;
  /** Read-only: every job's default as it takes effect (built-in table with the rows above over it). */
  job_workspace_defaults?: Record<string, WorkspaceLayoutDTO>;
};

export interface NotificationChannelDTO {
  channel_id: string;
  name: string;
  kind: "email";
  recipients: string | null;
  categories: string[];
  min_severity: string;
  enabled: boolean;
  updated_by: string;
  updated_at_utc: string;
  last_delivery: { status: string; detail: string; at_utc: string } | null;
}

export interface NotificationChannelInput {
  name: string;
  kind: "email";
  recipients: string;
  categories: string[];
  min_severity: string;
  enabled: boolean;
}

export interface CapabilityDTO {
  capability_id: string;
  name: string;
  domain: string;
  description: string;
  determinism_class: string;
  side_effect_class: string;
  action_policy: string;
  capability_version: string;
  input_schema: Record<string, unknown>;
  output_schema: Record<string, unknown>;
  required_permissions: string[];
  entitlement_policy: string;
}

/**
 * Architecture V2 composition contract returned by `GET /api/me`.
 *
 * It carries capability *names* the authenticated identity already holds,
 * functional assignments and the work modes it may compose. It is composition
 * only: the client MUST NOT treat it as a permission check, and the backend
 * re-authorises every request.
 */
export interface ExperienceProfileDTO {
  principal_id: string;
  role: string;
  roles: string[];
  functional_assignments: string[];
  /** Job functions an administrator declared; composition only, never a grant. */
  declared_job_functions?: string[];
  /** Declared functions the role cannot support: reported, not granted. */
  unsatisfied_job_functions?: string[];
  /** The page address of the effective start page (`CurrentUserDTO.workspace.start_place`). */
  home?: { workspace: string; task: string | null } | null;
  office?: string | null;
  office_time_zone?: string | null;
  available_work_modes: string[];
  default_work_mode: string | null;
  effective_capabilities: string[];
  commercial_capabilities: string[];
  scope_refs: string[];
  data_entitlement_refs: string[];
  unsupported_scope_kinds: string[];
  work_mode_grants_authority: boolean;
}

export interface CurrentUserDTO {
  principal_id: string; name: string; display_name?: string; principal_type: string;
  role: string; roles: string[]; email: string | null;
  identity_source: string; status: string; data_scopes: string[];
  permissions: string[]; auth_method: string; csrf_token: string | null;
  experience?: ExperienceProfileDTO;
  /** The person's start page and workspace pages, as they take effect (composition only). */
  workspace?: WorkspaceDTO;
  /** Whether AI can be used for this person now and why not (app/model/aiAvailability.ts). */
  ai?: {
    available: boolean;
    reason: string;
    /** Dictation into the search bar: whether the server can transcribe now, and who hears it. */
    dictation?: { available: boolean; reason: string; provider?: string | null; max_seconds?: number | null } | null;
  } | null;
}

export interface AuthStatusDTO {
  oidc_configured: boolean; session_cookie: boolean;
  /** Presence-only descriptor of the configured OIDC profile; never a secret. */
  profile: string | Record<string, unknown> | null;
  /** True only when the deployment advertises development credential login. */
  dev_login: boolean;
  /** True when local accounts (user name and password) are offered. */
  local_login?: boolean;
}

/** `POST /api/auth/login` and `/api/auth/password-change`: a session, or the change step first. */
export interface LocalLoginDTO {
  authenticated: boolean;
  password_change_required: boolean;
  /** Present only with `password_change_required`: single-use, short-lived. */
  change_token?: string;
  /** The password was right; the session opens after the second factor (`mfa_token`). */
  mfa_required?: boolean;
  mfa_token?: string;
  /** Signed in, but the policy requires a second factor this person has not set up yet. */
  mfa_enrolment_required?: boolean;
  principal_id?: string; display_name: string; role?: string; permissions?: string[];
  csrf_token?: string | null;
}

export interface MfaStatusDTO {
  enrolled: boolean;
  required: boolean;
  policy: string;
  recovery_codes_left: number;
}

export interface MfaEnrolmentDTO {
  secret: string;
  otpauth_uri: string;
  digits: number;
  period_seconds: number;
}

export interface MfaConfirmedDTO {
  enrolled: boolean;
  recovery_codes: string[];
}

/**
 * Successful `POST /api/dev/auth/login` payload. Development deployments only -
 * the credential is validated by the backend and the session cookie it returns
 * is what carries authority, never this response.
 */
export interface DevLoginIdentityDTO {
  authenticated: boolean; principal_id: string; display_name: string;
  role: string; permissions: string[];
  csrf_token?: string | null;
}

export interface AccessUserDTO {
  principal_id: string; principal_type: string; name: string; display_name: string;
  role: string; roles: string[]; email: string | null; identity_source: string;
  status: string; data_scopes: string[]; created_at_utc: string; updated_at_utc: string;
  last_login_at_utc: string | null; keys: AccessApiKeyDTO[];
  /** Declared job functions and home office: composition only, never a grant. */
  job_functions?: string[]; office?: string | null;
  /** How the person signs in: a local password, company SSO, or an API key only. */
  account_kind?: "local" | "sso" | "service" | "key";
  /** The one state Admin -> Users shows. */
  account_state?: "ACTIVE" | "INVITED" | "DISABLED" | "LOCKED" | "PENDING";
  local_password?: LocalPasswordStateDTO | null;
  /** Whether the server would accept a delete (no sign-in, key, session or audited act). */
  deletable?: boolean;
  /** QA-R-03: the grant holds a front-office role with the risk role; the server refuses this
   * person's risk writes. Granted, never refused: the form shows it before and after saving. */
  segregation_warning?: SegregationWarningDTO | null;
}

export interface SegregationWarningDTO {
  code: "segregation_of_duties";
  roles: string[];
  message: string;
}

/** Safe facts about a local password; never the hash. */
export interface LocalPasswordStateDTO {
  must_change_password: boolean;
  temporary_password_expires_at_utc: string | null;
  temporary_password_expired: boolean;
  locked_until_utc: string | null;
  failed_attempts: number;
  password_set_at_utc: string;
  demo_account: boolean;
}

/** How people may be added on this deployment (`GET /api/access/users` meta). */
export interface AccountOptionsDTO {
  local_accounts: boolean;
  local_accounts_setting: string;
  sso_invites: boolean;
  temporary_password_hours: number;
}

export interface AccessUserCreateInputDTO {
  kind: "local" | "sso";
  username?: string; display_name?: string; email?: string | null; subject?: string | null;
  roles?: string[]; data_scopes?: string[]; job_functions?: string[]; office?: string | null;
  groups?: string[];
}

/** A created (or reset) user; `one_time_password` is present once for a local account. */
export interface AccessUserCreatedDTO {
  user: AccessUserDTO;
  one_time_password?: string;
  warning?: string;
}

export interface AccessUserPatchInputDTO {
  status?: string; roles?: string[]; data_scopes?: string[]; email?: string | null;
  job_functions?: string[]; office?: string | null;
}

export interface AccessApiKeyDTO {
  key_id: string; principal_id: string; key_prefix: string; display_name: string;
  expires_at_utc: string | null; last_used_at_utc: string | null;
  created_at_utc: string; revoked_at_utc: string | null;
  scopes: string[]; created_by: string | null;
}

export interface AccessApiKeyCreateInputDTO {
  principal_id: string; display_name?: string; expires_at_utc?: string | null;
  scopes?: string[];
}

/**
 * The data-scope families this deployment declares (`GET /api/access/data-scopes`).
 *
 * It is a catalogue, not a policy: an entitlement may name any of these, and a value outside it is
 * one nothing recognises. Typed as itself rather than as an open record so a surface that offers
 * scopes is offering the deployment's own declaration.
 */
export interface DataScopeCatalogueDTO {
  public_baseline: string[];
  commercial: string[];
  wildcard: string;
}

/** One entry of a first-run setup page: a registered source, or a product capability. */
export interface SetupItemDTO {
  item_id: string;
  source_id?: string;
  source_system?: string;
  category?: string;
  integration?: string;
  /**
   * How the product connects to it today: open, approval, approval_and_key, key, model,
   * licensed_key, licensed_import, licensed_none, register, template; for the book and people
   * pages: import, api_key, admin.
   */
  connection: string;
  credential_provider?: string | null;
  key_registration_url?: string | null;
  licence_family?: string | null;
  import_tools?: string[];
  tool?: string;
  datasets?: string[];
}

/** Where an audit walk stands (#59): the anchor, whether more matches exist, the next cursor. */
export interface AuditContinuationDTO {
  anchor_utc: string;
  has_more: boolean;
  cursor: string | null;
}

export interface AuditEventDTO {
  event_id: string; event_type: string; severity: string; principal: string;
  action: string; resource: string; outcome: string; detail: string;
  event_ts_utc: string; source_system: string; permission?: string | null;
  correlation_id?: string | null; client_type?: string | null;
}

export interface RuntimeDependencyStateDTO {
  state: string; detail?: string; checked_at_utc?: string;
  /** A stable code for `detail` (rendered through `runtime.dep_detail.<code>`). */
  detail_code?: string;
  last_heartbeat_at_utc?: string; age_seconds?: number;
  missing_tables?: string[]; configured?: boolean;
  /** Data-operations scheduler: what it last reported (absent when it never ran). */
  sources_scheduled?: number; registered_sources?: number; last_scan_at_utc?: string;
}

export interface RuntimeReleaseDTO {
  /** Simulated demo prices are valuing positions in this deployment (demo runs only). */
  demo_marks?: boolean;
  application_version: string;
  /** What people read: "1.0.0-beta" for 1.0.0-beta.1. */
  display_version?: string;
  release_channel: "preview" | "beta" | "rc" | "stable";
  git_sha: string | null;
  git_ref: string | null;
  build_run_id: string | null;
  build_timestamp: string | null;
  api_contract_version: string;
  database_schema_revision: string;
  minimum_supported_client: string;
  minimum_supported_server: string;
  solver_version: string;
  /** Installation region and its default basemap (open licence globally, none in China). */
  deployment?: { region: string; map_default_provider: string };
}

export interface RuntimeDependenciesDTO {
  generated_at_utc: string;
  database: RuntimeDependencyStateDTO;
  schedulers: Record<string, RuntimeDependencyStateDTO>;
  oidc: RuntimeDependencyStateDTO;
  llm: RuntimeDependencyStateDTO;
  streaming: RuntimeDependencyStateDTO;
}
