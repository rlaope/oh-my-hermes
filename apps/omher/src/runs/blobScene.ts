// The Plans panel's blobs: small creatures in the empty room under a short plan, each tied to a node's real state, so
// the scene is a status read at a glance. This module is the whole behaviour and nothing else: it takes the previous
// scene, the run's nodes, the time since the last step and a seeded random source, and returns the next scene; the
// drawing (blobDraw.ts) and the component (PanelBlobs.tsx) only read it. Same inputs, same scene.
//
// What a blob means (lib/runs.ts is the data):
//   a blob wandering          a node that is running (one blob per running node, at most MAX_BLOBS in all)
//   it trips and falls        that node failed or was blocked, or one of its attempts settled without being accepted
//                             (a dag retry: attempt 1 ends "retry" while the node stays running)
//   another blob helps it up  the node runs again (its next attempt opened), or a repair node for it started or finished
//   it blushes, a happy hop   the node finished
//   it sits, sleepy           the node is parked
//   it walks away             the node was cancelled, or went back to waiting
//   one or two blobs resting  nothing is running: the last one or two nodes that finished, else one idle blob
//   faint aura, rising motes  at least one node is running and the room is large; more of them with more running nodes
//                             (capped at AURA_LEVELS)
// Nothing here is invented: a blob without a node is only the idle one, or a helper that comes for a retry when no
// other blob is free to.
import type { NodeState, RunNode } from "../lib/runs";

/** Free height (px) under the panel's content from which the scene shows: GAP of clear room under the content plus
 *  the 136px the tallest beat needs (a helper's "!" over a hop, or a heart rising from a blush, over a 30px blob). */
export const SHOW_MIN = 200;
/** Free height from which the aura and the rising motes show: the motes rise about 200px before they fade out, and
 *  must be gone before they reach the clear room under the content. */
export const AURA_MIN = 340;
/** Clear room always kept between the content's last line and the top of the scene. */
export const GAP = 64;
/** The scene is never taller than this, however much room there is. */
export const MAX_H = 280;
/** Narrower than this, there is no scene. */
export const MIN_W = 160;
export const MAX_BLOBS = 6;
/** Blobs of finished nodes that stay to rest: the newest ones. */
export const MAX_RESTING = 2;
export const MAX_PARTICLES = 24;
export const MAX_MOTES = 16;
/** The aura's strength follows the running nodes up to this many. */
export const AURA_LEVELS = 4;

export type Tier = "none" | "blobs" | "aura";
export const tierOf = (free: number, w = Infinity): Tier => (w < MIN_W || free < SHOW_MIN ? "none" : free >= AURA_MIN ? "aura" : "blobs");
/** The scene's own height for a free height: 0 when it does not show. */
export const sceneHeight = (free: number, w = Infinity) => (tierOf(free, w) === "none" ? 0 : Math.min(MAX_H, Math.floor(free - GAP)));

/** What the scene reads of a node. */
export interface SceneNode {
  id: string;
  state: NodeState;
  /** Attempts opened so far. */
  attempts: number;
  /** Attempts that settled without being accepted (a failure, a retry). */
  falls: number;
  repairOf?: string;
  ended?: number;
}

const ACCEPTED = new Set(["accepted", "completed", "done", "ok", "success", "succeeded"]);
export function sceneNodes(nodes: RunNode[]): SceneNode[] {
  return nodes.map((n) => ({
    id: n.id,
    state: n.state,
    attempts: n.attempts.length,
    falls: n.attempts.filter((a) => a.outcome !== "open" && !ACCEPTED.has(a.outcome)).length,
    ...(n.repairOf ? { repairOf: n.repairOf } : {}),
    ...(n.ended !== undefined ? { ended: n.ended } : {}),
  }));
}

export interface SceneInput {
  nodes: SceneNode[];
  /** The scene's width and the free height under the content, both in px. */
  w: number;
  free: number;
  /** prefers-reduced-motion: a still scene. */
  still: boolean;
}

export type Act =
  | "walk" // a running node's blob wandering
  | "pause" // standing between walks, or helped up and waiting
  | "enter" // coming in from an edge
  | "leave" // going out by the nearest edge (removed once out)
  | "trip" // stumbling and falling
  | "down" // lying where it fell
  | "notice" // a helper sees a fallen blob: a beat, then "!"
  | "assist" // the helper hurrying over
  | "push" // the helper lifting the fallen one
  | "rise" // being helped up
  | "blush" // a finished node: cheeks, a happy hop
  | "rest" // resting (finished, or idle)
  | "yawn"
  | "look" // looking around
  | "sit"; // parked
export type Role = "worker" | "rest" | "helper";

export interface Blob {
  key: string;
  node: string | null;
  role: Role;
  act: Act;
  /** ms in this act. */
  at: number;
  x: number;
  dir: 1 | -1;
  goal: number;
  /** 0 (back) to 2 (front): a little depth. */
  lane: number;
  /** Body width, px (24-31). */
  size: number;
  /** Which of the four token colours. */
  tint: number;
  /** Gait phase, 0-1 per hop. */
  phase: number;
  /** ms until the next decision in a resting act (Infinity: none). */
  wait: number;
  /** ms until the next blink while it moves. */
  blink: number;
  /** The blob it helps, or the one helping it. */
  aid: string | null;
  /** A finished node's blob (drawn content when still). */
  happy: boolean;
  /** What a helper goes back to once it has helped. */
  resume: Act | null;
}

export type ParticleKind = "mote" | "dust" | "heart";
export interface Particle {
  kind: ParticleKind;
  x: number;
  /** Height above the ground line, px. */
  y: number;
  vx: number;
  vy: number;
  age: number;
  life: number;
  r: number;
  /** Sway phase. */
  s: number;
}

