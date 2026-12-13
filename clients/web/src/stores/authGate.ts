/**
 * Authentication-first entry policy.
 *
 * Pure, dependency-free decisions shared by the API store, the shell and the
 * navigation guards. Nothing here inspects a credential or grants access: the
 * backend owns identity, the client only decides what may be mounted or
 * requested for a given identity state.
 */

import {
  AUTHENTICATED_AUTH_STATE,
  UNAUTHENTICATED_AUTH_STATE,
  isIdentityDeniedMessage,
  isIdentityGateOpen,
  type AuthState,
  type WorkspaceLoaderOutcome,
} from "./workspaceLoading.ts";

/** Safe, non-secret view of `GET /api/auth/status`. */
export interface AuthStatusSnapshot {
  oidcConfigured: boolean;
  sessionCookiePresent: boolean;
  profile: string | null;
  devLoginAvailable: boolean;
  /** Local accounts (user name and password, firms without SSO). */
  localLoginAvailable: boolean;
}

export const UNKNOWN_AUTH_STATUS: AuthStatusSnapshot = {
  oidcConfigured: false,
  sessionCookiePresent: false,
  profile: null,
  devLoginAvailable: false,
  localLoginAvailable: false,
};

function text(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

/**
 * Normalise `GET /api/auth/status` data. Unknown or malformed fields degrade to
 * the safest reading: no SSO, no development sign-in.
 */
export function authStatusSnapshot(data: unknown): AuthStatusSnapshot {
  if (!data || typeof data !== "object") return UNKNOWN_AUTH_STATUS;
  const payload = data as Record<string, unknown>;
  return {
    oidcConfigured: payload.oidc_configured === true,
    sessionCookiePresent: payload.session_cookie === true,
    profile: text(payload.profile),
    devLoginAvailable: payload.dev_login === true,
    localLoginAvailable: payload.local_login === true,
  };
}

/**
 * The user-name-and-password form is shown when the deployment offers local accounts or the
 * development/tester sign-in. One form serves both: local accounts are tried first (when
 * offered), then the tester sign-in.
 */
export function passwordFormOffered(status: AuthStatusSnapshot): boolean {
  return status.devLoginAvailable || status.localLoginAvailable;
}

/** Whether a failed tester sign-in should be retried as a local account. */
export function shouldTryLocalAfterDevFailure(status: AuthStatusSnapshot, message: string): boolean {
  if (!status.localLoginAvailable) return false;
  return /^API 40[13]\b/.test(message) || message.includes("invalid_credentials") || message.includes("identity_not_provisioned");
}

/** Whether a failed local sign-in should fall back to the tester sign-in. */
export function shouldTryDevAfterLocalFailure(status: AuthStatusSnapshot, message: string): boolean {
  if (!status.devLoginAvailable) return false;
  return /^API 401\b/.test(message) || message.includes("invalid_credentials");
}

/**
 * Development credential sign-in is offered only when the deployment's own
 * `/api/auth/status` advertises it. No client-side environment check can enable it.
 */
export function devLoginOffered(status: AuthStatusSnapshot): boolean {
  return status.devLoginAvailable;
}

export type IdentityFailureReason =
  | "identity_absent"
  | "identity_denied"
  | "identity_unreachable"
  | "server_not_configured";

/**
 * The server answered, but refuses everyone because it is not fully configured (a 5xx with
 * a `*_not_configured` code, e.g. no public API token in a release deployment). Telling the
 * user to check their connection would send them the wrong way: only IT can fix this.
 */
export function isServerConfigurationMessage(message: string): boolean {
  return /^API 5\d\d\b/.test(message) && /_not_configured\b/.test(message);
}

export interface IdentityResolution {
  authState: AuthState;
  failureReason: IdentityFailureReason | null;
}

/**
 * A 401 carrying the backend's `unauthenticated` code means no credential was
 * presented at all: that is an ordinary cold visit to the sign-in screen, not a
 * session the operator lost.
 */
export function isNoCredentialMessage(message: string): boolean {
  return (
    /^API 401\b/.test(message) &&
    (message.includes("unauthenticated") || message.includes("public_api_token_missing"))
  );
}

/**
 * Decide the auth state from a `GET /api/me` outcome. A denial is an explicit
 * "unauthenticated"; any other failure also fails closed, because access must
 * never be inferred from a request that did not succeed.
 */
export function resolveIdentity(
  outcome: WorkspaceLoaderOutcome<unknown>,
): IdentityResolution {
  if (outcome.ok) return { authState: AUTHENTICATED_AUTH_STATE, failureReason: null };
  const message = outcome.error.message;
  if (isServerConfigurationMessage(message)) {
    return { authState: UNAUTHENTICATED_AUTH_STATE, failureReason: "server_not_configured" };
  }
  if (!isIdentityDeniedMessage(message)) {
    return { authState: UNAUTHENTICATED_AUTH_STATE, failureReason: "identity_unreachable" };
  }
  return {
    authState: UNAUTHENTICATED_AUTH_STATE,
    failureReason: isNoCredentialMessage(message) ? "identity_absent" : "identity_denied",
  };
}

export const SESSION_EXPIRED_KEY = "auth.error_session_expired";
export const IDENTITY_UNREACHABLE_KEY = "auth.error_identity_unreachable";
export const SERVER_NOT_CONFIGURED_KEY = "auth.error_server_not_configured";

export const HTTPS_REQUIRED_KEY = "auth.error_https_required";

const LOOPBACK_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]", "::1"]);

