// The character's renderer: one WebGL canvas with a transparent background that draws one character and moves her from
// the numbers in motion.ts. It is a module singleton, so she is built once and survives the panel's remounts; the dock
// only moves the canvas into its own element. Loaded lazily (three.js comes with this file).
//
// The character is a VRM model (vrmRig.ts): Nous, the file shipped beside the page, or a file of the person's own.
// Each frame, in this order: the rest pose and the additive motion (breath, posture, gaze of chest, neck and head)
// are written to the bones, then the eyes and expressions, then the rig moves what follows by itself (hair). Nothing
// else writes these bones, so the gaze and a gesture never pull one joint two ways.
import * as THREE from "three";
import { aimAt, Blinker, breath, clamp, Drift, frame, Gaze, GAZE, pulse, Saccade, smoothDamp } from "./motion";
import { LOOKS, NOD_EVERY, type HerState } from "./mood";
import type { Mouth } from "./lipsync";
import { BONES, type Rig } from "./rig";
import { loadVrm } from "./vrmRig";

export type StageStatus = "idle" | "loading" | "ready" | "failed" | "lost";

const DEG = Math.PI / 180;
const FOV = 22;
/** Frames a second while something moves (the pointer, a turn, a gesture), and while she only breathes. */
const FPS = 60;
const FPS_REST = 15;
/** How far in front of the screen the head is taken to be when the pointer's place becomes an angle (CSS pixels). */
const DEPTH = 420;
/** The body is turned to the content, left of the panel; the head a little back to the viewer. */
const BODY_YAW = -14;
const HEAD_YAW = 9;
/** A pointer this near the face (CSS pixels) has her attention: a small tilt and wider eyes. */
const NEAR = 130;
/** Past this the extra pixels cost more than they show at her size. */
const MAX_DPR = 1.5;

type Bone = THREE.Object3D | null;
const ASIDE = [
  { yaw: 22, pitch: -9 },
  { yaw: -14, pitch: -11 },
  { yaw: 26, pitch: 3 },
] as const;
const CLOSED_MOUTH: Mouth = { aa: 0, ih: 0, oh: 0 };

export interface StageOptions {
  /** Follow the pointer. */
  gaze: boolean;
  /** Breath and blinks only: no gaze, no gestures, no shifts of posture. */
  calm: boolean;
}

export interface StageStats {
  /** Frames drawn in the last second. */
  fps: number;
  /** Mean time one frame took to compute and draw (ms), over the last second. */
  frameMs: number;
  /** Frames drawn since the page loaded. */
  frames: number;
  /** Geometries and textures held on the GPU now: a switch of character must leave these where they were. */
  geometries: number;
  textures: number;
}