interface Snap {
  state: NodeState;
  attempts: number;
  falls: number;
}

export interface Scene {
  w: number;
  h: number;
  tier: Tier;
  still: boolean;
  /** ms since the scene began. */
  t: number;
  blobs: Blob[];
  particles: Particle[];
  /** The aura's strength now (0-1), what it moves toward, and where it is centred. */
  aura: number;
  auraGoal: number;
  auraX: number;
  /** ms until the next mote. */
  moteIn: number;
  /** The nodes as the last step saw them. */
  known: Record<string, Snap>;
  /** When the scene next changes by itself: 0 = every frame, n = in n ms, null = not until its input changes. */
  wake: number | null;
}

// ---------------------------------------------------------------------------------------------------------- timing
/** One hop of a walk, and of a helper hurrying. */
export const HOP = 480;
export const HOP_FAST = 280;
const STEP = 9; // px a hop carries a walker (about 19px/s)
const STEP_FAST = 15; // a helper hurrying, or a blob leaving (about 54px/s)
export const TRIP_MS = 720;
const TRIP_LAND = 440;
/** The helper's beat: it stands still for NOTICE_BEAT ms before the "!" (the pause before it reacts). */
export const NOTICE_MS = 950;
export const NOTICE_BEAT = 480;
export const PUSH_MS = 1150;
const PUSH_LIFT = 320;
export const RISE_MS = 720;
export const BLUSH_MS = 2600;
export const YAWN_MS = 1700;
export const LOOK_MS = 1500;
const BLINK_MS = 130;
const MARGIN = 22;
/** Height of a body over its width. */
export const TALL = 0.9;
/** Where a falling blob turns: its front foot, as a share of its width from the centre. */
export const PIVOT = 0.42;
/** The angle it lies at, radians (about 83°). */
export const FALLEN = 1.45;

export type Rand = () => number;
/** A small seeded source of numbers in [0, 1). */
export function seeded(seed: number): Rand {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
/** A string's 32-bit hash (FNV-1a): a run's seed, a blob's colour. */
export function hash(s: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 0x01000193);
  return h >>> 0;
}
const between = (r: Rand, a: number, b: number) => a + (b - a) * r();
const clamp = (v: number, a: number, b: number) => Math.min(b, Math.max(a, v));

const MOVING = new Set<Act>(["walk", "enter", "leave", "trip", "notice", "assist", "push", "rise", "blush", "yawn", "look"]);
/** Acts a blob is not taken out of by the reconcile (it finishes them first). */
const BUSY = new Set<Act>(["trip", "notice", "assist", "push", "rise", "blush", "leave"]);
const FAILED = (s: NodeState) => s === "failed" || s === "blocked";

const keyOf = (node: string) => `n:${node}`;
const IDLE = "idle";

function newBlob(key: string, node: string | null, role: Role, act: Act, x: number, r: Rand): Blob {
  const h = hash(key);
  return {
    key,
    node,
    role,
    act,
    at: 0,
    x,
    dir: r() < 0.5 ? -1 : 1,
    goal: x,
    lane: h % 3,
    size: 24 + (h >>> 3) % 8,
    tint: (h >>> 7) % 4,
    phase: 0,
    wait: Infinity,
    blink: between(r, 1800, 4200),
    aid: null,
    happy: false,
    resume: null,
  };
}

const bodyH = (b: Pick<Blob, "size">) => b.size * TALL;
/** Where a walker may go: far enough from the edges that a fall forward stays inside the scene. */
const roam = (w: number) => [MARGIN + 30, Math.max(MARGIN + 31, w - MARGIN - 30)] as const;

/** The nodes the scene gives a blob, most important first, and how each one stands. */
interface Want {
  node: SceneNode;
  kind: "worker" | "fallen" | "parked" | "retrying" | "rest";
}
function wanted(nodes: SceneNode[], keep: Set<string>, has: Set<string> = new Set()): Want[] {
  const byEnd = (a: SceneNode, b: SceneNode) => (b.ended ?? 0) - (a.ended ?? 0);
  const repaired = (n: SceneNode) => {
    const fixes = nodes.filter((m) => m.repairOf === n.id);
    return fixes.length > 0 && fixes.every((m) => m.state === "done");
  };
  const out: Want[] = [];
  for (const n of nodes) if (n.state === "running") out.push({ node: n, kind: "worker" });
  for (const n of [...nodes].filter((n) => FAILED(n.state) && !repaired(n)).sort(byEnd)) out.push({ node: n, kind: "fallen" });
  // a node whose blob is down or being helped up stays until that is over, whatever its state says meanwhile
  for (const n of nodes) if (!out.some((w) => w.node === n) && keep.has(keyOf(n.id))) out.push({ node: n, kind: "retrying" });
  for (const n of nodes) if (n.state === "parked") out.push({ node: n, kind: "parked" });
  const done = nodes.filter((n) => n.state === "done" || (FAILED(n.state) && repaired(n))).sort(byEnd);
  for (const n of done.slice(0, MAX_RESTING)) if (!out.some((w) => w.node === n)) out.push({ node: n, kind: "rest" });
  // within a kind, a node that has a blob already keeps it before one that has none gets one
  const rank = { worker: 0, fallen: 1, retrying: 2, parked: 3, rest: 4 };
  const order = out.map((w, i) => ({ w, i, k: rank[w.kind] * 2 + (has.has(keyOf(w.node.id)) ? 0 : 1) }));
  return order.sort((a, b) => a.k - b.k || a.i - b.i).slice(0, MAX_BLOBS).map((o) => o.w);
}

function snaps(nodes: SceneNode[]): Record<string, Snap> {
  const k: Record<string, Snap> = {};
  for (const n of nodes) k[n.id] = { state: n.state, attempts: n.attempts, falls: n.falls };
  return k;
}

