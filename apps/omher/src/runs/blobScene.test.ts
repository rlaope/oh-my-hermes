import { describe, expect, it } from "vitest";
import type { RunNode } from "../lib/runs";
import {
  actsOf,
  ASSIST_MS,
  RUN_STRIDE,
  AURA_MIN,
  DIZZY_MS,
  FALLEN,
  GAP,
  MAX_BLOBS,
  MAX_H,
  MAX_MOTES,
  MAX_PARTICLES,
  NOTICE_BEAT,
  poseOf,
  scaleOf,
  sceneHeight,
  sceneNodes,
  seeded,
  SHOW_MIN,
  step,
  tierOf,
  TRIP_MS,
  type Scene,
  type SceneInput,
  type SceneNode,
} from "./blobScene";

const node = (id: string, state: SceneNode["state"], o: Partial<SceneNode> = {}): SceneNode => ({ id, state, attempts: state === "waiting" ? 0 : 1, falls: 0, ...o });
const input = (nodes: SceneNode[], o: Partial<SceneInput> = {}): SceneInput => ({ nodes, w: 440, free: 420, still: false, ...o });

/** Steps the scene `ms` forward in 16ms frames, calling `each` after every frame. */
function play(s: Scene | null, inp: SceneInput, ms: number, r: () => number, each?: (s: Scene) => void): Scene {
  let cur = step(s, inp, 0, r);
  for (let t = 0; t < ms; t += 16) {
    cur = step(cur, inp, 16, r);
    each?.(cur);
  }
  return cur;
}
const blob = (s: Scene, key: string) => s.blobs.find((b) => b.key === key);

describe("room", () => {
  it("shows from SHOW_MIN of free height, with the aura from AURA_MIN, and keeps GAP clear under the content", () => {
    expect(tierOf(SHOW_MIN - 1)).toBe("none");
    expect(tierOf(SHOW_MIN)).toBe("blobs");
    expect(tierOf(AURA_MIN - 1)).toBe("blobs");
    expect(tierOf(AURA_MIN)).toBe("aura");
    expect(tierOf(900, 120)).toBe("none"); // too narrow
    expect(sceneHeight(SHOW_MIN)).toBe(SHOW_MIN - GAP);
    expect(sceneHeight(2000)).toBe(MAX_H);
    expect(sceneHeight(SHOW_MIN - 1)).toBe(0);
  });

  it("has nothing and schedules nothing when there is no room", () => {
    const r = seeded(1);
    const s = play(null, input([node("a", "running")], { free: 150 }), 2000, r);
    expect(s.tier).toBe("none");
    expect(s.blobs).toEqual([]);
    expect(s.particles).toEqual([]);
    expect(s.wake).toBeNull();
  });

  it("goes away when the content grows into the room, and comes back laid out from the nodes", () => {
    const r = seeded(2);
    let s = play(null, input([node("a", "running")]), 3000, r);
    expect(s.blobs.length).toBe(1);
    s = step(s, input([node("a", "running")], { free: 120 }), 16, r);
    expect([s.tier, s.blobs.length, s.wake]).toEqual(["none", 0, null]);
    s = step(s, input([node("a", "running")]), 16, r);
    expect(s.blobs.map((b) => b.key)).toEqual(["n:a"]);
  });
});

