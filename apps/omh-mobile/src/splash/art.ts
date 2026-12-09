// Ported from Omalauncher (MIT, Copyright (c) 2026 Simon Schubert and contributors; see THIRD_PARTY_NOTICES.md):
//   app/src/main/kotlin/dev/omalauncher/ui/terminal/AsciiArt.kt  (AsciiArt, AsciiTorus, AsciiRipples, RAMP, noise)
//   app/src/main/kotlin/dev/omalauncher/ui/terminal/LaunchSplash.kt  (Flight)
// The maths is kept as written there; the per-frame trig of the torus is read from tables made once.

export const RAMP = ".,-~:;=!*#$@";
const SPACE = 32;
const RAMP_CODES = Array.from(RAMP, (c) => c.charCodeAt(0));

export abstract class AsciiArt {
  readonly chars: Uint16Array;
  readonly light: Float32Array;

  constructor(
    readonly cols: number,
    readonly rows: number,
    protected readonly aspect: number,
  ) {
    this.chars = new Uint16Array(cols * rows).fill(SPACE);
    this.light = new Float32Array(cols * rows);
  }

  abstract frame(t: number): void;

  protected clear() {
    this.chars.fill(SPACE);
  }

  protected put(x: number, y: number, c: number, level: number) {
    if (x < 0 || x >= this.cols || y < 0 || y >= this.rows) return;
    const i = y * this.cols + x;
    this.chars[i] = c;
    this.light[i] = Math.min(1, Math.max(0, level));
  }

  protected shade(x: number, y: number, level: number) {
    const l = Math.min(1, Math.max(0, level));
    this.put(x, y, RAMP_CODES[Math.round(l * (RAMP.length - 1))], l);
  }

  protected dx(x: number) {
    return x + 0.5 - this.cols / 2;
  }

  protected dy(y: number) {
    return (y + 0.5 - this.rows / 2) / this.aspect;
  }

  /** Is cell `i` drawn this frame. */
  lit(i: number) {
    return this.chars[i] !== SPACE;
  }
}

export interface ArtKind {
  name: "torus" | "ripples";
  make: (cols: number, rows: number, aspect: number) => AsciiArt;
  fillsScreen: boolean;
}

const TAU = 6.2831855;
const SQRT2 = 1.4142135;

// The torus' sample angles, stepped as AsciiArt.kt steps them, with their sines and cosines.
function angleTable(step: number) {
  const angles: number[] = [];
  for (let a = 0; a < TAU; a += step) angles.push(a);
  return { cos: Float32Array.from(angles, Math.cos), sin: Float32Array.from(angles, Math.sin) };
}
const THETA = angleTable(0.07);
const PHI = angleTable(0.02);

export class AsciiTorus extends AsciiArt {
  private readonly depth: Float32Array;
  static readonly R1 = 1;
  static readonly R2 = 2;
  static readonly K2 = 5;
  static readonly GROW_S = 0.8;

  constructor(cols: number, rows: number, aspect: number) {
    super(cols, rows, aspect);
    this.depth = new Float32Array(cols * rows);
  }

  frame(t: number) {
    const intro = Math.min(1, Math.max(0, t / AsciiTorus.GROW_S));
    this.frameAt(t, 0.55 + 0.45 * (1 - Math.pow(1 - intro, 3)));
  }

