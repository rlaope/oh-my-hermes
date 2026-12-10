import { describe, expect, it } from "vitest";
import { ART_KINDS, AsciiCaduceus, AsciiRipples, AsciiTorus, AsciiWings, flightBetween, noise, RAMP } from "./art";

const text = (a: { chars: Uint16Array; cols: number }) => {
  const s = String.fromCharCode(...a.chars);
  const lines: string[] = [];
  for (let i = 0; i < s.length; i += a.cols) lines.push(s.slice(i, i + a.cols));
  return lines.join("\n");
};
const litCount = (a: { chars: Uint16Array }) => a.chars.reduce((n, c) => n + (c !== 32 ? 1 : 0), 0);

describe("torus", () => {
  it("same t, same frame (two instances, any order)", () => {
    const a = new AsciiTorus(44, 22, 0.5);
    const b = new AsciiTorus(44, 22, 0.5);
    a.frame(1.234);
    b.frame(3.0);
    b.frame(1.234);
    expect(text(b)).toBe(text(a));
    // light is read only where a glyph is drawn (as in AsciiArt.kt, clear() resets the glyphs only)
    const litLight = (x: AsciiTorus) => Array.from(x.light).filter((_, i) => x.lit(i));
    expect(litLight(b)).toEqual(litLight(a));
  });
  it("draws only ramp glyphs, lit within the box, and moves over time", () => {
    const a = new AsciiTorus(44, 22, 0.5);
    a.frame(2);
    const f2 = text(a);
    expect(litCount(a)).toBeGreaterThan(150);
    for (const ch of f2.replace(/[\n ]/g, "")) expect(RAMP).toContain(ch);
    a.frame(2.5);
    expect(text(a)).not.toBe(f2);
  });
  it("grows in: smaller at t=0 than after the intro", () => {
    const a = new AsciiTorus(44, 22, 0.5);
    a.frame(0);
    const small = litCount(a);
    a.frameAt(0, 1);
    expect(litCount(a)).toBeGreaterThan(small);
  });
});

describe("ripples", () => {
  it("deterministic, starts empty and spreads from the centre", () => {
    const a = new AsciiRipples(48, 50, 0.5);
    const b = new AsciiRipples(48, 50, 0.5);
    a.frame(0.7);
    b.frame(0.7);
    expect(text(a)).toBe(text(b));
    const early = new AsciiRipples(48, 50, 0.5);
    early.frame(0.01);
    expect(litCount(early)).toBeLessThan(litCount(a));
    a.frame(3);
    expect(litCount(a)).toBeGreaterThan(200);
  });
  it("is the kind that fills the screen", () => {
    expect(ART_KINDS.map((k) => [k.name, k.fillsScreen])).toEqual([
      ["torus", false],
      ["ripples", true],
      ["wings", false],
      ["caduceus", false],
    ]);
  });
});

describe("AsciiWings and AsciiCaduceus", () => {
  const lit = (a: { chars: Uint16Array }) => a.chars.reduce((n, c) => n + (c !== 32 ? 1 : 0), 0);
  const left = (a: { chars: Uint16Array; cols: number; rows: number }) => {
    let n = 0;
    for (let y = 0; y < a.rows; y++) for (let x = 0; x < a.cols / 2; x++) if (a.chars[y * a.cols + x] !== 32) n++;
    return n;
  };

  it("draws the winged orb inside the grid, both wings, and moves with the beat", () => {
    const a = new AsciiWings(44, 22, 0.5);
    a.frame(0.27);
    const up = String.fromCharCode(...a.chars);
    expect(lit(a)).toBeGreaterThan(150);
    // the two wings: neither half of the grid is empty
    expect(left(a)).toBeGreaterThan(lit(a) * 0.3);
    expect(left(a)).toBeLessThan(lit(a) * 0.7);
    a.frame(0.82);
    expect(String.fromCharCode(...a.chars)).not.toBe(up);
    // one beat later it is where it was
    a.frame(0.27 + AsciiWings.BEAT_S);
    expect(String.fromCharCode(...a.chars)).toBe(up);
  });

  it("draws the staff top to bottom and turns its snakes", () => {
    const a = new AsciiCaduceus(44, 22, 0.5);
    a.frame(0);
    const first = String.fromCharCode(...a.chars);
    let top = -1;
    let bottom = -1;
    for (let y = 0; y < a.rows; y++) {
      const row = first.slice(y * a.cols, (y + 1) * a.cols);
      if (row.trim().length > 0) {
        if (top < 0) top = y;
        bottom = y;
      }
    }
    expect(bottom - top).toBeGreaterThan(16);
    a.frame(AsciiCaduceus.TURN_S / 4);
    expect(String.fromCharCode(...a.chars)).not.toBe(first);
  });
});

describe("noise", () => {
  it("is in [0,1) and stable", () => {
    for (let i = 0; i < 500; i++) {
      const v = noise(i, i * 7, i * 13);
      expect(v).toBeGreaterThanOrEqual(0);
      expect(v).toBeLessThan(1);
      expect(noise(i, i * 7, i * 13)).toBe(v);
    }
  });
  it("matches the Kotlin 32-bit arithmetic", () => {
    // Kotlin: noise(0,0,0) = 0; noise(1,0,0): h = 374761393; h = (h xor (h ushr 13)) * 1274126177; h = h xor (h ushr 16)
    expect(noise(0, 0, 0)).toBe(0);
    let h = 374761393 | 0;
    h = Math.imul(h ^ (h >>> 13), 1274126177);
    h = h ^ (h >>> 16);
    expect(noise(1, 0, 0)).toBe((h & 0xffff) / 65536);
  });
});

describe("flight", () => {
  const check = (sources: number, targets: number) => {
    const f = flightBetween(sources, targets);
    expect(f.from.length).toBe(f.to.length);
    const srcSeen = new Set(f.from);
    const dstSeen = new Set(f.to);
    for (let s = 0; s < sources; s++) expect(srcSeen.has(s)).toBe(true);
    for (let t = 0; t < targets; t++) expect(dstSeen.has(t)).toBe(true);
    for (const s of f.from) expect(s >= 0 && s < sources).toBe(true);
    for (const t of f.to) expect(t >= 0 && t < targets).toBe(true);
    // sources fly once each; a target no source landed on gets one more flight
    const hit = new Set(Array.from(f.to.subarray(0, sources)));
    expect(f.from.length).toBe(sources + targets - hit.size);
  };
  it("every source and every target is reached", () => {
    for (const [s, t] of [
      [1, 1],
      [1, 9],
      [9, 1],
      [10, 10],
      [10, 37],
      [37, 10],
      [800, 120],
      [120, 800],
      [1234, 4000],
    ])
      check(s, t);
  });
  it("is empty when either side is", () => {
    expect(flightBetween(0, 5).from.length).toBe(0);
    expect(flightBetween(5, 0).to.length).toBe(0);
  });
  it("keeps order: the first source goes to the first target and the last to the last", () => {
    const f = flightBetween(50, 200);
    expect([f.from[0], f.to[0]]).toEqual([0, 0]);
    expect([f.from[49], f.to[49]]).toEqual([49, 199]);
  });
});
