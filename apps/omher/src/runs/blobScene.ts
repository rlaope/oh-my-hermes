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
//   it sits, sad              the node stays failed and no help came (it got up by itself after DOWN_MAX)
//   it walks away             the node was cancelled, or is gone
//   one or two blobs resting  nothing is running: the last one or two nodes that finished, else one idle blob
//   faint aura, rising motes  at least one node is running and the room is large; more of them with more running nodes
//                             (capped at AURA_LEVELS)
//   a sprout on the ground    a node that is done, one each (from the node data: as many as are done, while the width
//                             has room); it pops where its blob finished when the scene saw it finish
//   they gather, hop together the whole plan got done while the scene watched (once per settle)
//   the others look at one    the plan settled with a failure while the scene watched: at the one that fell
//   a glance                  a blob's eyes turn to a fall, a helper running past or a sprout coming up nearby
// Nothing here is invented: a blob without a node is only the idle one, or a helper that comes for a retry when no
// other blob is free to.
import { OUTCOME_STATE, TASK_STATE, type NodeState, type RunNode } from "../lib/runs";

/** Free height (px) under the panel's content from which the scene shows: GAP of clear room under the content plus
 *  the 136px the tallest beat needs (a helper's "!" over a hop, or a heart rising from a blush, over a 30px blob). */
export const SHOW_MIN = 200;
/** Free height from which the aura and the rising motes show: the motes rise about 200px before they fade out, and
 *  must be gone before they reach the clear room under the content. */
export const AURA_MIN = 340;
/** Clear room always kept between the content's last line and the top of the scene. */
export const GAP = 64;
/** The scene is never taller than this, however much room there is: the motes and the aura reach this high. */
export const MAX_H = 440;
/** Narrower than this, there is no scene. */
export const MIN_W = 160;
export const MAX_BLOBS = 6;
/** Blobs of finished nodes that stay to rest: the newest ones. */
export const MAX_RESTING = 2;
export const MAX_PARTICLES = 24;
export const MAX_MOTES = 16;
/** The aura's strength follows the running nodes up to this many. */
export const AURA_LEVELS = 4;
/** The body colours: the bots' faces' palette (assets/avatars/face-*.svg) as four gradient pairs, top left to bottom
 *  right, none of them a face's own and all four apart at a glance: pink, violet, periwinkle, sky. */
export const FAMILY: [string, string][] = [
  ["#f07cc4", "#d33c8d"],
  ["#be79d0", "#8f7ff0"],
  ["#8f7ff0", "#5fb6e8"],
  ["#a9dcf6", "#5fb6e8"],
];
export const TINTS = FAMILY.length;
/** Sprouts: the gap between two (px at scale 1; they never shrink: a room with no slot left gets no more), their own
 *  cap, their pop, when a finished blob's sprout pops (after its blush's hops), and their occasional sway (one at a
 *  time, on a timer, so a scene at rest stays at rest). */
export const SPROUT_GAP = 24;
/** A resting blob's next gesture (a yawn, a look around) comes after this long: a scene at rest is calm. */
const REST_GESTURE: [number, number] = [6000, 14000];
export const MAX_SPROUTS = 24;
export const SPROUT_POP = 480;
export const SPROUT_AT = 1200;
export const SWAY_MS = 1100;
const SWAY_EVERY: [number, number] = [12000, 24000];
/** A resting blob's gestures (a yawn, a look around), and a step aside off a sprout: one at a time in a scene, and no
 *  sprout sways meanwhile. */
const GESTURES = new Set<Act>(["yawn", "look"]);
const gesturing = (b: Blob) => GESTURES.has(b.act) || (b.role === "rest" && b.act === "walk");
/** The slow motions of a scene at rest (a yawn, a look around, a sway) are drawn about 15 times a second, not every
 *  frame: the next step is a timer this long. */
export const GENTLE_MS = 66;
/** A glance: how long the eyes stay turned, how near an event has to be, and the rest before the next one. */
export const GLANCE_MS = 900;
/** How far a glance turns the eyes: the pose's look this far gives a pupil travel of a third of the eye spacing
 *  (blobDraw.ts moves the eyes 0.075 of the body's width per unit of look, and they sit 0.33 of it apart). */
export const GLANCE_LOOK = 1.47;
const GLANCE_R = 170;
const GLANCE_NEAR = 70;
const GLANCE_COOL = 2500;
/** The endings: the longest wait for the last beats to finish, the longest gather, the hop together, the motes of
 *  its one burst, and how long the others look at a blob whose node failed the plan. */
const ENDING_WAIT = 4000;
const GATHER_MAX = 3200;
export const CHEER_MS = 760;
export const BURST = 12;
export const LOOK_SAD_MS = 1800;
const rgbOf = (hex: string) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
/** Each colour's mean, to tell how far apart two of them look. */
const MEAN = FAMILY.map(([a, b]) => rgbOf(a).map((v, i) => (v + rgbOf(b)[i]) / 2));
const apart = (i: number, j: number) => Math.hypot(...MEAN[i].map((v, k) => v - MEAN[j][k]));
/** The aura's strength for n running nodes: 0.4 for one, up to 1 for AURA_LEVELS or more, 0 for none. */
export const auraOf = (running: number) => (running <= 0 ? 0 : 0.4 + (0.6 * (Math.min(running, AURA_LEVELS) - 1)) / (AURA_LEVELS - 1));

export type Tier = "none" | "blobs" | "aura";
/** Once shown, the scene (and the aura) stay until the room is this much under their threshold, so a room that
 *  hovers about a threshold does not make them flicker. */
export const HYST = 10;
/** The tier for a free height, given the tier the room had: it takes SHOW_MIN (AURA_MIN) to come, and the room has to
 *  fall HYST under it to go. */
export function tierOf(free: number, w = Infinity, prev: Tier = "none"): Tier {
  if (w < MIN_W) return "none";
  if (free < (prev === "none" ? SHOW_MIN : SHOW_MIN - HYST)) return "none";
  return free >= (prev === "aura" ? AURA_MIN - HYST : AURA_MIN) ? "aura" : "blobs";
}
/** The scene's own height for a free height: 0 when it does not show. */
export const sceneHeight = (free: number, w = Infinity, tier: Tier = tierOf(free, w)) => (tier === "none" ? 0 : Math.min(MAX_H, Math.floor(free - GAP)));
/** How large the blobs are for the room: 1 (28-32px) at SHOW_MIN, growing to 1.5 (42-48px) from 520px of free height. */
export const scaleOf = (free: number) => Math.min(1.5, Math.max(1, 1 + (free - SHOW_MIN) / 640));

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

/** The settled outcomes that are a fall: those the run adapters (lib/runs.ts) turn into a failed or blocked node, or
 *  into one sent back to wait for a retry. A dag's `failed`, `blocked` and `retry`; a delegate task's `failed`,
 *  `error`, `timeout` and `stalled`; and the bridge's `no result`, a CLI sub-run it marks failed. Never `parked`,
 *  `cancelled`, `interrupted` or `stopped`: those are not falls. */