  frameAt(t: number, scale: number) {
    const { R1, R2, K2 } = AsciiTorus;
    const { cols, rows, aspect, depth } = this;
    this.clear();
    depth.fill(0);
    const a = t * 1.1;
    const b = t * 0.55;
    const cosA = Math.cos(a);
    const sinA = Math.sin(a);
    const cosB = Math.cos(b);
    const sinB = Math.sin(b);
    const k1 = ((cols * K2 * 3) / (8 * (R1 + R2))) * scale;
    for (let ti = 0; ti < THETA.cos.length; ti++) {
      const cosT = THETA.cos[ti];
      const sinT = THETA.sin[ti];
      const circleX = R2 + R1 * cosT;
      const circleY = R1 * sinT;
      for (let pi = 0; pi < PHI.cos.length; pi++) {
        const cosP = PHI.cos[pi];
        const sinP = PHI.sin[pi];
        const x = circleX * (cosB * cosP + sinA * sinB * sinP) - circleY * cosA * sinB;
        const y = circleX * (sinB * cosP - sinA * cosB * sinP) + circleY * cosA * cosB;
        const z = K2 + cosA * circleX * sinP + circleY * sinA;
        const ooz = 1 / z;
        // Kotlin's toInt() truncates toward zero
        const xp = Math.trunc(cols / 2 + k1 * ooz * x);
        const yp = Math.trunc(rows / 2 - k1 * ooz * y * aspect);
        if (xp >= 0 && xp < cols && yp >= 0 && yp < rows) {
          const i = yp * cols + xp;
          if (ooz > depth[i]) {
            depth[i] = ooz;
            const l = cosP * cosT * sinB - cosA * cosT * sinP - sinA * sinT + cosB * (cosA * sinT - cosT * sinA * sinP);
            this.shade(xp, yp, (l + SQRT2) / (2 * SQRT2));
          }
        }
      }
    }
  }
}

export class AsciiRipples extends AsciiArt {
  private readonly reach: number;
  static readonly WAVE = 0.55;
  static readonly SPEED = 6.5;

  constructor(cols: number, rows: number, aspect: number) {
    super(cols, rows, aspect);
    this.reach = Math.sqrt(this.dx(0) * this.dx(0) + this.dy(0) * this.dy(0)) + 1;
  }

  frame(t: number) {
    const { WAVE, SPEED } = AsciiRipples;
    this.clear();
    for (let y = 0; y < this.rows; y++) {
      const py = this.dy(y);
      for (let x = 0; x < this.cols; x++) {
        const px = this.dx(x);
        const r = Math.sqrt(px * px + py * py);
        const fade = 1 - r / this.reach;
        const front = (t * SPEED) / WAVE - r;
        if (fade <= 0 || front < 0) continue;
        const v = Math.cos(r * WAVE - t * SPEED);
        if (v > 0.4) this.shade(x, y, ((v - 0.4) / 0.6) * (0.3 + 0.7 * fade));
      }
    }
  }
}

export const ART_KINDS: readonly ArtKind[] = [
  { name: "torus", make: (c, r, a) => new AsciiTorus(c, r, a), fillsScreen: false },
  { name: "ripples", make: (c, r, a) => new AsciiRipples(c, r, a), fillsScreen: true },
];

/** A hash of a cell and a tick in [0, 1), the same 32-bit arithmetic as AsciiArt.kt's `noise`. */
export function noise(x: number, y: number, tick: number): number {
  let h = (Math.imul(x, 374761393) + Math.imul(y, 668265263) + Math.imul(tick, 1442695041)) | 0;
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  h = h ^ (h >>> 16);
  return (h & 0xffff) / 65536;
}

/** Which art cell flies to which landing glyph: every source flies, and every target is reached. */
export interface Flight {
  from: Int32Array;
  to: Int32Array;
}

function spread(i: number, count: number, into: number): number {
  return count === 1 ? 0 : Math.floor((i * (into - 1) + Math.floor((count - 1) / 2)) / (count - 1));
}

export function flightBetween(sources: number, targets: number): Flight {
  if (sources === 0 || targets === 0) return { from: new Int32Array(0), to: new Int32Array(0) };
  const from: number[] = [];
  const to: number[] = [];
  const reached = new Uint8Array(targets);
  for (let k = 0; k < sources; k++) {
    const t = spread(k, sources, targets);
    from.push(k);
    to.push(t);
    reached[t] = 1;
  }
  for (let t = 0; t < targets; t++) {
    if (reached[t]) continue;
    from.push(spread(t, targets, sources));
    to.push(t);
  }
  return { from: Int32Array.from(from), to: Int32Array.from(to) };
}