/**
 * Whether a sign-in that the server accepted but whose session then read as signed out is the
 * browser refusing the `Secure` session cookie: the page is plain `http:` on an address that is
 * not loopback (a LAN address), where browsers drop Secure cookies. Left alone the person sees the
 * form come back with no reason; this names the cause. Loopback and `*.localhost` are treated as
 * secure contexts by browsers and never match.
 */
export function insecureSessionCookieSuspected(input: {
  /** The credential request itself returned 200. */
  loginAccepted: boolean;
  /** The identity read straight after it answered 401/403. */
  identityDenied: boolean;
  protocol: string;
  hostname: string;
}): boolean {
  if (!input.loginAccepted || !input.identityDenied) return false;
  if (input.protocol !== "http:") return false;
  const host = input.hostname.trim().toLowerCase();
  if (host === "" || LOOPBACK_HOSTS.has(host) || host.endsWith(".localhost")) return false;
  return true;
}

/** `null` means the sign-in screen shows no error banner: a cold visit is not a failure. */
export function identityFailureKey(reason: IdentityFailureReason | null): string | null {
  if (reason === "identity_denied") return SESSION_EXPIRED_KEY;
  if (reason === "identity_unreachable") return IDENTITY_UNREACHABLE_KEY;
  if (reason === "server_not_configured") return SERVER_NOT_CONFIGURED_KEY;
  return null;
}

/** Successful `POST /api/dev/auth/login` payload (development deployments only). */
export interface DevLoginIdentity {
  authenticated: boolean;
  principal_id: string;
  display_name: string;
  role: string;
  permissions: string[];
  csrf_token?: string | null;
}

/**
 * Provisional identity projection used between a successful development login
 * and the authoritative `GET /api/me` read. It only fills display fields so the
 * shell has a name to show; it never grants access.
 */
export function devLoginCurrentUser(data: DevLoginIdentity) {
  return {
    principal_id: data.principal_id,
    name: data.display_name,
    display_name: data.display_name,
    principal_type: "user",
    role: data.role,
    roles: [data.role],
    email: null,
    identity_source: "dev-credentials",
    status: "active",
    data_scopes: [] as string[],
    permissions: [...(data.permissions ?? [])],
    auth_method: "dev_login",
    csrf_token: data.csrf_token ?? null,
  };
}

/**
 * Re-bootstrapping identity must not unmount a working terminal, so an existing
 * authenticated state is preserved; every other state is re-resolved.
 */
export function bootstrapStartState(current: AuthState): AuthState {
  return isIdentityGateOpen(current) ? current : "unknown";
}

const DEV_LOGIN_ERROR_KEYS: Record<string, string> = {
  temporary_password_expired: "auth.error_temporary_expired",
  rate_limited: "auth.error_rate_limited",
  invalid_credentials: "auth.error_invalid_credentials",
  identity_not_provisioned: "auth.error_not_provisioned",
  dev_login_disabled: "auth.error_dev_login_disabled",
};

/**
 * Localise a backend auth failure by its machine code. Codes are matched before
 * HTTP status so a 403 provisioning failure never reads as a bad password. An
 * unrecognised 503 stays generic: it may mean the runtime DB, not a disabled
 * development login.
 */
export function devLoginErrorKey(message: string): string {
  for (const [code, key] of Object.entries(DEV_LOGIN_ERROR_KEYS)) {
    if (message.includes(code)) return key;
  }
  if (/^API 429\b/.test(message)) return "auth.error_rate_limited";
  if (/^API 401\b/.test(message)) return "auth.error_invalid_credentials";
  if (/^API 403\b/.test(message)) return "auth.error_not_provisioned";
  return "auth.error_generic";
}

