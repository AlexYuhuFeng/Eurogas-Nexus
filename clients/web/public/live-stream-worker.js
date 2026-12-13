/**
 * SharedWorker SSE multiplexer for EurogasNexus Web / PWA multi-monitor trading terminals.
 *
 * Holds ONE EventSource to `/api/stream/live?topics=...` per browser origin/session and
 * fans out `ready`, `change` (including Tier 3 <25ms `quotes` deltas), `jobs`,
 * `opportunity`, `evaluated`, `heartbeat`, `warning`, and `revoked` frames to every open
 * browser tab and popped-out monitor window.
 *
 * Zero external dependencies; relies solely on standard browser SharedWorker + EventSource
 * with same-origin session cookies (`withCredentials: true`).
 */

const STREAM_EVENTS = [
  "ready",
  "change",
  "jobs",
  "opportunity",
  "evaluated",
  "heartbeat",
  "warning",
  "revoked",
];

/** @type {Set<MessagePort>} */
const ports = new Set();
/** @type {Map<MessagePort, { enabled: boolean; active: boolean; basePath: string; topics: string }>} */
const portState = new Map();

/** @type {EventSource | null} */
let source = null;
// The connection's identity: where it points and what it subscribes to. The resume id is not
// part of it, or every event (each one moves the id) and every window that attached would look
// like a different connection and replace the open one, dropping what is pushed meanwhile.
let currentUrl = "";
let lastEventId = null;
let lingerTimer = null;

function broadcast(message) {
  for (const port of ports) {
    try {
      port.postMessage(message);
    } catch {
      dropPort(port);
    }
  }
}

function desiredConnection() {
  for (const state of portState.values()) {
    if (state.enabled && state.active) {
      return state;
    }
  }
  return null;
}

function closeSource() {
  if (source) {
    try {
      source.close();
    } catch {
      // ignore close errors
    }
    source = null;
    currentUrl = "";
  }
}

function syncConnection() {
  const desired = desiredConnection();
  if (!desired) {
    if (!lingerTimer && source) {
      lingerTimer = setTimeout(() => {
        lingerTimer = null;
        if (!desiredConnection()) {
          closeSource();
        }
      }, 2500);
    }
    return;
  }
  if (lingerTimer) {
    clearTimeout(lingerTimer);
    lingerTimer = null;
  }
  const params = new URLSearchParams({ topics: desired.topics });
  const identity = `${desired.basePath}/stream/live?${params.toString()}`;
  if (source && currentUrl === identity && source.readyState !== EventSource.CLOSED) {
    return;
  }
  if (lastEventId) {
    params.set("last_event_id", lastEventId);
  }
  const url = `${desired.basePath}/stream/live?${params.toString()}`;
  closeSource();
  currentUrl = identity;
  const es = new EventSource(url, { withCredentials: true });
  source = es;

  let opened = false;
  es.onopen = () => {
    if (source !== es) return;
    opened = true;
    broadcast({ kind: "status", status: "open" });
  };

  es.onerror = () => {
    if (source !== es) return;
    // As the page's own transport (openEventStream in api/client.ts): an answer that is not a
    // stream (a 429 from the per-principal cap, a 5xx) closes the EventSource for good before it
    // ever opened and is a refusal; a dropped open connection is a plain error.
    const refused = !opened && es.readyState === EventSource.CLOSED;
    closeSource();
    broadcast({ kind: "status", status: refused ? "refused" : "error" });
  };

  for (const eventName of STREAM_EVENTS) {
    es.addEventListener(eventName, (event) => {
      if (source !== es) return;
      let payload = null;
      try {
        payload = event.data ? JSON.parse(event.data) : null;
      } catch {
        payload = null;
      }
      if (payload && typeof payload === "object" && typeof payload.event_id === "string" && payload.event_id) {
        lastEventId = payload.event_id;
      }
      if (eventName === "revoked") {
        lastEventId = null;
        closeSource();
      }
      broadcast({ kind: "event", name: eventName, payload });
    });
  }
}

function dropPort(port) {
  ports.delete(port);
  portState.delete(port);
  syncConnection();
}

self.onconnect = (connectEvent) => {
  const port = connectEvent.ports[0];
  if (!port) return;
  ports.add(port);
  portState.set(port, { enabled: false, active: false, basePath: "/api", topics: "" });

  port.onmessage = (event) => {
    const msg = event.data;
    if (!msg || typeof msg !== "object") return;
    if (msg.kind === "configure") {
      const prev = portState.get(port);
      const nextEnabled = Boolean(msg.enabled);
      if (prev && prev.enabled && !nextEnabled) {
        // Identity changed or signed out: clear cursor and drop connection immediately.
        lastEventId = null;
        closeSource();
      }
      portState.set(port, {
        enabled: nextEnabled,
        active: Boolean(msg.active),
        basePath: typeof msg.basePath === "string" && msg.basePath ? msg.basePath : "/api",
        topics: typeof msg.topics === "string" ? msg.topics : "",
      });
      if (typeof msg.lastEventId === "string" && msg.lastEventId && !lastEventId) {
        lastEventId = msg.lastEventId;
      }
      syncConnection();
    } else if (msg.kind === "reconnect") {
      if (typeof msg.lastEventId === "string" && msg.lastEventId) {
        lastEventId = msg.lastEventId;
      }
      closeSource();
      syncConnection();
    } else if (msg.kind === "disconnect") {
      dropPort(port);
    }
  };

  port.onmessageerror = () => dropPort(port);
  port.start();
};
