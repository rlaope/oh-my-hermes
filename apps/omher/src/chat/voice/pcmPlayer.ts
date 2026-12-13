// Real-time int16 mono PCM player and bridge `speak-stream` client (BOUNDARY rule 99).
// Plays raw s16le PCM frames arriving from Hermes' `/api/audio/speak-stream` through Web Audio API with zero
// per-sentence gaps, immediate barge-in stop, and a live AnalyserNode tap for oh-my-her lip-sync.
import type { BridgeEvent } from "../../lib/protocol";
import { setLiveSpeechTap } from "./speech";

export interface PcmPlayer {
  configure(sampleRate: number, channels: number): void;
  pushBase64(b64: string): void;
  /** Signal no more chunks will arrive; resolves once scheduled audio finishes playing (or on stop). */
  drain(): Promise<void>;
  /** Immediate barge-in stop: silences scheduled nodes and closes AudioContext. */
  stop(): void;
  readonly started: boolean;
  readonly analyser: AnalyserNode | null;
}

/** Decode base64 s16le PCM into normalized Float32 samples (-1..1). */
export function decodeS16leBase64(b64: string): Float32Array {
  const bin = atob(b64);
  const byteLen = bin.length - (bin.length % 2);
  const bytes = new Uint8Array(byteLen);
  for (let i = 0; i < byteLen; i += 1) bytes[i] = bin.charCodeAt(i);
  const view = new DataView(bytes.buffer);
  const samples = new Float32Array(byteLen / 2);
  for (let i = 0; i < samples.length; i += 1) {
    samples[i] = view.getInt16(i * 2, true) / 32768;
  }
  return samples;
}

export function createPcmPlayer(onFirstAudio?: () => void): PcmPlayer {
  let ctx: AudioContext | null = null;
  let analyser: AnalyserNode | null = null;
  let sampleRate = 24000;
  let channels = 1;
  let nextTime = 0;
  let started = false;
  let stopped = false;
  const active = new Set<AudioBufferSourceNode>();
  let drainResolve: (() => void) | null = null;
  let draining = false;

  const ensureContext = () => {
    if (ctx || stopped) return;
    const AC =
      (globalThis as { AudioContext?: typeof AudioContext; webkitAudioContext?: typeof AudioContext }).AudioContext ||
      (globalThis as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AC) return;
    ctx = new AC({ sampleRate });
    analyser = ctx.createAnalyser();
    analyser.fftSize = 512;
    analyser.connect(ctx.destination);
    if (ctx.state === "suspended") {
      void ctx.resume().catch(() => {});
    }
  };

  const maybeFinish = () => {
    if (draining && active.size === 0 && drainResolve) {
      const r = drainResolve;
      drainResolve = null;
      setLiveSpeechTap(null);
      r();
    }
  };

  return {
    get started() {
      return started;
    },
    get analyser() {
      return analyser;
    },
    configure(rate: number, ch: number) {
      if (stopped) return;
      if (rate >= 8000 && rate <= 48000) sampleRate = rate;
      if (ch === 1 || ch === 2) channels = ch;
    },
    pushBase64(b64: string) {
      if (stopped || !b64) return;
      ensureContext();
      if (!ctx || !analyser) return;
      const samples = decodeS16leBase64(b64);
      if (!samples.length) return;
      const frameCount = Math.floor(samples.length / channels);
      if (frameCount <= 0) return;
      const buf = ctx.createBuffer(channels, frameCount, sampleRate);
      if (channels === 1) {
        buf.getChannelData(0).set(samples.subarray(0, frameCount));
      } else {
        for (let c = 0; c < channels; c += 1) {
          const chData = buf.getChannelData(c);
          for (let i = 0; i < frameCount; i += 1) chData[i] = samples[i * channels + c];
        }
      }
      const src = ctx.createBufferSource();
      src.buffer = buf;
      src.connect(analyser);
      const startAt = Math.max(ctx.currentTime + 0.015, nextTime);
      nextTime = startAt + buf.duration;
      active.add(src);
      src.onended = () => {
        active.delete(src);
        maybeFinish();
      };
      src.start(startAt);
      if (!started) {
        started = true;
        setLiveSpeechTap(analyser);
        onFirstAudio?.();
      }
    },
    drain() {
      if (stopped || active.size === 0) {
        setLiveSpeechTap(null);
        return Promise.resolve();
      }
      draining = true;
      return new Promise<void>((resolve) => {
        drainResolve = resolve;
        maybeFinish();
      });
    },
    stop() {
      if (stopped) return;
      stopped = true;
      setLiveSpeechTap(null);
      for (const src of [...active]) {
        try {
          src.onended = null;
          src.stop();
          src.disconnect();
        } catch {
          /* already stopped */
        }
      }
      active.clear();
      if (analyser) {
        try {
          analyser.disconnect();
        } catch {
          /* ignore */
        }
        analyser = null;
      }
      if (ctx) {
        const c = ctx;
        ctx = null;
        void c.close().catch(() => {});
      }
      if (drainResolve) {
        const r = drainResolve;
        drainResolve = null;
        r();
      }
    },
  };
}

