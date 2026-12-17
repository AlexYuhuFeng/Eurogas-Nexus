/** Sign-in, password change, MFA and the session: the store's access actions. */

import { api } from "@/api/client";
import {
  DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
  DEFAULT_LOGOUT_TIMEOUT_MS,
  AUTHENTICATED_AUTH_STATE,
  loadWorkspaceEndpoint,
  resetIdentityScopedCaches,
  UNAUTHENTICATED_AUTH_STATE,
  withAbortTimeout,
} from "../workspaceLoading";
import {
  HTTPS_REQUIRED_KEY,
  insecureSessionCookieSuspected,
  SESSION_EXPIRED_KEY,
  authStatusSnapshot,
  bootstrapStartState,
  devLoginCurrentUser,
  devLoginErrorKey,
  identityFailureKey,
  passwordChangeErrorKey,
  mfaErrorKey,
  shouldTryDevAfterLocalFailure,
  shouldTryLocalAfterDevFailure,
  resolveIdentity,
} from "../authGate";
import {
  DEFAULT_MONITORING_SUMMARY,
  SignedInData,
  endLiveSession,
  identityReadCoordinator,
  invalidateIdentitySession,
  isIdentityDenied,
  storeRuntime,
} from "../apiRuntime";
import type { ApiState } from "../apiState";
import type { StoreGet, StoreSet } from "./types";

export const accessActions = (
  set: StoreSet,
  get: StoreGet,
): Pick<
  ApiState,
  | "bootstrapIdentity"
  | "login"
  | "completePasswordChange"
  | "cancelPasswordChange"
  | "completeMfa"
  | "cancelMfa"
  | "finishMfaEnrolment"
  | "fetchMe"
  | "signIn"
  | "signOut"