describe("states", () => {
  it("nothing running: one idle blob at rest, and the scene waits on a timer, not on every frame", () => {
    const r = seeded(3);
    const s = step(null, input([node("a", "waiting"), node("b", "waiting")]), 0, r);
    expect(actsOf(s)).toBe("rest:idle");
    expect(s.wake).toBeGreaterThan(0);
    expect(s.aura).toBe(0);
  });

  it("nothing running in a finished plan: the last two finished nodes rest", () => {
    const r = seeded(4);
    const s = step(null, input([node("a", "done", { ended: 1 }), node("b", "done", { ended: 3 }), node("c", "done", { ended: 2 })]), 0, r);
    expect(s.blobs.map((b) => `${b.act}:${b.key}`)).toEqual(["rest:n:b", "rest:n:c"]);
  });

  it("idle blobs yawn and look around now and then, and are still in between", () => {
    const r = seeded(5);
    const seen = new Set<string>();
    let still = 0;
    play(null, input([node("a", "waiting")]), 60_000, r, (s) => {
      seen.add(s.blobs[0].act);
      if (s.wake !== 0) still++;
    });
    expect(seen.has("yawn") || seen.has("look")).toBe(true);
    // most of the minute nothing moves
    expect(still).toBeGreaterThan(60_000 / 16 / 2);
  });

  it("a running node: its blob wanders with hops (it lifts off the ground and squashes)", () => {
    const r = seeded(6);
    const xs: number[] = [];
    const lifts: number[] = [];
    const sy: number[] = [];
    const s = play(null, input([node("a", "running")]), 8000, r, (s) => {
      const b = blob(s, "n:a")!;
      xs.push(b.x);
      const p = poseOf(b);
      lifts.push(p.lift);
      sy.push(p.sy);
    });
    expect(Math.max(...xs) - Math.min(...xs)).toBeGreaterThan(20);
    expect(Math.max(...lifts)).toBeGreaterThan(2);
    expect(Math.min(...sy)).toBeLessThan(0.9);
    expect(s.wake).toBe(0);
  });

  it("the idle blob wakes up for the first node that runs", () => {
    const r = seeded(7);
    let s = play(null, input([node("a", "waiting")]), 500, r);
    expect(actsOf(s)).toBe("rest:idle");
    s = step(s, input([node("a", "running")]), 16, r);
    expect(s.blobs.map((b) => b.key)).toEqual(["n:a"]);
    expect(s.blobs[0].act).toBe("walk");
  });

  it("a node that fails trips, falls with dust, and lies there", () => {
    const r = seeded(8);
    // a room without the aura, so nothing but the fall moves
    const room = { free: 300 };
    let s = play(null, input([node("a", "running")], room), 2000, r);
    const failed = input([node("a", "failed", { falls: 1 })], room);
    s = step(s, failed, 16, r);
    expect(blob(s, "n:a")!.act).toBe("trip");
    let dust = 0;
    s = play(s, failed, TRIP_MS + 100, r, (x) => (dust = Math.max(dust, x.particles.filter((p) => p.kind === "dust").length)));
    expect(dust).toBeGreaterThanOrEqual(4);
    const b = blob(s, "n:a")!;
    expect(b.act).toBe("down");
    // flat on its face: a quarter turn, thin and long, X eyes for a beat
    expect(Math.abs(poseOf(b).rot)).toBeCloseTo(FALLEN, 2);
    expect(poseOf(b).sx).toBeLessThan(0.7);
    expect(poseOf(b).eyes).toBe("x");
    // once the dust has settled, the rest of the beat is a timer, not frames
    s = play(s, failed, 800, r);
    expect(s.particles).toEqual([]);
    expect(s.wake).toBeGreaterThan(0);
    s = play(s, failed, DIZZY_MS, r);
    expect(poseOf(blob(s, "n:a")!)).toMatchObject({ eyes: "squeeze", mark: "sweat" });
    expect(s.wake).toBeNull();
  });

  it("a dag retry (attempt 1 settles as retry, attempt 2 opens, the node stays running): it falls, then a helper comes and helps it up", () => {
    const r = seeded(9);
    let s = play(null, input([node("a", "running")]), 1500, r);
    const retried = input([node("a", "running", { attempts: 2, falls: 1 })]);
    s = step(s, retried, 16, r);
    expect(blob(s, "n:a")!.act).toBe("trip");
    const acts = new Set<string>();
    s = play(s, retried, 14_000, r, (x) => {
      for (const b of x.blobs) acts.add(`${b.key}:${b.act}`);
    });
    // nobody else is on screen: a helper comes in for the retry, lifts, and goes
    expect(acts.has("h:a:assist")).toBe(true);
    expect(acts.has("h:a:push")).toBe(true);
    expect(acts.has("n:a:rise")).toBe(true);
    expect(acts.has("h:a:leave")).toBe(true);
    expect(s.blobs.map((b) => b.key)).toEqual(["n:a"]);
    expect(["walk", "pause"]).toContain(s.blobs[0].act);
  });

  it("another blob on screen is the helper, and it pauses before it reacts", () => {
    const r = seeded(10);
    let s = play(null, input([node("a", "running"), node("b", "running")]), 1500, r);
    const failed = input([node("a", "failed", { falls: 1 }), node("b", "running")]);
    s = play(s, failed, TRIP_MS + 300, r);
    expect(blob(s, "n:a")!.act).toBe("down");
    // the node runs again
    const again = input([node("a", "running", { attempts: 2, falls: 1 }), node("b", "running")]);
    s = step(s, again, 16, r);
    const helper = blob(s, "n:b")!;
    expect(helper.act).toBe("notice");
    expect(helper.aid).toBe("n:a");
    // the beat: it stands and looks, no "!" yet
    expect(poseOf(helper).mark).toBe("none");
    s = play(s, again, NOTICE_BEAT + 60, r);
    expect(poseOf(blob(s, "n:b")!).mark).toBe("alert");
    const seen = new Set<string>();
    s = play(s, again, 8000, r, (x) => x.blobs.forEach((b) => seen.add(`${b.key}:${b.act}`)));
    expect(seen.has("n:b:assist") && seen.has("n:b:push") && seen.has("n:a:rise")).toBe(true);
    expect(s.blobs.some((b) => b.key.startsWith("h:"))).toBe(false);
  });

  it("a repair node for a failed one: the repair's own blob comes and helps it up", () => {
    const r = seeded(11);
    let s = play(null, input([node("a", "failed", { falls: 1 })]), 500, r);
    expect(actsOf(s)).toBe("down:n:a");
    const repairing = input([node("a", "failed", { falls: 1 }), node("fix", "running", { repairOf: "a" })]);
    const seen = new Set<string>();
    s = play(s, repairing, 12_000, r, (x) => x.blobs.forEach((b) => seen.add(`${b.key}:${b.act}`)));
    expect(seen.has("n:fix:push")).toBe(true);
    expect(seen.has("n:a:rise")).toBe(true);
    expect(seen.has("h:a:assist")).toBe(false);
  });

  it("a node that finishes blushes and hops, then rests", () => {
    const r = seeded(12);
    let s = play(null, input([node("a", "running")]), 1500, r);
    s = step(s, input([node("a", "done", { ended: 5 })]), 16, r);
    expect(blob(s, "n:a")!.act).toBe("blush");
    let cheeks = 0;
    let lift = 0;
    let hearts = 0;
    s = play(s, input([node("a", "done", { ended: 5 })]), 3000, r, (x) => {
      const p = poseOf(blob(x, "n:a")!);
      cheeks = Math.max(cheeks, p.cheeks);
      lift = Math.max(lift, p.lift);
      hearts = Math.max(hearts, x.particles.filter((q) => q.kind === "heart").length);
    });
    expect(cheeks).toBe(1);
    expect(lift).toBeGreaterThan(6);
    expect(hearts).toBe(1);
    expect(blob(s, "n:a")!.act).toBe("rest");
  });

  it("parked sits; cancelled walks away and is gone", () => {
    const r = seeded(13);
    let s = play(null, input([node("a", "running"), node("b", "running")]), 1000, r);
    s = step(s, input([node("a", "parked"), node("b", "cancelled")]), 16, r);
    expect(blob(s, "n:a")!.act).toBe("sit");
    expect(blob(s, "n:b")!.act).toBe("leave");
    s = play(s, input([node("a", "parked"), node("b", "cancelled")]), 6000, r);
    expect(blob(s, "n:b")).toBeUndefined();
  });

  it("the aura follows the running nodes (0.4 for one, full from four), only when the room is large", () => {
    const r = seeded(14);
    const many = (n: number) => Array.from({ length: n }, (_, i) => node(`n${i}`, "running"));
    expect(play(null, input(many(1)), 100, r).auraGoal).toBeCloseTo(0.4);
    expect(play(null, input(many(3)), 100, r).auraGoal).toBeCloseTo(0.8);
    expect(play(null, input(many(9)), 100, r).auraGoal).toBe(1);
    expect(play(null, input(many(3), { free: AURA_MIN - 1 }), 100, r).auraGoal).toBe(0);
    let motes = 0;
    play(null, input(many(3), { free: AURA_MIN - 1 }), 5000, r, (s) => (motes += s.particles.filter((p) => p.kind === "mote").length));
    expect(motes).toBe(0);
    expect(play(null, input([node("a", "waiting")]), 100, r).auraGoal).toBe(0);
  });
});