export interface TtsStreamBridge {
  voiceTtsStart(bot: string): Promise<{ stream_id: string }>;
  voiceTtsFeed(bot: string, stream_id: string, text: string): Promise<{ cut?: boolean }>;
  voiceTtsFinish(bot: string, stream_id: string): Promise<Record<string, never>>;
  voiceTtsStop(bot: string, stream_id: string): Promise<Record<string, never>>;
  onBridgeEvent(fn: (ev: BridgeEvent) => void): () => void;
}

export interface TtsStreamSession {
  feed(delta: string): void;
  finish(): void;
  stop(): void;
  done: Promise<"done" | "fallback">;
}

/** Open a bridge-relayed `/api/audio/speak-stream` session and play PCM frames as they arrive. */
export async function openTtsStream(
  bot: string,
  bridge: TtsStreamBridge,
  onSpeaking?: () => void,
  signal?: AbortSignal,
): Promise<TtsStreamSession | null> {
  if (signal?.aborted) return null;
  let streamId = "";
  let settled = false;
  let finished = false;
  let resolveDone!: (outcome: "done" | "fallback") => void;
  const done = new Promise<"done" | "fallback">((resolve) => {
    resolveDone = resolve;
  });

  const player = createPcmPlayer(onSpeaking);
  let unsub: (() => void) | null = null;
  let sendTail: Promise<unknown> = Promise.resolve();

  const cleanup = (outcome: "done" | "fallback", tellServer: boolean) => {
    if (settled) return;
    settled = true;
    signal?.removeEventListener("abort", onAbort);
    unsub?.();
    unsub = null;
    if (tellServer && streamId) {
      void bridge.voiceTtsStop(bot, streamId).catch(() => {});
    }
    player.stop();
    buffered.length = 0;
    resolveDone(outcome);
  };
  const onAbort = () => cleanup("done", true);

  // Subscribe BEFORE calling start so early events cannot race past us.
  const buffered: BridgeEvent[] = [];
  const handle = (ev: BridgeEvent) => {
    if (settled) return;
    if (
      ev.event !== "voice.tts.start" &&
      ev.event !== "voice.tts.chunk" &&
      ev.event !== "voice.tts.end" &&
      ev.event !== "voice.tts.fallback"
    ) {
      return;
    }
    if (ev.bot !== bot) return;
    if (!streamId) {
      buffered.push(ev);
      return;
    }
    if (ev.stream_id !== streamId) return;
    if (ev.event === "voice.tts.start") {
      player.configure(ev.sample_rate, ev.channels);
    } else if (ev.event === "voice.tts.chunk") {
      player.pushBase64(ev.data_base64);
    } else if (ev.event === "voice.tts.fallback") {
      cleanup(player.started ? "done" : "fallback", false);
    } else if (ev.event === "voice.tts.end") {
      unsub?.();
      unsub = null;
      void player.drain().then(() => {
        if (!settled) {
          cleanup(player.started ? "done" : "fallback", false);
        }
      });
    }
  };

  unsub = bridge.onBridgeEvent(handle);
  signal?.addEventListener("abort", onAbort, { once: true });
  try {
    const started = await bridge.voiceTtsStart(bot);
    streamId = started.stream_id;
    if (settled) {
      void bridge.voiceTtsStop(bot, streamId).catch(() => {});
      return null;
    }
    for (const ev of buffered.splice(0)) handle(ev);
  } catch {
    cleanup("fallback", false);
    return null;
  }

  return {
    feed(delta: string) {
      if (settled || finished || !delta) return;
      sendTail = sendTail
        .then(() => (settled ? undefined : bridge.voiceTtsFeed(bot, streamId, delta)))
        .catch(() => cleanup(player.started ? "done" : "fallback", false));
    },
    finish() {
      if (settled || finished) return;
      finished = true;
      sendTail = sendTail
        .then(() => (settled ? undefined : bridge.voiceTtsFinish(bot, streamId)))
        .catch(() => cleanup(player.started ? "done" : "fallback", false));
    },
    stop() {
      cleanup(player.started ? "done" : "fallback", true);
    },
    done,
  };
}
