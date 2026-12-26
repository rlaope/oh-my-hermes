import { describe, expect, it } from "vitest";
import { blur, fitWithin, MAX_SIDE } from "./picture";

describe("the copy's size", () => {
  it("is at most the limit on its longest side and never larger than the picture", () => {
    expect(fitWithin(8000, 6000, MAX_SIDE)).toEqual([2560, 1920]);
    expect(fitWithin(3000, 9000, MAX_SIDE)).toEqual([853, 2560]);
    expect(fitWithin(640, 480, MAX_SIDE)).toEqual([640, 480]);
    expect(fitWithin(50000, 2, MAX_SIDE)).toEqual([2560, 1]);
  });
});

describe("Soften", () => {
  const grey = (w: number, h: number, at: (x: number, y: number) => number) => {
    const d = new Uint8ClampedArray(w * h * 4);
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) d.set([at(x, y), at(x, y), at(x, y), 255], (y * w + x) * 4);
    return d;
  };
  it("leaves an even picture as it is, edges and transparency too", () => {
    const d = grey(9, 5, () => 77);
    blur(d, 9, 5, 4);
    expect(d).toEqual(grey(9, 5, () => 77));
  });
  it("spreads a line evenly to both sides and keeps its light", () => {
    const d = grey(41, 41, (x) => (x === 20 ? 255 : 0));
    blur(d, 41, 41, 3);
    const row = Array.from({ length: 41 }, (_, x) => d[(20 * 41 + x) * 4]);
    expect(row[20]).toBeLessThan(80);
    expect(row[20]).toBeGreaterThan(row[17]);
    for (let i = 0; i < 20; i++) expect(Math.abs(row[i] - row[40 - i])).toBeLessThanOrEqual(1);
    expect(Math.abs(row.reduce((a, b) => a + b, 0) - 255)).toBeLessThan(12);
    expect(d[3]).toBe(255);
  });
  it("copes with a picture narrower than its reach", () => {
    const d = grey(2, 1, (x) => x * 200);
    blur(d, 2, 1, 18);
    expect(Math.abs(d[0] - d[4])).toBeLessThan(20);
  });
});