> => ({
  bootstrapIdentity: async () => {
    // Identity first: no workspace, market, monitoring or stream request may be
    // issued before this resolves to an authenticated session.
    const requestGeneration = identityReadCoordinator.capture();
    set((state) => ({
      authState: bootstrapStartState(state.authState),
      authErrorKey: null,
      authNoticeKey: null,
    }));
    endLiveSession();
    const [meOutcome, statusResult] = await Promise.all([
      loadWorkspaceEndpoint(api.me, {
        retries: 0,
        timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
      }),
      loadWorkspaceEndpoint(api.authStatus, {
        retries: 0,
        timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
      }),
    ]);
    if (!identityReadCoordinator.isCurrent(requestGeneration)) return;
    const authStatus = statusResult.ok
      ? authStatusSnapshot(statusResult.value.data)
      : get().authStatus;
    const identity = resolveIdentity(meOutcome);
    if (!meOutcome.ok) {
      invalidateIdentitySession();
      set({
        ...resetIdentityScopedCaches(DEFAULT_MONITORING_SUMMARY),
        authStatus,
        authErrorKey: identityFailureKey(identity.failureReason),
      });
      return;
    }
    const csrf = meOutcome.value.data.csrf_token;
    if (csrf) {
      const { setCsrfToken } = await import("@/api/client");
      if (!identityReadCoordinator.isCurrent(requestGeneration)) return;
      // Browser sessions use the cookie; CSRF token is kept in memory for
      // cookie-authenticated mutations.
      setCsrfToken(csrf);
    }
    set({
      authState: AUTHENTICATED_AUTH_STATE,
      authStatus,
      authErrorKey: null,
      currentUser: meOutcome.value.data,
    });
  },

  login: async (username, password) => {
    if (storeRuntime.logoutInProgress) return;
    const requestGeneration = identityReadCoordinator.capture();
    set({ authBusy: true, authErrorKey: null, authNoticeKey: null, passwordChange: null, passwordChangeErrorKey: null });
    const status = get().authStatus;
    try {
      // One form serves local accounts and the tester sign-in (demo/development): local
      // accounts first when offered, falling back to the tester sign-in on 401/invalid_credentials.
      let data: SignedInData | null = null;
      let localFailure: unknown = null;
      if (status.localLoginAvailable) {
        try {
          const local = (await api.localLogin(username, password)).data;
          if (!identityReadCoordinator.isCurrent(requestGeneration) || storeRuntime.logoutInProgress) return;
          if (local.password_change_required && local.change_token) {
            set({
              authBusy: false,
              passwordChange: { token: local.change_token, displayName: local.display_name, username },
            });
            return;
          }
          if (local.mfa_required && local.mfa_token) {
            set({ authBusy: false, mfaStep: { token: local.mfa_token, displayName: local.display_name } });
            return;
          }
          data = local;
        } catch (error) {
          if (!shouldTryDevAfterLocalFailure(status, String(error))) throw error;
          localFailure = error;
        }
      }
      if (localFailure !== null || (!status.localLoginAvailable && status.devLoginAvailable) || (!status.localLoginAvailable && !status.devLoginAvailable)) {
        try {
          data = (await api.login(username, password)).data;
        } catch (error) {
          if (!shouldTryLocalAfterDevFailure(status, String(error)) || localFailure !== null) throw error;
          const local = (await api.localLogin(username, password)).data;
          if (!identityReadCoordinator.isCurrent(requestGeneration) || storeRuntime.logoutInProgress) return;
          if (local.password_change_required && local.change_token) {
            set({
              authBusy: false,
              passwordChange: { token: local.change_token, displayName: local.display_name, username },
            });
            return;
          }
          if (local.mfa_required && local.mfa_token) {
            set({ authBusy: false, mfaStep: { token: local.mfa_token, displayName: local.display_name } });
            return;
          }
          data = local;
        }
      }
      if (!identityReadCoordinator.isCurrent(requestGeneration) || storeRuntime.logoutInProgress) return;
      if (data) await completeSignIn(data);
    } catch (error) {
      if (!identityReadCoordinator.isCurrent(requestGeneration)) return;
      invalidateIdentitySession();
      set({
        ...resetIdentityScopedCaches(DEFAULT_MONITORING_SUMMARY),
        authBusy: false,
        authErrorKey: devLoginErrorKey(String(error)),
      });
    }

    async function completeSignIn(data: SignedInData) {
      if (data.csrf_token) {
        const { setCsrfToken } = await import("@/api/client");
        setCsrfToken?.(data.csrf_token);
      }
      // The backend validated the credential and set the HttpOnly session cookie; this
      // response is never treated as an access decision.
      set({
        authState: AUTHENTICATED_AUTH_STATE,
        authBusy: false,
        authErrorKey: null,
        mfaEnrolmentRequired: Boolean(data.mfa_enrolment_required),
        currentUser: devLoginCurrentUser({
          authenticated: true,
          principal_id: data.principal_id ?? "",
          display_name: data.display_name,
          role: data.role ?? "",
          permissions: data.permissions ?? [],
          csrf_token: data.csrf_token ?? null,
        }),
      });
      // Replace the provisional projection with the authoritative identity read.
      await get().fetchMe();
      // Sign-in answered 200 yet the session did not hold: on a plain-http LAN address the browser
      // dropped the Secure cookie. Say so instead of showing the form again with no reason.
      if (
        get().authState !== AUTHENTICATED_AUTH_STATE &&
        get().authErrorKey === SESSION_EXPIRED_KEY &&
        typeof window !== "undefined" &&
        insecureSessionCookieSuspected({
          loginAccepted: true,
          identityDenied: true,
          protocol: window.location.protocol,
          hostname: window.location.hostname,
        })
      ) {
        set({ authErrorKey: HTTPS_REQUIRED_KEY });
      }
    }
  },

  completePasswordChange: async (newPassword) => {
    const step = get().passwordChange;
    if (!step || storeRuntime.logoutInProgress) return;
    const requestGeneration = identityReadCoordinator.capture();
    set({ authBusy: true, passwordChangeErrorKey: null });
    try {
      const response = await api.completePasswordChange(step.token, newPassword);
      if (!identityReadCoordinator.isCurrent(requestGeneration) || storeRuntime.logoutInProgress) return;
      if (response.data.mfa_required && response.data.mfa_token) {
        set({
          authBusy: false,
          passwordChange: null,
          mfaStep: { token: response.data.mfa_token, displayName: response.data.display_name },
        });
        return;
      }
      if (response.data.csrf_token) {
        const { setCsrfToken } = await import("@/api/client");
        setCsrfToken?.(response.data.csrf_token);
      }
      set({
        authState: AUTHENTICATED_AUTH_STATE,
        authBusy: false,
        authErrorKey: null,
        passwordChange: null,
        mfaEnrolmentRequired: Boolean(response.data.mfa_enrolment_required),
        currentUser: devLoginCurrentUser({
          authenticated: true,
          principal_id: response.data.principal_id ?? "",
          display_name: response.data.display_name,
          role: response.data.role ?? "",
          permissions: response.data.permissions ?? [],
          csrf_token: response.data.csrf_token ?? null,
        }),
      });
      await get().fetchMe();
    } catch (error) {
      if (!identityReadCoordinator.isCurrent(requestGeneration)) return;
      const key = passwordChangeErrorKey(String(error));
      if (key === "auth.change_step_expired") {
        set({ authBusy: false, passwordChange: null, authErrorKey: key });
        return;
      }
      set({ authBusy: false, passwordChangeErrorKey: key });
    }
  },

  cancelPasswordChange: () => set({ passwordChange: null, passwordChangeErrorKey: null, authBusy: false }),

  completeMfa: async (code, recovery) => {
    const step = get().mfaStep;
    if (!step || storeRuntime.logoutInProgress) return;
    const requestGeneration = identityReadCoordinator.capture();
    set({ authBusy: true, mfaErrorKey: null });
    try {
      const response = await api.verifyMfa(
        step.token,
        recovery ? { recovery_code: code.trim() } : { code: code.trim() },
      );
      if (!identityReadCoordinator.isCurrent(requestGeneration) || storeRuntime.logoutInProgress) return;
      if (response.data.csrf_token) {
        const { setCsrfToken } = await import("@/api/client");
        setCsrfToken?.(response.data.csrf_token);
      }
      set({
        authState: AUTHENTICATED_AUTH_STATE,
        authBusy: false,
        authErrorKey: null,
        mfaStep: null,
        currentUser: devLoginCurrentUser({
          authenticated: true,
          principal_id: response.data.principal_id ?? "",
          display_name: response.data.display_name,
          role: response.data.role ?? "",
          permissions: response.data.permissions ?? [],
          csrf_token: response.data.csrf_token ?? null,
        }),
      });
      await get().fetchMe();
    } catch (error) {
      if (!identityReadCoordinator.isCurrent(requestGeneration)) return;
      const key = mfaErrorKey(String(error));
      if (key === "auth.mfa_step_expired") {
        set({ authBusy: false, mfaStep: null, authErrorKey: key });
        return;
      }
      set({ authBusy: false, mfaErrorKey: key });
    }
  },

  cancelMfa: () => set({ mfaStep: null, mfaErrorKey: null, authBusy: false }),

  finishMfaEnrolment: async () => {
    set({ mfaEnrolmentRequired: false });
    await get().fetchMe();
  },

  fetchMe: async () => {
    if (storeRuntime.logoutInProgress) return;
    const requestGeneration = identityReadCoordinator.capture();
    try {
      const outcome = await loadWorkspaceEndpoint(api.me, {
        retries: 0,
        timeoutMs: DEFAULT_WORKSPACE_READ_TIMEOUT_MS,
      });
      if (!identityReadCoordinator.isCurrent(requestGeneration)) return;
      if (!outcome.ok) {
        const identity = resolveIdentity(outcome);
        invalidateIdentitySession();
        set({
          ...resetIdentityScopedCaches(DEFAULT_MONITORING_SUMMARY),
          authErrorKey: identityFailureKey(identity.failureReason),
        });
        return;
      }
      const response = outcome.value;
      const csrf = response.data.csrf_token;
      if (csrf) {
        const { setCsrfToken } = await import("@/api/client");
        if (!identityReadCoordinator.isCurrent(requestGeneration)) return;
        // Browser sessions use the cookie; CSRF token is kept in memory for
        // cookie-authenticated mutations.
        setCsrfToken(csrf);
      }
      set({ authState: AUTHENTICATED_AUTH_STATE, authErrorKey: null, currentUser: response.data });
    } catch (error) {
      if (!identityReadCoordinator.isCurrent(requestGeneration)) return;
      if (isIdentityDenied(error)) {
        invalidateIdentitySession();
        set({
          ...resetIdentityScopedCaches(DEFAULT_MONITORING_SUMMARY),
          authErrorKey: SESSION_EXPIRED_KEY,
        });
      }
    }
  },

  signIn: async () => {
    if (storeRuntime.logoutInProgress) return;
    const signInGeneration = identityReadCoordinator.capture();
    const signInIsCurrent = () =>
      !storeRuntime.logoutInProgress && identityReadCoordinator.isCurrent(signInGeneration);
    set({ authBusy: true, authErrorKey: null, authNoticeKey: null });
    const client = await import("@/api/client");
    if (!signInIsCurrent()) return;
    // Browser SSO leaves the client; the callback re-enters through /me.
    window.location.assign(`${client.configuredApiBaseUrl()}/auth/oidc/login`);
  },

  signOut: async () => {
    storeRuntime.logoutInProgress = true;
    // Fail closed first: the terminal unmounts and every identity-scoped slice
    // is cleared before the (best-effort) server-side revocation runs.
    invalidateIdentitySession();
    set({
      ...resetIdentityScopedCaches(DEFAULT_MONITORING_SUMMARY),
      authNoticeKey: "auth.notice_signed_out",
      authErrorKey: null,
    });
    try {
      // The logout route needs a valid credential, so client-stored auth is
      // cleared only after the revocation attempt.
      await withAbortTimeout(
        (signal) => api.logout({ signal }),
        DEFAULT_LOGOUT_TIMEOUT_MS,
      );
    } catch {
      // Server-side session may already be gone; local state is still cleared.
    } finally {
      try {
        const { clearStoredAuth } = await import("@/api/client");
        clearStoredAuth();
        set({ authState: UNAUTHENTICATED_AUTH_STATE, authBusy: false });
      } finally {
        storeRuntime.logoutInProgress = false;
      }
    }
  },
});
