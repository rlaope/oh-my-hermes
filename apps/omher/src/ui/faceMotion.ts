import type { Pose } from "../state/avatarScene";

// How a face moves between poses. A new pose fades in over the ones it replaces (SWAP_MS), the first pose fades in over
// the resting face, and when the work ends the last pose settles into the resting face (SETTLE_MS) instead of being
// swapped out in one frame. Layers are named by pose, so a pose that comes back mid-fade (A → B → A, or the same work
// again during the settle) turns around from where it is instead of starting over or doubling. `n` counts changes,
// so a timer only clears the layers of the change that started it.
export const SWAP_MS = 160;
export const SETTLE_MS = 700;

export interface Motion {
  pose?: Pose; // the pose on screen now
  out: Pose[]; // poses fading out under it, oldest first (with no pose: the last one settles)
  rest?: "in" | "out"; // the resting face: fading in as the work ends, or out under the first pose
  n: number;
}

export const still = (pose?: Pose): Motion => ({ pose, out: [], n: 0 });

export function nextMotion(m: Motion, pose: Pose | undefined): Motion {
  if (pose === m.pose) return m;
  const out = m.out.filter((p) => p !== pose);
  if (m.pose) out.push(m.pose);
  // the resting face keeps fading out while the first pose is still coming in, and fades out again if work comes back
  // during the settle; between two poses it is not on screen at all
  if (pose) return { pose, out, rest: m.pose && m.rest !== "out" ? undefined : "out", n: m.n + 1 };
  return { out, rest: "in", n: m.n + 1 };
}

/** The motion once the change numbered `n` has played out. */
export function expire(m: Motion, n: number): Motion {
  if (m.n !== n || !moving(m)) return m;
  return { pose: m.pose, out: [], n: m.n };
}

/** Whether a face is mid-hand-over (a timer still has layers to clear). */
export const moving = (m: Motion) => m.out.length > 0 || !!m.rest;
