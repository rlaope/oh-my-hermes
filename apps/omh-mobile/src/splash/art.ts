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
  name: "torus" | "ripples" | "wings" | "caduceus";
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

// omh's own arts, not Omalauncher's: Hermes' winged orb and his caduceus. Each is a set of 3D samples, projected with
// a little perspective and kept by a depth test as the torus is, and shaded with one light from the upper left front.
// The widgets draw the same maths (gen/android/.../AsciiArt.kt); a change here is made there too.
const CAM = 4;
const LIGHT = (() => {
  const v = [-0.45, 0.55, -0.7];
  const n = Math.hypot(v[0], v[1], v[2]);
  return v.map((c) => c / n);
})();

abstract class ProjectedArt extends AsciiArt {
  private readonly depth: Float32Array;
  private scale = 1;
  private yMid = 0;

  constructor(cols: number, rows: number, aspect: number, width: number, height: number, yMid: number) {
    super(cols, rows, aspect);
    this.depth = new Float32Array(cols * rows);
    // the art's width and height in its own units fill 90% of the grid, whichever runs out first
    this.scale = Math.min((0.9 * cols) / width, (0.9 * rows) / (height * aspect));
    this.yMid = yMid;
  }

  protected begin() {
    this.clear();
    this.depth.fill(0);
  }

  /** A sample at (x, y, z), z away from the viewer, lit at `level`; the nearest sample of a cell wins. */
  protected plot(x: number, y: number, z: number, level: number) {
    const ooz = 1 / (CAM + z);
    const f = CAM * ooz * this.scale;
    const xp = Math.trunc(this.cols / 2 + f * x);
    const yp = Math.trunc(this.rows / 2 - f * (y - this.yMid) * this.aspect);
    if (xp < 0 || xp >= this.cols || yp < 0 || yp >= this.rows) return;
    const i = yp * this.cols + xp;
    if (ooz <= this.depth[i]) return;
    this.depth[i] = ooz;
    this.shade(xp, yp, level);
  }

  /** A shaded ball: the light on its surface, and a small highlight. */
  protected ball(cx: number, cy: number, cz: number, radius: number) {
    for (let th = 0; th < TAU; th += 0.07) {
      for (let ph = -Math.PI / 2; ph <= Math.PI / 2; ph += 0.07) {
        const nx = Math.cos(ph) * Math.cos(th);
        const ny = Math.sin(ph);
        const nz = Math.cos(ph) * Math.sin(th);
        const d = Math.max(0, nx * LIGHT[0] + ny * LIGHT[1] + nz * LIGHT[2]);
        this.plot(cx + radius * nx, cy + radius * ny, cz + radius * nz, 0.12 + 0.7 * d + 0.35 * Math.pow(d, 24));
      }
    }
  }

  /**
   * One feathered wing from its shoulder, `side` 1 to the right and -1 to the left. Five feathers fan from below the
   * shoulder to above it, longer towards the top, rounded, lit along the shaft and parted at the tips. `lift` turns the
   * wing up about the axis through the viewer (the flap), `sweep` turns it back about the vertical (so the light on
   * it changes as it beats).
   */
  protected wing(sx: number, sy: number, side: number, size: number, lift: number, sweep: number) {
    const cosL = Math.cos(lift);
    const sinL = Math.sin(lift);
    const cosS = Math.cos(sweep);
    const sinS = Math.sin(sweep);
    // the wing is flat: one normal for all of it, facing the viewer before the sweep
    const lit = Math.abs(side * -sinS * LIGHT[0] - cosS * LIGHT[2]);
    for (let phi = WING_FROM; phi <= WING_TO; phi += 0.008) {
      const s = (phi - WING_FROM) / (WING_TO - WING_FROM);
      const feather = s * FEATHERS;
      const frac = feather - Math.floor(feather);
      const length = (0.42 + 0.53 * Math.pow(s, 0.8)) * (0.84 + 0.16 * Math.sin(Math.PI * frac));
      const cosP = Math.cos(phi);
      const sinP = Math.sin(phi);
      // each feather is lit along its shaft and darker at its sides, and the feathers part towards their tips
      const edge = Math.abs(frac - 0.5) * 2;
      const seam = 0.55 + 0.5 * (1 - edge * edge);
      for (let rho = 0.08; rho <= 1; rho += 0.01) {
        if (rho > 0.4 && edge > 0.62) continue;
        const u = rho * length * cosP * size;
        const v = rho * length * sinP * size;
        const x1 = u * cosL - v * sinL;
        const y1 = u * sinL + v * cosL;
        const covert = rho < 0.3 ? 1.1 : 1;
        this.plot(sx + side * x1 * cosS, sy + y1, -x1 * sinS, (0.18 + 0.82 * lit) * seam * (0.7 + 0.3 * rho) * covert);
      }
    }
  }
}

