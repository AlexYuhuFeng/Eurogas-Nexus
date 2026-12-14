/**
 * Whether the first-run setup question ("has this installation finished or dismissed setup?")
 * was already answered for this person in this browser session. The shell asks once per session
 * per signed-in person: an administrator whose setup is complete would otherwise re-ask on every
 * page load (`GET /api/setup` is on the 120-a-minute administration budget). A different person
 * signing in on the same tab asks again; a failed read records nothing, so the next load retries.
 */
export const SETUP_ASKED_KEY = "eurogas.setup.asked.v1";

interface SessionStore {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

export function setupAskedFor(store: SessionStore | null, principalId: string): boolean {
  try {
    return Boolean(principalId) && store?.getItem(SETUP_ASKED_KEY) === principalId;
  } catch {
    return false;
  }
}

export function recordSetupAsked(store: SessionStore | null, principalId: string): void {
  try {
    if (principalId) store?.setItem(SETUP_ASKED_KEY, principalId);
  } catch {
    // A private window: it is asked again on the next load.
  }
}
