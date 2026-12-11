// Antigravity-style frosted composer effect rendered on a persistent, zero-flicker, GPU-isolated canvas:
//  - Crisp, narrow undulating snowdrift crest resting directly along the composer's top rim, tinted by the active
//    theme palette (--a1/--a2/--a3) rather than a wide neon fog.
//  - Subtle crystalline frost scratches & frost dust etched cleanly inside the composer's left/right corners.
//  - Tiny pinpoint falling snow specs in a compact band above the composer + crisp micro-sparks on typing & send.
//  - Mount-once rAF lifecycle (empty deps) and MutationObserver palette sync (zero getComputedStyle polling in rAF).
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
  phase: number;
  life: number;
  maxLife: number;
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
  tinted: boolean;
}

interface FrostSeg {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
  a: number;
}

interface FrostSpeck {
  x: number;
  y: number;
  r: number;
  a: number;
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

const rgba = (c: RGB, a: number) => `rgba(${c[0]},${c[1]},${c[2]},${Math.max(0, Math.min(1, a)).toFixed(3)})`;

// Matches .composer-aura CSS inset: left/right -12px, top -38px, bottom -4px
const PAD_X = 12;
const PAD_TOP = 38;
const PAD_BOT = 4;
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

export function ComposerAura({
  active,
  typing,
  running,
  spark,
  pulse,
}: {
  active: boolean;
  typing: boolean;
  running: boolean;
  spark: boolean;
  /** Incremented on each keystroke to pop crisp snow micro-sparks without re-mounting the canvas. */
  pulse: number;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const stateRef = useRef({
    active,
    typing,
    running,
    spark,
    energy: 0,
    burst: 0,
    pendingPops: 0,
  });
  const prevPulseRef = useRef(pulse);
  const prevSparkRef = useRef(spark);
  const kickRef = useRef<(() => void) | null>(null);

  stateRef.current.active = active;
  stateRef.current.typing = typing;
  stateRef.current.running = running;
  stateRef.current.spark = spark;

  // Mount-once persistent canvas + rAF loop (NEVER tears down on typing -> zero flicker!)
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    if (typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches) return;

    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let raf = 0;
    let width = Math.max(240, canvas.clientWidth || 700);
    let height = Math.max(100, canvas.clientHeight || 120);
    let dpr = Math.min(2, window.devicePixelRatio || 1);

    let frostSegs: FrostSeg[] = [];
    let frostSpecks: FrostSpeck[] = [];

    const buildCornerFrost = (w: number, h: number) => {
      const boxL = PAD_X;
      const boxR = w - PAD_X;
      const boxT = PAD_TOP;
      const boxB = h - PAD_BOT;
      const boxH = Math.max(40, boxB - boxT);
      let s = 918273;
      const r = () => {
        s = (s * 16807) % 2147483647;
        return (s - 1) / 2147483646;
      };
      const segs: FrostSeg[] = [];
      const specks: FrostSpeck[] = [];
      // Whisper-subtle frost hairline touches tucked strictly into the top-left & top-right corners
      for (const side of [-1, 1] as const) {
        const edgeX = side < 0 ? boxL + 1 : boxR - 1;
        const dir = -side; // points inward
        for (let i = 0; i < 6; i++) {
          const ox = edgeX + dir * (r() * 7);
          const oy = boxT + 2 + r() * Math.min(26, boxH * 0.34);
          const len = 5 + r() * 11;
          const ang = (dir > 0 ? 0.35 : Math.PI - 0.35) + (r() - 0.5) * 0.9;
          const x2 = ox + Math.cos(ang) * len;
          const y2 = oy + Math.sin(ang) * len;
          segs.push({ x1: ox, y1: oy, x2, y2, a: 0.035 + r() * 0.045 });
        }
        for (let i = 0; i < 7; i++) {
          const inset = Math.pow(r(), 1.9) * 18;
          specks.push({
            x: edgeX + dir * (1 + inset),
            y: boxT + 2 + r() * Math.min(28, boxH * 0.36),
            r: 0.4 + r() * 0.45,
            a: 0.04 + (1 - inset / 18) * 0.07,
          });
        }
      }
      frostSegs = segs;
      frostSpecks = specks;
    };

    const syncSize = () => {
      const nw = Math.max(240, Math.round(canvas.clientWidth || 700));
      const nh = Math.max(100, Math.round(canvas.clientHeight || 120));
      const ndpr = Math.min(2, window.devicePixelRatio || 1);
      if (nw === width && nh === height && ndpr === dpr && canvas.width > 0) return;
      width = nw;
      height = nh;
      dpr = ndpr;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      buildCornerFrost(width, height);
    };
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    buildCornerFrost(width, height);
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(syncSize) : null;
    ro?.observe(canvas);

    let seed = 20261211;
    const rand = () => {
      seed = (seed * 16807) % 2147483647;
      return (seed - 1) / 2147483646;
    };

    const flakes: Flake[] = [];
    const pops: PopSpark[] = [];

    const spawnFlake = (scatterY: boolean): Flake => ({
      x: PAD_X + 6 + rand() * Math.max(40, width - PAD_X * 2 - 12),
      y: scatterY ? 2 + rand() * (PAD_TOP - 4) : -2 - rand() * 8,
      vx: (rand() - 0.5) * 4.5,
      vy: 6.5 + rand() * 10.5,
      r: 0.5 + rand() * 0.72,
      phase: rand() * Math.PI * 2,
      life: 0,
      maxLife: 2.2 + rand() * 2.2,
      tinted: rand() < 0.34,
    });

    const spawnPop = () => {
      const boxL = PAD_X;
      const boxR = width - PAD_X;
      const boxT = PAD_TOP;
      const x = boxL + 14 + rand() * Math.max(40, boxR - boxL - 28);
      pops.push({
        x,
        y: boxT - 2,
        vx: (rand() - 0.5) * 32,
        vy: -22 - rand() * 34,
        r: 0.55 + rand() * 0.72,
        life: 0,
        maxLife: 0.58 + rand() * 0.48,
        tinted: rand() < 0.42,
      });
    };

    for (let i = 0; i < 20; i++) flakes.push(spawnFlake(true));

    let colors: {
      snowTop: RGB;
      snowBot: RGB;
      rim: RGB;
      frost: RGB;
      dotWhite: RGB;
      dotTint: RGB;
      dark: boolean;
      hermes: boolean;
    } = {
      snowTop: [248, 232, 244],
      snowBot: [236, 198, 224],
      rim: [255, 246, 252],
      frost: [246, 214, 236],
      dotWhite: [255, 250, 254],
      dotTint: [242, 168, 212],
      dark: true,
      hermes: false,
    };

    const readPalette = () => {
      const root = document.documentElement;
      const pal = root.getAttribute("data-palette");
      const dark = root.getAttribute("data-theme") !== "light";
      const st = getComputedStyle(root);
      const a1 = parseHexOrRgb(st.getPropertyValue("--a1"), [166, 70, 196]);
      const a2 = parseHexOrRgb(st.getPropertyValue("--a2"), [235, 109, 184]);
      const a3 = parseHexOrRgb(st.getPropertyValue("--a3"), [244, 152, 206]);
      // Antigravity snowbank aesthetic: crisp icy pastel snow tinted cleanly by the active theme palette
      const snowTop = dark ? mixRgb(a2, [242, 247, 255], 0.72) : mixRgb(a2, [255, 255, 255], 0.55);
      const snowBot = dark ? mixRgb(a1, [205, 220, 242], 0.62) : mixRgb(a1, [236, 240, 248], 0.48);
      const rim = dark ? mixRgb(a3, [255, 255, 255], 0.88) : mixRgb(a2, [255, 255, 255], 0.72);
      const frost = dark ? mixRgb(a3, [238, 244, 255], 0.76) : mixRgb(a2, [195, 206, 224], 0.55);
      const dotWhite = dark ? mixRgb(a3, [255, 255, 255], 0.88) : mixRgb(a2, [130, 140, 165], 0.32);
      const dotTint = dark ? mixRgb(a2, [255, 255, 255], 0.45) : mixRgb(a2, [90, 96, 118], 0.15);
      colors = { snowTop, snowBot, rim, frost, dotWhite, dotTint, dark, hermes: pal === "hermes" };
    };
    readPalette();

    // Observe theme/palette attribute changes only — ZERO getComputedStyle() polling inside rAF!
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
      const dt = Math.min(0.05, Math.max(0.004, (now - lastTime) / 1000));
      lastTime = now;

      const st = stateRef.current;
      if (st.pendingPops > 0 && !colors.hermes) {
        const take = Math.min(st.pendingPops, 8);
        st.pendingPops -= take;
        for (let i = 0; i < take && pops.length < 32; i++) spawnPop();
      }

      const targetEnergy = colors.hermes ? 0 : st.spark ? 1.05 : st.running ? 0.92 : st.typing ? 0.96 : st.active ? 0.85 : 0;
      st.energy += (targetEnergy - st.energy) * Math.min(1, dt * (targetEnergy > st.energy ? 6.5 : 4.2));
      st.burst = Math.max(0, st.burst - dt * 1.8);

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, width, height);

      const power = Math.min(1.12, st.energy + st.burst * 0.12);
      if ((power < 0.012 && pops.length === 0) || colors.hermes) {
        if (targetEnergy > 0 && !colors.hermes) {
          raf = requestAnimationFrame(frame);
        } else {
          raf = 0;
        }
        return;
      }

      const t = now * 0.001;
      const boxL = PAD_X;
      const boxR = width - PAD_X;
      const boxT = PAD_TOP;
      const boxW = Math.max(60, boxR - boxL);
      const boxH = Math.max(40, height - PAD_TOP - PAD_BOT);

      // 1) Antigravity snowbank crest sitting cleanly on the composer's top edge (thin, crisp, theme-tinted frost)
      const crestL = boxL + 11;
      const crestR = boxR - 11;
      const crestSpan = Math.max(40, crestR - crestL);
      const crestH = (5.4 + 1.8 * Math.min(1, power)) * (1 + st.burst * 0.08);
      const steps = 96;

      const snowGrad = ctx.createLinearGradient(0, boxT - crestH - 1, 0, boxT + 1);
      snowGrad.addColorStop(0, rgba(colors.rim, (colors.dark ? 0.94 : 0.86) * Math.min(1, power)));
      snowGrad.addColorStop(0.45, rgba(colors.snowTop, (colors.dark ? 0.88 : 0.78) * Math.min(1, power)));
      snowGrad.addColorStop(1, rgba(colors.snowBot, (colors.dark ? 0.74 : 0.62) * Math.min(1, power)));

      ctx.beginPath();
      for (let i = 0; i <= steps; i++) {
        const u = i / steps;
        const x = crestL + u * crestSpan;
        // Flat, natural snowbank shoulders that taper gently right at the 16px rounded corners
        const edge = Math.min(1, u / 0.045, (1 - u) / 0.045);
        const env = edge * edge * (3 - 2 * edge);
        const drift =
          0.74 +
          0.14 * Math.sin(u * Math.PI * 11.0 + 0.6 + t * 0.32) +
          0.08 * Math.sin(u * Math.PI * 23.0 - t * 0.45) +
          0.04 * Math.cos(u * Math.PI * 37.0 + 1.2);
        const y = boxT - crestH * env * drift;
        ctx.lineTo(x, y);
      }
      ctx.lineTo(crestR, boxT + 0.5);
      ctx.lineTo(crestL, boxT + 0.5);
      ctx.closePath();
      ctx.fillStyle = snowGrad;
      ctx.fill();

      // 2) Subtle crystalline frost scratches & corner dust inside the composer's left & right edges
      const frostAlpha = Math.min(1, power) * (colors.dark ? 1 : 0.55);
      if (frostAlpha > 0.02) {
        ctx.save();
        roundedRectPath(ctx, boxL + 1, boxT + 1, boxW - 2, boxH - 2, BOX_R - 1);
        ctx.clip();

        // Ultra-subtle corner frost whisper on top-left & top-right inner margins only
        const leftSheen = ctx.createLinearGradient(boxL, boxT, boxL + 22, boxT + 28);
        leftSheen.addColorStop(0, rgba(colors.frost, 0.055 * frostAlpha));
        leftSheen.addColorStop(1, rgba(colors.frost, 0));
        ctx.fillStyle = leftSheen;
        ctx.fillRect(boxL, boxT, 24, Math.min(34, boxH * 0.45));

        const rightSheen = ctx.createLinearGradient(boxR, boxT, boxR - 22, boxT + 28);
        rightSheen.addColorStop(0, rgba(colors.frost, 0.055 * frostAlpha));
        rightSheen.addColorStop(1, rgba(colors.frost, 0));
        ctx.fillStyle = rightSheen;
        ctx.fillRect(boxR - 24, boxT, 24, Math.min(34, boxH * 0.45));

        // Subtle ice-crystal hairlines (zero moveTo)
        ctx.lineWidth = 0.55;
        for (let i = 0; i < frostSegs.length; i++) {
          const seg = frostSegs[i];
          ctx.strokeStyle = rgba(colors.frost, seg.a * frostAlpha);
          ctx.beginPath();
          ctx.lineTo(seg.x1, seg.y1);
          ctx.lineTo(seg.x2, seg.y2);
          ctx.stroke();
        }
        // Micro frost dust specks along corners
        for (let i = 0; i < frostSpecks.length; i++) {
          const sp = frostSpecks[i];
          ctx.fillStyle = rgba(colors.rim, sp.a * frostAlpha);
          ctx.beginPath();
          ctx.arc(sp.x, sp.y, sp.r, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
      }

      // 3) Compact, tiny pinpoint falling snow specs right above the composer
      const targetFlakes = Math.round(18 + 8 * Math.min(1, power));
      while (flakes.length < targetFlakes) flakes.push(spawnFlake(false));

      for (let i = flakes.length - 1; i >= 0; i--) {
        const f = flakes[i];
        f.life += dt;
        f.y += f.vy * dt;
        f.x += (f.vx + Math.sin(t * 1.5 + f.phase) * 4.8) * dt;

        if (f.y > boxT - 2 || f.life > f.maxLife || f.x < boxL + 4 || f.x > boxR - 4) {
          if (flakes.length > targetFlakes) flakes.splice(i, 1);
          else flakes[i] = spawnFlake(false);
          continue;
        }

        const fadeIn = Math.min(1, f.life / 0.35) * Math.min(1, (f.y + 2) / 10);
        const fadeOut = Math.min(1, Math.max(0, (boxT - 2 - f.y) / 8));
        const twinkle = 0.72 + 0.28 * Math.sin(t * 3.8 + f.phase);
        const alpha = fadeIn * fadeOut * twinkle * Math.min(1, power) * (colors.dark ? 0.88 : 0.72);
        if (alpha <= 0.015) continue;

        ctx.fillStyle = rgba(f.tinted ? colors.dotTint : colors.dotWhite, alpha);
        ctx.beginPath();
        ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
        ctx.fill();
      }

      // 4) Crisp micro-sparks kicked up gently off the snowbank on keystrokes & send
      const gravity = 92;
      for (let i = pops.length - 1; i >= 0; i--) {
        const p = pops[i];
        p.life += dt;
        if (p.life >= p.maxLife) {
          pops.splice(i, 1);
          continue;
        }
        p.vy += gravity * dt;
        p.vx *= Math.pow(0.32, dt);
        p.x += p.vx * dt;
        p.y += p.vy * dt;

        if (p.y > boxT - 1) {
          pops.splice(i, 1);
          continue;
        }

        const u = p.life / p.maxLife;
        const fade = u < 0.14 ? u / 0.14 : Math.pow(1 - (u - 0.14) / 0.86, 1.4);
        const alpha = fade * (colors.dark ? 0.92 : 0.78);
        if (alpha <= 0.015) continue;

        ctx.fillStyle = rgba(p.tinted ? colors.dotTint : colors.dotWhite, alpha);
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.r * (0.85 + 0.2 * (1 - u)), 0, Math.PI * 2);
        ctx.fill();
      }

      raf = requestAnimationFrame(frame);
    };

    kickRef.current = () => {
      if (!raf) {
        lastTime = performance.now();
        raf = requestAnimationFrame(frame);
      }
    };
    if (stateRef.current.active || stateRef.current.running || stateRef.current.spark) {
      kickRef.current();
    }

    return () => {
      kickRef.current = null;
      if (raf) cancelAnimationFrame(raf);
      ro?.disconnect();
      mo?.disconnect();
    };
  }, []);

  // Wake rAF loop and queue crisp micro-sparks on input/send without ever resetting the canvas
  useEffect(() => {
    const st = stateRef.current;
    if (pulse !== prevPulseRef.current) {
      prevPulseRef.current = pulse;
      st.burst = Math.min(0.8, st.burst + 0.3);
      st.pendingPops = Math.min(12, st.pendingPops + 2);
    }
    if (spark && !prevSparkRef.current) {
      st.burst = 1.0;
      st.pendingPops = Math.min(16, st.pendingPops + 8);
    }
    prevSparkRef.current = spark;
    if (active || typing || running || spark || st.pendingPops > 0) {
      kickRef.current?.();
    }
  }, [active, typing, running, spark, pulse]);

  return <canvas ref={canvasRef} className="composer-aura" aria-hidden="true" data-testid="composer-aura" />;
}
