// Microphone PCM capture (BOUNDARY rule 99): turns a MediaStream into s16le mono PCM base64 chunks + RMS level
// for Hermes' `/api/audio/transcribe-stream` and VAD. Prefers AudioWorklet (inline Blob URL) and falls back to
// ScriptProcessorNode so WKWebView, WebView2, Chromium, and WebKitGTK all work without external worklet assets.
import { rms } from "./voice";

/** Convert Float32 samples (-1..1) into a base64-encoded s16le mono PCM buffer. */
export function float32ToS16leBase64(samples: Float32Array): string {
  const bytes = new Uint8Array(samples.length * 2);
  const view = new DataView(bytes.buffer);
  for (let i = 0; i < samples.length; i += 1) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(i * 2, s < 0 ? Math.round(s * 0x8000) : Math.round(s * 0x7fff), true);
  }
  let bin = "";
  for (let i = 0; i < bytes.length; i += 1) bin += String.fromCharCode(bytes[i]);
  return btoa(bin);
}

const WORKLET_CODE = `
class OmherPcmProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._buf = [];
    this._len = 0;
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    const copy = new Float32Array(ch.length);
    copy.set(ch);
    this._buf.push(copy);
    this._len += copy.length;
    if (this._len >= 2048) {
      const merged = new Float32Array(this._len);
      let off = 0;
      for (const b of this._buf) { merged.set(b, off); off += b.length; }
      this._buf = [];
      this._len = 0;
      this.port.postMessage(merged, [merged.buffer]);
    }
    return true;
  }
}
registerProcessor("omher-pcm-processor", OmherPcmProcessor);
`;

export interface PcmCapture {
  readonly sampleRate: number;
  stop(): void;
}

export async function startPcmCapture(
  stream: MediaStream,
  onChunk: (pcmBase64: string, level: number) => void,
  signal?: AbortSignal,
): Promise<PcmCapture | null> {
  const AC =
    (globalThis as { AudioContext?: typeof AudioContext; webkitAudioContext?: typeof AudioContext }).AudioContext ||
    (globalThis as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!AC || signal?.aborted) return null;

  let ctx: AudioContext | null = null;
  let source: MediaStreamAudioSourceNode | null = null;
  let sink: GainNode | null = null;
  let worklet: AudioWorkletNode | null = null;
  let proc: ScriptProcessorNode | null = null;
  let blobUrl: string | null = null;
  let stopped = false;
  const stop = () => {
    if (stopped) return;
    stopped = true;
    signal?.removeEventListener("abort", stop);
    if (worklet) worklet.port.onmessage = null;
    if (proc) proc.onaudioprocess = null;
    for (const node of [worklet, proc, source, sink]) {
      try {
        node?.disconnect();
      } catch {
        /* already disconnected */
      }
    }
    if (blobUrl) URL.revokeObjectURL(blobUrl);
    blobUrl = null;
    void ctx?.close().catch(() => {});
    ctx = null;
  };

  const deliver = (samples: Float32Array) => {
    if (stopped || !samples.length) return;
    onChunk(float32ToS16leBase64(samples), rms(samples));
  };

  signal?.addEventListener("abort", stop, { once: true });
  try {
    const context = new AC();
    ctx = context;
    if (context.state === "suspended") {
      await context.resume().catch(() => {});
    }
    if (stopped) return null;
    source = context.createMediaStreamSource(stream);
    sink = context.createGain();
    sink.gain.value = 0;
    sink.connect(context.destination);

    let wired = false;
    if (typeof AudioWorkletNode === "function" && context.audioWorklet && typeof URL.createObjectURL === "function") {
      try {
        blobUrl = URL.createObjectURL(new Blob([WORKLET_CODE], { type: "application/javascript" }));
        await context.audioWorklet.addModule(blobUrl);
        if (stopped) return null;
        worklet = new AudioWorkletNode(context, "omher-pcm-processor", { numberOfInputs: 1, numberOfOutputs: 1, channelCount: 1 });
        worklet.port.onmessage = (ev: MessageEvent<Float32Array>) => {
          if (ev.data instanceof Float32Array) deliver(ev.data);
        };
        source.connect(worklet);
        worklet.connect(sink);
        wired = true;
      } catch {
        if (stopped) return null;
        if (blobUrl) {
          URL.revokeObjectURL(blobUrl);
          blobUrl = null;
        }
      }
    }

    if (!wired) {
      proc = context.createScriptProcessor(4096, 1, 1);
      proc.onaudioprocess = (ev) => {
        const ch = ev.inputBuffer.getChannelData(0);
        if (ch.length) deliver(new Float32Array(ch));
      };
      source.connect(proc);
      proc.connect(sink);
    }
    return { sampleRate: Math.min(48000, Math.max(8000, Math.round(context.sampleRate || 16000))), stop };
  } catch {
    stop();
    return null;
  }
}