export const FALL_OUTCOMES: ReadonlySet<string> = new Set([
  ...Object.entries(OUTCOME_STATE)
    .filter(([, st]) => st === "failed" || st === "blocked" || st === "waiting")
    .map(([o]) => o),
  ...Object.entries(TASK_STATE)
    .filter(([, st]) => st === "failed" || st === "blocked")
    .map(([o]) => o),
  "no result",
]);
export function sceneNodes(nodes: RunNode[]): SceneNode[] {
  return nodes.map((n) => ({
    id: n.id,
    state: n.state,
    attempts: n.attempts.length,
    falls: n.attempts.filter((a) => FALL_OUTCOMES.has(a.outcome)).length,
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
  | "sit" // parked
  | "mope" // its node failed and nothing came for it: got up by itself, sits sadly
  | "gather" // the whole plan is done: walking in toward the others
  | "cheer"; // the whole plan is done: one hop together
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
  /** Body width, px: `base` (28-32) times the room's scale. */
  size: number;
  base: number;
  /** While it runs to help: px a hop carries it, and ms a hop takes (set so it arrives in about ASSIST_MS). */
  stride: number;
  cadence: number;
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
  /** What a blob stepping aside (off a sprout) goes back to once there. */
  settle: Act | null;
  /** A glance: where its eyes turn (px along the ground, or following the blob `gazeKey`), for how long (ms left of
   *  `gazeLen`), and how long before it glances again. Eyes only. */
  gazeX: number;
  gazeKey: string | null;
  gazeFor: number;
  gazeLen: number;
  gazeCool: number;
}

/** A keepsake of a finished node: a small sprout where its blob finished, in its colour; one per done node. */
export interface Sprout {
  node: string;
  /** Its place along the ground: a slot of SPROUT_GAP (scaled); slots past the room's width are not used. */
  slot: number;
  tint: number;
  /** ms into its pop out of the ground (SPROUT_POP or more: grown; one seen already done is grown at once). */
  pop: number;
  /** ms into a sway, or -1 when still. */
  sway: number;
}

/** The plan settled: everything done (the blobs gather and hop once together, one burst of motes), or with a failure
 *  (the others turn and look at the one that fell). Once per settle the scene sees happen. */
export interface Ending {
  kind: "done" | "failed";
  phase: "wait" | "gather" | "cheer" | "look";
  /** ms in this phase. */
  at: number;
  /** The blobs that take part (done), or the one looked at (failed). */
  with: string[];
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
  /** The blobs' scale for the room (scaleOf). */
  scale: number;
  sprouts: Sprout[];
  /** ms until one sprout sways. */
  swayIn: number;
  /** Nodes seen finishing whose sprout is still to pop (after their blob's blush and hop). */
  due: string[];
  ending: Ending | null;
}

// ---------------------------------------------------------------------------------------------------------- timing
/** One hop of a walk, of a blob leaving, and of a helper's run. */
export const HOP = 480;
export const HOP_FAST = 280;
export const HOP_RUN = 230;
/** The quickest run: a stride of at most RUN_STRIDE body widths, at most every HOP_RUN_MIN ms. */
export const HOP_RUN_MIN = 120;
export const RUN_STRIDE = 0.85;
/** A helper's run takes about this long; across a very wide room, where that would take strides longer than
 *  RUN_STRIDE, it takes longer instead (about 2.2s across the widest panel). */
export const ASSIST_MS = 1500;
// px a hop carries a blob at scale 1 (they grow with the blob): a walker about 19px/s, one leaving about 54px/s
const STEP = 9;
const STEP_FAST = 15;
export const TRIP_MS = 720;
const TRIP_LAND = 440;
/** The helper's beat: it stands still for NOTICE_BEAT ms before the "!" (the pause before it reacts). */
export const NOTICE_MS = 950;
export const NOTICE_BEAT = 480;
export const PUSH_MS = 1150;
const PUSH_LIFT = 320;
/** Being helped up: turning upright, then a bounce on landing. */
export const RISE_MS = 900;
const RISE_UP = 600;
/** A fallen blob's eyes are X for this long, then squeezed shut with a sweat drop. */
export const DIZZY_MS = 1400;
/** A fallen blob no help has reached by then gets up by itself: no blob lies there for good. */
export const DOWN_MAX = 9000;
/** The most time one step moves the scene, whatever the caller passes (a laptop waking, a stalled tab): longer than
 *  any wait the scene sets, so a timer that woke it still fires. */
export const MAX_DT = 12_000;
export const BLUSH_MS = 2600;
export const YAWN_MS = 1700;
export const LOOK_MS = 1500;
const BLINK_MS = 130;
const MARGIN = 22;
/** Height of a body over its width. */
export const TALL = 0.9;
/** Where a falling blob turns: its front edge, as a share of its half-width. */
export const PIVOT = 0.9;
/** It lies flat on its face, a quarter turn over. */
export const FALLEN = Math.PI / 2;
/** Its body while it lies: thin across (now upright) and long along the ground, a flat pancake. */
export const LIE_SX = 0.56;
export const LIE_SY = 1.22;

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

const MOVING = new Set<Act>(["walk", "enter", "leave", "trip", "notice", "assist", "push", "rise", "blush", "yawn", "look", "gather", "cheer"]);
/** Acts a blob is not taken out of by the reconcile (it finishes them first). */
const BUSY = new Set<Act>(["trip", "notice", "assist", "push", "rise", "blush", "leave", "gather", "cheer"]);
const FAILED = (s: NodeState) => s === "failed" || s === "blocked";

const keyOf = (node: string) => `n:${node}`;

/** A new blob's colour: the one fewest of the blobs on screen wear; among those, the one that looks farthest from the
 *  colours on screen; then the first from its key's hash on. Blobs together differ, the same scene gives the same
 *  colours, and a blob keeps its colour for its whole life (a fall and a help too). */
function pickTint(b: Blob, others: Blob[]): number {
  const on = others.filter((o) => o !== b).map((o) => o.tint);
  const used = Array.from({ length: TINTS }, (_, i) => on.filter((t) => t === i).length);
  const far = (t: number) => (on.length ? Math.min(...on.map((o) => apart(t, o))) : 0);
  const first = (hash(b.key) >>> 7) % TINTS;
  let best = first;
  for (let i = 1; i < TINTS; i++) {
    const t = (first + i) % TINTS;
    if (used[t] < used[best] || (used[t] === used[best] && far(t) > far(best) + 1e-9)) best = t;
  }
  return best;
}
/** Puts a new blob on the scene in the least used colour. */
function spawn(s: Pick<Scene, "blobs">, b: Blob): Blob {
  b.tint = pickTint(b, s.blobs);
  s.blobs.push(b);
  return b;
}
const IDLE = "idle";

function newBlob(key: string, node: string | null, role: Role, act: Act, x: number, r: Rand, scale = 1): Blob {
  const h = hash(key);
  const base = 28 + ((h >>> 3) % 5);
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
    size: base * scale,
    base,
    stride: 0,
    cadence: HOP_RUN,
    tint: (h >>> 7) % TINTS,
    phase: 0,
    wait: Infinity,
    blink: between(r, 1800, 4200),
    aid: null,
    happy: false,
    resume: null,
    settle: null,
    gazeX: 0,
    gazeKey: null,
    gazeFor: 0,
    gazeLen: 0,
    gazeCool: 0,
  };
}

const bodyH = (b: Pick<Blob, "size">) => b.size * TALL;
/** Where a walker may go: far enough from the edges that a fall forward stays inside the scene. */
const roam = (w: number, size = 32) => {
  const m = MARGIN + size * 1.4;
  return [m, Math.max(m + 1, w - m)] as const;
};
/** Its size over a 28px blob's: hops and steps grow with it. */
const kOf = (b: Pick<Blob, "size">) => b.size / 28;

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
  // and a node sent back to wait after a fall keeps its blob, standing, until it runs again
  for (const n of nodes) if (!out.some((w) => w.node === n) && n.state === "waiting" && n.falls > 0 && has.has(keyOf(n.id))) out.push({ node: n, kind: "retrying" });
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
    scale: scaleOf(input.free),
    sprouts: [],
    swayIn: SWAY_EVERY[0],
    due: [],
    ending: null,
  };
}

