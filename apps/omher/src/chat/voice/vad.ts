// Lightweight client-side Voice Activity Detection (VAD) & live waveform meter (BOUNDARY rule 99).
// Pauses MediaRecorder during prolonged silence and resumes immediately on speech; gracefully degrades without AudioContext.

export const VAD_SILENCE_MS = 2200;
export const VAD_RMS_THRESHOLD = 0.015;
export const VAD_BAR_COUNT = 8;

export interface VadDecision {
  paused: boolean;
  transition: "pause" | "resume" | null;
}

/** Pure deterministic silence tracker so VAD pause/resume thresholds are unit-testable without WebAudio. */
export function createVadTracker(opts?: { silenceMs?: number; threshold?: number }) {
  const silenceMs = opts?.silenceMs ?? VAD_SILENCE_MS;
  const threshold = opts?.threshold ?? VAD_RMS_THRESHOLD;
  let lastSpeechAt: number | null = null;
  let paused = false;

  return {
    sample(rms: number, nowMs: number): VadDecision {
      if (lastSpeechAt === null) lastSpeechAt = nowMs;
      if (rms >= threshold) {
        lastSpeechAt = nowMs;
        if (paused) {
          paused = false;
          return { paused: false, transition: "resume" };
        }
        return { paused: false, transition: null };
      }
      if (!paused && nowMs - lastSpeechAt >= silenceMs) {
        paused = true;
        return { paused: true, transition: "pause" };
      }
      return { paused, transition: null };
    },
    isPaused: () => paused,
    reset() {
      lastSpeechAt = null;
      paused = false;
    },
  };
}

/** Computes RMS energy from time-domain PCM bytes (`0..255`, centered at `128`). */
export function rmsFromByteTimeDomain(samples: Uint8Array): number {
  if (!samples.length) return 0;
  let sum = 0;
  for (let i = 0; i < samples.length; i += 1) {
    const norm = (samples[i] - 128) / 128;
    sum += norm * norm;
  }
  return Math.sqrt(sum / samples.length);
}

/** Downsamples frequency bins into compact normalized bars (`0.12..1`) for the live waveform strip. */
export function barsFromByteFrequency(freq: Uint8Array, count = VAD_BAR_COUNT): number[] {
  if (!freq.length || count <= 0) return Array.from({ length: Math.max(1, count) }, () => 0.14);
  const out: number[] = [];
  const step = Math.max(1, Math.floor(freq.length / count));
  for (let i = 0; i < count; i += 1) {
    let peak = 0;
    const start = i * step;
    const end = Math.min(freq.length, start + step);
    for (let j = start; j < end; j += 1) {
      if (freq[j] > peak) peak = freq[j];
    }
    out.push(Math.max(0.12, Math.min(1, peak / 220)));
  }
  return out;
}

export interface VadHandle {
  stop(): void;
}

/** Monitors a live MediaStream via AudioContext/AnalyserNode; safely no-ops if AudioContext is unavailable. */
export function startStreamVad(
  stream: MediaStream,
  callbacks: {
    onPause: () => void;
    onResume: () => void;
    onLevels: (bars: number[]) => void;
    silenceMs?: number;
    threshold?: number;
  },
): VadHandle {
  const g = globalThis as unknown as {
    AudioContext?: typeof AudioContext;
    webkitAudioContext?: typeof AudioContext;
  };
  const Ctx = g.AudioContext ?? g.webkitAudioContext;
  if (typeof Ctx !== "function") {
    callbacks.onLevels(Array.from({ length: VAD_BAR_COUNT }, () => 0.18));
    return { stop: () => {} };
  }

  let ctx: AudioContext | null = null;
  let source: MediaStreamAudioSourceNode | null = null;
  let analyser: AnalyserNode | null = null;
  let timer: ReturnType<typeof setInterval> | null = null;
  let stopped = false;

  try {
    ctx = new Ctx();
    source = ctx.createMediaStreamSource(stream);
    analyser = ctx.createAnalyser();
    analyser.fftSize = 256;
    analyser.smoothingTimeConstant = 0.72;
    source.connect(analyser);
  } catch {
    if (ctx) void ctx.close().catch(() => undefined);
    callbacks.onLevels(Array.from({ length: VAD_BAR_COUNT }, () => 0.18));
    return { stop: () => {} };
  }

  const timeBuf = new Uint8Array(analyser.fftSize);
  const freqBuf = new Uint8Array(analyser.frequencyBinCount);
  const tracker = createVadTracker({ silenceMs: callbacks.silenceMs, threshold: callbacks.threshold });

  timer = setInterval(() => {
    if (stopped || !analyser) return;
    if (ctx?.state !== "running") {
      if (tracker.isPaused()) callbacks.onResume();
      tracker.reset();
      return;
    }
    analyser.getByteTimeDomainData(timeBuf);
    analyser.getByteFrequencyData(freqBuf);
    const rms = rmsFromByteTimeDomain(timeBuf);
    const decision = tracker.sample(rms, Date.now());
    callbacks.onLevels(
      decision.paused
        ? Array.from({ length: VAD_BAR_COUNT }, () => 0.12)
        : barsFromByteFrequency(freqBuf, VAD_BAR_COUNT),
    );
    if (decision.transition === "pause") callbacks.onPause();
    else if (decision.transition === "resume") callbacks.onResume();
  }, 90);

  return {
    stop() {
      if (stopped) return;
      stopped = true;
      if (timer !== null) {
        clearInterval(timer);
        timer = null;
      }
      try {
        source?.disconnect();
      } catch {
        // node already disconnected
      }
      source = null;
      analyser = null;
      if (ctx) {
        const closing = ctx;
        ctx = null;
        void closing.close().catch(() => undefined);
      }
    },
  };
}
