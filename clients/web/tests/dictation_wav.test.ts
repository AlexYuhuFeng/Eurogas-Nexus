/**
 * The clip dictation uploads: 16 kHz mono PCM16 WAV made from the recording (the encoder, the
 * decode, mono and resample pipeline over fake audio objects, the fallback to the original clip,
 * and the audio context closed on every path), and the recorder sending what it made.
 */
import assert from "node:assert/strict";
import test from "node:test";

import {
  createDictationRecorder,
  replyError,
  type DictationState,
  type RecorderDeps,
} from "../src/app/answer/dictation.ts";
import {
  WAV_HEADER_BYTES,
  WAV_SAMPLE_RATE,
  clipToWav,
  downmixToMono,
  encodeWav,
  type DecodedAudio,
  type WavDeps,
} from "../src/app/answer/wav.ts";

const text = (bytes: Uint8Array, from: number, to: number) => String.fromCharCode(...bytes.slice(from, to));

// -------------------------------------------------------------------------- the encoder

test("the header holds the RIFF, fmt and data fields of 16-bit PCM mono, little-endian", () => {
  const wav = encodeWav(new Float32Array([0, 0.5, -0.5]), 16_000);
  const view = new DataView(wav.buffer);
  assert.equal(wav.length, WAV_HEADER_BYTES + 6);
  assert.equal(text(wav, 0, 4), "RIFF");
  assert.equal(view.getUint32(4, true), 36 + 6);
  assert.equal(text(wav, 8, 12), "WAVE");
  assert.equal(text(wav, 12, 16), "fmt ");
  assert.equal(view.getUint32(16, true), 16);
  assert.equal(view.getUint16(20, true), 1, "PCM");
  assert.equal(view.getUint16(22, true), 1, "mono");
  assert.equal(view.getUint32(24, true), 16_000);
  assert.equal(view.getUint32(28, true), 32_000, "byte rate");
  assert.equal(view.getUint16(32, true), 2, "block align");
  assert.equal(view.getUint16(34, true), 16, "bits");
  assert.equal(text(wav, 36, 40), "data");
  assert.equal(view.getUint32(40, true), 6);
});

test("samples are 16-bit little-endian and one per input sample", () => {
  const wav = encodeWav(new Float32Array([0, 0.5, -0.5, 1, -1]));
  const view = new DataView(wav.buffer);
  const sample = (index: number) => view.getInt16(WAV_HEADER_BYTES + index * 2, true);
  assert.equal(sample(0), 0);
  assert.equal(sample(1), 16384);
  assert.equal(sample(2), -16384);
  assert.equal(sample(3), 32767);
  assert.equal(sample(4), -32768);
  // little-endian: 0x7fff is ff 7f in the byte stream
  assert.deepEqual([...wav.slice(WAV_HEADER_BYTES + 6, WAV_HEADER_BYTES + 8)], [0xff, 0x7f]);
});

test("values outside -1..1 are clipped and a broken sample is silence", () => {
  const wav = encodeWav(new Float32Array([3, -3, Number.NaN, Infinity]));
  const view = new DataView(wav.buffer);
  const sample = (index: number) => view.getInt16(WAV_HEADER_BYTES + index * 2, true);
  assert.deepEqual([sample(0), sample(1), sample(2), sample(3)], [32767, -32768, 0, 0]);
});

test("a clip's size follows its length: 30 s is under 1 MB and 60 s inside the 2 MiB cap", () => {
  assert.equal(encodeWav(new Float32Array(WAV_SAMPLE_RATE * 30)).length, 960_044);
  const longest = encodeWav(new Float32Array(WAV_SAMPLE_RATE * 60)).length;
  assert.equal(longest, 1_920_044);
  assert.ok(longest < 2 * 1024 * 1024);
});

test("channels are averaged and one channel is returned as it is", () => {
  const left = new Float32Array([1, 0.5, 0]);
  const right = new Float32Array([0, 0.5, -1, 9]);
  assert.deepEqual([...downmixToMono([left, right])], [0.5, 0.5, -0.5]);
  assert.equal(downmixToMono([left]), left);
  assert.equal(downmixToMono([]).length, 0);
});

