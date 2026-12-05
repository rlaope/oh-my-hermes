import { describe, expect, it } from "vitest";
import { aimAt, Blinker, breath, Drift, frame, Gaze, GAZE, pulse, Saccade, smoothDamp } from "./motion";

const DT = 1 / 30;
/** A repeatable stand-in for Math.random. */
const seeded = (seed = 1) => () => {
  seed = (seed * 1664525 + 1013904223) % 4294967296;
  return seed / 4294967296;
};
/** Run a gaze for `secs` with the pointer held at `aim`, and return every pose on the way. */
function hold(g: Gaze, aim: { yaw: number; pitch: number } | null, secs: number, from = 0) {
  const poses = [];
  for (let t = from; t < from + secs; t += DT) {
    // a real pointer that rests sends no more samples: the aim is given once
    if (t === from) g.point(aim, t);
    poses.push(g.step(DT, t));
  }
  return poses;
}

describe("smoothDamp", () => {
  it("arrives without passing the target", () => {
    let v = 0;
    let x = 0;
    let max = 0;
    for (let i = 0; i < 120; i++) {
      [x, v] = smoothDamp(x, 10, v, 0.3, DT);
      max = Math.max(max, x);
    }
    expect(x).toBeCloseTo(10, 2);
    expect(max).toBeLessThanOrEqual(10.0001);
  });
});

describe("aimAt", () => {
  it("turns a place on screen into angles that near a limit, right and down positive", () => {
    expect(aimAt(0, 0, 420)).toEqual({ yaw: 0, pitch: 0 });
    expect(aimAt(420, 0, 420).yaw).toBeCloseTo(45);
    expect(aimAt(0, 420, 420).pitch).toBeCloseTo(45);
    expect(aimAt(-100000, 0, 420).yaw).toBeGreaterThan(-90);
  });
});

describe("Gaze", () => {
  it("moves the eyes first, the head later and the chest least", () => {
    const g = new Gaze();
    const early = hold(g, { yaw: 40, pitch: 0 }, 0.2).at(-1)!;
    // after a fifth of a second the eyes are well on their way and the head has barely started
    expect(early.eye.yaw).toBeGreaterThan(early.head.yaw * 2);
    expect(early.head.yaw).toBeGreaterThan(early.chest.yaw);
    const late = hold(g, { yaw: 40, pitch: 0 }, 1.6, 0.2).at(-1)!;
    expect(late.head.yaw).toBeGreaterThan(early.head.yaw);
    expect(late.chest.yaw).toBeLessThan(late.head.yaw);
  });

  it("never turns an eye, the head or the chest past its limit, however far the pointer is", () => {
    const g = new Gaze();
    for (const p of hold(g, { yaw: -89, pitch: 80 }, 2.4)) {
      expect(Math.abs(p.eye.yaw)).toBeLessThanOrEqual(GAZE.eye.yaw + 1e-6);
      expect(Math.abs(p.eye.pitch)).toBeLessThanOrEqual(GAZE.eye.pitch + 1e-6);
      expect(Math.abs(p.head.yaw)).toBeLessThanOrEqual(GAZE.head.yaw + 1e-6);
      expect(Math.abs(p.head.pitch)).toBeLessThanOrEqual(GAZE.head.pitch + 1e-6);
      expect(Math.abs(p.chest.yaw)).toBeLessThanOrEqual(GAZE.chest.yaw + 1e-6);
    }
  });

  it("does not follow a tremble smaller than the dead zone", () => {
    const g = new Gaze();
    // settled on the aim, and not yet so long that she stops watching it
    hold(g, { yaw: 20, pitch: 0 }, 1.8);
    const before = g.step(DT, 1.8);
    let t = 1.8;
    for (let i = 0; i < 15; i++) {
      t += DT;
      g.point({ yaw: 20 + (i % 2 ? 0.6 : -0.6), pitch: 0.4 }, t);
      g.step(DT, t);
    }
    const after = g.step(DT, t);
    expect(Math.abs(after.head.yaw - before.head.yaw)).toBeLessThan(0.6);
  });

  it("holds the head still while the pointer sweeps across, and follows once it slows", () => {
    const g = new Gaze();
    hold(g, { yaw: -30, pitch: 0 }, 1.2);
    const start = g.step(DT, 1.2).head.yaw;
    // a sweep from far left to far right in a fifth of a second
    let t = 1.2;
    for (let i = 1; i <= 6; i++) {
      t += DT;
      g.point({ yaw: -30 + i * 10, pitch: 0 }, t);
      g.step(DT, t);
    }
    const swept = g.step(DT, t).head.yaw;
    expect(Math.abs(swept - start)).toBeLessThan(1.5);
    // it rests on the right: now the head follows
    const settled = hold(g, { yaw: 30, pitch: 0 }, 1.5, t + DT).at(-1)!;
    expect(settled.head.yaw).toBeGreaterThan(8);
  });

  it("comes back to rest when the pointer stops for a while, and when it leaves the window", () => {
    const g = new Gaze();
    const watching = hold(g, { yaw: 35, pitch: 10 }, 1.5).at(-1)!;
    expect(watching.head.yaw).toBeGreaterThan(8);
    const rested = hold(g, { yaw: 35, pitch: 10 }, GAZE.linger + 3, 1.5).at(-1)!;
    expect(Math.abs(rested.head.yaw)).toBeLessThan(1);
    expect(Math.abs(rested.eye.yaw)).toBeLessThan(1);

    const g2 = new Gaze();
    hold(g2, { yaw: 35, pitch: 10 }, 1);
    const left = hold(g2, null, 3, 1).at(-1)!;
    expect(Math.abs(left.head.yaw)).toBeLessThan(1);
  });

  it("looks where a state asks even with the pointer elsewhere, and ignores the pointer when tracking is off", () => {
    const g = new Gaze();
    g.focus({ yaw: -34, pitch: 7 });
    const p = hold(g, { yaw: 40, pitch: 0 }, 2).at(-1)!;
    expect(p.head.yaw).toBeLessThan(-8);

    const off = new Gaze();
    off.enabled = false;
    const q = hold(off, { yaw: 40, pitch: 0 }, 2).at(-1)!;
    expect(Math.abs(q.head.yaw)).toBeLessThan(0.01);
    expect(Math.abs(q.eye.yaw)).toBeLessThan(0.01);
  });
});