/** Evenly spread places for n blobs, with a little jitter (none when still). */
function spread(n: number, w: number, r: Rand | null, scale: number): number[] {
  const [a, b] = roam(w, 32 * scale);
  return Array.from({ length: n }, (_, i) => clamp(a + ((b - a) * (i + 0.5)) / n + (r ? between(r, -12, 12) : 0), a, b));
}

function standing(want: Want, x: number, r: Rand, still: boolean, scale: number): Blob {
  const n = want.node;
  if (want.kind === "worker") {
    const b = newBlob(keyOf(n.id), n.id, "worker", "pause", x, r, scale);
    b.wait = still ? Infinity : between(r, 150, 900);
    return b;
  }
  if (want.kind === "fallen") {
    // it lies there; in a moving scene its timer runs from now (the X beat, then up by itself at DOWN_MAX)
    const b = newBlob(keyOf(n.id), n.id, "worker", "down", x, r, scale);
    b.wait = still ? Infinity : DIZZY_MS;
    return b;
  }
  if (want.kind === "parked") return newBlob(keyOf(n.id), n.id, "worker", "sit", x, r, scale);
  if (want.kind === "retrying") return newBlob(keyOf(n.id), n.id, "worker", "pause", x, r, scale);
  const b = newBlob(keyOf(n.id), n.id, "rest", "rest", x, r, scale);
  b.happy = true;
  b.wait = still ? Infinity : between(r, 1500, 5000);
  return b;
}

function idleBlob(x: number, r: Rand, still: boolean, scale: number): Blob {
  const b = newBlob(IDLE, null, "rest", "rest", x, r, scale);
  b.wait = still ? Infinity : between(r, 1200, 4000);
  return b;
}

/** The scene laid out from the nodes alone: where a scene starts, and the whole of a still one. */
function placed(input: SceneInput, rand: Rand, prev: Scene | null, tier: Tier): Scene {
  // a still scene takes nothing from the random source: it is the same scene every time it is laid out
  const r: Rand = input.still ? () => 0.5 : rand;
  const h = sceneHeight(input.free, input.w, tier);
  const want = wanted(input.nodes, new Set());
  const n = Math.max(1, want.length);
  const scale = scaleOf(input.free);
  const xs = spread(n, input.w, input.still ? null : r, scale);
  // a still scene faces every blob the same way and draws it from its state alone
  const blobs = want.length ? want.map((w, i) => standing(w, xs[i], r, input.still, scale)) : [idleBlob(xs[0], r, input.still, scale)];
  if (input.still) for (const b of blobs) b.dir = 1;
  blobs.forEach((b, i) => (b.tint = pickTint(b, blobs.slice(0, i))));
  const running = input.nodes.filter((x) => x.state === "running").length;
  const goal = tier === "aura" ? auraOf(running) : 0;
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
    scale,
    sprouts: [],
    swayIn: between(r, SWAY_EVERY[0], SWAY_EVERY[1]),
    due: [],
    ending: null,
  };
  // the sprouts of the nodes already done, grown: a panel opened on a half-done plan shows them at once, no popping
  growSprouts(s, input.nodes);
  for (const sp of s.sprouts) sp.pop = SPROUT_POP;
  // and nobody laid out standing on one
  for (const b of s.blobs) {
    const x = clearOf(s, b);
    if (x !== null) b.x = b.goal = x;
  }
  s.wake = input.still ? null : wakeOf(s);
  return s;
}

// ---------------------------------------------------------------------------------------------------------- sprouts
/** How large a sprout is for the room: 12px tall at scale 1, 16px at 1.5. */
export const sproutSize = (scale: number) => 12 + 8 * (scale - 1);
const SPROUT_MARGIN = 18;
const sproutGap = (scale: number) => SPROUT_GAP * (sproutSize(scale) / 12);
/** The ground the blobs and the sprouts stand on (lane 0 at the front, each lane 3px further back): one sprout's
 *  height and 4px above the panel's bottom edge, so nothing standing on it is ever cut by that edge. Particles start
 *  from it too. */
export const groundY = (s: Pick<Scene, "h" | "scale">, lane = 0) => s.h - sproutSize(s.scale) - 4 - lane * 3;
/** How many sprouts the room has a place for (never more than MAX_SPROUTS). */
export const sproutSlots = (w: number, scale: number) => Math.max(0, Math.min(MAX_SPROUTS, Math.floor((w - 2 * SPROUT_MARGIN) / sproutGap(scale))));
/** A sprout's place along the ground, px. */
export const sproutX = (sp: Pick<Sprout, "slot">, s: Pick<Scene, "w" | "scale">) => SPROUT_MARGIN + sproutGap(s.scale) * (sp.slot + 0.5);

/** The free slot nearest to `pref` (the lower one on a tie), or null when every slot is taken. */
function nearestSlot(pref: number, used: Set<number>, count: number): number | null {
  for (let d = 0; d < count; d++) for (const i of [pref - d, pref + d]) if (i >= 0 && i < count && !used.has(i)) return i;
  return null;
}

/** One sprout per done node, from the node data: those no longer done (a rerun) or gone (another plan) lose theirs,
 *  those done get one in a free slot, the earliest finished first, while there is room. A node seen finishing pops
 *  its sprout where its blob is, once the blob's blush has hopped; any other comes up grown, in a slot of its own. */
function growSprouts(s: Scene, nodes: SceneNode[]): Sprout[] {
  const count = sproutSlots(s.w, s.scale);
  const done = nodes.filter((n) => n.state === "done").sort((a, b) => (a.ended ?? 0) - (b.ended ?? 0) || (a.id < b.id ? -1 : 1));
  const ids = new Set(done.map((n) => n.id));
  s.sprouts = s.sprouts.filter((sp) => ids.has(sp.node) && sp.slot < count);
  s.due = s.due.filter((id) => ids.has(id));
  const popped: Sprout[] = [];
  for (const n of done) {
    if (s.sprouts.length >= count) break;
    if (s.sprouts.some((sp) => sp.node === n.id)) continue;
    const b = s.blobs.find((x) => x.key === keyOf(n.id));
    const due = s.due.includes(n.id);
    // its blob is still blushing: the sprout comes once the hops are over
    if (due && b && b.act === "blush" && b.at < SPROUT_AT) continue;
    const used = new Set(s.sprouts.map((sp) => sp.slot));
    const pref = due && b ? Math.round((b.x - SPROUT_MARGIN) / sproutGap(s.scale) - 0.5) : (hash(n.id) >>> 3) % Math.max(1, count);
    const slot = nearestSlot(Math.min(count - 1, Math.max(0, pref)), used, count);
    if (slot === null) break;
    const sp: Sprout = { node: n.id, slot, tint: b ? b.tint : (hash(keyOf(n.id)) >>> 7) % TINTS, pop: due ? 0 : SPROUT_POP, sway: -1 };
    s.sprouts.push(sp);
    if (due) {
      s.due = s.due.filter((id) => id !== n.id);
      popped.push(sp);
    }
  }
  return popped;
}