// -------------------------------------------------------------------------- the pipeline

function audio(rate: number, ...channels: number[][]): DecodedAudio {
  const data = channels.map((values) => Float32Array.from(values));
  return { sampleRate: rate, numberOfChannels: data.length, getChannelData: (i) => data[i] };
}

function rig(decode: () => Promise<DecodedAudio>) {
  const log = { created: 0, closed: 0, resampled: [] as Array<[number, number, number]> };
  const deps: WavDeps = {
    createContext: () => {
      log.created += 1;
      return { decodeAudioData: decode, close: async () => { log.closed += 1; } };
    },
    resample: async (samples, from, to) => {
      log.resampled.push([samples.length, from, to]);
      return new Float32Array(Math.round((samples.length * to) / from)).fill(0.25);
    },
  };
  return { deps, log };
}

const clip = { arrayBuffer: async () => new ArrayBuffer(8) };

test("a stereo 48 kHz recording becomes mono 16 kHz PCM16 WAV and the context is closed", async () => {
  const h = rig(async () => audio(48_000, [1, 1, 1, 1, 1, 1], [0, 0, 0, 0, 0, 0]));
  const wav = await clipToWav(clip, h.deps);
  assert.ok(wav);
  assert.deepEqual(h.log.resampled, [[6, 48_000, 16_000]]);
  const view = new DataView(wav.buffer);
  assert.equal(view.getUint32(24, true), 16_000);
  assert.equal(view.getUint16(22, true), 1);
  assert.equal(view.getUint32(40, true), 2 * 2, "6 samples at 48 kHz are 2 at 16 kHz");
  assert.deepEqual([h.log.created, h.log.closed], [1, 1]);
});

test("a recording already at 16 kHz is not resampled", async () => {
  const h = rig(async () => audio(16_000, [0.1, 0.2]));
  const wav = await clipToWav(clip, h.deps);
  assert.equal(wav?.length, WAV_HEADER_BYTES + 4);
  assert.deepEqual(h.log.resampled, []);
  assert.equal(h.log.closed, 1);
});

test("a decode that fails gives null (the original is sent) and still closes the context", async () => {
  const h = rig(async () => { throw new Error("EncodingError"); });
  assert.equal(await clipToWav(clip, h.deps), null);
  assert.deepEqual([h.log.created, h.log.closed], [1, 1]);
});

test("a recording with no samples, or a failing resample, gives null and closes the context", async () => {
  const empty = rig(async () => audio(16_000, []));
  assert.equal(await clipToWav(clip, empty.deps), null);
  assert.equal(empty.log.closed, 1);
  const broken = rig(async () => audio(44_100, [0, 0, 0]));
  broken.deps.resample = async () => { throw new Error("no OfflineAudioContext"); };
  assert.equal(await clipToWav(clip, broken.deps), null);
  assert.equal(broken.log.closed, 1);
});

test("a context that cannot be created, or a clip that cannot be read, gives null", async () => {
  const deps: WavDeps = { createContext: () => { throw new Error("no AudioContext"); }, resample: async (s) => s };
  assert.equal(await clipToWav(clip, deps), null);
  const h = rig(async () => audio(16_000, [0]));
  assert.equal(await clipToWav({ arrayBuffer: async () => { throw new Error("gone"); } }, h.deps), null);
  assert.equal(h.log.created, 0);
});

test("an aborted run gives null and the context is still closed", async () => {
  const controller = new AbortController();
  const h = rig(async () => { controller.abort(); return audio(16_000, [0.1]); });
  assert.equal(await clipToWav(clip, h.deps, controller.signal), null);
  assert.equal(h.log.closed, 1);
  const before = rig(async () => audio(16_000, [0.1]));
  assert.equal(await clipToWav(clip, before.deps, AbortSignal.abort()), null);
  assert.equal(before.log.created, 0, "nothing is opened for a run already cancelled");
});

test("a context that fails to close does not lose the clip", async () => {
  const h = rig(async () => audio(16_000, [0.1]));
  const original = h.deps.createContext;
  h.deps.createContext = () => ({ ...original(), close: async () => { throw new Error("closed"); } });
  assert.ok(await clipToWav(clip, h.deps));
});

