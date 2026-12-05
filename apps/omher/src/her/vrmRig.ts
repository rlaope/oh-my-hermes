// A VRM file as the character (rig.ts): the shipped Nous (public/her/nous.vrm, built by scripts/her-model.py) or a
// file of the person's own. VRM 0 and VRM 1 files both work.
import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { VRMLoaderPlugin, VRMUtils, type VRM } from "@pixiv/three-vrm";
import { clamp, GAZE } from "./motion";
import type { BoneName, Expression, Rig } from "./rig";

const DEG = Math.PI / 180;
const Q = new THREE.Quaternion();
const F = new THREE.Vector3();
const P = new THREE.Vector3();

class VrmRig implements Rig {
  readonly root: THREE.Object3D;
  readonly flip: 1 | -1;
  private eyeIn = { h: GAZE.eye.yaw as number, v: GAZE.eye.pitch as number };

  constructor(private vrm: VRM) {
    VRMUtils.removeUnnecessaryVertices(vrm.scene);
    VRMUtils.combineSkeletons(vrm.scene);
    if (typeof VRMUtils.combineMorphs === "function") VRMUtils.combineMorphs(vrm);
    // VRM 0 models face the other way and are turned round as a whole: their pitch and roll run the other way
    this.flip = vrm.meta.metaVersion === "0" ? -1 : 1;
    VRMUtils.rotateVRM0(vrm);
    // the camera frames a part of the body: a mesh whose bounds lie outside the view must still be drawn
    vrm.scene.traverse((o) => {
      o.frustumCulled = false;
    });
    this.root = vrm.scene;
    if (vrm.lookAt) {
      vrm.lookAt.autoUpdate = false;
      // the model says how far its eyes turn for a given angle: our limit is scaled into a part of that range, so no
      // model's eyes are pushed past what its author drew
      const a = vrm.lookAt.applier as unknown as {
        rangeMapHorizontalOuter?: { inputMaxValue: number };
        rangeMapVerticalUp?: { inputMaxValue: number };
      };
      this.eyeIn = {
        h: (a.rangeMapHorizontalOuter?.inputMaxValue ?? GAZE.eye.yaw) * 0.32,
        v: (a.rangeMapVerticalUp?.inputMaxValue ?? GAZE.eye.pitch) * 0.3,
      };
    }
  }

  bone(name: BoneName): THREE.Object3D | null {
    return this.vrm.humanoid.getNormalizedBoneNode(name);
  }

  express(name: Expression, weight: number): void {
    this.vrm.expressionManager?.setValue(name, clamp(weight, 0, 1));
  }

  /** By giving the model a point to look at: its own look-at then works out the angles, whichever way its file faces
   *  and however its eyes are driven. */
  look(yaw: number, pitch: number): void {
    const la = this.vrm.lookAt;
    if (!la) return;
    la.getLookAtWorldQuaternion(Q);
    F.copy(la.faceFront).applyQuaternion(Q);
    const y = Math.atan2(F.x, F.z) + (yaw / GAZE.eye.yaw) * this.eyeIn.h * DEG;
    const p = -Math.asin(clamp(F.y, -1, 1)) + (pitch / GAZE.eye.pitch) * this.eyeIn.v * DEG;
    la.getLookAtWorldPosition(P);
    P.set(P.x + Math.sin(y) * Math.cos(p), P.y - Math.sin(p), P.z + Math.cos(y) * Math.cos(p));
    la.lookAt(P);
  }

  update(dt: number): void {
    this.vrm.update(dt);
  }

  dispose(): void {
    VRMUtils.deepDispose(this.vrm.scene);
  }
}

export async function loadVrm(url: string): Promise<Rig> {
  const loader = new GLTFLoader();
  loader.register((parser) => new VRMLoaderPlugin(parser));
  const gltf = await loader.loadAsync(url);
  const vrm = gltf.userData.vrm as VRM | undefined;
  if (!vrm) {
    VRMUtils.deepDispose(gltf.scene);
    throw new Error("not a VRM file");
  }
  try {
    return new VrmRig(vrm);
  } catch (e) {
    VRMUtils.deepDispose(gltf.scene);
    throw e;
  }
}
