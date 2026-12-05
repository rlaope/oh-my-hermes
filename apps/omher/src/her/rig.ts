// What the stage needs from a character, whatever she is read from (today a VRM file, vrmRig.ts).
import type { Object3D } from "three";

export const BONES = [
  "hips", "spine", "chest", "upperChest", "neck", "head",
  "leftShoulder", "rightShoulder", "leftUpperArm", "rightUpperArm", "leftLowerArm", "rightLowerArm", "leftHand", "rightHand",
] as const;
export type BoneName = (typeof BONES)[number];
export type Expression = "happy" | "sad" | "surprised" | "blink" | "aa" | "ih" | "oh";

export interface Rig {
  readonly root: Object3D;
  /** -1 when the model's pitch and roll run the other way (a VRM 0 file turned round as a whole). */
  readonly flip: 1 | -1;
  /** A joint that rests in a T-pose with no rotation, or null when the character has none there. */
  bone(name: BoneName): Object3D | null;
  express(name: Expression, weight: number): void;
  /** Turn the eyes from where the head faces (degrees; right of her and down are positive). */
  look(yaw: number, pitch: number): void;
  /** Whatever follows the bones by itself (hair), after they are set for this frame. */
  update(dt: number): void;
  dispose(): void;
}
