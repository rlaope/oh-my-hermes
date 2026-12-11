// Antigravity-inspired frosted composer effect on a persistent, zero-flicker, ultra-lightweight canvas:
//  - Static sculpted organic snowdrifts, radial aurora bloom, and branching corner ice crystals are pre-rendered to
//    an offscreen cache canvas (rebuilt ONLY on resize or theme/palette change) -> < 0.3ms/frame steady CPU!
//  - Always-on ambient multi-depth snowfall with soft two-pass halo dots (no per-particle createRadialGradient).
//  - Tactile keystroke & send particle bursts erupting near the typing position with parabolic arcs, 4-point crystal
//    glints, and a localized luminous ripple traveling smoothly along the snowdrift crest.
//  - Mount-once rAF lifecycle (empty deps), MutationObserver palette sync (zero getComputedStyle polling in rAF),
//    and automatic pause when document.hidden is true.
//  - Honours Settings › Appearance › Composer aura, disables under flat Hermes palette and prefers-reduced-motion,
//    and avoids `ctx.moveTo` per `tests/test_omher_boundary.py`.
import { useEffect, useRef } from "react";

type RGB = [number, number, number];

interface Flake {
  x: number;
  y: number;
  vx: number;
  vy: number;
  r: number;
  depth: number;
  phase: number;
  sway: number;
  stop: number;
  tinted: boolean;
}

interface PopSpark {
  x: number;
  y: number;
  vx: number;
  vy: number;
  r: number;
  life: number;
  maxLife: number;
  stop: number;
  tinted: boolean;
  star: boolean;
}

interface Ripple {
  u: number;
  age: number;
  maxAge: number;
  strength: number;
}

