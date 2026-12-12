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
): Promise<PcmCapture | null> {
  const AC =
    (globalThis as { AudioContext?: typeof AudioContext; webkitAudioContext?: typeof AudioContext }).AudioContext ||
    (globalThis as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!AC) return null;

  let ctx: AudioContext | null = null;
  let source: MediaStreamAudioSourceNode | null = null;
  let sink: GainNode | null = null;
  let worklet: AudioWorkletNode | null = null;
  let proc: ScriptProcessorNode | null = null;
  let blobUrl: string | null = null;
  let stopped = false;

  const deliver = (samples: Float32Array) => {
    if (stopped || !samples.length) return;
    onChunk(float32ToS16leBase64(samples), rms(samples));
  };

  try {
    ctx = new AC();
    if (ctx.state === "suspended") {
      await ctx.resume().catch(() => {});
    }
    source = ctx.createMediaStreamSource(stream);
    sink = ctx.createGain();
    sink.gain.value = 0;
    sink.connect(ctx.destination);

    let wired = false;
    if (typeof AudioWorkletNode === "function" && ctx.audioWorklet && typeof URL.createObjectURL === "function") {
      try {
        blobUrl = URL.createObjectURL(new Blob([WORKLET_CODE], { type: "application/javascript" }));
        await ctx.audioWorklet.addModule(blobUrl);
        if (stopped) {
          URL.revokeObjectURL(blobUrl);
          void ctx.close().catch(() => {});
          return null;
        }
        worklet = new AudioWorkletNode(ctx, "omher-pcm-processor", { numberOfInputs: 1, numberOfOutputs: 1, channelCount: 1 });
        worklet.port.onmessage = (ev: MessageEvent<Float32Array>) => {
          if (ev.data instanceof Float32Array) deliver(ev.data);
        };
        source.connect(worklet);
        worklet.connect(sink);
        wired = true;
      } catch {
        if (blobUrl) {
          URL.revokeObjectURL(blobUrl);
          blobUrl = null;
        }
      }
    }

    if (!wired) {
      proc = ctx.createScriptProcessor(4096, 1, 1);
      proc.onaudioprocess = (ev) => {
        const ch = ev.inputBuffer.getChannelData(0);
        if (ch.length) deliver(new Float32Array(ch));
      };
      source.connect(proc);
      proc.connect(sink);
    }
  } catch {
    if (blobUrl) URL.revokeObjectURL(blobUrl);
    void ctx?.close().catch(() => {});
    return null;
  }

  const rate = Math.min(48000, Math.max(8000, Math.round(ctx.sampleRate || 16000)));
  return {
    sampleRate: rate,
    stop() {
      if (stopped) return;
      stopped = true;
      if (worklet) {
        worklet.port.onmessage = null;
        try {
          worklet.disconnect();
        } catch {
          /* ignore */
        }
      }
      if (proc) {
        proc.onaudioprocess = null;
        try {
          proc.disconnect();
        } catch {
          /* ignore */
        }
      }
      try {
        source?.disconnect();
        sink?.disconnect();
      } catch {
        /* ignore */
      }
      if (blobUrl) {
        URL.revokeObjectURL(blobUrl);
        blobUrl = null;
      }
      void ctx?.close().catch(() => {});
      ctx = null;
    },
  };
}
