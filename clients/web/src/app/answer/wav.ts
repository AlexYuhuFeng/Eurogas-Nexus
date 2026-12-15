/**
 * The clip the browser uploads for dictation: 16-bit PCM mono WAV at 16 kHz.
 *
 * Chrome and Edge record WebM and Safari records MP4, which a recogniser such as DeepSeek's
 * does not read (it takes 16-bit PCM WAV or Ogg Opus only); PCM16 WAV is read by that one and
 * by OpenAI-format servers alike. The recorder keeps `MediaRecorder` (small, robust) and, when
 * it stops, the clip is decoded, mixed down to mono, resampled to 16 kHz and written as a WAV by
 * the pure functions here. Size: 16 000 samples/s x 2 bytes = 32 000 bytes/s, so 30 s is about
 * 960 kB and the longest accepted clip (60 s) is 1.92 MB, inside the server's 2 MiB cap.
 *
 * Browser objects are injected (`WavDeps`), so the pipeline and its releases are tested without
 * a browser. If anything fails the caller uploads the original clip instead.
 */

/** The upload's sample rate: enough for speech, and a rate every recogniser accepts. */
export const WAV_SAMPLE_RATE = 16_000;
/** The WAV header's length in bytes (RIFF, `fmt ` and the `data` chunk header). */
export const WAV_HEADER_BYTES = 44;
export const WAV_MIME = "audio/wav";

/** Float samples (-1..1) as little-endian 16-bit PCM behind a 44-byte WAV header, mono. */
export function encodeWav(samples: Float32Array, sampleRate: number = WAV_SAMPLE_RATE): Uint8Array {
  const dataBytes = samples.length * 2;
  const out = new Uint8Array(WAV_HEADER_BYTES + dataBytes);
  const view = new DataView(out.buffer);
  const tag = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i += 1) view.setUint8(offset + i, text.charCodeAt(i));
  };
  tag(0, "RIFF");
  view.setUint32(4, 36 + dataBytes, true);
  tag(8, "WAVE");
  tag(12, "fmt ");
  view.setUint32(16, 16, true); // fmt chunk size
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true); // byte rate
  view.setUint16(32, 2, true); // block align
  view.setUint16(34, 16, true); // bits per sample
  tag(36, "data");
  view.setUint32(40, dataBytes, true);
  for (let i = 0; i < samples.length; i += 1) {
    const clipped = Math.max(-1, Math.min(1, Number.isFinite(samples[i]) ? samples[i] : 0));
    view.setInt16(WAV_HEADER_BYTES + i * 2, Math.round(clipped < 0 ? clipped * 0x8000 : clipped * 0x7fff), true);
  }
  return out;
}

/** The mean of the channels, sample by sample (one channel is returned as it is). */
export function downmixToMono(channels: readonly Float32Array[]): Float32Array {
  if (channels.length === 0) return new Float32Array(0);
  if (channels.length === 1) return channels[0];
  const length = Math.min(...channels.map((channel) => channel.length));
  const mono = new Float32Array(length);
  for (const channel of channels) {
    for (let i = 0; i < length; i += 1) mono[i] += channel[i] / channels.length;
  }
  return mono;
}

/** What `AudioContext.decodeAudioData` returns, as far as the pipeline reads it. */
export interface DecodedAudio {
  sampleRate: number;
  numberOfChannels: number;
  getChannelData(channel: number): Float32Array;
}

export interface WavContext {
  decodeAudioData(data: ArrayBuffer): Promise<DecodedAudio>;
  close(): Promise<void> | void;
}

export interface WavDeps {
  /** A fresh audio context (`new AudioContext()`); closed on every exit path. */
  createContext: () => WavContext;
  /** Mono samples at `fromRate` as mono samples at `toRate` (an `OfflineAudioContext` render). */
  resample: (samples: Float32Array, fromRate: number, toRate: number) => Promise<Float32Array>;
}

/**
 * The clip as a 16 kHz mono PCM16 WAV, or `null` when it cannot be decoded here (the caller then
 * uploads the original and the server finds an endpoint that reads it, or says what is needed).
 * The audio context is closed whatever happens, including a decode that never settles for an
 * aborted run: the caller passes `signal`.
 */
export async function clipToWav(
  clip: { arrayBuffer(): Promise<ArrayBuffer> },
  deps: WavDeps,
  signal?: AbortSignal,
): Promise<Uint8Array | null> {
  let context: WavContext | null = null;
  try {
    const data = await clip.arrayBuffer();
    if (signal?.aborted) return null;
    context = deps.createContext();
    const decoded = await context.decodeAudioData(data);
    if (signal?.aborted || decoded.numberOfChannels < 1 || decoded.sampleRate <= 0) return null;
    const channels: Float32Array[] = [];
    for (let i = 0; i < decoded.numberOfChannels; i += 1) channels.push(decoded.getChannelData(i));
    const mono = downmixToMono(channels);
    if (mono.length === 0) return null;
    const samples = decoded.sampleRate === WAV_SAMPLE_RATE
      ? mono
      : await deps.resample(mono, decoded.sampleRate, WAV_SAMPLE_RATE);
    if (signal?.aborted || samples.length === 0) return null;
    return encodeWav(samples, WAV_SAMPLE_RATE);
  } catch {
    return null;
  } finally {
    try {
      await context?.close();
    } catch {
      // already closed
    }
  }
}

/** The browser's resampler: an `OfflineAudioContext` renders the mono samples at the new rate. */
export async function browserResample(samples: Float32Array, fromRate: number, toRate: number): Promise<Float32Array> {
  const Offline = (globalThis as { OfflineAudioContext?: typeof OfflineAudioContext }).OfflineAudioContext;
  if (!Offline) throw new Error("no OfflineAudioContext");
  const frames = Math.max(1, Math.ceil((samples.length * toRate) / fromRate));
  const offline = new Offline(1, frames, toRate);
  const buffer = offline.createBuffer(1, samples.length, fromRate);
  buffer.copyToChannel(samples as Float32Array<ArrayBuffer>, 0);
  const source = offline.createBufferSource();
  source.buffer = buffer;
  source.connect(offline.destination);
  source.start();
  const rendered = await offline.startRendering();
  return rendered.getChannelData(0).slice();
}
