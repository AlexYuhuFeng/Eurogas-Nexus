/**
 * EurogasNexus Pure Web / PWA Service Worker.
 *
 * Trading-safe caching policy:
 * - NETWORK-ONLY, never cached and never intercepted: `/api` and `/api/*` (live quotes,
 *   positions, auth cookies, SSE streams, OIDC redirects), `/live-stream-worker.js` (the shared
 *   SSE worker) and `/sw.js` itself. The worker does not call `respondWith` for them, so the
 *   browser's own network stack answers.
 * - Only GET requests are ever handled; every other method is untouched.
 * - Content-hashed `/assets/*`: cache-first (the file name changes whenever the content does).
 * - Other static files (`/icons/*`, `/brand/*`, manifest, favicons): stale-while-revalidate, so a
 *   changed icon or manifest arrives on the next load without a version bump.
 * - HTML navigations: network-first, never cached (the page is behind sign-in); only when the
 *   network is unreachable the `/splash.html` offline page is served.
 * - Only successful, same-origin, complete (200) responses are stored: an error page, an opaque
 *   cross-origin response or a partial (206) response is never cached.
 * - A new worker waits until the page asks it to take over (`SKIP_WAITING`), so a trader is
 *   never switched to new code under a running session; the page offers "Update available".
 * - Cache names are versioned: bump `CACHE_VERSION` to drop every older `eurogas-nexus-*` cache.
 */

const CACHE_VERSION = "v1";
const CACHE_PREFIX = "eurogas-nexus-";
const CACHE_NAME = `${CACHE_PREFIX}static-${CACHE_VERSION}`;
const PRECACHE_URLS = ["/splash.html", "/manifest.webmanifest", "/favicon.svg"];
const OFFLINE_PAGE = "/splash.html";

self.addEventListener("install", (event) => {
  // A failed precache (offline during install) must not block the worker from installing.
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then((cache) => cache.addAll(PRECACHE_URLS))
      .catch(() => undefined),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith(CACHE_PREFIX) && key !== CACHE_NAME)
            .map((key) => caches.delete(key)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("message", (event) => {
  if (event.data && event.data.type === "SKIP_WAITING") self.skipWaiting();
});

/** Paths that must always reach the network untouched. */
function isNetworkOnly(pathname) {
  return (
    pathname === "/api" ||
    pathname.startsWith("/api/") ||
    pathname === "/live-stream-worker.js" ||
    pathname === "/sw.js"
  );
}

function isHashedAsset(pathname) {
  return pathname.startsWith("/assets/");
}

function isRevalidatedStatic(pathname) {
  return (
    pathname.startsWith("/icons/") ||
    pathname.startsWith("/brand/") ||
    pathname === "/manifest.webmanifest" ||
    pathname === "/favicon.ico" ||
    pathname === "/favicon.svg" ||
    pathname === "/apple-touch-icon.png"
  );
}

/** A response worth keeping: complete, successful and from this origin. */
function isCacheable(response) {
  return response && response.status === 200 && response.type === "basic";
}

function store(request, response) {
  const copy = response.clone();
  return caches
    .open(CACHE_NAME)
    .then((cache) => cache.put(request, copy))
    .catch(() => undefined);
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;
  // A range request (media, resumed download) is never answered from a whole cached body.
  if (request.headers.has("range")) return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (isNetworkOnly(url.pathname)) return;

  if (isHashedAsset(url.pathname)) {
    event.respondWith(
      caches.match(request).then((cached) => {
        if (cached) return cached;
        return fetch(request).then((response) => {
          if (isCacheable(response)) event.waitUntil(store(request, response));
          return response;
        });
      }),
    );
    return;
  }

  if (isRevalidatedStatic(url.pathname)) {
    event.respondWith(
      caches.match(request).then((cached) => {
        const refresh = fetch(request).then((response) => {
          if (isCacheable(response)) event.waitUntil(store(request, response));
          return response;
        });
        if (!cached) return refresh;
        // Serve the stored copy now; a failed refresh keeps it.
        event.waitUntil(refresh.catch(() => undefined));
        return cached;
      }),
    );
    return;
  }

  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request).catch(() =>
        caches.match(OFFLINE_PAGE).then((hit) => hit || Response.error()),
      ),
    );
  }
});