function swaySprouts(s: Scene, dt: number, r: Rand) {
  for (const sp of s.sprouts) {
    if (sp.pop < SPROUT_POP) sp.pop = Math.min(SPROUT_POP, sp.pop + dt);
    if (sp.sway >= 0) sp.sway = sp.sway + dt >= SWAY_MS ? -1 : sp.sway + dt;
  }
  const grown = s.sprouts.filter((sp) => sp.pop >= SPROUT_POP);
  if (!grown.length || s.sprouts.some((sp) => sp.sway >= 0)) return;
  s.swayIn -= dt;
  if (s.swayIn > 0) return;
  // not while a blob gestures: one small thing at a time
  if (s.blobs.some(gesturing)) return void (s.swayIn = between(r, 1500, 3000));
  grown[Math.floor(r() * grown.length)].sway = 0;
  s.swayIn = between(r, SWAY_EVERY[0], SWAY_EVERY[1]);
}

/** The acts a blob stays in for a while, standing still: it must not stand on a sprout in one. */
const SETTLED = new Set<Act>(["rest", "sit", "mope"]);
/** Where a blob standing on a sprout goes to stand clear of every sprout (and of the other blobs), the nearest spot in
 *  the roaming room; null when it stands clear already, or there is no such spot. */
function clearOf(s: Scene, b: Blob): number | null {
  if (!s.sprouts.length) return null;
  // the leaves reach 0.6 of a sprout's height either side of its stem
  const half = sproutSize(s.scale) * 0.6;
  const onSprout = (x: number) => s.sprouts.some((sp) => Math.abs(sproutX(sp, s) - x) < b.size / 2 + half + 3);
  if (!onSprout(b.x)) return null;
  const [a, z] = roam(s.w, b.size);
  const crowded = (x: number) => s.blobs.some((o) => o !== b && o.act !== "leave" && Math.abs(o.x - x) < (o.size + b.size) * 0.45);
  for (let d = 4; d < s.w; d += 4)
    for (const x of [b.x - d, b.x + d]) if (x >= a && x <= z && !onSprout(x) && !crowded(x)) return x;
  return null;
}

// ---------------------------------------------------------------------------------------------------------- glances
/** Blobs that can turn their eyes: those standing, walking, resting or sitting (not one falling, lying or busy). */
const GLANCERS = new Set<Act>(["walk", "pause", "rest", "enter", "sit", "mope", "look"]);
/** The blobs near `x` turn their eyes to it (or follow the blob `key`) for a beat; one glance at a time each, then a
 *  rest before the next. */
function glance(s: Scene, x: number, key: string | null, from: Blob | null, near = GLANCE_R) {
  for (const b of s.blobs) {
    if (b === from || (key && b.key === key) || !GLANCERS.has(b.act) || b.gazeFor > 0 || b.gazeCool > 0) continue;
    if (Math.abs(b.x - x) > near * s.scale) continue;
    look(b, x, key, GLANCE_MS);
  }
}
function look(b: Blob, x: number, key: string | null, ms: number) {
  b.gazeX = x;
  b.gazeKey = key;
  b.gazeFor = b.gazeLen = ms;
}
function gazeStep(b: Blob, s: Scene, dt: number) {
  if (b.gazeFor > 0) {
    const o = b.gazeKey ? s.blobs.find((x) => x.key === b.gazeKey) : undefined;
    if (o) b.gazeX = o.x;
    b.gazeFor = Math.max(0, b.gazeFor - dt);
    if (b.gazeFor === 0) b.gazeCool = GLANCE_COOL;
  } else if (b.gazeCool > 0) b.gazeCool = Math.max(0, b.gazeCool - dt);
}

// ---------------------------------------------------------------------------------------------------------- endings
/** How the plan stands: "done" (every node done, or failed and repaired), "failed" (nothing left to run and a failure
 *  nobody repaired), or null (something runs, waits or is parked; or no node; or only cancelled ones). */
export function settledOf(nodes: Pick<SceneNode, "id" | "state" | "repairOf">[]): "done" | "failed" | null {
  if (!nodes.length || nodes.some((n) => n.state === "running" || n.state === "waiting" || n.state === "parked")) return null;
  const repaired = (n: Pick<SceneNode, "id">) => {
    const fixes = nodes.filter((m) => m.repairOf === n.id);
    return fixes.length > 0 && fixes.every((m) => m.state === "done");
  };
  if (nodes.some((n) => FAILED(n.state) && !repaired(n))) return "failed";
  return nodes.every((n) => n.state === "done" || (FAILED(n.state) && repaired(n))) ? "done" : null;
}

const GATHERERS = new Set<Act>(["walk", "pause", "rest", "look", "yawn", "enter"]);
const BEATS = new Set<Act>(["blush", "rise", "trip", "notice", "assist", "push"]);

function endingStep(s: Scene, dt: number, r: Rand) {
  const e = s.ending;
  if (!e) return;
  e.at += dt;
  const at = new Map(s.blobs.map((b) => [b.key, b]));
  if (e.kind === "failed") {
    const target = at.get(e.with[0]);
    if (!target) return void (s.ending = null);
    if (e.phase === "wait") {
      // once it has fallen (or was already sitting sadly): the others turn and look at it for a moment
      if (!((target.act === "down" && target.at >= 500) || target.act === "mope" || e.at >= ENDING_WAIT)) return;
      const others = s.blobs.filter((b) => b !== target && GLANCERS.has(b.act));
      // nobody else on the scene: nothing to play
      if (!others.length) return void (s.ending = null);
      for (const b of others) {
        b.dir = target.x >= b.x ? 1 : -1;
        look(b, target.x, target.key, LOOK_SAD_MS);
      }
      e.phase = "look";
      e.at = 0;
    } else if (e.at >= LOOK_SAD_MS) s.ending = null;
    return;
  }
  if (e.phase === "wait") {
    // the last beats first (the last node's blush, a help still under way)
    if (s.blobs.some((b) => BEATS.has(b.act)) && e.at < ENDING_WAIT) return;
    const who = s.blobs.filter((b) => GATHERERS.has(b.act)).sort((a, b) => a.x - b.x);
    if (!who.length) return void (s.ending = null);
    const [lo, hi] = roam(s.w, 32 * s.scale);
    const gap = Math.max(...who.map((b) => b.size)) * 1.15;
    const span = gap * (who.length - 1);
    const mid = Math.min(hi - span / 2, Math.max(lo + span / 2, who.reduce((a, b) => a + b.x, 0) / who.length));
    who.forEach((b, i) => {
      b.goal = mid - span / 2 + gap * i;
      b.dir = b.goal >= b.x ? 1 : -1;
      setAct(b, "gather");
    });
    e.with = who.map((b) => b.key);
    e.phase = "gather";
    e.at = 0;
    return;
  }
  const crew = e.with.map((k) => at.get(k)).filter((b): b is Blob => !!b && (b.act === "gather" || b.act === "cheer"));
  if (!crew.length) return void (s.ending = null);
  if (e.phase === "gather") {
    if (crew.some((b) => Math.abs(b.goal - b.x) > 0.5) && e.at < GATHER_MAX) return;
    // they face the middle and hop once, together
    const mid = crew.reduce((a, b) => a + b.x, 0) / crew.length;
    for (const b of crew) {
      b.dir = mid >= b.x ? 1 : -1;
      setAct(b, "cheer");
    }
    e.phase = "cheer";
    e.at = 0;
    return;
  }
  if (e.at - dt < CHEER_MS * 0.4 && e.at >= CHEER_MS * 0.4) {
    // one burst of motes from the middle of the group, as they reach the top of the hop
    const mid = crew.reduce((a, b) => a + b.x, 0) / crew.length;
    const top = Math.max(...crew.map((b) => bodyH(b)));
    for (let i = 0; i < BURST; i++)
      add(s, { kind: "mote", x: mid + between(r, -1, 1) * crew.length * 14 * s.scale, y: top * between(r, 0.6, 1.1), vx: between(r, -14, 14), vy: s.h * between(r, 0.22, 0.3), age: 0, life: between(r, 2200, 3200), r: between(r, 1.2, 2.4), s: r() * 6.28 });
  }
  if (e.at < CHEER_MS) return;
  for (const b of crew) {
    setAct(b, "rest");
    b.wait = between(r, ...REST_GESTURE);
  }
  s.ending = null;
}