const PASSWORD_POLICY_KEYS: Record<string, string> = {
  password_too_short: "auth.password_too_short",
  password_too_long: "auth.password_too_long",
  password_contains_username: "auth.password_contains_username",
  password_too_common: "auth.password_too_common",
  password_reused: "auth.password_reused",
  change_token_invalid: "auth.change_step_expired",
  current_password_incorrect: "auth.current_password_incorrect",
};

/** Localise a refused password change by its machine code (policy, expired step). */
export function passwordChangeErrorKey(message: string): string {
  for (const [code, key] of Object.entries(PASSWORD_POLICY_KEYS)) {
    if (message.includes(code)) return key;
  }
  return "auth.error_generic";
}

/** Localise a refused second-factor code by its machine code. */
export function mfaErrorKey(message: string): string {
  if (message.includes("mfa_challenge_invalid")) return "auth.mfa_step_expired";
  if (message.includes("mfa_code_invalid")) return "auth.mfa_code_invalid";
  if (/^API 429\b/.test(message) || message.includes("rate_limited")) return "auth.mfa_too_many";
  return "auth.error_generic";
}

/**
 * The client's own check before sending (the server re-checks): 12 to 128 characters, not the
 * user name, and the two entries agree. Returns an i18n key or null.
 */
export function newPasswordProblem(password: string, confirm: string, username = ""): string | null {
  const length = [...password.normalize("NFKC")].length;
  if (length < 12) return "auth.password_too_short";
  if (length > 128) return "auth.password_too_long";
  const name = username.trim().toLowerCase();
  if (name.length >= 3 && password.toLowerCase().includes(name)) return "auth.password_contains_username";
  if (password !== confirm) return "auth.password_mismatch";
  return null;
}

/** Localise an SSO start failure; an unconfigured provider is not an error of the operator. */
export function oidcSignInErrorKey(message: string): string {
  if (message.includes("oidc_not_configured")) return "auth.sso_unavailable";
  return "auth.error_sso_failed";
}

/**
 * Query parameters that carry workspace, trader or selection context. They must
 * survive only an authenticated session: an unauthenticated entry point is
 * rewritten without them so browser history cannot restore a protected view.
 */
export const PROTECTED_CONTEXT_QUERY_KEYS: readonly string[] = [
  "workspace",
  "task",
  "route",
  "resource",
  "case",
  "gasDay",
  "product",
  "hub",
];

/** Rewrite an entry URL to a credential-free one, keeping unrelated parameters. */
export function credentialFreeEntryUrl(href: string): string {
  const next = new URL(href);
  PROTECTED_CONTEXT_QUERY_KEYS.forEach((key) => next.searchParams.delete(key));
  next.hash = "";
  return next.toString();
}

/**
 * Whether an unauthenticated entry must drop its protected context.
 *
 * Only a finished denial qualifies: an explicit sign-out (notice) or a session
 * that was lost while in use (error). A plain anonymous visit keeps its
 * `?workspace=`/`?task=` because nothing is mounted while the gate is closed,
 * and the requested deep link is then honoured once sign-in succeeds instead of
 * silently dropping the visitor on the default landing page.
 */
export function shouldScrubEntryUrl(
  authState: AuthState,
  authErrorKey: string | null,
  authNoticeKey: string | null,
): boolean {
  if (isIdentityGateOpen(authState)) return false;
  if (authState === UNAUTHENTICATED_AUTH_STATE) {
    return Boolean(authErrorKey || authNoticeKey);
  }
  // Unresolved identity: still checking, so nothing has been denied yet.
  return false;
}

export const IDENTITY_SIGNAL_NAME = "eurogas:identity";

/**
 * Desktop startup signal. The Tauri shell cannot see React state, so identity
 * resolution is published on `window.__EUROGAS_IDENTITY__` and re-emitted as the
 * `eurogas:identity` custom event after every resolution change. The payload
 * carries no credential and no token.
 */
export interface IdentitySignalPayload {
  schemaVersion: number;
  state: AuthState;
  principalId: string | null;
  resolvedAtUtc: string;
}

export function identitySignalPayload(
  state: AuthState,
  principalId: string | null,
  resolvedAtUtc: string,
): IdentitySignalPayload {
  return {
    schemaVersion: 1,
    state,
    principalId: isIdentityGateOpen(state) ? principalId : null,
    resolvedAtUtc,
  };
}
