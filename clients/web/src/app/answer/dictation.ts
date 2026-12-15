/**
 * Dictation into the search bar: the microphone records a short clip, the server turns it into
 * text through the installation's own AI provider (never the browser's built-in speech
 * recognition, which would send the audio to the browser vendor outside the product's AI
 * controls and audit), and the text is put into the box for the person to read, correct and
 * send themselves. Nothing is asked or run on it automatically.
 *
 * Pure, so the rules and the recorder's life cycle are tested without a browser: whether the
 * button may show, which recording format to ask for, where the text goes in the box, and the
 * recorder as a state machine over injected media objects (every exit path stops the
 * microphone's tracks and clears its timers).
 */

/** The longest clip, unless the server says otherwise (`EUROGAS_NEXUS_AI_SPEECH_MAX_SECONDS`). */
export const DEFAULT_MAX_SECONDS = 30;
/** A clip with this long a quiet stretch after speech stops on its own. */
export const SILENCE_STOP_MS = 2_000;
/** Below this level (0–1) the microphone is taken as quiet. */
export const SILENCE_LEVEL = 0.04;
/** How often the elapsed time and the level are read while recording. */
export const TICK_MS = 100;
/** Low bitrate for the recording; what is uploaded is the 16 kHz WAV made from it (`wav.ts`). */
export const AUDIO_BITS_PER_SECOND = 32_000;
/** The id of the one-time privacy line in the person's seen notices (`hints_seen`). */
export const PRIVACY_NOTICE_ID = "palette.dictation.privacy";
/** The bar's shortcut for the microphone (no clash with the bar's own keys). */
export const DICTATION_SHORTCUT = "Alt+V";

/** Recording formats in order of preference; the browser's first supported one is used. */
export const MIME_PREFERENCE = [
  "audio/webm;codecs=opus",
  "audio/ogg;codecs=opus",
  "audio/webm",
  "audio/mp4",
] as const;

// ------------------------------------------------------------------------- availability

/** The server's `ai.dictation` (in `GET /api/me`). */
export interface DictationServerState {
  available: boolean;
  reason: string;
  provider?: string | null;
  max_seconds?: number | null;
}

/** What the server said; a server older than the field reads as unavailable (no button). */
export function dictationServerState(user: { ai?: { dictation?: DictationServerState | null } | null } | null | undefined): DictationServerState {
  const state = user?.ai?.dictation;
  if (!state || typeof state.available !== "boolean") return { available: false, reason: "unknown", provider: null };
  return {
    available: state.available,
    reason: String(state.reason ?? (state.available ? "on" : "switched_off")),
    provider: typeof state.provider === "string" && state.provider ? state.provider : null,
    max_seconds: typeof state.max_seconds === "number" && state.max_seconds > 0 ? state.max_seconds : DEFAULT_MAX_SECONDS,
  };
}

export interface BrowserMedia {
  isSecureContext?: boolean;
  mediaDevices?: { getUserMedia?: unknown } | null;
  MediaRecorder?: unknown;
}

/** Whether this browser can record here: `ok`, `insecure` (not HTTPS) or `unsupported`. */
export function browserSupport(env: BrowserMedia | null | undefined): "ok" | "insecure" | "unsupported" {
  if (!env) return "unsupported";
  if (env.isSecureContext === false) return "insecure";
  if (typeof env.mediaDevices?.getUserMedia !== "function" || typeof env.MediaRecorder !== "function") return "unsupported";
  return "ok";
}

/** The microphone shows only when the server can transcribe and the browser can record. */
export function dictationShown(server: DictationServerState, env: BrowserMedia | null | undefined): boolean {
  return server.available && browserSupport(env) === "ok";
}

/** The recording format to ask for, or `""` to let the browser choose. */
export function pickMimeType(isTypeSupported: ((type: string) => boolean) | undefined): string {
  if (typeof isTypeSupported !== "function") return "";
  for (const type of MIME_PREFERENCE) {
    try {
      if (isTypeSupported(type)) return type;
    } catch {
      // a browser that throws on the question: try the next
    }
  }
  return "";
}

