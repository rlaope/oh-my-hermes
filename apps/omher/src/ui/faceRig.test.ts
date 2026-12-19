import { it, expect } from "vitest";
import { POOL } from "./Avatar";
import { faceRig } from "./faceRig";

it.each(POOL)("separates %s above the original eye center without losing the silhouette", (id) => {
  const rig = faceRig(id)!;
  expect(decodeURIComponent(rig.body)).toContain("clip-path=");
  expect(decodeURIComponent(rig.eyes)).toContain("#14151c");
  expect(rig.curved).toBe(id === "mochi");
  expect(rig.x).toBeGreaterThan(40);
  expect(rig.y).toBeLessThan(70);
});
