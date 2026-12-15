/**
 * The microphone in the search bar (Ctrl+K "Search or ask"): dictate a question, check it, send
 * it yourself.
 *
 * Shown only when the server says dictation can be used (`GET /api/me` → `ai.dictation`: the
 * administrator switched the use on and a speech model is configured) and this browser can
 * record in a secure context. Press it (or Alt+V in the bar) to start, again (or Enter) to stop
 * and send the clip; Esc discards it and nothing is sent; recording stops on its own at the
 * server's limit (30 s) or after about two quiet seconds. The server turns the clip into text
 * through the installation's own AI provider (`POST /api/analysis/transcribe`), never the
 * browser's speech recognition; the text is put in the box at the caret (or over the selection)
 * and the box keeps focus: nothing is asked until the person presses Enter.
 *
 * The microphone is released on every stop, on an error, when the bar closes and on unmount.
 * The first time, one line says where the audio goes (`hints_seen`, like the first-use hints).
 */
import { useCallback, useEffect, useRef, useState, type CSSProperties, type RefObject } from "react";
import { useTranslation } from "react-i18next";

import { transcribeSpeech } from "@/api/client";
import { WAV_MIME, browserResample, clipToWav, type WavContext } from "@/app/answer/wav";
import {
  DICTATION_SHORTCUT,
  PRIVACY_NOTICE_ID,
  TranscriptionHttpError,
  browserSupport,
  createDictationRecorder,
  dictationServerState,
  dictationShown,
  insertDictated,
  privacyNoticeDue,
  type DictationRecorder,
  type DictationState,
  type RecorderDeps,
} from "@/app/answer/dictation";
import { Icon } from "@/components/ui";
import { useHintsSeenStore } from "@/stores/hintsSeen";
import { useApiStore } from "@/stores/api";
import "./DictationControl.css";

interface DictationControlProps {
  /** The search box the text goes into. */
  inputRef: RefObject<HTMLInputElement | null>;
  query: string;
  onQueryChange: (value: string) => void;
}

/** The browser's media objects, read where they are (none during server rendering). */
function browserMedia() {
  if (typeof window === "undefined") return null;
  return {
    isSecureContext: window.isSecureContext,
    mediaDevices: globalThis.navigator?.mediaDevices ?? null,
    MediaRecorder: (globalThis as { MediaRecorder?: unknown }).MediaRecorder,
  };
}

/** The microphone's level from an AnalyserNode (root mean square of one frame, 0–1). */
function analyserMeter(stream: MediaStream) {
  const Context = (globalThis as { AudioContext?: typeof AudioContext }).AudioContext;
  if (!Context) return null;
  const context = new Context();
  const source = context.createMediaStreamSource(stream);
  const analyser = context.createAnalyser();
  analyser.fftSize = 512;
  source.connect(analyser);
  const frame = new Uint8Array(analyser.fftSize);
  return {
    level() {
      analyser.getByteTimeDomainData(frame);
      let sum = 0;
      for (const value of frame) sum += ((value - 128) / 128) ** 2;
      return Math.min(1, Math.sqrt(sum / frame.length) * 4);
    },
    close() {
      source.disconnect();
      void context.close().catch(() => undefined);
    },
  };
}

