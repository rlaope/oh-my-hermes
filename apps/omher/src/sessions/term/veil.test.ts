import { describe, expect, it } from "vitest";
import { contrastRatio } from "./find-colors";
import { TERM_THEMES, termThemeById } from "./themes";
import { rgbOf, tonesOf, veiled, veilFloor, worstContrast, type Rgb } from "./veil";

const dark = termThemeById("omher-dark")!.theme;
const light = termThemeById("omher-light")!.theme;
const rgba = (...px: Rgb[]) => px.flatMap((p) => [...p, 255]);
const tones = (...px: Rgb[]) => tonesOf([rgba(...px)])!;
const white: Rgb = [255, 255, 255];
const black: Rgb = [0, 0, 0];

/** The same every run: a small generator, not Math.random. */
function random(seed: number) {
  let s = seed;
  return () => ((s = (s * 1103515245 + 12345) % 2147483648) >> 8) % 256;
}

describe("the colour under the text", () => {
  it("is the picture's mean blended with the theme's background, as the browser blends the veil", () => {
    expect(veiled(tones(white), "#000000", 0.5)).toBe("#808080");
    expect(veiled(tones(white, black), "#000000", 0)).toBe("#808080");
    expect(veiled(tones(white), dark.background!, 1)).toBe(dark.background);
    expect(veiled(tones(white), dark.background!, 0.8)).toBe("#3d3e41");
    expect(rgbOf("#0d0e1100")).toEqual([13, 14, 17]);
    expect(tonesOf([])).toBeNull();
  });
});

describe("the least veil", () => {
  it("keeps omher Dark's text at 4.5:1 on pure white, the worst a picture can be", () => {
    const t = tones(white);
    expect(worstContrast(t, dark.background!, dark.foreground!, 0.7)).toBeCloseTo(5.2, 1);
    expect(worstContrast(t, dark.background!, dark.foreground!, 0.6)).toBeCloseTo(3.6, 1);
    const floor = veilFloor(t, dark.background!, dark.foreground!);
    expect(floor).toBeGreaterThan(0.6);
    expect(floor).toBeLessThan(0.7);
    expect(contrastRatio(dark.foreground!, veiled(t, dark.background!, floor))).toBeGreaterThanOrEqual(4.5);
    expect(contrastRatio(dark.foreground!, veiled(t, dark.background!, floor - 0.01))).toBeLessThan(4.5);
  });

  it("goes by the brightest spot for light text and by the darkest for dark text, not by the mean", () => {
    const spot = tones(...Array.from({ length: 999 }, () => black), white);
    expect(veilFloor(spot, dark.background!, dark.foreground!)).toBe(veilFloor(tones(white), dark.background!, dark.foreground!));
    expect(veilFloor(tones(black), dark.background!, dark.foreground!)).toBe(0);
    expect(veilFloor(tones(white), light.background!, light.foreground!)).toBe(0);
    expect(veilFloor(tones(white, black), light.background!, light.foreground!)).toBeGreaterThan(0.5);
  });

  it("holds on every pixel of a busy picture, on every theme whose own text allows it", () => {
    const next = random(7);
    const px = Array.from({ length: 400 }, () => [next(), next(), next()] as Rgb);
    const t = tones(...px);
    let held = 0;
    for (const th of TERM_THEMES) {
      const [bg, fg] = [th.theme.background!, th.theme.foreground!];
      const floor = veilFloor(t, bg, fg);
      const own = contrastRatio(fg, bg);
      const least = Math.min(...px.map((p) => contrastRatio(fg, veiled(tones(p), bg, floor))));
      if (own >= 5.1) {
        held++;
        // to a hundredth: a composite is rounded to whole channels
        expect(least, th.name).toBeGreaterThanOrEqual(4.45);
      } else {
        expect(least, th.name).toBeGreaterThanOrEqual(own - 0.65);
      }
      expect(floor, th.name).toBeLessThan(1);
    }
    expect(held).toBeGreaterThan(30);
  });
});