function empty(input: SceneInput, prev: Scene | null): Scene {
  return {
    w: input.w,
    h: 0,
    tier: "none",
    still: input.still,
    t: (prev?.t ?? 0),
    blobs: [],
    particles: [],
    aura: 0,
    auraGoal: 0,
    auraX: input.w / 2,
    moteIn: 0,
    known: snaps(input.nodes),
    wake: null,
  };
}

/** Evenly spread places for n blobs, with a little jitter (none when still). */
function spread(n: number, w: number, r: Rand | null): number[] {
  const [a, b] = roam(w);
  return Array.from({ length: n }, (_, i) => clamp(a + ((b - a) * (i + 0.5)) / n + (r ? between(r, -12, 12) : 0), a, b));
}

function standing(want: Want, x: number, r: Rand, still: boolean): Blob {
  const n = want.node;
  if (want.kind === "worker") {
    const b = newBlob(keyOf(n.id), n.id, "worker", "pause", x, r);
    b.wait = still ? Infinity : between(r, 150, 900);
    return b;
  }
  if (want.kind === "fallen") return newBlob(keyOf(n.id), n.id, "worker", "down", x, r);
  if (want.kind === "parked") return newBlob(keyOf(n.id), n.id, "worker", "sit", x, r);
  if (want.kind === "retrying") return newBlob(keyOf(n.id), n.id, "worker", "pause", x, r);
  const b = newBlob(keyOf(n.id), n.id, "rest", "rest", x, r);
  b.happy = true;
  b.wait = still ? Infinity : between(r, 1500, 5000);
  return b;
}

function idleBlob(x: number, r: Rand, still: boolean): Blob {
  const b = newBlob(IDLE, null, "rest", "rest", x, r);
  b.wait = still ? Infinity : between(r, 1200, 4000);
  return b;
}

/** The scene laid out from the nodes alone: where a scene starts, and the whole of a still one. */
function placed(input: SceneInput, rand: Rand, prev: Scene | null): Scene {
  // a still scene takes nothing from the random source: it is the same scene every time it is laid out
  const r: Rand = input.still ? () => 0.5 : rand;
  const tier = tierOf(input.free, input.w);
  const h = sceneHeight(input.free, input.w);
  const want = wanted(input.nodes, new Set());
  const n = Math.max(1, want.length);
  const xs = spread(n, input.w, input.still ? null : r);
  // a still scene faces every blob the same way and draws it from its state alone
  const blobs = want.length ? want.map((w, i) => standing(w, xs[i], r, input.still)) : [idleBlob(xs[0], r, input.still)];
  if (input.still) for (const b of blobs) b.dir = 1;
  const running = input.nodes.filter((x) => x.state === "running").length;
  const goal = tier === "aura" ? Math.min(running, AURA_LEVELS) / AURA_LEVELS : 0;
  const s: Scene = {
    w: input.w,
    h,
    tier,
    still: input.still,
    t: prev?.t ?? 0,
    blobs,
    particles: [],
    aura: goal,
    auraGoal: goal,
    auraX: centre(blobs, input.w),
    moteIn: between(r, 200, 700),
    known: snaps(input.nodes),
    wake: null,
  };
  s.wake = input.still ? null : wakeOf(s);
  return s;
}

function centre(blobs: Blob[], w: number): number {
  const ws = blobs.filter((b) => b.role === "worker" && b.act !== "down" && b.act !== "leave");
  return ws.length ? ws.reduce((a, b) => a + b.x, 0) / ws.length : w / 2;
}

/** The footprint of a fallen blob along the ground: from its front foot to where its head lies. */
export function lyingSpan(b: Pick<Blob, "x" | "dir" | "size">): [number, number] {
  const pivot = b.x + b.dir * b.size * PIVOT;
  const head = pivot + b.dir * bodyH(b);
  return [Math.min(pivot, head), Math.max(pivot, head)];
}
/** Where a helper stands to lift a fallen blob: by its head or by its back, on the side the helper comes from (it never
 *  walks through the fallen one), or the other side when that one has no room. */
function besideHead(helper: Blob, down: Blob, w: number): number {
  const pivot = down.x + down.dir * down.size * PIVOT;
  const head = pivot + down.dir * (bodyH(down) + helper.size / 2 + 1);
  const back = down.x - down.dir * (down.size / 2 + helper.size / 2 + 1);
  const [a, z] = lyingSpan(down);
  const [left, right] = head < back ? [head, back] : [back, head];
  const fits = (x: number) => x >= MARGIN && x <= w - MARGIN;
  const mine = helper.x < (a + z) / 2 ? left : right;
  const other = mine === left ? right : left;
  return fits(mine) || !fits(other) ? mine : other;
}

/** Start a walk toward a new spot, 30-140px away, inside the roaming room: of a few tries, the one farthest from where
 *  the other blobs stand or are going, so two of them do not end up on top of each other. */