describe("size and timing", () => {
  it("blobs are 28-32px near the threshold and grow to 42-48px in a large room", () => {
    const r = seeded(18);
    const nodes = [node("a", "running"), node("b", "running"), node("c", "done", { ended: 1 })];
    const small = step(null, input(nodes, { free: SHOW_MIN + 5 }), 0, r);
    const large = step(null, input(nodes, { free: 700 }), 0, r);
    for (const b of small.blobs) expect(b.size).toBeGreaterThanOrEqual(28), expect(b.size).toBeLessThanOrEqual(32.5);
    for (const b of large.blobs) expect(b.size).toBeGreaterThanOrEqual(42), expect(b.size).toBeLessThanOrEqual(48);
    expect(scaleOf(SHOW_MIN)).toBe(1);
    expect(scaleOf(2000)).toBe(1.5);
  });

  it("a helper runs to the fallen one in about ASSIST_MS, however far away it was", () => {
    for (const w of [320, 560]) {
      const r = seeded(19);
      // two running nodes at the two ends of the room
      let s = play(null, input([node("a", "running"), node("b", "running")], { w }), 200, r);
      s.blobs[0].x = 60;
      s.blobs[0].goal = 60;
      s.blobs[1].x = w - 60;
      s.blobs[1].goal = w - 60;
      s = play(s, input([node("a", "failed", { falls: 1 }), node("b", "running")], { w }), TRIP_MS + 50, r);
      const again = input([node("a", "running", { attempts: 2, falls: 1 }), node("b", "running")], { w });
      let start = -1;
      let arrive = -1;
      let t = 0;
      s = play(s, again, 6000, r, (x) => {
        t += 16;
        const h = x.blobs.find((b) => b.aid === "n:a" && b.key !== "n:a");
        if (h?.act === "assist" && start < 0) start = t;
        if (h?.act === "push" && arrive < 0) arrive = t;
      });
      expect(start, `w ${w}`).toBeGreaterThan(0);
      expect(arrive - start, `w ${w}`).toBeLessThanOrEqual(ASSIST_MS + 400);
    }
  });

  it("a helper runs, never leaps: its stride stays under RUN_STRIDE body widths, and across a very wide room with small blobs it takes at most about 2.2s", () => {
    const w = 560;
    const r = seeded(21);
    const room = { w, free: SHOW_MIN + 10 }; // the smallest blobs, the widest panel
    let s = play(null, input([node("a", "running"), node("b", "running")], room), 200, r);
    s.blobs[0].x = s.blobs[0].goal = 70;
    s.blobs[1].x = s.blobs[1].goal = w - 70;
    s = play(s, input([node("a", "failed", { falls: 1 }), node("b", "running")], room), TRIP_MS + 50, r);
    const again = input([node("a", "running", { attempts: 2, falls: 1 }), node("b", "running")], room);
    let start = -1;
    let arrive = -1;
    let stride = 0;
    let t = 0;
    play(s, again, 6000, r, (x) => {
      t += 16;
      const h = x.blobs.find((b) => b.aid === "n:a" && b.key !== "n:a");
      if (h?.act === "assist") {
        if (start < 0) start = t;
        stride = Math.max(stride, h.stride / h.size);
      }
      if (h?.act === "push" && arrive < 0) arrive = t;
    });
    expect(stride).toBeLessThanOrEqual(RUN_STRIDE + 1e-9);
    expect(arrive - start).toBeLessThanOrEqual(2300);
  });
});