export function DictationControl({ inputRef, query, onQueryChange }: DictationControlProps) {
  const { t } = useTranslation();
  const server = dictationServerState(useApiStore((store) => store.currentUser));
  const seen = useHintsSeenStore((store) => store.seen);
  const dismiss = useHintsSeenStore((store) => store.dismiss);
  const [state, setState] = useState<DictationState>({ status: "idle" });
  const [notice, setNotice] = useState(false);
  const recorder = useRef<DictationRecorder | null>(null);
  const queryRef = useRef(query);
  queryRef.current = query;
  const shown = dictationShown(server, browserMedia());
  const maxSeconds = server.max_seconds ?? 30;

  const put = useCallback((text: string) => {
    const input = inputRef.current;
    const next = insertDictated(queryRef.current, input?.selectionStart ?? null, input?.selectionEnd ?? null, text);
    onQueryChange(next.value);
    // After the box shows the new value: keep focus, caret after the inserted words.
    requestAnimationFrame(() => {
      const box = inputRef.current;
      if (!box) return;
      box.focus();
      box.setSelectionRange(next.caret, next.caret);
    });
  }, [inputRef, onQueryChange]);

  const ensure = useCallback((): DictationRecorder => {
    if (recorder.current) return recorder.current;
    recorder.current = createDictationRecorder({
      getUserMedia: (constraints) => navigator.mediaDevices.getUserMedia(constraints),
      // The browser's recorder, seen through the few members the recorder module uses.
      createRecorder: (stream, options) =>
        new MediaRecorder(stream as MediaStream, options) as unknown as ReturnType<RecorderDeps["createRecorder"]>,
      isTypeSupported: (type) => MediaRecorder.isTypeSupported(type),
      createMeter: (stream) => analyserMeter(stream as MediaStream),
      makeBlob: (parts, type) => new Blob(parts as BlobPart[], { type }),
      toWav: async (clip, signal) => {
        const bytes = await clipToWav(clip as Blob, {
          createContext: () => new AudioContext() as unknown as WavContext,
          resample: browserResample,
        }, signal);
        return bytes ? new Blob([bytes as BlobPart], { type: WAV_MIME }) : null;
      },
      transcribe: async (clip, seconds, signal) => {
        try {
          return await transcribeSpeech(clip as Blob, seconds, signal);
        } catch (error) {
          const status = (error as { status?: number } | null)?.status;
          throw new TranscriptionHttpError(typeof status === "number" ? status : 0);
        }
      },
      now: () => performance.now(),
      setInterval: (fn, ms) => window.setInterval(fn, ms),
      clearInterval: (handle) => window.clearInterval(handle as number),
      onState: setState,
      maxSeconds,
      stopOnSilence: true,
    });
    return recorder.current;
  }, [maxSeconds]);

  // The heard text goes into the box once, then the control is ready again.
  useEffect(() => {
    if (state.status !== "done") return;
    put(state.text);
    if (notice) {
      dismiss([PRIVACY_NOTICE_ID]);
      setNotice(false);
    }
    setState({ status: "idle" });
  }, [state, put, notice, dismiss]);

  // Closing the bar or leaving it: the microphone, the timers and any upload are released.
  useEffect(() => () => {
    recorder.current?.dispose();
    recorder.current = null;
  }, []);

  const toggle = useCallback(() => {
    if (!shown) return;
    const support = browserSupport(browserMedia());
    if (support !== "ok") {
      setState({ status: "error", error: support });
      return;
    }
    if (privacyNoticeDue(seen)) setNotice(true);
    ensure().toggle();
  }, [shown, seen, ensure]);

  const active = state.status === "recording" || state.status === "requesting";

  // Alt+V in the bar starts or stops; while recording, Enter stops and sends, Esc discards.
  // Capture phase: these run before the bar's own Enter (choose) and Esc (close).
  useEffect(() => {
    if (!shown) return;
    function onKeyDown(event: KeyboardEvent) {
      const inBar = event.target instanceof Element && event.target.closest(".command-palette");
      if (!inBar || event.isComposing) return;
      if (event.altKey && !event.ctrlKey && !event.metaKey && event.code === "KeyV") {
        event.preventDefault();
        event.stopPropagation();
        toggle();
        return;
      }
      if (!active) return;
      if (event.key === "Enter") {
        event.preventDefault();
        event.stopPropagation();
        recorder.current?.stop();
      } else if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        recorder.current?.cancel();
      }
    }
    window.addEventListener("keydown", onKeyDown, true);
    return () => window.removeEventListener("keydown", onKeyDown, true);
  }, [shown, active, toggle]);

  if (!shown) return null;

  const seconds = state.status === "recording" ? Math.floor(state.elapsedMs / 1000) : 0;
  const level = state.status === "recording" ? Math.round(state.level * 100) / 100 : 0;
  const message =
    state.status === "requesting" ? t("answer.dictation.requesting")
    : state.status === "recording" ? t("answer.dictation.listening", { seconds, max: maxSeconds })
    : state.status === "transcribing" ? t("answer.dictation.transcribing")
    : state.status === "error" ? t(`answer.dictation.error.${state.error}`, { max: maxSeconds })
    : "";
  const provider = server.provider;

  return (
    <>
      <button
        type="button"
        className="dictation-mic"
        data-dictation-state={state.status}
        aria-pressed={active}
        aria-keyshortcuts={DICTATION_SHORTCUT}
        aria-label={active ? t("answer.dictation.stop") : t("answer.dictation.start")}
        title={`${active ? t("answer.dictation.stop") : t("answer.dictation.start")} (${DICTATION_SHORTCUT})`}
        disabled={state.status === "transcribing"}
        // Keep the caret in the box: a click on the microphone does not take focus from it.
        onMouseDown={(event) => event.preventDefault()}
        onClick={toggle}
      >
        <Icon name={active ? "stop-recording" : "microphone"} />
      </button>
      {(message || notice) && (
        <div className="dictation-status" data-dictation-status={state.status}>
          {state.status === "recording" && (
            <span
              className="dictation-level"
              aria-hidden="true"
              style={{ "--dictation-level": String(level) } as CSSProperties}
            />
          )}
          <span role={state.status === "error" ? "alert" : "status"} aria-live="polite">{message}</span>
          {notice && (
            <p className="dictation-privacy" data-dictation-privacy="">
              {provider
                ? t("answer.dictation.privacy", { provider })
                : t("answer.dictation.privacy_unnamed")}
            </p>
          )}
        </div>
      )}
    </>
  );
}