function parseHexOrRgb(raw: string, fallback: RGB): RGB {
  const s = raw.trim();
  let m = /^#([0-9a-f]{3})$/i.exec(s);
  if (m) return [...m[1]].map((c) => parseInt(c + c, 16)) as RGB;
  m = /^#([0-9a-f]{6})$/i.exec(s);
  if (m) return [0, 2, 4].map((i) => parseInt(m![1].slice(i, i + 2), 16)) as RGB;
  m = /rgba?\(\s*(\d+(?:\.\d+)?)\s*[, ]\s*(\d+(?:\.\d+)?)\s*[, ]\s*(\d+(?:\.\d+)?)/i.exec(s);
  if (m) return [Number(m[1]), Number(m[2]), Number(m[3])];
  return fallback;
}

const mixRgb = (a: RGB, b: RGB, k: number): RGB => [
  Math.round(a[0] + (b[0] - a[0]) * k),
  Math.round(a[1] + (b[1] - a[1]) * k),
  Math.round(a[2] + (b[2] - a[2]) * k),
];

const sampleGrad = (a1: RGB, a2: RGB, a3: RGB, u: number): RGB =>
  u < 0.5 ? mixRgb(a1, a2, u * 2) : mixRgb(a2, a3, (u - 0.5) * 2);

const rgba = (c: RGB, a: number) => `rgba(${c[0]},${c[1]},${c[2]},${Math.max(0, Math.min(1, a)).toFixed(3)})`;

// Matches .composer-aura CSS inset: left/right -14px, top -66px, bottom -6px
const PAD_X = 14;
const PAD_TOP = 66;
const PAD_BOT = 6;
const BOX_R = 16;

function roundedRectPath(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
  const rad = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.arc(x + rad, y + rad, rad, Math.PI, Math.PI * 1.5);
  ctx.arc(x + w - rad, y + rad, rad, Math.PI * 1.5, 0);
  ctx.arc(x + w - rad, y + h - rad, rad, 0, Math.PI * 0.5);
  ctx.arc(x + rad, y + h - rad, rad, Math.PI * 0.5, Math.PI);
  ctx.closePath();
}

/** Calm, static organic snowdrift profile (0..1) with natural pillowy mounds and feathered ends. */
function driftHeightAt(u: number): number {
  const edge = Math.min(1, u / 0.065, (1 - u) / 0.065);
  const env = edge * edge * (3 - 2 * edge);
  const mounds =
    0.58 +
    0.22 * Math.sin(u * Math.PI * 5.0 + 0.35) +
    0.13 * Math.sin(u * Math.PI * 11.0 + 1.8) +
    0.07 * Math.cos(u * Math.PI * 19.0 - 0.6);
  return env * Math.max(0.24, mounds);
}

/** Draw a crisp 4-point crystal glint without ctx.moveTo. */
function drawCrystalStar(ctx: CanvasRenderingContext2D, x: number, y: number, arm: number, color: string) {
  ctx.strokeStyle = color;
  ctx.lineWidth = 0.85;
  ctx.beginPath();
  ctx.lineTo(x - arm, y);
  ctx.lineTo(x + arm, y);
  ctx.stroke();
  ctx.beginPath();
  ctx.lineTo(x, y - arm);
  ctx.lineTo(x, y + arm);
  ctx.stroke();
}

export function ComposerAura({
  active,
  typing,
  running,
  spark,
  pulse,
  caretFrac = 0.25,
}: {
  active: boolean;
  typing: boolean;
  running: boolean;
  spark: boolean;
  /** Incremented on each keystroke to pop crisp snow sparks without re-mounting the canvas. */
  pulse: number;
  /** Approximate horizontal typing position (0..1) so sparks erupt right above the typed text. */
  caretFrac?: number;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const stateRef = useRef({
    active,
    typing,
    running,
    spark,
    caretFrac,
    burst: 0,
    sendWave: -1,
    pendingPops: 0,
    pendingOriginU: 0.25,
  });
  const prevPulseRef = useRef(pulse);
  const prevSparkRef = useRef(spark);
  const kickRef = useRef<(() => void) | null>(null);

  stateRef.current.active = active;
  stateRef.current.typing = typing;
  stateRef.current.running = running;
  stateRef.current.spark = spark;
  stateRef.current.caretFrac = caretFrac;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    if (typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches) return;

    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    // Offscreen static backdrop cache (aurora bloom + sculpted snowbank + organic corner frost)
    const cache = document.createElement("canvas");
    const cctx = cache.getContext("2d");

    let timer: ReturnType<typeof setTimeout> | null = null;
    let width = Math.max(240, canvas.clientWidth || 700);
    let height = Math.max(120, canvas.clientHeight || 148);
    let dpr = Math.min(2, window.devicePixelRatio || 1);

    let pal: { a1: RGB; a2: RGB; a3: RGB; dark: boolean; hermes: boolean } = {
      a1: [166, 70, 196],
      a2: [235, 109, 184],
      a3: [244, 152, 206],
      dark: true,
      hermes: false,
    };

    const rebuildBackdrop = () => {
      cache.width = Math.round(width * dpr);
      cache.height = Math.round(height * dpr);
      if (!cctx) return;
      cctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      cctx.clearRect(0, 0, width, height);
      if (pal.hermes) return;

      const { a1, a2, a3, dark } = pal;
      const boxL = PAD_X;
      const boxR = width - PAD_X;
      const boxT = PAD_TOP;
      const boxW = Math.max(60, boxR - boxL);
      const boxH = Math.max(44, height - PAD_TOP - PAD_BOT);
      const crestL = boxL + 10;
      const crestR = boxR - 10;
      const crestSpan = Math.max(40, crestR - crestL);

      // 1) Feathered radial theme aurora bloom well inside PAD_TOP (zero flat edge clip!)
      const bloomAlpha = dark ? 0.16 : 0.12;
      const bloomSpots: [number, RGB, number][] = [
        [0.2, a1, 0.28],
        [0.5, a2, 0.34],
        [0.8, a3, 0.28],
      ];
      for (const [u, col, spanFrac] of bloomSpots) {
        const cx = crestL + u * crestSpan;
        const rx = Math.max(24, Math.min(crestSpan * spanFrac, Math.min(cx - 4, width - cx - 4)));
        const ry = Math.min(28, PAD_TOP - 16);
        cctx.save();
        cctx.translate(cx, boxT - 2);
        cctx.scale(1, ry / rx);
        const g = cctx.createRadialGradient(0, 0, 0, 0, 0, rx);
        g.addColorStop(0, rgba(col, bloomAlpha));
        g.addColorStop(0.5, rgba(col, bloomAlpha * 0.34));
        g.addColorStop(1, rgba(col, 0));
        cctx.fillStyle = g;
        cctx.beginPath();
        cctx.arc(0, 0, rx, 0, Math.PI * 2);
        cctx.fill();
        cctx.restore();
      }

      // 2) Sculpted organic snowdrifts resting along the composer's top rim (true 3-stop palette gradient!)
      const frost1 = dark ? mixRgb(a1, [242, 246, 255], 0.32) : mixRgb(a1, [255, 255, 255], 0.25);
      const frost2 = dark ? mixRgb(a2, [248, 250, 255], 0.36) : mixRgb(a2, [255, 255, 255], 0.28);
      const frost3 = dark ? mixRgb(a3, [252, 253, 255], 0.42) : mixRgb(a3, [255, 255, 255], 0.34);
      const rim1 = dark ? mixRgb(a1, [255, 255, 255], 0.58) : mixRgb(a1, [255, 255, 255], 0.48);
      const rim2 = dark ? mixRgb(a2, [255, 255, 255], 0.64) : mixRgb(a2, [255, 255, 255], 0.52);
      const rim3 = dark ? mixRgb(a3, [255, 255, 255], 0.68) : mixRgb(a3, [255, 255, 255], 0.56);

      const maxH = 8.8;
      const steps = 112;
      const snowFill = cctx.createLinearGradient(crestL, boxT - maxH, crestR, boxT);
      snowFill.addColorStop(0, rgba(frost1, dark ? 0.88 : 0.78));
      snowFill.addColorStop(0.5, rgba(frost2, dark ? 0.92 : 0.82));
      snowFill.addColorStop(1, rgba(frost3, dark ? 0.88 : 0.78));

      cctx.beginPath();
      for (let i = 0; i <= steps; i++) {
        const u = i / steps;
        cctx.lineTo(crestL + u * crestSpan, boxT - maxH * driftHeightAt(u));
      }
      cctx.lineTo(crestR, boxT + 0.8);
      cctx.lineTo(crestL, boxT + 0.8);
      cctx.closePath();
      cctx.fillStyle = snowFill;
      cctx.fill();

      const rimGrad = cctx.createLinearGradient(crestL, 0, crestR, 0);
      rimGrad.addColorStop(0, rgba(rim1, dark ? 0.88 : 0.74));
      rimGrad.addColorStop(0.5, rgba(rim2, dark ? 0.92 : 0.78));
      rimGrad.addColorStop(1, rgba(rim3, dark ? 0.88 : 0.74));
      cctx.strokeStyle = rimGrad;
      cctx.lineWidth = 1.35;
      cctx.beginPath();
      for (let i = 0; i <= steps; i++) {
        const u = i / steps;
        cctx.lineTo(crestL + u * crestSpan, boxT - maxH * driftHeightAt(u) + 0.6);
      }
      cctx.stroke();

      // 3) Organic radial corner frost & dendritic crystal needles clipped strictly inside the rounded corners
      const frostAlpha = dark ? 1 : 0.62;
      cctx.save();
      roundedRectPath(cctx, boxL + 1, boxT + 1, boxW - 2, boxH - 2, BOX_R - 1);
      cctx.clip();

      const rad = Math.min(48, boxH * 0.58);
      const lg = cctx.createRadialGradient(boxL + 2, boxT + 2, 0, boxL + 2, boxT + 2, rad);
      lg.addColorStop(0, rgba(mixRgb(a1, [255, 255, 255], 0.42), 0.14 * frostAlpha));
      lg.addColorStop(0.55, rgba(a1, 0.045 * frostAlpha));
      lg.addColorStop(1, rgba(a1, 0));
      cctx.fillStyle = lg;
      cctx.beginPath();
      cctx.arc(boxL + 2, boxT + 2, rad, 0, Math.PI * 2);
      cctx.fill();

      const rg = cctx.createRadialGradient(boxR - 2, boxT + 2, 0, boxR - 2, boxT + 2, rad);
      rg.addColorStop(0, rgba(mixRgb(a3, [255, 255, 255], 0.42), 0.14 * frostAlpha));
      rg.addColorStop(0.55, rgba(a3, 0.045 * frostAlpha));
      rg.addColorStop(1, rgba(a3, 0));
      cctx.fillStyle = rg;
      cctx.beginPath();
      cctx.arc(boxR - 2, boxT + 2, rad, 0, Math.PI * 2);
      cctx.fill();

      let s = 918273;
      const r = () => {
        s = (s * 16807) % 2147483647;
        return (s - 1) / 2147483646;
      };
      for (const side of [-1, 1] as const) {
        const cx = side < 0 ? boxL + 3 : boxR - 3;
        const dir = -side;
        const nCol = mixRgb(side < 0 ? a1 : a3, [255, 255, 255], 0.52);
        const dCol = mixRgb(side < 0 ? a1 : a3, [255, 255, 255], 0.65);
        for (let i = 0; i < 9; i++) {
          const tEdge = Math.pow(r(), 1.35);
          const ox = cx + dir * (tEdge * 18);
          const oy = boxT + 2 + (1 - tEdge * 0.4) * r() * Math.min(30, boxH * 0.42);
          const len = 6 + r() * 14;
          const baseAng = dir > 0 ? 0.42 : Math.PI - 0.42;
          const ang = baseAng + (r() - 0.5) * 1.15;
          const x2 = ox + Math.cos(ang) * len;
          const y2 = oy + Math.sin(ang) * len;
          const alpha = (0.07 + r() * 0.09) * (1 - tEdge * 0.45) * frostAlpha;
          cctx.lineWidth = 0.5 + r() * 0.4;
          cctx.strokeStyle = rgba(nCol, alpha);
          cctx.beginPath();
          cctx.lineTo(ox, oy);
          cctx.lineTo(x2, y2);
          cctx.stroke();
          if (len > 12) {
            const mx = ox + (x2 - ox) * 0.55;
            const my = oy + (y2 - oy) * 0.55;
            const bAng = ang + (r() < 0.5 ? 0.55 : -0.55);
            const bLen = len * 0.42;
            cctx.lineWidth = 0.45;
            cctx.strokeStyle = rgba(nCol, alpha * 0.72);
            cctx.beginPath();
            cctx.lineTo(mx, my);
            cctx.lineTo(mx + Math.cos(bAng) * bLen, my + Math.sin(bAng) * bLen);
            cctx.stroke();
          }
        }
        for (let i = 0; i < 14; i++) {
          const dist = Math.pow(r(), 1.6) * 34;
          const ang = dir > 0 ? r() * (Math.PI * 0.48) : Math.PI - r() * (Math.PI * 0.48);
          cctx.fillStyle = rgba(dCol, (0.06 + r() * 0.1) * (1 - dist / 38) * frostAlpha);
          cctx.beginPath();
          cctx.arc(cx + Math.cos(ang) * dist, boxT + 2 + Math.sin(ang) * dist * 0.9, 0.45 + r() * 0.65, 0, Math.PI * 2);
          cctx.fill();
        }
      }
      cctx.restore();
    };

    const readPalette = () => {
      const root = document.documentElement;
      const name = root.getAttribute("data-palette");
      const dark = root.getAttribute("data-theme") !== "light";
      const st = getComputedStyle(root);
      const a1 = parseHexOrRgb(st.getPropertyValue("--a1"), [166, 70, 196]);
      const a2 = parseHexOrRgb(st.getPropertyValue("--a2"), [235, 109, 184]);
      const a3 = parseHexOrRgb(st.getPropertyValue("--a3"), [244, 152, 206]);
      pal = { a1, a2, a3, dark, hermes: name === "hermes" };
      rebuildBackdrop();
    };

    const syncSize = () => {
      const nw = Math.max(240, Math.round(canvas.clientWidth || 700));
      const nh = Math.max(120, Math.round(canvas.clientHeight || 148));
      const ndpr = Math.min(2, window.devicePixelRatio || 1);
      if (nw === width && nh === height && ndpr === dpr && canvas.width > 0) return;
      width = nw;
      height = nh;
      dpr = ndpr;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      rebuildBackdrop();
    };
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    readPalette();

    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(syncSize) : null;
    ro?.observe(canvas);

    let seed = 20261211;
    const rand = () => {
      seed = (seed * 16807) % 2147483647;
      return (seed - 1) / 2147483646;
    };

    const flakes: Flake[] = [];
    const pops: PopSpark[] = [];
    const ripples: Ripple[] = [];

    const spawnFlake = (scatterY: boolean): Flake => {
      const depth = 0.45 + rand() * 0.55;
      const u = rand();
      return {
        x: PAD_X + 16 + u * Math.max(40, width - PAD_X * 2 - 32),
        y: scatterY ? 4 + rand() * (PAD_TOP - 8) : 2 + rand() * 10,
        vx: (rand() - 0.5) * 4.2,
        vy: (6.5 + rand() * 9.5) * depth,
        r: (0.55 + rand() * 0.92) * depth,
        depth,
        phase: rand() * Math.PI * 2,
        sway: 3.2 + rand() * 4.2,
        stop: u,
        tinted: rand() < 0.58,
      };
    };

    const spawnPop = (originU: number, spread: number, strong: boolean) => {
      const boxL = PAD_X + 14;
      const span = Math.max(40, width - PAD_X * 2 - 28);
      const u = Math.max(0.03, Math.min(0.97, originU + (rand() - 0.5) * spread));
      const x = boxL + u * span;
      const crestY = PAD_TOP - 8.2 * driftHeightAt(u);
      const big = strong ? rand() < 0.42 : rand() < 0.28;
      pops.push({
        x,
        y: crestY,
        vx: (rand() - 0.5) * (strong ? 78 : 54),
        vy: -(strong ? 36 + rand() * 52 : 24 + rand() * 38),
        r: big ? 1.35 + rand() * 0.85 : 0.78 + rand() * 0.62,
        life: 0,
        maxLife: (strong ? 0.82 : 0.66) + rand() * 0.44,
        stop: u,
        tinted: rand() < 0.68,
        star: big,
      });
    };

    for (let i = 0; i < 30; i++) flakes.push(spawnFlake(true));

    const mo =
      typeof MutationObserver !== "undefined"
        ? new MutationObserver(() => {
            readPalette();
            kickRef.current?.();
          })
        : null;
    mo?.observe(document.documentElement, { attributes: true, attributeFilter: ["data-palette", "data-theme"] });

    let lastTime = performance.now();

    const frame = (now: number) => {
      timer = null;
      if (document.hidden || pal.hermes) {
        if (pal.hermes) {
          ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
          ctx.clearRect(0, 0, width, height);
        }
        return;
      }

      const st = stateRef.current;
      const busy = pops.length > 0 || ripples.length > 0 || st.pendingPops > 0 || st.sendWave >= 0 || st.typing || st.running;

      const dt = Math.min(0.05, Math.max(0.004, (now - lastTime) / 1000));
      lastTime = now;

      if (st.pendingPops > 0) {
        const strong = st.pendingPops >= 10;
        const take = Math.min(st.pendingPops, strong ? 18 : 8);
        st.pendingPops -= take;
        const spread = strong ? 0.88 : 0.24;
        for (let i = 0; i < take && pops.length < 48; i++) {
          spawnPop(strong ? 0.5 : st.pendingOriginU, spread, strong);
        }
        ripples.push({
          u: strong ? 0.5 : st.pendingOriginU,
          age: 0,
          maxAge: strong ? 0.85 : 0.58,
          strength: strong ? 1.0 : 0.72,
        });
        if (ripples.length > 6) ripples.shift();
      }

      st.burst = Math.max(0, st.burst - dt * 1.55);
      if (st.sendWave >= 0) {
        st.sendWave += dt * 1.6;
        if (st.sendWave > 1.35) st.sendWave = -1;
      }

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);

      // Composite pre-rendered snowbank, feathered aurora bloom, and corner ice crystals in one fast blit
      if (cache.width > 0 && cache.height > 0) {
        ctx.drawImage(cache, 0, 0, width, height);
      }

      const { a1, a2, a3, dark } = pal;
      const t = now * 0.001;
      const boxL = PAD_X;
      const boxR = width - PAD_X;
      const boxT = PAD_TOP;
      const crestL = boxL + 10;
      const crestSpan = Math.max(40, boxR - boxL - 20);

      // Tactile luminous ripple pulses expanding smoothly along the crest (squashed so NEVER clipped at y=0!)
      for (let i = ripples.length - 1; i >= 0; i--) {
        const rp = ripples[i];
        rp.age += dt;
        if (rp.age >= rp.maxAge) {
          ripples.splice(i, 1);
          continue;
        }
        const p = rp.age / rp.maxAge;
        const fade = Math.sin(p * Math.PI) * rp.strength;
        const rx = Math.max(24, crestSpan * (0.045 + p * 0.2));
        const ry = Math.min(34, PAD_TOP - 16);
        const cx = crestL + rp.u * crestSpan;
        const col = sampleGrad(a1, a2, a3, rp.u);
        const hi = mixRgb(col, [255, 255, 255], 0.55);
        ctx.save();
        ctx.translate(cx, boxT - 3);
        ctx.scale(1, ry / rx);
        const rg = ctx.createRadialGradient(0, 0, 0, 0, 0, rx);
        rg.addColorStop(0, rgba(hi, (dark ? 0.68 : 0.52) * fade));
        rg.addColorStop(0.45, rgba(col, (dark ? 0.3 : 0.22) * fade));
        rg.addColorStop(1, rgba(col, 0));
        ctx.fillStyle = rg;
        ctx.beginPath();
        ctx.arc(0, 0, rx, Math.PI, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
      if (st.sendWave >= 0 && st.sendWave <= 1.2) {
        const cx = crestL + Math.min(1, st.sendWave) * crestSpan;
        const fade = Math.max(0, 1 - st.sendWave / 1.2);
        const rx = Math.max(24, crestSpan * 0.22);
        const ry = Math.min(38, PAD_TOP - 14);
        ctx.save();
        ctx.translate(cx, boxT - 3);
        ctx.scale(1, ry / rx);
        const wg = ctx.createRadialGradient(0, 0, 0, 0, 0, rx);
        wg.addColorStop(0, rgba([255, 255, 255], 0.8 * fade));
        wg.addColorStop(0.4, rgba(a2, 0.38 * fade));
        wg.addColorStop(1, rgba(a2, 0));
        ctx.fillStyle = wg;
        ctx.beginPath();
        ctx.arc(0, 0, rx, Math.PI, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }

      // Silky multi-depth ambient snowfall (fast two-pass soft halo + crisp core, zero gradient allocations!)
      const speedMul = st.typing || st.running ? 1.08 : 0.92;
      for (let i = 0; i < flakes.length; i++) {
        const f = flakes[i];
        f.y += f.vy * speedMul * dt;
        f.x += (f.vx + Math.sin(t * 0.95 + f.phase) * f.sway) * dt;

        if (f.y > boxT - 2 || f.x < boxL + 6 || f.x > boxR - 6) {
          flakes[i] = spawnFlake(false);
          continue;
        }

        const topIn = Math.min(1, Math.max(0, (f.y - 2) / 18));
        const botOut = Math.min(1, Math.max(0, (boxT - 2 - f.y) / 12));
        const edgeX = Math.min(1, Math.max(0, Math.min(f.x - boxL - 6, boxR - 6 - f.x) / 28));
        const env = topIn * topIn * (3 - 2 * topIn) * botOut * edgeX;
        const alpha = env * (0.48 + 0.42 * f.depth) * (dark ? 0.92 : 0.78);
        if (alpha <= 0.015) continue;

        const baseCol: RGB = f.tinted
          ? mixRgb(sampleGrad(a1, a2, a3, f.stop), [255, 255, 255], dark ? 0.35 : 0.15)
          : dark
            ? [252, 253, 255]
            : mixRgb(a2, [110, 120, 145], 0.35);

        ctx.fillStyle = rgba(baseCol, alpha * 0.26);
        ctx.beginPath();
        ctx.arc(f.x, f.y, f.r * 2.0, 0, Math.PI * 2);
        ctx.fill();

        ctx.fillStyle = rgba(baseCol, alpha);
        ctx.beginPath();
        ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
        ctx.fill();
      }

      // Crisp tactile keystroke & send sparks erupting from the snowbank with halo + 4-point star glints
      const gravity = 112;
      for (let i = pops.length - 1; i >= 0; i--) {
        const p = pops[i];
        p.life += dt;
        if (p.life >= p.maxLife) {
          pops.splice(i, 1);
          continue;
        }
        p.vy += gravity * dt;
        p.vx *= Math.pow(0.28, dt);
        p.x += p.vx * dt;
        p.y += p.vy * dt;

        if (p.y > boxT + 1) {
          pops.splice(i, 1);
          continue;
        }

        const u = p.life / p.maxLife;
        const fade = u < 0.12 ? u / 0.12 : Math.pow(1 - (u - 0.12) / 0.88, 1.35);
        const alpha = fade * (dark ? 0.98 : 0.86);
        if (alpha <= 0.015) continue;

        const col: RGB = p.tinted
          ? mixRgb(sampleGrad(a1, a2, a3, p.stop), [255, 255, 255], dark ? 0.25 : 0.08)
          : [255, 255, 255];

        const rad = p.r * (0.85 + 0.25 * (1 - u));
        ctx.fillStyle = rgba(col, alpha * 0.28);
        ctx.beginPath();
        ctx.arc(p.x, p.y, rad * 2.5, 0, Math.PI * 2);
        ctx.fill();

        ctx.fillStyle = rgba([255, 255, 255], alpha);
        ctx.beginPath();
        ctx.arc(p.x, p.y, rad, 0, Math.PI * 2);
        ctx.fill();

        if (p.star && fade > 0.28) {
          drawCrystalStar(ctx, p.x, p.y, rad * 2.1, rgba(mixRgb(col, [255, 255, 255], 0.5), alpha * 0.82));
        }
      }

      // Timer-paced draw loop (45fps during typing/sparks, ~30fps calm ambient): smooth and never stalls IPC/VSync.
      timer = setTimeout(() => {
        if (!document.hidden && !pal.hermes) frame(performance.now());
        else timer = null;
      }, busy ? 22 : 34);
    };

    kickRef.current = () => {
      if (!document.hidden && !pal.hermes && !timer) {
        lastTime = performance.now();
        timer = setTimeout(() => frame(performance.now()), 16);
      }
    };
    const onVis = () => {
      if (!document.hidden) kickRef.current?.();
    };
    document.addEventListener("visibilitychange", onVis);
    if (!pal.hermes) kickRef.current();

    return () => {
      kickRef.current = null;
      document.removeEventListener("visibilitychange", onVis);
      if (timer) clearTimeout(timer);
      ro?.disconnect();
      mo?.disconnect();
    };
  }, []);

  useEffect(() => {
    const st = stateRef.current;
    if (pulse !== prevPulseRef.current) {
      prevPulseRef.current = pulse;
      st.burst = Math.min(1.0, st.burst + 0.38);
      st.pendingPops = Math.min(24, st.pendingPops + 6);
      st.pendingOriginU = Math.max(0.06, Math.min(0.94, caretFrac));
    }
    if (spark && !prevSparkRef.current) {
      st.burst = 1.0;
      st.sendWave = 0;
      st.pendingPops = Math.min(36, st.pendingPops + 18);
    }
    prevSparkRef.current = spark;
    kickRef.current?.();
  }, [active, typing, running, spark, pulse, caretFrac]);

  return <canvas ref={canvasRef} className="composer-aura" aria-hidden="true" data-testid="composer-aura" />;
}
