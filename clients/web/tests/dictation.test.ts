/**
 * Dictation into the search bar: when the microphone shows, where the heard text goes, the
 * recorder's life cycle over fake media objects (the microphone is released on every exit
 * path), the one-time privacy line, and the bar's wiring. No browser, no microphone, no server.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  AUDIO_BITS_PER_SECOND,
  DICTATION_SHORTCUT,
  PRIVACY_NOTICE_ID,
  TranscriptionHttpError,
  browserSupport,
  createDictationRecorder,
  dictationServerState,
  dictationShown,
  insertDictated,
  mediaError,
  pickMimeType,
  privacyNoticeDue,
  type DictationState,
  type RecorderDeps,
  type TranscriptionReply,
} from "../src/app/answer/dictation.ts";

const read = (path: string) => readFileSync(new URL(`../src/${path}`, import.meta.url), "utf8");
const en = JSON.parse(read("i18n/en.json")) as Record<string, string>;
const zh = JSON.parse(read("i18n/zh.json")) as Record<string, string>;

const BROWSER = { isSecureContext: true, mediaDevices: { getUserMedia: () => undefined }, MediaRecorder: function MediaRecorder() {} };
const ON = { ai: { dictation: { available: true, reason: "on", provider: "LOCALSPEECH", max_seconds: 30 } } };

// ------------------------------------------------------------------------ availability

test("the microphone shows only when the server can transcribe and the browser can record", () => {
  assert.equal(dictationShown(dictationServerState(ON), BROWSER), true);
  // An older server, AI off, or no speech model: no button.
  assert.equal(dictationShown(dictationServerState({ ai: { available: true, reason: "on" } } as never), BROWSER), false);
  assert.equal(dictationShown(dictationServerState(null), BROWSER), false);
  assert.equal(dictationShown(dictationServerState({ ai: { dictation: { available: false, reason: "not_configured" } } }), BROWSER), false);
  // A browser that cannot record here.
  assert.equal(dictationShown(dictationServerState(ON), { ...BROWSER, isSecureContext: false }), false);
  assert.equal(dictationShown(dictationServerState(ON), { ...BROWSER, MediaRecorder: undefined }), false);
  assert.equal(dictationShown(dictationServerState(ON), { ...BROWSER, mediaDevices: null }), false);
  assert.equal(browserSupport({ ...BROWSER, isSecureContext: false }), "insecure");
  assert.equal(browserSupport(null), "unsupported");
  assert.equal(dictationServerState(ON).provider, "LOCALSPEECH");
});

test("the recording format is the browser's first supported choice, opus preferred", () => {
  assert.equal(pickMimeType(() => true), "audio/webm;codecs=opus");
  assert.equal(pickMimeType((type) => type === "audio/mp4"), "audio/mp4"); // Safari
  assert.equal(pickMimeType((type) => type.startsWith("audio/ogg")), "audio/ogg;codecs=opus");
  assert.equal(pickMimeType(() => false), "");
  assert.equal(pickMimeType(undefined), "");
  assert.equal(pickMimeType(() => { throw new Error("no"); }), "");
});

// ----------------------------------------------------------------------------- the text

test("the heard text goes in at the caret, over a selection, or after what is typed", () => {
  assert.deepEqual(insertDictated("", 0, 0, " TTF Dec "), { value: "TTF Dec", caret: 7 });
  assert.deepEqual(insertDictated("price of", 8, 8, "TTF Dec"), { value: "price of TTF Dec", caret: 16 });
  assert.deepEqual(insertDictated("TTF  price", 4, 4, "Dec"), { value: "TTF Dec price", caret: 7 });
  assert.deepEqual(insertDictated("TTF Jan price", 4, 7, "Dec"), { value: "TTF Dec price", caret: 7 });
  assert.deepEqual(insertDictated("TTF", null, null, "十二月合约"), { value: "TTF 十二月合约", caret: 9 });
  assert.deepEqual(insertDictated("abc", 1, 99, "x"), { value: "a x", caret: 3 });
  assert.deepEqual(insertDictated("keep", 2, 2, "   "), { value: "keep", caret: 2 });
});

test("the privacy line is due once per person", () => {
  assert.equal(privacyNoticeDue(new Set()), true);
  assert.equal(privacyNoticeDue(new Set([PRIVACY_NOTICE_ID])), false);
  // A valid hints_seen id (the server's pattern), so it is kept with the person's preferences.
  assert.match(PRIVACY_NOTICE_ID, /^[a-z][a-z0-9_.-]{1,63}$/);
});

// ------------------------------------------------------------------------ the recorder

class FakeTrack {
  stopped = 0;
  stop() { this.stopped += 1; }
}

class FakeStream {
  tracks = [new FakeTrack()];
  getTracks() { return this.tracks; }
}

class FakeRecorder {
  state = "inactive";
  mimeType: string;
  ondataavailable: ((event: { data: { size: number } }) => void) | null = null;
  onstop: (() => void) | null = null;
  onerror: ((event: unknown) => void) | null = null;
  options: { mimeType?: string; audioBitsPerSecond: number };
  constructor(options: { mimeType?: string; audioBitsPerSecond: number }) {
    this.options = options;
    this.mimeType = options.mimeType ?? "";
  }
  start() { this.state = "recording"; }
  stop() {
    this.state = "inactive";
    this.ondataavailable?.({ data: { size: 1200 } });
    this.onstop?.();
  }
}

interface Harness {
  deps: RecorderDeps;
  states: DictationState[];
  streams: FakeStream[];
  recorders: FakeRecorder[];
  sent: Array<{ size: number; type: string; seconds: number; signal: AbortSignal }>;
  meters: { closed: number };
  timers: Map<number, () => void>;
  advance: (ms: number) => void;
  level: { value: number };
  answer: (reply: TranscriptionReply | Error) => void;
}

function harness(overrides: Partial<RecorderDeps> = {}): Harness {
  let clock = 0;
  let next = 1;
  const timers = new Map<number, () => void>();
  const states: DictationState[] = [];
  const streams: FakeStream[] = [];
  const recorders: FakeRecorder[] = [];
  const sent: Harness["sent"] = [];
  const meters = { closed: 0 };
  const level = { value: 0 };
  let pending: ((reply: TranscriptionReply | Error) => void) | null = null;
  const deps: RecorderDeps = {
    getUserMedia: async () => {
      const stream = new FakeStream();
      streams.push(stream);
      return stream;
    },
    createRecorder: (_stream, options) => {
      const recorder = new FakeRecorder(options);
      recorders.push(recorder);
      return recorder;
    },
    isTypeSupported: (type) => type === "audio/webm;codecs=opus",
    createMeter: () => ({ level: () => level.value, close: () => { meters.closed += 1; } }),
    makeBlob: (parts, type) => ({ size: (parts as Array<{ size: number }>).reduce((sum, part) => sum + part.size, 0), type }),
    transcribe: (clip, seconds, signal) => {
      sent.push({ size: clip.size, type: clip.type, seconds, signal });
      return new Promise((resolve, reject) => {
        pending = (reply) => (reply instanceof Error ? reject(reply) : resolve(reply));
      });
    },
    now: () => clock,
    setInterval: (fn) => {
      const id = next++;
      timers.set(id, fn);
      return id;
    },
    clearInterval: (handle) => { timers.delete(handle as number); },
    onState: (state) => states.push(state),
    maxSeconds: 30,
    stopOnSilence: true,
    ...overrides,
  };
  return {
    deps, states, streams, recorders, sent, meters, timers, level,
    advance(ms) {
      for (let step = 0; step < ms; step += 100) {
        clock += 100;
        for (const fn of [...timers.values()]) fn();
      }
    },
    answer(reply) { pending?.(reply); },
  };
}

const flush = () => new Promise<void>((resolve) => setImmediate(resolve));
const last = (h: Harness) => h.states.at(-1);
function released(h: Harness) {
  assert.ok(h.streams.every((stream) => stream.tracks.every((track) => track.stopped >= 1)), "a microphone track was left open");
  assert.equal(h.timers.size, 0, "a timer was left running");
}

test("press, speak, press again: the clip is sent and the text comes back", async () => {
  const h = harness();
  const recorder = createDictationRecorder(h.deps);
  recorder.toggle();
  await flush();
  assert.equal(last(h)?.status, "recording");
  assert.deepEqual(h.recorders[0].options, { mimeType: "audio/webm;codecs=opus", audioBitsPerSecond: AUDIO_BITS_PER_SECOND });
  h.level.value = 0.5;
  h.advance(1500);
  assert.deepEqual(last(h), { status: "recording", elapsedMs: 1500, level: 0.5 });
  recorder.toggle();
  assert.equal(last(h)?.status, "transcribing");
  assert.deepEqual(h.sent.map(({ size, type, seconds }) => ({ size, type, seconds })), [{ size: 1200, type: "audio/webm;codecs=opus", seconds: 1.5 }]);
  released(h);
  assert.equal(h.meters.closed, 1);
  h.answer({ outcome: "answered", text: " TTF 十二月 " });
  await flush();
  assert.deepEqual(last(h), { status: "done", text: "TTF 十二月" });
});

test("the clip stops on its own at the limit", async () => {
  const h = harness({ stopOnSilence: false, maxSeconds: 5 });
  const recorder = createDictationRecorder(h.deps);
  recorder.toggle();
  await flush();
  h.level.value = 0.3;
  h.advance(6000);
  assert.equal(last(h)?.status, "transcribing");
  assert.equal(h.sent[0].seconds, 5);
  released(h);
});

test("about two quiet seconds after speech stop the clip; silence before speech does not", async () => {
  const h = harness();
  const recorder = createDictationRecorder(h.deps);
  recorder.toggle();
  await flush();
  h.advance(3000); // nothing said yet: keeps listening
  assert.equal(last(h)?.status, "recording");
  h.level.value = 0.4;
  h.advance(500);
  h.level.value = 0;
  h.advance(2100);
  assert.equal(last(h)?.status, "transcribing");
  released(h);
});

test("Esc discards: nothing is sent and the microphone is released", async () => {
  const h = harness();
  const recorder = createDictationRecorder(h.deps);
  recorder.toggle();
  await flush();
  h.advance(800);
  recorder.cancel();
  assert.deepEqual(last(h), { status: "idle" });
  assert.equal(h.sent.length, 0);
  released(h);
});

test("closing the bar while transcribing aborts the upload and ignores its answer", async () => {
  const h = harness();
  const recorder = createDictationRecorder(h.deps);
  recorder.toggle();
  await flush();
  h.advance(500);
  recorder.stop();
  const count = h.states.length;
  recorder.dispose();
  assert.equal(h.sent[0].signal.aborted, true);
  h.answer({ outcome: "answered", text: "late" });
  await flush();
  assert.equal(h.states.length, count, "no state after the bar closed");
  released(h);
  recorder.toggle(); // a disposed recorder does nothing
  await flush();
  assert.equal(h.streams.length, 1);
});

test("closing the bar while the browser asks for the microphone gives it straight back", async () => {
  let grant!: (stream: FakeStream) => void;
  const stream = new FakeStream();
  const h = harness({ getUserMedia: () => new Promise((resolve) => { grant = resolve as never; }) });
  const recorder = createDictationRecorder(h.deps);
  recorder.toggle();
  assert.equal(last(h)?.status, "requesting");
  recorder.dispose();
  grant(stream);
  await flush();
  assert.equal(stream.tracks[0].stopped, 1);
  assert.equal(h.recorders.length, 0);
});

test("a refused or missing microphone is an error in plain words, with nothing left open", async () => {
  for (const [name, error] of [["NotAllowedError", "permission_denied"], ["NotFoundError", "no_microphone"], ["NotReadableError", "no_microphone"], ["TypeError", "unsupported"]] as const) {
    const h = harness({ getUserMedia: async () => { throw Object.assign(new Error(name), { name }); } });
    const recorder = createDictationRecorder(h.deps);
    recorder.toggle();
    await flush();
    assert.deepEqual(last(h), { status: "error", error });
    assert.equal(mediaError({ name }), error);
    released(h);
  }
});

test("a recorder that fails mid-clip releases everything and says so", async () => {
  const h = harness();
  const recorder = createDictationRecorder(h.deps);
  recorder.toggle();
  await flush();
  h.recorders[0].onerror?.(new Error("device lost"));
  assert.deepEqual(last(h), { status: "error", error: "failed" });
  assert.equal(h.sent.length, 0);
  released(h);
});

test("the server's answers become the errors the person reads", async () => {
  const cases: Array<[TranscriptionReply | Error, DictationState]> = [
    [{ outcome: "skipped", reason: "switched_off" }, { status: "error", error: "off", reason: "switched_off" }],
    [{ outcome: "refused", reason: "audio_too_long" }, { status: "error", error: "too_long" }],
    [{ outcome: "failed", reason: "ai_deadline_exceeded" }, { status: "error", error: "failed", reason: "ai_deadline_exceeded" }],
    [{ outcome: "answered", text: "  " }, { status: "error", error: "empty" }],
    [new TranscriptionHttpError(413), { status: "error", error: "too_large" }],
    [new TranscriptionHttpError(429), { status: "error", error: "failed" }],
    [new Error("network"), { status: "error", error: "failed" }],
  ];
  for (const [reply, expected] of cases) {
    const h = harness();
    const recorder = createDictationRecorder(h.deps);
    recorder.toggle();
    await flush();
    h.advance(300);
    recorder.toggle();
    h.answer(reply);
    await flush();
    assert.deepEqual(last(h), expected);
    released(h);
  }
});

test("pressing again while the browser asks for the microphone cancels", async () => {
  const h = harness({ getUserMedia: () => new Promise(() => undefined) });
  const recorder = createDictationRecorder(h.deps);
  recorder.toggle();
  recorder.toggle();
  assert.deepEqual(last(h), { status: "idle" });
});

// ---------------------------------------------------------------------- the bar's wiring

test("the bar mounts the control with the box; the control releases on unmount and never runs the question", () => {
  const palette = read("components/CommandPalette.tsx");
  const control = read("components/DictationControl.tsx");
  assert.match(palette, /<DictationControl inputRef=\{inputRef\} query=\{query\} onQueryChange=\{onQueryChange\} \/>/);
  assert.match(palette, /ref=\{inputRef\}/);
  // Released when the bar closes (the palette renders nothing, so the control unmounts).
  assert.match(control, /useEffect\(\(\) => \(\) => \{\s*recorder\.current\?\.dispose\(\);/);
  // The text goes into the box only: no ask, no submit from the control.
  assert.doesNotMatch(control, /runAsk|onRunActive|requestSubmit|\.submit\(/);
  assert.match(control, /aria-keyshortcuts=\{DICTATION_SHORTCUT\}/);
  assert.match(control, /aria-label=/);
  assert.match(control, /aria-live="polite"/);
  // Never the browser's own speech recognition (it would send audio outside the AI controls).
  assert.doesNotMatch(control + read("app/answer/dictation.ts"), /SpeechRecognition/);
  assert.equal(DICTATION_SHORTCUT, "Alt+V");
});

test("the dictation shortcut does not clash with the bar's own keys", () => {
  const palette = read("components/CommandPalette.tsx");
  // The bar's keys: arrows, Enter, Tab, Esc, Ctrl/Cmd+C; Alt is not used there.
  assert.doesNotMatch(palette, /KeyV|key(\.toLowerCase\(\))? === "v"|[^!]event\.altKey/);
  assert.doesNotMatch(en["experience.palette.keyboard_help"], /Alt\+V/);
});

test("every dictation and AI-settings string exists in English and Chinese", () => {
  const keys = Object.keys(en).filter((key) => key.startsWith("answer.dictation.") || key.startsWith("ai.dictation.") || key.startsWith("ai.use.") || key.startsWith("ai.settings.use"));
  assert.ok(keys.length >= 30);
  for (const key of keys) {
    assert.ok(zh[key]?.trim(), `zh is missing ${key}`);
    assert.notEqual(zh[key], en[key], `zh repeats the English of ${key}`);
  }
  const control = read("components/DictationControl.tsx");
  for (const [, key] of control.matchAll(/\bt\(\s*"([^"]+)"/g)) {
    assert.ok(en[key] && zh[key], `missing ${key}`);
  }
  for (const error of ["permission_denied", "no_microphone", "insecure", "unsupported", "too_long", "too_large", "off", "failed", "empty"]) {
    assert.ok(en[`answer.dictation.error.${error}`] && zh[`answer.dictation.error.${error}`], error);
  }
  // The privacy line names the provider and says the audio is not kept.
  assert.match(en["answer.dictation.privacy"], /\{\{provider\}\}.*not stored/);
});

test("the client never names the backend package", () => {
  for (const path of ["components/DictationControl.tsx", "app/answer/dictation.ts", "components/DictationControl.css"]) {
    assert.doesNotMatch(read(path), new RegExp(["eurogas", "nexus"].join("_")));
  }
});

test("the AI settings list every use with its switch, dictation's state, and seconds of audio", () => {
  const panel = read("components/AiSettingsPanel.tsx");
  assert.match(panel, /settings\.uses\.map\(\(row\) =>/);
  assert.match(panel, /data-ai-use=\{row\.use\}/);
  assert.match(panel, /save\(\{ ai_features: \{ \[row\.use\]: event\.target\.checked \} \}\)/);
  assert.match(panel, /ai\.settings\.use_off_by_default/);
  assert.match(panel, /t\(`ai\.dictation\.\$\{settings\.dictation\.reason\}`/);
  // Seconds are the server's own sum, shown as written: no arithmetic on them here.
  assert.match(panel, /t\("ai\.usage\.seconds", \{ seconds: row\.audio_seconds \}\)/);
  for (const reason of ["on", "switched_off", "provider_disabled", "not_configured", "counterparty_names", "data_class", "no_provider", "role"]) {
    assert.ok(en[`ai.dictation.${reason}`] && zh[`ai.dictation.${reason}`], reason);
  }
});