function centre(blobs: Blob[], w: number): number {
  const ws = blobs.filter((b) => b.role === "worker" && b.act !== "down" && b.act !== "leave");
  return ws.length ? ws.reduce((a, b) => a + b.x, 0) / ws.length : w / 2;
}

/** The footprint of a fallen blob along the ground: from its front foot to where its head lies. */
export function lyingSpan(b: Pick<Blob, "x" | "dir" | "size">): [number, number] {
  const pivot = b.x + b.dir * (b.size / 2) * LIE_SX * PIVOT;
  const head = pivot + b.dir * bodyH(b) * LIE_SY;
  return [Math.min(pivot, head), Math.max(pivot, head)];
}
/** Where a helper stands to lift a fallen blob: by its head or by its back, on the side the helper comes from (it never
 *  walks through the fallen one), or the other side when that one has no room. */
function besideHead(helper: Blob, down: Blob, w: number): number {
  const pivot = down.x + down.dir * (down.size / 2) * LIE_SX * PIVOT;
  const head = pivot + down.dir * (bodyH(down) * LIE_SY + helper.size / 2 + 1);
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
  const [a, z] = roam(s.w, 32 * s.scale);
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
  // out past its own width, where it is taken off the scene
  b.goal = b.x < w / 2 ? -b.size - 20 : w + b.size + 20;
  b.dir = b.goal > b.x ? 1 : -1;
  b.aid = null;
  setAct(b, "leave");
}
function enterFrom(b: Blob, w: number, r: Rand, goal?: number) {
  // the roaming room of a blob its size
  // toward a goal: in by the nearer edge
  const left = goal === undefined ? r() < 0.5 : goal < w / 2;
  b.x = left ? -b.size : w + b.size;
  const [a, z] = roam(w, b.size);
  b.goal = goal ?? clamp(left ? between(r, a, a + 120) : between(r, z - 120, z), a, z);
  b.dir = b.goal > b.x ? 1 : -1;
  setAct(b, "enter");
}

