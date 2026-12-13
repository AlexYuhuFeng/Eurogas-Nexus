/**
 * HostCapabilities contract (Architecture V2 Wave 1).
 *
 * The product is a pure Web / installable PWA workspace (the Tauri desktop shell is retired).
 * Platform differences are still expressed through HostCapabilities rather than scattered
 * browser checks, so a future host adapter (OpenFin, FDC3, an Excel host) can plug in here
 * without any screen changing.
 *
 * This module is the single owner of that boundary:
 *
 * - `resolveHostKind` is the only place that decides browser tab vs installed PWA window;
 * - `hostCapabilities` declares what the product may rely on in the current browser.
 *
 * The host stays a host: no business rule, calculation, credential or data source
 * may live here. The module holds no secret and stores no token.
 */

/** `pwa` is the installed app window (`display-mode: standalone`); everything else is a tab. */
export type HostKind = "browser" | "pwa";

/** Capabilities a host may expose. A browser either implements them or reports false. */
export interface HostCapabilities {
  readonly kind: HostKind;
  /** The Notification API exists (permission is still requested separately). */
  readonly notifications: boolean;
  /** `window.open` can create sibling terminal windows. */
  readonly multiWindow: boolean;
  /** The Window Management API (`getScreenDetails`) can place windows per monitor. */
  readonly windowManagement: boolean;
  /** `BroadcastChannel` carries trader context between windows of this origin. */
  readonly broadcastChannel: boolean;
  /** The workspace runs as an installed PWA window. */
  readonly pwaStandalone: boolean;
}

/** A capability name, i.e. every `HostCapabilities` key except `kind`. */
export type HostCapabilityName = Exclude<keyof HostCapabilities, "kind">;

/** The minimum browser surface the detector needs; kept explicit so tests can inject one. */
export interface HostScope {
  readonly standalone?: boolean;
  readonly hasNotification?: boolean;
  readonly hasWindowOpen?: boolean;
  readonly hasScreenDetails?: boolean;
  readonly hasBroadcastChannel?: boolean;
}

/** An installed PWA window reports `display-mode: standalone` (or `window-controls-overlay`). */
export function resolveHostKind(scope: HostScope = currentHostScope()): HostKind {
  return scope.standalone ? "pwa" : "browser";
}

/** Reads the live browser surface; every probe is guarded so SSR and tests see an empty scope. */
export function currentHostScope(): HostScope {
  if (typeof window === "undefined") return {};
  let standalone = false;
  try {
    standalone =
      typeof window.matchMedia === "function" &&
      (window.matchMedia("(display-mode: standalone)").matches ||
        window.matchMedia("(display-mode: window-controls-overlay)").matches);
  } catch {
    standalone = false;
  }
  return {
    standalone,
    hasNotification: "Notification" in window,
    hasWindowOpen: typeof window.open === "function",
    hasScreenDetails: "getScreenDetails" in window,
    hasBroadcastChannel: typeof BroadcastChannel !== "undefined",
  };
}

/** Capabilities of the current browser (or of an injected scope, for tests and host adapters). */
export function hostCapabilities(scope: HostScope = currentHostScope()): HostCapabilities {
  return {
    kind: resolveHostKind(scope),
    notifications: scope.hasNotification === true,
    multiWindow: scope.hasWindowOpen === true,
    windowManagement: scope.hasScreenDetails === true,
    broadcastChannel: scope.hasBroadcastChannel === true,
    pwaStandalone: scope.standalone === true,
  };
}

export function hostSupports(capability: HostCapabilityName, scope: HostScope = currentHostScope()): boolean {
  return hostCapabilities(scope)[capability];
}
