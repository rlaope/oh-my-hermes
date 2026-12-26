// How a terminal's text stays readable over a gradient or a picture. The theme's own background lies over the picture
// as a veil, and what is under the text is the two blended. Three questions, all answered from a few tones of the
// picture: the colour a cell stands on (xterm takes it for dim text and for lifting colours), the least veil that
// keeps the theme's text readable on the picture's worst spot, and the veil in force. Blending is per channel in sRGB,
// as the browser blends it.
import { contrastRatio } from "./find-colors";
import { luminance } from "./themes";

export type Rgb = readonly [number, number, number];

/** What the maths needs of a picture: its mean colour and its brightest and darkest pixels, each by two measures. A
 *  bare picture's brightest spot is the one of the highest luminance; under a heavy veil it is the one of the highest
 *  luma, as the blend is nearly linear there. Between them they hold for any veil. */
export interface Tones {
  mean: Rgb;
  bright: readonly [Rgb, Rgb];
  dark: readonly [Rgb, Rgb];
}

/** WCAG's 4.5:1 for body text. */
export const BODY_CONTRAST = 4.5;

const channel = (v: number) => {
  const c = v / 255;
  return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
};
const LINEAR = Array.from({ length: 256 }, (_, i) => channel(i));
const light = ([r, g, b]: Rgb) => 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);

/** The tones of RGBA pixels (a canvas's `data`; alpha is not read), handed over in parts: a large picture is read a
 *  strip at a time. Every pixel counts. Null when there are none. */
export function tonesOf(parts: Iterable<ArrayLike<number>>): Tones | null {
  let n = 0;
  let [red, green, blue] = [0, 0, 0];
  // the brightest and the darkest pixel, by luminance and by luma
  const found: Rgb[] = [];
  const best = [-1, -1, 1e9, 1e9];
  for (const data of parts) {
    for (let i = 0; i + 3 < data.length; i += 4) {
      const r = data[i];
      const g = data[i + 1];
      const b = data[i + 2];
      n++;
      red += r;
      green += g;
      blue += b;
      const lum = 0.2126 * LINEAR[r] + 0.7152 * LINEAR[g] + 0.0722 * LINEAR[b];
      const luma = 0.2126 * r + 0.7152 * g + 0.0722 * b;
      if (lum > best[0]) ((best[0] = lum), (found[0] = [r, g, b]));
      if (luma > best[1]) ((best[1] = luma), (found[1] = [r, g, b]));
      if (lum < best[2]) ((best[2] = lum), (found[2] = [r, g, b]));
      if (luma < best[3]) ((best[3] = luma), (found[3] = [r, g, b]));
    }
  }
  return n ? { mean: [red / n, green / n, blue / n], bright: [found[0], found[1]], dark: [found[2], found[3]] } : null;
}

/** `#rrggbb` (an alpha after it is dropped) as channels; null for anything else. */
export function rgbOf(hex: string | undefined): Rgb | null {
  const m = /^#([0-9a-f]{6})(?:[0-9a-f]{2})?$/i.exec((hex ?? "").trim());
  if (!m) return null;
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
const hexOf = (c: Rgb) => `#${c.map((v) => Math.round(v).toString(16).padStart(2, "0")).join("")}`;

/** `over` at `veil` on top of `under`. */
const blend = (under: Rgb, over: Rgb, veil: number): Rgb => [0, 1, 2].map((i) => under[i] + (over[i] - under[i]) * veil) as unknown as Rgb;

/** The colour a cell stands on: the picture's mean under the veil. */
export function veiled(tones: Tones, background: string, veil: number): string {
  const over = rgbOf(background);
  return over ? hexOf(blend(tones.mean, over, veil)) : background;
}

/** How well `foreground` reads on the picture's worst spot under the veil. Below 1 the spot is past the text's own
 *  brightness, so somewhere in the picture the text is lost. */
export function worstContrast(tones: Tones, background: string, foreground: string, veil: number): number {
  const over = rgbOf(background);
  const text = luminance(foreground);
  if (!over || text === null) return 1;
  const spots = (list: readonly Rgb[]) => list.map((p) => light(blend(p, over, veil)) + 0.05);
  return text >= light(over) ? (text + 0.05) / Math.max(...spots(tones.bright)) : Math.min(...spots(tones.dark)) / (text + 0.05);
}

/** The least veil that keeps the theme's text at 4.5:1 everywhere on the picture, in hundredths. A theme whose own text
 *  is under that, or barely over it, on its own background keeps a little under its own (as find's highlights do):
 *  asking for more would only hide the picture. */
export function veilFloor(tones: Tones, background: string, foreground: string): number {
  const target = Math.max(1, Math.min(BODY_CONTRAST, contrastRatio(foreground, background.slice(0, 7)) - 0.6));
  for (let i = 0; i < 100; i++) if (worstContrast(tones, background, foreground, i / 100) >= target) return i / 100;
  return 1;
}