const WING_FROM = -0.6;
const WING_TO = 0.95;
const FEATHERS = 5;

/** The wings' beat: lift and sweep at time `t` for a beat of `period` seconds. */
function beat(t: number, period: number) {
  const w = (TAU * t) / period;
  return { lift: 0.42 * Math.sin(w), sweep: 0.45 + 0.28 * Math.cos(w), w };
}

/** A lit orb between two beating wings, rising a little on each downstroke. */
export class AsciiWings extends ProjectedArt {
  static readonly BEAT_S = 1.1;

  constructor(cols: number, rows: number, aspect: number) {
    super(cols, rows, aspect, 2.3, 1.7, 0.22);
  }

  frame(t: number) {
    const { lift, sweep, w } = beat(t, AsciiWings.BEAT_S);
    const bob = 0.04 * Math.sin(w + 1.2);
    this.begin();
    this.ball(0, bob, 0, 0.24);
    this.wing(0.19, 0.05 + bob, 1, 1, lift, sweep);
    this.wing(-0.19, 0.05 + bob, -1, 1, lift, sweep);
  }
}

/** Hermes' staff: two snakes winding up a rod that turns, under a pair of small beating wings. */
export class AsciiCaduceus extends ProjectedArt {
  /** One turn of the snakes; the wings beat four times in it. */
  static readonly TURN_S = 3.6;
  static readonly BEAT_S = 0.9;

  constructor(cols: number, rows: number, aspect: number) {
    super(cols, rows, aspect, 1.6, 2.1, 0.04);
  }

  frame(t: number) {
    const spin = (TAU * t) / AsciiCaduceus.TURN_S;
    const { lift, sweep } = beat(t, AsciiCaduceus.BEAT_S);
    this.begin();
    // the rod and its knob
    for (let y = -1; y <= 0.88; y += 0.012) {
      for (let th = 0; th < TAU; th += 0.3) {
        const nx = Math.cos(th);
        const nz = Math.sin(th);
        this.plot(0.028 * nx, y, 0.028 * nz, 0.1 + 0.75 * Math.max(0, nx * LIGHT[0] + nz * LIGHT[2]));
      }
    }
    this.ball(0, 0.93, 0, 0.065);
    // the snakes: helices half a turn apart, widening as they climb, a ball swept along each, a head at the top
    const from = -0.82;
    const to = 0.55;
    const k = (TAU * 2) / (to - from);
    for (let j = 0; j < 2; j++) {
      for (let y = from; y <= to; y += 0.008) {
        const s = (y - from) / (to - from);
        const a = k * (y - from) + spin + j * Math.PI;
        const r = 0.09 + 0.22 * Math.pow(s, 0.6);
        const rs = 0.06 * Math.min(1, 0.35 + s * 3);
        this.tube(r * Math.cos(a), y, r * Math.sin(a), rs);
      }
      const a = k * (to - from) + spin + j * Math.PI;
      this.tube(0.34 * Math.cos(a), to + 0.03, 0.34 * Math.sin(a), 0.09);
    }
    this.wing(0.04, 0.72, 1, 0.62, lift, sweep);
    this.wing(-0.04, 0.72, -1, 0.62, lift, sweep);
  }

  private tube(cx: number, cy: number, cz: number, radius: number) {
    for (let a = 0; a < TAU; a += 0.5) {
      for (let b = -1.5; b <= 1.5; b += 0.5) {
        const nx = Math.cos(b) * Math.cos(a);
        const ny = Math.sin(b);
        const nz = Math.cos(b) * Math.sin(a);
        const d = Math.max(0, nx * LIGHT[0] + ny * LIGHT[1] + nz * LIGHT[2]);
        this.plot(cx + radius * nx, cy + radius * ny, cz + radius * nz, 0.12 + 0.75 * d + 0.25 * Math.pow(d, 16));
      }
    }
  }
}

export const ART_KINDS: readonly ArtKind[] = [
  { name: "torus", make: (c, r, a) => new AsciiTorus(c, r, a), fillsScreen: false },
  { name: "ripples", make: (c, r, a) => new AsciiRipples(c, r, a), fillsScreen: true },
  { name: "wings", make: (c, r, a) => new AsciiWings(c, r, a), fillsScreen: false },
  { name: "caduceus", make: (c, r, a) => new AsciiCaduceus(c, r, a), fillsScreen: false },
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
