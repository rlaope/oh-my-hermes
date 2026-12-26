// The command line measures a theme with maths of its own (src-tauri/src/veil.rs), as no page runs there. Both sides are
// held to the numbers in veil.vectors.json, so what `omher theme check` says is what the app draws.
import { describe, expect, it } from "vitest";
import { gradientTones } from "./backdrop";
import { contrastRatio } from "./find-colors";
import { TERM_VEIL } from "./theme-files";
import { ANSI_BRIGHT, ANSI_NORMAL, termThemeById } from "./themes";
import { tonesOf, veiled, veilFloor, worstContrast, type Rgb } from "./veil";
import vectors from "./veil.vectors.json";

const near = (a: number, b: number) => expect(Math.abs(a - b), `${a} and ${b}`).toBeLessThan(1e-9);

describe("the numbers shared with the command line", () => {
  it("contrast", () => {
    for (const { a, b, ratio } of vectors.contrast) near(contrastRatio(a, b), ratio);
  });
  it("a picture and a gradient under the veil", () => {
    for (const c of vectors.under) {
      const tones = c.gradient ? gradientTones(c.gradient[0], c.gradient[1])! : tonesOf([c.pixels!.flatMap((p) => [...(p as unknown as Rgb), 255])])!;
      expect(veilFloor(tones, c.background, c.foreground)).toBe(c.floor);
      for (const { veil, solid, worst } of c.at) {
        expect(veiled(tones, c.background, veil)).toBe(solid);
        near(worstContrast(tones, c.background, c.foreground, veil), worst);
      }
    }
  });
  it("what a theme that leaves colours out is drawn with", () => {
    expect(vectors.veil).toEqual(TERM_VEIL);
    for (const kind of ["dark", "light"] as const) {
      const t = termThemeById(`omher-${kind}`)!.theme;
      expect(vectors.own[kind]).toEqual(Object.fromEntries((["foreground", "background", "cursor", "cursorAccent", "selectionBackground", ...ANSI_NORMAL, ...ANSI_BRIGHT] as const).map((k) => [k, t[k]])));
    }
  });
});
