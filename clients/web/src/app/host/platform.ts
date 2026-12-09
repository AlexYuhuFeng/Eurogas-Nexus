/**
 * What the client may know about the reader's operating system, in one place. Platform
 * differences flow through the host layer (`app/host/`), never through a component reading
 * `navigator` itself (clients/web/tests/osSniffing.test.ts).
 */

function navigatorPlatform(): string {
  const nav = globalThis.navigator as (Navigator & { userAgentData?: { platform?: string } }) | undefined;
  return nav?.userAgentData?.platform || nav?.platform || "";
}

/** Shortcuts read ⌘ on Apple keyboards, Ctrl elsewhere. */
export function usesMacShortcuts(platform: string = navigatorPlatform()): boolean {
  return /Mac|iPhone|iPad|iOS/i.test(platform);
}

/** The browser's user agent, for a problem report's client context only. */
export function clientUserAgent(): string {
  return globalThis.navigator?.userAgent ?? "";
}
