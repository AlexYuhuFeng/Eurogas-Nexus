/**
 * PWA service worker registration (`public/sw.js`) and the "Update available" signal.
 *
 * The worker is registered once the page has loaded, only over http(s) (never in a test or
 * server-render context) and never under the Vite dev server, where it would cache modules and
 * break hot reload. A new worker waits (`public/sw.js` does not skip waiting by itself): when one
 * is installed while an older one controls the page, `updateAvailable()` turns true and the shell
 * offers "Update available - Reload". Only the trader's choice (`applyServiceWorkerUpdate`) lets
 * the new worker take over, and the page reloads once when it does.
 *
 * The worker never touches `/api/*` or the live stream worker (see `public/sw.js`), so
 * registering it adds no cached trading data.
 */

export const SERVICE_WORKER_URL = "/sw.js";
/** How often an open terminal checks for a new worker: a session can outlive a release. */
export const SERVICE_WORKER_UPDATE_CHECK_MS = 60 * 60 * 1000;

export interface ServiceWorkerEnvironment {
  readonly dev: boolean;
  readonly protocol: string | undefined;
  readonly hasServiceWorker: boolean;
}

/** Register only over http(s), where service workers exist, and never in development. */
export function shouldRegisterServiceWorker(environment: ServiceWorkerEnvironment): boolean {
  if (environment.dev || !environment.hasServiceWorker) return false;
  return environment.protocol === "http:" || environment.protocol === "https:";
}

let waitingWorker: ServiceWorker | null = null;
let reloadRequested = false;
const listeners = new Set<() => void>();

function publish(): void {
  for (const listener of [...listeners]) listener();
}

/** Whether a new version is installed and waiting for the trader to reload. */
export function updateAvailable(): boolean {
  return waitingWorker !== null;
}

export function subscribeServiceWorkerUpdate(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Record a waiting worker (only an update counts: the first install has no controller yet). */
export function noteWaitingWorker(worker: ServiceWorker | null, hasController: boolean): void {
  if (worker && hasController && waitingWorker !== worker) {
    waitingWorker = worker;
    publish();
  }
}

/** Let the waiting worker take over; the page reloads once it controls the page. */
export function applyServiceWorkerUpdate(): void {
  const worker = waitingWorker;
  if (!worker) return;
  reloadRequested = true;
  worker.postMessage({ type: "SKIP_WAITING" });
}

function watchInstalling(
  registration: ServiceWorkerRegistration,
  hasController: () => boolean,
): void {
  const installing = registration.installing;
  if (!installing) return;
  installing.addEventListener("statechange", () => {
    if (installing.state === "installed") noteWaitingWorker(registration.waiting ?? installing, hasController());
  });
}

/** Register `/sw.js` after the page's load event. Safe to call anywhere; a no-op when not applicable. */
export function registerServiceWorker(
  environment: ServiceWorkerEnvironment = {
    dev: import.meta.env.DEV,
    protocol: typeof window === "undefined" ? undefined : window.location.protocol,
    hasServiceWorker: typeof navigator !== "undefined" && "serviceWorker" in navigator,
  },
): void {
  if (typeof window === "undefined" || !shouldRegisterServiceWorker(environment)) return;
  const container = navigator.serviceWorker;
  const hasController = () => container.controller !== null;

  container.addEventListener("controllerchange", () => {
    // The first claim of a fresh install is not an update; reload only after the trader's request.
    if (!reloadRequested) return;
    reloadRequested = false;
    window.location.reload();
  });

  const start = () => {
    container
      .register(SERVICE_WORKER_URL)
      .then((registration) => {
        noteWaitingWorker(registration.waiting, hasController());
        registration.addEventListener("updatefound", () => watchInstalling(registration, hasController));
        window.setInterval(() => {
          registration.update().catch(() => undefined);
        }, SERVICE_WORKER_UPDATE_CHECK_MS);
      })
      .catch(() => {
        // Registration is an enhancement: the terminal works without it.
      });
  };
  if (document.readyState === "complete") start();
  else window.addEventListener("load", start, { once: true });
}
