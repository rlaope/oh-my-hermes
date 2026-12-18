// Ported from Omalauncher (MIT, Copyright (c) 2026 Simon Schubert and contributors; see THIRD_PARTY_NOTICES.md):
//   app/src/main/kotlin/dev/omalauncher/ui/terminal/LaunchSplash.kt  (LaunchSplash, SplashContent, Sky, Status)
// A canvas over the terminal: the art spins (scrambled glyphs settle into it while it grows in) until the session's
// first non-blank screen arrives, then every lit cell flies to a glyph of that screen and the splash is gone,
// leaving the real terminal exactly where the glyphs landed. Typing, or 30 s with nothing on screen, ends it.

import { ART_KINDS, flightBetween, noise, type ArtKind, type AsciiArt, type Flight } from "./art";

export const FADE_OUT_MS = 160;
export const GIVE_UP_MS = 30_000;
export const MORPH_MS = 900;
// Omalauncher waits seconds for its Linux VM, so its art always grows in and turns before the flight. A tmux attach
// lands at once; without a floor the art would leave half drawn. INTRO_S to grow in, then about one more second of
// spin.
export const MIN_SPIN_MS = 1800;
export const STAGGER = 0.35;
export const MAX_LANDING = 4000;
export const INTRO_S = 0.8;
export const TYPE_FROM_S = 0.4;
export const COLS = 44;
/** The glow (SplashColors.glow): glyphs from this light up glow, at most GLOW_CELLS cell heights of blur. */
export const GLOW_FROM = 0.5;
export const GLOW_CELLS = 0.9;
/** The bloom (SplashColors.bloom): its strongest alpha over the background. */
export const BLOOM_ALPHA = 0.16;
export const ROWS = 22;
const STATUS_ROOM = 48;
const GLYPHS = "01<>/\\|{}[]#%&*+=?";
const SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏";

/** One glyph of the terminal's first screen: where it is drawn (CSS px in the splash's box), what, in which colour. */
export interface LandingGlyph {
  left: number;
  baseline: number;
  text: string;
  color: string;
}

export interface Landing {
  fontFamily: string;
  textSize: number;
  cellWidth: number;
  glyphs: LandingGlyph[];
}

export interface SplashColors {
  background: string;
  /** dim → bright, as LaunchSplash.kt's ramp */
  ramp: readonly string[];
  scramble: string;
  accent: string;
  muted: string;
  /** A soft glow under the art's brighter glyphs (the Hermes splash); none when unset (omh's). */
  glow?: string;
  /** A radial bloom behind the art that spreads over the screen and fades as the glyphs fly; none when unset. */
  bloom?: string;
}

export interface SplashOptions {
  name: string;
  colors: SplashColors;
  fontFamily: string;
  kind?: ArtKind;
  onGone?: () => void;
}

type Rgb = number; // 0xRRGGBB

function parseHex(c: string): Rgb {
  const h = c.replace("#", "");
  const full = h.length === 3 ? h.replace(/./g, (x) => x + x) : h.slice(0, 6);
  return parseInt(full, 16) || 0;
}

function blend(a: Rgb, b: Rgb, f: number): Rgb {
  const t = Math.min(1, Math.max(0, f));
  const ch = (s: number) => {
    const x = (a >> s) & 255;
    const y = (b >> s) & 255;
    return Math.round(x + (y - x) * t) << s;
  };
  return ch(16) | ch(8) | ch(0);
}

function gradient(stops: readonly Rgb[], at: number): Rgb {
  const scaled = at * (stops.length - 1);
  const i = Math.min(Math.trunc(scaled), stops.length - 2);
  return blend(stops[i], stops[i + 1], scaled - i);
}