function wander(b: Blob, s: Scene, r: Rand) {
  const [a, z] = roam(s.w);
  const others = s.blobs.filter((o) => o !== b && o.act !== "leave").flatMap((o) => [o.x, o.goal]);
  const room = (x: number) => Math.min(Infinity, ...others.map((o) => Math.abs(o - x)));
  let goal = b.x;
  let best = -1;
  for (let i = 0; i < 6; i++) {
    const x = clamp(b.x + (r() < 0.5 ? -1 : 1) * between(r, 30, 140), a, z);
    if (Math.abs(x - b.x) < 30) continue;
    const k = Math.min(room(x), 48);
    if (k > best) (best = k), (goal = x);
  }
  if (best < 0) goal = b.x < (a + z) / 2 ? Math.min(z, b.x + 60) : Math.max(a, b.x - 60);
  b.goal = goal;
  b.dir = goal >= b.x ? 1 : -1;
  setAct(b, "walk");
}
function setAct(b: Blob, act: Act) {
  b.act = act;
  b.at = 0;
  if (act === "walk" || act === "enter" || act === "leave" || act === "assist") b.phase = 0;
}
function leave(b: Blob, w: number) {
  b.goal = b.x < w / 2 ? -40 : w + 40;
  b.dir = b.goal > b.x ? 1 : -1;
  b.aid = null;
  setAct(b, "leave");
}
function enterFrom(b: Blob, w: number, r: Rand, goal?: number) {
  // toward a goal: in by the nearer edge
  const left = goal === undefined ? r() < 0.5 : goal < w / 2;
  b.x = left ? -b.size : w + b.size;
  const [a, z] = roam(w);
  b.goal = goal ?? clamp(left ? between(r, a, a + 120) : between(r, z - 120, z), a, z);
  b.dir = b.goal > b.x ? 1 : -1;
  setAct(b, "enter");
}

/** One step of the scene. `dt` is the ms since the previous step (0 for the first). */
export function step(prev: Scene | null, input: SceneInput, dt: number, r: Rand): Scene {
  const tier = tierOf(input.free, input.w);
  if (tier === "none") return empty(input, prev);
  // a still scene is the nodes laid out; a scene that just got room (or just changed between still and moving)
  // starts from the nodes as they are, with no beats for what happened before it was on screen
  if (input.still || !prev || prev.tier === "none" || prev.still) return placed(input, r, prev);

  const s: Scene = {
    ...prev,
    w: input.w,
    h: sceneHeight(input.free, input.w),
    tier,
    t: prev.t + dt,
    blobs: prev.blobs.map((b) => ({ ...b })),
    particles: prev.particles.map((p) => ({ ...p })),
  };
  const byKey = () => new Map(s.blobs.map((b) => [b.key, b]));
  const nodes = new Map(input.nodes.map((n) => [n.id, n]));
  // a narrower panel: everyone stays inside it
  if (input.w !== prev.w) {
    const [a, z] = roam(input.w);
    for (const b of s.blobs) if (b.act !== "leave" && b.act !== "enter") (b.x = clamp(b.x, a, z)), (b.goal = clamp(b.goal, a, z));
  }

  // ---- what changed in the nodes since the last step
  let blobs = byKey();
  for (const n of input.nodes) {
    const was = prev.known[n.id];
    const b = blobs.get(keyOf(n.id));
    if (!was || !b) continue;
    const fell = n.falls > was.falls || (FAILED(n.state) && !FAILED(was.state));
    if (fell && b.act !== "down" && b.act !== "trip" && b.act !== "leave") {
      b.role = "worker";
      setAct(b, "trip");
      continue;
    }
    if (n.state === was.state) continue;
    if (was.state === "running" && n.state === "done" && b.act !== "down" && b.act !== "trip") {
      b.role = "rest";
      b.happy = true;
      setAct(b, "blush");
    } else if (n.state === "parked" && b.act !== "down" && b.act !== "trip") {
      setAct(b, "sit");
      b.wait = Infinity;
    } else if (n.state === "running" && (b.act === "sit" || b.act === "rest" || b.act === "pause")) {
      b.role = "worker";
      b.happy = false;
      wander(b, s, r);
    } else if ((n.state === "cancelled" || n.state === "waiting") && was.state === "running" && !BUSY.has(b.act) && b.act !== "down") leave(b, s.w);
  }

  // ---- who has a blob now
  const keep = new Set(s.blobs.filter((b) => b.node && (b.act === "down" || b.act === "trip" || b.act === "rise" || b.aid)).map((b) => b.key));
  const helpers = s.blobs.filter((b) => b.role === "helper").length;
  const want = wanted(input.nodes, keep, new Set(s.blobs.map((b) => b.key))).slice(0, MAX_BLOBS - helpers);
  const wantKeys = new Set(want.map((w) => keyOf(w.node.id)));
  for (const w of want) {
    const key = keyOf(w.node.id);
    if (blobs.has(key)) continue;
    // a new blob waits for room: the ones on their way out count until they are out
    const idleFree = w.kind === "worker" && blobs.get(IDLE) && blobs.get(IDLE)!.act !== "leave";
    if (!idleFree && s.blobs.length >= MAX_BLOBS) continue;
    const was = prev.known[w.node.id];
    const idle = blobs.get(IDLE);
    if (w.kind === "worker" && idle && idle.act !== "leave") {
      // the idle blob wakes up for the first node that runs
      idle.key = key;
      idle.node = w.node.id;
      idle.role = "worker";
      wander(idle, s, r);
    } else if (w.kind === "worker") {
      const b = newBlob(key, w.node.id, "worker", "enter", 0, r);
      enterFrom(b, s.w, r);
      s.blobs.push(b);
    } else if (w.kind === "fallen") {
      const b = newBlob(key, w.node.id, "worker", "trip", free(s, r), r);
      // seen failed already (a slot came free): it lies there; just now: it falls
      if (was && FAILED(was.state)) b.act = "down";
      s.blobs.push(b);
    } else if (w.kind === "rest" && was && was.state !== "done") {
      const b = newBlob(key, w.node.id, "rest", "blush", free(s, r), r);
      b.happy = true;
      s.blobs.push(b);
    } else if (w.kind === "rest") {
      const b = newBlob(key, w.node.id, "rest", "enter", 0, r);
      b.happy = true;
      enterFrom(b, s.w, r);
      s.blobs.push(b);
    } else if (w.kind === "parked") s.blobs.push(newBlob(key, w.node.id, "worker", "sit", free(s, r), r));
    blobs = byKey();
  }
  // nobody: one idle blob comes in to rest
  if (!want.length && !s.blobs.some((b) => b.act !== "leave" && (b.role === "rest" || b.key === IDLE))) {
    const b = newBlob(IDLE, null, "rest", "enter", 0, r);
    enterFrom(b, s.w, r);
    s.blobs.push(b);
  }
  for (const b of s.blobs) {
    // a node's blob goes when its node has none any more; the idle one when a node has one
    const gone = b.node ? !wantKeys.has(b.key) : b.key === IDLE && want.length > 0;
    if (!gone || BUSY.has(b.act) || b.role === "helper") continue;
    // a fallen blob gets up by itself before it goes; the next step sends it out
    if (b.act === "down") setAct(b, "rise");
    else leave(b, s.w);
  }
  unlink(s);
  blobs = byKey();

  // ---- a fallen blob whose node runs again, finished, or has a repair at work gets a helper
  for (const d of s.blobs) {
    if (d.act !== "down" || d.aid || !d.node) continue;
    const n = nodes.get(d.node);
    if (!n) continue;
    const repairs = input.nodes.filter((m) => m.repairOf === n.id && (m.state === "running" || m.state === "done"));
    if (!(n.state === "running" || n.state === "done" || repairs.length)) continue;
    const fixer = repairs.map((m) => blobs.get(keyOf(m.id))).find((b) => b && !b.aid && b.act !== "leave" && b.act !== "down" && b.act !== "trip");
    const near = s.blobs
      .filter((b) => b !== d && !b.aid && (b.act === "walk" || b.act === "pause" || b.act === "rest" || b.act === "yawn" || b.act === "look" || b.act === "enter"))
      .sort((a, b) => Math.abs(a.x - d.x) - Math.abs(b.x - d.x))[0];
    let helper = fixer ?? near;
    if (!helper) {
      if (s.blobs.filter((b) => b.act !== "leave").length >= MAX_BLOBS) continue;
      helper = newBlob(`h:${d.node}`, null, "helper", "enter", d.x < s.w / 2 ? -20 : s.w + 20, r);
      enterFrom(helper, s.w, r, besideHead(helper, d, s.w));
      s.blobs.push(helper);
      helper.act = "assist";
    } else {
      helper.resume = helper.act === "walk" || helper.act === "enter" ? "pause" : helper.act === "yawn" || helper.act === "look" ? "rest" : helper.act;
      setAct(helper, "notice");
      helper.dir = d.x >= helper.x ? 1 : -1;
    }
    helper.aid = d.key;
    d.aid = helper.key;
  }

  // ---- time
  for (const b of s.blobs) advance(b, s, dt, r, nodes);
  s.blobs = s.blobs.filter((b) => !(b.act === "leave" && (b.x < -b.size - 4 || b.x > s.w + b.size + 4)));
  particles(s, input, dt, r);
  const running = input.nodes.filter((n) => n.state === "running").length;
  s.auraGoal = tier === "aura" ? Math.min(running, AURA_LEVELS) / AURA_LEVELS : 0;
  const d = s.auraGoal - s.aura;
  s.aura = Math.abs(d) <= dt / 1400 ? s.auraGoal : s.aura + Math.sign(d) * (dt / 1400);
  s.auraX += (centre(s.blobs, s.w) - s.auraX) * Math.min(1, dt / 900);
  s.known = snaps(input.nodes);
  s.wake = wakeOf(s);
  return s;
}

