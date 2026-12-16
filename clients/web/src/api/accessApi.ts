/** Auth, MFA, RBAC user/API-key administration, audit log, and first-run setup API methods. */

import type {
  AccessApiKeyCreateInputDTO,
  AccessApiKeyDTO,
  AccessUserCreateInputDTO,
  AccessUserCreatedDTO,
  AccessUserDTO,
  AccessUserPatchInputDTO,
  AccountOptionsDTO,
  ApiMeta,
  ApiRequestOptions,
  ApiResponse,
  AuditContinuationDTO,
  AuditEventDTO,
  AuthStatusDTO,
  CurrentUserDTO,
  DataScopeCatalogueDTO,
  DevLoginIdentityDTO,
  LocalLoginDTO,
  MarketDataLicenceDTO,
  MarketDataLicenceInput,
  MfaConfirmedDTO,
  MfaEnrolmentDTO,
  MfaStatusDTO,
  SetupViewDTO,
} from "./types/index";

export interface AccessApiTransport {
  get: <T, M = ApiMeta>(
    path: string,
    params?: Record<string, string> | URLSearchParams,
    options?: ApiRequestOptions,
  ) => Promise<ApiResponse<T, M>>;
  post: <T>(path: string, body: unknown, options?: ApiRequestOptions) => Promise<ApiResponse<T>>;
  put: <T>(path: string, body: unknown, options?: { quiet?: boolean }) => Promise<ApiResponse<T>>;
  patch: <T>(path: string, body: unknown, options?: { quiet?: boolean }) => Promise<ApiResponse<T>>;
  del: <T>(path: string, options?: { quiet?: boolean }) => Promise<ApiResponse<T>>;
}

export function createAccessApi({ get, post, put, patch, del }: AccessApiTransport) {
  return {
    me: (options?: ApiRequestOptions) => get<CurrentUserDTO>("/me", undefined, options),
    authStatus: () => get<AuthStatusDTO>("/auth/status"),
    /** Development-only credential login. A browser gets the HttpOnly session cookie. */
    login: (username: string, password: string) =>
      post<DevLoginIdentityDTO>("/dev/auth/login", { username, password }),
    /**
     * Local-account sign-in (firms without SSO). A temporary password answers
     * `password_change_required` with a single-use `change_token` instead of a session.
     */
    localLogin: (username: string, password: string) =>
      post<LocalLoginDTO>("/auth/login", { username, password }),
    /** The forced password change after a temporary password; opens the session. */
    completePasswordChange: (changeToken: string, newPassword: string) =>
      post<LocalLoginDTO>("/auth/password-change", {
        change_token: changeToken,
        new_password: newPassword,
      }),
    /** The code step of a sign-in with a second factor (authenticator or recovery code). */
    verifyMfa: (mfaToken: string, code: { code?: string; recovery_code?: string }) =>
      post<LocalLoginDTO>("/auth/mfa/verify", { mfa_token: mfaToken, ...code }),
    /** The caller's second factor: enrolled, required by policy. */
    mfaStatus: () => get<MfaStatusDTO>("/me/mfa"),
    /** A new authenticator secret, shown once; active after confirmation. */
    enrolMfa: () => post<MfaEnrolmentDTO>("/me/mfa/enrol", {}),
    /** Confirm the secret with a code; answers the recovery codes once. */
    confirmMfa: (code: string) => post<MfaConfirmedDTO>("/me/mfa/confirm", { code }),
    /** A signed-in local-account user changes their own password (other sessions end). */
    changeOwnPassword: (currentPassword: string, newPassword: string) =>
      post<LocalLoginDTO>("/me/password", {
        current_password: currentPassword,
        new_password: newPassword,
      }),
    logout: (options?: ApiRequestOptions) => post<{ logged_out: boolean }>("/auth/logout", {}, options),
    accessUsers: () =>
      get<AccessUserDTO[], ApiMeta & { account_options?: AccountOptionsDTO }>("/access/users"),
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
      actor?: string;
      action?: string;
      resource?: string;
      outcome?: string;
      limit?: string;
      /** Window bounds, ISO-8601 with an offset, and the continuation cursor (#59). */
      start_utc?: string;
      end_utc?: string;
      cursor?: string;
    }) => get<AuditEventDTO[], ApiMeta & { continuation?: AuditContinuationDTO }>("/audit", params),
    ssoProfile: () => get<Record<string, unknown>>("/access/sso"),
    /** First-run setup (ADMIN): the welcome flow's pages and where it stands. */
    setup: (options?: ApiRequestOptions) => get<SetupViewDTO>("/setup", undefined, options),
    saveSetup: (status: "in_progress" | "completed" | "dismissed", step: string | null) =>
      put<SetupViewDTO>("/setup", { status, step }),
  };
}
