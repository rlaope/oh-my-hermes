// The Plans panel's blobs (blobScene.ts holds what they do and why): a canvas in the empty room under the panel's
// content, never over it. This component only measures the room, follows the run's nodes and draws. It shows only
// when the free height under the content reaches SHOW_MIN, and does no work while the window is hidden, while the
// scene is scrolled or folded out of view, or while the scene has nothing to move: one animation frame loop at most,
// a timer for the next idle gesture, or nothing. With reduced motion it draws one still scene; reduced motion turned on
// or off, or a screen of another pixel density, is followed while it shows. Nothing is sent, read or written: the run
// comes from the panel, the colours from the app's tokens.
import { useEffect, useMemo, useRef } from "react";
import { isFlowing, type AgentRun } from "../lib/runs";
import { actsOf, auraShown, hash, lightAt, sceneHeight, sceneNodes, seeded, step, tierOf, type Scene, type Tier } from "./blobScene";
import { drawScene, readColours } from "./blobDraw";
import { reducedMotion } from "./format";

/** The pause after a step before the next frame is asked for, while the scene moves (ms): with the frame's own wait,
 *  about 30 steps a second on a 60 Hz screen. */
const FRAME_GAP = 15;

export function PanelBlobs({ run }: { run: AgentRun }) {
  const ref = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const glow = useRef<HTMLDivElement>(null);
  const lightsBox = useRef<HTMLDivElement>(null);
  // a node whose helper has ended, or whose run is paused, sits like a parked one
  const nodes = useMemo(
    () => sceneNodes(run.nodes.map((n) => (n.state === "running" && !isFlowing(run, n) ? { ...n, state: "parked" as const } : n))),
    [run.nodes, run.state],
  );
  const nodesRef = useRef(nodes);
  nodesRef.current = nodes;
  const kick = useRef<() => void>(() => undefined);
  useEffect(() => kick.current(), [nodes]);

  useEffect(() => {
    const el = ref.current;
    const cv = canvas.current;
    const aura = glow.current;
    const lightsEl = lightsBox.current;
    const scroll = el?.closest<HTMLElement>(".pn-scroll");
    const content = el?.closest<HTMLElement>(".pn-body");
    const ctx = cv?.getContext("2d");
    if (!el || !cv || !aura || !lightsEl || !scroll || !content || !ctx) return;
    let still = reducedMotion();
    const rand = seeded(hash(run.id));
    let scene: Scene | null = null;
    let room = { w: 0, free: 0, h: -1, tier: "none" as Tier };
    let colours = readColours(el);
    let dpr = 1;
    let raf = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let last = 0;
    let shown = document.visibilityState !== "hidden";
    let inView = true;
    const attrs: Record<string, string> = {};
    const mark = (k: string, v: string) => {
      if (attrs[k] !== v) el.setAttribute(`data-${k}`, (attrs[k] = v));
    };
    // the scroll box holds the scene (runs.css): a class, not a :has() rule, so the scene's own attribute changes
    // never send the browser back over the panel's styles
    scroll.classList.add("bl-room");
    let told = 0;

    const halt = () => {
      if (raf) cancelAnimationFrame(raf);
      if (timer) clearTimeout(timer);
      raf = 0;
      timer = undefined;
    };
    // stopped from outside (hidden window, out of view): the next step back counts no time from before
    const park = () => {
      halt();
      last = 0;
      mark("loop", "off");
      // the CSS layers' breathing stops too
      el.classList.add("parked");
    };
    // the aura: a CSS layer whose strength, size and place change only when the scene's do (its pulse is CSS)
    const glowAt: Record<string, string> = {};
    const glowSet = (k: "opacity" | "width" | "height" | "transform", v: string) => {
      if (glowAt[k] !== v) aura.style[k] = glowAt[k] = v;
    };
    // the finished nodes' lights: one element each, placed by the scene; they breathe in CSS, each on its own phase
    const lit = new Map<string, { el: HTMLElement; at: string }>();
    const paintLights = (sc: Scene) => {
      const size = Math.round(20 + 16 * (sc.scale - 1));
      const keep = new Set<string>();
      for (const l of sc.lights) {
        keep.add(l.key);
        let e = lit.get(l.key);
        if (!e) {
          const d = document.createElement("i");
          d.className = `bl-light t${l.tint}`;
          d.style.setProperty("--bd", `${l.breath}ms`);
          d.style.setProperty("--bp", `${-Math.round(l.phase * l.breath)}ms`);
          lightsEl.appendChild(d);
          e = { el: d, at: "" };
          lit.set(l.key, e);
        }
        const p = lightAt(l, sc);
        const at = `${size}|${Math.round(p.x - size / 2)}|${Math.round(p.y - size / 2)}|${p.a.toFixed(2)}`;
        if (at === e.at) continue;
        e.at = at;
        e.el.style.width = e.el.style.height = `${size}px`;
        e.el.style.transform = `translate(${Math.round(p.x - size / 2)}px, ${Math.round(p.y - size / 2)}px)`;
        e.el.style.opacity = p.a.toFixed(2);
      }
      for (const [k, e] of lit) if (!keep.has(k)) (e.el.remove(), lit.delete(k));
    };
    const paint = (now = performance.now()) => {
      if (!scene) return;
      drawScene(ctx, scene, colours, dpr);
      paintLights(scene);
      const shownAura = auraShown(scene);
      const rx = Math.round(Math.min(scene.w * 0.5, 280));
      glowSet("opacity", shownAura.strength.toFixed(2));
      // it breathes only while it shows; it cools when the plan ended in a failure
      if (aura.classList.contains("on") !== shownAura.strength > 0) aura.classList.toggle("on", shownAura.strength > 0);
      if (aura.classList.contains("cool") !== shownAura.cool) aura.classList.toggle("cool", shownAura.cool);
      glowSet("width", `${rx * 2}px`);
      glowSet("height", `${Math.round(scene.h * 0.85)}px`);
      glowSet("transform", `translateX(${Math.round(scene.auraX - rx)}px) scale(${shownAura.wide.toFixed(3)})`);
      mark("tier", scene.tier);
      // what the scene is doing, for the specs: four times a second at most while it moves
      if (scene.wake === 0 && now - told < 250) return;
      told = now;
      mark("blobs", String(scene.blobs.length));
      mark("acts", actsOf(scene));
      mark("motes", String(scene.particles.filter((p) => p.kind === "mote").length));
      mark("aura", scene.aura.toFixed(1));
      mark("lights", String(scene.lights.filter((l) => l.fade < 0).length));
      mark("mood", scene.mood);
      mark("swell", scene.swell >= 0 ? "on" : "");
      mark("ending", scene.ending ? `${scene.ending.kind}:${scene.ending.phase}` : "");
    };
    const schedule = () => {
      if (!scene || scene.wake === null || !shown || !inView) {
        last = 0;
        mark("loop", "off");
        return;
      }
      if (scene.wake === 0) {
        // about 30 steps a second: the motions are slow, and every frame the page renders costs it the same whatever
        // this draws, so the next frame is asked for only after a pause, not at once
        timer = setTimeout(() => {
          timer = undefined;
          raf = requestAnimationFrame(frame);
        }, FRAME_GAP);
        mark("loop", "frame");
      } else {
        timer = setTimeout(() => {
          timer = undefined;
          raf = requestAnimationFrame(frame);
        }, scene.wake);
        mark("loop", "timer");
      }
    };
    const input = () => ({ nodes: nodesRef.current, w: room.w, free: room.free, still });
    const frame = (now: number) => {
      raf = 0;
      const dt = last ? now - last : 0;
      last = now;
      scene = step(scene, input(), dt, rand);
      paint(now);
      schedule();
    };
    // something changed (the nodes, the room, the window came back): one step now, then the scene's own pace
    kick.current = () => {
      // the CSS layers breathe again only when the scene can be seen: a plan read while the window is hidden or the
      // scene out of view steps the scene, and leaves them paused
      if (shown && inView) el.classList.remove("parked");
      if (raf) return;
      if (timer) clearTimeout(timer);
      timer = undefined;
      raf = requestAnimationFrame(frame);
    };

    const measure = (force = false) => {
      const w = scroll.clientWidth;
      // the scene is out of the flow (absolute), so the content's height is the content alone
      const free = scroll.clientHeight - content.offsetHeight;
      // the same threshold-with-hysteresis the scene uses, from the tier the room had
      const tier = tierOf(free, w, room.tier);
      const h = sceneHeight(free, w, tier);
      // the attribute hides the scene in the same frame the content grew, before the next step clears it
      mark("tier", tier);
      if (!force && room.w === w && room.free === free && room.h === h) return;
      const resized = force || h !== room.h || w !== room.w;
      room = { w, free, h, tier };
      if (resized) {
        dpr = Math.min(2, window.devicePixelRatio || 1);
        el.style.height = `${h}px`;
        // a canvas given a new size is cleared at once: step (no time passes) and draw it again now, in this same
        // frame, so a resize never shows a blank scene
        cv.width = Math.round(w * dpr);
        cv.height = Math.round(h * dpr);
        if (scene) {
          scene = step(scene, input(), 0, rand);
          paint();
        }
      }
      kick.current();
    };
    measure();
    const ro = new ResizeObserver(() => measure());
    ro.observe(scroll);
    ro.observe(content);
    const io = new IntersectionObserver((es) => {
      inView = es.some((e) => e.isIntersecting);
      if (inView) kick.current();
      else park();
    });
    io.observe(el);
    const onVis = () => {
      shown = document.visibilityState !== "hidden";
      if (shown) kick.current();
      else park();
    };
    document.addEventListener("visibilitychange", onVis);
    // reduced motion turned on or off while the scene shows: the scene is laid out again, still or moving
    const motion = typeof window.matchMedia === "function" ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
    const onMotion = () => {
      still = !!motion?.matches;
      kick.current();
    };
    motion?.addEventListener("change", onMotion);
    // the window moved to a screen of another pixel density: the canvas is sized again. The query is for the density
    // it has now, so it is made again after each change.
    let density: MediaQueryList | null = null;
    const onDensity = () => {
      measure(true);
      watchDensity();
    };
    const watchDensity = () => {
      density?.removeEventListener("change", onDensity);
      density = typeof window.matchMedia === "function" ? window.matchMedia(`(resolution: ${window.devicePixelRatio || 1}dppx)`) : null;
      density?.addEventListener("change", onDensity);
    };
    watchDensity();
    // the theme and the colour set live on <html>: a change repaints in the new tokens
    const mo = new MutationObserver(() => {
      colours = readColours(el);
      paint();
    });
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "data-palette"] });
    return () => {
      halt();
      scroll.classList.remove("bl-room");
      lightsEl.replaceChildren();
      kick.current = () => undefined;
      ro.disconnect();
      io.disconnect();
      mo.disconnect();
      document.removeEventListener("visibilitychange", onVis);
      motion?.removeEventListener("change", onMotion);
      density?.removeEventListener("change", onDensity);
    };
  }, [run.id]);

  return (
    <div ref={ref} className="bl-scene" aria-hidden="true" data-testid="panel-blobs" data-tier="none" data-loop="off">
      <div ref={glow} className="bl-aura" style={{ opacity: 0 }}>
        <span>
          <i className="warm" />
          <i className="cool" />
        </span>
      </div>
      <div ref={lightsBox} className="bl-lights" />
      <canvas ref={canvas} />
    </div>
  );
}