describe("colours", () => {
  const tints = (s: Scene) => s.blobs.filter((b) => b.act !== "leave").map((b) => b.tint);
  it("two and four blobs on screen together all wear different colours, laid out or arriving", () => {
    for (const n of [2, 4]) {
      const nodes = Array.from({ length: n }, (_, i) => node(`p${i}`, "running"));
      const r = seeded(20 + n);
      // laid out at once
      expect(new Set(tints(step(null, input(nodes), 0, r))).size).toBe(n);
      // arriving one by one
      let s = play(null, input([node("x", "waiting")]), 100, r);
      for (let i = 1; i <= n; i++) s = play(s, input(nodes.slice(0, i)), 1200, r);
      s = play(s, input(nodes), 4000, r);
      expect(new Set(tints(s)).size, `${n} arriving`).toBe(n);
    }
  });
  it("the same inputs give the same colours, and a blob keeps its colour through a fall and a help", () => {
    const run = () => {
      const r = seeded(30);
      let s = play(null, input([node("a", "running"), node("b", "running"), node("c", "running")]), 1000, r);
      const before = Object.fromEntries(s.blobs.map((b) => [b.key, b.tint]));
      s = play(s, input([node("a", "failed", { falls: 1 }), node("b", "running"), node("c", "running")]), 1500, r);
      s = play(s, input([node("a", "running", { attempts: 2, falls: 1 }), node("b", "running"), node("c", "running")]), 6000, r);
      return { before, after: Object.fromEntries(s.blobs.map((b) => [b.key, b.tint])) };
    };
    const one = run();
    expect(run()).toEqual(one);
    expect(one.after).toEqual(one.before);
  });
});

