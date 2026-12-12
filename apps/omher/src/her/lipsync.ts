// The mouth while an answer is read aloud (BOUNDARY rule 54's read-aloud): the audio that plays is measured once into
// a loudness and brightness curve, and the mouth follows that curve at the audio's own clock. Nothing is sent and no
// audio is kept: only the curve, for as long as its part plays. With no audio there is no mouth movement at all.

export interface Mouth {
  /** Open, as in "ah". */
  aa: number;
  /** Spread, as in "ee". */
  ih: number;
  /** Rounded, as in "oh". */
  oh: number;
}

export interface Envelope {
  /** Loudness per step, 0 (silence) to 1 (the loud parts of this recording). */
  level: Float32Array;
  /** Zero crossings per sample in each step: low for round vowels, high for hissing sounds. */
  bright: Float32Array;
  /** Seconds per step. */
  hop: number;
}

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));

/** Measure one channel of decoded audio. Loudness is taken against the recording's own loud parts, so a quiet voice
 *  still opens the mouth, and anything under a floor counts as silence. */
export function envelope(samples: Float32Array, rate: number, hop = 1 / 50): Envelope {
  const size = Math.max(1, Math.round(rate * hop));
  const n = Math.ceil(samples.length / size);
  const rms = new Float32Array(n);
  const bright = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const end = Math.min(samples.length, (i + 1) * size);
    let sum = 0;
    let cross = 0;
    for (let j = i * size; j < end; j++) {
      const v = samples[j];
      sum += v * v;
      if (j > i * size && v >= 0 !== samples[j - 1] >= 0) cross += 1;
    }
    const len = Math.max(1, end - i * size);
    rms[i] = Math.sqrt(sum / len);
    bright[i] = cross / len;
  }
  const sorted = Float32Array.from(rms).sort();
  const loud = sorted[Math.min(n - 1, Math.floor(n * 0.95))] || 0;
  const level = new Float32Array(n);
  if (loud > 1e-4) for (let i = 0; i < n; i++) level[i] = clamp01((rms[i] / loud - 0.12) / 0.88) ** 0.7;
  return { level, bright, hop: size / rate };
}

/** The mouth at `time` seconds into the audio. Outside the audio it is closed. */
export function mouthAt(env: Envelope, time: number): Mouth {
  const at = time / env.hop;
  const i = Math.floor(at);
  if (i < 0 || i >= env.level.length) return { aa: 0, ih: 0, oh: 0 };
  const j = Math.min(env.level.length - 1, i + 1);
  const f = at - i;
  const open = env.level[i] * (1 - f) + env.level[j] * f;
  const z = env.bright[i] * (1 - f) + env.bright[j] * f;
  const oh = clamp01((0.045 - z) / 0.03);
  const ih = clamp01((z - 0.11) / 0.09);
  return { aa: open * (1 - 0.6 * oh - 0.6 * ih), ih: open * ih * 0.7, oh: open * oh * 0.8 };
}

/** Real-time mouth shape from a live Web Audio AnalyserNode (speak-stream PCM or GPT-Live WebRTC remote audio). */
export function mouthFromSamples(samples: Float32Array): Mouth {
  if (!samples.length) return { aa: 0, ih: 0, oh: 0 };
  let sum = 0;
  let cross = 0;
  for (let i = 0; i < samples.length; i += 1) {
    const v = samples[i];
    sum += v * v;
    if (i > 0 && v >= 0 !== samples[i - 1] >= 0) cross += 1;
  }
  const rmsVal = Math.sqrt(sum / samples.length);
  const open = clamp01((rmsVal - 0.015) / 0.14) ** 0.75;
  if (open <= 0.01) return { aa: 0, ih: 0, oh: 0 };
  const z = cross / samples.length;
  const oh = clamp01((0.045 - z) / 0.03);
  const ih = clamp01((z - 0.11) / 0.09);
  return { aa: open * (1 - 0.6 * oh - 0.6 * ih), ih: open * ih * 0.7, oh: open * oh * 0.8 };
}
