// The character's motion as plain numbers, with no renderer and no clock of its own: every function takes the time it
// needs, so the tests step it by hand. Angles are degrees. Yaw is positive to the right of the screen, pitch is positive
// downwards, both measured from the character facing the viewer.

export interface Angles {
  yaw: number;
  pitch: number;
}

export const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
const lerp = (a: number, b: number, t: number) => a + (b - a) * t;

/** One step of a critically damped follow: no overshoot, slows into the target. `tau` is roughly the time to arrive.
 *  Returns the new value and its speed. */
export function smoothDamp(cur: number, target: number, vel: number, tau: number, dt: number): [number, number] {
  const omega = 2 / Math.max(1e-4, tau);
  const x = omega * dt;
  const decay = 1 / (1 + x + 0.48 * x * x + 0.235 * x * x * x);
  const change = cur - target;
  const temp = (vel + omega * change) * dt;
  return [target + (change + temp) * decay, (vel - omega * temp) * decay];
}

/** Where a point on the screen is, seen from the head: `dx`/`dy` are CSS pixels from the head to the point, `depth`
 *  how far in front of the screen plane the head is taken to be. A point far away nears a limit instead of growing. */
export function aimAt(dx: number, dy: number, depth: number): Angles {
  const deg = 180 / Math.PI;
  return { yaw: Math.atan2(dx, depth) * deg, pitch: Math.atan2(dy, depth) * deg };
}

/** How fast each part follows and how far it may turn. The eyes lead, the head takes part of the angle later, the
 *  chest a little of it later still. */
export const GAZE = {
  eye: { tau: 0.04, yaw: 26, pitch: 16 },
  head: { tau: 0.17, yaw: 24, pitch: 14, share: 0.56 },
  chest: { tau: 0.42, yaw: 6, pitch: 2.5, share: 0.14 },
  /** A change of aim smaller than this is not followed: the eyes and neck do not tremble with the hand. */
  deadZone: 1.0,
  /** An aim moving faster than this (degrees a second) is a sweep across the window: the head waits it out. */
  fast: 185,
  /** How long the aim must stay slow before the head follows again. */
  settle: 0.11,
  /** A pointer that has not moved for this long is no longer watched: the pose eases back to rest. */
  linger: 3.4,
  /** How long the easing in and out of watching takes. */
  ease: 0.22,
} as const;

export interface GazePose {
  /** Eyes, relative to the head. */
  eye: Angles;
  /** Head and neck together, relative to the rest pose. */
  head: Angles;
  /** Chest, relative to the rest pose. */
  chest: Angles;
}

/** Eyes, head and chest following one aim, each at its own pace. Feed it the pointer with `point`, a state-driven
 *  target with `focus`, and read the pose from `step`. */
export class Gaze {
  /** The aim last accepted from the pointer (past the dead zone), or null when the pointer is not in the window. */
  private aim: Angles | null = null;
  /** The aim the head follows: held still while the pointer sweeps. */
  private headAim: Angles = { yaw: 0, pitch: 0 };
  private prevHeadAim: Angles = { yaw: 0, pitch: 0 };
  private lastRaw: Angles | null = null;
  private lastAt = 0;
  private movedAt = -Infinity;
  private fastUntil = -Infinity;
  private speedEma = 0;
  private target: Angles | null = null;
  private targetWeight = 1;
  private w = 0;
  private wVel = 0;
  private eye = { yaw: 0, pitch: 0, vy: 0, vp: 0 };
  private head = { yaw: 0, pitch: 0, vy: 0, vp: 0 };
  private chest = { yaw: 0, pitch: 0, vy: 0, vp: 0 };
  /** Off: the pointer is ignored and only `focus` moves the gaze. */
  enabled = true;
  /** How much of the pointer's aim is taken (a state that thinks watches it less). */
  attention = 1;

  /** The pointer's aim at time `now` (seconds), or null when it left the window or cannot be tracked. */
  point(raw: Angles | null, now: number): void {
    if (!raw) {
      this.aim = null;
      this.lastRaw = null;
      return;
    }
    if (this.lastRaw) {
      const dt = Math.max(1e-3, now - this.lastAt);
      const speed = Math.hypot(raw.yaw - this.lastRaw.yaw, raw.pitch - this.lastRaw.pitch) / dt;
      // Smooth angular speed over ~50ms so single-frame 120Hz trackpad ticks never falsely freeze the head
      const alpha = dt > 0.25 ? 0.35 : clamp(dt / 0.05, 0.15, 0.85);
      this.speedEma = this.speedEma * (1 - alpha) + speed * alpha;
      if (this.speedEma > GAZE.fast) {
        if (now >= this.fastUntil) this.headAim = this.prevHeadAim;
        this.fastUntil = now + GAZE.settle;
      }
    } else {
      this.speedEma = 0;
    }
    this.lastRaw = raw;
    this.lastAt = now;
    if (!this.aim || Math.hypot(raw.yaw - this.aim.yaw, raw.pitch - this.aim.pitch) >= GAZE.deadZone) {
      this.aim = raw;
      this.movedAt = now;
    }
  }

