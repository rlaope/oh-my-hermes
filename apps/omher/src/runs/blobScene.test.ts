import { describe, expect, it } from "vitest";
import type { RunAttempt, RunNode } from "../lib/runs";
import {
  actsOf,
  ASSIST_MS,
  BURST,
  CHEER_MS,
  LOOK_SAD_MS,
  MAX_LIGHTS,
  LIGHT_AT,
  LIGHT_RISE,
  LIGHT_FADE,
  AURA_REST,
  AURA_FAIL,
  SWELL_UP,
  SWELL_DOWN,
  REST_GAP,
  auraShown,
  lightHome,
  moodOf,
  settledOf,
  NOTICE_MS,
  RUN_STRIDE,
  AURA_MIN,
  DIZZY_MS,
  DOWN_MAX,
  FALL_OUTCOMES,
  HYST,
  MAX_DT,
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
    // then it lies until DOWN_MAX on a timer, no frames
    expect(s.wake).toBeGreaterThan(0);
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
    let s = play(null, input([node("a", "running"), node("b", "running")]), 1500, r);
    s = step(s, input([node("a", "done", { ended: 5 }), node("b", "running")]), 16, r);
    expect(blob(s, "n:a")!.act).toBe("blush");
    let cheeks = 0;
    let lift = 0;
    let hearts = 0;
    s = play(s, input([node("a", "done", { ended: 5 }), node("b", "running")]), 3000, r, (x) => {
      const p = poseOf(blob(x, "n:a")!);
      cheeks = Math.max(cheeks, p.cheeks);
      lift = Math.max(lift, p.lift);
      hearts = Math.max(hearts, x.particles.filter((q) => q.kind === "heart").length);
    });
    expect(cheeks).toBe(1);
    expect(lift).toBeGreaterThan(6);
    expect(hearts).toBe(1);
    s = play(s, input([node("a", "done", { ended: 5 }), node("b", "running")]), 4000, r);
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

/** Steps until `until` holds (or `ms` passes); returns the scene and the ms it took (-1: never). */
function playUntil(s: Scene, inp: SceneInput, ms: number, r: () => number, until: (s: Scene) => boolean): [Scene, number] {
  for (let t = 0; t < ms; t += 16) {
    s = step(s, inp, 16, r);
    if (until(s)) return [s, t + 16];
  }
  return [s, -1];
}
/** The longest a fallen blob can lie: DOWN_MAX, or, when a helper set off just before it, that help to the lift
 *  (the notice, a run of at most about 2.3s, the push before the lift). */
const DOWN_BOUND = DOWN_MAX + NOTICE_MS + 2300 + 400;
/** A blob's longest unbroken stretch lying down, ms, over a run of the scene. */
function longestDown(s: Scene, inputs: (t: number) => SceneInput, ms: number, r: () => number): number {
  const since = new Map<string, number>();
  let worst = 0;
  for (let t = 0; t < ms; t += 16) {
    s = step(s, inputs(t), 16, r);
    const down = new Set(s.blobs.filter((b) => b.act === "down").map((b) => b.key));
    for (const k of down) if (!since.has(k)) since.set(k, t);
    for (const [k, t0] of since) {
      if (!down.has(k)) since.delete(k);
      else worst = Math.max(worst, t - t0);
    }
  }
  return worst;
}

describe("no blob lies there for good", () => {
  const fell = (nodes: SceneNode[], r: () => number) => {
    let s = play(null, input([node("a", "running"), ...nodes.slice(1)]), 1000, r);
    s = play(s, input(nodes), TRIP_MS + 100, r);
    expect(blob(s, "n:a")!.act).toBe("down");
    return s;
  };

  it("a fall then its node cancelled: it gets up and goes, and nothing is scheduled after", () => {
    const r = seeded(40);
    let s = fell([node("a", "failed", { falls: 1 })], r);
    const cancelled = input([node("a", "cancelled", { falls: 1 })]);
    const seen = new Set<string>();
    [s] = playUntil(s, cancelled, 8000, r, (x) => (x.blobs.forEach((b) => seen.add(`${b.key}:${b.act}`)), !blob(x, "n:a")));
    expect(seen.has("n:a:rise") && seen.has("n:a:leave")).toBe(true);
    expect(blob(s, "n:a")).toBeUndefined();
    s = play(s, cancelled, 8000, r);
    expect(s.wake).not.toBe(0);
  });

  it("a fall then its node sent back to wait with no rerun: it gets up by itself by DOWN_MAX and stands waiting", () => {
    const r = seeded(41);
    let s = fell([node("a", "running", { attempts: 1, falls: 1 })].map((n) => ({ ...n, state: "waiting" as const })), r);
    const waiting = input([node("a", "waiting", { attempts: 1, falls: 1 })]);
    let took: number;
    [s, took] = playUntil(s, waiting, DOWN_MAX + 2000, r, (x) => blob(x, "n:a")!.act === "rise");
    expect(took).toBeGreaterThan(0);
    s = play(s, waiting, 2000, r);
    expect(blob(s, "n:a")!.act).toBe("pause");
    expect(s.wake).toBeNull();
    // and when it does run again, it walks
    s = play(s, input([node("a", "running", { attempts: 2, falls: 1 })]), 3000, r);
    expect(["walk", "pause"]).toContain(blob(s, "n:a")!.act);
  });

  it("a node failed for good: down, up by itself after DOWN_MAX, then it sits sadly and nothing moves", () => {
    const r = seeded(42);
    let s = fell([node("a", "failed", { falls: 1 })], r);
    s = play(s, input([node("a", "failed", { falls: 1 })]), DOWN_MAX + 1500, r);
    const b = blob(s, "n:a")!;
    expect(b.act).toBe("mope");
    expect(poseOf(b)).toMatchObject({ eyes: "sad" });
    expect(poseOf(b).sy).toBeLessThan(0.85);
    expect(s.wake).toBeNull();
    // seen failed on first sight (laid out): the same way out
    let t = step(null, input([node("z", "failed", { falls: 1 })], { free: 300 }), 0, r);
    expect(t.wake).toBeGreaterThan(0);
    t = play(t, input([node("z", "failed", { falls: 1 })], { free: 300 }), DOWN_MAX + 1500, r);
    expect(blob(t, "n:z")!.act).toBe("mope");
  });

  it("a helper that lets go (its own node fell on the way) leaves the fallen one a way out", () => {
    const r = seeded(43);
    let s = fell([node("a", "failed", { falls: 1 }), node("b", "running")], r);
    const again = input([node("a", "running", { attempts: 2, falls: 1 }), node("b", "running")]);
    [s] = playUntil(s, again, 3000, r, (x) => blob(x, "n:b")?.act === "assist");
    // the helper's node fails mid-run
    const both = input([node("a", "running", { attempts: 2, falls: 1 }), node("b", "failed", { falls: 1 })]);
    s = play(s, both, 200, r);
    expect(blob(s, "n:a")!.aid).not.toBe("n:b");
    const worst = longestDown(s, () => both, 20_000, r);
    expect(worst).toBeLessThanOrEqual(DOWN_BOUND);
  });

  it("whatever the nodes do, no blob lies down longer than DOWN_MAX, or the help already on its way", () => {
    for (const seed of [1, 2, 3, 4, 5]) {
      const r = seeded(100 + seed);
      const pick = seeded(200 + seed);
      const states: SceneNode["state"][] = ["running", "running", "failed", "done", "waiting", "parked", "cancelled", "blocked"];
      const nodes = ["a", "b", "c"].map((id) => node(id, "running"));
      let next = 0;
      const inputs = (t: number) => {
        if (t >= next) {
          next = t + 1500 + pick() * 4000;
          const n = nodes[Math.floor(pick() * nodes.length)];
          const st = states[Math.floor(pick() * states.length)];
          n.state = st;
          if (st === "failed" || st === "blocked" || (st === "waiting" && pick() < 0.5)) n.falls += 1;
          if (st === "running") n.attempts += 1;
        }
        return input(nodes.map((n) => ({ ...n })));
      };
      const s = step(null, inputs(0), 0, r);
      expect(longestDown(s, inputs, 90_000, r), `seed ${seed}`).toBeLessThanOrEqual(DOWN_BOUND);
    }
  });
});

describe("real outcomes", () => {
  const rn = (state: RunNode["state"], attempts: RunAttempt[]): RunNode => ({ id: "p", label: "p", deps: [], layer: 0, state, attempts });
  it("the falls are the outcomes the run adapters turn into a failed, blocked or retried node, and nothing else", () => {
    for (const o of ["retry", "failed", "blocked", "error", "timeout", "stalled", "no result"]) expect(FALL_OUTCOMES.has(o), o).toBe(true);
    for (const o of ["parked", "cancelled", "interrupted", "stopped", "accepted", "completed", "open", "running"]) expect(FALL_OUTCOMES.has(o), o).toBe(false);
  });
  it("a dag node going from running to parked sits; it never trips", () => {
    const r = seeded(44);
    const running = sceneNodes([rn("running", [{ n: 1, outcome: "open" }])]);
    const parked = sceneNodes([rn("parked", [{ n: 1, outcome: "parked" }])]);
    expect(parked[0].falls).toBe(0);
    let s = play(null, input(running), 1500, r);
    let tripped = false;
    s = play(s, input(parked), 10_000, r, (x) => (tripped ||= x.blobs.some((b) => b.act === "trip" || b.act === "down")));
    expect(tripped).toBe(false);
    expect(blob(s, "n:p")!.act).toBe("sit");
  });
});

describe("robustness", () => {
  it("a time jump moves the scene by at most MAX_DT and leaves nothing broken", () => {
    const r = seeded(45);
    let s = play(null, input([node("a", "running"), node("b", "failed", { falls: 1 })]), 1000, r);
    const t0 = s.t;
    s = step(s, input([node("a", "running"), node("b", "failed", { falls: 1 })]), 1e12, r);
    expect(s.t - t0).toBe(MAX_DT);
    for (const b of s.blobs) {
      expect(Number.isFinite(b.x) && Number.isFinite(b.size)).toBe(true);
      expect(b.x).toBeGreaterThan(-3 * b.size);
      expect(b.x).toBeLessThan(440 + 3 * b.size);
    }
    for (const p of s.particles) expect(Number.isFinite(p.x) && Number.isFinite(p.y)).toBe(true);
    // a negative or broken dt moves nothing
    const u = step(s, input([node("a", "running"), node("b", "failed", { falls: 1 })]), Number.NaN, r);
    expect(u.t).toBe(s.t);
  });

  it("a node that disappears from the run: its blob goes, a fallen one getting up first", () => {
    const r = seeded(46);
    let s = play(null, input([node("a", "running"), node("b", "running")]), 1000, r);
    s = play(s, input([node("a", "failed", { falls: 1 }), node("b", "running")]), TRIP_MS + 100, r);
    const seen = new Set<string>();
    [s] = playUntil(s, input([node("b", "running")]), 8000, r, (x) => (x.blobs.forEach((b) => seen.add(`${b.key}:${b.act}`)), !blob(x, "n:a")));
    expect(seen.has("n:a:rise")).toBe(true);
    expect(blob(s, "n:a")).toBeUndefined();
  });

  it("a room hovering about a threshold does not flicker the scene or the aura", () => {
    for (const [lo, hi] of [
      [195, 204],
      [335, 344],
    ]) {
      const r = seeded(47);
      let s = step(null, input([node("a", "running")], { free: hi }), 0, r);
      let flips = 0;
      let last = s.tier;
      for (let i = 0; i < 300; i++) {
        const free = lo + ((i * 7) % (hi - lo + 1));
        s = step(s, input([node("a", "running")], { free }), 16, r);
        if (s.tier !== last) flips++;
        last = s.tier;
      }
      expect(flips, `${lo}-${hi}`).toBeLessThanOrEqual(1);
      expect(HYST).toBeGreaterThan(hi - lo - 1);
    }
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
    // six running nodes cancelled at once: they leave, and nothing new comes in until they are out
    const six = Array.from({ length: 6 }, (_, i) => node(`c${i}`, "running"));
    let t = play(null, input(six), 3000, r);
    t = play(t, input(six.map((n) => ({ ...n, state: "cancelled" as const }))), 10_000, r, (x) => (blobs = Math.max(blobs, x.blobs.length)));
    // and six that fall with nobody free: no helper squeezes in past the cap
    let u = play(null, input(six), 3000, r);
    u = play(u, input(six.map((n) => ({ ...n, state: "failed" as const, falls: 1 }))), 2000, r, (x) => (blobs = Math.max(blobs, x.blobs.length)));
    play(u, input(six.map((n) => ({ ...n, attempts: 2, falls: 1 }))), 15_000, r, (x) => (blobs = Math.max(blobs, x.blobs.length)));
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

describe("the plan's end", () => {
  const two = (a: SceneNode["state"], b: SceneNode["state"], o: Partial<SceneNode> = {}) => [node("a", a, { ended: 1, ...o }), node("b", b, { ended: 2 })];

  it("settledOf: done, failed (not repaired), or not settled", () => {
    expect(settledOf(two("done", "done"))).toBe("done");
    expect(settledOf(two("failed", "done"))).toBe("failed");
    expect(settledOf([node("a", "failed"), node("fix", "done", { repairOf: "a" })])).toBe("done");
    expect(settledOf(two("running", "done"))).toBeNull();
    expect(settledOf(two("parked", "done"))).toBeNull();
    expect(settledOf([])).toBeNull();
  });

  it("all done, seen happening: the blobs gather, hop once together, one burst of motes, then rest; once", () => {
    const r = seeded(55);
    let s = play(null, input(two("running", "running")), 2000, r);
    s = play(s, input(two("done", "running")), 3500, r);
    const acts = new Set<string>();
    let bursts = 0;
    let motes = s.particles.filter((p) => p.kind === "mote").length;
    s = play(s, input(two("done", "done")), 12_000, r, (sc) => {
      sc.blobs.forEach((b) => acts.add(b.act));
      const now = sc.particles.filter((p) => p.kind === "mote").length;
      if (now - motes >= BURST / 2) bursts++;
      motes = now;
    });
    expect(acts.has("gather") && acts.has("cheer")).toBe(true);
    expect(bursts).toBe(1);
    expect(s.ending).toBeNull();
    // it does not play again while the plan stays done
    let again = false;
    let frames = 0;
    let steps = 0;
    s = play(s, input(two("done", "done")), 20_000, r, (sc) => {
      again ||= !!sc.ending || sc.blobs.some((b) => b.act === "cheer");
      steps++;
      if (sc.wake === 0) frames++;
    });
    expect(again).toBe(false);
    // and afterwards it is calm: frames only for an occasional gesture or sway
    expect(frames / steps).toBeLessThan(0.35);
  });

  it("a finished plan opened (not seen finishing) plays nothing", () => {
    const r = seeded(56);
    let played = false;
    play(null, input(two("done", "done")), 15_000, r, (sc) => (played ||= !!sc.ending || sc.blobs.some((b) => b.act === "cheer" || b.act === "gather")));
    expect(played).toBe(false);
  });

  it("settled with a failure: the others turn and look at the one that fell for a moment, nothing more", () => {
    const r = seeded(57);
    let s = play(null, input([node("a", "running"), node("b", "running")]), 2000, r);
    s = play(s, input([node("a", "running"), node("b", "done", { ended: 2 })]), 3500, r);
    let looked = 0;
    let cheered = false;
    s = play(s, input([node("a", "failed", { falls: 1, ended: 3 }), node("b", "done", { ended: 2 })]), 6000, r, (sc) => {
      const b = blob(sc, "n:b");
      if (b && b.gazeKey === "n:a" && b.gazeFor > 0) looked = Math.max(looked, b.gazeLen);
      cheered ||= sc.blobs.some((x) => x.act === "cheer" || x.act === "gather");
    });
    expect(looked).toBe(LOOK_SAD_MS);
    expect(cheered).toBe(false);
    expect(s.ending).toBeNull();
  });

  it("each settle plays once: settle, run again, settle again", () => {
    const r = seeded(58);
    let s = play(null, input(two("running", "running")), 2000, r);
    let starts = 0;
    let was = false;
    const count = (sc: Scene) => {
      if (sc.ending && !was) starts++;
      was = !!sc.ending;
    };
    s = play(s, input(two("done", "done")), 12_000, r, count);
    s = play(s, input([node("a", "running", { attempts: 2 }), node("b", "done", { ended: 2 })]), 3000, r, count);
    s = play(s, input([node("a", "done", { attempts: 2, ended: 9 }), node("b", "done", { ended: 2 })]), 12_000, r, count);
    expect(starts).toBe(2);
  });

  it("reduced motion: no ending, no burst, no swell; the lights shown still, the aura at its resting level", () => {
    const r = seeded(59);
    let s = step(null, input(two("running", "running"), { still: true }), 0, r);
    s = step(s, input(two("done", "done"), { still: true }), 16, r);
    expect(s.ending).toBeNull();
    expect(s.particles).toEqual([]);
    expect(s.swell).toBe(-1);
    expect(s.aura).toBeCloseTo(AURA_REST);
    expect(s.lights.length).toBe(2);
    for (const l of s.lights) expect(l.rise).toBe(LIGHT_RISE);
    expect(s.wake).toBeNull();
  });
});


describe("lights", () => {
  const plan = (done: number, total: number) =>
    Array.from({ length: total }, (_, i) => (i < done ? node(`l${i}`, "done", { ended: i + 1 }) : node(`l${i}`, "waiting")));
  const lit = (s: Scene) => s.lights.filter((l) => l.fade < 0);

  it("one per done node, from the node data alone: 0, some and all, resting at once on first sight", () => {
    for (const [done, total] of [
      [0, 5],
      [3, 5],
      [5, 5],
    ]) {
      const r = seeded(80);
      const s = step(null, input(plan(done, total)), 0, r);
      expect(lit(s).length, `${done}/${total}`).toBe(done);
      for (const l of s.lights) expect(l.rise).toBe(LIGHT_RISE);
      // the same, still
      expect(step(null, input(plan(done, total), { still: true }), 0, r).lights.length).toBe(done);
    }
  });

  it("rest in the upper room, spread out, from the node id: the same node rests in the same place", () => {
    const r = seeded(81);
    const s = step(null, input(plan(8, 8)), 0, r);
    const homes = s.lights.map((l) => lightHome(l, s));
    for (const h of homes) {
      expect(h.y).toBeGreaterThanOrEqual(s.h * 0.08 - 0.01);
      expect(h.y).toBeLessThanOrEqual(s.h * 0.62 + 0.01);
    }
    let least = Infinity;
    for (let i = 0; i < homes.length; i++) for (let j = i + 1; j < homes.length; j++) least = Math.min(least, Math.hypot(homes[i].x - homes[j].x, homes[i].y - homes[j].y));
    expect(least).toBeGreaterThanOrEqual(20);
    const again = step(null, input(plan(8, 8)), 0, seeded(999));
    expect(again.lights.map((l) => [l.u, l.v])).toEqual(s.lights.map((l) => [l.u, l.v]));
  });

  it("a node seen finishing sends its light up from its blob after the blush; it slows and rests", () => {
    const r = seeded(82);
    let s = play(null, input([node("a", "running"), node("b", "running")]), 1500, r);
    const finished = input([node("a", "done", { ended: 5 }), node("b", "running")]);
    s = step(s, finished, 16, r);
    let first = -1;
    let t = 16;
    let startY = 0;
    s = play(s, finished, 1600 + LIGHT_RISE, r, (sc) => {
      t += 16;
      const l = sc.lights.find((q) => q.node === "a");
      if (l && first < 0) {
        first = t;
        startY = l.fromY;
        expect(l.rise).toBeLessThan(LIGHT_RISE);
      }
    });
    expect(first).toBeGreaterThanOrEqual(LIGHT_AT);
    const l = s.lights.find((q) => q.node === "a")!;
    expect(l.rise).toBe(LIGHT_RISE);
    // from the blob up into the room
    expect(lightHome(l, s).y).toBeLessThan(startY);
  });

  it("capped at MAX_LIGHTS: past it no more appear", () => {
    const r = seeded(83);
    const s = step(null, input(plan(40, 40)), 0, r);
    expect(lit(s).length).toBe(MAX_LIGHTS);
  });

  it("a node that runs again fades its light; another plan's nodes clear them", () => {
    const r = seeded(84);
    let s = play(null, input(plan(3, 4)), 200, r);
    expect(lit(s).length).toBe(3);
    const rerun = input([node("l0", "running", { attempts: 2 }), ...plan(3, 4).slice(1)]);
    s = step(s, rerun, 16, r);
    const fading = s.lights.find((l) => l.node === "l0")!;
    expect(fading.fade).toBeGreaterThanOrEqual(0);
    s = play(s, rerun, LIGHT_FADE + 100, r);
    expect(s.lights.map((l) => l.node).sort()).toEqual(["l1", "l2"]);
    s = step(s, input([node("x", "waiting"), node("y", "running")]), 16, r);
    expect(s.lights).toEqual([]);
  });

  it("a node that runs again and finishes again gets a new light with a key of its own (the page keys its element by it)", () => {
    const r = seeded(86);
    let s = play(null, input(plan(3, 4)), 200, r);
    const first = s.lights.find((l) => l.node === "l0")!.key;
    s = step(s, input([node("l0", "running", { attempts: 2 }), ...plan(3, 4).slice(1)]), 16, r);
    s = play(s, input([node("l0", "done", { attempts: 2, ended: 9 }), ...plan(3, 4).slice(1)]), LIGHT_AT + 200, r);
    const mine = s.lights.filter((l) => l.node === "l0");
    expect(mine.some((l) => l.fade < 0)).toBe(true);
    expect(new Set(s.lights.map((l) => l.key)).size).toBe(s.lights.length);
    expect(mine.find((l) => l.fade < 0)!.key).not.toBe(first);
  });

  it("a scene at rest with lights is not a frame loop: they breathe in CSS", () => {
    const r = seeded(85);
    let s = step(null, input(plan(6, 6), { free: 420 }), 0, r);
    let frames = 0;
    let steps = 0;
    s = play(s, input(plan(6, 6), { free: 420 }), 60_000, r, (sc) => {
      steps++;
      if (sc.wake === 0) frames++;
    });
    expect(frames / steps).toBeLessThan(0.05);
  });
});

describe("the aura's mood", () => {
  const two = (a: SceneNode["state"], b: SceneNode["state"]) => [node("a", a, { ended: 1, falls: a === "failed" ? 1 : 0 }), node("b", b, { ended: 2 })];
  it("running, done, failed, nothing", () => {
    expect(moodOf(two("running", "done"))).toBe("run");
    expect(moodOf(two("done", "done"))).toBe("rest");
    expect(moodOf(two("failed", "done"))).toBe("fail");
    expect(moodOf(two("waiting", "done"))).toBe("none");
  });

  it("a finished plan opened: the resting glow at once, no swell; ended in a failure: low and cool", () => {
    const r = seeded(86);
    const done = step(null, input(two("done", "done")), 0, r);
    expect(done.aura).toBeCloseTo(AURA_REST);
    expect(done.swell).toBe(-1);
    expect(auraShown(done)).toMatchObject({ wide: 1, cool: false });
    const failed = step(null, input(two("failed", "done")), 0, r);
    expect(failed.aura).toBeCloseTo(AURA_FAIL);
    expect(auraShown(failed).cool).toBe(true);
    expect(AURA_FAIL).toBeLessThan(AURA_REST);
    // only in a room large enough for the aura
    expect(step(null, input(two("done", "done"), { free: AURA_MIN - 20 }), 0, r).aura).toBe(0);
  });

  it("seen getting done: one swell with the group hop, wider and stronger, settling to the resting glow; once per settle", () => {
    const r = seeded(87);
    let s = play(null, input(two("done", "running")), 2500, r);
    let swells = 0;
    let was = false;
    let peak = 0;
    let wide = 1;
    let cheerAt = -1;
    let swellAt = -1;
    let t = 0;
    s = play(s, input(two("done", "done")), 15_000, r, (sc) => {
      t += 16;
      const on = sc.swell >= 0;
      if (on && !was) swells++;
      if (on && swellAt < 0) swellAt = t;
      if (cheerAt < 0 && sc.blobs.some((b) => b.act === "cheer")) cheerAt = t;
      was = on;
      const a = auraShown(sc);
      peak = Math.max(peak, a.strength);
      wide = Math.max(wide, a.wide);
    });
    expect(swells).toBe(1);
    expect(Math.abs(swellAt - cheerAt)).toBeLessThanOrEqual(32);
    expect(peak).toBeGreaterThan(0.9);
    expect(wide).toBeGreaterThan(1.2);
    expect(s.swell).toBe(-1);
    expect(auraShown(s).strength).toBeCloseTo(AURA_REST, 1);
    expect(SWELL_UP + SWELL_DOWN).toBeLessThan(15_000);
  });

  it("ended in a failure, seen: no swell, the aura low and cool", () => {
    const r = seeded(88);
    let s = play(null, input(two("running", "done")), 2500, r);
    let swelled = false;
    s = play(s, input(two("failed", "done")), 8000, r, (sc) => (swelled ||= sc.swell >= 0));
    expect(swelled).toBe(false);
    expect(auraShown(s)).toMatchObject({ cool: true });
    expect(s.aura).toBeCloseTo(AURA_FAIL);
  });
});

describe("spacing at rest", () => {
  it("blobs at rest keep REST_GAP of a body width between them, after the group hop too", () => {
    const r = seeded(89);
    let s = play(null, input([node("a", "done", { ended: 1 }), node("b", "running"), node("c", "running")]), 2000, r);
    s = play(s, input([node("a", "done", { ended: 1 }), node("b", "done", { ended: 2 }), node("c", "running")]), 4000, r);
    s = play(s, input([node("a", "done", { ended: 1 }), node("b", "done", { ended: 2 }), node("c", "done", { ended: 3 })]), 20_000, r);
    const rest = s.blobs.filter((b) => b.act === "rest" || b.act === "yawn" || b.act === "look");
    expect(rest.length).toBeGreaterThanOrEqual(2);
    for (let i = 0; i < rest.length; i++)
      for (let j = i + 1; j < rest.length; j++) {
        const [p, q] = [rest[i], rest[j]];
        expect(Math.abs(p.x - q.x)).toBeGreaterThanOrEqual((p.size + q.size) / 2 + REST_GAP * Math.max(p.size, q.size) - 0.5);
      }
  });

  it("whatever happens, two blobs settled a second or more are never closer than the gap", () => {
    for (const seed of [1, 2, 3]) {
      const r = seeded(700 + seed);
      const pick = seeded(800 + seed);
      const nodes = ["a", "b", "c", "d", "e"].map((id) => node(id, "running"));
      let next = 0;
      let s = step(null, input(nodes), 0, r);
      let close = 0;
      for (let t = 0; t < 90_000; t += 16) {
        if (t >= next) {
          next = t + 2000 + pick() * 4000;
          const n = nodes[Math.floor(pick() * nodes.length)];
          const st = (["running", "done", "done", "failed", "parked"] as const)[Math.floor(pick() * 5)];
          n.state = st;
          if (st === "failed") n.falls += 1;
          if (st === "running") n.attempts += 1;
          if (st === "done") n.ended = t;
        }
        s = step(s, input(nodes.map((n) => ({ ...n }))), 16, r);
        const settled = s.blobs.filter((b) => (b.act === "rest" || b.act === "sit" || b.act === "mope") && b.at > 1000);
        for (let i = 0; i < settled.length; i++)
          for (let j = i + 1; j < settled.length; j++) {
            const [p, q] = [settled[i], settled[j]];
            if (Math.abs(p.x - q.x) < (p.size + q.size) / 2 + REST_GAP * Math.max(p.size, q.size) - 1) close++;
          }
      }
      expect(close, `seed ${seed}`).toBe(0);
    }
  });
});