describe("caps", () => {
  it("never more than MAX_BLOBS blobs, MAX_MOTES motes or MAX_PARTICLES particles", () => {
    const r = seeded(15);
    const nodes = Array.from({ length: 20 }, (_, i) => node(`n${i}`, "running"));
    let blobs = 0;
    let motes = 0;
    let parts = 0;
    let s = play(null, input(nodes), 20_000, r, (x) => {
      blobs = Math.max(blobs, x.blobs.length);
      motes = Math.max(motes, x.particles.filter((p) => p.kind === "mote").length);
      parts = Math.max(parts, x.particles.length);
    });
    // then a dozen of them finish and fail at once
    const later = nodes.map((n, i) => (i % 2 ? { ...n, state: "done" as const, ended: i } : { ...n, state: "failed" as const, falls: 1 }));
    s = play(s, input(later), 10_000, r, (x) => {
      blobs = Math.max(blobs, x.blobs.length);
      parts = Math.max(parts, x.particles.length);
    });
    expect(blobs).toBeLessThanOrEqual(MAX_BLOBS);
    expect(motes).toBeLessThanOrEqual(MAX_MOTES);
    expect(parts).toBeLessThanOrEqual(MAX_PARTICLES);
    expect(s.blobs.length).toBeLessThanOrEqual(MAX_BLOBS);
  });
});

describe("determinism", () => {
  const script = (seed: number) => {
    const r = seeded(seed);
    let s = play(null, input([node("a", "running"), node("b", "running")]), 2000, r);
    s = play(s, input([node("a", "running", { attempts: 2, falls: 1 }), node("b", "running")]), 4000, r);
    s = play(s, input([node("a", "done", { ended: 2 }), node("b", "running")]), 3000, r);
    return s;
  };
  it("the same seed and steps give the same scene", () => {
    expect(script(42)).toEqual(script(42));
  });
  it("another seed gives another scene", () => {
    expect(script(42)).not.toEqual(script(43));
  });
});

describe("reduced motion", () => {
  const nodes = [node("a", "running"), node("b", "failed", { falls: 1 }), node("c", "done", { ended: 1 }), node("d", "parked")];
  it("a still scene: state by pose, no particles, no aura motion, nothing scheduled", () => {
    const r = seeded(16);
    const s = step(null, input(nodes, { still: true }), 0, r);
    expect(s.wake).toBeNull();
    expect(s.particles).toEqual([]);
    const pose = (k: string) => poseOf(blob(s, k)!, true);
    expect(pose("n:a")).toMatchObject({ lift: 0, rot: 0, eyes: "open" });
    expect(Math.abs(pose("n:b").rot)).toBeCloseTo(FALLEN, 2);
    expect(pose("n:c").eyes).toBe("happy");
    expect(pose("n:d").eyes).toBe("sleepy");
  });
  it("time does not move it, and a change of state redraws it from the state alone", () => {
    const r = seeded(17);
    const a = step(null, input(nodes, { still: true }), 0, r);
    const b = step(a, input(nodes, { still: true }), 5000, r);
    expect(b.blobs).toEqual(a.blobs);
    const c = step(b, input([node("a", "done", { ended: 3 }), ...nodes.slice(1)], { still: true }), 16, r);
    expect(c.blobs.some((x) => x.act === "blush" || x.act === "trip")).toBe(false);
    expect(c.wake).toBeNull();
  });
});

describe("sceneNodes", () => {
  it("counts the attempts that settled without being accepted", () => {
    const n = (attempts: RunNode["attempts"]): RunNode => ({ id: "x", label: "x", deps: [], layer: 0, state: "running", attempts });
    expect(sceneNodes([n([{ n: 1, outcome: "retry" }, { n: 2, outcome: "open" }])])[0]).toMatchObject({ attempts: 2, falls: 1 });
    expect(sceneNodes([n([{ n: 1, outcome: "accepted" }])])[0]).toMatchObject({ attempts: 1, falls: 0 });
    expect(sceneNodes([n([{ n: 1, outcome: "failed" }, { n: 2, outcome: "failed" }])])[0].falls).toBe(2);
  });
});