/** Whether the one-time privacy line is still to be shown to this person. */
export function privacyNoticeDue(seen: ReadonlySet<string>): boolean {
  return !seen.has(PRIVACY_NOTICE_ID);
}

// ---------------------------------------------------------------------------- the text

/**
 * The box after the heard text is put in: it replaces the selection, or goes in at the caret;
 * a space keeps it apart from the words around it. The caret ends after the inserted text.
 */
export function insertDictated(value: string, start: number | null, end: number | null, heard: string): { value: string; caret: number } {
  const text = heard.trim();
  const from = clamp(start ?? value.length, value.length);
  const to = Math.max(from, clamp(end ?? from, value.length));
  if (!text) return { value, caret: to };
  const before = value.slice(0, from);
  const after = value.slice(to);
  const lead = before && !/\s$/.test(before) ? " " : "";
  const tail = after && !/^\s/.test(after) ? " " : "";
  const next = `${before}${lead}${text}${tail}${after}`;
  return { value: next, caret: before.length + lead.length + text.length };
}

function clamp(position: number, length: number): number {
  return Math.max(0, Math.min(length, Math.trunc(position)));
}

// ------------------------------------------------------------------------ the recorder

export type DictationError =
  | "permission_denied"
  | "no_microphone"
  | "insecure"
  | "unsupported"
  | "too_long"
  | "too_large"
  | "format"
  | "off"
  | "failed"
  | "empty";

export type DictationState =
  | { status: "idle" }
  | { status: "requesting" }
  | { status: "recording"; elapsedMs: number; level: number }
  | { status: "transcribing" }
  | { status: "done"; text: string }
  | { status: "error"; error: DictationError; reason?: string };

/** What the server answered for a clip (`POST /api/analysis/transcribe`). */
export interface TranscriptionReply {
  outcome: "answered" | "skipped" | "refused" | "failed";
  reason?: string;
  text?: string | null;
}

/** A failed upload, by HTTP status where there was one. */
export class TranscriptionHttpError extends Error {
  readonly status: number;
  constructor(status: number) {
    super(`transcription ${status}`);
    this.status = status;
  }
}

interface TrackLike { stop(): void }
interface StreamLike { getTracks(): TrackLike[] }
interface RecorderLike {
  state: string;
  mimeType?: string;
  ondataavailable: ((event: { data: Blob | { size: number } }) => void) | null;
  onstop: (() => void) | null;
  onerror?: ((event: unknown) => void) | null;
  start(timeslice?: number): void;
  stop(): void;
}
interface MeterLike { level(): number; close(): void }

export interface RecorderDeps {
  getUserMedia: (constraints: { audio: true }) => Promise<StreamLike>;
  createRecorder: (stream: StreamLike, options: { mimeType?: string; audioBitsPerSecond: number }) => RecorderLike;
  isTypeSupported?: (type: string) => boolean;
  /** The microphone's level, 0–1 (an AnalyserNode in the browser); optional. */
  createMeter?: (stream: StreamLike) => MeterLike | null;
  makeBlob: (parts: unknown[], type: string) => Blob | { size: number; type: string };
  /**
   * The recorded clip as 16 kHz mono PCM16 WAV (`wav.ts`), `null` when it cannot be decoded
   * here; then the original clip is sent. Optional: without it the clip is sent as recorded.
   */
  toWav?: (clip: Blob | { size: number; type: string }, signal: AbortSignal) => Promise<Blob | null>;
  transcribe: (clip: Blob | { size: number; type: string }, seconds: number, signal: AbortSignal) => Promise<TranscriptionReply>;
  now: () => number;
  setInterval: (fn: () => void, ms: number) => unknown;
  clearInterval: (handle: unknown) => void;
  onState: (state: DictationState) => void;
  maxSeconds?: number;
  /** Stop on its own after a quiet stretch following speech. */
  stopOnSilence?: boolean;
}