/** One step of the scene. `dt` is the ms since the previous step (0 for the first). */
export function step(prev: Scene | null, input: SceneInput, dt: number, r: Rand): Scene {
  // whatever the caller passes, time moves forward by at most MAX_DT in one step
  dt = Math.min(MAX_DT, Math.max(0, Number.isFinite(dt) ? dt : 0));
  const tier = tierOf(input.free, input.w, prev?.tier ?? "none");
  if (tier === "none") return empty(input, prev);
  // a still scene is the nodes laid out; a scene that just got room (or just changed between still and moving)
  // starts from the nodes as they are, with no beats for what happened before it was on screen
  if (input.still || !prev || prev.tier === "none" || prev.still) return placed(input, r, prev, tier);

  const s: Scene = {
    ...prev,
    w: input.w,
    h: sceneHeight(input.free, input.w, tier),
    tier,
    t: prev.t + dt,
    blobs: prev.blobs.map((b) => ({ ...b })),
    particles: prev.particles.map((p) => ({ ...p })),
    scale: scaleOf(input.free),
  };
  // a room that grew or shrank: the blobs grow or shrink with it over half a second
  for (const b of s.blobs) b.size += (b.base * s.scale - b.size) * Math.min(1, dt / 500);
  const byKey = () => new Map(s.blobs.map((b) => [b.key, b]));
  const nodes = new Map(input.nodes.map((n) => [n.id, n]));
  // a narrower panel: everyone stays inside it
  if (input.w !== prev.w) {
    const [a, z] = roam(input.w, 32 * s.scale);
    for (const b of s.blobs) if (b.act !== "leave" && b.act !== "enter") (b.x = clamp(b.x, a, z)), (b.goal = clamp(b.goal, a, z));
  }

  // ---- what changed in the nodes since the last step
  let blobs = byKey();
  for (const n of input.nodes) {
    const was = prev.known[n.id];
    // a node seen finishing: its sprout pops (once its blob, if it has one, has blushed and hopped)
    if (was && was.state !== "done" && n.state === "done" && !s.due.includes(n.id)) s.due.push(n.id);
    const b = blobs.get(keyOf(n.id));
    if (!was || !b) continue;
    const fell = n.falls > was.falls || (FAILED(n.state) && !FAILED(was.state));
    if (fell && b.act !== "down" && b.act !== "trip" && b.act !== "leave") {
      b.role = "worker";
      setAct(b, "trip");
      // the ones near it look
      glance(s, b.x, b.key, b);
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
    } else if (n.state === "running" && (b.act === "sit" || b.act === "rest" || b.act === "pause" || b.act === "mope")) {
      b.role = "worker";
      b.happy = false;
      wander(b, s, r);
    } else if ((n.state === "cancelled" || n.state === "waiting") && was.state === "running" && !BUSY.has(b.act) && b.act !== "down") leave(b, s.w);
  }

  // ---- who has a blob now
  // a fallen blob, or one being helped up, keeps its place whatever its node says meanwhile, unless its node was
  // cancelled: then it gets up and goes
  const keep = new Set(
    s.blobs.filter((b) => b.node && nodes.get(b.node)?.state !== "cancelled" && (b.act === "down" || b.act === "trip" || b.act === "rise" || b.aid)).map((b) => b.key),
  );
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
      const b = newBlob(key, w.node.id, "worker", "enter", 0, r, s.scale);
      enterFrom(b, s.w, r);
      spawn(s, b);
    } else if (w.kind === "fallen") {
      const b = newBlob(key, w.node.id, "worker", "trip", free(s, r), r, s.scale);
      // seen failed already (a slot came free): it lies there; just now: it falls, and the ones near it look
      if (was && FAILED(was.state)) b.act = "down";
      spawn(s, b);
      if (b.act === "trip") glance(s, b.x, b.key, b);
    } else if (w.kind === "rest" && was && was.state !== "done") {
      const b = newBlob(key, w.node.id, "rest", "blush", free(s, r), r, s.scale);
      b.happy = true;
      spawn(s, b);
    } else if (w.kind === "rest") {
      const b = newBlob(key, w.node.id, "rest", "enter", 0, r, s.scale);
      b.happy = true;
      enterFrom(b, s.w, r);
      spawn(s, b);
    } else if (w.kind === "parked") spawn(s, newBlob(key, w.node.id, "worker", "sit", free(s, r), r, s.scale));
    blobs = byKey();
  }
  // nobody: one idle blob comes in to rest
  if (!want.length && s.blobs.length < MAX_BLOBS && !s.blobs.some((b) => b.act !== "leave" && (b.role === "rest" || b.key === IDLE))) {
    const b = newBlob(IDLE, null, "rest", "enter", 0, r, s.scale);
    enterFrom(b, s.w, r);
    spawn(s, b);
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
      // a helper waits for room too: blobs on their way out count until they are out
      if (s.blobs.length >= MAX_BLOBS) continue;
      helper = newBlob(`h:${d.node}`, null, "helper", "enter", d.x < s.w / 2 ? -20 : s.w + 20, r, s.scale);
      enterFrom(helper, s.w, r, besideHead(helper, d, s.w));
      spawn(s, helper);
      run(helper, helper.goal);
    } else {
      helper.resume = helper.act === "walk" || helper.act === "enter" ? "pause" : helper.act === "yawn" || helper.act === "look" ? "rest" : helper.act;
      setAct(helper, "notice");
      helper.dir = d.x >= helper.x ? 1 : -1;
    }
    helper.aid = d.key;
    d.aid = helper.key;
  }

  // ---- a helper running past: the ones close by follow it with their eyes
  for (const h of s.blobs) if (h.act === "assist") glance(s, h.x, h.key, h, GLANCE_NEAR);

  // ---- the plan settled since the last step: its ending, once
  const before = settledOf(input.nodes.map((n) => ({ ...n, state: prev.known[n.id]?.state ?? n.state })));
  const now = settledOf(input.nodes);
  const seen = input.nodes.length > 0 && input.nodes.every((n) => prev.known[n.id]);
  if (seen && now && before === null) {
    const failed = input.nodes.filter((n) => FAILED(n.state)).sort((a, b) => (b.ended ?? 0) - (a.ended ?? 0))[0];
    s.ending = { kind: now, phase: "wait", at: 0, with: now === "failed" && failed ? [keyOf(failed.id)] : [] };
  }

  // ---- time
  for (const b of s.blobs) advance(b, s, dt, r, nodes);
  for (const b of s.blobs) gazeStep(b, s, dt);
  s.blobs = s.blobs.filter((b) => !(b.act === "leave" && (b.x < -b.size - 4 || b.x > s.w + b.size + 4)));
  endingStep(s, dt, r);
  for (const sp of growSprouts(s, input.nodes)) glance(s, sproutX(sp, s), null, null);
  // a blob that settles on a sprout (resting, sitting, sitting sadly) steps aside: no sprout is hidden for good
  for (const b of s.blobs) {
    if (!SETTLED.has(b.act)) continue;
    const x = clearOf(s, b);
    if (x === null) continue;
    b.settle = b.act;
    b.goal = x;
    b.dir = x >= b.x ? 1 : -1;
    setAct(b, "walk");
  }
  swaySprouts(s, dt, r);
  particles(s, input, dt, r);
  const running = input.nodes.filter((n) => n.state === "running").length;
  s.auraGoal = tier === "aura" ? auraOf(running) : 0;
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
  const [a, z] = roam(s.w, 32 * s.scale);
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
  const k = kOf(b);
  switch (b.act) {
    case "walk":
      if (walkTo(b, m, HOP, STEP * k)) {
        if (b.settle) {
          // stepped aside off a sprout: back to resting, sitting or sitting sadly
          setAct(b, b.settle);
          b.wait = b.settle === "rest" ? between(r, ...REST_GESTURE) : Infinity;
          b.settle = null;
          break;
        }
        setAct(b, b.role === "worker" ? "pause" : "rest");
        b.wait = b.role === "worker" ? between(r, 600, 2200) : between(r, ...REST_GESTURE);
      }
      break;
    case "enter":
      if (walkTo(b, m, HOP, STEP * 1.4 * k)) {
        setAct(b, b.role === "worker" ? "pause" : "rest");
        b.wait = b.role === "worker" ? between(r, 300, 1200) : between(r, 2500, 7000);
      }
      break;
    case "leave":
      walkTo(b, m, HOP_FAST, STEP_FAST * k);
      break;
    case "pause":
      if (b.wait <= 0) {
        if (node?.state === "running" && b.role === "worker") wander(b, s, r);
        else b.wait = Infinity;
      }
      break;
    case "rest":
      // one gesture at a time across the scene: another blob yawning or looking around, this one waits its turn
      if (b.wait <= 0 && s.blobs.some((o) => o !== b && gesturing(o))) {
        b.wait = between(r, 2000, 5000);
        break;
      }
      if (b.wait <= 0) {
        // a look around or a yawn, slow and small; a resting blob does not wander off (it would step on sprouts)
        setAct(b, r() < 0.55 ? "look" : "yawn");
        b.wait = Infinity;
      }
      break;
    case "yawn":
      if (b.at >= YAWN_MS) (setAct(b, "rest"), (b.wait = between(r, ...REST_GESTURE)));
      break;
    case "look":
      if (b.at >= LOOK_MS) (setAct(b, "rest"), (b.wait = between(r, ...REST_GESTURE)));
      break;
    case "trip":
      if (b.at - dt < TRIP_LAND && b.at >= TRIP_LAND) dust(s, b, r);
      // it lies there dizzy for a beat (a timer, not frames), then squeezes its eyes shut
      if (b.at >= TRIP_MS) (setAct(b, "down"), (b.wait = DIZZY_MS));
      break;
    case "notice": {
      const d = b.aid ? others.get(b.aid) : undefined;
      if (!d) return finishHelp(b, s, r);
      b.dir = d.x >= b.x ? 1 : -1;
      if (b.at >= NOTICE_MS) run(b, besideHead(b, d, s.w));
      break;
    }
    case "assist": {
      const d = b.aid ? others.get(b.aid) : undefined;
      if (!d) return finishHelp(b, s, r);
      b.goal = besideHead(b, d, s.w);
      if (walkTo(b, m, b.cadence, b.stride)) {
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
        if (!node || node.state === "cancelled") leave(b, s.w);
        else if (node.state === "done") {
          b.role = "rest";
          b.happy = true;
          setAct(b, "blush");
        } else if (node.state === "running") {
          setAct(b, "pause");
          b.wait = between(r, 250, 600);
        } else if (FAILED(node.state)) {
          // failed, and nothing came for it: it sits there sadly until its node runs again
          setAct(b, "mope");
          b.wait = Infinity;
        } else if (node.state === "parked") {
          setAct(b, "sit");
          b.wait = Infinity;
        } else {
          // waiting for its retry: it stands and waits
          setAct(b, "pause");
          b.wait = Infinity;
        }
      }
      break;
    case "blush":
      if (b.at - dt < 360 && b.at >= 360) heart(s, b, r);
      if (b.at >= BLUSH_MS) (setAct(b, "rest"), (b.wait = between(r, ...REST_GESTURE)));
      break;
    case "down":
      // its node was cancelled or is gone: it gets up at once and goes
      if (!b.aid && (!node || node.state === "cancelled")) {
        setAct(b, "rise");
        break;
      }
      if (b.wait > 0 && b.wait !== Infinity) break;
      // help on its way: it waits for it (a helper that lets go clears this, and the timer comes back)
      if (b.aid) b.wait = Infinity;
      // the X beat, then it lies until DOWN_MAX, then it gets up by itself
      else if (b.at < DIZZY_MS) b.wait = DIZZY_MS - b.at;
      else if (b.at < DOWN_MAX) b.wait = DOWN_MAX - b.at;
      else setAct(b, "rise");
      break;
    case "sit":
    case "mope":
      break;
    case "gather":
      // in toward the others, then stands there until they are all in
      if (Math.abs(b.goal - b.x) > 0.5) walkTo(b, m, HOP, STEP * 1.6 * k);
      else (b.x = b.goal), (b.phase = 0);
      break;
    case "cheer":
      break;
  }
}