  /** A target a state asks for (the content while the person types, aside while thinking); null gives the gaze back
   *  to the pointer. */
  focus(target: Angles | null, weight = 1): void {
    this.target = target;
    this.targetWeight = weight;
  }

  /** True while the head is turning by more than a few degrees: a good moment for a blink. */
  turning(): boolean {
    return Math.hypot(this.head.vy, this.head.vp) > 28;
  }

  step(dt: number, now: number): GazePose {
    const watching = this.enabled && this.aim !== null && now - this.movedAt < GAZE.linger;
    let aim: Angles = { yaw: 0, pitch: 0 };
    let want = 0;
    if (this.target) {
      aim = this.target;
      want = this.targetWeight;
    } else if (watching && this.aim) {
      aim = this.aim;
      want = this.attention;
    }
    [this.w, this.wVel] = smoothDamp(this.w, want, this.wVel, GAZE.ease, dt);
    // while the pointer sweeps, the head keeps the aim it had; a state's own target is never a sweep
    if (this.target || now >= this.fastUntil) {
      this.prevHeadAim = this.headAim;
      this.headAim = aim;
    }
    const w = this.w;
    const headGoal = {
      yaw: clamp(this.headAim.yaw * GAZE.head.share, -GAZE.head.yaw, GAZE.head.yaw) * w,
      pitch: clamp(this.headAim.pitch * GAZE.head.share, -GAZE.head.pitch, GAZE.head.pitch) * w,
    };
    const chestGoal = {
      yaw: clamp(this.headAim.yaw * GAZE.chest.share, -GAZE.chest.yaw, GAZE.chest.yaw) * w,
      pitch: clamp(this.headAim.pitch * GAZE.chest.share, -GAZE.chest.pitch, GAZE.chest.pitch) * w,
    };
    [this.head.yaw, this.head.vy] = smoothDamp(this.head.yaw, headGoal.yaw, this.head.vy, GAZE.head.tau, dt);
    [this.head.pitch, this.head.vp] = smoothDamp(this.head.pitch, headGoal.pitch, this.head.vp, GAZE.head.tau, dt);
    [this.chest.yaw, this.chest.vy] = smoothDamp(this.chest.yaw, chestGoal.yaw, this.chest.vy, GAZE.chest.tau, dt);
    [this.chest.pitch, this.chest.vp] = smoothDamp(this.chest.pitch, chestGoal.pitch, this.chest.vp, GAZE.chest.tau, dt);
    // the eyes go for the aim itself, as far as they can turn from where the head now points
    const eyeGoal = {
      yaw: clamp(aim.yaw * w - this.head.yaw, -GAZE.eye.yaw, GAZE.eye.yaw),
      pitch: clamp(aim.pitch * w - this.head.pitch, -GAZE.eye.pitch, GAZE.eye.pitch),
    };
    [this.eye.yaw, this.eye.vy] = smoothDamp(this.eye.yaw, eyeGoal.yaw, this.eye.vy, GAZE.eye.tau, dt);
    [this.eye.pitch, this.eye.vp] = smoothDamp(this.eye.pitch, eyeGoal.pitch, this.eye.vp, GAZE.eye.tau, dt);
    return {
      eye: { yaw: clamp(this.eye.yaw, -GAZE.eye.yaw, GAZE.eye.yaw), pitch: clamp(this.eye.pitch, -GAZE.eye.pitch, GAZE.eye.pitch) },
      head: { yaw: this.head.yaw, pitch: this.head.pitch },
      chest: { yaw: this.chest.yaw, pitch: this.chest.pitch },
    };
  }
}

const BLINK = { close: 0.07, hold: 0.035, open: 0.13 } as const;
const BLINK_LEN = BLINK.close + BLINK.hold + BLINK.open;

/** Eyelids, 0 open to 1 closed: blinks at uneven gaps, now and then twice in a row. */
export class Blinker {
  private wait: number;
  private t = -1;
  private again = false;

  constructor(private rng: () => number = Math.random) {
    this.wait = this.gap();
  }

  private gap(): number {
    return 2.2 + this.rng() * 4.3;
  }

  /** Blink now, unless one is under way (a head turn asks for this). */
  blink(): void {
    if (this.t < 0) this.t = 0;
  }