export interface DictationRecorder {
  /** Start recording; while recording, stop and send. */
  toggle(): void;
  /** Stop and send what was recorded. */
  stop(): void;
  /** Stop and discard: nothing is sent. */
  cancel(): void;
  /** Release everything (closing the bar, unmount): the microphone, timers, the upload. */
  dispose(): void;
  readonly state: DictationState;
}

/** The error a `getUserMedia` refusal stands for. */
export function mediaError(error: unknown): DictationError {
  const name = (error as { name?: string } | null)?.name ?? "";
  if (name === "NotAllowedError" || name === "PermissionDeniedError" || name === "SecurityError") return "permission_denied";
  if (name === "NotFoundError" || name === "DevicesNotFoundError" || name === "OverconstrainedError") return "no_microphone";
  if (name === "NotReadableError" || name === "TrackStartError") return "no_microphone";
  return "unsupported";
}

/** The error a server reply stands for (`null`: the text came back). */
export function replyError(reply: TranscriptionReply): { error: DictationError; reason?: string } | null {
  if (reply.outcome === "answered") return reply.text && reply.text.trim() ? null : { error: "empty" };
  if (reply.outcome === "skipped") return { error: "off", reason: reply.reason };
  if (reply.outcome === "refused" && reply.reason === "audio_too_long") return { error: "too_long" };
  if (reply.outcome === "refused" && reply.reason === "audio_too_large") return { error: "too_large" };
  if (reply.outcome === "refused" && (reply.reason === "audio_format_unsupported" || reply.reason === "audio_invalid")) return { error: "format" };
  // DeepSeek's recogniser refused the clip (bad format, or too large): nothing to retry.
  if (reply.outcome === "failed" && reply.reason === "asr_bad_audio") return { error: "format" };
  if (reply.outcome === "failed" && reply.reason === "asr_too_large") return { error: "too_large" };
  return { error: "failed", reason: reply.reason };
}