describe("Blinker", () => {
  it("blinks at uneven gaps, sometimes twice in a row, and always opens again", () => {
    const b = new Blinker(seeded(7));
    const starts: number[] = [];
    let prev = 0;
    let max = 0;
    for (let i = 0; i < 30 * 240; i++) {
      const v = b.step(DT);
      expect(v).toBeGreaterThanOrEqual(0);
      expect(v).toBeLessThanOrEqual(1);
      max = Math.max(max, v);
      if (prev === 0 && v > 0) starts.push(i * DT);
      prev = v;
    }
    expect(max).toBe(1);
    const gaps = starts.slice(1).map((s, i) => s - starts[i]);
    expect(gaps.length).toBeGreaterThan(30);
    // double blinks are the short gaps; the rest spread over seconds
    expect(gaps.some((x) => x < 0.6)).toBe(true);
    const long = gaps.filter((x) => x >= 0.6);
    expect(Math.max(...long) - Math.min(...long)).toBeGreaterThan(2);
    expect(Math.min(...long)).toBeGreaterThan(2);
  });

  it("blinks at once when asked", () => {
    const b = new Blinker(() => 0.99);
    expect(b.step(DT)).toBe(0);
    b.blink();
    expect(b.step(DT)).toBeGreaterThan(0);
  });
});

describe("breath, Drift, pulse", () => {
  it("breathes within -1 and 1, in a cycle", () => {
    const vals = Array.from({ length: 200 }, (_, i) => breath(i * 0.05));
    expect(Math.min(...vals)).toBeGreaterThanOrEqual(-1);
    expect(Math.max(...vals)).toBeLessThanOrEqual(1);
    expect(Math.max(...vals)).toBeGreaterThan(0.9);
    expect(breath(1)).toBeCloseTo(breath(1 + 4.4));
  });

  it("drifts inside its range and mostly stays put", () => {
    const d = new Drift(-1, 1, [10, 20], 1, seeded(3));
    let moved = 0;
    let prev = d.value;
    for (let i = 0; i < 30 * 120; i++) {
      const v = d.step(DT);
      expect(v).toBeGreaterThanOrEqual(-1.001);
      expect(v).toBeLessThanOrEqual(1.001);
      if (Math.abs(v - prev) > 0.002) moved += 1;
      prev = v;
    }
    expect(moved).toBeGreaterThan(0);
    expect(moved).toBeLessThan(30 * 120 * 0.5);
  });

  it("plays a nod once and a tilt that holds, then nothing", () => {
    expect(pulse("nod", -1)).toBe(0);
    expect(pulse("nod", 0.31)).toBeCloseTo(1, 1);
    expect(pulse("nod", 0.7)).toBe(0);
    expect(pulse("tilt", 1)).toBe(1);
    expect(pulse("tilt", 5)).toBe(0);
    expect(pulse("bounce", -0.1)).toBe(0);
    expect(Math.abs(pulse("bounce", 0.1))).toBeGreaterThan(0.1);
    expect(pulse("bounce", 0.7)).toBe(0);
  });

  it("generates bounded micro-saccades within a small natural angle", () => {
    const s = new Saccade(seeded(11));
    let maxYaw = 0;
    let maxPitch = 0;
    for (let i = 0; i < 30 * 20; i++) {
      const a = s.step(DT);
      maxYaw = Math.max(maxYaw, Math.abs(a.yaw));
      maxPitch = Math.max(maxPitch, Math.abs(a.pitch));
    }
    expect(maxYaw).toBeGreaterThan(0.3);
    expect(maxYaw).toBeLessThanOrEqual(1.5);
    expect(maxPitch).toBeLessThanOrEqual(0.9);
  });
});

describe("frame", () => {
  it("shows the waist up in a tall area and the chest up in a short one, with the same room above the hair", () => {
    const tall = frame(260, 1.6, 1.25, 1.05);
    const short = frame(140, 1.6, 1.25, 1.05);
    expect(tall.centerY + tall.span / 2).toBeCloseTo(1.66);
    expect(tall.centerY - tall.span / 2).toBeCloseTo(1.05);
    expect(short.centerY - short.span / 2).toBeCloseTo(1.25);
    expect(short.centerY + short.span / 2).toBeCloseTo(1.66);
  });
});