class Stage {
  readonly canvas = document.createElement("canvas");
  status: StageStatus = "idle";
  /** Why she cannot be drawn, or why the person's own model was not used, for the console and the dock's title. */
  reason = "";
  private renderer: THREE.WebGLRenderer | null = null;
  private scene = new THREE.Scene();
  private camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 20);
  private rig: Rig | null = null;
  /** The request asked for last (load's `key`), and which one that is. */
  private asked: string | null = null;
  private gen = 0;
  /** The model shown is not the first one asked for (the chosen file did not load) but a later one. */
  fellBack = false;
  private listeners = new Set<() => void>();
  private host: HTMLElement | null = null;
  private sized: ResizeObserver | null = null;
  private active = false;
  private raf = 0;
  private last = 0;
  private state: HerState = "idle";
  private opts: StageOptions = { gaze: true, calm: false };
  // motion
  private gaze = new Gaze();
  private blinker = new Blinker();
  private saccade = new Saccade();
  private sway = new Drift(-1.1, 1.1, [18, 40], 1.8);
  private lean = new Drift(-1.8, 1.8, [22, 46], 2.2);
  private tilt = new Drift(-1.4, 1.4, [14, 32], 1.5);
  private tension = new Drift(0, 0.03, [5, 9], 1.2);
  private smile = new Drift(-0.04, 0.05, [6, 11], 1.3);
  private face = { happy: 0, sad: 0, surprised: 0, lids: 0, vh: 0, vs: 0, vu: 0, vl: 0 };
  private curious = 0;
  private curiousV = 0;
  private nodAt = -Infinity;
  private tiltAt = -Infinity;
  private bounceAt = -Infinity;
  private glanceAt = 0;
  private glanceUntil = 0;
  private glance = 0;
  private turned = false;
  /** The mouth while a voice plays, asked each frame; null (and a closed mouth) when none does. */
  private mouth: (() => Mouth | null) | null = null;
  private lips = { aa: 0, ih: 0, oh: 0, va: 0, vi: 0, vo: 0 };
  // pointer, in client pixels
  private px: number | null = null;
  private py = 0;
  private moved = false;
  /** When the pointer last moved (ms). */
  private stirred = 0;
  private headPx = { x: 0, y: 0 };
  private canvasRect: DOMRect | null = null;
  private rectAt = 0;
  private tmpVec = new THREE.Vector3();
  // bones
  private bones: Record<string, Bone> = {};
  private hipsBase = { x: 0, y: 0 };
  private anchors = { top: 1.6, chest: 1.2, waist: 1.0, x: 0, z: 0 };
  // measurement
  private stat = { n: 0, ms: 0, since: 0, fps: 0, frameMs: 0, frames: 0 };

  subscribe = (fn: () => void): (() => void) => {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  };

  private set(status: StageStatus, reason = ""): void {
    this.status = status;
    this.reason = reason;
    for (const fn of this.listeners) fn();
    this.run();
  }

  stats(): StageStats {
    const mem = this.renderer?.info.memory;
    return { fps: this.stat.fps, frameMs: this.stat.frameMs, frames: this.stat.frames, geometries: mem?.geometries ?? 0, textures: mem?.textures ?? 0 };
  }

  /** Show the first of `urls` that holds a model (the chosen one, then the shipped one). `key` names the request: asking
   *  again for the one already shown or loading does nothing. A newer request replaces one still loading, and a model
   *  that arrives late is disposed unseen. The model shown before stays until the new one is in. When none loads, or
   *  the machine cannot draw, the stage is `failed`; nothing is thrown. */
  async load(urls: string[], key = urls.join("\n")): Promise<void> {
    if (this.has(key)) return;
    const gen = ++this.gen;
    this.asked = key;
    this.fellBack = false;
    this.set("loading");
    try {
      this.ensureRenderer();
    } catch (e) {
      this.set("failed", `no WebGL: ${String(e)}`);
      return;
    }
    let why = "no model";
    for (const url of urls) {
      try {
        const rig = await loadVrm(url);
        if (gen !== this.gen) {
          rig.dispose();
          return;
        }
        this.adopt(rig);
        this.fellBack = url !== urls[0];
        this.set("ready", this.fellBack ? why : "");
        return;
      } catch (e) {
        if (gen !== this.gen) return;
        why = `${url.startsWith("blob:") ? "own file" : url}: ${e instanceof Error ? e.message : String(e)}`;
        console.warn("oh-my-her: model not used:", why);
      }
    }
    this.set("failed", why);
  }

  /** The request named `key` is the one shown, loading or failed. */
  has(key: string): boolean {
    return this.asked === key && this.status !== "idle";
  }

  private ensureRenderer(): void {
    if (this.renderer) return;
    const renderer = new THREE.WebGLRenderer({ canvas: this.canvas, alpha: true, antialias: true, stencil: false, powerPreference: "low-power" });
    renderer.setClearColor(0x000000, 0);
    this.renderer = renderer;
    const key = new THREE.DirectionalLight(0xffffff, Math.PI * 0.88);
    key.position.set(0.35, 1.25, 1.8);
    const rim = new THREE.DirectionalLight(0xffffff, 0.55);
    rim.position.set(-0.8, 1.6, -1.5);
    this.scene.add(key, rim, new THREE.AmbientLight(0xffffff, 0.42));
    // a lost context stops the drawing and nothing else; the browser gives it back by itself
    this.canvas.addEventListener("webglcontextlost", (e) => {
      e.preventDefault();
      if (this.status === "ready" || this.status === "loading") this.set("lost");
    });
    this.canvas.addEventListener("webglcontextrestored", () => {
      if (this.status === "lost") this.set(this.rig ? "ready" : "idle");
    });
  }

  private adopt(rig: Rig): void {
    if (this.rig) {
      this.scene.remove(this.rig.root);
      this.rig.dispose();
    }
    this.rig = rig;
    this.scene.add(rig.root);
    for (const name of BONES) this.bones[name] = rig.bone(name);
    this.hipsBase = { x: this.bones.hips?.position.x ?? 0, y: this.bones.hips?.position.y ?? 0 };
    // pose once at rest to measure what the camera frames
    this.pose(0, 0, { eye: { yaw: 0, pitch: 0 }, head: { yaw: 0, pitch: 0 }, chest: { yaw: 0, pitch: 0 } }, 0, 0, 0, 0, false);
    rig.update(0);
    rig.root.updateMatrixWorld(true);
    const at = new THREE.Vector3();
    const y = (b: Bone, fallback: number) => (b ? b.getWorldPosition(at).y : fallback);
    const top = new THREE.Box3().setFromObject(rig.root).max.y;
    const head = this.bones.head;
    const hx = head ? head.getWorldPosition(at).x : 0;
    const hz = head ? at.z : 0;
    const chest = y(this.bones.upperChest ?? this.bones.chest, top - 0.42);
    const spine = y(this.bones.spine, top - 0.62);
    this.anchors = {
      top,
      chest,
      // Frame closer to a VTuber bust-up portrait so the face and expressions stay prominent in the sidebar
      waist: chest - (chest - spine) * 0.42,
      x: hx,
      z: hz,
    };
    this.fit();
  }

  /** Put the canvas into `host` (the dock's own element) and size it to it. */
  mount(host: HTMLElement): void {
    if (this.host === host) return;
    this.unmount();
    this.host = host;
    host.appendChild(this.canvas);
    this.sized = new ResizeObserver(() => this.fit());
    this.sized.observe(host);
    this.fit();
  }

  unmount(): void {
    this.sized?.disconnect();
    this.sized = null;
    this.canvas.remove();
    this.host = null;
    this.run();
  }

  /** Draw only while the dock is on screen: a folded dock, a closed panel or a hidden window costs nothing. */
  setActive(on: boolean): void {
    this.active = on;
    this.run();
  }

  setOptions(o: StageOptions): void {
    this.opts = o;
    this.gaze.enabled = o.gaze && !o.calm;
  }

  setState(s: HerState, now = performance.now() / 1000): void {
    if (s === this.state) return;
    this.state = s;
    if (this.opts.calm) return;
    if (s === "done" && now - this.nodAt > NOD_EVERY) {
      this.nodAt = now;
      this.bounceAt = now;
    }
    if (s === "needs") this.bounceAt = now;
    if (s === "error") this.tiltAt = now;
    if (s === "working") this.glanceAt = now + 1.5 + Math.random() * 2.5;
  }

  /** Move the mouth with a voice that plays (lipsync.ts); null closes it. Text alone never moves it. */
  setMouth(fn: (() => Mouth | null) | null): void {
    this.mouth = fn;
  }

  /** The pointer in client pixels, or null when it left the window. */
  pointer(x: number | null, y = 0): void {
    this.px = x;
    this.py = y;
    this.moved = true;
    if (x !== null) this.stirred = performance.now();
  }

  /** Size the drawing to the host and frame the character in it. Runs on every resize and scale change. */
  fit(): void {
    const host = this.host;
    const r = this.renderer;
    if (!host || !r) return;
    const w = host.clientWidth;
    const h = host.clientHeight;
    if (!w || !h) return;
    r.setPixelRatio(Math.min(window.devicePixelRatio || 1, MAX_DPR));
    r.setSize(w, h, false);
    const a = this.anchors;
    const f = frame(h, a.top, a.chest, a.waist);
    const dist = f.span / 2 / Math.tan((FOV / 2) * DEG);
    this.camera.aspect = w / h;
    this.camera.position.set(a.x, f.centerY, a.z + dist);
    this.camera.lookAt(a.x, f.centerY, a.z);
    this.camera.updateProjectionMatrix();
    this.canvasRect = this.canvas.getBoundingClientRect();
    this.rectAt = performance.now();
    this.moved = true;
    if (this.status === "ready" && !this.raf) this.draw(0);
  }

  private run(): void {
    const on = this.active && this.status === "ready" && !!this.host && !document.hidden;
    if (on && !this.raf) {
      this.last = 0;
      this.raf = requestAnimationFrame(this.tick);
    } else if (!on && this.raf) {
      cancelAnimationFrame(this.raf);
      this.raf = 0;
    }
  }

  private tick = (ts: number): void => {
    this.raf = requestAnimationFrame(this.tick);
    // at rest only the breath and a blink move: 15 fps is enough; active gaze, turns, or TTS lip-sync run at 60 fps
    const lively = this.state !== "idle" || !!this.mouth || ts - this.stirred < 4000;
    if (this.last && ts - this.last < 1000 / (lively ? FPS : FPS_REST) - 2) return;
    const dt = this.last ? Math.min(0.1, (ts - this.last) / 1000) : 1 / FPS;
    this.last = ts;
    const t0 = performance.now();
    this.draw(dt);
    const s = this.stat;
    s.n += 1;
    s.frames += 1;
    s.ms += performance.now() - t0;
    if (ts - s.since >= 1000) {
      s.fps = Math.round((s.n * 1000) / (ts - s.since));
      s.frameMs = Math.round((s.ms / s.n) * 100) / 100;
      s.n = 0;
      s.ms = 0;
      s.since = ts;
    }
  };

  private draw(dt: number): void {
    const rig = this.rig;
    const r = this.renderer;
    if (!rig || !r) return;
    const now = performance.now() / 1000;
    const calm = this.opts.calm;
    const look = LOOKS[this.state];

    // where the pointer is, seen from her head
    let near = 0;
    if (this.moved) {
      this.moved = false;
      if (this.px === null || !this.host) {
        this.gaze.point(null, now);
      } else {
        const nowMs = now * 1000;
        if (!this.canvasRect || !this.canvasRect.width || nowMs - this.rectAt > 500) {
          this.canvasRect = this.canvas.getBoundingClientRect();
          this.rectAt = nowMs;
        }
        const rect = this.canvasRect;
        const head = this.bones.head;
        if (head && rect.width) {
          const p = head.getWorldPosition(this.tmpVec).project(this.camera);
          this.headPx = { x: rect.left + ((p.x + 1) / 2) * rect.width, y: rect.top + ((1 - p.y) / 2) * rect.height };
        }
        this.gaze.point(aimAt(this.px - this.headPx.x, this.py - this.headPx.y, DEPTH), now);
      }
    }
    if (this.px !== null && this.gaze.enabled) {
      near = Math.hypot(this.px - this.headPx.x, this.py - this.headPx.y) < NEAR ? 1 : 0;
    }
    [this.curious, this.curiousV] = smoothDamp(this.curious, near, this.curiousV, 0.35, dt);

    // a state's own target: the content, or a glance aside while thinking
    let focus = calm ? null : look.focus;
    if (!calm && this.state === "working") {
      if (now >= this.glanceAt && now >= this.glanceUntil) {
        this.glance = Math.floor(Math.random() * ASIDE.length);
        this.glanceUntil = now + 1.2 + Math.random() * 1.2;
        this.glanceAt = this.glanceUntil + 3.5 + Math.random() * 4.5;
      }
      if (now < this.glanceUntil) focus = ASIDE[this.glance];
    }
    this.gaze.attention = look.attention;
    this.gaze.focus(focus);
    const pose = this.gaze.step(dt, now);
    // a blink goes with the start of a head turn
    const turning = this.gaze.turning();
    if (turning && !this.turned && Math.random() < 0.6) this.blinker.blink();
    this.turned = turning;

    const b = breath(now) * (calm ? 0.5 : 1);
    const nod = calm ? 0 : pulse("nod", now - this.nodAt);
    const tilt = calm ? 0 : pulse("tilt", now - this.tiltAt);
    const bounce = calm ? 0 : pulse("bounce", now - this.bounceAt);
    const sway = calm ? 0 : this.sway.step(dt);
    const lean = calm ? 0 : this.lean.step(dt);
    // Live2D-style ParamAngleX -> ParamAngleZ coupling: turning the head induces a subtle natural roll tilt
    const yawTilt = calm ? 0 : -pose.head.yaw * 0.14;
    const roll = (calm ? 0 : this.tilt.step(dt)) + yawTilt + this.curious * 4.5 + tilt * 6.5;
    this.pose(b, sway, pose, lean, nod * 8, roll, bounce, calm);

    // face
    const f = this.face;
    const smile = calm ? 0 : this.smile.step(dt);
    [f.happy, f.vh] = smoothDamp(f.happy, clamp(look.happy + smile, 0, 1), f.vh, 0.4, dt);
    [f.sad, f.vs] = smoothDamp(f.sad, look.sad, f.vs, 0.45, dt);
    [f.surprised, f.vu] = smoothDamp(f.surprised, clamp(look.surprised + this.curious * 0.04, 0, 1), f.vu, 0.3, dt);
    [f.lids, f.vl] = smoothDamp(f.lids, look.lids + (calm ? 0 : this.tension.step(dt)), f.vl, 0.5, dt);
    rig.express("happy", f.happy);
    rig.express("sad", f.sad);
    rig.express("surprised", f.surprised);
    // Live2D-style eyelid follow: looking down softly lowers upper eyelids so upper sclera stays natural
    const lidFollow = calm ? 0 : clamp(pose.eye.pitch / GAZE.eye.pitch, 0, 1) * 0.15;
    rig.express("blink", clamp(Math.max(this.blinker.step(dt), f.lids + lidFollow), 0, 1));
    const m = this.mouth?.() ?? CLOSED_MOUTH;
    const l = this.lips;
    [l.aa, l.va] = smoothDamp(l.aa, m.aa, l.va, 0.05, dt);
    [l.ih, l.vi] = smoothDamp(l.ih, m.ih, l.vi, 0.05, dt);
    [l.oh, l.vo] = smoothDamp(l.oh, m.oh, l.vo, 0.05, dt);
    rig.express("aa", l.aa);
    rig.express("ih", l.ih);
    rig.express("oh", l.oh);
    const sac = calm ? { yaw: 0, pitch: 0 } : this.saccade.step(dt);
    rig.look(clamp(pose.eye.yaw + sac.yaw, -GAZE.eye.yaw, GAZE.eye.yaw), clamp(pose.eye.pitch + sac.pitch, -GAZE.eye.pitch, GAZE.eye.pitch));
    rig.update(dt);
    r.render(this.scene, this.camera);
  }

  /** The whole upper body for one frame: every bone here is set outright, never added to. Angles in degrees. */
  private pose(
    b: number,
    sway: number,
    g: { eye: { yaw: number; pitch: number }; head: { yaw: number; pitch: number }; chest: { yaw: number; pitch: number } },
    lean: number,
    nod: number,
    roll: number,
    bounce: number,
    calm: boolean,
  ): void {
    const k = this.rig?.flip ?? 1;
    const set = (bone: Bone, x: number, y: number, z: number) => bone?.rotation.set(x * k * DEG, y * DEG, z * k * DEG);
    const B = this.bones;
    if (B.hips) {
      // Live2D-style subtle breathing vertical lift + reaction bounce + gentle horizontal gaze parallax shift
      B.hips.position.y = this.hipsBase.y + b * 0.0028 + bounce * 0.006;
      B.hips.position.x = this.hipsBase.x + (calm ? 0 : g.head.yaw * 0.0005 * k);
    }
    set(B.hips, 0, BODY_YAW + lean, sway * 0.35);
    set(B.spine, -b * 0.35, 0, sway * 0.65);
    // subtle Live2D-style body counter-roll opposite head yaw so upper body feels softly anchored
    set(B.chest, g.chest.pitch - b * 0.85, g.chest.yaw, g.head.yaw * 0.05);
    set(B.upperChest, -b * 0.45, 0, g.head.yaw * 0.03);
    // the head keeps its own heading: what the body turns below it is taken back out
    const yaw = clamp(HEAD_YAW + g.head.yaw - g.chest.yaw - lean, -38, 38);
    const pitch = clamp(g.head.pitch - g.chest.pitch + nod + b * 0.55, -20, 24);
    const headRoll = clamp(roll, -14, 14);
    set(B.neck, pitch * 0.4, yaw * 0.4, headRoll * 0.38);
    set(B.head, pitch * 0.6, yaw * 0.6, headRoll * 0.62);
    set(B.leftShoulder, 0, 0, b * 0.9);
    set(B.rightShoulder, 0, 0, -b * 0.9);
    // arms down from the model's T-pose, elbows a little bent
    set(B.leftUpperArm, 4, 0, -68 - b * 0.5);
    set(B.rightUpperArm, 4, 0, 68 + b * 0.5);
    set(B.leftLowerArm, 0, -14, -6);
    set(B.rightLowerArm, 0, 14, 6);
    set(B.leftHand, 0, 0, -6);
    set(B.rightHand, 0, 0, 6);
  }
}

let stage: Stage | null = null;
export function getStage(): Stage {
  return (stage ??= new Stage());
}
export type { Stage };