const css = new Map<Rgb, string>();
function cssOf(c: Rgb): string {
  let s = css.get(c);
  if (!s) {
    s = `#${c.toString(16).padStart(6, "0")}`;
    css.set(c, s);
  }
  return s;
}

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));
const easeInOutCubic = (p: number) => (p < 0.5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2);
const easeOutCubic = (p: number) => 1 - Math.pow(1 - p, 3);

/**
 * How strongly a glyph of `light` (0..1) glows, 0..1: only the brighter half of the ramp, and in the flight only while
 * the glyph is still the art's (`p` < 0.3), fading out before it scrambles, so nothing glows when it lands.
 */
export function glowAt(light: number, p = 0): number {
  if (light < GLOW_FROM) return 0;
  return ((light - GLOW_FROM) / (1 - GLOW_FROM)) * (1 - clamp01(p / 0.3));
}

/**
 * The bloom at `t` seconds, `m` into the flight (0..1): its radius as a share of the screen's half-diagonal and its
 * alpha. It grows in with the art and breathes with it; in the flight it spreads past the screen's corners and fades,
 * gone (alpha 0) as the glyphs land.
 */
export function bloomAt(t: number, m: number): { radius: number; alpha: number } {
  const grow = easeOutCubic(clamp01(t / INTRO_S));
  const base = (0.3 + 0.25 * grow) * (1 + 0.05 * Math.sin(t * 2.4));
  const spread = easeOutCubic(clamp01(m));
  return {
    radius: base + (1.5 - base) * spread,
    alpha: BLOOM_ALPHA * grow * (1 + 0.6 * Math.sin(Math.PI * clamp01(m))) * (1 - clamp01(m)),
  };
}

interface Layout {
  w: number;
  h: number;
  dpr: number;
  cellWidth: number;
  cellHeight: number;
  textSize: number;
  art: AsciiArt;
  left: number;
  top: number;
  boxHeight: number;
  lift: number;
}

/** The art's lit cells at the moment the landing arrived, and where each flies. */
interface Sky {
  cols: number;
  cells: Int32Array;
  chars: string[];
  light: Float32Array;
  flight: Flight;
  seeds: Float32Array;
  landing: Landing;
  landingColors: Rgb[];
}

export class LaunchSplash {
  private readonly ctx: CanvasRenderingContext2D;
  private readonly kind: ArtKind;
  private readonly ramp: Rgb[];
  private readonly scramble: Rgb;
  private layout: Layout | null = null;
  private start = performance.now();
  private raf = 0;
  private landingAt: number | null = null;
  private landing: Landing | null = null;
  private sky: Sky | null = null;
  private gone = false;
  private readonly widths = new Map<string, number>();

  constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly opts: SplashOptions,
  ) {
    const ctx = canvas.getContext("2d", { alpha: false });
    if (!ctx) throw new Error("no 2d canvas");
    this.ctx = ctx;
    this.kind = opts.kind ?? ART_KINDS[Math.floor(Math.random() * ART_KINDS.length)];
    this.ramp = opts.colors.ramp.map(parseHex);
    this.scramble = parseHex(opts.colors.scramble);
    this.raf = requestAnimationFrame(this.tick);
  }

  get artName() {
    return this.kind.name;
  }

  get done() {
    return this.gone;
  }

  /** The first screen arrived (or the person typed): fly to it, or fade when it is blank. Only the first call counts. */
  land(landing: Landing) {
    if (this.landingAt !== null || this.gone) return;
    this.landing = { ...landing, glyphs: landing.glyphs.slice(0, MAX_LANDING) };
    this.landingAt = performance.now();
  }

  /** When the flight starts: on the landing, but never before the art has grown in and turned (see MIN_SPIN_MS). */
  private morphFrom(): number | null {
    if (this.landingAt === null) return null;
    return Math.max(this.landingAt, this.start + MIN_SPIN_MS);
  }

  dispose() {
    cancelAnimationFrame(this.raf);
    this.gone = true;
  }

  private finish() {
    if (this.gone) return;
    this.dispose();
    this.canvas.style.opacity = "0";
    this.opts.onGone?.();
  }

  private makeSky(art: AsciiArt, landing: Landing): Sky {
    const lit: number[] = [];
    for (let i = 0; i < art.chars.length; i++) if (art.lit(i)) lit.push(i);
    const cells = Int32Array.from(lit);
    const flight = flightBetween(cells.length, landing.glyphs.length);
    const seeds = new Float32Array(flight.from.length);
    for (let k = 0; k < seeds.length; k++) seeds[k] = noise(cells[flight.from[k]], flight.to[k], 0);
    return {
      cols: art.cols,
      cells,
      chars: lit.map((i) => String.fromCharCode(art.chars[i])),
      light: Float32Array.from(lit, (i) => art.light[i]),
      flight,
      seeds,
      landing,
      landingColors: landing.glyphs.map((g) => parseHex(g.color)),
    };
  }

  private measureLayout(): Layout | null {
    const rect = this.canvas.getBoundingClientRect();
    const w = rect.width;
    const h = rect.height;
    if (w < 1 || h < 1) return null;
    const dpr = window.devicePixelRatio || 1;
    const prev = this.layout;
    if (prev && prev.w === w && prev.h === h && prev.dpr === dpr) return prev;
    this.canvas.width = Math.round(w * dpr);
    this.canvas.height = Math.round(h * dpr);
    const cellWidth = Math.min((w * 0.9) / COLS, (h * 0.25) / ROWS);
    if (cellWidth < 1) return null;
    const { ctx } = this;
    let textSize = cellWidth / 0.6;
    ctx.font = `${textSize}px ${this.opts.fontFamily}`;
    textSize *= cellWidth / ctx.measureText("M").width;
    const cellHeight = textSize * 1.2;
    const cols = this.kind.fillsScreen ? Math.floor(w / cellWidth) : COLS;
    const rows = this.kind.fillsScreen ? Math.floor(h / cellHeight) : ROWS;
    // the same art across a resize of the same grid keeps its animation; a new grid makes a new one
    const art = prev && prev.art.cols === cols && prev.art.rows === rows ? prev.art : this.kind.make(cols, rows, cellWidth / cellHeight);
    const lift = STATUS_ROOM / 2;
    const artLift = this.kind.fillsScreen ? 0 : lift;
    this.widths.clear();
    return {
      w,
      h,
      dpr,
      cellWidth,
      cellHeight,
      textSize,
      art,
      left: (w - cellWidth * art.cols) / 2,
      top: (h - cellHeight * art.rows) / 2 - artLift,
      boxHeight: cellHeight * ROWS,
      lift,
    };
  }

  private tick = (now: number) => {
    if (this.gone) return;
    this.raf = requestAnimationFrame(this.tick);
    const elapsed = now - this.start;
    const t = elapsed / 1000;
    let alpha = 1;
    let morph = 0;
    const from = this.morphFrom();
    const flies = this.landing !== null && this.landing.glyphs.length > 0;
    if (this.landingAt === null) {
      if (elapsed > GIVE_UP_MS) alpha = 1 - (elapsed - GIVE_UP_MS) / FADE_OUT_MS;
    } else if (flies) {
      morph = from !== null && now >= from ? clamp01((now - from) / MORPH_MS) : 0;
      // as LaunchSplash.kt: the morph runs to its end, then the splash is gone at once (the terminal is in place)
      if (morph >= 1) return this.finish();
    } else {
      alpha = 1 - (now - this.landingAt) / FADE_OUT_MS;
    }
    if (alpha <= 0) return this.finish();
    this.canvas.style.opacity = String(alpha);

    const layout = this.measureLayout();
    if (!layout) return;
    this.layout = layout;
    // the flight starts from the art as it stands at that moment, so the sky is taken then, not on the landing
    if (this.landing && !this.sky && flies && from !== null && now >= from) this.sky = this.makeSky(layout.art, this.landing);

    const { ctx } = this;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = this.opts.colors.background;
    ctx.fillRect(0, 0, this.canvas.width, this.canvas.height);
    if (this.opts.colors.bloom) this.drawBloom(layout, t, morph);
    ctx.textBaseline = "alphabetic";
    if (this.sky) this.drawSky(layout, this.sky, morph);
    else this.drawArt(layout, t);
    this.drawStatus(layout, t, morph);
  };

  private drawBloom(l: Layout, t: number, m: number) {
    const { alpha, radius } = bloomAt(t, m);
    if (alpha <= 0.002) return;
    const { ctx } = this;
    const cx = l.w / 2;
    const cy = l.top + (l.cellHeight * l.art.rows) / 2;
    const r = Math.max(1, radius * Math.hypot(l.w, l.h) / 2);
    const rgb = parseHex(this.opts.colors.bloom!);
    const rgba = (a: number) => `rgba(${(rgb >> 16) & 255},${(rgb >> 8) & 255},${rgb & 255},${a})`;
    ctx.setTransform(l.dpr, 0, 0, l.dpr, 0, 0);
    const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, r);
    g.addColorStop(0, rgba(alpha));
    g.addColorStop(0.45, rgba(alpha * 0.45));
    g.addColorStop(1, rgba(0));
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, l.w, l.h);
  }

  /** Set the canvas shadow for a glyph glowing at `strength` (0..1); returns whether one is set. */
  private glow(l: Layout, strength: number, on: boolean): boolean {
    const blur = strength > 0 ? Math.round(strength * GLOW_CELLS * l.cellHeight * l.dpr * 2) / 2 : 0;
    if (blur <= 0) {
      if (on) this.ctx.shadowBlur = 0;
      return false;
    }
    if (!on) this.ctx.shadowColor = this.opts.colors.glow!;
    this.ctx.shadowBlur = blur;
    return true;
  }

  private drawArt(l: Layout, t: number) {
    const { ctx } = this;
    const { art, cellWidth, cellHeight, left, top, dpr } = l;
    art.frame(t);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.font = `${l.textSize}px ${this.opts.fontFamily}`;
    const intro = clamp01(t / INTRO_S);
    const baseline = cellHeight * 0.8;
    const tick = Math.trunc(t * 30);
    const glows = !!this.opts.colors.glow;
    let glowing = false;
    let style = "";
    for (let i = 0; i < art.chars.length; i++) {
      if (!art.lit(i)) continue;
      const x = i % art.cols;
      const y = (i - x) / art.cols;
      const px = left + x * cellWidth;
      const py = top + y * cellHeight + baseline;
      let ch: string;
      let color: string;
      let glow = 0;
      if (intro < 1 && noise(x, y, tick) > intro) {
        ch = GLYPHS[Math.trunc(noise(y, x, tick) * GLYPHS.length)];
        color = cssOf(this.scramble);
      } else {
        ch = String.fromCharCode(art.chars[i]);
        color = cssOf(gradient(this.ramp, art.light[i]));
        if (glows) glow = glowAt(art.light[i]);
      }
      if (glows) glowing = this.glow(l, glow, glowing);
      if (color !== style) {
        ctx.fillStyle = color;
        style = color;
      }
      ctx.fillText(ch, px, py);
    }
    if (glowing) ctx.shadowBlur = 0;
  }

  private width(font: string, text: string): number {
    const key = font + "\u0000" + text;
    let w = this.widths.get(key);
    if (w === undefined) {
      this.ctx.font = font;
      w = this.ctx.measureText(text).width;
      this.widths.set(key, w);
    }
    return w;
  }

  private drawSky(l: Layout, sky: Sky, m: number) {
    const { ctx } = this;
    const { cellWidth, cellHeight, left, top, dpr, textSize } = l;
    const { landing } = sky;
    const artFont = `${textSize}px ${this.opts.fontFamily}`;
    const landFont = `${landing.textSize}px ${landing.fontFamily}`;
    const tick = Math.trunc(m * 40);
    const glows = !!this.opts.colors.glow;
    let glowing = false;
    let font = "";
    let style = "";
    for (let k = 0; k < sky.flight.from.length; k++) {
      const s = sky.flight.from[k];
      const d = sky.flight.to[k];
      const cell = sky.cells[s];
      const seed = sky.seeds[k];
      const p = clamp01((m - seed * STAGGER) / (1 - STAGGER));
      const e = easeInOutCubic(p);
      const sx = left + (cell % sky.cols) * cellWidth;
      const sy = top + Math.floor(cell / sky.cols) * cellHeight + cellHeight * 0.8;
      const g = landing.glyphs[d];
      const arc = Math.sin(e * Math.PI) * (seed - 0.5) * cellHeight * 6;
      const x = sx + (g.left - sx) * e + arc;
      const y = sy + (g.baseline - sy) * e;
      const land = p >= 0.62;
      const text = p < 0.3 ? sky.chars[s] : !land ? GLYPHS[Math.trunc(noise(s, d, tick) * GLYPHS.length)] : g.text;
      const from = p < 0.3 ? gradient(this.ramp, sky.light[s]) : this.scramble;
      const color = cssOf(blend(from, sky.landingColors[d], (p - 0.3) / 0.7));
      // one font per kind of glyph, scaled by the transform: the size grows from the art's to the terminal's
      const base = land ? landing.textSize : textSize;
      const size = textSize + (landing.textSize - textSize) * e;
      const k2 = size / base;
      const f = land ? landFont : artFont;
      const w = this.width(f, text) * k2;
      if (f !== font) {
        ctx.font = f;
        font = f;
      }
      if (color !== style) {
        ctx.fillStyle = color;
        style = color;
      }
      if (glows) glowing = this.glow(l, glowAt(sky.light[s], p), glowing);
      const span = land ? landing.cellWidth : cellWidth;
      ctx.setTransform(dpr * k2, 0, 0, dpr * k2, dpr * (x + Math.max(0, (span - w) / 2)), dpr * y);
      ctx.fillText(text, 0, 0);
    }
    if (glowing) ctx.shadowBlur = 0;
  }

  private drawStatus(l: Layout, t: number, morph: number) {
    const a = 1 - Math.min(1, morph * 4);
    if (a <= 0) return;
    const { ctx } = this;
    const name = this.opts.name;
    const spinner = SPINNER[Math.trunc(t * 12) % SPINNER.length];
    const typed = Math.min(name.length, Math.max(0, Math.trunc((t - TYPE_FROM_S) * 22)));
    const cursor = Math.trunc(t * 2) % 2 === 0;
    const font = `13px ${this.opts.fontFamily}`;
    ctx.setTransform(l.dpr, 0, 0, l.dpr, 0, 0);
    ctx.font = font;
    ctx.globalAlpha = a;
    // the whole line is measured, typed or not, so it stays put while the name types in
    const lead = `${spinner}  `;
    const full = `${lead}${name}▌`;
    let x = (l.w - ctx.measureText(full).width) / 2;
    const y = l.h / 2 + l.boxHeight / 2 + l.lift + 4;
    ctx.textBaseline = "middle";
    ctx.fillStyle = this.opts.colors.accent;
    ctx.fillText(spinner, x, y);
    x += ctx.measureText(lead).width;
    ctx.fillStyle = this.opts.colors.muted;
    const shown = name.slice(0, typed);
    ctx.fillText(shown, x, y);
    x += ctx.measureText(shown).width;
    if (cursor) {
      ctx.fillStyle = this.opts.colors.accent;
      ctx.fillText("▌", x, y);
    }
    ctx.globalAlpha = 1;
    ctx.textBaseline = "alphabetic";
  }
}