/** A spot on the ground away from the other blobs, for a blob that appears where it is (a node that fell or finished
 *  between two reads). */
function free(s: Scene, r: Rand): number {
  const [a, z] = roam(s.w);
  let best = (a + z) / 2;
  let room = -1;
  for (let i = 0; i < 8; i++) {
    const x = between(r, a, z);
    const d = Math.min(Infinity, ...s.blobs.filter((b) => b.act !== "leave").map((b) => Math.abs(b.x - x)));
    if (d > room) (room = d), (best = x);
  }
  return best;
}

/** A hop's shape: how far into the hop the body has carried (0-1 over the airborne part). */
const carried = (p: number) => {
  const u = clamp((p - 0.18) / 0.52, 0, 1);
  return u * u * (3 - 2 * u);
};

function walkTo(b: Blob, dt: number, hop: number, stepLen: number): boolean {
  const p0 = b.phase;
  let p1 = p0 + dt / hop;
  let moved = 0;
  if (p1 >= 1) {
    moved += carried(1) - carried(p0);
    p1 -= Math.floor(p1);
    moved += carried(p1);
  } else moved = carried(p1) - carried(p0);
  const left = b.goal - b.x;
  b.dir = left >= 0 ? 1 : -1;
  const dx = Math.min(Math.abs(left), moved * stepLen);
  b.x += b.dir * dx;
  b.phase = p1;
  // arrived once the body is on the ground again near the goal
  const close = Math.abs(b.goal - b.x) < 0.5;
  if (close) b.x = b.goal;
  return close && (p1 < 0.18 || p1 > 0.86);
}