export function createDictationRecorder(deps: RecorderDeps): DictationRecorder {
  const maxMs = Math.max(1, deps.maxSeconds ?? DEFAULT_MAX_SECONDS) * 1000;
  let state: DictationState = { status: "idle" };
  let stream: StreamLike | null = null;
  let recorder: RecorderLike | null = null;
  let meter: MeterLike | null = null;
  let ticker: unknown = null;
  let upload: AbortController | null = null;
  let chunks: unknown[] = [];
  let startedAt = 0;
  let heardAt: number | null = null;
  let discard = false;
  /** Bumped by every start, cancel and dispose: a late answer of an earlier run is ignored. */
  let run = 0;
  let disposed = false;

  const set = (next: DictationState) => {
    state = next;
    if (!disposed) deps.onState(next);
  };

  function release() {
    if (ticker !== null) deps.clearInterval(ticker);
    ticker = null;
    try { meter?.close(); } catch { /* already closed */ }
    meter = null;
    for (const track of stream?.getTracks() ?? []) {
      try { track.stop(); } catch { /* already stopped */ }
    }
    stream = null;
  }

  function stopRecorder() {
    const active = recorder;
    if (active && active.state !== "inactive") {
      try { active.stop(); } catch { /* the stop event will not come: finish here */ active.onstop?.(); }
    }
  }

  async function start() {
    const mine = ++run;
    discard = false;
    chunks = [];
    heardAt = null;
    set({ status: "requesting" });
    let media: StreamLike;
    try {
      media = await deps.getUserMedia({ audio: true });
    } catch (error) {
      if (mine === run) set({ status: "error", error: mediaError(error) });
      return;
    }
    if (mine !== run || disposed) {
      // Cancelled while the browser asked: give the microphone straight back.
      for (const track of media.getTracks()) track.stop();
      return;
    }
    stream = media;
    const mimeType = pickMimeType(deps.isTypeSupported);
    let active: RecorderLike;
    try {
      active = deps.createRecorder(media, { ...(mimeType ? { mimeType } : {}), audioBitsPerSecond: AUDIO_BITS_PER_SECOND });
    } catch {
      release();
      set({ status: "error", error: "unsupported" });
      return;
    }
    recorder = active;
    try { meter = deps.createMeter?.(media) ?? null; } catch { meter = null; }
    active.ondataavailable = (event) => {
      if (event.data && event.data.size > 0) chunks.push(event.data);
    };
    active.onerror = () => {
      discard = true;
      stopRecorder();
      release();
      recorder = null;
      if (mine === run) set({ status: "error", error: "failed" });
    };
    active.onstop = () => {
      const seconds = Math.min(maxMs, deps.now() - startedAt) / 1000;
      const type = active.mimeType || mimeType || "audio/webm";
      release();
      recorder = null;
      if (discard || mine !== run) {
        chunks = [];
        if (mine === run && state.status !== "error") set({ status: "idle" });
        return;
      }
      const clip = deps.makeBlob(chunks, type);
      chunks = [];
      void send(clip, seconds, mine);
    };
    startedAt = deps.now();
    try {
      active.start();
    } catch {
      release();
      recorder = null;
      set({ status: "error", error: "unsupported" });
      return;
    }
    set({ status: "recording", elapsedMs: 0, level: 0 });
    ticker = deps.setInterval(() => tick(mine), TICK_MS);
  }

  function tick(mine: number) {
    if (mine !== run || state.status !== "recording") return;
    const elapsed = deps.now() - startedAt;
    let level = 0;
    try { level = meter ? Math.max(0, Math.min(1, meter.level())) : 0; } catch { level = 0; }
    if (level >= SILENCE_LEVEL) heardAt = deps.now();
    set({ status: "recording", elapsedMs: Math.min(elapsed, maxMs), level });
    const quiet = deps.stopOnSilence && meter && heardAt !== null && deps.now() - heardAt >= SILENCE_STOP_MS;
    if (elapsed >= maxMs || quiet) stop();
  }

  async function send(clip: Blob | { size: number; type: string }, seconds: number, mine: number) {
    if (!clip.size) {
      set({ status: "error", error: "empty" });
      return;
    }
    set({ status: "transcribing" });
    const controller = new AbortController();
    upload = controller;
    try {
      let body = clip;
      if (deps.toWav) {
        try {
          // WAV is what recognisers read; if it cannot be made, the original goes as it is.
          body = (await deps.toWav(clip, controller.signal)) ?? clip;
        } catch {
          body = clip;
        }
        if (mine !== run) return;
      }
      const reply = await deps.transcribe(body, seconds, controller.signal);
      if (mine !== run) return;
      const problem = replyError(reply);
      set(problem ? { status: "error", ...problem } : { status: "done", text: String(reply.text).trim() });
    } catch (error) {
      if (mine !== run) return;
      const status = error instanceof TranscriptionHttpError ? error.status : 0;
      set({ status: "error", error: status === 413 ? "too_large" : status === 422 ? "too_long" : status === 415 ? "unsupported" : "failed" });
    } finally {
      if (upload === controller) upload = null;
    }
  }

  function stop() {
    if (state.status === "requesting") {
      cancel();
      return;
    }
    if (state.status !== "recording") return;
    if (ticker !== null) deps.clearInterval(ticker);
    ticker = null;
    stopRecorder();
  }

  function cancel() {
    run += 1;
    discard = true;
    upload?.abort();
    upload = null;
    stopRecorder();
    release();
    recorder = null;
    chunks = [];
    set({ status: "idle" });
  }

  return {
    toggle() {
      if (disposed) return;
      if (state.status === "recording") stop();
      else if (state.status === "requesting") cancel();
      else if (state.status !== "transcribing") void start();
    },
    stop,
    cancel,
    dispose() {
      disposed = true; // the bar is gone: nothing more is said to it
      cancel();
    },
    get state() {
      return state;
    },
  };
}
