import { describe, expect, it } from "vitest";
import { envelope, mouthAt } from "./lipsync";

const RATE = 16000;
/** `secs` of a sine at `hz` and amplitude `amp`. */
const tone = (hz: number, secs: number, amp: number) => Float32Array.from({ length: Math.round(RATE * secs) }, (_, i) => amp * Math.sin((2 * Math.PI * hz * i) / RATE));
const join = (...parts: Float32Array[]) => {
  const out = new Float32Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) {
    out.set(p, at);
    at += p.length;
  }
  return out;
};

describe("lip sync", () => {
  it("keeps the mouth closed in silence and outside the audio", () => {
    const env = envelope(join(new Float32Array(RATE / 2), tone(220, 0.5, 0.5)), RATE);
    expect(mouthAt(env, 0.2)).toEqual({ aa: 0, ih: 0, oh: 0 });
    expect(mouthAt(env, -1)).toEqual({ aa: 0, ih: 0, oh: 0 });
    expect(mouthAt(env, 99)).toEqual({ aa: 0, ih: 0, oh: 0 });
    const m = mouthAt(env, 0.75);
    expect(m.aa + m.ih + m.oh).toBeGreaterThan(0.5);
  });

  it("opens the mouth for a quiet recording as much as for a loud one", () => {
    const quiet = mouthAt(envelope(tone(300, 1, 0.02), RATE), 0.5);
    const loud = mouthAt(envelope(tone(300, 1, 0.8), RATE), 0.5);
    expect(quiet.aa + quiet.ih + quiet.oh).toBeCloseTo(loud.aa + loud.ih + loud.oh, 2);
  });

  it("rounds the mouth for a low sound and spreads it for a hissing one", () => {
    const low = mouthAt(envelope(tone(110, 1, 0.5), RATE), 0.5);
    const high = mouthAt(envelope(tone(2400, 1, 0.5), RATE), 0.5);
    expect(low.oh).toBeGreaterThan(low.ih);
    expect(high.ih).toBeGreaterThan(high.oh);
  });

  it("never asks for more than a full shape", () => {
    const env = envelope(join(tone(110, 0.3, 0.9), tone(700, 0.3, 0.4), tone(3000, 0.3, 0.9)), RATE);
    for (let t = 0; t < 0.9; t += 0.01) {
      const m = mouthAt(env, t);
      for (const v of [m.aa, m.ih, m.oh]) {
        expect(v).toBeGreaterThanOrEqual(0);
        expect(v).toBeLessThanOrEqual(1);
      }
    }
  });
});