function advance(b: Blob, s: Scene, dt: number, r: Rand, nodes: Map<string, SceneNode>) {
  const m = Math.min(dt, 50); // motion never jumps more than a few frames' worth
  b.at += dt;
  if (b.wait !== Infinity) b.wait -= dt;
  if (MOVING.has(b.act)) {
    b.blink -= m;
    if (b.blink < -BLINK_MS) b.blink = between(r, 1800, 4600);
  }
  const node = b.node ? nodes.get(b.node) : undefined;
  const others = new Map(s.blobs.map((o) => [o.key, o]));
  switch (b.act) {
    case "walk":
      if (walkTo(b, m, HOP, STEP)) {
        setAct(b, b.role === "worker" ? "pause" : "rest");
        b.wait = b.role === "worker" ? between(r, 600, 2200) : between(r, 3500, 9000);
      }
      break;
    case "enter":
      if (walkTo(b, m, HOP, STEP * 1.4)) {
        setAct(b, b.role === "worker" ? "pause" : "rest");
        b.wait = b.role === "worker" ? between(r, 300, 1200) : between(r, 2500, 7000);
      }
      break;
    case "leave":
      walkTo(b, m, HOP_FAST, STEP_FAST);
      break;
    case "pause":
      if (b.wait <= 0) {
        if (node?.state === "running" && b.role === "worker") wander(b, s, r);
        else b.wait = Infinity;
      }
      break;
    case "rest":
      if (b.wait <= 0) {
        const busy = [...nodes.values()].some((n) => n.state === "running");
        const g = r();
        if (g < 0.36) setAct(b, "look");
        else if (g < 0.66) setAct(b, "yawn");
        else if (!busy) {
          // a short shuffle to a nearby spot
          const [a, z] = roam(s.w);
          b.goal = clamp(b.x + (r() < 0.5 ? -1 : 1) * between(r, 10, 34), a, z);
          b.dir = b.goal >= b.x ? 1 : -1;
          setAct(b, "walk");
        } else setAct(b, "look");
        b.wait = Infinity;
      }
      break;
    case "yawn":
      if (b.at >= YAWN_MS) (setAct(b, "rest"), (b.wait = between(r, 4000, 9000)));
      break;
    case "look":
      if (b.at >= LOOK_MS) (setAct(b, "rest"), (b.wait = between(r, 3500, 8000)));
      break;
    case "trip":
      if (b.at - dt < TRIP_LAND && b.at >= TRIP_LAND) dust(s, b, r);
      if (b.at >= TRIP_MS) (setAct(b, "down"), (b.wait = Infinity));
      break;
    case "notice": {
      const d = b.aid ? others.get(b.aid) : undefined;
      if (!d) return finishHelp(b, s, r);
      b.dir = d.x >= b.x ? 1 : -1;
      if (b.at >= NOTICE_MS) {
        b.goal = besideHead(b, d, s.w);
        setAct(b, "assist");
      }
      break;
    }
    case "assist": {
      const d = b.aid ? others.get(b.aid) : undefined;
      if (!d) return finishHelp(b, s, r);
      b.goal = besideHead(b, d, s.w);
      if (walkTo(b, m, HOP_FAST, STEP_FAST)) {
        setAct(b, "push");
        const [a, z] = lyingSpan(d);
        b.dir = (a + z) / 2 >= b.x ? 1 : -1;
      }
      break;
    }
    case "push": {
      const d = b.aid ? others.get(b.aid) : undefined;
      if (d && d.act === "down" && b.at >= PUSH_LIFT) setAct(d, "rise");
      if (b.at >= PUSH_MS) finishHelp(b, s, r);
      break;
    }
    case "rise":
      if (b.at >= RISE_MS) {
        b.aid = null;
        if (node?.state === "done") {
          b.role = "rest";
          b.happy = true;
          setAct(b, "blush");
        } else if (node?.state === "running") {
          setAct(b, "pause");
          b.wait = between(r, 250, 600);
        } else {
          setAct(b, "pause");
          b.wait = Infinity;
        }
      }
      break;
    case "blush":
      if (b.at - dt < 360 && b.at >= 360) heart(s, b, r);
      if (b.at >= BLUSH_MS) (setAct(b, "rest"), (b.wait = between(r, 3000, 7000)));
      break;
    case "down":
    case "sit":
      break;
  }
}

const HELPING = new Set<Act>(["notice", "assist", "push"]);
const HELPED = new Set<Act>(["down", "rise"]);
/** Keeps only whole help pairs: a helper on its way or lifting, and the fallen one it is for. A helper whose own node
 *  just fell, finished or left lets go, and the fallen one waits for another. */
function unlink(s: Scene) {
  const at = new Map(s.blobs.map((b) => [b.key, b]));
  const whole = (b: Blob) => {
    const p = b.aid ? at.get(b.aid) : undefined;
    if (!p || p.aid !== b.key) return false;
    return (HELPING.has(b.act) && HELPED.has(p.act)) || (HELPED.has(b.act) && HELPING.has(p.act)) || (b.act === "rise" && p.act !== "leave");
  };
  const broken = s.blobs.filter((b) => b.aid && !whole(b));
  for (const b of broken) b.aid = null;
}

function finishHelp(b: Blob, s: Scene, r: Rand) {
  const d = b.aid ? s.blobs.find((o) => o.key === b.aid) : undefined;
  if (d && d.aid === b.key && d.act !== "rise") d.aid = null;
  b.aid = null;
  if (b.role === "helper") return leave(b, s.w);
  const back = b.resume ?? (b.role === "worker" ? "pause" : "rest");
  b.resume = null;
  setAct(b, back);
  b.wait = back === "pause" ? between(r, 400, 1000) : back === "rest" ? between(r, 3000, 7000) : Infinity;
}

function add(s: Scene, p: Particle) {
  if (s.particles.length >= MAX_PARTICLES) return;
  s.particles.push(p);
}
function dust(s: Scene, b: Blob, r: Rand) {
  const [a, z] = lyingSpan(b);
  for (let i = 0; i < 3; i++)
    add(s, { kind: "dust", x: between(r, a, z), y: 1, vx: between(r, -26, 26), vy: between(r, 10, 22), age: 0, life: between(r, 480, 700), r: between(r, 1.4, 2.4), s: r() * 6.28 });
}
function heart(s: Scene, b: Blob, r: Rand) {
  add(s, { kind: "heart", x: b.x + b.dir * 6, y: bodyH(b) + 8, vx: between(r, -3, 3), vy: 20, age: 0, life: 1700, r: 3.4, s: r() * 6.28 });
}