/** A helper runs to `goal`, to get there in about ASSIST_MS: short distances in easy strides, long ones in quicker
 *  steps rather than longer ones (never past RUN_STRIDE body widths or faster than HOP_RUN_MIN), so it runs, never
 *  leaps; never slower than a hurried step. */
function run(b: Blob, goal: number) {
  b.goal = goal;
  b.dir = goal >= b.x ? 1 : -1;
  const dist = Math.abs(goal - b.x);
  const speed = dist / ASSIST_MS; // px per ms
  const longest = RUN_STRIDE * b.size;
  if (speed * HOP_RUN <= longest) {
    b.cadence = HOP_RUN;
    b.stride = Math.max(STEP_FAST * kOf(b), speed * HOP_RUN);
  } else {
    b.stride = longest;
    b.cadence = Math.max(HOP_RUN_MIN, longest / speed);
  }
  setAct(b, "assist");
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
  b.wait = back === "pause" ? between(r, 400, 1000) : back === "rest" ? between(r, ...REST_GESTURE) : Infinity;
}

function add(s: Scene, p: Particle) {
  if (s.particles.length >= MAX_PARTICLES) return;
  s.particles.push(p);
}
function dust(s: Scene, b: Blob, r: Rand) {
  const [a, z] = lyingSpan(b);
  const k = kOf(b);
  for (let i = 0; i < 6; i++) {
    const side = i % 2 ? 1 : -1;
    add(s, { kind: "dust", x: side < 0 ? a + between(r, 0, 4) : z - between(r, 0, 4), y: 1, vx: side * between(r, 14, 40) * k, vy: between(r, 8, 24), age: 0, life: between(r, 450, 750), r: between(r, 1.8, 3.2) * k, s: r() * 6.28 });
  }
}
function heart(s: Scene, b: Blob, r: Rand) {
  add(s, { kind: "heart", x: b.x + b.dir * 6, y: bodyH(b) + 8, vx: between(r, -3, 3), vy: 24, age: 0, life: 1800, r: 3.4 * kOf(b), s: r() * 6.28 });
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
    // they rise through most of the room's height over their life, whatever its size
    add(s, { kind: "mote", x: b.x + between(r, -20, 20) * kOf(b), y: between(r, 6, 20), vx: between(r, -3, 3), vy: s.h * between(r, 0.15, 0.21), age: 0, life: between(r, 3600, 5200), r: between(r, 1, 2.3), s: r() * 6.28 });
    s.moteIn = 1500 / Math.min(workers.length, AURA_LEVELS) + between(r, 0, 500);
  } else if (s.moteIn <= 0) s.moteIn = 400;
}

function wakeOf(s: Scene): number | null {
  if (s.still || s.tier === "none") return null;
  if (s.particles.length || s.aura > 0 || s.aura !== s.auraGoal || s.ending) return 0;
  // a sprout popping moves; a sway is slow; otherwise the next sway is a timer
  if (s.sprouts.some((sp) => sp.pop < SPROUT_POP)) return 0;
  let gentle = s.sprouts.some((sp) => sp.sway >= 0);
  let w = s.sprouts.length ? Math.max(0, s.swayIn) : Infinity;
  for (const b of s.blobs) {
    if (b.gazeFor > 0) return 0;
    if (b.act === "yawn" || b.act === "look") gentle = true;
    else if (MOVING.has(b.act)) return 0;
    if (b.wait !== Infinity) w = Math.min(w, Math.max(0, b.wait));
  }
  if (gentle) return GENTLE_MS;
  return w === Infinity ? null : Math.ceil(w);
}

// ---------------------------------------------------------------------------------------------------------- poses
export type Eyes = "open" | "shut" | "happy" | "squeeze" | "wide" | "sleepy" | "x" | "sad";
export interface Pose {
  /** Lift off the ground, px. */
  lift: number;
  sx: number;
  sy: number;
  /** Rotation, radians, about `pivot`. */
  rot: number;
  /** Where along the ground it turns, as a share of its (scaled) half-width from the centre: -1 to 1. */
  pivot: number;
  eyes: Eyes;
  /** Where the eyes look, -1 (left) to 1 (right). */
  look: number;
  /** 0-1. */
  cheeks: number;
  mark: "none" | "alert" | "sweat";
}

const ease = (u: number) => u * u * (3 - 2 * u);
const easeIn = (u: number) => u * u * u;
const backOut = (u: number) => {
  const c = 1.7;
  return 1 + (c + 1) * Math.pow(u - 1, 3) + c * Math.pow(u - 1, 2);
};
const seg = (t: number, a: number, b: number) => clamp((t - a) / (b - a), 0, 1);
const mix = (a: number, b: number, u: number) => a + (b - a) * u;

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

/** A hop in place of `height` px over [a, b] ms: squashed before, stretched in the air, squashed on landing. */
function hopAt(t: number, a: number, b: number, height: number): Pick<Pose, "lift" | "sx" | "sy"> {
  const u = seg(t, a, b);
  if (u <= 0 || u >= 1) return { lift: 0, sx: 1, sy: 1 };
  if (u < 0.15) {
    const v = Math.sin((u / 0.15) * Math.PI);
    return { lift: 0, sx: 1 + 0.12 * v, sy: 1 - 0.14 * v };
  }
  if (u < 0.85) {
    const v = (u - 0.15) / 0.7;
    const st = Math.abs(Math.cos(v * Math.PI)) * 0.1;
    return { lift: Math.sin(v * Math.PI) * height, sx: 1 - st * 0.7, sy: 1 + st };
  }
  const v = Math.sin(((u - 0.85) / 0.15) * Math.PI);
  return { lift: 0, sx: 1 + 0.13 * v, sy: 1 - 0.15 * v };
}

const STAND: Pose = { lift: 0, sx: 1, sy: 1, rot: 0, pivot: 0, eyes: "open", look: 0, cheeks: 0, mark: "none" };

