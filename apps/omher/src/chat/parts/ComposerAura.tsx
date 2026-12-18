// Frost stays on the visible canvas. Only the strip behind falling snow, ripples and sparks
// needs a saved copy, even when attachments or a multiline draft make the composer very tall.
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
  ink?: RGB;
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
  ink?: RGB;
  glint?: RGB;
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

// Matches .composer-aura in chat.css. The deepest needle ends at most 2 + 30 + 20px below the rim.
const PAD_X = 20;
const PAD_TOP = 66;
const BOX_R = 16;
// Sparks stop at the rim + 1px. Even the largest glow (1.43 * 1.07 * 2.4) fits with room for antialiasing.
const BAND_HEIGHT = PAD_TOP + 8;

/** Pre-render a tiny silky radial glow sprite (no hard disc edge, zero per-frame gradient allocations). */
function makeGlowSprite(col: RGB, peakAlpha: number): HTMLCanvasElement {
  const size = 24;
  const c = document.createElement("canvas");
  c.width = size;
  c.height = size;
  const gctx = c.getContext("2d");
  if (!gctx) return c;
  const half = size / 2;
  const g = gctx.createRadialGradient(half, half, 0, half, half, half);
  g.addColorStop(0, rgba(col, peakAlpha));
  g.addColorStop(0.28, rgba(col, peakAlpha * 0.42));
  g.addColorStop(0.62, rgba(col, peakAlpha * 0.1));
  g.addColorStop(1, rgba(col, 0));
  gctx.fillStyle = g;
  gctx.beginPath();
  gctx.arc(half, half, half, 0, Math.PI * 2);
  gctx.fill();
  return c;
}

function roundedRectPath(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
  const rad = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.arc(x + rad, y + rad, rad, Math.PI, Math.PI * 1.5);
  ctx.arc(x + w - rad, y + rad, rad, Math.PI * 1.5, 0);
  ctx.arc(x + w - rad, y + h - rad, rad, 0, Math.PI * 0.5);
  ctx.arc(x + rad, y + h - rad, rad, Math.PI * 0.5, Math.PI);
  ctx.closePath();
}

/** Calm, static organic snowdrift profile (0..1) with natural pillowy mounds and silky feathered tips. */
function driftHeightAt(u: number): number {
  const edge = Math.min(1, u / 0.14, (1 - u) / 0.14);
  const s = edge * edge * (3 - 2 * edge);
  const env = s * s;
  const mounds =
    0.58 +
    0.22 * Math.sin(u * Math.PI * 5.0 + 0.35) +
    0.13 * Math.sin(u * Math.PI * 11.0 + 1.8) +
    0.07 * Math.cos(u * Math.PI * 19.0 - 0.6);
  return env * Math.max(0.24, mounds);
}