function particles(s: Scene, input: SceneInput, dt: number, r: Rand) {
  const m = Math.min(dt, 50) / 1000;
  for (const p of s.particles) {
    p.age += dt;
    if (p.kind === "dust") p.vy -= 60 * m;
    p.x += p.vx * m + (p.kind === "dust" ? 0 : Math.sin(p.s + p.age / 700) * 0.12);
    p.y = Math.max(0, p.y + p.vy * m);
  }
  s.particles = s.particles.filter((p) => p.age < p.life && p.y < s.h + 10);
  const workers = s.blobs.filter((b) => b.role === "worker" && b.node && input.nodes.find((n) => n.id === b.node)?.state === "running" && b.act !== "down" && b.act !== "trip");
  if (s.tier !== "aura" || !workers.length) {
    s.moteIn = Math.max(s.moteIn, 300);
    return;
  }
  s.moteIn -= dt;
  const motes = s.particles.filter((p) => p.kind === "mote").length;
  if (s.moteIn <= 0 && motes < MAX_MOTES) {
    const b = workers[Math.floor(r() * workers.length)];
    add(s, { kind: "mote", x: b.x + between(r, -18, 18), y: between(r, 6, 20), vx: between(r, -3, 3), vy: between(r, 34, 52), age: 0, life: between(r, 3600, 5200), r: between(r, 0.9, 2), s: r() * 6.28 });
    s.moteIn = 1500 / Math.min(workers.length, AURA_LEVELS) + between(r, 0, 500);
  } else if (s.moteIn <= 0) s.moteIn = 400;
}

function wakeOf(s: Scene): number | null {
  if (s.still || s.tier === "none") return null;
  if (s.particles.length || s.aura > 0 || s.aura !== s.auraGoal) return 0;
  let w = Infinity;
  for (const b of s.blobs) {
    if (MOVING.has(b.act)) return 0;
    if (b.wait !== Infinity) w = Math.min(w, Math.max(0, b.wait));
  }
  return w === Infinity ? null : Math.ceil(w);
}

// ---------------------------------------------------------------------------------------------------------- poses
export type Eyes = "open" | "shut" | "happy" | "squeeze" | "wide" | "sleepy";
export type Mouth = "none" | "smile" | "yawn" | "o";
export interface Pose {
  /** Lift off the ground, px. */
  lift: number;
  sx: number;
  sy: number;
  /** Rotation, radians, about `pivot` (px from the centre along the ground). */
  rot: number;
  pivot: number;
  eyes: Eyes;
  /** Where the eyes look, -1 (left) to 1 (right). */
  look: number;
  mouth: Mouth;
  /** 0-1. */
  cheeks: number;
  mark: "none" | "alert" | "sweat";
}

const ease = (u: number) => u * u * (3 - 2 * u);
const easeIn = (u: number) => u * u * u;
const backOut = (u: number) => {
  const c = 1.9;
  return 1 + (c + 1) * Math.pow(u - 1, 3) + c * Math.pow(u - 1, 2);
};
const seg = (t: number, a: number, b: number) => clamp((t - a) / (b - a), 0, 1);

/** A hop's squash and stretch: down before take-off, long in the air, flat on landing, a little wobble after. */
function gait(p: number, height: number): Pick<Pose, "lift" | "sx" | "sy"> {
  if (p < 0.18) {
    const u = Math.sin((p / 0.18) * Math.PI * 0.5);
    return { lift: 0, sx: 1 + 0.1 * u, sy: 1 - 0.12 * u };
  }
  if (p < 0.7) {
    const u = (p - 0.18) / 0.52;
    const stretch = Math.abs(Math.cos(u * Math.PI)) * 0.09;
    return { lift: Math.sin(u * Math.PI) * height, sx: 1 - stretch * 0.7, sy: 1 + stretch };
  }
  if (p < 0.84) {
    const u = Math.sin(((p - 0.7) / 0.14) * Math.PI);
    return { lift: 0, sx: 1 + 0.13 * u, sy: 1 - 0.15 * u };
  }
  const u = (p - 0.84) / 0.16;
  return { lift: 0, sx: 1 - 0.03 * Math.sin(u * Math.PI), sy: 1 + 0.035 * Math.sin(u * Math.PI) };
}

const STAND: Pose = { lift: 0, sx: 1, sy: 1, rot: 0, pivot: 0, eyes: "open", look: 0, mouth: "none", cheeks: 0, mark: "none" };