function basePose(b: Blob, still: boolean): Pose {
  const t = b.at;
  const k = kOf(b);
  const blinking = b.blink < 0 && b.blink > -BLINK_MS;
  const front = b.dir * PIVOT;
  switch (b.act) {
    case "walk":
    case "enter":
    case "leave":
    case "assist": {
      const running = b.act === "assist";
      // a quicker run hops lower: it scurries
      const g = gait(b.phase, (running ? 5 * Math.max(0.5, b.cadence / HOP_RUN) : b.act === "leave" ? 4.5 : 3.5) * k);
      const air = b.phase > 0.18 && b.phase < 0.7 ? Math.sin(((b.phase - 0.18) / 0.52) * Math.PI) : 0;
      // a run leans into it
      const lean = running ? 0.14 + 0.06 * air : 0.05 + (b.act === "leave" ? 0.07 : 0.03) * air;
      return { ...STAND, ...g, rot: b.dir * lean, eyes: blinking ? "shut" : running ? "wide" : "open", look: b.dir * 0.7 };
    }
    case "pause":
      return { ...STAND, look: still ? 0.35 : b.dir * 0.4 };
    case "trip": {
      // a stumble forward, a fall on its face, a splat flat with a little bounce
      if (t < 140) {
        const u = ease(t / 140);
        return { ...STAND, rot: b.dir * 0.3 * u, pivot: front, lift: 2 * k * Math.sin(u * Math.PI), eyes: "wide", look: b.dir };
      }
      if (t < TRIP_LAND) {
        const u = easeIn((t - 140) / (TRIP_LAND - 140));
        return { ...STAND, rot: b.dir * mix(0.3, FALLEN + 0.06, u), pivot: front, eyes: "wide", look: b.dir, sx: mix(1, 0.86, u), sy: mix(1, 1.06, u) };
      }
      const u = seg(t, TRIP_LAND, TRIP_MS);
      const flat = ease(u);
      const splat = Math.sin(clamp(u * 2.2, 0, 1) * Math.PI);
      const bounce = Math.sin(u * Math.PI) * 0.1 * (1 - u);
      return {
        ...STAND,
        rot: b.dir * (FALLEN + 0.06 * (1 - flat) - bounce),
        pivot: front,
        sx: mix(0.86, LIE_SX, flat) - 0.08 * splat,
        sy: mix(1.06, LIE_SY, flat) + 0.1 * splat,
        eyes: "x",
        look: 0,
      };
    }
    case "down":
      // flat on its face: X eyes for a beat, then squeezed shut with a sweat drop (still: the X stays)
      return {
        ...STAND,
        rot: b.dir * FALLEN,
        pivot: front,
        sx: LIE_SX,
        sy: LIE_SY,
        eyes: still || t < DIZZY_MS ? "x" : "squeeze",
        look: 0,
        mark: still || t >= DIZZY_MS ? "sweat" : "none",
      };
    case "rise": {
      // turned back upright, then a bounce on landing
      const u = seg(t, 0, RISE_UP);
      const up = backOut(u);
      const round = ease(seg(t, 0, RISE_UP * 0.6));
      if (t < RISE_UP)
        return { ...STAND, rot: b.dir * FALLEN * (1 - up), pivot: front, sx: mix(LIE_SX, 1, round), sy: mix(LIE_SY, 1, round), eyes: u < 0.4 ? "squeeze" : "open", look: b.dir * 0.4 };
      return { ...STAND, ...hopAt(t, RISE_UP, RISE_MS, 9 * k), eyes: "happy", look: b.dir * 0.4 };
    }
    case "notice": {
      if (t < NOTICE_BEAT) return { ...STAND, look: b.dir * ease(t / NOTICE_BEAT) };
      const g = hopAt(t, NOTICE_BEAT, NOTICE_BEAT + 320, 6 * k);
      return { ...STAND, ...g, eyes: "wide", look: b.dir, mark: "alert" };
    }
    case "push": {
      const lean = ease(seg(t, 0, PUSH_LIFT));
      const release = seg(t, PUSH_MS - 280, PUSH_MS);
      const effort = t > PUSH_LIFT && t < PUSH_MS - 280 ? 0.025 * Math.sin(t / 45) : 0;
      const g = hopAt(t, PUSH_MS - 280, PUSH_MS, 6 * k);
      return {
        ...STAND,
        rot: b.dir * (0.24 * lean * (1 - release)),
        pivot: front,
        sx: (release > 0 ? g.sx : 1) + 0.08 * lean * (1 - release) + effort,
        sy: (release > 0 ? g.sy : 1) - 0.08 * lean * (1 - release),
        lift: g.lift,
        eyes: release > 0 ? "happy" : "squeeze",
        look: b.dir,
      };
    }
    case "blush": {
      // two happy hops, the first high; cheeks come up and stay a while
      const cheeks = seg(t, 180, 600) * (1 - 0.6 * seg(t, BLUSH_MS - 500, BLUSH_MS));
      const face = { eyes: "happy" as const, cheeks };
      if (t < 760) return { ...STAND, ...hopAt(t, 0, 760, 16 * k), ...face };
      if (t < 1180) return { ...STAND, ...hopAt(t, 760, 1180, 8 * k), ...face };
      const sway = Math.sin((t - 1180) / 160) * 0.05 * (1 - seg(t, 1180, BLUSH_MS));
      return { ...STAND, rot: sway, ...face };
    }
    case "rest":
      return still && b.happy
        ? { ...STAND, sx: 1.05, sy: 0.94, eyes: "happy", cheeks: 0.45 }
        : { ...STAND, sx: 1.05, sy: 0.94 };
    case "yawn": {
      const up = seg(t, 0, 320);
      const down = seg(t, 1250, YAWN_MS);
      const e = ease(up) * (1 - ease(down));
      // a yawn told by the eyes and the body: shut tight, stretching up, settling back
      return { ...STAND, sx: 1.05 - 0.09 * e, sy: 0.94 + 0.15 * e, eyes: t < 1250 ? "shut" : "sleepy" };
    }
    case "look": {
      const l = t < 420 ? -ease(t / 420) : t < 950 ? -1 + 2 * ease((t - 420) / 530) : 1 - ease(clamp((t - 950) / 550, 0, 1));
      return { ...STAND, sx: 1.05, sy: 0.94, look: l };
    }
    case "sit":
      return { ...STAND, sx: 1.1, sy: 0.86, eyes: "sleepy" };
    case "mope":
      // slumped low, eyes lowered and half-lidded, looking down
      return { ...STAND, sx: 1.12, sy: 0.8, eyes: "sad" };
    case "gather": {
      if (Math.abs(b.goal - b.x) <= 0.5) return { ...STAND, eyes: "happy", look: b.dir * 0.4 };
      const g = gait(b.phase, 4 * k);
      return { ...STAND, ...g, rot: b.dir * 0.06, eyes: "happy", look: b.dir * 0.6 };
    }
    case "cheer":
      return { ...STAND, ...hopAt(t, 0, CHEER_MS, 13 * k), eyes: "happy", cheeks: 0.6 * Math.sin(seg(t, 0, CHEER_MS) * Math.PI) };
  }
}

/** Eyes that can glance: open ones. A glance turns them toward its point and back, easing in and out. */
const LOOKING = new Set<Eyes>(["open", "wide", "sleepy", "sad"]);
function withGaze(p: Pose, b: Blob): Pose {
  if (b.gazeFor <= 0 || !LOOKING.has(p.eyes)) return p;
  const toward = b.gazeX >= b.x ? GLANCE_LOOK : -GLANCE_LOOK;
  const k = Math.min(1, (b.gazeLen - b.gazeFor) / 140, b.gazeFor / 180);
  // the failure ending's look is more than a glance: the eyes all the way, and the body leaning a little toward it
  if (b.gazeLen === LOOK_SAD_MS) {
    const side = b.gazeX >= b.x ? 1 : -1;
    const e = Math.min(1, (b.gazeLen - b.gazeFor) / 300, b.gazeFor / 400);
    return { ...p, look: p.look + (side * GLANCE_LOOK - p.look) * e, rot: p.rot + side * 0.07 * e, pivot: side * PIVOT, sy: p.sy * (1 - 0.03 * e) };
  }
  return { ...p, look: p.look + (toward - p.look) * k };
}
/** How a blob is drawn this instant: everything the drawing needs, from its act, the time in it, and a glance. */
export function poseOf(b: Blob, still = false): Pose {
  return still ? basePose(b, true) : withGaze(basePose(b, false), b);
}

/** A short text of the scene for tests and the e2e attributes: "walk:n:build down:n:test". */
export const actsOf = (s: Scene) => s.blobs.map((b) => `${b.act}:${b.key}`).join(" ");