/** Draw a delicate tapered 4-point crystal glint without ctx.moveTo. */
function drawCrystalStar(ctx: CanvasRenderingContext2D, x: number, y: number, arm: number, color: string) {
  ctx.strokeStyle = color;
  ctx.lineWidth = 0.68;
  ctx.lineCap = "round";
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
    enabled: false,
    typing,
    running,
    sendWave: -1,
    pendingPops: 0,
    pendingOriginU: 0.25,
  });
  const prevPulseRef = useRef(pulse);
  const prevSparkRef = useRef(spark);

  stateRef.current.typing = typing;
  stateRef.current.running = running;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const motion = typeof matchMedia === "function" ? matchMedia("(prefers-reduced-motion: reduce)") : null;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const cache = document.createElement("canvas");
    cache.width = 0;
    const band = cache.getContext("2d");
    if (!band) return;
    let sprites: { c1: HTMLCanvasElement; c2: HTMLCanvasElement; c3: HTMLCanvasElement; white: HTMLCanvasElement } | null = null;

    let timer: ReturnType<typeof setTimeout> | null = null;
    let focused = document.hasFocus?.() ?? true;
    let width = 0;
    let boxH = 0;
    let dpr = 1;

    let pal: { a1: RGB; a2: RGB; a3: RGB; dark: boolean; name: string | null } = {
      a1: [166, 70, 196],
      a2: [235, 109, 184],
      a3: [244, 152, 206],
      dark: true,
      name: null,
    };

    const rebuildBackdrop = () => {
      const cctx = ctx;
      cctx.setTransform(1, 0, 0, 1, 0, 0);
      cctx.clearRect(0, 0, canvas.width, canvas.height);
      cctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      const { a1, a2, a3, dark } = pal;
      const haloPeak = dark ? 0.42 : 0.3;
      if (focused) sprites ??= {
        c1: makeGlowSprite(mixRgb(a1, [255, 255, 255], dark ? 0.3 : 0.12), haloPeak),
        c2: makeGlowSprite(mixRgb(a2, [255, 255, 255], dark ? 0.3 : 0.12), haloPeak),
        c3: makeGlowSprite(mixRgb(a3, [255, 255, 255], dark ? 0.3 : 0.12), haloPeak),
        white: makeGlowSprite(dark ? [255, 255, 255] : mixRgb(a2, [110, 120, 145], 0.35), dark ? 0.34 : 0.24),
      };

      const boxL = PAD_X;
      const boxR = width - PAD_X;
      const boxT = PAD_TOP;
      const boxW = Math.max(60, boxR - boxL);
      // Inset crest strictly inside the flat top rim between the 16px rounded corners (zero overhang!)
      const crestL = boxL + BOX_R + 2;
      const crestR = boxR - BOX_R - 2;
      const crestSpan = Math.max(40, crestR - crestL);

      // 1) Feathered radial theme aurora bloom strictly inside [crestL, crestR] and PAD_TOP (zero flat edge clip!)
      const bloomAlpha = dark ? 0.15 : 0.11;
      const bloomSpots: [number, RGB, number][] = [
        [0.24, a1, 0.22],
        [0.5, a2, 0.3],
        [0.76, a3, 0.22],
      ];
      cctx.save();
      cctx.beginPath();
      cctx.rect(boxL + BOX_R, 0, Math.max(20, boxW - BOX_R * 2), boxT);
      cctx.clip();
      for (const [u, col, spanFrac] of bloomSpots) {
        const cx = crestL + u * crestSpan;
        const maxRx = Math.max(16, Math.min(cx - (boxL + BOX_R), boxR - BOX_R - cx));
        const rx = Math.min(crestSpan * spanFrac, maxRx);
        const ry = Math.min(28, PAD_TOP - 16);
        cctx.save();
        cctx.translate(cx, boxT - 1);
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
      cctx.restore();

      // 2) Sculpted organic snowdrifts resting along the composer's top rim with silky alpha-feathered ends!
      const frost1 = dark ? mixRgb(a1, [242, 246, 255], 0.32) : mixRgb(a1, [255, 255, 255], 0.25);
      const frost2 = dark ? mixRgb(a2, [248, 250, 255], 0.36) : mixRgb(a2, [255, 255, 255], 0.28);
      const frost3 = dark ? mixRgb(a3, [252, 253, 255], 0.42) : mixRgb(a3, [255, 255, 255], 0.34);
      const rim1 = dark ? mixRgb(a1, [255, 255, 255], 0.58) : mixRgb(a1, [255, 255, 255], 0.48);
      const rim2 = dark ? mixRgb(a2, [255, 255, 255], 0.64) : mixRgb(a2, [255, 255, 255], 0.52);
      const rim3 = dark ? mixRgb(a3, [255, 255, 255], 0.68) : mixRgb(a3, [255, 255, 255], 0.56);

      const maxH = 8.4;
      const steps = 112;
      const snowFill = cctx.createLinearGradient(crestL, 0, crestR, 0);
      snowFill.addColorStop(0, rgba(frost1, 0));
      snowFill.addColorStop(0.06, rgba(frost1, dark ? 0.52 : 0.44));
      snowFill.addColorStop(0.16, rgba(frost1, dark ? 0.86 : 0.76));
      snowFill.addColorStop(0.5, rgba(frost2, dark ? 0.9 : 0.8));
      snowFill.addColorStop(0.84, rgba(frost3, dark ? 0.86 : 0.76));
      snowFill.addColorStop(0.94, rgba(frost3, dark ? 0.52 : 0.44));
      snowFill.addColorStop(1, rgba(frost3, 0));

      cctx.beginPath();
      for (let i = 0; i <= steps; i++) {
        const u = i / steps;
        cctx.lineTo(crestL + u * crestSpan, boxT - maxH * driftHeightAt(u));
      }
      cctx.lineTo(crestR, boxT + 0.5);
      cctx.lineTo(crestL, boxT + 0.5);
      cctx.closePath();
      cctx.fillStyle = snowFill;
      cctx.fill();

      const rimGrad = cctx.createLinearGradient(crestL, 0, crestR, 0);
      rimGrad.addColorStop(0, rgba(rim1, 0));
      rimGrad.addColorStop(0.05, rgba(rim1, dark ? 0.48 : 0.38));
      rimGrad.addColorStop(0.14, rgba(rim1, dark ? 0.86 : 0.72));
      rimGrad.addColorStop(0.5, rgba(rim2, dark ? 0.9 : 0.76));
      rimGrad.addColorStop(0.86, rgba(rim3, dark ? 0.86 : 0.72));
      rimGrad.addColorStop(0.95, rgba(rim3, dark ? 0.48 : 0.38));
      rimGrad.addColorStop(1, rgba(rim3, 0));
      cctx.strokeStyle = rimGrad;
      cctx.lineWidth = 1.25;
      cctx.lineCap = "round";
      cctx.beginPath();
      for (let i = 0; i <= steps; i++) {
        const u = i / steps;
        cctx.lineTo(crestL + u * crestSpan, boxT - maxH * driftHeightAt(u) + 0.55);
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
      if (!focused) return;
      // Copy whole device pixels so fractional display scales never leave a seam through the frost.
      band.clearRect(0, 0, cache.width, cache.height);
      band.drawImage(canvas, 0, 0, cache.width, cache.height, 0, 0, cache.width, cache.height);
    };

    const syncBackdrop = () => {
      const root = document.documentElement;
      const name = root.getAttribute("data-palette");
      const dark = root.getAttribute("data-theme") !== "light";
      const nw = Math.max(240, canvas.clientWidth);
      // The corner radius saturates at 48px and needles at 30px. Taller drafts no longer change either.
      const nh = Math.max(48, Math.min(83, canvas.parentElement?.clientHeight ?? 83));
      const ndpr = Math.min(2, window.devicePixelRatio || 1);
      if ((focused && !sprites) || !canvas.width || name !== pal.name || dark !== pal.dark) {
        const st = getComputedStyle(root);
        const a1 = parseHexOrRgb(st.getPropertyValue("--a1"), [166, 70, 196]);
        const a2 = parseHexOrRgb(st.getPropertyValue("--a2"), [235, 109, 184]);
        const a3 = parseHexOrRgb(st.getPropertyValue("--a3"), [244, 152, 206]);
        pal = { a1, a2, a3, dark, name };
        sprites = null;
        // A particle keeps its colour until the palette changes.
        for (const f of flakes) f.ink = undefined;
        for (const p of pops) p.ink = p.glint = undefined;
      } else if (nw === width && nh === boxH && ndpr === dpr) return;
      const w = Math.round(nw * ndpr);
      const h = Math.round(canvas.clientHeight * ndpr);
      const bandH = Math.ceil(BAND_HEIGHT * ndpr);
      if (canvas.height !== h) canvas.height = h;
      if (cache.height !== bandH) cache.height = bandH;
      if (canvas.width !== w) canvas.width = w;
      if (focused && cache.width !== w) cache.width = w;
      width = nw;
      boxH = nh;
      dpr = ndpr;
      rebuildBackdrop();
    };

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
      const u = 0.04 + rand() * 0.92;
      const crestL = PAD_X + BOX_R + 2;
      const span = Math.max(40, width - (PAD_X + BOX_R + 2) * 2);
      return {
        x: crestL + u * span,
        y: scatterY ? 4 + rand() * (PAD_TOP - 8) : 2 + rand() * 10,
        vx: (rand() - 0.5) * 4.2,
        vy: (6.5 + rand() * 9.5) * depth,
        r: (0.45 + rand() * 0.68) * depth,
        depth,
        phase: rand() * Math.PI * 2,
        sway: 3.2 + rand() * 4.2,
        stop: u,
        tinted: rand() < 0.58,
      };
    };

    const spawnPop = (originU: number, spread: number, strong: boolean) => {
      const crestL = PAD_X + BOX_R + 4;
      const span = Math.max(40, width - (PAD_X + BOX_R + 4) * 2);
      const u = Math.max(0.06, Math.min(0.94, originU + (rand() - 0.5) * spread));
      const x = crestL + u * span;
      const crestY = PAD_TOP - 8.0 * driftHeightAt(u);
      const big = strong ? rand() < 0.36 : rand() < 0.24;
      pops.push({
        x,
        y: crestY,
        vx: (rand() - 0.5) * (strong ? 68 : 48),
        vy: -(strong ? 34 + rand() * 48 : 22 + rand() * 34),
        r: big ? 0.95 + rand() * 0.48 : 0.58 + rand() * 0.42,
        life: 0,
        maxLife: (strong ? 0.8 : 0.64) + rand() * 0.4,
        stop: u,
        tinted: rand() < 0.65,
        star: big,
      });
    };

    let lastTime = performance.now();
    let disposed = false;
    let onScreen = typeof IntersectionObserver === "undefined";

    const restoreFrost = () => {
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, cache.width, cache.height);
      ctx.drawImage(cache, 0, 0);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    const pause = (keepFrost = false) => {
      if (timer !== null) clearTimeout(timer);
      timer = null;
      const st = stateRef.current;
      st.enabled = false;
      st.pendingPops = 0;
      st.sendWave = -1;
      pops.length = ripples.length = 0;
      sprites = null;
      // Explicit CSS dimensions keep the layout observable while the bitmaps are released.
      if (keepFrost && cache.width) restoreFrost();
      if (!keepFrost && canvas.width) canvas.width = 0;
      if (cache.width) cache.width = 0;
    };

    const frame = (now: number) => {
      timer = null;
      if (disposed) return;
      if (document.hidden || !onScreen || motion?.matches) return pause();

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

      if (st.sendWave >= 0) {
        st.sendWave += dt * 1.6;
        if (st.sendWave > 1.35) st.sendWave = -1;
      }

      restoreFrost();

      const { a1, a2, a3, dark } = pal;
      const t = now * 0.001;
      const boxL = PAD_X;
      const boxR = width - PAD_X;
      const boxT = PAD_TOP;
      const crestL = boxL + BOX_R + 2;
      const crestR = boxR - BOX_R - 2;
      const crestSpan = Math.max(40, crestR - crestL);

      // Tactile luminous ripple pulses expanding smoothly along the crest:
      // strictly bounded inside [boxL + BOX_R, boxR - BOX_R] and clipped cleanly above boxT so NEVER sliced at corners!
      const drawCrestBloom = (uRaw: number, rxTarget: number, ryMax: number, innerCol: RGB, outerCol: RGB, a0: number, a1m: number) => {
        const u = Math.max(0.04, Math.min(0.96, uRaw));
        const cx = crestL + u * crestSpan;
        const edgeEnv = Math.min(1, u / 0.14, (1 - u) / 0.14);
        const maxRx = Math.max(12, Math.min(cx - (boxL + BOX_R), boxR - BOX_R - cx));
        const rx = Math.min(rxTarget, maxRx);
        const ry = Math.min(ryMax, PAD_TOP - 16, rx * 0.62);
        const eff0 = a0 * edgeEnv;
        const eff1 = a1m * edgeEnv;
        if (eff0 <= 0.008) return;
        ctx.save();
        ctx.beginPath();
        ctx.rect(boxL + BOX_R, 0, Math.max(20, boxR - boxL - BOX_R * 2), boxT);
        ctx.clip();
        ctx.translate(cx, boxT - 1);
        ctx.scale(1, ry / rx);
        const rg = ctx.createRadialGradient(0, 0, 0, 0, 0, rx);
        rg.addColorStop(0, rgba(innerCol, eff0));
        rg.addColorStop(0.45, rgba(outerCol, eff1));
        rg.addColorStop(1, rgba(outerCol, 0));
        ctx.fillStyle = rg;
        ctx.beginPath();
        ctx.arc(0, 0, rx, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      };

      for (let i = ripples.length - 1; i >= 0; i--) {
        const rp = ripples[i];
        rp.age += dt;
        if (rp.age >= rp.maxAge) {
          ripples.splice(i, 1);
          continue;
        }
        const p = rp.age / rp.maxAge;
        const fade = Math.sin(p * Math.PI) * rp.strength;
        const col = sampleGrad(a1, a2, a3, rp.u);
        const hi = mixRgb(col, [255, 255, 255], 0.55);
        drawCrestBloom(
          rp.u,
          Math.max(24, crestSpan * (0.045 + p * 0.18)),
          32,
          hi,
          col,
          (dark ? 0.56 : 0.44) * fade,
          (dark ? 0.24 : 0.18) * fade,
        );
      }
      if (st.sendWave >= 0 && st.sendWave <= 1.2) {
        const uWave = Math.min(1, st.sendWave);
        const fade = Math.max(0, 1 - st.sendWave / 1.2);
        drawCrestBloom(uWave, Math.max(24, crestSpan * 0.2), 34, [255, 255, 255], a2, 0.68 * fade, 0.3 * fade);
      }

      const pickSprite = (tinted: boolean, stop: number) => {
        if (!sprites) return null;
        if (!tinted) return sprites.white;
        return stop < 0.34 ? sprites.c1 : stop < 0.67 ? sprites.c2 : sprites.c3;
      };

      // Silky multi-depth ambient snowfall (feathered radial glow sprite + pinpoint core — zero bulky flat circles!)
      const speedMul = st.typing || st.running ? 1.08 : 0.92;
      for (let i = 0; i < flakes.length; i++) {
        const f = flakes[i];
        f.y += f.vy * speedMul * dt;
        f.x += (f.vx + Math.sin(t * 0.95 + f.phase) * f.sway) * dt;

        if (f.y > boxT - 2 || f.x < crestL || f.x > crestR) {
          flakes[i] = spawnFlake(false);
          continue;
        }

        const topIn = Math.min(1, Math.max(0, (f.y - 2) / 18));
        const botOut = Math.min(1, Math.max(0, (boxT - 2 - f.y) / 12));
        const edgeX = Math.min(1, Math.max(0, Math.min(f.x - crestL, crestR - f.x) / 44));
        const env = topIn * topIn * (3 - 2 * topIn) * botOut * edgeX;
        const alpha = env * (0.46 + 0.44 * f.depth) * (dark ? 0.9 : 0.76);
        if (alpha <= 0.015) continue;

        const baseCol = f.ink ??= f.tinted
          ? mixRgb(sampleGrad(a1, a2, a3, f.stop), [255, 255, 255], dark ? 0.38 : 0.16)
          : dark
            ? [252, 253, 255] as RGB
            : mixRgb(a2, [110, 120, 145], 0.35);

        const sp = pickSprite(f.tinted, f.stop);
        if (sp) {
          const hr = f.r * 2.1;
          ctx.globalAlpha = alpha * 0.55;
          ctx.drawImage(sp, f.x - hr, f.y - hr, hr * 2, hr * 2);
          ctx.globalAlpha = 1;
        }

        ctx.fillStyle = rgba(baseCol, alpha);
        ctx.beginPath();
        ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
        ctx.fill();
      }

      // Delicate keystroke & send sparks (soft radial sprite + pinpoint core + fine 4-point glints, edge-feathered!)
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

        if (p.y > boxT + 1 || p.x < boxL + 8 || p.x > boxR - 8) {
          pops.splice(i, 1);
          continue;
        }

        const u = p.life / p.maxLife;
        const fade = u < 0.12 ? u / 0.12 : Math.pow(1 - (u - 0.12) / 0.88, 1.35);
        const edgeX = Math.min(1, Math.max(0, Math.min(p.x - (boxL + 8), boxR - 8 - p.x) / 40));
        const topOut = Math.min(1, Math.max(0, (p.y - 4) / 16));
        const alpha = fade * edgeX * topOut * (dark ? 0.96 : 0.84);
        if (alpha <= 0.015) continue;

        if (!p.ink) {
          const col: RGB = p.tinted
            ? mixRgb(sampleGrad(a1, a2, a3, p.stop), [255, 255, 255], dark ? 0.28 : 0.1)
            : [255, 255, 255];
          p.ink = dark ? [255, 255, 255] : mixRgb(col, [255, 255, 255], 0.25);
          if (p.star) p.glint = mixRgb(col, [255, 255, 255], dark ? 0.55 : 0.15);
        }

        const rad = p.r * (0.85 + 0.22 * (1 - u));
        const sp = pickSprite(p.tinted, p.stop);
        if (sp) {
          const hr = rad * 2.4;
          ctx.globalAlpha = alpha * 0.72;
          ctx.drawImage(sp, p.x - hr, p.y - hr, hr * 2, hr * 2);
          ctx.globalAlpha = 1;
        }

        ctx.fillStyle = rgba(p.ink, alpha);
        ctx.beginPath();
        ctx.arc(p.x, p.y, rad, 0, Math.PI * 2);
        ctx.fill();

        if (p.glint && fade > 0.28) {
          drawCrystalStar(ctx, p.x, p.y, rad * 2.2, rgba(p.glint, alpha * 0.78));
        }
      }

      timer = setTimeout(() => frame(performance.now()), busy ? 22 : 34);
    };

    const sync = () => {
      if (disposed) return;
      if (
        !onScreen || document.hidden || motion?.matches ||
        document.documentElement.getAttribute("data-palette") === "hermes" ||
        !canvas.clientWidth || !canvas.clientHeight
      ) return pause();
      // A visible secondary window keeps its static frost. It needs neither
      // animation wake-ups nor a second bitmap until the person returns.
      if (!focused) pause(true);
      syncBackdrop();
      if (!focused) return;
      if (!flakes.length) {
        for (let i = 0; i < 30; i++) flakes.push(spawnFlake(true));
      }
      stateRef.current.enabled = true;
      if (timer === null) {
        lastTime = performance.now();
        timer = setTimeout(() => frame(performance.now()), 16);
      }
    };
    const io = typeof IntersectionObserver !== "undefined" ? new IntersectionObserver((entries) => {
      onScreen = !!entries.at(-1)?.isIntersecting;
      sync();
    }) : null;
    io?.observe(canvas);
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(sync) : null;
    ro?.observe(canvas.parentElement ?? canvas);
    const mo = typeof MutationObserver !== "undefined" ? new MutationObserver(sync) : null;
    mo?.observe(document.documentElement, { attributes: true, attributeFilter: ["data-palette", "data-theme"] });
    motion?.addEventListener("change", sync);
    document.addEventListener("visibilitychange", sync);
    const focus = () => { focused = true; sync(); };
    const blur = () => { focused = false; sync(); };
    window.addEventListener("focus", focus);
    window.addEventListener("blur", blur);
    window.addEventListener("resize", sync);
    sync();

    return () => {
      disposed = true;
      pause();
      window.removeEventListener("resize", sync);
      window.removeEventListener("focus", focus);
      window.removeEventListener("blur", blur);
      document.removeEventListener("visibilitychange", sync);
      motion?.removeEventListener("change", sync);
      io?.disconnect();
      ro?.disconnect();
      mo?.disconnect();
    };
  }, []);

  useEffect(() => {
    const st = stateRef.current;
    if (st.enabled && pulse !== prevPulseRef.current) {
      st.pendingPops = Math.min(24, st.pendingPops + 6);
      st.pendingOriginU = Math.max(0.06, Math.min(0.94, caretFrac));
    }
    if (st.enabled && spark && !prevSparkRef.current) {
      st.sendWave = 0;
      st.pendingPops = Math.min(36, st.pendingPops + 18);
    }
    prevPulseRef.current = pulse;
    prevSparkRef.current = spark;
  }, [spark, pulse, caretFrac]);

  return <canvas ref={canvasRef} width={0} height={0} className="composer-aura" aria-hidden="true" data-testid="composer-aura" />;
}