// --------------------------------------------------------------------- the recorder sends it

class Track { stopped = 0; stop() { this.stopped += 1; } }
class Recorder {
  state = "inactive";
  mimeType = "audio/webm;codecs=opus";
  ondataavailable: ((event: { data: { size: number } }) => void) | null = null;
  onstop: (() => void) | null = null;
  start() { this.state = "recording"; }
  stop() { this.state = "inactive"; this.ondataavailable?.({ data: { size: 900 } }); this.onstop?.(); }
}

function recording(toWav: RecorderDeps["toWav"]) {
  const sent: Array<{ size: number; type: string }> = [];
  const states: DictationState[] = [];
  const tracks = [new Track()];
  const deps: RecorderDeps = {
    getUserMedia: async () => ({ getTracks: () => tracks }),
    createRecorder: () => new Recorder(),
    isTypeSupported: () => true,
    makeBlob: (parts, type) => ({ size: (parts as Array<{ size: number }>).reduce((n, p) => n + p.size, 0), type }),
    toWav,
    transcribe: async (body) => {
      sent.push({ size: body.size, type: body.type });
      return { outcome: "answered", text: "TTF" };
    },
    now: () => 0,
    setInterval: () => 1,
    clearInterval: () => undefined,
    onState: (state) => states.push(state),
  };
  const flush = () => new Promise<void>((resolve) => setImmediate(resolve));
  return { deps, sent, states, tracks, flush };
}

test("the WAV made from the recording is what is uploaded", async () => {
  const r = recording(async () => ({ size: 4000, type: "audio/wav" }));
  const recorder = createDictationRecorder(r.deps);
  recorder.toggle();
  await r.flush();
  recorder.toggle();
  await r.flush();
  assert.deepEqual(r.sent, [{ size: 4000, type: "audio/wav" }]);
  assert.equal(r.states.at(-1)?.status, "done");
  assert.equal(r.tracks[0].stopped >= 1, true);
});

for (const [name, toWav] of [
  ["cannot be decoded", async () => null],
  ["throws", async () => { throw new Error("decode"); }],
] as const) {
  test(`when the conversion ${name} the original clip is uploaded`, async () => {
    const r = recording(toWav);
    const recorder = createDictationRecorder(r.deps);
    recorder.toggle();
    await r.flush();
    recorder.toggle();
    await r.flush();
    assert.deepEqual(r.sent, [{ size: 900, type: "audio/webm;codecs=opus" }]);
    assert.equal(r.states.at(-1)?.status, "done");
  });
}

test("without a converter the clip is uploaded as recorded", async () => {
  const r = recording(undefined);
  const recorder = createDictationRecorder(r.deps);
  recorder.toggle();
  await r.flush();
  recorder.toggle();
  await r.flush();
  assert.deepEqual(r.sent, [{ size: 900, type: "audio/webm;codecs=opus" }]);
});

test("closing the bar during the conversion cancels it and uploads nothing", async () => {
  let signal: AbortSignal | undefined;
  let release: (blob: null) => void = () => undefined;
  const r = recording((_clip, abort) => {
    signal = abort;
    return new Promise<null>((resolve) => { release = resolve; });
  });
  const recorder = createDictationRecorder(r.deps);
  recorder.toggle();
  await r.flush();
  recorder.toggle();
  await r.flush();
  recorder.dispose();
  assert.equal(signal?.aborted, true);
  release(null);
  await r.flush();
  assert.deepEqual(r.sent, []);
});

test("a server that cannot read the format is told to the person plainly", () => {
  assert.deepEqual(replyError({ outcome: "refused", reason: "audio_format_unsupported" }), { error: "format" });
  assert.deepEqual(replyError({ outcome: "refused", reason: "audio_invalid" }), { error: "format" });
  assert.deepEqual(replyError({ outcome: "failed", reason: "asr_bad_audio" }), { error: "format" });
  assert.deepEqual(replyError({ outcome: "failed", reason: "asr_too_large" }), { error: "too_large" });
});