/** How a blob is drawn this instant: everything the drawing needs, from its act and the time in it. */
export function poseOf(b: Blob, still = false): Pose {
  const t = b.at;
  const blinking = b.blink < 0 && b.blink > -BLINK_MS;
  const front = b.dir * b.size * PIVOT;
  switch (b.act) {
    case "walk":
    case "enter":
    case "leave":
    case "assist": {
      const fast = b.act === "assist" || b.act === "leave";
      const g = gait(b.phase, fast ? 4.5 : 3.5);
      const air = b.phase > 0.18 && b.phase < 0.7 ? Math.sin(((b.phase - 0.18) / 0.52) * Math.PI) : 0;
      return { ...STAND, ...g, rot: b.dir * (0.05 + (fast ? 0.07 : 0.03) * air), pivot: 0, eyes: blinking ? "shut" : b.act === "assist" ? "wide" : "open", look: b.dir * 0.7 };
    }
    case "pause":
      return { ...STAND, look: still ? 0.35 : b.dir * 0.4 };
    case "trip": {
      if (t < 140) {
        const u = ease(t / 140);
        return { ...STAND, rot: b.dir * 0.3 * u, pivot: front, lift: 2 * Math.sin(u * Math.PI), eyes: "wide", look: b.dir, mouth: "o" };
      }
      if (t < TRIP_LAND) {
        const u = easeIn((t - 140) / (TRIP_LAND - 140));
        return { ...STAND, rot: b.dir * (0.3 + (FALLEN + 0.06 - 0.3) * u), pivot: front, eyes: "wide", look: b.dir, mouth: "o", sx: 0.96, sy: 1.05 };
      }
      const u = (t - TRIP_LAND) / (TRIP_MS - TRIP_LAND);
      const bounce = Math.sin(clamp(u, 0, 1) * Math.PI) * 0.12 * (1 - u);
      const squash = Math.sin(clamp(u * 2, 0, 1) * Math.PI);
      const flat = ease(clamp(u, 0, 1));
      return { ...STAND, rot: b.dir * (FALLEN + 0.06 - 0.06 * flat - bounce), pivot: front, sx: 1 - 0.2 * flat - 0.1 * squash, sy: 1 + 0.08 * flat + 0.06 * squash, eyes: "squeeze", look: b.dir };
    }
    case "down":
      // flat on its face: thinner across (now upright) and a little longer along the ground
      return { ...STAND, rot: b.dir * FALLEN, pivot: front, sx: 0.8, sy: 1.08, eyes: "squeeze", look: b.dir, mark: "sweat" };
    case "rise": {
      const u = clamp(t / RISE_MS, 0, 1);
      const k = backOut(u);
      const land = seg(t, RISE_MS * 0.7, RISE_MS);
      const squash = Math.sin(land * Math.PI) * 0.1;
      const flat = 1 - ease(seg(t, 0, RISE_MS * 0.5));
      return { ...STAND, rot: b.dir * FALLEN * (1 - k), pivot: front, sx: 1 - 0.2 * flat + squash, sy: 1 + 0.08 * flat - squash, eyes: u < 0.45 ? "squeeze" : "open", look: b.dir * 0.4 };
    }
    case "notice": {
      if (t < NOTICE_BEAT) return { ...STAND, look: b.dir * ease(t / NOTICE_BEAT) };
      const u = seg(t, NOTICE_BEAT, NOTICE_BEAT + 300);
      const hop = Math.sin(u * Math.PI);
      return { ...STAND, lift: 5 * hop, sx: 1 - 0.06 * hop, sy: 1 + 0.08 * hop, eyes: "wide", look: b.dir, mark: "alert" };
    }
    case "push": {
      const lean = ease(seg(t, 0, PUSH_LIFT));
      const release = seg(t, PUSH_MS - 260, PUSH_MS);
      const hop = Math.sin(release * Math.PI);
      const effort = t > PUSH_LIFT && t < PUSH_MS - 260 ? 0.025 * Math.sin(t / 45) : 0;
      return {
        ...STAND,
        rot: b.dir * (0.24 * lean * (1 - release)),
        pivot: front,
        sx: 1 + 0.08 * lean * (1 - release) + effort,
        sy: 1 - 0.08 * lean * (1 - release),
        lift: 5 * hop,
        eyes: release > 0 ? "happy" : "squeeze",
        look: b.dir,
      };
    }
    case "blush": {
      const cheeks = seg(t, 180, 600) * (1 - 0.6 * seg(t, BLUSH_MS - 500, BLUSH_MS));
      if (t < 180) {
        const u = Math.sin((t / 180) * Math.PI * 0.5);
        return { ...STAND, sx: 1 + 0.12 * u, sy: 1 - 0.15 * u, eyes: "happy", mouth: "smile", cheeks };
      }
      if (t < 640) {
        const u = (t - 180) / 460;
        const st = Math.abs(Math.cos(u * Math.PI)) * 0.1;
        return { ...STAND, lift: 9 * Math.sin(u * Math.PI), sx: 1 - st * 0.7, sy: 1 + st, eyes: "happy", mouth: "smile", cheeks };
      }
      if (t < 780) {
        const u = Math.sin(((t - 640) / 140) * Math.PI);
        return { ...STAND, sx: 1 + 0.13 * u, sy: 1 - 0.14 * u, eyes: "happy", mouth: "smile", cheeks };
      }
      if (t < 1120) {
        const u = (t - 780) / 340;
        return { ...STAND, lift: 4 * Math.sin(u * Math.PI), eyes: "happy", mouth: "smile", cheeks };
      }
      const sway = Math.sin((t - 1120) / 160) * 0.04 * (1 - seg(t, 1120, BLUSH_MS));
      return { ...STAND, rot: sway, eyes: "happy", mouth: "smile", cheeks };
    }
    case "rest":
      return still && b.happy
        ? { ...STAND, sx: 1.05, sy: 0.94, eyes: "happy", mouth: "smile", cheeks: 0.45 }
        : { ...STAND, sx: 1.05, sy: 0.94 };
    case "yawn": {
      const up = seg(t, 0, 320);
      const down = seg(t, 1250, YAWN_MS);
      const k = ease(up) * (1 - ease(down));
      return { ...STAND, sx: 1.05 - 0.09 * k, sy: 0.94 + 0.15 * k, eyes: t < 1250 ? "shut" : "sleepy", mouth: t > 260 && t < 1300 ? "yawn" : "none" };
    }
    case "look": {
      const l = t < 420 ? -ease(t / 420) : t < 950 ? -1 + 2 * ease((t - 420) / 530) : 1 - ease(clamp((t - 950) / 550, 0, 1));
      return { ...STAND, sx: 1.05, sy: 0.94, look: l };
    }
    case "sit":
      return { ...STAND, sx: 1.1, sy: 0.86, eyes: "sleepy" };
  }
}

/** A short text of the scene for tests and the e2e attributes: "walk:n:build down:n:test". */
export const actsOf = (s: Scene) => s.blobs.map((b) => `${b.act}:${b.key}`).join(" ");