  step(dt: number): number {
    if (this.t < 0) {
      this.wait -= dt;
      if (this.wait > 0) return 0;
      this.t = 0;
      this.again = this.rng() < 0.15;
    }
    this.t += dt;
    const t = this.t;
    if (t >= BLINK_LEN) {
      this.t = -1;
      // a double blink: the second one follows after a short breath
      this.wait = this.again ? 0.12 : this.gap();
      if (this.again) {
        this.again = false;
        this.rng();
      }
      return 0;
    }
    if (t < BLINK.close) {
      const p = t / BLINK.close;
      return p * p; // fast Live2D lid snap shut (easeInQuad)
    }
    if (t < BLINK.close + BLINK.hold) return 1;
    const p = (t - BLINK.close - BLINK.hold) / BLINK.open;
    const inv = 1 - p;
    return inv * inv * inv; // quick reveal with soft cushion to open (easeOutCubic)
  }
}

/** Tiny involuntary eye micro-saccades so a resting character never looks frozen. */
export class Saccade {
  private wait: number;
  private gx = 0;
  private gy = 0;
  private x = 0;
  private y = 0;
  private vx = 0;
  private vy = 0;

  constructor(private rng: () => number = Math.random) {
    this.wait = 1.2 + rng() * 2.2;
  }

  step(dt: number): Angles {
    this.wait -= dt;
    if (this.wait <= 0) {
      this.gx = (this.rng() * 2 - 1) * 1.45;
      this.gy = (this.rng() * 2 - 1) * 0.85;
      this.wait = 1.3 + this.rng() * 2.4;
    }
    [this.x, this.vx] = smoothDamp(this.x, this.gx, this.vx, 0.035, dt);
    [this.y, this.vy] = smoothDamp(this.y, this.gy, this.vy, 0.035, dt);
    return { yaw: this.x, pitch: this.y };
  }
}

/** Breathing at time `t`: -1 breathed out to 1 breathed in, a little slower out than in. */
export function breath(t: number): number {
  const phase = (t % 4.4) / 4.4;
  return phase < 0.42 ? Math.sin((phase / 0.42 - 0.5) * Math.PI) : -Math.sin(((phase - 0.42) / 0.58 - 0.5) * Math.PI);
}

/** A value that settles on a new random place every so often and eases there: a shift of posture, the tension of an
 *  eyelid. Most of the time it stays where it is. */
export class Drift {
  private goal: number;
  private v = 0;
  private wait: number;
  value: number;

  constructor(
    private lo: number,
    private hi: number,
    private every: [number, number],
    private tau: number,
    private rng: () => number = Math.random,
  ) {
    this.goal = this.value = lerp(lo, hi, rng());
    this.wait = lerp(every[0], every[1], rng());
  }

  step(dt: number): number {
    this.wait -= dt;
    if (this.wait <= 0) {
      this.goal = lerp(this.lo, this.hi, this.rng());
      this.wait = lerp(this.every[0], this.every[1], this.rng());
    }
    [this.value, this.v] = smoothDamp(this.value, this.goal, this.v, this.tau, dt);
    return this.value;
  }
}

/** One gesture that plays once: 0 outside it, up to 1 at its peak. `nod` goes down and back; `tilt` eases in, holds
 *  and eases out; `bounce` is a short damped spring dip-and-lift for state reactions. */
export function pulse(kind: "nod" | "tilt" | "bounce", t: number): number {
  if (t < 0) return 0;
  if (kind === "nod") return t < 0.62 ? Math.sin((t / 0.62) * Math.PI) : 0;
  if (kind === "bounce") return t < 0.65 ? -Math.sin(t * 14) * Math.exp(-t * 7.2) : 0;
  const up = 0.4;
  const hold = 1.3;
  const down = 0.7;
  if (t < up) return 0.5 - 0.5 * Math.cos((t / up) * Math.PI);
  if (t < up + hold) return 1;
  if (t < up + hold + down) return 0.5 + 0.5 * Math.cos(((t - up - hold) / down) * Math.PI);
  return 0;
}

export interface Framing {
  /** World height the camera looks at. */
  centerY: number;
  /** World height the view shows. */
  span: number;
}

/** What the camera shows of the character in an area this tall: from the waist up to above the hair, or, in a short
 *  area, from the chest up so the face keeps its size. `top` is the top of the hair. */
export function frame(heightPx: number, top: number, chest: number, waist: number): Framing {
  const margin = 0.06;
  const bust = clamp((230 - heightPx) / 90, 0, 1);
  const bottom = lerp(waist, chest, bust);
  const upper = top + margin;
  return { centerY: (upper + bottom) / 2, span: upper - bottom };
}
